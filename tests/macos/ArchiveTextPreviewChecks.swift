import Foundation

enum ArchiveTextPreviewChecks {
    private struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    private static let latePath = "049-続きのメモ.md"
    private static let lateText = "# 49件目のメモ\nThis text is still inside the archive.\n"

    @MainActor
    static func check(_ archive: URL) async throws {
        let snapshot = try ArchiveBridge.quickLook(archive, job: ArchiveJob())
        guard snapshot.overview.profile == "Basic", snapshot.preview == nil, snapshot.dataBytesRead == 0,
              snapshot.truncated, snapshot.entries.map(\.id) == Array(1...48) else {
            throw Failure("expected Basic Quick Look metadata without original DATA or embedded previews")
        }
        let second = try ArchiveBridge.quickLookPage(archive, archiveDigest: snapshot.archiveDigest,
                                                    after: 48, job: ArchiveJob())
        guard second.nextCursor == nil, second.entries.map(\.id) == Array(49...58),
              second.entries.first?.path == latePath else {
            throw Failure("expected the Markdown entry on the second page")
        }
        print("Quick Look initial DATA and continuation\t0 B, 1–48, 49–58")
        let entries = Dictionary(uniqueKeysWithValues: (snapshot.entries + second.entries).map { ($0.path, $0) })

        let samples: [(path: String, text: String, truncated: Bool)] = [
            ("001-英日メモ.TXT", "アーカイブ内の日本語メモ\nRead directly from Basic.\n", false),
            (latePath, lateText, false),
            ("050-Empty.txt", "", false),
            ("051-UTF8-BOM.csv", "言語,language\n日本語,Japanese\n", false),
            ("052-UTF16-LE.log", "記録 – Text log 🙂\n", false),
            ("053-UTF16-BE.txt", "表示 – Big endian\n", false),
            ("054-Long.txt", String(repeating: "a", count: 65_535), true),
            ("057-Markup.html", "<script>this_is_literal()</script>\n", false),
            ("058-UTF16-Long.txt", String(repeating: "a", count: 32_766), true),
        ]
        for sample in samples {
            guard let entry = entries[sample.path], ArchiveMediaKind(entry: entry) == .text,
                  case let .text(excerpt) = try await PreparedArchiveMedia.load(
                    url: archive, archiveDigest: snapshot.archiveDigest, entry: entry, job: ArchiveJob()
                  ), excerpt.text == sample.text, excerpt.isTruncated == sample.truncated else {
                throw Failure("wrong text, truncation state, or type for \(sample.path)")
            }
            print("\(sample.path)\t\(excerpt.text.utf8.count) displayed UTF-8 bytes\ttruncated \(excerpt.isTruncated)")
        }

        for path in ["055-Binary.txt", "056-Malformed.txt"] {
            guard let entry = entries[path] else { throw Failure("missing invalid input \(path)") }
            do {
                _ = try await PreparedArchiveMedia.load(url: archive, archiveDigest: snapshot.archiveDigest,
                                                       entry: entry, job: ArchiveJob())
            } catch is CancellationError {
                throw Failure("unexpected cancellation for \(path)")
            } catch {
                print("\(path)\trejected")
                continue
            }
            throw Failure("invalid input displayed for \(path)")
        }

        let model = ArchiveModel()
        model.receive(archive)
        try await ArchivePlaybackChecks.waitUntil("Basic text app document") { model.archive != nil }
        model.search("続きのメモ")
        try await ArchivePlaybackChecks.waitUntil("late Markdown search result") { model.entries.map(\.path) == [latePath] }
        model.select([49])
        try await ArchivePlaybackChecks.waitUntil("app original Markdown excerpt") {
            if case .failed = model.mediaSelection.state { throw Failure("app could not load the Markdown excerpt") }
            guard model.activity == nil, case let .ready(entry, .text(excerpt)) = model.mediaSelection.state else {
                return false
            }
            guard entry.path == latePath, excerpt.text == lateText, !excerpt.isTruncated, model.preview == nil else {
                throw Failure("app preview did not display the selected original Basic text")
            }
            return true
        }
        model.clearSelection()
        guard case .idle = model.mediaSelection.state, model.selection.isEmpty else {
            throw Failure("app retained the original text after clearing the selection")
        }
        print("app lookup, selected Markdown excerpt, and selection reset\tverified")
    }
}
