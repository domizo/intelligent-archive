import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ArchiveAIConnectionView: View {
    private enum Client: Hashable { case codex, claude }

    let prompt: ArchiveCodexPrompt?

    @Environment(\.dismiss) private var dismiss
    @Environment(\.locale) private var locale
    @State private var client: Client = .codex
    @State private var copyResult: Bool?
    @State private var skillStatus: CodexSkillInstallStatus?
    @State private var installingSkill = false
    @State private var claudeStatus: LocalizedStringKey?
    @State private var awaitingClaudeUpdate = false
    @State private var versions: AIIntegrationVersions?
    @State private var versionRefresh = 0

    private var claudeExtension: URL? {
        Bundle.main.url(forResource: "Intelligent Archive for Claude", withExtension: "mcpb")
    }

    private var claudeApp: URL? {
        NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.anthropic.claudefordesktop")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label("Connect to AI", systemImage: "link")
                    .font(.title2.weight(.semibold))
                Spacer()
                Button("Check Again", action: refreshVersions)
                    .disabled(versions == nil || installingSkill)
                    .accessibilityIdentifier("archive-app-refresh-ai-versions")
            }

            Picker("Desktop App", selection: $client) {
                Text("Codex Desktop").tag(Client.codex)
                Text("Claude Desktop").tag(Client.claude)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .accessibilityIdentifier("archive-app-ai-client")

            switch client {
            case .codex: codexContent
            case .claude: claudeContent
            }
        }
        .padding(22)
        .frame(width: 600)
        .task(id: versionRefresh) {
            let current = (try? await LocalAIService.integrationVersions()) ?? .unavailable
            guard !Task.isCancelled else { return }
            versions = current
            if awaitingClaudeUpdate, current.claude.state == .current {
                claudeStatus = "Claude extension updated."
                awaitingClaudeUpdate = false
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if !installingSkill { refreshVersions() }
        }
    }

    private var codexContent: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("The attachment skill lets Codex Desktop search .aiarc files attached to a local chat.")
            versionDetails(versions?.codex)

            if versions?.codex.state == .unavailable {
                Text("Use the macOS build that includes the attachment skill.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            } else if versions?.codex.state == .unknown {
                Text("Existing skills whose contents cannot be verified are preserved.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }

            if let prompt {
                DisclosureGroup("Connect the Open Archive with MCP") {
                    codexMCPContent(prompt)
                        .padding(.top, 8)
                }
                .accessibilityIdentifier("archive-app-codex-mcp-options")
            }

            Divider()
            HStack(spacing: 10) {
                if installingSkill {
                    ProgressView().controlSize(.small)
                } else if let skillStatus {
                    Text(skillMessage(skillStatus))
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .accessibilityIdentifier("archive-app-codex-skill-status")
                }
                Spacer()
                closeButton
                if let state = versions?.codex.state, state == .notInstalled || state == .updateAvailable {
                    let update = state == .updateAvailable
                    let title: LocalizedStringKey = update ? "Update Attachment Skill" : "Install Attachment Skill"
                    Button(title) {
                        installCodexSkill(update: update)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(installingSkill)
                    .accessibilityIdentifier(update ? "archive-app-update-codex-skill" : "archive-app-install-codex-skill")
                }
            }
        }
    }

    private func codexMCPContent(_ prompt: ArchiveCodexPrompt) -> some View {
        let promptText = prompt.text(localize: { AppLanguage(locale: locale).text($0) })
        return VStack(alignment: .leading, spacing: 8) {
            Text("Paste this setup prompt into a local Codex chat to give it read-only MCP access to the open archive.")
            VStack(alignment: .leading, spacing: 5) {
                Text("Codex Setup Prompt").font(.headline)
                ScrollView {
                    Text(verbatim: promptText)
                        .font(.system(.callout, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                }
                .frame(height: 195)
                .background(.quaternary, in: RoundedRectangle(cornerRadius: 8))
                .accessibilityIdentifier("archive-app-codex-prompt")
            }

            Text("The setup prompt includes the absolute archive path. A cloud model may receive content retrieved by Codex.")
                .font(.callout)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 10) {
                if let copyResult {
                    let message: LocalizedStringKey = copyResult ? "Copied." : "Could not copy."
                    Label(message, systemImage: copyResult ? "checkmark.circle" : "exclamationmark.circle")
                        .foregroundStyle(.secondary)
                        .accessibilityIdentifier("archive-app-codex-copy-status")
                }
                Spacer()
                Button("Copy Codex Setup") { copyResult = copy(promptText) }
                    .accessibilityIdentifier("archive-app-copy-codex")
            }
        }
    }

    private var claudeContent: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Enable the extension in Claude Desktop and choose one file under Archive (.aiarc) to grant read-only access.")
            versionDetails(versions?.claude)

            if let prompt {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Current Archive").font(.headline)
                    Text(verbatim: prompt.archivePath)
                        .font(.system(.callout, design: .monospaced))
                        .textSelection(.enabled)
                        .accessibilityIdentifier("archive-app-claude-archive-path")
                    Button("Copy Archive Path") {
                        claudeStatus = copy(prompt.archivePath) ? "Path copied." : "Could not copy."
                    }
                    .accessibilityIdentifier("archive-app-copy-claude-path")
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(.quaternary, in: RoundedRectangle(cornerRadius: 8))
            }

            Text("The extension package contains no archive paths or contents. Claude may send retrieved content to Anthropic to answer your question.")
                .font(.callout)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            if claudeExtension == nil {
                Text("Use the macOS build that includes the Claude extension.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            } else if claudeApp == nil {
                Text("In Claude Desktop settings, use Install Extension… to select the saved package.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }

            if let claudeStatus {
                Text(claudeStatus)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .accessibilityIdentifier("archive-app-claude-status")
            }

            Divider()
            HStack(spacing: 10) {
                Spacer()
                closeButton
                if let claudeExtension {
                    Button("Save Claude Extension…") { saveExtension(claudeExtension) }
                        .accessibilityIdentifier("archive-app-save-claude-extension")
                    if let claudeApp, let state = versions?.claude.state,
                       state == .notInstalled || state == .updateAvailable {
                        let update = state == .updateAvailable
                        let title: LocalizedStringKey = update ? "Update in Claude Desktop…" : "Open in Claude Desktop"
                        Button(title) {
                            openExtension(claudeExtension, in: claudeApp, update: update)
                        }
                        .buttonStyle(.borderedProminent)
                        .accessibilityIdentifier(update ? "archive-app-update-claude-extension" : "archive-app-open-claude-extension")
                    }
                }
            }
        }
    }

    private var closeButton: some View {
        Button("Close") { dismiss() }.keyboardShortcut(.cancelAction)
    }

    @ViewBuilder
    private func versionDetails(_ status: AIIntegrationVersionStatus?) -> some View {
        if let status {
            Grid(alignment: .leading, horizontalSpacing: 20, verticalSpacing: 6) {
                GridRow {
                    Text("Installed").foregroundStyle(.secondary)
                    Text(verbatim: status.installedVersion ?? "—").monospacedDigit()
                }
                GridRow {
                    Text("Bundled Version").foregroundStyle(.secondary)
                    Text(verbatim: status.bundledVersion ?? "—").monospacedDigit()
                }
                GridRow {
                    Text(versionMessage(status.state))
                        .gridCellColumns(2)
                        .accessibilityIdentifier("archive-app-ai-version-status")
                }
            }
            .font(.callout)
        } else {
            ProgressView("Checking versions…").controlSize(.small)
        }
    }

    private func versionMessage(_ state: AIIntegrationVersionState) -> LocalizedStringKey {
        switch state {
        case .notInstalled: "Not Installed"
        case .current: "Up to Date"
        case .updateAvailable: "Update Available"
        case .newerInstalled: "Installed Version Is Newer"
        case .unknown: "Could Not Verify Installed Version"
        case .unavailable: "Version Information Unavailable"
        }
    }

    private func refreshVersions() {
        versions = nil
        versionRefresh += 1
    }

    private func installCodexSkill(update: Bool) {
        installingSkill = true
        Task { @MainActor in
            defer { installingSkill = false }
            do {
                skillStatus = try await LocalAIService.installCodexSkill(update: update)
            } catch {
                skillStatus = .failed
            }
            refreshVersions()
        }
    }

    private func skillMessage(_ status: CodexSkillInstallStatus) -> LocalizedStringKey {
        switch status {
        case .installed: "Installed."
        case .updated: "Attachment skill updated."
        case .alreadyInstalled: "Already installed."
        case .conflict: "The existing skill was preserved. Check the Codex skills folder."
        case .failed: "Could not install the attachment skill."
        }
    }

    private func copy(_ text: String) -> Bool {
        let pasteboard = NSPasteboard.general
        pasteboard.prepareForNewContents(with: .currentHostOnly)
        return pasteboard.setString(text, forType: .string)
    }

    private func saveExtension(_ package: URL) {
        let language = AppLanguage(locale: locale)
        let panel = NSSavePanel()
        panel.title = language.text("Save Claude Extension")
        panel.prompt = language.text("Save")
        panel.canCreateDirectories = true
        panel.isExtensionHidden = false
        if let type = UTType(filenameExtension: "mcpb") {
            panel.allowedContentTypes = [type]
            panel.nameFieldStringValue = package.deletingPathExtension().lastPathComponent
        } else {
            panel.nameFieldStringValue = package.lastPathComponent
        }
        guard panel.runModal() == .OK, let destination = panel.url else { return }
        do {
            try FileManager.default.copyItem(at: package, to: destination)
            claudeStatus = "Extension saved."
        } catch CocoaError.fileWriteFileExists {
            claudeStatus = "A file with that name already exists. Choose a different name."
        } catch {
            claudeStatus = "Could not save the extension."
        }
    }

    private func openExtension(_ package: URL, in app: URL, update: Bool) {
        NSWorkspace.shared.open([package], withApplicationAt: app, configuration: NSWorkspace.OpenConfiguration()) { _, error in
            Task { @MainActor in
                if error != nil {
                    claudeStatus = "Could not open in Claude Desktop. Save the extension and select it in Claude settings."
                } else if update {
                    awaitingClaudeUpdate = true
                    claudeStatus = "Approve the update in Claude Desktop."
                } else {
                    claudeStatus = "Continue setting up the extension in Claude Desktop."
                }
            }
        }
    }
}
