import csv
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError,HTTPError
from radar.model import Listing,cents,yuan,canonical_url,date,now
from radar.db import Store
from radar.engine import profit,platform_fee,price_summary,analyse,risks,task_match,DEFAULT_COSTS
from radar.imports import import_items,import_file,export_file,parse_text,read_file
from radar.ledger import totals,save_trade,cash_event,validate_trade
from radar.monitor import LocalMonitor
from radar.adapters import probe_zhuanzhuan_discovery,LocalFileSource
from radar.legacy import convert_legacy
from radar.identify import text_hints
from radar.notify import desktop_notify
from .fixtures import fixture,sold,seed


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.store=Store(self.root/'demo.sqlite3',True)
    def tearDown(self):self.store.close();self.temp.cleanup()


class MoneyTests(unittest.TestCase):
    def test_decimal_rounding(self):self.assertEqual(cents('0.105'),11)
    def test_currency_and_commas(self):self.assertEqual(cents('￥1,000.25'),100025)
    def test_nan_rejected(self):
        for v in ['NaN','Infinity','-1','foo']:
            with self.subTest(v=v),self.assertRaises(ValueError):cents(v)
    def test_tiny_price_rounds_zero_and_rejected(self):
        with self.assertRaises(ValueError):fixture(asking_price='.001')
    def test_zero_fee_profit(self):
        p=profit(10000,{'base':20000},{k:0 for k in ('buy_shipping','sell_shipping','packaging','reserve')})
        self.assertEqual(p['base']['net'],10000);self.assertEqual(p['base']['roi'],100)
    def test_negative_profit(self):self.assertLess(profit(10000,{'base':5000},{})['base']['net'],0)
    def test_costs_and_reserve_separate(self):
        p=profit(10000,{'conservative':15000},{'buy_shipping':500,'sell_shipping':600,'packaging':200,'testing':300,'repair':400,'other':100,'reserve':1000,'fee_rate':'2','fee_fixed':50})
        self.assertEqual(p['capital'],11300);self.assertEqual(p['conservative']['fee'],350)
        self.assertEqual(p['conservative']['net'],2550);self.assertEqual(p['conservative']['after_reserve'],1550)
    def test_fee_minimum_and_cap(self):
        self.assertEqual(platform_fee(1000,{'fee_rate':'1','fee_min':100}),100)
        self.assertEqual(platform_fee(100000,{'fee_rate':'5','fee_cap':500}),500)
    def test_fee_rounds_to_cent(self):self.assertEqual(platform_fee(105,{'fee_rate':'10'}),11)
    def test_invalid_fee(self):
        for r in ['-1','100','NaN']:
            with self.assertRaises(ValueError):platform_fee(100,{'fee_rate':r})
    def test_breakeven_includes_minimum(self):
        p=profit(10000,{}, {'buy_shipping':0,'sell_shipping':0,'packaging':0,'fee_min':500})
        self.assertEqual(p['breakeven'],10500)
    def test_breakeven_fee_cap(self):
        p=profit(10000,{}, {'buy_shipping':0,'sell_shipping':0,'packaging':0,'fee_rate':'10','fee_cap':700})
        self.assertEqual(p['breakeven'],10700)
    def test_zero_salvage_max_loss(self):self.assertEqual(profit(10000,{}, {})['worst_loss'],10800)
    def test_salvage_and_disposal(self):self.assertEqual(profit(10000,{}, {'salvage':2000,'liquidation_cost':500})['worst_loss'],9300)


class ModelTests(unittest.TestCase):
    def test_different_product_query_not_dedup(self):self.assertNotEqual(fixture(1).key,fixture(2).key)
    def test_tracker_dedup(self):self.assertEqual(fixture(1).key,fixture(1,url='https://example.invalid/item?id=1&utm_source=x').key)
    def test_url_safety(self):
        for u in ['javascript:alert(1)','file:///etc/passwd','https://a:b@example.com/x']:
            with self.assertRaises(ValueError):fixture(url=u)
    def test_blank_link_allowed_but_research_limited(self):self.assertEqual(fixture(url='').url,'')
    def test_sold_tag_not_proof(self):
        with self.assertRaises(ValueError):fixture(state='已售',sold_price='99')
    def test_negotiated_separate(self):
        i=fixture(negotiated_price='30');self.assertEqual(i.asking_price,4000);self.assertEqual(i.negotiated_price,3000);self.assertIsNone(i.sold_price)
    def test_version_diff(self):self.assertNotEqual(fixture(variant='低配').group,fixture(variant='高配').group)
    def test_condition_diff(self):self.assertNotEqual(fixture(condition='99新').group,fixture(condition='9新').group)
    def test_accessory_diff(self):self.assertNotEqual(fixture(completeness='完整').group,fixture(completeness='缺配件').group)
    def test_unknown_group(self):self.assertEqual(fixture(variant='未知').group,'')
    def test_not_fuzzy_numeric_models(self):self.assertNotEqual(fixture(model='G304').group,fixture(model='G305').group)
    def test_future_dates_rejected(self):
        with self.assertRaises(ValueError):fixture(published_at='2099-01-01')
    def test_invalid_time(self):
        with self.assertRaises(ValueError):fixture(published_at='昨天')
    def test_non_text_title(self):
        with self.assertRaises(ValueError):fixture(title=123)
    def test_ocr_title_model_conflict(self):
        models,hints=text_hints(fixture(title='VXE R1 Pro Max',model='R1'))
        self.assertIn('R1 Pro Max',models);self.assertTrue(any('不一致' in x for x in hints))


