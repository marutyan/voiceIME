import AppKit
import Foundation

/// 訂正の小窓で確定した内容。エンジンへの`correction_commit`と元の欄の置き換えに使う。
public struct QuickFixSubmission: Sendable, Equatable {
    public let correctedText: String
    /// チェックを入れ、表記と読みが正しい場合だけ1語入る。それ以外は空。
    public let glossaryAdditions: [GlossaryEntry]

    public init(correctedText: String, glossaryAdditions: [GlossaryEntry]) {
        self.correctedText = correctedText
        self.glossaryAdditions = glossaryAdditions
    }
}

/// 小窓から司令塔へ操作を伝えるための呼び先。小窓を開くたびに渡し直す。
public struct QuickFixPanelHandlers {
    /// 文を編集するたびに呼ばれる。下書きの送信の間引きは呼び出し側で行う。
    public var onTextChange: @MainActor (String) -> Void
    /// Enterで確定し、小窓を閉じた後に呼ばれる。
    public var onCommit: @MainActor (QuickFixSubmission) -> Void
    /// Escで取り消し、小窓を閉じた後に呼ばれる。
    public var onCancel: @MainActor () -> Void

    public init(
        onTextChange: @escaping @MainActor (String) -> Void,
        onCommit: @escaping @MainActor (QuickFixSubmission) -> Void,
        onCancel: @escaping @MainActor () -> Void
    ) {
        self.onTextChange = onTextChange
        self.onCommit = onCommit
        self.onCancel = onCancel
    }
}

/// 訂正の小窓の表示の抽象。試験では画面を出さない実装へ差し替える。
@MainActor
public protocol QuickFixPresenting: AnyObject {
    /// 小窓を開いているか。開いている間は新しい録音を始めない。
    var isPresenting: Bool { get }
    /// 直前の結果を全選択した状態で小窓を開く。
    func present(originalText: String, handlers: QuickFixPanelHandlers)
    /// エンジンが返した辞書の追加候補で、辞書の欄を更新する。候補が無ければ欄を隠す。
    func showSuggestions(_ suggestions: [CorrectionSuggestion])
    /// 呼び先を呼ばずに小窓を閉じる。
    func dismiss()
}

/// 小窓の寸法と色。試作 `docs/ui-mock/quick-fix.html` の 1 CSS px を 1 pt として扱う。
enum QuickFixPanelMetrics {
    /// 小窓の幅（`--panel-w`）と角丸。
    static let width: CGFloat = 440
    static let cornerRadius: CGFloat = 16
    /// 小窓の内側の余白（上・左右・下）。
    static let paddingTop: CGFloat = 12
    static let paddingSide: CGFloat = 14
    static let paddingBottom: CGFloat = 10
    /// 編集欄の最小と最大の高さ。最大を超えたら欄の中で巻き取る。
    static let textMinHeight: CGFloat = 64
    static let textMaxHeight: CGFloat = 160
    /// 差分の前後に見せる文字数。長い文でも変わった箇所が分かる範囲に絞る。
    static let diffContextLength = 8
    /// 文字色と欄の色（`--ink`、`--ink-muted`、`--ink-faint`、`--field`、`--field-line`）。
    static let ink = NSColor(srgbRed: 242 / 255, green: 242 / 255, blue: 244 / 255, alpha: 1)
    static let inkMuted = NSColor(white: 1, alpha: 0.55)
    static let inkFaint = NSColor(white: 1, alpha: 0.30)
    static let field = NSColor(white: 1, alpha: 0.06)
    static let fieldLine = NSColor(white: 1, alpha: 0.14)
    /// 差分の削除と追加の背景（`--del`、`--ins`）と、読みの誤りの文字色。
    static let deleted = NSColor(srgbRed: 1, green: 107 / 255, blue: 107 / 255, alpha: 0.28)
    static let inserted = NSColor(srgbRed: 182 / 255, green: 227 / 255, blue: 106 / 255, alpha: 0.30)
    static let errorText = NSColor(srgbRed: 1, green: 138 / 255, blue: 138 / 255, alpha: 1)
}

/// 直す前と直した後の、共通の前後を除いた中央の差分。1か所の訂正を想定した簡易な比較で、表示だけに使う。
public struct QuickFixDiff: Sendable, Equatable {
    public let prefix: String
    public let removed: String
    public let added: String
    public let suffix: String

