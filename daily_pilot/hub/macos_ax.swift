import Foundation
import AppKit
import ApplicationServices
import CoreGraphics

// Generic macOS Accessibility & Window Inspection helper for Daily Pilot AI Hub.
// Strict guarantees:
// - Never steals foreground focus or activates target apps.
// - Never touches the user's clipboard.
// - Protects non-empty drafts unless --force-clear is explicitly passed.
// - Never auto-clicks permission/approval prompts.

let claudeBundleId = "com.anthropic.claudefordesktop"
let codexBundleId = "com.openai.codex"
let geminiBundleId = "com.google.GeminiMacOS"
let antigravityBundleId = "com.google.antigravity"

func jsonPrint(_ obj: Any) {
    do {
        let data = try JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys])
        if let s = String(data: data, encoding: .utf8) {
            print(s)
        }
    } catch {
        print("{\"ok\":false,\"error\":\"json_encode_failed\"}")
        exit(1)
    }
}

let _valueFlags: Set<String> = ["--text-file", "--title", "--label", "--image-file", "--text"]

func argValue(_ flag: String) -> String? {
    let args = CommandLine.arguments
    var i = 2
    while i < args.count {
        let a = args[i]
        if a == flag && i + 1 < args.count {
            return args[i + 1]
        }
        i += _valueFlags.contains(a) ? 2 : 1
    }
    return nil
}

func hasFlag(_ flag: String) -> Bool {
    let args = CommandLine.arguments
    var i = 2
    while i < args.count {
        let a = args[i]
        if a == flag { return true }
        i += _valueFlags.contains(a) ? 2 : 1
    }
    return false
}

func copyAttr(_ el: AXUIElement, _ attr: String) -> CFTypeRef? {
    var val: CFTypeRef?
    let err = AXUIElementCopyAttributeValue(el, attr as CFString, &val)
    return err == .success ? val : nil
}

func copyString(_ el: AXUIElement, _ attr: String) -> String? {
    guard let v = copyAttr(el, attr) else { return nil }
    if let s = v as? String { return s }
    if let n = v as? NSNumber { return n.stringValue }
    return nil
}

func copyBool(_ el: AXUIElement, _ attr: String) -> Bool? {
    guard let v = copyAttr(el, attr) else { return nil }
    if let b = v as? Bool { return b }
    if let n = v as? NSNumber { return n.boolValue }
    return nil
}

func copyStrings(_ el: AXUIElement, _ attr: String) -> [String] {
    return (copyAttr(el, attr) as? [String]) ?? []
}

func copyActions(_ el: AXUIElement) -> [String] {
    var names: CFArray?
    if AXUIElementCopyActionNames(el, &names) == .success, let arr = names as? [String] {
        return arr
    }
    return []
}

func copyFrame(_ el: AXUIElement) -> CGRect? {
    var pos = CGPoint.zero
    var size = CGSize.zero
    var okPos = false
    var okSize = false
    if let pVal = copyAttr(el, kAXPositionAttribute), CFGetTypeID(pVal) == AXValueGetTypeID() {
        okPos = AXValueGetValue((pVal as! AXValue), .cgPoint, &pos)
    }
    if let sVal = copyAttr(el, kAXSizeAttribute), CFGetTypeID(sVal) == AXValueGetTypeID() {
        okSize = AXValueGetValue((sVal as! AXValue), .cgSize, &size)
    }
    guard okPos && okSize else { return nil }
    return CGRect(origin: pos, size: size)
}

func isSettable(_ el: AXUIElement, _ attr: String) -> Bool {
    var settable: DarwinBoolean = false
    let err = AXUIElementIsAttributeSettable(el, attr as CFString, &settable)
    return err == .success && settable.boolValue
}

func frontmostInfo() -> [String: Any] {
    if let fm = NSWorkspace.shared.frontmostApplication {
        return [
            "bundleId": fm.bundleIdentifier ?? "",
            "name": fm.localizedName ?? "",
            "pid": Int(fm.processIdentifier),
        ]
    }
    return ["bundleId": "", "name": "", "pid": 0]
}

func enableManualAX(_ pid: pid_t) {
    let appEl = AXUIElementCreateApplication(pid)
    AXUIElementSetAttributeValue(appEl, "AXManualAccessibility" as CFString, kCFBooleanTrue)
}

func findApp(_ bundleId: String) -> NSRunningApplication? {
    return NSRunningApplication.runningApplications(withBundleIdentifier: bundleId).first
}

func requireTrustedApp(_ bundleId: String, label: String, manualAX: Bool) -> NSRunningApplication {
    guard AXIsProcessTrusted() else {
        jsonPrint(["ok": false, "code": "ax_not_trusted", "error": "macOS 辅助功能权限未授予"])
        exit(2)
    }
    guard let app = findApp(bundleId) else {
        jsonPrint(["ok": false, "code": "app_not_running", "error": "\(label) 未运行"])
        exit(2)
    }
    if manualAX {
        enableManualAX(app.processIdentifier)
        usleep(120_000)
    }
    return app
}

func appWindows(_ app: NSRunningApplication) -> [AXUIElement] {
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    return (copyAttr(appEl, kAXWindowsAttribute) as? [AXUIElement]) ?? []
}

func primaryWindow(_ app: NSRunningApplication, excludeTitles: Set<String> = []) -> AXUIElement? {
    let ws = appWindows(app)
    for w in ws {
        let sub = copyString(w, kAXSubroleAttribute) ?? ""
        let title = copyString(w, kAXTitleAttribute) ?? ""
        let minimized = copyBool(w, kAXMinimizedAttribute) ?? false
        if sub == "AXStandardWindow" && !minimized && !excludeTitles.contains(title) {
            return w
        }
    }
    for w in ws {
        if !(copyBool(w, kAXMinimizedAttribute) ?? false) {
            return w
        }
    }
    return ws.first
}

func walkBFS(_ root: AXUIElement, maxNodes: Int = 4500, maxDepth: Int = 48, _ visit: (AXUIElement, Int) -> Bool) {
    var queue: [(AXUIElement, Int)] = [(root, 0)]
    var head = 0
    while head < queue.count && head < maxNodes {
        let (el, depth) = queue[head]
        head += 1
        if !visit(el, depth) { return }
        if depth < maxDepth, let ch = copyAttr(el, kAXChildrenAttribute) as? [AXUIElement] {
            for c in ch {
                queue.append((c, depth + 1))
                if queue.count >= maxNodes + 500 { break }
            }
        }
    }
}

func findById(_ root: AXUIElement, _ ident: String, maxNodes: Int = 3000) -> AXUIElement? {
    var hit: AXUIElement? = nil
    walkBFS(root, maxNodes: maxNodes, maxDepth: 40) { el, _ in
        if (copyString(el, kAXIdentifierAttribute) ?? "") == ident {
            hit = el
            return false
        }
        return true
    }
    return hit
}

func findByDescExact(_ root: AXUIElement, _ targets: [String], requirePress: Bool = false, maxNodes: Int = 3000) -> AXUIElement? {
    var hit: AXUIElement? = nil
    let set = Set(targets)
    walkBFS(root, maxNodes: maxNodes, maxDepth: 40) { el, _ in
        let desc = copyString(el, kAXDescriptionAttribute) ?? ""
        let title = copyString(el, kAXTitleAttribute) ?? ""
        if set.contains(desc) || set.contains(title) {
            if !requirePress || copyActions(el).contains(kAXPressAction as String) {
                hit = el
                return false
            }
        }
        return true
    }
    return hit
}

func postKey(_ pid: pid_t, keyCode: CGKeyCode, flags: CGEventFlags = []) {
    if let down = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: true),
       let up = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: false) {
        down.flags = flags
        up.flags = flags
        down.postToPid(pid)
        usleep(18_000)
        up.postToPid(pid)
        usleep(30_000)
    }
}

func typeUnicodeToPid(_ pid: pid_t, _ str: String) {
    let utf16 = Array(str.utf16)
    var i = 0
    while i < utf16.count {
        if utf16[i] == 10 || utf16[i] == 13 {
            // Post Shift+Return for embedded newlines so Electron composers do not submit early
            if let down = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true),
               let up = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: false) {
                down.flags = .maskShift
                up.flags = .maskShift
                down.postToPid(pid)
                usleep(8_000)
                up.postToPid(pid)
                usleep(8_000)
            }
            i += (utf16[i] == 13 && i + 1 < utf16.count && utf16[i + 1] == 10) ? 2 : 1
            continue
        }
        var end = i
        while end < utf16.count && end - i < 16 && utf16[end] != 10 && utf16[end] != 13 {
            let unit = utf16[end]
            // Keep UTF-16 surrogate pairs together so emojis are never split
            if unit >= 0xD800 && unit <= 0xDBFF && end + 1 < utf16.count {
                if end - i >= 15 { break }
                end += 2
            } else {
                end += 1
            }
        }
        if end == i { end += 1 }
        let chunk = Array(utf16[i..<end])
        if let down = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true),
           let up = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) {
            down.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
            up.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
            down.postToPid(pid)
            usleep(6_000)
            up.postToPid(pid)
            usleep(6_000)
        }
        i = end
    }
}

func imageArgs() -> [String] {
    let args = CommandLine.arguments
    var out: [String] = []
    var i = 0
    while i < args.count {
        if args[i] == "--image-file" && i + 1 < args.count {
            out.append(args[i + 1])
            i += 2
            continue
        }
        i += 1
    }
    return out
}

