import AppKit
import Quartz
import SwiftUI
import OSLog

final class PreviewViewController: NSViewController, QLPreviewingController {
    private var currentJob: ArchiveJob?
    private var content: NSHostingView<AnyView>?
    private var pages: ArchivePreviewPages?
    private let selection = ArchiveMediaSelection()

    override func loadView() {
        let host = NSHostingView(rootView: AnyView(EmptyView()))
        view = host
        content = host
        preferredContentSize = NSSize(width: 660, height: 450)
    }

    override func viewDidDisappear() {
        super.viewDidDisappear()
        currentJob?.cancel()
        pages?.cancel()
        selection.reset()
    }

    // Quick Look may already have attached our root view before preparation finishes.
    private func show<V: View>(_ body: V) {
        _ = view
        content?.rootView = AnyView(body.background(Color(nsColor: .windowBackgroundColor)))
    }

    func preparePreviewOfFile(at url: URL) async throws {
        let start = DispatchTime.now().uptimeNanoseconds
        currentJob?.cancel()
        pages?.cancel()
        pages = nil
        selection.reset()
        let job = ArchiveJob()
        currentJob = job
        preferredContentSize = NSSize(width: 660, height: 450)
        do {
            let snapshot = try await withTaskCancellationHandler {
                try await Task.detached(priority: .userInitiated) {
                    try ArchiveBridge.quickLook(url, job: job)
                }.value
            } onCancel: {
                job.cancel()
            }
            try Task.checkCancellation()
            guard currentJob === job else { throw CancellationError() }
            let pages = ArchivePreviewPages(url: url, snapshot: snapshot)
            self.pages = pages
            if pages.hasPreviewableEntries {
                preferredContentSize = NSSize(width: 840, height: 540)
            }
            show(ArchiveSummary(url: url, snapshot: snapshot, pages: pages, selection: selection)
                .onAppear {
                    let elapsed = (DispatchTime.now().uptimeNanoseconds - start) / 1_000_000
                    Logger(subsystem: "dev.domizo.intelligentarchive", category: "preview")
                        .notice("Summary appeared in \(elapsed, privacy: .public) ms, read \(snapshot.bytesRead, privacy: .public) bytes")
                })
        } catch {
            try Task.checkCancellation()
            guard currentJob === job, !(error is CancellationError) else { throw CancellationError() }
            show(VStack(alignment: .leading, spacing: 10) {
                Label("Cannot Show Archive", systemImage: "doc.badge.ellipsis").font(.headline)
                Text(verbatim: archiveDisplayName(url.lastPathComponent)).lineLimit(1)
                let detail = Bundle.main.localizedString(forKey: error.localizedDescription, value: nil, table: nil)
                Text(verbatim: archiveDisplayName(String(detail.prefix(300)))).font(.callout).foregroundStyle(.secondary)
            }.padding(24).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading))
        }
    }
}

private func quickLookMediaKind(_ entry: ArchiveEntry) -> ArchiveMediaKind? {
    guard let kind = ArchiveMediaKind(entry: entry), kind != .pdf else { return nil }
    return kind
}

@MainActor
private final class ArchivePreviewPages: ObservableObject {
    enum State { case idle, loading, failed }

    private struct Listing {
        var entries: [ArchiveEntry]
        var cursor: UInt64?
        var hasPreviewableEntries: Bool

        mutating func append(_ page: ArchivePage) {
            cursor = page.nextCursor
            hasPreviewableEntries = hasPreviewableEntries || page.entries.contains { quickLookMediaKind($0) != nil }
            entries.append(contentsOf: page.entries)
        }
    }

    @Published private var listing: Listing
    @Published private(set) var state: State = .idle
    private let url: URL
    private let digest: String
    private var job: ArchiveJob?
    private var task: Task<Void, Never>?

    var entries: [ArchiveEntry] { listing.entries }
    var hasMore: Bool { listing.cursor != nil }
    var hasPreviewableEntries: Bool { listing.hasPreviewableEntries }

    init(url: URL, snapshot: ArchiveSnapshot) {
        self.url = url
        digest = snapshot.archiveDigest
        listing = Listing(entries: snapshot.entries,
                          cursor: snapshot.truncated ? snapshot.entries.last?.id : nil,
                          hasPreviewableEntries: snapshot.entries.contains { quickLookMediaKind($0) != nil })
    }

    func loadNext() {
        guard let cursor = listing.cursor, job == nil else { return }
        let job = ArchiveJob()
        self.job = job
        state = .loading
        let url = url
        let digest = digest
        task = Task { [weak self] in
            do {
                let page = try await Task.detached(priority: .userInitiated) {
                    try ArchiveBridge.quickLookPage(url, archiveDigest: digest, after: cursor, job: job)
                }.value
                guard let self, self.job === job else { return }
                listing.append(page)
                finish(.idle)
                Logger(subsystem: "dev.domizo.intelligentarchive", category: "preview")
                    .notice("Page appended \(page.entries.count, privacy: .public) entries after \(cursor, privacy: .public)")
            } catch {
                guard let self, self.job === job else { return }
                finish(.failed)
            }
        }
    }

    func cancel() {
        guard let job else { return }
        job.cancel()
        task?.cancel()
        finish(.idle)
    }

    private func finish(_ state: State) {
        job = nil
        task = nil
        self.state = state
    }

    deinit {
        job?.cancel()
        task?.cancel()
    }
}

private struct ArchiveSummary: View {
    let url: URL
    let snapshot: ArchiveSnapshot
    @ObservedObject var pages: ArchivePreviewPages
    @ObservedObject var selection: ArchiveMediaSelection

    private var representative: ArchivePreview? {
        guard let preview = snapshot.preview, preview.status == "ready" else { return nil }
        return preview
    }