    /// 変更が無いか。
    public var isEmpty: Bool { removed.isEmpty && added.isEmpty }

    /// 先頭と末尾から一致する文字を除き、置き換わった中央部分を取り出す。
    public static func middle(original: String, edited: String) -> QuickFixDiff {
        let a = Array(original)
        let b = Array(edited)
        var head = 0
        while head < a.count, head < b.count, a[head] == b[head] {
            head += 1
        }
        var tail = 0
        while tail < a.count - head, tail < b.count - head, a[a.count - 1 - tail] == b[b.count - 1 - tail] {
            tail += 1
        }
        return QuickFixDiff(
            prefix: String(a[0..<head]),
            removed: String(a[head..<(a.count - tail)]),
            added: String(b[head..<(b.count - tail)]),
            suffix: String(a[(a.count - tail)...])
        )
    }
}

/// 辞書の欄に書かれた表記と読みを確かめ、エンジンへ送る形にする。読みの規則はエンジンとの通信の決まりと同じ。
public enum QuickFixGlossaryInput {
    /// 読みの区切りに使える文字。
    static let readingSeparators: Set<Character> = ["、", ","]

    /// 読みとして受け付けるカタカナか。`ァ`（U+30A1）〜`ヺ`（U+30FA）と長音`ー`（U+30FC）だけを許す。
    public static func isKatakanaReading(_ reading: String) -> Bool {
        !reading.isEmpty && reading.unicodeScalars.allSatisfy { scalar in
            (0x30A1...0x30FA).contains(scalar.value) || scalar.value == 0x30FC
        }
    }

    /// 「、」か「,」で区切った読みを分け、前後の空白を除く。空の区切りは無視し、1つでもカタカナでなければ `nil` を返す。
    public static func parseReadings(_ text: String) -> [String]? {
        let readings = text
            .split(whereSeparator: { readingSeparators.contains($0) })
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        guard !readings.isEmpty, readings.allSatisfy(isKatakanaReading) else {
            return nil
        }
        return readings
    }

    /// 表記が空でなく、読みが正しい場合だけ辞書に足す1語を返す。
    public static func entry(surface: String, readingsText: String) -> GlossaryEntry? {
        let trimmedSurface = surface.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedSurface.isEmpty, let readings = parseReadings(readingsText) else {
            return nil
        }
        return GlossaryEntry(surface: trimmedSurface, readings: readings)
    }

    /// 欄に出す候補を選ぶ。すでに辞書にある語は足しても変わらないので除き、最初の1語だけを出す。
    public static func displayedSuggestion(from suggestions: [CorrectionSuggestion]) -> CorrectionSuggestion? {
        suggestions.first { !$0.inGlossary && !$0.surface.isEmpty }
    }
}

/// 元のアプリを前面のまま、文字を入力できる小窓。Escは取り消しとして扱う。
@MainActor
final class QuickFixPanel: NSPanel {
    /// 欄の外（チェックボックスなど）にフォーカスがあるときのEscの受け先。
    var onCancelOperation: (() -> Void)?

    /// 枠なしで、アプリを前面にしないパネルを作る。
    init() {
        super.init(
            contentRect: NSRect(x: 0, y: 0, width: QuickFixPanelMetrics.width, height: 200),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        isFloatingPanel = true
        level = .floating
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        hidesOnDeactivate = false
        becomesKeyOnlyIfNeeded = false
        isOpaque = false
        backgroundColor = .clear
        hasShadow = true
        isReleasedWhenClosed = false
        animationBehavior = .none
    }

    // 枠なしのパネルは既定ではキーウィンドウになれないため、文字入力のために許可する。
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }

    override func cancelOperation(_ sender: Any?) {
        onCancelOperation?()
    }
}

/// 直前の結果を訂正する小窓を、録音表示と同じ画面下の中央に出す。Enterで確定、Escで取り消し、⇧Enterで改行する。
@MainActor
public final class QuickFixPanelController: NSObject, QuickFixPresenting, NSTextViewDelegate, NSTextFieldDelegate {
    public private(set) var isPresenting = false

    private var panel: QuickFixPanel?
    private var handlers: QuickFixPanelHandlers?
    private var originalText = ""
    /// 小窓を開いたときの前面アプリ。閉じた後に自分のアプリが前面になっていた場合だけ、フォーカスを戻すために使う。
    private var previousApplication: NSRunningApplication?