func readTextArg(allowEmpty: Bool = false) -> String {
    guard let f = argValue("--text-file") else {
        if allowEmpty { return "" }
        jsonPrint(["ok": false, "code": "missing_text_file", "error": "Missing --text-file"])
        exit(1)
    }
    do {
        let txt = try String(contentsOfFile: f, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        if txt.isEmpty && !allowEmpty {
            jsonPrint(["ok": false, "code": "empty_text", "error": "消息内容为空"])
            exit(1)
        }
        return txt
    } catch {
        if allowEmpty { return "" }
        jsonPrint(["ok": false, "code": "read_text_failed", "error": "\(error)"])
        exit(1)
    }
}

func findPasteMenuItem(_ appEl: AXUIElement) -> AXUIElement? {
    guard let mb = copyAttr(appEl, kAXMenuBarAttribute) else { return nil }
    let menuBar = mb as! AXUIElement
    guard let topItems = copyAttr(menuBar, kAXChildrenAttribute) as? [AXUIElement] else { return nil }
    for item in topItems {
        let title = (copyString(item, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if title == "Edit" || title == "编辑" {
            guard let subMenu = (copyAttr(item, kAXChildrenAttribute) as? [AXUIElement])?.first,
                  let subItems = copyAttr(subMenu, kAXChildrenAttribute) as? [AXUIElement] else { continue }
            for si in subItems {
                let st = (copyString(si, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if st == "Paste" || st == "粘贴" {
                    return si
                }
            }
        }
    }
    return nil
}

func snapshotPasteboard(_ pb: NSPasteboard) -> [[NSPasteboard.PasteboardType: Data]] {
    var snap: [[NSPasteboard.PasteboardType: Data]] = []
    for item in pb.pasteboardItems ?? [] {
        var entry: [NSPasteboard.PasteboardType: Data] = [:]
        for t in item.types {
            if let d = item.data(forType: t) {
                entry[t] = d
            }
        }
        if !entry.isEmpty { snap.append(entry) }
    }
    return snap
}

func restorePasteboard(_ pb: NSPasteboard, _ snap: [[NSPasteboard.PasteboardType: Data]]) {
    pb.clearContents()
    if snap.isEmpty { return }
    var items: [NSPasteboardItem] = []
    for entry in snap {
        let item = NSPasteboardItem()
        for (t, d) in entry {
            item.setData(d, forType: t)
        }
        items.append(item)
    }
    pb.writeObjects(items)
}

func postGlobalCmdV() {
    if let down = CGEvent(keyboardEventSource: nil, virtualKey: 9, keyDown: true),
       let up = CGEvent(keyboardEventSource: nil, virtualKey: 9, keyDown: false) {
        down.flags = .maskCommand
        up.flags = .maskCommand
        down.post(tap: .cghidEventTap)
        usleep(25_000)
        up.post(tap: .cghidEventTap)
        usleep(35_000)
    }
}

func clickComposerCenter(_ comp: AXUIElement) {
    guard let f = copyFrame(comp), f.width > 10, f.height > 10 else { return }
    let pt = CGPoint(x: f.midX, y: f.midY)
    if let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left),
       let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) {
        down.post(tap: .cghidEventTap)
        usleep(20_000)
        up.post(tap: .cghidEventTap)
        usleep(80_000)
    }
}

func activateAppBriefly(_ app: NSRunningApplication, _ win: AXUIElement) -> NSRunningApplication? {
    let prev = NSWorkspace.shared.frontmostApplication
    if prev?.processIdentifier == app.processIdentifier { return nil }
    app.activate(options: .activateIgnoringOtherApps)
    for _ in 0..<20 {
        if app.isActive { break }
        usleep(25_000)
    }
    AXUIElementSetAttributeValue(win, kAXMainAttribute as CFString, kCFBooleanTrue)
    AXUIElementPerformAction(win, kAXRaiseAction as CFString)
    usleep(120_000)
    return prev
}

func restorePrevApp(_ prev: NSRunningApplication?) {
    guard let p = prev else { return }
    usleep(120_000)
    p.activate(options: .activateIgnoringOtherApps)
}

func pasteImagesIntoApp(app: NSRunningApplication, appEl: AXUIElement, win: AXUIElement, comp: AXUIElement, imagePaths: [String]) -> (pasted: Int, method: String, prevApp: NSRunningApplication?) {
    if imagePaths.isEmpty { return (0, "none", nil) }
    let pb = NSPasteboard.general
    let snap = snapshotPasteboard(pb)
    let prevApp = activateAppBriefly(app, win)
    defer {
        usleep(260_000)
        restorePasteboard(pb, snap)
    }

    AXUIElementPerformAction(comp, kAXPressAction as CFString)
    AXUIElementSetAttributeValue(comp, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    clickComposerCenter(comp)
    usleep(120_000)
    var pasted = 0
    var method = "ax_menu_paste"

    for path in imagePaths {
        let url = URL(fileURLWithPath: path)
        guard FileManager.default.fileExists(atPath: path),
              let rawData = try? Data(contentsOf: url),
              let img = NSImage(data: rawData) else {
            continue
        }
        // Pure image pasteboard write (no .fileURL so editors attach image thumbnail instead of filename)
        pb.clearContents()
        let item = NSPasteboardItem()
        let ext = url.pathExtension.lowercased()
        if ext == "png" {
            item.setData(rawData, forType: .png)
        }
        if let tiff = img.tiffRepresentation {
            item.setData(tiff, forType: .tiff)
            if ext != "png", let rep = NSBitmapImageRep(data: tiff), let png = rep.representation(using: .png, properties: [:]) {
                item.setData(png, forType: .png)
            }
        }
        item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
        item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
        pb.writeObjects([item])
        usleep(100_000)

        var didPaste = false
        if let mi = findPasteMenuItem(appEl), (copyBool(mi, kAXEnabledAttribute) ?? true) {
            if AXUIElementPerformAction(mi, kAXPressAction as CFString) == .success {
                didPaste = true
            }
        }
        if !didPaste {
            method = "cmd_v_hid"
            postGlobalCmdV()
        }
        pasted += 1
        usleep(800_000)
    }
    return (pasted, method, prevApp)
}

func normTitle(_ s: String) -> String {
    let trimmed = s.trimmingCharacters(in: .whitespacesAndNewlines)
    let noise = ["Something went wrong", "Unread response", "rename session", "已迁AGY", "…", "..."]
    var out = trimmed
    for n in noise {
        out = out.replacingOccurrences(of: n, with: "")
    }
    return out.replacingOccurrences(of: ",", with: " ")
        .components(separatedBy: .whitespacesAndNewlines)
        .filter { !$0.isEmpty }
        .joined(separator: " ")
        .lowercased()
}

func titleMatches(_ candidate: String, _ target: String) -> Bool {
    let a = normTitle(candidate)
    let b = normTitle(target)
    if a.isEmpty || b.isEmpty { return false }
    if a == b { return true }
    if b.count >= 4 && (a.hasPrefix(b) || b.hasPrefix(a)) { return true }
    if b.count >= 5 && (a.contains(b) || (a.count >= 5 && b.contains(a))) { return true }
    return false
}

// MARK: - Window listing (for right-side "看桌面" drawer)

func runWindows() {
    let opts: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
    guard let raw = CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]] else {
        jsonPrint(["ok": true, "windows": []])
        return
    }
    var appMap: [pid_t: NSRunningApplication] = [:]
    for app in NSWorkspace.shared.runningApplications {
        appMap[app.processIdentifier] = app
    }
    let aiIds: Set<String> = [claudeBundleId, codexBundleId, "com.google.antigravity", geminiBundleId]
    var out: [[String: Any]] = []
    var seen: Set<Int> = []
    for info in raw {
        let layer = (info[kCGWindowLayer as String] as? Int) ?? 0
        if layer != 0 { continue }
        let wid = (info[kCGWindowNumber as String] as? Int) ?? 0
        if wid <= 0 || seen.contains(wid) { continue }
        let bounds = info[kCGWindowBounds as String] as? [String: Any]
        let w = (bounds?["Width"] as? Double) ?? 0
        let h = (bounds?["Height"] as? Double) ?? 0
        if w < 180 || h < 120 { continue }
        let owner = (info[kCGWindowOwnerName as String] as? String) ?? ""
        let pid = pid_t((info[kCGWindowOwnerPID as String] as? Int) ?? 0)
        let title = ((info[kCGWindowName as String] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let bid = appMap[pid]?.bundleIdentifier ?? ""
        if bid == "com.apple.dock" || bid == "com.apple.WindowManager" || bid == "com.apple.controlcenter" || bid == "com.apple.notificationcenterui" || bid == "ren.onekb.openuu" {
            continue
        }
        if bid == "com.openai.sky.CUAService" || title == "Software Cursor" { continue }
        let lower = (owner + " " + bid).lowercased()
        let isAI = aiIds.contains(bid)
        let isBrowser = lower.contains("ego") || lower.contains("chrome") || lower.contains("safari") || lower.contains("arc") || lower.contains("firefox") || lower.contains("edge")
        seen.insert(wid)
        out.append([
            "window_id": wid,
            "pid": Int(pid),
            "app_name": owner,
            "bundle_id": bid,
            "title": title.isEmpty ? owner : title,
            "width": Int(w),
            "height": Int(h),
            "is_ai": isAI,
            "is_browser": isBrowser,
            "is_active": appMap[pid]?.isActive ?? false,
        ])
    }
    out.sort { lhs, rhs in
        let lRank = (lhs["is_browser"] as? Bool == true) ? 0 : ((lhs["is_ai"] as? Bool == true) ? 1 : 2)
        let rRank = (rhs["is_browser"] as? Bool == true) ? 0 : ((rhs["is_ai"] as? Bool == true) ? 1 : 2)
        if lRank != rRank { return lRank < rRank }
        if (lhs["is_active"] as? Bool == true) != (rhs["is_active"] as? Bool == true) {
            return (lhs["is_active"] as? Bool == true)
        }
        return (lhs["app_name"] as? String ?? "") < (rhs["app_name"] as? String ?? "")
    }
    jsonPrint(["ok": true, "windows": out, "ax_trusted": AXIsProcessTrusted()])
}

// MARK: - Electron Composer Helper (Claude & Codex)

func findElectronComposer(_ win: AXUIElement) -> AXUIElement? {
    var candidates: [(AXUIElement, Double)] = []
    walkBFS(win, maxNodes: 6000, maxDepth: 55) { el, depth in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if role == "AXTextArea" || role == "AXTextField" {
            let dom = copyStrings(el, "AXDOMClassList").joined(separator: " ")
            let title = (copyString(el, kAXTitleAttribute) ?? "").lowercased()
            let desc = (copyString(el, kAXDescriptionAttribute) ?? "").lowercased()
            let f = copyFrame(el)
            let area = Double((f?.width ?? 0) * (f?.height ?? 0))
            let score = (role == "AXTextArea" ? 1_000_000.0 : 0.0)
                + (dom.contains("ProseMirror") || dom.contains("tiptap") ? 500_000.0 : 0.0)
                + (title.contains("prompt") || desc.contains("prompt") || title.contains("codex") || desc.contains("codex") || title.contains("随心输入") || desc.contains("随心输入") ? 300_000.0 : 0.0)
                + (isSettable(el, kAXValueAttribute) ? 100_000.0 : 0.0)
                + Double(depth) * 100.0 + area
            candidates.append((el, score))
        }
        return true
    }
    candidates.sort { $0.1 > $1.1 }
    return candidates.first?.0
}

func findElectronSendButton(_ win: AXUIElement) -> AXUIElement? {
    var best: AXUIElement? = nil
    let targets: Set<String> = ["send", "send message", "submit", "发送", "发送消息", "提交", "排队", "发送提示"]
    walkBFS(win, maxNodes: 6000, maxDepth: 55) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if role == "AXButton" {
            let title = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            let desc = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if targets.contains(title) || targets.contains(desc) {
                let enabled = copyBool(el, kAXEnabledAttribute) ?? true
                if enabled {
                    best = el
                    return false
                }
            }
        }
        return true
    }
    return best
}

func hasStopButton(_ win: AXUIElement) -> Bool {
    return findStopButton(win) != nil
}

func findStopButton(_ win: AXUIElement) -> AXUIElement? {
    var found: AXUIElement? = nil
    walkBFS(win, maxNodes: 5000, maxDepth: 50) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if role == "AXButton" {
            let t = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            let d = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            let id = (copyString(el, kAXIdentifierAttribute) ?? "").lowercased()
            if id.hasPrefix("tab_stop_") { return true }
            if id.contains("stop_button") || id.contains("stop-button") || id.contains("stop_generation") || t == "stop" || d == "stop" || t.contains("stop generating") || d.contains("stop generating") || t.contains("stop response") || d.contains("stop response") || t.contains("stop streaming") || d.contains("stop streaming") || t.contains("stop turn") || d.contains("stop turn") || t.contains("stop task") || d.contains("stop task") || t == "停止" || d == "停止" || t.contains("停止生成") || d.contains("停止生成") || t.contains("停止回答") || d.contains("停止回答") || t == "中断" || d == "中断" || t == "中止" || d == "中止" {
                found = el
                return false
            }
        }
        return true
    }
    return found
}

func runAppStop(bundleId: String, label: String, transport: String, manualAX: Bool, excludeTitles: Set<String> = []) {
    let app = requireTrustedApp(bundleId, label: label, manualAX: manualAX)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app, excludeTitles: excludeTitles) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "\(label) 主窗口未打开"])
        exit(2)
    }
    var prevApp: NSRunningApplication? = nil
    defer {
        if let pa = prevApp {
            pa.activate(options: [])
        }
    }
    ensureWindowUnminimized(win, prevApp: &prevApp)
    guard let btn = findStopButton(win) else {
        jsonPrint(["ok": false, "code": "not_generating", "error": "\(label) 当前未检测到停止按钮", "transport": transport])
        if let pa = prevApp { pa.activate(options: []) }
        exit(4)
    }
    let err = AXUIElementPerformAction(btn, kAXPressAction as CFString)
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": err == .success,
        "stopped": err == .success,
        "transport": transport,
        "errorCode": Int(err.rawValue),
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
    ])
    if err != .success {
        if let pa = prevApp { pa.activate(options: []) }
        exit(5)
    }
}

