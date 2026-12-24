import AppKit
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
    var onStart: (() -> Void)?

    func start() -> Bool {
        startCount += 1
        onStart?()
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

    func requestPermission(_ permission: RequiredPermission) {}

    func openSettings(for permission: RequiredPermission) {}
}

/// 権限状態を切り替え、権限の要求と設定画面を開く呼び出しを記録するテスト用チェッカー。
final class MutableMockPermissionChecker: PermissionChecking, @unchecked Sendable {
    /// 現在の権限状態とリクエストの履歴を、テストでまとめて検証できるようにする。
    private struct State {
        var status: PermissionStatus
        var screenRecordingRequestCount: Int = 0
        var requestedPermissions: [RequiredPermission] = []
        var openedSettings: [RequiredPermission] = []
    }

    private let state: OSAllocatedUnfairLock<State>

    var status: PermissionStatus {
        get { state.withLock { $0.status } }
        set { state.withLock { $0.status = newValue } }
    }

    var screenRecordingRequestCount: Int {
        state.withLock { $0.screenRecordingRequestCount }
    }

    var requestedPermissions: [RequiredPermission] {
        state.withLock { $0.requestedPermissions }
    }

    var openedSettings: [RequiredPermission] {
        state.withLock { $0.openedSettings }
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

    func requestPermission(_ permission: RequiredPermission) {
        state.withLock { $0.requestedPermissions.append(permission) }
    }

    func openSettings(for permission: RequiredPermission) {
        state.withLock { $0.openedSettings.append(permission) }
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

/// 画面を出さずに、訂正の小窓の操作を試験から行うための代わり。
@MainActor
final class MockQuickFixPresenter: QuickFixPresenting {
    private(set) var isPresenting = false
    private(set) var presentedTexts: [String] = []
    private(set) var suggestionsHistory: [[CorrectionSuggestion]] = []
    private var handlers: QuickFixPanelHandlers?
    var onShowSuggestions: (([CorrectionSuggestion]) -> Void)?

    func present(originalText: String, handlers: QuickFixPanelHandlers) {
        isPresenting = true
        presentedTexts.append(originalText)
        self.handlers = handlers
    }

    func showSuggestions(_ suggestions: [CorrectionSuggestion]) {
        suggestionsHistory.append(suggestions)
        onShowSuggestions?(suggestions)
    }

    func dismiss() {
        isPresenting = false
        handlers = nil
    }

    /// 本人が文を書き換えたことにする。
    func edit(_ text: String) {
        handlers?.onTextChange(text)
    }

    /// Enterで確定したことにする。小窓は閉じてから呼び先を呼ぶ。
    func commit(_ text: String, glossaryAdditions: [GlossaryEntry] = []) {
        let onCommit = handlers?.onCommit
        dismiss()
        onCommit?(QuickFixSubmission(correctedText: text, glossaryAdditions: glossaryAdditions))
    }
}

/// テスト用の処理時間記録器。ファイルへ書かずメモリ上に記録を保持する。
final class MockAppTimingRecorder: AppTimingRecording, Sendable {
    private let state = OSAllocatedUnfairLock(initialState: [AppTimingRecord]())

    var records: [AppTimingRecord] {
        state.withLock { $0 }
    }

    func record(_ timing: AppTimingRecord) {
        state.withLock { $0.append(timing) }
    }
}

/// 呼ばれるたびに指定済みの単調増加時刻を順に返すテスト用の偽の時計。
final class ScriptedMonotonicClock: MonotonicClocking, Sendable {
    private struct State {
        var instants: [Duration]
        var index: Int = 0
    }

    private let state: OSAllocatedUnfairLock<State>

    init(instants: [Duration]) {
        self.state = OSAllocatedUnfairLock(initialState: State(instants: instants))
    }

    func now() -> Duration {
        state.withLock { s in
            guard !s.instants.isEmpty else { return .zero }
            let current = s.instants[min(s.index, s.instants.count - 1)]
            if s.index < s.instants.count {
                s.index += 1
            }
            return current
        }
    }

    var callCount: Int {
        state.withLock { $0.index }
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
        logFile: URL? = nil,
        wavDigestFile: URL? = nil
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
        if let wavDigestFile {
            env["FAKE_ENGINE_WAV_DIGEST_FILE"] = wavDigestFile.path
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
        XCTAssertNil(sm.handle(.flagsChanged(flags: [.fn, .command]), isRecording: false, at: 0).action)
        XCTAssertNil(sm.handle(.flagsChanged(flags: [.command]), isRecording: false, at: 0).action)

        // 単体fn押下で開始、録音中のEscで取り消し、その後のfn解放では終了を送らない。
        XCTAssertEqual(sm.handle(.flagsChanged(flags: [.fn]), isRecording: false, at: 0).action, .startRecording)
        let escTransition = sm.handle(.keyDown(keyCode: 53, flags: [.fn], isAutoRepeat: false), isRecording: true, at: 0)
        XCTAssertEqual(escTransition.action, .cancelRecording)
        XCTAssertTrue(escTransition.shouldConsumeEvent)
        XCTAssertNil(sm.handle(.flagsChanged(flags: []), isRecording: false, at: 0).action)

        // 次のfn押下〜解放は通常どおり開始・停止になる。
        XCTAssertEqual(sm.handle(.flagsChanged(flags: [.fn]), isRecording: false, at: 0).action, .startRecording)
        XCTAssertEqual(sm.handle(.flagsChanged(flags: []), isRecording: true, at: 0).action, .stopRecording)
    }

    func testHotkeyStateMachineControlOptionSpaceToggle() {
        var sm = HotkeyStateMachine(mode: .controlOptionSpaceToggle)

        // 余分な修飾キー（Command付き）やオートリピートは無視。
        XCTAssertNil(sm.handle(.keyDown(keyCode: 49, flags: [.control, .option, .command], isAutoRepeat: false), isRecording: false, at: 0).action)
        XCTAssertNil(sm.handle(.keyDown(keyCode: 49, flags: [.control, .option], isAutoRepeat: true), isRecording: false, at: 0).action)

        // Control + Option + Space でトグル発火＆イベント消費。
        let toggle = sm.handle(.keyDown(keyCode: 49, flags: [.control, .option], isAutoRepeat: false), isRecording: false, at: 0)
        XCTAssertEqual(toggle.action, .toggleRecording)
        XCTAssertTrue(toggle.shouldConsumeEvent)

        // 待機中のEscは無視、録音中のEscは取り消し。
        XCTAssertNil(sm.handle(.keyDown(keyCode: 53, flags: [], isAutoRepeat: false), isRecording: false, at: 0).action)
        XCTAssertEqual(sm.handle(.keyDown(keyCode: 53, flags: [], isAutoRepeat: false), isRecording: true, at: 0).action, .cancelRecording)
    }

    func testHotkeyStateMachineControlOptionHold() {
        var sm = HotkeyStateMachine(mode: .controlOptionHold)

        // 片方だけ、またはCommand併用では録音を始めない。
        XCTAssertNil(sm.handle(.flagsChanged(flags: [.control]), isRecording: false, at: 0).action)
        XCTAssertNil(sm.handle(.flagsChanged(flags: [.control, .option, .command]), isRecording: false, at: 0).action)
        XCTAssertNil(sm.handle(.flagsChanged(flags: []), isRecording: false, at: 0).action)

        // 両方そろうと開始、250ms以上押してからどちらかを離すと終了。イベントは消費しない。
        XCTAssertNil(sm.handle(.flagsChanged(flags: [.control]), isRecording: false, at: 1.0).action)
        let start = sm.handle(.flagsChanged(flags: [.control, .option]), isRecording: false, at: 1.0)
        XCTAssertEqual(start.action, .startRecording)
        XCTAssertFalse(start.shouldConsumeEvent)
        XCTAssertEqual(sm.handle(.flagsChanged(flags: [.option]), isRecording: true, at: 3.0).action, .stopRecording)
        XCTAssertNil(sm.handle(.flagsChanged(flags: []), isRecording: false, at: 3.0).action)

        // 押している間にほかのキーを打つとショートカットとみなして取り消し、離しても終了を送らない。
        XCTAssertEqual(sm.handle(.flagsChanged(flags: [.control, .option]), isRecording: false, at: 5.0).action, .startRecording)
        let shortcut = sm.handle(.keyDown(keyCode: 123, flags: [.control, .option], isAutoRepeat: false), isRecording: true, at: 5.05)
        XCTAssertEqual(shortcut.action, .cancelRecording)
        XCTAssertFalse(shortcut.shouldConsumeEvent)
        XCTAssertNil(sm.handle(.flagsChanged(flags: []), isRecording: false, at: 5.1).action)

        // 録音中のEscは取り消し、その後に離しても終了を送らない。
        XCTAssertEqual(sm.handle(.flagsChanged(flags: [.control, .option]), isRecording: false, at: 7.0).action, .startRecording)
        XCTAssertEqual(sm.handle(.keyDown(keyCode: 53, flags: [.control, .option], isAutoRepeat: false), isRecording: true, at: 7.05).action, .cancelRecording)
        XCTAssertNil(sm.handle(.flagsChanged(flags: []), isRecording: false, at: 7.1).action)
    }

    /// Control + Option を押して離すまでの時刻を指定して1回分の押下を流し、押したときと離したときの操作を返す。
    private func tap(
        _ sm: inout HotkeyStateMachine,
        pressAt: TimeInterval,
        releaseAt: TimeInterval
    ) -> (press: HotkeyAction?, release: HotkeyAction?) {
        let press = sm.handle(.flagsChanged(flags: [.control, .option]), isRecording: false, at: pressAt).action
        let release = sm.handle(.flagsChanged(flags: []), isRecording: true, at: releaseAt).action
        return (press, release)
    }

    /// 250ms未満の短押しは録音を音なしで取り消し、350ms以内の2回目の短押しで小窓を開く。
    func testHotkeyStateMachineControlOptionShortPressAndDoubleTap() {
        var sm = HotkeyStateMachine(mode: .controlOptionHold)

        // 短押し1回：押した瞬間は通常どおり録音を始め、離すと音なしの取り消し。
        let single = tap(&sm, pressAt: 10.0, releaseAt: 10.1)
        XCTAssertEqual(single.press, .startRecording)
        XCTAssertEqual(single.release, .cancelShortPress)

        // 1回目を離してから350ms以内に2回目を押し、それも短押しなら小窓を開く。
        let second = tap(&sm, pressAt: 10.3, releaseAt: 10.4)
        XCTAssertEqual(second.press, .startRecording)
        XCTAssertEqual(second.release, .openQuickFix)

        // 2連打が成立した後の短押しは、新しい1回目として扱う。
        XCTAssertEqual(tap(&sm, pressAt: 10.6, releaseAt: 10.7).release, .cancelShortPress)
    }

    /// 2連打にならない場合：間隔が350msを超える、2回目が長押し、しきい値ちょうどの押下。
    func testHotkeyStateMachineControlOptionDoubleTapBoundaries() {
        // 間隔が350msを超えると、2回目も単独の短押しとして取り消すだけにする。
        var slow = HotkeyStateMachine(mode: .controlOptionHold)
        XCTAssertEqual(tap(&slow, pressAt: 0.0, releaseAt: 0.1).release, .cancelShortPress)
        XCTAssertEqual(tap(&slow, pressAt: 0.46, releaseAt: 0.5).release, .cancelShortPress)
        // 350ms以内なら2連打になる。
        XCTAssertEqual(tap(&slow, pressAt: 0.84, releaseAt: 0.9).release, .openQuickFix)

        // 2回目を250ms以上押した場合は、今どおりの録音として終了する。
        var longSecond = HotkeyStateMachine(mode: .controlOptionHold)
        XCTAssertEqual(tap(&longSecond, pressAt: 0.0, releaseAt: 0.1).release, .cancelShortPress)
        XCTAssertEqual(tap(&longSecond, pressAt: 0.2, releaseAt: 0.45).release, .stopRecording)
        // 長押しの後の短押しは2連打の2回目にならない。
        XCTAssertEqual(tap(&longSecond, pressAt: 0.5, releaseAt: 0.6).release, .cancelShortPress)

        // 250ms以上の長押しは今どおり録音を止める。
        var long = HotkeyStateMachine(mode: .controlOptionHold)
        XCTAssertEqual(tap(&long, pressAt: 0.0, releaseAt: 0.25).release, .stopRecording)
        XCTAssertEqual(tap(&long, pressAt: 1.0, releaseAt: 4.0).release, .stopRecording)

        // Escで取り消した押下は2連打の1回目に数えない。
        var escaped = HotkeyStateMachine(mode: .controlOptionHold)
        XCTAssertEqual(tap(&escaped, pressAt: 0.0, releaseAt: 0.1).release, .cancelShortPress)
        XCTAssertEqual(escaped.handle(.flagsChanged(flags: [.control, .option]), isRecording: false, at: 0.2).action, .startRecording)
        XCTAssertEqual(escaped.handle(.keyDown(keyCode: 53, flags: [.control, .option], isAutoRepeat: false), isRecording: true, at: 0.22).action, .cancelRecording)
        XCTAssertNil(escaped.handle(.flagsChanged(flags: []), isRecording: false, at: 0.25).action)
        XCTAssertEqual(tap(&escaped, pressAt: 0.3, releaseAt: 0.35).release, .cancelShortPress)
    }

    /// fnの方式と切り替え方式は、短く押しても2連打の判定をしない。
    func testHotkeyStateMachineOtherModesIgnoreTapTiming() {
        var fn = HotkeyStateMachine(mode: .fnHold)
        for (pressAt, releaseAt) in [(0.0, 0.05), (0.1, 0.15)] {
            XCTAssertEqual(fn.handle(.flagsChanged(flags: [.fn]), isRecording: false, at: pressAt).action, .startRecording)
            XCTAssertEqual(fn.handle(.flagsChanged(flags: []), isRecording: true, at: releaseAt).action, .stopRecording)
        }
        var toggle = HotkeyStateMachine(mode: .controlOptionSpaceToggle)
        XCTAssertNil(toggle.handle(.flagsChanged(flags: [.control, .option]), isRecording: false, at: 0).action)
        XCTAssertNil(toggle.handle(.flagsChanged(flags: []), isRecording: false, at: 0.05).action)
        XCTAssertNil(toggle.handle(.flagsChanged(flags: [.control, .option]), isRecording: false, at: 0.1).action)
        XCTAssertNil(toggle.handle(.flagsChanged(flags: []), isRecording: false, at: 0.15).action)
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
            timingRecorder: MockAppTimingRecorder(),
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
        // 直前の発話の区間WAVは、訂正に使えるよう次の発話の結果まで残ること。
        let retained = ((try? FileManager.default.contentsOfDirectory(atPath: wavDir.path)) ?? []).sorted()
        XCTAssertEqual(retained, ["s-0001-0.wav", "s-0001-1.wav"])

        // アプリの停止で、残していた一時WAVも消えること。
        await coordinator.stop()
        let remaining = (try? FileManager.default.contentsOfDirectory(atPath: wavDir.path)) ?? []
        XCTAssertTrue(remaining.isEmpty, "一時WAVが残っています: \(remaining)")
    }

    /// Mac本体と画面の復帰を受け、エンジンが録音待機中のときだけ読み戻しを依頼する。
    func testWakeRequestsModelPrewarmOnlyWhileEngineIsReadyAndIdle() async throws {
        try await verifyWakeRequests(engineBehavior: "normal", expectedCount: 2)
        try await verifyWakeRequests(engineBehavior: "legacy_ready", expectedCount: 0)
    }

    /// 復帰時の読み戻しに対応するエンジンと旧版の両方で、録音の前後に届く通知を試す。
    private func verifyWakeRequests(engineBehavior: String, expectedCount: Int) async throws {
        let logFile = tempDir.appendingPathComponent("wake-\(engineBehavior).log")
        let recorder = MockAudioRecorder()
        let coordinator = AppCoordinator(
            engineClient: try makeEngineClient(behavior: engineBehavior, logFile: logFile),
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wake-wavs", isDirectory: true),
            userDefaults: nil
        )
        let ready = expectation(description: "engine ready")
        var becameReady = false
        coordinator.onUIStateChange = { state in
            if !becameReady, state.iconState == .idle, state.statusText == "待機中" {
                becameReady = true
                ready.fulfill()
            }
        }

        let workspace = NSWorkspace.shared
        let notifications = workspace.notificationCenter
        coordinator.start()
        notifications.post(name: NSWorkspace.didWakeNotification, object: workspace)
        await fulfillment(of: [ready], timeout: 5)
        coordinator.onUIStateChange = nil

        notifications.post(name: NSWorkspace.didWakeNotification, object: workspace)
        notifications.post(name: NSWorkspace.screensDidWakeNotification, object: workspace)
        XCTAssertFalse(recorder.isStarted)

        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertTrue(recorder.isStarted)
        notifications.post(name: NSWorkspace.didWakeNotification, object: workspace)
        await coordinator.stop()
        notifications.post(name: NSWorkspace.screensDidWakeNotification, object: workspace)

        let messages = try parseLoggedMessages(at: logFile)
        let prewarmRequests = messages.filter { $0["type"] as? String == "prewarm" }
        XCTAssertEqual(prewarmRequests.count, expectedCount)
        XCTAssertTrue(prewarmRequests.allSatisfy { $0.count == 1 })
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
            timingRecorder: MockAppTimingRecorder(),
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

    /// 権限不足で監視できなくても、すべて許可した後に監視を再開して通知することを確かめる。
    func testMissingPermissionsTriggerStartupGuidanceAndHotkeyRetryAfterGrant() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let notifier = MockNotifier()
        let hotkeyMonitor = MockHotkeyMonitor()
        hotkeyMonitor.startResult = false
        let permissions = MutableMockPermissionChecker(
            status: PermissionStatus(microphone: false, accessibility: false, inputMonitoring: false)
        )
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: MockAudioRecorder(),
            hotkeyMonitor: hotkeyMonitor,
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: nil),
                inputDriver: MockPasteInputDriver()
            ),
            permissionChecker: permissions,
            notifier: notifier,
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-perm", isDirectory: true),
            userDefaults: nil
        )

        coordinator.start()
        // 非同期の権限チェック完了を少し待つ。
        try await Task.sleep(for: .milliseconds(150))

        XCTAssertTrue(notifier.entries.contains(where: {
            $0.body.contains("マイク") && $0.body.contains("アクセシビリティ") && $0.body.contains("入力監視")
        }))
        XCTAssertEqual(hotkeyMonitor.startCount, 1)
        XCTAssertFalse(notifier.entries.contains(where: { $0.body == "準備ができました" }))
        XCTAssertEqual(coordinator.missingRequiredPermissions, [.microphone, .accessibility, .inputMonitoring])

        let started = expectation(description: "権限付与後に起動キーの監視を開始")
        hotkeyMonitor.onStart = { started.fulfill() }
        hotkeyMonitor.startResult = true
        permissions.status = PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
        await fulfillment(of: [started], timeout: 5)
        XCTAssertEqual(hotkeyMonitor.startCount, 2)
        XCTAssertTrue(notifier.entries.contains(where: { $0.body == "準備ができました" }))
        XCTAssertTrue(coordinator.missingRequiredPermissions.isEmpty)
        await coordinator.stop()
    }

    /// 録音開始を試すたびに、全ての不足権限を要求して設定画面を一つだけ開くことを確かめる。
    func testRecordingAttemptsRequestMissingPermissionsAndOpenOnlyFirstSetting() async throws {
        let recorder = MockAudioRecorder()
        let hotkeyMonitor = MockHotkeyMonitor()
        let notifier = MockNotifier()
        let permissions = MutableMockPermissionChecker(
            status: PermissionStatus(microphone: false, accessibility: false, inputMonitoring: false)
        )
        let coordinator = AppCoordinator(
            engineClient: try makeEngineClient(),
            audioRecorder: recorder,
            hotkeyMonitor: hotkeyMonitor,
            permissionChecker: permissions,
            notifier: notifier,
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir,
            userDefaults: nil
        )

        hotkeyMonitor.onAction?(.startRecording)
        XCTAssertFalse(recorder.isStarted)
        XCTAssertEqual(permissions.requestedPermissions, [.microphone, .accessibility, .inputMonitoring])
        XCTAssertEqual(permissions.openedSettings, [.microphone])
        XCTAssertEqual(
            coordinator.uiState.overlayState,
            .error(message: "Permission needed")
        )

        hotkeyMonitor.onAction?(.toggleRecording)
        XCTAssertFalse(recorder.isStarted)
        XCTAssertEqual(permissions.requestedPermissions, [
            .microphone, .accessibility, .inputMonitoring, .microphone, .accessibility, .inputMonitoring,
        ])
        XCTAssertEqual(permissions.openedSettings, [.microphone, .microphone])
        XCTAssertEqual(notifier.entries.count, 2)

        // メニューを選んだ時点でマイクが許可済みなら、次の優先順位の設定を開く。
        permissions.status = PermissionStatus(microphone: true, accessibility: false, inputMonitoring: false)
        coordinator.requestMissingRequiredPermissions()
        XCTAssertEqual(permissions.requestedPermissions.suffix(2), [.accessibility, .inputMonitoring])
        XCTAssertEqual(permissions.openedSettings, [.microphone, .microphone, .accessibility])
        XCTAssertFalse(recorder.isStarted)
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
            timingRecorder: MockAppTimingRecorder(),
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

    /// 整形が成功して空文字列を返したとき（つなぎ言葉だけの発話）は、認識結果「ええと」を貼り付けない。
    func testEmptyFormattedResultDoesNotPasteRawText() async throws {
        let engine = try makeEngineClient(behavior: "empty_result")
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
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-empty", isDirectory: true),
            userDefaults: nil
        )

        let readyExp = expectation(description: "ready")
        let returnedIdleExp = expectation(description: "returned idle after empty result")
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
            timingRecorder: MockAppTimingRecorder(),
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
            timingRecorder: MockAppTimingRecorder(),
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
            timingRecorder: MockAppTimingRecorder(),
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
        XCTAssertEqual(types, ["prewarm", "start", "segment", "finish", "shutdown"])
        XCTAssertEqual(
            messages[1]["screen_text"] as? String,
            "Qwen3.5-0.8B\nHungarian Matching\nPyTorch DataLoader"
        )
    }

    func testRecordingTimesOutScreenTextAndSendsStartWithoutScreenText() async throws {
        let logFile = tempDir.appendingPathComponent("screen-timeout.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let driver = MockPasteInputDriver()
        let target = PasteTarget(
            pid: 600, bundleId: "com.apple.Preview", appName: "Preview",
            focusedElement: FocusedElementHandle("doc" as CFString)
        )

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
            timingRecorder: MockAppTimingRecorder(),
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
        XCTAssertEqual(types, ["prewarm", "start", "segment", "finish", "shutdown"])
        XCTAssertFalse(messages[1].keys.contains("screen_text"))
    }

    func testRecordingOmitsScreenTextWhenOcrIsEmpty() async throws {
        let logFile = tempDir.appendingPathComponent("screen-empty.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let reader = ScreenTextReader(
            capturer: MockWindowImageCapturer(),
            recognizer: MockImageTextRecognizer { ["  ", "\n"] },
            accessibilityReader: nil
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
            timingRecorder: MockAppTimingRecorder(),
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
        let types = messages.compactMap { $0["type"] as? String }
        XCTAssertEqual(types, ["prewarm", "start", "segment", "finish", "shutdown"])
        XCTAssertFalse(messages[1].keys.contains("screen_text"))
    }

    func testRecordingWithScreenTextSkipsPrewarmForLegacyEngine() async throws {
        let logFile = tempDir.appendingPathComponent("screen-legacy-prewarm.log")
        let engine = try makeEngineClient(behavior: "legacy_ready", logFile: logFile)
        let recorder = MockAudioRecorder()
        let reader = ScreenTextReader(
            capturer: MockWindowImageCapturer(delay: .milliseconds(25)),
            recognizer: MockImageTextRecognizer(delay: .milliseconds(25)) { ["Qwen3.5-0.8B"] }
        )

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 701)),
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
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-screen-legacy-prewarm", isDirectory: true),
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
        let types = messages.compactMap { $0["type"] as? String }
        XCTAssertEqual(types, ["start", "segment", "finish", "shutdown"])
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
            timingRecorder: MockAppTimingRecorder(),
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
            timingRecorder: MockAppTimingRecorder(),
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

    // MARK: - Overlay State & Layout Tests

    func testOverlayMetricsMatchMuseMock() {
        // 試作と同じ数値を直接使い、寸法や色の変更を検出する。
        XCTAssertEqual(OverlayMetrics.pillSize, CGSize(width: 152, height: 48))
        XCTAssertEqual(OverlayMetrics.avatar, 40)
        XCTAssertEqual(OverlayMetrics.avatarInset, 4)
        XCTAssertEqual(OverlayMetrics.avatarTop, 3)
        XCTAssertEqual(OverlayMetrics.barsLeft, 54)
        XCTAssertEqual(OverlayMetrics.barCount, 20)
        XCTAssertEqual(OverlayMetrics.barWidth, 2)
        XCTAssertEqual(OverlayMetrics.barPitch, 4.4)
        XCTAssertEqual(OverlayMetrics.barMax, 20)
        XCTAssertEqual(OverlayMetrics.barMin, 1.5)
        XCTAssertEqual(OverlayMetrics.pillBackground, OverlayRGBAColor(red: 33 / 255, green: 33 / 255, blue: 33 / 255, alpha: 0.92))
        XCTAssertEqual(OverlayMetrics.pillBorder, OverlayRGBAColor(red: 1, green: 1, blue: 1, alpha: 0.10))
        XCTAssertEqual(OverlayMetrics.barColor, OverlayRGBAColor(red: 1, green: 1, blue: 1, alpha: 0.78))
        XCTAssertEqual(OverlayMetrics.pillOpacityDuration, 0.18)
        XCTAssertEqual(OverlayMetrics.pillTransformDuration, 0.22)
        XCTAssertEqual(OverlayMetrics.pillHiddenOffset, 8)
        XCTAssertEqual(OverlayMetrics.pillHiddenScale, 0.92)
        XCTAssertEqual(OverlayMetrics.barTick, 0.09)
        XCTAssertEqual(OverlayMetrics.barAppearanceStagger, 0.012)
        XCTAssertEqual(OverlayMetrics.barOpacityDuration, 0.12)
        XCTAssertEqual(OverlayMetrics.bobDuration, 1.6)
        XCTAssertEqual(OverlayMetrics.thinkDuration, 0.9)
        XCTAssertEqual(OverlayMetrics.hopDuration, 0.36)
        XCTAssertEqual(OverlayMetrics.bottomMarginAboveDock, 14)
        XCTAssertEqual(OverlayMetrics.doneAutoHideDelay, .milliseconds(420))
        XCTAssertEqual(OverlayMetrics.errorAutoHideDelay, .seconds(3))
        XCTAssertEqual(OverlayMetrics.menuTitle(isEnabled: true), "録音中の表示（オン）")
        XCTAssertEqual(OverlayMetrics.menuTitle(isEnabled: false), "録音中の表示（オフ）")
    }

    func testOverlayPanelLayoutAnchorsBottomCenterAboveDock() {
        let visibleFrame = CGRect(x: 0, y: 70, width: 1440, height: 805)
        let canvasSize = CGSize(width: 312, height: 116)
        let bottomInset: CGFloat = 42

        let panelFrame = OverlayPanelLayout.panelFrame(
            canvasSize: canvasSize,
            bottomInset: bottomInset,
            in: visibleFrame
        )
        XCTAssertEqual(panelFrame, CGRect(x: 564, y: 42, width: 312, height: 116))
        XCTAssertEqual(panelFrame.minY + bottomInset, 84)

        let normalFrame = OverlayPanelLayout.pillFrameInCanvas(
            pillSize: CGSize(width: 152, height: 48),
            canvasSize: canvasSize,
            bottomInset: bottomInset
        )
        let errorSize = OverlayPanelLayout.errorPillSize(measuredTextWidth: 100)
        let errorFrame = OverlayPanelLayout.pillFrameInCanvas(
            pillSize: errorSize,
            canvasSize: canvasSize,
            bottomInset: bottomInset
        )
        XCTAssertEqual(normalFrame, CGRect(x: 80, y: 42, width: 152, height: 48))
        XCTAssertEqual(errorFrame, CGRect(x: 73, y: 42, width: 167, height: 48))
        XCTAssertEqual(OverlayPanelLayout.errorPillSize(measuredTextWidth: 80), CGSize(width: 152, height: 48))
        XCTAssertEqual(OverlayPanelLayout.errorPillSize(measuredTextWidth: 300), CGSize(width: 248, height: 48))
    }

    func testOverlayScreenHintSkipsInvisibleAndStripWindows() {
        // 透明な帯（実際に Slack が別の画面の上端に置いていたもの）は手がかりにしない。
        XCTAssertFalse(OverlayPanelLayout.isScreenHintWindow(bounds: CGRect(x: -2607, y: -1050, width: 2560, height: 32), alpha: 0))
        XCTAssertFalse(OverlayPanelLayout.isScreenHintWindow(bounds: CGRect(x: 0, y: 0, width: 2560, height: 32), alpha: 1))
        XCTAssertFalse(OverlayPanelLayout.isScreenHintWindow(bounds: CGRect(x: 0, y: 0, width: 800, height: 600), alpha: 0))
        XCTAssertTrue(OverlayPanelLayout.isScreenHintWindow(bounds: CGRect(x: 0, y: 39, width: 1800, height: 1130), alpha: 1))
        XCTAssertTrue(OverlayPanelLayout.isScreenHintWindow(bounds: CGRect(x: 0, y: 39, width: 740, height: 949), alpha: nil))
    }

    func testOverlayAvatarImageUsesCSSCoverPosition() {
        let wide = OverlayPanelLayout.avatarImageFrame(imageSize: CGSize(width: 200, height: 100))
        XCTAssertEqual(wide, CGRect(x: -24.8, y: 0, width: 80, height: 40))
        let tall = OverlayPanelLayout.avatarImageFrame(imageSize: CGSize(width: 100, height: 200))
        XCTAssertEqual(tall, CGRect(x: 0, y: -22, width: 40, height: 80))
        XCTAssertEqual(OverlayMetrics.avatarImageScale, 1.5)
    }

    func testOverlayPanelLayoutSelectsFrontmostScreenAcrossDisplays() {
        let screens = [
            OverlayPanelLayout.ScreenGeometry(
                frame: CGRect(x: 0, y: 0, width: 1440, height: 900),
                visibleFrame: CGRect(x: 0, y: 70, width: 1440, height: 805)
            ),
            OverlayPanelLayout.ScreenGeometry(
                frame: CGRect(x: 1440, y: 0, width: 1920, height: 1080),
                visibleFrame: CGRect(x: 1440, y: 0, width: 1920, height: 1055)
            ),
        ]

        // サブディスプレイ上にある前面ウィンドウ（CG座標）から index 1 が選ばれること。
        let subWindowCG = CGRect(x: 1600, y: 100, width: 800, height: 600)
        XCTAssertEqual(
            OverlayPanelLayout.selectScreenIndex(
                screens: screens,
                frontmostWindowCGFrame: subWindowCG,
                mainScreenIndex: 0,
                mouseLocation: CGPoint(x: 100, y: 100)
            ),
            1
        )
        // 前面ウィンドウ不明時は mainScreenIndex → mouseLocation → 0 の順でフォールバックすること。
        XCTAssertEqual(
            OverlayPanelLayout.selectScreenIndex(
                screens: screens,
                frontmostWindowCGFrame: nil,
                mainScreenIndex: 1,
                mouseLocation: CGPoint(x: 100, y: 100)
            ),
            1
        )
        XCTAssertEqual(
            OverlayPanelLayout.selectScreenIndex(
                screens: screens,
                frontmostWindowCGFrame: nil,
                mainScreenIndex: nil,
                mouseLocation: CGPoint(x: 1800, y: 300)
            ),
            1
        )
        XCTAssertEqual(
            OverlayPanelLayout.selectScreenIndex(
                screens: screens,
                frontmostWindowCGFrame: nil,
                mainScreenIndex: nil,
                mouseLocation: nil
            ),
            0
        )
    }

    func testOverlayAudioLevelAndWaveformBarHeights() {
        let silentLevel = OverlayAudioLevel.normalizedLevel(from: [Int16](repeating: 0, count: 320))
        XCTAssertEqual(silentLevel, 0, accuracy: 0.0001)
        XCTAssertEqual(
            OverlayAudioLevel.listeningBarHeights(level: Double(silentLevel), phase: 1),
            [CGFloat](repeating: 1.5, count: 20)
        )

        let speechLevel = OverlayAudioLevel.normalizedLevel(from: [Int16](repeating: 4000, count: 320))
        XCTAssertGreaterThan(speechLevel, 0.7)
        XCTAssertLessThan(speechLevel, 0.85)
        let speechBars = OverlayAudioLevel.listeningBarHeights(level: Double(speechLevel), phase: 0)
        XCTAssertEqual(speechBars.count, 20)
        XCTAssertGreaterThan(speechBars[2], speechBars[0])
        XCTAssertTrue(speechBars.allSatisfy { $0 > 1.5 && $0 <= 20 })

        let loudBars = OverlayAudioLevel.listeningBarHeights(level: 1, phase: 3 * .pi / 2)
        XCTAssertEqual(loudBars[0], 20, accuracy: 0.0001)
        XCTAssertGreaterThan(loudBars[0], speechBars[0])

        let wave = OverlayAudioLevel.processingBarHeights(phase: 0)
        let followingWave = OverlayAudioLevel.processingBarHeights(phase: 1)
        XCTAssertEqual(wave.count, 20)
        XCTAssertTrue(wave.allSatisfy { (1.5...6.5).contains($0) })
        XCTAssertGreaterThan(wave[2], wave[3])
        XCTAssertGreaterThan(followingWave[3], followingWave[2])
    }

    func testRecordingCuePCMMatchesBell() {
        let start = RecordingCuePlayer.samples(for: .start)
        let end = RecordingCuePlayer.samples(for: .end)
        XCTAssertEqual(start.count, 5760)
        XCTAssertEqual(end.count, 5760)
        guard start.count == 5760, end.count == 5760 else { return }

        // 16 kHz での 8 ms の立ち上がり、60 ms の遅れ、指数減衰を試作から計算したサンプルで確認する。
        XCTAssertEqual(start[32], -3)
        XCTAssertEqual(start[128], 3473)
        XCTAssertEqual(start[959], 104)
        XCTAssertEqual(start.prefix(960), end.prefix(960))
        XCTAssertEqual(start[1088], -8154)
        XCTAssertEqual(end[1088], -3508)
        XCTAssertEqual(start[5440], -3)
        XCTAssertEqual(end[5440], 3)
    }

    /// マイクに入った開始の合図だけの区間は捨て、声が重なった区間、声だけの区間、録音の途中の区間は残す。
    func testStartCueOnlySegmentIsDiscarded() {
        // 合図の後半が、部屋を通って小さく録れた音。
        let cue = RecordingCuePlayer.samples(for: .start).dropFirst(1600).map { Int16(Double($0) * 0.3) }
        // 声の代わりに、低い声の高さに当たる150Hzとその倍音を重ねた音を使う。
        func voice(level: Double) -> [Int16] {
            (0 ..< cue.count).map { index in
                let phase = 2 * Double.pi * 150 * Double(index) / 16_000
                return Int16((sin(phase) + sin(3 * phase) / 2) * level * 32_767)
            }
        }
        func isCueOnly(_ samples: [Int16], startFrame: Int = 2) -> Bool {
            RecordingPipeline.isStartCueOnly(
                AudioSegment(samples: samples, startFrame: startFrame, endFrame: startFrame + samples.count / 320)
            )
        }

        XCTAssertTrue(isCueOnly(cue))
        // 録音を始めたキー操作の音が、最初の20msに重なっても捨てる。
        XCTAssertTrue(isCueOnly(zip(cue, voice(level: 0.2)).enumerated().map { $0 < 320 ? $1.0 + $1.1 : $1.0 }))
        XCTAssertFalse(isCueOnly(zip(cue, voice(level: 0.05)).map { $0 + $1 }))
        // 合図の方が大きくても、小さい声が続いていれば残す。
        let loudCue = RecordingCuePlayer.samples(for: .start).dropFirst(640).map { Int16(Double($0) * 0.6) }
        XCTAssertFalse(isCueOnly(zip(loudCue, voice(level: 0.02)).map { $0 + $1 }))
        // 合図の成分が無ければ、声が小さくても残す。
        XCTAssertFalse(isCueOnly(voice(level: 0.008)))
        XCTAssertFalse(isCueOnly(cue, startFrame: 10))
    }

    /// 開始の合図だけの区間はWAVにもイベントにもならず、続く発話が最初の区間になる。
    func testPipelineSkipsStartCueAndNumbersSpeechFromZero() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let silence = [Int16](repeating: 0, count: 16_000)
        let speech = (0 ..< 8_000).map { Int16(3_000 * sin(2 * Double.pi * 150 * Double($0) / 16_000)) }

        // 合図の直後に止めた録音では、残りの音声は`finish`で初めて区切られる。
        let cases: [(sounds: [[Int16]], tail: [Int16], expected: Int)] = [
            ([silence], [], 0), ([silence, speech, silence], [], 1), ([], [], 0), ([], silence, 0),
        ]
        for (sounds, tail, expected) in cases {
            let (stream, continuation) = AsyncStream<AudioPipelineEvent>.makeStream()
            let pipeline = RecordingPipeline(
                sessionId: "cue", tempDirectory: directory, config: .default, speculationEnabled: true
            )
            // 開始の合図は、録音の最初の音声として届く。
            for samples in [RecordingCuePlayer.samples(for: .start)] + sounds {
                for start in stride(from: 0, to: samples.count, by: 800) {
                    pipeline.process(
                        samples: Array(samples[start ..< min(start + 800, samples.count)]), continuation: continuation
                    )
                }
            }
            pipeline.finish(flushedTail: tail, continuation: continuation)
            continuation.finish()

            let events = expectation(description: "events")
            Task {
                var numbers: [Int] = []
                var total = -1
                for await event in stream {
                    switch event {
                    case let .segment(_, seq, _), let .speculation(_, seq, _): numbers.append(seq)
                    case let .finished(_, _, totalSegments, _, _): total = totalSegments
                    case .runtimeError: XCTFail("WAVの書き出しに失敗した")
                    }
                }
                XCTAssertEqual(total, expected)
                XCTAssertTrue(numbers.allSatisfy { $0 == 0 })
                XCTAssertEqual(numbers.isEmpty, expected == 0)
                events.fulfill()
            }
            wait(for: [events], timeout: 5)
        }
    }

    func testRecordingCueUsesSavedPreferenceAndDefaultsToOn() throws {
        let suiteName = "com.voiceime.tests.recording-cue.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }

        XCTAssertTrue(RecordingCuePlayer.isEnabled(in: defaults))
        defaults.set(false, forKey: RecordingCuePlayer.enabledDefaultsKey)
        let restored = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        XCTAssertFalse(RecordingCuePlayer.isEnabled(in: restored))
        restored.set(true, forKey: RecordingCuePlayer.enabledDefaultsKey)
        XCTAssertTrue(RecordingCuePlayer.isEnabled(in: defaults))
    }

    func testOverlayPanelConfigurationPreservesFocusAndMousePassthrough() {
        XCTAssertTrue(OverlayPanel.requiredStyleMask.contains(.nonactivatingPanel))
        XCTAssertTrue(OverlayPanel.requiredStyleMask.contains(.borderless))
        XCTAssertTrue(OverlayPanel.requiredCollectionBehavior.contains(.canJoinAllSpaces))
        XCTAssertTrue(OverlayPanel.requiredCollectionBehavior.contains(.fullScreenAuxiliary))

        let panel = OverlayPanel(contentRect: CGRect(x: 0, y: 0, width: 312, height: 116))
        XCTAssertTrue(panel.styleMask.contains(.nonactivatingPanel))
        XCTAssertFalse(panel.canBecomeKey)
        XCTAssertFalse(panel.canBecomeMain)
        XCTAssertTrue(panel.ignoresMouseEvents)
        XCTAssertEqual(panel.level, .floating)
        XCTAssertTrue(panel.collectionBehavior.contains(.canJoinAllSpaces))
        XCTAssertTrue(panel.collectionBehavior.contains(.fullScreenAuxiliary))
        XCTAssertFalse(panel.hidesOnDeactivate)
    }

    func testOverlayStateMachineTransitionsDoneErrorAndToggle() {
        var sm = OverlayStateMachine(isEnabled: true)
        XCTAssertEqual(sm.displayState, .hidden)

        // 録音開始で波形を表示し、途中結果が届いても表示状態を保つ。
        let startTransition = sm.apply(.recordingStarted)
        XCTAssertEqual(startTransition.displayState, .recording)
        XCTAssertTrue(startTransition.shouldCancelAutoHide)

        sm.apply(.partialReceived(seq: 0, text: "区間0"))
        XCTAssertEqual(sm.displayState, .recording)

        sm.apply(.processingStarted)
        XCTAssertEqual(sm.displayState, .processing)
        sm.apply(.partialReceived(seq: 1, text: "遅れた途中結果"))
        XCTAssertEqual(sm.displayState, .processing)

        // 貼り付け成功で完了表示を出し、自動消去を予約する。
        let doneTransition = sm.apply(.pasteSucceeded)
        XCTAssertEqual(doneTransition.displayState, .done)
        guard case let .done(doneToken) = doneTransition.autoHideSchedule else {
            XCTFail("完了の自動消去スケジュールが発行されていません")
            return
        }
        // 古いトークンでは消えず、一致するトークンで非表示になる。
        sm.apply(.autoHideTimerFired(token: doneToken &- 1))
        XCTAssertEqual(sm.displayState, .done)
        sm.apply(.autoHideTimerFired(token: doneToken))
        XCTAssertEqual(sm.displayState, .hidden)

        // 完了表示中に次の録音が即座に始まればタイマーはキャンセルされる。
        let secondDone = sm.apply(.pasteSucceeded)
        guard case let .done(secondToken) = secondDone.autoHideSchedule else {
            XCTFail("2回目の完了スケジュールがありません")
            return
        }
        let nextRec = sm.apply(.recordingStarted)
        XCTAssertTrue(nextRec.shouldCancelAutoHide)
        XCTAssertEqual(nextRec.displayState, .recording)
        sm.apply(.autoHideTimerFired(token: secondToken))
        XCTAssertEqual(sm.displayState, .recording)

        // 表示オフ時は常に .hidden となり、オンへ戻すと進行中状態が復元される。
        sm.apply(.setEnabled(false))
        XCTAssertEqual(sm.displayState, .hidden)
        sm.apply(.setEnabled(true))
        XCTAssertEqual(sm.displayState, .recording)

        // クリップボードへの退避は短い文言で表示され、engineReady では消えない。
        sm.apply(.pasteFallback(.targetChanged))
        XCTAssertEqual(sm.displayState, .error(message: "Copied"))
        sm.apply(.engineReady)
        XCTAssertEqual(sm.displayState, .error(message: "Copied"))

        // エンジン接続エラーは engineReady で自動解除される。
        sm.apply(.errorOccurred(message: "認識エンジンに接続できません", isEngineError: true))
        XCTAssertEqual(sm.displayState, .error(message: "認識エンジンに接続できません"))
        sm.apply(.engineReady)
        XCTAssertEqual(sm.displayState, .hidden)
    }

    func testCoordinatorOverlayLifecycleAudioLevelAndDoneAutoHide() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let target = PasteTarget(
            pid: 3100, bundleId: "com.apple.TextEdit", appName: "TextEdit",
            focusedElement: FocusedElementHandle("doc" as CFString)
        )
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: target),
                inputDriver: MockPasteInputDriver(),
                // クリップボードを戻す待ちを長くし、完了表示がこの待ちの終わりより前に通知されることを確かめる。
                restoreDelay: .milliseconds(1500)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-overlay-flow", isDirectory: true),
            userDefaults: nil,
            repastePreDelay: .zero,
            doneAutoHideDelay: .milliseconds(80),
            errorAutoHideDelay: .milliseconds(80)
        )

        let audioLevelExp = expectation(description: "speech audio level")
        var receivedSpeechLevel = false
        coordinator.onAudioLevelChange = { level in
            if level > 0.5 && !receivedSpeechLevel {
                receivedSpeechLevel = true
                audioLevelExp.fulfill()
            }
        }

        let readyExp = expectation(description: "ready")
        let doneVisibleExp = expectation(description: "done overlay visible")
        let doneHiddenExp = expectation(description: "done overlay auto-hidden")
        var becameReady = false
        var sawProcessing = false
        var sawDone = false
        var hidAfterDone = false

        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if state.overlayState == .processing {
                sawProcessing = true
            } else if sawProcessing && !sawDone && state.overlayState == .done {
                sawDone = true
                doneVisibleExp.fulfill()
            } else if sawDone && !hidAfterDone && state.overlayState == .hidden {
                hidAfterDone = true
                doneHiddenExp.fulfill()
            }
        }

        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)
        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)
        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)

        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertEqual(coordinator.uiState.overlayState, .recording)

        // 発話と無音を送り、実サンプルから音量レベルが通知されることを確認する。
        var pcm: [Int16] = []
        pcm.append(contentsOf: repeatElement(0, count: 15 * 320))
        pcm.append(contentsOf: repeatElement(4000, count: 25 * 320))
        pcm.append(contentsOf: repeatElement(0, count: 30 * 320))
        recorder.feed(pcm)
        await fulfillment(of: [audioLevelExp], timeout: 5.0)
        XCTAssertEqual(coordinator.uiState.overlayState, .recording)

        // 録音終了後は整形と完了の状態を経て、自動消去する。
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneVisibleExp], timeout: 1.0)
        await fulfillment(of: [doneHiddenExp], timeout: 5.0)
        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)

        await coordinator.stop()
    }

    func testCoordinatorOverlayShowsErrorOnMissingMicAndTargetChangedFallback() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let permissions = MutableMockPermissionChecker(
            status: PermissionStatus(microphone: false, accessibility: true, inputMonitoring: true)
        )
        let targetProvider = MockTargetProvider(
            target: PasteTarget(pid: 4001, focusedElement: FocusedElementHandle("doc-a" as CFString))
        )
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: targetProvider,
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: permissions,
            notifier: MockNotifier(),
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-overlay-err", isDirectory: true),
            userDefaults: nil,
            repastePreDelay: .zero,
            doneAutoHideDelay: .milliseconds(60),
            errorAutoHideDelay: .milliseconds(80)
        )

        let readyExp = expectation(description: "ready")
        let targetErrExp = expectation(description: "target changed overlay error")
        var becameReady = false
        var sawTargetErr = false
        coordinator.onUIStateChange = { state in
            if !becameReady && state.iconState == .idle {
                becameReady = true
                readyExp.fulfill()
            } else if becameReady && !sawTargetErr && state.overlayState == .error(message: "Copied") {
                sawTargetErr = true
                targetErrExp.fulfill()
            }
        }

        coordinator.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        // マイク権限なしで録音開始 → エラーピル表示後に自動消去。
        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertEqual(coordinator.uiState.overlayState, .error(message: "Permission needed"))
        try await Task.sleep(for: .milliseconds(150))
        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)

        // マイク権限ありで録音後、宛先変更でコピーフォールバック → エラーピル表示。
        permissions.status = PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        targetProvider.target = PasteTarget(pid: 9999, focusedElement: FocusedElementHandle("doc-b" as CFString))
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [targetErrExp], timeout: 5.0)

        await coordinator.stop()
    }

    func testOverlayMenuTogglePersistsToUserDefaultsAndHidesWhileDisabled() async throws {
        let suiteName = "com.voiceime.tests.overlay-toggle.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let permissions = MockPermissionChecker(
            status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
        )
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 5000)),
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: permissions,
            notifier: MockNotifier(),
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-overlay-pref", isDirectory: true),
            userDefaults: defaults,
            repastePreDelay: .zero
        )

        // 既定はオン。
        XCTAssertTrue(coordinator.isOverlayEnabled)
        XCTAssertTrue(coordinator.uiState.isOverlayEnabled)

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

        // オフに切り替えると録音中でもオーバーレイは非表示のまま。
        coordinator.toggleOverlayEnabled()
        XCTAssertFalse(coordinator.isOverlayEnabled)
        XCTAssertFalse(coordinator.uiState.isOverlayEnabled)

        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertEqual(coordinator.uiState.iconState, .recording)
        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)

        // 録音中にオンへ戻すと即座に録音表示へ切り替わる。
        coordinator.toggleOverlayEnabled()
        XCTAssertEqual(coordinator.uiState.overlayState, .recording)
        coordinator.handleHotkeyAction(.cancelRecording)
        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)

        // 再びオフにして終了し、再起動相当で同じ UserDefaults から復元されること。
        coordinator.setOverlayEnabled(false)
        await coordinator.stop()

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
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-overlay-restored", isDirectory: true),
            userDefaults: defaults
        )
        XCTAssertFalse(restored.isOverlayEnabled)
        XCTAssertFalse(restored.uiState.isOverlayEnabled)
        XCTAssertEqual(restored.uiState.overlayState, .hidden)
    }

    // MARK: - App Timing Log Tests

    func testTimingLogWritesOneJsonlLineWithExpectedFieldsAndSumConsistencyUsingFakeClock() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let board = MockPasteboardClient(initialSnapshot: PasteboardSnapshot(items: [
            PasteboardItemSnapshot(entries: [PasteboardEntry(type: "public.utf8-plain-text", data: Data("元の値".utf8))]),
        ]))
        let target = PasteTarget(
            pid: 6100,
            bundleId: "com.apple.TextEdit",
            appName: "TextEdit",
            focusedElement: FocusedElementHandle("doc-timing" as CFString)
        )
        let timingLogURL = tempDir.appendingPathComponent("nested/app-timings.jsonl")
        let fileRecorder = FileAppTimingRecorder(fileURL: timingLogURL)

        // 1回の音声入力での各計測点（start, release, stop, finishSent, result, pasteStart, keystroke, pasteEnd）を固定値で与える。
        let fakeClock = ScriptedMonotonicClock(instants: [
            .milliseconds(1_000), // recordingStartedAt
            .milliseconds(3_500), // releaseAt (recording_duration_s = 2.50)
            .milliseconds(3_520), // stopAt (release_to_stop_s = 0.02)
            .milliseconds(3_550), // finishSentAt (stop_to_finish_sent_s = 0.03)
            .milliseconds(4_050), // resultAt (finish_sent_to_result_s = 0.50)
            .milliseconds(4_060), // pasteStartAt (result_to_paste_start_s = 0.01)
            .milliseconds(4_100), // keystrokeSentAt (paste_to_keystroke_s = 0.04, release_to_keystroke_s = 0.60)
            .milliseconds(4_350), // pasteEndAt (paste_s = 0.29)
        ])

        let driver = MockPasteInputDriver()
        var logExistedAtCommandV = false
        driver.onSendCommandV = {
            logExistedAtCommandV = FileManager.default.fileExists(atPath: timingLogURL.path)
        }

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
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: fileRecorder,
            clock: fakeClock,
            tempDirectory: tempDir.appendingPathComponent("wavs-timing-fake", isDirectory: true),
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
        var pcm: [Int16] = []
        pcm.append(contentsOf: repeatElement(0, count: 15 * 320))    // 300ms校正
        pcm.append(contentsOf: repeatElement(4000, count: 25 * 320)) // 500ms発話1
        pcm.append(contentsOf: repeatElement(0, count: 30 * 320))    // 600ms無音 → seq 0確定
        pcm.append(contentsOf: repeatElement(4000, count: 15 * 320)) // 300ms発話2 → finishでseq 1確定
        recorder.feed(pcm)
        coordinator.handleHotkeyAction(.stopRecording)

        await fulfillment(of: [doneExp], timeout: 5.0)
        await coordinator.stop()

        // ⌘V 送信時点ではまだ書き込んでおらず、貼り付け完了後に書き込まれていること。
        XCTAssertFalse(logExistedAtCommandV)
        XCTAssertEqual(fakeClock.callCount, 8)
        XCTAssertTrue(FileManager.default.fileExists(atPath: timingLogURL.path))

        // ファイル権限が 0600 であること。
        let attributes = try FileManager.default.attributesOfItem(atPath: timingLogURL.path)
        let posixPermissions = try XCTUnwrap(attributes[.posixPermissions] as? NSNumber)
        XCTAssertEqual(posixPermissions.intValue, 0o600)

        // 1行の JSONL が書かれ、認識文や整形文が含まれていないこと。
        let rawContent = try String(contentsOf: timingLogURL, encoding: .utf8)
        let lines = rawContent.split(separator: "\n").map(String.init)
        XCTAssertEqual(lines.count, 1)
        let line = lines[0]
        XCTAssertFalse(line.contains("整形済み"))
        XCTAssertFalse(line.contains("えーと"))
        XCTAssertFalse(line.contains("区間"))

        let jsonObject = try XCTUnwrap(
            JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any]
        )
        let expectedKeys: Set<String> = [
            "timestamp",
            "session_id",
            "release_to_stop_s",
            "stop_to_finish_sent_s",
            "finish_sent_to_result_s",
            "result_to_paste_start_s",
            "paste_to_keystroke_s",
            "paste_s",
            "release_to_keystroke_s",
            "total_latency_s",
            "recording_duration_s",
            "segment_count",
            "paste_result",
            "screen_text_s",
            "screen_text_chars",
        ]
        XCTAssertEqual(Set(jsonObject.keys), expectedKeys)

        let decoded = try JSONDecoder().decode(AppTimingRecord.self, from: Data(line.utf8))
        XCTAssertFalse(decoded.timestamp.isEmpty)
        XCTAssertEqual(decoded.sessionId, "s-0001")
        XCTAssertEqual(decoded.releaseToStopS, 0.02, accuracy: 1e-9)
        XCTAssertEqual(decoded.stopToFinishSentS, 0.03, accuracy: 1e-9)
        XCTAssertEqual(decoded.finishSentToResultS, 0.50, accuracy: 1e-9)
        XCTAssertEqual(try XCTUnwrap(decoded.resultToPasteStartS), 0.01, accuracy: 1e-9)
        XCTAssertEqual(try XCTUnwrap(decoded.pasteToKeystrokeS), 0.04, accuracy: 1e-9)
        XCTAssertEqual(try XCTUnwrap(decoded.pasteS), 0.29, accuracy: 1e-9)
        XCTAssertEqual(try XCTUnwrap(decoded.releaseToKeystrokeS), 0.60, accuracy: 1e-9)
        XCTAssertEqual(try XCTUnwrap(decoded.totalLatencyS), 0.31, accuracy: 1e-9)
        XCTAssertEqual(decoded.recordingDurationS, 2.50, accuracy: 1e-9)
        XCTAssertEqual(decoded.segmentCount, 2)
        XCTAssertEqual(decoded.pasteResult, .pasted)
        XCTAssertNil(decoded.pasteFallbackReason)

        // すべての時間が 0 以上で、各段の和と release_to_keystroke_s が一致すること。
        XCTAssertGreaterThanOrEqual(decoded.releaseToStopS, 0)
        XCTAssertGreaterThanOrEqual(decoded.stopToFinishSentS, 0)
        XCTAssertGreaterThanOrEqual(decoded.finishSentToResultS, 0)
        XCTAssertGreaterThanOrEqual(try XCTUnwrap(decoded.resultToPasteStartS), 0)
        XCTAssertGreaterThanOrEqual(try XCTUnwrap(decoded.pasteToKeystrokeS), 0)
        XCTAssertGreaterThanOrEqual(try XCTUnwrap(decoded.pasteS), try XCTUnwrap(decoded.pasteToKeystrokeS))
        XCTAssertGreaterThanOrEqual(decoded.recordingDurationS, 0)

        let sumToKeystroke = decoded.releaseToStopS
            + decoded.stopToFinishSentS
            + decoded.finishSentToResultS
            + (try XCTUnwrap(decoded.resultToPasteStartS))
            + (try XCTUnwrap(decoded.pasteToKeystrokeS))
        XCTAssertEqual(try XCTUnwrap(decoded.releaseToKeystrokeS), sumToKeystroke, accuracy: 1e-9)
    }

    func testTimingLogWithRealClockSeparatesPasteToKeystrokeFromRestoreDelay() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let timingRecorder = MockAppTimingRecorder()
        let target = PasteTarget(pid: 6200, focusedElement: FocusedElementHandle("real-clock" as CFString))

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: target),
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(40)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: timingRecorder,
            clock: ContinuousMonotonicClock(),
            tempDirectory: tempDir.appendingPathComponent("wavs-timing-real", isDirectory: true),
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
        await coordinator.stop()

        XCTAssertEqual(timingRecorder.records.count, 1)
        let record = try XCTUnwrap(timingRecorder.records.first)
        XCTAssertGreaterThanOrEqual(record.releaseToStopS, 0)
        XCTAssertGreaterThanOrEqual(record.stopToFinishSentS, 0)
        XCTAssertGreaterThanOrEqual(record.finishSentToResultS, 0)
        let resultToPaste = try XCTUnwrap(record.resultToPasteStartS)
        let pasteToKeystroke = try XCTUnwrap(record.pasteToKeystrokeS)
        let pasteS = try XCTUnwrap(record.pasteS)
        let releaseToKeystroke = try XCTUnwrap(record.releaseToKeystrokeS)
        XCTAssertGreaterThanOrEqual(resultToPaste, 0)
        XCTAssertGreaterThanOrEqual(pasteToKeystroke, 0)
        XCTAssertGreaterThanOrEqual(pasteS - pasteToKeystroke, 0.03)
        XCTAssertEqual(
            releaseToKeystroke,
            record.releaseToStopS + record.stopToFinishSentS + record.finishSentToResultS + resultToPaste + pasteToKeystroke,
            accuracy: 1e-9
        )
        XCTAssertEqual(record.segmentCount, 1)
        XCTAssertEqual(record.pasteResult, .pasted)
    }

    func testTimingLogRecordsFallbackAndEmptyResultWithoutKeystrokeTimings() async throws {
        // 宛先変更でクリップボードへ退避した場合の記録を検証する。
        let fallbackEngine = try makeEngineClient(behavior: "normal")
        let fallbackRecorder = MockAudioRecorder()
        let fallbackLogURL = tempDir.appendingPathComponent("fallback-timings.jsonl")
        let targetProvider = MockTargetProvider(
            target: PasteTarget(pid: 6300, focusedElement: FocusedElementHandle("doc-a" as CFString))
        )

        let fallbackCoordinator = AppCoordinator(
            engineClient: fallbackEngine,
            audioRecorder: fallbackRecorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: targetProvider,
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: FileAppTimingRecorder(fileURL: fallbackLogURL),
            tempDirectory: tempDir.appendingPathComponent("wavs-timing-fb", isDirectory: true),
            userDefaults: nil,
            repastePreDelay: .zero
        )

        let fbReadyExp = expectation(description: "fallback ready")
        let fbDoneExp = expectation(description: "fallback done")
        var fbReady = false
        var fbDone = false
        fallbackCoordinator.onUIStateChange = { state in
            if !fbReady && state.iconState == .idle {
                fbReady = true
                fbReadyExp.fulfill()
            } else if fbReady && !fbDone && state.iconState == .idle && state.lastResultText != nil {
                fbDone = true
                fbDoneExp.fulfill()
            }
        }

        fallbackCoordinator.start()
        await fulfillment(of: [fbReadyExp], timeout: 5.0)

        fallbackCoordinator.handleHotkeyAction(.startRecording)
        fallbackRecorder.feed([Int16](repeating: 4000, count: 20 * 320))
        targetProvider.target = PasteTarget(pid: 6301, focusedElement: FocusedElementHandle("doc-b" as CFString))
        fallbackCoordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [fbDoneExp], timeout: 5.0)
        await fallbackCoordinator.stop()

        let fbLine = try XCTUnwrap(
            String(contentsOf: fallbackLogURL, encoding: .utf8).split(separator: "\n").first.map(String.init)
        )
        let fbRecord = try JSONDecoder().decode(AppTimingRecord.self, from: Data(fbLine.utf8))
        XCTAssertEqual(fbRecord.pasteResult, .copiedFallback)
        XCTAssertEqual(fbRecord.pasteFallbackReason, "target_changed")
        XCTAssertNotNil(fbRecord.resultToPasteStartS)
        XCTAssertNotNil(fbRecord.pasteS)
        XCTAssertNil(fbRecord.pasteToKeystrokeS)
        XCTAssertNil(fbRecord.releaseToKeystrokeS)
        XCTAssertTrue(fbLine.contains("\"paste_to_keystroke_s\":null"))
        XCTAssertTrue(fbLine.contains("\"release_to_keystroke_s\":null"))

        // 整形結果が空文字列（貼り付けスキップ）の場合の記録を検証する。
        let emptyEngine = try makeEngineClient(behavior: "empty_result")
        let emptyRecorder = MockAudioRecorder()
        let emptyTimingRecorder = MockAppTimingRecorder()
        let emptyCoordinator = AppCoordinator(
            engineClient: emptyEngine,
            audioRecorder: emptyRecorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 6302)),
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: emptyTimingRecorder,
            tempDirectory: tempDir.appendingPathComponent("wavs-timing-empty", isDirectory: true),
            userDefaults: nil,
            repastePreDelay: .zero
        )

        let emptyReadyExp = expectation(description: "empty ready")
        let emptyDoneExp = expectation(description: "empty done")
        var emptyReady = false
        var emptyProcessing = false
        var emptyDone = false
        emptyCoordinator.onUIStateChange = { state in
            if !emptyReady && state.iconState == .idle {
                emptyReady = true
                emptyReadyExp.fulfill()
            } else if emptyReady && state.iconState == .processing {
                emptyProcessing = true
            } else if emptyProcessing && !emptyDone && state.iconState == .idle {
                emptyDone = true
                emptyDoneExp.fulfill()
            }
        }

        emptyCoordinator.start()
        await fulfillment(of: [emptyReadyExp], timeout: 5.0)
        emptyCoordinator.handleHotkeyAction(.startRecording)
        emptyRecorder.feed([Int16](repeating: 4000, count: 20 * 320))
        emptyCoordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [emptyDoneExp], timeout: 5.0)
        await emptyCoordinator.stop()

        XCTAssertEqual(emptyTimingRecorder.records.count, 1)
        let emptyRecord = try XCTUnwrap(emptyTimingRecorder.records.first)
        XCTAssertEqual(emptyRecord.pasteResult, .skippedEmpty)
        XCTAssertNil(emptyRecord.pasteFallbackReason)
        XCTAssertNil(emptyRecord.resultToPasteStartS)
        XCTAssertNil(emptyRecord.pasteToKeystrokeS)
        XCTAssertNil(emptyRecord.pasteS)
        XCTAssertNil(emptyRecord.releaseToKeystrokeS)
        XCTAssertEqual(try XCTUnwrap(emptyRecord.totalLatencyS), 0.15, accuracy: 1e-9)
    }

    func testTimingLogReflectsPendingScreenTextWaitInStopToFinishSent() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let timingRecorder = MockAppTimingRecorder()
        let target = PasteTarget(
            pid: 6400, bundleId: "com.apple.dt.Xcode", appName: "Xcode",
            focusedElement: FocusedElementHandle("editor" as CFString)
        )
        let reader = ScreenTextReader(
            capturer: MockWindowImageCapturer(delay: .milliseconds(35)),
            recognizer: MockImageTextRecognizer(delay: .milliseconds(35)) { ["VoiceIME"] }
        )

        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: target),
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
            timingRecorder: timingRecorder,
            clock: ContinuousMonotonicClock(),
            tempDirectory: tempDir.appendingPathComponent("wavs-timing-screen", isDirectory: true),
            userDefaults: nil,
            screenTextTimeout: .milliseconds(250),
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

        // 画面文字読み取り（合計約70ms）が終わる前にすぐキーを離す。
        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneExp], timeout: 5.0)
        await coordinator.stop()

        XCTAssertEqual(timingRecorder.records.count, 1)
        let record = try XCTUnwrap(timingRecorder.records.first)
        // finish は pendingStart 完了後に送られるため、OCR 待ちは stop_to_finish_sent_s に含まれる。
        XCTAssertGreaterThanOrEqual(record.stopToFinishSentS, 0.04)
        XCTAssertGreaterThanOrEqual(record.finishSentToResultS, 0)
        let sum = record.releaseToStopS
            + record.stopToFinishSentS
            + record.finishSentToResultS
            + (try XCTUnwrap(record.resultToPasteStartS))
            + (try XCTUnwrap(record.pasteToKeystrokeS))
        XCTAssertEqual(try XCTUnwrap(record.releaseToKeystrokeS), sum, accuracy: 1e-9)
    }

    func testTimingLogWriteFailureDoesNotInterruptPasteAndFileRecorderTightensPermissions() async throws {
        // 親パスに通常ファイルを置いてディレクトリ作成・オープンが必ず失敗するパスを作る。
        let blockingFile = tempDir.appendingPathComponent("not-a-directory")
        try Data("block".utf8).write(to: blockingFile)
        let unwritableLogURL = blockingFile.appendingPathComponent("app-timings.jsonl")

        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let driver = MockPasteInputDriver()
        let target = PasteTarget(pid: 6500, focusedElement: FocusedElementHandle("doc" as CFString))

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
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: FileAppTimingRecorder(fileURL: unwritableLogURL),
            tempDirectory: tempDir.appendingPathComponent("wavs-timing-fail", isDirectory: true),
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
        await coordinator.stop()

        // ログ書き込みに失敗しても貼り付けと待機復帰が通常どおり完了すること。
        XCTAssertEqual(driver.sendCommandVCallCount, 1)
        XCTAssertEqual(coordinator.uiState.iconState, .idle)

        // 既定の保存先パスが ~/Library/Application Support/VoiceIME/app-timings.jsonl であること。
        XCTAssertEqual(
            FileAppTimingRecorder.defaultFileURL.path,
            FileManager.default.homeDirectoryForCurrentUser.path
                + "/Library/Application Support/VoiceIME/app-timings.jsonl"
        )

        // 既存ファイルの権限が 0644 でも追記時に 0600 へ締め直し、複数行が追記されること。
        let logURL = tempDir.appendingPathComponent("tighten-timings.jsonl")
        try Data().write(to: logURL)
        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: logURL.path)

        let fileRecorder = FileAppTimingRecorder(fileURL: logURL)
        let sampleRecord = AppTimingRecord(
            timestamp: "2026-12-01T18:00:00.000Z",
            sessionId: "s-0001",
            releaseToStopS: 0.01,
            stopToFinishSentS: 0.02,
            finishSentToResultS: 0.40,
            resultToPasteStartS: 0.005,
            pasteToKeystrokeS: 0.015,
            pasteS: 0.265,
            releaseToKeystrokeS: 0.45,
            totalLatencyS: 0.35,
            recordingDurationS: 1.2,
            segmentCount: 1,
            pasteResult: .pasted
        )
        fileRecorder.record(sampleRecord)
        fileRecorder.record(sampleRecord)

        let attrs = try FileManager.default.attributesOfItem(atPath: logURL.path)
        let perms = try XCTUnwrap(attrs[.posixPermissions] as? NSNumber)
        XCTAssertEqual(perms.intValue, 0o600)
        let lines = try String(contentsOf: logURL, encoding: .utf8).split(separator: "\n")
        XCTAssertEqual(lines.count, 2)
    }

    func testCancelledRecordingAndRepasteDoNotWriteTimingRecords() async throws {
        let engine = try makeEngineClient(behavior: "normal")
        let recorder = MockAudioRecorder()
        let timingRecorder = MockAppTimingRecorder()
        let driver = MockPasteInputDriver()
        let target = PasteTarget(pid: 6600, focusedElement: FocusedElementHandle("doc" as CFString))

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
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: timingRecorder,
            tempDirectory: tempDir.appendingPathComponent("wavs-timing-cancel", isDirectory: true),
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

        // Esc 取り消しでは記録されない。
        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.cancelRecording)
        XCTAssertEqual(timingRecorder.records.count, 0)

        // 1回の通常入力で1件だけ記録される。
        coordinator.handleHotkeyAction(.startRecording)
        recorder.feed([Int16](repeating: 4000, count: 20 * 320))
        coordinator.handleHotkeyAction(.stopRecording)
        await fulfillment(of: [doneExp], timeout: 5.0)
        XCTAssertEqual(timingRecorder.records.count, 1)

        // メニューの「最後の結果をもう一度貼る」では追加記録されない。
        coordinator.repasteLastResult()
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(driver.sendCommandVCallCount, 2)
        XCTAssertEqual(timingRecorder.records.count, 1)

        await coordinator.stop()
    }

    // MARK: - Speculative Tail Recognition Tests

    func testSpeculationSentOnceAt250msSilenceResentAfterSpeechResumesAndMatchesFinalWav() async throws {
        let logFile = tempDir.appendingPathComponent("spec-flow.log")
        let digestFile = tempDir.appendingPathComponent("spec-digests.log")
        let wavDir = tempDir.appendingPathComponent("wavs-spec-flow", isDirectory: true)
        let engine = try makeEngineClient(
            behavior: "normal",
            logFile: logFile,
            wavDigestFile: digestFile
        )
        let recorder = MockAudioRecorder()
        let driver = MockPasteInputDriver()
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(
                    target: PasteTarget(pid: 8100, focusedElement: FocusedElementHandle("doc" as CFString))
                ),
                inputDriver: driver,
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: wavDir,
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

        // 1) 300ms校正 + 400ms発話 + 240ms無音（250ms未満なのでまだ送られない）
        var chunk1: [Int16] = []
        chunk1.append(contentsOf: repeatElement(0, count: 15 * 320))
        chunk1.append(contentsOf: repeatElement(4000, count: 20 * 320))
        chunk1.append(contentsOf: repeatElement(0, count: 12 * 320))
        recorder.feed(chunk1)
        try await Task.sleep(for: .milliseconds(40))

        // 2) +20ms無音（累計260ms）→ 1回目の推測が1回だけ送られる
        recorder.feed([Int16](repeating: 0, count: 1 * 320))
        try await Task.sleep(for: .milliseconds(40))

        // 3) +140ms無音（累計400ms）→ 同じ無音区間なので追加送信されない
        recorder.feed([Int16](repeating: 0, count: 7 * 320))
        try await Task.sleep(for: .milliseconds(40))

        // 4) 発話再開（300ms）+ 240ms無音 → まだ2回目は送られない
        var chunk4: [Int16] = []
        chunk4.append(contentsOf: repeatElement(4000, count: 15 * 320))
        chunk4.append(contentsOf: repeatElement(0, count: 12 * 320))
        recorder.feed(chunk4)
        try await Task.sleep(for: .milliseconds(40))

        // 5) +20ms無音（累計260ms）→ 2回目の推測が送られる
        recorder.feed([Int16](repeating: 0, count: 1 * 320))
        try await Task.sleep(for: .milliseconds(40))

        // 6) +100ms無音（累計360ms）でキー解放 → 確定segmentとfinishを送る
        recorder.feed([Int16](repeating: 0, count: 5 * 320))
        try await Task.sleep(for: .milliseconds(40))
        coordinator.handleHotkeyAction(.stopRecording)

        await fulfillment(of: [doneExp], timeout: 5.0)
        XCTAssertEqual(coordinator.uiState.lastResultText, "整形済み(0):wav_ok=true")
        XCTAssertEqual(driver.sendCommandVCallCount, 1)

        // 推測用WAVも含めて、直前の発話の一時ファイルはアプリの停止で削除されること。
        await coordinator.stop()
        let remaining = (try? FileManager.default.contentsOfDirectory(atPath: wavDir.path)) ?? []
        XCTAssertTrue(remaining.isEmpty, "一時WAVが残っています: \(remaining)")

        let messages = try parseLoggedMessages(at: logFile)
        let types = messages.compactMap { $0["type"] as? String }
        XCTAssertEqual(types, ["start", "speculate", "speculate", "segment", "finish", "shutdown"])
        XCTAssertEqual(messages[1]["seq"] as? Int, 0)
        XCTAssertEqual(messages[2]["seq"] as? Int, 0)
        XCTAssertEqual(messages[3]["seq"] as? Int, 0)

        // 2回目の推測WAVと確定segmentのWAVはバイト単位で完全一致し、発話再開前の1回目とは異なること。
        let digests = try parseLoggedMessages(at: digestFile)
        XCTAssertEqual(digests.count, 3)
        let firstSpecHash = try XCTUnwrap(digests[0]["sha256"] as? String)
        let secondSpecHash = try XCTUnwrap(digests[1]["sha256"] as? String)
        let finalSegmentHash = try XCTUnwrap(digests[2]["sha256"] as? String)
        XCTAssertNotEqual(firstSpecHash, secondSpecHash)
        XCTAssertEqual(secondSpecHash, finalSegmentHash)
    }

    func testSpeculationDisabledSkipsSpeculateCommand() async throws {
        let logFile = tempDir.appendingPathComponent("spec-disabled.log")
        let engine = try makeEngineClient(behavior: "normal", logFile: logFile)
        let recorder = MockAudioRecorder()
        let coordinator = AppCoordinator(
            engineClient: engine,
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: PasteTarget(pid: 8101)),
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: MockNotifier(),
            timingRecorder: MockAppTimingRecorder(),
            speculationEnabled: false,
            tempDirectory: tempDir.appendingPathComponent("wavs-spec-disabled", isDirectory: true),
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
        var pcm: [Int16] = []
        pcm.append(contentsOf: repeatElement(0, count: 15 * 320))    // 300ms校正
        pcm.append(contentsOf: repeatElement(4000, count: 20 * 320)) // 400ms発話
        pcm.append(contentsOf: repeatElement(0, count: 15 * 320))    // 300ms無音
        recorder.feed(pcm)
        try await Task.sleep(for: .milliseconds(40))
        coordinator.handleHotkeyAction(.stopRecording)

        await fulfillment(of: [doneExp], timeout: 5.0)
        await coordinator.stop()

        let messages = try parseLoggedMessages(at: logFile)
        let types = messages.compactMap { $0["type"] as? String }
        XCTAssertEqual(types, ["start", "segment", "finish", "shutdown"])
    }
}


