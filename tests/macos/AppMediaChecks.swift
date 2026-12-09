import Foundation

@main
enum AppMediaChecks {
    private struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    @MainActor
    static func main() async {
        do {
            try await run()
        } catch {
            fputs("App media check failed: \(error.localizedDescription)\n", stderr)
            exit(EXIT_FAILURE)
        }
    }

    @MainActor
    private static func run() async throws {
        let args = CommandLine.arguments
        guard (3...4).contains(args.count) else {
            throw Failure("expected Basic fixture, empty scratch directory, and optional --text or --pdf")
        }
        let archive = URL(fileURLWithPath: args[1])
        let scratch = URL(fileURLWithPath: args[2], isDirectory: true)
        do {
            try Data([1]).write(to: scratch.appendingPathComponent("write-probe"), options: .withoutOverwriting)
            throw Failure("the process can write to its temporary directory")
        } catch let error as NSError where error.domain == NSCocoaErrorDomain &&
                                           error.code == NSFileWriteNoPermissionError {
            print("write denied\tverified")
        }
        switch args.dropFirst(3).first {
        case "--text":
            try await ArchiveTextPreviewChecks.check(archive)
        case "--pdf":
            try await ArchivePDFPreviewChecks.check(archive)
        case nil:
            try await checkMedia(archive)
        default:
            throw Failure("unrecognized app media check")
        }
        try checkCleanScratch(scratch)
    }

    @MainActor
    private static func checkMedia(_ archive: URL) async throws {
        let model = ArchiveModel()
        model.receive(archive)
        try await ArchivePlaybackChecks.waitUntil("Basic app document") {
            if let message = model.errorMessage { throw Failure(message) }
            return model.archive != nil
        }
        guard model.archive?.document.overview.profile == "Basic", model.entries.count == 99,
              case .idle = model.mediaSelection.state else {
            throw Failure("opening the paged Basic fixture should leave the media pane idle")
        }

        for (query, path, width, height) in [
            ("COLOR-bars", "049-Color-bars.png", 1800, 1000),
            ("Test-PATTERN", "050-Test-pattern.jpg", 1600, 960),
        ] {
            let media = try await select(model, query: query, path: path)
            guard case let .image(image) = media, image.width == width, image.height == height else {
                throw Failure("image dimensions did not match original \(path)")
            }
            print("\(query)\t\(path)\t\(image.width)×\(image.height)")
        }

        for (query, path) in [
            ("TAIL-metadata", "097-Tail-metadata.mp4"),
            ("Front-METADATA", "098-Front-metadata.mov"),
        ] {
            let media = try await select(model, query: query, path: path)
            guard case let .video(source) = media else { throw Failure("could not prepare \(path)") }
            let played = try await ArchivePlaybackChecks.check(source)
            print(String(format: "%@\t%@\tdecoded at %.3f s\tseek decoded at %.3f s", query, path, played.start, played.seek))
        }

        model.search("METADATA")
        try await ArchivePlaybackChecks.waitUntil("both movies") { model.entries.map(\.id) == [97, 98] }
        model.select([97])
        model.select([98])
        try await ArchivePlaybackChecks.waitUntil("only the second movie after a rapid selection change") {
            if case let .ready(entry, .video) = model.mediaSelection.state {
                guard entry.id == 98 else { throw Failure("a superseded selection published its movie") }
                return true
            }
            if case .failed = model.mediaSelection.state { throw Failure("the second selected movie failed") }
            return false
        }
        model.select([97, 98])
        guard case .idle = model.mediaSelection.state else { throw Failure("multiple selection retained media") }
        print("rapid reselection and multiple selection\tverified")

        model.search("")
        guard case .idle = model.mediaSelection.state, model.selection.isEmpty else {
            throw Failure("clearing the search retained a selected media source")
        }
        try await ArchivePlaybackChecks.waitUntil("reset app list") { model.entries.count == 99 }
        print("clearing the query resets the selection and list\tverified")
    }

    private static func checkCleanScratch(_ scratch: URL) throws {
        guard try FileManager.default.contentsOfDirectory(atPath: scratch.path).isEmpty else {
            throw Failure("scratch directory contains files")
        }
        print("scratch directory empty\tverified")
    }

    @MainActor
    private static func select(_ model: ArchiveModel, query: String, path: String) async throws -> PreparedArchiveMedia {
        model.search(query)
        guard case .idle = model.mediaSelection.state, model.selection.isEmpty else {
            throw Failure("searching retained the previous selection")
        }
        try await ArchivePlaybackChecks.waitUntil("search result \(path)") {
            if let message = model.errorMessage { throw Failure(message) }
            return model.entries.first?.path == path && model.entries.count == 1 && model.nextCursor == nil
        }
        guard let selected = model.entries.first else { throw Failure("missing search result \(path)") }
        model.select([selected.id])
        try await ArchivePlaybackChecks.waitUntil("original media \(path)") {
            if case .failed = model.mediaSelection.state { throw Failure("could not load \(path)") }
            if case .ready = model.mediaSelection.state { return true }
            return false
        }
        guard case let .ready(entry, media) = model.mediaSelection.state, entry.id == selected.id,
              model.preview == nil else {
            throw Failure("the selected Basic entry did not provide original media")
        }
        return media
    }
}
