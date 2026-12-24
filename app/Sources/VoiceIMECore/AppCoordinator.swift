import AppKit
import Foundation
import os

/// 録音・区間分割・認識エンジン通信・宛先照合付き貼り付け・状態表示を統合する司令塔。
@MainActor
public final class AppCoordinator {
    private nonisolated static let logger = Logger(subsystem: "com.voiceime.app", category: "AppCoordinator")
    /// 「録音中の表示」のオン／オフを`UserDefaults`へ保存するキー。メニューの初期表示でも同じ値を読む。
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

    /// メニューバーと録音表示へ渡す現在の状態。値が変わったときだけ`onUIStateChange`で知らせる。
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

    /// `uiState`の変化をアプリ側へ伝え、メニューバーと録音表示を描き直してもらう呼び先。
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

    /// 区間化とWAV書き出しを届いた順に1つずつ行う直列キュー。`RecordingPipeline`の状態はこのキューの上だけで変える。
    private let audioQueue = DispatchQueue(label: "com.voiceime.app.audio-pipeline")
    /// `audioQueue`で作ったイベントを、順序を保ってメインアクターへ渡す送り口。
    private let pipelineContinuation: AsyncStream<AudioPipelineEvent>.Continuation
    private var pipelineConsumerTask: Task<Void, Never>?

    private var sessionCounter: Int = 0
    private var sessionState: SessionState = .idle
    private var activeSessionTiming: SessionTiming?
    /// 画面の文字を待っている間の`start`と、その後に送る命令。待っていなければ`nil`。
    private var pendingStart: PendingStartState?
    /// キャンセルや異常終了後に遅れて到着したWAVを漏れなく消せるようセッション単位で追跡する。
    private var trackedWavFiles: [String: [URL]] = [:]
    private var hotkeyStarted = false
    private var permissionRetryTask: Task<Void, Never>?
    private var startupPermissionTask: Task<Void, Never>?
    private var wakeObservers: [NSObjectProtocol] = []
    private var overlayStateMachine: OverlayStateMachine
    private var overlayAutoHideTask: Task<Void, Never>?
    /// 訂正の小窓と、訂正の対象になる直前の発話を受け持つ。
    private let quickFix: QuickFixController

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
        self.quickFix = QuickFixController(
            engineClient: engineClient,
            pasteController: pasteController,
            presenter: quickFixPresenter,
            draftDelay: quickFixDraftDelay,
            refocusDelay: repastePreDelay,
            notify: { title, body in notifier.notify(title: title, body: body) }
        )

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
        quickFix.close()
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
        quickFix.close()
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
        if quickFix.isPresenting {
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
        guard !sessionState.isBusy else { return }
        quickFix.open()
    }

    /// 直前の発話を手放し、残しておいた一時WAVを消す。次の発話の結果を受け取ったときとアプリ終了時に呼ぶ。
    private func releaseLastUtterance() {
        deleteFiles(quickFix.takeLastUtteranceFiles())
    }

    // MARK: - Audio Pipeline Consumer

    /// 音声パイプラインのイベントを1つのTaskで順に受け取り、区間と`finish`が前後しないようにする。
    private func startPipelineConsumer(_ stream: AsyncStream<AudioPipelineEvent>) {
        pipelineConsumerTask = Task { [weak self] in
            for await event in stream {
                guard let self, !Task.isCancelled else { break }
                self.handlePipelineEvent(event)
            }
        }
    }

    /// パイプラインのイベントを、エンジンへの送信、録音の中断、停止後の仕上げへ振り分ける。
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

    /// 権限とエンジンの準備を確かめ、貼り付けの宛先を覚えてマイク録音を始める。
    /// 画面の文字を使う場合は録音を先に進め、エンジンへの`start`は文字の読み取りか時間切れの後に送る。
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

