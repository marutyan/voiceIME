import CoreGraphics
import Foundation

/// 録音表示の寸法、色、時間を定義する。試作 `docs/ui-mock/overlay-muse.html` の 1 CSS px を 1 pt として扱う。
public enum OverlayMetrics {
    /// カプセルの幅と高さ（`--pill-w` と `--pill-h`）。
    public static let pillSize = CGSize(width: 152, height: 48)
    /// 左の円の直径、左余白、上余白。余白はカプセルの縁の内側から測る。
    public static let avatar: CGFloat = 40
    public static let avatarInset: CGFloat = 4
    public static let avatarTop: CGFloat = 3
    /// カプセルの縁の内側から先頭の棒までの距離（`--bars-left`）。
    public static let barsLeft: CGFloat = 54
    /// 棒の本数、幅、中心間隔、最大と無音時の高さ。
    public static let barCount = 20
    public static let barWidth: CGFloat = 2
    public static let barPitch: CGFloat = 4.4
    public static let barMax: CGFloat = 20
    public static let barMin: CGFloat = 1.5
    /// 外観設定に依存しないカプセルと棒の sRGB 色。
    public static let pillBackground = OverlayRGBAColor(red: 33 / 255, green: 33 / 255, blue: 33 / 255, alpha: 0.92)
    public static let pillBorder = OverlayRGBAColor(red: 1, green: 1, blue: 1, alpha: 0.10)
    public static let barColor = OverlayRGBAColor(red: 1, green: 1, blue: 1, alpha: 0.78)
    /// カプセルの縁と、下向きに落ちる影の寸法。
    static let borderWidth: CGFloat = 1
    static let shadowOffset: CGFloat = 6
    static let shadowBlur: CGFloat = 18
    static let shadowOpacity: Float = 0.35
    /// エラーは通常と同じ高さを使い、既存の最大幅で長い文を省略する。
    static let errorMaxWidth: CGFloat = 248
    static let errorFontSize: CGFloat = 12
    static let errorRightInset: CGFloat = 12
    /// 訂正の確定後の短い知らせ（「クリップボードにコピーしました（⌘V）」など）を省略せずに収める最大幅。
    static let noticeMaxWidth: CGFloat = 320
    /// 知らせの文字色。試作 `docs/ui-mock/quick-fix.html` の `--ink`（#f2f2f4）。
    static let noticeTextColor = OverlayRGBAColor(red: 242 / 255, green: 242 / 255, blue: 244 / 255, alpha: 1)
    /// 写真を短辺基準で切り抜くときの CSS 上の位置と拡大率。
    static let avatarObjectPosition = CGPoint(x: 0.62, y: 0.45)
    static let avatarImageScale: CGFloat = 1.5

    /// カプセルの出入りに使う透明度と移動・拡大縮小の時間。
    static let pillOpacityDuration: TimeInterval = 0.18
    static let pillTransformDuration: TimeInterval = 0.22
    static let pillHiddenOffset: CGFloat = 8
    static let pillHiddenScale: CGFloat = 0.92
    /// 波形の更新間隔と、出現時の棒1本ごとの間隔およびフェード時間。
    static let barTick: TimeInterval = 0.09
    static let barAppearanceStagger: TimeInterval = 0.012
    static let barOpacityDuration: TimeInterval = 0.12
    /// キャラクターが各状態で一往復する時間。
    static let bobDuration: TimeInterval = 1.6
    static let thinkDuration: TimeInterval = 0.9
    static let hopDuration: TimeInterval = 0.36

    /// Dock 上端からカプセル下端までの距離。
    public static let bottomMarginAboveDock: CGFloat = 14
    /// 完了の跳ねが始まってからフェードアウトを始めるまでの時間。
    public static let doneAutoHideDelay: Duration = .milliseconds(420)
    /// エラーを自動消去するまでの表示時間。
    public static let errorAutoHideDelay: Duration = .seconds(3)
    /// 訂正の確定後の知らせを表示しておく時間。置き換えられなかった理由まで読めるよう、試作の1.6秒より長くする。
    public static let noticeAutoHideDelay: Duration = .milliseconds(3500)

    /// メニューバーの表示切り替え項目に使うタイトルを返す。
    public static func menuTitle(isEnabled: Bool) -> String {
        isEnabled ? "録音中の表示（オン）" : "録音中の表示（オフ）"
    }
}

/// カプセルの固定色を AppKit に依存せず保持する sRGB の色。
public struct OverlayRGBAColor: Sendable, Equatable {
    let red: CGFloat
    let green: CGFloat
    let blue: CGFloat
    let alpha: CGFloat
}

