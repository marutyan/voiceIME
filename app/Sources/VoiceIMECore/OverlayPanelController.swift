import AppKit
import CoreGraphics
import Foundation
import ImageIO
import QuartzCore

/// フォーカスとクリックを奪わずに最前面へ表示するオーバーレイ用 `NSPanel`。
@MainActor
public final class OverlayPanel: NSPanel {
    /// オーバーレイパネルに必須のスタイルマスク（枠なし・非アクティブ化パネル）。
    public static let requiredStyleMask: NSWindow.StyleMask = [.borderless, .nonactivatingPanel]
    /// 全操作スペースとフルスクリーン補助を含む必須のコレクション挙動。
    public static let requiredCollectionBehavior: NSWindow.CollectionBehavior = [
        .canJoinAllSpaces,
        .fullScreenAuxiliary,
        .stationary,
        .ignoresCycle,
    ]

    /// クリックを透過する透明なパネルを指定フレームで作る。
    public init(contentRect: NSRect) {
        super.init(
            contentRect: contentRect,
            styleMask: Self.requiredStyleMask,
            backing: .buffered,
            defer: false
        )
        isFloatingPanel = true
        level = .floating
        collectionBehavior = Self.requiredCollectionBehavior
        ignoresMouseEvents = true
        hidesOnDeactivate = false
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        isReleasedWhenClosed = false
        animationBehavior = .none
    }

    public override var canBecomeKey: Bool { false }
    public override var canBecomeMain: Bool { false }

    /// 影余白の分だけ画面下端を越える配置でも、macOS による自動押し戻しでピル位置がズレないようにする。
    public override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect {
        frameRect
    }
}

/// 録音表示のパネルを前面画面の下中央へ配置し、状態とマイク音量を反映する。
@MainActor
public final class OverlayPanelController: NSObject {
    private static let horizontalShadowPadding: CGFloat = 32
    private static let topShadowPadding: CGFloat = 26
    private static let bottomShadowPadding: CGFloat = 42
    private static let canvasSize = CGSize(
        width: max(OverlayMetrics.errorMaxWidth, OverlayMetrics.noticeMaxWidth) + horizontalShadowPadding * 2,
        height: OverlayMetrics.pillSize.height + topShadowPadding + bottomShadowPadding
    )

    private var panel: OverlayPanel?
    private var canvasView: OverlayCanvasView?
    private var currentState: OverlayState = .hidden

    /// パネルは最初に表示するときに作り、起動直後は非表示にする。
    public override init() {
        super.init()
    }

    deinit {
        NotificationCenter.default.removeObserver(self)
    }

    /// 状態が変わったときだけ、表示やアニメーションを更新する。
    public func update(state: OverlayState) {
        guard state != currentState else { return }
        let previousState = currentState
        currentState = state

        if state == .hidden {
            guard let panel, let canvasView, panel.isVisible else { return }
            canvasView.animateHide { [weak panel] in panel?.orderOut(nil) }
            return
        }

        let (panel, canvasView) = ensurePanel()
        let isAppearing = !previousState.isVisible || !panel.isVisible
        canvasView.apply(state: state)
        if isAppearing {
            repositionPanelOnFrontmostScreen(panel)
            canvasView.animateShow(fromHidden: !panel.isVisible)
            panel.orderFrontRegardless()
        } else if state == .recording {
            // 前回の完了表示が消えきる前に次の録音を始めた場合も、今の前面のウィンドウがある画面へ置き直す。
            repositionPanelOnFrontmostScreen(panel)
        }
    }

    /// 録音中の正規化音量（0.0〜1.0）を波形表示へ渡す。
    public func updateAudioLevel(_ level: Float) {
        guard currentState == .recording else { return }
        canvasView?.setAudioLevel(level)
    }

    /// アプリ終了時などにアニメーションなしで即座にパネルを閉じる。
    public func hideImmediately() {
        currentState = .hidden
        canvasView?.hideImmediately()
        panel?.orderOut(nil)
    }