    /// マイクを止めて`.finishing`へ移り、残りの音声の区間化を`audioQueue`へ積む。
    /// その完了イベントを受けた`completeStopRecording`が`finish`を送る。画面の文字を待っている間は保留し、`finishPendingStart`が`start`の後に送る。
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
            pipeline.finish(flushedTail: flushedTail, continuation: continuation)
        }
    }

    /// 録音中のセッションを破棄し、一時WAVを消して待機へ戻す。`start`を送る前なら、エンジンへ`cancel`は送らない。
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

    /// 録音側から届いた音声を受け、音量はメインアクターへ、区間化は`audioQueue`へ渡す。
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
            pipeline.process(samples: samples, continuation: continuation)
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

    /// 確定した区間を、録音中か停止処理中の同じセッションの場合だけエンジンへ送る。
    /// 取り消し後や別のセッションに遅れて届いた区間は、送らずにWAVを消す。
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

    /// 停止後の区間化が終わったときに、残りの区間、`finish`の順でエンジンへ送り、結果待ちへ移る。`start`を送る前なら、同じ順で送信待ちへ積む。
    /// WAVの書き出し失敗、エンジン停止、発話なしの場合は、送らずにセッションを片付ける。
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

    /// 録音中や停止処理中に起きた録音・WAV書き出し・区間送信の失敗を受け、該当するセッションを中断して知らせる。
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

    /// 保留していた`start`か後続の命令を送れなかったとき、進行段階に応じてセッションを片付けて知らせる。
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

    /// 画面の文字を待たずに送った`start`が失敗したとき、始めたばかりの録音を破棄して知らせる。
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

    /// 該当セッションの`start`待ちを取り消す。`true`ならエンジンは`start`を受け取っていないので、`cancel`を送る必要がない。
    @discardableResult
    private func cancelPendingStartIfMatching(sessionId: String) -> Bool {
        guard let pending = pendingStart, pending.sessionId == sessionId else {
            return false
        }
        pendingStart = nil
        pending.task.cancel()
        return true
    }

    /// アプリの停止やエンジンの異常終了のときに、セッションを問わず`start`待ちを取り消す。
    private func cancelAnyPendingStart() {
        guard let pending = pendingStart else { return }
        pendingStart = nil
        pending.task.cancel()
    }

    // MARK: - Engine Events

    /// 起動キー、訂正の小窓、エンジンからの通知を、この司令塔の処理へつなぐ。初期化時に1回だけ呼ぶ。
    private func wireCallbacks() {
        hotkeyMonitor.isRecordingProvider = { [weak self] in
            self?.sessionState.isRecording ?? false
        }
        hotkeyMonitor.onAction = { [weak self] action in
            self?.handleHotkeyAction(action)
        }

        quickFix.onOverlayEvent = { [weak self] event in
            self?.applyOverlayEvent(event)
        }
        quickFix.isOverlayEnabledProvider = { [weak self] in
            self?.overlayStateMachine.isEnabled ?? true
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

    /// エンジンの起動・再起動・失敗をメニューバーの表示へ反映する。録音や処理の途中で準備完了になっても、その表示は保つ。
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

    /// エンジンの応答を種類ごとの処理へ振り分ける。`request_id`付きのエラーは訂正の命令への応答として扱う。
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
                quickFix.handleError(errorEvent, requestId: requestId)
            } else {
                handleErrorEvent(errorEvent)
            }
        case let .correctionDraft(draft):
            quickFix.handleDraft(draft)
        case let .correctionSaved(saved):
            quickFix.handleSaved(saved)
        }
    }

    /// 録音中の同じセッションの途中結果だけを、録音表示へ反映する。
    private func handlePartialEvent(_ partial: EnginePartialEvent) {
        guard case let .recording(activeId, _, _) = sessionState,
              activeId == partial.sessionId else {
            return
        }
        applyOverlayEvent(.partialReceived(seq: partial.seq, text: partial.text))
    }

    /// 最終結果を受けてセッションを終え、録音開始時の宛先へ貼り付け、訂正の対象として覚える。
    /// 内部のセッション状態は貼り付けの前に`.idle`へ戻す。メニューバーを待機中の表示へ戻すのと計測の記録は、貼り付けの後に行う。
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
        quickFix.rememberLastUtterance(LastUtterance(
            sessionId: result.sessionId,
            pastedText: pasteController.preparedText(textToPaste),
            target: target,
            pasteOutcome: nil,
            wavFiles: retainedWavFiles
        ))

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
                self.quickFix.recordPasteOutcome(outcome, sessionId: result.sessionId)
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
            if let record = sessionTiming?.makeRecord(
                resultAt: resultAt,
                pasteStartAt: pasteStartAt,
                keystrokeSentAt: keystrokeSentAt,
                pasteEndAt: pasteEndAt,
                engineTotalLatencyS: result.totalLatencyS,
                pasteOutcome: pasteOutcome
            ) {
                self.timingRecorder.record(record)
            }
        }
    }

    /// エンジンのエラーで該当セッションを終える。整形前の認識結果が付いていれば、発話を失わないようそれを貼り付ける。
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

    /// エンジンの異常終了を受け、進行中のセッションを片付けて再起動を知らせる。再起動そのものは`EngineClient`が行う。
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

    /// 設定と画面収録の権限から、メニューに出す「画面の文字を使う」の状態を決める。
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

    /// セッションが終わった後の表示を待機中へ戻す。エンジンが準備できていなければ、その状態を表示する。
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

    /// 渡された値と現在の録音表示の状態から`uiState`を作り直す。表示を変える処理は必ずここを通す。
    /// `screenTextStatus`を省くと今の値を保つ。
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

    /// 録音中の同じセッションで録音表示がオンの場合だけ、音量を波形の表示へ伝える。
    private func handleAudioLevel(_ level: Float, sessionId: String) {
        guard overlayStateMachine.isEnabled,
              case let .recording(activeId, _, _) = sessionState,
              activeId == sessionId else {
            return
        }
        onAudioLevelChange?(level)
    }

    /// 録音表示の状態だけを進め、自動で隠す予約を更新する。`uiState`へは反映しないので、直後に`updateUIState`を呼ぶ場面で使う。
    private func recordOverlayEvent(_ event: OverlayEvent) {
        let transition = overlayStateMachine.apply(event)
        if transition.shouldCancelAutoHide {
            cancelOverlayAutoHideTask()
        }
        if let schedule = transition.autoHideSchedule {
            scheduleOverlayAutoHide(schedule)
        }
    }

    /// 録音表示の状態を進め、すぐに`uiState`へ反映する。
    private func applyOverlayEvent(_ event: OverlayEvent) {
        recordOverlayEvent(event)
        refreshUIStateForOverlay()
    }

    /// 他の表示を変えずに、録音表示の現在の状態だけを`uiState`へ反映する。
    private func refreshUIStateForOverlay() {
        updateUIState(
            iconState: uiState.iconState,
            statusText: uiState.statusText,
            hotkeyMode: uiState.hotkeyMode,
            lastResultText: uiState.lastResultText
        )
    }

    /// 完了・エラー・お知らせの表示を、種類ごとの時間が過ぎたら隠す。
    /// 古い予約が新しい表示を消さないよう、予約時の番号を一緒に渡す。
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

    /// 録音の一時WAVを置くフォルダを、本人だけが読める権限で用意する。
    private func ensureTempDirectory() {
        try? FileManager.default.createDirectory(
            at: tempDirectory,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
    }

    /// セッションの一時WAVを追跡から外して消す。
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

    /// 結果まで進まなかったセッションの計測を捨てる。
    private func clearSessionTiming(for sessionId: String) {
        if activeSessionTiming?.sessionId == sessionId {
            activeSessionTiming = nil
        }
    }

    /// 結果を受け取ったセッションの計測を取り出し、次のセッションと混ざらないよう手元から消す。
    private func takeSessionTiming(for sessionId: String) -> SessionTiming? {
        guard let timing = activeSessionTiming, timing.sessionId == sessionId else {
            return nil
        }
        activeSessionTiming = nil
        return timing
    }
}
