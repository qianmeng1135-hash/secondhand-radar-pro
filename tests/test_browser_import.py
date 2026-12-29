"""Generated browser fixtures. Legacy test IDs do not imply live market coverage."""
from dataclasses import replace
from datetime import datetime,timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from radar.browser_import import read_saved_page,parse_browser_html,merge_browser_items,identity
from radar.db import Store
from radar.imports import import_items
from radar.engine import analyse,risks,profit

ROOT=Path(__file__).resolve().parent.parent
from .web_fixtures import OFFERS
FILES=sorted(OFFERS.glob('*.html'))


class RealBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items=merge_browser_items([i for p in FILES for i in read_saved_page(p).items])
        cls.by_id={x.external_id:x for x in cls.items}
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='模拟解析测试_');self.path=Path(self.temp.name)/'中文价格库.sqlite3'
        self.store=Store(self.path,False);import_items(self.store,self.items)
    def tearDown(self):self.store.close();self.temp.cleanup()
    def test_at_least_ten_independently_linked_real_records(self):
        self.assertEqual(len(self.items),61);self.assertEqual(len({i.url for i in self.items}),61)
        self.assertTrue(all(i.title and i.asking_price>0 and i.url.startswith('https://www.goofish.com/item?') and not i.is_demo for i in self.items))
    def test_true_decimal_display_prices(self):
        self.assertEqual(self.by_id['990000000000000018'].asking_price,6041)
        self.assertEqual(self.by_id['990000000000000019'].asking_price,960)
        self.assertEqual(self.by_id['990000000000000020'].asking_price,4999)
    def test_g304_overseas_domestic_modified_are_distinct(self):
        a=self.by_id['990000000000000018'];b=self.by_id['990000000000000019'];c=self.by_id['990000000000000020']
        self.assertEqual((a.model,b.model,c.model),('G304','G304','G304'))
        self.assertEqual(len({a.variant,b.variant,c.variant}),3)
    def test_different_gpw_generations(self):
        a=self.by_id['990000000000000021'];b=self.by_id['990000000000000022']
        self.assertEqual(a.variant,'二代');self.assertEqual(b.variant,'四代')
    def test_negated_max_not_misidentified(self):
        a=self.by_id['990000000000000023'];self.assertEqual(a.model.lower(),'vt2');self.assertEqual(a.variant,'标准版')
    def test_low_price_fake_excluded(self):
        r=analyse(self.by_id['990000000000000024'],self.store)
        self.assertEqual(r['grade'],'C');self.assertTrue(any(f['name']=='仿品或来源异常' for f in r['risk_flags']))
    def test_shell_bundle_excluded(self):
        r=analyse(self.by_id['990000000000000025'],self.store)
        self.assertTrue(any(f['name']=='空盒或仅配件' for f in r['risk_flags']));self.assertEqual(r['grade'],'C')
    def test_real_fault_excluded(self):
        r=analyse(self.by_id['990000000000000026'],self.store)
        self.assertTrue(any(f['name']=='严重故障或报废' for f in r['risk_flags']));self.assertEqual(r['grade'],'C')
    def test_missing_receiver_explained(self):
        r=analyse(self.by_id['990000000000000027'],self.store)
        self.assertTrue(any(f['name']=='配件或来源不完整' for f in r['risk_flags']))
    def test_real_no_repair_statement_not_false_positive(self):
        r=analyse(self.by_id['990000000000000028'],self.store)
        self.assertFalse(any(f['name']=='维修或改装历史' for f in r['risk_flags']))
    def test_real_listing_outlier_is_not_profit(self):
        r=analyse(self.by_id['990000000000000001'],self.store)
        self.assertEqual(r['asking_comparison']['outlier'],'偏低');self.assertIsNone(r['profit'])
        self.assertIn('不是公允价',r['asking_comparison']['caveat'])
    def test_sold_tag_keeps_historical_asking_only(self):
        i=self.by_id['990000000000000029'];self.assertEqual(i.state,'已售');self.assertEqual(i.price_kind,'历史挂牌')
        self.assertEqual(i.asking_price,3900);self.assertIsNone(i.sold_price);self.assertFalse(self.store.samples(i.group))
    def test_no_false_exit_prices_for_all_real_records(self):
        self.assertTrue(all(analyse(i,self.store)['profit'] is None for i in self.items))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM samples').fetchone()[0],0)
    def test_unknown_publish_time_not_seller_activity(self):
        self.assertTrue(all(i.published_at=='' for i in self.items))
    def test_public_images_and_source_hash(self):
        self.assertTrue(all(i.raw_image_urls.startswith('https://') and len(i.capture_hash)==64 and i.source_page for i in self.items))
        self.assertEqual(sum(bool(i.image_urls) for i in self.items),10)
        self.assertEqual(sum(not bool(i.image_urls) for i in self.items),51)
    def test_recommendations_stay_unknown(self):
        cards=[i for i in self.items if '推荐/搜索卡' in i.source_method]
        self.assertTrue(all(i.state=='未知' for i in cards))
    def test_newest_detail_wins_in_either_file_order(self):
        for paths in [FILES,list(reversed(FILES))]:
            merged=merge_browser_items([i for p in paths for i in read_saved_page(p).items])
            i=next(i for i in merged if i.external_id=='990000000000000002')
            self.assertEqual(i.state,'在售');self.assertEqual(i.region,'吉安');self.assertIn('自提',i.shipping_text)
    def test_sqlite_persistence_chinese_path_and_names(self):
        s=Store(self.path)
        try:self.assertEqual(len(s.listings()),61);self.assertTrue(any('罗技' in i.title for i in s.listings()))
        finally:s.close()
    def test_duplicate_reimport_does_not_duplicate_history(self):
        result=import_items(self.store,self.items);self.assertEqual(result['new'],0)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM price_history').fetchone()[0],61)
    def test_other_display_price_not_new_or_sold(self):
        i=self.by_id['990000000000000030'];self.assertEqual(i.asking_price,5900)
        self.assertIsNone(i.sold_price);self.assertIsNone(i.new_price);self.assertIn('66',i.notes)
    def test_network_disconnected_import_and_analysis(self):
        with patch('urllib.request.urlopen',side_effect=OSError('网络中断')):
            b=read_saved_page(FILES[0]);self.assertGreaterEqual(len(b.items),10)
            self.assertIsNone(analyse(b.items[0],self.store)['profit'])
    def test_nontrading_test_post_excluded(self):
        r=analyse(self.by_id['990000000000000031'],self.store)
        self.assertTrue(any(f['name']=='非交易测试发布' for f in r['risk_flags']))
    def test_deposit_rule_is_synthetic_not_claimed_real_source(self):
        self.assertTrue(any(f['level']=='排除' for f in risks('【模拟扰动用例】定金，尾款另付')))
    def test_cost_formula_on_explicit_hypothetical_exit(self):
        # Both prices are hypothetical inputs for cost arithmetic.
        p=profit(self.by_id['990000000000000002'].asking_price,{'base':9000},{'buy_shipping':800,'sell_shipping':800,'packaging':300,'fee_rate':'2','reserve':1500})
        self.assertEqual(p['base']['fee'],180);self.assertEqual(p['base']['net'],2420);self.assertEqual(p['base']['after_reserve'],920)


class BrowserFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.html=FILES[0].read_text(encoding='utf-8')
    def test_cf_html_source_header(self):
        html=self.html.replace('name="radar-source-url"','name="not-source"')
        batch=parse_browser_html('Version:1.0\r\nSourceURL:https://www.goofish.com/item?id=990000000000000002&categoryId=0\r\n'+html,fresh_clipboard=True)
        self.assertGreaterEqual(len(batch.items),10);self.assertEqual(batch.source_url,'https://www.goofish.com/item?id=990000000000000002&categoryId=0')
    def test_saved_page_without_timestamp_is_historical(self):
        html=self.html.replace('name="radar-observed-at"','name="no-observed-time"')
        batch=parse_browser_html(html)
        self.assertTrue(all(i.price_kind in ('观察时间未知','历史挂牌') for i in batch.items))
        self.assertTrue(all(not i.page_observed_at for i in batch.items))
    def test_login_only_or_page_shell_rejected(self):
        with self.assertRaises(ValueError):parse_browser_html('<html><form><input value="password"></form><script>window.fake="¥25"</script></html>')
    def test_mhtml_not_supported(self):
        with self.assertRaises(ValueError):read_saved_page(ROOT/'bad.mhtml')
    def test_will_not_assume_usd_is_cny(self):
        bad=self.html.replace('>¥<','>$<').replace('>￥<','>$<')
        with self.assertRaises(ValueError):parse_browser_html(bad)
    def test_foreign_host_links_not_accepted(self):
        bad=self.html.replace('www.goofish.com','example.invalid')
        with self.assertRaises(ValueError):parse_browser_html(bad)
    def test_model_inference_is_visible_text_only(self):
        self.assertEqual(identity('VXE R1 Pro Max')[1:],('R1','Pro Max'))
        self.assertEqual(identity('VXE R1 Pro')[1:],('R1','Pro'))
        self.assertEqual(identity('自用雷柏VT2，不是max，是普通版')[2],'标准版')
