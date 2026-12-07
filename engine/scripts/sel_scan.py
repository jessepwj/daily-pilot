"""读当前页，列出被标成 selected 的候选（检查标签选中状态有没有传对、有没有乱标）。python3 scripts/sel_scan.py"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC
import uiread
PC.need_phone("sel_scan.py")  # 没配手机：打印「[跳过]」退出 0
cur, t, src = uiread.read()
if cur is None:
    sys.exit(f"读不到当前页（界面树和 OCR 都没读到）。{uiread.last_note}")
cands, W, H, _ = uiread.candidates(cur)
print(f"读 {src} {t:.1f}s 候选 {len(cands)}")
for c in cands:
    if c.get("sel"):
        print("  SEL", c["key"], c["kind"], c["name"][:30], c["pos"])
