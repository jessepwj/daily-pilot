import Foundation
import AppKit
import ApplicationServices
import CoreGraphics

// macOS Accessibility & window helper for Daily Pilot AI Hub.
// - Works on covered windows without bringing them up. Anything that needs the screen (a minimized window, whose
//   contents macOS stops refreshing; pasting a picture) answers "needs_foreground" and does nothing, unless
//   --allow-foreground is passed; then the front app, the minimized state, the mouse and the clipboard are put back.
// - "frontmostUnchanged" is false whenever the screen was used at any moment, even though it was put back.
// - Types only into the conversation that was asked for: checked by id where the app exposes one, never by similar title.
// - A draft somebody is writing is left alone unless --force-clear is passed; one nobody is writing steps aside and comes back.
// - Never auto-clicks permission/approval prompts.

let claudeBundleId = "com.anthropic.claudefordesktop"
let codexBundleId = "com.openai.codex"
let geminiBundleId = "com.google.GeminiMacOS"
let antigravityBundleId = "com.google.antigravity"

// Cut off half way (see giveBackWhenCutOff), the main thread goes no further, while another one puts things back: whatever
// it does to the computer passes here first.
var cut = false
func stay() { while cut && Thread.isMainThread { sleep(1) } }

@discardableResult func AXUIElementPerformAction(_ el: AXUIElement, _ action: CFString) -> AXError {
    stay()
    return ApplicationServices.AXUIElementPerformAction(el, action)
}

@discardableResult func AXUIElementSetAttributeValue(_ el: AXUIElement, _ name: CFString, _ value: CFTypeRef) -> AXError {
    stay()
    return ApplicationServices.AXUIElementSetAttributeValue(el, name, value)
}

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

let _valueFlags: Set<String> = ["--text-file", "--title", "--label", "--image-file", "--text", "--session", "--bundle", "--pid", "--mouse", "--mode", "--model", "--tool",
    "--path", "--role", "--name", "--box", "--op", "--key", "--window", "--max"]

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

// Read-only commands walk the same tree several times. Fetch each element's attributes once, in one call to the app,
// and answer the later walks from memory. Never on for commands that press or type: they must see changes.
struct ElementKey: Hashable {
    let el: AXUIElement
    static func == (a: ElementKey, b: ElementKey) -> Bool { CFEqual(a.el, b.el) }
    func hash(into h: inout Hasher) { h.combine(CFHash(el)) }
}
var snapshotOn = false
var snapshot: [ElementKey: [String: CFTypeRef]] = [:]
var snapshotAttrs: [String] = [
    kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXHelpAttribute,
    kAXIdentifierAttribute, kAXChildrenAttribute, kAXPositionAttribute, kAXSizeAttribute, kAXEnabledAttribute,
    kAXURLAttribute, "AXDOMClassList", "AXARIACurrent",
]

func snapshotOf(_ el: AXUIElement) -> [String: CFTypeRef] {
    let key = ElementKey(el: el)
    if let hit = snapshot[key] { return hit }
    var out: [String: CFTypeRef] = [:]
    var vals: CFArray?
    if AXUIElementCopyMultipleAttributeValues(el, snapshotAttrs as CFArray, AXCopyMultipleAttributeOptions(rawValue: 0), &vals) == .success,
       let arr = vals as? [CFTypeRef], arr.count == snapshotAttrs.count {
        for (name, v) in zip(snapshotAttrs, arr) {
            if CFGetTypeID(v) == AXValueGetTypeID() && AXValueGetType(v as! AXValue) == .axError { continue }
            if CFGetTypeID(v) == CFNullGetTypeID() { continue }
            out[name] = v
        }
    }
    snapshot[key] = out
    return out
}

func copyAttr(_ el: AXUIElement, _ attr: String) -> CFTypeRef? {
    if snapshotOn && snapshotAttrs.contains(attr) { return snapshotOf(el)[attr] }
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

// NSWorkspace only refreshes from the main run loop; a command-line tool that never runs it reads a stale answer forever.
func frontApp() -> NSRunningApplication? {
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.02))
    return NSWorkspace.shared.frontmostApplication
}

func frontmostInfo() -> [String: Any] {
    if let fm = frontApp() {
        return [
            "bundleId": fm.bundleIdentifier ?? "",
            "name": fm.localizedName ?? "",
            "pid": Int(fm.processIdentifier),
        ]
    }
    return ["bundleId": "", "name": "", "pid": 0]
}

let allowForeground = CommandLine.arguments.contains("--allow-foreground")

// What has to be put back after using the screen. Every exit path goes through finish().
struct ScreenUse {
    var used = false
    var prevApp: NSRunningApplication? = nil
    var reminimize: AXUIElement? = nil
    var mouse: CGPoint? = nil
}
var screen = ScreenUse()

func screenLocked() -> Bool {
    guard let d = CGSessionCopyCurrentDictionary() as? [String: Any] else { return true }
    return (d["CGSSessionScreenIsLocked"] as? Bool) ?? false
}

func activateAndWait(_ app: NSRunningApplication) {
    stay()
    app.activate(options: .activateIgnoringOtherApps)
    for _ in 0..<24 {
        if frontApp()?.processIdentifier == app.processIdentifier { return }
        usleep(20_000)
    }
}

// Seconds since a person last touched mouse or keyboard. The hardware counter also jumps when we type into an app
// ourselves, which made every message look like somebody at the computer; the session counter does not. Clicks and pastes
// we make on screen do reach it, so the time of the last one is kept in a file.
let ownInputMark = NSTemporaryDirectory() + "daily-pilot-own-input"

func userIdleSeconds() -> Double {
    let idle = CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    if let at = (try? FileManager.default.attributesOfItem(atPath: ownInputMark))?[.modificationDate] as? Date,
       idle > Date().timeIntervalSince(at) - 0.3 {
        return max(idle, 3600)
    }
    return idle
}

func restoreScreen() {
    guard screen.used else { return }
    defer { FileManager.default.createFile(atPath: ownInputMark, contents: nil) }
    if let w = screen.reminimize {
        AXUIElementSetAttributeValue(w, kAXMinimizedAttribute as CFString, kCFBooleanTrue)
        screen.reminimize = nil
    }
    if let m = screen.mouse {
        CGWarpMouseCursorPosition(m)
        screen.mouse = nil
    }
    if let p = screen.prevApp {
        activateAndWait(p)
        screen.prevApp = nil
    }
}

// Somebody's unsent draft, taken out of the text box while a message from the phone goes out and put back afterwards.
var draftAside: (text: String, file: String, restore: (String) -> Bool)? = nil

func setDraftAside(_ comp: AXUIElement, restore: @escaping (String) -> Bool) {
    let draft = (copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if draft.isEmpty { return }
    // Kept on disk too, in case this process is cut off half way.
    let file = NSTemporaryDirectory() + "daily-pilot-draft-\(Int(Date().timeIntervalSince1970))-\(getpid()).txt"
    FileManager.default.createFile(atPath: file, contents: draft.data(using: .utf8), attributes: [.posixPermissions: 0o600])
    draftAside = (draft, file, restore)
    AXUIElementSetAttributeValue(comp, kAXValueAttribute as CFString, "" as CFTypeRef)
    usleep(150_000)
}

// Returns the file the draft is kept in when it could not go back into the box, otherwise "".
func putDraftBack() -> String {
    guard let d = draftAside else { return "" }
    draftAside = nil
    for _ in 0..<12 {
        if d.restore(d.text) {
            try? FileManager.default.removeItem(atPath: d.file)
            return ""
        }
        usleep(120_000)
    }
    return d.file
}

// Is somebody writing in this very box? A draft in a conversation that was not on screen, or behind another app, is not
// being written right now: it steps aside for the message and comes back.
func isBeingWritten(_ app: NSRunningApplication) -> Bool {
    return returnTo == nil && frontApp()?.processIdentifier == app.processIdentifier && userIdleSeconds() < 45
}

// The buttons that take a picture or file out of the text box again, one for each. What somebody attached there cannot
// step aside, and would go out together with our message.
func filesInBox(_ comp: AXUIElement) -> [AXUIElement] {
    guard let size = copyFrame(comp) else { return [] }
    var box = comp
    for _ in 0..<9 {
        guard let p = copyAttr(box, kAXParentAttribute), CFGetTypeID(p) == AXUIElementGetTypeID() else { break }
        let up = p as! AXUIElement
        guard let f = copyFrame(up), f.height < size.height + 330 else { break }  // the box around the text, not the page
        box = up
    }
    var out: [AXUIElement] = []
    walkBFS(box, maxNodes: 900, maxDepth: 22) { el, _ in
        if copyString(el, kAXRoleAttribute) == "AXButton" {
            let name = nameOf(el).lowercased()
            if ["remove", "移除", "删除"].contains(where: { name.hasPrefix($0) }) && !name.contains("queue") && !name.contains("队列") { out.append(el) }
        }
        return true
    }
    return out
}

func takeFilesOut(_ comp: AXUIElement) {
    for _ in 0..<12 {
        guard let b = filesInBox(comp).first, press(b) else { return }
        usleep(150_000)
    }
}

// The sidebar entry of the conversation that was on screen before we showed another one, and the window it is in.
var returnTo: (entry: AXUIElement, win: AXUIElement)? = nil

// A message on its way: the text box our text and pictures are in, and whether "send" has been pressed.
var sending = false
var pressed = false
var inBox: (comp: AXUIElement, text: String, pictures: Bool)? = nil

// Whoever started this program ends it when it takes too long. The app it works with is most likely hanging then, and the
// main thread in a call to it; so another thread gives back what was borrowed, first what needs no answer from that app.
var lentNow: Lent? = nil
var lastWord: [String: Any]? = nil  // what finish() is about to say, should it be cut off itself
var said = false
let cutOff = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .global(qos: .userInitiated))

