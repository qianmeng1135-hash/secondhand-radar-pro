"""Generated HTML, path and image edge cases. No simulated record is a market sample."""
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import importlib.util
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from urllib.parse import quote
from unittest.mock import patch

from radar.browser_import import identity, open_saved_page, parse_browser_html, read_saved_page
from radar.db import Store
from radar.image_quality import (decode_product_image, image_counts, image_url_reason,
                                 SavedImageReader, validated_proofs, verified_count)
from radar.imports import export_file, read_file
from radar.model import Listing

from .web_fixtures import OFFERS
OLD = OFFERS/'A_G304.html'
URL = 'https://www.goofish.com/item?id=123456789001&categoryId=0'
MOTW = '<!DOCTYPE html>\n<!-- saved from url=('+str(len(URL)).zfill(4)+')'+URL+' -->\n'
OBSERVED = '2026-04-02T12:30:00+08:00'
PUBLISHED = '2026-04-01T09:24:10+08:00'


def detail(*, before='', extra='', controls='<button>立即购买</button>', price='1,234.50', desc='罗技G304鼠标'):
    return (MOTW+'<html><head><title>模拟页面_闲鱼</title>'+before+'</head><body>'
            '<div class="item-main-container--xyz"><span class="symbol--x">￥</span>'
            '<span class="price--x">'+price+'</span><div class="desc--xyz">'+desc+'</div>'
            '<div class="buttons--x">'+controls+'</div>'+extra+'</div></body></html>')


def parsed(html):
    return parse_browser_html(html, observed_at=OBSERVED, observation_confirmed=True).items[0]


def img(src, more=''):
    return '<img class="image--test" src="'+src+'" '+more+'>'


