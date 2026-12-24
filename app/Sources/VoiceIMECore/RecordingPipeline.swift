import Foundation
import os

/// 音声パイプラインからメインアクターへ厳密なFIFO順で届けるイベント。
enum AudioPipelineEvent: Sendable {
    /// 録音中に確定した区間。
    case segment(sessionId: String, seq: Int, url: URL)
    /// まだ開いている区間を先に認識させるための推測用WAV。
    case speculation(sessionId: String, seq: Int, url: URL)
    /// 録音機器かWAV書き出しの失敗。
    case runtimeError(sessionId: String, message: String)
    /// 停止後の区間化の完了。`finalSegments`は停止時に確定した区間だけ、`totalSegments`はセッション全体の区間数を持つ。
    case finished(
        sessionId: String,
        finalSegments: [(seq: Int, url: URL)],
        totalSegments: Int,
        allWavFiles: [URL],
        writeErrorMessage: String?
    )
}

/// 1回の録音の音声を区間へ分けて一時WAVへ書き出し、結果を`AudioPipelineEvent`で届ける。
/// 排他制御を持たないので、状態の読み書きは必ず`AppCoordinator`の直列キュー（`audioQueue`）の上で行う。
final class RecordingPipeline: @unchecked Sendable {
    private static let logger = Logger(subsystem: "com.voiceime.app", category: "RecordingPipeline")

    let sessionId: String
    private let tempDirectory: URL
    private let speculationEnabled: Bool
    private var segmenter: AudioSegmenter
    /// 次に確定する区間の番号。停止時には確定した区間の総数になる。
    private var nextSeq: Int = 0
    /// 同じ区間を何度も推測するとき、WAVのファイル名が重ならないようにする通し番号。
    private var speculationCounter: Int = 0
    /// 書き出したWAVの一覧。取り消しや終了のときに漏れなく消すために使う。
    private(set) var wavFiles: [URL] = []
    /// 取り消し後に、キューに残った音声を処理しないための印。
    var isCancelled: Bool = false

    init(
        sessionId: String,
        tempDirectory: URL,
        config: SegmenterConfig,
        speculationEnabled: Bool
    ) {
        self.sessionId = sessionId
        self.tempDirectory = tempDirectory
        self.speculationEnabled = speculationEnabled
        self.segmenter = AudioSegmenter(config: config)
    }

    /// 録音の先頭の区間が、マイクに入った録音開始の合図の音だけかを返す。
    /// 合図の後に0.6秒以上黙ると音だけの区間ができ、認識が「はい。」や「うん。」と書くため、書き出す前に捨てる。
    static func isStartCueOnly(_ segment: AudioSegment) -> Bool {
        // 合図は録音とほぼ同時に0.36秒だけ鳴るので、0.2秒より後に始まる区間と1秒より長い区間は調べない。
        let sampleRate = Int(WavWriter.sampleRate)
        guard segment.startFrame < 10, segment.samples.count <= sampleRate else { return false }
        let original = segment.samples.map { Double($0) / 32768 }
        var rest = original
        for frequency in [RecordingCuePlayer.firstNoteFrequency, RecordingCuePlayer.Cue.start.rawValue] {
            rest = removingTone(frequency, from: rest)
        }
        // 合図の成分がエネルギーの半分に満たなければ、小さい声だけの区間とみなして残す。
        // 最初の40msは、録音を始めたキー操作の音が重なることがあるので比べない。
        func energy(_ signal: some Sequence<Double>) -> Double { signal.reduce(0) { $0 + $1 * $1 } }
        let head = sampleRate / 25
        guard energy(rest.dropFirst(head)) < energy(original.dropFirst(head)) / 2 else { return false }

        // 合図を除いた残りに、発話の大きさの20msが3つ続けば、合図に声が重なった区間とみなして残す。
        // RMS 0.008は、合図だけの録音26件をすべて捨てられる最小の値。0.007では1件を声と取り違えた。
        let frameSamples = sampleRate / 50
        var loudFrames = 0
        for start in stride(from: 0, through: rest.count - frameSamples, by: frameSamples) {
            let rms = (energy(rest[start ..< start + frameSamples]) / Double(frameSamples)).squareRoot()
            loudFrames = rms >= 0.008 ? loudFrames + 1 : 0
            if loudFrames >= 3 { return false }
        }
        return true
    }

