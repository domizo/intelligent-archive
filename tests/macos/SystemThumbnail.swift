import AppKit
import ImageIO
import QuickLookThumbnailing
import UniformTypeIdentifiers

// Exercise the installed extension through macOS, including system dispatch by file type.
// Run with a workspace-owned PNG output directory followed by one or more .aiarc paths.
@main
struct SystemThumbnail {
    struct CheckFailed: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    static func main() async throws {
        let args = CommandLine.arguments
        guard args.count >= 3 else { throw CheckFailed(message: "Expected output directory and archives") }
        let output = URL(fileURLWithPath: args[1], isDirectory: true)
        let type = UTType(filenameExtension: "aiarc")
        guard type?.identifier == "dev.domizo.intelligentarchive.archive" else {
            throw CheckFailed(message: "Unexpected UTType: \(type?.identifier ?? "unknown")")
        }
        for path in args.dropFirst(2) {
            let file = URL(fileURLWithPath: path)
            let application = NSWorkspace.shared.urlForApplication(toOpen: file)
            guard let application, Bundle(url: application)?.bundleIdentifier == "dev.domizo.intelligentarchive" else {
                throw CheckFailed(message: "Default document handler: \(application?.lastPathComponent ?? "unknown")")
            }
            let request = QLThumbnailGenerator.Request(fileAt: file, size: CGSize(width: 256, height: 256),
                                                       scale: 1, representationTypes: .thumbnail)
            let start = DispatchTime.now().uptimeNanoseconds
            let result = try await QLThumbnailGenerator.shared.generateBestRepresentation(for: request)
            let duration = Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000
            let image = result.cgImage
            guard result.type == .thumbnail, image.width == 256, image.height == 256 else {
                throw CheckFailed(message: "System did not return the requested full-size thumbnail")
            }
            let out = output.appendingPathComponent(file.lastPathComponent + ".png")
            guard let dest = CGImageDestinationCreateWithURL(out as CFURL, UTType.png.identifier as CFString, 1, nil)
            else { throw CheckFailed(message: "Cannot create PNG") }
            CGImageDestinationAddImage(dest, image, nil)
            guard CGImageDestinationFinalize(dest) else { throw CheckFailed(message: "Cannot write PNG") }
            print("\(file.lastPathComponent)\t\(type!.identifier)\t\(application.lastPathComponent)\t\(image.width)x\(image.height)\t\(String(format: "%.2f", duration)) ms")
        }
    }
}