class DatabaseTests(StoreTest):
    def test_schema1_upgrade_preserves_backup_and_records(self):
        self.store.upsert(fixture(12));self.store.conn.execute('PRAGMA user_version=1');self.store.conn.commit();self.store.close()
        self.store=Store(self.root/'demo.sqlite3',True)
        self.assertEqual(len(self.store.listings()),1);self.assertTrue(self.store.migration_message)
        self.assertEqual(self.store.conn.execute('PRAGMA user_version').fetchone()[0],3)
        self.assertEqual(len(list(self.root.glob('*.pre-v3-*.sqlite3'))),1)
    def test_schema1_backup_restores_and_upgrades(self):
        self.store.upsert(fixture(15));p=self.root/'old-schema1.db';self.store.backup(p)
        c=sqlite3.connect(p);c.execute('PRAGMA user_version=1');c.close()
        self.store.restore(p);self.assertEqual(self.store.conn.execute('PRAGMA user_version').fetchone()[0],3)
        self.assertEqual(len(self.store.listings()),1)
    def test_locked_db_is_not_quarantined(self):
        with patch('radar.db.sqlite3.connect',side_effect=sqlite3.OperationalError('database is locked')):
            with self.assertRaises(sqlite3.OperationalError):Store(self.store.path,True)
        self.assertTrue(self.store.path.exists());self.assertEqual(list(self.root.glob('*.corrupt-*')),[])
    def test_older_observation_cannot_replace_newer_price(self):
        i=fixture(asking_price='50');self.store.upsert(i)
        old=fixture(asking_price='10',collected_at=(datetime.now(timezone.utc)-timedelta(days=3)).isoformat())
        self.assertEqual(self.store.upsert(old),'unchanged');self.assertEqual(self.store.get_listing(i.key).asking_price,5000)
    def test_empty_data(self):self.assertEqual(self.store.listings(),[]);self.assertEqual(price_summary([])['n'],0)
    def test_upsert_and_price_history(self):
        a=fixture();self.store.upsert(a);self.store.upsert(a);self.store.upsert(replace(a,asking_price=5000))
        self.assertEqual(len(self.store.listings()),1);self.assertEqual(len(self.store.history(a.key)),2)
    def test_same_transaction_not_duplicate(self):
        a=sold();self.store.upsert(a);self.store.upsert(a)
        self.assertEqual(len(self.store.samples(a.group)),1)
    def test_transaction_conflict_rolls_back_batch(self):
        a=sold();self.store.upsert(a)
        b=sold(5,transaction_id=a.transaction_id)
        with self.assertRaises(ValueError):import_items(self.store,[fixture(9),b])
        self.assertEqual(len(self.store.listings()),1)
    def test_real_demo_isolation(self):
        real=Store(self.root/'real.db')
        try:
            with self.assertRaises(ValueError):real.upsert(fixture())
        finally:real.close()
    def test_cannot_open_demo_as_real(self):
        with self.assertRaises(ValueError):Store(self.root/'demo.sqlite3',False)
    def test_backup_restore(self):
        self.store.upsert(fixture(1));p=self.root/'backup.db';self.store.backup(p)
        self.store.upsert(fixture(2));self.store.restore(p)
        self.assertEqual(len(self.store.listings()),1)
    def test_corruption_preserves_original(self):
        p=self.root/'broken.db';p.write_bytes(b'bad database content')
        s=Store(p,True)
        try:self.assertTrue(s.recovery_message);self.assertEqual(s.listings(),[]);self.assertEqual(list(self.root.glob('broken.db.corrupt-*'))[0].read_bytes(),b'bad database content')
        finally:s.close()
    def test_bad_backup_does_not_replace(self):
        self.store.upsert(fixture());p=self.root/'bad.db';p.write_bytes(b'broken')
        with self.assertRaises(sqlite3.DatabaseError):self.store.restore(p)
        self.assertEqual(len(self.store.listings()),1)
    def test_clear_preserves_backup(self):
        self.store.upsert(fixture());p=self.store.clear()
        self.assertTrue(p.exists());self.assertFalse(self.store.listings())
    def test_user_review_persists_reimport(self):
        i=fixture();self.store.upsert(i);self.store.review(i.key,'已排除');self.store.upsert(fixture())
        self.assertEqual(self.store.get_listing(i.key).review_state,'已排除')
    def test_revoke_sample(self):
        i=sold();self.store.upsert(i)
        self.store.revoke_verification(i.key,actor='模拟核验人',reason='专项测试显式撤销',confirmed=True)
        self.assertEqual(self.store.samples(i.group),[])


