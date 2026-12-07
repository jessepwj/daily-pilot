// 苹果 Vision 文字识别：输入一张图，输出每行文字和它在图里的位置（JSON 数组）。
// 编译：swiftc -O scripts/ocr.swift -o scripts/bin/ocr      用法：scripts/bin/ocr 图片路径 [fast|accurate]
//       常驻模式：scripts/bin/ocr --serve      每行一个请求「fast|accurate<TAB>图片路径」，每行回一行 JSON（出错回 {"error":"…"}）。
//       常驻是为了省进程启动加 Vision 初始化（实测 64 像素的图也要 0.14 秒，整屏图 0.25 秒），见 imgtools.py 的 ocr 常驻进程。
// 输出字段：text 文字、conf 置信度、cx cy 中心点像素坐标（左上角为原点）、x y w h 像素框、W H 图尺寸。
import Foundation
import Vision
import ImageIO

struct OcrError: Error { let msg: String }

func recognize(_ path: String, _ level: VNRequestTextRecognitionLevel) throws -> Data {
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { throw OcrError(msg: "读不开图片") }
    let W = Double(img.width), H = Double(img.height)

    let req = VNRecognizeTextRequest()
    req.recognitionLevel = level
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.usesLanguageCorrection = (level == .accurate)

    let handler = VNImageRequestHandler(cgImage: img, options: [:])
    try handler.perform([req])

    var out: [[String: Any]] = []
    for obs in (req.results ?? []) {
        guard let top = obs.topCandidates(1).first else { continue }
        let b = obs.boundingBox  // 归一化，原点在左下
        let x = b.minX * W, w = b.width * W, h = b.height * H
        let y = (1 - b.maxY) * H
        var row: [String: Any] = ["text": top.string, "conf": Double(top.confidence),
                    "cx": Int(x + w / 2), "cy": Int(y + h / 2),
                    "x": Int(x), "y": Int(y), "w": Int(w), "h": Int(h), "W": Int(W), "H": Int(H)]
        // 一行里有空格分开的几段（并排的标签「视频 用户 图文 商品」常被读成一行）：给出每段的真实位置，
        // 比按字数估位置准（标签之间间距很大，按字数估会错位一个标签，2026-10-11 抖音搜索结果页点「用户」点到了「视频」）
        let s = top.string
        var words: [[String: Any]] = []
        var i = s.startIndex
        while i < s.endIndex {
            if s[i] == " " { i = s.index(after: i); continue }
            var j = i
            while j < s.endIndex && s[j] != " " { j = s.index(after: j) }
            if let wb = try? top.boundingBox(for: i..<j) {
                let bb = wb.boundingBox
                words.append(["text": String(s[i..<j]), "x": Int(bb.minX * W), "w": Int(bb.width * W)])
            }
            i = j
        }
        if words.count >= 2 { row["words"] = words }
        // 行首第一个字和第二个字之间的空隙（像素）和第一个字的宽：彩色图标被读成紧贴着文字的一个「字」（微信发现页「朋友圈」读成「秒朋友圈」，置信度 0.3），
        // 图标和文字之间有一截空白，字和字之间没有；Python 那边据此剥掉行首的图标碎片（2026-10-12）
        let chars = Array(s)
        if chars.count >= 3 {
            let i0 = s.startIndex, i1 = s.index(after: i0), i2 = s.index(after: i1)
            if let b0 = try? top.boundingBox(for: i0..<i1), let b1 = try? top.boundingBox(for: i1..<i2) {
                row["c0w"] = Int(b0.boundingBox.width * W)
                row["gap1"] = Int((b1.boundingBox.minX - b0.boundingBox.maxX) * W)
            }
        }
        out.append(row)
    }
    return try JSONSerialization.data(withJSONObject: out, options: [])
}

// 两张截图的差异：各缩到 96x216 灰度，6x6 一块，块内平均差 > 6 灰度算「变了」，返回变了的块占比（0 到 1）。
// 光标闪烁、状态栏时钟只动一两块（约 0.2%），页面转场、弹出内容会动一大片。读屏稳定性检查用（uiread.same_screen_again）。
func gray(_ path: String) throws -> [UInt8] {
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { throw OcrError(msg: "读不开图片") }
    var buf = [UInt8](repeating: 0, count: 96 * 216)
    guard let ctx = CGContext(data: &buf, width: 96, height: 216, bitsPerComponent: 8, bytesPerRow: 96, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { throw OcrError(msg: "画不了") }
    ctx.interpolationQuality = .medium
    ctx.draw(img, in: CGRect(x: 0, y: 0, width: 96, height: 216))
    return buf
}

func diffFraction(_ a: String, _ b: String) throws -> Double {
    let ga = try gray(a), gb = try gray(b)
    var changed = 0, total = 0
    for by in stride(from: 0, to: 216, by: 6) {
        for bx in stride(from: 0, to: 96, by: 6) {
            var sum = 0
            for y in by..<(by + 6) { for x in bx..<(bx + 6) { sum += abs(Int(ga[y * 96 + x]) - Int(gb[y * 96 + x])) } }
            if Double(sum) / 36.0 > 6.0 { changed += 1 }
            total += 1
        }
    }
    return Double(changed) / Double(total)
}

let args = CommandLine.arguments
guard args.count >= 2 else { FileHandle.standardError.write("用法: ocr 图片路径 [fast|accurate] | ocr --serve\n".data(using: .utf8)!); exit(2) }
if args[1] == "--diff", args.count >= 4 {
    do { print(try diffFraction(args[2], args[3])) } catch { FileHandle.standardError.write("diff 失败\n".data(using: .utf8)!); exit(1) }
    exit(0)
}
if args[1] == "--serve" {
    while let line = readLine() {
        let parts = line.split(separator: "\t", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
        guard parts.count == 2 else { print("{\"error\":\"bad request\"}"); fflush(stdout); continue }
        if parts[0] == "diff" {   // 「diff<TAB>图A<TAB>图B」→ 一行 {"diff":占比}
            let two = parts[1].split(separator: "\t", omittingEmptySubsequences: false).map(String.init)
            if two.count == 2, let f = try? diffFraction(two[0], two[1]) { print("{\"diff\":\(f)}") } else { print("{\"error\":\"diff failed\"}") }
            fflush(stdout); continue
        }
        do {
            let data = try recognize(parts[1], parts[0] == "fast" ? .fast : .accurate)
            print(String(data: data, encoding: .utf8) ?? "[]")
        } catch {
            print("{\"error\":\"\((error as? OcrError)?.msg ?? "\(error)")\"}")
        }
        fflush(stdout)
    }
    exit(0)
}
let level: VNRequestTextRecognitionLevel = (args.count >= 3 && args[2] == "fast") ? .fast : .accurate
do {
    FileHandle.standardOutput.write(try recognize(args[1], level))
} catch {
    FileHandle.standardError.write("\((error as? OcrError)?.msg ?? "\(error)")\n".data(using: .utf8)!); exit(1)
}
