import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

private struct CheckError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
    init(_ message: String) { self.message = message }
}

private func check(_ condition: Bool, _ message: String) throws {
    if !condition { throw CheckError(message) }
}

private let names = ["01-Preview", "02-Basic", "03-Text", "04-Empty", "05-Unsupported", "06-Damaged"]
private let textSample = "スケッチノート\nテキスト抜粋と部分展開の動作確認用に作成した文章です。\n"
private let fm = FileManager.default

/// Public, synthetic pixels. No external assets, fonts, color profiles or tools.
private func writePNG(to url: URL) throws {
    let width = 320, height = 160
    let pixels = (0..<height).flatMap { y in
        (0..<width).flatMap { x -> [UInt8] in
            if (x - 235) * (x - 235) + (y - 48) * (y - 48) < 580 { return [255, 216, 140] }
            if y > 115 - (x % 122) / 3 { return [47, 110, 100] }
            return [UInt8(82 + y / 3), UInt8(128 + x / 5), UInt8(175 + y / 4)]
        }
    }
    guard let provider = CGDataProvider(data: Data(pixels) as CFData),
          let image = CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 24,
              bytesPerRow: width * 3, space: CGColorSpaceCreateDeviceRGB(),
              bitmapInfo: [], provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent),
          let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)
    else { throw CheckError("create synthetic PNG") }
    CGImageDestinationAddImage(destination, image, nil)
    try check(CGImageDestinationFinalize(destination), "write synthetic PNG")
}

private func normalize(_ source: URL) throws {
    let date = Date(timeIntervalSince1970: 946_684_800)
    let children = fm.enumerator(at: source, includingPropertiesForKeys: [.isDirectoryKey])?.allObjects as? [URL] ?? []
    for url in children + [source] {
        let directory = try url.resourceValues(forKeys: [.isDirectoryKey]).isDirectory == true
        try fm.setAttributes([.modificationDate: date, .posixPermissions: directory ? 0o755 : 0o644],
                             ofItemAtPath: url.path)
    }
}

private func prepare(root: URL, work: URL, output: URL) throws {
    for (index, name) in names.enumerated() {
        let source = work.appendingPathComponent(name, isDirectory: true)
        try fm.createDirectory(at: source, withIntermediateDirectories: false)
        let generated = work.appendingPathComponent(name + ".aiarc")
        switch index {
        case 0:
            try writePNG(to: source.appendingPathComponent("00-Landscape.png"))
            for n in 0..<127 {
                let leaf = String(format: "note-%03d.txt", n)
                try Data("Notebook \(n)\n".utf8).write(to: source.appendingPathComponent(leaf))
            }
        case 1:
            let file = source.appendingPathComponent("large-zero.bin")
            try Data().write(to: file)
            let handle = try FileHandle(forWritingTo: file)
            try handle.truncate(atOffset: 1 << 30)
            try handle.close()
            try Data().write(to: source.appendingPathComponent("empty.txt"))
        case 2:
            try Data(textSample.utf8).write(to: source.appendingPathComponent("スケッチ.txt"))
        case 3:
            break
        case 4:
            try Data([0, 159, 239, 0, 24, 9, 255]).write(to: source.appendingPathComponent("data.bin"))
        default:
            // Fixed protocol vector. Only the stored preview payload is changed.
            var bytes = try Data(contentsOf: root.appendingPathComponent("fixtures/preview-1.aiarc"))
            try check(bytes.count == 679 && bytes[313..<319] == Data("hello\n".utf8), "fixture payload position")
            bytes[313] ^= 1
            try bytes.write(to: generated)
        }
        if index != 5 {
            try normalize(source)
            let profile: ArchiveProfile = (index == 1 || index == 3) ? .basic : .preview
            try ArchiveBridge.pack(input: source, to: generated, profile: profile, compression: 3, job: ArchiveJob())
        }
        let target = output.appendingPathComponent(name + ".aiarc")
        if fm.fileExists(atPath: target.path) {
            try check(try Data(contentsOf: target) == Data(contentsOf: generated),
                      "Existing sample differs at \(target.path). Move it before regenerating.")
        } else {
            try fm.copyItem(at: generated, to: target)
        }
    }
}

private struct Measurement: Encodable {
    let name: String
    let profile: String
    let archiveBytes, logicalBytes, snapshotBytes, originalDataBytes: UInt64
    let entries, listed: Int
    let truncated: Bool
    let presentation: String
    let previewIssue: String?
    let warmMedianMS, firstMS: Double
    let repeatedMS: [Double]
}

