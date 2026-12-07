// 框里有没有「画出东西」：ink 图片 x,y,w,h [x,y,w,h ...]  → 输出 JSON 数组，每个框一个 0 到 1 的数，是「和框内最常见颜色差别明显的像素」占比。
// 视图树里标着可见、屏幕上其实没画的控件（空白灰条、黑色视频留边里的透明视图）占比接近 0；真图标至少有笔画，通常 1% 以上。
// ink --red 图片 x,y,w,h ...：改量「红色像素」占比（抖音头像上的关注加号是红圆，已关注的作者那个视图还在树里、屏幕上没有）。
// 编译：swiftc -O scripts/ink.swift -o scripts/bin/ink
import Foundation
import CoreGraphics
import ImageIO

var a = CommandLine.arguments
let redMode = a.count > 1 && a[1] == "--red"
if redMode { a.remove(at: 1) }
guard a.count >= 3, let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil), let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { print("[]"); exit(1) }
let W = img.width, H = img.height
let cs = CGColorSpaceCreateDeviceRGB()
var buf = [UInt8](repeating: 0, count: W * H * 4)
guard let ctx = CGContext(data: &buf, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W * 4, space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { print("[]"); exit(1) }
ctx.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H))
var out: [Double] = []
for s in a[2...] {
    let p = s.split(separator: ",").compactMap { Int($0) }
    guard p.count == 4 else { out.append(1); continue }
    let x0 = max(0, p[0] + 2), y0 = max(0, p[1] + 2), x1 = min(W, p[0] + p[2] - 2), y1 = min(H, p[1] + p[3] - 2)
    if x1 <= x0 || y1 <= y0 { out.append(1); continue }
    let step = max(1, Int(sqrt(Double((x1 - x0) * (y1 - y0)) / 4000.0)))  // 最多采样约 4000 个点
    var bins = [Int: Int](), pts: [(Int, Int, Int)] = []
    var y = y0
    while y < y1 {
        var x = x0
        while x < x1 {
            let o = (y * W + x) * 4
            let r = Int(buf[o]), g = Int(buf[o + 1]), b = Int(buf[o + 2])
            bins[(r >> 4) << 8 | (g >> 4) << 4 | (b >> 4), default: 0] += 1
            pts.append((r, g, b))
            x += step
        }
        y += step
    }
    if redMode {
        var red = 0
        for (r, g, b) in pts where r > 190 && g < 100 && b < 130 && r - g > 110 { red += 1 }
        out.append((Double(red) / Double(max(1, pts.count)) * 10000).rounded() / 10000)
        continue
    }
    guard let mode = bins.max(by: { $0.value < $1.value })?.key else { out.append(1); continue }
    let mr = ((mode >> 8) & 15) * 16 + 8, mg = ((mode >> 4) & 15) * 16 + 8, mb = (mode & 15) * 16 + 8
    var diff = 0
    for (r, g, b) in pts where max(abs(r - mr), abs(g - mg), abs(b - mb)) > 28 { diff += 1 }
    out.append((Double(diff) / Double(max(1, pts.count)) * 10000).rounded() / 10000)
}
print(out.map { String($0) }.joined(separator: ",").isEmpty ? "[]" : "[" + out.map { String($0) }.joined(separator: ",") + "]")
