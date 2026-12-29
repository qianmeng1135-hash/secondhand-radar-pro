"""Generated archives, failure cases and offline protocol fixtures."""
from dataclasses import replace
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

from radar import zhuanzhuan as zz
from radar.browser_import import read_saved_page,parse_browser_html,merge_browser_items
from radar.build_smoke import verify_public_projects,load_corpus
from radar.db import Store
from radar.engine import analyse,prepare_asking_index
from radar.image_quality import image_counts
from radar.imports import export_file,read_file,import_items,parse_text
from radar.model import PROJECT_PLATFORM,zhuanzhuan_id,now
from radar.project_results import SOURCE,canonical_source

from .web_fixtures import EXAMPLES, ARCHIVE
FACTS=json.loads((ARCHIVE/'sources.json').read_text(encoding='utf-8'))
HTML=ARCHIVE/FACTS['excerpt']
OBSERVED=FACTS['sample']['utc']
BODY=HTML.read_text(encoding='utf-8')
CARD=re.search('<li>.*?</li>',BODY,flags=re.S)[0]
FAKE_SECRET='simulation-value-for-offline-tests'
SESSION='fake-standalone-session-7663'
STAMP='2024-07-04T12:33:00+08:00'


def subset(card=CARD,url=SOURCE):
    return parse_browser_html('<ul id="cqjyUl">'+card+'</ul>',source_url=url)


def fixture(**extra):
    return dict({'title':'测试用罗技 G304 鼠标','detailUrl':'https://www.zhuanzhuan.com/detail/123456',
                 'priceYuan':'129.55','currency':'CNY','infoId':'123456'},**extra)


def parsed(*items):
    return zz.parse_result({'structuredContent':{'items':list(items)}},STAMP,'0'*64)


class ProjectArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='项目回放_')
        self.addCleanup(self.tmp.cleanup)
        self.db=Store(Path(self.tmp.name)/'观察.sqlite3')
        self.addCleanup(self.db.close)
        self.batch=read_saved_page(HTML)
        self.rows={i.external_id:i for i in self.batch.items}

    def test_real_15_match_dual_prices_and_repeat_after_reopen(self):
        result=verify_public_projects(EXAMPLES)
        self.assertEqual(result,dict(records=15,different_prices=7,verified_unit_sales=0,
                                     profit_outputs=0,unconfirmed_times=15))

    def test_public_result_is_not_a_verified_unit_sale(self):
        item=self.rows['ejy970000000002']
        self.assertEqual((item.asking_price,item.project_price,item.project_unit),(1390000,9210000,'元'))
        self.assertEqual(item.url,'https://www.ejy365.com/info/ejy970000000002')
        self.assertEqual((item.state,item.price_kind,item.platform),('已售','历史挂牌',PROJECT_PLATFORM))
        self.assertFalse(item.sold_at or item.published_at or item.sold_price or item.evidence_verified)
        self.assertIn('51项',item.title)
        self.assertIn('92,100.00',item.asking_evidence)

    def test_lot_unit_stays_exact_and_incomplete_ask_is_not_invented(self):
        lot=self.rows['ejy970000000003']
        self.assertEqual((lot.project_price,lot.project_unit),(49960600,'元/34个'))
        self.assertNotIn('ejy970000000016',self.rows)
        self.assertIn('跳过 1 条',' '.join(self.batch.warnings))
        self.assertEqual(len(FACTS['records']),16)
        self.assertEqual([r['external_id'] for r in FACTS['records'] if not r['included']],['ejy970000000016'])

    def test_unconfirmed_html_then_log_and_weaker_reimport(self):
        item=self.batch.items[0]
        self.assertTrue(item.file_saved_at)
        self.assertFalse(item.page_observed_at or item.sold_at or item.published_at)
        self.db.upsert(item)
        self.assertFalse(self.db.history(item.key)[0]['observed_at'])
        archived=read_file(ARCHIVE/'projects.json')
        import_items(self.db,archived)
        import_items(self.db,self.batch.items)
        saved=self.db.get_listing(item.key)
        self.assertEqual((saved.page_observed_at,saved.capture_hash),(OBSERVED,FACTS['sample']['sha256']))
        self.assertEqual(len(self.db.history(item.key)),2)
        self.assertFalse(saved.sold_at or saved.published_at or saved.sold_price)

    def test_urls_only_are_not_decoded_photos(self):
        counts=image_counts(self.batch.items)
        self.assertEqual((counts['candidate_url_records'],counts['decoded_image_records']),(15,0))
        changed=re.sub(r'data-src="[^"]+"','data-src="https://pic.ejy365.com/tps-2-2.png"',CARD)
        self.assertFalse(subset(changed).items[0].image_urls)

    def test_73_originals_and_15_projects_never_supply_pricing(self):
        original,feed,details=load_corpus(EXAMPLES)
        import_items(self.db,original+feed+details+self.batch.items)
        rows=self.db.listings()
        self.assertEqual((len(rows),len({i.url for i in rows}),self.db.active_sample_count()),(88,88,0))
        index=prepare_asking_index(rows)
        for item in rows:
            result=analyse(item,self.db,asking_rows=index)
            self.assertIsNone(result['profit'])
            if item.project_price is not None:
                self.assertIsNone(result['asking_comparison'])
                self.assertFalse(item.group)
        self.assertEqual(self.db.conn.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_cannot_rebrand_lot_as_item_or_inject_verified_price(self):
        item=self.batch.items[0]
        full=replace(item,model='G304',brand='罗技',variant='黑色',condition='95新',completeness='完整')
        self.assertFalse(full.group)
        for change in (dict(state='在售'),dict(price_kind='挂牌价'),dict(sold_at=STAMP),
                       dict(project_price=None),dict(project_unit='美元'),dict(project_unit='元/0件'),
                       dict(project_unit='元/全部'),dict(external_id='ejy99999'),
                       dict(url='https://www.ejy365.com.evil.invalid/info/ejy970000000001'),
                       dict(evidence_verified=True),
                       dict(platform='其它',project_price=None,project_unit='',sold_price=500,
                            sold_at=STAMP,evidence='测试凭证',transaction_id='fixture-1',
                            verifier='测试',evidence_kind='官方逐笔成交',evidence_verified=True)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.db.upsert(replace(full,**change))
        self.assertFalse(self.db.listings())

    def test_disagreement_rolls_back_all_including_notifications(self):
        first,second=self.batch.items[:2]
        self.db.upsert(first)
        for field in (dict(project_price=1),dict(asking_price=2),dict(project_unit='元/台')):
            with self.assertRaises(ValueError):
                import_items(self.db,[second,replace(first,**field)])
            self.assertEqual(len(self.db.listings()),1)
            self.assertEqual(len(self.db.notifications()),1)
            self.assertEqual(self.db.get_listing(first.key).project_price,first.project_price)
            with self.assertRaises(ValueError):
                merge_browser_items([first,replace(first,**field)])

    def test_json_csv_round_trip_keeps_units_and_original_cents(self):
        import_items(self.db,self.batch.items)
        for ext in ('.csv','.json'):
            path=Path(self.tmp.name)/('导出'+ext)
            export_file(self.db,path)
            restored=read_file(path)
            self.assertEqual(len(restored),15)
            for i in restored:
                old=self.rows[i.external_id]
                self.assertEqual((old.asking_price,old.project_price,old.project_unit),
                                 (i.asking_price,i.project_price,i.project_unit))
                self.assertIsNone(i.sold_price)
                self.assertEqual(i.url,old.url)

    def test_source_filters_and_public_link_scope_required(self):
        for url in [SOURCE.replace('https:','http:'),SOURCE.replace('ESSB','ABC'),
                    SOURCE.replace('YES_CJ','NO'),SOURCE+'&status=YES_CJ',
                    SOURCE.replace('www.ejy365.com','www.ejy365.com.invalid'),
                    SOURCE+'&page=0',SOURCE.split('?')[0]]:
            with self.subTest(url=url),self.assertRaises(ValueError):subset(url=url)
        self.assertEqual(canonical_source(SOURCE+'&page=2&tracking=do-not-copy'),SOURCE+'&page=2')
        for corrupted in [CARD.replace('已成交','挂牌中'),CARD.replace('ejy970000000001','ejy888888',1),
                          CARD.replace('https://www.ejy365.com/','https://other.invalid/'),
                          CARD.replace('挂牌价','保证金'),CARD.replace('成交价','报价')]:
            with self.assertRaises(ValueError):subset(corrupted)

    def test_never_guess_ambiguous_or_mismatched_price(self):
        for text in ['0 元','0.011 元','1,23.4 元','100 美元','1.00 元/2台','-1 元',
                     '9,000.00 元 起','未公布','100 元 120 元','1万','99 元/吨']:
            with self.subTest(text=text),self.assertRaises(ValueError):
                subset(CARD.replace('236,196.00 元',text,1))
        with self.assertRaises(ValueError):
            subset(CARD.replace('成交价： ','成交价： <span title="10 元"></span>'))
        with self.assertRaises(ValueError):
            subset(CARD.replace('</li>','<div class="item">成交价： 236,196.00 元</div></li>'))

    def test_duplicate_identical_rows_collapse_conflicting_rows_stop(self):
        self.assertEqual(len(subset(CARD+CARD).items),1)
        with self.assertRaises(ValueError):
            subset(CARD+CARD.replace('236,196.00','100.00',1))
        with self.assertRaises(ValueError):
            subset('<script>'+CARD+'</script><div hidden>'+CARD+'</div>')


def product(url='/detail/123456',price='¥129.55',currency='CNY',other=''):
    return ('<section itemscope itemtype="https://schema.org/Product">'
            '<a itemprop="url" href="'+url+'"><span itemprop="name">测试用罗技 G304 鼠标</span></a>'
            '<time itemprop="datePublished" datetime="'+STAMP+'">历史页面</time>'
            '<img itemprop="image" src="https://img.zhuanzhuan.com/tps-2-2.png">'
            '<div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
            '<meta itemprop="priceCurrency" content="'+currency+'">'
            '<span itemprop="price">'+price+'</span>'+other+'</div></section>')


def html(markup=None,site='https://www.zhuanzhuan.com/search?token=ignore_me',**kwargs):
    return parse_browser_html(product() if markup is None else markup,source_url=site,**kwargs)


class PublicMicrodataTests(unittest.TestCase):
    """Synthetic compatible layouts, never counted as platform observations."""
    def test_saved_zz_visible_price_unconfirmed_time_and_publication(self):
        entry=html().items[0]
        self.assertEqual((entry.external_id,entry.asking_price,entry.platform),('123456',12955,'转转'))
        self.assertEqual((entry.page_observed_at,entry.published_at,entry.state),('',STAMP,'未知'))
        self.assertEqual(entry.source_page,'https://www.zhuanzhuan.com/')
        self.assertFalse(entry.image_urls or entry.sold_price or entry.item_checked)
        self.assertIn('2-2',entry.raw_image_urls)

    def test_goofish_public_attributes_without_class_names(self):
        entry=html(product('/item?id=108654321&amp;spm=ad'),site='https://www.goofish.com/search',
                   observed_at=now(),observation_confirmed=True).items[0]
        self.assertEqual(entry.url,'https://www.goofish.com/item?id=108654321')
        self.assertEqual((entry.platform,entry.observation_time_basis),('闲鱼','用户确认'))
        self.assertEqual((entry.state,entry.price_kind),('未知','挂牌快照'))

    def test_out_of_stock_is_historical_not_a_transaction(self):
        entry=html(product(other='<link itemprop="availability" href="https://schema.org/SoldOut">')).items[0]
        self.assertEqual((entry.state,entry.price_kind,entry.sold_price),('下架','历史挂牌',None))

    def test_no_foreign_domain_or_unrelated_recommendation(self):
        for args in [dict(site='https://www.zhuanzhuan.com.fake.invalid/'),dict(site='http://m.zhuanzhuan.com/'),
                     dict(site='https://www.zhuanzhuan.com/detail/555555'),
                     dict(markup=product('https://www.goofish.com/item?id=87654')),
                     dict(markup=product('https://www.zhuanzhuan.com/detail/123456?session=private')),
                     dict(markup=product('https://www.zhuanzhuan.com:8443/item/345'))]:
            with self.subTest(args=args),self.assertRaises(ValueError):html(**args)

    def test_mixed_currencies_conflicts_ranges_and_metadata_only_refused(self):
        for mark in [product(currency='USD'),product(currency=''),product(price='129-300'),
                     product(price='129.550'),product(price='0'),
                     product(other='<meta itemprop="price" content="129.56">'),
                     product().replace('<meta itemprop="priceCurrency" content="CNY">',
                                       '<span itemprop="priceCurrency" content="CNY">USD</span>'),
                     product().replace('<span itemprop="price">¥129.55</span>',
                                       '<meta itemprop="price" content="129.55">'),
                     product(other='<span itemtype="https://schema.org/Offer"></span>')]:
            with self.assertRaises(ValueError):html(mark)

    def test_no_scripts_hidden_or_login_contents(self):
        for mark in ['<script>'+product()+'</script>','<div hidden>'+product()+'</div>',
                     product().replace('测试用罗技 G304 鼠标','请登录后验证'),
                     product().replace('<span itemprop="price">','<span hidden itemprop="price">')]:
            with self.assertRaises(ValueError):html(mark)

    def test_conflicting_product_blocks_abort_but_two_distinct_cards_import(self):
        self.assertEqual(len(html(product()+product('/detail/654321')).items),2)
        with self.assertRaises(ValueError):html(product()+product(price='128.00'))

    def test_date_after_observation_is_not_used_as_publication(self):
        entry=html(observed_at='2023-04-01T12:00:00+00:00',observation_confirmed=True).items[0]
        self.assertEqual(entry.published_at,'')
        self.assertTrue(entry.page_observed_at)

    def test_csv_product_identity_and_same_id_across_zz_links(self):
        csv=parse_text('title,platform,url,asking_price\n测试,转转,https://m.zhuanzhuan.com/zz/transfer/detail?infoId=123456,129.55','csv')[0]
        self.assertEqual(csv.key,html().items[0].key)
        self.assertEqual(csv.key,parsed(fixture()).items[0].key)
        self.assertFalse(zhuanzhuan_id('https://m.zhuanzhuan.com/detail?id=123456&id=998'))
        self.assertFalse(zhuanzhuan_id('https://m.zhuanzhuan.com/detail/123456?infoId=555'))


class Response(io.BytesIO):
    def __init__(self,payload=b'',status=200,mime='application/json',url=zz.ENDPOINT,session=None):
        data=payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=False).encode()
        super().__init__(data)
        self.headers={'Content-Type':mime}
        if session:self.headers['Mcp-Session-Id']=session
        self.status=status
        self.url=url

    def geturl(self):
        return self.url


def rpc(i,result):
    return dict(jsonrpc='2.0',id=i,result=result)


def handshake():
    return [Response(rpc(1,dict(serverInfo={'name':'zai-transfer-mcp'},
                                protocolVersion=zz.PROTOCOL)),session=SESSION),
            Response(status=202)]


def fake_client(*responses):
    opener=Mock()
    opener.open.side_effect=list(responses)
    return opener


def success(*items):
    return Response(rpc(2,{'structuredContent':{'items':list(items)}}))


class AuthorizedSearchTests(unittest.TestCase):
    """Only explicit synthetic responses. The platform has not granted this test a search scope."""
    def test_official_origin_session_once_no_paging_no_database_sent(self):
        opener=fake_client(*handshake(),success(fixture()))
        batch=zz.search_once(' 罗技鼠标 ',FAKE_SECRET,opener=opener)
        self.assertEqual((len(batch.items),batch.source_url),(1,zz.ENDPOINT))
        self.assertNotIn(FAKE_SECRET,repr(batch))
        self.assertNotIn(SESSION,repr(batch))
        self.assertEqual(opener.open.call_count,3)
        sent=[]
        for n,(args,kwargs) in enumerate(opener.open.call_args_list):
            request=args[0]
            self.assertEqual((request.full_url,request.get_method()),(zz.ENDPOINT,'POST'))
            self.assertEqual(request.get_header('Authorization'),'Bearer '+FAKE_SECRET)
            self.assertNotIn('Authorization',request.headers)
            self.assertIsNone(request.get_header('Cookie'))
            self.assertEqual(request.get_header('Mcp-session-id'),SESSION if n else None)
            self.assertNotIn(FAKE_SECRET.encode(),request.data)
            sent.append(json.loads(request.data))
        self.assertEqual([x['method'] for x in sent],['initialize','notifications/initialized','tools/call'])
        self.assertEqual(sent[-1]['params'],dict(name='search',arguments=dict(keyword='罗技鼠标',priceOrder=0)))
        item=batch.items[0]
        self.assertEqual((item.asking_price,item.state,item.sold_price),(12955,'未知',None))
        self.assertEqual(item.observation_time_basis,'官方接口响应时间')
        self.assertFalse(item.file_saved_at or item.published_at)

    def test_sse_notification_then_matching_card_without_waiting_for_eof(self):
        raw=(b': ping\r\n\r\ndata: {"method":"progress"}\r\n\r\ndata: '+
             json.dumps(rpc(2,{'content':[{'type':'text','text':json.dumps({'data':{'list':[fixture()]}})}]})).encode()
             +b'\r\n\r\ndata: not-processed\n\n')
        opener=fake_client(*handshake(),Response(raw,mime='text/event-stream; charset=utf-8'))
        self.assertEqual(zz.search_once('测试',FAKE_SECRET,opener=opener).items[0].asking_price,12955)

    def test_credential_format_and_keyword_reject_before_request(self):
        for key,value in [('测试',''),('',FAKE_SECRET),('二手','Bearer '+FAKE_SECRET),
                          ('测试','cookie=value'),('词\n',FAKE_SECRET),('测试','secret-123\r\nfoo'),
                          ('a'*81,FAKE_SECRET),('iPhone '+FAKE_SECRET,FAKE_SECRET)]:
            client=Mock()
            with self.assertRaises(zz.SearchError):
                zz.search_once(key,value,opener=client)
            client.open.assert_not_called()

    def test_denied_rate_limited_or_redirected_no_retry_or_disclosure(self):
        for code in [401,403,429,302,307,500]:
            response=Response(FAKE_SECRET.encode(),status=code)
            opener=fake_client(*handshake(),response,success(fixture()))
            with self.assertRaises(zz.SearchError) as caught:zz.search_once('测试',FAKE_SECRET,opener=opener)
            self.assertNotIn(FAKE_SECRET,str(caught.exception))
            if code in (401,403):self.assertIn(str(code),str(caught.exception))
            self.assertEqual(opener.open.call_count,3)
            self.assertTrue(response.closed)
        self.assertIsNone(zz._NoRedirect().redirect_request(None,None,302,None,None,'https://other.invalid'))

    def test_real_urllib_error_type_does_not_echo_server_message(self):
        rejected=HTTPError(zz.ENDPOINT,401,FAKE_SECRET,{},io.BytesIO(FAKE_SECRET.encode()))
        opener=fake_client(rejected)
        with self.assertRaisesRegex(zz.SearchError,'401') as err:
            zz.search_once('测试',FAKE_SECRET,opener=opener)
        self.assertTrue(rejected.fp.closed)
        self.assertNotIn(FAKE_SECRET,str(err.exception))
        self.assertEqual(opener.open.call_count,1)

    def test_error_code_31999_and_server_response_are_never_cards(self):
        for body in (dict(jsonrpc='2.0',id=2,error={'code':-31999,'message':FAKE_SECRET}),
                     rpc(2,{'isError':True,'structuredContent':{'items':[fixture()]}}),
                     rpc(22,{'structuredContent':{'items':[fixture()]}}),
                     rpc(True,{'structuredContent':{'items':[fixture()]}})):
            opener=fake_client(*handshake(),Response(body))
            with self.assertRaises(zz.SearchError) as err:zz.search_once('键盘',FAKE_SECRET,opener=opener)
            self.assertNotIn(FAKE_SECRET,str(err.exception))
            self.assertEqual(opener.open.call_count,3)

    def test_reflected_auth_or_session_not_saved_or_logged(self):
        for secret in (FAKE_SECRET,SESSION,FAKE_SECRET.replace('-','%2D')):
            opener=fake_client(*handshake(),success(fixture(title='测试 '+secret)))
            with self.assertRaises(zz.SearchError) as err:zz.search_once('测试',FAKE_SECRET,opener=opener)
            self.assertNotIn(secret,str(err.exception))

    def test_bad_handshake_stops_immediately(self):
        init=rpc(1,dict(serverInfo={'name':'other'},protocolVersion=zz.PROTOCOL))
        for response in [Response(init),Response(init,session='bad\nheader'),
                         Response(init,url='https://wrong.invalid'),Response(init,mime='text/html'),
                         Response(FAKE_SECRET.encode()),Response(b'a'*(zz.LIMIT+1))]:
            client=fake_client(response)
            with self.assertRaises(zz.SearchError) as err:zz.search_once('测试',FAKE_SECRET,opener=client)
            self.assertNotIn(FAKE_SECRET,str(err.exception))
            self.assertEqual(client.open.call_count,1)

    def test_offline_then_explicit_fresh_search(self):
        client=fake_client(TimeoutError(FAKE_SECRET),*handshake(),success(fixture()))
        with self.assertRaises(zz.SearchError) as err:zz.search_once('测试',FAKE_SECRET,opener=client)
        self.assertNotIn(FAKE_SECRET,str(err.exception))
        self.assertEqual(client.open.call_count,1)
        result=zz.search_once('测试',FAKE_SECRET,opener=client)
        self.assertEqual((result.items[0].external_id,client.open.call_count),('123456',4))

    def test_explicit_yuan_and_fen_no_integer_guessing(self):
        base=fixture()
        del base['priceYuan']
        for price in [dict(priceFen=12955),dict(priceCent='12955'),dict(priceCents=12955),
                      dict(price='12955',priceUnit='分'),dict(price='129.55',priceUnit='元'),
                      dict(price='129.55元'),dict(displayPrice='¥129.55'),dict(salePriceYuan=129.55)]:
            self.assertEqual(parsed({**base,**price}).items[0].asking_price,12955)
        for price in [dict(price='12955'),dict(price=12.3),dict(price='¥129.55',priceUnit='分'),
                      dict(priceYuan=129.55,priceUnit='fen'),dict(priceFen='12.00'),
                      dict(priceYuan='129.55',priceCent=1),dict(priceCents=100,priceUnit='元'),
                      dict(priceText='¥129起'),dict(priceYuan=-1),dict(priceYuan='0.00'),
                      dict(priceYuan=10,currencyCode='USD'),dict(priceFen=True)]:
            with self.subTest(price=price),self.assertRaises(zz.SearchError):parsed({**base,**price})

    def test_quantities_prices_and_identifiers_cannot_be_synthesized(self):
        for change in [dict(detailUrl=''),dict(detailUrl='http://www.zhuanzhuan.com/detail/123456'),
                       dict(detailUrl='https://m.zhuanzhuan.com/detail/123456?token=x'),
                       dict(detailUrl='https://m.zhuanzhuan.com/detail/123456?tracking=foo'),
                       dict(detailUrl='https://www.zhuanzhuan.com.invalid/detail/123456'),
                       dict(infoId='332211'),dict(isSold=True),dict(status='sold_out'),dict(title='市场均价'),
                       dict(title='求购电脑'),dict(title='测试 <a href="bad">链接</a>')]:
            with self.subTest(change=change),self.assertRaises(zz.SearchError):
                parsed(fixture(**change))
        with self.assertRaises(zz.SearchError):parsed(fixture(),fixture(priceYuan='15'))
        self.assertEqual(len(parsed(fixture(),fixture(),fixture(priceYuan='0')).items),1)

    def test_restricted_image_urls_and_future_publication_ignored(self):
        for url in ('https://other.invalid/123.png','https://img.zhuanstatic.com/photo?signature=x',
                    'https://img.zhuanstatic.com/tps-2-2.png','https://img.zhuanstatic.com/photo?foo=x'):
            item=parsed(fixture(imageUrl=url,publishedAt='2099-01-01T12:00:00Z')).items[0]
            self.assertFalse(item.image_urls or item.published_at or item.local_image_proofs)
        row=parsed(fixture(imageUrl='https://img.zhuanstatic.com/public.jpg',
                           publishedAt='2023-01-01T12:00:00Z')).items[0]
        self.assertTrue(row.image_urls and row.published_at)
        self.assertFalse(image_counts([row])['decoded_image_records'])

    def test_aggregate_free_text_overlong_and_duplicate_fields_refused(self):
        for data in ({'content':[{'type':'text','text':'市场均价 129 元'}]},
                     {'structuredContent':{'items':[fixture()],'data':[]}},
                     {'structuredContent':{'items':[fixture()]*201}},
                     {'structuredContent':{'averagePrice':200}},
                     {'content':[{'type':'text','text':'{"priceYuan":200,"priceYuan":300}'}]}):
            with self.assertRaises(zz.SearchError):zz.parse_result(data,STAMP,'0'*64)
        with self.assertRaises(zz.SearchError):zz._json_response(
            b'{"jsonrpc":"2.0","id":2,"id":2,"result":{}}','application/json',2)

    def test_legacy_zz_url_keeps_verified_sale_when_card_or_csv_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'历史.sqlite3'
            db=Store(path)
            legacy=replace(parsed(fixture()).items[0],external_id='',state='已售',sold_price=10000,
                           transaction_id='unit-test-only',sold_at=STAMP,verifier='模拟核验人',
                           evidence='模拟证据',evidence_kind='订单凭证',evidence_verified=True,
                           item_checked=True,source_method='用户主动CSV导入')
            try:db.upsert(legacy)
            finally:db.close()
            db=Store(path)
            try:
                new=parsed(fixture()).items[0]
                db.upsert(new)
                db.upsert(parse_text('title,platform,url,asking_price,collected_at\n测试,转转,https://m.zhuanzhuan.com/item/123456,112,'+now(),'csv')[0])
                saved=db.get_listing(new.key)
                self.assertEqual((len(db.listings()),saved.key,saved.sold_price,saved.evidence),
                                 (1,legacy.key,10000,'模拟证据'))
                self.assertTrue(saved.evidence_verified and saved.item_checked)
                history=db.evidence_history(new.key)
                self.assertEqual([e['action'] for e in history],['接纳明确核验声明','普通观察刷新','普通观察刷新'])
                self.assertTrue(all(json.loads(e['after_payload'])['sold_price']==10000 for e in history))
                self.assertEqual(db.active_sample_count(),1)
                db.revoke_verification(new.key,actor='测试',reason='测试撤销',confirmed=True)
                db.upsert(new)
                self.assertIsNone(db.get_listing(new.key).sold_price)
                history=db.evidence_history(new.key)
                self.assertEqual((history[-1]['action'],db.active_sample_count()),('显式撤销核验',0))
                self.assertEqual(json.loads(history[-1]['before_payload'])['evidence'],'模拟证据')
            finally:
                db.close()

    def test_nested_escaped_secret_and_rotating_session_are_not_disclosed(self):
        encoded=json.dumps({'items':[fixture(title='测试 '+FAKE_SECRET)]}).replace('-',r'\u002d')
        echo=Response(rpc(2,{'content':[dict(type='text',text=encoded)]}))
        with self.assertRaises(zz.SearchError):
            zz.search_once('模拟',FAKE_SECRET,opener=fake_client(*handshake(),echo))
        fresh='next-authorized-session-value'
        client=fake_client(handshake()[0],Response(status=202,session=fresh),success(fixture()))
        result=zz.search_once('模拟',FAKE_SECRET,opener=client)
        self.assertEqual(client.open.call_args.args[0].get_header('Mcp-session-id'),fresh)
        self.assertFalse(fresh in repr(result) or SESSION in repr(result))