private func measure(_ url: URL, index: Int) throws -> Measurement {
    let sample = names[index]
    var elapsed: [Double] = []
    var measured: ArchiveSnapshot?
    var presentation = "metadata"
    for _ in 0..<8 {
        let start = DispatchTime.now().uptimeNanoseconds
        let snapshot = try ArchiveBridge.quickLook(url, job: ArchiveJob())
        if let preview = snapshot.preview {
            if preview.mimeType == "image/png" {
                guard let image = ArchivePreviewImage.decode(preview), image.width == 128, image.height == 64
                else { throw CheckError("\(sample) PNG preview") }
                presentation = "PNG 128x64"
            } else {
                try check(preview.mimeType == "text/plain" && String(data: preview.data, encoding: .utf8) == textSample,
                          "\(sample) plain text preview")
                presentation = "UTF-8 excerpt"
            }
        }
        elapsed.append(Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000)
        try check(snapshot.bytesRead <= 4 << 20 && snapshot.dataBytesRead == 0 && snapshot.entries.count <= 48,
                  "\(sample) Quick Look read/list bounds")
        if let measured {
            try check(snapshot.bytesRead == measured.bytesRead, "\(sample) inconsistent byte counts")
        }
        measured = snapshot
    }
    guard let s = measured else { throw CheckError("missing measurements") }
    switch index {
    case 0:
        try check(presentation == "PNG 128x64" && s.truncated && s.entries.count == 48 && s.overview.entryCount == 128, sample)
    case 1:
        try check(s.overview.logicalSize == 1 << 30 && s.overview.profile == "Basic" && s.preview == nil
                  && s.entries.contains { $0.size == 0 && !$0.isDirectory }, sample)
    case 2:
        try check(presentation == "UTF-8 excerpt", sample)
    case 3:
        try check(s.overview.entryCount == 0 && s.entries.isEmpty && s.preview == nil, sample)
    case 4:
        let doc = try ArchiveBridge.open(url, job: ArchiveJob())
        let record = try doc.preview(fileID: 1, job: ArchiveJob())
        try check(record?.status == "unsupported" && s.preview == nil, sample)
    default:
        try check(s.preview == nil && s.previewIssue != nil && s.entries.count == 2, sample)
    }
    let repeated = Array(elapsed.dropFirst())
    return Measurement(name: sample, profile: s.overview.profile, archiveBytes: s.overview.archiveSize,
                       logicalBytes: s.overview.logicalSize, snapshotBytes: s.bytesRead,
                       originalDataBytes: s.dataBytesRead, entries: s.overview.entryCount, listed: s.entries.count,
                       truncated: s.truncated, presentation: presentation, previewIssue: s.previewIssue,
                       warmMedianMS: repeated.sorted()[repeated.count / 2], firstMS: elapsed[0], repeatedMS: repeated)
}

@MainActor private func settled(_ model: ArchiveModel) async throws {
    let deadline = ContinuousClock.now + .seconds(15)
    while model.activity != nil {
        try check(ContinuousClock.now < deadline, "app model operation timeout")
        try await Task.sleep(for: .milliseconds(10))
    }
    if let message = model.errorMessage { throw CheckError(message) }
}

@MainActor private func search(_ model: ArchiveModel, query: String, path: String) async throws {
    model.search(query)
    try await waitForSearch(model, description: path) { model.entries.map(\.path) == [path] }
}

@MainActor private func waitForSearch(_ model: ArchiveModel, description: String,
                                     matches: () -> Bool) async throws {
    let deadline = ContinuousClock.now + .seconds(15)
    // Search input is debounced. Wait for the matching page rather than initial idle state.
    while !matches() {
        try check(ContinuousClock.now < deadline, "search did not find \(description)")
        if let message = model.errorMessage { throw CheckError(message) }
        try await Task.sleep(for: .milliseconds(15))
    }
}

