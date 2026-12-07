import Foundation
import os
import XCTest
@testable import VoiceIMECore

/// 音量列による区間区切り判定（300ms背景雑音測定・600ms無音・20秒上限）とWAV生成を検証するテスト。
final class AudioSegmenterTests: XCTestCase {
    func testPureSilenceProducesNoSegments() {
        var segmenter = AudioSegmenter()
        // 3秒間（150フレーム × 20ms）の完全無音
        let closed = segmenter.pushFrameLevels([Float](repeating: 0.0, count: 150))
        XCTAssertTrue(closed.isEmpty)
        XCTAssertNil(segmenter.finish())
    }

    func testInitial300msCalibrationLearnsBackgroundNoiseAndIgnoresSteadyNoise() {
        var segmenter = AudioSegmenter()
        // 冒頭300ms（15フレーム）の定常雑音（RMS 0.010）。既定の最小しきい値0.006より大きいが、
        // 300msで学習した後はしきい値が 0.010 * 3 = 0.030 になるため区間を開かない。
        let steadyNoise = [Float](repeating: 0.010, count: 150) // 3.0秒
        XCTAssertTrue(segmenter.pushFrameLevels(steadyNoise).isEmpty)
        XCTAssertNil(segmenter.finish())
        XCTAssertEqual(segmenter.noiseFloor, 0.010, accuracy: 0.001)
        XCTAssertEqual(segmenter.threshold, 0.030, accuracy: 0.003)

        // 学習した雑音より大きい発話（RMS 0.080）は区間を開き、600ms無音（30フレーム）で閉じる。
        var speechThenSilence: [Float] = []
        speechThenSilence.append(contentsOf: repeatElement(0.080, count: 25)) // 500ms発話
        speechThenSilence.append(contentsOf: repeatElement(0.010, count: 30)) // 600ms背景雑音
        let closed = segmenter.pushFrameLevels(speechThenSilence)
        XCTAssertEqual(closed.count, 1)
        // フレーム150〜174が発話、末尾余白200ms（10フレーム）を残して終了フレームは185。
        XCTAssertEqual(closed[0].startFrame, 150)
        XCTAssertEqual(closed[0].endFrame, 185)
        XCTAssertEqual(closed[0].samples.count, 35 * 320)
    }

    func testSpeechStartingDuringFirst300msIsPreservedWithoutCorruptingNoiseFloor() {
        var segmenter = AudioSegmenter()
        // 冒頭0msから話し始めた場合（RMS 0.10 >= maxCalibrationNoiseRMS 0.02）
        let speech = [Float](repeating: 0.10, count: 40) // 800ms
        XCTAssertTrue(segmenter.pushFrameLevels(speech).isEmpty)
        XCTAssertLessThan(segmenter.noiseFloor, 0.005)

        let finalSegment = segmenter.finish()
        XCTAssertNotNil(finalSegment)
        XCTAssertEqual(finalSegment?.startFrame, 0)
        XCTAssertEqual(finalSegment?.endFrame, 40)
        XCTAssertEqual(finalSegment?.samples.count, 40 * 320)
    }

    func testShortSpeechEndingBefore300msCalibrationCompletesIsStillReturnedOnFinish() {
        var segmenter = AudioSegmenter()
        // 200ms（10フレーム）だけ話してすぐキーを離した場合
        let shortSpeech = [Float](repeating: 0.10, count: 10)
        XCTAssertTrue(segmenter.pushFrameLevels(shortSpeech).isEmpty)

        let finalSegment = segmenter.finish()
        XCTAssertNotNil(finalSegment)
        XCTAssertEqual(finalSegment?.startFrame, 0)
        XCTAssertEqual(finalSegment?.endFrame, 10)
        XCTAssertEqual(finalSegment?.samples.count, 10 * 320)
    }

    func testBriefClickNoiseDoesNotOpenSegment() {
        var segmenter = AudioSegmenter()
        var levels: [Float] = []
        levels.append(contentsOf: repeatElement(0.0, count: 20))  // 400ms無音
        levels.append(contentsOf: repeatElement(0.30, count: 2))  // 40ms（2フレーム）のクリック音
        levels.append(contentsOf: repeatElement(0.0, count: 40))  // 800ms無音

        XCTAssertTrue(segmenter.pushFrameLevels(levels).isEmpty)
        XCTAssertNil(segmenter.finish())
    }

