import CoreGraphics
import SwiftUI
import UniformTypeIdentifiers

struct ArchiveView: View {
    @ObservedObject var model: ArchiveModel
    @Environment(\.locale) private var locale
    @State private var aiSheet: ArchiveAISheet?
    @State private var previewOnly = false

    private var language: AppLanguage { AppLanguage(locale: locale) }

    private var singleSelection: ArchiveEntry? {
        guard model.selection.count == 1 else { return nil }
        return model.selectedEntries.first
    }

    private var showsPreviewOnly: Bool { previewOnly && singleSelection?.isDirectory == false }

    var body: some View {
        VStack(spacing: 0) {
            if let archive = model.archive {
                if !showsPreviewOnly {
                    header(archive)
                    Divider()
                }
                HSplitView {
                    if !showsPreviewOnly { files.frame(minWidth: 310, idealWidth: 495) }
                    details.frame(minWidth: 235, idealWidth: 335)
                }
            } else {
                VStack(spacing: 18) {
                    Image(systemName: "archivebox")
                        .font(.system(size: 46, weight: .light))
                        .foregroundStyle(.secondary)
                        .accessibilityHidden(true)
                    Text("Intelligent Archive").font(.largeTitle.bold())
                    Text("Drop an archive here to open it.\nDrop a file or folder to create an archive.")
                        .multilineTextAlignment(.center).foregroundStyle(.secondary)
                    HStack {
                        Button("Open Archive…", action: model.chooseArchive).buttonStyle(.borderedProminent)
                        Button("New Archive…", action: model.newArchive)
                    }
                }
                .padding(30)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            if !showsPreviewOnly && (model.activity != nil || model.message != nil) {
                Divider()
                HStack(spacing: 10) {
                    if let activity = model.activity {
                        if let fraction = model.progress {
                            ProgressView(value: min(max(fraction, 0), 1)).frame(width: 105)
                            Text(fraction, format: .percent.precision(.fractionLength(0))).monospacedDigit()
                        } else {
                            ProgressView().controlSize(.small)
                        }
                        Text(model.cancelling ? "Cancelling…" : activity)
                        Spacer()
                        Button("Cancel", action: model.cancel).disabled(model.cancelling)
                    } else if let message = model.message {
                        Text(verbatim: message.text(in: language)).textSelection(.enabled)
                        Spacer()
                    }
                }
                .font(.callout).padding(.horizontal, 16).padding(.vertical, 9)
            }
        }
        .frame(minWidth: 720, minHeight: 480)
        .background {
            if showsPreviewOnly {
                ArchivePreviewKeys(move: model.navigatePreview)
                    .frame(width: 0, height: 0)
                    .accessibilityHidden(true)
            }
        }
        .overlay {
            if model.dropTargeted {
                RoundedRectangle(cornerRadius: 9)
                    .strokeBorder(Color.accentColor, style: StrokeStyle(lineWidth: 3, dash: [7]))
                    .padding(6).allowsHitTesting(false)
            }
        }
        .onDrop(of: [UTType.fileURL], isTargeted: $model.dropTargeted, perform: receiveDrop)
        .navigationTitle(showsPreviewOnly ? archiveDisplayName(singleSelection?.path ?? "") :
                         model.archive.map { archiveDisplayName($0.url.lastPathComponent) } ?? "Intelligent Archive")
        .toolbar {
            if showsPreviewOnly {
                ToolbarItemGroup(placement: .primaryAction) {
                    previewNavigationButton(.first, "First Preview", symbol: "arrow.up.to.line",
                                            help: "Go to the first file (↑)", id: "archive-app-preview-first")
                    previewNavigationButton(.previous, "Previous Preview", symbol: "chevron.left",
                                            help: "Go to the previous file (←)", id: "archive-app-preview-previous")
                    previewNavigationButton(.next, "Next Preview", symbol: "chevron.right",
                                            help: "Go to the next file (→)", id: "archive-app-preview-next")
                    previewNavigationButton(.last, "Last Preview", symbol: "arrow.down.to.line",
                                            help: "Go to the last file (↓)", id: "archive-app-preview-last")
                }
                ToolbarItem(placement: .primaryAction) {
                    Button("Back to List", action: closePreviewOnly)
                        .keyboardShortcut(.cancelAction)
                        .accessibilityIdentifier("archive-app-preview-back")
                }
            } else {
                ToolbarItemGroup(placement: .primaryAction) {
                    Button(action: model.chooseArchive) { Label("Open", systemImage: "folder") }
                        .help("Open an archive").disabled(model.blocksChanges)
                    Button(action: model.newArchive) { Label("New", systemImage: "plus") }
                        .help("Create an archive").disabled(model.blocksChanges)
                    Button(action: openAIConnection) {
                        Label("Connect to AI…", systemImage: "link")
                            .labelStyle(.iconOnly)
                    }
                    .disabled(model.blocksChanges || model.panel != nil)
                    .help("Connect to AI…")
                    .accessibilityLabel("Connect to AI…")
                    .accessibilityIdentifier("archive-app-ai-connect")
                    if LocalAIService.isAvailable, let archive = model.archive,
                       archive.document.overview.profile.lowercased() == "basic" {
                        Button {
                            aiSheet = .local(archive)
                        } label: {
                            Label("Local AI", systemImage: "sparkles")
                        }
                        .disabled(model.blocksChanges || model.panel != nil)
                        .help("Ask about the open Basic archive")
                        .accessibilityIdentifier("localAI.open")
                    }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button("Extract Selected", action: model.prepareExtraction)
                        .buttonStyle(.borderedProminent)
                        .tint(.blue)
                        .disabled(model.selection.isEmpty || model.blocksChanges)
                        .help("Extract the selected files and folders to a new folder")
                        .accessibilityIdentifier("archive-app-extract")
                }
            }
        }
        .sheet(item: $model.panel, onDismiss: model.dismissOutput) { mode in
            outputForm(mode).environment(\.locale, locale)
        }
        .sheet(item: $aiSheet) { target in
            Group {
                if model.archive?.document === target.document, model.panel == nil {
                    switch target {
                    case let .local(archive):
                        LocalAIQuestionView(archive: archive)
                    case let .connection(_, prompt):
                        ArchiveAIConnectionView(prompt: prompt)
                    }
                }
            }
            .environment(\.locale, locale)
        }
        .onChange(of: model.archive.map { ObjectIdentifier($0.document) }) { _, _ in
            closePreviewOnly()
            if aiSheet?.document !== model.archive?.document { aiSheet = nil }
        }
        .onChange(of: model.selection) { _, _ in
            if singleSelection?.isDirectory != false { closePreviewOnly() }
        }
        .onChange(of: model.panel) { _, panel in
            if panel != nil {
                closePreviewOnly()
                aiSheet = nil
            }
        }
        .onDisappear {
            closePreviewOnly()
            aiSheet = nil
            model.clearSelection()
        }
        .alert("Intelligent Archive", isPresented: Binding(
            get: { model.errorMessage != nil },
            set: { if !$0 { model.errorMessage = nil } }
        )) {
            Button("Close") { model.errorMessage = nil }
        } message: { Text(verbatim: model.errorMessage ?? "") }
    }

    private func openAIConnection() {
        let archive = model.archive
        let prompt = archive.flatMap { opened in
            ArchiveCodexPrompt(archiveURL: opened.url, bundledCLI: ArchiveCodexPrompt.bundledExecutable())
        }
        aiSheet = .connection(archive, prompt)
    }

    private func previewNavigationButton(_ direction: PreviewDirection, _ title: LocalizedStringKey,
                                         symbol: String, help: LocalizedStringKey, id: String) -> some View {
        Button { model.navigatePreview(direction) } label: {
            Label(title, systemImage: symbol)
        }
        .help(Text(help))
        .disabled(!model.canNavigatePreview(direction))
        .accessibilityIdentifier(id)
    }

    private func closePreviewOnly() {
        previewOnly = false
        model.cancelPreviewNavigation()
    }

    private func receiveDrop(_ providers: [NSItemProvider]) -> Bool {
        guard providers.count == 1, let provider = providers.first else {
            model.errorMessage = language.text("Drop one file or folder at a time.")
            return false
        }
        provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            let url: URL?
            if let data = item as? Data {
                url = URL(dataRepresentation: data, relativeTo: nil)
            } else {
                url = item as? URL
            }
            if let url, url.isFileURL {
                let access = ArchiveAccess(url)
                Task { @MainActor in model.receive(access) }
            } else {
                Task { @MainActor in
                    model.errorMessage = AppLanguage.current.text("The dropped file’s location could not be read.")
                }
            }
        }
        return true
    }