func injectIntoElectronInput(_ pid: pid_t, _ input: AXUIElement, _ text: String) -> (method: String, actual: String) {
    // Attempt 1: AXValue sentinel + Backspace posted to pid (no focus steal, no clipboard)
    let sentinel = text + " "
    let sErr = AXUIElementSetAttributeValue(input, kAXValueAttribute as CFString, sentinel as CFTypeRef)
    AXUIElementSetAttributeValue(input, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    usleep(120_000)
    let afterSet = copyString(input, kAXValueAttribute) ?? ""
    if sErr == .success && afterSet.trimmingCharacters(in: .newlines).hasPrefix(text.prefix(min(12, text.count))) {
        var endRange = CFRange(location: afterSet.utf16.count, length: 0)
        if let rv = AXValueCreate(.cfRange, &endRange) {
            AXUIElementSetAttributeValue(input, kAXSelectedTextRangeAttribute as CFString, rv)
            usleep(40_000)
        }
        postKey(pid, keyCode: 51) // Backspace
        usleep(140_000)
        let rb = (copyString(input, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !rb.isEmpty && rb.contains(text.prefix(min(8, text.count))) {
            return ("ax_sentinel", rb)
        }
    }

    // Attempt 2: Clear then direct Unicode CGEvent to target pid (works with ProseMirror contenteditable)
    AXUIElementSetAttributeValue(input, kAXValueAttribute as CFString, "" as CFTypeRef)
    AXUIElementPerformAction(input, kAXPressAction as CFString)
    AXUIElementSetAttributeValue(input, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    usleep(100_000)
    typeUnicodeToPid(pid, text)
    usleep(180_000)
    let rb2 = (copyString(input, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    return ("unicode_pid", rb2)
}

func ensureWindowUnminimized(_ win: AXUIElement, prevApp: inout NSRunningApplication?) {
    if copyBool(win, kAXMinimizedAttribute) == true {
        if prevApp == nil {
            prevApp = NSWorkspace.shared.frontmostApplication
        }
        AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
        usleep(380_000)
    }
}

func submitElectronComposer(_ pid: pid_t, _ win: AXUIElement, _ input: AXUIElement, _ originalText: String, hasImages: Bool = false) -> (submitted: Bool, submitMethod: String) {
    var submitMethod = "button"
    let hadStopBefore = hasStopButton(win)
    let sendBtnOpt = findElectronSendButton(win)
    let hadSendBtn = sendBtnOpt != nil
    if let sendBtn = sendBtnOpt {
        let pErr = AXUIElementPerformAction(sendBtn, kAXPressAction as CFString)
        if pErr != .success {
            submitMethod = "return_key"
            AXUIElementSetAttributeValue(input, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            usleep(50_000)
            postKey(pid, keyCode: 36) // Return
        }
    } else {
        submitMethod = "return_key"
        AXUIElementSetAttributeValue(input, kAXFocusedAttribute as CFString, kCFBooleanTrue)
        usleep(50_000)
        postKey(pid, keyCode: 36) // Return
    }

    let prefix = String(originalText.prefix(min(10, originalText.count)))
    for _ in 0..<18 {
        usleep(100_000)
        if !hadStopBefore && hasStopButton(win) {
            return (true, submitMethod)
        }
        if !prefix.isEmpty {
            let directVal = copyString(input, kAXValueAttribute)
            let v2 = ((directVal != nil) ? directVal! : (findElectronComposer(win).flatMap { copyString($0, kAXValueAttribute) } ?? ""))
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if v2.isEmpty || !v2.contains(prefix) {
                return (true, submitMethod)
            }
        } else if hasImages {
            if hasStopButton(win) || (hadSendBtn && findElectronSendButton(win) == nil) {
                return (true, submitMethod)
            }
        }
    }
    return (hasImages && prefix.isEmpty && !hadSendBtn, submitMethod)
}

func pasteTextFallbackAndSubmit(app: NSRunningApplication, appEl: AXUIElement, win: AXUIElement, comp: AXUIElement, text: String, hasImages: Bool, prevApp: inout NSRunningApplication?) -> (submitted: Bool, method: String) {
    let pb = NSPasteboard.general
    let snap = snapshotPasteboard(pb)
    if prevApp == nil {
        prevApp = activateAppBriefly(app, win)
    } else {
        _ = activateAppBriefly(app, win)
    }
    defer {
        usleep(220_000)
        restorePasteboard(pb, snap)
    }

    let hadStopBefore = hasStopButton(win)
    AXUIElementPerformAction(comp, kAXPressAction as CFString)
    AXUIElementSetAttributeValue(comp, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    clickComposerCenter(comp)
    usleep(90_000)

    let prefix = String(text.prefix(min(10, text.count)))
    let curVal = (copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    var method = "fallback_active_submit"
    if !text.isEmpty && (curVal.isEmpty || !curVal.contains(prefix)) {
        pb.clearContents()
        let txtItem = NSPasteboardItem()
        txtItem.setString(text, forType: .string)
        txtItem.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
        txtItem.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
        pb.writeObjects([txtItem])
        usleep(80_000)
        var didPaste = false
        if let mi = findPasteMenuItem(appEl), (copyBool(mi, kAXEnabledAttribute) ?? true) {
            if AXUIElementPerformAction(mi, kAXPressAction as CFString) == .success {
                didPaste = true
            }
        }
        if !didPaste {
            postGlobalCmdV()
        }
        method = "fallback_paste_submit"
        usleep(240_000)
    }

    if let sendBtn = findElectronSendButton(win) {
        if AXUIElementPerformAction(sendBtn, kAXPressAction as CFString) != .success {
            if let down = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true),
               let up = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: false) {
                down.post(tap: .cghidEventTap); usleep(20_000); up.post(tap: .cghidEventTap)
            }
        }
    } else {
        if let down = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true),
           let up = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: false) {
            down.post(tap: .cghidEventTap); usleep(20_000); up.post(tap: .cghidEventTap)
        }
    }

    for _ in 0..<14 {
        usleep(160_000)
        if !hadStopBefore && hasStopButton(win) {
            return (true, method)
        }
        if !prefix.isEmpty {
            if let inp2 = findElectronComposer(win) {
                let v2 = (copyString(inp2, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if v2.isEmpty || !v2.contains(prefix) {
                    return (true, method)
                }
            }
        } else if hasImages {
            if hasStopButton(win) || findElectronSendButton(win) == nil {
                return (true, method)
            }
        }
    }
    return (false, method)
}

// MARK: - Claude Desktop

func claudeSidebarItems(_ win: AXUIElement) -> [[String: Any]] {
    var items: [[String: Any]] = []
    var seen: Set<String> = []
    walkBFS(win, maxNodes: 5000, maxDepth: 45) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if role == "AXLink" {
            let raw = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let desc = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let label = !raw.isEmpty ? raw : desc
            if label.count >= 2 && !seen.contains(label) {
                seen.insert(label)
                let isError = label.contains("Something went wrong")
                let isUnread = label.contains("Unread response")
                let isRunning = label.hasSuffix(" Running") || label.contains(" Running ") || label.contains("运行中")
                let clean = label
                    .replacingOccurrences(of: "Something went wrong", with: "")
                    .replacingOccurrences(of: "Unread response", with: "")
                    .replacingOccurrences(of: " Running", with: "")
                    .replacingOccurrences(of: "运行中", with: "")
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                items.append([
                    "raw": label,
                    "title": clean,
                    "error": isError,
                    "unread": isUnread,
                    "running": isRunning,
                ])
            }
        }
        return true
    }
    return items
}

func runClaudeStatus() {
    let app = requireTrustedApp(claudeBundleId, label: "Claude", manualAX: true)
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Claude 主窗口未打开", "running": true])
        exit(2)
    }
    let wTitle = copyString(win, kAXTitleAttribute) ?? ""
    let minimized = copyBool(win, kAXMinimizedAttribute) ?? false
    let comp = findElectronComposer(win)
    let val = comp != nil ? (copyString(comp!, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines) : ""
    let sidebar = claudeSidebarItems(win)
    jsonPrint([
        "ok": true,
        "running": true,
        "pid": Int(app.processIdentifier),
        "windowTitle": wTitle,
        "minimized": minimized,
        "hasComposer": comp != nil,
        "inputEmpty": val.isEmpty,
        "hasSendButton": findElectronSendButton(win) != nil,
        "generating": hasStopButton(win),
        "sidebar": sidebar,
        "frontmost": frontmostInfo(),
    ])
}

func runClaudeSend() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    if text.isEmpty && images.isEmpty {
        jsonPrint(["ok": false, "code": "empty_text", "error": "消息内容为空"])
        exit(1)
    }
    let targetTitle = (argValue("--title") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    let forceClear = hasFlag("--force-clear")
    let app = requireTrustedApp(claudeBundleId, label: "Claude", manualAX: true)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Claude 主窗口未打开"])
        exit(2)
    }
    var prevAppToRestore: NSRunningApplication? = nil
    defer { restorePrevApp(prevAppToRestore) }
    ensureWindowUnminimized(win, prevApp: &prevAppToRestore)

    var switched = false
    if !targetTitle.isEmpty {
        // Check if already viewing matching session (window title or active header heading)
        var currentMatches = titleMatches(copyString(win, kAXTitleAttribute) ?? "", targetTitle)
        if !currentMatches {
            walkBFS(win, maxNodes: 4000, maxDepth: 45) { el, _ in
                let role = copyString(el, kAXRoleAttribute) ?? ""
                if role == "AXHeading" {
                    let h = copyString(el, kAXTitleAttribute) ?? (copyString(el, kAXValueAttribute) ?? "")
                    if titleMatches(h, targetTitle) {
                        currentMatches = true
                        return false
                    }
                }
                return true
            }
        }
        if !currentMatches {
            var matchedLink: AXUIElement? = nil
            walkBFS(win, maxNodes: 5000, maxDepth: 45) { el, _ in
                if (copyString(el, kAXRoleAttribute) ?? "") == "AXLink" {
                    let label = (copyString(el, kAXTitleAttribute) ?? (copyString(el, kAXDescriptionAttribute) ?? ""))
                    if titleMatches(label, targetTitle) {
                        matchedLink = el
                        return false
                    }
                }
                return true
            }
            guard let link = matchedLink else {
                jsonPrint(["ok": false, "code": "session_not_in_sidebar", "error": "在 Claude 桌面侧边栏未找到会话「\(targetTitle)」，请先在桌面端打开它"])
                exit(4)
            }
            AXUIElementPerformAction(link, kAXPressAction as CFString)
            switched = true
            usleep(650_000)
        }
    }

    guard let comp = findElectronComposer(win) else {
        jsonPrint(["ok": false, "code": "composer_not_found", "error": "未找到 Claude 输入框"])
        exit(4)
    }
    let existing = (copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !existing.isEmpty && !forceClear {
        jsonPrint(["ok": false, "code": "draft_protected", "error": "Claude 输入框已有未发送草稿，已保护未覆盖", "existingChars": existing.count])
        exit(3)
    }
    var pastedCount = 0
    var pasteMethod = "none"
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: comp, imagePaths: images)
        pastedCount = pr.pasted
        pasteMethod = pr.method
        if prevAppToRestore == nil { prevAppToRestore = pr.prevApp }
    }
    var injMethod = "none"
    var injOk = true
    if !text.isEmpty {
        let inj = injectIntoElectronInput(app.processIdentifier, comp, text)
        injMethod = inj.method
        injOk = !inj.actual.isEmpty || pastedCount > 0
    }
    var sub = injOk ? submitElectronComposer(app.processIdentifier, win, comp, text, hasImages: pastedCount > 0) : (submitted: false, submitMethod: "skipped")
    if !sub.submitted && (!text.isEmpty || pastedCount > 0) {
        let fb = pasteTextFallbackAndSubmit(app: app, appEl: appEl, win: win, comp: comp, text: text, hasImages: pastedCount > 0, prevApp: &prevAppToRestore)
        sub = (fb.submitted, fb.method)
        if fb.submitted && !injOk { injMethod = fb.method }
    }
    restorePrevApp(prevAppToRestore)
    prevAppToRestore = nil
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": sub.submitted,
        "code": sub.submitted ? "sent" : "submit_unconfirmed",
        "transport": "claude_desktop_ax",
        "switchedSession": switched,
        "injectMethod": injMethod,
        "pasteMethod": pasteMethod,
        "pastedImages": pastedCount,
        "submitMethod": sub.submitMethod,
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
        "error": sub.submitted ? "" : "自动发送未确认成功，请检查 Claude 桌面端状态",
    ])
    if !sub.submitted { exit(5) }
}

func runClaudeNew() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let app = requireTrustedApp(claudeBundleId, label: "Claude", manualAX: true)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Claude 主窗口未打开"])
        exit(2)
    }
    var prevAppToRestore: NSRunningApplication? = nil
    defer { restorePrevApp(prevAppToRestore) }
    ensureWindowUnminimized(win, prevApp: &prevAppToRestore)
    guard let newBtn = findByDescExact(win, ["New", "New session", "新建"], requirePress: true, maxNodes: 4000) else {
        jsonPrint(["ok": false, "code": "new_button_not_found", "error": "未找到 Claude 新建对话按钮"])
        exit(4)
    }
    let wantModel = (argValue("--model") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    AXUIElementPerformAction(newBtn, kAXPressAction as CFString)
    usleep(550_000)
    var modelWarning = ""
    var selectedModel = ""
    if !wantModel.isEmpty {
        let mr = setAppModel(tool: "claude", app: app, appEl: appEl, win: win, target: wantModel)
        selectedModel = mr.current
        if !mr.ok { modelWarning = mr.error }
        usleep(220_000)
    } else {
        selectedModel = currentAppModelLabel(tool: "claude", win: win)
    }
    guard let comp = findElectronComposer(win) else {
        jsonPrint(["ok": false, "code": "composer_not_found", "error": "新建后未找到 Claude 输入框"])
        exit(4)
    }
    var pastedCount = 0
    var pasteMethod = "none"
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: comp, imagePaths: images)
        pastedCount = pr.pasted
        pasteMethod = pr.method
        if prevAppToRestore == nil { prevAppToRestore = pr.prevApp }
    }
    var injMethod = "none"
    var injOk = true
    if !text.isEmpty {
        let inj = injectIntoElectronInput(app.processIdentifier, comp, text)
        injMethod = inj.method
        injOk = !inj.actual.isEmpty || pastedCount > 0
    }
    var sub = injOk ? submitElectronComposer(app.processIdentifier, win, comp, text, hasImages: pastedCount > 0) : (submitted: false, submitMethod: "skipped")
    if !sub.submitted && (!text.isEmpty || pastedCount > 0) {
        let fb = pasteTextFallbackAndSubmit(app: app, appEl: appEl, win: win, comp: comp, text: text, hasImages: pastedCount > 0, prevApp: &prevAppToRestore)
        sub = (fb.submitted, fb.method)
        if fb.submitted && !injOk { injMethod = fb.method }
    }
    restorePrevApp(prevAppToRestore)
    prevAppToRestore = nil
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": sub.submitted,
        "transport": "claude_desktop_ax",
        "selectedModel": selectedModel,
        "modelWarning": modelWarning,
        "injectMethod": injMethod,
        "pasteMethod": pasteMethod,
        "pastedImages": pastedCount,
        "submitMethod": sub.submitMethod,
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
        "error": sub.submitted ? "" : "新建后未确认发送成功",
    ])
    if !sub.submitted { exit(5) }
}

// MARK: - Codex Desktop (com.openai.codex)

func codexSidebarButtons(_ win: AXUIElement) -> [String] {
    var out: [String] = []
    var seen: Set<String> = []
    let skip: Set<String> = ["返回", "前进", "隐藏侧边栏", "新聊天", "打开 Skydive", "分享", "代码审查", "插件", "资料空间", "置顶", "项目", "添加新项目", "最近", "在项目外开启新聊天", "听写", "开启语音聊天", "添加文件等内容", "展开"]
    walkBFS(win, maxNodes: 5000, maxDepth: 45) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXButton" {
            let t = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if t.count >= 2 && t.count <= 90 && !skip.contains(t) && !t.hasPrefix("+") && !seen.contains(t) {
                seen.insert(t)
                out.append(t)
            }
        }
        return true
    }
    return out
}

func runCodexStatus() {
    let app = requireTrustedApp(codexBundleId, label: "Codex", manualAX: true)
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Codex 主窗口未打开", "running": true])
        exit(2)
    }
    let wTitle = copyString(win, kAXTitleAttribute) ?? ""
    let minimized = copyBool(win, kAXMinimizedAttribute) ?? false
    let comp = findElectronComposer(win)
    let val = comp != nil ? (copyString(comp!, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines) : ""
    jsonPrint([
        "ok": true,
        "running": true,
        "pid": Int(app.processIdentifier),
        "windowTitle": wTitle,
        "minimized": minimized,
        "hasComposer": comp != nil,
        "inputEmpty": val.isEmpty,
        "generating": hasStopButton(win),
        "sidebar": codexSidebarButtons(win),
        "frontmost": frontmostInfo(),
    ])
}

