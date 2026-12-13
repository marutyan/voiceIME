import AppKit
import Foundation
import os

/// メニューバーアイコンが表す4つの状態。
public enum AppIconState: Sendable, Equatable {
    case idle
    case recording
    case processing
    case error
}

/// メニューに表示する「画面の文字を使う」機能の現在状態。
public enum ScreenTextStatus: Sendable, Equatable {
    /// オンかつ画面収録の権限が許可されている。
    case enabled
    /// ユーザーがメニューでオフにしている。
    case disabled
    /// 機能はオンだが、画面収録の権限が無い。
    case permissionMissing

    /// 状態の短い日本語表記。
    public var displayName: String {
        switch self {
        case .enabled:
            return "オン"
        case .disabled:
            return "オフ"
        case .permissionMissing:
            return "権限なし"
        }
    }

    /// メニュー項目へ表示するタイトル。
    public var menuTitle: String {
        "画面の文字を使う（\(displayName)）"
    }
}

/// メニューバー表示とオーバーレイへ渡す現在のアプリ状態スナップショット。
public struct AppUIState: Sendable, Equatable {
    public let iconState: AppIconState
    public let statusText: String
    public let hotkeyMode: HotkeyMode
    public let screenTextStatus: ScreenTextStatus
    public let isOverlayEnabled: Bool
    public let overlayState: OverlayState
    public let lastResultText: String?

    public init(
        iconState: AppIconState,
        statusText: String,
        hotkeyMode: HotkeyMode,
        screenTextStatus: ScreenTextStatus = .disabled,
        isOverlayEnabled: Bool = true,
        overlayState: OverlayState = .hidden,
        lastResultText: String?
    ) {
        self.iconState = iconState
        self.statusText = statusText
        self.hotkeyMode = hotkeyMode
        self.screenTextStatus = screenTextStatus
        self.isOverlayEnabled = isOverlayEnabled
        self.overlayState = overlayState
        self.lastResultText = lastResultText
    }
}

/// 音声パイプラインからメインアクターへ厳密なFIFO順で届けるイベント。
private enum AudioPipelineEvent: Sendable {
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
private final class RecordingPipeline: @unchecked Sendable {
    let sessionId: String
    let tempDirectory: URL
    let speculationEnabled: Bool
    var segmenter: AudioSegmenter
    var nextSeq: Int = 0
    var speculationCounter: Int = 0
    var wavFiles: [URL] = []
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

    func writeSegment(_ segment: AudioSegment) throws -> (seq: Int, url: URL) {
        let seq = nextSeq
        nextSeq += 1
        let filename = "\(sessionId)-\(seq).wav"
        let url = tempDirectory.appendingPathComponent(filename)
        try WavWriter.write(samples: segment.samples, to: url)
        wavFiles.append(url)
        return (seq, url)
    }

    /// 開いている現在区間（`nextSeq`）の推測用WAVを一時ディレクトリへ書き出し、削除対象へ登録する。
    func writeSpeculation(_ segment: AudioSegment) throws -> (seq: Int, url: URL) {
        let seq = nextSeq
        speculationCounter += 1
        let filename = "\(sessionId)-\(seq)-spec-\(speculationCounter).wav"
        let url = tempDirectory.appendingPathComponent(filename)
        try WavWriter.write(samples: segment.samples, to: url)
        wavFiles.append(url)
        return (seq, url)
    }
}

/// 録音・区間分割・認識エンジン通信・宛先照合付き貼り付け・状態表示を統合する司令塔。
@MainActor
public final class AppCoordinator {
    private nonisolated static let logger = Logger(subsystem: "com.voiceime.app", category: "AppCoordinator")
    public static let overlayEnabledDefaultsKey = "VoiceIME.OverlayEnabled"
    /// 録音開始時の前面ウィンドウ撮影・文字認識の既定タイムアウト。これを超えたら `screen_text` なしで `start` を送る。
    /// 撮影と精度優先の文字認識は合わせて約0.7〜0.9秒かかり、300msや1秒では毎回時間切れで画面の文字が空だった（2026-12-05）。
    /// 録音は押した瞬間から進むので、待つのは`start`の送信だけで、発話が1.5秒より短いときに限り結果が遅れうる。
    public static let defaultScreenTextTimeout: Duration = .milliseconds(1500)

    /// 録音から結果受信までの1セッションの進行状態。
    private enum SessionState {
        case idle
        case recording(sessionId: String, target: PasteTarget?, pipeline: RecordingPipeline)
        case finishing(sessionId: String, target: PasteTarget?)
        case awaitingResult(sessionId: String, target: PasteTarget?)

        var isRecording: Bool {
            if case .recording = self { return true }
            return false
        }

        var isBusy: Bool {
            if case .idle = self { return false }
            return true
        }
    }

    /// 画面文字読み取り完了または時間切れまで `start` 送信を保留し、後続コマンドの順序を守るための状態。
    private struct PendingStartState {
        let sessionId: String
        let task: Task<Void, Never>
        var queuedCommands: [EngineCommand] = []
    }

    /// 最後に`result`を受け取った発話。訂正の小窓の対象で、エンジンが保持する「直前の発話」と対応する。
    private struct LastUtterance {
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

    /// 1回の音声入力セッションで収集する単調増加時刻と区間数。
    private struct SessionTiming {
        let sessionId: String
        let recordingStartedAt: Duration
        var releaseAt: Duration?
        var stopAt: Duration?
        var finishSentAt: Duration?
        var segmentCount: Int = 0
        /// 画面の文字認識にかかった秒数と読めた文字数。取得しなかった回は `nil` のまま。
        var screenTextS: Double?
        var screenTextChars: Int?
    }

    public private(set) var uiState: AppUIState {
        didSet {
            if uiState != oldValue {
                onUIStateChange?(uiState)
            }
        }
    }

    /// メニューの「画面の文字を使う」設定値（既定はオン）。
    public let isScreenTextEnabled: Bool

    /// メニューの「録音中の表示」設定値（既定はオン）。
    public var isOverlayEnabled: Bool {
        overlayStateMachine.isEnabled
    }

    public var onUIStateChange: ((AppUIState) -> Void)?
    /// 録音中の正規化音量レベル（0.0〜1.0）の変化通知。メニューバー再描画と分離して波形のみ高頻度更新する。
    public var onAudioLevelChange: ((Float) -> Void)?

    private let engineClient: EngineClient
    private let audioRecorder: AudioRecorderProtocol
    private let hotkeyMonitor: HotkeyMonitoring
    private let pasteController: PasteController
    private let permissionChecker: PermissionChecking
    private let notifier: UserNotifying
    private let screenTextReader: ScreenTextReading
    private let timingRecorder: AppTimingRecording
    private let clock: MonotonicClocking
    private let screenTextTimeout: Duration
    private let segmenterConfig: SegmenterConfig
    private let speculationEnabled: Bool
    private let tempDirectory: URL
    private let userDefaults: UserDefaults?
    private let repastePreDelay: Duration
    private let doneAutoHideDelay: Duration
    private let errorAutoHideDelay: Duration

    private let audioQueue = DispatchQueue(label: "com.voiceime.app.audio-pipeline")
    private let pipelineContinuation: AsyncStream<AudioPipelineEvent>.Continuation
    private var pipelineConsumerTask: Task<Void, Never>?

    private var sessionCounter: Int = 0
    private var sessionState: SessionState = .idle
    private var activeSessionTiming: SessionTiming?
    private var pendingStart: PendingStartState?
    /// キャンセルや異常終了後に遅れて到着したWAVを漏れなく消せるようセッション単位で追跡する。
    private var trackedWavFiles: [String: [URL]] = [:]
    private var hotkeyStarted = false
    private var permissionRetryTask: Task<Void, Never>?
    private var startupPermissionTask: Task<Void, Never>?
    private var wakeObservers: [NSObjectProtocol] = []
    private var overlayStateMachine: OverlayStateMachine
    private var overlayAutoHideTask: Task<Void, Never>?
    private let quickFixPresenter: QuickFixPresenting
    /// 訂正の小窓で編集が止まってから下書きを送るまでの間。
    private let quickFixDraftDelay: Duration
    private var lastUtterance: LastUtterance?
    private var quickFixSession: QuickFixSession?
    private var quickFixRequestCounter = 0
    /// 保存の応答を待っている`correction_commit`の`request_id`。保存に失敗したときだけ理由を知らせる。
    private var pendingCorrectionCommitIds: Set<String> = []

