import AppKit
import CoreGraphics
import OSLog
import SwiftUI
import UniformTypeIdentifiers

/// A panel or Finder supplies the scoped URL. Keep this object alive while a
/// reader or a worker uses the URL, including after a cancellation request.
final class ArchiveAccess: @unchecked Sendable {
    let url: URL
    private let scoped: Bool

    init(_ url: URL) {
        self.url = url
        scoped = url.startAccessingSecurityScopedResource()
    }

    deinit {
        if scoped { url.stopAccessingSecurityScopedResource() }
    }
}

struct OpenedArchive {
    let document: ArchiveDocument
    let url: URL
    let access: ArchiveAccess
}

struct SelectedPreview {
    let record: ArchivePreview
    let text: String?
    let image: CGImage?

    init(_ record: ArchivePreview) {
        self.record = record
        let ready = record.status == "ready"
        if ready, record.mimeType == "text/plain", record.data.count <= 64 * 1024 {
            text = String(data: record.data, encoding: .utf8)
        } else {
            text = nil
        }
        image = ready && record.mimeType.hasPrefix("image/") ? ArchivePreviewImage.decode(record) : nil
    }
}

enum OutputPanel: String, Identifiable {
    case pack, extract
    var id: Self { self }
}

enum PreviewDirection: Hashable {
    case previous, next, first, last
}

enum ArchiveOperationMessage {
    case created(String)
    case extracted(String, warnings: [String])
    case cancelled

    func text(in language: AppLanguage) -> String {
        switch self {
        case let .created(name):
            return language.text("Created “%@”.", name)
        case let .extracted(name, warnings):
            let title = language.text("Extracted to “%@”.", name)
            return warnings.isEmpty ? title : title + " " + warnings.joined(separator: "\n")
        case .cancelled:
            return language.text("The operation was cancelled.")
        }
    }
}

extension ArchiveEntry {
    var supportsVisualPreview: Bool {
        switch ArchiveMediaKind(entry: self) {
        case .image, .video, .pdf: true
        default: false
        }
    }
}

@MainActor
final class ArchiveModel: ObservableObject {
    private enum ReadPurpose {
        case general, selectedPreview, previewNavigation
    }

    private struct PreviewDestination {
        let page: ArchivePage
        let cursors: [UInt64]
        let entryID: UInt64
    }

    static let maximumQueryBytes = 512
    private nonisolated static let pageSize = 100
    let mediaSelection = ArchiveMediaSelection()
    @Published private(set) var archive: OpenedArchive?
    @Published private(set) var entries: [ArchiveEntry] = []
    @Published private(set) var selection: Set<UInt64> = []
    @Published private(set) var preview: SelectedPreview?
    @Published private(set) var previewIssue: String?
    @Published private(set) var query = ""
    @Published private(set) var cursors: [UInt64] = [0]
    @Published private(set) var nextCursor: UInt64?
    @Published private(set) var activity: LocalizedStringKey?
    @Published private(set) var progress: Double?
    @Published private(set) var cancelling = false
    @Published private(set) var blocksChanges = false
    @Published private(set) var message: ArchiveOperationMessage?
    @Published var errorMessage: String?
    @Published var dropTargeted = false
    @Published var panel: OutputPanel?
    @Published private(set) var sources: [ArchiveAccess] = []
    @Published private(set) var suggestedDestination: URL?
    @Published private(set) var destination: ArchiveAccess?
    @Published var name = ""
    @Published var includePreviews = false
    @Published var compression = 3

    @Published private var previewBoundaries: Set<PreviewDirection> = []
    private var activeJob: ArchiveJob?
    private var activeReadPurpose: ReadPurpose?
    private var pendingURL: ArchiveAccess?
    private var progressTask: Task<Void, Never>?
    private var searchTask: Task<Void, Never>?
    // Superseded reads can still be inside a bounded Rust decode. Wait for
    // them here so repeated opens cannot multiply the per-reader memory budget.
    private let workQueue = DispatchQueue(label: "org.intelligentarchive.app.core", qos: .userInitiated)