    private func header(_ archive: OpenedArchive) -> some View {
        let overview = archive.document.overview
        return VStack(alignment: .leading, spacing: 13) {
            Text(verbatim: archiveDisplayName(archive.url.lastPathComponent))
                .font(.title2.weight(.semibold)).lineLimit(1).truncationMode(.middle)
            HStack(spacing: 26) {
                statistic("Entries", overview.entryCount.formatted(.number.locale(locale)))
                statistic("Original Size", byteCount(overview.logicalSize, locale: locale))
                statistic("Archive Size", byteCount(overview.archiveSize, locale: locale))
                if let ratio = overview.compressionRatio, ratio.isFinite {
                    statistic("Compression Ratio", ratio.formatted(.number.precision(.fractionLength(2)).locale(locale)) + " : 1")
                }
                Spacer(minLength: 5)
                VStack(alignment: .trailing, spacing: 3) {
                    Text(verbatim: "\(overview.profile) · \(overview.formatVersion)")
                    Label("Structure Verified", systemImage: "checkmark.circle")
                        .help("The format and metadata were verified on open. File contents are verified during extraction.")
                }.font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 17)
    }

    private func statistic(_ title: LocalizedStringKey, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(verbatim: value).font(.body.weight(.semibold)).monospacedDigit()
        }
    }