    public init(
        engineClient: EngineClient,
        audioRecorder: AudioRecorderProtocol = MicrophoneAudioRecorder(),
        hotkeyMonitor: HotkeyMonitoring = CGEventTapHotkeyMonitor(),
        pasteController: PasteController = PasteController(punctuationStyle: { PunctuationStyle.systemSetting() }),
        permissionChecker: PermissionChecking = SystemPermissionChecker(),
        notifier: UserNotifying = SystemUserNotifier(),
        screenTextReader: ScreenTextReading = ScreenTextReader(),
        timingRecorder: AppTimingRecording = FileAppTimingRecorder(),
        clock: MonotonicClocking = ContinuousMonotonicClock(),
        segmenterConfig: SegmenterConfig = .default,
        speculationEnabled: Bool = true,
        tempDirectory: URL? = nil,
        userDefaults: UserDefaults? = .standard,
        initialHotkeyMode: HotkeyMode? = nil,
        initialScreenTextEnabled: Bool? = nil,
        initialOverlayEnabled: Bool? = nil,
        screenTextTimeout: Duration = AppCoordinator.defaultScreenTextTimeout,
        repastePreDelay: Duration = .milliseconds(100),
        doneAutoHideDelay: Duration = OverlayMetrics.doneAutoHideDelay,
        errorAutoHideDelay: Duration = OverlayMetrics.errorAutoHideDelay,
        quickFixPresenter: QuickFixPresenting = QuickFixPanelController(),
        quickFixDraftDelay: Duration = .milliseconds(300)
    ) {
        self.engineClient = engineClient
        self.audioRecorder = audioRecorder
        self.hotkeyMonitor = hotkeyMonitor
        self.pasteController = pasteController
        self.permissionChecker = permissionChecker
        self.notifier = notifier
        self.screenTextReader = screenTextReader
        self.timingRecorder = timingRecorder
        self.clock = clock
        self.screenTextTimeout = screenTextTimeout
        self.segmenterConfig = segmenterConfig
        self.speculationEnabled = speculationEnabled
        self.tempDirectory = tempDirectory
            ?? FileManager.default.temporaryDirectory.appendingPathComponent("voiceime", isDirectory: true)
        self.userDefaults = userDefaults
        self.repastePreDelay = repastePreDelay
        self.doneAutoHideDelay = doneAutoHideDelay
        self.errorAutoHideDelay = errorAutoHideDelay
        self.quickFixPresenter = quickFixPresenter
        self.quickFixDraftDelay = quickFixDraftDelay

        let (stream, continuation) = AsyncStream<AudioPipelineEvent>.makeStream()
        self.pipelineContinuation = continuation

        // 起動キーはControl + Optionを押している間の録音に固定する（本人の決定、2026-12-05）。引数は試験用。
        let resolvedMode = initialHotkeyMode ?? .controlOptionHold
        // 画面の文字は常に使う（本人の決定、2026-12-05）。権限が無い場合だけ使わない。引数は試験用。
        let resolvedScreenTextEnabled = initialScreenTextEnabled ?? true
        self.isScreenTextEnabled = resolvedScreenTextEnabled

        let resolvedOverlayEnabled: Bool
        if let initialOverlayEnabled {
            resolvedOverlayEnabled = initialOverlayEnabled
        } else if let userDefaults, userDefaults.object(forKey: Self.overlayEnabledDefaultsKey) != nil {
            resolvedOverlayEnabled = userDefaults.bool(forKey: Self.overlayEnabledDefaultsKey)
        } else {
            resolvedOverlayEnabled = true
        }
        self.overlayStateMachine = OverlayStateMachine(isEnabled: resolvedOverlayEnabled)

        let hasScreenPermission = permissionChecker.currentStatus().screenRecording
        let initialScreenStatus: ScreenTextStatus
        if !resolvedScreenTextEnabled {
            initialScreenStatus = .disabled
        } else {
            initialScreenStatus = hasScreenPermission ? .enabled : .permissionMissing
        }

        self.hotkeyMonitor.mode = resolvedMode
        self.uiState = AppUIState(
            iconState: .processing,
            statusText: "認識エンジン起動中...",
            hotkeyMode: resolvedMode,
            screenTextStatus: initialScreenStatus,
            isOverlayEnabled: resolvedOverlayEnabled,
            overlayState: .hidden,
            lastResultText: nil
        )

        wireCallbacks()
        startPipelineConsumer(stream)
    }

    /// エンジン起動・ホットキー監視開始・権限確認を一括で開始する。
    public func start() {
        RecordingCuePlayer.shared.prepare(defaults: userDefaults)
        ensureTempDirectory()
        notifier.requestAuthorizationIfAvailable()
        engineClient.start()
        startWakeObservation()

        let permissions = permissionChecker.currentStatus()
        if isScreenTextEnabled && permissions.screenRecording {
            // 初回の文字認識はモデルの読み込みで長くかかるので、起動時に済ませておく。
            screenTextReader.prewarm()
        }
        hotkeyStarted = hotkeyMonitor.start()
        schedulePermissionChecks(initialStatus: permissions)

        startupPermissionTask?.cancel()
        startupPermissionTask = Task { [weak self] in
            guard let self else { return }
            _ = await self.permissionChecker.requestMicrophonePermissionIfNeeded()
            guard !Task.isCancelled else { return }
            let status = self.permissionChecker.currentStatus()
            for permission in status.missingPermissions where permission != .microphone {
                self.permissionChecker.requestPermission(permission)
            }
            self.notifyMissingPermissions(using: self.permissionChecker.currentStatus())
            self.refreshScreenRecordingPermission()
        }
    }

    /// ホットキー監視と認識エンジンを安全に停止し、残っている一時ファイルを消す。
    public func stop() async {
        stopWakeObservation()
        startupPermissionTask?.cancel()
        startupPermissionTask = nil
        permissionRetryTask?.cancel()
        permissionRetryTask = nil
        cancelOverlayAutoHideTask()
        cancelAnyPendingStart()
        endQuickFixSession()
        quickFixPresenter.dismiss()
        hotkeyMonitor.stop()
        hotkeyStarted = false

        if sessionState.isRecording {
            cancelRecording(sendCancelToEngine: false)
        } else {
            sessionState = .idle
            applyOverlayEvent(.recordingCancelled)
        }
        activeSessionTiming = nil
        pipelineContinuation.finish()
        pipelineConsumerTask?.cancel()
        pipelineConsumerTask = nil

        cleanupAllTempFiles()
        await engineClient.stop()
    }

    /// `NSApplicationDelegate.applicationWillTerminate` から呼ぶ同期停止処理。
    public func stopSynchronouslyForAppTermination() {
        stopWakeObservation()
        startupPermissionTask?.cancel()
        startupPermissionTask = nil
        permissionRetryTask?.cancel()
        permissionRetryTask = nil
        cancelOverlayAutoHideTask()
        cancelAnyPendingStart()
        endQuickFixSession()
        quickFixPresenter.dismiss()
        hotkeyMonitor.stop()
        hotkeyStarted = false

        if sessionState.isRecording {
            cancelRecording(sendCancelToEngine: false)
        } else {
            sessionState = .idle
            applyOverlayEvent(.recordingCancelled)
        }
        activeSessionTiming = nil
        pipelineContinuation.finish()
        pipelineConsumerTask?.cancel()
        pipelineConsumerTask = nil

        cleanupAllTempFiles()
        engineClient.stopSynchronouslyForAppTermination()
    }

