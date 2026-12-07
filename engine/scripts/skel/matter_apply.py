"""Apply validated matter links to an edit, without guessing identities.

The caller validates links and proof. This module mutates only the edit, never
ledger. Unmatched/ambiguous pairs remain untouched. ledger.plan_update must
honour matter_blocked and matter_key.
"""

import re

from skel import ledger as L

CLOSED = frozenset(('done', 'dropped'))
NO_CLOSE = ('涉及钱、对别人的承诺或账号，把握不到高，不自动关',
            '靠会话记录判的了结，把握不到高，只当线索，不自动关')


def matter_basis(proof):
    """待确认关账写的依据：归并核到的完成证据（来源、时刻、编号），去掉里面给脚本核对用的 task=…。"""
    return '跨来源核对到办完了：' + re.sub(r'\s*task=[0-9a-f]{12}$', '', str(proof or '')).strip()


def add_signal(edit, lid, proof):
    """在 edit['close_signals'] 里加一条「建议确认关账」（只有 close_review 开着才加；同一条账本编号只留一条）。"""
    from skel import features
    if not features.close_review_on() or not lid:
        return
    sigs = edit.setdefault('close_signals', [])
    if not any(x.get('ledger_id') == lid and x.get('action') == 'propose' and x.get('source') == 'matter' for x in sigs):
        sigs.append({'ledger_id': lid, 'action': 'propose', 'source': 'matter', 'basis': matter_basis(proof)})


def _entries(edit, todo):
    """Return only an unambiguous exact pair, not ledger.pair_todos' fuzzy match."""
    ts, es = edit.get('todos', []), edit.get('ledger', [])
    lid, text = todo.get('ledger_id'), todo.get('text')
    if lid and sum(t.get('ledger_id') == lid for t in ts) == 1:
        rows = [e for e in es if e.get('ledger_id') == lid]
        if len(rows) == 1:
            return rows
    if text and sum(t.get('text') == text for t in ts) == 1:
        rows = [e for e in es if e.get('text') == text]
        if len(rows) == 1:
            return rows
    return []


def _guarded(item, todo, rows):
    if item.get('owner') == 'AI' or item.get('owner_decides'):
        return True
    for obj in [todo, *rows]:
        j = obj.get('judge') or {}
        if j.get('close_suggested') or any(m in str(j.get('keep_why') or '') for m in NO_CLOSE):
            return True
        if (j.get('advice') or {}).get('owner_decides'):
            return True
    return False


def _hide(edit, todo, cid, lid, reason, done=False):
    todo['show'] = False
    todo['fold_reason'] = reason
    if done:
        todo['status'] = '已办'
    # Questions carry no candidate index; only literal references are safe.
    refs = {lid} if lid else set()
    text = todo.get('text')
    if text and sum(t.get('text') == text for t in edit.get('todos', [])) == 1:
        refs.add(text)
    edit['questions'] = [q for q in edit.get('questions', [])
                         if not isinstance(q, dict) or q.get('about') not in refs]
    if 'agent' in edit:
        edit['agent'] = [a for a in edit['agent'] if a.get('id') != cid]


def _hidden(item, day):
    return item.get('owner') == 'AI' or str(item.get('remind_on') or '') > day


