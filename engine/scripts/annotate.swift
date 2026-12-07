// 在截图上画框和标签，给调试模式用：annotate 输入图 规格.json 输出图 [最大宽度]
// 规格 JSON：[{"x":..,"y":..,"w":..,"h":..,"label":"e3 点赞","style":"cand|chosen|tap|dim"}]，坐标是输入图的像素（左上角为原点）；
// style：cand 细蓝框、chosen 粗红框、tap 绿色十字（x,y 是点击点，w/h 忽略）、dim 灰框。输出 JPEG（后缀 .jpg）或 PNG。
// 编译：swiftc -O scripts/annotate.swift -o scripts/bin/annotate
import Foundation
import CoreGraphics
import CoreText
import ImageIO
import UniformTypeIdentifiers

let a = CommandLine.arguments
guard a.count >= 4 else { FileHandle.standardError.write("用法: annotate 输入图 规格.json 输出图 [最大宽度]\n".data(using: .utf8)!); exit(2) }
guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { exit(1) }
let spec = (try? JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: a[2])))) as? [[String: Any]] ?? []
let W = img.width, H = img.height
let cs = CGColorSpaceCreateDeviceRGB()
guard let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0, space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { exit(1) }
ctx.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H))
// 坐标系：CGContext 原点在左下，规格里原点在左上，转一下
func fy(_ y: Double, _ h: Double) -> Double { Double(H) - y - h }
func color(_ r: Double, _ g: Double, _ b: Double, _ al: Double = 1) -> CGColor { CGColor(colorSpace: cs, components: [r, g, b, al])! }
let fontSize = CGFloat(max(18, W / 48))
let font = CTFontCreateWithName("PingFang SC" as CFString, fontSize, nil)
func drawLabel(_ text: String, x: Double, y: Double, fg: CGColor, bg: CGColor) {
    let attrs: [CFString: Any] = [kCTFontAttributeName: font, kCTForegroundColorAttributeName: fg]
    let astr = CFAttributedStringCreate(nil, text as CFString, attrs as CFDictionary)!
    let line = CTLineCreateWithAttributedString(astr)
    let b = CTLineGetBoundsWithOptions(line, [])
    let pad = 3.0
    var px = x, py = y
    if px + Double(b.width) + 2 * pad > Double(W) { px = Double(W) - Double(b.width) - 2 * pad }
    if px < 0 { px = 0 }
    if py < 0 { py = 0 }
    ctx.setFillColor(bg)
    ctx.fill(CGRect(x: px, y: fy(py, Double(b.height) + 2 * pad), width: Double(b.width) + 2 * pad, height: Double(b.height) + 2 * pad))
    ctx.textPosition = CGPoint(x: px + pad, y: fy(py, Double(b.height) + 2 * pad) + pad - Double(b.minY))
    CTLineDraw(line, ctx)
}
for s in spec {
    let x = (s["x"] as? Double) ?? Double((s["x"] as? Int) ?? 0), y = (s["y"] as? Double) ?? Double((s["y"] as? Int) ?? 0)
    let w = (s["w"] as? Double) ?? Double((s["w"] as? Int) ?? 0), h = (s["h"] as? Double) ?? Double((s["h"] as? Int) ?? 0)
    let label = (s["label"] as? String) ?? ""
    let style = (s["style"] as? String) ?? "cand"
    switch style {
    case "tap":
        ctx.setStrokeColor(color(0, 0.8, 0.2)); ctx.setLineWidth(5)
        let r = 36.0
        ctx.strokeEllipse(in: CGRect(x: x - r, y: fy(y, 0) - r, width: 2 * r, height: 2 * r))
        ctx.move(to: CGPoint(x: x - r - 14, y: fy(y, 0))); ctx.addLine(to: CGPoint(x: x + r + 14, y: fy(y, 0)))
        ctx.move(to: CGPoint(x: x, y: fy(y, 0) - r - 14)); ctx.addLine(to: CGPoint(x: x, y: fy(y, 0) + r + 14)); ctx.strokePath()
        if !label.isEmpty { drawLabel(label, x: x + r + 8, y: y - 12, fg: color(1, 1, 1), bg: color(0, 0.55, 0.15, 0.9)) }
    case "chosen":
        ctx.setStrokeColor(color(1, 0.1, 0.1)); ctx.setLineWidth(6)
        ctx.stroke(CGRect(x: x, y: fy(y, h), width: w, height: h))
        if !label.isEmpty { drawLabel(label, x: x, y: y - Double(fontSize) - 6, fg: color(1, 1, 1), bg: color(0.85, 0, 0, 0.92)) }
    case "dim":
        ctx.setStrokeColor(color(0.5, 0.5, 0.5, 0.7)); ctx.setLineWidth(2)
        ctx.stroke(CGRect(x: x, y: fy(y, h), width: w, height: h))
    default:
        ctx.setStrokeColor(color(0.1, 0.45, 1, 0.9)); ctx.setLineWidth(3)
        ctx.stroke(CGRect(x: x, y: fy(y, h), width: w, height: h))
        if !label.isEmpty { drawLabel(label, x: x + 2, y: y + 2, fg: color(1, 1, 1), bg: color(0.05, 0.3, 0.85, 0.85)) }
    }
}
guard var out = ctx.makeImage() else { exit(1) }
if a.count >= 5, let mw = Int(a[4]), mw < W {  // 缩小，省 Read 的 token
    let nh = H * mw / W
    if let c2 = CGContext(data: nil, width: mw, height: nh, bitsPerComponent: 8, bytesPerRow: 0, space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) {
        c2.interpolationQuality = .high
        c2.draw(out, in: CGRect(x: 0, y: 0, width: mw, height: nh))
        if let s2 = c2.makeImage() { out = s2 }
    }
}
let isJpg = a[3].lowercased().hasSuffix(".jpg") || a[3].lowercased().hasSuffix(".jpeg")
guard let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[3]) as CFURL, (isJpg ? UTType.jpeg : UTType.png).identifier as CFString, 1, nil) else { exit(1) }
CGImageDestinationAddImage(dst, out, isJpg ? [kCGImageDestinationLossyCompressionQuality: 0.8] as CFDictionary : nil)
CGImageDestinationFinalize(dst)
