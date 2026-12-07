// 在（已压缩的）截图上给没名字的图标框画红框和编号，给多模态决策模型（Jev-Omni）看：marks 输入图 规格.json 输出图 [JPEG质量0-100，默认85] [线宽px，默认1.5] [字号px，默认11] [标签位置 left|center，默认 left]
// 规格 JSON：[{"x":..,"y":..,"w":..,"h":..,"label":"e5"}]，坐标是输入图的像素（左上角为原点）。label 为空只画框。输出 JPEG（后缀 .jpg）或 PNG。
// 编译：swiftc -O scripts/marks.swift -o scripts/bin/marks
import Foundation
import CoreGraphics
import CoreText
import ImageIO
import UniformTypeIdentifiers

let a = CommandLine.arguments
guard a.count >= 4 else { FileHandle.standardError.write("用法: marks 输入图 规格.json 输出图 [质量] [线宽] [字号]\n".data(using: .utf8)!); exit(2) }
guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { exit(1) }
let spec = (try? JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: a[2])))) as? [[String: Any]] ?? []
let quality = a.count >= 5 ? (Double(a[4]) ?? 85) / 100.0 : 0.85
let lineW = a.count >= 6 ? (Double(a[5]) ?? 1.5) : 1.5
let fontSz = a.count >= 7 ? (Double(a[6]) ?? 11) : 11
let centerLabel = a.count >= 8 && a[7] == "center"   // 相邻的小框用 left 时，右边那个框的标签会落在左边框的右上角，认错归属（真机：微信放大镜和加号紧挨着）；center = 标签在自己框的正上方中间
let W = img.width, H = img.height
let cs = CGColorSpaceCreateDeviceRGB()
guard let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0, space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { exit(1) }
ctx.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H))
func fy(_ y: Double, _ h: Double) -> Double { Double(H) - y - h }
func color(_ r: Double, _ g: Double, _ b: Double, _ al: Double = 1) -> CGColor { CGColor(colorSpace: cs, components: [r, g, b, al])! }
let font = CTFontCreateWithName("Helvetica-Bold" as CFString, CGFloat(fontSz), nil)
func num(_ v: Any?) -> Double { (v as? Double) ?? Double((v as? Int) ?? 0) }
for s in spec {
    let x = num(s["x"]), y = num(s["y"]), w = num(s["w"]), h = num(s["h"])
    let label = (s["label"] as? String) ?? ""
    ctx.setStrokeColor(color(1, 0.05, 0.05)); ctx.setLineWidth(CGFloat(lineW))
    ctx.stroke(CGRect(x: x, y: fy(y, h), width: w, height: h))
    if label.isEmpty { continue }
    let attrs: [CFString: Any] = [kCTFontAttributeName: font, kCTForegroundColorAttributeName: color(1, 1, 1)]
    let astr = CFAttributedStringCreate(nil, label as CFString, attrs as CFDictionary)!
    let line = CTLineCreateWithAttributedString(astr)
    let b = CTLineGetBoundsWithOptions(line, [])
    let pad = 1.5
    let bw = Double(b.width) + 2 * pad, bh = Double(b.height) + 2 * pad
    var px = centerLabel ? x + w / 2 - bw / 2 : x, py = y - bh          // left：贴在框的左上角外侧；center：框正上方居中
    if py < 0 { py = y }             // 顶不出去就放框里
    if px + bw > Double(W) { px = Double(W) - bw }
    if px < 0 { px = 0 }
    ctx.setFillColor(color(0.9, 0, 0, 0.95))
    ctx.fill(CGRect(x: px, y: fy(py, bh), width: bw, height: bh))
    ctx.textPosition = CGPoint(x: px + pad, y: fy(py, bh) + pad - Double(b.minY))
    CTLineDraw(line, ctx)
}
guard let out = ctx.makeImage() else { exit(1) }
let isJpg = a[3].lowercased().hasSuffix(".jpg") || a[3].lowercased().hasSuffix(".jpeg")
guard let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[3]) as CFURL, (isJpg ? UTType.jpeg : UTType.png).identifier as CFString, 1, nil) else { exit(1) }
CGImageDestinationAddImage(dst, out, isJpg ? [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary : nil)
CGImageDestinationFinalize(dst)
