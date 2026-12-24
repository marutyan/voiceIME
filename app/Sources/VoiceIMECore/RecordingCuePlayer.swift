import AVFoundation
import Foundation
import os

/// 録音開始と終了の合図を合成し、ファイルを作らずに再生する。
@MainActor
public final class RecordingCuePlayer {
    /// 録音の合図のオン／オフを保存する UserDefaults のキー。
    public static let enabledDefaultsKey = "VoiceIME.RecordingCueEnabled"
    /// 録音の開始・終了から同じプレーヤーを使い、毎回の合成を避ける。
    static let shared = RecordingCuePlayer()

    /// 2 音目の周波数で、開始と終了を聞き分けられるようにする。
    enum Cue: Double, CaseIterable {
        case start = 2349
        case end = 1319
    }

    /// 1 音目の周波数（Hz）。開始と終了で同じ音にする。
    nonisolated static let firstNoteFrequency = 1760.0

    private static let logger = Logger(subsystem: "com.voiceime.app", category: "RecordingCue")
    private var players: [Cue: AVAudioPlayer] = [:]

    /// 保存値が無い場合は録音の合図をオンにする。
    public static func isEnabled(in defaults: UserDefaults) -> Bool {
        defaults.object(forKey: enabledDefaultsKey) == nil || defaults.bool(forKey: enabledDefaultsKey)
    }

    /// メニューから録音の合図のオン／オフを切り替えて保存する。
    public static func setEnabled(_ enabled: Bool, in defaults: UserDefaults) {
        defaults.set(enabled, forKey: enabledDefaultsKey)
    }

    /// 録音を始める前に、起動時に合成データを AVFoundation に渡しておく。
    func prepare(defaults: UserDefaults?) {
        guard defaults != nil else { return }
        for cue in Cue.allCases where players[cue] == nil {
            do {
                let data = try WavWriter.makeWavData(samples: Self.samples(for: cue))
                let player = try AVAudioPlayer(data: data)
                player.prepareToPlay()
                players[cue] = player
            } catch {
                Self.logger.error("録音の合図を準備できませんでした: \(error.localizedDescription)")
            }
        }
    }

    /// 録音の開始や停止を待たせず、設定がオンなら準備済みの音を再生する。
    func play(_ cue: Cue, defaults: UserDefaults?) {
        guard let defaults, Self.isEnabled(in: defaults), let player = players[cue] else { return }
        player.currentTime = 0
        player.play()
    }

    /// 試作の正弦波と指数ゲインを足し合わせ、16-bit PCM に変換する。
    nonisolated static func samples(for cue: Cue) -> [Int16] {
        let notes = [(frequency: firstNoteFrequency, delay: 0.0), (frequency: cue.rawValue, delay: 0.06)]
        let attack = 0.008
        let decay = 0.28
        let stop = decay + 0.02
        let floorGain = 0.0001
        let peakGain = 0.22
        let gainRatio = peakGain / floorGain
        let sampleRate = Double(WavWriter.sampleRate)
        let frameCount = Int(((notes[1].delay + stop) * sampleRate).rounded())

        return (0..<frameCount).map { frame in
            let time = Double(frame) / sampleRate
            var sample = 0.0
            for note in notes {
                let elapsed = time - note.delay
                guard elapsed >= 0, elapsed < stop else { continue }
                // 指数ランプは音量の比を進行率で累乗する。減衰後は Web Audio と同じく停止まで下限ゲインを保つ。
                let gain = elapsed < attack
                    ? floorGain * pow(gainRatio, elapsed / attack)
                    : peakGain * pow(1 / gainRatio, min(1, (elapsed - attack) / (decay - attack)))
                sample += sin(2 * .pi * note.frequency * elapsed) * gain
            }
            return Int16((sample * Double(Int16.max)).rounded())
        }
    }
}
