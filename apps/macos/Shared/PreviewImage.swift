import Foundation
import ImageIO
import UniformTypeIdentifiers

enum ArchivePreviewImage {
    static func decode(_ preview: ArchivePreview) -> CGImage? {
        guard preview.status == "ready", preview.data.count <= 1 << 20,
              let width = preview.width, let height = preview.height,
              (1...1024).contains(width), (1...1024).contains(height) else { return nil }
        let expectedType: UTType
        switch preview.mimeType {
        case "image/png": expectedType = .png
        case "image/jpeg": expectedType = .jpeg
        default: return nil
        }
        let options = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let image = CGImageSourceCreateWithData(preview.data as CFData, options),
              CGImageSourceGetType(image) as String? == expectedType.identifier,
              CGImageSourceGetCount(image) == 1,
              let properties = CGImageSourceCopyPropertiesAtIndex(image, 0, options) as? [CFString: Any],
              properties[kCGImagePropertyPixelWidth] as? Int == width,
              properties[kCGImagePropertyPixelHeight] as? Int == height else { return nil }
        return CGImageSourceCreateImageAtIndex(image, 0, options)
    }
}