    /// Mac本体と画面の復帰を受け、録音前にモデルの読み戻しを依頼する。
    private func startWakeObservation() {
        guard wakeObservers.isEmpty else { return }
        let workspace = NSWorkspace.shared
        wakeObservers = [NSWorkspace.didWakeNotification, NSWorkspace.screensDidWakeNotification].map { name in
            workspace.notificationCenter.addObserver(forName: name, object: workspace, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    self?.prepareModelsAfterWake()
                }
            }
        }
    }

    /// アプリの停止後に復帰通知を受け取らないよう、監視を解除する。
    private func stopWakeObservation() {
        let center = NSWorkspace.shared.notificationCenter
        for observer in wakeObservers {
            center.removeObserver(observer)
        }
        wakeObservers.removeAll()
    }

    /// 対応を通知した待機中のエンジンにだけ先読みを求め、直近の実行との重複判定はエンジンに任せる。
    private func prepareModelsAfterWake() {
        guard !sessionState.isBusy else { return }
        sendPrewarmIfSupported(failureLog: "復帰後のモデル読み戻しを送れませんでした")
    }

    /// エンジンが読み戻しに対応している場合だけ `.prewarm` を送る。失敗しても録音や待機は止めない。
    private func sendPrewarmIfSupported(failureLog: String) {
        guard case let .ready(info) = engineClient.state, info.supportsPrewarm == true else { return }
        do {
            try engineClient.send(.prewarm)
        } catch {
            Self.logger.debug("\(failureLog, privacy: .public)")
        }
    }

    /// 「録音中の表示」オーバーレイのオン／オフを設定して保存し、表示状態へ即座に反映する。
    public func setOverlayEnabled(_ enabled: Bool) {
        userDefaults?.set(enabled, forKey: Self.overlayEnabledDefaultsKey)
        applyOverlayEvent(.setEnabled(enabled))
        if !enabled {
            onAudioLevelChange?(0)
        }
    }

    /// メニュー操作から「録音中の表示」のオン／オフを切り替える。
    public func toggleOverlayEnabled() {
        setOverlayEnabled(!isOverlayEnabled)
    }

    /// メニューを開くたびに、現在不足している音声入力の必須権限を返す。
    public var missingRequiredPermissions: [RequiredPermission] {
        permissionChecker.currentStatus().missingPermissions
    }

    /// メニュー操作で不足している必須権限を要求し、システム設定へ案内する。
    public func requestMissingRequiredPermissions() {
        guideMissingPermissions(using: permissionChecker.currentStatus())
    }

    /// 画面収録の権限状態を最新化してメニュー表示へ反映する。
    public func refreshScreenRecordingPermission() {
        let hasPermission = permissionChecker.currentStatus().screenRecording
        updateUIState(
            iconState: uiState.iconState,
            statusText: uiState.statusText,
            hotkeyMode: uiState.hotkeyMode,
            screenTextStatus: resolveScreenTextStatus(hasPermission: hasPermission),
            lastResultText: uiState.lastResultText
        )
    }

    /// ユーザー操作に応じて画面収録の権限をシステムへ要求し、未許可であれば設定手順を通知する。
    public func requestScreenRecordingPermission() {
        let granted = permissionChecker.requestScreenRecordingPermission()
        updateUIState(
            iconState: uiState.iconState,
            statusText: uiState.statusText,
            hotkeyMode: uiState.hotkeyMode,
            screenTextStatus: resolveScreenTextStatus(hasPermission: granted),
            lastResultText: uiState.lastResultText
        )
        if !granted {
            notifier.notify(
                title: "VoiceIME 権限の確認",
                body: PermissionStatus.screenRecordingGuidanceMessage
            )
        }
    }

    /// 直前の認識・整形結果を現在の前面アプリへもう一度貼り付ける。
    public func repasteLastResult() {
        guard let text = uiState.lastResultText, !text.isEmpty else {
            return
        }
        let permissions = permissionChecker.currentStatus()
        guard permissions.accessibility else {
            // 貼り付けのキー操作にはアクセシビリティの許可が要る。無ければ、ここでも要求し直す。
            guideMissingPermissions(using: permissions)
            return
        }
        Task { [weak self] in
            guard let self else { return }
            // メニューが閉じてフォーカスが前面アプリへ戻るのを少し待つ。
            if self.repastePreDelay > .zero {
                try? await Task.sleep(for: self.repastePreDelay)
            }
            let outcome = await self.pasteController.paste(text: text, expectedTarget: nil, useCurrentTarget: true)
            switch outcome {
            case .pasted, .insertedDirectly:
                self.applyOverlayEvent(.pasteSucceeded)
            case let .copiedFallback(reason):
                self.applyOverlayEvent(.pasteFallback(reason))
                self.notifier.notify(title: "VoiceIME", body: reason.userMessage)
            case .skippedEmpty:
                break
            }
        }
    }

    /// ホットキーイベントに応じた録音開始・停止・取り消しと、訂正の小窓を開く操作を処理する。
    public func handleHotkeyAction(_ action: HotkeyAction) {
        // 訂正の小窓を開いている間は、新しい録音の結果が元のアプリへ貼られないよう録音を始めない。
        if quickFixPresenter.isPresenting {
            switch action {
            case .startRecording, .toggleRecording, .openQuickFix:
                return
            case .stopRecording, .cancelRecording, .cancelShortPress:
                break
            }
        }
        switch action {
        case .startRecording:
            startRecording()
        case .stopRecording:
            stopRecording()
        case .toggleRecording:
            if sessionState.isRecording {
                stopRecording()
            } else {
                startRecording()
            }
        case .cancelRecording:
            cancelRecording(sendCancelToEngine: true)
        case .cancelShortPress:
            // 終了音は鳴らさず、録音表示は隠すだけにする。エラーや空の結果の表示も出さない。
            cancelRecording(sendCancelToEngine: true)
        case .openQuickFix:
            // 2連打の2回目で始まった録音を音を出さずに取り消してから開く。
            cancelRecording(sendCancelToEngine: true)
            openQuickFix()
        }
    }

    // MARK: - Quick Fix

    /// 直前の結果を訂正する小窓を開く。録音中・処理中は何もしない。直前の結果が無ければ通知だけ出す。
    public func openQuickFix() {
        guard !sessionState.isBusy, !quickFixPresenter.isPresenting else {
            return
        }
        guard let last = lastUtterance, !last.pastedText.isEmpty else {
            notifier.notify(title: "VoiceIME", body: "訂正できる直前の結果がありません。")
            return
        }
        let insertedTarget: PasteTarget?
        switch last.pasteOutcome {
        case .pasted?, .insertedDirectly?:
            insertedTarget = last.target
        case .copiedFallback?, .skippedEmpty?, nil:
            insertedTarget = nil
        }
        quickFixSession = QuickFixSession(
            sessionId: last.sessionId,
            originalText: last.pastedText,
            insertedTarget: insertedTarget
        )
        quickFixPresenter.present(
            originalText: last.pastedText,
            handlers: QuickFixPanelHandlers(
                onTextChange: { [weak self] text in self?.scheduleCorrectionDraft(text) },
                onCommit: { [weak self] submission in self?.commitQuickFix(submission) },
                onCancel: { [weak self] in self?.endQuickFixSession() }
            )
        )
    }

    /// 編集が `quickFixDraftDelay` だけ止まったら、辞書の追加候補を求める下書きを送る。直す前と同じ文なら送らない。
    private func scheduleCorrectionDraft(_ text: String) {
        guard var session = quickFixSession else { return }
        session.draftTask?.cancel()
        session.draftTask = nil
        session.latestDraftRequestId = nil
        guard text != session.originalText,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            quickFixSession = session
            quickFixPresenter.showSuggestions([])
            return
        }
        let delay = quickFixDraftDelay
        session.draftTask = Task { [weak self] in
            if delay > .zero {
                try? await Task.sleep(for: delay)
            }
            guard let self, !Task.isCancelled else { return }
            self.sendCorrectionDraft(text)
        }
        quickFixSession = session
    }

