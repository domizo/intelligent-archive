import AVFoundation
import AVKit
import ImageIO
import OSLog
import SwiftUI
import UniformTypeIdentifiers

private let mediaLog = Logger(subsystem: "dev.domizo.intelligentarchive", category: "preview-media")

enum ArchiveMediaKind: Equatable {
    case image, video, text, pdf

    init?(entry: ArchiveEntry) {
        guard let type = archiveMediaType(entry) else { return nil }
        switch type {
        case .plainText: self = .text
        case .pdf: self = .pdf
        default: self = type.conforms(to: .image) ? .image : .video
        }
    }
}

private let textExtensions: Set<String> = [
    "txt", "text", "md", "markdown", "rst", "log", "csv", "tsv", "json", "jsonl", "ndjson",
    "yaml", "yml", "toml", "xml", "html", "htm", "ini", "conf", "cfg", "properties",
    "rs", "py", "swift", "c", "h", "cpp", "js", "ts", "css", "sh", "go", "java", "sql",
]

private let extensionlessTextNames: Set<String> = ["readme", "license", "copying", "authors", "changelog", "notice"]

private func archiveMediaType(_ entry: ArchiveEntry) -> UTType? {
    guard !entry.isDirectory else { return nil }
    let path = entry.path as NSString
    let suffix = path.pathExtension.lowercased()
    switch suffix {
    case "jpg", "jpeg": return .jpeg
    case "png": return .png
    case "heic": return .heic
    case "heif": return .heif
    case "mp4": return .mpeg4Movie
    case "mov": return .quickTimeMovie
    case "pdf": return .pdf
    default:
        if textExtensions.contains(suffix) ||
            (suffix.isEmpty && extensionlessTextNames.contains(path.lastPathComponent.lowercased())) {
            return .plainText
        }
        return nil
    }
}

private enum MediaError: LocalizedError {
    case unsupported, limit, invalid

    var errorDescription: String? {
        switch self {
        case .unsupported: return String(localized: "This media format cannot be previewed.")
        case .limit: return String(localized: "This media exceeds the preview limits.")
        case .invalid: return String(localized: "This media could not be loaded.")
        }
    }
}

enum PreparedArchiveMedia: Sendable {
    case image(CGImage)
    case video(ArchiveVideoSource)
    case text(ArchiveTextExcerpt)
    case pdf(ArchivePDFDocument)

    static func load(url: URL, archiveDigest: String, entry: ArchiveEntry, job: ArchiveJob) async throws -> Self {
        guard let type = archiveMediaType(entry) else { throw MediaError.unsupported }
        return try await withTaskCancellationHandler {
            let reader = try ArchiveMediaReader.open(url, archiveDigest: archiveDigest, fileID: entry.id, job: job)
            try Task.checkCancellation()
            guard reader.size == entry.size else { throw MediaError.invalid }
            if type == .plainText { return .text(try ArchiveTextExcerpt.load(reader)) }
            guard reader.size > 0 else { throw MediaError.invalid }
            if type == .pdf {
                let bytes = try readFile(reader, limit: ArchivePDFDocument.maximumBytes)
                return .pdf(try ArchivePDFDocument(data: bytes))
            }
            if type.conforms(to: .image) { return .image(try loadImage(reader, type: type)) }
            return .video(try await ArchiveVideoSource.load(reader, type: type))
        } onCancel: {
            job.cancel()
        }
    }

    private static func readFile(_ reader: ArchiveMediaReader, limit: Int) throws -> Data {
        guard reader.size <= UInt64(limit) else { throw MediaError.limit }
        var data = Data(capacity: Int(reader.size))
        while data.count < reader.size {
            try Task.checkCancellation()
            let count = min(1 << 20, Int(reader.size) - data.count)
            let block = try reader.read(offset: UInt64(data.count), length: count)
            guard block.count == count else { throw MediaError.invalid }
            data.append(block)
        }
        return data
    }

    private static func loadImage(_ reader: ArchiveMediaReader, type: UTType) throws -> CGImage {
        let data = try readFile(reader, limit: 32 << 20)
        let options = [kCGImageSourceShouldCache: false] as CFDictionary
        let heifTypes = [UTType.heif.identifier, UTType.heic.identifier]
        guard let source = CGImageSourceCreateWithData(data as CFData, options),
              CGImageSourceGetStatus(source) == .statusComplete,
              let identifier = CGImageSourceGetType(source) as String?,
              identifier == type.identifier || (heifTypes.contains(type.identifier) && heifTypes.contains(identifier)),
              CGImageSourceGetCount(source) == 1,
              let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, options) as? [CFString: Any],
              let width = properties[kCGImagePropertyPixelWidth] as? Int,
              let height = properties[kCGImagePropertyPixelHeight] as? Int,
              (1...16_384).contains(width), (1...16_384).contains(height), width * height <= 64_000_000 else {
            throw MediaError.invalid
        }
        try Task.checkCancellation()
        let thumbnailOptions: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: 2048,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbnailOptions as CFDictionary) else {
            throw MediaError.invalid
        }
        try Task.checkCancellation()
        mediaLog.notice("Image decoded \(image.width, privacy: .public)x\(image.height, privacy: .public), original bytes \(data.count, privacy: .public)")
        return image
    }
}

