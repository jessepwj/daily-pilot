// 苹果 Vision 文字识别，加上微信读屏需要的两样像素信息：
//   1. 每行文字左右两侧的底色（判断聊天气泡是自己的绿色还是对方的白色）
//   2. 红色小圆点/红色角标的位置（微信列表的未读红点）
// 编译：swiftc -O scripts/vision.swift -o scripts/bin/vision      用法：scripts/bin/vision 图片路径 [reds]（加 reds 才扫红点，多花约 1 秒）
// 输出 JSON 对象：{"rows":[{text,conf,cx,cy,x,y,w,h,bl,br}], "reds":[{cx,cy,w,h,area}], "W":宽, "H":高}
// bl/br 是文字框左边/右边 12 像素处的颜色（十六进制 RRGGBB）；reds 只收面积 60 到 4000 像素、接近 (250,81,81) 的红色连通块。
// 以上像素数都是 1080 宽的基准值，运行时按图片宽度等比换算（宽 1220 就乘 1.13，面积乘 1.13 的平方）。
import Foundation
import Vision
import ImageIO
import CoreGraphics

let args = CommandLine.arguments
guard args.count >= 2 else { FileHandle.standardError.write("用法: vision 图片路径\n".data(using: .utf8)!); exit(2) }
guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: args[1]) as CFURL, nil),
      let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
    FileHandle.standardError.write("读不开图片\n".data(using: .utf8)!); exit(1)
}
let W = img.width, H = img.height
// 下面的像素位置/大小（头像探测框、取色偏移、红点面积）都是按 1080 宽（测试机）调的，按真实图片宽度等比换算；主力机 1220 宽约 1.13 倍
let S = Double(W) / 1080.0
func sc(_ v: Int) -> Int { Int((Double(v) * S).rounded()) }

// 像素缓冲（RGBA）
var buf = [UInt8](repeating: 0, count: W * H * 4)
let cs = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(data: &buf, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W * 4, space: cs,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H))

func px(_ x: Int, _ y: Int) -> (Int, Int, Int) {
    let xx = max(0, min(W - 1, x)), yy = max(0, min(H - 1, y))
    let i = (yy * W + xx) * 4
    return (Int(buf[i]), Int(buf[i + 1]), Int(buf[i + 2]))
}
func hex(_ c: (Int, Int, Int)) -> String { String(format: "%02X%02X%02X", c.0, c.1, c.2) }
// 头像探测：某个矩形里和聊天页底色 EDEDED 差得比较多的像素占比（头像是照片，占比高；空白处接近 0）
func nonBg(_ xa: Int, _ xb: Int, _ ya: Int, _ yb: Int) -> Double {
    var n = 0, tot = 0
    var yy = max(0, ya)
    while yy < min(H, yb) {
        var xx = max(0, xa)
        while xx < min(W, xb) {
            let c = px(xx, yy)
            if abs(c.0 - 237) > 30 || abs(c.1 - 237) > 30 || abs(c.2 - 237) > 30 { n += 1 }
            tot += 1
            xx += 4
        }
        yy += 4
    }
    return tot == 0 ? 0 : Double(n) / Double(tot)
}

let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = ["zh-Hans", "en-US"]
req.usesLanguageCorrection = true
try VNImageRequestHandler(cgImage: img, options: [:]).perform([req])

var rows: [[String: Any]] = []
for obs in (req.results ?? []) {
    guard let top = obs.topCandidates(1).first else { continue }
    let b = obs.boundingBox
    let x = Int(b.minX * Double(W)), w = Int(b.width * Double(W)), h = Int(b.height * Double(H))
    let y = Int((1 - b.maxY) * Double(H))
    let cy = y + h / 2
    rows.append(["text": top.string, "conf": Double(top.confidence), "cx": x + w / 2, "cy": cy, "x": x, "y": y, "w": w, "h": h,
                 "bl": hex(px(x - sc(12), cy)), "br": hex(px(x + w + sc(12), cy)),
                 "lv": nonBg(sc(50), sc(130), cy - sc(40), cy + sc(40)), "rv": nonBg(sc(950), sc(1030), cy - sc(40), cy + sc(40))])
}

// 红色连通块（4 邻域，隔 2 像素抽样做粗扫，够用）
func isRed(_ c: (Int, Int, Int)) -> Bool { c.0 > 215 && c.1 < 120 && c.2 < 120 && c.0 - c.1 > 110 }
var seen = [Bool](repeating: false, count: W * H)
var reds: [[String: Any]] = []
var y0 = 0
let wantReds = args.contains("reds")
while wantReds && y0 < H {
    var x0 = 0
    while x0 < W {
        if !seen[y0 * W + x0] && isRed(px(x0, y0)) {
            var stack = [(x0, y0)]; seen[y0 * W + x0] = true
            var minX = x0, maxX = x0, minY = y0, maxY = y0, area = 0
            while let (cx, cy) = stack.popLast() {
                area += 1
                minX = min(minX, cx); maxX = max(maxX, cx); minY = min(minY, cy); maxY = max(maxY, cy)
                for (dx, dy) in [(1, 0), (-1, 0), (0, 1), (0, -1)] {
                    let nx = cx + dx, ny = cy + dy
                    if nx >= 0 && nx < W && ny >= 0 && ny < H && !seen[ny * W + nx] && isRed(px(nx, ny)) {
                        seen[ny * W + nx] = true; stack.append((nx, ny))
                    }
                }
            }
            if area >= Int((60 * S * S).rounded()) && area <= Int((4000 * S * S).rounded()) {
                reds.append(["cx": (minX + maxX) / 2, "cy": (minY + maxY) / 2, "w": maxX - minX + 1, "h": maxY - minY + 1, "area": area])
            }
        }
        x0 += 2
    }
    y0 += 2
}

let out: [String: Any] = ["rows": rows, "reds": reds, "W": W, "H": H]
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: out, options: []))