func giveBackWhenCutOff() {
    signal(SIGTERM, SIG_IGN)
    cutOff.setEventHandler {
        cut = true
        DispatchQueue.global().asyncAfter(deadline: .now() + 3.4) { exit(7) }  // it is waited for four seconds
        AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.7)
        lentNow?.giveBack()
        let small = screen.reminimize
        screen.reminimize = nil
        restoreScreen()
        if !said {
            said = true
            if let w = lastWord { jsonPrint(w) }
            else if sending && !pressed { jsonPrint(["ok": false, "code": "too_slow", "error": "电脑上的软件没有反应，这条没有发出去"]) }
            fflush(stdout)
        }
        if let b = inBox {  // what was in there before is aside; so this is ours, if it looks like it
            let there = squash(copyString(b.comp, kAXValueAttribute) ?? ""), ours = squash(b.text)
            if !there.isEmpty && (there.contains(ours) || ours.hasPrefix(there)) {
                AXUIElementSetAttributeValue(b.comp, kAXValueAttribute as CFString, "" as CFTypeRef)
            }
            if b.pictures { takeFilesOut(b.comp) }
        }
        _ = putDraftBack()  // it stays in its file when this fails
        if let b = returnTo { AXUIElementPerformAction(b.entry, kAXPressAction as CFString) }
        if let w = small { AXUIElementSetAttributeValue(w, kAXMinimizedAttribute as CFString, kCFBooleanTrue) }
        exit(7)
    }
    cutOff.resume()
}

func finish(_ obj: [String: Any], _ code: Int32 = 0) -> Never {
    stay()
    lastWord = obj
    lentNow?.giveBack()
    inBox = nil  // what stands there from now on is theirs
    let draftFile = putDraftBack()  // while its own conversation is still the one on screen
    if let b = returnTo {
        returnTo = nil
        let ours = shownSessionId(b.win)
        usleep(250_000)
        // The page changes a moment after the press. Until it has, its address still names the conversation we are
        // leaving, and the next command would believe that and type into the other one.
        if AXUIElementPerformAction(b.entry, kAXPressAction as CFString) == .success {
            for _ in 0..<40 {
                usleep(50_000)
                if shownSessionId(b.win) != ours { break }
            }
        }
    }
    restoreScreen()
    var out = obj
    if !draftFile.isEmpty { out["draftFile"] = draftFile }
    out["frontmostUnchanged"] = !screen.used
    stay()
    said = true
    jsonPrint(out)
    exit(code)
}

func needScreen(_ why: String) {
    if !allowForeground {
        finish(["ok": false, "code": "needs_foreground", "error": why], 6)
    }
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
        finish(["ok": false, "code": "ax_not_trusted", "error": "macOS 辅助功能权限未授予"], 2)
    }
    guard let app = findApp(bundleId) else {
        finish(["ok": false, "code": "app_not_running", "error": "\(label) 未运行"], 2)
    }
    if manualAX {
        // Chromium builds the page's tree the first time this is set and keeps it: wait only while there is none.
        enableManualAX(app.processIdentifier)
        let wasOn = snapshotOn
        snapshotOn = false
        for _ in 0..<12 where !hasPageTree(app) { usleep(30_000) }
        snapshotOn = wasOn
    }
    return app
}