    /// 下書きを送り、応答を受け付ける`request_id`を覚える。送れなければ候補なしのままにする。
    private func sendCorrectionDraft(_ text: String) {
        guard var session = quickFixSession else { return }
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
        quickFixSession = session
    }

    /// 確定した訂正をエンジンへ送り、保存の成否に関わらず元の欄の置き換えを試す。文が変わっていなければ何もしない。
    private func commitQuickFix(_ submission: QuickFixSubmission) {
        guard let session = quickFixSession else { return }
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
            if self.repastePreDelay > .zero {
                try? await Task.sleep(for: self.repastePreDelay)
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
                self.pendingCorrectionCommitIds.insert(requestId)
            } catch {
                self.notifier.notify(
                    title: "VoiceIME エラー",
                    body: "訂正を記録できませんでした: \(error.localizedDescription)"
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
            applyOverlayEvent(.errorOccurred(message: "Copy failed"))
            notifier.notify(title: "VoiceIME エラー", body: "訂正した文をクリップボードへ書き込めませんでした。")
            return
        }
        applyOverlayEvent(.noticeShown(message: message))
        if !overlayStateMachine.isEnabled {
            notifier.notify(title: "VoiceIME", body: message)
        }
    }

    /// 小窓を閉じたときに、送る前の下書きを取り消して対象を忘れる。
    private func endQuickFixSession() {
        quickFixSession?.draftTask?.cancel()
        quickFixSession = nil
    }

    /// 訂正の命令に付ける一意の`request_id`を作る。
    private func nextQuickFixRequestId() -> String {
        quickFixRequestCounter += 1
        return String(format: "q-%04d", quickFixRequestCounter)
    }

    /// 最後に送った下書きへの応答だけを、開いている小窓の辞書の欄へ反映する。
    private func handleCorrectionDraftEvent(_ event: EngineCorrectionDraftEvent) {
        guard let session = quickFixSession,
              session.latestDraftRequestId == event.requestId,
              quickFixPresenter.isPresenting else {
            return
        }
        quickFixPresenter.showSuggestions(event.suggestions)
    }

    /// 保存の応答を受ける。辞書に足した語を読み込み直せなかった場合だけ知らせる。
    private func handleCorrectionSavedEvent(_ event: EngineCorrectionSavedEvent) {
        guard pendingCorrectionCommitIds.remove(event.requestId) != nil else { return }
        Self.logger.notice("訂正を記録しました: \(event.recordPath ?? "", privacy: .public)")
        if !event.glossaryAdded.isEmpty && !event.glossaryReloaded {
            notifier.notify(
                title: "VoiceIME",
                body: "辞書に追加しましたが、読み込み直しに失敗しました。次にエンジンを起動したときから使われます。"
            )
        }
    }

    /// 訂正の命令へのエラーを受ける。確定の保存に失敗した場合だけ理由を通知し、録音中のセッションには触れない。
    private func handleCorrectionErrorEvent(_ event: EngineErrorEvent, requestId: String) {
        if pendingCorrectionCommitIds.remove(requestId) != nil {
            notifier.notify(title: "VoiceIME エラー", body: "訂正を保存できませんでした: \(event.message)")
        } else {
            Self.logger.notice("訂正の下書きにエラーが返りました: \(event.message, privacy: .public)")
        }
    }

    /// 直前の発話を手放し、残しておいた一時WAVを消す。次の発話の結果を受け取ったときとアプリ終了時に呼ぶ。
    private func releaseLastUtterance() {
        guard let last = lastUtterance else { return }
        lastUtterance = nil
        deleteFiles(last.wavFiles)
    }

    /// 貼り付けの結果を直前の発話へ記録する。置き換えてよいかの判断に使う。
    private func recordLastPasteOutcome(_ outcome: PasteOutcome, sessionId: String) {
        guard lastUtterance?.sessionId == sessionId else { return }
        lastUtterance?.pasteOutcome = outcome
    }

    // MARK: - Audio Pipeline Consumer

    private func startPipelineConsumer(_ stream: AsyncStream<AudioPipelineEvent>) {
        pipelineConsumerTask = Task { [weak self] in
            for await event in stream {
                guard let self, !Task.isCancelled else { break }
                self.handlePipelineEvent(event)
            }
        }
    }

    private func handlePipelineEvent(_ event: AudioPipelineEvent) {
        switch event {
        case let .segment(sessionId, seq, url):
            sendSegmentIfActive(sessionId: sessionId, seq: seq, url: url)
        case let .speculation(sessionId, seq, url):
            sendSpeculationIfActive(sessionId: sessionId, seq: seq, url: url)
        case let .runtimeError(sessionId, message):
            handleRecorderRuntimeError(message, sessionId: sessionId)
        case let .finished(sessionId, finalSegments, totalSegments, allWavFiles, writeErrorMessage):
            completeStopRecording(
                sessionId: sessionId,
                finalSegments: finalSegments,
                totalSegments: totalSegments,
                allWavFiles: allWavFiles,
                writeErrorMessage: writeErrorMessage
            )
        }
    }

    // MARK: - Recording Lifecycle

    private func startRecording() {
        guard !sessionState.isBusy else {
            return
        }
        let permissions = permissionChecker.currentStatus()
        guard permissions.missingPermissions.isEmpty else {
            guideMissingPermissions(using: permissions)
            return
        }
        guard engineClient.isReady else {
            Self.logger.notice("エンジン準備完了前のため録音開始を無視しました。")
            switch engineClient.state {
            case .restarting, .failed:
                applyOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))
            case .stopped, .starting, .ready:
                break
            }
            return
        }

        let latestScreenTextStatus = resolveScreenTextStatus(hasPermission: permissions.screenRecording)
        if uiState.screenTextStatus != latestScreenTextStatus {
            updateUIState(
                iconState: uiState.iconState,
                statusText: uiState.statusText,
                hotkeyMode: uiState.hotkeyMode,
                screenTextStatus: latestScreenTextStatus,
                lastResultText: uiState.lastResultText
            )
        }

        ensureTempDirectory()
        sessionCounter += 1
        let sessionId = String(format: "s-%04d", sessionCounter)
        let target = pasteController.captureTarget()
        let appInfo = target?.appInfo ?? TargetAppInfo(bundleId: "", name: "")

        let pipeline = RecordingPipeline(
            sessionId: sessionId,
            tempDirectory: tempDirectory,
            config: segmenterConfig,
            speculationEnabled: speculationEnabled
        )
        sessionState = .recording(sessionId: sessionId, target: target, pipeline: pipeline)
        trackedWavFiles[sessionId] = []