class AnalysisTests(StoreTest):
    def test_listings_not_completed_samples(self):
        for i in range(10):self.store.upsert(fixture(i))
        self.assertEqual(price_summary(self.store.samples(fixture().group))['n'],0)
    def test_insufficient_price_no_profit(self):
        self.store.upsert(sold());r=analyse(fixture(50),self.store)
        self.assertIsNone(r['profit']);self.assertEqual(r['grade'],'B')
    def test_no_price_evidence_excluded(self):
        # Retain the original test ID; no evidence excludes pricing, not the listing itself.
        result=analyse(fixture(),self.store)
        self.assertEqual(result['grade'],'B');self.assertIsNone(result['profit'])
        self.assertEqual(result['decision_status'],'缺少成交证据')
    def test_exact_group_excludes_other_variant(self):
        for i in range(6):self.store.upsert(sold(i,variant='其他版'))
        self.assertEqual(analyse(fixture(),self.store)['summary']['n'],0)
    def test_outlier_removed(self):
        for i,p in enumerate(['100','100','100','100','100','9999']):self.store.upsert(sold(i,p))
        s=price_summary(self.store.samples(fixture().group));self.assertEqual(s['removed'],1);self.assertEqual(s['median'],10000)
    def test_old_samples_not_recent(self):
        self.store.upsert(sold(0,days=91));self.assertEqual(price_summary(self.store.samples(fixture().group))['n'],0)
    def test_stale_market_refused(self):
        for i in range(6):self.store.upsert(sold(i,days=20))
        self.assertFalse(price_summary(self.store.samples(fixture().group))['sufficient'])
    def test_reused_proof_not_counted_as_five_sales(self):
        for i in range(6):self.store.upsert(sold(i,evidence='same simulated screenshot'))
        self.assertEqual(price_summary(self.store.samples(fixture().group))['n'],1)
    def test_zero_budget_never_A(self):
        seed(self.store);r=analyse(fixture(50,item_checked=True),self.store,{'fee_verified':True,'fee_source':'模拟','fee_checked_at':'2026-11-01'})
        self.assertNotEqual(r['grade'],'A')
    def test_thresholds_grade_A(self):
        seed(self.store);c={'budget':100000,'reserve':0,'fee_verified':True,'fee_source':'模拟费率','fee_checked_at':'2026-11-01'}
        r=analyse(fixture(50,item_checked=True,image_paths='【模拟测试】已人工核验的本地商品图'),self.store,c)
        self.assertEqual(r['grade'],'A');self.assertLessEqual(r['score'],100)
    def test_bad_net_excluded(self):
        seed(self.store);r=analyse(fixture(50,asking_price='150'),self.store);self.assertEqual(r['grade'],'C')
    def test_loss_limit_excluded(self):
        seed(self.store);r=analyse(fixture(50),self.store,{'max_loss':100});self.assertEqual(r['grade'],'C')
    def test_fee_unverified_blocks_A(self):
        seed(self.store);self.assertNotEqual(analyse(fixture(50,item_checked=True),self.store,{'budget':100000})['grade'],'A')
    def test_neutral_negation(self):self.assertEqual(risks('无故障，没有维修，无双击'),[])
    def test_negation_does_not_hide_later_fault(self):self.assertTrue(risks('无故障只是卖家说法，但确实有故障'))
    def test_uncertain_negation(self):self.assertTrue(risks('不保证无故障'))
    def test_fault_clause_still_detected(self):self.assertTrue(any(r['name']=='严重故障或报废' for r in risks('无故障，但是进水了')))
    def test_box_excluded(self):self.assertEqual(analyse(fixture(title='空盒'),self.store)['grade'],'C')
    def test_model_mismatch_excluded(self):
        seed(self.store);self.assertEqual(analyse(fixture(title='VXE R1 Pro Max',model='R1'),self.store)['grade'],'C')
    def test_high_risk_category(self):self.assertEqual(analyse(fixture(category='相机机身'),self.store)['grade'],'C')
    def test_task_criteria(self):
        t={'keywords':'DEMO-01','min_price':0,'max_price':5000,'state':'在售','brand':'模拟品牌','models':'DEMO-01','enabled':True}
        self.assertTrue(task_match(fixture(),t));self.assertFalse(task_match(fixture(variant='abc',model='OTHER'),t))
    def test_paused_task_no_matches(self):self.assertFalse(task_match(fixture(),{'enabled':False}))