    private func bytes(_ n: UInt64) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(clamping: n), countStyle: .file)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(verbatim: archiveDisplayName(url.lastPathComponent)).font(.title2.weight(.semibold)).lineLimit(1)
                .truncationMode(.middle)
            HStack(spacing: 14) {
                Label("\(String(snapshot.overview.entryCount)) items", systemImage: "list.bullet")
                Text("Original \(bytes(snapshot.overview.logicalSize))")
                Text("Stored \(bytes(snapshot.overview.archiveSize))")
                Spacer()
            }.font(.callout).foregroundStyle(.secondary)
            Divider()
            HStack(alignment: .top, spacing: 18) {
                entryList.frame(idealWidth: 214, maxWidth: pages.hasPreviewableEntries ? 232 : .infinity)
                if pages.hasPreviewableEntries || representative != nil {
                    Divider()
                    detail.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
            }
            if snapshot.previewIssue != nil {
                Label("Could not verify the embedded preview.", systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Divider()
            Text("AIARC \(snapshot.overview.formatVersion)  ·  \(snapshot.overview.profile)  ·  Metadata verified")
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(20).frame(minWidth: 350, minHeight: 200, alignment: .topLeading)
    }

    private var entryList: some View {
        VStack(alignment: .leading, spacing: 8) {
            if pages.entries.count == snapshot.entries.count {
                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        entryRows
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 8) {
                            entryRows
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .onChange(of: pages.entries.count, initial: true) { previous, current in
                        let firstNewRow = previous < current ? previous : snapshot.entries.count
                        proxy.scrollTo(pages.entries[firstNewRow].id, anchor: .top)
                    }
                }
            }
            if snapshot.truncated {
                if pages.state == .failed {
                    Text("Could not load more items.").font(.caption).foregroundStyle(.secondary)
                }
                HStack {
                    Text("\(String(pages.entries.count)) / \(String(snapshot.overview.entryCount)) items")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    if pages.hasMore {
                        let action: LocalizedStringKey = pages.state == .failed ? "Try Again" : "Show More"
                        Button(action) { pages.loadNext() }
                            .disabled(pages.state == .loading)
                            .accessibilityIdentifier("archive-preview-load-more")
                        if pages.state == .loading { ProgressView().controlSize(.small) }
                    }
                }
            }
        }
    }

    @ViewBuilder
    private var entryRows: some View {
        if pages.entries.isEmpty && pages.state == .idle {
            Text("No items").foregroundStyle(.secondary)
        }
        ForEach(pages.entries) { entry in entryRow(entry) }
    }

    @ViewBuilder
    private func entryRow(_ entry: ArchiveEntry) -> some View {
        if let kind = quickLookMediaKind(entry) {
            let active = selection.state.entry?.id == entry.id
            Button {
                selection.select(entry, in: url, archiveDigest: snapshot.archiveDigest)
            } label: {
                rowLabel(entry, icon: kind.previewSymbol)
                    .padding(5).contentShape(Rectangle())
                    .background(active ? Color.accentColor.opacity(0.18) : Color.clear,
                                in: RoundedRectangle(cornerRadius: 5))
            }
            .buttonStyle(.plain)
            .help(archiveDisplayName(entry.path))
            .accessibilityIdentifier("archive-media-\(entry.id)")
            .accessibilityAddTraits(active ? .isSelected : [])
        } else {
            rowLabel(entry, icon: entry.isDirectory ? "folder" : "doc").padding(.horizontal, 5)
        }
    }

    private func rowLabel(_ entry: ArchiveEntry, icon: String) -> some View {
        Label {
            Text(verbatim: archiveDisplayName(entry.path)).lineLimit(1).truncationMode(.middle)
        } icon: {
            Image(systemName: icon).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var detail: some View {
        if let entry = selection.state.entry {
            VStack(alignment: .leading, spacing: 8) {
                previewTitle(entry.path)
                switch selection.state {
                case .loading:
                    ProgressView("Loading Preview…").frame(maxWidth: .infinity, maxHeight: .infinity)
                case .ready(_, .image(let image)):
                    Image(decorative: image, scale: 1, orientation: .up)
                        .resizable().scaledToFit().frame(maxWidth: .infinity, maxHeight: .infinity)
                        .accessibilityLabel("Original Image Preview")
                case .ready(_, .video(let video)):
                    ArchiveVideoView(source: video).id(entry.id)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                case .ready(_, .text(let excerpt)):
                    ScrollView {
                        ArchiveTextPreviewView(text: excerpt.text, isTruncated: excerpt.isTruncated)
                            .accessibilityIdentifier("archive-preview-original-text")
                    }.id(entry.id)
                case .failed:
                    if let preview = representative, preview.path == entry.path {
                        embeddedPreview(preview)
                    } else {
                        Label("This file cannot be previewed.", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                case .idle, .ready(_, .pdf):
                    EmptyView()
                }
            }
        } else if let preview = representative {
            VStack(alignment: .leading, spacing: 8) {
                previewTitle(preview.path)
                embeddedPreview(preview)
            }
        } else {
            Text("Select a file to preview.").foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private func embeddedPreview(_ preview: ArchivePreview) -> some View {
        if let image = ArchivePreviewImage.decode(preview) {
            Image(decorative: image, scale: 1, orientation: .up).resizable().scaledToFit()
        } else if preview.mimeType == "text/plain", let text = String(data: preview.data.prefix(8192), encoding: .utf8) {
            ScrollView { ArchiveTextPreviewView(text: text) }
        }
    }

    private func previewTitle(_ path: String) -> some View {
        Text(verbatim: archiveDisplayName(path)).lineLimit(1).truncationMode(.middle).font(.headline)
    }
}