    private let textView = NSTextView()
    private let textScrollView = NSScrollView()
    private var textHeightConstraint: NSLayoutConstraint?
    private let diffLabel = NSTextField(labelWithString: "")
    private let dictionaryBox = NSStackView()
    private let addCheckbox = NSButton(checkboxWithTitle: "", target: nil, action: nil)
    private let fieldsRow = NSStackView()
    private let surfaceField = QuickFixPanelController.makeInsetField()
    private let readingField = QuickFixPanelController.makeInsetField()
    private let dictionaryErrorLabel = NSTextField(labelWithString: "")

    public override init() {
        super.init()
    }

    // MARK: - QuickFixPresenting

    public func present(originalText: String, handlers: QuickFixPanelHandlers) {
        let panel = ensurePanel()
        self.handlers = handlers
        self.originalText = originalText
        previousApplication = NSWorkspace.shared.frontmostApplication
        isPresenting = true

        textView.string = originalText
        resetDictionary()
        refreshDiff()
        updateTextHeight()
        resizePanel(panel, repositionOnScreen: true)
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(textView)
        textView.selectAll(nil)
    }

    public func showSuggestions(_ suggestions: [CorrectionSuggestion]) {
        guard isPresenting, let panel else { return }
        guard let suggestion = QuickFixGlossaryInput.displayedSuggestion(from: suggestions) else {
            if !dictionaryBox.isHidden {
                resetDictionary()
                resizePanel(panel, repositionOnScreen: false)
            }
            return
        }
        // 本人が書き換えている欄は上書きしない（試作と同じ扱い）。
        if surfaceField.currentEditor() == nil {
            surfaceField.stringValue = suggestion.surface
        }
        if readingField.currentEditor() == nil {
            readingField.stringValue = suggestion.readings.joined(separator: "、")
        }
        if dictionaryBox.isHidden {
            dictionaryBox.isHidden = false
            resizePanel(panel, repositionOnScreen: false)
        }
    }

    public func dismiss() {
        handlers = nil
        closePanel()
    }

    // MARK: - キー操作

    public func textView(_ textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
        handleCommand(commandSelector, in: textView, allowsLineBreak: true)
    }

    public func control(_ control: NSControl, textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
        handleCommand(commandSelector, in: textView, allowsLineBreak: false)
    }

    /// Enterで確定、⇧Enterで改行（訂正文の欄だけ）、Escで取り消す。日本語入力の変換中は入力メソッドに任せる。
    private func handleCommand(_ selector: Selector, in editor: NSTextView, allowsLineBreak: Bool) -> Bool {
        if editor.hasMarkedText() {
            return false
        }
        switch selector {
        case #selector(NSResponder.insertNewline(_:)):
            if allowsLineBreak, NSApp.currentEvent?.modifierFlags.contains(.shift) == true {
                editor.insertNewlineIgnoringFieldEditor(nil)
                return true
            }
            commit()
            return true
        case #selector(NSResponder.cancelOperation(_:)):
            cancel()
            return true
        default:
            return false
        }
    }

    public func textDidChange(_ notification: Notification) {
        guard isPresenting, let panel else { return }
        let text = textView.string
        refreshDiff()
        updateTextHeight()
        if text == originalText, !dictionaryBox.isHidden {
            resetDictionary()
        }
        resizePanel(panel, repositionOnScreen: false)
        handlers?.onTextChange(text)
    }

    public func controlTextDidChange(_ obj: Notification) {
        setDictionaryError(nil)
    }

    // MARK: - 確定と取り消し

