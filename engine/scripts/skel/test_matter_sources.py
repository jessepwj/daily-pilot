"""Isolated source-adapter tests, using fictional material only."""
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path

from skel import matter_sources as S

DAY = '2026-10-14'
D0 = dt.datetime.fromisoformat(DAY).timestamp()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def write_jl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in rows), encoding='utf-8')


class MatterSourcesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.wx = self.root / '微信' / '原料' / DAY / 'chats'
        self.pc = self.root / '电脑' / '原料' / DAY
        self.answer = self.root / 'answers.jsonl'
        self.kw = dict(line_root=self.root, transcripts=[], feedback_path=self.answer, events=[])

    def test_bounded_sources_and_stable_identity(self):
        messages = [
            {'id': 7, 'ts': D0, 'from': 'me', 'kind': 'text', 'text': '日初原话'},
            {'id': 8, 'ts': D0 + 100, 'from': '对方', 'kind': 'voice', 'text': '[语音 3s] 明天给你'},
            {'id': 9, 'ts': D0 + 200, 'from': 'me', 'kind': 'voice', 'text': '[语音 3s]'},
            {'id': 10, 'ts': D0 + 3600, 'from': 'me', 'kind': 'text', 'text': '不应提前'},
        ]
        write_json(self.wx / 'a.json', {'username': 'private-key', 'name': '虚构联系人', 'messages': messages})
        write_json(self.wx / 'b.json', {'username': 'private-key', 'name': '改名后', 'messages': messages[:1]})
        write_json(self.wx / 'c.json', {'username': 'group-key', 'name': '虚构群', 'type': 'group', 'messages': [dict(messages[0], **{'from': '甲', 'role': 'context'})]})
        (self.wx / 'bad.json').write_text('{', encoding='utf-8')
        write_jl(self.pc / 'human.jsonl', [{'ts': D0 + 10, 'session_id': 'fiction-session', 'kind': 'prompt', 'text': '我来处理'}, {'ts': D0 + 11, 'kind': 'noise', 'text': '噪声'}])
        write_jl(self.pc / 'replies.jsonl', [{'ts': D0 + 20, 'session_id': 'fiction-session', 'text': '已处理'}])
        write_jl(self.pc / 'bg-replies.jsonl', [])
        write_jl(self.answer, [{'message_id': 'manual-20261014-1', 'time': '00:00', 'text': '日初反馈'}, {'message_id': 'manual-20261014-2', 'time': '00:20', 'kind': 'tag', 'tag': '同意建议', 'text': '同意建议'}, {'message_id': 'manual-20261014-3', 'time': '01:00', 'text': '截止反馈'}])
        self.kw['transcripts'] = [{'t': D0 + 30, 'end': D0 + 33, 'who': '本人', 'file': '虚构.aac', 'text': '这件我做'}, {'t': D0 + 34, 'end': D0 + 35, 'text': '不确定是谁'}, {'t': D0 + 3599, 'end': D0 + 3601, 'text': '跨界句'}]
        self.kw['events'] = [{'lane': '位置', 'kind': 'stay', 's': 50, 'title': '虚构地点'}, {'lane': '电脑', 'kind': 'work', 's': 60, 'title': '不能当上下文'}, {'lane': '通话', 'kind': 'call', 's': 3600, 'title': '截止通话'}]
        result = S.collect(DAY, '01:00', **self.kw)
        rows = result['rows']
        self.assertTrue(all(D0 <= r['ts'] < D0 + 3600 for r in rows))
        self.assertEqual({r['source'] for r in rows}, {'wechat', 'speech', 'computer', 'feedback', 'context'})
        self.assertEqual(len([r for r in rows if r['text'] == '日初原话']), 2)
        self.assertEqual({r['actor'] for r in rows if r['source'] == 'computer'}, {'owner', 'assistant'})
        self.assertEqual(next(r for r in rows if r['text'] == '不确定是谁')['actor'], 'unknown')
        self.assertTrue(any(r['text'] == '明天给你' and r['actor'] == 'other' for r in rows))
        self.assertFalse(any(r['text'] in ('同意建议', '跨界句', '截止反馈', '不应提前') for r in rows))
        self.assertEqual(result['coverage']['wechat']['status'], 'partial')
        self.assertTrue(all('private-key' not in r['ref'] and 'group-key' not in r['ref'] for r in rows))
        self.assertEqual([r['ref'] for r in rows], [r['ref'] for r in S.collect(DAY, '01:00', **self.kw)['rows']])

    def test_full_day_and_explicit_pc_injection(self):
        observed = []
        def reader(a, b):
            observed.append((a, b))
            return [{'src': 'pc_human', 'ts': D0, 'text': '日初'}, {'src': 'pc_reply', 'ts': D0 + 86400, 'text': '次日'}]
        result = S.collect(DAY, None, pc_reader=reader, **self.kw)
        self.assertEqual([r['text'] for r in result['rows']], ['日初'])
        self.assertEqual(observed, [(D0, dt.datetime.fromisoformat('2026-10-15').timestamp())])
        self.assertEqual(result['coverage']['wechat']['status'], 'missing')
        self.assertEqual(result['coverage']['feedback']['status'], 'missing')
        self.assertEqual(S.collect(DAY, '00:00', pc_reader=reader, **self.kw)['rows'], [])
        self.assertEqual(S.collect(DAY, '24:00', pc_reader=reader, **self.kw), result)
        for bad in ('24:01', '1:00', '13:60'):
            with self.assertRaises(ValueError):
                S.collect(DAY, bad, **self.kw)

    def test_file_errors_and_scrubbing(self):
        transcript = self.root / 'transcript.jsonl'
        write_jl(transcript, [{'t': D0 + 1, 'end': D0 + 2, 'who': '本人', 'text': '密码: secretvalue'}])
        with transcript.open('a') as f:
            f.write('{bad\n')
        self.kw['transcripts'] = transcript
        result = S.collect(DAY, None, **self.kw)
        self.assertEqual(result['coverage']['speech']['status'], 'partial')
        self.assertNotIn('secretvalue', str(result))
        self.assertEqual(S.collect(DAY, None, pc_reader=lambda a, b: 1 / 0, **self.kw)['coverage']['computer']['status'], 'error')


if __name__ == '__main__':
    unittest.main()
