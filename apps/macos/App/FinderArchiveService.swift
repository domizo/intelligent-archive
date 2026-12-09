import AppKit

@MainActor
final class FinderArchiveService: NSObject, NSApplicationDelegate {
    let model = ArchiveModel()
    var showArchiveWindow: (() -> Void)?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApplication.shared.servicesProvider = self
        NSUpdateDynamicServices()
    }

    @objc(compressFinderSelection:userData:error:)
    func compressFinderSelection(_ pasteboard: NSPasteboard, userData: String?,
                                 error: AutoreleasingUnsafeMutablePointer<NSString?>?) {
        let options: [NSPasteboard.ReadingOptionKey: Any] = [.urlReadingFileURLsOnly: true]
        let items = pasteboard.readObjects(forClasses: [NSURL.self], options: options) as? [NSURL] ?? []
        guard (1...ArchiveBridge.maximumSelectionCount).contains(items.count) else {
            error?.pointee = NSLocalizedString("Select between 1 and 256 files or folders in Finder.",
                                               tableName: "ServicesMenu", comment: "Finder selection limit") as NSString
            return
        }
        guard model.prepareFinderSelection(items.map { $0 as URL }) else {
            error?.pointee = NSLocalizedString("Finish the current archive operation and try again.",
                                               tableName: "ServicesMenu", comment: "Finder service busy") as NSString
            return
        }
        NSApplication.shared.activate()
        showArchiveWindow?()
    }
}