@MainActor private func previewNavigationChecks(work: URL) async throws -> [String] {
    let source = work.appendingPathComponent("navigation", isDirectory: true)
    try fm.createDirectory(at: source, withIntermediateDirectories: false)
    try writePNG(to: source.appendingPathComponent("002-Nav.png"))
    let text = Data("Synthetic preview navigation\n".utf8)
    for index in [1, 202] + Array(5...100) {
        try text.write(to: source.appendingPathComponent(String(format: "%03d-Nav.txt", index)))
    }
    let binary = Data([0x00, 0xF0, 0x9A, 0xFF])
    for path in ["000-Outside.bin", "004-Nav.bin", "201-Nav.bin", "302-Outside.bin"] {
        try binary.write(to: source.appendingPathComponent(path))
    }
    for index in [3] + Array(101...200) + Array(203...301) {
        let path = String(format: "%03d-Nav-folder.png", index)
        try fm.createDirectory(at: source.appendingPathComponent(path), withIntermediateDirectories: false)
    }
    let archive = work.appendingPathComponent("navigation.aiarc")
    try ArchiveBridge.pack(input: source, to: archive, profile: .basic, compression: 3, job: ArchiveJob())

    let model = ArchiveModel()
    model.receive(archive)
    try await settled(model)
    guard let first = model.entries.first, first.path == "000-Outside.bin" else {
        throw CheckError("navigation fixture first entry")
    }
    model.select([first.id])
    try await settled(model)
    try check(!model.canNavigatePreview(.previous) && model.canNavigatePreview(.next), "first file boundary")
    model.navigatePreview(.previous)
    try await settled(model)
    try check(model.selection == [first.id] && model.cursors == [0], "previous at start does not wrap")
    model.navigatePreview(.next)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["001-Nav.txt"], "navigation includes plain text")
    model.navigatePreview(.next)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["002-Nav.png"], "navigation includes images")
    model.navigatePreview(.next)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["004-Nav.bin"] && model.cursors == [0]
              && model.selectedEntries.first.flatMap { ArchiveMediaKind(entry: $0) } == nil,
              "navigation skips a directory and includes unsupported file types")
    model.navigatePreview(.last)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["302-Outside.bin"] && model.cursors == [0, 100, 200, 300],
              "last jumps to the unfiltered final page with its cursor history")
    model.navigatePreview(.previous)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["202-Nav.txt"] && model.cursors == [0, 100, 200],
              "previous from the unfiltered end crosses back to the prior page")

    model.search("NAV")
    try await waitForSearch(model, description: "filtered navigation page") {
        model.entries.count == 100 && model.entries.first?.path == "001-Nav.txt"
    }
    guard let pageEnd = model.entries.last, pageEnd.path == "100-Nav.txt" else {
        throw CheckError("filtered fixture first page end")
    }
    model.select([pageEnd.id])
    try await settled(model)
    model.navigatePreview(.next)
    model.cancelPreviewNavigation()
    try await settled(model)
    try check(model.selection == [pageEnd.id] && model.cursors == [0], "cancelling page navigation keeps the current entry")

    model.navigatePreview(.last)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["202-Nav.txt"] && model.cursors.count == 3 && model.query == "NAV",
              "last skips a directory-only final page and respects the path filter")
    model.navigatePreview(.next)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["202-Nav.txt"] && model.cursors.count == 3, "next at end does not wrap")
    model.navigatePreview(.first)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["001-Nav.txt"] && model.cursors == [0] && model.query == "NAV",
              "first returns directly to the first filtered file and page")
    model.navigatePreview(.previous)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["001-Nav.txt"], "previous at filtered start does not wrap")

    model.select([pageEnd.id])
    try await settled(model)
    model.navigatePreview(.next)
    try await settled(model)
    try check(model.selectedEntries.map(\.path) == ["201-Nav.bin"] && model.cursors.count == 3 && model.query == "NAV",
              "next skips a page of directory rows and keeps the path filter")
    model.navigatePreview(.previous)
    try await settled(model)
    try check(model.selection == [pageEnd.id] && model.cursors == [0] && model.query == "NAV",
              "previous restores the filtered page and its last file")
    model.navigatePreview(.last)
    model.search("OUTSIDE")
    try await waitForSearch(model, description: "superseding query") {
        model.entries.map(\.path) == ["000-Outside.bin", "302-Outside.bin"]
    }
    try check(model.selection.isEmpty && model.cursors == [0] && model.query == "OUTSIDE",
              "a new query supersedes in-flight navigation")

    model.search("NAV-FOLDER")
    try await waitForSearch(model, description: "directory-only query") {
        !model.entries.isEmpty && model.entries.allSatisfy(\.isDirectory)
    }
    guard let folder = model.entries.first else { throw CheckError("directory-only search first folder") }
    model.select([folder.id])
    try await settled(model)
    for direction in [PreviewDirection.first, .previous, .next, .last] {
        try check(!model.canNavigatePreview(direction), "directory-only results cannot navigate files")
        model.navigatePreview(direction)
    }
    try check(model.selection == [folder.id] && model.cursors == [0], "unavailable navigation leaves the folder selected")

    return ["preview navigation includes text, image, and unsupported files and skips directories",
            "filtered and unfiltered preview endpoints preserve cursor history and do not wrap",
            "preview navigation crosses directory-only pages in both directions",
            "preview navigation cancellation and superseding queries retain the correct page and selection",
            "directory-only search results cannot navigate files"]
}

