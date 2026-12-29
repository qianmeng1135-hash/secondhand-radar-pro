"""Audit regressions. All proof/trade overlays are SIMULATED, in temporary demo DBs.

The two immutable real HTML fixtures are reused for parser/image checks only;
synthetic proof overlays on their IDs must never be exported as actual sales.
"""
from dataclasses import replace,asdict
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from radar.browser_import import parse_browser_html,read_saved_page,merge_browser_items
from radar.db import Store,SALE_FIELDS,IDENTITY_FIELDS
from radar.engine import analyse
from radar.image_quality import screen_image_urls,image_url_reason
from radar.imports import import_items,parse_text,export_file,import_file
from radar.model import Listing,date,now
from .fixtures import fixture,sold,seed

from .web_fixtures import OFFERS
PAGES=sorted(OFFERS.glob('*.html'))


class EvidenceRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=Store(self.root/'模拟证据回归.sqlite3',True)
        self.original=sold(1,item_checked=True,notes='【模拟回归】核验笔记',image_paths='模拟图片位置')
        self.store.upsert(self.original);self.store.review(self.original.key,'已观察')
    def tearDown(self):self.store.close();self.temp.cleanup()
    def assert_protected(self,before,after):
        for name in SALE_FIELDS+IDENTITY_FIELDS+('item_checked','notes','image_paths'):
            self.assertEqual(getattr(after,name),getattr(before,name),name)
        self.assertEqual(after.review_state,'已观察')
        self.assertEqual(len(self.store.samples(before.group)),1)
    def test_ordinary_refresh_retains_sale_proof_and_manual_review(self):
        incoming=fixture(1,asking_price='45',state='未知',notes='网页刷新备注')
        self.store.upsert(incoming)
        saved=self.store.get_listing(incoming.key)
        self.assert_protected(self.original,saved)
        self.assertEqual(saved.asking_price,4500);self.assertEqual(saved.observation_state,'未知')
        self.assertEqual(saved.observation_notes,'网页刷新备注')
        self.assertEqual([h['amount'] for h in self.store.history(incoming.key)],[4000,4500])
    def test_contradictory_csv_verification_cannot_overwrite_existing_proof(self):
        incoming=sold(1,'1',item_checked=False,evidence='【模拟】另一个凭证',transaction_id='SIM-OTHER',
                      model='另一个型号',condition='8新',source_trust=1)
        import_items(self.store,[incoming])
        saved=self.store.get_listing(incoming.key);self.assert_protected(self.original,saved)
        self.assertEqual(saved.source_trust,self.original.source_trust)
    def test_csv_without_verification_columns_preserves_existing_evidence(self):
        text='title,platform,url,asking_price,is_demo\n【模拟】重复CSV,模拟平台,https://example.invalid/item?id=1,42,true\n'
        import_items(self.store,parse_text(text,'csv'))
        self.assert_protected(self.original,self.store.get_listing(self.original.key))
    def test_actual_browser_refresh_path_preserves_synthetic_overlay_in_demo_db(self):
        # The HTML is real; the overlaid proof is explicitly artificial and isolated.
        item=read_saved_page(PAGES[0]).items[0]
        base=replace(item,is_demo=True,state='已售',sold_price=1234,sold_at=now(),evidence_verified=True,
                     evidence='【模拟叠加】不是该商品真实成交',evidence_kind='订单凭证',transaction_id='SIM-BROWSER',
                     verifier='自动化模拟',item_checked=True,condition='95新',completeness='完整')
        self.store.upsert(base)
        for _ in range(2):import_items(self.store,[replace(x,is_demo=True) for x in read_saved_page(PAGES[0]).items])
        saved=self.store.get_listing(base.key)
        self.assertEqual(saved.sold_price,1234);self.assertEqual(saved.evidence,base.evidence)
        self.assertTrue(saved.item_checked);self.assertEqual(saved.group,base.group)
    def test_older_observation_does_not_erase_evidence_or_history(self):
        count=len(self.store.evidence_history(self.original.key))
        old=fixture(1,asking_price='1',collected_at=(date(self.original.collected_at)-timedelta(days=1)).isoformat())
        self.store.upsert(old)
        self.assert_protected(self.original,self.store.get_listing(old.key))
        self.assertEqual(len(self.store.evidence_history(old.key)),count)
    def test_restart_persists_protected_sale(self):
        self.store.upsert(fixture(1));path=self.store.path;self.store.close();self.store=Store(path,True)
        self.assert_protected(self.original,self.store.get_listing(self.original.key))
    def test_manual_edits_require_actor_and_reason(self):
        with self.assertRaises(ValueError):self.store.upsert(self.original,mode='manual')
        self.assert_protected(self.original,self.store.get_listing(self.original.key))
    def test_manual_save_cannot_clear_sale_verification(self):
        for item in [replace(self.original,sold_price=None),replace(self.original,sold_price=None,evidence_verified=False)]:
            with self.subTest(item=item),self.assertRaises(ValueError):
                self.store.upsert(item,mode='manual',actor='模拟操作者',reason='试图普通清空')
        self.assertEqual(len(self.store.samples(self.original.group)),1)
    def test_manual_save_cannot_clear_item_check(self):
        with self.assertRaises(ValueError):
            self.store.upsert(replace(self.original,item_checked=False),mode='manual',actor='模拟',reason='试图清空')
    def test_manual_correction_retains_before_and_after_proof(self):
        correction=replace(self.original,sold_price=10100,evidence='【模拟】更正后的凭证')
        self.store.upsert(correction,mode='manual',actor='模拟核验人',reason='凭证金额更正')
        events=self.store.evidence_history(self.original.key);last=events[-1]
        self.assertEqual(json.loads(last['before_payload'])['sold_price'],10000)
        self.assertEqual(json.loads(last['after_payload'])['sold_price'],10100)
        self.assertEqual(last['reason'],'凭证金额更正');self.assertEqual(self.store.samples(correction.group)[0]['amount'],10100)
    def test_revocation_requires_separate_confirmation_actor_and_reason(self):
        for args in [dict(actor='模拟',reason='原因'),dict(actor='',reason='原因',confirmed=True),
                     dict(actor='模拟',reason='',confirmed=True),dict(actor='模拟',reason='原因',confirmed=True,sale=False)]:
            with self.subTest(args=args),self.assertRaises(ValueError):self.store.revoke_verification(self.original.key,**args)
        self.assertEqual(len(self.store.samples(self.original.group)),1)
    def revoke(self,**changes):
        return self.store.revoke_verification(self.original.key,actor='模拟核验人',reason='凭证应退出统计（模拟）',confirmed=True,**changes)
    def test_revocation_deactivates_sample_but_keeps_original_evidence(self):
        self.revoke();self.assertEqual(self.store.samples(self.original.group),[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM samples').fetchone()[0],1)
        event=self.store.evidence_history(self.original.key)[-1]
        self.assertEqual(json.loads(event['before_payload'])['evidence'],self.original.evidence)
        self.assertIsNone(self.store.get_listing(self.original.key).sold_price)
    def test_old_csv_cannot_resurrect_revoked_sale(self):
        self.revoke();import_items(self.store,[self.original])
        self.assertIsNone(self.store.get_listing(self.original.key).sold_price)
        self.assertEqual(self.store.samples(self.original.group),[])
    def test_old_csv_cannot_resurrect_revoked_item_check(self):
        self.revoke(sale=False,item_check=True);import_items(self.store,[self.original])
        self.assertFalse(self.store.get_listing(self.original.key).item_checked)
        self.assertEqual(len(self.store.samples(self.original.group)),1)
    def test_explicit_reverification_can_restore_sample_without_erasing_revoke_event(self):
        self.revoke(item_check=True)
        self.store.upsert(self.original,mode='manual',actor='模拟复核人',reason='明确重新核验')
        self.assertEqual(len(self.store.samples(self.original.group)),1)
        actions=[e['action'] for e in self.store.evidence_history(self.original.key)]
        self.assertIn('显式撤销核验',actions);self.assertEqual(actions[-1],'人工保存')
    def test_backup_restore_keeps_revoke_history_and_inactive_status(self):
        self.revoke();backup=self.root/'备份.sqlite3';self.store.backup(backup)
        self.store.upsert(self.original,mode='manual',actor='模拟',reason='重新确认')
        self.store.restore(backup)
        self.assertEqual(self.store.samples(self.original.group),[])
        self.assertIn('显式撤销核验',[e['action'] for e in self.store.evidence_history(self.original.key)])
    def test_observation_changes_keep_old_source_capture(self):
        first=fixture(20,capture_hash='a'*64,source_page='https://example.invalid/first')
        self.store.upsert(first)
        self.store.upsert(replace(first,capture_hash='b'*64,source_page='https://example.invalid/second',asking_price=4100))
        event=self.store.evidence_history(first.key)[-1]
        self.assertEqual(event['action'],'普通观察刷新')
        self.assertEqual(json.loads(event['before_payload'])['capture_hash'],'a'*64)
        self.assertEqual(json.loads(event['after_payload'])['capture_hash'],'b'*64)
    def test_schema2_upgrade_backs_up_and_retains_verification(self):
        path=self.store.path
        for table in ('evidence_events','sample_revocations','item_check_revocations'):
            self.store.conn.execute('DROP TABLE '+table)
        self.store.conn.execute('PRAGMA user_version=2');self.store.conn.commit();self.store.close()
        self.store=Store(path,True)
        self.assertEqual(self.store.conn.execute('PRAGMA user_version').fetchone()[0],3)
        backup=next(self.root.glob('*.pre-v3-*.sqlite3'))
        c=sqlite3.connect(backup)
        try:self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],2)
        finally:c.close()
        self.store.upsert(fixture(1));self.assert_protected(self.original,self.store.get_listing(self.original.key))
    def test_bulk_failure_rolls_back_proof_correction_and_audit(self):
        count=len(self.store.evidence_history(self.original.key))
        conflict=sold(99,transaction_id=self.original.transaction_id)
        with self.assertRaises(ValueError):
            import_items(self.store,[replace(self.original,sold_price=10100),conflict],mode='manual',actor='模拟',reason='批量更正')
        self.assertEqual(self.store.get_listing(self.original.key).sold_price,10000)
        self.assertEqual(len(self.store.evidence_history(self.original.key)),count)


class ObservationTimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html=PAGES[0].read_text(encoding='utf-8').replace('name="radar-observed-at"','name="no-observed-time"')
        cls.observed=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(timespec='seconds')
    def test_normal_saved_html_without_custom_metadata_remains_time_unknown(self):
        batch=parse_browser_html(self.html)
        self.assertGreaterEqual(len(batch.items),10);self.assertEqual(batch.observed_at,'')
        self.assertTrue(all(not i.page_observed_at and i.price_kind in ('观察时间未知','历史挂牌') for i in batch.items))
    def test_explicit_user_confirmation_enables_snapshot_time(self):
        batch=parse_browser_html(self.html,observed_at=self.observed,observation_confirmed=True)
        self.assertTrue(all(i.page_observed_at==self.observed and i.observation_time_basis=='用户确认' for i in batch.items))
        self.assertTrue(any(i.state=='在售' and i.price_kind=='挂牌快照' for i in batch.items))
    def test_declined_confirmation_does_not_adopt_metadata(self):
        batch=parse_browser_html(PAGES[0].read_text(encoding='utf-8'),observed_at=self.observed,observation_confirmed=False)
        self.assertTrue(all(not i.page_observed_at for i in batch.items))
    def test_file_saved_observed_imported_and_published_times_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'普通Edge另存为_中文.html';path.write_text(self.html,encoding='utf-8')
            os.utime(path,(946684800,946684800))
            batch=read_saved_page(path,observed_at=self.observed,observation_confirmed=True)
            for item in batch.items:
                self.assertEqual(item.file_saved_at,'2000-01-01T00:00:00+00:00')
                self.assertEqual(item.page_observed_at,self.observed)
                self.assertNotEqual(item.imported_at,item.file_saved_at)
                self.assertNotEqual(item.imported_at,item.page_observed_at)
                self.assertEqual(item.published_at,'')
    def test_mtime_alone_does_not_confirm_observation(self):
        batch=parse_browser_html(self.html,file_saved_at='2000-01-01T00:00:00+00:00')
        self.assertEqual(batch.observed_at,'');self.assertTrue(all(i.state!='在售' for i in batch.items))
    def test_fresh_clipboard_flag_alone_is_not_confirmation(self):
        batch=parse_browser_html(self.html,fresh_clipboard=True)
        self.assertEqual(batch.observed_at,'');self.assertTrue(all(not i.page_observed_at for i in batch.items))
    def test_future_confirmed_time_rejected(self):
        future=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        with self.assertRaises(ValueError):parse_browser_html(self.html,observed_at=future,observation_confirmed=True)
    def test_confirmed_time_requires_timezone_and_value(self):
        for value in ('','2026-01-01T00:00:00','invalid+08:00'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                parse_browser_html(self.html,observed_at=value,observation_confirmed=True)
    def test_supplied_time_without_confirmation_rejected(self):
        with self.assertRaises(ValueError):parse_browser_html(self.html,observed_at=self.observed)
    def test_snapshot_metadata_is_labeled_declared_not_user_confirmed(self):
        batch=read_saved_page(PAGES[0])
        self.assertTrue(all(i.observation_time_basis=='网页快照声明' for i in batch.items))
    def test_confirmed_unknown_recommendation_is_still_not_confirmed_for_sale(self):
        items=parse_browser_html(self.html,observed_at=self.observed,observation_confirmed=True).items
        self.assertTrue(all(i.state=='未知' for i in items if '推荐/搜索卡' in i.source_method))
    def test_all_time_fields_survive_csv_roundtrip(self):
        item=replace(parse_browser_html(self.html,observed_at=self.observed,observation_confirmed=True,
                     file_saved_at='2000-01-01T00:00:00+00:00').items[0],is_demo=True)
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/'模拟.sqlite3',True)
            try:
                store.upsert(item);p=Path(tmp)/'中文.csv';export_file(store,p)
                parsed=parse_text(p.read_text(encoding='utf-8-sig'),'csv')[0]
                for field in ('page_observed_at','observation_time_basis','file_saved_at','published_at'):
                    self.assertEqual(getattr(parsed,field),getattr(item,field))
            finally:store.close()


