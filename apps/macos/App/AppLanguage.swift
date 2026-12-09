import Foundation

enum AppLanguage: String, CaseIterable {
    case english = "en"
    case japanese = "ja"

    static let preferenceKey = "appLanguage"

    static var current: Self {
        let value = UserDefaults.standard.string(forKey: preferenceKey)
        return value.flatMap(Self.init(rawValue:)) ?? .english
    }

    init(locale: Locale) {
        self = locale.language.languageCode?.identifier == Self.japanese.rawValue ? .japanese : .english
    }

    var locale: Locale { Locale(identifier: rawValue) }

    var displayName: String {
        switch self {
        case .english: "English"
        case .japanese: "日本語"
        }
    }

    func text(_ key: String, _ arguments: CVarArg...) -> String {
        let format: String
        switch self {
        case .english:
            format = key
        case .japanese:
            format = Self.japaneseBundle?.localizedString(forKey: key, value: key, table: nil) ?? key
        }
        return arguments.isEmpty ? format : String(format: format, locale: locale, arguments: arguments)
    }

    private static let japaneseBundle: Bundle? = {
        guard let url = Bundle.main.url(forResource: "ja", withExtension: "lproj") else { return nil }
        return Bundle(url: url)
    }()
}
