import Foundation

private enum Failure: Error { case check(String) }

@main
private enum BridgeChecks {
    static func main() async throws {
        guard CommandLine.arguments.count == 2 else {
            throw Failure.check("supply the physical path of an existing temporary test directory")
        }
        let root = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
            .appendingPathComponent("aiarc-bridge-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        let input = root.appendingPathComponent("data.bin")
        try Data().write(to: input)
        let file = try FileHandle(forWritingTo: input)
        try file.truncate(atOffset: 64 << 20)
        try file.close()

        let abortedPack = root.appendingPathComponent("interrupted.aiarc")
        try await interrupt("pack", target: abortedPack) { job in
            try ArchiveBridge.pack(input: input, to: abortedPack, profile: .basic, compression: 1, job: job)
        }
        let archive = root.appendingPathComponent("single.aiarc")
        try ArchiveBridge.pack(input: input, to: archive, profile: .basic, compression: 1, job: ArchiveJob())
        let doc = try ArchiveBridge.open(archive, job: ArchiveJob())
        let page = try doc.page(job: ArchiveJob())
        guard page.entries.map(\.path) == ["data.bin"], doc.overview.logicalSize == 64 << 20 else {
            throw Failure.check("single-file archive")
        }
        let snapshot = try ArchiveBridge.quickLook(archive, job: ArchiveJob())
        guard snapshot.dataBytesRead == 0, snapshot.preview == nil else { throw Failure.check("Basic Quick Look") }
        let abortedExtraction = root.appendingPathComponent("interrupted-output")
        try await interrupt("extract", target: abortedExtraction) { job in
            _ = try doc.extract(paths: ["data.bin"], to: abortedExtraction, job: job)
        }
        let note = root.appendingPathComponent("note.txt")
        try "日本語の本文".write(to: note, atomically: true, encoding: .utf8)
        let rich = root.appendingPathComponent("preview.aiarc")
        try ArchiveBridge.pack(input: note, to: rich, profile: .preview, compression: 3, job: ArchiveJob())
        let embedded = try ArchiveBridge.quickLook(rich, job: ArchiveJob())
        guard let preview = embedded.preview, preview.status == "ready",
              preview.path == "note.txt", preview.sourceDigest.count == 64,
              String(decoding: preview.data, as: UTF8.self) == "日本語の本文",
              embedded.dataBytesRead == 0 else { throw Failure.check("Swift embedded preview") }
        guard try FileManager.default.contentsOfDirectory(atPath: root.path).allSatisfy({ !$0.hasPrefix(".aiarc-") })
        else { throw Failure.check("private staging remained") }
        print("Swift OK — single input, reader ownership, Basic and Preview snapshots, pack/extract in-flight cancellation")
    }

    private static func interrupt(_ label: String, target: URL,
                                  operation: @escaping @Sendable (ArchiveJob) throws -> Void) async throws {
        let job = ArchiveJob()
        let task = Task.detached { try operation(job) }
        let deadline = ContinuousClock.now + .seconds(5)
        while ContinuousClock.now < deadline {
            let p = job.progress
            if p.completed > 0, p.completed < p.total {
                job.cancel()
                do {
                    try await task.value
                    throw Failure.check(label + " published after pre-commit cancellation")
                } catch is CancellationError {
                    guard !FileManager.default.fileExists(atPath: target.path) else {
                        throw Failure.check(label + " final path exists")
                    }
                    print(label + " cancelled at " + String(p.completed) + "/" + String(p.total))
                    return
                }
            }
            if p.total > 0, p.completed >= p.total { break }
            try await Task.sleep(for: .microseconds(100))
        }
        job.cancel()
        if case .failure(let error) = await task.result { throw error }
        throw Failure.check(label + " progress not observed during content processing")
    }
}
