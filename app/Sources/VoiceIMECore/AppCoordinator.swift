import Foundation
import os

/// メニューバーアイコンが表す4つの状態。
public enum AppIconState: Sendable, Equatable {
    case idle
    case recording
    case processing
    case error
}

/// メニューバー表示へ渡す現在のアプリ状態スナップショット。
public struct AppUIState: Sendable, Equatable {
    public let iconState: AppIconState
    public let statusText: String
    public let hotkeyMode: HotkeyMode
    public let lastResultText: String?

    public init(
        iconState: AppIconState,
        statusText: String,
        hotkeyMode: HotkeyMode,
        lastResultText: String?
    ) {
        self.iconState = iconState
        self.statusText = statusText
        self.hotkeyMode = hotkeyMode
        self.lastResultText = lastResultText
    }
}

/// 音声パイプラインからメインアクターへ厳密なFIFO順で届けるイベント。
private enum AudioPipelineEvent: Sendable {
    case segment(sessionId: String, seq: Int, url: URL)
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
    var segmenter: AudioSegmenter
    var nextSeq: Int = 0
    var wavFiles: [URL] = []
    var isCancelled: Bool = false

    init(sessionId: String, tempDirectory: URL, config: SegmenterConfig) {
        self.sessionId = sessionId
        self.tempDirectory = tempDirectory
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
}

/// 録音・区間分割・認識エンジン通信・宛先照合付き貼り付け・状態表示を統合する司令塔。
@MainActor
public final class AppCoordinator {
    private nonisolated static let logger = Logger(subsystem: "com.voiceime.app", category: "AppCoordinator")
    private static let hotkeyModeDefaultsKey = "VoiceIME.HotkeyMode"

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

    public private(set) var uiState: AppUIState {
        didSet {
            if uiState != oldValue {
                onUIStateChange?(uiState)
            }
        }
    }

    public var onUIStateChange: ((AppUIState) -> Void)?

    private let engineClient: EngineClient
    private let audioRecorder: AudioRecorderProtocol
    private let hotkeyMonitor: HotkeyMonitoring
    private let pasteController: PasteController
    private let permissionChecker: PermissionChecking
    private let notifier: UserNotifying
    private let segmenterConfig: SegmenterConfig
    private let tempDirectory: URL
    private let userDefaults: UserDefaults?
    private let repastePreDelay: Duration

    private let audioQueue = DispatchQueue(label: "com.voiceime.app.audio-pipeline")
    private let pipelineContinuation: AsyncStream<AudioPipelineEvent>.Continuation
    private var pipelineConsumerTask: Task<Void, Never>?

    private var sessionCounter: Int = 0
    private var sessionState: SessionState = .idle
    /// キャンセルや異常終了後に遅れて到着したWAVを漏れなく消せるようセッション単位で追跡する。
    private var trackedWavFiles: [String: [URL]] = [:]
    private var hotkeyStarted = false
    private var permissionRetryTask: Task<Void, Never>?
    private var startupPermissionTask: Task<Void, Never>?

    public init(
        engineClient: EngineClient,
        audioRecorder: AudioRecorderProtocol = MicrophoneAudioRecorder(),
        hotkeyMonitor: HotkeyMonitoring = CGEventTapHotkeyMonitor(),
        pasteController: PasteController = PasteController(),
        permissionChecker: PermissionChecking = SystemPermissionChecker(),
        notifier: UserNotifying = SystemUserNotifier(),
        segmenterConfig: SegmenterConfig = .default,
        tempDirectory: URL? = nil,
        userDefaults: UserDefaults? = .standard,
        initialHotkeyMode: HotkeyMode? = nil,
        repastePreDelay: Duration = .milliseconds(100)
    ) {
        self.engineClient = engineClient
        self.audioRecorder = audioRecorder
        self.hotkeyMonitor = hotkeyMonitor
        self.pasteController = pasteController
        self.permissionChecker = permissionChecker
        self.notifier = notifier
        self.segmenterConfig = segmenterConfig
        self.tempDirectory = tempDirectory
            ?? FileManager.default.temporaryDirectory.appendingPathComponent("voiceime", isDirectory: true)
        self.userDefaults = userDefaults
        self.repastePreDelay = repastePreDelay

        let (stream, continuation) = AsyncStream<AudioPipelineEvent>.makeStream()
        self.pipelineContinuation = continuation

        let resolvedMode: HotkeyMode
        if let initialHotkeyMode {
            resolvedMode = initialHotkeyMode
        } else if let saved = userDefaults?.string(forKey: Self.hotkeyModeDefaultsKey),
                  let parsed = HotkeyMode(rawValue: saved) {
            resolvedMode = parsed
        } else {
            resolvedMode = .fnHold
        }

        self.hotkeyMonitor.mode = resolvedMode
        self.uiState = AppUIState(
            iconState: .processing,
            statusText: "認識エンジン起動中...",
            hotkeyMode: resolvedMode,
            lastResultText: nil
        )

        wireCallbacks()
        startPipelineConsumer(stream)
    }