/// 録音ウィンドウが表示する状態。
public enum OverlayState: Sendable, Equatable {
    /// 待機時または表示オフ時。ウィンドウ自体を非表示にする。
    case hidden
    /// 録音中。マイクの音量を棒の高さで表示する。
    case recording
    /// 録音終了後から結果到着までの処理中。小さな波を左から右へ流す。
    case processing
    /// 貼り付け完了。キャラクターが跳ね、短い待ち時間のあとで自動消去する。
    case done
    /// キャラクターの横に短いエラー理由を表示する。
    case error(message: String)
    /// キャラクターの横に、訂正の結果などの短い知らせを白い文字で表示する。
    case notice(message: String)

    /// ウィンドウを画面に出すべき状態か。
    public var isVisible: Bool {
        if case .hidden = self {
            return false
        }
        return true
    }
}

/// 完了またはエラーの自動消去タイマー種別と、古いタイマー発火を無視するための世代トークン。
public enum OverlayAutoHideSchedule: Sendable, Equatable {
    case done(token: UInt64)
    case error(token: UInt64)
    case notice(token: UInt64)
}

/// `AppCoordinator` のライフサイクルから `OverlayStateMachine` へ渡す入力イベント。
public enum OverlayEvent: Sendable, Equatable {
    case setEnabled(Bool)
    case recordingStarted
    /// 認識エンジンから届いた途中結果。録音表示ではそのまま現在の状態を保つ。
    case partialReceived(seq: Int, text: String)
    case recordingCancelled
    case processingStarted
    case sessionFinishedEmpty
    case pasteSucceeded
    case pasteFallback(PasteFallbackReason)
    case errorOccurred(message: String, isEngineError: Bool = false)
    /// 訂正の確定後など、エラーではない短い知らせを出す。
    case noticeShown(message: String)
    case engineReady
    case autoHideTimerFired(token: UInt64)
}

/// `OverlayStateMachine.apply(_:)` が返す遷移結果とタイマー制御指示。
public struct OverlayTransition: Sendable, Equatable {
    public let displayState: OverlayState
    public let autoHideSchedule: OverlayAutoHideSchedule?
    public let shouldCancelAutoHide: Bool

    /// 表示状態とタイマー指示をまとめて遷移結果を作る。
    public init(
        displayState: OverlayState,
        autoHideSchedule: OverlayAutoHideSchedule? = nil,
        shouldCancelAutoHide: Bool = false
    ) {
        self.displayState = displayState
        self.autoHideSchedule = autoHideSchedule
        self.shouldCancelAutoHide = shouldCancelAutoHide
    }
}

/// `AppCoordinator` の状態遷移をオーバーレイ表示状態へ写像する UI 非依存の純粋ステートマシン。
public struct OverlayStateMachine: Sendable, Equatable {
    /// メニューの「録音中の表示」設定値。オフでも内部の進行状態は追い、オンに戻したとき即座に反映する。
    public private(set) var isEnabled: Bool
    /// 表示設定がオンのときに出すべき本来の状態。
    public private(set) var activeState: OverlayState = .hidden

    private var autoHideToken: UInt64 = 0
    private var activeErrorIsEngineError: Bool = false

    /// 保存済みの表示設定を反映して待機状態を作る。
    public init(isEnabled: Bool = true) {
        self.isEnabled = isEnabled
    }

    /// 現在の設定を反映した最終的な表示状態。
    public var displayState: OverlayState {
        isEnabled ? activeState : .hidden
    }