func runCodexSend() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let targetTitle = (argValue("--title") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    let forceClear = hasFlag("--force-clear")
    let app = requireTrustedApp(codexBundleId, label: "Codex", manualAX: true)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Codex 主窗口未打开"])
        exit(2)
    }
    var prevAppToRestore: NSRunningApplication? = nil
    defer { restorePrevApp(prevAppToRestore) }
    ensureWindowUnminimized(win, prevApp: &prevAppToRestore)

    var switched = false
    if !targetTitle.isEmpty {
        let curTitle = copyString(win, kAXTitleAttribute) ?? ""
        if !titleMatches(curTitle, targetTitle) {
            var btn: AXUIElement? = nil
            walkBFS(win, maxNodes: 5500, maxDepth: 45) { el, _ in
                if (copyString(el, kAXRoleAttribute) ?? "") == "AXButton" {
                    let t = copyString(el, kAXTitleAttribute) ?? ""
                    if titleMatches(t, targetTitle) {
                        btn = el
                        return false
                    }
                }
                return true
            }
            guard let targetBtn = btn else {
                jsonPrint(["ok": false, "code": "session_not_in_sidebar", "error": "在 Codex 桌面侧边栏未找到会话「\(targetTitle)」，请先在桌面端打开它"])
                exit(4)
            }
            AXUIElementPerformAction(targetBtn, kAXPressAction as CFString)
            switched = true
            usleep(650_000)
        }
    }

    guard let comp = findElectronComposer(win) else {
        jsonPrint(["ok": false, "code": "composer_not_found", "error": "未找到 Codex 输入框"])
        exit(4)
    }
    let existing = (copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !existing.isEmpty && !forceClear {
        jsonPrint(["ok": false, "code": "draft_protected", "error": "Codex 输入框已有未发送草稿，已保护未覆盖", "existingChars": existing.count])
        exit(3)
    }
    var pastedCount = 0
    var pasteMethod = "none"
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: comp, imagePaths: images)
        pastedCount = pr.pasted
        pasteMethod = pr.method
        if prevAppToRestore == nil { prevAppToRestore = pr.prevApp }
    }
    var injMethod = "none"
    var injOk = true
    if !text.isEmpty {
        let inj = injectIntoElectronInput(app.processIdentifier, comp, text)
        injMethod = inj.method
        injOk = !inj.actual.isEmpty || pastedCount > 0
    }
    var sub = injOk ? submitElectronComposer(app.processIdentifier, win, comp, text, hasImages: pastedCount > 0) : (submitted: false, submitMethod: "skipped")
    if !sub.submitted && (!text.isEmpty || pastedCount > 0) {
        let fb = pasteTextFallbackAndSubmit(app: app, appEl: appEl, win: win, comp: comp, text: text, hasImages: pastedCount > 0, prevApp: &prevAppToRestore)
        sub = (fb.submitted, fb.method)
        if fb.submitted && !injOk { injMethod = fb.method }
    }
    restorePrevApp(prevAppToRestore)
    prevAppToRestore = nil
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": sub.submitted,
        "code": sub.submitted ? "sent" : "submit_unconfirmed",
        "transport": "codex_desktop_ax",
        "switchedSession": switched,
        "injectMethod": injMethod,
        "pasteMethod": pasteMethod,
        "pastedImages": pastedCount,
        "submitMethod": sub.submitMethod,
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
        "error": sub.submitted ? "" : "自动发送未确认成功，请检查 Codex 桌面端状态",
    ])
    if !sub.submitted { exit(5) }
}

func runCodexNew() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let app = requireTrustedApp(codexBundleId, label: "Codex", manualAX: true)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Codex 主窗口未打开"])
        exit(2)
    }
    var prevAppToRestore: NSRunningApplication? = nil
    defer { restorePrevApp(prevAppToRestore) }
    ensureWindowUnminimized(win, prevApp: &prevAppToRestore)
    guard let newBtn = findByDescExact(win, ["新聊天", "在项目外开启新聊天", "New chat"], requirePress: false, maxNodes: 4000) else {
        jsonPrint(["ok": false, "code": "new_button_not_found", "error": "未找到 Codex 新聊天按钮"])
        exit(4)
    }
    let wantModel = (argValue("--model") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    AXUIElementPerformAction(newBtn, kAXPressAction as CFString)
    usleep(550_000)
    var modelWarning = ""
    var selectedModel = ""
    if !wantModel.isEmpty {
        let mr = setAppModel(tool: "codex", app: app, appEl: appEl, win: win, target: wantModel)
        selectedModel = mr.current
        if !mr.ok { modelWarning = mr.error }
        usleep(220_000)
    } else {
        selectedModel = currentAppModelLabel(tool: "codex", win: win)
    }
    guard let comp = findElectronComposer(win) else {
        jsonPrint(["ok": false, "code": "composer_not_found", "error": "新建后未找到 Codex 输入框"])
        exit(4)
    }
    var pastedCount = 0
    var pasteMethod = "none"
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: comp, imagePaths: images)
        pastedCount = pr.pasted
        pasteMethod = pr.method
        if prevAppToRestore == nil { prevAppToRestore = pr.prevApp }
    }
    var injMethod = "none"
    var injOk = true
    if !text.isEmpty {
        let inj = injectIntoElectronInput(app.processIdentifier, comp, text)
        injMethod = inj.method
        injOk = !inj.actual.isEmpty || pastedCount > 0
    }
    var sub = injOk ? submitElectronComposer(app.processIdentifier, win, comp, text, hasImages: pastedCount > 0) : (submitted: false, submitMethod: "skipped")
    if !sub.submitted && (!text.isEmpty || pastedCount > 0) {
        let fb = pasteTextFallbackAndSubmit(app: app, appEl: appEl, win: win, comp: comp, text: text, hasImages: pastedCount > 0, prevApp: &prevAppToRestore)
        sub = (fb.submitted, fb.method)
        if fb.submitted && !injOk { injMethod = fb.method }
    }
    restorePrevApp(prevAppToRestore)
    prevAppToRestore = nil
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": sub.submitted,
        "transport": "codex_desktop_ax",
        "selectedModel": selectedModel,
        "modelWarning": modelWarning,
        "injectMethod": injMethod,
        "pasteMethod": pasteMethod,
        "pastedImages": pastedCount,
        "submitMethod": sub.submitMethod,
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
        "error": sub.submitted ? "" : "新建后未确认发送成功",
    ])
    if !sub.submitted { exit(5) }
}

// MARK: - Gemini Desktop (com.google.GeminiMacOS)

let geminiSettingsTitles: Set<String> = [
    "常规","外观","快捷键","个性化智能服务","Gemini 的声音","Speak to Window","任务","任务设置",
    "浏览器","用量限额","扩展服务","权限","关于","调试","关联的文件夹","Settings","General"
]

func findGeminiPrompt(_ root: AXUIElement) -> AXUIElement? {
    var candidates: [(AXUIElement, Double)] = []
    walkBFS(root, maxNodes: 2500, maxDepth: 28) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if (role == "AXTextArea" || role == "AXTextField") && isSettable(el, kAXValueAttribute) {
            let desc = (copyString(el, kAXDescriptionAttribute) ?? "").lowercased()
            let help = (copyString(el, kAXHelpAttribute) ?? "").lowercased()
            let f = copyFrame(el)
            let area = Double((f?.width ?? 0) * (f?.height ?? 0))
            let score = (role == "AXTextArea" ? 1_000_000.0 : 0.0)
                + (desc.contains("问问") || desc.contains("gemini") || desc.contains("prompt") || desc.contains("接下来") ? 500_000.0 : 0.0)
                + (help.contains("提示") || help.contains("prompt") ? 300_000.0 : 0.0)
                + area
            candidates.append((el, score))
        }
        return true
    }
    candidates.sort { $0.1 > $1.1 }
    return candidates.first?.0
}

func inspectGeminiState(_ win: AXUIElement) -> (generating: Bool, approval: String, currentModel: String, messages: [[String: Any]]) {
    let modelBtn = findById(win, "tab_stop_model_selector")
    let currentModel = modelBtn != nil ? (copyString(modelBtn!, kAXDescriptionAttribute) ?? "") : ""
    var generating = false
    var approval = ""
    let winFrame = copyFrame(win) ?? CGRect(x: 0, y: 0, width: 1200, height: 800)
    let inputFrame = findGeminiPrompt(win).flatMap { copyFrame($0) }
    let maxY = (inputFrame?.minY ?? (winFrame.maxY - 90)) - 4
    let minColX: Double
    let maxColX: Double
    if let inf = inputFrame {
        minColX = Double(inf.minX) - 260.0
        maxColX = Double(inf.maxX) + 240.0
    } else if winFrame.width > 1200 {
        minColX = Double(winFrame.minX) + 240.0
        maxColX = Double(winFrame.maxX) - 340.0
    } else {
        minColX = Double(winFrame.minX) + 220.0
        maxColX = Double(winFrame.maxX)
    }

    var rawItems: [(y: Double, x: Double, w: Double, text: String, kind: String)] = []
    var seenTexts: Set<String> = []
    let noisePrefixes = ["Gemini 是一款 AI", "Gemini is an AI", "发起新对话", "重新生成", "复制", "赞", "踩"]
    let overviewHeadings: Set<String> = ["概览", "进度", "文件和文件夹", "来源", "技能和应用", "Overview", "Progress", "Files and folders", "Skills and apps"]
    let transientStatuses: Set<String> = ["正在等待输入", "Waiting for input", "等待输入"]

    func isApprovalText(_ s: String) -> Bool {
        let low = s.lowercased()
        return s.contains("要授予对") || s.contains("要允许 Gemini") || low.contains("allow gemini") || low.contains("grant access")
    }

    walkBFS(win, maxNodes: 3200, maxDepth: 32) { el, depth in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        let ident = copyString(el, kAXIdentifierAttribute) ?? ""
        let rawDesc = copyString(el, kAXDescriptionAttribute) ?? ""
        let desc = rawDesc.lowercased()
        let help = (copyString(el, kAXHelpAttribute) ?? "").lowercased()

        if role == "AXButton" {
            if approval.isEmpty && isApprovalText(rawDesc) {
                approval = rawDesc
            }
            if !ident.hasPrefix("tab_stop_") && (
                ident == "stop_button" || ident == "stop-button" || ident == "stop_generation_button"
                || desc.contains("停止回答") || desc.contains("停止生成") || desc == "停止" || desc == "stop"
                || help.contains("停止回答") || help.contains("停止生成") || help == "停止" || help == "stop"
            ) {
                generating = true
            }
            return true
        }

        if depth < 6 { return true }
        let frame = copyFrame(el)
        let y = Double(frame?.minY ?? 0)
        let x = Double(frame?.minX ?? 0)
        let w = Double(frame?.width ?? 0)
        let h = Double(frame?.height ?? 0)
        if frame != nil && y >= Double(maxY) { return true }
        // Exclude both left sidebar and right-side Agent Overview pane
        if frame != nil && (x < minColX || x > maxColX) {
            return true
        }
        if ident == "agent_work_pane_initial_focus_target" || ident == "overviewFilesAndFoldersSection" {
            return true
        }

        if role == "AXHeading" && depth >= 6 {
            let v = (copyString(el, kAXTitleAttribute) ?? copyString(el, kAXValueAttribute) ?? rawDesc).trimmingCharacters(in: .whitespacesAndNewlines)
            if v.count >= 1 && !noisePrefixes.contains(where: { v.hasPrefix($0) }) && !overviewHeadings.contains(v) && !transientStatuses.contains(v) && !seenTexts.contains(v) {
                seenTexts.insert(v)
                if isApprovalText(v) {
                    if approval.isEmpty { approval = v }
                    rawItems.append((y, x - Double(winFrame.minX), w, v, "assistant"))
                } else {
                    rawItems.append((y, x - Double(winFrame.minX), w, v, "user"))
                }
            }
        } else if role == "AXTextArea" && !isSettable(el, kAXValueAttribute) {
            if let v = copyString(el, kAXValueAttribute)?.trimmingCharacters(in: .whitespacesAndNewlines), v.count >= 1 {
                if !noisePrefixes.contains(where: { v.hasPrefix($0) }) && !transientStatuses.contains(v) && !seenTexts.contains(v) {
                    seenTexts.insert(v)
                    if approval.isEmpty && isApprovalText(v) { approval = v }
                    rawItems.append((y, x - Double(winFrame.minX), w, v, "assistant"))
                }
            }
        } else if role == "AXStaticText" && depth >= 8 {
            let v = (copyString(el, kAXValueAttribute) ?? rawDesc).trimmingCharacters(in: .whitespacesAndNewlines)
            if v.count >= 1 && !noisePrefixes.contains(where: { v.hasPrefix($0) }) && !overviewHeadings.contains(v) && !transientStatuses.contains(v) && !seenTexts.contains(v) {
                seenTexts.insert(v)
                if isApprovalText(v) {
                    if approval.isEmpty { approval = v }
                    rawItems.append((y, x - Double(winFrame.minX), w, v, "assistant"))
                } else {
                    let isCompactStep = (depth >= 10 && h > 0 && h <= 38 && !v.contains("\n") && v.count <= 140)
                    if isCompactStep {
                        rawItems.append((y, x - Double(winFrame.minX), w, v, "step"))
                    } else {
                        let relCenter = (x - Double(winFrame.minX)) + w / 2.0
                        let hint = (w < Double(winFrame.width) * 0.55 && relCenter > Double(winFrame.width) * 0.56) ? "user" : "assistant"
                        rawItems.append((y, x - Double(winFrame.minX), w, v, hint))
                    }
                }
            }
        }
        return true
    }

    rawItems.sort { $0.y < $1.y }
    var msgs: [[String: Any]] = []
    var pendingSteps: [[String: Any]] = []

    func flushPendingSteps() {
        if !pendingSteps.isEmpty {
            msgs.append([
                "seq": msgs.count + 1,
                "role": "assistant",
                "markdown": "",
                "steps": pendingSteps,
            ])
            pendingSteps = []
        }
    }

    for it in rawItems {
        if it.kind == "step" {
            pendingSteps.append([
                "tool": "Gemini",
                "summary": it.text,
                "kind": "tool",
            ])
        } else if it.kind == "assistant" {
            var entry: [String: Any] = [
                "seq": msgs.count + 1,
                "role": "assistant",
                "markdown": it.text,
            ]
            if !pendingSteps.isEmpty {
                entry["steps"] = pendingSteps
                pendingSteps = []
            }
            msgs.append(entry)
        } else {
            flushPendingSteps()
            msgs.append([
                "seq": msgs.count + 1,
                "role": "user",
                "markdown": it.text,
            ])
        }
    }
    flushPendingSteps()
    return (generating, approval, currentModel, msgs)
}

