import copy
import unittest

try:
    from . import matter_apply as M
except ImportError:
    import matter_apply as M

DAY = '2026-12-03'
KEY = 'ML0123456789abcdef'


def todo(text, lid=''):
    return dict(text=text, ledger_id=lid, show=True, status='未办', fold_reason='')


def row(text, lid=''):
    return dict(text=text, ledger_id=lid, change='new', status='open', show=True)


def link(rel, lid='L1', effect='keep'):
    return dict(relation=rel, ledger_id=lid, effect=effect, proof='已核实', key=KEY)


class MatterApplyTest(unittest.TestCase):
    def setUp(self):
        self.ledger = {'items': [dict(id='L1', text='旧措辞', who='本人', status='done')]}

    def test_closed_reword_and_unrelated(self):
        ed = dict(todos=[todo('新措辞'), todo('新措辞的另一件事')],
                  ledger=[row('新措辞'), row('新措辞的另一件事')],
                  questions=[dict(about='新措辞'), dict(about='新措辞的另一件事')],
                  agent=[dict(id='C0'), dict(id='C1')])
        original = copy.deepcopy(ed['todos'][1])
        M.apply(ed, {'todos': {'0': 0}}, {'todos': {'C0': link('same')}}, self.ledger, DAY)
        self.assertEqual(ed['todos'][0]['ledger_id'], 'L1')
        self.assertFalse(ed['todos'][0]['show'])
        self.assertEqual(ed['ledger'][0]['change'], 'unchanged')
        self.assertEqual(ed['todos'][1], original)
        self.assertEqual(ed['questions'], [dict(about='新措辞的另一件事')])
        self.assertEqual(ed['agent'], [dict(id='C1')])

    def test_duplicate_same_open(self):
        self.ledger['items'][0]['status'] = 'open'
        ed = dict(todos=[todo('甲'), todo('乙')], ledger=[row('甲'), row('乙')])
        M.apply(ed, {'todos': {'0': 0, '1': 1}}, {'todos': {'C0': link('same'), 'C1': link('same')}}, self.ledger, DAY)
        self.assertEqual([x['show'] for x in ed['todos']], [True, False])
        self.assertEqual([x['ledger_id'] for x in ed['ledger']], ['L1', 'L1'])

    def test_new_cycle_and_idempotence_including_later_closed(self):
        ed = dict(todos=[todo('新一轮', 'L1')], ledger=[row('新一轮', 'L1')])
        before = copy.deepcopy(self.ledger)
        M.apply(ed, {'todos': {'0': 0}}, {'todos': {'C0': link('new_cycle')}}, self.ledger, DAY)
        self.assertEqual(self.ledger, before)
        self.assertEqual(ed['todos'][0]['ledger_id'], '')
        self.assertTrue(ed['ledger'][0]['matter_blocked'])
        self.assertEqual(ed['todos'][0]['matter_key'], KEY)
        self.ledger['items'].append(dict(id='L2', status='done', matter_key=KEY))
        M.refresh(ed, self.ledger, DAY)
        self.assertEqual(ed['todos'][0]['ledger_id'], 'L2')
        self.assertFalse(ed['todos'][0]['show'])
        # A fresh replay binds the previously closed cycle too.
        ed2 = dict(todos=[todo('新一轮')], ledger=[])
        M.apply(ed2, {'todos': {'0': 0}}, {'todos': {'C0': link('new_cycle')}}, self.ledger, DAY)
        self.assertEqual(ed2['todos'][0]['ledger_id'], 'L2')
        self.assertFalse(ed2['todos'][0]['show'])

    def test_late_close_and_hidden(self):
        self.ledger['items'][0]['status'] = 'open'
        ed = dict(todos=[todo('甲')], ledger=[row('甲')])
        M.apply(ed, {'todos': {'0': 0}}, {'todos': {'C0': link('same')}}, self.ledger, DAY)
        self.ledger['items'][0]['status'] = 'dropped'
        M.refresh(ed, self.ledger, DAY)
        self.assertFalse(ed['todos'][0]['show'])
        self.assertEqual(ed['ledger'][0]['status'], 'dropped')
        for extra in ({'owner': 'AI'}, {'remind_on': '2026-12-05'}, {'status': 'waiting'}):
            item = dict(id='L1', status='open')
            item.update(extra)
            ed = dict(todos=[todo('甲')], ledger=[row('甲')])
            M.apply(ed, {'todos': {'0': 0}}, {'todos': {'C0': link('same', effect='keep')}}, {'items': [item]}, DAY)
            if extra.get('status') == 'waiting':
                self.assertEqual(ed['todos'][0]['kind'], '等对方')
                self.assertEqual(ed['todos'][0]['judge']['owner'], '对方')
                self.assertTrue(ed['todos'][0]['show'])
            else:
                self.assertFalse(ed['todos'][0]['show'])

    def test_done_guard_and_exact_pair(self):
        self.ledger['items'][0]['status'] = 'open'
        ed = dict(todos=[todo('甲')], ledger=[row('甲')])
        M.apply(ed, {'todos': {'0': 0}}, {'todos': {'C0': link('same', effect='done')}}, self.ledger, DAY)
        self.assertEqual(ed['ledger'][0]['change'], 'done')
        self.assertEqual(ed['ledger'][0]['matter_done_proof'], '已核实')
        self.ledger['items'][0]['owner'] = 'AI'
        ed = dict(todos=[todo('甲')], ledger=[row('甲')])
        M.apply(ed, {'todos': {'0': 0}}, {'todos': {'C0': link('same', effect='done')}}, self.ledger, DAY)
        self.assertEqual(ed['ledger'][0]['change'], 'unchanged')
        ed = dict(todos=[todo('甲')], ledger=[row('甲但不同')])
        M.apply(ed, {'todos': {'0': 0}}, {'todos': {'C0': link('same')}}, self.ledger, DAY)
        self.assertEqual(ed['ledger'][0]['ledger_id'], '')


if __name__ == '__main__':
    unittest.main()