    /// 影の描画余白を持ったパネルを初回だけ作り、画面構成の変化を監視する。
    private func ensurePanel() -> (OverlayPanel, OverlayCanvasView) {
        if let panel, let canvasView { return (panel, canvasView) }
        let initialRect = NSRect(origin: .zero, size: Self.canvasSize)
        let panel = OverlayPanel(contentRect: initialRect)
        let canvas = OverlayCanvasView(frame: initialRect, bottomInset: Self.bottomShadowPadding)
        panel.contentView = canvas
        self.panel = panel
        self.canvasView = canvas
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleScreenParametersDidChange),
            name: NSApplication.didChangeScreenParametersNotification,
            object: nil
        )
        return (panel, canvas)
    }

    /// Dock や画面構成が変わったら表示中のパネルを置き直す。
    @objc private func handleScreenParametersDidChange() {
        guard let panel, panel.isVisible else { return }
        repositionPanelOnFrontmostScreen(panel)
    }

    /// 前面のウィンドウがある画面にパネルを配置する。
    private func repositionPanelOnFrontmostScreen(_ panel: OverlayPanel) {
        let screens = NSScreen.screens
        guard !screens.isEmpty else { return }
        let geometries = screens.map {
            OverlayPanelLayout.ScreenGeometry(frame: $0.frame, visibleFrame: $0.visibleFrame)
        }
        let mainIndex = NSScreen.main.flatMap { main in screens.firstIndex(of: main) }
        let targetIndex = OverlayPanelLayout.selectScreenIndex(
            screens: geometries,
            frontmostWindowCGFrame: Self.frontmostWindowCGFrame(),
            mainScreenIndex: mainIndex,
            mouseLocation: NSEvent.mouseLocation
        ) ?? 0
        let targetScreen = screens[targetIndex]
        let frame = OverlayPanelLayout.panelFrame(
            canvasSize: Self.canvasSize,
            bottomInset: Self.bottomShadowPadding,
            in: targetScreen.visibleFrame
        )
        panel.setFrame(frame, display: true)
    }

    /// 最前面アプリの通常ウィンドウから表示先の画面を判断するための座標を得る。訂正の小窓の配置にも使う。
    static func frontmostWindowCGFrame() -> CGRect? {
        guard let frontApp = NSWorkspace.shared.frontmostApplication else {
            return nil
        }
        let pid = frontApp.processIdentifier
        guard pid > 0, pid != ProcessInfo.processInfo.processIdentifier else {
            return nil
        }
        guard let windowInfoList = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements],
            kCGNullWindowID
        ) as? [[String: Any]] else {
            return nil
        }
        for info in windowInfoList {
            guard let ownerPid = info[kCGWindowOwnerPID as String] as? pid_t,
                  ownerPid == pid,
                  let layer = info[kCGWindowLayer as String] as? Int,
                  layer == 0,
                  let boundsDict = info[kCGWindowBounds as String] as? NSDictionary,
                  let rect = CGRect(dictionaryRepresentation: boundsDict),
                  OverlayPanelLayout.isScreenHintWindow(
                      bounds: rect,
                      alpha: (info[kCGWindowAlpha as String] as? NSNumber)?.doubleValue
                  ) else {
                continue
            }
            return rect
        }
        return nil
    }
}

/// カプセルの下端を固定し、影と出入りのアニメーションを描く余白を持つ。
@MainActor
private final class OverlayCanvasView: NSView {
    private let bottomInset: CGFloat
    private let pillView = OverlayPillView(frame: .zero)
    private var hideTask: Task<Void, Never>?

