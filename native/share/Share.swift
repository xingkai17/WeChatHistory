import AppKit
import UniformTypeIdentifiers

@objc(ArchiveShare)
final class ArchiveShare: NSViewController {
  private let status = NSTextField(wrappingLabelWithString: "文件将暂存到本机，可在「资料中心」查看。")
  private let cancelButton = NSButton(title: "取消", target: nil, action: #selector(cancel))

  override func loadView() {
    let panel = NSView(frame: NSRect(x: 0, y: 0, width: 360, height: 164))
    let icon = NSImageView()
    icon.image = NSImage(systemSymbolName: "tray.and.arrow.down.fill", accessibilityDescription: nil)
    icon.symbolConfiguration = .init(pointSize: 24, weight: .medium)
    icon.contentTintColor = .systemGreen

    let title = NSTextField(labelWithString: "存入微信档案")
    title.font = .systemFont(ofSize: 16, weight: .semibold)
    let hint = NSTextField(labelWithString: "单个 ZIP 或 TXT 文件 · 最大 64 MiB")
    hint.font = .systemFont(ofSize: 12)
    hint.textColor = .secondaryLabelColor
    status.font = .systemFont(ofSize: 13)
    status.textColor = .secondaryLabelColor

    let header = NSStackView(views: [title, hint])
    header.orientation = .vertical
    header.alignment = .leading
    header.spacing = 3
    let row = NSStackView(views: [icon, header])
    row.spacing = 12
    let divider = NSBox()
    divider.boxType = .separator

    cancelButton.target = self
    cancelButton.keyEquivalent = "\u{1b}"
    let saveButton = NSButton(title: "存入待导入目录", target: self, action: #selector(save(_:)))
    saveButton.bezelColor = .controlAccentColor
    saveButton.keyEquivalent = "\r"
    let actions = NSStackView(views: [cancelButton, saveButton])
    actions.spacing = 8

    for item in [row, status, divider, actions] as [NSView] {
      item.translatesAutoresizingMaskIntoConstraints = false
      panel.addSubview(item)
    }
    NSLayoutConstraint.activate([
      row.leadingAnchor.constraint(equalTo: panel.leadingAnchor, constant: 20),
      row.topAnchor.constraint(equalTo: panel.topAnchor, constant: 18),
      status.leadingAnchor.constraint(equalTo: row.leadingAnchor),
      status.trailingAnchor.constraint(equalTo: panel.trailingAnchor, constant: -20),
      status.topAnchor.constraint(equalTo: row.bottomAnchor, constant: 12),
      divider.leadingAnchor.constraint(equalTo: status.leadingAnchor),
      divider.trailingAnchor.constraint(equalTo: status.trailingAnchor),
      divider.bottomAnchor.constraint(equalTo: actions.topAnchor, constant: -14),
      actions.trailingAnchor.constraint(equalTo: status.trailingAnchor),
      actions.bottomAnchor.constraint(equalTo: panel.bottomAnchor, constant: -16),
    ])
    view = panel
    preferredContentSize = panel.frame.size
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
      status.textColor = .systemRed
      status.stringValue = "请取消后重新选择一个 ZIP 或 TXT 文件。"
      return
    }
    cancelButton.isEnabled = false
    status.textColor = .secondaryLabelColor
    status.stringValue = "正在保存到本机…"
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
        DispatchQueue.main.async {
          self.status.textColor = .systemRed
          self.status.stringValue = "保存失败，请检查文件格式、大小和读取权限。"
          self.cancelButton.isEnabled = true
          button.isEnabled = true
        }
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