    /// イベントを適用して次の表示状態と自動消去タイマー指示を返す。
    @discardableResult
    public mutating func apply(_ event: OverlayEvent) -> OverlayTransition {
        switch event {
        case let .setEnabled(enabled):
            isEnabled = enabled
            return OverlayTransition(displayState: displayState)

        case .recordingStarted:
            activeErrorIsEngineError = false
            activeState = .recording
            autoHideToken &+= 1
            return OverlayTransition(displayState: displayState, shouldCancelAutoHide: true)

        case .partialReceived:
            return OverlayTransition(displayState: displayState)

        case .recordingCancelled, .sessionFinishedEmpty:
            activeErrorIsEngineError = false
            activeState = .hidden
            autoHideToken &+= 1
            return OverlayTransition(displayState: displayState, shouldCancelAutoHide: true)

        case .processingStarted:
            activeErrorIsEngineError = false
            activeState = .processing
            autoHideToken &+= 1
            return OverlayTransition(displayState: displayState, shouldCancelAutoHide: true)

        case .pasteSucceeded:
            activeErrorIsEngineError = false
            activeState = .done
            autoHideToken &+= 1
            return OverlayTransition(
                displayState: displayState,
                autoHideSchedule: .done(token: autoHideToken),
                shouldCancelAutoHide: true
            )

        case let .pasteFallback(reason):
            activeErrorIsEngineError = false
            activeState = .error(message: reason.overlayMessage)
            autoHideToken &+= 1
            return OverlayTransition(
                displayState: displayState,
                autoHideSchedule: .error(token: autoHideToken),
                shouldCancelAutoHide: true
            )

        case let .errorOccurred(message, isEngineError):
            activeErrorIsEngineError = isEngineError
            let cleaned = message.trimmingCharacters(in: .whitespacesAndNewlines)
            activeState = .error(message: cleaned.isEmpty ? "エラーが発生しました" : cleaned)
            autoHideToken &+= 1
            return OverlayTransition(
                displayState: displayState,
                autoHideSchedule: .error(token: autoHideToken),
                shouldCancelAutoHide: true
            )

        case let .noticeShown(message):
            activeErrorIsEngineError = false
            activeState = .notice(message: message)
            autoHideToken &+= 1
            return OverlayTransition(
                displayState: displayState,
                autoHideSchedule: .notice(token: autoHideToken),
                shouldCancelAutoHide: true
            )

        case .engineReady:
            if case .error = activeState, activeErrorIsEngineError {
                activeErrorIsEngineError = false
                activeState = .hidden
                autoHideToken &+= 1
                return OverlayTransition(displayState: displayState, shouldCancelAutoHide: true)
            }
            return OverlayTransition(displayState: displayState)

        case let .autoHideTimerFired(token):
            guard token == autoHideToken else {
                return OverlayTransition(displayState: displayState)
            }
            activeErrorIsEngineError = false
            activeState = .hidden
            return OverlayTransition(displayState: displayState)
        }
    }
}

/// 録音中の PCM サンプルから波形バー用の音量レベル（0.0〜1.0）と棒の高さを算出する純粋計算ヘルパー。
public enum OverlayAudioLevel {
    /// 無音とみなす下限デシベル（RMS 約 0.00316）。
    public static let floorDecibels: Double = -50.0
    /// 最大バー高さに達する上限デシベル（RMS 約 0.316）。
    public static let ceilingDecibels: Double = -10.0

    /// Int16 PCM チャンクから対数スケールで正規化した音量レベル（0.0〜1.0）を返す。
    public static func normalizedLevel(from samples: [Int16]) -> Float {
        normalizedLevel(rms: AudioSegmenter.rms(of: samples))
    }

    /// 正規化 RMS（0.0〜1.0）を人間の聴覚に近いデシベル換算で 0.0〜1.0 へ写像する。
    public static func normalizedLevel(rms: Float) -> Float {
        guard rms > 0 else { return 0 }
        let db = 20.0 * log10(max(Double(rms), 1e-6))
        let span = ceilingDecibels - floorDecibels
        let normalized = (db - floorDecibels) / span
        return Float(max(0.0, min(1.0, normalized)))
    }

    /// 試作の棒ごとの位相差にマイク音量を掛け、無音時はすべて最小の高さへ戻す。
    static func listeningBarHeights(level: Double, phase: Double) -> [CGFloat] {
        let level = min(1, max(0, level))
        return (0..<OverlayMetrics.barCount).map { index in
            let ripple = 0.6 + 0.4 * sin(Double(index) * 0.9 + phase / 3)
            let span = OverlayMetrics.barMax - OverlayMetrics.barMin
            return OverlayMetrics.barMin + span * CGFloat(level * ripple)
        }
    }

    /// 試作の位相式で、左から右へ流れる小さな波の高さを求める。
    static func processingBarHeights(phase: Double) -> [CGFloat] {
        (0..<OverlayMetrics.barCount).map { index in
            let wave = max(0, sin(Double(index) * 0.7 - phase * 0.45))
            return OverlayMetrics.barMin + CGFloat(wave * wave * 5)
        }
    }
}

/// マルチディスプレイ環境での前面スクリーン選択と下中央アンカー座標計算を行う純粋レイアウト計算。
public enum OverlayPanelLayout {
    /// `NSScreen` のフレーム情報を UI 非依存で扱うための軽量構造体（AppKit 左下原点座標）。
    public struct ScreenGeometry: Sendable, Equatable {
        public let frame: CGRect
        public let visibleFrame: CGRect

        /// 画面全体と Dock 等を除いた表示可能領域を記録する。
        public init(frame: CGRect, visibleFrame: CGRect) {
            self.frame = frame
            self.visibleFrame = visibleFrame
        }
    }

