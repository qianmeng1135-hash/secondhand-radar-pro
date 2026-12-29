"""Independent follow-up cases. Any transactions here are isolated demo fixtures."""
from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest

from radar.browser_import import identity
from radar.db import Store
from radar.engine import analyse, asking_comparison, prepare_asking_index, price_summary, task_match
from radar.imports import import_items, parse_text, read_file
from radar.model import Listing, now
from tests.fixtures import fixture, sold


def device(n=42, model='Surface Pro 7', *, sale=False, **fields):
    defaults = dict(brand='微软', model=model, title='【模拟】微软 '+model+' 平板',
                    category='平板', variant='16GB/256GB')
    defaults.update(fields)
    return sold(n, amount='5000', **defaults) if sale else fixture(n, asking_price='3000', **defaults)


class TemporaryStore(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix='补充核验 ')
        self.addCleanup(sandbox.cleanup)
        self.path = Path(sandbox.name)/'核查.sqlite3'
        self.db = Store(self.path, demo=True)
        self.addCleanup(lambda: self.db.close())

    def reopen(self):
        self.db.close()
        self.db = Store(self.path, demo=True)


class ModelIsolation(TemporaryStore):
    def test_plus_never_prices_base_in_either_direction(self):
        for n in range(5):
            self.db.upsert(device(n, 'Surface Pro 7+', sale=True))
        self.reopen()
        outcome = analyse(device(), self.db)
        self.assertIsNone(outcome['profit'])
        self.assertEqual(outcome['summary']['n'], 0)
        self.assertEqual(outcome['decision_status'], '缺少成交证据')
        correct = analyse(device(51, 'Surface Pro 7＋'), self.db)
        self.assertEqual(correct['summary']['n'], 5)
        self.assertTrue(correct['profit'])

    def test_adding_two_partial_groups_never_meets_threshold(self):
        for n in range(6):
            model = 'Surface Pro 7' + ('+' if n % 2 else '')
            self.db.upsert(device(n, model, sale=True))
        for model in ['Surface Pro 7','Surface Pro 7+']:
            candidate = device(70, model)
            self.assertEqual(len(self.db.samples(candidate.group)),3)
            result = analyse(candidate,self.db)
            self.assertFalse(result['summary']['sufficient'])
            self.assertIsNone(result['profit'])

    def test_punctuation_distinguishes_models(self):
        for a,b in [('7','7+'), ('007','0.07'),('A-1','A1'),('A/2','A2'),('X_2','X2'),('A 12 3','A 1 23')]:
            with self.subTest(a=a,b=b):
                self.assertNotEqual(device(model=a).group,device(model=b).group)

    def test_configuration_separators_distinguish_versions(self):
        for a,b in [('6+128','61+28'), ('2.4G','24G'),('1/2/3','12/3'), ('Pro+','Pro')]:
            with self.subTest(a=a,b=b):
                self.assertNotEqual(device(variant=a).group,device(variant=b).group)

    def test_fullwidth_case_and_equivalent_spacing_match(self):
        a = device(model='Surface Pro 7＋', variant='16GB ／ 256GB')
        b = device(model='surfacePRO7+', variant='16gb/256gb')
        self.assertEqual(a.group,b.group)
        self.assertNotEqual(a.group,device(model='Surface Pro 7').group)

    def test_delimiters_cannot_move_between_fields(self):
        a = device(model='A|B',variant='C')
        b = device(model='A',variant='B|C')
        c = device(model='A%7CB',variant='C')
        self.assertEqual(len({a.group,b.group,c.group}),3)
        self.assertTrue(all(x.group for x in (a,b,c)))

    def test_plus_exact_model_task_filter(self):
        task = {'models':'Surface Pro 7+'}
        self.assertFalse(task_match(device(),task))
        self.assertTrue(task_match(device(model='Surface Pro 7＋'),task))

    def test_asking_prices_do_not_cross_plus_boundary(self):
        rows = [device(i,'Surface Pro 7+') for i in range(5)]
        index = prepare_asking_index(rows)
        self.assertIsNone(asking_comparison(device(),index))
        self.assertEqual(asking_comparison(rows[0],index)['n'],5)

    def test_goofish_visible_suffix_does_not_disappear(self):
        base = identity('罗技 G502 X 无线鼠标')
        self.assertNotEqual(base,identity('罗技 G502 X+ 无线鼠标'))
        self.assertNotEqual(base,identity('罗技 G502 X PLUS 无线鼠标'))

    def test_legacy_index_can_still_use_exact_rows_without_touching_sales(self):
        a = device(5, 'Surface Pro 7+', sale=True)
        self.db.upsert(a)
        # Seed the schema-3 coarse index exactly as v2.0.3 would store it.
        old='微软|surfacepro7|16gb256gb|95新|完整'
        with self.db.conn:
            self.db.conn.execute('UPDATE samples SET group_key=?',(old,))
            self.db.conn.execute('UPDATE listings SET group_key=?',(old,))
        self.db.conn.executescript("""
            CREATE TRIGGER no_sample_rewrite BEFORE UPDATE ON samples
            BEGIN SELECT RAISE(ABORT,'unexpected sample UPDATE'); END;
            CREATE TRIGGER no_sample_delete BEFORE DELETE ON samples
            BEGIN SELECT RAISE(ABORT,'unexpected sample DELETE'); END;
        """)
        self.reopen()
        self.db.upsert(replace(a,asking_price=405000,collected_at=now()))
        self.assertEqual(self.db.active_sample_count(),1)
        self.assertEqual(len(self.db.samples(a.group)),1)
        self.assertFalse(self.db.samples(device().group))
        self.assertEqual(self.db.get_listing(a.key).evidence,a.evidence)

    def test_manual_version_correction_transfers_only_current_reference(self):
        old = device(7,'Surface Pro 7+',sale=True)
        self.db.upsert(old)
        corrected = replace(old,model='Surface Pro 7',title='【模拟】微软 Surface Pro 7 平板')
        self.db.upsert(corrected, mode='manual',actor='模拟员',reason='测试更正')
        self.assertEqual(self.db.samples(old.group),[])
        self.assertEqual(len(self.db.samples(corrected.group)),1)
        prior=json.loads(self.db.evidence_history(old.key)[-1]['before_payload'])
        self.assertEqual(prior['model'],old.model)


