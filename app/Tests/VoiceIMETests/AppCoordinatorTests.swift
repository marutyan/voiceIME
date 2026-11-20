import Foundation
import XCTest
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

    private func makeEngineClient(behavior: String = "normal") throws -> EngineClient {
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
        let config = EngineLaunchConfig(
            executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
            arguments: ["-u", scriptURL.path],
            currentDirectoryURL: tempDir,
            environment: env
        )
        return EngineClient(launchConfig: config, restartBackoffSeconds: [0.05])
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
}