// MARK: - Quick Fix（直前の結果の訂正）

extension AppCoordinatorTests {
    /// 訂正の試験で共通に使う、貼り付け済みの直前の発話を1件持った司令塔と周辺の代わり。
    private struct QuickFixFixture {
        let coordinator: AppCoordinator
        let presenter: MockQuickFixPresenter
        let provider: MockTargetProvider
        let notifier: MockNotifier
        let board: MockPasteboardClient
        let logFile: URL
        let wavDir: URL
        let pastedText: String
    }

    /// 1回録音して結果を元の欄へ貼り付けるところまで進める。欄の中身は「前置き」の後に貼り付けた文が入った状態にする。
    private func makeQuickFixFixture(behavior: String, name: String) async throws -> QuickFixFixture {
        let logFile = tempDir.appendingPathComponent("\(name).log")
        let wavDir = tempDir.appendingPathComponent("wavs-\(name)", isDirectory: true)
        let recorder = MockAudioRecorder()
        let target = PasteTarget(
            pid: 4242,
            bundleId: "com.apple.TextEdit",
            appName: "TextEdit",
            focusedElement: FocusedElementHandle("doc-qf" as CFString),
            insertionPoint: 3
        )
        let provider = MockTargetProvider(target: target)
        let board = MockPasteboardClient()
        let presenter = MockQuickFixPresenter()
        let notifier = MockNotifier()
        let coordinator = AppCoordinator(
            engineClient: try makeEngineClient(behavior: behavior, logFile: logFile),
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: board,
                targetProvider: provider,
                inputDriver: MockPasteInputDriver(),
                restoreDelay: .milliseconds(5)
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: notifier,
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: wavDir,
            userDefaults: nil,
            initialHotkeyMode: .controlOptionHold,
            initialScreenTextEnabled: false,
            repastePreDelay: .zero,
            quickFixPresenter: presenter,
            quickFixDraftDelay: .zero
        )

        let readyExp = expectation(description: "ready")
        let doneExp = expectation(description: "pasted")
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
        coordinator.onUIStateChange = nil

        let pastedText = try XCTUnwrap(coordinator.uiState.lastResultText)
        provider.fieldText = "前置き" + pastedText
        return QuickFixFixture(
            coordinator: coordinator,
            presenter: presenter,
            provider: provider,
            notifier: notifier,
            board: board,
            logFile: logFile,
            wavDir: wavDir,
            pastedText: pastedText
        )
    }

