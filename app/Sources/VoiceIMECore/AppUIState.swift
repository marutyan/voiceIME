import Foundation

/// メニューバーアイコンが表す4つの状態。
public enum AppIconState: Sendable, Equatable {
    case idle
    case recording
    case processing
    case error
}

/// メニューに表示する「画面の文字を使う」機能の現在状態。
public enum ScreenTextStatus: Sendable, Equatable {
    /// オンかつ画面収録の権限が許可されている。
    case enabled
    /// ユーザーがメニューでオフにしている。
    case disabled
    /// 機能はオンだが、画面収録の権限が無い。
    case permissionMissing

    /// 状態の短い日本語表記。
    public var displayName: String {
        switch self {
        case .enabled:
            return "オン"
        case .disabled:
            return "オフ"
        case .permissionMissing:
            return "権限なし"
        }
    }

    /// メニュー項目へ表示するタイトル。
    public var menuTitle: String {
        "画面の文字を使う（\(displayName)）"
    }
}

/// メニューバー表示とオーバーレイへ渡す現在のアプリ状態スナップショット。
public struct AppUIState: Sendable, Equatable {
    public let iconState: AppIconState
    public let statusText: String
    public let hotkeyMode: HotkeyMode
    public let screenTextStatus: ScreenTextStatus
    public let isOverlayEnabled: Bool
    public let overlayState: OverlayState
    /// 直前の認識・整形結果。メニューからの再貼り付けに使う。まだ無ければ `nil`。
    public let lastResultText: String?

    public init(
        iconState: AppIconState,
        statusText: String,
        hotkeyMode: HotkeyMode,
        screenTextStatus: ScreenTextStatus = .disabled,
        isOverlayEnabled: Bool = true,
        overlayState: OverlayState = .hidden,
        lastResultText: String?
    ) {
        self.iconState = iconState
        self.statusText = statusText
        self.hotkeyMode = hotkeyMode
        self.screenTextStatus = screenTextStatus
        self.isOverlayEnabled = isOverlayEnabled
        self.overlayState = overlayState
        self.lastResultText = lastResultText
    }
}
