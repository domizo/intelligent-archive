import CoreGraphics
import Foundation

enum ArchivePDFPreviewChecks {
    private struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    @MainActor
    static func check(_ archive: URL) async throws {
        let model = ArchiveModel()
        model.receive(archive)
        try await ArchivePlaybackChecks.waitUntil("Basic PDF app document") {
            if let error = model.errorMessage { throw Failure(error) }
            return model.archive != nil
        }
        guard let document = model.archive?.document, document.overview.profile == "Basic", model.entries.count == 5,
              case .idle = model.mediaSelection.state else {
            throw Failure("opening the fixture should not prepare a PDF automatically")
        }
        let entries = model.entries
        model.search("THREE-PAGES")
        try await ArchivePlaybackChecks.waitUntil("PDF search result") { model.entries.map(\.path) == ["001-Three-Pages.pdf"] }
        guard let entry = model.entries.first, ArchiveMediaKind(entry: entry) == .pdf else {
            throw Failure("could not classify the selected PDF")
        }
        model.select([entry.id])
        try await ArchivePlaybackChecks.waitUntil("PDF selected in the app model") {
            if case .failed = model.mediaSelection.state { throw Failure("the selected PDF could not be read") }
            if case .ready = model.mediaSelection.state { return true }
            return false
        }
        guard case let .ready(selected, .pdf(source)) = model.mediaSelection.state,
              selected.id == entry.id, source.pageCount == 3, model.preview == nil else {
            throw Failure("the original PDF was not selected as a three-page preview")
        }
        print("Basic PDF selected through app search\t3 original pages")

        // Portrait, rotated landscape, square, then back to the first page.
        for (page, width, height, pageWidth, channel) in [(1, 1536, 2048, 600, 0), (2, 2048, 1219, 840, 1),
                                                         (3, 2048, 2048, 640, 2), (1, 1536, 2048, 600, 0)] {
            let image = try await source.renderPage(page)
            let row = try colors(of: image, in: CGRect(x: 0, y: image.height / 2, width: image.width, height: 1))
            let column = try colors(of: image, in: CGRect(x: image.width / 2, y: 0, width: 1, height: image.height))
            let corner = try colors(of: image, in: CGRect(x: 1, y: 1, width: 1, height: 1))[0]
            let center = row[image.width / 2]
            guard image.width == width, image.height == height,
                  hasColor(center, channel: channel),
                  corner.allSatisfy({ $0 >= 245 }) else {
                throw Failure("page \(page) did not match its dimensions, painted content, or white background")
            }
            // The synthetic color bar begins 48 points from both sides and covers
            // the middle half of the page height. Both scanlines must reach
            // those boundaries, even when the PDF uses a rotation flag.
            let horizontal = try barMargins(in: row, channel: channel)
            let vertical = try barMargins(in: column, channel: channel)
            let expectedHorizontal = 48.0 / Double(pageWidth)
            guard abs(horizontal.leading - expectedHorizontal) <= 0.01,
                  abs(horizontal.trailing - expectedHorizontal) <= 0.01,
                  abs(vertical.leading - 0.25) <= 0.01,
                  abs(vertical.trailing - 0.25) <= 0.01 else {
                throw Failure("page \(page) colored bar bounds incorrect: horizontal margins \(horizontal), vertical margins \(vertical)")
            }
            let barWidth = (1 - horizontal.leading - horizontal.trailing) * 100
            let barHeight = (1 - vertical.leading - vertical.trailing) * 100
            print(String(format: "PDF page %d\t%d×%d\tbar width %.1f%%\tbar height %.1f%%",
                         page, image.width, image.height, barWidth, barHeight))
        }

        for page in [0, source.pageCount + 1] {
            do {
                _ = try await source.renderPage(page)
                throw Failure("out-of-range PDF page \(page) rendered")
            } catch ArchivePDFDocument.PreviewError.invalidPage {
                print("PDF page \(page)\tout of range, rejected")
            }
        }

        for path in ["003-Malformed.pdf", "004-Locked.pdf", "005-Oversized.pdf"] {
            guard let invalid = entries.first(where: { $0.path == path }) else {
                throw Failure("missing test input \(path)")
            }
            do {
                _ = try await PreparedArchiveMedia.load(url: archive, archiveDigest: document.archiveDigest,
                                                       entry: invalid, job: ArchiveJob())
            } catch is CancellationError {
                throw Failure("unexpected cancellation for \(path)")
            } catch {
                print("\(path)\trejected")
                continue
            }
            throw Failure("invalid PDF accepted for \(path)")
        }

        model.clearSelection()
        guard case .idle = model.mediaSelection.state else { throw Failure("clearing selection retained the PDF preview") }
        print("clearing selection releases PDF preview\tverified")
    }

    private static func hasColor(_ pixel: [UInt8], channel: Int) -> Bool {
        pixel.indices.allSatisfy { $0 == channel || Int(pixel[channel]) - Int(pixel[$0]) >= 35 }
    }

    private static func barMargins(in colors: [[UInt8]], channel: Int) throws -> (leading: Double, trailing: Double) {
        guard let first = colors.firstIndex(where: { hasColor($0, channel: channel) }),
              let last = colors.lastIndex(where: { hasColor($0, channel: channel) }) else {
            throw Failure("could not find the PDF color bar in a center scanline")
        }
        return (Double(first) / Double(colors.count), Double(colors.count - last - 1) / Double(colors.count))
    }

    private static func colors(of image: CGImage, in rect: CGRect) throws -> [[UInt8]] {
        let width = Int(rect.width)
        let height = Int(rect.height)
        var pixels = [UInt8](repeating: 0, count: 4 * width * height)
        try pixels.withUnsafeMutableBytes { buffer in
            let format = CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.premultipliedLast.rawValue
            guard let context = CGContext(data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8,
                                          bytesPerRow: 4 * width, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: format) else {
                throw Failure("could not sample rendered PDF pixels")
            }
            context.translateBy(x: -rect.minX, y: -rect.minY)
            context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        }
        return stride(from: 0, to: pixels.count, by: 4).map { Array(pixels[$0..<$0 + 3]) }
    }
}
