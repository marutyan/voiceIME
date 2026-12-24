import Darwin
import Foundation
import os

/// 単調増加の時計から経過計測用の時刻を取り出す抽象インターフェース。
/// 実機では `ContinuousClock` を使い、テストでは任意の時刻を返す偽の時計へ差し替える。
public protocol MonotonicClocking: Sendable {
    /// 単調増加する基準時刻からの経過量を返す。
    func now() -> Duration
}

/// `ContinuousClock` を用いて単調増加の経過時刻を返す標準の時計。
public struct ContinuousMonotonicClock: MonotonicClocking {
    private let clock = ContinuousClock()
    private let origin: ContinuousClock.Instant

    /// 現在時刻を起点として時計を初期化する。
    public init() {
        self.origin = clock.now
    }

    /// 初期化時点から現在までの単調増加した経過時間を返す。
    public func now() -> Duration {
        origin.duration(to: clock.now)
    }
}

/// 音声入力1回ごとの貼り付け処理の結果区分。
public enum TimingPasteResult: String, Codable, Sendable, Equatable {
    /// ⌘V の送信まで完了した。
    case pasted
    /// 宛先変更や修飾キー待機時間切れなどにより、クリップボードへの退避に切り替えた。
    case copiedFallback = "copied_fallback"
    /// 貼り付ける文字列が空だったため貼り付けを行わなかった。
    case skippedEmpty = "skipped_empty"
}

/// 1回の音声入力における録音停止の開始から貼り付け完了までの所要時間内訳と付帯情報。
/// プライバシー保護のため、認識した文や整形した文などの文字列は保持しない。
public struct AppTimingRecord: Codable, Sendable, Equatable {
    public let timestamp: String
    public let sessionId: String
    /// `S`で終わる項目の単位は秒。`AToBS`はAからBまでの経過時間、`pasteS`は貼り付け処理全体の時間を表す。貼り付けやキー送信をしなかった回は、その項目が`nil`になる。
    public let releaseToStopS: Double
    public let stopToFinishSentS: Double
    public let finishSentToResultS: Double
    public let resultToPasteStartS: Double?
    public let pasteToKeystrokeS: Double?
    public let pasteS: Double?
    public let releaseToKeystrokeS: Double?
    /// エンジンが結果に付けて返した所要時間。
    public let totalLatencyS: Double?
    /// 録音開始から、録音停止の処理を始めるまで。
    public let recordingDurationS: Double
    public let segmentCount: Int
    public let pasteResult: TimingPasteResult
    public let pasteFallbackReason: String?
    /// 録音開始時の画面の文字認識にかかった秒数と、読めた文字数（読めなければ0）。画面の文字を取得しなかった回は `nil`。
    /// 待ち時間の上限に当たって文字が取れていないかを、実際の使用で確かめるために残す。
    public let screenTextS: Double?
    public let screenTextChars: Int?

    enum CodingKeys: String, CodingKey {
        case timestamp
        case sessionId = "session_id"
        case releaseToStopS = "release_to_stop_s"
        case stopToFinishSentS = "stop_to_finish_sent_s"
        case finishSentToResultS = "finish_sent_to_result_s"
        case resultToPasteStartS = "result_to_paste_start_s"
        case pasteToKeystrokeS = "paste_to_keystroke_s"
        case pasteS = "paste_s"
        case releaseToKeystrokeS = "release_to_keystroke_s"
        case totalLatencyS = "total_latency_s"
        case recordingDurationS = "recording_duration_s"
        case segmentCount = "segment_count"
        case pasteResult = "paste_result"
        case pasteFallbackReason = "paste_fallback_reason"
        case screenTextS = "screen_text_s"
        case screenTextChars = "screen_text_chars"
    }

    /// 計測結果の各項目をまとめて初期化する。
    public init(
        timestamp: String,
        sessionId: String,
        releaseToStopS: Double,
        stopToFinishSentS: Double,
        finishSentToResultS: Double,
        resultToPasteStartS: Double?,
        pasteToKeystrokeS: Double?,
        pasteS: Double?,
        releaseToKeystrokeS: Double?,
        totalLatencyS: Double?,
        recordingDurationS: Double,
        segmentCount: Int,
        pasteResult: TimingPasteResult,
        pasteFallbackReason: String? = nil,
        screenTextS: Double? = nil,
        screenTextChars: Int? = nil
    ) {
        self.timestamp = timestamp
        self.sessionId = sessionId
        self.releaseToStopS = releaseToStopS
        self.stopToFinishSentS = stopToFinishSentS
        self.finishSentToResultS = finishSentToResultS
        self.resultToPasteStartS = resultToPasteStartS
        self.pasteToKeystrokeS = pasteToKeystrokeS
        self.pasteS = pasteS
        self.releaseToKeystrokeS = releaseToKeystrokeS
        self.totalLatencyS = totalLatencyS
        self.recordingDurationS = recordingDurationS
        self.segmentCount = segmentCount
        self.pasteResult = pasteResult
        self.pasteFallbackReason = pasteFallbackReason
        self.screenTextS = screenTextS
        self.screenTextChars = screenTextChars
    }