    /// エンジン起動・ホットキー監視開始・権限確認を一括で開始する。
    public func start() {
        ensureTempDirectory()
        notifier.requestAuthorizationIfAvailable()
        engineClient.start()

        hotkeyStarted = hotkeyMonitor.start()
        if !hotkeyStarted {
            scheduleHotkeyRetryIfNeeded()
        }

        startupPermissionTask?.cancel()
        startupPermissionTask = Task { [weak self] in
            guard let self else { return }
            _ = await self.permissionChecker.requestMicrophonePermissionIfNeeded()
            guard !Task.isCancelled else { return }
            self.notifyMissingPermissionsIfAny()
            if !self.hotkeyStarted && self.permissionChecker.currentStatus().inputMonitoring {
                self.hotkeyStarted = self.hotkeyMonitor.start()
            }
        }
    }

    /// ホットキー監視と認識エンジンを安全に停止し、残っている一時ファイルを消す。
    public func stop() async {
        startupPermissionTask?.cancel()
        startupPermissionTask = nil
        permissionRetryTask?.cancel()
        permissionRetryTask = nil
        hotkeyMonitor.stop()
        hotkeyStarted = false

        if sessionState.isRecording {
            cancelRecording(sendCancelToEngine: false)
        } else {
            sessionState = .idle
        }
        pipelineContinuation.finish()
        pipelineConsumerTask?.cancel()
        pipelineConsumerTask = nil

        cleanupAllTempFiles()
        await engineClient.stop()
    }

    /// `NSApplicationDelegate.applicationWillTerminate` から呼ぶ同期停止処理。
    public func stopSynchronouslyForAppTermination() {
        startupPermissionTask?.cancel()
        startupPermissionTask = nil
        permissionRetryTask?.cancel()
        permissionRetryTask = nil
        hotkeyMonitor.stop()
        hotkeyStarted = false

        if sessionState.isRecording {
            cancelRecording(sendCancelToEngine: false)
        } else {
            sessionState = .idle
        }
        pipelineContinuation.finish()
        pipelineConsumerTask?.cancel()
        pipelineConsumerTask = nil

        cleanupAllTempFiles()
        engineClient.stopSynchronouslyForAppTermination()
    }

    /// 起動キー方式を切り替えて設定を保存する。
    public func setHotkeyMode(_ mode: HotkeyMode) {
        hotkeyMonitor.mode = mode
        userDefaults?.set(mode.rawValue, forKey: Self.hotkeyModeDefaultsKey)
        if !hotkeyStarted {
            hotkeyStarted = hotkeyMonitor.start()
        }
        updateUIState(
            iconState: uiState.iconState,
            statusText: uiState.statusText,
            hotkeyMode: mode,
            lastResultText: uiState.lastResultText
        )
    }

    /// 直前の認識・整形結果を現在の前面アプリへもう一度貼り付ける。
    public func repasteLastResult() {
        guard let text = uiState.lastResultText, !text.isEmpty else {
            return
        }
        Task { [weak self] in
            guard let self else { return }
            // メニューが閉じてフォーカスが前面アプリへ戻るのを少し待つ。
            if self.repastePreDelay > .zero {
                try? await Task.sleep(for: self.repastePreDelay)
            }
            let outcome = await self.pasteController.paste(text: text, expectedTarget: nil)
            if case let .copiedFallback(reason) = outcome {
                self.notifier.notify(title: "VoiceIME", body: reason.userMessage)
            }
        }
    }

