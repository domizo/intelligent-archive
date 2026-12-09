import CoreGraphics
import Foundation

/// Retains only the selected original PDF. Rendering uses a bitmap context,
/// which has no PDF interaction, output URL, or page cache.
actor ArchivePDFDocument {
    static let maximumBytes = 32 << 20
    static let maximumPages = 5_000
    static let maximumPageEdge = 2_048

    nonisolated let pageCount: Int
    private let document: CGPDFDocument

    enum PreviewError: Error {
        case invalidDocument, lockedDocument, pageLimit, invalidPage
    }

    init(data: Data) throws {
        try Task.checkCancellation()
        guard (1...Self.maximumBytes).contains(data.count),
              let provider = CGDataProvider(data: data as CFData),
              let document = CGPDFDocument(provider) else {
            throw PreviewError.invalidDocument
        }
        guard document.isUnlocked else { throw PreviewError.lockedDocument }
        let count = document.numberOfPages
        guard count > 0 else { throw PreviewError.invalidDocument }
        guard count <= Self.maximumPages else { throw PreviewError.pageLimit }
        try Task.checkCancellation()
        self.document = document
        pageCount = count
    }

    func renderPage(_ number: Int) throws -> CGImage {
        try Task.checkCancellation()
        guard (1...pageCount).contains(number), let page = document.page(at: number) else {
            throw PreviewError.invalidPage
        }

        // Core Graphics draws the intersection of the media box and selected box.
        let box = page.getBoxRect(.mediaBox).intersection(page.getBoxRect(.cropBox))
        guard !box.isEmpty, box.minX.isFinite, box.minY.isFinite, box.maxX.isFinite, box.maxY.isFinite,
              box.width.isFinite, box.height.isFinite, page.rotationAngle.isMultiple(of: 90) else {
            throw PreviewError.invalidPage
        }
        let swapsAxes = !page.rotationAngle.isMultiple(of: 180)
        let pageWidth = swapsAxes ? box.height : box.width
        let pageHeight = swapsAxes ? box.width : box.height
        let longestEdge = max(pageWidth, pageHeight)
        let width = max(1, Int((pageWidth / longestEdge * CGFloat(Self.maximumPageEdge)).rounded()))
        let height = max(1, Int((pageHeight / longestEdge * CGFloat(Self.maximumPageEdge)).rounded()))
        let rect = CGRect(x: 0, y: 0, width: width, height: height)
        // The crop transform preserves orientation but does not enlarge a page
        // beyond its native size. Map that size to the bitmap separately.
        let nativeRect = CGRect(x: 0, y: 0, width: pageWidth, height: pageHeight)
        let transform = page.getDrawingTransform(.cropBox, rect: nativeRect, rotate: 0, preserveAspectRatio: true)
        let scale = min(rect.width / pageWidth, rect.height / pageHeight)
        guard scale.isFinite, scale > 0,
              [transform.a, transform.b, transform.c, transform.d, transform.tx, transform.ty].allSatisfy(\.isFinite),
              let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                      bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
            throw PreviewError.invalidPage
        }

        context.setFillColor(red: 1, green: 1, blue: 1, alpha: 1)
        context.fill(rect)
        context.translateBy(x: (rect.width - pageWidth * scale) / 2,
                            y: (rect.height - pageHeight * scale) / 2)
        context.scaleBy(x: scale, y: scale)
        context.concatenate(transform)
        context.clip(to: box)
        context.drawPDFPage(page)
        try Task.checkCancellation()
        guard let image = context.makeImage() else { throw PreviewError.invalidPage }
        return image
    }
}
