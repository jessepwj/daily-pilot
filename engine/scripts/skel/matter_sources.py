"""Read bounded, already-delivered source evidence for matter linking.

All paths are explicit. No fallback to live sessions or the owner's data directory.
Rows are evidence candidates, not decisions about whether a matter is complete.
"""
import datetime as dt
import hashlib
import json
import math
import os
import re
from pathlib import Path

from skel import judge_probe, reconcile


def _ref(source, *parts):
    raw = json.dumps([source, *parts], ensure_ascii=False, sort_keys=True, default=str)
    return source[:2] + '-' + hashlib.sha256(raw.encode()).hexdigest()[:16]


def _short(value, n=400):
    return judge_probe.scrub(str(value or ''), n)


def _window(day, cutoff):
    d = dt.date.fromisoformat(day)
    start = dt.datetime.combine(d, dt.time.min).timestamp()
    if cutoff in (None, "24:00", ""):
        end = dt.datetime.combine(d + dt.timedelta(days=1), dt.time.min).timestamp()
    else:
        if not re.fullmatch(r'\d{2}:\d{2}', cutoff):
            raise ValueError('cutoff must be HH:MM')
        h, m = map(int, cutoff.split(':'))
        if h > 23 or m > 59:
            raise ValueError('invalid cutoff')
        end = dt.datetime.combine(d, dt.time(h, m)).timestamp()
    return start, end


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _jsonlines(path):
    rows, errors = [], 0
    with open(path, encoding='utf-8') as f:
        for line in f:
            if not line.strip():
                continue
            try:
                x = json.loads(line)
                if isinstance(x, dict):
                    rows.append(x)
                else:
                    errors += 1
            except ValueError:
                errors += 1
    return rows, errors