    var selectedEntries: [ArchiveEntry] {
        entries.filter { selection.contains($0.id) }
    }

    func chooseArchive() {
        guard !blocksChanges else { return }
        let picker = NSOpenPanel()
        picker.title = AppLanguage.current.text("Open Archive")
        picker.canChooseDirectories = false
        picker.canChooseFiles = true
        if let type = UTType(filenameExtension: "aiarc") { picker.allowedContentTypes = [type] }
        if picker.runModal() == .OK, let url = picker.url {
            open(url, access: ArchiveAccess(url))
        }
    }

    func receive(_ url: URL) {
        receive(ArchiveAccess(url))
    }

    func receive(_ access: ArchiveAccess) {
        let url = access.url
        guard url.isFileURL else {
            errorMessage = AppLanguage.current.text("Choose a local file or folder.")
            return
        }
        if blocksChanges {
            pendingURL = access
            return
        }
        let isDirectory = (try? url.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) == true
        if !isDirectory, url.pathExtension.lowercased() == "aiarc" {
            panel = nil
            open(url, access: access)
        } else {
            newArchive()
            setSources([access])
        }
    }

    private func open(_ url: URL, access: ArchiveAccess, created: Bool = false) {
        searchTask?.cancel()
        run(created ? "Checking the new archive…" : "Opening Archive…",
            failure: created ? "The archive was created, but it could not be reopened." : nil) { job in
            let document = try ArchiveBridge.open(url, job: job)
            let firstPage = try document.page(query: "", after: 0, limit: Self.pageSize, job: job)
            return (OpenedArchive(document: document, url: url, access: access), firstPage)
        } success: { [weak self] opened, firstPage in
            guard let self else { return }
            self.archive = opened
            self.query = ""
            self.applyPage(firstPage, cursors: [0])
            Logger(subsystem: "dev.domizo.intelligentarchive", category: "document")
                .notice("Opened archive with \(opened.document.overview.entryCount, privacy: .public) entries")
            self.message = created ? .created(archiveDisplayName(url.lastPathComponent)) : nil
        }
    }

    func newArchive() {
        guard !blocksChanges else { return }
        sources = []
        suggestedDestination = nil
        destination = nil
        name = ""
        panel = .pack
    }

    @discardableResult
    func prepareFinderSelection(_ urls: [URL]) -> Bool {
        guard !blocksChanges, panel == nil,
              (1...ArchiveBridge.maximumSelectionCount).contains(urls.count),
              urls.allSatisfy(\.isFileURL) else { return false }
        newArchive()
        setSources(urls.map(ArchiveAccess.init))
        return true
    }

    func chooseSource() {
        let picker = NSOpenPanel()
        picker.title = AppLanguage.current.text("Choose Items to Archive")
        picker.canChooseDirectories = true
        picker.canChooseFiles = true
        picker.allowsMultipleSelection = true
        guard picker.runModal() == .OK else { return }
        guard (1...ArchiveBridge.maximumSelectionCount).contains(picker.urls.count) else {
            errorMessage = AppLanguage.current.text("Choose between 1 and 256 files or folders.")
            return
        }
        setSources(picker.urls.map(ArchiveAccess.init))
    }

    private func setSources(_ selection: [ArchiveAccess]) {
        guard let first = selection.first else { return }
        sources = selection
        let parent = first.url.deletingLastPathComponent().standardizedFileURL
        suggestedDestination = selection.allSatisfy { $0.url.deletingLastPathComponent().standardizedFileURL == parent }
            ? parent : nil
        let leaf = selection.count == 1 ? first.url.lastPathComponent : "Archive"
        name = (archiveDisplayName(leaf) == leaf ? leaf : "Archive") + ".aiarc"
    }

    func chooseDestination() {
        let picker = NSOpenPanel()
        picker.title = AppLanguage.current.text("Choose a Parent Folder")
        picker.prompt = AppLanguage.current.text("Use This Folder")
        picker.canChooseDirectories = true
        picker.canChooseFiles = false
        picker.canCreateDirectories = true
        picker.directoryURL = destination?.url ?? suggestedDestination
        if picker.runModal() == .OK, let url = picker.url { setDestination(url) }
    }