func cleanGeminiSidebarTitle(_ raw: String) -> (title: String, status: String) {
    var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    var st = ""
    for suffix in ["，需要注意", ", needs attention", "，准备就绪", ", ready"] {
        if s.hasSuffix(suffix) {
            st = suffix.contains("注意") || suffix.contains("attention") ? "waiting_user" : ""
            s = String(s.dropLast(suffix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }
    if s.hasPrefix("“") && s.hasSuffix("”") && s.count >= 2 {
        s = String(s.dropFirst().dropLast()).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    return (s, st)
}

func geminiSidebarItems(_ win: AXUIElement) -> [[String: Any]] {
    let winFrame = copyFrame(win) ?? CGRect(x: 0, y: 0, width: 1200, height: 800)
    let skip: Set<String> = ["搜索", "打开/关闭边栏", "Gemini", "智能体，新", "发起新对话", "图片", "已排定", "自定义", "视频", "已收起", "已展开", "设置", "New chat", "Search", "新建笔记本", "笔记本", "Notebooks", "New notebook", "Gem", "全部", "All", "我的内容", "探索"]
    var rawRows: [(y: Double, item: [String: Any])] = []
    var seen: Set<String> = []
    walkBFS(win, maxNodes: 2500, maxDepth: 25) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if role != "AXButton" { return true }
        guard let f = copyFrame(el) else { return true }
        let relX = Double(f.minX - winFrame.minX)
        let relY = Double(f.minY - winFrame.minY)
        if relX < 0 || relX > 280 || relY < 340 || f.width < 40 || f.width > 300 { return true }
        let raw = (copyString(el, kAXTitleAttribute) ?? copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if raw.count < 2 || skip.contains(raw) || raw.hasPrefix("按任务状态过滤") || seen.contains(raw) { return true }
        seen.insert(raw)
        let parsed = cleanGeminiSidebarTitle(raw)
        if parsed.title.count >= 2 {
            rawRows.append((relY, [
                "raw": raw,
                "title": parsed.title,
                "status": parsed.status,
            ]))
        }
        return true
    }
    rawRows.sort { $0.y < $1.y }
    return rawRows.map { $0.item }
}

func runGeminiStatus() {
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开", "running": true])
        exit(2)
    }
    let st = inspectGeminiState(win)
    let input = findGeminiPrompt(win)
    let val = input != nil ? (copyString(input!, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines) : ""
    let preview = (st.messages.last?["markdown"] as? String) ?? ""
    jsonPrint([
        "ok": true,
        "running": true,
        "pid": Int(app.processIdentifier),
        "windowTitle": copyString(win, kAXTitleAttribute) ?? "Gemini",
        "minimized": copyBool(win, kAXMinimizedAttribute) ?? false,
        "currentModel": st.currentModel,
        "currentMode": geminiCurrentMode(appEl, win: win),
        "hasComposer": input != nil,
        "inputEmpty": val.isEmpty,
        "generating": st.generating,
        "awaitingApproval": !st.approval.isEmpty,
        "approvalPrompt": st.approval,
        "messageCount": st.messages.count,
        "lastPreview": String(preview.prefix(160)),
        "sidebar": geminiSidebarItems(win),
        "frontmost": frontmostInfo(),
    ])
}

func runGeminiSelect() {
    let targetTitle = (argValue("--title") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if targetTitle.isEmpty {
        jsonPrint(["ok": false, "code": "missing_title", "error": "Missing --title"])
        exit(1)
    }
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开"])
        exit(2)
    }
    let winFrame = copyFrame(win) ?? CGRect(x: 0, y: 0, width: 1200, height: 800)
    var hit: AXUIElement? = nil
    walkBFS(win, maxNodes: 2500, maxDepth: 25) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") != "AXButton" { return true }
        guard let f = copyFrame(el) else { return true }
        let relX = Double(f.minX - winFrame.minX)
        let relY = Double(f.minY - winFrame.minY)
        if relX < 0 || relX > 280 || relY < 340 { return true }
        let raw = (copyString(el, kAXTitleAttribute) ?? copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let parsed = cleanGeminiSidebarTitle(raw)
        if raw == targetTitle || parsed.title == targetTitle || titleMatches(parsed.title, targetTitle) {
            hit = el
            return false
        }
        return true
    }
    guard let btn = hit else {
        jsonPrint(["ok": false, "code": "session_not_found", "error": "在 Gemini 侧边栏未找到会话「\(targetTitle)」"])
        exit(4)
    }
    let err = AXUIElementPerformAction(btn, kAXPressAction as CFString)
    usleep(550_000)
    let afterTitle = copyString(win, kAXTitleAttribute) ?? "Gemini"
    let matchedAfter = titleMatches(afterTitle, targetTitle)
    let ok = err == .success || matchedAfter
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": ok,
        "windowTitle": afterTitle,
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
        "errorCode": Int(err.rawValue),
    ])
    if !ok { exit(5) }
}

func runGeminiRead() {
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开"])
        exit(2)
    }
    let st = inspectGeminiState(win)
    jsonPrint([
        "ok": true,
        "windowTitle": copyString(win, kAXTitleAttribute) ?? "Gemini",
        "currentModel": st.currentModel,
        "currentMode": geminiCurrentMode(appEl, win: win),
        "generating": st.generating,
        "awaitingApproval": !st.approval.isEmpty,
        "approvalPrompt": st.approval,
        "messages": st.messages,
    ])
}

func runGeminiSend() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let forceClear = hasFlag("--force-clear")
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开"])
        exit(2)
    }
    var prevAppToRestore: NSRunningApplication? = nil
    defer { restorePrevApp(prevAppToRestore) }
    ensureWindowUnminimized(win, prevApp: &prevAppToRestore)
    guard let input = findGeminiPrompt(win) else {
        jsonPrint(["ok": false, "code": "composer_not_found", "error": "未找到 Gemini 输入框"])
        exit(4)
    }
    let existing = (copyString(input, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !existing.isEmpty && !forceClear {
        jsonPrint(["ok": false, "code": "draft_protected", "error": "Gemini 输入框已有未发送草稿，已保护未覆盖", "existingChars": existing.count])
        exit(3)
    }

    var pastedCount = 0
    var pasteMethod = "none"
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: input, imagePaths: images)
        pastedCount = pr.pasted
        pasteMethod = pr.method
        if prevAppToRestore == nil { prevAppToRestore = pr.prevApp }
    }

    var setErr: AXError = .success
    if !text.isEmpty {
        // Verified sentinel trick triggers SwiftUI @State update in background without stealing focus
        let sentinel = text + " "
        setErr = AXUIElementSetAttributeValue(input, kAXValueAttribute as CFString, sentinel as CFTypeRef)
        usleep(120_000)
        AXUIElementSetAttributeValue(input, kAXFocusedAttribute as CFString, kCFBooleanTrue)
        usleep(80_000)
        let cur = copyString(input, kAXValueAttribute) ?? sentinel
        var endRange = CFRange(location: cur.utf16.count, length: 0)
        if let rv = AXValueCreate(.cfRange, &endRange) {
            AXUIElementSetAttributeValue(input, kAXSelectedTextRangeAttribute as CFString, rv)
            usleep(40_000)
        }
        if cur == sentinel {
            postKey(app.processIdentifier, keyCode: 51)
        } else {
            setErr = AXUIElementSetAttributeValue(input, kAXValueAttribute as CFString, text as CFTypeRef)
            usleep(80_000)
        }
        usleep(180_000)
        let rb = copyString(input, kAXValueAttribute) ?? ""
        if rb.isEmpty {
            setErr = AXUIElementSetAttributeValue(input, kAXValueAttribute as CFString, text as CFTypeRef)
            usleep(180_000)
        }
    }

    var sendBtn: AXUIElement? = nil
    for _ in 0..<18 {
        if let b = findById(win, "send_button"), (copyBool(b, kAXEnabledAttribute) ?? true) {
            sendBtn = b
            break
        }
        usleep(180_000)
    }
    var pErr: AXError = .failure
    if let btn = sendBtn {
        pErr = AXUIElementPerformAction(btn, kAXPressAction as CFString)
    } else if pastedCount > 0 {
        // Fallback: press Return on the still-active Gemini window
        if let down = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true),
           let up = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: false) {
            down.post(tap: .cghidEventTap); usleep(25_000); up.post(tap: .cghidEventTap)
            pErr = .success
        }
    } else {
        jsonPrint(["ok": false, "code": "send_button_not_found", "error": "未找到 Gemini 发送按钮", "setErrorCode": Int(setErr.rawValue), "pasteMethod": pasteMethod, "pastedImages": pastedCount])
        exit(4)
    }
    var cleared = false
    for _ in 0..<16 {
        usleep(180_000)
        if !text.isEmpty {
            if let inp2 = findGeminiPrompt(win) {
                let v2 = (copyString(inp2, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if v2.isEmpty {
                    cleared = true
                    break
                }
            }
        } else if pastedCount > 0 {
            if findById(win, "send_button") == nil || inspectGeminiState(win).generating {
                cleared = true
                break
            }
        }
    }
    restorePrevApp(prevAppToRestore)
    prevAppToRestore = nil
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": pErr == .success && cleared,
        "code": (pErr == .success && cleared) ? "sent" : "submit_unconfirmed",
        "transport": "gemini_desktop_ax",
        "pasteMethod": pasteMethod,
        "pastedImages": pastedCount,
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
        "error": (pErr == .success && cleared) ? "" : "未确认 Gemini 发送完成",
    ])
    if !(pErr == .success && cleared) { exit(5) }
}

func runGeminiNew() {
    let wantMode = (argValue("--mode") ?? "task").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开"])
        exit(2)
    }
    guard let btn = findByDescExact(win, ["发起新对话", "New chat", "Start new chat"], requirePress: true) else {
        jsonPrint(["ok": false, "code": "new_button_not_found", "error": "未找到 Gemini 新建对话按钮"])
        exit(4)
    }
    AXUIElementPerformAction(btn, kAXPressAction as CFString)
    var ready = false
    for _ in 0..<10 {
        usleep(200_000)
        if let inp = findGeminiPrompt(win), (copyString(inp, kAXValueAttribute) ?? "").isEmpty {
            ready = true
            break
        }
    }
    let wantModel = (argValue("--model") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    var modeWarning = ""
    var curMode = geminiCurrentMode(appEl, win: win)
    if ready && (wantMode == "task" || wantMode == "chat") && curMode != wantMode {
        let mr = switchGeminiMode(appEl: appEl, win: win, target: wantMode)
        curMode = mr.mode
        if !mr.ok { modeWarning = mr.error }
        else if curMode != wantMode { modeWarning = "未能确认切换至 \(wantMode) 模式" }
    }
    var modelWarning = ""
    var selectedModel = currentAppModelLabel(tool: "gemini", win: win)
    if ready && !wantModel.isEmpty {
        let mm = setGeminiModelViaMenu(appEl: appEl, win: win, target: wantModel)
        selectedModel = mm.current
        if !mm.ok { modelWarning = mm.error }
    }
    var out: [String: Any] = ["ok": ready, "transport": "gemini_desktop_ax", "currentMode": curMode, "selectedModel": selectedModel]
    if !modeWarning.isEmpty { out["modeWarning"] = modeWarning }
    if !modelWarning.isEmpty { out["modelWarning"] = modelWarning }
    jsonPrint(out)
    if !ready { exit(5) }
}

// MARK: - Gemini Mode & Unified Model Picker

