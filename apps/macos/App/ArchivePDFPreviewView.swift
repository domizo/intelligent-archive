import CoreGraphics
import SwiftUI

struct ArchivePDFPreviewView: View {
    private struct PageRender {
        let page: Int
        let image: CGImage?
    }

    let document: ArchivePDFDocument
    @Environment(\.locale) private var locale
    @State private var page = 1
    @State private var render: PageRender?

    var body: some View {
        VStack(spacing: 10) {
            HStack(spacing: 12) {
                Button { page = max(1, page - 1) } label: {
                    Label("Previous PDF Page", systemImage: "chevron.left")
                        .labelStyle(.iconOnly)
                }
                .help("Previous PDF Page")
                .disabled(page <= 1)
                .accessibilityIdentifier("archive-app-pdf-previous")

                Text(verbatim: AppLanguage(locale: locale).text("Page %lld / %lld", Int64(page), Int64(document.pageCount)))
                    .monospacedDigit()
                    .accessibilityIdentifier("archive-app-pdf-page-count")

                Button { page = min(document.pageCount, page + 1) } label: {
                    Label("Next PDF Page", systemImage: "chevron.right")
                        .labelStyle(.iconOnly)
                }
                .help("Next PDF Page")
                .disabled(page >= document.pageCount)
                .accessibilityIdentifier("archive-app-pdf-next")
            }
            .controlSize(.small)
            pageContent.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .task(id: page) { await renderCurrentPage() }
    }

    @ViewBuilder private var pageContent: some View {
        if let render, render.page == page {
            if let image = render.image {
                GeometryReader { geometry in
                    Image(image, scale: 1, label: Text(verbatim: AppLanguage(locale: locale).text("PDF page %lld", Int64(page))))
                        .resizable().scaledToFit()
                        .frame(width: geometry.size.width, height: geometry.size.height)
                        .accessibilityIdentifier("archive-app-pdf-page")
                }
            } else {
                Label("This PDF page cannot be displayed", systemImage: "exclamationmark.triangle")
                    .foregroundStyle(.secondary)
            }
        } else {
            ProgressView("Loading PDF Page…")
        }
    }

    private func renderCurrentPage() async {
        let requestedPage = page
        do {
            let image = try await document.renderPage(requestedPage)
            guard !Task.isCancelled, page == requestedPage else { return }
            render = PageRender(page: requestedPage, image: image)
        } catch {
            guard !Task.isCancelled, page == requestedPage else { return }
            render = PageRender(page: requestedPage, image: nil)
        }
    }
}
