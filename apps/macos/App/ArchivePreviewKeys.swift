import AppKit
import SwiftUI

struct ArchivePreviewKeys: NSViewRepresentable {
    let move: (PreviewDirection) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(move: move) }

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        context.coordinator.listen(in: view)
        return view
    }

    func updateNSView(_ view: NSView, context: Context) {
        context.coordinator.move = move
    }

    static func dismantleNSView(_ view: NSView, coordinator: Coordinator) {
        coordinator.stop()
    }

    @MainActor final class Coordinator {
        var move: (PreviewDirection) -> Void
        private var monitor: Any?

        init(move: @escaping (PreviewDirection) -> Void) { self.move = move }

        func listen(in view: NSView) {
            // The player can own keyboard focus. Route arrows before its responder
            // handles them, only while the preview-only view is in the key window.
            monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self, weak view] event in
                guard let self, let window = view?.window, window.isKeyWindow, event.window === window,
                      window.attachedSheet == nil, NSApp.modalWindow == nil,
                      event.modifierFlags.intersection([.shift, .control, .option, .command]).isEmpty else {
                    return event
                }
                let direction: PreviewDirection
                switch event.charactersIgnoringModifiers?.unicodeScalars.first?.value {
                case UInt32(NSLeftArrowFunctionKey): direction = .previous
                case UInt32(NSRightArrowFunctionKey): direction = .next
                case UInt32(NSUpArrowFunctionKey): direction = .first
                case UInt32(NSDownArrowFunctionKey): direction = .last
                default: return event
                }
                move(direction)
                return nil
            }
        }

        func stop() {
            if let monitor { NSEvent.removeMonitor(monitor) }
            monitor = nil
        }

        deinit {
            if let monitor { NSEvent.removeMonitor(monitor) }
        }
    }
}
