import AppKit

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let alert = NSAlert()
alert.messageText = "WeChatHistory · 接收分享"
alert.informativeText = "在系统设置的共享扩展中启用「存入微信档案」。从微信分享 ZIP 后，打开本机查看页的「资料中心」核对并导入。"
alert.addButton(withTitle: "打开资料中心")
alert.addButton(withTitle: "关闭")
if alert.runModal() == .alertFirstButtonReturn {
  NSWorkspace.shared.open(URL(string: "http://127.0.0.1:18765/#library")!)
}
