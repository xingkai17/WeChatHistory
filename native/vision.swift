import Cocoa
import ScreenCaptureKit
import Vision
import IOKit

// Always check physical activity again immediately before dispatch.
func unattended() -> Bool {
    guard let session = CGSessionCopyCurrentDictionary() as? [String: Any],
          session["CGSSessionScreenIsLocked"] as? Bool != true,
          session["kCGSSessionOnConsoleKey"] as? Bool == true,
          CGDisplayIsAsleep(CGMainDisplayID()) == 0,
          AXIsProcessTrusted() else { return false }
    let service = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOHIDSystem"))
    guard service != 0 else { return false }
    defer { IOObjectRelease(service) }
    guard let ns = IORegistryEntryCreateCFProperty(service,"HIDIdleTime" as CFString,kCFAllocatorDefault,0)?.takeRetainedValue() as? NSNumber else { return false }
    return ns.uint64Value >= 60_000_000_000
}

func topWindow(_ point: CGPoint) -> CGWindowID? {
    guard let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly,.excludeDesktopElements], kCGNullWindowID) as? [[String:Any]] else { return nil }
    for w in windows {
        guard (w["kCGWindowLayer"] as? Int)==0, let bounds = w["kCGWindowBounds"] as? NSDictionary,
              let frame = CGRect(dictionaryRepresentation: bounds),
              frame.contains(point) else { continue }
        return w["kCGWindowNumber"] as? UInt32
    }
    return nil
}


func fail(_ reason: String) -> Never {
    FileHandle.standardError.write(Data((reason + "\n").utf8))
    exit(1)
}
func emit(_ value: Any) throws {
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: value))
}

// Leave window selection and capture unchanged. The backup receives only the
// same image bytes as Vision. No screenshots are written to disk.
func backupOCR(_ data: Data, remember: Bool) -> Bool {
    let dir = URL(fileURLWithPath:CommandLine.arguments[0]).standardizedFileURL.deletingLastPathComponent()
    let marker = dir.appendingPathComponent("ai/vision-retry")
    if !remember {
        guard let modified = try? marker.resourceValues(forKeys:[.contentModificationDateKey]).contentModificationDate,
              Date().timeIntervalSince(modified) < 300 else { return false }
    }
    let task = Process(), input = Pipe(), output = Pipe()
    task.executableURL = dir.appendingPathComponent("ai/env/bin/python")
    task.arguments = ["-I", dir.appendingPathComponent("../../WeChatHistory/collector/ocr_fallback.py").standardizedFileURL.path]
    task.standardInput = input
    task.standardOutput = output
    task.standardError = FileHandle.nullDevice
    do {
        try task.run()
        defer { try? input.fileHandleForWriting.close() }
        try input.fileHandleForWriting.write(contentsOf:data)
        try input.fileHandleForWriting.close()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        task.waitUntilExit()
        guard task.terminationStatus == 0,
              try JSONSerialization.jsonObject(with:result) is [Any] else { return false }
        if remember { try? Data().write(to:marker, options:.atomic) }
        FileHandle.standardOutput.write(result)
        return true
    } catch { return false }
}