    /// 録音表示が知らせの帯になるまで待つ。
    private func waitForNotice(_ coordinator: AppCoordinator, message: String) async {
        let noticeExp = expectation(description: "notice")
        var fulfilled = false
        let check: (AppUIState) -> Void = { state in
            if !fulfilled, state.overlayState == .notice(message: message) {
                fulfilled = true
                noticeExp.fulfill()
            }
        }
        coordinator.onUIStateChange = check
        check(coordinator.uiState)
        await fulfillment(of: [noticeExp], timeout: 5.0)
        coordinator.onUIStateChange = nil
    }

    /// 2連打で小窓を開き、下書きの候補を受け、確定で記録を送って元の欄を置き換える一連の流れ。
    func testQuickFixOpensDraftsCommitsAndReplacesOriginalField() async throws {
        let fixture = try await makeQuickFixFixture(behavior: "normal", name: "qf-flow")
        let coordinator = fixture.coordinator
        let presenter = fixture.presenter

        coordinator.handleHotkeyAction(.openQuickFix)
        XCTAssertEqual(presenter.presentedTexts, [fixture.pastedText])
        XCTAssertTrue(presenter.isPresenting)

        // 小窓を開いている間は新しい録音を始めない。
        coordinator.handleHotkeyAction(.startRecording)
        XCTAssertEqual(coordinator.uiState.iconState, .idle)

        // 直す前と同じ文では下書きを送らず、英字を含む文に直すと候補が返る。
        let suggestionExp = expectation(description: "suggestions")
        presenter.onShowSuggestions = { suggestions in
            if !suggestions.isEmpty { suggestionExp.fulfill() }
        }
        presenter.edit(fixture.pastedText)
        let corrected = fixture.pastedText + "Qwen"
        presenter.edit(corrected)
        await fulfillment(of: [suggestionExp], timeout: 5.0)
        XCTAssertEqual(presenter.suggestionsHistory.last, [CorrectionSuggestion(surface: "Qwen", readings: ["クイズ"], inGlossary: false)])

        // 確定の時点で、直前の発話の一時WAVが残っていること（エンジンが訂正の音声を保存するため）。
        let retained = (try? FileManager.default.contentsOfDirectory(atPath: fixture.wavDir.path)) ?? []
        XCTAssertFalse(retained.isEmpty)

        presenter.commit(corrected, glossaryAdditions: [GlossaryEntry(surface: "Qwen", readings: ["クイズ"])])
        await waitForNotice(coordinator, message: "Replaced")
        XCTAssertEqual(fixture.provider.fieldText, "前置き" + corrected)
        XCTAssertTrue(fixture.board.writtenSnapshotsHistory.allSatisfy { snapshot in
            snapshot.items.first?.entries.first?.data != Data(corrected.utf8)
        })
        XCTAssertTrue(fixture.notifier.entries.isEmpty, "\(fixture.notifier.entries)")

        await coordinator.stop()
        let messages = try parseLoggedMessages(at: fixture.logFile)
        let drafts = messages.filter { $0["type"] as? String == "correction_draft" }
        XCTAssertEqual(drafts.count, 1)
        XCTAssertEqual(drafts.first?["corrected_text"] as? String, corrected)
        let commits = messages.filter { $0["type"] as? String == "correction_commit" }
        XCTAssertEqual(commits.count, 1)
        let commit = try XCTUnwrap(commits.first)
        XCTAssertEqual(commit["session_id"] as? String, "s-0001")
        XCTAssertEqual(commit["corrected_text"] as? String, corrected)
        XCTAssertNotEqual(commit["request_id"] as? String, drafts.first?["request_id"] as? String)
        let additions = try XCTUnwrap(commit["glossary_additions"] as? [[String: Any]])
        XCTAssertEqual(additions.first?["surface"] as? String, "Qwen")
        // 停止で、残していた一時WAVも消えること。
        let remaining = (try? FileManager.default.contentsOfDirectory(atPath: fixture.wavDir.path)) ?? []
        XCTAssertTrue(remaining.isEmpty, "一時WAVが残っています: \(remaining)")
    }