    /// 入力を確かめて小窓を閉じ、確定した内容を呼び先へ渡す。辞書の欄に誤りがあれば閉じずに理由を出す。
    private func commit() {
        let text = textView.string
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            NSSound.beep()
            return
        }
        var additions: [GlossaryEntry] = []
        if !dictionaryBox.isHidden, addCheckbox.state == .on {
            guard let entry = QuickFixGlossaryInput.entry(
                surface: surfaceField.stringValue,
                readingsText: readingField.stringValue
            ) else {
                let surfaceEmpty = surfaceField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                setDictionaryError(surfaceEmpty ? "表記を入力してください" : "読みはカタカナで書いてください")
                return
            }
            additions = [entry]
        }
        let onCommit = handlers?.onCommit
        handlers = nil
        closePanel()
        onCommit?(QuickFixSubmission(correctedText: text, glossaryAdditions: additions))
    }

    /// 何も送らずに小窓を閉じる。
    private func cancel() {
        let onCancel = handlers?.onCancel
        handlers = nil
        closePanel()
        onCancel?()
    }

    /// 小窓を隠し、元のアプリの入力欄へフォーカスを戻す。
    private func closePanel() {
        guard isPresenting else { return }
        isPresenting = false
        panel?.orderOut(nil)
        // 小窓はアプリを前面にしない作りだが、何かの拍子に前面になっていた場合は元のアプリへ戻す。
        if NSApp.isActive, let previousApplication,
           previousApplication.processIdentifier != ProcessInfo.processInfo.processIdentifier {
            previousApplication.activate()
        }
        previousApplication = nil
    }

    @objc private func toggleAddToDictionary() {
        fieldsRow.isHidden = addCheckbox.state != .on
        setDictionaryError(nil)
        if let panel { resizePanel(panel, repositionOnScreen: false) }
    }

    /// 辞書の欄の誤りを表示する。誤りが無いときは行ごと隠して余白を残さない。
    private func setDictionaryError(_ message: String?) {
        let wasHidden = dictionaryErrorLabel.isHidden
        dictionaryErrorLabel.stringValue = message ?? ""
        dictionaryErrorLabel.isHidden = (message == nil)
        if wasHidden != dictionaryErrorLabel.isHidden, let panel {
            resizePanel(panel, repositionOnScreen: false)
        }
    }

    // MARK: - 表示の更新

    /// 辞書の欄を隠し、チェックを既定（外す）に戻す。
    private func resetDictionary() {
        dictionaryBox.isHidden = true
        addCheckbox.state = .off
        fieldsRow.isHidden = true
        surfaceField.stringValue = ""
        readingField.stringValue = ""
        dictionaryErrorLabel.stringValue = ""
        dictionaryErrorLabel.isHidden = true
    }

    /// 直す前との差分を、削除は赤、追加は緑の背景で表示する。
    private func refreshDiff() {
        let diff = QuickFixDiff.middle(original: originalText, edited: textView.string)
        let font = NSFont.systemFont(ofSize: 13)
        guard !diff.isEmpty else {
            diffLabel.attributedStringValue = NSAttributedString(
                string: "変更はまだありません",
                attributes: [.font: font, .foregroundColor: QuickFixPanelMetrics.inkMuted]
            )
            return
        }
        let context = QuickFixPanelMetrics.diffContextLength
        let result = NSMutableAttributedString()
        let muted: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: QuickFixPanelMetrics.inkMuted]
        result.append(NSAttributedString(string: String(diff.prefix.suffix(context)), attributes: muted))
        if !diff.removed.isEmpty {
            result.append(NSAttributedString(string: diff.removed, attributes: [
                .font: font,
                .foregroundColor: QuickFixPanelMetrics.ink,
                .backgroundColor: QuickFixPanelMetrics.deleted,
                .strikethroughStyle: NSUnderlineStyle.single.rawValue,
            ]))
        }
        if !diff.added.isEmpty {
            result.append(NSAttributedString(string: diff.added, attributes: [
                .font: font,
                .foregroundColor: QuickFixPanelMetrics.ink,
                .backgroundColor: QuickFixPanelMetrics.inserted,
            ]))
        }
        result.append(NSAttributedString(string: String(diff.suffix.prefix(context)), attributes: muted))
        diffLabel.attributedStringValue = result
    }

    /// 文の量に合わせて編集欄の高さを最小と最大の間で変える。
    private func updateTextHeight() {
        guard let layoutManager = textView.layoutManager, let container = textView.textContainer else { return }
        layoutManager.ensureLayout(for: container)
        let contentHeight = layoutManager.usedRect(for: container).height + textView.textContainerInset.height * 2
        textHeightConstraint?.constant = min(
            QuickFixPanelMetrics.textMaxHeight,
            max(QuickFixPanelMetrics.textMinHeight, ceil(contentHeight))
        )
    }

    /// 中身に合わせて小窓の高さを変える。下端を固定し、上へ伸ばす。開くときは前面のウィンドウがある画面の下中央へ置く。
    private func resizePanel(_ panel: QuickFixPanel, repositionOnScreen: Bool) {
        guard let content = panel.contentView else { return }
        content.layoutSubtreeIfNeeded()
        let size = CGSize(width: QuickFixPanelMetrics.width, height: ceil(content.fittingSize.height))
        var frame = panel.frame
        if repositionOnScreen, let visible = Self.targetVisibleFrame() {
            frame.origin.x = round(visible.midX - size.width / 2)
            frame.origin.y = round(visible.minY + OverlayMetrics.bottomMarginAboveDock)
        }
        frame.size = size
        panel.setFrame(frame, display: true)
        panel.invalidateShadow()
    }

    /// 録音表示と同じ規則で、前面のウィンドウがある画面の表示可能領域を選ぶ。
    private static func targetVisibleFrame() -> CGRect? {
        let screens = NSScreen.screens
        guard !screens.isEmpty else { return nil }
        let geometries = screens.map {
            OverlayPanelLayout.ScreenGeometry(frame: $0.frame, visibleFrame: $0.visibleFrame)
        }
        let mainIndex = NSScreen.main.flatMap { main in screens.firstIndex(of: main) }
        let index = OverlayPanelLayout.selectScreenIndex(
            screens: geometries,
            frontmostWindowCGFrame: OverlayPanelController.frontmostWindowCGFrame(),
            mainScreenIndex: mainIndex,
            mouseLocation: NSEvent.mouseLocation
        ) ?? 0
        return screens[index].visibleFrame
    }

    // MARK: - 組み立て

    /// 小窓を初回だけ組み立てる。地の色・枠・角丸・背景のぼかしは録音表示と同じ値を使う。
    private func ensurePanel() -> QuickFixPanel {
        if let panel { return panel }
        let panel = QuickFixPanel()
        panel.onCancelOperation = { [weak self] in self?.cancel() }

        let root = NSView()
        root.wantsLayer = true

        let backdrop = NSVisualEffectView()
        backdrop.material = .hudWindow
        backdrop.appearance = NSAppearance(named: .darkAqua)
        backdrop.blendingMode = .behindWindow
        backdrop.state = .active
        backdrop.wantsLayer = true
        backdrop.layer?.cornerRadius = QuickFixPanelMetrics.cornerRadius
        backdrop.layer?.masksToBounds = true

        let surface = NSView()
        surface.wantsLayer = true
        surface.layer?.cornerRadius = QuickFixPanelMetrics.cornerRadius
        surface.layer?.masksToBounds = true
        surface.layer?.backgroundColor = OverlayMetrics.pillBackground.cgColor
        surface.layer?.borderColor = OverlayMetrics.pillBorder.cgColor
        surface.layer?.borderWidth = OverlayMetrics.borderWidth

        let stack = NSStackView(views: [
            makeHeader(),
            makeTextArea(),
            makeDiffLabel(),
            makeDictionaryBox(),
            makeFooter(),
        ])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8
        stack.edgeInsets = NSEdgeInsets(
            top: QuickFixPanelMetrics.paddingTop,
            left: QuickFixPanelMetrics.paddingSide,
            bottom: QuickFixPanelMetrics.paddingBottom,
            right: QuickFixPanelMetrics.paddingSide
        )

        for view in [backdrop, surface, stack] {
            view.translatesAutoresizingMaskIntoConstraints = false
            root.addSubview(view)
            NSLayoutConstraint.activate([
                view.leadingAnchor.constraint(equalTo: root.leadingAnchor),
                view.trailingAnchor.constraint(equalTo: root.trailingAnchor),
                view.topAnchor.constraint(equalTo: root.topAnchor),
                view.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            ])
        }
        root.widthAnchor.constraint(equalToConstant: QuickFixPanelMetrics.width).isActive = true
        let innerWidth = QuickFixPanelMetrics.width - QuickFixPanelMetrics.paddingSide * 2
        for view in stack.arrangedSubviews {
            view.widthAnchor.constraint(equalToConstant: innerWidth).isActive = true
        }

        panel.contentView = root
        self.panel = panel
        return panel
    }

    /// 白い丸と「直前の結果を訂正」の見出し。
    private func makeHeader() -> NSView {
        let dot = NSView()
        dot.wantsLayer = true
        dot.layer?.backgroundColor = NSColor.white.cgColor
        dot.layer?.cornerRadius = 9
        dot.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            dot.widthAnchor.constraint(equalToConstant: 18),
            dot.heightAnchor.constraint(equalToConstant: 18),
        ])
        let title = makeLabel("直前の結果を訂正", size: 12, color: QuickFixPanelMetrics.inkMuted)
        let row = NSStackView(views: [dot, title])
        row.orientation = .horizontal
        row.alignment = .centerY
        row.spacing = 8
        return row
    }

    /// 直前の結果を編集する複数行の欄。
    private func makeTextArea() -> NSView {
        let container = NSView()
        container.wantsLayer = true
        container.layer?.cornerRadius = 10
        container.layer?.backgroundColor = QuickFixPanelMetrics.field.cgColor
        container.layer?.borderColor = QuickFixPanelMetrics.fieldLine.cgColor
        container.layer?.borderWidth = 1

        textScrollView.drawsBackground = false
        textScrollView.hasVerticalScroller = true
        textScrollView.autohidesScrollers = true
        textScrollView.borderType = .noBorder
        textScrollView.translatesAutoresizingMaskIntoConstraints = false

        textView.delegate = self
        textView.isRichText = false
        textView.allowsUndo = true
        textView.drawsBackground = false
        textView.isAutomaticQuoteSubstitutionEnabled = false
        textView.isAutomaticDashSubstitutionEnabled = false
        textView.isAutomaticSpellingCorrectionEnabled = false
        textView.isContinuousSpellCheckingEnabled = false
        textView.font = .systemFont(ofSize: 15)
        textView.textColor = QuickFixPanelMetrics.ink
        textView.insertionPointColor = QuickFixPanelMetrics.ink
        textView.textContainerInset = NSSize(width: 10, height: 8)
        textView.textContainer?.lineFragmentPadding = 0
        textView.textContainer?.widthTracksTextView = true
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.minSize = NSSize(width: 0, height: QuickFixPanelMetrics.textMinHeight)
        textView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineHeightMultiple = 1.15
        textView.defaultParagraphStyle = paragraph
        textView.typingAttributes = [
            .font: NSFont.systemFont(ofSize: 15),
            .foregroundColor: QuickFixPanelMetrics.ink,
            .paragraphStyle: paragraph,
        ]
        textView.appearance = NSAppearance(named: .darkAqua)
        textScrollView.documentView = textView

        container.addSubview(textScrollView)
        let height = container.heightAnchor.constraint(equalToConstant: QuickFixPanelMetrics.textMinHeight)
        textHeightConstraint = height
        NSLayoutConstraint.activate([
            textScrollView.leadingAnchor.constraint(equalTo: container.leadingAnchor, constant: 1),
            textScrollView.trailingAnchor.constraint(equalTo: container.trailingAnchor, constant: -1),
            textScrollView.topAnchor.constraint(equalTo: container.topAnchor, constant: 1),
            textScrollView.bottomAnchor.constraint(equalTo: container.bottomAnchor, constant: -1),
            height,
        ])
        return container
    }

    /// 差分を1〜2行で表示するラベル。
    private func makeDiffLabel() -> NSView {
        diffLabel.maximumNumberOfLines = 2
        diffLabel.lineBreakMode = .byTruncatingTail
        diffLabel.cell?.wraps = true
        return diffLabel
    }

    /// 「ユーザー辞書にも追加する」のチェックと、表記・読みの欄。候補が出たときだけ表示する。
    private func makeDictionaryBox() -> NSView {
        let separator = NSView()
        separator.wantsLayer = true
        separator.layer?.backgroundColor = OverlayMetrics.pillBorder.cgColor
        separator.translatesAutoresizingMaskIntoConstraints = false
        separator.heightAnchor.constraint(equalToConstant: 1).isActive = true

        addCheckbox.attributedTitle = NSAttributedString(
            string: "ユーザー辞書にも追加する",
            attributes: [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: QuickFixPanelMetrics.inkMuted]
        )
        addCheckbox.appearance = NSAppearance(named: .darkAqua)
        addCheckbox.target = self
        addCheckbox.action = #selector(toggleAddToDictionary)

        let surfaceColumn = makeFieldColumn(label: "表記", field: surfaceField)
        let readingColumn = makeFieldColumn(label: "読み（カタカナ。複数は「、」で区切る）", field: readingField)
        fieldsRow.setViews([surfaceColumn, readingColumn], in: .leading)
        fieldsRow.orientation = .horizontal
        fieldsRow.distribution = .fillEqually
        fieldsRow.spacing = 6

        dictionaryErrorLabel.font = .systemFont(ofSize: 11)
        dictionaryErrorLabel.textColor = QuickFixPanelMetrics.errorText

        dictionaryBox.setViews([separator, addCheckbox, fieldsRow, dictionaryErrorLabel], in: .leading)
        dictionaryBox.orientation = .vertical
        dictionaryBox.alignment = .leading
        dictionaryBox.spacing = 6
        for view in [separator, fieldsRow] {
            view.widthAnchor.constraint(equalTo: dictionaryBox.widthAnchor).isActive = true
        }
        return dictionaryBox
    }

    /// 小さな見出しと1行の入力欄を縦に並べる。
    private func makeFieldColumn(label: String, field: NSTextField) -> NSView {
        field.delegate = self
        field.font = .systemFont(ofSize: 13)
        field.textColor = QuickFixPanelMetrics.ink
        // 背景は角丸に合わせてレイヤーで塗る。セルに塗らせると余白の内側だけ二重に塗られる。
        field.drawsBackground = false
        field.isBordered = false
        field.focusRingType = .none
        field.wantsLayer = true
        field.layer?.backgroundColor = QuickFixPanelMetrics.field.cgColor
        field.layer?.cornerRadius = 7
        field.layer?.borderWidth = 1
        field.layer?.borderColor = QuickFixPanelMetrics.fieldLine.cgColor
        field.appearance = NSAppearance(named: .darkAqua)
        let column = NSStackView(views: [
            makeLabel(label, size: 11, color: QuickFixPanelMetrics.inkFaint),
            field,
        ])
        column.orientation = .vertical
        column.alignment = .leading
        column.spacing = 2
        field.widthAnchor.constraint(equalTo: column.widthAnchor).isActive = true
        return column
    }

    /// 操作の案内と、記録することの断り書き。
    private func makeFooter() -> NSView {
        let keys = makeLabel("Enter 確定　Esc 取り消し　⇧Enter 改行", size: 11, color: QuickFixPanelMetrics.inkFaint)
        let note = makeLabel("音声と訂正を記録します", size: 11, color: QuickFixPanelMetrics.inkFaint)
        let spacer = NSView()
        spacer.setContentHuggingPriority(.defaultLow, for: .horizontal)
        let row = NSStackView(views: [keys, spacer, note])
        row.orientation = .horizontal
        row.alignment = .centerY
        return row
    }

    /// 試作の入力欄と同じく、文字の左右に余白を取る1行の入力欄を作る。
    private static func makeInsetField() -> NSTextField {
        let field = NSTextField()
        field.cell = QuickFixInsetFieldCell(textCell: "")
        field.isEditable = true
        field.isSelectable = true
        field.cell?.isScrollable = true
        field.cell?.wraps = false
        return field
    }

    /// 指定の大きさと色の1行ラベルを作る。
    private func makeLabel(_ text: String, size: CGFloat, color: NSColor) -> NSTextField {
        let label = NSTextField(labelWithString: text)
        label.font = .systemFont(ofSize: size)
        label.textColor = color
        return label
    }
}

