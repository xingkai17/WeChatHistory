import UIKit
import UniformTypeIdentifiers

@objc(ArchiveShare)
final class ArchiveShare: UIViewController, UIDocumentPickerDelegate {
  var started = false
  var output: URL?
  override func viewDidAppear(_ animated: Bool) {
    super.viewDidAppear(animated)
    if started { return }
    started = true
    let items = extensionContext?.inputItems as? [NSExtensionItem] ?? []
    let files = items.flatMap { $0.attachments ?? [] }
    guard files.count == 1, let item = files.first,
      let type = [UTType.zip, .plainText].first(where: {
        item.hasItemConformingToTypeIdentifier($0.identifier)
      })
    else {
      finish(false)
      return
    }
    item.loadFileRepresentation(forTypeIdentifier: type.identifier) { url, _ in
      let dest = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        .appendingPathExtension(type == .zip ? "zip" : "txt")
      do {
        guard let url = url,
          (try url.resourceValues(forKeys: [.fileSizeKey])).fileSize ?? Int.max <= 67_108_864
        else { throw CocoaError(.fileReadUnknown) }
        try FileManager.default.copyItem(at: url, to: dest)
        DispatchQueue.main.async {
          self.output = dest
          let picker = UIDocumentPickerViewController(forExporting: [dest], asCopy: true)
          picker.delegate = self
          self.present(picker, animated: true)
        }
      } catch { DispatchQueue.main.async { self.finish(false) } }
    }
  }
  func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) { finish(false) }
  func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL])
  { finish(true) }
  func finish(_ ok: Bool) {
    if let output = output { try? FileManager.default.removeItem(at: output) }
    if ok {
      extensionContext?.completeRequest(returningItems: nil)
    } else {
      extensionContext?.cancelRequest(withError: CocoaError(.userCancelled))
    }
  }
}