func hasPageTree(_ app: NSRunningApplication) -> Bool {
    guard let win = primaryWindow(app) else { return true }
    var found = false
    walkBFS(win, maxNodes: 120, maxDepth: 12) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXWebArea",
           let kids = copyAttr(el, kAXChildrenAttribute) as? [AXUIElement], !kids.isEmpty {
            found = true
            return false
        }
        return true
    }
    return found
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
        stay()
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
                stay()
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
            stay()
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
        finish(["ok": false, "code": "missing_text_file", "error": "Missing --text-file"], 1)
    }
    do {
        let txt = try String(contentsOfFile: f, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        if txt.isEmpty && !allowEmpty {
            finish(["ok": false, "code": "empty_text", "error": "消息内容为空"], 1)
        }
        return txt
    } catch {
        if allowEmpty { return "" }
        finish(["ok": false, "code": "read_text_failed", "error": "\(error)"], 1)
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

// The clipboard, lent for one paste. What is on it is handed over when the app asks for it, and only then does the
// user's own content come back: after a fixed wait, a slow app would have pasted that instead.
final class Lent: NSObject, NSPasteboardItemDataProvider {
    private let pb: NSPasteboard
    private let own: [[NSPasteboard.PasteboardType: Data]]
    private var data: [NSPasteboard.PasteboardType: Data] = [:]
    private var mark: Int
    private var taken = false
    private let lock = NSLock()

    init(_ pb: NSPasteboard = .general) {
        self.pb = pb
        own = snapshotPasteboard(pb)
        mark = pb.changeCount
        super.init()
        lentNow = self
    }

    func pasteboard(_ pasteboard: NSPasteboard?, item: NSPasteboardItem, provideDataForType type: NSPasteboard.PasteboardType) {
        guard let d = data[type] else { return }
        item.setData(d, forType: type)
        taken = true
    }

    // Offers it, has the app paste, and waits until the app has fetched it.
    func paste(_ what: [NSPasteboard.PasteboardType: Data], into appEl: AXUIElement) -> String? {
        data = what
        let item = NSPasteboardItem()
        item.setDataProvider(self, forTypes: Array(what.keys))
        item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
        item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
        lock.lock()
        if cut { lock.unlock(); stay() }
        pb.prepareForNewContents(with: .currentHostOnly)  // not to the user's other devices either
        pb.writeObjects([item])
        mark = pb.changeCount
        lock.unlock()
        taken = false
        usleep(80_000)
        if let mi = findPasteMenuItem(appEl), copyBool(mi, kAXEnabledAttribute) ?? true,
           AXUIElementPerformAction(mi, kAXPressAction as CFString) == .success, fetched(within: 2.5) {
            return "ax_menu_paste"
        }
        postGlobalCmdV()
        return fetched(within: 2.5) ? "cmd_v_hid" : nil
    }

    private func fetched(within seconds: Double) -> Bool {
        let end = Date(timeIntervalSinceNow: seconds)
        while !taken && Date() < end {
            if !RunLoop.current.run(mode: .default, before: Date(timeIntervalSinceNow: 0.03)) { usleep(5_000) }
        }
        return taken
    }

    // Someone copied something meanwhile: that is theirs, leave it.
    func giveBack() {
        lentNow = nil
        lock.lock()
        if pb.changeCount == mark { restorePasteboard(pb, own) }
        mark = -1
        lock.unlock()
    }
}

// The text shows up in the box a moment after the app has fetched it.
func boxShows(_ el: AXUIElement, _ text: String, within seconds: Double) -> String {
    let want = squash(String(text.prefix(40)))
    let end = Date(timeIntervalSinceNow: seconds)
    var v = ""
    repeat {
        usleep(80_000)
        v = (copyString(el, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    } while !squash(v).contains(want) && Date() < end
    return v
}

func postGlobalCmdV() {
    if let down = CGEvent(keyboardEventSource: nil, virtualKey: 9, keyDown: true),
       let up = CGEvent(keyboardEventSource: nil, virtualKey: 9, keyDown: false) {
        down.flags = .maskCommand
        up.flags = .maskCommand
        stay()
        down.post(tap: .cghidEventTap)
        usleep(25_000)
        up.post(tap: .cghidEventTap)
        usleep(35_000)
    }
}

// Some web buttons (Codex's stop button) offer no press action, yet answer a press with "success".
func press(_ el: AXUIElement) -> Bool {
    return copyActions(el).contains(kAXPressAction) && AXUIElementPerformAction(el, kAXPressAction as CFString) == .success
}

func clickCenter(_ comp: AXUIElement) {
    guard let f = copyFrame(comp), f.width > 10, f.height > 10 else { return }
    let pt = CGPoint(x: f.midX, y: f.midY)
    if let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left),
       let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) {
        stay()
        down.post(tap: .cghidEventTap)
        usleep(20_000)
        up.post(tap: .cghidEventTap)
        usleep(80_000)
    }
}

func bringUp(_ app: NSRunningApplication, _ win: AXUIElement) {
    if !screen.used {
        screen.used = true
        screen.mouse = CGEvent(source: nil)?.location
        let front = frontApp()
        if front?.processIdentifier != app.processIdentifier { screen.prevApp = front }
    }
    if copyBool(win, kAXMinimizedAttribute) == true {
        screen.reminimize = win
        AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
        usleep(380_000)
    }
    activateAndWait(app)
    AXUIElementSetAttributeValue(win, kAXMainAttribute as CFString, kCFBooleanTrue)
    AXUIElementPerformAction(win, kAXRaiseAction as CFString)
    usleep(120_000)
}

// A minimized window's contents are frozen (nothing typed, sent or finished shows up in the tree), so it cannot be
// worked on blind. Covered windows are fine.
func requireLiveWindow(_ app: NSRunningApplication, _ win: AXUIElement, label: String) {
    if copyBool(win, kAXMinimizedAttribute) == true {
        needScreen("\(label) 窗口是最小化的，要弹出一下才能操作")
        bringUp(app, win)
    }
}

/// Behind the words that are in the box already: a click puts the caret among them.
func caretToEnd(_ pid: pid_t, _ el: AXUIElement) {
    let n = ((copyString(el, kAXValueAttribute) ?? "") as NSString).length
    if n == 0 { return }
    var end = CFRange(location: n, length: 0)
    if let v = AXValueCreate(.cfRange, &end), AXUIElementSetAttributeValue(el, kAXSelectedTextRangeAttribute as CFString, v) == .success {
        usleep(40_000)
        var now = CFRange()
        if let got = copyAttr(el, kAXSelectedTextRangeAttribute), CFGetTypeID(got) == AXValueGetTypeID(), AXValueGetValue(got as! AXValue, .cfRange, &now), now.location >= n - 1 { return }
    }
    postKey(pid, keyCode: 125, flags: .maskCommand)
    usleep(40_000)
}

func pasteImagesIntoApp(app: NSRunningApplication, appEl: AXUIElement, win: AXUIElement, comp: AXUIElement, imagePaths: [String]) -> (pasted: Int, method: String) {
    if imagePaths.isEmpty { return (0, "none") }
    needScreen("粘贴图片要弹出一下电脑窗口")
    let lent = Lent()
    bringUp(app, win)
    defer { lent.giveBack() }

    AXUIElementPerformAction(comp, kAXPressAction as CFString)
    AXUIElementSetAttributeValue(comp, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    clickCenter(comp)
    usleep(120_000)
    caretToEnd(app.processIdentifier, comp)
    var pasted = 0
    var method = "none"
    for path in imagePaths {
        guard let raw = try? Data(contentsOf: URL(fileURLWithPath: path)), let img = NSImage(data: raw), let tiff = img.tiffRepresentation else { break }
        // The picture alone, no file: editors would attach its name instead of a thumbnail.
        var what: [NSPasteboard.PasteboardType: Data] = [.tiff: tiff]
        what[.png] = path.lowercased().hasSuffix(".png") ? raw : NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:])
        guard let how = lent.paste(what, into: appEl) else { break }
        method = how
        pasted += 1
        usleep(600_000)  // the app makes a thumbnail of it
    }
    return (pasted, method)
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

func submitElectronComposer(_ pid: pid_t, _ win: AXUIElement, _ input: AXUIElement, _ originalText: String, hasImages: Bool = false) -> (submitted: Bool, submitMethod: String) {
    var submitMethod = "button"
    let hadStopBefore = hasStopButton(win)
    let sendBtnOpt = findElectronSendButton(win)
    let hadSendBtn = sendBtnOpt != nil
    let hadFiles = hasImages && originalText.isEmpty && !filesInBox(input).isEmpty
    if let sendBtn = sendBtnOpt {
        if !press(sendBtn) {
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
    var answers = 0
    for _ in 0..<18 {
        usleep(100_000)
        // After a stop Codex asks whether to drop what is still queued; its dialog hides the rest of the page. The buttons
        // take nothing but the mouse, so the window has to be in front, and a click may come before the dialog is ready.
        if answers < 4 && findElectronComposer(win) == nil, let yes = findByDescExact(win, ["发送消息", "Send message"], requirePress: false) {
            answers += 1
            if !press(yes) && allowForeground, let app = NSRunningApplication(processIdentifier: pid) {
                bringUp(app, win)
                usleep(120_000)
                clickCenter(yes)
            }
            usleep(200_000)
            continue
        }
        if !hadStopBefore && hasStopButton(win) {
            return (true, submitMethod)
        }
        if !prefix.isEmpty {
            // A text box that cannot be found is no proof of anything.
            guard let shown = copyString(input, kAXValueAttribute) ?? findElectronComposer(win).flatMap({ copyString($0, kAXValueAttribute) }) else { continue }
            if !shown.contains(prefix) {
                return (true, submitMethod)
            }
        } else if hasImages {
            if hasStopButton(win) || (hadSendBtn && findElectronSendButton(win) == nil) || (hadFiles && filesInBox(input).isEmpty) {
                return (true, submitMethod)
            }
        }
    }
    return (false, submitMethod)
}

func pasteTextFallbackAndSubmit(app: NSRunningApplication, appEl: AXUIElement, win: AXUIElement, comp: AXUIElement, text: String, hasImages: Bool, stillThere: () -> Bool) -> (submitted: Bool, method: String) {
    let lent = Lent()
    bringUp(app, win)
    defer { lent.giveBack() }

    let hadStopBefore = hasStopButton(win)
    AXUIElementPerformAction(comp, kAXPressAction as CFString)
    AXUIElementSetAttributeValue(comp, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    clickCenter(comp)
    usleep(90_000)

    let prefix = String(text.prefix(min(10, text.count)))
    let curVal = (copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    var method = "fallback_active_submit"
    if !text.isEmpty && (curVal.isEmpty || !curVal.contains(prefix)) {
        // An empty box would look like a message that went out.
        guard lent.paste([.string: Data(text.utf8)], into: appEl) != nil, squash(boxShows(comp, text, within: 1.5)).contains(squash(text)) else {
            return (false, "paste_failed")
        }
        method = "fallback_paste_submit"
    }

    if !stillThere() { return (false, "strayed") }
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
        finish(["ok": false, "code": "no_window", "error": "Claude 主窗口未打开", "running": true], 2)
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
        "activeSession": shownSessionId(win),
        "minimized": minimized,
        "hasComposer": comp != nil,
        "inputEmpty": val.isEmpty,
        "hasSendButton": findElectronSendButton(win) != nil,
        "generating": hasStopButton(win),
        "sidebar": sidebar,
        "frontmost": frontmostInfo(),
    ])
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
        finish(["ok": false, "code": "no_window", "error": "Codex 主窗口未打开", "running": true], 2)
    }
    let wTitle = shownTitle(win)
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

// MARK: - Which conversation is on screen

// Claude and Antigravity put the conversation id in the page address; that is the only thing trusted for them.
func pageAddresses(_ win: AXUIElement) -> [String] {
    var out: [String] = []
    walkBFS(win, maxNodes: 400, maxDepth: 14) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXWebArea", let u = copyAttr(el, kAXURLAttribute) as? URL {
            out.append(u.absoluteString)
        }
        return true
    }
    return out
}

func shownSessionId(_ win: AXUIElement) -> String {
    for u in pageAddresses(win) {
        for marker in ["/epitaxy/", "/c/"] {
            if let r = u.range(of: marker) {
                let id = u[r.upperBound...].prefix { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" }
                if !id.isEmpty { return String(id) }
            }
        }
    }
    return ""
}

/// The conversation on screen, for an app that has no address for it. Its page says so; the window did as well, until the
/// Codex of December 2026 began to name it after the app.
func shownTitle(_ win: AXUIElement) -> String {
    var page = ""
    walkBFS(win, maxNodes: 400, maxDepth: 14) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXWebArea" {
            page = (copyString(el, kAXTitleAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return page.isEmpty
    }
    return page.isEmpty ? copyString(win, kAXTitleAttribute) ?? "" : page
}

func sameTitle(_ a: String, _ b: String) -> Bool {
    func norm(_ s: String) -> String {
        s.components(separatedBy: .whitespacesAndNewlines).filter { !$0.isEmpty }.joined(separator: " ").lowercased()
    }
    let x = norm(a), y = norm(b)
    return !x.isEmpty && x == y
}

// Switching the page under somebody who is working in that very app is worse than sending a little later.
func refuseIfInUse(_ app: NSRunningApplication, label: String) {
    if userIdleSeconds() < 3.0 && frontApp()?.processIdentifier == app.processIdentifier && !allowForeground {
        finish(["ok": false, "code": "user_active", "error": "正在电脑上使用 \(label)"], 6)
    }
}

// Show the wanted conversation; finish() goes back to the one shown before, however this ends.
func showSession(_ app: NSRunningApplication, _ win: AXUIElement, label: String, id: String, title: String) {
    if shownSessionId(win) == id { return }
    refuseIfInUse(app, label: label)
    var back: AXUIElement? = nil
    var hits: [(AXUIElement, String)] = []
    walkBFS(win, maxNodes: 5500, maxDepth: 45) { el, _ in
        let role = copyString(el, kAXRoleAttribute) ?? ""
        guard role == "AXLink" || role == "AXButton" else { return true }
        if role == "AXLink", let u = copyAttr(el, kAXURLAttribute) as? URL, u.absoluteString.contains("/c/\(id)") {
            hits.insert((el, ""), at: 0)
            return true
        }
        let t = copyString(el, kAXTitleAttribute) ?? ""
        let text = (t.isEmpty ? (copyString(el, kAXDescriptionAttribute) ?? "") : t).trimmingCharacters(in: .whitespacesAndNewlines)
        if role == "AXLink" && (copyString(el, "AXARIACurrent") ?? "") == "page" { back = el }
        // The label is the title plus a status word ("… Running"); the id check below decides, not the label.
        if role == "AXLink" && !title.isEmpty && (sameTitle(text, title) || text.hasPrefix(title)) { hits.append((el, text)) }
        return true
    }
    hits.sort { $0.1.count < $1.1.count }
    for (el, _) in hits.prefix(6) {
        AXUIElementPerformAction(el, kAXPressAction as CFString)
        for _ in 0..<16 {
            usleep(100_000)
            if shownSessionId(win) == id {
                usleep(150_000)
                returnTo = back.map { ($0, win) }
                return
            }
        }
    }
    if !hits.isEmpty, let b = back { AXUIElementPerformAction(b, kAXPressAction as CFString) }
    finish(["ok": false, "code": "session_not_in_sidebar", "error": "\(label) 侧边栏里没有这个会话，请先在电脑上打开它"], 4)
}

// MARK: - Typing into a text box and sending

func squash(_ s: String) -> String {
    return String(s.unicodeScalars.filter { !CharacterSet.whitespacesAndNewlines.contains($0) && $0.value != 0x200B && $0.value != 0xFEFF })
}

struct Delivery {
    var sent = false
    var strayed = false  // the window went to another conversation while we were typing; nothing was sent
    var inject = "none"
    var submit = "none"
    var paste = "none"
    var pasted = 0
    var info: [String: Any] {
        return ["injectMethod": inject, "submitMethod": submit, "pasteMethod": paste, "pastedImages": pasted]
    }
}

func deliver(_ app: NSRunningApplication, _ appEl: AXUIElement, _ win: AXUIElement, label: String, session id: String = "", notIn: String = "",
             composer: @escaping (AXUIElement) -> AXUIElement?, text: String, images: [String], forceClear: Bool) -> Delivery {
    var d = Delivery()
    // Asked again right before sending: a message in the wrong conversation is worse than one that is late.
    func stillThere() -> Bool {
        if id.isEmpty && notIn.isEmpty { return true }
        let shown = shownSessionId(win)
        return (id.isEmpty || shown == id) && (notIn.isEmpty || shown != notIn)
    }
    var box = composer(win)
    if box == nil {  // most likely behind a dialog somebody left open
        postKey(app.processIdentifier, keyCode: 53)
        usleep(400_000)
        box = composer(win)
    }
    guard let comp = box else {
        finish(["ok": false, "code": "composer_not_found", "error": "未找到 \(label) 输入框，可能有弹窗挡着"], 4)
    }
    if !filesInBox(comp).isEmpty {
        finish(["ok": false, "code": "draft_files", "error": "电脑的 \(label) 输入框里放着没发的图片或文件，先在电脑上发掉或拿掉再发"], 3)
    }
    let existing = (copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !existing.isEmpty && !forceClear && isBeingWritten(app) {
        finish(["ok": false, "code": "draft_protected", "error": "\(label) 输入框里正有人在写", "existingChars": existing.count], 3)
    }
    if !existing.isEmpty {
        refuseIfInUse(app, label: label)
        setDraftAside(comp, restore: electronDraftRestorer(app, win, composer))
    }
    inBox = (comp, text, !images.isEmpty)
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: comp, imagePaths: images)
        d.pasted = pr.pasted
        d.paste = pr.method
        if pr.pasted < images.count {
            takeFilesOut(comp)
            finish(["ok": false, "code": "image_failed", "error": "图片没能贴进 \(label)"], 5)
        }
    }
    let want = squash(text)
    var typed = true
    if !text.isEmpty {
        let inj = injectIntoElectronInput(app.processIdentifier, comp, text)
        d.inject = inj.method
        // Compare the whole text: a long message cut in half must not go out.
        typed = squash(inj.actual).contains(want)
    }
    func takeBack() -> Delivery {
        for c in [comp, composer(win)].compactMap({ $0 }) where !want.isEmpty && squash(copyString(c, kAXValueAttribute) ?? "").contains(want) {
            AXUIElementSetAttributeValue(c, kAXValueAttribute as CFString, "" as CFTypeRef)
        }
        if d.pasted > 0 { takeFilesOut(comp) }
        inBox = nil
        d.strayed = true
        return d
    }
    if !stillThere() { return takeBack() }
    if typed {
        pressed = true
        let sub = submitElectronComposer(app.processIdentifier, win, comp, text, hasImages: d.pasted > 0)
        d.sent = sub.submitted
        d.submit = sub.submitMethod
    }
    if !d.sent {
        // Never leave our own text behind: it would look like the user's draft and block every later message.
        if !text.isEmpty && (!typed || !allowForeground) {
            AXUIElementSetAttributeValue(comp, kAXValueAttribute as CFString, "" as CFTypeRef)
        }
        if !text.isEmpty {
            needScreen("\(label) 没有在后台接收，要弹出一下电脑窗口")
        }
        if !stillThere() { return takeBack() }
        pressed = true
        let fb = pasteTextFallbackAndSubmit(app: app, appEl: appEl, win: win, comp: comp, text: text, hasImages: d.pasted > 0, stillThere: stillThere)
        if fb.method == "strayed" { return takeBack() }
        if fb.method == "paste_failed" {
            _ = takeBack()
            AXUIElementSetAttributeValue(comp, kAXValueAttribute as CFString, "" as CFTypeRef)
            finish(["ok": false, "code": "fill_failed", "error": "文字没有填进 \(label) 的输入框，没有发"], 5)
        }
        d.sent = fb.submitted
        d.submit = fb.method
    }
    return d
}

// Shows the conversation and sends into it; starts over when somebody switches the page in between.
func deliverInto(_ id: String, _ app: NSRunningApplication, _ appEl: AXUIElement, _ win: AXUIElement, label: String,
                 composer: @escaping (AXUIElement) -> AXUIElement?, text: String, images: [String]) -> Delivery {
    for _ in 0..<3 {
        showSession(app, win, label: label, id: id, title: argText("--title"))
        let d = deliver(app, appEl, win, label: label, session: id, composer: composer, text: text, images: images, forceClear: hasFlag("--force-clear"))
        if !d.strayed { return d }
        usleep(400_000)
    }
    finish(["ok": false, "code": "page_changed", "error": "电脑上的 \(label) 正在来回切换会话，这条没有发"], 4)
}

func finishDelivery(_ d: Delivery, label: String, transport: String, extra: [String: Any] = [:]) -> Never {
    var out: [String: Any] = [
        "ok": d.sent,
        "code": d.sent ? "sent" : "submit_unconfirmed",
        "transport": transport,
        "error": d.sent ? "" : "没能确认 \(label) 已发出，请看一眼电脑",
    ]
    out.merge(d.info) { a, _ in a }
    out.merge(extra) { a, _ in a }
    finish(out, d.sent ? 0 : 5)
}

func openWindow(_ bundleId: String, label: String, manualAX: Bool, exclude: Set<String> = []) -> (NSRunningApplication, AXUIElement, AXUIElement) {
    let app = requireTrustedApp(bundleId, label: label, manualAX: manualAX)
    guard let win = primaryWindow(app, excludeTitles: exclude) else {
        finish(["ok": false, "code": "no_window", "error": "\(label) 主窗口未打开"], 2)
    }
    return (app, AXUIElementCreateApplication(app.processIdentifier), win)
}

func argText(_ flag: String) -> String {
    return (argValue(flag) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
}

// Puts a draft back into a web text box, but only into an empty one.
func electronDraftRestorer(_ app: NSRunningApplication, _ win: AXUIElement, _ composer: @escaping (AXUIElement) -> AXUIElement?) -> (String) -> Bool {
    return { text in
        guard let c = composer(win), (copyString(c, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
        return squash(injectIntoElectronInput(app.processIdentifier, c, text).actual) == squash(text)
    }
}

func runClaudeSend() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let id = argText("--session")
    if id.isEmpty { finish(["ok": false, "code": "missing_session", "error": "缺少会话编号"], 1) }
    sending = true
    let (app, appEl, win) = openWindow(claudeBundleId, label: "Claude", manualAX: true)
    requireLiveWindow(app, win, label: "Claude")
    let d = deliverInto(id, app, appEl, win, label: "Claude", composer: findElectronComposer, text: text, images: images)
    finishDelivery(d, label: "Claude", transport: "claude_desktop_ax", extra: ["switchedSession": returnTo != nil])
}

// Messages queued for the end of the turn, in a list above Claude's text box: one shows with its buttons beside it,
// several fold into a button that opens the list, each with a menu of its own.
struct QueuedRow {
    var text: String
    var buttons: [AXUIElement]
    var menu: AXUIElement?
}

func nameOf(_ el: AXUIElement) -> String {
    let t = copyString(el, kAXTitleAttribute) ?? ""
    return (t.isEmpty ? (copyString(el, kAXDescriptionAttribute) ?? "") : t).trimmingCharacters(in: .whitespacesAndNewlines)
}

func copyChildren(_ el: AXUIElement) -> [AXUIElement] {
    return (copyAttr(el, kAXChildrenAttribute) as? [AXUIElement]) ?? []
}

func findNamed(_ win: AXUIElement, role: String, _ match: (String) -> Bool) -> AXUIElement? {
    var hit: AXUIElement? = nil
    walkBFS(win, maxNodes: 6000, maxDepth: 55) { el, _ in
        guard (copyString(el, kAXRoleAttribute) ?? "") == role else { return true }
        if match(nameOf(el)) || (role == "AXStaticText" && match(copyString(el, kAXValueAttribute) ?? "")) { hit = el }
        return hit == nil
    }
    return hit
}

func claudeQueuedRows(_ win: AXUIElement) -> [QueuedRow] {
    func row(_ parts: [AXUIElement]) -> QueuedRow? {
        let words = parts.filter { copyString($0, kAXRoleAttribute) == "AXStaticText" }.compactMap { copyString($0, kAXValueAttribute) }
        guard let text = words.first, !text.isEmpty else { return nil }
        return QueuedRow(text: text, buttons: parts.filter { copyString($0, kAXRoleAttribute) == "AXButton" },
                         menu: parts.first { copyString($0, kAXRoleAttribute) == "AXPopUpButton" })
    }
    func all(_ el: AXUIElement) -> [AXUIElement] {
        var out: [AXUIElement] = []
        walkBFS(el, maxNodes: 60, maxDepth: 6) { e, _ in out.append(e); return true }
        return out
    }
    if let list = findNamed(win, role: "AXList", { $0 == "Queued messages" }) {
        return copyChildren(list).compactMap { row(all($0)) }
    }
    if let head = findNamed(win, role: "AXStaticText", { $0 == "1 message queued" }), let parent = copyAttr(head, kAXParentAttribute) {
        let kids = copyChildren(parent as! AXUIElement)
        if let i = kids.firstIndex(where: { CFEqual($0, head) }) { return row(Array(kids[(i + 1)...].prefix(8))).map { [$0] } ?? [] }
    }
    return []
}

func runClaudeWaiting() {
    let id = argText("--session")
    if id.isEmpty { finish(["ok": false, "code": "missing_session", "error": "缺少会话编号"], 1) }
    let (app, _, win) = openWindow(claudeBundleId, label: "Claude", manualAX: true)
    requireLiveWindow(app, win, label: "Claude")
    showSession(app, win, label: "Claude", id: id, title: argText("--title"))
    var opened = false
    if let fold = findNamed(win, role: "AXButton", { $0.range(of: #"^\d+ messages queued"#, options: .regularExpression) != nil }) {
        opened = press(fold)
        for _ in 0..<10 where findNamed(win, role: "AXList", { $0 == "Queued messages" }) == nil { usleep(80_000) }
    }
    func done(_ out: [String: Any], _ code: Int32 = 0) -> Never {
        if opened, let fold = findNamed(win, role: "AXButton", { $0 == "Collapse queued messages" }) { _ = press(fold) }
        finish(out, code)
    }
    var rows = claudeQueuedRows(win)
    let doing = argText("--do")
    if !doing.isEmpty {
        let label = doing == "send" ? "Send now" : "Remove from queue"
        let want = squash(readTextArg(allowEmpty: false))
        guard let row = rows.first(where: { squash($0.text) == want }) else {
            done(["ok": false, "code": "queue_item_not_found", "error": "电脑上已经没有这条排队了"], 4)
        }
        var button = row.buttons.first { nameOf($0) == label }
        if button == nil, let menu = row.menu, press(menu) {
            for _ in 0..<10 where button == nil {
                usleep(80_000)
                button = findNamed(win, role: "AXMenuItem", { $0 == label })
            }
        }
        guard let b = button, shownSessionId(win) == id, press(b) else {
            done(["ok": false, "code": "action_not_found", "error": "电脑上没找到「\(label)」按钮"], 4)
        }
        usleep(200_000)
        rows.removeAll { squash($0.text) == want }
    }
    done(["ok": true, "waiting": rows.map { $0.text }])
}

func runClaudeNew() {
    let label = "Claude", tool = "claude"
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    sending = true
    let (app, appEl, win) = openWindow(claudeBundleId, label: label, manualAX: true)
    requireLiveWindow(app, win, label: label)
    refuseIfInUse(app, label: label)
    let was = shownSessionId(win)
    var back: AXUIElement? = nil
    walkBFS(win, maxNodes: 4000, maxDepth: 45) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXLink" && (copyString(el, "AXARIACurrent") ?? "") == "page" {
            back = el
            return false
        }
        return true
    }
    guard let newBtn = findByDescExact(win, ["New", "New session", "新建"], requirePress: true, maxNodes: 4000) else {
        finish(["ok": false, "code": "new_button_not_found", "error": "未找到 \(label) 新建对话按钮"], 4)
    }
    returnTo = back.map { ($0, win) }
    AXUIElementPerformAction(newBtn, kAXPressAction as CFString)
    usleep(550_000)
    // A busy computer changes the page later than that. What is typed before goes into the conversation that was open.
    for _ in 0..<30 where !was.isEmpty && shownSessionId(win) == was { usleep(100_000) }
    if !was.isEmpty && shownSessionId(win) == was {
        returnTo = nil
        finish(["ok": false, "code": "new_failed", "error": "点了新建，但电脑上的 \(label) 没有换到新对话，没有发"], 4)
    }
    let wantModel = argText("--model")
    var extra: [String: Any] = [:]
    if wantModel.isEmpty {
        extra["selectedModel"] = currentAppModelLabel(tool: tool, win: win)
    } else {
        let mr = setAppModel(tool: tool, app: app, appEl: appEl, win: win, target: wantModel)
        extra["selectedModel"] = mr.current
        if !mr.ok { extra["modelWarning"] = mr.error }
        usleep(220_000)
    }
    let d = deliver(app, appEl, win, label: label, notIn: was, composer: findElectronComposer, text: text, images: images, forceClear: false)
    if d.strayed {
        finish(["ok": false, "code": "page_changed", "error": "电脑上的 \(label) 刚好换到了别的会话，这条没有发"], 4)
    }
    if d.sent {
        // The app gives the conversation its id right after the first message; report it so the phone opens that one.
        for _ in 0..<12 {
            let id = shownSessionId(win)
            if id.count > 12 { extra["sessionId"] = id; break }
            usleep(150_000)
        }
    }
    finishDelivery(d, label: label, transport: "claude_desktop_ax", extra: extra)
}

func runCodexSend() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let title = argText("--title")
    sending = true
    let (app, appEl, win) = openWindow(codexBundleId, label: "Codex", manualAX: true)
    requireLiveWindow(app, win, label: "Codex")
    // Codex shows no conversation id; only the very conversation on screen, by exact title, is safe.
    guard sameTitle(shownTitle(win), title) else {
        finish(["ok": false, "code": "not_displayed", "error": "电脑上的 Codex 没显示这个会话，请先打开它"], 4)
    }
    let d = deliver(app, appEl, win, label: "Codex", composer: findElectronComposer, text: text, images: images, forceClear: hasFlag("--force-clear"))
    finishDelivery(d, label: "Codex", transport: "codex_desktop_ax")
}

func runAntigravitySend() {
    let images = imageArgs()
    let text = readTextArg(allowEmpty: !images.isEmpty)
    let id = argText("--session")
    if id.isEmpty { finish(["ok": false, "code": "missing_session", "error": "缺少会话编号"], 1) }
    sending = true
    let (app, appEl, win) = openWindow(antigravityBundleId, label: "Antigravity", manualAX: true)
    requireLiveWindow(app, win, label: "Antigravity")
    let d = deliverInto(id, app, appEl, win, label: "Antigravity", composer: findAntigravityComposer, text: text, images: images)
    finishDelivery(d, label: "Antigravity", transport: "antigravity_desktop_ax")
}

// Presses the stop button of the wanted conversation only. "--title"/"--session" say which one that is.
func runStop(bundleId: String, label: String, transport: String, manualAX: Bool, exclude: Set<String> = [],
             find: (AXUIElement) -> AXUIElement?) {
    let id = argText("--session")
    let title = argText("--title")
    let (app, _, win) = openWindow(bundleId, label: label, manualAX: manualAX, exclude: exclude)
    if manualAX && copyBool(win, kAXMinimizedAttribute) == true && id.isEmpty {
        finish(["ok": false, "code": "not_displayed", "error": "\(label) 窗口是最小化的"], 4)
    }
    if manualAX { requireLiveWindow(app, win, label: label) }
    if !id.isEmpty {
        showSession(app, win, label: label, id: id, title: title)
    } else if !title.isEmpty {
        var shown = manualAX ? shownTitle(win) : copyString(win, kAXTitleAttribute) ?? ""
        for p in ["Gemini - ", "Gemini — ", "Gemini – "] where shown.hasPrefix(p) { shown = String(shown.dropFirst(p.count)) }
        if !sameTitle(shown, title) {
            finish(["ok": false, "code": "not_displayed", "error": "电脑上的 \(label) 显示的不是这个会话，没有停止"], 4)
        }
    }
    var stop = find(win)
    let input = manualAX ? findElectronComposer(win) : findGeminiPrompt(win)
    var boxWasEmpty = input.map { (copyString($0, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty } ?? false
    // With a draft in the box these apps show "send" where the stop button would be.
    if stop == nil && manualAX, let comp = findElectronComposer(win),
       !(copyString(comp, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        refuseIfInUse(app, label: label)
        setDraftAside(comp, restore: electronDraftRestorer(app, win, findElectronComposer))
        boxWasEmpty = true
        for _ in 0..<8 where stop == nil {
            stop = find(win)
            if stop == nil { usleep(100_000) }
        }
    }
    if !id.isEmpty && shownSessionId(win) != id {
        finish(["ok": false, "code": "page_changed", "error": "电脑上刚好切到了别的会话，没有点停止，请再点一次"], 4)
    }
    guard let btn = stop else {
        finish(["ok": false, "code": "not_generating", "error": "\(label) 这个会话没有在生成", "transport": transport], 4)
    }
    if !press(btn) {
        needScreen("\(label) 的停止按钮要在屏幕上点")
        bringUp(app, win)
        clickCenter(find(win) ?? btn)
    }
    var out: [String: Any] = ["ok": true, "stopped": true, "transport": transport]
    // Stopped before any answer, the app takes the message out of the conversation and back into the text box. Left
    // there it would pass for somebody's draft and hold up the next message, so it goes back to where it was written.
    func box() -> (AXUIElement, String)? {
        guard let c = manualAX ? findElectronComposer(win) : findGeminiPrompt(win) else { return nil }
        return (c, (copyString(c, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines))
    }
    if boxWasEmpty {
        for _ in 0..<5 {
            usleep(120_000)
            guard let (c, text) = box(), !text.isEmpty else { continue }
            AXUIElementSetAttributeValue(c, kAXValueAttribute as CFString, "" as CFTypeRef)
            out["withdrawn"] = text
            break
        }
    }
    finish(out)
}

func runPresence() {
    jsonPrint(["ok": true, "idleSeconds": userIdleSeconds(), "locked": screenLocked(), "frontmost": frontmostInfo()])
}

// With --ask macOS shows its own window when the permission is missing, and puts the program on the list in System
// Settings, where only the switch is left to be turned on.
func runTrust() {
    let ask = CommandLine.arguments.contains("--ask")
    jsonPrint(["ok": true, "trusted": AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: ask] as CFDictionary)])
}

func runRunning() {
    let apps = NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular }.compactMap { $0.bundleIdentifier }
    jsonPrint(["ok": true, "trusted": AXIsProcessTrusted(), "apps": apps])
}

// For things only the app itself can do on screen (opening a Codex conversation by link): note how it was, put it back.
func runScreenSave() {
    let f = frontApp()
    let app = findApp(argText("--bundle"))
    let win = app.flatMap { primaryWindow($0) }
    let m = CGEvent(source: nil)?.location ?? .zero
    jsonPrint([
        "ok": true, "frontPid": Int(f?.processIdentifier ?? 0), "mouse": "\(Int(m.x)),\(Int(m.y))",
        "minimized": win.flatMap { copyBool($0, kAXMinimizedAttribute) } ?? false,
    ])
}

func runScreenRestore() {
    let app = findApp(argText("--bundle"))
    if hasFlag("--minimize"), let a = app, let win = primaryWindow(a) {
        AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, kCFBooleanTrue)
    }
    if let pid = Int32(argText("--pid")), pid > 0, pid != app?.processIdentifier, let prev = NSRunningApplication(processIdentifier: pid) {
        activateAndWait(prev)
    }
    jsonPrint(["ok": true, "frontmost": frontmostInfo()])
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

// The conversation is a list with one row per message. Rows scrolled out of view stay in the tree (with an empty frame),
// so a message keeps its place from the first to the last row: that place is its number.
func geminiRows(_ win: AXUIElement) -> [AXUIElement] {
    var rows: [AXUIElement] = []
    walkBFS(win, maxNodes: 1500, maxDepth: 14) { el, _ in
        if (copyString(el, kAXRoleAttribute) ?? "") == "AXOutline" { return true }  // the sidebar
        let kids = (copyAttr(el, kAXChildrenAttribute) as? [AXUIElement]) ?? []
        rows = kids.filter { (copyString($0, kAXRoleAttribute) ?? "") == "AXRow" }
        if let first = rows.first, (copyString(el, kAXRoleAttribute) ?? "") != "AXOutline", copyFrame(first) != nil { return false }
        rows = []
        return true
    }
    return rows
}

func isGeminiApproval(_ s: String) -> Bool {
    let low = s.lowercased()
    return s.contains("要授予对") || s.contains("要允许 Gemini") || low.contains("allow gemini") || low.contains("grant access")
}

func geminiMessage(_ row: AXUIElement, seq: Int) -> [String: Any]? {
    var heading = "", thinking = "", body: [String] = [], steps: [[String: Any]] = []
    var embedded = false, finished = false
    let transient: Set<String> = ["正在等待输入", "Waiting for input", "等待输入"]
    func visit(_ el: AXUIElement, _ depth: Int) {
        if depth > 14 { return }
        let desc = (copyString(el, kAXDescriptionAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let value = (copyString(el, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        switch copyString(el, kAXRoleAttribute) ?? "" {
        case "AXHeading":
            let t = desc.isEmpty ? (copyString(el, kAXTitleAttribute) ?? value) : desc
            if !t.isEmpty { heading += heading.isEmpty ? t : "\n" + t }
            return
        case "AXStaticText":  // its description is the Markdown source, its value the bare text
            let t = desc.isEmpty ? value : desc
            if !t.isEmpty && !transient.contains(t) { body.append(t) }
            return
        case "AXTextArea":  // code, tables and lists are embedded views that show up as placeholders
            if !value.isEmpty { body.append(value); embedded = true }
            return
        case "AXButton":
            let id = copyString(el, kAXIdentifierAttribute) ?? ""
            if id == "copy-button" {
                finished = true
            } else if id == "thinkingBubbleHeader" {
                if thinking.isEmpty { thinking = desc }
            } else if !value.isEmpty && !desc.isEmpty {
                steps.append(["tool": "Gemini", "summary": desc, "kind": "tool"])
            }
            return
        default:
            for c in (copyAttr(el, kAXChildrenAttribute) as? [AXUIElement]) ?? [] { visit(c, depth + 1) }
        }
    }
    visit(row, 0)
    if !heading.isEmpty && body.isEmpty && !finished { return ["seq": seq, "role": "user", "markdown": heading] }
    if !heading.isEmpty { body.insert("### " + heading, at: 0) }
    if body.isEmpty && steps.isEmpty && thinking.isEmpty { return nil }
    var out: [String: Any] = ["seq": seq, "role": "assistant", "markdown": body.joined(separator: "\n\n")]
    if !steps.isEmpty { out["steps"] = steps }
    if !thinking.isEmpty { out["thinking"] = thinking }
    if embedded { out["embedded"] = true }
    if finished { out["finished"] = true }
    return out
}

func inspectGeminiState(_ win: AXUIElement) -> (generating: Bool, approval: String, currentModel: String, messages: [[String: Any]]) {
    let currentModel = findById(win, "tab_stop_model_selector").flatMap { copyString($0, kAXDescriptionAttribute) } ?? ""
    var generating = false
    var approval = ""
    walkBFS(win, maxNodes: 3200, maxDepth: 32) { el, _ in
        guard (copyString(el, kAXRoleAttribute) ?? "") == "AXButton" else { return true }
        let id = copyString(el, kAXIdentifierAttribute) ?? ""
        let rawDesc = copyString(el, kAXDescriptionAttribute) ?? ""
        let desc = rawDesc.lowercased()
        let help = (copyString(el, kAXHelpAttribute) ?? "").lowercased()
        if approval.isEmpty && isGeminiApproval(rawDesc) { approval = rawDesc }
        if id.hasPrefix("tab_stop_") { return true }
        if ["stop_button", "stop-button", "stop_generation_button"].contains(id)
            || [desc, help].contains(where: { $0 == "停止" || $0 == "stop" || $0.contains("停止回答") || $0.contains("停止生成") }) {
            generating = true
        }
        return true
    }
    let msgs = geminiRows(win).enumerated().compactMap { geminiMessage($0.element, seq: $0.offset + 1) }
    if approval.isEmpty, let last = msgs.last?["markdown"] as? String, isGeminiApproval(last) { approval = last }
    return (generating, approval, currentModel, msgs)
}

// The answer's own copy button gives everything, including the code and tables the tree only marks with a placeholder.
func runGeminiCopy() {
    let seq = Int(argText("--seq")) ?? 0
    let (_, _, win) = openWindow(geminiBundleId, label: "Gemini", manualAX: false, exclude: geminiSettingsTitles)
    if !sameTitle(geminiShownTitle(win), argText("--title")) {
        finish(["ok": false, "code": "not_displayed", "error": "Gemini 显示的不是这个对话"], 4)
    }
    let rows = geminiRows(win)
    guard seq >= 1, seq <= rows.count, let btn = findById(rows[seq - 1], "copy-button") else {
        finish(["ok": false, "code": "copy_button_not_found", "error": "这条回答还没有复制按钮"], 4)
    }
    let pb = NSPasteboard.general
    let snap = snapshotPasteboard(pb)
    let before = pb.changeCount
    AXUIElementPerformAction(btn, kAXPressAction as CFString)
    for _ in 0..<50 where pb.changeCount == before { usleep(20_000) }
    guard pb.changeCount != before else {
        finish(["ok": false, "code": "copy_failed", "error": "没能复制这条回答"], 5)
    }
    let copied = pb.changeCount
    let html = pb.string(forType: .html) ?? ""
    let text = pb.string(forType: .string) ?? ""
    if pb.changeCount == copied { restorePasteboard(pb, snap) }  // else somebody copied something just now: that is theirs
    finish(["ok": true, "html": html, "text": text])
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
        finish(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开", "running": true], 2)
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
        finish(["ok": false, "code": "missing_title", "error": "Missing --title"], 1)
    }
    let (app, _, win) = openWindow(geminiBundleId, label: "Gemini", manualAX: false, exclude: geminiSettingsTitles)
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
        if sameTitle(raw, targetTitle) || sameTitle(parsed.title, targetTitle) {
            hit = el
            return false
        }
        return true
    }
    guard let btn = hit else {
        finish(["ok": false, "code": "session_not_found", "error": "在 Gemini 侧边栏未找到会话「\(targetTitle)」"], 4)
    }
    refuseIfInUse(app, label: "Gemini")
    _ = AXUIElementPerformAction(btn, kAXPressAction as CFString)
    var after = ""
    for _ in 0..<15 {
        usleep(120_000)
        after = geminiShownTitle(win)
        if sameTitle(after, targetTitle) { break }
    }
    let ok = sameTitle(after, targetTitle)
    finish(["ok": ok, "code": ok ? "" : "select_failed", "windowTitle": copyString(win, kAXTitleAttribute) ?? "Gemini",
            "error": ok ? "" : "Gemini 没能切换到「\(targetTitle)」"], ok ? 0 : 5)
}

func geminiShownTitle(_ win: AXUIElement) -> String {
    var t = copyString(win, kAXTitleAttribute) ?? ""
    for p in ["Gemini - ", "Gemini — ", "Gemini – "] where t.hasPrefix(p) { t = String(t.dropFirst(p.count)) }
    return t
}

func runGeminiRead() {
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        finish(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开"], 2)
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
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        finish(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开"], 2)
    }
    let title = argText("--title")
    if !title.isEmpty && !sameTitle(geminiShownTitle(win), title) {
        finish(["ok": false, "code": "not_displayed", "error": "Gemini 显示的不是「\(title)」，没有发送"], 4)
    }
    guard let input = findGeminiPrompt(win) else {
        finish(["ok": false, "code": "composer_not_found", "error": "未找到 Gemini 输入框"], 4)
    }
    if !filesInBox(input).isEmpty {
        finish(["ok": false, "code": "draft_files", "error": "电脑的 Gemini 输入框里放着没发的图片或文件，先在电脑上发掉或拿掉再发"], 3)
    }
    let existing = (copyString(input, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !existing.isEmpty && !forceClear && isBeingWritten(app) {
        finish(["ok": false, "code": "draft_protected", "error": "Gemini 输入框里正有人在写", "existingChars": existing.count], 3)
    }
    if !existing.isEmpty {
        refuseIfInUse(app, label: "Gemini")
        setDraftAside(input) { text in
            guard let c = findGeminiPrompt(win), (copyString(c, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
            return AXUIElementSetAttributeValue(c, kAXValueAttribute as CFString, text as CFTypeRef) == .success
        }
    }

    var pastedCount = 0
    var pasteMethod = "none"
    if !images.isEmpty {
        let pr = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: input, imagePaths: images)
        pastedCount = pr.pasted
        pasteMethod = pr.method
        if pr.pasted < images.count {
            takeFilesOut(input)
            finish(["ok": false, "code": "image_failed", "error": "图片没能贴进 Gemini"], 5)
        }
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
        finish(["ok": false, "code": "send_button_not_found", "error": "未找到 Gemini 发送按钮", "setErrorCode": Int(setErr.rawValue), "pasteMethod": pasteMethod, "pastedImages": pastedCount], 4)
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
    if !cleared && !text.isEmpty, let left = findGeminiPrompt(win), squash(copyString(left, kAXValueAttribute) ?? "") == squash(text) {
        AXUIElementSetAttributeValue(left, kAXValueAttribute as CFString, "" as CFTypeRef)
    }
    let sentOk = pErr == .success && cleared
    finish([
        "ok": pErr == .success && cleared,
        "code": (pErr == .success && cleared) ? "sent" : "submit_unconfirmed",
        "transport": "gemini_desktop_ax",
        "pasteMethod": pasteMethod,
        "pastedImages": pastedCount,
        "error": sentOk ? "" : "没能确认 Gemini 已发出，请看一眼电脑",
    ], sentOk ? 0 : 5)
}

func runGeminiNew() {
    let wantMode = (argValue("--mode") ?? "task").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let app = requireTrustedApp(geminiBundleId, label: "Gemini", manualAX: false)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: geminiSettingsTitles) else {
        finish(["ok": false, "code": "no_window", "error": "Gemini 主窗口未打开"], 2)
    }
    guard let btn = findByDescExact(win, ["发起新对话", "New chat", "Start new chat"], requirePress: true) else {
        finish(["ok": false, "code": "new_button_not_found", "error": "未找到 Gemini 新建对话按钮"], 4)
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
    for attempt in 0..<2 {
        if attempt == 1 {
            if !allowForeground { break }
            bringUp(app, win)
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
    }
    let finalLabel = currentAppModelLabel(tool: tool, win: win)
    return (false, finalLabel.isEmpty ? found.label : finalLabel, "切换 \(tool) 模型失败")
}

func runModelList() {
    let tool = (argValue("--tool") ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let live = hasFlag("--live")
    guard let info = bundleIdForTool(tool) else {
        finish(["ok": false, "error": "unknown tool: \(tool)"], 1)
    }
    let exclude = (tool == "gemini") ? geminiSettingsTitles : []
    let app = requireTrustedApp(info.bundleId, label: info.label, manualAX: info.manualAX)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: exclude) else {
        finish(["ok": false, "code": "no_window", "error": "\(info.label) 主窗口未打开", "models": []], 2)
    }
    let cur = currentAppModelLabel(tool: tool, win: win)
    var models: [String] = []
    // Opening the menu shows on that window: skip it while somebody works there, and it is useless on a minimized one.
    if live && copyBool(win, kAXMinimizedAttribute) != true || live && tool == "gemini" {
        refuseIfInUse(app, label: info.label)
        if tool == "gemini" {
            models = cycleGeminiModels(appEl: appEl, win: win)
        } else if let found = findModelPopUp(tool: tool, win: win) {
            let roots = openModelMenuRoots(app: app, appEl: appEl, win: win, btn: found.el)
            models = collectMenuItemsFrom(roots, tool: tool).map { $0.label }
            dismissMenuWithEsc(app.processIdentifier)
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
        finish(["ok": false, "error": "unknown tool: \(tool)"], 1)
    }
    let exclude = (tool == "gemini") ? geminiSettingsTitles : []
    let app = requireTrustedApp(info.bundleId, label: info.label, manualAX: info.manualAX)
    let appEl = AXUIElementCreateApplication(app.processIdentifier)
    guard let win = primaryWindow(app, excludeTitles: exclude) else {
        finish(["ok": false, "code": "no_window", "error": "\(info.label) 主窗口未打开"], 2)
    }
    let r = setAppModel(tool: tool, app: app, appEl: appEl, win: win, target: model)
    jsonPrint(["ok": r.ok, "tool": tool, "currentModel": r.current, "error": r.error])
    if !r.ok { exit(5) }
}

// MARK: - Antigravity Desktop (com.google.antigravity)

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
        finish(["ok": false, "code": "no_window", "error": "Antigravity 主窗口未打开", "running": true], 2)
    }
    let wTitle = copyString(win, kAXTitleAttribute) ?? ""
    let comp = findAntigravityComposer(win)
    let stopBtn = findAntigravityStopButton(win)
    let extra = collectAntigravityDesktopActions(win, comp: comp)
    jsonPrint([
        "ok": true,
        "running": true,
        "pid": Int(app.processIdentifier),
        "windowTitle": wTitle,
        "activeSession": shownSessionId(win),
        "minimized": copyBool(win, kAXMinimizedAttribute) ?? false,
        "generating": stopBtn != nil,
        "hasComposer": comp != nil,
        "selectedModel": extra.selectedModel,
        "desktopActions": extra.actions,
        "desktopQueued": extra.queued,
        "frontmost": frontmostInfo(),
    ])
}

func runAntigravityAction() {
    let label = argText("--label")
    if label.isEmpty { finish(["ok": false, "code": "missing_label", "error": "Missing --label"], 1) }
    let (app, _, win) = openWindow(antigravityBundleId, label: "Antigravity", manualAX: true)
    requireLiveWindow(app, win, label: "Antigravity")
    guard shownSessionId(win) == argText("--session") else {
        finish(["ok": false, "code": "not_displayed", "error": "电脑上已经换到别的会话了，没有点这个按钮"], 4)
    }
    let extra = collectAntigravityDesktopActions(win, comp: findAntigravityComposer(win))
    guard let pair = extra.elements.first(where: { $0.0 == label }) else {
        finish(["ok": false, "code": "action_not_found", "error": "当前桌面输入框附近未找到按钮「\(label)」"], 4)
    }
    let err = AXUIElementPerformAction(pair.1, kAXPressAction as CFString)
    finish(["ok": err == .success, "label": label, "transport": "antigravity_desktop_ax", "errorCode": Int(err.rawValue)], err == .success ? 0 : 5)
}

// MARK: - Dispatch

// MARK: - Any other app: hand over the control tree as it is, and act on one control of it.
// What each control is for is decided in Python (hub/uimap.py), so it can be corrected without touching this file.

let uiTreeAttrs: [String] = snapshotAttrs + ["AXDOMIdentifier", "AXPlaceholderValue", "AXSelected", "AXFocused", "AXExpanded"]

func uiApp() -> (NSRunningApplication, AXUIElement) {
    let bundle = argText("--bundle")
    guard AXIsProcessTrusted() else { finish(["ok": false, "code": "ax_not_trusted", "error": "macOS 辅助功能权限未授予"], 2) }
    guard let app = findApp(bundle) else { finish(["ok": false, "code": "app_not_running", "error": "软件没有打开"], 2) }
    enableManualAX(app.processIdentifier)
    return (app, AXUIElementCreateApplication(app.processIdentifier))
}

func uiWindow(_ app: NSRunningApplication) -> AXUIElement {
    let ws = appWindows(app)
    if let n = Int(argText("--window")), ws.indices.contains(n) { return ws[n] }
    guard let w = primaryWindow(app) else { finish(["ok": false, "code": "window_not_found", "error": "软件没有打开的窗口"], 3) }
    return w
}

func capped(_ s: String?, _ n: Int) -> String {
    guard let s = s else { return "" }
    return s.count > n ? String(s.prefix(n)) + "…" : s
}

func runUiApps() {
    var out: [[String: Any]] = []
    for a in NSWorkspace.shared.runningApplications where a.activationPolicy == .regular {
        guard let b = a.bundleIdentifier else { continue }
        out.append(["bundle": b, "name": a.localizedName ?? b, "path": a.bundleURL?.path ?? "", "pid": Int(a.processIdentifier)])
    }
    finish(["ok": true, "apps": out])
}

// One row per control: parent row, place among its siblings, then the texts and the frame. What is below the control at
// --leave <path> is left out: a long conversation, when only the text box and its buttons matter.
func runUiTree() {
    let (app, _) = uiApp()
    let started = Date()
    // Only Chromium has to be asked first and then builds its page's tree.
    let frameworks = (try? FileManager.default.contentsOfDirectory(atPath: (app.bundleURL?.path ?? "") + "/Contents/Frameworks")) ?? []
    if frameworks.contains(where: { $0.hasSuffix(" Framework.framework") || $0.contains("Helper") }) {
        for _ in 0..<14 where !hasPageTree(app) { usleep(40_000) }
    }
    let win = uiWindow(app)
    snapshotAttrs = uiTreeAttrs
    snapshotOn = true
    let maxNodes = Int(argText("--max")) ?? 9000
    var rows: [[Any]] = []
    let leave = argText("--leave").split(separator: ".").compactMap { Int($0) }
    var queue: [(AXUIElement, Int, Int, Int)] = [(win, -1, 0, 0)]  // the last one: how far along that path, -1 off it
    var head = 0
    var truncated = false
    while head < queue.count {
        if rows.count >= maxNodes || Date().timeIntervalSince(started) > 6.0 { truncated = true; break }
        let (el, parent, nth, along) = queue[head]
        head += 1
        let role = copyString(el, kAXRoleAttribute) ?? ""
        let f = copyFrame(el) ?? .zero
        var flags = 0
        if copyBool(el, kAXEnabledAttribute) == false { flags |= 1 }
        if copyBool(el, "AXSelected") == true { flags |= 2 }
        if copyBool(el, "AXFocused") == true { flags |= 4 }
        if copyBool(el, "AXExpanded") == true { flags |= 8 }
        let cur = copyString(el, "AXARIACurrent") ?? ""
        if !cur.isEmpty && cur != "false" { flags |= 16 }
        let url = role == "AXWebArea" || role == "AXLink" || role == "AXImage" ? ((copyAttr(el, kAXURLAttribute) as? URL)?.absoluteString ?? copyString(el, kAXURLAttribute) ?? "") : ""
        rows.append([
            parent, nth, role, copyString(el, kAXSubroleAttribute) ?? "", capped(copyString(el, kAXTitleAttribute), 400),
            capped(copyString(el, kAXDescriptionAttribute), 6000), capped(copyString(el, kAXValueAttribute), 24000), capped(copyString(el, kAXHelpAttribute), 200),
            copyString(el, kAXIdentifierAttribute) ?? "", copyString(el, "AXDOMIdentifier") ?? "",
            copyStrings(el, "AXDOMClassList").joined(separator: " "), capped(copyString(el, "AXPlaceholderValue"), 200), capped(url, 300),
            Int(f.minX), Int(f.minY), Int(f.width), Int(f.height), flags,
        ])
        let me = rows.count - 1
        if !leave.isEmpty && along == leave.count { continue }
        if let ch = copyAttr(el, kAXChildrenAttribute) as? [AXUIElement] {
            for (i, c) in ch.enumerated() { queue.append((c, me, i, along >= 0 && along < leave.count && leave[along] == i ? along + 1 : -1)) }
        }
    }
    finish(["ok": true, "rows": rows, "truncated": truncated, "ms": Int(Date().timeIntervalSince(started) * 1000),
            "window": copyString(win, kAXTitleAttribute) ?? "", "minimized": copyBool(win, kAXMinimizedAttribute) ?? false,
            "windows": appWindows(app).count, "name": app.localizedName ?? "", "pid": Int(app.processIdentifier)])
}

// A minimized window's contents are frozen. Show it for as long as the phone is looking, without taking the focus,
// and minimize it again afterwards.
func runUiLive() {
    let (app, _) = uiApp()
    let win = uiWindow(app)
    let was = copyBool(win, kAXMinimizedAttribute) ?? false
    let on = argText("--op") != "off"
    let front = frontApp()
    if was == on {
        AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, on ? kCFBooleanFalse : kCFBooleanTrue)
        usleep(450_000)
        // Bringing a window back may bring its app along: give the front back to whoever had it.
        if on, let f = front, f.processIdentifier != app.processIdentifier, frontApp()?.processIdentifier == app.processIdentifier { activateAndWait(f) }
    }
    finish(["ok": true, "wasMinimized": was])
}

func uiNames(_ el: AXUIElement) -> String {
    return [kAXTitleAttribute, kAXDescriptionAttribute].compactMap { copyString(el, $0) }.first { !$0.isEmpty } ?? ""
}

// Pages redraw while we look: follow the path, and when something else sits there now, take the only control of the
// same kind and name. Never guess between two.
func uiTarget(_ win: AXUIElement) -> AXUIElement {
    let role = argText("--role"), name = argText("--name")
    // A control without a name is told by where it was: pages are redrawn while an answer is written, and the button that
    // now has its number may be quite another one. A text box may have grown or shrunk.
    let box = role == "AXTextArea" || role == "AXTextField" ? [] : argText("--box").split(separator: ",").compactMap { Double($0) }
    func inPlace(_ el: AXUIElement) -> Bool {
        guard box.count == 4 else { return true }
        guard let f = copyFrame(el) else { return false }
        return abs(f.minX - box[0]) <= 24 && abs(f.minY - box[1]) <= 24 && abs(f.width - box[2]) <= 6 && abs(f.height - box[3]) <= 6
    }
    func same(_ el: AXUIElement) -> Bool {
        (copyString(el, kAXRoleAttribute) ?? "") == role && (name.isEmpty ? inPlace(el) : uiNames(el).hasPrefix(name))
    }
    var el: AXUIElement? = win
    for part in argText("--path").split(separator: ".") {
        guard let i = Int(part), let cur = el, let ch = copyAttr(cur, kAXChildrenAttribute) as? [AXUIElement], ch.indices.contains(i) else { el = nil; break }
        el = ch[i]
    }
    if let hit = el, same(hit) { return hit }
    var hits: [AXUIElement] = []
    if !name.isEmpty || box.count == 4 || role == "AXTextArea" || role == "AXTextField" {
        walkBFS(win, maxNodes: 9000, maxDepth: 80) { e, _ in
            if same(e) { hits.append(e) }
            return hits.count < 2
        }
    }
    guard hits.count == 1 else { finish(["ok": false, "code": "stale", "error": "界面刚变过，要重新识别"], 5) }
    return hits[0]
}

let uiKeys: [String: CGKeyCode] = ["return": 36, "escape": 53, "tab": 48, "delete": 51, "down": 125, "up": 126]

func runUiAct() {
    let op = argText("--op")
    let (app, appEl) = uiApp()
    let pid = app.processIdentifier
    let win = uiWindow(app)
    let el = uiTarget(win)
    if op == "value" {
        finish(["ok": true, "value": copyString(el, kAXValueAttribute) ?? ""])
    }
    requireLiveWindow(app, win, label: app.localizedName ?? "软件")
    switch op {
    case "press":
        if press(el) { finish(["ok": true, "how": "press"]) }
        if copyActions(el).contains("AXOpen"), AXUIElementPerformAction(el, "AXOpen" as CFString) == .success { finish(["ok": true, "how": "open"]) }
        needScreen("这个按钮只认鼠标")
        fallthrough
    case "click":
        needScreen("这个按钮只认鼠标")
        bringUp(app, win)
        AXUIElementPerformAction(el, "AXScrollToVisible" as CFString)
        usleep(120_000)
        guard let f = copyFrame(el), f.width > 2, f.height > 2 else { finish(["ok": false, "code": "not_visible", "error": "按钮不在屏幕上"], 5) }
        let pt = CGPoint(x: f.midX, y: f.midY)
        // The point must really be that control: another window or a dialog may cover it.
        var under: AXUIElement?
        AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(pt.x), Float(pt.y), &under)
        var owner: pid_t = 0
        if let u = under { AXUIElementGetPid(u, &owner) }
        guard owner == pid else { finish(["ok": false, "code": "covered", "error": "按钮被别的窗口挡住"], 5) }
        CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left)?.post(tap: .cghidEventTap)
        usleep(160_000)
        clickCenterAlways(pt)
        usleep(250_000)
        finish(["ok": true, "how": "click"])
    case "fill":
        let text = readTextArg(allowEmpty: true)
        if text.isEmpty {
            AXUIElementSetAttributeValue(el, kAXValueAttribute as CFString, "" as CFTypeRef)
            usleep(160_000)
            let left = (copyString(el, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)  // an empty rich text box holds a line break
            finish(["ok": left.isEmpty, "how": "clear", "value": left])
        }
        var got = injectIntoElectronInput(pid, el, text)
        if squash(got.actual) != squash(text) && allowForeground {
            bringUp(app, win)
            got = pasteInto(app, appEl, el, text)
        }
        let ok = squash(got.actual) == squash(text)
        if !ok { needScreen("后台填不进输入框") }
        finish(["ok": ok, "code": ok ? "" : "fill_failed", "error": ok ? "" : "文字没有填进输入框", "how": got.method, "value": got.actual])
    case "key":
        let parts = argText("--key").split(separator: "+").map(String.init)
        guard let last = parts.last, let code = uiKeys[last] else { finish(["ok": false, "code": "bad_key", "error": "不认识的按键"], 1) }
        var flags: CGEventFlags = []
        if parts.contains("cmd") { flags.insert(.maskCommand) }
        if parts.contains("shift") { flags.insert(.maskShift) }
        for _ in 0..<4 {
            AXUIElementSetAttributeValue(el, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            usleep(60_000)
            if copyBool(el, kAXFocusedAttribute) != false { break }
        }
        // Return pressed somewhere else could press anything.
        if copyBool(el, kAXFocusedAttribute) == false { finish(["ok": false, "code": "no_focus", "error": "没能把光标放进输入框"], 5) }
        postKey(pid, keyCode: code, flags: flags)
        finish(["ok": true, "how": "key"])
    case "images":
        needScreen("粘贴图片要用到剪贴板")
        bringUp(app, win)
        let r = pasteImagesIntoApp(app: app, appEl: appEl, win: win, comp: el, imagePaths: imageArgs())
        usleep(600_000)
        finish(["ok": r.pasted == imageArgs().count, "code": "image_failed", "how": r.method, "pasted": r.pasted])
    default:
        finish(["ok": false, "code": "bad_op", "error": op], 1)
    }
}

func clickCenterAlways(_ pt: CGPoint) {
    stay()
    for t in [CGEventType.leftMouseDown, .leftMouseUp] {
        CGEvent(mouseEventSource: nil, mouseType: t, mouseCursorPosition: pt, mouseButton: .left)?.post(tap: .cghidEventTap)
        usleep(30_000)
    }
}

func pasteInto(_ app: NSRunningApplication, _ appEl: AXUIElement, _ el: AXUIElement, _ text: String) -> (method: String, actual: String) {
    let lent = Lent()
    AXUIElementSetAttributeValue(el, kAXValueAttribute as CFString, "" as CFTypeRef)
    AXUIElementSetAttributeValue(el, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    clickCenter(el)
    let how = lent.paste([.string: Data(text.utf8)], into: appEl)
    let v = boxShows(el, text, within: how == nil ? 0 : 1.5)
    lent.giveBack()
    return (how ?? "paste", v)
}

giveBackWhenCutOff()
let cmd = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ""
snapshotOn = cmd.hasSuffix("-status") || cmd == "gemini-read" || (cmd == "model-list" && !hasFlag("--live"))
switch cmd {
case "windows": runWindows()
case "ui-apps": runUiApps()
case "ui-tree": runUiTree()
case "ui-act": runUiAct()
case "ui-live": runUiLive()
case "presence": runPresence()
case "trust": runTrust()
case "running": runRunning()
case "screen-save": runScreenSave()
case "screen-restore": runScreenRestore()
case "claude-status": runClaudeStatus()
case "claude-send": runClaudeSend()
case "claude-new": runClaudeNew()
case "claude-waiting": runClaudeWaiting()
case "claude-stop": runStop(bundleId: claudeBundleId, label: "Claude", transport: "claude_desktop_ax", manualAX: true, find: findStopButton)
case "codex-status": runCodexStatus()
case "codex-send": runCodexSend()

case "codex-stop": runStop(bundleId: codexBundleId, label: "Codex", transport: "codex_desktop_ax", manualAX: true, find: findStopButton)
case "gemini-status": runGeminiStatus()
case "gemini-read": runGeminiRead()
case "gemini-copy": runGeminiCopy()
case "gemini-send": runGeminiSend()
case "gemini-new": runGeminiNew()
case "gemini-mode": runGeminiMode()
case "gemini-select": runGeminiSelect()
case "model-list": runModelList()
case "model-set": runModelSet()
case "gemini-stop": runStop(bundleId: geminiBundleId, label: "Gemini", transport: "gemini_desktop_ax", manualAX: false, exclude: geminiSettingsTitles, find: findStopButton)
case "antigravity-status": runAntigravityStatus()
case "antigravity-send": runAntigravitySend()
case "antigravity-stop": runStop(bundleId: antigravityBundleId, label: "Antigravity", transport: "antigravity_desktop_ax", manualAX: true, find: findAntigravityStopButton)
case "antigravity-action": runAntigravityAction()
default:
    finish(["ok": false, "error": "unknown command: \(cmd)"], 1)
}