class HTMLTimes(unittest.TestCase):
    def test_motw_without_private_meta_recovers_all_real_rows(self):
        page = OLD.read_text(encoding='utf-8')
        url = re.search(r'name="radar-source-url" content="([^"]+)"', page)[1].replace('&amp;', '&')
        html = re.sub(r'<meta name="radar-[^>]+>', '', page).replace(
            '<!doctype html>', '<!DOCTYPE html>\n<!-- saved from url=(%04d)%s -->\n' % (len(url),url))
        self.assertNotIn('radar-', html)
        before = parse_browser_html(html)
        after = parse_browser_html(html, observed_at=OBSERVED, observation_confirmed=True)
        self.assertEqual((before.source_url, len(before.items),len(after.items)),(url,31,31))
        self.assertFalse(any(i.page_observed_at or i.state=='在售' for i in before.items))
        self.assertEqual(sum(i.state=='在售' for i in after.items),1)
        self.assertTrue(all(i.page_observed_at==OBSERVED and not i.published_at for i in after.items))

    def test_three_times_and_import_instant_are_different(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'普通浏览器中文保存.htm'
            p.write_text(detail(extra=f'<time itemprop="datePublished" datetime="{PUBLISHED}">昨天</time>'),
                         encoding='utf-8-sig')
            os.utime(p,(1778000000,1778000000))
            initial=open_saved_page(p)
            self.assertEqual(initial.suggested_at,'')
            item=initial.parse(observed_at=OBSERVED,observation_confirmed=True).items[0]
            self.assertEqual(item.capture_hash,sha256(p.read_bytes()).hexdigest())
            self.assertEqual(item.page_observed_at,OBSERVED)
            self.assertEqual(item.published_at,PUBLISHED)
            self.assertEqual(item.file_saved_at,datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat())
            self.assertEqual(len({item.page_observed_at,item.file_saved_at,item.published_at,item.imported_at}),4)
            self.assertEqual((item.asking_price,item.asking_evidence),(123450,'￥1,234.50'))

    def test_confirmation_keeps_the_opened_file_even_if_replaced_on_disk(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'浏览器.html'
            p.write_text(detail(price='45'),encoding='utf-8')
            capture = open_saved_page(p)
            p.write_text(detail(price='4500'),encoding='utf-8')
            current=capture.parse(observed_at=OBSERVED,observation_confirmed=True)
            self.assertEqual((current.items[0].asking_price,current.sha256),(4500,capture.digest))
            self.assertEqual(read_saved_page(p).items[0].asking_price,450000)

    def test_publication_does_not_depend_on_observation_confirmation(self):
        item=parse_browser_html(detail(extra=f'<div data-published-at="{PUBLISHED}"></div>')).items[0]
        self.assertEqual((item.published_at,item.page_observed_at,item.state),(PUBLISHED,'','未知'))

    def test_unscoped_activity_and_related_listings_are_not_publication(self):
        times=(f'<div class="item-user-info-label--x"><time itemprop="datePublished" datetime="{PUBLISHED}"></time></div>'
               f'<aside data-published-at="{PUBLISHED}"></aside><time datetime="{PUBLISHED}">卖家活跃</time>')
        self.assertFalse(parsed(detail(extra=times)).published_at)

    def test_conflicting_relative_or_later_publication_is_unknown(self):
        for extra in ('<time class="publish-time--x">3小时前</time>',
                      '<time itemprop="datePublished">2026-04-01</time>',
                      '<time itemprop="datePublished">2026-04-03T00:00:00Z</time>',
                      f'<div data-published-at="{PUBLISHED}"><time class="published-at--x">{OBSERVED}</time></div>'):
            with self.subTest(extra=extra):
                self.assertFalse(parsed(detail(extra=extra)).published_at)

    def test_source_url_inside_script_cannot_supply_provenance(self):
        html=detail(before='<script>\nSourceURL:'+URL+'\n</script>').replace(MOTW,'')
        with self.assertRaises(ValueError):
            parse_browser_html(html)

    def test_cf_html_source_and_user_time_no_file_timestamp(self):
        html='Version:1.0\r\nStartHTML:00000100\r\nSourceURL:'+URL+'\r\n'+detail().replace(MOTW,'')
        item=parse_browser_html(html, fresh_clipboard=True,observed_at=OBSERVED,observation_confirmed=True).items[0]
        self.assertEqual((item.url,item.file_saved_at,item.page_observed_at),(URL,'',OBSERVED))

    def test_description_or_disabled_control_cannot_prove_for_sale(self):
        for controls in ('','<button disabled>立即购买</button>','<a aria-disabled="true">我想要</a>'):
            self.assertEqual(parsed(detail(desc='<a>立即购买</a> 功能正常',controls=controls)).state,'未知')

    def test_sold_marker_dominates_clickable_control_even_if_disabled(self):
        row=parsed(detail(controls='<button disabled>已售出</button><button>立即购买</button>'))
        self.assertEqual((row.state,row.price_kind,row.sold_price),('已售','历史挂牌',None))

    def test_chromium_canonical_without_motw(self):
        page=detail(before='<link rel="canonical" href="'+URL+'">').replace(MOTW,'')
        self.assertEqual(parsed(page).external_id,'123456789001')

    def test_foreign_lookalike_domain_duplicate_ids_and_invalid_prices(self):
        for html in (detail().replace('www.goofish.com','www.goofish.com.invalid'),
                     detail().replace('categoryId=0','id=12345'),detail(price='99~119'),
                     detail(price='1,2,3'),detail(price='0.00'), detail(price='39.999')):
            with self.subTest(html=html):
                with self.assertRaises(ValueError):
                    parsed(html)

    def test_variant_boundary_keeps_longer_models_distinct(self):
        self.assertEqual(identity('罗技 G502X 无线鼠标')[1],'G502X')
        self.assertNotEqual(identity('罗技 G3040 鼠标')[1],'G304')
        self.assertNotEqual(identity('VXE R10 鼠标')[1],'R1')
        self.assertNotEqual(identity('雷柏 VT22')[1],'VT2')


class URLTests(unittest.TestCase):
    def test_tiny_html_sizes_are_filtered_and_counted(self):
        for size in ('width=2 height=2','style="width:2px;height:2px"','height="01"'):
            row=parsed(detail(extra=img('https://img.example.invalid/original.png',size)))
            self.assertTrue(row.raw_image_urls)
            self.assertFalse(row.image_urls)
            self.assertEqual(image_counts([row])['filtered_url_records'],1)

    def test_data_src_resolves_lazy_thumbnail_but_no_network_is_used(self):
        url='https://img.example.invalid/g304.jpg'
        with patch('urllib.request.urlopen',side_effect=AssertionError('离线解析不能请求图片')):
            row=parsed(detail(extra=img('//img.example.invalid/tps-2-2.png','data-src="'+url+'"')))
        self.assertEqual(row.image_urls,url)
        self.assertEqual(len(row.raw_image_urls.splitlines()),2)
        self.assertEqual(image_counts([row]),{'records':1,'raw_url_records':1,'filtered_url_records':1,
            'candidate_url_records':1,'decoded_image_records':0,'unique_decoded_images':0})

    def test_query_sizing_and_dimensions(self):
        for suffix in ('test.jpg?width=2&height=2','test.jpg?fmt=2x2','a.jpg?imageView2/1/w/2/h/2',
                       'item.jpg?x-oss-process=image/resize,w_2,h_2','item-2%C3%972.png','a-tfs-1-7.png'):
            with self.subTest(suffix=suffix):
                self.assertTrue(image_url_reason('https://img.example.invalid/'+suffix))

    def test_calendar_date_is_not_a_pixel_size(self):
        self.assertFalse(image_url_reason('https://img.example.invalid/2026-01-02-product.webp'))

    def test_http_url_alone_does_not_count_as_image(self):
        item=parsed(detail(extra=img('https://img.example.invalid/screenshot.png')))
        self.assertTrue(item.image_urls)
        self.assertEqual(verified_count(item),0)

    def test_external_json_cannot_forge_a_decoded_image(self):
        row=parsed(detail()).export()
        row['local_image_proofs']=json.dumps([{'sha256':'0'*64,'capture_hash':row['capture_hash'],
                    'format':'WEBP','width':128,'height':128}])
        row['image_screening']='{"verified_image_count":25}'
        item=Listing.from_dict(row)
        self.assertEqual(verified_count(item),0)
        self.assertEqual(json.loads(item.image_screening)['verified_image_count'],0)


@unittest.skipUnless(importlib.util.find_spec('PIL'),'Pillow 未安装，跳过本地解码')
class SavedAssets(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='本地页面图像_')
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        self.page=self.base/'我的网页.html'
        self.assets=self.base/'我的网页_files'
        self.assets.mkdir()

    @staticmethod
    def raster(size=(80,72), color='white', fmt='PNG', change=True):
        from PIL import Image
        image=Image.new('RGBA',size,color)
        if change:
            image.paste((15,120,220,255),(0,0,max(1,size[0]//2),max(1,size[1]//2)))
        buffer=BytesIO()
        image.save(buffer,format=fmt)
        return buffer.getvalue()

    def load(self, *urls):
        self.page.write_text(detail(extra=''.join(img(url) for url in urls)),encoding='utf-8')
        return read_saved_page(self.page)

    def test_local_chinese_asset_decode_hash_and_persistence(self):
        raw=self.raster(fmt='WEBP')
        path=self.assets/'中文图 01.webp'
        path.write_bytes(raw)
        batch=self.load('./'+quote('我的网页_files/'+path.name))
        item=batch.items[0]
        self.assertEqual((item.image_urls,item.raw_image_urls,verified_count(item)),('','',1))
        proof=validated_proofs(item)[0]
        self.assertEqual((proof['width'],proof['height'],proof['format']),(80,72,'WEBP'))
        self.assertEqual(proof['sha256'],sha256(raw).hexdigest())
        self.assertEqual(proof['capture_hash'],batch.sha256)
        store=Store(self.base/'中文数据库.db')
        try:store.upsert(item)
        finally:store.close()
        store=Store(self.base/'中文数据库.db')
        self.addCleanup(store.close)
        self.assertEqual(verified_count(store.get_listing(item.key)),1)
        exported=self.base/'导出.csv'
        export_file(store,exported)
        self.assertEqual(verified_count(read_file(exported)[0]),0)
        store.upsert(read_file(exported)[0])
        self.assertEqual(verified_count(store.get_listing(item.key)),1)

    def test_distinct_files_sharing_bytes_count_once(self):
        for name in ('a.png','b.png'):(self.assets/name).write_bytes(self.raster())
        item=self.load('我的网页_files/a.png','我的网页_files/b.png').items[0]
        self.assertEqual(verified_count(item),1)
        counts=image_counts([item,replace(item,title='另一条')])
        self.assertEqual((counts['decoded_image_records'],counts['unique_decoded_images']),(2,1))

    def test_different_capture_cannot_borrow_old_proof(self):
        (self.assets/'photo.png').write_bytes(self.raster())
        item=self.load('我的网页_files/photo.png').items[0]
        self.assertEqual(verified_count(replace(item,capture_hash='b'*64)),0)

    def test_content_filters_apply_even_if_link_looks_genuine(self):
        for data in (self.raster((2,2)),self.raster((16,16)),self.raster(change=False),
                     self.raster(color=(90,120,220,0),change=False),b'<html>OK 200</html>',
                     self.raster()[:45],b''):
            with self.subTest(length=len(data)):
                (self.assets/'g304.png').write_bytes(data)
                batch=self.load('我的网页_files/g304.png')
                self.assertEqual(verified_count(batch.items[0]),0)
                self.assertTrue(any('不可用' in msg for msg in batch.warnings))
                self.assertEqual(batch.items[0].asking_price,123450)

    def test_missing_photo_never_invalidates_a_quote(self):
        batch=self.load('我的网页_files/missing.jpg')
        self.assertEqual(image_counts(batch.items)['decoded_image_records'],0)
        self.assertEqual(batch.items[0].asking_price,123450)

    def test_tiny_css_asset_is_not_opened(self):
        self.page.write_text(detail(extra=img('我的网页_files/a.png','height="2"')),encoding='utf-8')
        with patch.object(SavedImageReader,'read',side_effect=AssertionError('不应解码已知占位图')):
            self.assertEqual(verified_count(read_saved_page(self.page).items[0]),0)

    def test_refuse_off_page_absolute_encoded_traversal_and_unc(self):
        raw=self.raster()
        (self.assets/'g304.png').write_bytes(raw)
        (self.base/'g304.png').write_bytes(raw)
        for src in ('我的网页_files/../g304.png','我的网页_files/%2e%2e%2fg304.png',
                    '../我的网页_files/g304.png','C:/我的网页_files/g304.png','/我的网页_files/g304.png',
                    'file:///我的网页_files/g304.png','//server/我的网页_files/g304.png',
                    r'\\server\share\g304.png','我的网页_files/g304.png:ads','other/g304.png',
                    '我的网页_files/NUL.png','我的网页_files/CON.jpg','我的网页_files/g304.png.exe'):
            with self.subTest(src=src),patch.object(Path,'open',side_effect=AssertionError('不应读取')):
                self.assertIsNone(SavedImageReader(self.page).read(src,'a'*64))

    def test_refuse_symlink_or_reparse_point(self):
        from types import SimpleNamespace
        import stat
        mock=SimpleNamespace(st_mode=stat.S_IFDIR,st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path,'lstat',return_value=mock),patch.object(Path,'open',side_effect=AssertionError()):
            self.assertIsNone(SavedImageReader(self.page)._asset('我的网页_files/g304.png'))

    def test_decoder_caps_pixels_and_bytes(self):
        with patch('radar.image_quality.MAX_PIXELS',1024):
            with self.assertRaisesRegex(ValueError,'像素'):
                decode_product_image(self.raster())
        with patch('radar.image_quality.MAX_BYTES',32):
            with self.assertRaisesRegex(ValueError,'8MB'):
                decode_product_image(self.raster())

    def test_single_document_budget(self):
        (self.assets/'g304.png').write_bytes(self.raster())
        assets=SavedImageReader(self.page)
        assets.remaining=0
        self.assertIsNone(assets.read('我的网页_files/g304.png','a'*64))
        self.assertTrue(assets.errors)