    /// カプセルを中央に置くための固定サイズのキャンバスを作る。
    init(frame: NSRect, bottomInset: CGFloat) {
        self.bottomInset = bottomInset
        super.init(frame: frame)
        wantsLayer = true
        pillView.layer?.opacity = 0
        addSubview(pillView)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    /// エラーでカプセルの横幅が変わっても中央と下端を揃える。
    func apply(state: OverlayState) {
        let pillSize = pillView.apply(state: state)
        pillView.frame = OverlayPanelLayout.pillFrameInCanvas(
            pillSize: pillSize,
            canvasSize: bounds.size,
            bottomInset: bottomInset
        )
        pillView.layoutSubtreeIfNeeded()
    }

    /// 最新のマイク音量をカプセル側の波形へ渡す。
    func setAudioLevel(_ level: Float) {
        pillView.setAudioLevel(level)
    }

    /// カプセルを下から浮かせ、途中で非表示が取り消された場合は現在の見た目から戻す。
    func animateShow(fromHidden: Bool) {
        hideTask?.cancel()
        hideTask = nil
        animateVisibility(true, fromHidden: fromHidden)
    }

    /// アニメーションを止めてカプセルを退場させ、変形が終わったらパネルを閉じる。
    func animateHide(completion: @escaping @MainActor () -> Void) {
        pillView.stopMotion()
        animateVisibility(false)
        hideTask?.cancel()
        hideTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(OverlayMetrics.pillTransformDuration))
            guard let self, !Task.isCancelled else { return }
            self.hideTask = nil
            completion()
        }
    }

    /// 後から古い退場処理が発火しないようにしてカプセルを消す。
    func hideImmediately() {
        hideTask?.cancel()
        hideTask = nil
        pillView.stopMotion()
        pillView.layer?.removeAllAnimations()
        pillView.layer?.opacity = 0
    }

    /// 試作と同じ時間で透明度と変形を別々に補間する。
    private func animateVisibility(_ isVisible: Bool, fromHidden: Bool = false) {
        guard let layer = pillView.layer else { return }
        let hiddenScale = OverlayMetrics.pillHiddenScale
        // レイヤーの基準点にかかわらず、拡大縮小はカプセル中央を基準にする。
        let hidden = CATransform3DMakeAffineTransform(CGAffineTransform(
            a: hiddenScale, b: 0, c: 0, d: hiddenScale,
            tx: (0.5 - layer.anchorPoint.x) * layer.bounds.width * (1 - hiddenScale),
            ty: (0.5 - layer.anchorPoint.y) * layer.bounds.height * (1 - hiddenScale)
                - OverlayMetrics.pillHiddenOffset
        ))
        let opacity = CABasicAnimation(keyPath: "opacity")
        opacity.fromValue = fromHidden ? Float(0) : (layer.presentation()?.opacity ?? layer.opacity)
        opacity.toValue = isVisible ? Float(1) : Float(0)
        opacity.duration = OverlayMetrics.pillOpacityDuration
        opacity.timingFunction = CAMediaTimingFunction(controlPoints: 0.25, 0.1, 0.25, 1)

        let transform = CABasicAnimation(keyPath: "transform")
        transform.fromValue = fromHidden ? hidden : (layer.presentation()?.transform ?? layer.transform)
        transform.toValue = isVisible ? CATransform3DIdentity : hidden
        transform.duration = OverlayMetrics.pillTransformDuration
        transform.timingFunction = CAMediaTimingFunction(controlPoints: 0.2, 0.9, 0.3, 1.2)

        CATransaction.begin()
        CATransaction.setDisableActions(true)
        layer.opacity = isVisible ? 1 : 0
        layer.transform = isVisible ? CATransform3DIdentity : hidden
        layer.add(opacity, forKey: "visibility.opacity")
        layer.add(transform, forKey: "visibility.transform")
        CATransaction.commit()
    }
}

