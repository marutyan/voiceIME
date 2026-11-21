import Foundation
import XCTest
import os
@testable import VoiceIMECore

/// テスト用の合成録音器。任意のタイミングでPCMサンプルを流し込める。
final class MockAudioRecorder: AudioRecorderProtocol, @unchecked Sendable {
    var isStarted = false
    var cancelCount = 0
    var stopTailSamples: [Int16] = []
    private var onSamples: (@Sendable ([Int16]) -> Void)?
    private var onError: (@Sendable (String) -> Void)?

    func start(
        onSamples: @escaping @Sendable ([Int16]) -> Void,
        onError: @escaping @Sendable (String) -> Void
    ) throws {
        self.onSamples = onSamples
        self.onError = onError
        self.isStarted = true
    }

    func feed(_ samples: [Int16]) {
        onSamples?(samples)
    }

    func stop() throws -> [Int16] {
        isStarted = false
        let tail = stopTailSamples
        stopTailSamples = []
        return tail
    }

    func cancel() {
        isStarted = false
        cancelCount += 1
    }
}

/// テスト用のホットキーモニター。
@MainActor
final class MockHotkeyMonitor: HotkeyMonitoring {
    var mode: HotkeyMode = .fnHold
    var isRecordingProvider: (() -> Bool)?
    var onAction: ((HotkeyAction) -> Void)?
    var startResult = true
    var startCount = 0
    var stopCount = 0

    func start() -> Bool {
        startCount += 1
        return startResult
    }

    func stop() {
        stopCount += 1
    }
}

/// テスト用の権限チェッカー。
struct MockPermissionChecker: PermissionChecking {
    let status: PermissionStatus

    func currentStatus() -> PermissionStatus {
        status
    }

    func requestMicrophonePermissionIfNeeded() async -> Bool {
        status.microphone
    }
}

/// 実行中に権限状態の変化や画面収録権限リクエスト回数を検証できるテスト用チェッカー。
final class MutableMockPermissionChecker: PermissionChecking, @unchecked Sendable {
    private struct State {
        var status: PermissionStatus
        var screenRecordingRequestCount: Int = 0
    }

    private let state: OSAllocatedUnfairLock<State>

    var status: PermissionStatus {
        get { state.withLock { $0.status } }
        set { state.withLock { $0.status = newValue } }
    }

    var screenRecordingRequestCount: Int {
        state.withLock { $0.screenRecordingRequestCount }
    }

    init(status: PermissionStatus) {
        self.state = OSAllocatedUnfairLock(initialState: State(status: status))
    }

    func currentStatus() -> PermissionStatus {
        state.withLock { $0.status }
    }

    func requestMicrophonePermissionIfNeeded() async -> Bool {
        state.withLock { $0.status.microphone }
    }

    func requestScreenRecordingPermission() -> Bool {
        state.withLock {
            $0.screenRecordingRequestCount += 1
            return $0.status.screenRecording
        }
    }
}

/// テスト用の通知記録器。
@MainActor
final class MockNotifier: UserNotifying {
    struct Entry: Equatable {
        let title: String
        let body: String
    }

    var entries: [Entry] = []

    func requestAuthorizationIfAvailable() {}

    func notify(title: String, body: String) {
        entries.append(Entry(title: title, body: body))
    }
}

/// ホットキー状態機械と、`AppCoordinator`全体の録音→分割→WAV送信→貼り付け→一時ファイル削除フローを検証するテスト。
@MainActor
final class AppCoordinatorTests: XCTestCase {
    private var tempDir: URL!

