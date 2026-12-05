import Foundation
import XCTest
@testable import VoiceIMECore

/// 偽のPython認識エンジンを使ってJSONLプロトコル通信・キャンセル・エラー・異常終了後の自動再起動を検証するテスト。
@MainActor
final class EngineClientTests: XCTestCase {
    private var tempDir: URL!

    override func setUp() async throws {
        try await super.setUp()
        tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("voiceime-engine-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    }

    override func tearDown() async throws {
        if let tempDir {
            try? FileManager.default.removeItem(at: tempDir)
        }
        try await super.tearDown()
    }

    private func fakeEngineScriptURL() throws -> URL {
        guard let url = Bundle.module.url(forResource: "fake_engine", withExtension: "py", subdirectory: "Fixtures") else {
            throw NSError(domain: "EngineClientTests", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "Fixtures/fake_engine.py がテストバンドルに見つかりません。",
            ])
        }
        return url
    }

    private func makeLaunchConfig(extraEnv: [String: String] = [:]) throws -> EngineLaunchConfig {
        let scriptURL = try fakeEngineScriptURL()
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        for (k, v) in extraEnv {
            env[k] = v
        }
        return EngineLaunchConfig(
            executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
            arguments: ["-u", scriptURL.path],
            currentDirectoryURL: tempDir,
            environment: env
        )
    }

    func testProtocolEncodingMatchesEngineProtocolSpec() throws {
        let startData = try EngineProtocolCodec.encodeLine(
            .start(sessionId: "s-0001", app: TargetAppInfo(bundleId: "com.apple.dt.Xcode", name: "Xcode"))
        )
        XCTAssertEqual(startData.last, 0x0A)
        let startObj = try XCTUnwrap(JSONSerialization.jsonObject(with: startData) as? [String: Any])
        XCTAssertEqual(startObj["type"] as? String, "start")
        XCTAssertEqual(startObj["session_id"] as? String, "s-0001")
        let appObj = try XCTUnwrap(startObj["app"] as? [String: String])
        XCTAssertEqual(appObj["bundle_id"], "com.apple.dt.Xcode")
        XCTAssertEqual(appObj["name"], "Xcode")

        let segData = try EngineProtocolCodec.encodeLine(
            .segment(sessionId: "s-0001", seq: 0, wavPath: "/tmp/voiceime/s-0001-0.wav")
        )
        let segObj = try XCTUnwrap(JSONSerialization.jsonObject(with: segData) as? [String: Any])
        XCTAssertEqual(segObj["type"] as? String, "segment")
        XCTAssertEqual(segObj["session_id"] as? String, "s-0001")
        XCTAssertEqual(segObj["seq"] as? Int, 0)
        XCTAssertEqual(segObj["wav_path"] as? String, "/tmp/voiceime/s-0001-0.wav")

        let specData = try EngineProtocolCodec.encodeLine(
            .speculate(sessionId: "s-0001", seq: 0, wavPath: "/tmp/voiceime/s-0001-0-spec-1.wav")
        )
        let specObj = try XCTUnwrap(JSONSerialization.jsonObject(with: specData) as? [String: Any])
        XCTAssertEqual(specObj["type"] as? String, "speculate")
        XCTAssertEqual(specObj["session_id"] as? String, "s-0001")
        XCTAssertEqual(specObj["seq"] as? Int, 0)
        XCTAssertEqual(specObj["wav_path"] as? String, "/tmp/voiceime/s-0001-0-spec-1.wav")

        let finishData = try EngineProtocolCodec.encodeLine(.finish(sessionId: "s-0001", mode: .formatted))
        let finishObj = try XCTUnwrap(JSONSerialization.jsonObject(with: finishData) as? [String: Any])
        XCTAssertEqual(finishObj["type"] as? String, "finish")
        XCTAssertEqual(finishObj["session_id"] as? String, "s-0001")
        XCTAssertEqual(finishObj["mode"] as? String, "formatted")

        let cancelData = try EngineProtocolCodec.encodeLine(.cancel(sessionId: "s-0001"))
        let cancelObj = try XCTUnwrap(JSONSerialization.jsonObject(with: cancelData) as? [String: Any])
        XCTAssertEqual(cancelObj["type"] as? String, "cancel")
        XCTAssertEqual(cancelObj["session_id"] as? String, "s-0001")

        let shutdownData = try EngineProtocolCodec.encodeLine(.shutdown)
        let shutdownObj = try XCTUnwrap(JSONSerialization.jsonObject(with: shutdownData) as? [String: Any])
        XCTAssertEqual(shutdownObj["type"] as? String, "shutdown")
    }

    /// 訂正の2つの命令が、エンジンとの通信の決まりどおりの項目名で書き出されること。
    func testCorrectionCommandsEncodeAsProtocolContract() throws {
        let draftData = try EngineProtocolCodec.encodeLine(
            .correctionDraft(requestId: "q-0001", sessionId: "s-0007", correctedText: "Qwenで書き起こした文を確認しておいて。")
        )
        XCTAssertEqual(draftData.last, 0x0A)
        let draft = try XCTUnwrap(JSONSerialization.jsonObject(with: draftData) as? [String: Any])
        XCTAssertEqual(Set(draft.keys), ["type", "request_id", "session_id", "corrected_text"])
        XCTAssertEqual(draft["type"] as? String, "correction_draft")
        XCTAssertEqual(draft["request_id"] as? String, "q-0001")
        XCTAssertEqual(draft["session_id"] as? String, "s-0007")
        XCTAssertEqual(draft["corrected_text"] as? String, "Qwenで書き起こした文を確認しておいて。")

        let commitData = try EngineProtocolCodec.encodeLine(
            .correctionCommit(
                requestId: "q-0002",
                sessionId: "s-0007",
                correctedText: "Qwenで書き起こした文を確認しておいて。",
                glossaryAdditions: [GlossaryEntry(surface: "Qwen", readings: ["クイズ"])]
            )
        )
        let commit = try XCTUnwrap(JSONSerialization.jsonObject(with: commitData) as? [String: Any])
        XCTAssertEqual(Set(commit.keys), ["type", "request_id", "session_id", "corrected_text", "glossary_additions"])
        XCTAssertEqual(commit["type"] as? String, "correction_commit")
        XCTAssertEqual(commit["request_id"] as? String, "q-0002")
        let additions = try XCTUnwrap(commit["glossary_additions"] as? [[String: Any]])
        XCTAssertEqual(additions.count, 1)
        XCTAssertEqual(additions[0]["surface"] as? String, "Qwen")
        XCTAssertEqual(additions[0]["readings"] as? [String], ["クイズ"])

        // 辞書に足す語が無くても、空配列として送る。
        let emptyData = try EngineProtocolCodec.encodeLine(
            .correctionCommit(requestId: "q-0003", sessionId: "s-0007", correctedText: "文", glossaryAdditions: [])
        )
        let empty = try XCTUnwrap(JSONSerialization.jsonObject(with: emptyData) as? [String: Any])
        XCTAssertEqual((empty["glossary_additions"] as? [Any])?.count, 0)

        // 置き換えの結果と状況を付けた場合は、記録用に`replacement`として送る。
        let report = QuickFixReplacementReport(
            outcome: .copiedToClipboard(reason: .insertionPointUnknown),
            targetAppName: "Slack",
            targetBundleId: "com.tinyspeck.slackmacgap",
            targetRole: "AXTextArea",
            insertionPoint: nil,
            hasFocusedElement: true,
            currentAppName: "Slack",
            currentBundleId: "com.tinyspeck.slackmacgap",
            pastedLengthUTF16: 5,
            fieldText: nil,
            pasteOutcome: "pasted"
        )
        let reportData = try EngineProtocolCodec.encodeLine(
            .correctionCommit(
                requestId: "q-0004", sessionId: "s-0007", correctedText: "文", glossaryAdditions: [], replacement: report
            )
        )
        let withReport = try XCTUnwrap(JSONSerialization.jsonObject(with: reportData) as? [String: Any])
        let replacement = try XCTUnwrap(withReport["replacement"] as? [String: Any])
        XCTAssertEqual(replacement["result"] as? String, "copied_to_clipboard")
        XCTAssertEqual(replacement["reason"] as? String, "insertion_point_unknown")
        XCTAssertEqual(replacement["target_bundle_id"] as? String, "com.tinyspeck.slackmacgap")
        XCTAssertEqual(replacement["target_role"] as? String, "AXTextArea")
        XCTAssertTrue(replacement["insertion_point"] is NSNull)
        XCTAssertEqual(replacement["paste_outcome"] as? String, "pasted")
    }

    /// 訂正の2つの応答と、`request_id`付きの`error`を読めること。既存の`error`はそのまま読めること。
    func testCorrectionEventsDecodeFromProtocolContract() throws {
        let draft = try EngineProtocolCodec.decodeLine(Data(#"""
        {"type": "correction_draft", "request_id": "q-0001", "session_id": "s-0007", "suggestions": [{"surface": "Qwen", "readings": ["クイズ"], "in_glossary": false}]}
        """#.utf8))
        XCTAssertEqual(draft, .correctionDraft(EngineCorrectionDraftEvent(
            requestId: "q-0001",
            sessionId: "s-0007",
            suggestions: [CorrectionSuggestion(surface: "Qwen", readings: ["クイズ"], inGlossary: false)]
        )))

        let saved = try EngineProtocolCodec.decodeLine(Data(#"""
        {"type": "correction_saved", "request_id": "q-0002", "session_id": "s-0007", "record_path": "/x/data/user/corrections.jsonl", "audio_path": "/x/data/user/corrections_audio/20261205T183000-s-0007.wav", "glossary_added": [{"surface": "Qwen", "readings": ["クイズ"]}], "glossary_reloaded": true}
        """#.utf8))
        XCTAssertEqual(saved, .correctionSaved(EngineCorrectionSavedEvent(
            requestId: "q-0002",
            sessionId: "s-0007",
            recordPath: "/x/data/user/corrections.jsonl",
            audioPath: "/x/data/user/corrections_audio/20261205T183000-s-0007.wav",
            glossaryAdded: [GlossaryEntry(surface: "Qwen", readings: ["クイズ"])],
            glossaryReloaded: true
        )))

        // 音声を保存できなかった場合の`null`も読める。
        let savedWithoutAudio = try EngineProtocolCodec.decodeLine(Data(#"""
        {"type": "correction_saved", "request_id": "q-0004", "session_id": "s-0007", "record_path": "/x/c.jsonl", "audio_path": null, "glossary_added": [], "glossary_reloaded": false}
        """#.utf8))
        guard case let .correctionSaved(event) = savedWithoutAudio else {
            return XCTFail("correction_savedとして読めない")
        }
        XCTAssertNil(event.audioPath)
        XCTAssertFalse(event.glossaryReloaded)

        let error = try EngineProtocolCodec.decodeLine(Data(#"""
        {"type": "error", "request_id": "q-0002", "session_id": "s-0007", "message": "直前の発話ではありません"}
        """#.utf8))
        XCTAssertEqual(error, .error(EngineErrorEvent(sessionId: "s-0007", message: "直前の発話ではありません", requestId: "q-0002")))

        let legacyError = try EngineProtocolCodec.decodeLine(Data(#"""
        {"type": "error", "session_id": "s-0001", "message": "整形タイムアウト", "raw_text": "整形前"}
        """#.utf8))
        XCTAssertEqual(legacyError, .error(EngineErrorEvent(sessionId: "s-0001", message: "整形タイムアウト", rawText: "整形前")))
    }

    func testStartEncodingHandlesScreenTextTruncationAndOmitsWhenEmpty() throws {
        let app = TargetAppInfo(bundleId: "com.apple.dt.Xcode", name: "Xcode")

        // screenText 未指定・空文字・空白のみの場合は JSON に screen_text 欄を出さない。
        for candidate in [nil, "", "   ", "\n\t  \n"] {
            let data = try EngineProtocolCodec.encodeLine(
                .start(sessionId: "s-0001", app: app, screenText: candidate)
            )
            let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
            XCTAssertFalse(
                obj.keys.contains("screen_text"),
                "空のscreenTextでscreen_text欄が出力されました: \(String(describing: candidate))"
            )
        }

        // 通常テキスト（複数行）は1行JSONとして正しくエンコードされる。
        let normalData = try EngineProtocolCodec.encodeLine(
            .start(sessionId: "s-0001", app: app, screenText: "Hungarian Matching\nPyTorch DataLoader")
        )
        let normalLine = try XCTUnwrap(String(data: normalData, encoding: .utf8))
        XCTAssertEqual(normalLine.filter { $0 == "\n" }.count, 1) // 末尾改行のみ
        let normalObj = try XCTUnwrap(JSONSerialization.jsonObject(with: normalData) as? [String: Any])
        XCTAssertEqual(normalObj["screen_text"] as? String, "Hungarian Matching\nPyTorch DataLoader")

        // 4,000字を超える場合は4,000字で切り詰められる。
        let overLimit = String(repeating: "あ", count: 4_500)
        let truncatedData = try EngineProtocolCodec.encodeLine(
            .start(sessionId: "s-0001", app: app, screenText: overLimit)
        )
        let truncatedObj = try XCTUnwrap(JSONSerialization.jsonObject(with: truncatedData) as? [String: Any])
        let encodedScreenText = try XCTUnwrap(truncatedObj["screen_text"] as? String)
        XCTAssertEqual(encodedScreenText.count, 4_000)
        XCTAssertEqual(encodedScreenText, String(repeating: "あ", count: 4_000))
    }

    func testFakeEngineAcceptsStartWithScreenTextAndReturnsResult() async throws {
        let logFile = tempDir.appendingPathComponent("screen-text-engine.log")
        let client = EngineClient(
            launchConfig: try makeLaunchConfig(extraEnv: ["FAKE_ENGINE_LOG_FILE": logFile.path]),
            restartBackoffSeconds: [0.05]
        )

        let readyExp = expectation(description: "ready")
        let resultExp = expectation(description: "result")
        var receivedResult: EngineResultEvent?

        client.onEvent = { event in
            switch event {
            case .ready:
                readyExp.fulfill()
            case let .result(result):
                receivedResult = result
                resultExp.fulfill()
            case let .error(err):
                XCTFail("screen_text付きstartでエラーになりました: \(err.message)")
            default:
                break
            }
        }

        client.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        let wav = tempDir.appendingPathComponent("s-0001-0.wav")
        try WavWriter.write(samples: [Int16](repeating: 1000, count: 320), to: wav)

        let longScreenText = "Hungarian Matching\n" + String(repeating: "漢", count: 4_200)
        try client.send(.start(
            sessionId: "s-0001",
            app: TargetAppInfo(bundleId: "com.apple.Preview", name: "Preview"),
            screenText: longScreenText
        ))
        try client.send(.segment(sessionId: "s-0001", seq: 0, wavPath: wav.path))
        try client.send(.finish(sessionId: "s-0001", mode: .formatted))

        await fulfillment(of: [resultExp], timeout: 5.0)
        XCTAssertEqual(receivedResult?.sessionId, "s-0001")
        XCTAssertEqual(receivedResult?.text, "整形済み(0):wav_ok=true")
        XCTAssertEqual(receivedResult?.formatOk, true)

        await client.stop()

        let logLines = try String(contentsOf: logFile, encoding: .utf8)
            .split(separator: "\n")
            .map(String.init)
        XCTAssertEqual(logLines.count, 4) // start, segment, finish, shutdown
        let startObj = try XCTUnwrap(
            JSONSerialization.jsonObject(with: Data(logLines[0].utf8)) as? [String: Any]
        )
        XCTAssertEqual(startObj["type"] as? String, "start")
        let receivedScreenText = try XCTUnwrap(startObj["screen_text"] as? String)
        XCTAssertEqual(receivedScreenText.count, 4_000)
        XCTAssertTrue(receivedScreenText.hasPrefix("Hungarian Matching\n"))
    }

    func testFullSessionRoundTripWithFakeEngine() async throws {
        let logFile = tempDir.appendingPathComponent("engine.log")
        let client = EngineClient(
            launchConfig: try makeLaunchConfig(extraEnv: ["FAKE_ENGINE_LOG_FILE": logFile.path]),
            restartBackoffSeconds: [0.05]
        )

        let readyExp = expectation(description: "ready")
        let partial0Exp = expectation(description: "partial 0")
        let partial1Exp = expectation(description: "partial 1")
        let resultExp = expectation(description: "result")

        var receivedResult: EngineResultEvent?
        var receivedReady: EngineReadyEvent?

        client.onEvent = { event in
            switch event {
            case let .ready(info):
                receivedReady = info
                readyExp.fulfill()
            case let .partial(partial):
                if partial.sessionId == "s-0001" && partial.seq == 0 {
                    partial0Exp.fulfill()
                } else if partial.sessionId == "s-0001" && partial.seq == 1 {
                    partial1Exp.fulfill()
                }
            case let .result(result):
                receivedResult = result
                resultExp.fulfill()
            case let .error(err):
                XCTFail("予期しないエラー: \(err.message)")
            case .correctionDraft, .correctionSaved:
                XCTFail("訂正の命令を送っていないのに訂正の応答が届いた")
            }
        }

        client.start()
        await fulfillment(of: [readyExp], timeout: 5.0)
        XCTAssertTrue(client.isReady)
        XCTAssertEqual(receivedReady?.asr, "fake-asr-v1")
        XCTAssertEqual(receivedReady?.formatter, "fake-fmt-v1")

        let wav0 = tempDir.appendingPathComponent("s-0001-0.wav")
        let wav1 = tempDir.appendingPathComponent("s-0001-1.wav")
        try WavWriter.write(samples: [Int16](repeating: 1000, count: 320), to: wav0)
        try WavWriter.write(samples: [Int16](repeating: 2000, count: 320), to: wav1)

        try client.send(.start(sessionId: "s-0001", app: TargetAppInfo(bundleId: "com.apple.Notes", name: "Notes")))
        try client.send(.segment(sessionId: "s-0001", seq: 0, wavPath: wav0.path))
        try client.send(.segment(sessionId: "s-0001", seq: 1, wavPath: wav1.path))
        try client.send(.finish(sessionId: "s-0001", mode: .formatted))

        await fulfillment(of: [partial0Exp, partial1Exp, resultExp], timeout: 5.0)
        XCTAssertEqual(receivedResult?.sessionId, "s-0001")
        XCTAssertEqual(receivedResult?.text, "整形済み(0,1):wav_ok=true")
        XCTAssertEqual(receivedResult?.formatOk, true)
        XCTAssertEqual(receivedResult?.totalLatencyS, 0.31)

        await client.stop()
        XCTAssertEqual(client.state, .stopped)

        let logLines = try String(contentsOf: logFile, encoding: .utf8)
            .split(separator: "\n")
            .map(String.init)
        XCTAssertEqual(logLines.count, 5) // start, segment0, segment1, finish, shutdown
        XCTAssertTrue(logLines.last?.contains("\"shutdown\"") == true)
    }

    func testCancelDiscardsSessionAndAllowsNextSession() async throws {
        let client = EngineClient(launchConfig: try makeLaunchConfig(), restartBackoffSeconds: [0.05])
        let readyExp = expectation(description: "ready")
        let secondResultExp = expectation(description: "second result")
        var results: [EngineResultEvent] = []

        client.onEvent = { event in
            switch event {
            case .ready:
                readyExp.fulfill()
            case let .result(result):
                results.append(result)
                if result.sessionId == "s-0002" {
                    secondResultExp.fulfill()
                }
            default:
                break
            }
        }

        client.start()
        await fulfillment(of: [readyExp], timeout: 5.0)

        let wav = tempDir.appendingPathComponent("s.wav")
        try WavWriter.write(samples: [Int16](repeating: 1000, count: 320), to: wav)

        try client.send(.start(sessionId: "s-0001", app: TargetAppInfo(bundleId: "com.test", name: "Test")))
        try client.send(.segment(sessionId: "s-0001", seq: 0, wavPath: wav.path))
        try client.send(.cancel(sessionId: "s-0001"))

        try client.send(.start(sessionId: "s-0002", app: TargetAppInfo(bundleId: "com.test", name: "Test")))
        try client.send(.segment(sessionId: "s-0002", seq: 0, wavPath: wav.path))
        try client.send(.finish(sessionId: "s-0002", mode: .formatted))

        await fulfillment(of: [secondResultExp], timeout: 5.0)
        XCTAssertEqual(results.count, 1)
        XCTAssertEqual(results.first?.sessionId, "s-0002")

        await client.stop()
    }

    func testUnexpectedExitNotifiesAndAutomaticallyRestartsUntilReady() async throws {
        let marker = tempDir.appendingPathComponent("crashed.marker")
        let client = EngineClient(
            launchConfig: try makeLaunchConfig(extraEnv: ["FAKE_ENGINE_CRASH_ONCE_MARKER": marker.path]),
            restartBackoffSeconds: [0.05, 0.1]
        )

        let crashExp = expectation(description: "crash reported")
        let readyAfterRestartExp = expectation(description: "ready after restart")
        var crashInfo: EngineCrashInfo?

        client.onUnexpectedExit = { info in
            crashInfo = info
            crashExp.fulfill()
        }
        client.onEvent = { event in
            if case .ready = event {
                readyAfterRestartExp.fulfill()
            }
        }

        client.start()
        await fulfillment(of: [crashExp, readyAfterRestartExp], timeout: 5.0, enforceOrder: true)

        XCTAssertEqual(crashInfo?.exitStatus, 42)
        XCTAssertTrue(crashInfo?.stderrSummary.contains("simulated startup crash") == true)
        XCTAssertTrue(client.isReady)

        await client.stop()
    }

    func testResolveDefaultBuildsUvRunCommandForProjectRoot() throws {
        let fakeRepo = tempDir.appendingPathComponent("repo", isDirectory: true)
        try FileManager.default.createDirectory(
            at: fakeRepo.appendingPathComponent("src/voiceime", isDirectory: true),
            withIntermediateDirectories: true
        )
        try Data("name = \"voiceime\"\n".utf8)
            .write(to: fakeRepo.appendingPathComponent("pyproject.toml"))

        let fakeUV = tempDir.appendingPathComponent("fake-uv")
        try Data("#!/bin/sh\n".utf8).write(to: fakeUV)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: fakeUV.path)

        let config = try EngineLaunchConfig.resolveDefault(
            environment: [
                "VOICEIME_PROJECT_DIR": fakeRepo.path,
                "VOICEIME_UV_PATH": fakeUV.path,
                "PATH": "/usr/bin:/bin",
            ]
        )

        XCTAssertEqual(config.executableURL.path, fakeUV.path)
        XCTAssertEqual(
            config.arguments,
            ["run", "--project", fakeRepo.standardizedFileURL.path, "python", "-m", "voiceime.engine"]
        )
        XCTAssertEqual(config.currentDirectoryURL?.path, fakeRepo.standardizedFileURL.path)
    }
}
