import Foundation

/// 認識エンジンの整形モード。
public enum FormatMode: String, Codable, Sendable, Equatable {
    /// ASR出力を整形LLMで整形した結果を返す。
    case formatted
    /// 整形を行わずASR出力をそのまま返す。
    case raw
}

/// 録音開始時点の前面アプリ情報。`start`メッセージでエンジンへ渡す。
public struct TargetAppInfo: Codable, Sendable, Equatable {
    public let bundleId: String
    public let name: String

    enum CodingKeys: String, CodingKey {
        case bundleId = "bundle_id"
        case name
    }

    public init(bundleId: String, name: String) {
        self.bundleId = bundleId
        self.name = name
    }
}

/// `start` メッセージに載せる画面テキスト（`screen_text`）の整形と上限管理を一元化するヘルパー。
public enum EngineScreenText {
    /// `docs/engine-protocol.md` で定められた `screen_text` の最大文字数。
    public static let maxLength = 4_000

    /// OCRで得た行一覧から空行を除いて改行でつなぎ、最大文字数までに切り詰める。
    /// 有効な文字が残らない場合は `nil` を返す。
    public static func format(lines: [String], maxLength: Int = maxLength) -> String? {
        guard maxLength > 0 else { return nil }
        let nonEmptyLines = lines
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        guard !nonEmptyLines.isEmpty else { return nil }
        return truncateAndClean(nonEmptyLines.joined(separator: "\n"), maxLength: maxLength)
    }

    /// 送信直前の `screen_text` を正規化する。空または空白のみなら `nil` を返し、上限超過分は切り詰める。
    public static func normalize(_ text: String?, maxLength: Int = maxLength) -> String? {
        guard maxLength > 0, let text else { return nil }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        return truncateAndClean(trimmed, maxLength: maxLength)
    }

    private static func truncateAndClean(_ text: String, maxLength: Int) -> String? {
        let truncated = text.count <= maxLength ? text : String(text.prefix(maxLength))
        let cleaned = truncated.trimmingCharacters(in: .whitespacesAndNewlines)
        return cleaned.isEmpty ? nil : cleaned
    }
}

/// ユーザー辞書の1語（表記と読み）。訂正の確定で辞書へ足す語と、エンジンが足した語の両方に使う。
public struct GlossaryEntry: Codable, Sendable, Equatable {
    public let surface: String
    /// カタカナ（`ァ`〜`ヺ`と`ー`）だけの読み。空配列も許す。
    public let readings: [String]

    public init(surface: String, readings: [String]) {
        self.surface = surface
        self.readings = readings
    }
}

/// 訂正の下書きに対してエンジンが返す辞書の追加候補。
public struct CorrectionSuggestion: Codable, Sendable, Equatable {
    public let surface: String
    public let readings: [String]
    /// すでに辞書にある語か。辞書にある語は追加欄に出さない。
    public let inGlossary: Bool

    enum CodingKeys: String, CodingKey {
        case surface
        case readings
        case inGlossary = "in_glossary"
    }

    public init(surface: String, readings: [String], inGlossary: Bool) {
        self.surface = surface
        self.readings = readings
        self.inGlossary = inGlossary
    }

    /// 欠けた項目は空の値として読み、候補の表示を止めない。
    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        surface = try container.decode(String.self, forKey: .surface)
        readings = try container.decodeIfPresent([String].self, forKey: .readings) ?? []
        inGlossary = try container.decodeIfPresent(Bool.self, forKey: .inGlossary) ?? false
    }
}

/// アプリから認識エンジンへ標準入力で送る1行JSONメッセージ。
public enum EngineCommand: Sendable, Equatable {
    /// 復帰時に、録音を伴わず認識・整形モデルの読み戻しを求める。
    case prewarm
    case start(sessionId: String, app: TargetAppInfo, screenText: String? = nil)
    case segment(sessionId: String, seq: Int, wavPath: String)
    /// 発話後の短い無音時点で開いている区間の認識を先に始めるための推測要求。
    case speculate(sessionId: String, seq: Int, wavPath: String)
    case finish(sessionId: String, mode: FormatMode)
    case cancel(sessionId: String)
    /// 直前の発話を直している途中の文を送り、辞書の追加候補を求める。応答は同じ`request_id`で返る。
    case correctionDraft(requestId: String, sessionId: String, correctedText: String)
    /// 直前の発話の訂正を確定し、記録と辞書への追加を求める。
    case correctionCommit(
        requestId: String,
        sessionId: String,
        correctedText: String,
        glossaryAdditions: [GlossaryEntry],
        /// 元の欄の置き換えの結果と状況。記録の`replacement`欄に保存される。
        replacement: QuickFixReplacementReport? = nil
    )
    case shutdown
}

