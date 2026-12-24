import Foundation
import os

/// 最後に`result`を受け取った発話。訂正の小窓の対象で、エンジンが保持する「直前の発話」と対応する。
struct LastUtterance {
    let sessionId: String
    /// 欄へ入れた文（句読点の形をそろえた後）。訂正を確定して欄を置き換えた後は、直した文に更新する。
    var pastedText: String
    /// 録音開始時に記録した貼り付けの宛先。
    let target: PasteTarget?
    /// 貼り付けの結果。貼り付けが終わるまでは `nil`。
    var pasteOutcome: PasteOutcome?
    /// エンジンが訂正の音声を保存できるよう、次の発話の結果を受け取るまで消さずに残す一時WAV。
    let wavFiles: [URL]
}

/// 開いている訂正の小窓の対象と、下書きの送信状態。
private struct QuickFixSession {
    let sessionId: String
    let originalText: String
    /// 元の欄へ入れられていた場合だけ宛先を持つ。`nil` なら確定時に必ずクリップボードへ回す。
    let insertedTarget: PasteTarget?
    /// 編集が止まるのを待ってから下書きを送るための待ち。
    var draftTask: Task<Void, Never>?
    /// 最後に送った下書きの`request_id`。古い下書きへの応答で欄を書き換えないために使う。
    var latestDraftRequestId: String?
}

/// 直前の結果を訂正する小窓の進行を受け持つ。下書きと確定をエンジンへ送り、元の欄を直した文へ置き換える。
/// 録音の状態は持たず、録音中に開かない判断は`AppCoordinator`が行う。
@MainActor
final class QuickFixController {
    private static let logger = Logger(subsystem: "com.voiceime.app", category: "QuickFixController")

    /// 置き換えの結果を録音表示の帯へ出すための呼び先。
    var onOverlayEvent: ((OverlayEvent) -> Void)?
    /// 録音表示がオンかを返す。オフなら置き換えの結果を通知で知らせる。
    var isOverlayEnabledProvider: (() -> Bool)?

    private let engineClient: EngineClient
    private let pasteController: PasteController
    private let presenter: QuickFixPresenting
    /// 編集が止まってから下書きを送るまでの間。
    private let draftDelay: Duration
    /// 小窓が閉じてから元の欄へフォーカスが戻るのを待つ時間。
    private let refocusDelay: Duration
    /// 題名と本文を受け取り、通知を出す。
    private let notify: (String, String) -> Void

    /// 次に小窓を開いたときの訂正の対象。
    private var lastUtterance: LastUtterance?
    /// 開いている小窓の対象。閉じている間は `nil`。
    private var activeSession: QuickFixSession?
    private var requestCounter = 0
    /// 保存の応答を待っている`correction_commit`の`request_id`。保存に失敗したときだけ理由を知らせる。
    private var pendingCommitIds: Set<String> = []

    init(
        engineClient: EngineClient,
        pasteController: PasteController,
        presenter: QuickFixPresenting,
        draftDelay: Duration,
        refocusDelay: Duration,
        notify: @escaping (String, String) -> Void
    ) {
        self.engineClient = engineClient
        self.pasteController = pasteController
        self.presenter = presenter
        self.draftDelay = draftDelay
        self.refocusDelay = refocusDelay
        self.notify = notify
    }

    /// 小窓を開いているか。開いている間は`AppCoordinator`が新しい録音を始めない。
    var isPresenting: Bool { presenter.isPresenting }

    /// アプリの停止時に、送る前の下書きを取り消して小窓を閉じる。
    func close() {
        endQuickFixSession()
        presenter.dismiss()
    }

