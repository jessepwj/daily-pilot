"""Synthetic replay tests: no production data, model calls, or external services."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skel import matter_link as ML, matter_apply as MA, ledger as L, edit as E, features
from tl import skel_narr

DAY = '2026-11-12'
OLD_DAY = '2026-11-10'
LID = 'L20261110-01'


def item(text='给小林发送统计报告', status='open', **extra):
    row = dict(id=LID, text=text, who='小林', status=status, since=OLD_DAY,
               owner='本人', history=[])
    if status == 'done':
        row['closed'] = OLD_DAY
    row.update(extra)
    return row


def source(ref, text, source='wechat', actor='owner', day=DAY, **extra):
    ts = dt.datetime.fromisoformat(day + 'T12:00:00').timestamp()
    return dict(ref=ref, text=text, source=source, actor=actor, ts=ts,
                where='小林', **extra)


def packet(todo, rows, old=None, core=None, history=None, coverage=None):
    comp = {'todos': [dict(text=todo, who='小林', src=LID)] if todo else [],
            'core': core or []}
    ledger = {'items': [old or item()]}
    feed = {'rows': rows, 'coverage': coverage or {}}
    return ML.prepare(comp, ledger, feed, history or {}, DAY), comp, ledger


def claim(ref, quote):
    return {'ref': ref, 'quote': quote}


def answer(basis, completion=None, relation='same', confidence='高'):
    return {'todos': {'C0': dict(ledger_id=LID, relation=relation,
                                 confidence=confidence, basis=basis,
                                 completion=completion)}}


def edit(text):
    return {'todos': [dict(text=text, who='小林', show=True, status='未办')],
            'ledger': [dict(text=text, who='小林', show=True, change='new', status='open')],
            'questions': [], 'agent': []}


class MatterReplayTest(unittest.TestCase):
    def test_closed_reword_does_not_reopen_or_duplicate(self):
        text = '把统计报告交给小林'
        quote = '统计报告已经发给小林了'
        p, _, book = packet(text, [source('w1', quote)], item(status='done'))
        doc = ML.resolve(p, answer(claim('w1', quote)))
        baseline, _ = L.plan_update(book, edit(text), DAY, 'night')
        self.assertEqual(len(baseline['items']), 2)  # legacy creates a duplicate
        ed = edit(text)
        MA.apply(ed, {'todos': {'0': 0}}, doc, book, DAY)
        updated, _ = L.plan_update(book, ed, DAY, 'night')
        self.assertFalse(ed['todos'][0]['show'])
        self.assertEqual([(x['id'], x['status']) for x in updated['items']], [(LID, 'done')])

    def test_ai_preparation_and_audio_alone_cannot_close(self):
        text = '给小林发送统计报告'
        for row in (source('a', '统计报告已经发给小林了', source='audio', actor='owner'),
                    source('a', '统计报告已经准备好了，待发送', source='computer', actor='assistant')):
            with self.subTest(row=row):
                p, _, book = packet(text, [row])
                c = claim('a', row['text'])
                doc = ML.resolve(p, answer(c, c))
                self.assertNotEqual(doc['todos'].get('C0', {}).get('effect'), 'done')
                ed = edit(text)
                MA.apply(ed, {'todos': {'0': 0}}, doc, book, DAY)
                updated, _ = L.plan_update(book, ed, DAY, 'noon')
                self.assertEqual(updated['items'][0]['status'], 'open')

    def test_audio_context_plus_direct_confirmation(self):
        text = '给小林发送统计报告'
        audio = '统计报告今天要发给小林'
        sent = '统计报告已经发给小林了'
        for direct in (source('w', sent), source('w', '统计报告已经完成', source='feedback',
                                                ledger_id=LID, tag='已办', kind='tag', applied=True)):
            with self.subTest(source=direct['source']):
                p, _, book = packet(text, [source('a', audio, source='audio'), direct])
                doc = ML.resolve(p, answer(claim('a', audio), claim('w', direct['text'])))
                self.assertEqual(doc['todos']['C0']['effect'], 'done')
                ed = edit(text)
                MA.apply(ed, {'todos': {'0': 0}}, doc, book, DAY)
                updated, _ = L.plan_update(book, ed, DAY, 'night')
                self.assertEqual(updated['items'][0]['status'], 'done')
                self.assertFalse(ed['todos'][0]['show'])

    def test_new_cycle_is_separate_and_replay_idempotent(self):
        text = '再给小林发送统计报告'
        quote = '请再给小林发送统计报告'
        p, _, book = packet(text, [source('w', quote)], item(status='done'))
        doc = ML.resolve(p, answer(claim('w', quote), relation='new_cycle'))
        self.assertIn('C0', doc['todos'])
        for mode in ('noon', 'night'):
            ed = edit(text)
            MA.apply(ed, {'todos': {'0': 0}}, doc, book, DAY)
            book, _ = L.plan_update(book, ed, DAY, mode)
        self.assertEqual(len(book['items']), 2)
        self.assertEqual(book['items'][0]['status'], 'done')
        self.assertEqual(book['items'][1]['matter_key'], doc['todos']['C0']['key'])

    def test_same_person_different_deliverables_not_merged_without_link(self):
        text = '给小林发送访谈提纲'
        p, _, book = packet(text, [source('w', '给小林发送访谈提纲')])
        doc = ML.resolve(p, {'todos': {}})
        ed = edit(text)
        MA.apply(ed, {'todos': {'0': 0}}, doc, book, DAY)
        updated, _ = L.plan_update(book, ed, DAY, 'night')
        self.assertEqual(len(updated['items']), 2)

    def test_low_confidence_or_fabricated_quote_never_links(self):
        text = '给小林发送统计报告'
        quote = '统计报告已经发给小林了'
        p, _, _ = packet(text, [source('w', quote)])
        for ans in (answer(claim('w', quote), confidence='低'),
                    answer(claim('w', '统计报告已发送给小林了')),
                    answer(claim('invented', quote))):
            with self.subTest(ans=ans):
                self.assertEqual(ML.resolve(p, ans)['todos'], {})
        # A valid basis does not turn an invented completion into proof.
        doc = ML.resolve(p, answer(claim('w', quote), claim('w', '统计报告已发送给小林了')))
        self.assertEqual(doc['todos']['C0']['effect'], 'keep')

    def test_daily_event_links_across_days_without_todo(self):
        title = '小林讨论统计报告'
        quote = '今天和小林讨论统计报告进度'
        history = {'2026-11-11/T1': dict(title=title, who='小林', summary='讨论报告进度')}
        p, _, _ = packet(None, [source('w', quote)], core=[dict(title=title, summary=quote, ids=['E1'])], history=history)
        self.assertEqual(p['candidates'], {})
        result = ML.resolve(p, {'events': [dict(cores=['G0'], previous='2026-11-11/T1', confidence='高', basis={'G0': claim('w', quote)})]})
        self.assertEqual(result['events'][0]['previous'], '2026-11-11/T1')
        self.assertEqual(result['events'][0]['ids'], ['E1'])

    def test_wrong_deliverable_and_quoted_text_cannot_finish_task(self):
        todo = '给小林发送统计报告'
        basis = '上午和小林说好发送统计报告'
        for wrong in (source('z', '访谈报告已经发给小林了'),
                      source('z', '统计报告已经发给小林了', kind='quote'),
                      source('z', '统计报告没发给小林了，明天再看'),
                      source('z', '统计报告不发给小林了，明天再看'),
                      source('z', '统计报告不会发给小林了'),
                      source('z', '统计报告已经发给小吴了'),
                      source('z', '我已经收到小林的统计报告了'),
                      source('z', '小林转述：统计报告已经发给小林了', 'feedback'),
                      source('z', '统计报告已经发给小林了吗？')):
            with self.subTest(source=wrong['text'], kind=wrong.get('kind')):
                p, _, _ = packet(todo, [source('s', basis, 'speech'), wrong])
                doc = ML.resolve(p, answer(claim('s', basis), claim('z', wrong['text'])))
                self.assertEqual(doc['todos']['C0']['effect'], 'keep')

    def test_different_round_or_action_cannot_bind_to_finished_ledger(self):
        quote = '统计报告第1版已经发给小林了'
        old = item(text='给小林发送统计报告第1版', status='done')
        for text in ('给小林发送统计报告第2版', '等小林确认收到统计报告第1版'):
            p, _, _ = packet(text, [source('w', quote)], old)
            self.assertNotIn('C0', ML.resolve(p, answer(claim('w', quote), claim('w', quote)))['todos'])

    def test_existing_item_can_finish_without_duplicating_compose(self):
        quote = '统计报告已经发给小林了'
        p, _, book = packet(None, [source('w', quote)])
        response = {'todos': {LID: next(iter(answer(claim('w', quote), claim('w', quote))['todos'].values()))}}
        doc = ML.resolve(p, response)
        work = E.norm_edit({})
        counts = ML.apply_confirmed(work, doc, book)
        updated, changes = L.plan_update(book, work, DAY, 'night')
        self.assertEqual(counts['ledger_completed'], 1)
        self.assertEqual([(row['id'], row['status']) for row in updated['items']], [(LID, 'done')])
        self.assertEqual(len(changes), 1)
        self.assertNotIn(quote, updated['items'][0]['history'][-1]['note'])

    def test_threads_keep_latest_result_and_child_actions(self):
        first, second = '统计报告在微信定了发送范围', '通话中确认统计报告已收到'
        p, _, book = packet(None, [source('w', first), source('s', second, 'speech')],
                            core=[dict(title='统计报告范围', summary=first, ids=['wx0900']),
                                  dict(title='统计报告收件', summary=second, ids=['rec1200'])])
        doc = ML.resolve(p, {'events': [dict(cores=['G0', 'G1'], confidence='高',
                                            basis={'G0': claim('w', first), 'G1': claim('s', second)})]})
        work = E.norm_edit({'threads': [dict(id='T1', title='定范围', ids=['wx0900'], anchor='09:00', result=first),
                                        dict(id='T2', title='收件', ids=['rec1200'], anchor='12:00', result=second)],
                           'decisions': [dict(thread='T2', text='接着核对统计报告')]})
        self.assertEqual(ML.apply_confirmed(work, doc, book)['threads_merged'], 1)
        self.assertEqual(work['threads'][0]['result'], second)
        self.assertEqual(work['decisions'][0]['thread'], 'T1')
        self.assertEqual(work['threads'][0]['ids'], ['wx0900', 'rec1200'])
        duplicate_ref = {'events': [dict(cores=['G0', 'G1'], confidence='高',
                                           basis={'G0': claim('w', first), 'G1': claim('w', first)})]}
        self.assertEqual(ML.resolve(p, duplicate_ref)['events'], [])

    def test_personal_undo_wins_over_earlier_completion_evidence(self):
        quote = '统计报告已经发给小林了'
        p, _, book = packet('给小林发送统计报告', [source('w', quote)])
        doc = ML.resolve(p, answer(claim('w', quote), claim('w', quote)))
        work = edit('给小林发送统计报告')
        MA.apply(work, {'todos': {'0': 0}}, doc, book, DAY)
        self.assertFalse(work['todos'][0]['show'])
        book['items'][0]['history'].append(dict(mode='web', change='undo', at=DAY + ' 12:01:00', status='open'))
        replay, _ = L.plan_update(book, work, DAY, 'night')
        self.assertEqual(replay['items'][0]['status'], 'open')
        MA.refresh(work, book, DAY)
        self.assertTrue(work['todos'][0]['show'])

    def test_completion_proof_cannot_close_an_item_corrected_after_edit(self):
        quote = '统计报告第1版已经发给小林了'
        original = '给小林发送统计报告第1版'
        p, _, book = packet(original, [source('w', quote)], item(text=original))
        doc = ML.resolve(p, answer(claim('w', quote), claim('w', quote)))
        work = edit(original)
        MA.apply(work, {'todos': {'0': 0}}, doc, book, DAY)
        book['items'][0]['text'] = '给小林发送统计报告第2版'
        updated, _ = L.plan_update(book, work, DAY, 'night')
        self.assertEqual(updated['items'][0]['status'], 'open')
        MA.refresh(work, book, DAY)
        self.assertTrue(work['todos'][0]['show'])

    def test_publish_reads_validated_metadata_but_edit_model_cannot_supply_it(self):
        key = 'ML0123456789abcdef'
        candidate = dict(text='再发送统计报告', who='小林', show=True, matter_key=key, matter_link_id=LID)
        old = {'items': [item(status='done')]}
        self.assertNotIn('matter_key', E.norm_edit({'todos': [candidate]})['todos'][0])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            body = b'{"todos": []}'
            (path / '05_成稿.json').write_bytes(body)
            meta = {'src_hash': hashlib.sha1(body).hexdigest()[:12], 'mode': 'night', 'matter_link': {'new_cycle': 1}}
            (path / '05b_综合.json').write_text(json.dumps({'todos': [candidate], '_meta': meta}), encoding='utf-8')
            with patch.object(skel_narr, 'work_dir', return_value=d), patch.object(features, 'matter_link_on', return_value=True):
                saved, _ = skel_narr.load_edit(DAY, 'night')
            self.assertEqual(saved['todos'][0]['matter_key'], key)
            new, _ = L.plan_update(old, saved, DAY, 'night')
            self.assertEqual(new['items'][-1]['previous_ledger_id'], LID)
            with patch.object(skel_narr, 'work_dir', return_value=d), patch.object(features, 'matter_link_on', return_value=False):
                disabled, _ = skel_narr.load_edit(DAY, 'night')
            self.assertNotIn('matter_key', disabled['todos'][0])


if __name__ == '__main__':
    unittest.main()