    /// 指定した周波数（Hz）の音だけを取り除く2次のノッチフィルタ。
    private static func removingTone(_ frequency: Double, from signal: [Double]) -> [Double] {
        let omega = 2 * Double.pi * frequency / Double(WavWriter.sampleRate)
        // 取り除く幅は中心の周波数の4分の1。減衰していく音は中心から少し広がるので、狭くしすぎない。
        let gain = 1 / (1 + tan(omega / 8))
        let feedback = -2 * gain * cos(omega)
        var (input1, input2, output1, output2) = (0.0, 0.0, 0.0, 0.0)
        return signal.map { input in
            let output = gain * (input + input2) + feedback * (input1 - output1) - (2 * gain - 1) * output2
            (input2, input1, output2, output1) = (input1, input, output1, output)
            return output
        }
    }

    /// 確定した区間に番号を付けて一時WAVへ書き出し、削除対象へ登録する。
    private func writeSegment(_ segment: AudioSegment) throws -> (seq: Int, url: URL) {
        let seq = nextSeq
        nextSeq += 1
        let filename = "\(sessionId)-\(seq).wav"
        let url = tempDirectory.appendingPathComponent(filename)
        try WavWriter.write(samples: segment.samples, to: url)
        wavFiles.append(url)
        return (seq, url)
    }

    /// 開いている現在区間（`nextSeq`）の推測用WAVを一時ディレクトリへ書き出し、削除対象へ登録する。
    private func writeSpeculation(_ segment: AudioSegment) throws -> (seq: Int, url: URL) {
        let seq = nextSeq
        speculationCounter += 1
        let filename = "\(sessionId)-\(seq)-spec-\(speculationCounter).wav"
        let url = tempDirectory.appendingPathComponent(filename)
        try WavWriter.write(samples: segment.samples, to: url)
        wavFiles.append(url)
        return (seq, url)
    }

    /// 録音中に届いた音声を区間へ分け、閉じた区間と推測用の区間をWAVにしてイベントで届ける。`audioQueue`上で呼ぶ。
    func process(
        samples: [Int16],
        continuation: AsyncStream<AudioPipelineEvent>.Continuation
    ) {
        guard !isCancelled else { return }
        let closedSegments: [AudioSegment]
        let speculation: AudioSegment?
        if speculationEnabled {
            let update = segmenter.pushWithSpeculation(samples: samples)
            closedSegments = update.closedSegments
            speculation = update.speculation
        } else {
            closedSegments = segmenter.push(samples: samples)
            speculation = nil
        }

        for segment in closedSegments where !Self.isStartCueOnly(segment) {
            guard !isCancelled else { return }
            do {
                let written = try writeSegment(segment)
                // audioQueue(直列) → AsyncStream(FIFO) により segment と finish の順序を厳密に保つ。
                continuation.yield(
                    .segment(sessionId: sessionId, seq: written.seq, url: written.url)
                )
            } catch {
                continuation.yield(
                    .runtimeError(
                        sessionId: sessionId,
                        message: "一時WAVファイルの書き出しに失敗しました: \(error.localizedDescription)"
                    )
                )
                return
            }
        }

        if let speculation, !isCancelled, !Self.isStartCueOnly(speculation) {
            do {
                let written = try writeSpeculation(speculation)
                continuation.yield(
                    .speculation(sessionId: sessionId, seq: written.seq, url: written.url)
                )
            } catch {
                // 推測用WAVの書き出し失敗では録音を中断せず、確定時の通常認識に委ねる。
                Self.logger.warning(
                    "推測用WAVファイルの書き出しをスキップしました: \(error.localizedDescription, privacy: .public)"
                )
            }
        }
    }

    /// 録音停止後の残りの音声を区切り、末尾の区間とまとめて`.finished`を1回届ける。`audioQueue`上で、先に積んだ`process`の後に呼ぶ。
    func finish(
        flushedTail: [Int16],
        continuation: AsyncStream<AudioPipelineEvent>.Continuation
    ) {
        guard !isCancelled else { return }

        var finalSegments: [(seq: Int, url: URL)] = []
        var writeErrorMessage: String?

        if !flushedTail.isEmpty {
            for segment in segmenter.push(samples: flushedTail) where !Self.isStartCueOnly(segment) {
                do {
                    finalSegments.append(try writeSegment(segment))
                } catch {
                    writeErrorMessage = error.localizedDescription
                    break
                }
            }
        }

        if writeErrorMessage == nil, let tailSegment = segmenter.finish(), !Self.isStartCueOnly(tailSegment) {
            do {
                finalSegments.append(try writeSegment(tailSegment))
            } catch {
                writeErrorMessage = error.localizedDescription
            }
        }

        continuation.yield(
            .finished(
                sessionId: sessionId,
                finalSegments: finalSegments,
                totalSegments: nextSeq,
                allWavFiles: wavFiles,
                writeErrorMessage: writeErrorMessage
            )
        )
    }
}