/// 暗いカプセルの表面と、キャラクター、波形、エラー文を描画する。
@MainActor
private final class OverlayPillView: NSView {
    private let backdrop = NSVisualEffectView()
    private let surface = NSView()
    private let shadowLayer = CALayer()
    private let shadowMask = CAShapeLayer()
    private let avatar = OverlayAvatar()
    private let waveform = CALayer()
    private let errorLabel = NSTextField(labelWithString: "")
    private let bars = (0..<OverlayMetrics.barCount).map { _ in CALayer() }

    /// エラー理由の文字色。知らせを出した後にエラーへ戻ったときも赤に戻す。
    private static let errorTextColor = NSColor(srgbRed: 1, green: 105 / 255, blue: 97 / 255, alpha: 1)

    private var state: OverlayState = .hidden
    private var timer: Timer?
    private var phase: Double = 0
    private var audioLevel: Float = 0
    private var audioLevelTimestamp: TimeInterval = 0

    /// 外観に依存しない色を設定し、背後のぼかしと波形のレイヤーを組み立てる。
    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        shadowLayer.shadowColor = NSColor.black.cgColor
        shadowLayer.shadowOpacity = OverlayMetrics.shadowOpacity
        shadowLayer.shadowOffset = CGSize(width: 0, height: -OverlayMetrics.shadowOffset)
        shadowLayer.shadowRadius = OverlayMetrics.shadowBlur / 2
        shadowMask.fillRule = .evenOdd
        shadowLayer.mask = shadowMask
        layer?.addSublayer(shadowLayer)

        let radius = OverlayMetrics.pillSize.height / 2
        backdrop.material = .hudWindow
        backdrop.appearance = NSAppearance(named: .darkAqua)
        backdrop.blendingMode = .behindWindow
        backdrop.state = .active
        backdrop.wantsLayer = true
        backdrop.layer?.cornerRadius = radius
        backdrop.layer?.masksToBounds = true
        addSubview(backdrop)

        surface.wantsLayer = true
        surface.layer?.cornerRadius = radius
        surface.layer?.masksToBounds = true
        surface.layer?.backgroundColor = OverlayMetrics.pillBackground.cgColor
        surface.layer?.borderColor = OverlayMetrics.pillBorder.cgColor
        surface.layer?.borderWidth = OverlayMetrics.borderWidth
        surface.layer?.addSublayer(avatar.layer)
        surface.layer?.addSublayer(waveform)
        addSubview(surface)

        for (index, bar) in bars.enumerated() {
            bar.bounds = CGRect(x: 0, y: 0, width: OverlayMetrics.barWidth, height: OverlayMetrics.barMin)
            bar.position = CGPoint(
                x: OverlayMetrics.borderWidth + OverlayMetrics.barsLeft
                    + CGFloat(index) * OverlayMetrics.barPitch + OverlayMetrics.barWidth / 2,
                y: OverlayMetrics.pillSize.height / 2
            )
            bar.cornerRadius = OverlayMetrics.barWidth / 2
            bar.backgroundColor = OverlayMetrics.barColor.cgColor
            waveform.addSublayer(bar)
        }
        errorLabel.font = .systemFont(ofSize: OverlayMetrics.errorFontSize)
        errorLabel.textColor = Self.errorTextColor
        errorLabel.lineBreakMode = .byTruncatingTail
        errorLabel.maximumNumberOfLines = 1
        surface.addSubview(errorLabel)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    /// 表面、影、キャラクター、エラー文を CSS の位置に並べる。
    override func layout() {
        super.layout()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        shadowLayer.frame = bounds
        shadowMask.frame = bounds
        let radius = bounds.height / 2
        let outline = CGPath(roundedRect: bounds, cornerWidth: radius, cornerHeight: radius, transform: nil)
        let cutout = CGMutablePath()
        // 半透明のカプセルの内側に影の塗りが重ならないよう、影は外側だけに描く。
        cutout.addRect(bounds.insetBy(dx: -64, dy: -64))
        cutout.addPath(outline)
        shadowLayer.shadowPath = outline
        shadowMask.path = cutout

        backdrop.frame = bounds
        surface.frame = bounds
        let diameter = OverlayMetrics.avatar
        let border = OverlayMetrics.borderWidth
        avatar.layer.frame = CGRect(
            x: border + OverlayMetrics.avatarInset,
            y: bounds.height - border - OverlayMetrics.avatarTop - diameter,
            width: diameter,
            height: diameter
        )
        waveform.frame = bounds
        let textLeft = border + OverlayMetrics.barsLeft
        let labelHeight = errorLabel.intrinsicContentSize.height
        errorLabel.frame = CGRect(
            x: textLeft,
            y: (bounds.height - labelHeight) / 2,
            width: max(0, bounds.width - textLeft - OverlayMetrics.errorRightInset),
            height: labelHeight
        )
        CATransaction.commit()
    }