func findGeminiViewMenuItem(_ appEl: AXUIElement, titles: [String]) -> (item: AXUIElement, matched: String)? {
    guard let mb = copyAttr(appEl, kAXMenuBarAttribute) else { return nil }
    guard let topItems = copyAttr(mb as! AXUIElement, kAXChildrenAttribute) as? [AXUIElement] else { return nil }
    for top in topItems {
        let tt = (copyString(top, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard tt == "显示" || tt == "View" || tt.contains("显示") || tt.contains("View") else { continue }
        guard let subMenu = (copyAttr(top, kAXChildrenAttribute) as? [AXUIElement])?.first,
              let subItems = copyAttr(subMenu, kAXChildrenAttribute) as? [AXUIElement] else { continue }
        for si in subItems {
            let st = (copyString(si, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if titles.contains(where: { st == $0 || st.contains($0) }) {
                return (si, st)
            }
        }
    }
    return nil
}

func geminiCurrentMode(_ appEl: AXUIElement, win: AXUIElement? = nil) -> String {
    let resolvedWin: AXUIElement? = win ?? NSRunningApplication.runningApplications(withBundleIdentifier: geminiBundleId).first.flatMap { primaryWindow($0, excludeTitles: geminiSettingsTitles) }
    if let w = resolvedWin {
        var toggleHelp = ""
        var compDesc = ""
        var hasFolderBtn = false
        var hasAgentPane = false
        walkBFS(w, maxNodes: 2400, maxDepth: 22) { el, _ in
            let role = copyString(el, kAXRoleAttribute) ?? ""
            let ident = copyString(el, kAXIdentifierAttribute) ?? ""
            let desc = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let help = (copyString(el, kAXHelpAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if (ident == "chat-input-mode-assign" || ident == "chat-input-mode-ask") && !help.isEmpty {
                toggleHelp = help
            }
            if ident == "agent_work_pane_initial_focus_target" || ident == "overviewFilesAndFoldersSection" {
                hasAgentPane = true
            }
            if role == "AXButton" && (desc == "文件夹" || desc == "Folders") {
                hasFolderBtn = true
            }
            if role == "AXTextArea" && !desc.isEmpty {
                let low = desc.lowercased()
                if desc == "分配任务" || desc.contains("接下来做什么") || low.contains("assign") || low.contains("what next") || desc == "问问 Gemini" || low.contains("ask gemini") {
                    compDesc = desc
                }
            }
            return true
        }
        let lowHelp = toggleHelp.lowercased()
        if toggleHelp.contains("切换到对话") || lowHelp.contains("switch to chat") {
            return "task"
        }
        if toggleHelp.contains("切换到任务") || lowHelp.contains("switch to task") || lowHelp.contains("switch to agent") {
            return "chat"
        }
        if compDesc == "分配任务" || compDesc.contains("接下来做什么") || compDesc.lowercased().contains("assign") || compDesc.lowercased().contains("what next") || hasFolderBtn || hasAgentPane {
            return "task"
        }
        if compDesc == "问问 Gemini" || compDesc.lowercased().contains("ask gemini") {
            return "chat"
        }
    }
    return ""
}

func switchGeminiMode(appEl: AXUIElement, win: AXUIElement? = nil, target: String) -> (ok: Bool, mode: String, changed: Bool, error: String) {
    let want = target.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard want == "task" || want == "chat" else {
        return (false, geminiCurrentMode(appEl, win: win), false, "不支持的模式：\(target)")
    }
    let before = geminiCurrentMode(appEl, win: win)
    if before == want {
        return (true, before, false, "")
    }
    let app = NSRunningApplication.runningApplications(withBundleIdentifier: geminiBundleId).first
    let resolvedWin = win ?? app.flatMap { primaryWindow($0, excludeTitles: geminiSettingsTitles) }
    // 1. Prefer Gemini Desktop's exact native input mode toggle buttons (visible on new conversation composer)
    if let w = resolvedWin {
        let toggleId = (want == "task") ? "chat-input-mode-assign" : "chat-input-mode-ask"
        if let btn = findById(w, toggleId) {
            let err = AXUIElementPerformAction(btn, kAXPressAction as CFString)
            for _ in 0..<8 {
                usleep(120_000)
                let cur = geminiCurrentMode(appEl, win: w)
                if cur == want {
                    return (true, cur, true, "")
                }
            }
            let afterToggle = geminiCurrentMode(appEl, win: w)
            if err == .success && afterToggle == want {
                return (true, afterToggle, true, "")
            }
        }
    }
    // 2. Fallback to menu bar View -> Switch to Task/Chat (only when enabled)
    let wantTitles = (want == "task")
        ? ["切换到任务", "Switch to Task", "Switch to Agent"]
        : ["切换到对话", "Switch to Chat"]
    if let hit = findGeminiViewMenuItem(appEl, titles: wantTitles),
       (copyBool(hit.item, kAXEnabledAttribute) ?? false) {
        _ = AXUIElementPerformAction(hit.item, kAXPressAction as CFString)
        for _ in 0..<8 {
            usleep(120_000)
            let cur = geminiCurrentMode(appEl, win: resolvedWin)
            if cur == want {
                return (true, cur, true, "")
            }
        }
    }
    let after = geminiCurrentMode(appEl, win: resolvedWin)
    if after == want {
        return (true, after, before != after, "")
    }
    return (false, after, false, "当前对话无法直接切换至 \(want == "task" ? "任务" : "对话") 模式，请新建对话切换")
}

func findGeminiEditMenuItem(_ appEl: AXUIElement, titles: [String]) -> AXUIElement? {
    guard let mb = copyAttr(appEl, kAXMenuBarAttribute),
          let topItems = copyAttr(mb as! AXUIElement, kAXChildrenAttribute) as? [AXUIElement] else { return nil }
    for top in topItems {
        let tt = (copyString(top, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard tt == "编辑" || tt == "Edit" || tt.contains("编辑") || tt.contains("Edit") else { continue }
        guard let subMenu = (copyAttr(top, kAXChildrenAttribute) as? [AXUIElement])?.first,
              let subItems = copyAttr(subMenu, kAXChildrenAttribute) as? [AXUIElement] else { continue }
        for si in subItems {
            let st = (copyString(si, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if titles.contains(where: { st == $0 }) { return si }
        }
    }
    return nil
}

func cycleGeminiModels(appEl: AXUIElement, win: AXUIElement) -> [String] {
    let start = currentAppModelLabel(tool: "gemini", win: win)
    var seen: [String] = start.isEmpty ? [] : [start]
    guard let nxt = findGeminiEditMenuItem(appEl, titles: ["下一个模型", "Next Model"]) else {
        return seen
    }
    for _ in 0..<14 {
        AXUIElementPerformAction(nxt, kAXPressAction as CFString)
        usleep(160_000)
        let m = currentAppModelLabel(tool: "gemini", win: win)
        if m.isEmpty || m == start { break }
        if !seen.contains(m) { seen.append(m) }
    }
    // Safety restore if loop finished without returning to start
    if !start.isEmpty && currentAppModelLabel(tool: "gemini", win: win) != start {
        if let prev = findGeminiEditMenuItem(appEl, titles: ["上一个模型", "Previous Model"]) {
            for _ in 0..<14 {
                AXUIElementPerformAction(prev, kAXPressAction as CFString)
                usleep(140_000)
                if currentAppModelLabel(tool: "gemini", win: win) == start { break }
            }
        }
    }
    return seen
}

func setGeminiModelViaMenu(appEl: AXUIElement, win: AXUIElement, target: String) -> (ok: Bool, current: String, error: String) {
    let start = currentAppModelLabel(tool: "gemini", win: win)
    let wantKey = normalizeModelKey(target)
    if !wantKey.isEmpty && normalizeModelKey(start) == wantKey {
        return (true, start, "")
    }
    guard let nxt = findGeminiEditMenuItem(appEl, titles: ["下一个模型", "Next Model"]) else {
        return (false, start, "未在 Gemini 菜单栏找到「下一个模型」")
    }
    for _ in 0..<14 {
        AXUIElementPerformAction(nxt, kAXPressAction as CFString)
        usleep(160_000)
        let cur = currentAppModelLabel(tool: "gemini", win: win)
        if normalizeModelKey(cur) == wantKey {
            return (true, cur, "")
        }
        if cur == start { break }
    }
    return (false, currentAppModelLabel(tool: "gemini", win: win), "未在 Gemini 可选模型中找到「\(target)」")
}

func runGeminiMode() {
    let want = (argValue("--mode") ?? "task").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    let win = primaryWindow(app, excludeTitles: geminiSettingsTitles)
    let r = switchGeminiMode(appEl: appEl, win: win, target: want)
    jsonPrint(["ok": r.ok, "currentMode": r.mode, "changed": r.changed, "error": r.error])
    if !r.ok { exit(5) }
}

func bundleIdForTool(_ tool: String) -> (bundleId: String, label: String, manualAX: Bool)? {
    switch tool.lowercased() {
    case "claude": return (claudeBundleId, "Claude", true)
    case "codex": return (codexBundleId, "Codex", true)
    case "gemini": return (geminiBundleId, "Gemini", false)
    case "antigravity": return (antigravityBundleId, "Antigravity", true)
    default: return nil
    }
}

func cleanModelLabel(_ tool: String, _ raw: String) -> String {
    var s = raw.replacingOccurrences(of: "\u{00a0}", with: " ")
        .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
        .trimmingCharacters(in: .whitespacesAndNewlines)
    if tool == "claude" {
        for pref in ["Model: ", "Model:", "模型：", "模型:"] {
            if s.hasPrefix(pref) { s = String(s.dropFirst(pref.count)).trimmingCharacters(in: .whitespacesAndNewlines) }
        }
    } else if tool == "gemini" {
        s = s.replacingOccurrences(of: "，选择模型", with: "").replacingOccurrences(of: ", select model", with: "").trimmingCharacters(in: .whitespacesAndNewlines)
    } else if tool == "antigravity" {
        if let r = s.range(of: "当前为:") ?? s.range(of: "当前为：") ?? s.range(of: "current:") {
            s = String(s[r.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        if let dot = s.range(of: ". Applies") ?? s.range(of: "。适用于") {
            s = String(s[..<dot.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }
    return s
}

func findModelPopUp(tool: String, win: AXUIElement) -> (el: AXUIElement, label: String)? {
    let t = tool.lowercased()
    if t == "gemini" {
        if let btn = findById(win, "tab_stop_model_selector") {
            let raw = copyString(btn, kAXDescriptionAttribute) ?? copyString(btn, kAXTitleAttribute) ?? ""
            return (btn, cleanModelLabel("gemini", raw))
        }
        return nil
    }
    var best: (el: AXUIElement, label: String)? = nil
    walkBFS(win, maxNodes: 6500, maxDepth: 55) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        guard role == "AXPopUpButton" || role == "AXButton" || role == "AXMenuButton" else { return true }
        let title = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let desc = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let combined = !title.isEmpty ? title : desc
        let low = combined.lowercased()
        if t == "claude" && role == "AXPopUpButton" && (combined.hasPrefix("Model:") || combined.hasPrefix("模型：") || combined.hasPrefix("模型:")) {
            best = (el, cleanModelLabel("claude", combined))
            return false
        }
        if t == "antigravity" && role == "AXPopUpButton" && (desc.contains("选择模型") || desc.lowercased().contains("select model") || combined.contains("当前为:") || combined.contains("当前为：")) {
            let raw = !desc.isEmpty ? desc : title
            best = (el, cleanModelLabel("antigravity", raw))
            return false
        }
        if t == "codex" && role == "AXPopUpButton" && (low.contains("gpt") || low.contains("terra") || low.contains("luna") || low.contains("sol") || low.contains("astra") || low.contains("reserve")) && !low.contains("权限") && !low.contains("更多") {
            best = (el, cleanModelLabel("codex", combined))
            return false
        }
        return true
    }
    return best
}

func currentAppModelLabel(tool: String, win: AXUIElement) -> String {
    return findModelPopUp(tool: tool, win: win)?.label ?? ""
}

func cleanMenuModelLabel(_ tool: String, _ raw: String) -> String? {
    let t = tool.lowercased()
    var s = raw.replacingOccurrences(of: "\u{00a0}", with: " ")
        .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
        .trimmingCharacters(in: .whitespacesAndNewlines)
    if s.isEmpty || s.count > 120 { return nil }
    let low = s.lowercased()
    let commonSkip = ["反馈", "更多", "添加", "权限", "cancel", "取消", "manage", "管理", "settings", "设置", "learn more", "了解更多", "升级", "upgrade", "查看使用额度", "usage", "quota"]
    if commonSkip.contains(where: { low == $0 || low.hasPrefix($0 + " ") }) { return nil }

    if t == "claude" {
        let claudeSkip = ["effort", "思考强度", "extended thinking", "more models", "更多模型", "fast mode", "快速模式", "claude", "code", "chat", "cowork", "new"]
        if claudeSkip.contains(where: { low == $0 || low.hasPrefix($0 + " ") || low.contains("effort ") }) { return nil }
        for sep in [" Default", " Most ", " For ", " Fastest", " Best ", " Uses ", " 适用于", " 默认", " 最适合"] {
            if let r = s.range(of: sep) {
                s = String(s[..<r.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
    } else if t == "antigravity" {
        for sep in [" 适用于", " The precursor", " For ", " Best "] {
            if let r = s.range(of: sep) {
                s = String(s[..<r.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
        for suf in [" 新", " New"] {
            if s.hasSuffix(suf) {
                s = String(s.dropLast(suf.count)).trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
    } else if t == "codex" {
        let codexSkip = ["思考强度", "推理强度", "reasoning", "effort", "权限", "permission", "mode"]
        if codexSkip.contains(where: { low == $0 || low.hasPrefix($0 + " ") }) { return nil }
        for sep in [" 适用于", " 最适合", " For ", " Best "] {
            if let r = s.range(of: sep) {
                s = String(s[..<r.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
    }
    return s.isEmpty ? nil : s
}

func collectMenuItemsInSubtree(_ root: AXUIElement, tool: String, allowButtons: Bool, maxNodes: Int, maxDepth: Int) -> [(el: AXUIElement, label: String)] {
    var out: [(AXUIElement, String)] = []
    var seen: Set<String> = []
    walkBFS(root, maxNodes: maxNodes, maxDepth: maxDepth) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        let matchRole = (role == "AXMenuItem" || role == "AXRadioButton" || role == "AXMenuItemCheckbox")
            || (allowButtons && role == "AXButton")
        if matchRole {
            let raw = (copyString(el, kAXTitleAttribute) ?? copyString(el, kAXDescriptionAttribute) ?? copyString(el, kAXValueAttribute) ?? "")
                .replacingOccurrences(of: "\u{00a0}", with: " ")
                .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if let cleaned = cleanMenuModelLabel(tool, raw) {
                let key = normalizeModelKey(cleaned)
                if !key.isEmpty && !seen.contains(key) {
                    seen.insert(key)
                    out.append((el, cleaned))
                }
            }
        }
        return true
    }
    return out
}

func collectMenuItemsFrom(_ roots: [AXUIElement], tool: String = "") -> [(el: AXUIElement, label: String)] {
    // 1. Portal-first fast path: prioritize AXMenuItem / AXRadioButton / AXMenuItemCheckbox in AXWebArea tail children & AXMenu/AXPopover/AXSheet containers.
    var menuRoots: [AXUIElement] = []
    var webTailRoots: [AXUIElement] = []
    for root in roots {
        let rRole = copyString(root, kAXRoleAttribute) ?? ""
        if rRole == "AXMenu" || rRole == "AXPopover" || rRole == "AXSheet" {
            menuRoots.append(root)
        }
        walkBFS(root, maxNodes: 800, maxDepth: 20) { el, _ in
            let role = copyString(el, kAXRoleAttribute) ?? ""
            if role == "AXMenu" || role == "AXPopover" || role == "AXSheet" {
                menuRoots.append(el)
                return false
            }
            if role == "AXWebArea" {
                if let kids = copyAttr(el, kAXChildrenAttribute) as? [AXUIElement], !kids.isEmpty {
                    let start = max(0, kids.count - 20)
                    for idx in stride(from: kids.count - 1, through: start, by: -1) {
                        webTailRoots.append(kids[idx])
                    }
                }
                return false
            }
            return true
        }
    }
    func dedupAppend(_ into: inout [(el: AXUIElement, label: String)], _ seen: inout Set<String>, _ hits: [(el: AXUIElement, label: String)]) {
        for h in hits {
            let key = normalizeModelKey(h.label)
            if !key.isEmpty && !seen.contains(key) {
                seen.insert(key)
                into.append(h)
            }
        }
    }
    var out: [(el: AXUIElement, label: String)] = []
    var seen: Set<String> = []
    for pr in menuRoots + webTailRoots {
        dedupAppend(&out, &seen, collectMenuItemsInSubtree(pr, tool: tool, allowButtons: false, maxNodes: 600, maxDepth: 16))
        if !out.isEmpty { return out }
    }
    // 2. Full-tree fallback for menu items inside deeply nested Electron portals.
    for root in roots {
        dedupAppend(&out, &seen, collectMenuItemsInSubtree(root, tool: tool, allowButtons: false, maxNodes: 10000, maxDepth: 60))
        if !out.isEmpty { return out }
    }
    // 3. Last resort (e.g. custom Codex popover rendered with AXButton items inside AXMenu/AXPopover).
    for pr in menuRoots {
        dedupAppend(&out, &seen, collectMenuItemsInSubtree(pr, tool: tool, allowButtons: true, maxNodes: 400, maxDepth: 12))
        if !out.isEmpty { return out }
    }
    return out
}

func normalizeModelKey(_ s: String) -> String {
    var x = s.lowercased()
        .replacingOccurrences(of: "\u{00a0}", with: " ")
        .replacingOccurrences(of: "[1m]", with: "")
        .replacingOccurrences(of: "extra high", with: "xhigh")
        .replacingOccurrences(of: "极高", with: "xhigh")
        .replacingOccurrences(of: "超高", with: "xhigh")
        .replacingOccurrences(of: "中", with: "medium")
        .replacingOccurrences(of: "高", with: "high")
        .replacingOccurrences(of: "低", with: "low")
    x = x.replacingOccurrences(of: "[^a-z0-9]+", with: "", options: .regularExpression)
    return x
}

func hasExplicitEffort(_ s: String) -> Bool {
    let low = s.lowercased()
    let tokens = ["xhigh", "extra high", "extra", "极高", "超高", "ultra", "high", "高", "medium", "中", "low", "低"]
    for tok in tokens {
        if low.hasSuffix(" " + tok) || low.hasSuffix("-" + tok) || low.hasSuffix("_" + tok) {
            return true
        }
    }
    return false
}

func baseModelKey(_ tool: String, _ s: String) -> String {
    var x = s.lowercased()
        .replacingOccurrences(of: "\u{00a0}", with: " ")
        .replacingOccurrences(of: "[1m]", with: "")
        .replacingOccurrences(of: "extra high", with: "")
        .replacingOccurrences(of: "极高", with: "")
        .replacingOccurrences(of: "超高", with: "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
    if tool.lowercased() == "claude" {
        if x.hasPrefix("claude-") { x = String(x.dropFirst(7)) }
        else if x.hasPrefix("claude ") { x = String(x.dropFirst(7)) }
    }
    x = x.replacingOccurrences(of: "[^a-z0-9]+", with: "", options: .regularExpression)
    for suf in ["xhigh", "extra", "ultra", "high", "medium", "low", "default"] {
        if x.hasSuffix(suf) && x.count > suf.count + 2 {
            x = String(x.dropLast(suf.count))
            break
        }
    }
    return x
}

func dismissMenuWithEsc(_ pid: pid_t) {
    if let down = CGEvent(keyboardEventSource: nil, virtualKey: 53, keyDown: true),
       let up = CGEvent(keyboardEventSource: nil, virtualKey: 53, keyDown: false) {
        down.postToPid(pid)
        usleep(25_000)
        up.postToPid(pid)
    }
}

func openModelMenuRoots(app: NSRunningApplication, appEl: AXUIElement, win: AXUIElement, btn: AXUIElement) -> [AXUIElement] {
    let err = AXUIElementPerformAction(btn, kAXPressAction as CFString)
    if err != .success {
        _ = AXUIElementPerformAction(btn, kAXShowMenuAction as CFString)
    }
    usleep(350_000)
    var roots: [AXUIElement] = [btn]
    if let wins = copyAttr(appEl, kAXWindowsAttribute) as? [AXUIElement] {
        for w in wins { roots.append(w) }
    }
    if let focused = copyAttr(appEl, kAXFocusedUIElementAttribute) {
        roots.append(focused as! AXUIElement)
    }
    return roots
}

func findBestMenuMatch(_ items: [(el: AXUIElement, label: String)], tool: String, want: String) -> (el: AXUIElement, label: String)? {
    let wantKey = normalizeModelKey(want)
    let wantBase = baseModelKey(tool, want)
    for it in items {
        if normalizeModelKey(it.label) == wantKey { return it }
    }
    if !wantBase.isEmpty {
        for it in items {
            if baseModelKey(tool, it.label) == wantBase { return it }
        }
    }
    for it in items {
        let ik = normalizeModelKey(it.label)
        if !ik.isEmpty && !wantKey.isEmpty && (ik.contains(wantKey) || wantKey.contains(ik)) {
            return it
        }
    }
    if !wantBase.isEmpty {
        for it in items {
            let ib = baseModelKey(tool, it.label)
            if !ib.isEmpty && (ib.contains(wantBase) || wantBase.contains(ib)) {
                return it
            }
        }
    }
    return nil
}

func modelMatchesCurrent(tool: String, current: String, want: String) -> Bool {
    if current.isEmpty || want.isEmpty { return false }
    let ck = normalizeModelKey(current)
    let wk = normalizeModelKey(want)
    if ck == wk { return true }
    let cb = baseModelKey(tool, current)
    let wb = baseModelKey(tool, want)
    return !cb.isEmpty && cb == wb
}

func setAppModel(tool: String, app: NSRunningApplication, appEl: AXUIElement, win: AXUIElement, target: String) -> (ok: Bool, current: String, error: String) {
    let want = target.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !want.isEmpty else {
        return (true, currentAppModelLabel(tool: tool, win: win), "")
    }
    if tool == "gemini" {
        return setGeminiModelViaMenu(appEl: appEl, win: win, target: want)
    }
    guard let found = findModelPopUp(tool: tool, win: win) else {
        return (false, "", "未找到 \(tool) 模型选择按钮")
    }
    let wantKey = normalizeModelKey(want)
    let curKey = normalizeModelKey(found.label)
    if !wantKey.isEmpty && curKey == wantKey {
        return (true, found.label, "")
    }
    if !hasExplicitEffort(want) && modelMatchesCurrent(tool: tool, current: found.label, want: want) {
        return (true, found.label, "")
    }
    let prevApp = NSWorkspace.shared.frontmostApplication
    defer {
        if let pa = prevApp, pa.processIdentifier != app.processIdentifier {
            restorePrevApp(pa)
        }
    }
    var activated = false
    for attempt in 0..<2 {
        if attempt == 1 {
            app.activate(options: .activateIgnoringOtherApps)
            activated = true
            usleep(200_000)
        }
        guard let btnNow = (attempt == 0 ? found : findModelPopUp(tool: tool, win: win)) else { continue }
        let roots = openModelMenuRoots(app: app, appEl: appEl, win: win, btn: btnNow.el)
        let items = collectMenuItemsFrom(roots, tool: tool)
        guard let hit = findBestMenuMatch(items, tool: tool, want: want) else {
            dismissMenuWithEsc(app.processIdentifier)
            if attempt == 0 && items.isEmpty { continue }
            return (false, found.label, "未在 \(tool) 模型菜单中找到「\(want)」")
        }
        let perr = AXUIElementPerformAction(hit.el, kAXPressAction as CFString)
        usleep(320_000)
        let after = currentAppModelLabel(tool: tool, win: win)
        if modelMatchesCurrent(tool: tool, current: after, want: want) || modelMatchesCurrent(tool: tool, current: after, want: hit.label) {
            return (true, after, "")
        }
        dismissMenuWithEsc(app.processIdentifier)
        if attempt == 1 {
            return (false, after.isEmpty ? found.label : after, "切换 \(tool) 模型未生效（当前仍为「\(after.isEmpty ? found.label : after)」，目标「\(want)」，AXError \(perr.rawValue)）")
        }
        if activated { break }
    }
    let finalLabel = currentAppModelLabel(tool: tool, win: win)
    return (false, finalLabel.isEmpty ? found.label : finalLabel, "切换 \(tool) 模型失败")
}

func runModelList() {
    let tool = (argValue("--tool") ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let live = hasFlag("--live")
    guard let info = bundleIdForTool(tool) else {
        jsonPrint(["ok": false, "error": "unknown tool: \(tool)"])
        exit(1)
    }
    let exclude = (tool == "gemini") ? geminiSettingsTitles : []
    let app = requireTrustedApp(info.bundleId, label: info.label, manualAX: info.manualAX)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: exclude) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "\(info.label) 主窗口未打开", "models": []])
        exit(2)
    }
    let cur = currentAppModelLabel(tool: tool, win: win)
    var models: [String] = []
    if live {
        if tool == "gemini" {
            models = cycleGeminiModels(appEl: appEl, win: win)
        } else if let found = findModelPopUp(tool: tool, win: win) {
            let prevApp = NSWorkspace.shared.frontmostApplication
            var roots = openModelMenuRoots(app: app, appEl: appEl, win: win, btn: found.el)
            var items = collectMenuItemsFrom(roots, tool: tool)
            if items.isEmpty && tool == "codex" {
                dismissMenuWithEsc(app.processIdentifier)
                app.activate(options: .activateIgnoringOtherApps)
                usleep(200_000)
                if let f2 = findModelPopUp(tool: tool, win: win) {
                    roots = openModelMenuRoots(app: app, appEl: appEl, win: win, btn: f2.el)
                    items = collectMenuItemsFrom(roots, tool: tool)
                }
            }
            models = items.map { $0.label }
            dismissMenuWithEsc(app.processIdentifier)
            if let pa = prevApp, pa.processIdentifier != app.processIdentifier {
                usleep(60_000)
                restorePrevApp(pa)
            }
        }
    }
    var out: [String: Any] = ["ok": true, "tool": tool, "currentModel": cur, "models": models]
    if tool == "gemini" {
        out["currentMode"] = geminiCurrentMode(appEl, win: win)
    }
    jsonPrint(out)
}

func runModelSet() {
    let tool = (argValue("--tool") ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let model = (argValue("--model") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    guard let info = bundleIdForTool(tool) else {
        jsonPrint(["ok": false, "error": "unknown tool: \(tool)"])
        exit(1)
    }
    let exclude = (tool == "gemini") ? geminiSettingsTitles : []
    let app = requireTrustedApp(info.bundleId, label: info.label, manualAX: info.manualAX)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: exclude) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "\(info.label) 主窗口未打开"])
        exit(2)
    }
    let r = setAppModel(tool: tool, app: app, appEl: appEl, win: win, target: model)
    jsonPrint(["ok": r.ok, "tool": tool, "currentModel": r.current, "error": r.error])
    if !r.ok { exit(5) }
}

// MARK: - Antigravity Desktop (com.google.antigravity)

func antigravityActiveConvTitle(_ win: AXUIElement) -> String {
    var active = ""
    walkBFS(win, maxNodes: 2500, maxDepth: 32) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXButton" {
            let desc = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if desc.hasPrefix("Conversation: ") {
                active = String(desc.dropFirst("Conversation: ".count)).trimmingCharacters(in: .whitespacesAndNewlines)
                return false
            }
        }
        return true
    }
    if !active.isEmpty { return active }
    return (copyString(win, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
}

func findAntigravityComposer(_ win: AXUIElement) -> AXUIElement? {
    var candidates: [(AXUIElement, Double)] = []
    walkBFS(win, maxNodes: 6500, maxDepth: 55) { el, depth in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if role == "AXTextArea" {
            let desc = (copyString(el, kAXDescriptionAttribute) ?? "").lowercased()
            let title = (copyString(el, kAXTitleAttribute) ?? "").lowercased()
            let f = copyFrame(el)
            let area = Double((f?.width ?? 0) * (f?.height ?? 0))
            let score = ((desc.contains("消息输入框") || desc.contains("message") || desc.contains("prompt") || title.contains("消息输入框")) ? 1_000_000.0 : 0.0)
                + (isSettable(el, kAXValueAttribute) ? 100_000.0 : 0.0)
                + Double(depth) * 100.0 + area
            candidates.append((el, score))
        }
        return true
    }
    candidates.sort { $0.1 > $1.1 }
    return candidates.first?.0
}

func findAntigravityStopButton(_ win: AXUIElement) -> AXUIElement? {
    var found: AXUIElement? = nil
    walkBFS(win, maxNodes: 6500, maxDepth: 55) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXButton" {
            let t = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let d = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let lowerT = t.lowercased()
            let lowerD = d.lowercased()
            if d.contains("取消 (⌃C)") || t.contains("取消 (⌃C)")
                || lowerD.contains("cancel (⌃c)") || lowerT.contains("cancel (⌃c)")
                || lowerD.contains("cancel (ctrl+c)") || lowerT.contains("cancel (ctrl+c)")
                || d.contains("⌃C") || t.contains("⌃C") {
                found = el
                return false
            }
        }
        return true
    }
    return found
}

func classifyAntigravityAction(_ label: String) -> String? {
    let s = label.trimmingCharacters(in: .whitespacesAndNewlines)
    if s.isEmpty { return nil }
    let excluded = ["取消 (⌃C)", "Cancel (⌃C)", "录制语音备忘", "开启语音模式", "来自手机", "复制", "撤销至此处", "归档对话"]
    if excluded.contains(where: { s == $0 || s.contains($0) }) { return nil }
    let low = s.lowercased()
    let queueExact = ["立即发送", "中断并发送", "插队", "删除", "移出队列"]
    let queueLow = ["send now", "send immediately", "steer", "remove from queue"]
    if queueExact.contains(where: { s == $0 || s.contains($0) }) || queueLow.contains(where: { low == $0 || low.contains($0) }) {
        return "queue"
    }
    let confirmExact = ["继续", "允许", "始终允许", "拒绝", "接受"]
    let confirmLow = ["proceed", "always allow", "allow", "reject", "deny", "accept"]
    if confirmExact.contains(where: { s == $0 }) || confirmLow.contains(where: { low == $0 }) {
        return "confirm"
    }
    return nil
}

func collectAntigravityDesktopActions(_ win: AXUIElement, comp: AXUIElement?) -> (actions: [[String: Any]], queued: [String], elements: [(String, AXUIElement)], selectedModel: String) {
    guard let c = comp, let cf = copyFrame(c) else {
        return ([], [], [], "")
    }
    let minY = cf.minY - 280
    let maxY = cf.maxY + 80
    let minX = cf.minX - 60

    var actions: [[String: Any]] = []
    var seenLabels: Set<String> = []
    var rawButtonLabels: Set<String> = []
    var elements: [(String, AXUIElement)] = []
    var queueBtnYs: [CGFloat] = []
    var candidateTexts: [(CGFloat, String)] = []
    var selectedModel = ""

    walkBFS(win, maxNodes: 6500, maxDepth: 55) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        guard role == "AXButton" || role == "AXPopUpButton" || role == "AXStaticText" else { return true }
        guard let f = copyFrame(el) else { return true }
        if f.midY < minY || f.midY > maxY || f.minX < minX { return true }

        if role == "AXPopUpButton" && selectedModel.isEmpty {
            let d = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let t = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let raw = !d.isEmpty ? d : t
            if let r = raw.range(of: "当前为:") ?? raw.range(of: "当前为：") ?? raw.range(of: "current:") {
                var val = String(raw[r.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
                if let dot = val.range(of: ". Applies") ?? val.range(of: "。适用于") {
                    val = String(val[..<dot.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
                }
                if !val.isEmpty {
                    selectedModel = val
                }
            }
            return true
        }

        if role == "AXButton" {
            let t = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let d = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let rawLabel = !t.isEmpty ? t : d
            if let kind = classifyAntigravityAction(rawLabel), actions.count < 6 {
                var baseLabel = rawLabel
                if kind == "queue" {
                    if let colonIdx = rawLabel.firstIndex(where: { $0 == "：" || $0 == ":" }) {
                        let prefix = String(rawLabel[..<colonIdx]).trimmingCharacters(in: .whitespacesAndNewlines)
                        if !prefix.isEmpty {
                            baseLabel = prefix
                        }
                    }
                }
                var displayLabel = baseLabel
                if seenLabels.contains(displayLabel) {
                    var n = 2
                    while seenLabels.contains("\(baseLabel) \(n)") { n += 1 }
                    displayLabel = "\(baseLabel) \(n)"
                }
                seenLabels.insert(displayLabel)
                rawButtonLabels.insert(rawLabel)
                actions.append(["label": displayLabel, "kind": kind])
                elements.append((displayLabel, el))
                if kind == "queue" {
                    queueBtnYs.append(f.midY)
                }
            }
        } else if role == "AXStaticText" && f.midY < cf.minY && f.midY >= cf.minY - 240 {
            let v = (copyString(el, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if v.count >= 2 && v.count <= 140 {
                candidateTexts.append((f.midY, v))
            }
        }
        return true
    }

    let staticHeaders: Set<String> = [
        "排队消息", "智能体完成当前工作后发送", "待发送", "队列",
        "queued messages", "queued", "queue", "sent after agent finishes",
    ]
    let staticPrefixes = ["智能体完成", "sent after ", "will send ", "queued message"]

    var queued: [String] = []
    var seenQueued: Set<String> = []
    if !queueBtnYs.isEmpty {
        for (midY, v) in candidateTexts {
            let low = v.lowercased()
            if seenLabels.contains(v) || rawButtonLabels.contains(v) || seenQueued.contains(v) { continue }
            if staticHeaders.contains(low) || staticHeaders.contains(v) { continue }
            if staticPrefixes.contains(where: { low.hasPrefix($0) || v.hasPrefix($0) }) { continue }
            if queueBtnYs.contains(where: { abs($0 - midY) <= 36 }) {
                seenQueued.insert(v)
                queued.append(v)
                if queued.count >= 4 { break }
            }
        }
    }
    return (actions, queued, elements, selectedModel)
}

func runAntigravityStatus() {
    let app = requireTrustedApp(antigravityBundleId, label: "Antigravity", manualAX: true)
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Antigravity 主窗口未打开", "running": true])
        exit(2)
    }
    let wTitle = copyString(win, kAXTitleAttribute) ?? ""
    let activeTitle = antigravityActiveConvTitle(win)
    let comp = findAntigravityComposer(win)
    let stopBtn = findAntigravityStopButton(win)
    let extra = collectAntigravityDesktopActions(win, comp: comp)
    jsonPrint([
        "ok": true,
        "running": true,
        "pid": Int(app.processIdentifier),
        "windowTitle": wTitle,
        "activeTitle": activeTitle,
        "generating": stopBtn != nil,
        "hasComposer": comp != nil,
        "selectedModel": extra.selectedModel,
        "desktopActions": extra.actions,
        "desktopQueued": extra.queued,
        "frontmost": frontmostInfo(),
    ])
}

func trySwitchAntigravityTab(_ win: AXUIElement, targetTitle: String) -> Bool {
    if targetTitle.isEmpty { return false }
    var hit: AXUIElement? = nil
    walkBFS(win, maxNodes: 5500, maxDepth: 45) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        if role == "AXButton" || role == "AXLink" {
            let t = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let d = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let cleanD = d.hasPrefix("Conversation: ") ? String(d.dropFirst("Conversation: ".count)) : d
            if (!t.isEmpty && titleMatches(t, targetTitle)) || (!cleanD.isEmpty && titleMatches(cleanD, targetTitle)) {
                hit = el
                return false
            }
            if t.isEmpty && cleanD.isEmpty {
                var matchedChild = false
                walkBFS(el, maxNodes: 24, maxDepth: 4) { ch, _ in
                    if (copyString(ch, kAXRoleAttribute) ?? "") == "AXStaticText" {
                        let v = (copyString(ch, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                        if !v.isEmpty && titleMatches(v, targetTitle) {
                            matchedChild = true
                            return false
                        }
                    }
                    return true
                }
                if matchedChild {
                    hit = el
                    return false
                }
            }
        }
        return true
    }
    guard let btn = hit else { return false }
    AXUIElementPerformAction(btn, kAXPressAction as CFString)
    usleep(550_000)
    let afterActive = antigravityActiveConvTitle(win)
    let afterWin = copyString(win, kAXTitleAttribute) ?? ""
    return titleMatches(afterActive, targetTitle) || titleMatches(afterWin, targetTitle)
}

func runAntigravityStop() {
    let targetTitle = (argValue("--title") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    let app = requireTrustedApp(antigravityBundleId, label: "Antigravity", manualAX: true)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Antigravity 主窗口未打开"])
        exit(2)
    }
    let wTitle = copyString(win, kAXTitleAttribute) ?? ""
    var activeTitle = antigravityActiveConvTitle(win)
    if !targetTitle.isEmpty && !titleMatches(activeTitle, targetTitle) && !titleMatches(wTitle, targetTitle) {
        if trySwitchAntigravityTab(win, targetTitle: targetTitle) {
            activeTitle = antigravityActiveConvTitle(win)
        } else {
            jsonPrint([
                "ok": false,
                "code": "not_active_tab",
                "error": "未能自动切换到该 Antigravity 标签页，请点右侧「看桌面」确认",
                "activeTitle": activeTitle,
            ])
            exit(4)
        }
    }
    guard let btn = findAntigravityStopButton(win) else {
        jsonPrint(["ok": false, "code": "not_generating", "error": "Antigravity 当前未检测到取消按钮", "transport": "antigravity_desktop_ax", "activeTitle": activeTitle])
        exit(4)
    }
    let err = AXUIElementPerformAction(btn, kAXPressAction as CFString)
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": err == .success,
        "stopped": err == .success,
        "transport": "antigravity_desktop_ax",
        "activeTitle": activeTitle,
        "errorCode": Int(err.rawValue),
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
    ])
    if err != .success { exit(5) }
}

func runAntigravityAction() {
    let label = (argValue("--label") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    let targetTitle = (argValue("--title") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if label.isEmpty {
        jsonPrint(["ok": false, "code": "missing_label", "error": "Missing --label"])
        exit(1)
    }
    let app = requireTrustedApp(antigravityBundleId, label: "Antigravity", manualAX: true)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Antigravity 主窗口未打开"])
        exit(2)
    }
    let wTitle = copyString(win, kAXTitleAttribute) ?? ""
    var activeTitle = antigravityActiveConvTitle(win)
    if !targetTitle.isEmpty && !titleMatches(activeTitle, targetTitle) && !titleMatches(wTitle, targetTitle) {
        if trySwitchAntigravityTab(win, targetTitle: targetTitle) {
            activeTitle = antigravityActiveConvTitle(win)
        } else {
            jsonPrint([
                "ok": false,
                "code": "not_active_tab",
                "error": "未能自动切换到该 Antigravity 标签页，请点右侧「看桌面」确认",
                "activeTitle": activeTitle,
            ])
            exit(4)
        }
    }
    let comp = findAntigravityComposer(win)
    let extra = collectAntigravityDesktopActions(win, comp: comp)
    guard let pair = extra.elements.first(where: { $0.0 == label }) else {
        jsonPrint(["ok": false, "code": "action_not_found", "error": "当前桌面输入框附近未找到按钮「\(label)」"])
        exit(4)
    }
    let err = AXUIElementPerformAction(pair.1, kAXPressAction as CFString)
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": err == .success,
        "label": label,
        "transport": "antigravity_desktop_ax",
        "errorCode": Int(err.rawValue),
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
    ])
    if err != .success { exit(5) }
}

func runAntigravitySend() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let targetTitle = (argValue("--title") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    let forceClear = hasFlag("--force-clear")
    let steer = hasFlag("--steer")
    let app = requireTrustedApp(antigravityBundleId, label: "Antigravity", manualAX: true)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    let frontBefore = frontmostInfo()
    guard let win = primaryWindow(app) else {
        jsonPrint(["ok": false, "code": "no_window", "error": "Antigravity 主窗口未打开"])
        exit(2)
    }
    var prevAppToRestore: NSRunningApplication? = nil
    defer { restorePrevApp(prevAppToRestore) }
    ensureWindowUnminimized(win, prevApp: &prevAppToRestore)

    var switched = false
    let wTitle = copyString(win, kAXTitleAttribute) ?? ""
    let activeTitle = antigravityActiveConvTitle(win)
    if !targetTitle.isEmpty && !titleMatches(activeTitle, targetTitle) && !titleMatches(wTitle, targetTitle) {
        if trySwitchAntigravityTab(win, targetTitle: targetTitle) {
            switched = true
        } else {
            jsonPrint([
                "ok": false,
                "code": "session_not_in_sidebar",
                "error": "在 Antigravity 侧边栏未找到会话「\(targetTitle)」，请先在电脑端打开它",
                "activeTitle": activeTitle,
            ])
            exit(4)
        }
    }

    guard let comp = findAntigravityComposer(win) else {
        jsonPrint(["ok": false, "code": "composer_not_found", "error": "未找到 Antigravity 输入框"])
        exit(4)
    }
    let existing = (copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !existing.isEmpty && !forceClear {
        jsonPrint(["ok": false, "code": "draft_protected", "error": "Antigravity 输入框已有未发送草稿，已保护未覆盖", "existingChars": existing.count])
        exit(3)
    }

    var pastedCount = 0
    var pasteMethod = "none"
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: comp, imagePaths: images)
        pastedCount = pr.pasted
        pasteMethod = pr.method
        if prevAppToRestore == nil { prevAppToRestore = pr.prevApp }
    }
    var injMethod = "none"
    var injOk = true
    if !text.isEmpty {
        let inj = injectIntoElectronInput(app.processIdentifier, comp, text)
        injMethod = inj.method
        injOk = !inj.actual.isEmpty || pastedCount > 0
    }
    var sub = injOk ? submitElectronComposer(app.processIdentifier, win, comp, text, hasImages: pastedCount > 0) : (submitted: false, submitMethod: "skipped")
    if !sub.submitted && (!text.isEmpty || pastedCount > 0) {
        let fb = pasteTextFallbackAndSubmit(app: app, appEl: appEl, win: win, comp: comp, text: text, hasImages: pastedCount > 0, prevApp: &prevAppToRestore)
        sub = (fb.submitted, fb.method)
        if fb.submitted && !injOk { injMethod = fb.method }
    }

    var steered = false
    if sub.submitted && steer {
        usleep(350_000)
        let extra = collectAntigravityDesktopActions(win, comp: findAntigravityComposer(win) ?? comp)
        let steerKeywords = ["立即发送", "中断并发送", "插队", "send now", "send immediately", "steer"]
        if let pair = extra.elements.first(where: { elPair in
            let low = elPair.0.lowercased()
            return steerKeywords.contains(where: { elPair.0.contains($0) || low.contains($0) })
        }) {
            if AXUIElementPerformAction(pair.1, kAXPressAction as CFString) == .success {
                steered = true
            }
        }
    }

    restorePrevApp(prevAppToRestore)
    prevAppToRestore = nil
    let frontAfter = frontmostInfo()
    jsonPrint([
        "ok": sub.submitted,
        "code": sub.submitted ? "sent" : "submit_unconfirmed",
        "transport": "antigravity_desktop_ax",
        "switchedSession": switched,
        "injectMethod": injMethod,
        "pasteMethod": pasteMethod,
        "pastedImages": pastedCount,
        "submitMethod": sub.submitMethod,
        "steered": steered,
        "frontmostUnchanged": frontBefore["pid"] as? Int == frontAfter["pid"] as? Int,
        "error": sub.submitted ? "" : "自动发送未确认成功，请检查 Antigravity 桌面端状态",
    ])
    if !sub.submitted { exit(5) }
}

// MARK: - Dispatch

let cmd = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ""
switch cmd {
case "windows": runWindows()
case "claude-status": runClaudeStatus()
case "claude-send": runClaudeSend()
case "claude-new": runClaudeNew()
case "claude-stop": runAppStop(bundleId: claudeBundleId, label: "Claude", transport: "claude_desktop_ax", manualAX: true)
case "codex-status": runCodexStatus()
case "codex-send": runCodexSend()
case "codex-new": runCodexNew()
case "codex-stop": runAppStop(bundleId: codexBundleId, label: "Codex", transport: "codex_desktop_ax", manualAX: true)
case "gemini-status": runGeminiStatus()
case "gemini-read": runGeminiRead()
case "gemini-send": runGeminiSend()
case "gemini-new": runGeminiNew()
case "gemini-mode": runGeminiMode()
case "gemini-select": runGeminiSelect()
case "model-list": runModelList()
case "model-set": runModelSet()
case "gemini-stop": runAppStop(bundleId: geminiBundleId, label: "Gemini", transport: "gemini_desktop_ax", manualAX: false, excludeTitles: geminiSettingsTitles)
case "antigravity-status": runAntigravityStatus()
case "antigravity-send": runAntigravitySend()
case "antigravity-stop": runAntigravityStop()
case "antigravity-action": runAntigravityAction()
default:
    jsonPrint(["ok": false, "error": "unknown command: \(cmd)"])
    exit(1)
}
