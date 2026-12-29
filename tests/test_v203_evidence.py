"""Additional v2.0.3 audit regressions. All verification examples are simulated."""
import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from radar.db import Store, SALE_FIELDS
from radar.engine import analyse, price_summary
from radar.imports import import_items, parse_text
from radar.model import now
from tests.fixtures import fixture, sold, seed


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec='seconds')


def browser_row(number=11, days=3, **fields):
    observed = ago(days) if days is not None else ''
    defaults = dict(source_method='浏览器辅助导入：公开详情', page_observed_at=observed,
                    observation_time_basis='用户确认' if observed else '未知',
                    price_kind='挂牌快照' if observed else '观察时间未知',
                    collected_at=observed or now(), state='在售' if observed else '未知',
                    published_at='', capture_hash='a'*64)
    defaults.update(fields)
    return fixture(number, **defaults)


class Database(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='模拟_证据_')
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name)/'测试库.db', True)
        self.addCleanup(self.store.close)

    def save(self, item):
        return self.store.upsert(item, mode='manual', actor='模拟核验人', reason='模拟更正')

    def revoke(self, item, **scope):
        return self.store.revoke_verification(item.key, actor='模拟核验人', reason='模拟撤销',
                                              confirmed=True, **scope)


class EvidenceTests(Database):
    def test_corrected_transaction_id_replaces_only_active_reference(self):
        original = sold(13)
        self.store.upsert(original)
        corrected = replace(original, transaction_id='SIM-UPDATE', evidence='【模拟】新凭证', sold_price=12500)
        self.save(corrected)
        refs = self.store.samples(original.group)
        self.assertEqual([s['amount'] for s in refs], [12500])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM samples').fetchone()[0], 2)
        self.assertIn(original.evidence, self.store.evidence_history(original.key)[-1]['before_payload'])

    def test_revoke_after_correction_does_not_leave_old_price_in_market(self):
        original = sold(13)
        self.store.upsert(original)
        self.save(replace(original, transaction_id='SIM-REPLACED'))
        self.revoke(original)
        self.assertEqual(self.store.samples(original.group), [])
        self.assertEqual(len(self.store.history(original.key)), 1)

    def test_revoked_listing_cannot_be_reactivated_by_csv_with_different_id(self):
        row = sold(1, item_checked=True)
        self.store.upsert(row)
        self.revoke(row, item_check=True)
        incoming = replace(row, transaction_id='SIM-OTHER', evidence='【模拟】过期导出')
        import_items(self.store, parse_text(json.dumps([incoming.export()])))
        stored = self.store.get_listing(row.key)
        self.assertIsNone(stored.sold_price)
        self.assertFalse(stored.item_checked)
        self.assertFalse(self.store.samples(row.group))

    def test_checked_and_noted_manual_listing_survives_contradictory_csv(self):
        row = fixture(4, item_checked=True, notes='【模拟】已核对编号及铭牌', seller_id='人工值')
        self.save(row)
        self.store.review(row.key, '已排除')
        incoming = fixture(4, seller_id='', item_checked=False, source_trust=100, model='冲突型号',
                           condition='未知', asking_price='45', notes='替换备注')
        import_items(self.store, [incoming])
        stored = self.store.get_listing(row.key)
        self.assertEqual((stored.item_checked, stored.model, stored.seller_id, stored.notes),
                         (True, row.model, row.seller_id, row.notes))
        self.assertEqual((stored.review_state, stored.asking_price), ('已排除', 4500))

    def test_partial_evidence_is_not_cleared_by_refresh(self):
        row = fixture(2, evidence='【模拟】待核的订单路径', verifier='模拟核验人', evidence_kind='订单凭证')
        self.save(row)
        self.store.upsert(fixture(2))
        stored = self.store.get_listing(row.key)
        self.assertTrue(all(getattr(row, f)==getattr(stored, f) for f in SALE_FIELDS))
        self.assertEqual(self.store.samples(row.group), [])

    def test_edit_cannot_clear_partial_evidence_without_explicit_revocation(self):
        row = fixture(3, evidence='【模拟】尚待复查的证据')
        self.save(row)
        with self.assertRaises(ValueError):
            self.save(replace(row, evidence=''))
        self.assertEqual(self.store.get_listing(row.key).evidence, row.evidence)

    def test_manual_reverification_after_changed_transaction_id_is_audited(self):
        row = sold(1)
        self.store.upsert(row)
        self.revoke(row)
        self.save(replace(row, transaction_id='SIM-NEW'))
        self.assertEqual(len(self.store.samples(row.group)), 1)
        self.assertIn('显式撤销核验', [r['action'] for r in self.store.evidence_history(row.key)])
        self.assertEqual(self.store.evidence_history(row.key)[-1]['action'], '人工保存')

    def test_legacy_superseded_sample_never_counts_twice(self):
        row = sold(12)
        self.store.upsert(row)
        # A v2.0.2 database could carry two transactions for a single corrected listing.
        with self.store.conn:
            self.store.conn.execute("INSERT INTO samples SELECT '模拟平台|SIM-LEGACY',listing_key,group_key,"
                                    "100,sold_at,'旧模拟凭证',verifier,holding_days,source_trust FROM samples")
        self.assertEqual(len(self.store.samples(row.group)), 1)

    def test_ordinary_refresh_does_not_rewrite_verified_sample_row(self):
        row = sold(9)
        self.store.upsert(row)
        with self.store.conn:
            self.store.conn.execute("CREATE TEMP TRIGGER sale_guard BEFORE UPDATE ON samples "
                                    "BEGIN SELECT RAISE(ABORT,'verification rewrite'); END")
        self.store.upsert(fixture(9, asking_price='43'))
        self.assertEqual(self.store.get_listing(row.key).asking_price, 4300)
        self.assertEqual(len(self.store.samples(row.group)), 1)

    def test_review_change_has_before_and_after_history(self):
        row = sold()
        self.store.upsert(row)
        self.store.review(row.key, '已排除')
        event = self.store.evidence_history(row.key)[-1]
        self.assertEqual(json.loads(event['before_payload'])['review_state'], row.review_state)
        self.assertEqual(json.loads(event['after_payload'])['review_state'], '已排除')

    def test_transaction_holds_write_lock_before_read(self):
        # Stale read-then-write from the import worker must not race a UI edit.
        other = sqlite3.connect(self.store.path, timeout=0)
        self.addCleanup(other.close)
        with self.store.transaction():
            with self.assertRaises(sqlite3.OperationalError):
                other.execute('BEGIN IMMEDIATE')

    def test_nested_revoke_rolls_back_with_outer_failure(self):
        row = sold()
        self.store.upsert(row)
        with self.assertRaises(RuntimeError):
            with self.store.transaction():
                self.revoke(row)
                raise RuntimeError('模拟后续失败')
        self.assertEqual(len(self.store.samples(row.group)), 1)
        self.assertEqual(self.store.get_listing(row.key).sold_price, row.sold_price)

    def test_blank_evidence_is_invalid(self):
        with self.assertRaises(ValueError):
            sold(evidence='  ')

    def test_zero_sale_is_invalid(self):
        with self.assertRaises(ValueError):
            sold(amount='0')

    def test_noop_revocation_cannot_reserve_unrelated_transaction(self):
        row = fixture()
        self.store.upsert(row)
        with self.assertRaises(ValueError):
            self.revoke(row)
        self.assertFalse(self.store.evidence_history(row.key))