    /// 状態に応じたキャラクターと波形の動きを始め、必要なカプセル寸法を返す。
    func apply(state: OverlayState) -> CGSize {
        self.state = state
        avatar.animate(state: state)
        waveform.isHidden = false
        errorLabel.isHidden = true
        switch state {
        case .recording:
            phase = 0
            audioLevel = 0
            resetBars()
            revealBars()
            startWaveTimer()
        case .processing:
            startWaveTimer()
        case .done:
            stopWaveTimer()
            setBarHeights(OverlayAudioLevel.listeningBarHeights(level: 0, phase: 0))
        case let .error(message):
            stopWaveTimer()
            resetBars()
            waveform.isHidden = true
            errorLabel.textColor = Self.errorTextColor
            errorLabel.stringValue = message
            errorLabel.isHidden = false
            needsLayout = true
            return OverlayPanelLayout.errorPillSize(measuredTextWidth: errorLabel.intrinsicContentSize.width)
        case let .notice(message):
            // 知らせはエラーと同じ位置に白い文字で出し、長めの文も省略しないよう幅の上限を広げる。
            stopWaveTimer()
            resetBars()
            waveform.isHidden = true
            errorLabel.textColor = OverlayMetrics.noticeTextColor.nsColor
            errorLabel.stringValue = message
            errorLabel.isHidden = false
            needsLayout = true
            return OverlayPanelLayout.errorPillSize(
                measuredTextWidth: errorLabel.intrinsicContentSize.width,
                maxWidth: OverlayMetrics.noticeMaxWidth
            )
        case .hidden:
            stopMotion()
        }
        return OverlayMetrics.pillSize
    }

    /// 録音音量と受信時刻を保持し、途切れた入力を無音として扱えるようにする。
    func setAudioLevel(_ level: Float) {
        audioLevel = level
        audioLevelTimestamp = ProcessInfo.processInfo.systemUptime
    }

    /// パネルを隠す間は進行中の動きと定期更新を止める。
    func stopMotion() {
        stopWaveTimer()
        avatar.animate(state: .hidden)
    }

    /// 20 本の棒を左から 12 ms ずつずらして表示する。
    private func revealBars() {
        let start = CACurrentMediaTime()
        for (index, bar) in bars.enumerated() {
            let fade = CABasicAnimation(keyPath: "opacity")
            fade.fromValue = 0
            fade.toValue = 1
            fade.duration = OverlayMetrics.barOpacityDuration
            fade.beginTime = bar.convertTime(start, from: nil) + Double(index) * OverlayMetrics.barAppearanceStagger
            fade.fillMode = .backwards
            fade.timingFunction = CAMediaTimingFunction(name: .linear)
            bar.add(fade, forKey: "appearance")
        }
    }