@MainActor private func modelChecks(samples: URL, work: URL) async throws -> [String] {
    let model = ArchiveModel()
    model.receive(samples.appendingPathComponent("01-Preview.aiarc"))
    try await settled(model)
    try check(model.entries.count == 100 && model.nextCursor != nil, "first app page")
    model.nextPage()
    try await settled(model)
    try check(model.entries.count == 28 && model.cursors.count == 2, "next app page")
    model.previousPage()
    try await settled(model)
    try check(model.entries.count == 100 && model.cursors == [0], "previous app page")
    try check(!model.entries.contains { $0.path == "note-126.txt" }, "late result starts outside the first page")
    try await search(model, query: "NOTE-126", path: "note-126.txt")
    try await search(model, query: "LANDSCAPE", path: "00-Landscape.png")
    model.select([model.entries[0].id])
    try await settled(model)
    try check(model.preview?.image != nil, "image selection")

    model.receive(samples.appendingPathComponent("06-Damaged.aiarc"))
    try await settled(model)
    guard let damaged = model.entries.first(where: { !$0.isDirectory }) else { throw CheckError("damaged file metadata") }
    model.select([damaged.id])
    try await settled(model)
    try check(model.previewIssue != nil && model.preview == nil, "damaged preview app fallback")
    model.prepareExtraction()
    model.setDestination(work)
    model.name = "undamaged-source"
    model.submitOutput()
    try await settled(model)
    try check(try Data(contentsOf: work.appendingPathComponent("undamaged-source/docs/a.txt")) == Data("hello\n".utf8),
              "original recovered after preview damage")

    let text = work.appendingPathComponent("personal-note.txt")
    try Data(textSample.utf8).write(to: text)
    model.receive(text)
    try check(model.panel == .pack && model.sources.count == 1, "single file input")
    model.setDestination(work)
    model.includePreviews = true
    model.compression = 15
    model.submitOutput()
    try await settled(model)
    try check(model.archive?.document.overview.profile == "Preview" && model.entries.count == 1
              && model.archive?.document.overview.logicalSize == UInt64(textSample.utf8.count), "app creation statistics")
    model.select([model.entries[0].id])
    try await settled(model)
    try check(model.preview?.text == textSample, "text selection")
    model.prepareExtraction()
    model.setDestination(work)
    model.name = "restored"
    model.submitOutput()
    try await settled(model)
    try check(try Data(contentsOf: work.appendingPathComponent("restored/personal-note.txt")) == Data(textSample.utf8),
              "partial extraction")
    model.receive(text)
    model.name = "cancelled.aiarc"
    model.setDestination(work)
    model.submitOutput()
    model.cancel()
    try await settled(model)
    try check(!fm.fileExists(atPath: work.appendingPathComponent("cancelled.aiarc").path)
              && model.message?.text(in: .english) == "The operation was cancelled.", "cancel before commit")
    let rawName = "report\u{202e}txt.md"
    let rendered = archiveDisplayName(rawName)
    try check(rendered == #"report\u{202e}txt.md"# &&
              archiveDisplayName("a\u{200b}\u{2066}\u{a0}\n") == #"a\u{200b}\u{2066}\u{a0}\n"# &&
              archiveDisplayName("資料 Δ") == "資料 Δ", "invisible Unicode path display")
    let oddPath = work.appendingPathComponent(rawName)
    try Data(textSample.utf8).write(to: oddPath)
    model.receive(oddPath)
    try check(model.name == "Archive.aiarc" && model.sources.first?.url.lastPathComponent == rawName,
              "safe suggested name with unchanged input URL")
    model.setDestination(work)
    model.submitOutput()
    try await settled(model)
    guard let row = model.entries.first, row.path == rawName else { throw CheckError("original path and ID") }
    model.select([row.id])
    try await settled(model)
    try check(model.preview?.text == textSample, "path escaping does not change preview text")
    model.prepareExtraction()
    model.setDestination(work)
    model.name = "unicode-restored"
    model.submitOutput()
    try await settled(model)
    let children = try fm.contentsOfDirectory(at: work.appendingPathComponent("unicode-restored"),
                                               includingPropertiesForKeys: nil)
    try check(children.map(\.lastPathComponent) == [rawName] && children[0].lastPathComponent != rendered,
              "extract raw original path")

    let folder = work.appendingPathComponent("選択したフォルダ", isDirectory: true)
    try fm.createDirectory(at: folder, withIntermediateDirectories: false)
    let nested = folder.appendingPathComponent("nested.txt")
    let nestedBytes = Data("Finder selection\n".utf8)
    try nestedBytes.write(to: nested)
    try check(model.prepareFinderSelection([text, folder]), "Finder selection accepted")
    try check(model.panel == .pack && model.suggestedDestination?.path == work.standardizedFileURL.path
              && model.name == "Archive.aiarc" && model.destination == nil && model.canSubmitOutput,
              "same folder suggested before the user grants destination access")
    try check(!model.prepareFinderSelection([nested]), "open Finder draft retains its selection")
    model.setDestination(work)
    model.name = "finder-combined.aiarc"
    model.includePreviews = false
    model.submitOutput()
    try await settled(model)
    guard let combined = model.archive, combined.url.lastPathComponent == "finder-combined.aiarc" else {
        throw CheckError("one output archive for the Finder selection")
    }
    try check(Set(model.entries.map(\.path)) == ["personal-note.txt", "選択したフォルダ", "選択したフォルダ/nested.txt"],
              "all selected roots retain their names")
    let restored = work.appendingPathComponent("finder-selection-restored", isDirectory: true)
    let originalPaths = model.entries.map(\.path).filter { !$0.contains("/") }
    _ = try combined.document.extract(paths: originalPaths, to: restored, job: ArchiveJob())
    try check(try Data(contentsOf: restored.appendingPathComponent("personal-note.txt")) == Data(textSample.utf8)
              && Data(contentsOf: restored.appendingPathComponent("選択したフォルダ/nested.txt")) == nestedBytes,
              "Finder multi-selection restores both original byte streams")
    try check(model.prepareFinderSelection([text, nested]) && model.suggestedDestination == nil,
              "selection across folders leaves the destination to the user")
    model.dismissOutput()
    try check(!model.prepareFinderSelection([]) && !model.prepareFinderSelection(Array(repeating: text, count: 257)),
              "empty and oversized Finder selections refused")
    return ["page next/previous", "case-insensitive path search beyond the first page", "image selection", "damaged preview fallback",
            "recover original", "single file creation", "creation statistics", "text selection",
            "selected extraction", "cancel before commit", "visible bidi/format characters and raw path round trip",
            "Finder destination suggestion", "Finder draft collision", "Finder multi-selection round trip",
            "Finder mixed parent selection", "Finder selection count limits"] + (try await previewNavigationChecks(work: work))
}