class ObservationMergeTests(Database):
    def test_confirming_older_observation_after_unknown_import_corrects_same_file(self):
        unknown = browser_row(days=None)
        known = browser_row(days=4)
        self.store.upsert(unknown)
        self.store.upsert(known)
        saved = self.store.get_listing(unknown.key)
        self.assertEqual(saved.page_observed_at, known.page_observed_at)
        self.assertEqual(saved.observation_time_basis, '用户确认')
        self.assertEqual(saved.price_kind, '挂牌快照')
        self.assertEqual(self.store.history(known.key)[-1]['observed_at'], known.page_observed_at)

    def test_later_import_time_does_not_supersede_confirmed_observation(self):
        known = browser_row()
        self.store.upsert(known)
        self.store.upsert(browser_row(days=None, asking_price='2', capture_hash='b'*64))
        saved = self.store.get_listing(known.key)
        self.assertEqual(saved.page_observed_at, known.page_observed_at)
        self.assertEqual(saved.asking_price, known.asking_price)

    def test_history_does_not_use_import_time_as_observation(self):
        row = browser_row(days=None)
        self.store.upsert(row)
        self.assertEqual(self.store.history(row.key)[0]['observed_at'], '')

    def test_same_instant_card_does_not_replace_detail(self):
        row = browser_row()
        card = replace(row, source_method='浏览器辅助导入：公开推荐/搜索卡', state='未知', asking_price=50)
        self.store.upsert(row)
        self.store.upsert(card)
        saved = self.store.get_listing(row.key)
        self.assertEqual((saved.state, saved.asking_price), (row.state, row.asking_price))

    def test_csv_without_id_matches_existing_goofish_observation(self):
        url = 'https://www.goofish.com/item?id=1234567890123&categoryId=0'
        row = sold(9, platform='闲鱼', external_id='1234567890123', url=url)
        self.store.upsert(row)
        incoming = parse_text('title,platform,url,asking_price,is_demo\n【模拟】重复,闲鱼,'+url+',42,true\n','csv')
        import_items(self.store, incoming)
        self.assertEqual(len(self.store.listings()), 1)
        self.assertEqual(self.store.get_listing(row.key).evidence, row.evidence)

    def test_unstamped_csv_is_not_current_sale(self):
        row = parse_text('title,platform,url,asking_price,is_demo\n【模拟】缺时间与状态,模拟平台,,42,true\n','csv')[0]
        self.assertEqual((row.state, row.price_kind), ('未知','观察时间未知'))

    def test_unknown_observation_can_never_make_priced_offer(self):
        seed(self.store)
        self.assertIsNone(analyse(browser_row(100, None), self.store)['profit'])


