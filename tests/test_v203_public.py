"""Synthetic quotations and isolated network fault injection. Legacy IDs are retained."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.message import Message
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

from radar.browser_import import parse_browser_html, read_saved_page
from radar.build_smoke import load_corpus
from radar.db import Store
from radar.engine import analyse, prepare_asking_index, asking_comparison, risks
from radar.identify import text_hints
from radar.imports import import_items
from radar.public_feed import (_price, _topic_url, _NoRedirect, fetch_once, parse_feed,
                               FEED_URL, HOME_URL, MAX_FEED)
from tools.probe_zhuanzhuan import probe

from .web_fixtures import EXAMPLES, PUBLIC
FEED=(PUBLIC/'feed_excerpt.json').read_bytes()
TIME=json.loads((PUBLIC/'sources.json').read_text(encoding='utf-8'))['feed']['observed_at']


class Response(BytesIO):
    def __init__(self, raw=FEED, mime='application/feed+json; charset=utf-8', status=200, url=FEED_URL):
        super().__init__(raw)
        self.status=status
        self.headers=Message()
        self.headers['Content-Type']=mime
        self.url=url

    def geturl(self):
        return self.url


class NetworkTests(unittest.TestCase):
    def test_fixed_url_single_request_no_token_no_cookies(self):
        calls=Mock(return_value=Response())
        batch=fetch_once(calls)
        self.assertEqual(len(batch.items),4)
        calls.assert_called_once()
        request=calls.call_args.args[0]
        self.assertEqual((request.full_url,request.get_method(),request.data),(FEED_URL,'GET',None))
        self.assertEqual(set(dict(request.header_items())),{'Accept'})
        self.assertEqual(calls.call_args.kwargs['timeout'],15)
        self.assertEqual(batch.sha256,sha256(FEED).hexdigest())
        self.assertTrue(all(i.observation_time_basis=='公开订阅读取时间' and not i.file_saved_at
                            and i.source_page==FEED_URL and i.state=='未知' for i in batch.items))

    def test_http_auth_or_rate_limit_stops_without_retry(self):
        for status in (401,403,429,503):
            error=HTTPError(FEED_URL,status,'test',{},BytesIO(b'no'))
            opener=Mock(side_effect=error)
            with self.assertRaisesRegex(ValueError,str(status)):
                fetch_once(opener)
            self.assertEqual(opener.call_count,1)
            self.assertTrue(error.closed)

    def test_connection_interruption_then_manual_recovery(self):
        opener=Mock(side_effect=[URLError('模拟断网'),Response(mime='application/json')])
        with self.assertRaisesRegex(ValueError,'保留本地数据'):
            fetch_once(opener)
        self.assertEqual(opener.call_count,1)
        self.assertEqual(len(fetch_once(opener).items),4)
        self.assertEqual(opener.call_count,2)

    def test_redirect_and_non_json_pages_fail_closed(self):
        self.assertIsNone(_NoRedirect().redirect_request(None,None,302,'',{},'https://example.invalid/'))
        for response in (Response(url='https://example.invalid/'),Response(status=302),
                         Response(mime='text/html'),Response(raw=b'<html>login</html>')):
            with self.assertRaises(ValueError):
                fetch_once(Mock(return_value=response))

    def test_response_size_limit(self):
        with self.assertRaisesRegex(ValueError,'过大'):
            parse_feed(b' '*(MAX_FEED+1),TIME)

    def test_foreign_node_invalid_date_and_duplicate_topics(self):
        base=json.loads(FEED)
        for bad in ({'home_page_url':HOME_URL+'x'},{'feed_url':FEED_URL+'?token=not_allowed'},
                    {'items':[]},{'items':['bad']},{'items':base['items']*55}):
            with self.assertRaises(ValueError):
                parse_feed(json.dumps({**base,**bad}).encode(),TIME)
        base['items']=[*base['items'],*base['items'],{**base['items'][0],'date_published':'invalid'}]
        self.assertEqual(len(parse_feed(json.dumps(base).encode(),TIME).items),4)

    def test_topics_require_canonical_https_numeric_id(self):
        for value in ('https://www.v2ex.com.invalid/t/123','http://www.v2ex.com/t/123',
                      'https://me@example.invalid/t/123','https://www.v2ex.com:444/t/123',
                      'https://www.v2ex.com/go/all4all','https://www.v2ex.com/t/123/456'):
            with self.assertRaises(ValueError):
                _topic_url(value)
        self.assertEqual(_topic_url('https://v2ex.com/t/123?test=1#r1'),('https://www.v2ex.com/t/123','123'))

    def test_zhuanzhuan_diagnostic_never_retries_401_or_supplies_login(self):
        responses=[{'result':{'serverInfo':{},'protocolVersion':'2025-03-26'}},
                   {'result':{'tools':[{'name':'search','inputSchema':{'type':'object'}}]}},
                   {'error':{'code':-31999,'message':'模拟缺少认证'}}]
        opener=Mock(side_effect=[Response(json.dumps(obj).encode(),mime='application/json',status=code)
                                 for code,obj in zip((200,200,401),responses)])
        records=probe(opener)
        self.assertEqual([r['status'] for r in records],[200,200,401])
        self.assertEqual(records[-1]['error']['code'],-31999)
        self.assertEqual(opener.call_count,3)
        for call in opener.call_args_list:
            headers={key.lower() for key,_ in call.args[0].header_items()}
            self.assertFalse({'authorization','cookie','x-db-access-token'} & headers)

    def test_zhuanzhuan_discovery_denial_stops_before_search(self):
        opener=Mock(return_value=Response(b'{"error":{"code":-31999}}',status=401))
        self.assertEqual(len(probe(opener)),1)
        opener.assert_called_once()


class QuotationTests(unittest.TestCase):
    def test_many_numbers_one_explicit_cny_asking(self):
        self.assertEqual(_price('出一台笔记本 i7/16G/512G','原价 8500 元，明盘 2,850.50 元，邮费 20 元')[0],
                         '2,850.50')
        self.assertEqual(_price('[出] 扩展坞 F4U095','购入 799 元。V 友价 ¥166')[0],'166')
        self.assertEqual(_price('出主机','维修费 120 元，明盘 2180 元')[0],'2180')

    def test_unsupported_currencies_conflicting_prices_and_ranges(self):
        for body in ('100 美元','100 港币','USD 100','￥1000 或 1100 元','价格 100~200 元',
                     '100 元至 200 元','100到200元','￥100-200','清单 150 元，主机 850 元',
                     '日元 ¥6000','¥800.009','0元','预付定金 10 元，尾款另议'):
            with self.subTest(body=body),self.assertRaises(ValueError):
                _price('出显示器',body)

    def test_cost_purchase_and_ambiguous_numbers_are_not_prices(self):
        for line in ('2025 年购入，5000','购入价 6899 元','3500 元购入','运费 18 元','20元运费',
                     '每月 120元','维修费180元，价格私聊','差价 60 元','200 元以内',
                     '买的 1899，预算 1299 元','内存 16G 硬盘 512','购买价 2500 元，便宜 150 元'):
            with self.subTest(body=line),self.assertRaises(ValueError):
                _price('出笔记本',line)

    def test_not_for_sale_virtual_or_contact_title_ignored(self):
        for title in ('求购二手电脑','有没有人出显示器','出租手机','出手机游戏账号','出平板会员权益',
                      '出电脑 联系我','出电脑服务费','出掉虚拟主机','询价电脑','出游戏机补差价'):
            with self.subTest(title=title),self.assertRaises(ValueError):
                _price(title,'999 元')

    def test_hidden_content_and_reply_price_not_used(self):
        base=(PUBLIC/'topic_01.html').read_text(encoding='utf-8')
        page=base.replace('2100 元','2100 元<script>55元</script><span hidden>22元</span>'
                       '<a href="https://example.invalid/">88元</a>')\
                 .replace('</body>','<div data-reply-id="1"><div class="reply_content">已出 123元</div></div></body>')
        item=parse_browser_html(page).items[0]
        self.assertEqual((item.asking_price,item.state,item.sold_price),(210000,'未知',None))

    def test_ambiguous_provenance_and_wrong_node_refused(self):
        base=(PUBLIC/'topic_01.html').read_text(encoding='utf-8')
        for page in (base.replace('all4all','random'),base.replace('980000000001','1234567',1),
                     base.replace('article:published_time','untrusted:time')):
            with self.assertRaises(ValueError):
                parse_browser_html(page)

    def test_contact_line_dropped_from_imported_body(self):
        base=(PUBLIC/'topic_01.html').read_text(encoding='utf-8')
        page=base.replace('2100 元','2100 元</p><p>微信请联系 example_handle</p><p>nobody@example.invalid')
        item=parse_browser_html(page).items[0]
        self.assertNotIn('example',item.description)
        self.assertEqual(item.asking_price,210000)

    def test_conflicting_dates_do_not_manufacture_publication(self):
        base=(PUBLIC/'topic_01.html').read_text(encoding='utf-8')
        with self.assertRaises(ValueError):
            parse_browser_html(base,observed_at='2025-01-01T00:00Z',observation_confirmed=True)

    def test_labelled_sold_in_title_never_verifies_price(self):
        base=(PUBLIC/'topic_01.html').read_text(encoding='utf-8')
        item=parse_browser_html(base.replace('<h1>','<h1>【已出】')).items[0]
        self.assertEqual((item.price_kind,item.state,item.sold_price),('历史挂牌','已售',None))

    def test_deposit_accessory_nonfunctional_and_negative_controls(self):
        for phrase in ('【模拟】一口价仅定金','【模拟】只卖接收器','【模拟】只出包装盒','【模拟】不含主机',
                       '【模拟】故障机无法开机','【模拟】滚轮失灵','【模拟】鼠标左键坏了'):
            with self.subTest(text=phrase):
                self.assertIn('排除',{x['level'] for x in risks(phrase)})
        for phrase in ('【模拟】鼠标含原装接收器','【模拟】无滚轮故障','【模拟】非定金，整机直出'):
            with self.subTest(text=phrase):
                self.assertNotIn('排除',{x['level'] for x in risks(phrase)})


class RealCorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old,cls.feed,cls.topics=load_corpus(EXAMPLES)
        cls.index={i.external_id:i for i in cls.old+cls.topics}

    def test_real_twelve_price_and_url_oracle(self):
        expected={'980000000001':2100,'980000000002':2400,'980000000003':166,'980000000004':1699,'980000000005':500,
                  '980000000006':1600,'980000000007':8050,'980000000008':450,'980000000009':5050,'980000000010':4000,
                  '980000000011':760,'980000000012':400}
        self.assertEqual({i.url:i.asking_price for i in self.topics},
                         {'https://www.v2ex.com/t/'+key:value*100 for key,value in expected.items()})
        self.assertTrue(all(i.published_at and i.asking_evidence and not i.evidence_verified for i in self.topics))

    def test_twelve_author_updates_distinguished(self):
        self.assertEqual({x.external_id for x in self.topics if x.state=='已售'},
                         {'980000000002','980000000003','980000000009','980000000005'})
        self.assertEqual({x.external_id for x in self.topics if x.price_kind=='历史挂牌' and x.state=='未知'},
                         {'980000000010','980000000006','980000000011','980000000012'})
        self.assertTrue(all(x.sold_price is None for x in self.topics))

    def test_retains_bundle_total_and_ignores_purchase_references(self):
        lot=self.index['980000000005']
        self.assertEqual((lot.variant,lot.asking_price),('整批报价（未核验）',50000))
        self.assertTrue(any('打包' in issue for issue in text_hints(lot)[1]))
        self.assertFalse(lot.group)
        self.assertIn('645 元',lot.description)

    def test_cpu_is_not_a_mouse_and_quantity_one_is_not_a_bundle(self):
        laptop=self.index['980000000001']
        self.assertIn('R5-5625U',laptop.variant)
        self.assertEqual((laptop.model,text_hints(laptop)[1]),('战 66 五代',[]))
        self.assertFalse(text_hints(self.index['980000000008'])[1])

    def test_excluded_or_incomplete_listings_never_show_bargain_signal(self):
        reference=prepare_asking_index(self.old)
        for number in ('990000000000000025','990000000000000024','990000000000000032','990000000000000027','990000000000000033'):
            with self.subTest(item=number):
                self.assertIsNone(asking_comparison(self.index[number],reference))
        self.assertIsNone(asking_comparison(replace(self.index['990000000000000001'],review_state='已排除'),reference))

    def test_distinct_asking_only_anomalies_keep_variant_boundary(self):
        reference=prepare_asking_index(self.old+self.old)
        low=asking_comparison(self.index['990000000000000001'],reference)
        high=asking_comparison(self.index['990000000000000017'],reference)
        self.assertEqual((low['n'],low['q1'],low['median'],low['q3']),(17,5000,5500,6300))
        self.assertEqual((low['outlier'],high['outlier']),('偏低','偏高'))
        self.assertEqual(len({r['url'] for r in low['sources']}),17)
        for number in ('990000000000000018','990000000000000019','990000000000000020'):
            self.assertIsNone(asking_comparison(self.index[number],reference))

    def test_later_feed_cannot_undo_author_sold_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Store(Path(tmp)/'模拟观察.db')
            try:
                import_items(db,self.topics)
                later=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()
                import_items(db,[replace(i,page_observed_at=later,collected_at=later) for i in self.feed])
                row=db.get_listing(self.index['980000000002'].key)
                self.assertEqual((row.state,row.price_kind,row.sold_price),('已售','历史挂牌',None))
                self.assertIn('详情',row.source_method)
            finally:
                db.close()

    def test_full_workflow_unique_urls_no_market_profit_and_sqlite_reopen(self):
        with tempfile.TemporaryDirectory(prefix='实物报价_') as tmp:
            path=Path(tmp)/'中文目录'/'实物.db'
            db=Store(path)
            try:
                imports=[import_items(db,group) for group in (self.old,self.feed,self.topics)]
                self.assertEqual([x['new'] for x in imports],[61,4,8])
                self.assertEqual(import_items(db,self.old+self.feed+self.topics),
                                 {'new':0,'changed':0,'unchanged':77})
            finally:
                db.close()
            db=Store(path)
            try:
                records=db.listings()
                self.assertEqual(len(records),73)
                self.assertEqual(len({i.url for i in records}),73)
                self.assertEqual(db.active_sample_count(),0)
                self.assertEqual(db.conn.execute('PRAGMA integrity_check').fetchone()[0],'ok')
                summary=prepare_asking_index(records)
                results=[analyse(i,db,asking_rows=summary) for i in records]
                self.assertTrue(all(r['profit'] is None and r['grade']!='A' for r in results))
                self.assertEqual(sum(r['decision_status']=='明确风险排除' for r in results),5)
            finally:
                db.close()