    private var files: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("Search paths", text: Binding(get: { model.query }, set: model.search))
                    .textFieldStyle(.plain)
                    .accessibilityIdentifier("archive-app-path-search")
                if !model.query.isEmpty {
                    Button { model.search("") } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).accessibilityLabel("Clear Search")
                }
            }
            .padding(10).disabled(model.blocksChanges)
            Divider()
            Table(model.entries, selection: Binding(get: { model.selection }, set: { ids in
                if !showsPreviewOnly { model.select(ids) }
            })) {
                TableColumn("Path") { entry in
                    let name = archiveDisplayName(entry.path)
                    HStack(spacing: 6) {
                        let kind = ArchiveMediaKind(entry: entry)
                        Image(systemName: entry.isDirectory ? "folder" : kind?.previewSymbol ?? "doc")
                            .foregroundStyle(.secondary)
                        Text(verbatim: name).lineLimit(1).truncationMode(.middle)
                    }
                    .help(name)
                    .accessibilityLabel(language.text(entry.isDirectory ? "Folder %@" : "File %@", name))
                }
                TableColumn("Size") { entry in
                    Text(verbatim: entry.isDirectory ? "—" : byteCount(entry.size, locale: locale))
                        .monospacedDigit().foregroundStyle(.secondary)
                }.width(min: 62, ideal: 77, max: 95)
            }
            .disabled(model.blocksChanges)
            .overlay {
                if model.entries.isEmpty, model.activity == nil {
                    Text(verbatim: language.text(model.query.utf8.count > ArchiveModel.maximumQueryBytes ?
                         "Use a search term of 512 bytes or fewer." :
                         model.query.isEmpty ? "This archive is empty." : "No matching entries."))
                        .multilineTextAlignment(.center)
                        .foregroundStyle(.secondary)
                }
            }
            Divider()
            HStack {
                Text(verbatim: language.text("Page %lld · %lld entries", Int64(model.cursors.count), Int64(model.entries.count)))
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button(action: model.previousPage) { Image(systemName: "chevron.left") }
                    .accessibilityLabel("Previous Page").disabled(model.cursors.count == 1 || model.activity != nil)
                Button(action: model.nextPage) { Image(systemName: "chevron.right") }
                    .accessibilityLabel("Next Page").disabled(model.nextCursor == nil || model.activity != nil)
            }.padding(9)
        }
    }

    @ViewBuilder private var details: some View {
        if let entry = singleSelection {
            ArchiveEntryDetails(entry: entry, preview: model.preview, previewIssue: model.previewIssue,
                                loadingEmbedded: model.activity != nil, previewOnly: showsPreviewOnly,
                                openPreviewOnly: model.blocksChanges ? nil : { previewOnly = true },
                                mediaSelection: model.mediaSelection)
        } else {
            VStack(spacing: 10) {
                Image(systemName: model.selection.isEmpty ? "sidebar.right" : "doc.on.doc")
                    .font(.title2).accessibilityHidden(true)
                if model.selection.isEmpty {
                    Text("Select an item to see its details")
                } else {
                    Text(verbatim: language.text("%lld selected", Int64(model.selection.count)))
                }
            }.foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func outputForm(_ mode: OutputPanel) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(verbatim: language.text(mode == .pack ? "New Archive" : "Extract Selected")).font(.title2.bold())
            Form {
                if mode == .pack {
                    LabeledContent("Source") {
                        if model.sources.count > 1 {
                            Button(language.text("%lld selected items", Int64(model.sources.count)), action: model.chooseSource)
                        } else {
                            locationButton(model.sources.first?.url, empty: "Choose a File or Folder…",
                                           select: model.chooseSource)
                        }
                    }
                    Picker("Profile", selection: $model.includePreviews) {
                        Text("Basic").tag(false)
                        Text("Preview").tag(true)
                    }.pickerStyle(.segmented)
                    Text(verbatim: language.text(model.includePreviews ? "Store previews for supported files." : "Store the original files and folders."))
                        .font(.caption).foregroundStyle(.secondary)
                    Picker("Compression", selection: $model.compression) {
                        Text("Fast").tag(1)
                        Text("Standard").tag(3)
                        Text("High").tag(15)
                    }.pickerStyle(.segmented)
                } else {
                    LabeledContent("Selection") {
                        Text(verbatim: language.text("%lld selected items", Int64(model.selection.count)))
                    }
                }
                LabeledContent("Destination") {
                    locationButton(model.destination?.url ?? model.suggestedDestination,
                                   empty: "Choose a Parent Folder…", select: model.chooseDestination)
                }
                TextField(language.text(mode == .pack ? "File Name" : "New Folder Name"), text: $model.name)
                if archiveDisplayName(model.name) != model.name {
                    LabeledContent("Entered Name") { Text(verbatim: archiveDisplayName(model.name)).textSelection(.enabled) }
                }
                Text("Create the output under the selected parent folder using the new name.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                Spacer()
                Button("Cancel", action: model.dismissOutput).keyboardShortcut(.cancelAction)
                Button(language.text(mode == .pack ? "Create" : "Extract"), action: model.submitOutput)
                    .keyboardShortcut(.defaultAction)
                    .disabled(!model.canSubmitOutput)
            }
        }.padding(22).frame(width: 490)
    }

    private func locationButton(_ url: URL?, empty: String, select: @escaping () -> Void) -> some View {
        let placeholder = language.text(empty)
        return Button(action: select) {
            Text(verbatim: url.map { archiveDisplayName($0.lastPathComponent) } ?? placeholder)
                .lineLimit(1).truncationMode(.middle)
        }.help(url.map { archiveDisplayName($0.path) } ?? placeholder)
    }
}