private struct Report: Encodable {
    let environment, timingScope: String
    let measurements: [Measurement]
    let modelChecks: [String]
    let malformedHeaderRejected: Bool
}

@main private enum FinderChecks {
    @MainActor static func main() async throws {
        guard CommandLine.arguments.count == 3 else { throw CheckError("arguments: repository-root result-directory") }
        let root = URL(fileURLWithPath: CommandLine.arguments[1]).resolvingSymlinksInPath()
        let results = URL(fileURLWithPath: CommandLine.arguments[2]).resolvingSymlinksInPath()
        let output = results.appendingPathComponent("finder-samples", isDirectory: true)
        try fm.createDirectory(at: output, withIntermediateDirectories: true)
        let work = results.appendingPathComponent("finder-check-" + UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: work, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: work) }
        try prepare(root: root, work: work, output: output)
        let measured = try names.enumerated().map { index, name in
            try measure(output.appendingPathComponent(name + ".aiarc"), index: index)
        }
        let invalid = work.appendingPathComponent("invalid.aiarc")
        try Data([1, 2, 3]).write(to: invalid)
        do {
            _ = try ArchiveBridge.quickLook(invalid, job: ArchiveJob())
            throw CheckError("malformed header accepted")
        } catch is ArchiveBridgeError { }
        let report = Report(environment: ProcessInfo.processInfo.operatingSystemVersionString,
                            timingScope: "In-process Swift FFI snapshot plus bounded image/text decoding. One first call per case, seven repeated calls. OS cache retained. Excludes Finder and extension process launch/layout.",
                            measurements: measured, modelChecks: try await modelChecks(samples: output, work: work),
                            malformedHeaderRejected: true)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        try encoder.encode(report).write(to: results.appendingPathComponent("finder-checks.json"), options: .atomic)
        print("6 Finder samples, 48 Quick Look snapshots and \(report.modelChecks.count) app model checks passed.")
    }
}