    /// 保存に失敗しても欄の置き換えは行い、理由を通知する。文が変わっていなければ何も送らない。
    func testQuickFixSaveErrorIsNotifiedAndUnchangedTextSendsNothing() async throws {
        let fixture = try await makeQuickFixFixture(behavior: "correction_error", name: "qf-error")
        let coordinator = fixture.coordinator
        let presenter = fixture.presenter

        // 変えずにEnterなら何も送らずに閉じる。
        coordinator.openQuickFix()
        presenter.commit(fixture.pastedText)
        XCTAssertFalse(presenter.isPresenting)

        // 欄が貼り付け後に編集されていれば置き換えず、クリップボードへ回す。
        fixture.provider.fieldText = "前置きを書き換えた" + fixture.pastedText
        coordinator.openQuickFix()
        let corrected = "直した文"
        let errorExp = expectation(description: "error notified")
        let watcher = Task { @MainActor in
            while !fixture.notifier.entries.contains(where: { $0.body.contains("訂正を保存できませんでした") }) {
                try? await Task.sleep(for: .milliseconds(10))
            }
            errorExp.fulfill()
        }
        presenter.commit(corrected)
        await waitForNotice(coordinator, message: "Copied")
        await fulfillment(of: [errorExp], timeout: 5.0)
        watcher.cancel()
        XCTAssertEqual(fixture.provider.fieldText, "前置きを書き換えた" + fixture.pastedText)
        XCTAssertEqual(fixture.board.currentSnapshot.items.first?.entries.first?.data, Data(corrected.utf8))
        XCTAssertEqual(
            fixture.notifier.entries.last?.body,
            "訂正を保存できませんでした: 直前の発話ではありません"
        )
        // 訂正のエラーは録音の状態を変えない。
        XCTAssertEqual(coordinator.uiState.iconState, .idle)

        await coordinator.stop()
        let commits = try parseLoggedMessages(at: fixture.logFile).filter { $0["type"] as? String == "correction_commit" }
        XCTAssertEqual(commits.count, 1)
        XCTAssertEqual((commits.first?["glossary_additions"] as? [Any])?.count, 0)
    }

