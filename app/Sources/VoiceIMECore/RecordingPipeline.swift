import Foundation
import os

/// 音声パイプラインからメインアクターへ厳密なFIFO順で届けるイベント。
enum AudioPipelineEvent: Sendable {
    case segment(sessionId: String, seq: Int, url: URL)
    case speculation(sessionId: String, seq: Int, url: URL)
    case runtimeError(sessionId: String, message: String)
    case finished(
        sessionId: String,
        finalSegments: [(seq: Int, url: URL)],
        totalSegments: Int,
        allWavFiles: [URL],
        writeErrorMessage: String?
    )
}

/// 1録音セッション分のセグメント分割と一時WAV書き出しをシリアルキュー上で保持する状態。
final class RecordingPipeline: @unchecked Sendable {
    private static let logger = Logger(subsystem: "com.voiceime.app", category: "RecordingPipeline")

    let sessionId: String
    private let tempDirectory: URL
    private let speculationEnabled: Bool
    private var segmenter: AudioSegmenter
    private var nextSeq: Int = 0
    private var speculationCounter: Int = 0
    private(set) var wavFiles: [URL] = []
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

        for segment in closedSegments {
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

        if let speculation, !isCancelled {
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
            for segment in segmenter.push(samples: flushedTail) {
                do {
                    finalSegments.append(try writeSegment(segment))
                } catch {
                    writeErrorMessage = error.localizedDescription
                    break
                }
            }
        }

        if writeErrorMessage == nil, let tailSegment = segmenter.finish() {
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