    func testSilenceThresholdBoundary600msClosesWhile580msKeepsOpen() {
        var segmenter = AudioSegmenter()
        var levels: [Float] = []
        levels.append(contentsOf: repeatElement(0.0, count: 15))  // 0..14: 300ms校正
        levels.append(contentsOf: repeatElement(0.10, count: 20)) // 15..34: 400ms発話1
        levels.append(contentsOf: repeatElement(0.0, count: 29))  // 35..63: 580ms無音（600ms未満なので閉じない）
        levels.append(contentsOf: repeatElement(0.10, count: 20)) // 64..83: 400ms発話2（同一区間へ結合）
        levels.append(contentsOf: repeatElement(0.0, count: 30))  // 84..113: 600ms無音（ちょうど30フレームで閉じる）

        let closed = segmenter.pushFrameLevels(levels)
        XCTAssertEqual(closed.count, 1)
        // 15から始まり、最後の発話83の後ろに200ms（10フレーム）余白を残した94で閉じる。
        XCTAssertEqual(closed[0].startFrame, 15)
        XCTAssertEqual(closed[0].endFrame, 94)
        XCTAssertEqual(closed[0].samples.count, 79 * 320)
        XCTAssertNil(segmenter.finish())
    }

    func testTwoUtterancesSeparatedBy600msSilenceProduceTwoExactSegments() {
        var segmenter = AudioSegmenter()
        var levels: [Float] = []
        levels.append(contentsOf: repeatElement(0.0, count: 15))  // 0..14: 300ms校正
        levels.append(contentsOf: repeatElement(0.12, count: 25)) // 15..39: 500ms発話1
        levels.append(contentsOf: repeatElement(0.0, count: 35))  // 40..74: 700ms無音（フレーム69で閉じる）
        levels.append(contentsOf: repeatElement(0.12, count: 30)) // 75..104: 600ms発話2
        levels.append(contentsOf: repeatElement(0.0, count: 30))  // 105..134: 600ms無音（フレーム134で閉じる）

        let closed = segmenter.pushFrameLevels(levels)
        XCTAssertEqual(closed.count, 2)
        XCTAssertEqual(closed[0].startFrame, 15)
        XCTAssertEqual(closed[0].endFrame, 50) // 40 + 10フレーム余白
        XCTAssertEqual(closed[1].startFrame, 75)
        XCTAssertEqual(closed[1].endFrame, 115) // 105 + 10フレーム余白
        XCTAssertNil(segmenter.finish())
    }

    func testMaxInterval20SecondsCutsAtQuietestFrameInRecent5SecondWindow() {
        var segmenter = AudioSegmenter()
        // 0..14: 300ms無音校正
        // 15..1014: ちょうど1000フレーム（20.0秒）の連続発話
        // そのうち、区間内インデックス850..879（17.0秒〜17.6秒、全体フレーム865..894）を最も静かな0.015にする。
        var levels = [Float](repeating: 0.0, count: 15)
        var speech = [Float](repeating: 0.12, count: 1000)
        for i in 850 ..< 880 {
            speech[i] = 0.015
        }
        levels.append(contentsOf: speech)
        // さらに40フレーム（0.8秒）話し続けてfinishする
        levels.append(contentsOf: repeatElement(0.12, count: 40))

        let closed = segmenter.pushFrameLevels(levels)
        XCTAssertEqual(closed.count, 1)
        // 直近5秒（区間内750..999）で最も静かな0.015のうち最末尾は区間内インデックス879 → 880フレームで分割。
        // 全体フレームでは 15 ..< (15 + 880 = 895)。
        XCTAssertEqual(closed[0].startFrame, 15)
        XCTAssertEqual(closed[0].endFrame, 895)
        XCTAssertEqual(closed[0].samples.count, 880 * 320)

        let remainder = segmenter.finish()
        XCTAssertNotNil(remainder)
        // 残りは 895 ..< 1055（120 + 40 = 160フレーム）で欠落ゼロ。
        XCTAssertEqual(remainder?.startFrame, 895)
        XCTAssertEqual(remainder?.endFrame, 1055)
        XCTAssertEqual(remainder?.samples.count, 160 * 320)
    }