    /// 短押しは音なしで取り消し、エンジンへ`cancel`を送る。直前の結果が無いときの2連打は通知だけ出す。
    func testShortPressCancelsSilentlyAndDoubleTapWithoutResultOnlyNotifies() async throws {
        let logFile = tempDir.appendingPathComponent("qf-short.log")
        let recorder = MockAudioRecorder()
        let presenter = MockQuickFixPresenter()
        let notifier = MockNotifier()
        let coordinator = AppCoordinator(
            engineClient: try makeEngineClient(behavior: "normal", logFile: logFile),
            audioRecorder: recorder,
            hotkeyMonitor: MockHotkeyMonitor(),
            pasteController: PasteController(
                pasteboard: MockPasteboardClient(),
                targetProvider: MockTargetProvider(target: nil),
                inputDriver: MockPasteInputDriver()
            ),
            permissionChecker: MockPermissionChecker(
                status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true)
            ),
            notifier: notifier,
            timingRecorder: MockAppTimingRecorder(),
            tempDirectory: tempDir.appendingPathComponent("wavs-qf-short", isDirectory: true),
            userDefaults: nil,
            initialScreenTextEnabled: false,
            quickFixPresenter: presenter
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
        XCTAssertEqual(coordinator.uiState.overlayState, .recording)
        coordinator.handleHotkeyAction(.cancelShortPress)
        XCTAssertEqual(recorder.cancelCount, 1)
        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)
        XCTAssertEqual(coordinator.uiState.iconState, .idle)
        XCTAssertTrue(notifier.entries.isEmpty)