extension EngineCommand: Encodable {
    private enum CodingKeys: String, CodingKey {
        case type
        case sessionId = "session_id"
        case app
        case screenText = "screen_text"
        case seq
        case wavPath = "wav_path"
        case mode
        case requestId = "request_id"
        case correctedText = "corrected_text"
        case glossaryAdditions = "glossary_additions"
        case replacement
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        switch self {
        case .prewarm:
            try container.encode("prewarm", forKey: .type)
        case let .start(sessionId, app, screenText):
            try container.encode("start", forKey: .type)
            try container.encode(sessionId, forKey: .sessionId)
            try container.encode(app, forKey: .app)
            if let normalizedScreenText = EngineScreenText.normalize(screenText) {
                try container.encode(normalizedScreenText, forKey: .screenText)
            }
        case let .segment(sessionId, seq, wavPath):
            try container.encode("segment", forKey: .type)
            try container.encode(sessionId, forKey: .sessionId)
            try container.encode(seq, forKey: .seq)
            try container.encode(wavPath, forKey: .wavPath)
        case let .speculate(sessionId, seq, wavPath):
            try container.encode("speculate", forKey: .type)
            try container.encode(sessionId, forKey: .sessionId)
            try container.encode(seq, forKey: .seq)
            try container.encode(wavPath, forKey: .wavPath)
        case let .finish(sessionId, mode):
            try container.encode("finish", forKey: .type)
            try container.encode(sessionId, forKey: .sessionId)
            try container.encode(mode, forKey: .mode)
        case let .cancel(sessionId):
            try container.encode("cancel", forKey: .type)
            try container.encode(sessionId, forKey: .sessionId)
        case let .correctionDraft(requestId, sessionId, correctedText):
            try container.encode("correction_draft", forKey: .type)
            try container.encode(requestId, forKey: .requestId)
            try container.encode(sessionId, forKey: .sessionId)
            try container.encode(correctedText, forKey: .correctedText)
        case let .correctionCommit(requestId, sessionId, correctedText, glossaryAdditions, replacement):
            try container.encode("correction_commit", forKey: .type)
            try container.encode(requestId, forKey: .requestId)
            try container.encode(sessionId, forKey: .sessionId)
            try container.encode(correctedText, forKey: .correctedText)
            try container.encode(glossaryAdditions, forKey: .glossaryAdditions)
            try container.encodeIfPresent(replacement, forKey: .replacement)
        case .shutdown:
            try container.encode("shutdown", forKey: .type)
        }
    }
}

/// エンジン起動完了通知（`ready`）の内容。
public struct EngineReadyEvent: Codable, Sendable, Equatable {
    public let asr: String?
    public let formatter: String?
    public let supportsPrewarm: Bool?

    private enum CodingKeys: String, CodingKey {
        case asr
        case formatter
        case supportsPrewarm = "supports_prewarm"
    }

    public init(asr: String? = nil, formatter: String? = nil, supportsPrewarm: Bool? = nil) {
        self.asr = asr
        self.formatter = formatter
        self.supportsPrewarm = supportsPrewarm
    }
}

/// 区間ごとの途中認識結果（`partial`）の内容。
public struct EnginePartialEvent: Codable, Sendable, Equatable {
    public let sessionId: String
    public let seq: Int
    public let text: String

    enum CodingKeys: String, CodingKey {
        case sessionId = "session_id"
        case seq
        case text
    }

    public init(sessionId: String, seq: Int, text: String) {
        self.sessionId = sessionId
        self.seq = seq
        self.text = text
    }
}

/// `finish`に対する最終結果（`result`）の内容。
public struct EngineResultEvent: Codable, Sendable, Equatable {
    public let sessionId: String
    public let rawText: String?
    public let text: String
    public let formatOk: Bool
    public let asrLatencyS: Double?
    public let formatLatencyS: Double?
    public let totalLatencyS: Double?

    enum CodingKeys: String, CodingKey {
        case sessionId = "session_id"
        case rawText = "raw_text"
        case text
        case formatOk = "format_ok"
        case asrLatencyS = "asr_latency_s"
        case formatLatencyS = "format_latency_s"
        case totalLatencyS = "total_latency_s"
    }

    public init(
        sessionId: String,
        rawText: String?,
        text: String,
        formatOk: Bool,
        asrLatencyS: Double? = nil,
        formatLatencyS: Double? = nil,
        totalLatencyS: Double? = nil
    ) {
        self.sessionId = sessionId
        self.rawText = rawText
        self.text = text
        self.formatOk = formatOk
        self.asrLatencyS = asrLatencyS
        self.formatLatencyS = formatLatencyS
        self.totalLatencyS = totalLatencyS
    }
}

/// エンジンからのエラー通知（`error`）の内容。`rawText`がある場合はフォールバック貼り付けに使う。
/// `requestId`がある場合は訂正の命令に対するエラーで、録音中のセッションには影響させない。
public struct EngineErrorEvent: Codable, Sendable, Equatable {
    public let sessionId: String?
    public let message: String
    public let rawText: String?
    public let requestId: String?

    enum CodingKeys: String, CodingKey {
        case sessionId = "session_id"
        case message
        case rawText = "raw_text"
        case requestId = "request_id"
    }

    public init(sessionId: String?, message: String, rawText: String? = nil, requestId: String? = nil) {
        self.sessionId = sessionId
        self.message = message
        self.rawText = rawText
        self.requestId = requestId
    }
}

