import AppKit

// Render the extension's real controller in an offscreen test window. Timings cover
// prepare + layout + first rasterization; Finder launch and IPC are measured separately.
@main
struct PreviewRender {
    enum Failure: Error { case arguments, bitmap }

    @MainActor
    static func main() async throws {
        guard CommandLine.arguments.count >= 3 else { throw Failure.arguments }
        _ = NSApplication.shared
        let output = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let bounds = NSRect(x: 0, y: 0, width: 660, height: 450)
        let window = NSWindow(contentRect: bounds, styleMask: .borderless, backing: .buffered, defer: false)
        window.appearance = NSAppearance(named: .aqua)
        for path in CommandLine.arguments.dropFirst(2) {
            let url = URL(fileURLWithPath: path)
            let start = DispatchTime.now().uptimeNanoseconds
            let controller = PreviewViewController()
            window.contentViewController = controller
            try await controller.preparePreviewOfFile(at: url)
            let view = controller.view
            view.frame = bounds
            view.layoutSubtreeIfNeeded()
            guard let bitmap = view.bitmapImageRepForCachingDisplay(in: bounds) else { throw Failure.bitmap }
            view.cacheDisplay(in: bounds, to: bitmap)
            let elapsed = Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000
            guard let data = bitmap.representation(using: .png, properties: [:]) else { throw Failure.bitmap }
            try data.write(to: output.appendingPathComponent(url.lastPathComponent + ".view.png"))
            print("\(url.lastPathComponent)\t\(String(format: "%.2f", elapsed)) ms")
        }
    }
}
