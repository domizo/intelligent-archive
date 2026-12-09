import SwiftUI

struct AppSettingsView: View {
    @Binding var language: AppLanguage

    var body: some View {
        Form {
            Picker("Language", selection: $language) {
                ForEach(AppLanguage.allCases, id: \.self) { option in
                    Text(verbatim: option.displayName).tag(option)
                }
            }
            .accessibilityIdentifier("archive-settings-language")
        }
        .formStyle(.grouped)
        .frame(width: 380, height: 112)
    }
}
