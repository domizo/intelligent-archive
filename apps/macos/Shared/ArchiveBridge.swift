import Foundation

enum ArchiveProfile: UInt32, Sendable { case basic = 0, preview = 1 }

struct ArchiveBridgeError: LocalizedError, Sendable {
    let code: Int32
    let message: String
    var errorDescription: String? { message }
}

struct ArchiveProgress: Sendable {
    let completed: UInt64
    let total: UInt64
    var fraction: Double? { total > 0 ? min(1, Double(completed) / Double(total)) : nil }
}

final class ArchiveJob: @unchecked Sendable {
    fileprivate let handle: OpaquePointer? = ia_job_new()
    func cancel() { ia_job_cancel(handle) }
    var progress: ArchiveProgress {
        let snapshot = ia_job_progress(handle)
        return ArchiveProgress(completed: snapshot.completed, total: snapshot.total)
    }
    deinit { ia_job_free(handle) }
}

struct ArchiveOverview: Decodable, Sendable {
    let formatVersion: String
    let profile: String
    let archiveSize: UInt64
    let logicalSize: UInt64
    let entryCount: Int
    let compressionRatio: Double?
    private enum CodingKeys: String, CodingKey {
        case formatVersion = "format_version", profile, archiveSize = "archive_size"
        case logicalSize = "logical_size", entryCount = "entry_count", compressionRatio = "compression_ratio"
    }
}

private struct ArchiveOpenInformation: Decodable {
    let overview: ArchiveOverview
    let archiveDigest: String
    private enum CodingKeys: String, CodingKey { case archiveDigest = "archive_digest" }

    init(from decoder: Decoder) throws {
        overview = try ArchiveOverview(from: decoder)
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        archiveDigest = try fields.decode(String.self, forKey: .archiveDigest)
    }
}

struct ArchiveEntry: Decodable, Identifiable, Hashable, Sendable {
    let id: UInt64
    let path: String
    let size: UInt64
    let isDirectory: Bool
}

struct ArchivePage: Decodable, Sendable {
    let entries: [ArchiveEntry]
    let nextCursor: UInt64?
}

struct ArchivePreview: Decodable, Sendable {
    let kind: String
    let mimeType: String
    let status: String
    let path: String
    let width: Int?
    let height: Int?
    let sourceDigest: String
    let generatorID: String
    let generatorVersion: String
    let locator: String?
    private let payload: [UInt8]
    var data: Data { Data(payload) }
    private enum CodingKeys: String, CodingKey {
        case kind, mimeType, status, path, width, height, sourceDigest, generatorVersion, locator
        case generatorID = "generatorId", payload = "data"
    }
}

struct ArchiveSnapshot: Decodable, Sendable {
    let archiveDigest: String
    let overview: ArchiveOverview
    let entries: [ArchiveEntry]
    let preview: ArchivePreview?
    let previewIssue: String?
    let bytesRead: UInt64
    let dataBytesRead: UInt64
    let truncated: Bool
}

private func withText<T>(_ value: String, _ body: (IaText) throws -> T) rethrows -> T {
    try Array(value.utf8).withUnsafeBufferPointer { buf in
        try body(IaText(ptr: buf.baseAddress, len: buf.count))
    }
}

private func localPath(_ url: URL) throws -> String {
    guard url.isFileURL else { throw ArchiveBridgeError(code: 2, message: "Choose a local file.") }
    return url.path
}

private func withAccess<T>(_ url: URL, _ body: () throws -> T) rethrows -> T {
    let scoped = url.startAccessingSecurityScopedResource()
    defer { if scoped { url.stopAccessingSecurityScopedResource() } }
    return try body()
}

private func responseBytes(_ r: IaResult) throws -> Data {
    defer { ia_result_free(r) }
    let bytes = r.ptr.map { Data(bytes: $0, count: r.len) } ?? Data()
    guard r.code == 0 else {
        if r.code == 8 { throw CancellationError() }
        throw ArchiveBridgeError(code: r.code, message: String(decoding: bytes, as: UTF8.self))
    }
    return bytes
}

private func decode<T: Decodable>(_ type: T.Type, _ result: IaResult) throws -> T {
    try JSONDecoder().decode(type, from: responseBytes(result))
}

final class ArchiveDocument: @unchecked Sendable {
    fileprivate let handle: OpaquePointer
    private let sourceURL: URL
    private let scoped: Bool
    let overview: ArchiveOverview
    let archiveDigest: String
    fileprivate init(_ handle: OpaquePointer, _ information: ArchiveOpenInformation, url: URL, scoped: Bool) {
        self.handle = handle
        overview = information.overview
        archiveDigest = information.archiveDigest
        sourceURL = url
        self.scoped = scoped
    }
    deinit {
        ia_archive_free(handle)
        if scoped { sourceURL.stopAccessingSecurityScopedResource() }
    }
    func page(query: String = "", after: UInt64 = 0, limit: Int = 100, job: ArchiveJob) throws -> ArchivePage {
        guard (1...200).contains(limit) else { throw ArchiveBridgeError(code: 2, message: "A page must contain between 1 and 200 items.") }
        return try withExtendedLifetime((self, job)) {
            try withText(query) { try decode(ArchivePage.self, ia_page(handle, job.handle, $0, after, limit)) }
        }
    }
    func preview(fileID: UInt64?, job: ArchiveJob) throws -> ArchivePreview? {
        try withExtendedLifetime((self, job)) {
            try decode(ArchivePreview?.self, ia_preview(handle, job.handle, fileID ?? 0))
        }
    }
    func extract(paths: [String], to output: URL, job: ArchiveJob) throws -> [String] {
        let selection = String(decoding: try JSONEncoder().encode(paths), as: UTF8.self)
        return try withExtendedLifetime((self, job)) {
            try withAccess(output) {
                try withText(selection) { chosen in
                    try withText(localPath(output)) { path in
                        try decode([String].self, ia_extract(handle, chosen, path, job.handle))
                    }
                }
            }
        }
    }
}