    /// 次の録音やエラーから古い波形が見えないように棒を初期化する。
    private func resetBars() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for bar in bars {
            bar.removeAllAnimations()
            bar.bounds.size.height = OverlayMetrics.barMin
        }
        CATransaction.commit()
    }

    /// 試作と同じ 90 ms 周期で、録音中と整形中の波形を更新する。
    private func startWaveTimer() {
        guard timer == nil else { return }
        let timer = Timer(timeInterval: OverlayMetrics.barTick, repeats: true) { [weak self] timer in
            guard let self else {
                timer.invalidate()
                return
            }
            MainActor.assumeIsolated { self.tickWaveform() }
        }
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
    }

    /// 波形を更新する必要がなくなったら定期更新を解放する。
    private func stopWaveTimer() {
        timer?.invalidate()
        timer = nil
    }

    /// 現在のマイク音量、または整形中の位相から次の棒の高さを求める。
    private func tickWaveform() {
        phase += 1
        switch state {
        case .recording:
            let isRecent = ProcessInfo.processInfo.systemUptime - audioLevelTimestamp <= 0.25
            setBarHeights(OverlayAudioLevel.listeningBarHeights(level: isRecent ? Double(audioLevel) : 0, phase: phase))
        case .processing:
            setBarHeights(OverlayAudioLevel.processingBarHeights(phase: phase))
        default:
            break
        }
    }

    /// 直前の描画位置から次の高さまでを線形補間し、棒の中心は固定する。
    private func setBarHeights(_ heights: [CGFloat]) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for (bar, height) in zip(bars, heights) where bar.bounds.height != height {
            let change = CABasicAnimation(keyPath: "bounds.size.height")
            change.fromValue = bar.presentation()?.bounds.height ?? bar.bounds.height
            change.toValue = height
            change.duration = OverlayMetrics.barTick
            change.timingFunction = CAMediaTimingFunction(name: .linear)
            bar.bounds.size.height = height
            bar.add(change, forKey: "height")
        }
        CATransaction.commit()
    }
}

/// 円形の切り抜き内に画像または「A もち」を置き、状態ごとに中身だけを動かす。
@MainActor
private final class OverlayAvatar {
    let layer = CALayer()
    private let art = CALayer()
    private var restingTransform = CATransform3DIdentity

    /// アプリの対応フォルダにある画像を読み、無ければ既定の絵を組み立てる。
    init() {
        let diameter = OverlayMetrics.avatar
        let square = CGRect(x: 0, y: 0, width: diameter, height: diameter)
        layer.cornerRadius = diameter / 2
        layer.masksToBounds = true
        layer.backgroundColor = NSColor.white.cgColor
        art.frame = square
        layer.addSublayer(art)

        let url = FileManager.default.homeDirectoryForCurrentUser
            .appending(path: "Library/Application Support/VoiceIME/avatar.png")
        if FileManager.default.fileExists(atPath: url.path),
           let source = CGImageSourceCreateWithURL(url as CFURL, nil),
           let image = CGImageSourceCreateImageAtIndex(source, 0, nil) {
            let imageLayer = CALayer()
            imageLayer.contents = image
            imageLayer.frame = OverlayPanelLayout.avatarImageFrame(
                imageSize: CGSize(width: image.width, height: image.height)
            )
            art.backgroundColor = NSColor.white.cgColor
            art.masksToBounds = true
            art.addSublayer(imageLayer)
            let scale = OverlayMetrics.avatarImageScale
            restingTransform = CATransform3DMakeScale(scale, scale, 1)
            art.transform = restingTransform
        } else {
            drawMochi(in: square)
        }
    }