def _line_coverage(line_root, lane, day):
    if line_root is None:
        return {}
    path = Path(line_root) / lane / "覆盖" / (day + ".json")
    try:
        with path.open(encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    status = doc.get("status")
    result = {"receipt_status": status} if status in ("complete", "partial", "blocked", "disabled", "missing") else {}
    if isinstance(doc.get("covered_until"), str) and re.fullmatch(r"\d{2}:\d{2}", doc["covered_until"]):
        result["covered_until"] = doc["covered_until"]
    if isinstance(doc.get("gaps"), (list, dict)):
        result["gaps"] = len(doc["gaps"])
    return result


def collect(day, cutoff, *, line_root, transcripts, feedback_path, events, pc_reader=None):
    start, end = _window(day, cutoff)
    rows, coverage = [], {}

    def add(source, ts, actor, where, text, identity, **extra):
        if not _number(ts) or not start <= ts < end:
            return
        text, where = _short(text), _short(where, 150)
        if not text:
            return
        row = dict(ref=_ref(source, *identity), source=source, ts=ts, actor=actor, where=where, text=text)
        row.update({k: v for k, v in extra.items() if v is not None and v != ''})
        rows.append(row)

    wxdir = Path(line_root) / '微信' / '原料' / day / 'chats' if line_root is not None else None
    wxcount, wxerr = 0, 0
    if wxdir is not None and wxdir.is_dir():
        files = sorted(wxdir.glob('*.json'))
        for path in files:
            try:
                with path.open(encoding='utf-8') as f:
                    chat = json.load(f)
                if not isinstance(chat, dict) or not isinstance(chat.get('messages', []), list):
                    raise ValueError('invalid chat')
                if chat.get('ad'):
                    continue
                cid = chat.get('username') or path.name
                name = chat.get('remark') or chat.get('name') or chat.get('nick') or path.stem
                group = chat.get('type') == 'group'
                for m in chat.get('messages', []):
                    if not isinstance(m, dict) or m.get('kind') not in ('text', 'voice', 'quote'):
                        continue
                    text = str(m.get('text') or '').strip()
                    if m.get('kind') == 'voice':
                        text = re.sub(r'^\[语音[^\]]*\]\s*', '', text).strip()
                    if not text:
                        continue
                    ts = m.get('ts')
                    sender = m.get('from')
                    actor = 'owner' if sender == 'me' else ('other' if sender else 'unknown')
                    mid = m.get('svr') or m.get('id')
                    identity = (cid, mid) if mid is not None else (cid, ts, sender, text)
                    before = len(rows)
                    add('wechat', ts, actor, f"微信·{'群' if group else '私聊'}·{name}", text, identity, kind=m.get('kind'), tag=m.get('role'))
                    wxcount += len(rows) - before
            except (OSError, ValueError, TypeError):
                wxerr += 1
        coverage['wechat'] = {'status': 'partial' if wxerr else ('ok' if wxcount else 'empty'), 'count': wxcount, 'errors': wxerr}
    else:
        coverage['wechat'] = {'status': 'missing', 'count': 0}

    speech_rows, speech_errors = [], 0
    if isinstance(transcripts, (str, os.PathLike)):
        try:
            speech_rows, speech_errors = _jsonlines(transcripts)
            speech_status = 'ok'
        except FileNotFoundError:
            speech_status = 'missing'
        except OSError:
            speech_status = 'error'
    elif isinstance(transcripts, (list, tuple)):
        speech_rows, speech_status = transcripts, 'ok'
    else:
        speech_status = 'missing' if transcripts is None else 'error'
    n = len(rows)
    for r in speech_rows:
        if not isinstance(r, dict) or r.get('drop') or r.get('media'):
            continue
        ts, stop = r.get('t'), r.get('end')
        # A sentence crossing the cutoff may contain words spoken after it.
        if not _number(stop) or not _number(ts) or stop < ts or stop > end:
            continue
        who = str(r.get('who') or '').strip()
        actor = 'owner' if who in ('本人', '我', 'owner', 'me') else ('unknown' if who in ('', '不确定', 'unknown') else 'other')
        location = r.get('file') or r.get('src') or '未标录音'
        add('speech', ts, actor, f"录音·{location}·{r.get('chunk') or r.get('spk') or '逐句'}", r.get('text'), (location, ts, stop, r.get('spk'), r.get('text')), kind='transcript')
    count = len(rows) - n
    coverage['speech'] = {'status': ('partial' if speech_errors else ('ok' if count else 'empty')) if speech_status == 'ok' else speech_status, 'count': count, 'errors': speech_errors}

    pc_dir = Path(line_root) / '电脑' / '原料' / day if line_root is not None else None
    pc_rows, pc_errors, pc_files = [], 0, 0
    pc_status = 'ok'
    if pc_reader is not None:
        try:
            pc_rows = pc_reader(start, end)
            if not isinstance(pc_rows, (list, tuple)):
                raise ValueError('pc_reader must return rows')
        except Exception:
            pc_rows, pc_status = [], 'error'
    elif pc_dir is None or not pc_dir.is_dir():
        pc_status = 'missing'
    else:
        for filename, actor in (('human.jsonl', 'owner'), ('replies.jsonl', 'assistant'), ('bg-replies.jsonl', 'assistant')):
            path = pc_dir / filename
            if not path.exists():
                continue
            pc_files += 1
            try:
                data, errors = _jsonlines(path)
                pc_errors += errors
                pc_rows.extend((r, actor, filename) for r in data)
            except OSError:
                pc_errors += 1
        if pc_files < 3:
            pc_status = 'partial' if pc_files else 'missing'
    n = len(rows)
    for item in pc_rows:
        if isinstance(item, tuple):
            r, actor, filename = item
        elif isinstance(item, dict):
            r = item
            src = r.get('src') or r.get('source')
            actor = r.get('actor') or ('owner' if src == 'pc_human' else 'assistant' if src == 'pc_reply' else 'unknown')
            filename = '注入'
        else:
            continue
        if actor not in ('owner', 'assistant', 'other', 'unknown'):
            actor = 'unknown'
        if actor == 'owner' and r.get('kind') and r['kind'] not in reconcile.HUMAN_KINDS:
            continue
        session = r.get('session_title') or r.get('title') or r.get('session_id') or '未命名'
        ts = r.get('ts')
        add('computer', ts, actor, f"电脑·{filename}·会话 {session}", r.get('text'), (filename, r.get('session_id'), r.get('id') or r.get('uuid') or ts, r.get('text')), kind=r.get('kind'))
    count = len(rows) - n
    coverage['computer'] = {'status': ('partial' if pc_errors else ('ok' if count else 'empty')) if pc_status == 'ok' else pc_status, 'count': count, 'errors': pc_errors}

    n = len(rows)
    if feedback_path is None or not os.path.exists(feedback_path):
        feedback_status = 'missing'
    else:
        try:
            _, feedback_errors = _jsonlines(feedback_path)
            # reconcile uses (since, until]; adapt to [start, end) without inventing timestamps.
            answers = reconcile.read_answers(math.nextafter(start, -math.inf), math.nextafter(end, -math.inf), os.fspath(feedback_path))
            for r in answers:
                add('feedback', r.get('ts'), 'owner', r.get('where') or '反馈', r.get('text'),
                    (r.get('mid'), r.get('ts'), r.get('ledger_id'), r.get('text')),
                    ledger_id=r.get('ledger_id'), tag=r.get('tag'), kind=r.get('kind'), applied=r.get('applied'))
            feedback_status = 'partial' if feedback_errors else ('ok' if len(rows) > n else 'empty')
        except (OSError, ValueError, TypeError):
            feedback_status = 'error'
    coverage['feedback'] = {'status': feedback_status, 'count': len(rows) - n}

    n = len(rows)
    if isinstance(events, dict):
        evs = events.get('events')
    else:
        evs = events
    if isinstance(evs, (list, tuple)):
        for e in evs:
            if not isinstance(e, dict):
                continue
            lane, kind = str(e.get('lane') or ''), str(e.get('kind') or '')
            if not (lane in ('通话', '位置', '照片', '通知') or kind in ('call', 'stay', 'move', 'photo', 'notification', 'notif')):
                continue
            if _number(e.get('e')) and start + e['e'] > end:
                continue
            ts = e.get('ts')
            if not _number(ts) and _number(e.get('s')):
                ts = start + e['s']
            text = e.get('title') or e.get('detail')
            add('context', ts, 'unknown', f"{lane or '事件'}·{kind}", text, (lane, kind, ts, text), kind=kind)
        context_status = 'ok' if len(rows) > n else 'empty'
    else:
        context_status = 'missing' if events is None else 'error'
    coverage['context'] = {'status': context_status, 'count': len(rows) - n}
    for source, lane in (("wechat", "微信"), ("computer", "电脑")):
        coverage[source].update(_line_coverage(line_root, lane, day))
    # Repeated deliveries of the same source record should not duplicate evidence.
    unique = {r['ref']: r for r in rows}
    return {'rows': sorted(unique.values(), key=lambda r: (r['ts'], r['ref'])), 'coverage': coverage}
