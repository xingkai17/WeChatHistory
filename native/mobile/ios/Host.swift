import SwiftUI

@main struct ArchiveMobile: App {
  var body: some Scene {
    WindowGroup {
      VStack(spacing: 20) {
        Image(systemName: "square.and.arrow.up").font(.largeTitle)
        Text("保存微信档案").font(.title)
        Text("在微信选择聊天消息，合并转发至其他应用，选择「保存微信档案」。把 ZIP 或 TXT 存到“我的 iPhone”，再传到电脑的资料中心预览。")
        Text("仅处理你选择的文件，不连接电脑或微信账号。").foregroundStyle(.secondary)
      }.padding(30)
    }
  }
}