    /// 試作の bob、think、hop を円の内側に適用する。
    func animate(state: OverlayState) {
        art.removeAnimation(forKey: "avatarMotion")
        let motion = CAKeyframeAnimation(keyPath: "transform")
        let middle: CATransform3D
        let middleTime: Double
        let timing: CAMediaTimingFunction
        switch state {
        case .recording:
            middle = CATransform3DMakeTranslation(0, 1.5, 0)
            middleTime = 0.5
            motion.duration = OverlayMetrics.bobDuration
            motion.repeatCount = .infinity
            timing = CAMediaTimingFunction(name: .easeInEaseOut)
        case .processing:
            middle = CATransform3DMakeRotation(.pi / 30, 0, 0, 1)
            middleTime = 0.5
            motion.duration = OverlayMetrics.thinkDuration
            motion.repeatCount = .infinity
            timing = CAMediaTimingFunction(name: .easeInEaseOut)
        case .done, .notice:
            middle = CATransform3DScale(CATransform3DMakeTranslation(0, 5, 0), 1.06, 1.06, 1)
            middleTime = 0.4
            motion.duration = OverlayMetrics.hopDuration
            timing = CAMediaTimingFunction(name: .easeOut)
        case .hidden, .error:
            return
        }
        motion.values = [restingTransform, middle, restingTransform].map { NSValue(caTransform3D: $0) }
        motion.keyTimes = [0, NSNumber(value: middleTime), 1]
        motion.timingFunctions = [timing, timing]
        art.add(motion, forKey: "avatarMotion")
    }

    /// 試作の SVG と同じ塗り・輪郭を Core Graphics のパスで描く。
    private func drawMochi(in square: CGRect) {
        // SVG の左上原点から、レイヤーの左下原点に座標を変換する。
        var flip = CGAffineTransform(a: 1, b: 0, c: 0, d: -1, tx: 0, ty: square.height)
        art.backgroundColor = Self.color(0xf6efe2)
        let body = CAShapeLayer()
        body.frame = square
        body.path = CGPath(ellipseIn: CGRect(x: 5, y: 13, width: 30, height: 26), transform: &flip)
        body.fillColor = Self.color(0xfffaf0)
        body.strokeColor = Self.color(0xe3d6bd)
        art.addSublayer(body)

        let details: [(x: CGFloat, y: CGFloat, radius: CGFloat, color: CGColor)] = [
            (14.5, 23, 1.6, Self.color(0x3a3530)),
            (25.5, 23, 1.6, Self.color(0x3a3530)),
            (11.5, 27, 2, Self.color(0xf7c4b8, alpha: 0.8)),
            (28.5, 27, 2, Self.color(0xf7c4b8, alpha: 0.8)),
        ]
        for detail in details {
            let dot = CAShapeLayer()
            dot.frame = square
            dot.path = CGPath(ellipseIn: CGRect(
                x: detail.x - detail.radius, y: detail.y - detail.radius,
                width: detail.radius * 2, height: detail.radius * 2
            ), transform: &flip)
            dot.fillColor = detail.color
            art.addSublayer(dot)
        }
        let curve = CGMutablePath()
        curve.move(to: CGPoint(x: 17.5, y: 27.5), transform: flip)
        curve.addQuadCurve(to: CGPoint(x: 22.5, y: 27.5), control: CGPoint(x: 20, y: 29.5), transform: flip)
        let mouth = CAShapeLayer()
        mouth.frame = square
        mouth.path = curve
        mouth.fillColor = nil
        mouth.strokeColor = Self.color(0x3a3530)
        mouth.lineWidth = 1.2
        mouth.lineCap = .round
        art.addSublayer(mouth)
    }

    /// 試作の 16 進 RGB 色を Retina の描画にも使える sRGB 色へ変換する。
    private static func color(_ rgb: UInt32, alpha: CGFloat = 1) -> CGColor {
        NSColor(
            srgbRed: CGFloat((rgb >> 16) & 0xff) / 255,
            green: CGFloat((rgb >> 8) & 0xff) / 255,
            blue: CGFloat(rgb & 0xff) / 255,
            alpha: alpha
        ).cgColor
    }
}

extension OverlayRGBAColor {
    /// 試作の固定色を AppKit の描画に渡す。訂正の小窓でも同じ色を使う。
    var nsColor: NSColor {
        NSColor(srgbRed: red, green: green, blue: blue, alpha: alpha)
    }

    /// 試作の固定色を Core Animation の描画に渡す。
    var cgColor: CGColor {
        nsColor.cgColor
    }
}