// The media loader keeps the archive's security-scoped access alive across seeks.
// The C ABI serializes reads and can be cancelled through its retained job.
final class ArchiveMediaReader: @unchecked Sendable {
    private struct Info: Decodable { let size: UInt64 }

    private let handle: OpaquePointer
    private let url: URL
    private let scoped: Bool
    private let job: ArchiveJob
    let size: UInt64

    private init(_ handle: OpaquePointer, size: UInt64, url: URL, scoped: Bool, job: ArchiveJob) {
        self.handle = handle
        self.size = size
        self.url = url
        self.scoped = scoped
        self.job = job
    }

    static func open(_ url: URL, archiveDigest: String, fileID: UInt64, job: ArchiveJob) throws -> ArchiveMediaReader {
        let scoped = url.startAccessingSecurityScopedResource()
        var handle: OpaquePointer?
        do {
            let info = try withText(localPath(url)) { path in
                try withText(archiveDigest) { digest in
                    try decode(Info.self, ia_quicklook_media_open(path, job.handle, digest, fileID, &handle))
                }
            }
            guard let handle else { throw ArchiveBridgeError(code: 9, message: "Could not initialize the archive reader.") }
            return ArchiveMediaReader(handle, size: info.size, url: url, scoped: scoped, job: job)
        } catch {
            ia_quicklook_media_free(handle)
            if scoped { url.stopAccessingSecurityScopedResource() }
            throw error
        }
    }

    func read(offset: UInt64, length: Int) throws -> Data {
        try withExtendedLifetime(self) {
            try responseBytes(ia_quicklook_media_read(handle, offset, length))
        }
    }

    func cancel() { job.cancel() }

    deinit {
        ia_quicklook_media_free(handle)
        if scoped { url.stopAccessingSecurityScopedResource() }
    }
}

enum ArchiveBridge {
    static let maximumSelectionCount = 256

    static func open(_ url: URL, job: ArchiveJob) throws -> ArchiveDocument {
        let scoped = url.startAccessingSecurityScopedResource()
        var raw: OpaquePointer?
        do {
            let information = try withExtendedLifetime(job) {
                try withText(localPath(url)) {
                    try decode(ArchiveOpenInformation.self, ia_open($0, job.handle, &raw))
                }
            }
            guard let raw else { throw ArchiveBridgeError(code: 9, message: "Could not initialize the archive reader.") }
            return ArchiveDocument(raw, information, url: url, scoped: scoped)
        } catch {
            ia_archive_free(raw)
            if scoped { url.stopAccessingSecurityScopedResource() }
            throw error
        }
    }
    static func quickLook(_ url: URL, job: ArchiveJob) throws -> ArchiveSnapshot {
        try withExtendedLifetime(job) {
            try withAccess(url) {
                try withText(localPath(url)) { try decode(ArchiveSnapshot.self, ia_quicklook($0, job.handle)) }
            }
        }
    }

    static func quickLookPage(_ url: URL, archiveDigest: String, after: UInt64, job: ArchiveJob) throws -> ArchivePage {
        try withExtendedLifetime(job) {
            try withAccess(url) {
                try withText(localPath(url)) { path in
                    try withText(archiveDigest) { digest in
                        try decode(ArchivePage.self, ia_quicklook_page(path, job.handle, digest, after))
                    }
                }
            }
        }
    }

    static func pack(input: URL, to output: URL, profile: ArchiveProfile, compression: Int, job: ArchiveJob) throws {
        try pack(inputs: [input], to: output, profile: profile, compression: compression, job: job)
    }

    static func pack(inputs: [URL], to output: URL, profile: ArchiveProfile, compression: Int, job: ArchiveJob) throws {
        guard (1...maximumSelectionCount).contains(inputs.count) else {
            throw ArchiveBridgeError(code: 2, message: "Select between 1 and 256 files or folders.")
        }
        guard let level = Int32(exactly: compression) else { throw ArchiveBridgeError(code: 2, message: "Invalid compression setting.") }
        let paths = try inputs.map(localPath)
        let lengths = paths.map { $0.utf8.count }
        let bytes = paths.flatMap(\.utf8)
        let scopedInputs = inputs.filter { $0.startAccessingSecurityScopedResource() }
        defer { scopedInputs.forEach { $0.stopAccessingSecurityScopedResource() } }
        try withExtendedLifetime(job) {
            try withAccess(output) {
                try withText(localPath(output)) { destination in
                    try bytes.withUnsafeBufferPointer { characters in
                        var offset = 0
                        let texts = lengths.map { length in
                            let text = IaText(ptr: characters.baseAddress?.advanced(by: offset), len: length)
                            offset += length
                            return text
                        }
                        try texts.withUnsafeBufferPointer { selection in
                            _ = try responseBytes(ia_pack_selection(selection.baseAddress, selection.count, destination,
                                                                     profile.rawValue, level, job.handle))
                        }
                    }
                }
            }
        }
    }
}