PLATFORM='V2EX 二手交易'
LINK='https://www.v2ex.com/t/980000000007'
ID='980000000007'


def csv_row(url=LINK, timestamp='2026-12-26T16:00:00+00:00'):
    return parse_text('platform,title,url,asking_price,collected_at,is_demo\n'
                      f'{PLATFORM},【模拟】报价更新,{url},7999,{timestamp},true\n','csv')[0]


class TopicIdentity(TemporaryStore):
    def test_actual_topic_export_and_minimal_csv_are_one_record(self):
        from .web_fixtures import EXAMPLES
        from radar.build_smoke import load_corpus
        from radar.imports import export_file
        original, _, topics = load_corpus(EXAMPLES)
        source = Store(self.path.with_name('临时回放.db'))
        try:
            self.assertEqual(import_items(source, original + topics)['new'], 73)
            path = self.path.with_name('模拟报价.json')
            export_file(source, path)
            initial = next(row for row in read_file(path) if row.url == LINK)
        finally:
            source.close()
        csv=parse_text('title,platform,url,asking_price\n'
                       f'{initial.title},{initial.platform},{initial.url},8050\n','csv')[0]
        self.assertEqual(csv.key,initial.key)
        store = Store(self.path.with_name('实物主题.db'))
        try:
            self.assertEqual(import_items(store,[initial,csv])['new'],1)
            self.assertEqual(len(store.listings()),1)
            self.assertEqual(store.get_listing(initial.key).page_observed_at,initial.page_observed_at)
            self.assertEqual(store.active_sample_count(),0)
        finally:
            store.close()

    def test_host_trailing_slash_query_and_fragment(self):
        variants = [LINK, LINK+'/',LINK+'?utm_source=copy#reply1',
                    'https://v2ex.com/t/980000000007/#reply5']
        self.assertEqual({csv_row(x).external_id for x in variants},{ID})
        self.assertEqual(len({csv_row(x).key for x in variants}),1)

    def test_manual_field_disagreement_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'ID'):
            Listing.from_dict(dict(title='示例',platform=PLATFORM,url=LINK,asking_price=1,external_id='1234'))

    def test_non_topic_or_different_platform_cannot_become_topic(self):
        for url in ('https://www.v2ex.com/go/all4all','https://v2ex.com/t/980000000007/other',
                    'https://v2ex.com.example.invalid/t/980000000007','https://example.invalid/t/980000000007',
                    'https://www.v2ex.com:9999/t/980000000007'):
            self.assertFalse(csv_row(url).external_id)
        self.assertFalse(Listing.from_dict(dict(title='示例',url=LINK,platform='其他',asking_price=1)).external_id)

    def test_csv_first_then_identified_topic(self):
        old=csv_row(LINK+'?p=1#reply8')
        self.db.upsert(old)
        self.db.review(old.key,'已观察')
        later=replace(old,external_id=ID,url=LINK,asking_price=805000,collected_at=now())
        self.assertEqual(self.db.upsert(later),'changed')
        self.assertEqual(len(self.db.listings()),1)
        self.assertEqual(self.db.get_listing(later.key).review_state,'已观察')
        self.assertEqual(len(self.db.history(later.key)),2)

    def test_current_sale_and_revocation_survive_minimal_csv(self):
        a = sold(28, platform=PLATFORM,url=LINK,external_id=ID,item_checked=True,
                 collected_at='2025-01-01T00:00:00Z')
        self.db.upsert(a)
        self.db.review(a.key,'已观察')
        self.db.upsert(csv_row())
        self.assertEqual(len(self.db.listings()),1)
        saved=self.db.get_listing(a.key)
        self.assertEqual((saved.evidence,saved.sold_price,saved.review_state),(a.evidence,a.sold_price,'已观察'))
        self.db.revoke_verification(a.key,actor='模拟',reason='专项回放',confirmed=True,item_check=True)
        self.db.upsert(replace(a,transaction_id='模拟新编号',collected_at=now()))
        self.reopen()
        self.assertFalse(self.db.get_listing(a.key).item_checked)
        self.assertEqual(self.db.active_sample_count(),0)
        self.assertEqual(len(self.db.listings()),1)

    def test_single_legacy_url_key_preserves_fk_and_proof(self):
        old=replace(sold(62,item_checked=True),platform=PLATFORM,url=LINK+'?p=1',external_id='',
                    collected_at='2025-01-01T00:00:00Z')
        self.db.upsert(old)
        self.reopen()
        new=replace(csv_row(),external_id=ID)
        self.assertEqual(self.db.upsert(new),'changed')
        self.assertEqual(len(self.db.listings()),1)
        self.assertEqual(self.db.get_listing(new.key).key,old.key)
        self.assertEqual(len(self.db.history(old.key)),2)
        self.assertEqual(self.db.get_listing(old.key).evidence,old.evidence)
        self.assertEqual(self.db.active_sample_count(),1)

    def test_historical_quote_not_reactivated_by_ambiguous_csv(self):
        base=replace(csv_row(),external_id=ID,price_kind='历史挂牌',
                     source_method='浏览器辅助导入：V2EX 主题详情')
        self.db.upsert(base)
        later=replace(base,source_method='用户主动CSV导入',price_kind='挂牌价',
                      state='未知',collected_at=now(),asking_price=500)
        self.db.upsert(later)
        self.assertEqual(self.db.get_listing(base.key).price_kind,'历史挂牌')
        self.assertEqual(self.db.get_listing(base.key).asking_price,base.asking_price)

    def test_ambiguous_legacy_rows_refuse_auto_merge(self):
        for i in range(2):
            row=replace(sold(33+i),platform=PLATFORM,url=LINK+f'?p={i}',external_id='')
            self.db.upsert(row)
        self.reopen()
        with self.assertRaisesRegex(ValueError,'多条旧记录'):
            self.db.upsert(replace(csv_row(),external_id=ID))
        self.assertEqual(len(self.db.listings()),2)
        self.assertEqual(self.db.active_sample_count(),2)

    def test_conflicting_old_keys_cannot_inflate_reference_count(self):
        for i in range(5):
            row=replace(sold(41+i),platform=PLATFORM,url=LINK+f'?p={i}',external_id='')
            self.db.upsert(row)
        self.reopen()
        self.assertFalse(price_summary(self.db.samples(row.group))['sufficient'])
        self.assertFalse(analyse(fixture(99),self.db)['profit'])
        self.assertEqual(self.db.active_sample_count(),5)

    def test_existing_canonical_and_legacy_key_both_preserved(self):
        a = replace(sold(48),platform=PLATFORM,url=LINK,external_id=ID)
        b = replace(sold(49),platform=PLATFORM,url=LINK+'?p=1',external_id='')
        self.db.upsert(a)
        self.db.upsert(b)
        self.reopen()
        with self.assertRaisesRegex(ValueError,'多条旧记录'):
            self.db.upsert(replace(csv_row(),external_id=ID))
        self.assertEqual(len(self.db.listings()),2)
        self.assertEqual(self.db.active_sample_count(),2)
        self.assertEqual(price_summary(self.db.samples(a.group))['n'],0)

    def test_ambiguous_old_keys_cannot_supply_five_asking_prices(self):
        observations = [replace(fixture(n),platform=PLATFORM,url=LINK+f'?p={n}',external_id='') for n in range(5)]
        self.assertFalse(prepare_asking_index(observations))