    func setDestination(_ url: URL) {
        destination = ArchiveAccess(url)
    }

    func prepareExtraction() {
        guard !blocksChanges, let archive, !selection.isEmpty else { return }
        destination = nil
        suggestedDestination = nil
        let leaf = archive.url.deletingPathExtension().lastPathComponent
        name = (archiveDisplayName(leaf) == leaf ? leaf : "Archive") + AppLanguage.current.text("-extracted")
        panel = .extract
    }

    var outputName: String? {
        var leaf = name
        guard !leaf.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, leaf != ".", leaf != "..",
              !leaf.contains("/"), !leaf.contains("\\"),
              !leaf.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
        else { return nil }
        if panel == .pack, !leaf.lowercased().hasSuffix(".aiarc") { leaf += ".aiarc" }
        return leaf.utf8.count <= 255 ? leaf : nil
    }

    var canSubmitOutput: Bool {
        guard !blocksChanges, outputName != nil, let panel else { return false }
        switch panel {
        case .pack: return !sources.isEmpty
        case .extract: return destination != nil && !selection.isEmpty
        }
    }

    func submitOutput() {
        guard canSubmitOutput, let mode = panel else { return }
        if destination == nil { chooseDestination() }
        guard panel == mode, let folder = destination, let leaf = outputName else { return }
        let output = folder.url.appendingPathComponent(leaf, isDirectory: mode == .extract)
        switch mode {
        case .pack:
            let inputs = sources
            let profile: ArchiveProfile = includePreviews ? .preview : .basic
            let level = compression
            dismissOutput()
            run("Creating Archive…", mutating: true) { job in
                try withExtendedLifetime((inputs, folder)) {
                    try ArchiveBridge.pack(inputs: inputs.map(\.url), to: output, profile: profile, compression: level, job: job)
                }
            } success: { [weak self] _ in
                self?.open(output, access: folder, created: true)
            }
        case .extract:
            guard let archive else { return }
            let paths = selectedEntries.map(\.path)
            guard !paths.isEmpty else { return }
            dismissOutput()
            run("Extracting Selected Items…", mutating: true) { job in
                try withExtendedLifetime((archive.access, folder)) {
                    try archive.document.extract(paths: paths, to: output, job: job)
                }
            } success: { [weak self] warnings in
                self?.message = .extracted(archiveDisplayName(output.lastPathComponent),
                                           warnings: warnings.map(archiveDisplayName))
            }
        }
    }

    func dismissOutput() {
        sources = []
        suggestedDestination = nil
        destination = nil
        panel = nil
    }