    /// すべての基本計測項目を JSON キーとして出力し、未計測の任意項目は `null` でそろえる。
    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(timestamp, forKey: .timestamp)
        try container.encode(sessionId, forKey: .sessionId)
        try container.encode(releaseToStopS, forKey: .releaseToStopS)
        try container.encode(stopToFinishSentS, forKey: .stopToFinishSentS)
        try container.encode(finishSentToResultS, forKey: .finishSentToResultS)
        try container.encode(resultToPasteStartS, forKey: .resultToPasteStartS)
        try container.encode(pasteToKeystrokeS, forKey: .pasteToKeystrokeS)
        try container.encode(pasteS, forKey: .pasteS)
        try container.encode(releaseToKeystrokeS, forKey: .releaseToKeystrokeS)
        try container.encode(totalLatencyS, forKey: .totalLatencyS)
        try container.encode(recordingDurationS, forKey: .recordingDurationS)
        try container.encode(segmentCount, forKey: .segmentCount)
        try container.encode(pasteResult, forKey: .pasteResult)
        try container.encodeIfPresent(pasteFallbackReason, forKey: .pasteFallbackReason)
        try container.encode(screenTextS, forKey: .screenTextS)
        try container.encode(screenTextChars, forKey: .screenTextChars)
    }

    /// 2つの単調増加時刻の差を 0 以上の秒数へ変換する。
    public static func durationSeconds(from start: Duration, to end: Duration) -> Double {
        let delta = end - start
        guard delta > .zero else { return 0 }
        let (seconds, attoseconds) = delta.components
        return Double(seconds) + Double(attoseconds) / 1_000_000_000_000_000_000.0
    }

    /// ログ行へ記録する UTC の ISO 8601 時刻文字列を生成する。
    public static func iso8601Timestamp(for date: Date = Date()) -> String {
        date.formatted(
            Date.ISO8601FormatStyle(includingFractionalSeconds: true, timeZone: .gmt)
        )
    }

    /// クリップボード退避理由を JSONL 用の識別子へ変換する。
    public static func fallbackReasonCode(for reason: PasteFallbackReason) -> String {
        switch reason {
        case .targetChanged:
            return "target_changed"
        case .modifiersTimeout:
            return "modifiers_timeout"
        case .clipboardOverwrittenBeforePaste:
            return "clipboard_overwritten_before_paste"
        case .pasteCommandFailed:
            return "paste_command_failed"
        case .clipboardWriteFailed:
            return "clipboard_write_failed"
        }
    }
}

/// 1回の音声入力セッションで収集する単調増加時刻と区間数。
struct SessionTiming {
    let sessionId: String
    let recordingStartedAt: Duration
    /// 停止操作を受けてマイクを止める直前の時刻（キーを離した瞬間そのものではない）、マイクを止め終えた時刻、エンジンへ`finish`を送った時刻。そこまで進んでいなければ `nil`。
    var releaseAt: Duration?
    var stopAt: Duration?
    var finishSentAt: Duration?
    var segmentCount: Int = 0
    /// 画面の文字認識にかかった秒数と読めた文字数。取得しなかった回は `nil` のまま。
    var screenTextS: Double?
    var screenTextChars: Int?