    /// 表示先の画面を決める手がかりにしてよいウィンドウかを返す。
    /// 透明なウィンドウや細い帯のウィンドウ（例：Slack が別の画面の上端に置く透明な 2560×32 の帯）は、
    /// 利用者が見ているウィンドウではないので除く。これを手がかりにすると、録音表示が別の画面へ飛ぶ。
    public static func isScreenHintWindow(bounds: CGRect, alpha: Double?) -> Bool {
        if let alpha, alpha < 0.01 { return false }
        return bounds.width >= minimumHintWindowSide && bounds.height >= minimumHintWindowSide
    }

    /// 手がかりにするウィンドウの幅と高さの下限（pt）。通常のアプリのウィンドウはこれより大きい。
    static let minimumHintWindowSide: CGFloat = 100

    /// 前面アプリのウィンドウ（CoreGraphics 左上原点座標）、`NSScreen.main`、マウス位置の優先順で表示対象スクリーンを選ぶ。
    public static func selectScreenIndex(
        screens: [ScreenGeometry],
        frontmostWindowCGFrame: CGRect?,
        mainScreenIndex: Int?,
        mouseLocation: CGPoint?
    ) -> Int? {
        guard !screens.isEmpty else { return nil }

        if let cgFrame = frontmostWindowCGFrame, cgFrame.width > 0, cgFrame.height > 0 {
            // CoreGraphics 座標はプライマリ画面（screens[0]）の左上が原点で Y 下向きのため AppKit 座標へ変換する。
            let primaryMaxY = screens[0].frame.maxY
            let appKitRect = CGRect(
                x: cgFrame.minX,
                y: primaryMaxY - cgFrame.maxY,
                width: cgFrame.width,
                height: cgFrame.height
            )
            let center = CGPoint(x: appKitRect.midX, y: appKitRect.midY)
            if let containingIndex = screens.firstIndex(where: { $0.frame.contains(center) }) {
                return containingIndex
            }
            var bestIndex: Int?
            var bestArea: CGFloat = 0
            for (index, screen) in screens.enumerated() {
                let intersection = screen.frame.intersection(appKitRect)
                if !intersection.isNull {
                    let area = intersection.width * intersection.height
                    if area > bestArea {
                        bestArea = area
                        bestIndex = index
                    }
                }
            }
            if let bestIndex {
                return bestIndex
            }
        }

        if let mainScreenIndex, screens.indices.contains(mainScreenIndex) {
            return mainScreenIndex
        }

        if let mouseLocation,
           let mouseIndex = screens.firstIndex(where: { $0.frame.contains(mouseLocation) }) {
            return mouseIndex
        }

        return 0
    }

    /// 影余白を含むパネル全体が、対象スクリーンの下中央（Dock 上端 + 14pt）へピル下端を合わせるウィンドウフレームを返す。
    public static func panelFrame(
        canvasSize: CGSize,
        bottomInset: CGFloat,
        in visibleFrame: CGRect
    ) -> CGRect {
        let originX = round(visibleFrame.midX - canvasSize.width / 2.0)
        let originY = round(visibleFrame.minY + OverlayMetrics.bottomMarginAboveDock - bottomInset)
        return CGRect(x: originX, y: originY, width: canvasSize.width, height: canvasSize.height)
    }

    /// 固定キャンバス内でピル本体を下中央アンカーへ配置するフレームを返す（幅が広がっても同じ中央位置に揃える）。
    public static func pillFrameInCanvas(
        pillSize: CGSize,
        canvasSize: CGSize,
        bottomInset: CGFloat
    ) -> CGRect {
        let originX = round((canvasSize.width - pillSize.width) / 2.0)
        return CGRect(x: originX, y: bottomInset, width: pillSize.width, height: pillSize.height)
    }

    /// エラー文言を右側に収めるために必要なカプセル幅を求める。`maxWidth` を超える分は省略される。
    static func errorPillSize(
        measuredTextWidth: CGFloat,
        maxWidth: CGFloat = OverlayMetrics.errorMaxWidth
    ) -> CGSize {
        let textLeft = OverlayMetrics.borderWidth + OverlayMetrics.barsLeft
        let width = textLeft + ceil(measuredTextWidth) + OverlayMetrics.errorRightInset
        return CGSize(
            width: min(maxWidth, max(OverlayMetrics.pillSize.width, width)),
            height: OverlayMetrics.pillSize.height
        )
    }

    /// CSS の `object-fit: cover` と `object-position` を AppKit の左下原点へ変換する。
    static func avatarImageFrame(imageSize: CGSize) -> CGRect {
        let diameter = OverlayMetrics.avatar
        let scale = diameter / min(imageSize.width, imageSize.height)
        let width = imageSize.width * scale
        let height = imageSize.height * scale
        let position = OverlayMetrics.avatarObjectPosition
        return CGRect(
            x: (diameter - width) * position.x,
            y: (diameter - height) * (1 - position.y),
            width: width,
            height: height
        )
    }
}
