import AppKit
import Quartz
import UniformTypeIdentifiers
import OSLog

// Minimal client of the installed system preview service. It never imports the
// product's Swift controllers or Rust library. The companion runner checks an
// extension-process log event from the real summary view's onAppear callback.
@main
struct SystemPreview {
    @MainActor static func main() {
        guard CommandLine.arguments.count == 2 else { exit(2) }
        let item = URL(fileURLWithPath: CommandLine.arguments[1])
        guard item.pathExtension == "aiarc",
              UTType(filenameExtension: "aiarc")?.identifier == "dev.domizo.intelligentarchive.archive" else {
            fputs("Expected registered archive type\n", stderr)
            exit(3)
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let bounds = NSRect(x: 0, y: 0, width: 660, height: 450)
        let window = NSWindow(contentRect: bounds, styleMask: [.titled], backing: .buffered, defer: false)
        window.title = "Intelligent Archive – Quick Look integration test"
        window.isReleasedWhenClosed = false
        guard let preview = QLPreviewView(frame: bounds, style: .normal) else { exit(4) }
        preview.autoresizingMask = [.width, .height]
        preview.shouldCloseWithWindow = true
        window.contentView = preview
        app.finishLaunching()
        // Show only the host's own window, without requesting foreground focus.
        window.center()
        window.orderFront(nil)
        let selected = item as NSURL
        let timing = Logger(subsystem: "org.intelligentarchive.local.test.previewhost", category: "timing")
        DispatchQueue.main.async {
            timing.notice("Assigning fixture to previewItem")
            preview.previewItem = selected
            print("Requested preview for the copied golden fixture via QLPreviewView")
            fflush(stdout)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) {
            window.close()
            app.terminate(nil)
        }
        app.run()
    }
}