    func search(_ text: String) {
        guard !blocksChanges else { return }
        query = text
        searchTask?.cancel()
        supersedeRead()
        clearSelection()
        entries = []
        cursors = [0]
        nextCursor = nil
        guard text.utf8.count <= Self.maximumQueryBytes else { return }
        searchTask = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: 180_000_000) } catch { return }
            self?.loadPage(cursors: [0])
        }
    }

    func previousPage() {
        guard cursors.count > 1 else { return }
        loadPage(cursors: Array(cursors.dropLast()))
    }

    func nextPage() {
        guard let nextCursor else { return }
        loadPage(cursors: cursors + [nextCursor])
    }

    func canNavigatePreview(_ direction: PreviewDirection) -> Bool {
        guard !blocksChanges, panel == nil, activeReadPurpose == nil || activeReadPurpose == .selectedPreview,
              !previewBoundaries.contains(direction), let index = selectedPreviewIndex else { return false }
        if previewEntryOnCurrentPage(direction, from: index) != nil { return true }
        switch direction {
        case .previous, .first: return cursors.count > 1
        case .next, .last: return nextCursor != nil
        }
    }

    func navigatePreview(_ direction: PreviewDirection) {
        guard canNavigatePreview(direction), let index = selectedPreviewIndex else { return }
        if let entry = previewEntryOnCurrentPage(direction, from: index) {
            select([entry.id])
            return
        }
        guard let archive else { return }
        let pageCursors: [UInt64]
        switch direction {
        case .previous:
            pageCursors = Array(cursors.dropLast())
        case .first:
            pageCursors = [0]
        case .next:
            guard let nextCursor else { return }
            pageCursors = cursors + [nextCursor]
        case .last:
            // There may be no file on later pages, so include this page.
            pageCursors = cursors
        }
        let text = query
        run("Finding Preview…", purpose: .previewNavigation) { job in
            try Self.findPreview(in: archive, query: text, startingAt: pageCursors, direction: direction, job: job)
        } success: { [weak self] destination in
            guard let self else { return }
            if let destination, self.selection != [destination.entryID] {
                self.applyPage(destination.page, cursors: destination.cursors, selecting: destination.entryID)
                if direction == .previous || direction == .next { return }
            }
            switch direction {
            case .previous, .first: self.previewBoundaries.formUnion([.previous, .first])
            case .next, .last: self.previewBoundaries.formUnion([.next, .last])
            }
        }
    }

    func cancelPreviewNavigation() {
        guard activeReadPurpose == .previewNavigation else { return }
        supersedeRead()
    }

    private var selectedPreviewIndex: Int? {
        guard selection.count == 1, let id = selection.first,
              let index = entries.firstIndex(where: { $0.id == id }), !entries[index].isDirectory else { return nil }
        return index
    }

    private func previewEntryOnCurrentPage(_ direction: PreviewDirection, from index: Int) -> ArchiveEntry? {
        switch direction {
        case .previous: return entries.prefix(index).last { !$0.isDirectory }
        case .next: return entries.dropFirst(index + 1).first { !$0.isDirectory }
        case .first:
            guard cursors.count == 1 else { return nil }
            return entries.prefix(index).first { !$0.isDirectory }
        case .last:
            guard nextCursor == nil else { return nil }
            return entries.dropFirst(index + 1).last { !$0.isDirectory }
        }
    }

    private nonisolated static func findPreview(in archive: OpenedArchive, query: String,
                                                 startingAt initialCursors: [UInt64], direction: PreviewDirection,
                                                 job: ArchiveJob) throws -> PreviewDestination? {
        var pageCursors = initialCursors
        let jumpToUnfilteredEnd = direction == .last && query.isEmpty
        if jumpToUnfilteredEnd {
            // Every unfiltered page advances by pageSize entries. Preserve
            // the preceding cursors for Previous Page after jumping to the end.
            pageCursors = stride(from: 0, to: archive.document.overview.entryCount, by: pageSize).map(UInt64.init)
        }
        let scanBackward = direction == .previous || jumpToUnfilteredEnd
        let choosePageLast = direction == .previous || direction == .last
        var lastMatch: (page: ArchivePage, entryID: UInt64, pageCount: Int)?
        while let cursor = pageCursors.last {
            let page = try readPage(in: archive, query: query, after: cursor, job: job)
            let entry = choosePageLast
                ? page.entries.last { !$0.isDirectory }
                : page.entries.first { !$0.isDirectory }
            if let entry {
                if direction != .last || scanBackward {
                    return PreviewDestination(page: page, cursors: pageCursors, entryID: entry.id)
                }
                lastMatch = (page, entry.id, pageCursors.count)
            }
            if scanBackward {
                pageCursors.removeLast()
            } else {
                guard let nextCursor = page.nextCursor else { break }
                pageCursors.append(nextCursor)
            }
        }
        guard let lastMatch else { return nil }
        return PreviewDestination(page: lastMatch.page, cursors: Array(pageCursors.prefix(lastMatch.pageCount)),
                                  entryID: lastMatch.entryID)
    }

    private func loadPage(cursors: [UInt64]) {
        guard !blocksChanges, let archive, let after = cursors.last else { return }
        let text = query
        run("Loading File List…") { job in
            try Self.readPage(in: archive, query: text, after: after, job: job)
        } success: { [weak self] page in
            self?.applyPage(page, cursors: cursors)
        }
    }

    private nonisolated static func readPage(in archive: OpenedArchive, query: String, after: UInt64,
                                             job: ArchiveJob) throws -> ArchivePage {
        try withExtendedLifetime(archive.access) {
            var page = try archive.document.page(query: query, after: after, limit: pageSize, job: job)
            while page.entries.isEmpty, let next = page.nextCursor {
                page = try archive.document.page(query: query, after: next, limit: pageSize, job: job)
            }
            return page
        }
    }

    private func applyPage(_ page: ArchivePage, cursors: [UInt64], selecting entryID: UInt64? = nil) {
        if entryID == nil { clearSelection() }
        entries = page.entries
        self.cursors = cursors
        nextCursor = page.nextCursor
        if let entryID { select([entryID]) }
    }

    func select(_ ids: Set<UInt64>) {
        guard !blocksChanges, selection != ids else { return }
        selection = ids
        previewBoundaries = []
        clearPreviews()
        supersedeRead()
        guard selectedEntries.count == 1, let entry = selectedEntries.first,
              !entry.isDirectory, let archive else { return }
        if ArchiveMediaKind(entry: entry) != nil {
            mediaSelection.select(entry, in: archive.url, archiveDigest: archive.document.archiveDigest)
        }
        run("Loading Preview…", purpose: .selectedPreview, onFailure: { [weak self] error in
            let language = AppLanguage.current
            self?.previewIssue = error is CancellationError ? language.text("Preview loading was cancelled.") :
                language.text("The preview could not be loaded.\n%@", archiveDisplayName(language.text(error.localizedDescription)))
        }) { job in
            try withExtendedLifetime(archive.access) {
                try archive.document.preview(fileID: entry.id, job: job).map(SelectedPreview.init)
            }
        } success: { [weak self] preview in self?.preview = preview }
    }

    private func clearPreviews() {
        preview = nil
        previewIssue = nil
        mediaSelection.reset()
    }

    func clearSelection() {
        cancelPreviewNavigation()
        selection = []
        previewBoundaries = []
        clearPreviews()
    }

    func cancel() {
        guard let activeJob else { return }
        cancelling = true
        activeJob.cancel()
    }

    private func supersedeRead() {
        guard !blocksChanges else { return }
        activeJob?.cancel()
        activeJob = nil
        activeReadPurpose = nil
        progressTask?.cancel()
        activity = nil
        progress = nil
        cancelling = false
    }

    private func run<Value>(_ title: LocalizedStringKey, mutating: Bool = false, failure: String? = nil, purpose: ReadPurpose = .general,
                            onFailure: ((Error) -> Void)? = nil,
                            work: @escaping (ArchiveJob) throws -> Value,
                            success: @escaping (Value) -> Void) {
        guard !blocksChanges else { return }
        supersedeRead()
        let job = ArchiveJob()
        activeJob = job
        activeReadPurpose = purpose
        blocksChanges = mutating
        activity = title
        progressTask = Task { [weak self] in
            while !Task.isCancelled {
                self?.progress = job.progress.fraction
                do { try await Task.sleep(nanoseconds: 120_000_000) } catch { return }
            }
        }
        Task { [weak self] in
            guard let queue = self?.workQueue else { return }
            let result: Result<Value, Error> = await withCheckedContinuation { continuation in
                queue.async { continuation.resume(returning: Result { try work(job) }) }
            }
            guard let self, self.activeJob === job else { return }
            self.progressTask?.cancel()
            self.activeJob = nil
            self.activeReadPurpose = nil
            self.activity = nil
            self.progress = nil
            self.cancelling = false
            self.blocksChanges = false
            switch result {
            case .success(let value):
                success(value)
            case .failure(let error):
                if let onFailure {
                    onFailure(error)
                } else if error is CancellationError {
                    self.message = .cancelled
                } else {
                    let language = AppLanguage.current
                    let prefix = failure.map { language.text($0) }
                    let description = archiveDisplayName(language.text(error.localizedDescription))
                    self.errorMessage = [prefix, description].compactMap { $0 }.joined(separator: "\n")
                }
            }
            if let pending = self.pendingURL {
                self.pendingURL = nil
                self.receive(pending)
            }
        }
    }
}