    func testPcmSamplesPreserveTrailingRemainderOnFinish() {
        var segmenter = AudioSegmenter()
        // 16000サンプル（1秒）＋端数37サンプルの一定振幅音声
        let samples = [Int16](repeating: 6000, count: 16_037)
        XCTAssertTrue(segmenter.push(samples: samples).isEmpty)
        let segment = segmenter.finish()
        XCTAssertEqual(segment?.samples.count, 16_037)
        XCTAssertEqual(segment?.samples, samples)
    }

    func testWavWriterCreatesValid16kHzMono16BitPcmHeader() throws {
        let samples: [Int16] = [0, 1000, -1000, 32767, -32768]
        let wav = try WavWriter.makeWavData(samples: samples)

        // 44バイトヘッダ + 5サンプル * 2バイト = 54バイト
        XCTAssertEqual(wav.count, 54)
        XCTAssertEqual(String(data: wav[0 ..< 4], encoding: .ascii), "RIFF")
        XCTAssertEqual(readUInt32LE(wav, offset: 4), 46) // 36 + 10
        XCTAssertEqual(String(data: wav[8 ..< 12], encoding: .ascii), "WAVE")
        XCTAssertEqual(String(data: wav[12 ..< 16], encoding: .ascii), "fmt ")
        XCTAssertEqual(readUInt32LE(wav, offset: 16), 16)
        XCTAssertEqual(readUInt16LE(wav, offset: 20), 1)     // PCM
        XCTAssertEqual(readUInt16LE(wav, offset: 22), 1)     // Mono
        XCTAssertEqual(readUInt32LE(wav, offset: 24), 16000) // 16kHz
        XCTAssertEqual(readUInt32LE(wav, offset: 28), 32000) // ByteRate = 16000 * 2
        XCTAssertEqual(readUInt16LE(wav, offset: 32), 2)     // BlockAlign
        XCTAssertEqual(readUInt16LE(wav, offset: 34), 16)    // BitsPerSample
        XCTAssertEqual(String(data: wav[36 ..< 40], encoding: .ascii), "data")
        XCTAssertEqual(readUInt32LE(wav, offset: 40), 10)    // 5 * 2
    }

    func testSpeculationFiresOnceAt250msSilenceAndAgainAfterSpeechResumes() throws {
        var segmenter = AudioSegmenter()
        // 冒頭300ms校正（15フレーム）＋500ms発話（25フレーム）
        var intro: [Float] = []
        intro.append(contentsOf: repeatElement(0.0, count: 15))
        intro.append(contentsOf: repeatElement(0.10, count: 25))
        let introUpdate = segmenter.pushFrameLevelsWithSpeculation(intro)
        XCTAssertTrue(introUpdate.closedSegments.isEmpty)
        XCTAssertNil(introUpdate.speculation)

        // 240ms無音（12フレーム）：既定250ms未満なので推測は発火しない。
        let belowThreshold = segmenter.pushFrameLevelsWithSpeculation([Float](repeating: 0.0, count: 12))
        XCTAssertTrue(belowThreshold.closedSegments.isEmpty)
        XCTAssertNil(belowThreshold.speculation)

        // +20ms無音（累計260ms = 13フレーム）：250msに達した時点で1回だけ発火する。
        let firstTrigger = segmenter.pushFrameLevelsWithSpeculation([0.0])
        XCTAssertTrue(firstTrigger.closedSegments.isEmpty)
        let firstSpec = try XCTUnwrap(firstTrigger.speculation)
        // フレーム15〜39が発話、末尾余白200ms（10フレーム）を足した15..<50（35フレーム）。
        XCTAssertEqual(firstSpec.startFrame, 15)
        XCTAssertEqual(firstSpec.endFrame, 50)
        XCTAssertEqual(firstSpec.samples.count, 35 * 320)

        // さらに140ms無音（累計400ms）が続いても、同じ無音区間では2回目は発火しない。
        let continuedSilence = segmenter.pushFrameLevelsWithSpeculation([Float](repeating: 0.0, count: 7))
        XCTAssertTrue(continuedSilence.closedSegments.isEmpty)
        XCTAssertNil(continuedSilence.speculation)

        // 発話が再開（200ms = 10フレーム）すると次の無音で再び推測できる状態へ戻る。
        let resumedSpeech = segmenter.pushFrameLevelsWithSpeculation([Float](repeating: 0.10, count: 10))
        XCTAssertTrue(resumedSpeech.closedSegments.isEmpty)
        XCTAssertNil(resumedSpeech.speculation)

        // 再開後の240ms無音では未発火、さらに20ms無音（累計260ms）で再び1回だけ発火する。
        let secondBelow = segmenter.pushFrameLevelsWithSpeculation([Float](repeating: 0.0, count: 12))
        XCTAssertNil(secondBelow.speculation)
        let secondTrigger = segmenter.pushFrameLevelsWithSpeculation([0.0])
        XCTAssertTrue(secondTrigger.closedSegments.isEmpty)
        let secondSpec = try XCTUnwrap(secondTrigger.speculation)
        // 1回目(25発話) + 20無音 + 10発話 = 55フレーム + 余白10フレーム = 65フレーム（15..<80）。
        XCTAssertEqual(secondSpec.startFrame, 15)
        XCTAssertEqual(secondSpec.endFrame, 80)
        XCTAssertEqual(secondSpec.samples.count, 65 * 320)
        XCTAssertNotEqual(firstSpec.samples, secondSpec.samples)
    }