    /// 直前の結果を訂正する小窓を開く。すでに開いていれば何もしない。直前の結果が無ければ通知だけ出す。
    func open() {
        guard !presenter.isPresenting else {
            return
        }
        guard let last = lastUtterance, !last.pastedText.isEmpty else {
            notify("VoiceIME", "訂正できる直前の結果がありません。")
            return
        }
        let insertedTarget: PasteTarget?
        switch last.pasteOutcome {
        case .pasted?, .insertedDirectly?:
            insertedTarget = last.target
        case .copiedFallback?, .skippedEmpty?, nil:
            insertedTarget = nil
        }
        activeSession = QuickFixSession(
            sessionId: last.sessionId,
            originalText: last.pastedText,
            insertedTarget: insertedTarget
        )
        presenter.present(
            originalText: last.pastedText,
            handlers: QuickFixPanelHandlers(
                onTextChange: { [weak self] text in self?.scheduleCorrectionDraft(text) },
                onCommit: { [weak self] submission in self?.commitQuickFix(submission) },
                onCancel: { [weak self] in self?.endQuickFixSession() }
            )
        )
    }

    /// 編集が `draftDelay` だけ止まったら、辞書の追加候補を求める下書きを送る。直す前と同じ文なら送らない。
    private func scheduleCorrectionDraft(_ text: String) {
        guard var session = activeSession else { return }
        session.draftTask?.cancel()
        session.draftTask = nil
        session.latestDraftRequestId = nil
        guard text != session.originalText,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            activeSession = session
            presenter.showSuggestions([])
            return
        }
        let delay = draftDelay
        session.draftTask = Task { [weak self] in
            if delay > .zero {
                try? await Task.sleep(for: delay)
            }
            guard let self, !Task.isCancelled else { return }
            self.sendCorrectionDraft(text)
        }
        activeSession = session
    }

    /// 下書きを送り、応答を受け付ける`request_id`を覚える。送れなければ候補なしのままにする。
    private func sendCorrectionDraft(_ text: String) {
        guard var session = activeSession else { return }
        let requestId = nextQuickFixRequestId()
        do {
            try engineClient.send(.correctionDraft(
                requestId: requestId,
                sessionId: session.sessionId,
                correctedText: text
            ))
            session.latestDraftRequestId = requestId
        } catch {
            Self.logger.notice("訂正の下書きを送れませんでした: \(error.localizedDescription, privacy: .public)")
        }
        session.draftTask = nil
        activeSession = session
    }

    /// 確定した訂正をエンジンへ送り、保存の成否に関わらず元の欄の置き換えを試す。文が変わっていなければ何もしない。
    private func commitQuickFix(_ submission: QuickFixSubmission) {
        guard let session = activeSession else { return }
        endQuickFixSession()
        guard submission.correctedText != session.originalText else { return }

        let pasteOutcome = lastUtterance?.sessionId == session.sessionId ? lastUtterance?.pasteOutcome : nil
        if lastUtterance?.sessionId == session.sessionId {
            // もう一度開いたときは直した文を出し、欄の照合も直した文で行う。
            lastUtterance?.pastedText = submission.correctedText
        }

        // 置き換えを先に行い、その結果と状況を訂正の記録と一緒に保存してもらう。
        Task { [weak self] in
            guard let self else { return }
            // 小窓が閉じて元の欄へフォーカスが戻るのを少し待つ。
            if self.refocusDelay > .zero {
                try? await Task.sleep(for: self.refocusDelay)
            }
            var report = await self.pasteController.replaceLastInsertion(
                pastedText: session.originalText,
                correctedText: submission.correctedText,
                insertedTarget: session.insertedTarget
            )
            report.pasteOutcome = pasteOutcome.map(Self.pasteOutcomeCode)
            let requestId = self.nextQuickFixRequestId()
            do {
                try self.engineClient.send(.correctionCommit(
                    requestId: requestId,
                    sessionId: session.sessionId,
                    correctedText: submission.correctedText,
                    glossaryAdditions: submission.glossaryAdditions,
                    replacement: report
                ))
                self.pendingCommitIds.insert(requestId)
            } catch {
                self.notify(
                    "VoiceIME エラー",
                    "訂正を記録できませんでした: \(error.localizedDescription)"
                )
            }
            self.reportQuickFixReplacement(report.outcome)
        }
    }

    /// 記録に書く、元の結果を貼った方法の英字の識別子。
    private static func pasteOutcomeCode(_ outcome: PasteOutcome) -> String {
        switch outcome {
        case .skippedEmpty: return "skipped_empty"
        case .pasted: return "pasted"
        case .insertedDirectly: return "inserted_directly"
        case let .copiedFallback(reason): return "copied_fallback:\(reason)"
        }
    }

    /// 置き換えの結果を録音表示の帯で短く知らせる。表示をオフにしている場合は通知で知らせる。
    private func reportQuickFixReplacement(_ outcome: QuickFixReplacementOutcome) {
        let message: String
        switch outcome {
        case .replaced:
            message = "Replaced"
        case let .copiedToClipboard(reason):
            // 置き換えられなかった理由は開発用なので表示せず、訂正の記録（`replacement`）とログにだけ残す。
            message = "Copied"
            Self.logger.notice("訂正を置き換えずにクリップボードへ回しました: \(reason.shortDescription, privacy: .public)")
        case .clipboardWriteFailed:
            onOverlayEvent?(.errorOccurred(message: "Copy failed"))
            notify("VoiceIME エラー", "訂正した文をクリップボードへ書き込めませんでした。")
            return
        }
        onOverlayEvent?(.noticeShown(message: message))
        if isOverlayEnabledProvider?() == false {
            notify("VoiceIME", message)
        }
    }

    /// 小窓を閉じたときに、送る前の下書きを取り消して対象を忘れる。
    private func endQuickFixSession() {
        activeSession?.draftTask?.cancel()
        activeSession = nil
    }

    /// 訂正の命令に付ける一意の`request_id`を作る。
    private func nextQuickFixRequestId() -> String {
        requestCounter += 1
        return String(format: "q-%04d", requestCounter)
    }

    /// 最後に送った下書きへの応答だけを、開いている小窓の辞書の欄へ反映する。
    func handleDraft(_ event: EngineCorrectionDraftEvent) {
        guard let session = activeSession,
              session.latestDraftRequestId == event.requestId,
              presenter.isPresenting else {
            return
        }
        presenter.showSuggestions(event.suggestions)
    }

    /// 保存の応答を受ける。辞書に足した語を読み込み直せなかった場合だけ知らせる。
    func handleSaved(_ event: EngineCorrectionSavedEvent) {
        guard pendingCommitIds.remove(event.requestId) != nil else { return }
        Self.logger.notice("訂正を記録しました: \(event.recordPath ?? "", privacy: .public)")
        if !event.glossaryAdded.isEmpty && !event.glossaryReloaded {
            notify(
                "VoiceIME",
                "辞書に追加しましたが、読み込み直しに失敗しました。次にエンジンを起動したときから使われます。"
            )
        }
    }

    /// 訂正の命令へのエラーを受ける。確定の保存に失敗した場合だけ理由を通知し、録音中のセッションには触れない。
    func handleError(_ event: EngineErrorEvent, requestId: String) {
        if pendingCommitIds.remove(requestId) != nil {
            notify("VoiceIME エラー", "訂正を保存できませんでした: \(event.message)")
        } else {
            Self.logger.notice("訂正の下書きにエラーが返りました: \(event.message, privacy: .public)")
        }
    }

    /// 次の訂正の対象にする発話を覚える。先に`takeLastUtteranceFiles`で前の発話を手放してから呼ぶ。
    func rememberLastUtterance(_ utterance: LastUtterance) {
        lastUtterance = utterance
    }

    /// 直前の発話を手放し、残しておいた一時WAVを返す。削除は一時ファイルを管理する呼び出し側が行う。
    func takeLastUtteranceFiles() -> [URL] {
        guard let last = lastUtterance else { return [] }
        lastUtterance = nil
        return last.wavFiles
    }

    /// 貼り付けの結果を直前の発話へ記録する。置き換えてよいかの判断に使う。
    func recordPasteOutcome(_ outcome: PasteOutcome, sessionId: String) {
        guard lastUtterance?.sessionId == sessionId else { return }
        lastUtterance?.pasteOutcome = outcome
    }
}
