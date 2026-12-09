import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct LocalAIQuestionView: View {
    let archive: OpenedArchive

    @Environment(\.dismiss) private var dismiss
    @Environment(\.locale) private var locale
    @FocusState private var questionFocused: Bool
    @AppStorage("localAIModelPath") private var modelPath = ""
    @State private var modelCheckRevision = 0
    @State private var checkedModel: CheckedModel?
    @State private var question = ""
    @State private var result: LocalAIAnswer?
    @State private var error: String?
    @State private var request: Task<Void, Never>?
    @State private var cancelling = false

    private var submittedQuestion: String {
        question.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var modelCheck: ModelCheck {
        ModelCheck(path: modelPath, revision: modelCheckRevision)
    }

    private var modelReady: Bool {
        checkedModel?.check == modelCheck && checkedModel?.problem == nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 6) {
                Label("Ask Local AI", systemImage: "sparkles")
                    .font(.title2.weight(.semibold))
                Text(verbatim: archiveDisplayName(archive.url.lastPathComponent))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }

            modelSettings

            TextField("Ask about this archive", text: $question, axis: .vertical)
                .lineLimit(2...4)
                .focused($questionFocused)
                .disabled(request != nil)
                .accessibilityIdentifier("localAI.question")
            if submittedQuestion.utf8.count > 16_384 {
                Text("Keep your question to 16,384 bytes or less.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            if let result {
                response(result)
            } else if let error {
                Label {
                    Text(verbatim: AppLanguage(locale: locale).text(error))
                } icon: {
                    Image(systemName: "exclamationmark.circle")
                }
                .accessibilityIdentifier("localAI.error")
                Spacer(minLength: 0)
            } else {
                Spacer(minLength: 0)
            }
            Divider()

            HStack(spacing: 10) {
                if request != nil {
                    ProgressView().controlSize(.small)
                    let status: LocalizedStringKey = cancelling ? "Stopping…" : "Searching and answering locally…"
                    Text(status)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("Close") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                if request != nil {
                    Button("Stop", action: cancel)
                        .disabled(cancelling)
                        .accessibilityIdentifier("localAI.cancel")
                } else {
                    Button("Ask", action: ask)
                        .buttonStyle(.borderedProminent)
                        .keyboardShortcut(.defaultAction)
                        .disabled(!modelReady || submittedQuestion.isEmpty || submittedQuestion.utf8.count > 16_384)
                        .accessibilityIdentifier("localAI.ask")
                }
            }
        }
        .padding(22)
        .frame(width: 610, height: 528)
        .onAppear { questionFocused = true }
        .onDisappear { request?.cancel() }
        .task(id: modelCheck) { await checkModel(modelCheck) }
    }

    private var modelSettings: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Model").font(.headline)
                    if let model = modelCheck.url {
                        Text(verbatim: archiveDisplayName(model.lastPathComponent))
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .accessibilityIdentifier("localAI.modelName")
                    } else {
                        Text("Default LM Studio Model")
                            .foregroundStyle(.secondary)
                            .accessibilityIdentifier("localAI.modelName")
                    }
                }
                Spacer()
                Button("Choose Model…", action: chooseModel)
                    .accessibilityIdentifier("localAI.chooseModel")
                if !modelPath.isEmpty {
                    Button("Restore Default") { setModel(path: "") }
                        .accessibilityIdentifier("localAI.resetModel")
                }
            }

            if let checkedModel, checkedModel.check == modelCheck {
                if let problem = checkedModel.problem {
                    Text(verbatim: AppLanguage(locale: locale).text(problem))
                        .font(.callout)
                        .accessibilityIdentifier("localAI.modelStatus")
                    Button("Recheck Settings") { modelCheckRevision += 1 }
                        .accessibilityIdentifier("localAI.checkModel")
                } else {
                    Label("Ready", systemImage: "checkmark.circle")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .accessibilityIdentifier("localAI.modelStatus")
                }
            } else {
                Text("Checking Local AI settings…")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .accessibilityIdentifier("localAI.modelStatus")
            }
        }
        .disabled(request != nil)
    }

    private func chooseModel() {
        let language = AppLanguage(locale: locale)
        let panel = NSOpenPanel()
        panel.title = language.text("Choose a gpt-oss-20b Model")
        panel.prompt = language.text("Choose")
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        if let gguf = UTType(filenameExtension: "gguf") {
            panel.allowedContentTypes = [gguf]
        }
        if panel.runModal() == .OK, let url = panel.url {
            setModel(path: url.path)
        }
    }

    private func setModel(path: String) {
        modelPath = path
        modelCheckRevision += 1
        result = nil
        error = nil
    }

    private func checkModel(_ check: ModelCheck) async {
        let problem: String?
        do {
            try await LocalAIService.checkConfiguration(model: check.url)
            problem = nil
        } catch {
            problem = error.localizedDescription
        }
        if !Task.isCancelled, modelCheck == check {
            checkedModel = CheckedModel(check: check, problem: problem)
        }
    }

    private func response(_ result: LocalAIAnswer) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Answer").font(.headline)
                    Text(verbatim: result.answer)
                        .textSelection(.enabled)
                        .accessibilityIdentifier("localAI.answer")
                }
                Divider()
                VStack(alignment: .leading, spacing: 8) {
                    Text("Source Paths and Byte Ranges").font(.headline)
                    if result.sources.isEmpty {
                        Text("No source ranges were verified.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(Array(result.sources.enumerated()), id: \.offset) { _, source in
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Image(systemName: "doc.text").accessibilityHidden(true)
                            Text(verbatim: archiveDisplayName(source.path))
                                .accessibilityIdentifier("localAI.source.path")
                                .textSelection(.enabled)
                            Spacer(minLength: 8)
                            Text(verbatim: "[\(source.start), \(source.end))")
                                .monospacedDigit()
                                .accessibilityIdentifier("localAI.source.range")
                                .textSelection(.enabled)
                        }
                        .font(.callout)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.trailing, 5)
        }
    }

    private func ask() {
        let text = submittedQuestion
        guard modelReady, request == nil, !text.isEmpty, text.utf8.count <= 16_384 else { return }
        result = nil
        error = nil
        let access = archive.access
        let url = archive.url
        let model = modelCheck.url
        request = Task { @MainActor in
            defer {
                withExtendedLifetime(access) {}
                request = nil
                cancelling = false
            }
            do {
                let answer = try await LocalAIService.ask(archive: url, model: model, question: text)
                try Task.checkCancellation()
                result = answer
            } catch is CancellationError {
                // Closing the sheet or stopping a request discards its response.
            } catch {
                if !Task.isCancelled { self.error = error.localizedDescription }
            }
        }
    }

    private func cancel() {
        cancelling = true
        request?.cancel()
    }
}

private struct ModelCheck: Equatable {
    let path: String
    let revision: Int

    var url: URL? { path.isEmpty ? nil : URL(fileURLWithPath: path) }
}

private struct CheckedModel {
    let check: ModelCheck
    let problem: String?
}