    func testSpeculationSnapshotMatchesFinalSegmentSamplesOnFinishAndSilenceClose() throws {
        // 1) 250ms無音で推測発火後、400ms無音＋無音の端数サンプルの時点でfinishした場合：
        //    末尾余白200msで揃うため、推測スナップショットと確定セグメントのサンプル列が完全一致する。
        var segFinish = AudioSegmenter()
        var speechAndPause: [Int16] = []
        speechAndPause.append(contentsOf: repeatElement(0, count: 15 * 320))    // 300ms校正
        speechAndPause.append(contentsOf: repeatElement(4000, count: 25 * 320)) // 500ms発話
        speechAndPause.append(contentsOf: repeatElement(0, count: 13 * 320))    // 260ms無音
        let specUpdate = segFinish.pushWithSpeculation(samples: speechAndPause)
        let specForFinish = try XCTUnwrap(specUpdate.speculation)

        let extraSilence = [Int16](repeating: 0, count: 7 * 320 + 111) // +140ms無音 + 端数111サンプル（無音）
        let extraUpdate = segFinish.pushWithSpeculation(samples: extraSilence)
        XCTAssertTrue(extraUpdate.closedSegments.isEmpty)
        XCTAssertNil(extraUpdate.speculation)
        let finishedSegment = try XCTUnwrap(segFinish.finish())
        XCTAssertEqual(finishedSegment.samples, specForFinish.samples)
        XCTAssertEqual(finishedSegment.startFrame, 15)
        XCTAssertEqual(finishedSegment.endFrame, 50)

        // 推測を使わない通常経路（push + finish）でも確定サンプル列が完全一致する。
        var segPlain = AudioSegmenter()
        XCTAssertTrue(segPlain.push(samples: speechAndPause).isEmpty)
        XCTAssertTrue(segPlain.push(samples: extraSilence).isEmpty)
        let plainFinished = try XCTUnwrap(segPlain.finish())
        XCTAssertEqual(plainFinished.samples, finishedSegment.samples)

        // 2) 250ms無音で推測発火後、そのまま600ms無音に達して通常クローズした場合もサンプル列が完全一致する。
        var segClose = AudioSegmenter()
        let specClose = try XCTUnwrap(segClose.pushWithSpeculation(samples: speechAndPause).speculation)
        let remainingTo600ms = [Int16](repeating: 0, count: 17 * 320) // 計30フレーム = 600ms
        let closedUpdate = segClose.pushWithSpeculation(samples: remainingTo600ms)
        XCTAssertEqual(closedUpdate.closedSegments.count, 1)
        XCTAssertNil(closedUpdate.speculation)
        XCTAssertEqual(closedUpdate.closedSegments[0].samples, specClose.samples)

        // 3) 推測後に端数サンプルで発話が再開してfinishした場合は切り捨てず保持し、推測と一致しない。
        var segTrailingSpeech = AudioSegmenter()
        let specBeforeTail = try XCTUnwrap(segTrailingSpeech.pushWithSpeculation(samples: speechAndPause).speculation)
        let trailingSpeechRemainder = [Int16](repeating: 5000, count: 120) // 1フレーム未満だが発話音量
        XCTAssertTrue(segTrailingSpeech.pushWithSpeculation(samples: trailingSpeechRemainder).closedSegments.isEmpty)
        let tailSegment = try XCTUnwrap(segTrailingSpeech.finish())
        XCTAssertEqual(tailSegment.samples.count, (25 + 13) * 320 + 120)
        XCTAssertNotEqual(tailSegment.samples, specBeforeTail.samples)
    }