class MarketTests(Database):
    def test_new_outlier_does_not_refresh_five_stale_valid_sales(self):
        for n in range(5):
            self.store.upsert(sold(n, '100', days=30))
        self.store.upsert(sold(8, '9999', days=1))
        reference = price_summary(self.store.samples(fixture().group))
        self.assertFalse(reference['sufficient'])
        self.assertGreaterEqual(reference['newest_age_days'], 29)
        self.assertIsNone(analyse(fixture(50), self.store)['profit'])

    def test_ignored_by_human_never_outputs_profit(self):
        seed(self.store)
        row = fixture(330, review_state='已排除')
        result = analyse(row, self.store)
        self.assertEqual(result['decision_status'], '已人工排除')
        self.assertIsNone(result['profit'])

    def test_old_browser_capture_is_not_current_even_if_csv_changes_collection_date(self):
        seed(self.store)
        row = browser_row(88, 10, collected_at=now())
        result = analyse(row, self.store)
        self.assertIsNone(result['profit'])
        self.assertIn('待刷新在售报价', result['pending_checks'])

    def test_candidate_url_never_qualifies_as_obtained_photo(self):
        seed(self.store)
        row = fixture(88, item_checked=True, image_urls='https://example.invalid/unverified.png')
        result = analyse(row, self.store, {'budget':100000, 'reserve':0, 'fee_verified':True,
                                         'fee_source':'模拟', 'fee_checked_at':'2026-10-01'})
        self.assertNotEqual(result['grade'], 'A')
        self.assertIn('缺少有效商品图', result['pending_checks'])

    def test_unknown_variant_tokens_cannot_make_comparable_group(self):
        self.assertEqual(fixture(variant=' 未知 ').group, '')
        self.assertEqual(fixture(variant='---').group, '')

    def test_visible_defect_not_used_as_functional_exit(self):
        seed(self.store)
        result = analyse(fixture(888, description='滚轮失灵，需要更换'), self.store)
        self.assertIsNone(result['profit'])
        self.assertIn('待人工核实', result['pending_checks'])

    def test_risk_rows_do_not_supply_market_exit_evidence(self):
        for number in range(6):
            self.store.upsert(sold(90+number, title='【模拟】仅配件 空盒'))
        self.assertIsNone(analyse(fixture(50), self.store)['profit'])
