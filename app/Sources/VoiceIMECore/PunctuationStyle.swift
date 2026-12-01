import Foundation

/// 貼り付ける文の句読点の形（「、。」か「，．」か）。
/// macOS の日本語入力の設定に出力をそろえるため、貼り付けの直前に読点と句点を置き換える。
public struct PunctuationStyle: Sendable, Equatable {
    /// 読点に使う文字。`nil` は整形結果のまま変えない。
    public let comma: Character?
    /// 句点に使う文字。`nil` は整形結果のまま変えない。
    public let period: Character?

    public init(comma: Character?, period: Character?) {
        self.comma = comma
        self.period = period
    }

    /// 整形結果の句読点を変えない設定。設定を読めないときとテストで使う。
    public static let asWritten = PunctuationStyle(comma: nil, period: nil)

    /// macOS の日本語入力が設定を保存する場所とキー（システム設定の「句読点の種類」）。
    static let inputMethodDomain = "com.apple.inputmethod.Kotoeri"
    static let inputMethodKey = "JIMPrefPunctuationTypeKey"

    /// 日本語入力の設定値から句読点の形を決める。
    /// 値は 0「。と、」、1「。と，」、2「．と、」、3「．と，」（下位の桁が読点、上位の桁が句点）。範囲外と未設定は変えない。
    public static func fromInputMethodSetting(_ rawValue: Int?) -> PunctuationStyle {
        guard let rawValue, (0...3).contains(rawValue) else {
            return .asWritten
        }
        return PunctuationStyle(
            comma: rawValue & 1 == 0 ? "、" : "，",
            period: rawValue & 2 == 0 ? "。" : "．"
        )
    }

    /// 今の macOS の日本語入力の設定を読む。設定を変えた直後の貼り付けから反映できるよう、呼ぶたびに読み直す。
    public static func systemSetting() -> PunctuationStyle {
        let value = CFPreferencesCopyAppValue(inputMethodKey as CFString, inputMethodDomain as CFString)
        return fromInputMethodSetting((value as? NSNumber)?.intValue)
    }

    /// 文中の「、」と「。」を、この形に置き換える。整形結果の句読点は「、。」だけなので、ほかの文字は変えない。
    /// 全角の「，」「．」は数値や英字の区切り（１，２３４．５、A．B）にも使われ、半角の「,」「.」は英字や数値の一部なので対象にしない。
    public func apply(to text: String) -> String {
        String(text.map { character -> Character in
            switch character {
            case "、": return comma ?? character
            case "。": return period ?? character
            default: return character
            }
        })
    }
}