    func testWavWriterMatchesByteForByteReferenceForEmptyBoundaryAndLargeSamples() throws {
        // 1) 空配列は44バイトのヘッダのみ（RIFFサイズ=36, dataサイズ=0）となる。
        let emptyWav = try WavWriter.makeWavData(samples: [])
        XCTAssertEqual(emptyWav.count, 44)
        XCTAssertEqual(readUInt32LE(emptyWav, offset: 4), 36)
        XCTAssertEqual(readUInt32LE(emptyWav, offset: 40), 0)
        XCTAssertEqual(emptyWav, makeReferenceWavData(samples: []))

        // 2) 境界値のサンプルが固定のリトルエンディアンバイト列として書き出される。
        let boundarySamples: [Int16] = [0, 1, -1, 256, -256, 0x1234, 32767, -32768]
        let boundaryWav = try WavWriter.makeWavData(samples: boundarySamples)
        let expectedBoundaryBody: [UInt8] = [
            0x00, 0x00, // 0
            0x01, 0x00, // 1
            0xFF, 0xFF, // -1
            0x00, 0x01, // 256
            0x00, 0xFF, // -256
            0x34, 0x12, // 0x1234
            0xFF, 0x7F, // 32767
            0x00, 0x80, // -32768
        ]
        XCTAssertEqual(Array(boundaryWav[44...]), expectedBoundaryBody)
        XCTAssertEqual(boundaryWav, makeReferenceWavData(samples: boundarySamples))

        // 3) 10秒分（160,000サンプル）の大配列でもリファレンスと1バイトも違わない。
        let largeSamples = (0 ..< 160_000).map { index -> Int16 in
            Int16(truncatingIfNeeded: (index &* 173) &- 32_768)
        }
        let largeWav = try WavWriter.makeWavData(samples: largeSamples)
        XCTAssertEqual(largeWav.count, 44 + 160_000 * 2)
        XCTAssertEqual(largeWav, makeReferenceWavData(samples: largeSamples))
    }

