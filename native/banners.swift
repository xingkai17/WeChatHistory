// Read-only AX client. Do not request trust or open Notification Center.
import Cocoa
import ApplicationServices

func get(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var result: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success else {return nil}
    return result
}
func string(_ el: AXUIElement, _ key: String) -> String {
    (get(el,key) as? String ?? "").trimmingCharacters(in:.whitespacesAndNewlines)
}
func unlocked() -> Bool {
    guard let s=CGSessionCopyCurrentDictionary() as? [String:Any],
          s[kCGSessionOnConsoleKey as String] as? Bool == true,
          s["CGSSessionScreenIsLocked"] as? Bool != true,
          CGDisplayIsAsleep(CGMainDisplayID()) == 0 else {return false}
    return true
}
func bannerLines() -> [String:Any] {
    guard unlocked() else {return ["state":"locked"]}
    guard AXIsProcessTrusted() else {return ["state":"denied"]}
    guard let app=NSRunningApplication.runningApplications(withBundleIdentifier:"com.apple.notificationcenterui").first else {return ["state":"unavailable"]}
    let root=AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(root,0.25)
    guard let windows=get(root,"AXWindows") as? [AXUIElement] else {return ["state":"unavailable"]}
    var banners=[[String]]()
    for window in windows.prefix(8) {
        // Never scan the notification history panel or unrelated full-size windows.
        var size=CGSize.zero
        guard let val=get(window,"AXSize"), CFGetTypeID(val)==AXValueGetTypeID(),
              AXValueGetValue(val as! AXValue,.cgSize,&size),
              (200...620).contains(size.width),(42...260).contains(size.height) else {continue}
        var nodes=[window], pos=0, matched=false
        while pos<nodes.count && nodes.count<=90 {
            let node=nodes[pos]; pos+=1
            let identifier=string(node,"AXIdentifier")
            if identifier.range(of:#"(^|[^a-zA-Z0-9_.])com\.tencent\.xinWeChat($|[^a-zA-Z0-9_.])"#,options:.regularExpression) != nil {matched=true}
            if string(node,"AXRole")=="AXImage" {
                for key in ["AXDescription","AXTitle"] {
                    if ["微信","WeChat","微信图标","WeChat icon"].contains(string(node,key)) {matched=true}
                }
            }
            nodes.append(contentsOf:get(node,"AXChildren") as? [AXUIElement] ?? [])
        }
        guard matched, nodes.count<=90 else {continue}
        var lines=[String]()
        for node in nodes where string(node,"AXRole")=="AXStaticText" {
            let value=string(node,"AXValue")
            if !value.isEmpty && value.count<=600 && !["微信","WeChat","现在","刚刚","now"].contains(value) {
                lines.append(value)
            }
        }
        if !lines.isEmpty {banners.append(lines)}
    }
    guard unlocked() else {return ["state":"locked"]}
    return ["state":"listening","items":banners]
}
while true {
    let delay: TimeInterval = autoreleasepool {
        let sample=bannerLines()
        if let data=try? JSONSerialization.data(withJSONObject:sample) {
            FileHandle.standardOutput.write(data+Data([10]))
        }
        return sample["state"] as? String == "listening" ? 0.5 : 2.0
    }
    if CommandLine.arguments.contains("--once") {break}
    Thread.sleep(forTimeInterval:delay)
}