    /// ホットキーイベントに応じた録音開始・停止・取り消しを処理する。
    public func handleHotkeyAction(_ action: HotkeyAction) {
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
        }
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
        guard engineClient.isReady else {
            Self.logger.notice("エンジン準備完了前のため録音開始を無視しました。")
            return
        }

        let permissions = permissionChecker.currentStatus()
        guard permissions.microphone else {
            notifier.notify(title: "VoiceIME 権限の確認", body: RequiredPermission.microphone.guidanceMessage)
            return
        }

        ensureTempDirectory()
        sessionCounter += 1
        let sessionId = String(format: "s-%04d", sessionCounter)
        let target = pasteController.captureTarget()
        let appInfo = target?.appInfo ?? TargetAppInfo(bundleId: "", name: "")

        do {
            try engineClient.send(.start(sessionId: sessionId, app: appInfo))
        } catch {
            notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
            return
        }

        let pipeline = RecordingPipeline(
            sessionId: sessionId,
            tempDirectory: tempDirectory,
            config: segmenterConfig
        )
        sessionState = .recording(sessionId: sessionId, target: target, pipeline: pipeline)
        trackedWavFiles[sessionId] = []

        let continuation = pipelineContinuation
        do {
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
            try? engineClient.send(.cancel(sessionId: sessionId))
            cleanupTempFiles(for: sessionId)
            updateUIState(
                iconState: .error,
                statusText: "録音開始エラー",
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: uiState.lastResultText
            )
            notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
            return
        }

        updateUIState(
            iconState: .recording,
            statusText: "録音中（Escで取り消し）",
            hotkeyMode: uiState.hotkeyMode,
            lastResultText: uiState.lastResultText
        )
    }

    private func stopRecording() {
        guard case let .recording(sessionId, target, pipeline) = sessionState else {
            return
        }

        let flushedTail: [Int16]
        do {
            flushedTail = try audioRecorder.stop()
        } catch {
            sessionState = .idle
            try? engineClient.send(.cancel(sessionId: sessionId))
            cleanupTempFiles(for: sessionId)
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
            return
        }

        // audioQueue上で処理中の先行セグメントも受け取れるよう .finishing 状態で待機する。
        sessionState = .finishing(sessionId: sessionId, target: target)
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
        sessionState = .idle
        audioRecorder.cancel()

        let filesToDelete = audioQueue.sync { () -> [URL] in
            pipeline.isCancelled = true
            return pipeline.wavFiles
        }

        if sendCancelToEngine {
            try? engineClient.send(.cancel(sessionId: sessionId))
        }
        deleteFiles(filesToDelete)
        cleanupTempFiles(for: sessionId)
        restoreIdleOrEngineState()
    }

    private nonisolated func enqueueAudioSamples(
        _ samples: [Int16],
        pipeline: RecordingPipeline,
        continuation: AsyncStream<AudioPipelineEvent>.Continuation
    ) {
        audioQueue.async {
            guard !pipeline.isCancelled else { return }
            let closedSegments = pipeline.segmenter.push(samples: samples)
            guard !closedSegments.isEmpty else { return }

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
            try engineClient.send(.segment(sessionId: sessionId, seq: seq, wavPath: url.path))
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
            sessionState = .idle
            try? engineClient.send(.cancel(sessionId: sessionId))
            cleanupTempFiles(for: sessionId)
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME エラー", body: "一時WAVファイルの書き出しに失敗しました: \(writeErrorMessage)")
            return
        }

        guard engineClient.isReady else {
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
            return
        }

        // 発話区間が1つも確定しなかった（無音のみ等）場合は、空セッションを残さないようcancelして待機へ戻る。
        guard totalSegments > 0 else {
            sessionState = .idle
            try? engineClient.send(.cancel(sessionId: sessionId))
            cleanupTempFiles(for: sessionId)
            restoreIdleOrEngineState()
            return
        }

        do {
            for item in finalSegments {
                try engineClient.send(.segment(sessionId: sessionId, seq: item.seq, wavPath: item.url.path))
            }
            try engineClient.send(.finish(sessionId: sessionId, mode: .formatted))
            sessionState = .awaitingResult(sessionId: sessionId, target: target)
        } catch {
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME エラー", body: error.localizedDescription)
        }
    }