    override func setUp() async throws {
        try await super.setUp()
        tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("voiceime-coord-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    }

    override func tearDown() async throws {
        if let tempDir {
            try? FileManager.default.removeItem(at: tempDir)
        }
        try await super.tearDown()
    }

    private func makeEngineClient(
        behavior: String = "normal",
        logFile: URL? = nil
    ) throws -> EngineClient {
        guard let scriptURL = Bundle.module.url(
            forResource: "fake_engine",
            withExtension: "py",
            subdirectory: "Fixtures"
        ) else {
            throw NSError(domain: "AppCoordinatorTests", code: 1)
        }
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["FAKE_ENGINE_BEHAVIOR"] = behavior
        if let logFile {
            env["FAKE_ENGINE_LOG_FILE"] = logFile.path
        }
        let config = EngineLaunchConfig(
            executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
            arguments: ["-u", scriptURL.path],
            currentDirectoryURL: tempDir,
            environment: env
        )
        return EngineClient(launchConfig: config, restartBackoffSeconds: [0.05])
    }

    private func parseLoggedMessages(at logFile: URL) throws -> [[String: Any]] {
        guard FileManager.default.fileExists(atPath: logFile.path) else {
            return []
        }
        let lines = try String(contentsOf: logFile, encoding: .utf8)
            .split(separator: "\n")
            .map(String.init)
        return try lines.map { line in
            try XCTUnwrap(
                JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any]
            )
        }
    }

    // MARK: - HotkeyStateMachine Tests

    func testHotkeyStateMachineFnHoldAndEscapeCancel() {
        var sm = HotkeyStateMachine(mode: .fnHold)

        // fn + Command のような他修飾キー併用は録音開始しない。
        XCTAssertNil(sm.handle(.flagsChanged(flags: [.fn, .command]), isRecording: false).action)
        XCTAssertNil(sm.handle(.flagsChanged(flags: [.command]), isRecording: false).action)

        // 単体fn押下で開始、録音中のEscで取り消し、その後のfn解放では終了を送らない。
        XCTAssertEqual(sm.handle(.flagsChanged(flags: [.fn]), isRecording: false).action, .startRecording)
        let escTransition = sm.handle(.keyDown(keyCode: 53, flags: [.fn], isAutoRepeat: false), isRecording: true)
        XCTAssertEqual(escTransition.action, .cancelRecording)
        XCTAssertTrue(escTransition.shouldConsumeEvent)
        XCTAssertNil(sm.handle(.flagsChanged(flags: []), isRecording: false).action)

        // 次のfn押下〜解放は通常どおり開始・停止になる。
        XCTAssertEqual(sm.handle(.flagsChanged(flags: [.fn]), isRecording: false).action, .startRecording)
        XCTAssertEqual(sm.handle(.flagsChanged(flags: []), isRecording: true).action, .stopRecording)
    }

    func testHotkeyStateMachineControlOptionSpaceToggle() {
        var sm = HotkeyStateMachine(mode: .controlOptionSpaceToggle)

        // 余分な修飾キー（Command付き）やオートリピートは無視。
        XCTAssertNil(sm.handle(.keyDown(keyCode: 49, flags: [.control, .option, .command], isAutoRepeat: false), isRecording: false).action)
        XCTAssertNil(sm.handle(.keyDown(keyCode: 49, flags: [.control, .option], isAutoRepeat: true), isRecording: false).action)

        // Control + Option + Space でトグル発火＆イベント消費。
        let toggle = sm.handle(.keyDown(keyCode: 49, flags: [.control, .option], isAutoRepeat: false), isRecording: false)
        XCTAssertEqual(toggle.action, .toggleRecording)
        XCTAssertTrue(toggle.shouldConsumeEvent)

        // 待機中のEscは無視、録音中のEscは取り消し。
        XCTAssertNil(sm.handle(.keyDown(keyCode: 53, flags: [], isAutoRepeat: false), isRecording: false).action)
        XCTAssertEqual(sm.handle(.keyDown(keyCode: 53, flags: [], isAutoRepeat: false), isRecording: true).action, .cancelRecording)
    }

    // MARK: - End-to-End Coordinator Tests

    func testRecordingFlowWritesWavPastesResultAndDeletesTempWavAfterResult() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let hotkey = MockHotkeyMonitor()
        let board = MockPasteboardClient(initialSnapshot: PasteboardSnapshot(items: [
            PasteboardItemSnapshot(entries: [PasteboardEntry(type: "public.utf8-plain-text", data: Data("元の値".utf8))]),
        ]))
        let target = PasteTarget(
            pid: 4242,
            bundleId: "com.apple.TextEdit",
            appName: "TextEdit",
            focusedElement: FocusedElementHandle("doc-1" as CFString)
        )
        let inputDriver = MockPasteInputDriver()
        var pastedText: String?
        inputDriver.onSendCommandV = {
            if let data = board.currentSnapshot.items.first?.entries.first(where: { $0.type == "public.utf8-plain-text" })?.data {
                pastedText = String(data: data, encoding: .utf8)
            }
        }
        let pasteController = PasteController(
            pasteboard: board,
            targetProvider: MockTargetProvider(target: target),
            inputDriver: inputDriver,
            restoreDelay: .milliseconds(5)
        )
        let notifier = MockNotifier()
        let wavDir = tempDir.appendingPathComponent("wavs", isDirectory: true)

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: hotkey,
            pasteController: pasteController,
            permissionChecker: MockPermissionChecker(status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)),
            notifier: notifier,
            tempDirectory: wavDir,
            userDefaults: nil,
            initialHotkeyMode: .fnHold,
            repastePreDelay: .zero
        )

        // ready前は録音開始が受け付けられないこと。
        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertFalse(recorder.isStarted)

        let readyExp = expectation(description: "engine ready")
        let doneExp = expectation(description: "result pasted and returned idle")
        var becameReady = false
        var finishedFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !finishedFulfilled && state.iconState == .idle && state.lastResultText != nil {
                finishedFulfilled = true
                doneExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        // 録音開始 → 冒頭300ms無音 + 発話500ms + 無音600ms（1区間確定）+ 発話300ms → 録音終了
        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertEqual(coordinator.uiState.iconState, .recording)
        XCTAssertTrue(recorder.isStarted)

        var pcm: [Int16] = []
        pcm.append(contentsOf: repeatElement(0, count: 15 * 320))    // 300ms校正
        pcm.append(contentsOf: repeatElement(4000, count: 25 * 320)) // 500ms発話1
        pcm.append(contentsOf: repeatElement(0, count: 30 * 320))    // 600ms無音 → seq 0確定
        pcm.append(contentsOf: repeatElement(4000, count: 15 * 320)) // 300ms発話2 → finishでseq 1確定
        recorder.feed(pcm)

        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneExp], timeout: 5.0)

        XCTAssertEqual(pastedText, "整形済み(0,1):wav_ok=true")
        XCTAssertEqual(coordinator.uiState.lastResultText, "整形済み(0,1):wav_ok=true")
        XCTAssertEqual(inputDriver.sendCommandVCallCount, 1)
        // 元のクリップボードが復元されていること。
        XCTAssertEqual(board.currentSnapshot.items.first?.entries.first?.data, Data("元の値".utf8))
        // 結果受信後に一時WAVファイルがすべて削除されていること。
        let remaining = (try? FileManager.default.contentsOfDirectory(atPath: wavDir.path)) ?? []
        XCTAssertTrue(remaining.isEmpty, "一時WAVが残っています: \(remaining)")

        await coordinator.stop()
    }

    func testEngineErrorWithRawTextPastesRawTextAndNotifies() async throws {
        let engine = try makeEngineClient(behavior: "error_with_raw")
        let recorder = MockAudioRecorder()
        let board = MockPasteboardClient()
        let target = PasteTarget(pid: 10, focusedElement: FocusedElementHandle("f" as CFString))
        let driver = MockPasteInputDriver()
        var pastedText: String?
        driver.onSendCommandV = {
            if let data = board.currentSnapshot.items.first?.entries.first(where: { $0.type == "public.utf8-plain-text" })?.data {
                pastedText = String(data: data, encoding: .utf8)
            }
        }
        let notifier = MockNotifier()

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: board,
                targetProvider: MockTargetProvider(target: target),
                inputDriver: driver,
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)),
            notifier: notifier,
            tempDirectory: tempDir.appendingPathComponent("wavs-raw", isDirectory: true),
            userDefaults: nil,
            initialHotkeyMode: .fnHold
        )

        let readyExp = expectation(description: "ready")
        let finishedExp = expectation(description: "error handled")
        var becameReady = false
        var finishedFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !finishedFulfilled && state.iconState == .idle && state.lastResultText == "えーと 整形前の文" {
                finishedFulfilled = true
                finishedExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)

        await fulfillment(of: [finishedExp], timeout: 5.0)
        XCTAssertEqual(pastedText, "えーと 整形前の文")
        XCTAssertEqual(driver.sendCommandVCallCount, 1)
        XCTAssertTrue(notifier.entries.contains(where: { $0.body.contains("整形タイムアウト") }))

        await coordinator.stop()
    }

    func testMissingPermissionsTriggerGuidanceNotificationOnStart() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let notifier = MockNotifier()
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: MockAudioRecorder(),
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: nil),
                inputDriver: MockPasteInputDriver()
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: false, accessibility: false, inputMonitoring: false)
            ),
            notifier: notifier,
            tempDirectory: tempDir.appendingPathComponent("wavs-perm", isDirectory: true),
            userDefaults: nil
        )

        coordinator.start()
        // 非同期の権限チェック完了を少し待つ。
        try await Task.sleep(for: .milliseconds(150))

        XCTAssertTrue(notifier.entries.contains(where: {
            $0.body.contains("マイク") && $0.body.contains("アクセシビリティ") && $0.body.contains("入力監視")
        }))

        await coordinator.stop()
    }

    func testEngineErrorWithoutRawTextDoesNotPasteAndNotifies() async throws {
        let engine = try makeEngineClient(behavior: "error_without_raw")
        let recorder = MockAudioRecorder()
        let board = MockPasteboardClient()
        let target = PasteTarget(pid: 20, focusedElement: FocusedElementHandle("f" as CFString))
        let driver = MockPasteInputDriver()
        let notifier = MockNotifier()

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: board,
                targetProvider: MockTargetProvider(target: target),
                inputDriver: driver,
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)),
            notifier: notifier,
            tempDirectory: tempDir.appendingPathComponent("wavs-err", isDirectory: true),
            userDefaults: nil
        )

        let readyExp = expectation(description: "ready")
        let returnedIdleExp = expectation(description: "returned idle after error")
        var becameReady = false
        var enteredProcessing = false
        var finished = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && state.iconState == .processing {
                enteredProcessing = true
            } else if enteredProcessing && !finished && state.iconState == .idle {
                finished = true
                returnedIdleExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)

        await fulfillment(of: [returnedIdleExp], timeout: 5.0)
        XCTAssertEqual(driver.sendCommandVCallCount, 0)
        XCTAssertNil(coordinator.uiState.lastResultText)
        XCTAssertTrue(notifier.entries.contains(where: { $0.body.contains("認識に失敗しました") }))

        await coordinator.stop()
    }

    func testEscapeCancelDeletesTempWavsAndSendsCancel() async throws {
        let logFile = tempDir.appendingPathComponent("cancel-engine.log")
        guard let scriptURL = Bundle.module.url(
            forResource: "fake_engine",
            withExtension: "py",
            subdirectory: "Fixtures"
        ) else {
            XCTFail("fake_engine.py が見つかりません")
            return
        }
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["FAKE_ENGINE_LOG_FILE"] = logFile.path
        let engine = EngineClient(
            launchConfig: EngineLaunchConfig(
                executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
                arguments: ["-u", scriptURL.path],
                currentDirectoryURL: tempDir,
                environment: env
            ),
            restartBackoffSeconds: [0.05]
        )

        let recorder = MockAudioRecorder()
        let wavDir = tempDir.appendingPathComponent("wavs-cancel", isDirectory: true)
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 1)),
                inputDriver: MockPasteInputDriver()
            ),
            permissionChecker: MockPermissionChecker(status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)),
            notifier: MockNotifier(),
            tempDirectory: wavDir,
            userDefaults: nil
        )

        let readyExp = expectation(description: "ready")
        var becameReady = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        var pcm: [Int16] = []
        pcm.append(contentsOf: repeatElement(0, count: 15 * 320))    // 300ms校正
        pcm.append(contentsOf: repeatElement(4000, count: 20 * 320)) // 400ms発話
        pcm.append(contentsOf: repeatElement(0, count: 30 * 320))    // 600ms無音で1区間書き出し
        recorder.feed(pcm)
        try await Task.sleep(for: .milliseconds(50))

        coordinator.handleHotkeyAction(.cancelRecording)
        XCTAssertEqual(coordinator.uiState.iconState, .idle)
        XCTAssertEqual(recorder.cancelCount, 1)

        await coordinator.stop()

        let remaining = (try? FileManager.default.contentsOfDirectory(atPath: wavDir.path)) ?? []
        XCTAssertTrue(remaining.isEmpty, "取り消し後に一時WAVが残っています: \(remaining)")

        let logText = try String(contentsOf: logFile, encoding: .utf8)
        XCTAssertTrue(logText.contains("\"cancel\""))
        XCTAssertFalse(logText.contains("\"finish\""))
    }

    func testRepasteLastResultPastesEvenWhenTargetHasChanged() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let board = MockPasteboardClient()
        let targetProvider = MockTargetProvider(
            target: PasteTarget(pid: 100, focusedElement: FocusedElementHandle("win-1" as CFString))
        )
        let driver = MockPasteInputDriver()
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: board,
                targetProvider: targetProvider,
                inputDriver: driver,
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)),
            notifier: MockNotifier(),
            tempDirectory: tempDir.appendingPathComponent("wavs-repaste", isDirectory: true),
            userDefaults: nil,
            repastePreDelay: .zero
        )

        let readyExp = expectation(description: "ready")
        let doneExp = expectation(description: "done")
        var becameReady = false
        var doneFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !doneFulfilled && state.iconState == .idle && state.lastResultText != nil {
                doneFulfilled = true
                doneExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneExp], timeout: 5.0)
        XCTAssertEqual(driver.sendCommandVCallCount, 1)

        // 別アプリへ切り替えた後でも「最後の結果をもう一度貼る」で貼れること。
        targetProvider.target = PasteTarget(pid: 999, focusedElement: FocusedElementHandle("other-app" as CFString))
        coordinator.repasteLastResult()
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(driver.sendCommandVCallCount, 2)

        await coordinator.stop()
    }

    // MARK: - Screen Text Context Tests

    func testRecordingSendsScreenTextInStartAndPreservesCommandOrder() async throws {
        let logFile = tempDir.appendingPathComponent("screen-ok.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let board = MockPasteboardClient()
        let target = PasteTarget(
            pid: 5150,
            bundleId: "com.apple.dt.Xcode",
            appName: "Xcode",
            focusedElement: FocusedElementHandle("editor-1" as CFString)
        )
        let driver = MockPasteInputDriver()
        let capturer = MockWindowImageCapturer(delay: .milliseconds(25))
        let recognizer = MockImageTextRecognizer(delay: .milliseconds(25)) {
            ["  Qwen3.5-0.8B  ", "", "Hungarian Matching", "PyTorch DataLoader"]
        }
        let reader = ScreenTextReader(capturer: capturer, recognizer: recognizer)

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: board,
                targetProvider: MockTargetProvider(target: target),
                inputDriver: driver,
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(
                    microphone: true,
                    accessibility: true,
                    inputMonitoring: true,
                    screenRecording: true
                )
            ),
            notifier: MockNotifier(),
            screenTextReader: reader,
            tempDirectory: tempDir.appendingPathComponent("wavs-screen-ok", isDirectory: true),
            userDefaults: nil,
            screenTextTimeout: .milliseconds(300),
            repastePreDelay: .zero
        )

        XCTAssertTrue(coordinator.isScreenTextEnabled)
        XCTAssertEqual(coordinator.uiState.screenTextStatus, .enabled)
        XCTAssertEqual(coordinator.uiState.screenTextStatus.menuTitle, "画面の文字を使う（オン）")

        let readyExp = expectation(description: "ready")
        let doneExp = expectation(description: "done")
        var becameReady = false
        var doneFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !doneFulfilled && state.iconState == .idle && state.lastResultText != nil {
                doneFulfilled = true
                doneExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        // 録音開始はOCRの完了を待たず即座に開始されること。
        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertTrue(recorder.isStarted)
        XCTAssertEqual(coordinator.uiState.iconState, .recording)

        // OCR実行中に音声が入り終了しても start -> segment -> finish の順序が保たれること。
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)

        await fulfillment(of: [doneExp], timeout: 5.0)
        XCTAssertEqual(coordinator.uiState.lastResultText, "整形済み(0):wav_ok=true")
        XCTAssertEqual(driver.sendCommandVCallCount, 1)
        XCTAssertEqual(capturer.lastPreferredPid, 5150)

        await coordinator.stop()

        let messages = try parseLoggedMessages(at: logFile)
        let types = messages.compactMap { $0["type"] as? String }
        XCTAssertEqual(types, ["start", "segment", "finish", "shutdown"])
        XCTAssertEqual(
            messages[0]["screen_text"] as? String,
            "Qwen3.5-0.8B\nHungarian Matching\nPyTorch DataLoader"
        )
    }

    func testRecordingTimesOutScreenTextAndSendsStartWithoutScreenText() async throws {
        let logFile = tempDir.appendingPathComponent("screen-timeout.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let driver = MockPasteInputDriver()
        let target = PasteTarget(pid: 600, bundleId: "com.apple.Preview", appName: "Preview")

        let capturer = MockWindowImageCapturer()
        let recognizer = MockImageTextRecognizer(blockingSleepSeconds: 1.0) {
            ["遅すぎるOCR結果"]
        }
        let reader = ScreenTextReader(capturer: capturer, recognizer: recognizer)

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: target),
                inputDriver: driver,
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(
                    microphone: true,
                    accessibility: true,
                    inputMonitoring: true,
                    screenRecording: true
                )
            ),
            notifier: MockNotifier(),
            screenTextReader: reader,
            tempDirectory: tempDir.appendingPathComponent("wavs-screen-timeout", isDirectory: true),
            userDefaults: nil,
            screenTextTimeout: .milliseconds(60),
            repastePreDelay: .zero
        )

        let readyExp = expectation(description: "ready")
        let doneExp = expectation(description: "done")
        var becameReady = false
        var doneFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !doneFulfilled && state.iconState == .idle && state.lastResultText != nil {
                doneFulfilled = true
                doneExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        let clock = ContinuousClock()
        let startedAt = clock.now
        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertTrue(recorder.isStarted)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)

        await fulfillment(of: [doneExp], timeout: 5.0)
        let elapsed = clock.now - startedAt
        // 1.0秒かかるOCRを待ち続けず、60msタイムアウト後に完了していること。
        XCTAssertLessThan(elapsed, .milliseconds(800))
        XCTAssertEqual(driver.sendCommandVCallCount, 1)

        await coordinator.stop()

        let messages = try parseLoggedMessages(at: logFile)
        let types = messages.compactMap { $0["type"] as? String }
        XCTAssertEqual(types, ["start", "segment", "finish", "shutdown"])
        XCTAssertFalse(messages[0].keys.contains("screen_text"))
    }

    func testRecordingOmitsScreenTextWhenOcrIsEmpty() async throws {
        let logFile = tempDir.appendingPathComponent("screen-empty.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let reader = ScreenTextReader(
            capturer: MockWindowImageCapturer(),
            recognizer: MockImageTextRecognizer { ["  ", "\n"] }
        )

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 700)),
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(
                    microphone: true,
                    accessibility: true,
                    inputMonitoring: true,
                    screenRecording: true
                )
            ),
            notifier: MockNotifier(),
            screenTextReader: reader,
            tempDirectory: tempDir.appendingPathComponent("wavs-screen-empty", isDirectory: true),
            userDefaults: nil,
            screenTextTimeout: .milliseconds(300),
            repastePreDelay: .zero
        )

        let readyExp = expectation(description: "ready")
        let doneExp = expectation(description: "done")
        var becameReady = false
        var doneFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !doneFulfilled && state.iconState == .idle && state.lastResultText != nil {
                doneFulfilled = true
                doneExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneExp], timeout: 5.0)

        await coordinator.stop()

        let messages = try parseLoggedMessages(at: logFile)
        let startMsg = try XCTUnwrap(messages.first)
        XCTAssertEqual(startMsg["type"] as? String, "start")
        XCTAssertFalse(startMsg.keys.contains("screen_text"))
    }

    func testMissingScreenRecordingPermissionContinuesWithoutScreenTextAndUpdatesMenuStatus() async throws {
        let logFile = tempDir.appendingPathComponent("screen-noperm.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let notifier = MockNotifier()
        let capturer = MockWindowImageCapturer()
        let reader = ScreenTextReader(
            capturer: capturer,
            recognizer: MockImageTextRecognizer { ["読まれないはず"] }
        )
        let permissions = MutableMockPermissionChecker(
            status: PermissionStatus(
                microphone: true,
                accessibility: true,
                inputMonitoring: true,
                screenRecording: false
            )
        )

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 800)),
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: permissions,
            notifier: notifier,
            screenTextReader: reader,
            tempDirectory: tempDir.appendingPathComponent("wavs-screen-noperm", isDirectory: true),
            userDefaults: nil,
            repastePreDelay: .zero
        )

        // 既定はオンだが権限が無いため「権限なし」になること。
        XCTAssertTrue(coordinator.isScreenTextEnabled)
        XCTAssertEqual(coordinator.uiState.screenTextStatus, .permissionMissing)
        XCTAssertEqual(coordinator.uiState.screenTextStatus.menuTitle, "画面の文字を使う（権限なし）")

        let readyExp = expectation(description: "ready")
        let doneExp = expectation(description: "done")
        var becameReady = false
        var doneFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !doneFulfilled && state.iconState == .idle && state.lastResultText != nil {
                doneFulfilled = true
                doneExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneExp], timeout: 5.0)

        // 権限なしでも録音・貼り付けは継続し、画面撮影は実行されず screen_text 欄も出ない。
        XCTAssertEqual(capturer.callCount, 0)
        XCTAssertEqual(coordinator.uiState.lastResultText, "整形済み(0):wav_ok=true")

        // 権限要求メニューを実行するとチェッカーへ委譲され案内通知が出る。
        coordinator.requestScreenRecordingPermission()
        XCTAssertEqual(permissions.screenRecordingRequestCount, 1)
        XCTAssertTrue(notifier.entries.contains(where: { $0.body.contains("画面収録") }))

        // 権限が付与された後に再確認すると「オン」へ遷移する。
        permissions.status = PermissionStatus(
            microphone: true,
            accessibility: true,
            inputMonitoring: true,
            screenRecording: true
        )
        coordinator.refreshScreenRecordingPermission()
        XCTAssertEqual(coordinator.uiState.screenTextStatus, .enabled)
        XCTAssertEqual(coordinator.uiState.screenTextStatus.menuTitle, "画面の文字を使う（オン）")

        await coordinator.stop()

        let messages = try parseLoggedMessages(at: logFile)
        let startMsg = try XCTUnwrap(messages.first)
        XCTAssertEqual(startMsg["type"] as? String, "start")
        XCTAssertFalse(startMsg.keys.contains("screen_text"))
    }

    func testScreenTextMenuTogglePersistsToUserDefaultsAndSkipsCaptureWhenDisabled() async throws {
        let suiteName = "com.voiceime.tests.screen-toggle.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let logFile = tempDir.appendingPathComponent("screen-disabled.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let capturer = MockWindowImageCapturer()
        let reader = ScreenTextReader(
            capturer: capturer,
            recognizer: MockImageTextRecognizer { ["オフなので読まれない"] }
        )
        let permissions = MockPermissionChecker(
            status: PermissionStatus(
                microphone: true,
                accessibility: true,
                inputMonitoring: true,
                screenRecording: true
            )
        )

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 900)),
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: permissions,
            notifier: MockNotifier(),
            screenTextReader: reader,
            tempDirectory: tempDir.appendingPathComponent("wavs-screen-off", isDirectory: true),
            userDefaults: defaults,
            repastePreDelay: .zero
        )

        XCTAssertTrue(coordinator.isScreenTextEnabled)
        XCTAssertEqual(coordinator.uiState.screenTextStatus, .enabled)

        coordinator.toggleScreenTextEnabled()
        XCTAssertFalse(coordinator.isScreenTextEnabled)
        XCTAssertEqual(coordinator.uiState.screenTextStatus, .disabled)
        XCTAssertEqual(coordinator.uiState.screenTextStatus.menuTitle, "画面の文字を使う（オフ）")

        let readyExp = expectation(description: "ready")
        let doneExp = expectation(description: "done")
        var becameReady = false
        var doneFulfilled = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !doneFulfilled && state.iconState == .idle && state.lastResultText != nil {
                doneFulfilled = true
                doneExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneExp], timeout: 5.0)

        XCTAssertEqual(capturer.callCount, 0)
        await coordinator.stop()

        let messages = try parseLoggedMessages(at: logFile)
        XCTAssertEqual(messages.first?["type"] as? String, "start")
        XCTAssertFalse(messages.first?.keys.contains("screen_text") == true)

        // 再起動相当で同じ UserDefaults から生成した場合、オフ設定が引き継がれること。
        let restored = AppCoordinator(
            engineClient: try makeEngineClient(behavior: "normal"),
            audioRecorder: MockAudioRecorder(),
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: nil),
                inputDriver: MockPasteInputDriver()
            ),
            permissionChecker: permissions,
            notifier: MockNotifier(),
            screenTextReader: reader,
            tempDirectory: tempDir.appendingPathComponent("wavs-screen-restored", isDirectory: true),
            userDefaults: defaults
        )
        XCTAssertFalse(restored.isScreenTextEnabled)
        XCTAssertEqual(restored.uiState.screenTextStatus, .disabled)

        restored.toggleScreenTextEnabled()
        XCTAssertTrue(restored.isScreenTextEnabled)
        XCTAssertEqual(restored.uiState.screenTextStatus, .enabled)
    }

    func testEscapeCancelWhileScreenTextIsPendingDoesNotSendStartOrFinish() async throws {
        let logFile = tempDir.appendingPathComponent("screen-cancel.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let wavDir = tempDir.appendingPathComponent("wavs-screen-cancel", isDirectory: true)
        let reader = ScreenTextReader(
            capturer: MockWindowImageCapturer(delay: .seconds(2)),
            recognizer: MockImageTextRecognizer { ["キャンセルされるので送られない"] }
        )

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 950)),
                inputDriver: MockPasteInputDriver()
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(
                    microphone: true,
                    accessibility: true,
                    inputMonitoring: true,
                    screenRecording: true
                )
            ),
            notifier: MockNotifier(),
            screenTextReader: reader,
            tempDirectory: wavDir,
            userDefaults: nil,
            screenTextTimeout: .milliseconds(300)
        )

        let readyExp = expectation(description: "ready")
        var becameReady = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        coordinator.handleHotkeyAction(.startRecording)
        try await Task.sleep(for: .milliseconds(20))
        coordinator.handleHotkeyAction(.cancelRecording)

        XCTAssertEqual(coordinator.uiState.iconState, .idle)
        XCTAssertEqual(recorder.cancelCount, 1)

        // 元のタイムアウト時間を超えても、取り消したセッションの start は送られないこと。
        try await Task.sleep(for: .milliseconds(100))
        await coordinator.stop()

        let messages = try parseLoggedMessages(at: logFile)
        let types = messages.compactMap { $0["type"] as? String }
        XCTAssertFalse(types.contains("start"))
        XCTAssertFalse(types.contains("finish"))
    }
}