private struct ArchiveEntryDetails: View {
    let entry: ArchiveEntry
    let preview: SelectedPreview?
    let previewIssue: String?
    let loadingEmbedded: Bool
    let previewOnly: Bool
    let openPreviewOnly: (() -> Void)?
    @ObservedObject var mediaSelection: ArchiveMediaSelection
    @Environment(\.locale) private var locale

    private var media: ArchiveMediaSelection.State {
        mediaSelection.state.entry?.id == entry.id ? mediaSelection.state : .idle
    }

    private var showsOriginal: Bool {
        switch media {
        case .loading, .ready: true
        case .idle, .failed: false
        }
    }

    var body: some View {
        if entry.supportsVisualPreview {
            VStack(alignment: .leading, spacing: 12) {
                if !previewOnly { fileDetails }
                visualPreview.frame(maxWidth: .infinity, maxHeight: .infinity)
                if !previewOnly, let preview {
                    Divider()
                    ScrollView { embeddedMetadata(preview) }.frame(maxHeight: 108)
                }
            }
            .font(.callout).padding(previewOnly ? 12 : 17)
        } else {
            ScrollView {
                Group {
                    if previewOnly { nonvisualPreviewOnly } else { textAndFileDetails }
                }
                .font(.callout).frame(maxWidth: .infinity, alignment: .leading).padding(17)
            }
            .id(entry.id)
        }
    }