@main struct VisionTool {
    static func main() async throws {
        let args = CommandLine.arguments
        if args[1] == "ocr" {
            let data = FileHandle.standardInput.readDataToEndOfFile()
            if backupOCR(data, remember:false) { return }
            let req = VNRecognizeTextRequest()
            req.recognitionLanguages = ["zh-Hans","en-US"]
            req.usesLanguageCorrection = false
            do {
                try VNImageRequestHandler(data: data).perform([req])
            } catch {
                // Retry on CPU if Vision cannot initialize its accelerator.
                guard let devices = try? req.supportedComputeStageDevices,
                      let cpu = devices[.main]?.first(where: {
                          if case .cpu = $0 { return true }
                          return false
                      }) else {
                    if backupOCR(data, remember:true) { return }
                    fail("文字识别不可用")
                }
                req.setComputeDevice(cpu, for: .main)
                do {
                    try VNImageRequestHandler(data: data).perform([req])
                } catch {
                    if backupOCR(data, remember:true) { return }
                    fail("文字识别失败")
                }
            }
            var rows = [[Any]]()
            for result in req.results ?? [] {
                guard let text = result.topCandidates(1).first else {continue}
                let b = result.boundingBox
                rows.append([text.string,b.minX,1-b.maxY,b.width,b.height,text.confidence])
            }
            try emit(rows)
            return
        }
        _ = NSApplication.shared
        let bundle = "com.tencent.xinWeChat"
        func ready(_ mode: String) -> Bool {
            guard let front = NSWorkspace.shared.frontmostApplication?.bundleIdentifier else { return false }
            if mode == "session" {
                guard let s=CGSessionCopyCurrentDictionary() as? [String:Any] else {return false}
                return s[kCGSessionOnConsoleKey as String] as? Bool == true &&
                    s["CGSSessionScreenIsLocked"] as? Bool != true &&
                    CGDisplayIsAsleep(CGMainDisplayID()) == 0
            }
            if mode == "unattended" { return unattended() }
            if mode == "visible" { return front == bundle }
            if mode == "background" { return front != bundle }
            if mode == "idle" || mode == "night" {
                if mode == "night" && front != bundle { return false }
                guard CGSessionCopyCurrentDictionary() != nil else { return false }
                let events: [CGEventType] = [.keyDown,.keyUp,.flagsChanged,.mouseMoved,.leftMouseDown,
                    .rightMouseDown,.otherMouseDown,.leftMouseDragged,.rightMouseDragged,.scrollWheel]
                return events.allSatisfy {
                    CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: $0) >= 60
                }
            }
            return false
        }
        if args[1] == "ready" {
            exit(ready(args[2]) ? 0 : 75)
        }
        guard let content = try? await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true) else {
            fail("无法获取可见窗口列表")
        }
        let popups = content.windows.filter {
            $0.owningApplication?.bundleIdentifier == bundle && (210...480).contains($0.frame.width) && (115...680).contains($0.frame.height)
        }
        if args[1] == "popups" {
            try emit(popups.map { [$0.windowID,UInt32($0.frame.width),UInt32($0.frame.height)] })
            return
        }
        if args[1] == "card" {
            guard let card=popups.first(where:{String($0.windowID)==args[2]}), ready("visible"), unattended() else { exit(75) }
            let cfg=SCStreamConfiguration()
            cfg.width=Int(card.frame.width)
            cfg.height=Int(card.frame.height)
            cfg.ignoreShadowsSingleWindow=true
            cfg.showsCursor=false
            let img=try await SCScreenshotManager.captureImage(contentFilter:SCContentFilter(desktopIndependentWindow:card),configuration:cfg)
            FileHandle.standardOutput.write(NSBitmapImageRep(cgImage:img).representation(using:.png,properties:[:])!)
            return
        }
        let wins = content.windows.filter {
            $0.owningApplication?.bundleIdentifier == bundle && $0.windowLayer == 0 && $0.frame.width > 400 && $0.frame.height > 300
        }
        guard wins.count == 1, let win = wins.first else {fail("请只保留一个可见微信窗口")}
        let rect = win.frame
        if args[1] == "backfill" {
            guard let pid=win.owningApplication?.processID,(args.count==7 || args.count==8), args[2]==String(win.windowID),
                  args[3]==String(Int(rect.width)),args[4]==String(Int(rect.height)),
                  let y=Int(args[6]), rect.width>=800,rect.height>=500 else {exit(75)}
            let action=args[5]
            let point:CGPoint
            switch action {
            case "avatar":
                guard args.count==8, let x=Int(args[7]), x>=255, x<=540, y>=70, y<Int(rect.height)-52 else {exit(75)}
                point=CGPoint(x:rect.minX+CGFloat(x),y:rect.minY+CGFloat(y))
            case "dismiss":
                point=CGPoint(x:rect.minX+round(rect.width*0.69),y:rect.minY+26)
            case "select":
                guard y>=70 && y<Int(rect.height)-20 else {exit(75)}
                point=CGPoint(x:rect.minX+136,y:rect.minY+CGFloat(y))
            case "list":
                point=CGPoint(x:rect.minX+136,y:round(rect.midY))
            case "older":
                point=CGPoint(x:rect.minX+round(rect.width*0.74),y:rect.minY+round(rect.height*0.33))
            default:exit(75)
            }
            func safe() -> Bool {
                return ready("visible") && topWindow(point)==win.windowID && unattended()
            }
            func deliverToChat(_ event:CGEvent) {
                event.location=point
                event.setIntegerValueField(.mouseEventWindowUnderMousePointer,value:Int64(win.windowID))
                event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent,value:Int64(win.windowID))
                event.postToPid(pid)
            }
            guard safe(),let move=CGEvent(mouseEventSource:nil,mouseType:.mouseMoved,mouseCursorPosition:point,mouseButton:.left) else {exit(75)}
            deliverToChat(move)
            try await Task.sleep(nanoseconds:100_000_000)
            guard safe() else {exit(75)}
            if ["select","avatar","dismiss"].contains(action) {
                guard let down=CGEvent(mouseEventSource:nil,mouseType:.leftMouseDown,mouseCursorPosition:point,mouseButton:.left),
                      let up=CGEvent(mouseEventSource:nil,mouseType:.leftMouseUp,mouseCursorPosition:point,mouseButton:.left),
                      safe() else {exit(75)}
                down.setIntegerValueField(.mouseEventClickState,value:1)
                up.setIntegerValueField(.mouseEventClickState,value:1)
                deliverToChat(down)
                deliverToChat(up)
            } else {
                let delta:Int32=action=="list" ? -320 : 194
                guard let wheel=CGEvent(scrollWheelEvent2Source:nil,units:.pixel,wheelCount:1,wheel1:delta,wheel2:0,wheel3:0),safe() else {exit(75)}
                deliverToChat(wheel)
            }
            return
        }
        if args[1] == "target" {
            guard args.count == 5, String(win.windowID) == args[2],
                  let pid = win.owningApplication?.processID, AXIsProcessTrusted(),
                  let delta = Int32(args[3]), (-600...600).contains(delta),
                  let wheel = CGEvent(scrollWheelEvent2Source:nil, units:.pixel,
                                      wheelCount:1, wheel1:delta, wheel2:0, wheel3:0)
            else { fail("窗口变化或缺少辅助功能权限") }
            guard ready(args[4]) else { exit(75) }
            let point = CGPoint(x:rect.minX+rect.width*0.75,y:rect.minY+rect.height*0.40)
            func deliver(_ event: CGEvent) {
                event.location = point
                event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value:Int64(win.windowID))
                event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value:Int64(win.windowID))
                event.postToPid(pid)
            }
            if args[4] == "night" {
                // Only the already frontmost chat can receive an idle scroll.
                func unobstructed(_ location: CGPoint) -> Bool {
                    guard let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly,.excludeDesktopElements], kCGNullWindowID) as? [[String:Any]] else { return false }
                    for w in windows {
                        guard let bounds = w["kCGWindowBounds"] as? NSDictionary,
                              let frame = CGRect(dictionaryRepresentation: bounds),
                              frame.contains(location) else { continue }
                        return (w["kCGWindowNumber"] as? UInt32) == win.windowID
                    }
                    return false
                }
                guard ready("night") else { exit(75) }
                // Do not move the cursor. Require it to be parked inside the chat.
                guard let cursor = CGEvent(source:nil)?.location,
                      abs(cursor.x-point.x) < rect.width*0.15,
                      abs(cursor.y-point.y) < rect.height*0.04, unobstructed(cursor) else { exit(75) }
                wheel.location = cursor
                guard ready("night"), CGEvent(source:nil)?.location == cursor else { exit(75) }
                wheel.post(tap:.cghidEventTap)
                return
            }
            deliver(wheel)
            return
        }
        guard args[1] == "capture" else { fail("不支持的操作") }
        let config = SCStreamConfiguration()
        config.width = Int(rect.width)
        config.height = Int(rect.height)
        config.ignoreShadowsSingleWindow = true
        config.showsCursor = false
        guard let image = try? await SCScreenshotManager.captureImage(
            contentFilter:SCContentFilter(desktopIndependentWindow:win), configuration:config
        ), let data = NSBitmapImageRep(cgImage:image).representation(using:.png,properties:[:]) else {
            fail("微信窗口暂不可读")
        }
        FileHandle.standardError.write(Data("\(win.windowID)".utf8))
        FileHandle.standardOutput.write(data)
    }
}