struct ArchiveTextExcerpt: Sendable {
    static let maximumBytes = 64 << 10
    let text: String
    let isTruncated: Bool

    fileprivate static func load(_ reader: ArchiveMediaReader) throws -> Self {
        let count = Int(min(reader.size, UInt64(maximumBytes)))
        let bytes = try reader.read(offset: 0, length: count)
        guard bytes.count == count else { throw MediaError.invalid }
        try Task.checkCancellation()

        let isTruncated = reader.size > UInt64(count)
        let text = try decode(bytes, isTruncated: isTruncated)
        try Task.checkCancellation()
        return Self(text: text, isTruncated: isTruncated)
    }

    private static func decode(_ bytes: Data, isTruncated: Bool) throws -> String {
        let encoding: String.Encoding
        var content = bytes
        if bytes.starts(with: [0xFF, 0xFE]) {
            encoding = .utf16LittleEndian
            content = bytes.dropFirst(2)
        } else if bytes.starts(with: [0xFE, 0xFF]) {
            encoding = .utf16BigEndian
            content = bytes.dropFirst(2)
        } else {
            encoding = .utf8
            if bytes.starts(with: [0xEF, 0xBB, 0xBF]) { content = bytes.dropFirst(3) }
        }

        if encoding == .utf8 {
            if isTruncated { content = completeUTF8Prefix(content) }
        } else {
            guard content.count.isMultiple(of: 2) else { throw MediaError.invalid }
            if isTruncated, content.count >= 2 {
                let highByte = content[content.endIndex - (encoding == .utf16LittleEndian ? 1 : 2)]
                if (0xD8...0xDB).contains(highByte) { content = content.dropLast(2) }
            }
        }

        guard let text = String(data: content, encoding: encoding),
              !text.unicodeScalars.contains(where: { scalar in
                  scalar.properties.generalCategory == .control && ![9, 10, 13].contains(scalar.value)
              }) else { throw MediaError.invalid }
        return text
    }

    // Trim only a well-formed but incomplete scalar at the read boundary.
    // Foundation still validates all preceding UTF-8, including invalid interiors.
    private static func completeUTF8Prefix(_ bytes: Data) -> Data {
        var endOfLead = bytes.endIndex
        while endOfLead > bytes.startIndex, (bytes[endOfLead - 1] & 0xC0) == 0x80 {
            endOfLead -= 1
            if bytes.endIndex - endOfLead > 3 { return bytes }
        }
        guard endOfLead > bytes.startIndex else { return bytes }
        let leadIndex = endOfLead - 1
        let lead = bytes[leadIndex]
        let width: Int
        switch lead {
        case 0xC2...0xDF: width = 2
        case 0xE0...0xEF: width = 3
        case 0xF0...0xF4: width = 4
        default: return bytes
        }
        guard bytes.endIndex - leadIndex < width else { return bytes }
        if endOfLead < bytes.endIndex {
            let second = bytes[endOfLead]
            // These lead bytes restrict the next byte to canonical scalar values.
            if (lead == 0xE0 && second < 0xA0) || (lead == 0xED && second > 0x9F) ||
                (lead == 0xF0 && second < 0x90) || (lead == 0xF4 && second > 0x8F) {
                return bytes
            }
        }
        return bytes[..<leadIndex]
    }
}

final class ArchiveVideoSource: @unchecked Sendable {
    let asset: AVURLAsset
    let duration: CMTime
    private let loader: VideoResourceLoader

    private init(asset: AVURLAsset, duration: CMTime, loader: VideoResourceLoader) {
        self.asset = asset
        self.duration = duration
        self.loader = loader
    }

