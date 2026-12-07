#!/usr/bin/env python3
"""story：把一次 go 运行（--debug 留下的 scratch/debug/<id>/run.json）读成一段文字轨迹，不用看截图也能知道每一步看到了什么、想点什么、点了有没有用、各花多少秒。只读。
用法：python3 scripts/ph.py story [运行号|last] [--no-text]      运行号可以只写开头几个字（如 1030-2105）；不写取最近一次。
每步打印：读屏来源与候选数、页面前几行文字（--no-text 不打）、决定（动作、目标、两个信心）、闸门、结果（页面变了没）、各环节耗时（读屏 / 模型 / 点前复核 / 点击 / 等页面变化）。
注意：页面文字是手机屏幕上的原文，可能含聊天内容，只在本机看，别原样贴进汇报。"""
import glob, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DBG = os.path.join(HERE, "..", "scratch", "debug")


def find(rid=None):
    runs = sorted(glob.glob(os.path.join(DBG, "*", "run.json")), key=os.path.getmtime)
    if rid and rid != "last":
        runs = [r for r in runs if os.path.basename(os.path.dirname(r)).startswith(rid)]
    return runs[-1] if runs else None


def story(path, text=True):
    r = json.load(open(path, encoding="utf-8"))
    out = [f"目标：{r.get('goal')}｜App：{r.get('app') or r.get('pkg')}｜共 {len(r.get('steps', []))} 步，{r.get('total_s')} 秒｜结果码 {r.get('code')}"]
    for s in r.get("steps", []):
        t = s.get("timing") or {}
        out.append(f"\n步{s['step']}：读屏 {s.get('read')}（{(s.get('read_note') or '')[:50]}），{s.get('n_cands')} 个候选")
        if text and s.get("page_texts"):
            out.append("  页面上有：" + "、".join(str(x)[:14] for x in s["page_texts"][:8]))
        j = s.get("jev") or {}
        out.append(f"  决定：{s.get('label')}｜操作信心 {j.get('op_conf')}，目标信心 {j.get('target_conf')}｜{'Omni' if t.get('omni') else 'Jev'} {j.get('elapsed')} 秒" + (f"｜前几名 {j['target_probs_top'][:3]}" if j.get("target_probs_top") else ""))
        if s.get("gate"):
            out.append(f"  闸门：{s['gate']}")
        if s.get("flags"):
            out.append("  标记：" + "；".join(s["flags"]))
        if s.get("outcome"):
            out.append(f"  点了 {s.get('tap_actual')}：{s['outcome']}")
        if t:
            out.append(f"  耗时：读屏 {t.get('read_s')}｜模型 {t.get('model_s')}｜复核 {t.get('recheck_s')}｜点击 {t.get('act_s')}｜等页面变化 {t.get('settle_s')}（其中最后一次整套读屏 {t.get('settle_last_read_s')}）")
    a = r.get("attribution") or {}
    out.append(f"\n结果：{(r.get('msg') or '')[:80]}" + (f"｜归因：{a.get('cause')}：{a.get('detail')}" if a else ""))
    return "\n".join(out)


def main(argv):
    text = "--no-text" not in argv
    args = [a for a in argv if not a.startswith("--")]
    p = find(args[0] if args else None)
    if not p:
        print("没找到调试运行记录（go 要带 --debug 才留 run.json）。")
        return 1
    print(f"[{os.path.basename(os.path.dirname(p))}]")
    print(story(p, text))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