    private func handleRecorderRuntimeError(_ message: String, sessionId: String) {
        switch sessionState {
        case let .recording(activeId, _, _) where activeId == sessionId:
            cancelRecording(sendCancelToEngine: true)
            notifier.notify(title: "VoiceIME 録音エラー", body: message)
        case let .finishing(activeId, _) where activeId == sessionId:
            sessionState = .idle
            try? engineClient.send(.cancel(sessionId: sessionId))
            cleanupTempFiles(for: sessionId)
            restoreIdleOrEngineState()
            notifier.notify(title: "VoiceIME 録音エラー", body: message)
        default:
            break
        }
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
            if !sessionState.isBusy {
                updateUIState(
                    iconState: .idle,
                    statusText: "待機中",
                    hotkeyMode: uiState.hotkeyMode,
                    lastResultText: uiState.lastResultText
                )
            }
        case let .restarting(attempt):
            updateUIState(
                iconState: .error,
                statusText: "エンジン再起動中（\(attempt)回目）...",
                hotkeyMode: uiState.hotkeyMode,
                lastResultText: uiState.lastResultText
            )
        case let .failed(message):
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
        case .partial:
            break
        case let .result(result):
            handleResultEvent(result)
        case let .error(errorEvent):
            handleErrorEvent(errorEvent)
        }
    }

    private func handleResultEvent(_ result: EngineResultEvent) {
        cleanupTempFiles(for: result.sessionId)

        guard case let .awaitingResult(expectedId, target) = sessionState,
              expectedId == result.sessionId else {
            return
        }
        sessionState = .idle

        let textToPaste: String
        if !result.text.isEmpty {
            textToPaste = result.text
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

        Task { [weak self] in
            guard let self else { return }
            if !textToPaste.isEmpty {
                let outcome = await self.pasteController.paste(
                    text: textToPaste,
                    expectedTarget: target
                )
                if case let .copiedFallback(reason) = outcome {
                    self.notifier.notify(title: "VoiceIME", body: reason.userMessage)
                }
            }
            self.restoreIdleOrEngineState()
        }
    }

    private func handleErrorEvent(_ errorEvent: EngineErrorEvent) {
        if let sessionId = errorEvent.sessionId {
            cleanupTempFiles(for: sessionId)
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
                } else {
                    note = "\(errorEvent.message)（整形前の認識結果を貼り付けました）"
                }
                self.notifier.notify(title: "VoiceIME エラー", body: note)
                self.restoreIdleOrEngineState()
            }
        } else {
            notifier.notify(title: "VoiceIME エラー", body: errorEvent.message)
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
        switch sessionState {
        case .recording:
            cancelRecording(sendCancelToEngine: false)
        case let .finishing(sessionId, _), let .awaitingResult(sessionId, _):
            sessionState = .idle
            cleanupTempFiles(for: sessionId)
        case .idle:
            break
        }

        let detail = crash.stderrSummary.isEmpty
            ? "終了コード \(crash.exitStatus)"
            : "終了コード \(crash.exitStatus): \(crash.stderrSummary)"
        notifier.notify(
            title: "VoiceIME 認識エンジン再起動",
            body: "認識エンジンが異常終了したため再起動します（\(detail)）。"
        )
    }

    // MARK: - Helpers

    private func notifyMissingPermissionsIfAny() {
        let status = permissionChecker.currentStatus()
        if let message = status.missingSummaryMessage() {
            notifier.notify(title: "VoiceIME 権限の確認", body: message)
        }
    }

    private func scheduleHotkeyRetryIfNeeded() {
        permissionRetryTask?.cancel()
        permissionRetryTask = Task { [weak self] in
            while let self, !Task.isCancelled, !self.hotkeyStarted {
                try? await Task.sleep(for: .seconds(3))
                guard !Task.isCancelled, !self.hotkeyStarted else { break }
                if self.permissionChecker.currentStatus().inputMonitoring {
                    self.hotkeyStarted = self.hotkeyMonitor.start()
                }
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
        lastResultText: String?
    ) {
        uiState = AppUIState(
            iconState: iconState,
            statusText: statusText,
            hotkeyMode: hotkeyMode,
            lastResultText: lastResultText
        )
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

    private func cleanupAllTempFiles() {
        let all = trackedWavFiles.values.flatMap { $0 }
        trackedWavFiles.removeAll()
        deleteFiles(all)
    }

    private func deleteFiles(_ urls: [URL]) {
        for url in urls {
            try? FileManager.default.removeItem(at: url)
        }
    }
}