    fileprivate static func load(_ reader: ArchiveMediaReader, type: UTType) async throws -> ArchiveVideoSource {
        guard reader.size >= 16, reader.size <= UInt64(Int64.max) else { throw MediaError.limit }
        let prefix = try reader.read(offset: 0, length: 16)
        guard prefix.count == 16 else { throw MediaError.invalid }
        let boxLength = prefix.prefix(4).reduce(UInt64(0)) { ($0 << 8) | UInt64($1) }
        guard prefix[4..<8].elementsEqual("ftyp".utf8), boxLength >= 16,
              boxLength <= reader.size, boxLength.isMultiple(of: 4),
              let url = URL(string: "aiarc-media://\(UUID().uuidString.lowercased())/video.\(type == .mpeg4Movie ? "mp4" : "mov")") else {
            throw MediaError.invalid
        }

        let loader = VideoResourceLoader(reader, type: type, url: url)
        let options: [String: Any] = [
            AVURLAssetReferenceRestrictionsKey: NSNumber(value: AVAssetReferenceRestrictions.forbidAll.rawValue),
            AVURLAssetPreferPreciseDurationAndTimingKey: true,
        ]
        let asset = AVURLAsset(url: url, options: options)
        asset.resourceLoader.setDelegate(loader, queue: loader.queue)
        do {
            let duration = try await withThrowingTaskGroup(of: CMTime.self) { group in
                group.addTask { try await validate(asset) }
                group.addTask {
                    try await Task.sleep(for: .seconds(8))
                    throw MediaError.limit
                }
                defer { group.cancelAll() }
                do {
                    guard let duration = try await group.next() else { throw CancellationError() }
                    try Task.checkCancellation()
                    return duration
                } catch {
                    loader.cancel()
                    asset.cancelLoading()
                    throw error
                }
            }
            loader.finishValidation()
            mediaLog.notice("Video validated duration \(duration.seconds, privacy: .public) seconds, original bytes \(reader.size, privacy: .public)")
            return ArchiveVideoSource(asset: asset, duration: duration, loader: loader)
        } catch {
            loader.cancel()
            asset.cancelLoading()
            throw error
        }
    }

    private static func validate(_ asset: AVURLAsset) async throws -> CMTime {
        let (duration, tracks, protected) = try await asset.load(.duration, .tracks, .hasProtectedContent)
        guard !protected, duration.isNumeric, duration.seconds.isFinite, duration.seconds > 0,
              (1...16).contains(tracks.count) else { throw MediaError.unsupported }
        var foundVideo = false
        for track in tracks {
            guard try await track.load(.isSelfContained) else { throw MediaError.unsupported }
            guard track.mediaType == .video else { continue }
            foundVideo = true
            let formats = try await track.load(.formatDescriptions)
            guard (1...16).contains(formats.count) else { throw MediaError.invalid }
            for format in formats {
                let size = CMVideoFormatDescriptionGetDimensions(format)
                guard (1...4096).contains(size.width), (1...4096).contains(size.height),
                      Int(size.width) * Int(size.height) <= 4096 * 2304 else { throw MediaError.limit }
            }
        }
        guard foundVideo else { throw MediaError.unsupported }
        return duration
    }

    @MainActor func makePlayer() -> AVPlayer {
        let player = AVPlayer(playerItem: AVPlayerItem(asset: asset))
        player.allowsExternalPlayback = false
        return player
    }

    func cancel() {
        loader.cancel()
        asset.cancelLoading()
    }

    deinit { cancel() }
}

// AVFoundation invokes the delegate on this serial queue. Each iteration sends
// at most 256 KiB and yields to new requests, including seeking or cancellation.
private final class VideoResourceLoader: NSObject, AVAssetResourceLoaderDelegate, @unchecked Sendable {
    let queue = DispatchQueue(label: "dev.domizo.intelligentarchive.preview-media")
    private let reader: ArchiveMediaReader
    private let size: Int64
    private let type: UTType
    private let url: URL
    private var stopped = false
    private var validationBytesRemaining: Int? = 16 << 20
    private var bytesServed: UInt64 = 0
    private var maxOffset: Int64 = 0

    init(_ reader: ArchiveMediaReader, type: UTType, url: URL) {
        self.reader = reader
        size = Int64(reader.size)
        self.type = type
        self.url = url
    }

    func finishValidation() {
        // Transition between requests on the queue that owns the budget. Any
        // read already in progress has been charged before playback can start.
        queue.sync { validationBytesRemaining = nil }
    }

    func cancel() {
        reader.cancel()
        queue.async { [self] in
            guard !stopped else { return }
            stopped = true
            mediaLog.notice("Video loading stopped, served \(self.bytesServed, privacy: .public) bytes, maximum offset \(self.maxOffset, privacy: .public)")
        }
    }