    private var fileDetails: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(AppLanguage(locale: locale).text(entry.isDirectory ? "Folder" : "File"),
                  systemImage: entry.isDirectory ? "folder" : "doc")
                .font(.caption).foregroundStyle(.secondary)
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(verbatim: archiveDisplayName(entry.path)).font(.headline).textSelection(.enabled)
                    .lineLimit(entry.isDirectory ? nil : 2).truncationMode(.middle)
                if !entry.isDirectory, let openPreviewOnly {
                    Spacer(minLength: 0)
                    Button("Preview Only", action: openPreviewOnly)
                        .buttonStyle(.bordered).controlSize(.small)
                        .fixedSize(horizontal: true, vertical: false)
                        .accessibilityIdentifier("archive-app-preview-only")
                }
            }
            if !entry.isDirectory {
                Text(verbatim: byteCount(entry.size, locale: locale)).foregroundStyle(.secondary)
            }
            Divider()
        }
    }

    private var textAndFileDetails: some View {
        VStack(alignment: .leading, spacing: 12) {
            fileDetails
            textPreview
            if let preview {
                if !showsOriginal { embeddedContent(preview) }
                Divider()
                embeddedMetadata(preview)
            } else if entry.isDirectory {
                Text("Extracting this folder also restores its contents.").foregroundStyle(.secondary)
            } else if !showsOriginal {
                if let previewIssue {
                    Text(verbatim: previewIssue).foregroundStyle(.secondary).textSelection(.enabled)
                } else if !loadingEmbedded {
                    Text("No embedded preview. Use Extract Selected to retrieve the file.").foregroundStyle(.secondary)
                }
            }
        }
    }

    @ViewBuilder private var visualPreview: some View {
        switch media {
        case .idle:
            EmptyView()
        case .loading:
            ProgressView("Loading Original Preview…")
        case .ready(_, .image(let image)):
            fittedImage(image, label: "Original Image Preview")
                .accessibilityIdentifier("archive-app-original-image")
        case .ready(_, .video(let video)):
            ArchiveVideoView(source: video).id(ObjectIdentifier(video))
                .accessibilityIdentifier("archive-app-original-video")
        case .ready(_, .pdf(let document)):
            ArchivePDFPreviewView(document: document).id(ObjectIdentifier(document))
        case .failed:
            if let image = preview?.image {
                fittedImage(image, label: "Embedded Thumbnail")
            } else if previewOnly {
                previewFileInfo
            } else {
                previewUnavailable
            }
        case .ready(_, .text):
            EmptyView()
        }
    }

    @ViewBuilder private var nonvisualPreviewOnly: some View {
        if showsOriginal {
            textPreview
        } else if let preview, preview.image != nil || preview.text != nil {
            embeddedContent(preview)
        } else if loadingEmbedded {
            ProgressView("Loading Preview…")
        } else {
            previewFileInfo
        }
    }

    private var previewFileInfo: some View {
        let suffix = (entry.path as NSString).pathExtension
        return VStack(alignment: .leading, spacing: 12) {
            previewUnavailable.font(.headline)
            LabeledContent("File Name") {
                Text(verbatim: archiveDisplayName(entry.path)).textSelection(.enabled)
            }
            LabeledContent("Size") { Text(verbatim: byteCount(entry.size, locale: locale)) }
            if !suffix.isEmpty {
                LabeledContent("Extension") { Text(verbatim: archiveDisplayName(suffix)) }
            }
        }
        .frame(maxWidth: 520)
        .accessibilityIdentifier("archive-app-preview-file-info")
    }

    @ViewBuilder private var textPreview: some View {
        switch media {
        case .loading:
            ProgressView("Loading Original Preview…")
        case .ready(_, .text(let excerpt)):
            ArchiveTextPreviewView(text: excerpt.text, isTruncated: excerpt.isTruncated)
                .accessibilityIdentifier("archive-app-original-text")
        case .failed:
            previewUnavailable
        default:
            EmptyView()
        }
    }

    private var previewUnavailable: some View {
        Label("The original file cannot be previewed", systemImage: "exclamationmark.triangle")
            .foregroundStyle(.secondary)
    }

    private func fittedImage(_ image: CGImage, label: LocalizedStringKey) -> some View {
        GeometryReader { geometry in
            Image(decorative: image, scale: 1).resizable().scaledToFit()
                .frame(width: geometry.size.width, height: geometry.size.height)
                .accessibilityLabel(label)
        }
    }

    @ViewBuilder private func embeddedContent(_ preview: SelectedPreview) -> some View {
        if let image = preview.image {
            Image(decorative: image, scale: 1)
                .resizable().scaledToFit().frame(maxHeight: 275)
                .accessibilityLabel("Embedded Thumbnail")
        } else if let text = preview.text {
            ArchiveTextPreviewView(text: text)
        } else {
            Text("This preview cannot be displayed.").foregroundStyle(.secondary)
        }
    }

    private func embeddedMetadata(_ preview: SelectedPreview) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            LabeledContent("Type") { Text(verbatim: preview.record.mimeType) }
            LabeledContent("Status") { Text(verbatim: preview.record.status) }
            if let locator = preview.record.locator {
                LabeledContent("Location in Original") { Text(verbatim: locator) }
            }
            Text(verbatim: "\(preview.record.generatorID) \(preview.record.generatorVersion)")
            Text(verbatim: "BLAKE3  \(preview.record.sourceDigest)")
                .font(.caption.monospaced()).textSelection(.enabled)
        }
    }
}

private enum ArchiveAISheet: Identifiable {
    enum ID: Hashable { case local, connection }

    case local(OpenedArchive)
    case connection(OpenedArchive?, ArchiveCodexPrompt?)

    var id: ID {
        switch self {
        case .local: .local
        case .connection: .connection
        }
    }

    var document: ArchiveDocument? {
        switch self {
        case let .local(archive): archive.document
        case let .connection(archive, _): archive?.document
        }
    }
}

private func byteCount(_ bytes: UInt64, locale: Locale) -> String {
    Int64(clamping: bytes).formatted(.byteCount(style: .file).locale(locale))
}