/// 入力欄の文字の周りに、試作の `padding: 4px 8px` 相当の余白を取るセル。
final class QuickFixInsetFieldCell: NSTextFieldCell {
    /// 左右と上下の余白（pt）。
    private static let inset = NSSize(width: 8, height: 3)

    override func drawingRect(forBounds rect: NSRect) -> NSRect {
        super.drawingRect(forBounds: rect.insetBy(dx: Self.inset.width, dy: Self.inset.height))
    }

    override func edit(withFrame rect: NSRect, in controlView: NSView, editor textObj: NSText, delegate: Any?, event: NSEvent?) {
        super.edit(
            withFrame: rect.insetBy(dx: Self.inset.width, dy: Self.inset.height),
            in: controlView,
            editor: textObj,
            delegate: delegate,
            event: event
        )
    }

    override func select(
        withFrame rect: NSRect,
        in controlView: NSView,
        editor textObj: NSText,
        delegate: Any?,
        start selStart: Int,
        length selLength: Int
    ) {
        super.select(
            withFrame: rect.insetBy(dx: Self.inset.width, dy: Self.inset.height),
            in: controlView,
            editor: textObj,
            delegate: delegate,
            start: selStart,
            length: selLength
        )
    }

    override var cellSize: NSSize {
        let size = super.cellSize
        return NSSize(width: size.width + Self.inset.width * 2, height: size.height + Self.inset.height * 2)
    }
}