        coordinator.handleHotkeyAction(.startRecording)
        coordinator.handleHotkeyAction(.openQuickFix)
        XCTAssertEqual(recorder.cancelCount, 2)
        XCTAssertEqual(coordinator.uiState.overlayState, .hidden)
        XCTAssertTrue(presenter.presentedTexts.isEmpty)
        XCTAssertEqual(notifier.entries, [MockNotifier.Entry(title: "VoiceIME", body: "訂正できる直前の結果がありません。")])

        await coordinator.stop()
        let types = try parseLoggedMessages(at: logFile).compactMap { $0["type"] as? String }
        XCTAssertEqual(types, ["start", "cancel", "start", "cancel", "shutdown"])
    }

    /// 画面の文字は常に使う。以前の版でメニューから保存したオフの値が残っていても、オンで起動する。
    func testScreenTextIsAlwaysEnabledEvenWithStoredOff() throws {
        let suiteName = "voiceime-tests-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }
        XCTAssertNil(defaults.object(forKey: "VoiceIME.ScreenTextEnabled"))

        /// 指定のUserDefaultsから設定を読む司令塔を作る。エンジンは起動しない。
        func makeCoordinator() throws -> AppCoordinator {
            AppCoordinator(
                engineClient: try makeEngineClient(behavior: "normal"),
                audioRecorder: MockAudioRecorder(),
                hotkeyMonitor: MockHotkeyMonitor(),
                permissionChecker: MockPermissionChecker(
                    status: PermissionStatus(microphone: true, accessibility: true, inputMonitoring: true, screenRecording: true)
                ),
                notifier: MockNotifier(),
                timingRecorder: MockAppTimingRecorder(),
                tempDirectory: tempDir.appendingPathComponent("wavs-screen-default", isDirectory: true),
                userDefaults: defaults,
                quickFixPresenter: MockQuickFixPresenter()
            )
        }

        XCTAssertTrue(try makeCoordinator().isScreenTextEnabled)
        defaults.set(false, forKey: "VoiceIME.ScreenTextEnabled")
        XCTAssertTrue(try makeCoordinator().isScreenTextEnabled)
    }

    /// 差分の表示、読みの確かめ方、候補の選び方。
    func testQuickFixDiffAndGlossaryInputRules() {
        let diff = QuickFixDiff.middle(original: "クイズで書き起こした文", edited: "Qwenで書き起こした文")
        XCTAssertEqual(diff, QuickFixDiff(prefix: "", removed: "クイズ", added: "Qwen", suffix: "で書き起こした文"))
        XCTAssertTrue(QuickFixDiff.middle(original: "同じ", edited: "同じ").isEmpty)
        XCTAssertEqual(QuickFixDiff.middle(original: "ああ", edited: "あああ").added, "あ")

        XCTAssertEqual(QuickFixGlossaryInput.parseReadings("クイズ、キューウェン, クウェン"), ["クイズ", "キューウェン", "クウェン"])
        XCTAssertEqual(QuickFixGlossaryInput.parseReadings("ヴァー"), ["ヴァー"])
        XCTAssertNil(QuickFixGlossaryInput.parseReadings("くいず"))
        XCTAssertNil(QuickFixGlossaryInput.parseReadings("クイズ、Qwen"))
        XCTAssertNil(QuickFixGlossaryInput.parseReadings("ク・イズ"))
        XCTAssertNil(QuickFixGlossaryInput.parseReadings(" 、 "))
        XCTAssertEqual(
            QuickFixGlossaryInput.entry(surface: " Qwen ", readingsText: "クイズ"),
            GlossaryEntry(surface: "Qwen", readings: ["クイズ"])
        )
        XCTAssertNil(QuickFixGlossaryInput.entry(surface: "", readingsText: "クイズ"))

        let suggestions = [
            CorrectionSuggestion(surface: "GPU", readings: [], inGlossary: true),
            CorrectionSuggestion(surface: "Qwen", readings: ["クイズ"], inGlossary: false),
        ]
        XCTAssertEqual(QuickFixGlossaryInput.displayedSuggestion(from: suggestions)?.surface, "Qwen")
        XCTAssertNil(QuickFixGlossaryInput.displayedSuggestion(from: [suggestions[0]]))
    }

    /// 確定後の知らせは録音表示の帯に出て、決まった時間で消える。
    func testOverlayNoticeSchedulesAutoHide() {
        var machine = OverlayStateMachine()
        let transition = machine.apply(.noticeShown(message: "Replaced"))
        XCTAssertEqual(transition.displayState, .notice(message: "Replaced"))
        guard case let .notice(token)? = transition.autoHideSchedule else {
            return XCTFail("知らせの自動消去が予定されていない")
        }
        XCTAssertEqual(machine.apply(.autoHideTimerFired(token: token)).displayState, .hidden)
    }
}
