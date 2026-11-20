import AVFoundation
import ApplicationServices
import CoreGraphics
import Foundation

/// VoiceIMEの動作に必要なmacOSのプライバシー権限。
public enum RequiredPermission: String, CaseIterable, Sendable, Equatable {
    case microphone
    case accessibility
    case inputMonitoring

    /// ユーザーへ表示する権限名。
    public var displayName: String {
        switch self {
        case .microphone:
            return "マイク"
        case .accessibility:
            return "アクセシビリティ"
        case .inputMonitoring:
            return "入力監視"
        }
    }

    /// システム設定で許可する場所と理由の案内文。
    public var guidanceMessage: String {
        switch self {
        case .microphone:
            return "マイクの権限がありません。「システム設定 > プライバシーとセキュリティ > マイク」で VoiceIME を許可してください。"
        case .accessibility:
            return "アクセシビリティの権限がありません。「システム設定 > プライバシーとセキュリティ > アクセシビリティ」で VoiceIME を許可してください（入力先の照合と貼り付けに必要です）。"
        case .inputMonitoring:
            return "入力監視の権限がありません。「システム設定 > プライバシーとセキュリティ > 入力監視」で VoiceIME を許可してください（起動キーの監視に必要です）。"
        }
    }
}

/// 3つの権限の許可状態をまとめたスナップショット。
public struct PermissionStatus: Sendable, Equatable {
    public let microphone: Bool
    public let accessibility: Bool
    public let inputMonitoring: Bool

    public init(microphone: Bool, accessibility: Bool, inputMonitoring: Bool) {
        self.microphone = microphone
        self.accessibility = accessibility
        self.inputMonitoring = inputMonitoring
    }

    /// 未許可の権限一覧を返す。
    public var missingPermissions: [RequiredPermission] {
        var missing: [RequiredPermission] = []
        if !microphone { missing.append(.microphone) }
        if !accessibility { missing.append(.accessibility) }
        if !inputMonitoring { missing.append(.inputMonitoring) }
        return missing
    }

    /// 不足している権限すべてを1通の通知本文へまとめる。
    public func missingSummaryMessage() -> String? {
        let missing = missingPermissions
        guard !missing.isEmpty else { return nil }
        if missing.count == 1 {
            return missing[0].guidanceMessage
        }
        let paths = missing.map { "・システム設定 > プライバシーとセキュリティ > \($0.displayName)" }
            .joined(separator: "\n")
        return "以下の権限が許可されていません。VoiceIME を許可してから再起動してください。\n\(paths)"
    }
}

/// 権限確認の抽象化。実機ではmacOS APIを呼び、テストでは状態を差し替える。
public protocol PermissionChecking: Sendable {
    func currentStatus() -> PermissionStatus
    func requestMicrophonePermissionIfNeeded() async -> Bool
}

/// macOS標準APIを用いてマイク・アクセシビリティ・入力監視の権限を確認するチェッカー。
public struct SystemPermissionChecker: PermissionChecking {
    public init() {}

    public func currentStatus() -> PermissionStatus {
        let mic = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
        let ax = AXIsProcessTrusted()
        let input = CGPreflightListenEventAccess()
        return PermissionStatus(microphone: mic, accessibility: ax, inputMonitoring: input)
    }

    public func requestMicrophonePermissionIfNeeded() async -> Bool {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized:
            return true
        case .notDetermined:
            return await AVCaptureDevice.requestAccess(for: .audio)
        case .denied, .restricted:
            return false
        @unknown default:
            return false
        }
    }
}