class ImportTests(StoreTest):
    def test_json_roundtrip(self):
        self.store.upsert(fixture(title='【模拟】中文"引号",\n新行😀'))
        p=self.root/'out.json';export_file(self.store,p)
        self.assertEqual(read_file(p)[0].title,self.store.listings()[0].title)
    def test_csv_roundtrip(self):
        self.store.upsert(fixture(title='模拟,引号"\n下一行'));p=self.root/'out.csv';export_file(self.store,p)
        self.assertEqual(read_file(p)[0].asking_price,4000);self.assertEqual(read_file(p)[0].title,self.store.listings()[0].title)
    def test_csv_formula_protection(self):
        self.store.upsert(fixture(title='=HYPERLINK("bad")'));p=self.root/'out.csv';export_file(self.store,p)
        self.assertIn("'=HYPERLINK",p.read_text(encoding='utf-8-sig'))
    def test_utf8_bom(self):
        p=self.root/'x.csv';p.write_text('title,platform,url,asking_price,is_demo\n模拟,模拟平台,,50,true',encoding='utf-8-sig')
        self.assertEqual(import_file(self.store,p)['new'],1)
    def test_gb18030(self):
        p=self.root/'x.csv';p.write_bytes('title,platform,url,asking_price,is_demo\n模拟,模拟平台,,50,true'.encode('gb18030'))
        self.assertEqual(import_file(self.store,p)['new'],1)
    def test_invalid_batch_no_partial_import(self):
        p=self.root/'x.json';p.write_text(json.dumps([fixture().export(),{'title':'错误'}]))
        with self.assertRaises(ValueError):import_file(self.store,p)
        self.assertEqual(self.store.listings(),[])
    def test_empty_json(self):self.assertEqual(parse_text('[]'),[])
    def test_unknown_json_rejected(self):
        with self.assertRaises(ValueError):parse_text('{"foo":1}')
    def test_forbidden_source_extension(self):
        with self.assertRaises(ValueError):read_file(self.root/'evil.py')
    def test_legacy_never_promotes_sales(self):
        items,w=convert_legacy(json.dumps({'candidates':[{'id':'a','model':'M','title':'测试','buy':40,'sell':90}],
          'comps':[{'trust':'verified','price':100}]}),True)
        self.assertIsNone(items[0].sold_price);self.assertEqual(len(w),1)
    def test_local_adapter(self):
        p=self.root/'x.json';p.write_text(json.dumps([fixture().export()]));self.assertEqual(len(LocalFileSource(p).fetch()),1)