    func testWavWriterWriteCreatesMissingParentAndReusesExistingDirectory() throws {
        let baseDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("voiceime-wav-test-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: baseDir) }

        let nestedUrl = baseDir
            .appendingPathComponent("nested", isDirectory: true)
            .appendingPathComponent("first.wav")
        let firstSamples: [Int16] = [0, 1234, -5678, 32767, -32768]
        try WavWriter.write(samples: firstSamples, to: nestedUrl)
        XCTAssertEqual(try Data(contentsOf: nestedUrl), try WavWriter.makeWavData(samples: firstSamples))

        // 既存親ディレクトリへの2回目書き出し・上書きも同一バイト列で成功する。
        let secondSamples: [Int16] = [-1, 42, 0]
        try WavWriter.write(samples: secondSamples, to: nestedUrl)
        XCTAssertEqual(try Data(contentsOf: nestedUrl), try WavWriter.makeWavData(samples: secondSamples))
    }

    func testAudioEngineStopQueueRunsAsynchronouslyAndSerializesCompletion() {
        let stopQueue = AudioEngineStopQueue(label: "com.voiceime.tests.audio-stop")
        let enteredFirstStop = DispatchSemaphore(value: 0)
        let releaseFirstStop = DispatchSemaphore(value: 0)
        let events = OSAllocatedUnfairLock<[String]>(initialState: [])

        stopQueue.enqueueStop {
            events.withLock { $0.append("stop1-start") }
            enteredFirstStop.signal()
            releaseFirstStop.wait()
            events.withLock { $0.append("stop1-end") }
        }

        // enqueueStop 自体は停止処理の完了を待たずに戻るため、ここで開始シグナルを受け取れる。
        XCTAssertEqual(enteredFirstStop.wait(timeout: .now() + 2.0), .success)

        let waitFinished = DispatchSemaphore(value: 0)
        DispatchQueue.global(qos: .userInitiated).async {
            stopQueue.stopSynchronously {
                events.withLock { $0.append("stop2") }
            }
            waitFinished.signal()
        }

        // 1つ目の停止が未完了の間は後続の同期停止が先に進まない。
        XCTAssertEqual(waitFinished.wait(timeout: .now() + 0.05), .timedOut)

        releaseFirstStop.signal()
        XCTAssertEqual(waitFinished.wait(timeout: .now() + 2.0), .success)
        XCTAssertEqual(events.withLock { $0 }, ["stop1-start", "stop1-end", "stop2"])
    }

    func testMicrophoneAudioRecorderCancelAndDeinitWaitForPendingStopAndRepeatedStopIsSafe() throws {
        let stopQueue = AudioEngineStopQueue(label: "com.voiceime.tests.recorder-lifecycle")

        // 1) 未開始状態での連続 stop / cancel が安全に空配列を返す。
        var recorder: MicrophoneAudioRecorder? = MicrophoneAudioRecorder(stopQueue: stopQueue)
        XCTAssertEqual(try recorder?.stop(), [])
        XCTAssertEqual(try recorder?.stop(), [])
        recorder?.cancel()
        recorder?.cancel()

        // 2) 先行する非同期停止が進行中に cancel() を呼ぶと、その完了を同期的に待ってから返る。
        let firstDone = OSAllocatedUnfairLock<Bool>(initialState: false)
        stopQueue.enqueueStop {
            Thread.sleep(forTimeInterval: 0.04)
            firstDone.withLock { $0 = true }
        }
        recorder?.cancel()
        XCTAssertTrue(firstDone.withLock { $0 })

        // 3) 先行する非同期停止が進行中に deinit が走ってもデッドロックせず完了を待ってから破棄される。
        let secondDone = OSAllocatedUnfairLock<Bool>(initialState: false)
        stopQueue.enqueueStop {
            Thread.sleep(forTimeInterval: 0.04)
            secondDone.withLock { $0 = true }
        }
        recorder = nil
        XCTAssertTrue(secondDone.withLock { $0 })
    }

    /// 1サンプルずつリトルエンディアンで詰める独立リファレンスWAV生成（バイト一致検証用）。
    private func makeReferenceWavData(samples: [Int16]) -> Data {
        let dataSize = UInt32(samples.count * 2)
        let riffChunkSize = 36 + dataSize
        var data = Data()
        data.reserveCapacity(44 + Int(dataSize))
        func appendLE<T: FixedWidthInteger>(_ value: T) {
            var le = value.littleEndian
            withUnsafeBytes(of: &le) { data.append(contentsOf: $0) }
        }
        data.append(contentsOf: [0x52, 0x49, 0x46, 0x46])
        appendLE(riffChunkSize)
        data.append(contentsOf: [0x57, 0x41, 0x56, 0x45])
        data.append(contentsOf: [0x66, 0x6D, 0x74, 0x20])
        appendLE(UInt32(16))
        appendLE(UInt16(1))
        appendLE(UInt16(1))
        appendLE(UInt32(16_000))
        appendLE(UInt32(32_000))
        appendLE(UInt16(2))
        appendLE(UInt16(16))
        data.append(contentsOf: [0x64, 0x61, 0x74, 0x61])
        appendLE(dataSize)
        for sample in samples {
            appendLE(UInt16(bitPattern: sample))
        }
        return data
    }

    private func readUInt16LE(_ data: Data, offset: Int) -> UInt16 {
        UInt16(data[offset]) | (UInt16(data[offset + 1]) << 8)
    }

    private func readUInt32LE(_ data: Data, offset: Int) -> UInt32 {
        UInt32(data[offset])
            | (UInt32(data[offset + 1]) << 8)
            | (UInt32(data[offset + 2]) << 16)
            | (UInt32(data[offset + 3]) << 24)
    }
}