def apply(edit, mapping, links, ledger, day):
    """Apply validated links in place; return counts by relation and unmatched."""
    items = ledger.get('items') or []
    by_id = {x.get('id'): x for x in items if x.get('id')}
    counts = {'same': 0, 'new_cycle': 0, 'related': 0, 'uncertain': 0, 'unmatched': 0}
    seen, completed = set(), set()
    bound_cids = {}
    todos = edit.get('todos') or []
    for cid, link in (links.get('todos') or {}).items():
        relation = link.get('relation')
        if relation not in counts:
            continue
        if relation == 'uncertain':
            counts[relation] += 1
            continue
        idx = (mapping.get('todos') or {}).get(str(cid)[1:]) if str(cid).startswith('C') else None
        old = by_id.get(link.get('ledger_id'))
        if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(todos) or old is None:
            counts['unmatched'] += 1
            continue
        t = todos[idx]
        # A conflicting existing binding is not proof of identity.
        current = t.get('ledger_id')
        is_existing_cycle = (relation == 'new_cycle' and current in by_id
                             and by_id[current].get('matter_key') == link.get('key'))
        if current and current != old['id'] and not is_existing_cycle:
            counts['unmatched'] += 1
            continue
        rows = _entries(edit, t)
        if any(e.get('ledger_id') and e['ledger_id'] != old['id']
               and not (is_existing_cycle and e['ledger_id'] == current) for e in rows):
            counts['unmatched'] += 1
            continue
        if relation == 'related':
            t['matter_exclude_id'] = old['id']
            if current == old['id']:
                t['ledger_id'] = ''
            for e in rows:
                if e.get('text') == t.get('text'):
                    e['matter_exclude_id'] = old['id']
                    if e.get('ledger_id') == old['id']:
                        e.update(ledger_id='', change='new', status='open')
            counts[relation] += 1
            continue
        if relation == 'new_cycle':
            key = link.get('key')
            if old.get('status') not in CLOSED or not key:
                counts['unmatched'] += 1
                continue
            matches = [x for x in items if x.get('matter_key') == key]
            if len(matches) > 1:
                counts['unmatched'] += 1
                continue
            t['matter_key'], t['matter_link_id'] = key, old['id']
            t['ledger_id'] = matches[0]['id'] if matches else ''
            for e in rows:
                e['matter_blocked'] = True
                e['show'] = False
            counts[relation] += 1
            if matches:
                _protect(edit, t, cid, matches[0], day, seen)
            elif t.get('status') == '已办':
                # 综合可能刚按旧轮折叠，原话已确认是独立的新义务。
                t.update(status='未办', show=True, fold_reason='')
            continue
        t['ledger_id'] = t['matter_link_id'] = old['id']
        bound_cids[idx] = cid
        for e in rows:
            e['ledger_id'] = e['matter_link_id'] = old['id']
        wants_done = (link.get('effect') == 'done' and old.get('status') not in CLOSED
                      and L.matter_completion_current(old, link.get('proof')))
        effect_done = wants_done and not _guarded(old, t, rows)
        if wants_done and not effect_done:
            # 核实完成了、却被「不自动关」拦下：不再只是继续挂，记成待确认关账（close_review 开着才有信号，见 skel/close_review.py）
            add_signal(edit, old['id'], link.get('proof'))
        if effect_done:
            proof = link.get('proof') or ''
            t['matter_done_proof'] = proof
            if not rows:
                e = {'ledger_id': old['id'], 'text': t.get('text', ''), 'who': old.get('who', '本人'),
                     'show': False, 'matter_link_id': old['id']}
                edit.setdefault('ledger', []).append(e)
                rows = [e]
            for e in rows:
                e.update(change='done', status='done', show=False, matter_done_proof=proof)
            completed.add(old['id'])
            _hide(edit, t, cid, old['id'], '已核实完成', done=True)
        elif old['id'] in completed:
            for e in rows:
                e.update(change='unchanged', status=old.get('status', ''), show=False)
            _hide(edit, t, cid, old['id'], '同一事项已核实完成', done=True)
        else:
            for e in rows:
                e['change'], e['status'] = 'unchanged', old.get('status', '')
            _protect(edit, t, cid, old, day, seen)
        counts[relation] += 1
    for idx, cid in bound_cids.items():
        todo = todos[idx]
        if todo['ledger_id'] in completed:
            _hide(edit, todo, cid, todo['ledger_id'], '已核实完成', done=True)
    return counts


def _protect(edit, todo, cid, item, day, seen):
    lid = item['id']
    if item.get('status') in CLOSED:
        _hide(edit, todo, cid, lid, '账本已有记录，已关闭', done=True)
    elif _hidden(item, day):
        _hide(edit, todo, cid, lid, '账本已有记录，暂不显示')
    elif lid in seen:
        _hide(edit, todo, cid, lid, '账本已有同一事项')
    else:
        if item.get('status') == 'waiting':
            todo['kind'] = '等对方'
            todo['judge'] = {**(todo.get('judge') or {}), 'owner': '对方'}
            if 'agent' in edit:
                edit['agent'] = [a for a in edit['agent'] if a.get('id') != cid]
        if todo.get('show'):
            seen.add(lid)


def refresh(edit, ledger, day):
    """Recheck explicit bindings against latest state before publication."""
    items = ledger.get('items') or []
    by_id = {x.get('id'): x for x in items if x.get('id')}
    keys = {}
    for x in items:
        if x.get('matter_key'):
            keys.setdefault(x['matter_key'], []).append(x)
    invalidated = set()
    for row in edit.get('ledger') or []:
        lid = row.get('ledger_id')
        item = by_id.get(lid)
        if row.get('matter_done_proof') and item and not L.matter_completion_current(item, row['matter_done_proof']):
            row.pop('matter_done_proof')
            row.update(change='unchanged', status=item.get('status', ''), show=False)
            invalidated.add(lid)
    seen = set()
    for t in edit.get('todos') or []:
        key = t.get('matter_key')
        if key:
            found = keys.get(key) or []
            if len(found) != 1:
                continue
            item = found[0]
            t['ledger_id'] = item['id']
        else:
            lid = t.get('matter_link_id')
            item = by_id.get(lid)
            if not item or t.get('ledger_id') != lid:
                continue
        cid = (t.get('judge') or {}).get('id', '')
        if item['id'] in invalidated and t.get('status') == '已办':
            t.pop('matter_done_proof', None)
            t.update(status='未办', show=True, fold_reason='')
        rows = _entries(edit, t)
        _protect(edit, t, cid, item, day, seen)
        if item.get('status') in CLOSED or _hidden(item, day):
            for e in rows:
                if e.get('ledger_id') == item['id']:
                    e.update(change='unchanged', status=item.get('status', ''), show=False)