class ImageUrlRegressionTests(unittest.TestCase):
    def test_original_real_records_separate_61_urls_from_10_candidates(self):
        items=merge_browser_items([x for p in PAGES for x in read_saved_page(p).items])
        self.assertEqual(len(items),61)
        self.assertEqual(sum(bool(i.raw_image_urls) for i in items),61)
        self.assertEqual(sum(bool(i.image_urls) for i in items),10)
        self.assertEqual(sum(bool(screen_image_urls(i.raw_image_urls)['rejected']) for i in items),51)
    def test_tps_two_by_two_and_encoded_paths_rejected(self):
        for path in ('2-tps-2-2.png','a-tps-1-1.png','a-tps-8-50.png','a-%74ps-2-2.png'):
            with self.subTest(path=path):self.assertTrue(image_url_reason('https://img.example.invalid/'+path))
    def test_named_placeholder_and_avatar_rejected(self):
        for path in ('placeholder.png','transparent.gif','default_image.png','avatar.jpg'):
            with self.subTest(path=path):self.assertTrue(image_url_reason('https://img.example.invalid/'+path))
    def test_nonplaceholder_url_is_candidate_not_verified_image(self):
        result=screen_image_urls('https://img.example.invalid/product.jpg')
        self.assertEqual(result['candidate_count'],1);self.assertEqual(result['verified_image_count'],0)
        self.assertIn('未下载',result['note'])
    def test_duplicate_urls_not_double_counted(self):
        result=screen_image_urls('https://img.example.invalid/product.jpg\nhttps://img.example.invalid/product.jpg')
        self.assertEqual(result['raw_count'],1);self.assertEqual(result['candidate_count'],1)
    def test_placeholder_retained_only_in_raw_audit_field(self):
        url='https://img.example.invalid/2-tps-2-2.png';item=fixture(image_urls=url)
        self.assertEqual(item.image_urls,'');self.assertEqual(item.raw_image_urls,url)
        item.validate();self.assertEqual(item.image_urls,'');self.assertEqual(item.raw_image_urls,url)
    def test_current_candidates_not_confused_with_old_raw_urls(self):
        old=fixture(image_urls='https://img.example.invalid/old.jpg')
        changed=replace(old,image_urls='https://img.example.invalid/2-tps-2-2.png');changed.validate()
        info=json.loads(changed.image_screening)
        self.assertEqual(info['current_candidate_count'],0);self.assertEqual(changed.image_urls,'')
    def test_legacy_database_placeholder_is_filtered_on_read_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/'旧版模拟.sqlite3',True)
            try:
                item=fixture();store.upsert(item)
                old=asdict(item);old['image_urls']='https://img.example.invalid/2-tps-2-2.png'
                for name in ('raw_image_urls','image_screening'):old.pop(name,None)
                store.conn.execute('UPDATE listings SET payload=? WHERE key=?',(json.dumps(old),item.key));store.conn.commit()
                saved=store.get_listing(item.key);self.assertEqual(saved.image_urls,'');self.assertTrue(saved.raw_image_urls)
                output=Path(tmp)/'导出.json';export_file(store,output)
                self.assertFalse(parse_text(output.read_text(encoding='utf-8'),'json')[0].image_urls)
            finally:store.close()


class ClassificationRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'模拟分类.sqlite3',True)
    def tearDown(self):self.store.close();self.temp.cleanup()
    def test_no_sales_is_pending_evidence_not_explicit_risk(self):
        result=analyse(fixture(),self.store)
        self.assertEqual(result['grade'],'B');self.assertEqual(result['decision_status'],'缺少成交证据')
        self.assertIsNone(result['profit']);self.assertNotEqual(result['risk'],'高')
    def test_unknown_availability_is_separate_and_keeps_all_pending_reasons(self):
        result=analyse(fixture(state='未知'),self.store)
        self.assertEqual(result['decision_status'],'尚未确认在售');self.assertEqual(result['grade'],'B')
        self.assertIn('缺少成交证据',result['pending_checks']);self.assertIn('待人工核实',result['pending_checks'])
        self.assertIsNone(result['profit'])
    def test_deposit_fault_and_accessory_are_explicit_exclusions(self):
        for title in ('【模拟】定金 尾款另付','【模拟】故障不通电','【模拟】空盒仅配件'):
            with self.subTest(title=title):
                result=analyse(fixture(title=title),self.store)
                self.assertEqual(result['decision_status'],'明确风险排除');self.assertEqual(result['grade'],'C')
                self.assertIsNone(result['profit'])
    def test_negated_fault_is_not_explicit_exclusion(self):
        result=analyse(fixture(description='无故障，没有维修，无双击'),self.store)
        self.assertNotEqual(result['decision_status'],'明确风险排除')
    def test_with_market_evidence_still_needs_manual_verification(self):
        seed(self.store)
        result=analyse(fixture(88),self.store,{'budget':100000,'max_loss':100000,'reserve':0})
        self.assertEqual(result['decision_status'],'待人工核实');self.assertEqual(result['grade'],'B')
        self.assertIsNotNone(result['profit']);self.assertIn('情景',result['pricing_status'])
    def test_unknown_state_blocks_profit_even_with_sufficient_sales(self):
        seed(self.store);result=analyse(fixture(88,state='未知'),self.store)
        self.assertIsNone(result['profit']);self.assertEqual(result['decision_status'],'尚未确认在售')
    def test_unknown_time_blocks_profit_even_with_sufficient_sales(self):
        seed(self.store);result=analyse(fixture(88,price_kind='观察时间未知'),self.store)
        self.assertIsNone(result['profit']);self.assertIn('待确认观察时间或价格性质',result['pending_checks'])
    def test_legacy_browser_row_without_separate_observation_time_is_not_priced(self):
        seed(self.store);result=analyse(fixture(88,source_method='浏览器辅助导入：公开详情',price_kind='挂牌快照'),self.store)
        self.assertIsNone(result['profit']);self.assertIn('待确认观察时间或价格性质',result['pending_checks'])
    def test_sold_tag_without_sale_amount_is_not_a_transaction(self):
        result=analyse(fixture(state='已售',price_kind='历史挂牌'),self.store)
        self.assertEqual(result['decision_status'],'已售或下架');self.assertEqual(result['summary']['n'],0)
        self.assertIsNone(result['profit'])
    def test_placeholder_only_does_not_satisfy_image_requirement(self):
        seed(self.store)
        result=analyse(fixture(88,item_checked=True,image_urls='https://img.example.invalid/2-tps-2-2.png'),self.store,
                       {'budget':100000,'max_loss':100000,'reserve':0,'fee_verified':True,'fee_source':'模拟费率','fee_checked_at':'2026-11-01'})
        self.assertNotEqual(result['grade'],'A');self.assertIn('缺少有效商品图',result['pending_checks'])
    def test_real_61_records_never_gain_profit_from_reclassification(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/'合成HTML临时库.sqlite3')
            try:
                items=merge_browser_items([x for p in PAGES for x in read_saved_page(p).items]);import_items(store,items)
                results=[analyse(i,store) for i in items]
                self.assertTrue(all(r['profit'] is None for r in results))
                self.assertTrue(any(r['decision_status']=='尚未确认在售' for r in results))
                self.assertTrue(any(r['decision_status']=='明确风险排除' for r in results))
                self.assertTrue(any(r['decision_status']=='缺少成交证据' for r in results))
            finally:store.close()