    func resourceLoader(_ resourceLoader: AVAssetResourceLoader,
                        shouldWaitForLoadingOfRequestedResource request: AVAssetResourceLoadingRequest) -> Bool {
        guard request.request.url == url, !stopped else { return false }
        if let information = request.contentInformationRequest {
            information.contentType = type.identifier
            information.contentLength = size
            information.isByteRangeAccessSupported = true
        }
        guard let data = request.dataRequest else {
            request.finishLoading()
            return true
        }
        let start = data.requestedOffset
        guard (0...size).contains(start), data.requestedLength >= 0 else {
            request.finishLoading(with: MediaError.invalid)
            return true
        }
        let end = data.requestsAllDataToEndOfResource ? size : start + min(Int64(data.requestedLength), size - start)
        queue.async { [self] in serve(request, offset: start, end: end) }
        return true
    }

    private func serve(_ request: AVAssetResourceLoadingRequest, offset: Int64, end: Int64) {
        guard !request.isCancelled, !request.isFinished else { return }
        guard !stopped else { request.finishLoading(with: CancellationError()); return }
        guard offset < end, let data = request.dataRequest else { request.finishLoading(); return }
        do {
            let count = Int(min(256 << 10, end - offset))
            if let remaining = validationBytesRemaining {
                guard count <= remaining else { throw MediaError.limit }
                validationBytesRemaining = remaining - count
            }
            let bytes = try reader.read(offset: UInt64(offset), length: count)
            guard bytes.count == count else { throw MediaError.invalid }
            guard !request.isCancelled else { return }
            data.respond(with: bytes)
            bytesServed += UInt64(bytes.count)
            maxOffset = max(maxOffset, offset)
            let nextOffset = offset + Int64(count)
            if nextOffset == end {
                request.finishLoading()
            } else {
                queue.async { [self] in serve(request, offset: nextOffset, end: end) }
            }
        } catch {
            if !request.isCancelled { request.finishLoading(with: error) }
        }
    }
}

struct ArchiveVideoView: View {
    let source: ArchiveVideoSource
    @State private var failed = false

    var body: some View {
        ZStack {
            ArchiveVideoPlayerView(source: source) { failed = true }
            if failed {
                Text("This video could not be played.")
                    .padding(12)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }
}

private struct ArchiveVideoPlayerView: NSViewRepresentable {
    let source: ArchiveVideoSource
    let onFailure: @MainActor () -> Void

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> AVPlayerView {
        let view = AVPlayerView()
        view.controlsStyle = .inline
        view.showsSharingServiceButton = false
        view.allowsPictureInPicturePlayback = false
        view.allowsVideoFrameAnalysis = false
        view.updatesNowPlayingInfoCenter = false
        return view
    }

    func updateNSView(_ view: AVPlayerView, context: Context) {
        context.coordinator.connect(source, to: view, onFailure: onFailure)
    }

    static func dismantleNSView(_ view: AVPlayerView, coordinator: Coordinator) {
        coordinator.stop(view)
    }

    @MainActor final class Coordinator {
        private var source: ArchiveVideoSource?
        private var itemStatus: NSKeyValueObservation?
        private var playStatus: NSKeyValueObservation?
        private var timeJump: NSObjectProtocol?

        func connect(_ source: ArchiveVideoSource, to view: AVPlayerView, onFailure: @escaping @MainActor () -> Void) {
            guard self.source !== source else { return }
            stop(view)
            self.source = source
            let player = source.makePlayer()
            view.player = player
            guard let item = player.currentItem else { return }
            itemStatus = item.observe(\.status, options: [.initial, .new]) { [weak self, weak source] item, _ in
                switch item.status {
                case .readyToPlay: mediaLog.notice("Video player ready")
                case .failed:
                    mediaLog.error("Video playback failed")
                    Task { @MainActor in
                        if let source, self?.source === source { onFailure() }
                    }
                default: break
                }
            }
            playStatus = player.observe(\.timeControlStatus, options: [.new]) { player, _ in
                if player.timeControlStatus == .playing { mediaLog.notice("Video playing") }
            }
            timeJump = NotificationCenter.default.addObserver(forName: AVPlayerItem.timeJumpedNotification,
                                                              object: item, queue: .main) { [weak item] _ in
                if let seconds = item?.currentTime().seconds, seconds.isFinite, seconds > 0 {
                    mediaLog.notice("Video jumped to \(seconds, privacy: .public) seconds")
                }
            }
        }

        func stop(_ view: AVPlayerView) {
            itemStatus = nil
            playStatus = nil
            if let timeJump { NotificationCenter.default.removeObserver(timeJump) }
            timeJump = nil
            view.player?.pause()
            view.player = nil
            source?.cancel()
            source = nil
        }
    }
}
