import CoreGraphics
import CoreText
import QuickLookThumbnailing

final class ThumbnailProvider: QLThumbnailProvider {
    override func provideThumbnail(for request: QLFileThumbnailRequest,
                                   _ handler: @escaping (QLThumbnailReply?, Error?) -> Void) {
        do {
            let snapshot = try ArchiveBridge.quickLook(request.fileURL, job: ArchiveJob())
            let size = request.maximumSize
            guard size.width > 0, size.height > 0, size.width.isFinite, size.height.isFinite else {
                throw CocoaError(.fileReadCorruptFile)
            }
            let image = snapshot.preview.flatMap(ArchivePreviewImage.decode)
            let reply = QLThumbnailReply(contextSize: size, drawing: { context in
                context.saveGState()
                defer { context.restoreGState() }
                let side = min(size.width, size.height)
                context.translateBy(x: (size.width - side) / 2, y: (size.height - side) / 2)
                context.scaleBy(x: side / 128, y: side / 128)
                let card = CGRect(x: 6, y: 7, width: 116, height: 114)
                context.addPath(CGPath(roundedRect: card, cornerWidth: 12, cornerHeight: 12, transform: nil))
                context.clip()
                context.setFillColor(CGColor(srgbRed: 0.075, green: 0.22, blue: 0.23, alpha: 1))
                context.fill(card)
                if let image {
                    let frame = CGRect(x: 6, y: 34, width: 116, height: 87)
                    let scale = max(frame.width / CGFloat(image.width), frame.height / CGFloat(image.height))
                    let w = CGFloat(image.width) * scale, h = CGFloat(image.height) * scale
                    context.saveGState()
                    context.clip(to: frame)
                    context.interpolationQuality = .high
                    context.draw(image, in: CGRect(x: frame.midX - w / 2, y: frame.midY - h / 2, width: w, height: h))
                    context.restoreGState()
                } else {
                    context.setFillColor(CGColor(srgbRed: 0.68, green: 0.87, blue: 0.79, alpha: 1))
                    for (index, width) in [70, 51, 62].enumerated() {
                        context.fill(CGRect(x: 22, y: 91 - 14 * index, width: width, height: 4))
                    }
                }
                let font = CTFontCreateWithName("Menlo-Bold" as CFString, 15, nil)
                let label = NSAttributedString(string: "AIARC", attributes: [
                    NSAttributedString.Key(kCTFontAttributeName as String): font,
                    NSAttributedString.Key(kCTForegroundColorAttributeName as String): CGColor(gray: 1, alpha: 1)
                ])
                context.textPosition = CGPoint(x: 20, y: 15)
                CTLineDraw(CTLineCreateWithAttributedString(label), context)
                return true
            })
            handler(reply, nil)
        } catch {
            handler(nil, error)
        }
    }
}