/// `correction_draft`に対する応答。直している途中の文から作った辞書の追加候補を持つ。
public struct EngineCorrectionDraftEvent: Codable, Sendable, Equatable {
    public let requestId: String
    public let sessionId: String
    public let suggestions: [CorrectionSuggestion]

    enum CodingKeys: String, CodingKey {
        case requestId = "request_id"
        case sessionId = "session_id"
        case suggestions
    }

    public init(requestId: String, sessionId: String, suggestions: [CorrectionSuggestion]) {
        self.requestId = requestId
        self.sessionId = sessionId
        self.suggestions = suggestions
    }

    /// 候補が欠けていれば候補なしとして読む。
    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        requestId = try container.decode(String.self, forKey: .requestId)
        sessionId = try container.decode(String.self, forKey: .sessionId)
        suggestions = try container.decodeIfPresent([CorrectionSuggestion].self, forKey: .suggestions) ?? []
    }
}

/// `correction_commit`に対する応答。記録と音声の保存先、辞書に足した語を持つ。
public struct EngineCorrectionSavedEvent: Codable, Sendable, Equatable {
    public let requestId: String
    public let sessionId: String
    public let recordPath: String?
    /// 音声を保存できなかった場合は`nil`。記録そのものは保存されている。
    public let audioPath: String?
    public let glossaryAdded: [GlossaryEntry]
    /// 辞書に足した語があり、読み込み直しに成功した場合だけ`true`。
    public let glossaryReloaded: Bool

    enum CodingKeys: String, CodingKey {
        case requestId = "request_id"
        case sessionId = "session_id"
        case recordPath = "record_path"
        case audioPath = "audio_path"
        case glossaryAdded = "glossary_added"
        case glossaryReloaded = "glossary_reloaded"
    }

    public init(
        requestId: String,
        sessionId: String,
        recordPath: String?,
        audioPath: String?,
        glossaryAdded: [GlossaryEntry],
        glossaryReloaded: Bool
    ) {
        self.requestId = requestId
        self.sessionId = sessionId
        self.recordPath = recordPath
        self.audioPath = audioPath
        self.glossaryAdded = glossaryAdded
        self.glossaryReloaded = glossaryReloaded
    }

    /// 任意の項目が欠けていても、保存できたことは受け取れるようにする。
    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        requestId = try container.decode(String.self, forKey: .requestId)
        sessionId = try container.decode(String.self, forKey: .sessionId)
        recordPath = try container.decodeIfPresent(String.self, forKey: .recordPath)
        audioPath = try container.decodeIfPresent(String.self, forKey: .audioPath)
        glossaryAdded = try container.decodeIfPresent([GlossaryEntry].self, forKey: .glossaryAdded) ?? []
        glossaryReloaded = try container.decodeIfPresent(Bool.self, forKey: .glossaryReloaded) ?? false
    }
}

/// 認識エンジンから標準出力で受け取る1行JSONメッセージ。
public enum EngineEvent: Sendable, Equatable {
    case ready(EngineReadyEvent)
    case partial(EnginePartialEvent)
    case result(EngineResultEvent)
    case error(EngineErrorEvent)
    case correctionDraft(EngineCorrectionDraftEvent)
    case correctionSaved(EngineCorrectionSavedEvent)
}

/// プロトコルJSONのデコード失敗理由。
public enum EngineProtocolError: Error, LocalizedError, Equatable, Sendable {
    case unknownEventType(String)
    case invalidUTF8

    public var errorDescription: String? {
        switch self {
        case let .unknownEventType(type):
            return "未知のエンジンイベント種別です: \(type)"
        case .invalidUTF8:
            return "エンジンメッセージのUTF-8変換に失敗しました。"
        }
    }
}

extension EngineEvent: Decodable {
    private enum TypeCodingKeys: String, CodingKey {
        case type
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: TypeCodingKeys.self)
        let type = try container.decode(String.self, forKey: .type)
        switch type {
        case "ready":
            self = .ready(try EngineReadyEvent(from: decoder))
        case "partial":
            self = .partial(try EnginePartialEvent(from: decoder))
        case "result":
            self = .result(try EngineResultEvent(from: decoder))
        case "error":
            self = .error(try EngineErrorEvent(from: decoder))
        case "correction_draft":
            self = .correctionDraft(try EngineCorrectionDraftEvent(from: decoder))
        case "correction_saved":
            self = .correctionSaved(try EngineCorrectionSavedEvent(from: decoder))
        default:
            throw EngineProtocolError.unknownEventType(type)
        }
    }
}

/// JSONLメッセージのエンコード・デコードを一元化するヘルパー。
public enum EngineProtocolCodec {
    /// コマンドを末尾改行付きの1行UTF-8 JSONへ変換する。
    public static func encodeLine(_ command: EngineCommand) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes, .sortedKeys]
        var data = try encoder.encode(command)
        data.append(0x0A) // '\n'
        return data
    }

    /// 1行分のUTF-8 JSONデータを`EngineEvent`へ変換する。
    public static func decodeLine(_ data: Data) throws -> EngineEvent {
        let decoder = JSONDecoder()
        return try decoder.decode(EngineEvent.self, from: data)
    }
}