    /// 集めた時刻を区間ごとの秒数へ直し、記録1件にする。`releaseAt`、`stopAt`、`finishSentAt`のどれかが無ければ `nil`。
    func makeRecord(
        resultAt: Duration,
        pasteStartAt: Duration?,
        keystrokeSentAt: Duration?,
        pasteEndAt: Duration?,
        engineTotalLatencyS: Double?,
        pasteOutcome: PasteOutcome
    ) -> AppTimingRecord? {
        guard let releaseAt, let stopAt, let finishSentAt else {
            return nil
        }

        let pasteResult: TimingPasteResult
        let pasteFallbackReason: String?
        switch pasteOutcome {
        case .pasted, .insertedDirectly:
            pasteResult = .pasted
            pasteFallbackReason = nil
        case let .copiedFallback(reason):
            pasteResult = .copiedFallback
            pasteFallbackReason = AppTimingRecord.fallbackReasonCode(for: reason)
        case .skippedEmpty:
            pasteResult = .skippedEmpty
            pasteFallbackReason = nil
        }

        let resultToPasteStartS = pasteStartAt.map {
            AppTimingRecord.durationSeconds(from: resultAt, to: $0)
        }
        let pasteToKeystrokeS: Double?
        if let pasteStartAt, let keystrokeSentAt {
            pasteToKeystrokeS = AppTimingRecord.durationSeconds(from: pasteStartAt, to: keystrokeSentAt)
        } else {
            pasteToKeystrokeS = nil
        }
        let pasteS: Double?
        if let pasteStartAt, let pasteEndAt {
            pasteS = AppTimingRecord.durationSeconds(from: pasteStartAt, to: pasteEndAt)
        } else {
            pasteS = nil
        }
        let releaseToKeystrokeS = keystrokeSentAt.map {
            AppTimingRecord.durationSeconds(from: releaseAt, to: $0)
        }
        let sanitizedEngineLatency = engineTotalLatencyS.flatMap { $0.isFinite ? $0 : nil }

        return AppTimingRecord(
            timestamp: AppTimingRecord.iso8601Timestamp(),
            sessionId: sessionId,
            releaseToStopS: AppTimingRecord.durationSeconds(from: releaseAt, to: stopAt),
            stopToFinishSentS: AppTimingRecord.durationSeconds(from: stopAt, to: finishSentAt),
            finishSentToResultS: AppTimingRecord.durationSeconds(from: finishSentAt, to: resultAt),
            resultToPasteStartS: resultToPasteStartS,
            pasteToKeystrokeS: pasteToKeystrokeS,
            pasteS: pasteS,
            releaseToKeystrokeS: releaseToKeystrokeS,
            totalLatencyS: sanitizedEngineLatency,
            recordingDurationS: AppTimingRecord.durationSeconds(from: recordingStartedAt, to: releaseAt),
            segmentCount: segmentCount,
            pasteResult: pasteResult,
            pasteFallbackReason: pasteFallbackReason,
            screenTextS: screenTextS,
            screenTextChars: screenTextChars
        )
    }
}

/// 音声入力の所要時間内訳を永続化または観測する抽象インターフェース。
/// 実機では JSONL ファイルへ追記し、テストではインメモリ実装へ差し替える。
public protocol AppTimingRecording: Sendable {
    /// 1回分の計測結果を記録する。失敗しても呼び出し元の音声入力を止めない。
    func record(_ timing: AppTimingRecord)
}

/// 音声入力ごとの計測結果を権限 `0600` の JSONL ファイルへ1行ずつ追記する記録器。
public final class FileAppTimingRecorder: AppTimingRecording, Sendable {
    private static let logger = Logger(subsystem: "com.voiceime.app", category: "AppTimingRecorder")

    /// 既定の保存先（`~/Library/Application Support/VoiceIME/app-timings.jsonl`）。
    public static var defaultFileURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library", isDirectory: true)
            .appendingPathComponent("Application Support", isDirectory: true)
            .appendingPathComponent("VoiceIME", isDirectory: true)
            .appendingPathComponent("app-timings.jsonl", isDirectory: false)
    }

    /// 追記先の JSONL ファイル URL。
    public let fileURL: URL
    private let writeLock = OSAllocatedUnfairLock()

    /// 保存先ファイル URL を指定して記録器を初期化する。省略時は標準の Application Support 配下を使う。
    public init(fileURL: URL = FileAppTimingRecorder.defaultFileURL) {
        self.fileURL = fileURL
    }

    /// 計測結果を1行 JSON としてファイル末尾へ追記する。書き込み失敗時はログへ残すだけにとどめる。
    public func record(_ timing: AppTimingRecord) {
        do {
            try append(timing)
        } catch {
            Self.logger.error("処理時間ログの書き込みに失敗しました: \(error.localizedDescription, privacy: .public)")
        }
    }

    /// 1行分の UTF-8 JSON を権限 `0600` のファイルへ排他制御付きで追記する。
    func append(_ timing: AppTimingRecord) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes, .sortedKeys]
        var encoded = try encoder.encode(timing)
        encoded.append(0x0A) // '\n'
        let lineData = encoded

        try writeLock.withLock {
            let parentDir = fileURL.deletingLastPathComponent()
            try FileManager.default.createDirectory(
                at: parentDir,
                withIntermediateDirectories: true
            )

            // シンボリックリンク経由の意図しない上書きを防ぎつつ、本人専用の 0600 で追記用に開く。
            let fd = fileURL.path.withCString { pathPtr in
                Darwin.open(pathPtr, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, mode_t(0o600))
            }
            guard fd >= 0 else {
                throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
            }
            defer {
                _ = Darwin.close(fd)
            }

            if Darwin.fchmod(fd, mode_t(0o600)) != 0 {
                throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
            }

            try lineData.withUnsafeBytes { rawBuffer in
                guard let base = rawBuffer.baseAddress else { return }
                var offset = 0
                let total = rawBuffer.count
                while offset < total {
                    let written = Darwin.write(fd, base.advanced(by: offset), total - offset)
                    if written < 0 {
                        if errno == EINTR {
                            continue
                        }
                        throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
                    }
                    if written == 0 {
                        throw POSIXError(.EIO)
                    }
                    offset += written
                }
            }
        }
    }
}
