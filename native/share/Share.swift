import AppKit
import UniformTypeIdentifiers

@objc(ArchiveShare)
final class ArchiveShare: NSViewController {
  let status = NSTextField(wrappingLabelWithString: "只将所选 ZIP 或 TXT 保存至本机待导入目录，暂不写入聊天档案。")
  override func loadView() {
    let box = NSStackView(views: [
      status,
      NSButton(title: "存入待导入目录", target: self, action: #selector(save(_:))),
      NSButton(title: "取消", target: self, action: #selector(cancel)),
    ])
    box.orientation = .vertical
    box.edgeInsets = NSEdgeInsets(top: 20, left: 20, bottom: 20, right: 20)
    box.frame = NSRect(x: 0, y: 0, width: 340, height: 170)
    view = box
    preferredContentSize = box.frame.size
  }
  @objc func cancel() { extensionContext?.cancelRequest(withError: CocoaError(.userCancelled)) }
  @objc func save(_ button: NSButton) {
    button.isEnabled = false
    let items = extensionContext?.inputItems as? [NSExtensionItem] ?? []
    // Sharing hosts can provide a plain-text caption alongside the archive.
    let files = items.flatMap { $0.attachments ?? [] }.filter { item in
      item.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier)
        || item.hasItemConformingToTypeIdentifier(UTType.zip.identifier)
    }
    guard files.count == 1, let provider = files.first,
      let type = [UTType.fileURL, .zip].first(where: {
        provider.hasItemConformingToTypeIdentifier($0.identifier)
      })
    else {
      status.stringValue = "请一次只分享一个 ZIP 或 TXT。"
      return
    }
    let receive: (URL?) -> Void = { url in
      do {
        guard let url = url, url.isFileURL, ["zip", "txt"].contains(url.pathExtension.lowercased()),
          (try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey])).isRegularFile
            == true,
          (try url.resourceValues(forKeys: [.fileSizeKey])).fileSize ?? Int.max <= 67_108_864
        else { throw CocoaError(.fileReadUnknown) }
        let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
          .appendingPathComponent("Inbox")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let to = dir.appendingPathComponent(UUID().uuidString).appendingPathExtension(
          url.pathExtension.lowercased())
        try Data(contentsOf: url).write(to: to, options: .atomic)
        DispatchQueue.main.async { self.extensionContext?.completeRequest(returningItems: nil) }
      } catch {
        DispatchQueue.main.async { self.status.stringValue = "保存失败，请检查文件格式和大小（最大 64 MiB）。" }
      }
    }
    if type == .fileURL {
      provider.loadItem(forTypeIdentifier: type.identifier, options: nil) { item, _ in
        // AppKit may serialize public.file-url as NSData rather than NSURL.
        let decoded = (item as? Data).flatMap { URL(dataRepresentation: $0, relativeTo: nil) }
        receive((item as? URL) ?? decoded)
      }
    } else {
      provider.loadFileRepresentation(forTypeIdentifier: type.identifier) { url, _ in receive(url) }
    }
  }
}
