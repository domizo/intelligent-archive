import Foundation

// Run the production media adapters with filesystem writes and network denied.
// Finder interaction is a separate check in the installed Quick Look extension.
@main
struct QuickLookMediaChecks {
    struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    @MainActor
    static func main() async {
        do {
            try await check()
        } catch {
            fputs("Quick Look media check failed: \(error.localizedDescription)\n", stderr)
            exit(EXIT_FAILURE)
        }
    }

    @MainActor
    private static func check() async throws {
        let args = CommandLine.arguments
        guard args.count == 3 || (args.count == 4 && args[3] == "--paged") else {
            throw Failure("expected fixture path, empty scratch directory, and optional --paged")
        }
        let archive = URL(fileURLWithPath: args[1])
        let scratch = URL(fileURLWithPath: args[2], isDirectory: true)
        let paged = args.count == 4
        let probe = scratch.appendingPathComponent(UUID().uuidString)
        do {
            try Data([1]).write(to: probe, options: .withoutOverwriting)
            throw Failure("the process can write to its temporary directory")
        } catch let error as NSError where error.domain == NSCocoaErrorDomain &&
                                           error.code == NSFileWriteNoPermissionError {
            print("write denied\tverified")
        }

        let snapshot = try ArchiveBridge.quickLook(archive, job: ArchiveJob())
        guard snapshot.overview.profile == "Basic", snapshot.preview == nil, snapshot.dataBytesRead == 0 else {
            throw Failure("Basic overview accessed original DATA or had an embedded preview")
        }
        print("initial DATA bytes\t\(snapshot.dataBytesRead)")

        let archiveDigest = snapshot.archiveDigest
        let listed = try paged ? checkPages(archive, snapshot: snapshot) : snapshot.entries
        let entries = Dictionary(uniqueKeysWithValues: listed.map { ($0.path, $0) })
        let png = paged ? "049-Color-bars.png" : "01-Color-bars.png"
        let jpeg = paged ? "050-Test-pattern.jpg" : "02-Test-pattern.jpg"
        for (path, width, height) in [(png, 1800, 1000), (jpeg, 1600, 960)] {
            guard let entry = entries[path] else { throw Failure("missing image \(path)") }
            let job = ArchiveJob()
            guard case let .image(image) = try await PreparedArchiveMedia.load(
                url: archive, archiveDigest: archiveDigest, entry: entry, job: job
            ), image.width == width, image.height == height else {
                throw Failure("image dimensions did not match original \(path)")
            }
            print("\(path)\t\(image.width)×\(image.height)")
        }
        let mp4 = paged ? "097-Tail-metadata.mp4" : "03-Tail-metadata.mp4"
        let mov = paged ? "098-Front-metadata.mov" : "04-Front-metadata.mov"
        for path in [mp4, mov] {
            guard let entry = entries[path] else { throw Failure("missing movie \(path)") }
            let job = ArchiveJob()
            defer { job.cancel() }
            guard case let .video(source) = try await PreparedArchiveMedia.load(
                url: archive, archiveDigest: archiveDigest, entry: entry, job: job
            ) else {
                throw Failure("could not prepare \(path)")
            }
            let played = try await ArchivePlaybackChecks.check(source)
            print(String(format: "%@\tdecoded at %.3f s\tseek decoded at %.3f s", path, played.start, played.seek))
        }
        guard try FileManager.default.contentsOfDirectory(atPath: scratch.path).isEmpty else {
            throw Failure("scratch directory contains files")
        }
        print("scratch directory empty\tverified")
    }

    private static func checkPages(_ archive: URL, snapshot: ArchiveSnapshot) throws -> [ArchiveEntry] {
        guard snapshot.overview.entryCount == 99, snapshot.truncated,
              snapshot.entries.map(\.id) == Array(1...48),
              snapshot.entries.allSatisfy({ $0.path.hasSuffix("-Filler.txt") }) else {
            throw Failure("the initial snapshot did not contain exactly the first 48 text entries")
        }

        let second = try ArchiveBridge.quickLookPage(archive, archiveDigest: snapshot.archiveDigest,
                                                    after: 48, job: ArchiveJob())
        guard second.entries.map(\.id) == Array(49...96), second.nextCursor == 96,
              Array(second.entries.prefix(2).map(\.path)) == ["049-Color-bars.png", "050-Test-pattern.jpg"] else {
            throw Failure("unexpected entries or cursor in the first continuation")
        }
        let third = try ArchiveBridge.quickLookPage(archive, archiveDigest: snapshot.archiveDigest,
                                                   after: 96, job: ArchiveJob())
        guard third.entries.map(\.id) == Array(97...99), third.nextCursor == nil,
              third.entries.map(\.path) == ["097-Tail-metadata.mp4", "098-Front-metadata.mov", "099-Notes.txt"] else {
            throw Failure("unexpected entries or cursor in the final continuation")
        }
        print("metadata pages\t1–48, 49–96, 97–99\tverified")

        let cancelled = ArchiveJob()
        cancelled.cancel()
        do {
            _ = try ArchiveBridge.quickLookPage(archive, archiveDigest: snapshot.archiveDigest,
                                               after: 48, job: cancelled)
            throw Failure("cancelled continuation returned results")
        } catch is CancellationError {
            print("cancelled continuation\tverified")
        }
        return snapshot.entries + second.entries + third.entries
    }

}
