import SwiftUI

@main
struct IntelligentArchiveApp: App {
    @NSApplicationDelegateAdaptor(FinderArchiveService.self) private var archiveService
    @Environment(\.openWindow) private var openWindow
    @AppStorage(AppLanguage.preferenceKey) private var language = AppLanguage.english

    var body: some Scene {
        let model = archiveService.model
        Window("Intelligent Archive", id: "archive") {
            ArchiveView(model: model)
                .environment(\.locale, language.locale)
                .onOpenURL { model.receive($0) }
                .onAppear {
                    let open = openWindow
                    archiveService.showArchiveWindow = { open(id: "archive") }
                }
        }
        .defaultSize(width: 990, height: 650)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button(language.text("Open Archive…"), action: model.chooseArchive)
                    .keyboardShortcut("o")
                Button(language.text("New Archive…"), action: model.newArchive)
                    .keyboardShortcut("n")
            }
            CommandGroup(replacing: .appSettings) {
                SettingsLink { Text(verbatim: language.text("Settings…")) }
                    .keyboardShortcut(",")
            }
        }
        Settings {
            AppSettingsView(language: $language)
                .environment(\.locale, language.locale)
        }
    }
}