class LedgerTests(StoreTest):
    def test_hypothetical_time_retained(self):
        d=validate_trade(self.trade(at='2026-01-01T08:00:00+08:00'))
        self.assertEqual(d['at'],'2026-01-01T08:00:00+08:00')
    def trade(self,**changes):
        row={'title':'模拟账目','mode':'模拟','buy_price':5000,'sale_price':10000,'cash_received':0,'closed':True}
        row.update(changes);return row
    def test_initial_zero_goal_1500(self):self.assertEqual(totals(self.store)['cash'],0);self.assertEqual(totals(self.store)['goal'],150000)
    def test_simulated_profit_no_cash(self):
        save_trade(self.store,self.trade());t=totals(self.store)
        self.assertEqual(t['simulation'],5000);self.assertEqual(t['cash'],0);self.assertEqual(t['repaid'],0);self.assertEqual(t['profit'],0)
    def test_unrealised_no_cash(self):
        self.store.set_setting('initial_capital',10000)
        save_trade(self.store,self.trade(mode='实际',closed=False,cash_evidence='模拟凭证'))
        self.assertEqual(totals(self.store)['cash'],5000);self.assertEqual(totals(self.store)['profit'],0)
    def test_actual_settlement_and_repayment(self):
        self.store.set_setting('initial_capital',10000)
        save_trade(self.store,self.trade(mode='实际',cash_received=10000,cash_evidence='模拟收款凭证',platform_fee=100))
        t=totals(self.store);self.assertEqual(t['cash'],14900);self.assertEqual(t['profit'],4900)
        cash_event(self.store,'还款',3000,'模拟支付凭证');self.assertEqual(totals(self.store)['repaid'],3000)
    def test_cannot_repay_simulation(self):
        save_trade(self.store,self.trade())
        with self.assertRaises(ValueError):cash_event(self.store,'还款',100,'说明')
    def test_actual_loss_and_refund(self):
        save_trade(self.store,self.trade(mode='实际',cash_received=1000,sale_price=1000,cash_evidence='模拟凭证',refund_loss=500))
        self.assertEqual(totals(self.store)['loss'],4500)
    def test_actual_requires_evidence(self):
        with self.assertRaises(ValueError):validate_trade(self.trade(mode='实际'))
    def test_received_cannot_exceed_sale(self):
        with self.assertRaises(ValueError):validate_trade(self.trade(cash_received=10001))
    def test_actual_closed_requires_received(self):
        with self.assertRaises(ValueError):validate_trade(self.trade(mode='实际',cash_evidence='凭证'))
    def test_exit_verified_requires_evidence(self):
        with self.assertRaises(ValueError):validate_trade(self.trade(exit_verified=True))
    def test_edit_not_duplicate_cash(self):
        self.store.set_setting('initial_capital',10000)
        key=save_trade(self.store,self.trade(mode='实际',cash_received=10000,cash_evidence='模拟凭证'))
        save_trade(self.store,self.trade(id=key,mode='实际',cash_received=10000,cash_evidence='模拟凭证'))
        self.assertEqual(totals(self.store)['cash'],15000)


class MonitorTests(StoreTest):
    def task(self,path):return {'id':'test-task','name':'测试任务','enabled':True,'frequency':60,'source_path':str(path)}
    def test_new_dedup_and_changed_notification(self):
        p=self.root/'feed.json';p.write_text(json.dumps([fixture().export()]));m=LocalMonitor(self.store);t=self.task(p)
        self.assertEqual(m.run_task(t,True)['state'],'ok');self.assertEqual(m.run_task(t,True)['state'],'unchanged')
        p.write_text(json.dumps([fixture(asking_price='30').export()]));self.assertEqual(m.run_task(t,True)['state'],'ok')
        self.assertTrue(any(n['kind']=='价格变化' for n in self.store.notifications()))
    def test_missing_file_error_and_recovery(self):
        p=self.root/'feed.json';m=LocalMonitor(self.store);t=self.task(p)
        self.assertEqual(m.run_task(t,True)['state'],'error')
        p.write_text(json.dumps([fixture().export()]));self.assertEqual(m.run_task(t,True)['state'],'ok');self.assertEqual(m.errors[t['id']],0)
    def test_pause_all(self):
        m=LocalMonitor(self.store);m.paused=True;self.assertIsNone(m.run_task(self.task('missing'),True))
    def test_frequency_and_backoff(self):
        m=LocalMonitor(self.store);t=self.task('missing');m.run_task(t,True)
        self.assertGreater(m.next_run[t['id']],time.monotonic()+100);self.assertIsNone(m.run_task(t))
    def test_network_timeout_offline_safe(self):
        def bad(*a,**k):raise URLError('timeout')
        r=probe_zhuanzhuan_discovery(bad);self.assertEqual(r['state'],'unavailable');self.assertEqual(self.store.listings(),[])
    def test_network_invalid_json(self):
        class Response:
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self,*a):return b'<html>error</html>'
        self.assertEqual(probe_zhuanzhuan_discovery(lambda *a,**k:Response())['state'],'unavailable')
    def test_notification_center_persists(self):
        self.store.add_notification('测试','模拟通知');self.store.acknowledge();self.assertEqual(self.store.notifications()[0]['read'],1)
    @unittest.skipIf(__import__('os').name=='nt','Windows桌面显示需人工确认')
    def test_nonwindows_notify_fallback(self):self.assertFalse(desktop_notify('模拟','测试')[0])


class PerformanceTests(StoreTest):
    def test_10000_records_and_indexes(self):
        items=[fixture(i) for i in range(10000)]
        start=time.perf_counter();counts=import_items(self.store,items);elapsed=time.perf_counter()-start
        self.assertEqual(counts['new'],10000);self.assertEqual(len(self.store.listings()),10000)
        self.assertLess(elapsed,60,'10000条导入超过60秒')
        print(f'PERFORMANCE import10000={elapsed:.3f}s')