        let continuation = pipelineContinuation
        do {
            RecordingCuePlayer.shared.play(.start, defaults: userDefaults)
            // 画面の撮影・文字認識で録音の立ち上がりを遅らせないよう、先にマイク録音を即座に開始する。
            try audioRecorder.start(
                onSamples: { [weak self] samples in
                    self?.enqueueAudioSamples(samples, pipeline: pipeline, continuation: continuation)
                },
                onError: { errorMessage in
                    continuation.yield(.runtimeError(sessionId: sessionId, message: errorMessage))
                }
            )
        } catch {
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.errorOccurred(message: "Mic error"))
            updateUIState(
                iconState: .error,
                statusText: "録音開始エラー",
                hotkeyMode: uiState.hotkeyMode,
                screenTextStatus: latestScreenTextStatus,
                lastResultText: uiState.lastResultText
            )
            notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
            return
        }

        activeSessionTiming = SessionTiming(
            sessionId: sessionId,
            recordingStartedAt: clock.now()
        )

        onAudioLevelChange?(0)
        recordOverlayEvent(.recordingStarted)
        updateUIState(
            iconState: .recording,
            statusText: "録音中（Escで取り消し）",
            hotkeyMode: uiState.hotkeyMode,
            screenTextStatus: latestScreenTextStatus,
            lastResultText: uiState.lastResultText
        )

        if isScreenTextEnabled && permissions.screenRecording {
            // 画面文字認識の完了前に、モデルの読み戻しだけを先行させておく。
            sendPrewarmIfSupported(failureLog: "録音開始時のモデル読み戻しを送れませんでした")
            let preferredPid = target?.pid
            let reader = screenTextReader
            let timeout = screenTextTimeout
            let clock = self.clock
            let task = Task { [weak self] in
                let readStartedAt = clock.now()
                let screenText = await reader.readFrontmostWindowText(
                    preferredPid: preferredPid,
                    timeout: timeout
                )
                guard let self, !Task.isCancelled else { return }
                if self.activeSessionTiming?.sessionId == sessionId {
                    self.activeSessionTiming?.screenTextS = AppTimingRecord.durationSeconds(from: readStartedAt, to: clock.now())
                    self.activeSessionTiming?.screenTextChars = screenText?.count ?? 0
                }
                self.finishPendingStart(
                    sessionId: sessionId,
                    app: appInfo,
                    screenText: screenText
                )
            }
            pendingStart = PendingStartState(sessionId: sessionId, task: task)
        } else {
            do {
                try engineClient.send(.start(sessionId: sessionId, app: appInfo, screenText: nil))
            } catch {
                abortStartAfterSendFailure(error, sessionId: sessionId, pipeline: pipeline)
            }
        }
    }

    private func stopRecording() {
        guard case let .recording(sessionId, target, pipeline) = sessionState else {
            return
        }

        let releaseAt = clock.now()
        let flushedTail: [Int16]
        let stopAt: Duration
        do {
            flushedTail = try audioRecorder.stop()
            stopAt = clock.now()
            RecordingCuePlayer.shared.play(.end, defaults: userDefaults)
        } catch {
            clearSessionTiming(for: sessionId)
            let hadPendingStart = cancelPendingStartIfMatching(sessionId: sessionId)
            sessionState = .idle
            onAudioLevelChange?(0)
            if !hadPendingStart {
                try? engineClient.send(.cancel(sessionId: sessionId))
            }
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.errorOccurred(message: "Mic error"))
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
            return
        }

        if activeSessionTiming?.sessionId == sessionId {
            activeSessionTiming?.releaseAt = releaseAt
            activeSessionTiming?.stopAt = stopAt
        }

        // audioQueue上で処理中の先行セグメントも受け取れるよう .finishing 状態で待機する。
        sessionState = .finishing(sessionId: sessionId, target: target)
        onAudioLevelChange?(0)
        recordOverlayEvent(.processingStarted)
        updateUIState(
            iconState: .processing,
            statusText: "認識・整形中...",
            hotkeyMode: uiState.hotkeyMode,
            lastResultText: uiState.lastResultText
        )

        let continuation = pipelineContinuation
        // 進行中の音声チャンク処理がすべて終わった後に末尾区間とfinishを送るため、同じaudioQueueへ積む。
        audioQueue.async {
            guard !pipeline.isCancelled else { return }

            var finalSegments: [(seq: Int, url: URL)] = []
            var writeErrorMessage: String?

            if !flushedTail.isEmpty {
                for segment in pipeline.segmenter.push(samples: flushedTail) {
                    do {
                        finalSegments.append(try pipeline.writeSegment(segment))
                    } catch {
                        writeErrorMessage = error.localizedDescription
                        break
                    }
                }
            }

            if writeErrorMessage == nil, let tailSegment = pipeline.segmenter.finish() {
                do {
                    finalSegments.append(try pipeline.writeSegment(tailSegment))
                } catch {
                    writeErrorMessage = error.localizedDescription
                }
            }

            continuation.yield(
                .finished(
                    sessionId: sessionId,
                    finalSegments: finalSegments,
                    totalSegments: pipeline.nextSeq,
                    allWavFiles: pipeline.wavFiles,
                    writeErrorMessage: writeErrorMessage
                )
            )
        }
    }

    private func cancelRecording(sendCancelToEngine: Bool) {
        guard case let .recording(sessionId, _, pipeline) = sessionState else {
            return
        }
        clearSessionTiming(for: sessionId)
        let hadPendingStart = cancelPendingStartIfMatching(sessionId: sessionId)
        sessionState = .idle
        audioRecorder.cancel()

        let filesToDelete = audioQueue.sync { () -> [URL] in
            pipeline.isCancelled = true
            return pipeline.wavFiles
        }

        if sendCancelToEngine && !hadPendingStart {
            try? engineClient.send(.cancel(sessionId: sessionId))
        }
        deleteFiles(filesToDelete)
        cleanupTempFiles(for: sessionId)
        onAudioLevelChange?(0)
        recordOverlayEvent(.recordingCancelled)
        restoreIdleOrEngineState()
    }

    private nonisolated func enqueueAudioSamples(
        _ samples: [Int16],
        pipeline: RecordingPipeline,
        continuation: AsyncStream<AudioPipelineEvent>.Continuation
    ) {
        let level = OverlayAudioLevel.normalizedLevel(from: samples)
        let sessionId = pipeline.sessionId
        Task { @MainActor [weak self] in
            self?.handleAudioLevel(level, sessionId: sessionId)
        }

        audioQueue.async {
            guard !pipeline.isCancelled else { return }
            let closedSegments: [AudioSegment]
            let speculation: AudioSegment?
            if pipeline.speculationEnabled {
                let update = pipeline.segmenter.pushWithSpeculation(samples: samples)
                closedSegments = update.closedSegments
                speculation = update.speculation
            } else {
                closedSegments = pipeline.segmenter.push(samples: samples)
                speculation = nil
            }

            for segment in closedSegments {
                guard !pipeline.isCancelled else { return }
                do {
                    let written = try pipeline.writeSegment(segment)
                    // audioQueue(直列) → AsyncStream(FIFO) により segment と finish の順序を厳密に保つ。
                    continuation.yield(
                        .segment(sessionId: pipeline.sessionId, seq: written.seq, url: written.url)
                    )
                } catch {
                    continuation.yield(
                        .runtimeError(
                            sessionId: pipeline.sessionId,
                            message: "一時WAVファイルの書き出しに失敗しました: \(error.localizedDescription)"
                        )
                    )
                    return
                }
            }

            if let speculation, !pipeline.isCancelled {
                do {
                    let written = try pipeline.writeSpeculation(speculation)
                    continuation.yield(
                        .speculation(sessionId: pipeline.sessionId, seq: written.seq, url: written.url)
                    )
                } catch {
                    // 推測用WAVの書き出し失敗では録音を中断せず、確定時の通常認識に委ねる。
                    Self.logger.warning(
                        "推測用WAVファイルの書き出しをスキップしました: \(error.localizedDescription, privacy: .public)"
                    )
                }
            }
        }
    }

    /// 録音中の同一セッションであれば推測認識要求をエンジンへ送り、終了済みなら送信せず一時ファイルを削除する。
    private func sendSpeculationIfActive(sessionId: String, seq: Int, url: URL) {
        guard case let .recording(activeId, _, _) = sessionState, activeId == sessionId else {
            // 既に録音停止（finishing以降）または別セッションなら送信せず即座に一時ファイルを片付ける。
            deleteFiles([url])
            return
        }
        trackedWavFiles[sessionId, default: []].append(url)
        do {
            try sendOrEnqueueForSession(
                .speculate(sessionId: sessionId, seq: seq, wavPath: url.path),
                sessionId: sessionId
            )
        } catch {
            // 推測送信の失敗だけでは録音を中断せず、後続の確定segment・finishに委ねる。
            Self.logger.warning(
                "推測認識要求の送信をスキップしました: \(error.localizedDescription, privacy: .public)"
            )
        }
    }

    private func sendSegmentIfActive(sessionId: String, seq: Int, url: URL) {
        trackedWavFiles[sessionId, default: []].append(url)
        let isMatchingActiveSession: Bool
        switch sessionState {
        case let .recording(activeId, _, _), let .finishing(activeId, _):
            isMatchingActiveSession = (activeId == sessionId)
        case .idle, .awaitingResult:
            isMatchingActiveSession = false
        }

        guard isMatchingActiveSession else {
            deleteFiles([url])
            return
        }
        do {
            try sendOrEnqueueForSession(
                .segment(sessionId: sessionId, seq: seq, wavPath: url.path),
                sessionId: sessionId
            )
        } catch {
            handleRecorderRuntimeError(error.localizedDescription, sessionId: sessionId)
        }
    }

    private func completeStopRecording(
        sessionId: String,
        finalSegments: [(seq: Int, url: URL)],
        totalSegments: Int,
        allWavFiles: [URL],
        writeErrorMessage: String?
    ) {
        trackedWavFiles[sessionId] = allWavFiles

        guard case let .finishing(activeId, target) = sessionState, activeId == sessionId else {
            cleanupTempFiles(for: sessionId)
            return
        }

        if let writeErrorMessage {
            clearSessionTiming(for: sessionId)
            let hadPendingStart = cancelPendingStartIfMatching(sessionId: sessionId)
            sessionState = .idle
            if !hadPendingStart {
                try? engineClient.send(.cancel(sessionId: sessionId))
            }
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.errorOccurred(message: "Save failed"))
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME エラー", body: "一時WAVファイルの書き出しに失敗しました: \(writeErrorMessage)")
            return
        }

        guard engineClient.isReady else {
            clearSessionTiming(for: sessionId)
            _ = cancelPendingStartIfMatching(sessionId: sessionId)
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
            applyOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))
            return
        }

        // 発話区間が1つも確定しなかった（無音のみ等）場合は、空セッションを残さないようcancelして待機へ戻る。
        guard totalSegments > 0 else {
            clearSessionTiming(for: sessionId)
            let hadPendingStart = cancelPendingStartIfMatching(sessionId: sessionId)
            sessionState = .idle
            if !hadPendingStart {
                try? engineClient.send(.cancel(sessionId: sessionId))
            }
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.sessionFinishedEmpty)
            restoreIdleOrEngineState()
            return
        }

        if activeSessionTiming?.sessionId == sessionId {
            activeSessionTiming?.segmentCount = totalSegments
        }

        do {
            for item in finalSegments {
                try sendOrEnqueueForSession(
                    .segment(sessionId: sessionId, seq: item.seq, wavPath: item.url.path),
                    sessionId: sessionId
                )
            }
            try sendOrEnqueueForSession(
                .finish(sessionId: sessionId, mode: .formatted),
                sessionId: sessionId
            )
            sessionState = .awaitingResult(sessionId: sessionId, target: target)
        } catch {
            clearSessionTiming(for: sessionId)
            _ = cancelPendingStartIfMatching(sessionId: sessionId)
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.errorOccurred(message: "Engine error"))
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
        }
    }

    private func handleRecorderRuntimeError(_ message: String, sessionId: String) {
        switch sessionState {
        case let .recording(activeId, _, _) where activeId == sessionId:
            cancelRecording(sendCancelToEngine: true)
            applyOverlayEvent(.errorOccurred(message: "Mic error"))
            notifier.notify(title: "VoiceIME 録音エラー", body: message)
        case let .finishing(activeId, _) where activeId == sessionId:
            clearSessionTiming(for: sessionId)
            let hadPendingStart = cancelPendingStartIfMatching(sessionId: sessionId)
            sessionState = .idle
            if !hadPendingStart {
                try? engineClient.send(.cancel(sessionId: sessionId))
            }
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.errorOccurred(message: "Mic error"))
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME 録音エラー", body: message)
        default:
            break
        }
    }

    /// `start` 送信前の場合は送信待ちキューへ積み、`start` が送られた直後にFIFO順でエンジンへ流す。
    private func sendOrEnqueueForSession(_ command: EngineCommand, sessionId: String) throws {
        if var pending = pendingStart, pending.sessionId == sessionId {
            pending.queuedCommands.append(command)
            pendingStart = pending
            return
        }
        try sendCommandToEngine(command, sessionId: sessionId)
    }

    /// コマンドをエンジンへ送信し、`finish` の送信完了時刻をセッション計測へ記録する。
    private func sendCommandToEngine(_ command: EngineCommand, sessionId: String) throws {
        try engineClient.send(command)
        if case .finish = command, activeSessionTiming?.sessionId == sessionId {
            activeSessionTiming?.finishSentAt = clock.now()
        }
    }

    /// 非同期の画面文字読み取り完了（または時間切れ）を受けて `start` と保留中コマンドを順に送信する。
    private func finishPendingStart(
        sessionId: String,
        app: TargetAppInfo,
        screenText: String?
    ) {
        guard let pending = pendingStart, pending.sessionId == sessionId else {
            return
        }
        pendingStart = nil

        guard engineClient.isReady else {
            handlePendingStartSendFailure(EngineClientError.engineNotRunning, sessionId: sessionId)
            return
        }

        do {
            try engineClient.send(.start(sessionId: sessionId, app: app, screenText: screenText))
            for command in pending.queuedCommands {
                try sendCommandToEngine(command, sessionId: sessionId)
            }
        } catch {
            handlePendingStartSendFailure(error, sessionId: sessionId)
        }
    }

    private func handlePendingStartSendFailure(_ error: Error, sessionId: String) {
        clearSessionTiming(for: sessionId)
        switch sessionState {
        case let .recording(activeId, _, _) where activeId == sessionId:
            cancelRecording(sendCancelToEngine: false)
            applyOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))
        case let .finishing(activeId, _) where activeId == sessionId:
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))
            restoreIdleOrEngineState()
        case let .awaitingResult(activeId, _) where activeId == sessionId:
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
            recordOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))
            restoreIdleOrEngineState()
        default:
            cleanupTempFiles(for: sessionId)
        }
        notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
    }

    private func abortStartAfterSendFailure(
        _ error: Error,
        sessionId: String,
        pipeline: RecordingPipeline
    ) {
        clearSessionTiming(for: sessionId)
        sessionState = .idle
        audioRecorder.cancel()
        onAudioLevelChange?(0)
        let filesToDelete = audioQueue.sync { () -> [URL] in
            pipeline.isCancelled = true
            return pipeline.wavFiles
        }
        deleteFiles(filesToDelete)
        cleanupTempFiles(for: sessionId)
        recordOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))
        restoreIdleOrEngineState()
        notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
    }

    @discardableResult
    private func cancelPendingStartIfMatching(sessionId: String) -> Bool {
        guard let pending = pendingStart, pending.sessionId == sessionId else {
            return false
        }
        pendingStart = nil
        pending.task.cancel()
        return true
    }

    private func cancelAnyPendingStart() {
        guard let pending = pendingStart else { return }
        pendingStart = nil
        pending.task.cancel()
    }

    // MARK: - Engine Events

    private func wireCallbacks() {
        hotkeyMonitor.isRecordingProvider = { [weak self] in
            self?.sessionState.isRecording ?? false
        }
        hotkeyMonitor.onAction = { [weak self] action in
            self?.handleHotkeyAction(action)
        }

        engineClient.onStateChange = { [weak self] state in
            self?.handleEngineStateChange(state)
        }
        engineClient.onEvent = { [weak self] event in
            self?.handleEngineEvent(event)
        }
        engineClient.onUnexpectedExit = { [weak self] crash in
            self?.handleEngineCrash(crash)
        }
    }

    private func handleEngineStateChange(_ state: EngineLifecycleState) {
        switch state {
        case .stopped:
            updateUIState(
                iconState: .idle,
                statusText: "停止",
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: uiState.lastResultText
            )
        case .starting:
            updateUIState(
                iconState: .processing,
                statusText: "認識エンジン起動中...",
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: uiState.lastResultText
            )
        case .ready:
            recordOverlayEvent(.engineReady)
            if !sessionState.isBusy {
                updateUIState(
                    iconState: .idle,
                    statusText: "待機中",
                    hotkeyMode: uiState.hotkeyMode,
                    lastResultText: uiState.lastResultText
                )
            } else {
                refreshUIStateForOverlay()
            }
        case let .restarting(attempt):
            updateUIState(
                iconState: .error,
                statusText: "エンジン再起動中（\(attempt)回目）...",
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: uiState.lastResultText
            )
        case let .failed(message):
            recordOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))
            updateUIState(
                iconState: .error,
                statusText: "エンジンエラー",
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: uiState.lastResultText
            )
            notifier.notify(title: "VoiceIME エラー", body: message)
        }
    }

    private func handleEngineEvent(_ event: EngineEvent) {
        switch event {
        case .ready:
            break
        case let .partial(partial):
            handlePartialEvent(partial)
        case let .result(result):
            handleResultEvent(result)
        case let .error(errorEvent):
            if let requestId = errorEvent.requestId {
                handleCorrectionErrorEvent(errorEvent, requestId: requestId)
            } else {
                handleErrorEvent(errorEvent)
            }
        case let .correctionDraft(draft):
            handleCorrectionDraftEvent(draft)
        case let .correctionSaved(saved):
            handleCorrectionSavedEvent(saved)
        }
    }

    private func handlePartialEvent(_ partial: EnginePartialEvent) {
        guard case let .recording(activeId, _, _) = sessionState,
              activeId == partial.sessionId else {
            return
        }
        applyOverlayEvent(.partialReceived(seq: partial.seq, text: partial.text))
    }

    private func handleResultEvent(_ result: EngineResultEvent) {
        let resultAt = clock.now()
        // エンジンは結果を送った時点で直前の発話を置き換えるので、アプリも前の発話の一時WAVをここで消す。
        releaseLastUtterance()

        guard case let .awaitingResult(expectedId, target) = sessionState,
              expectedId == result.sessionId else {
            cleanupTempFiles(for: result.sessionId)
            return
        }
        sessionState = .idle
        let retainedWavFiles = trackedWavFiles.removeValue(forKey: result.sessionId) ?? []
        let sessionTiming = takeSessionTiming(for: result.sessionId)

        // 整形が成功して空文字列を返した場合（つなぎ言葉だけの発話、無音や雑音）は何も貼り付けない。
        // 認識結果へ戻すのは、整形が失敗して文が空になった場合だけにする。
        let textToPaste: String
        if !result.text.isEmpty {
            textToPaste = result.text
        } else if result.formatOk {
            textToPaste = ""
        } else {
            textToPaste = result.rawText ?? ""
        }

        if !textToPaste.isEmpty {
            updateUIState(
                iconState: uiState.iconState,
                statusText: uiState.statusText,
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: textToPaste
            )
        }
        lastUtterance = LastUtterance(
            sessionId: result.sessionId,
            pastedText: pasteController.preparedText(textToPaste),
            target: target,
            pasteOutcome: nil,
            wavFiles: retainedWavFiles
        )

        Task { [weak self] in
            guard let self else { return }
            let pasteStartAt: Duration?
            var keystrokeSentAt: Duration?
            let pasteEndAt: Duration?
            let pasteOutcome: PasteOutcome

            if !textToPaste.isEmpty {
                pasteStartAt = self.clock.now()
                let outcome = await self.pasteController.paste(
                    text: textToPaste,
                    expectedTarget: target,
                    onKeystrokeSent: {
                        keystrokeSentAt = self.clock.now()
                        // 文字が入った時点で完了を表示する。クリップボードを戻す待ち時間（0.25秒）を表示に乗せない。
                        self.applyOverlayEvent(.pasteSucceeded)
                    }
                )
                pasteEndAt = self.clock.now()
                pasteOutcome = outcome
                self.recordLastPasteOutcome(outcome, sessionId: result.sessionId)
                switch outcome {
                case .pasted:
                    break
                case .insertedDirectly:
                    self.applyOverlayEvent(.pasteSucceeded)
                case let .copiedFallback(reason):
                    self.recordOverlayEvent(.pasteFallback(reason))
                    self.notifier.notify(title: "VoiceIME", body: reason.userMessage)
                case .skippedEmpty:
                    self.recordOverlayEvent(.sessionFinishedEmpty)
                }
            } else {
                pasteStartAt = nil
                pasteEndAt = nil
                pasteOutcome = .skippedEmpty
                self.recordOverlayEvent(.sessionFinishedEmpty)
            }
            self.restoreIdleOrEngineState()

            // 入力を遅らせないよう、貼り付けと状態復帰がすべて終わった後に計測ログを書き出す。
            if let sessionTiming {
                self.recordSessionTiming(
                    sessionTiming,
                    resultAt: resultAt,
                    pasteStartAt: pasteStartAt,
                    keystrokeSentAt: keystrokeSentAt,
                    pasteEndAt: pasteEndAt,
                    engineTotalLatencyS: result.totalLatencyS,
                    pasteOutcome: pasteOutcome
                )
            }
        }
    }

    private func handleErrorEvent(_ errorEvent: EngineErrorEvent) {
        if let sessionId = errorEvent.sessionId {
            clearSessionTiming(for: sessionId)
            _ = cancelPendingStartIfMatching(sessionId: sessionId)
            cleanupTempFiles(for: sessionId)
        } else {
            activeSessionTiming = nil
            cancelAnyPendingStart()
        }

        var targetForFallback: PasteTarget?
        switch sessionState {
        case let .awaitingResult(activeId, target)
            where errorEvent.sessionId == nil || activeId == errorEvent.sessionId:
            targetForFallback = target
            sessionState = .idle
        case let .finishing(activeId, target)
            where errorEvent.sessionId == nil || activeId == errorEvent.sessionId:
            targetForFallback = target
            sessionState = .idle
        case let .recording(activeId, target, _)
            where errorEvent.sessionId == nil || activeId == errorEvent.sessionId:
            targetForFallback = target
            cancelRecording(sendCancelToEngine: false)
        default:
            break
        }

        if let rawText = errorEvent.rawText, !rawText.isEmpty {
            updateUIState(
                iconState: uiState.iconState,
                statusText: uiState.statusText,
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: rawText
            )
            Task { [weak self] in
                guard let self else { return }
                let outcome = await self.pasteController.paste(
                    text: rawText,
                    expectedTarget: targetForFallback
                )
                let note: String
                if case let .copiedFallback(reason) = outcome {
                    note = "\(errorEvent.message)（\(reason.userMessage)）"
                    self.recordOverlayEvent(.pasteFallback(reason))
                } else {
                    note = "\(errorEvent.message)（整形前の認識結果を貼り付けました）"
                    self.recordOverlayEvent(.errorOccurred(message: errorEvent.message))
                }
                self.notifier.notify(title: "VoiceIME エラー", body: note)
                self.restoreIdleOrEngineState()
            }
        } else {
            notifier.notify(title: "VoiceIME エラー", body: errorEvent.message)
            recordOverlayEvent(.errorOccurred(message: errorEvent.message))
            if engineClient.isReady {
                restoreIdleOrEngineState()
            } else {
                updateUIState(
                    iconState: .error,
                    statusText: "エラー",
                    hotkeyMode: uiState.hotkeyMode,
                    lastResultText: uiState.lastResultText
                )
            }
        }
    }

    private func handleEngineCrash(_ crash: EngineCrashInfo) {
        activeSessionTiming = nil
        cancelAnyPendingStart()
        switch sessionState {
        case .recording:
            cancelRecording(sendCancelToEngine: false)
        case let .finishing(sessionId, _), let .awaitingResult(sessionId, _):
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
        case .idle:
            break
        }
        applyOverlayEvent(.errorOccurred(message: "Engine offline", isEngineError: true))

        let detail = crash.stderrSummary.isEmpty
            ? "終了コード \(crash.exitStatus)"
            : "終了コード \(crash.exitStatus): \(crash.stderrSummary)"
        notifier.notify(
            title: "VoiceIME 認識エンジン再起動",
            body: "認識エンジンが異常終了したため再起動します（\(detail)）。"
        )
    }

    // MARK: - Helpers

    private func resolveScreenTextStatus(hasPermission: Bool) -> ScreenTextStatus {
        guard isScreenTextEnabled else {
            return .disabled
        }
        return hasPermission ? .enabled : .permissionMissing
    }

    /// 渡された権限状態をもとに、システム設定で許可する場所を通知する。
    private func notifyMissingPermissions(using status: PermissionStatus) {
        if let message = status.missingSummaryMessage() {
            notifier.notify(title: "VoiceIME 権限の確認", body: message)
        }
    }

    /// 録音開始とメニュー操作で共通の案内を出し、優先順で最初の設定画面を開く。
    private func guideMissingPermissions(using status: PermissionStatus) {
        let missing = status.missingPermissions
        guard let first = missing.first else { return }
        let names = missing.map(\.displayName).joined(separator: "・")
        applyOverlayEvent(.errorOccurred(message: "Permission needed"))
        notifyMissingPermissions(using: status)
        for permission in missing {
            permissionChecker.requestPermission(permission)
        }
        permissionChecker.openSettings(for: first)
    }

    /// 権限付与や取り消しを2秒ごとに確認し、必須権限と起動キー監視がそろった時点で知らせる。
    private func schedulePermissionChecks(initialStatus: PermissionStatus) {
        permissionRetryTask?.cancel()
        permissionRetryTask = Task { [weak self] in
            var hadKeyboardPermissions = initialStatus.accessibility && initialStatus.inputMonitoring
            var wasReady = initialStatus.missingPermissions.isEmpty && self?.hotkeyStarted == true
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(2))
                guard let self, !Task.isCancelled else { return }
                let status = self.permissionChecker.currentStatus()
                let hasKeyboardPermissions = status.accessibility && status.inputMonitoring
                if hasKeyboardPermissions && (!self.hotkeyStarted || !hadKeyboardPermissions) {
                    // 録音中に監視を張り直すと、押しているキーの状態が消えて離しても録音が止まらなくなる。
                    // 録音や処理が終わった後の周期まで張り直しを延ばす。
                    if self.sessionState.isBusy { continue }
                    // アクセシビリティ未許可時の監視は、許可後にイベントを消費できる監視へ張り直す。
                    self.hotkeyStarted = self.hotkeyMonitor.start()
                }
                let isReady = self.hotkeyStarted && status.missingPermissions.isEmpty
                if isReady && !wasReady {
                    self.notifier.notify(title: "VoiceIME", body: "準備ができました")
                }
                hadKeyboardPermissions = hasKeyboardPermissions
                wasReady = isReady
            }
        }
    }

    private func restoreIdleOrEngineState() {
        guard !sessionState.isBusy else { return }
        if engineClient.isReady {
            updateUIState(
                iconState: .idle,
                statusText: "待機中",
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: uiState.lastResultText
            )
        } else {
            handleEngineStateChange(engineClient.state)
        }
    }

    private func updateUIState(
        iconState: AppIconState,
        statusText: String,
        hotkeyMode: HotkeyMode,
        screenTextStatus: ScreenTextStatus? = nil,
        lastResultText: String?
    ) {
        uiState = AppUIState(
            iconState: iconState,
            statusText: statusText,
            hotkeyMode: hotkeyMode,
            screenTextStatus: screenTextStatus ?? uiState.screenTextStatus,
            isOverlayEnabled: overlayStateMachine.isEnabled,
            overlayState: overlayStateMachine.displayState,
            lastResultText: lastResultText
        )
    }

    // MARK: - Overlay Helpers

    private func handleAudioLevel(_ level: Float, sessionId: String) {
        guard overlayStateMachine.isEnabled,
              case let .recording(activeId, _, _) = sessionState,
              activeId == sessionId else {
            return
        }
        onAudioLevelChange?(level)
    }

    private func recordOverlayEvent(_ event: OverlayEvent) {
        let transition = overlayStateMachine.apply(event)
        if transition.shouldCancelAutoHide {
            cancelOverlayAutoHideTask()
        }
        if let schedule = transition.autoHideSchedule {
            scheduleOverlayAutoHide(schedule)
        }
    }

    private func applyOverlayEvent(_ event: OverlayEvent) {
        recordOverlayEvent(event)
        refreshUIStateForOverlay()
    }

    private func refreshUIStateForOverlay() {
        updateUIState(
            iconState: uiState.iconState,
            statusText: uiState.statusText,
            hotkeyMode: uiState.hotkeyMode,
            lastResultText: uiState.lastResultText
        )
    }

    private func scheduleOverlayAutoHide(_ schedule: OverlayAutoHideSchedule) {
        cancelOverlayAutoHideTask()
        let token: UInt64
        let delay: Duration
        switch schedule {
        case let .done(t):
            token = t
            delay = doneAutoHideDelay
        case let .error(t):
            token = t
            delay = errorAutoHideDelay
        case let .notice(t):
            token = t
            delay = OverlayMetrics.noticeAutoHideDelay
        }
        overlayAutoHideTask = Task { [weak self] in
            if delay > .zero {
                try? await Task.sleep(for: delay)
            }
            guard let self, !Task.isCancelled else { return }
            self.applyOverlayEvent(.autoHideTimerFired(token: token))
        }
    }

    private func cancelOverlayAutoHideTask() {
        overlayAutoHideTask?.cancel()
        overlayAutoHideTask = nil
    }

    private func ensureTempDirectory() {
        try? FileManager.default.createDirectory(
            at: tempDirectory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
    }

    private func cleanupTempFiles(for sessionId: String) {
        guard let files = trackedWavFiles.removeValue(forKey: sessionId) else { return }
        deleteFiles(files)
    }

    /// 録音中・処理中の一時WAVと、訂正のために残していた直前の発話の一時WAVをすべて消す。
    private func cleanupAllTempFiles() {
        let all = trackedWavFiles.values.flatMap { $0 }
        trackedWavFiles.removeAll()
        deleteFiles(all)
        releaseLastUtterance()
    }

    private func deleteFiles(_ urls: [URL]) {
        for url in urls {
            try? FileManager.default.removeItem(at: url)
        }
    }

    // MARK: - Timing Helpers

    private func clearSessionTiming(for sessionId: String) {
        if activeSessionTiming?.sessionId == sessionId {
            activeSessionTiming = nil
        }
    }

    private func takeSessionTiming(for sessionId: String) -> SessionTiming? {
        guard let timing = activeSessionTiming, timing.sessionId == sessionId else {
            return nil
        }
        activeSessionTiming = nil
        return timing
    }

    private func recordSessionTiming(
        _ timing: SessionTiming,
        resultAt: Duration,
        pasteStartAt: Duration?,
        keystrokeSentAt: Duration?,
        pasteEndAt: Duration?,
        engineTotalLatencyS: Double?,
        pasteOutcome: PasteOutcome
    ) {
        guard let releaseAt = timing.releaseAt,
              let stopAt = timing.stopAt,
              let finishSentAt = timing.finishSentAt else {
            return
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

        let record = AppTimingRecord(
            timestamp: AppTimingRecord.iso8601Timestamp(),
            sessionId: timing.sessionId,
            releaseToStopS: AppTimingRecord.durationSeconds(from: releaseAt, to: stopAt),
            stopToFinishSentS: AppTimingRecord.durationSeconds(from: stopAt, to: finishSentAt),
            finishSentToResultS: AppTimingRecord.durationSeconds(from: finishSentAt, to: resultAt),
            resultToPasteStartS: resultToPasteStartS,
            pasteToKeystrokeS: pasteToKeystrokeS,
            pasteS: pasteS,
            releaseToKeystrokeS: releaseToKeystrokeS,
            totalLatencyS: sanitizedEngineLatency,
            recordingDurationS: AppTimingRecord.durationSeconds(from: timing.recordingStartedAt, to: releaseAt),
            segmentCount: timing.segmentCount,
            pasteResult: pasteResult,
            pasteFallbackReason: pasteFallbackReason,
            screenTextS: timing.screenTextS,
            screenTextChars: timing.screenTextChars
        )
        timingRecorder.record(record)
    }
}
