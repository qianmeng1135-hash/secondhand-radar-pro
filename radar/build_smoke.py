"""Offline source/frozen GUI acceptance. Only fresh isolated test stores are used."""
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .browser_import import read_saved_page, merge_browser_items
from .public_feed import parse_feed
from .image_quality import image_counts, decode_product_image
from .imports import import_items, parse_text, read_file
from .engine import profit, risks, analyse
from .model import Listing, now, yuan
from .db import Store
from .runtime import runtime_info


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_strict_model_pricing():
    """Prove that a Plus-only fixture cannot price the base model in the packaged app."""
    with TemporaryDirectory(prefix='模拟型号核对_') as folder:
        db = Store(Path(folder)/'demo.sqlite3', demo=True)
        try:
            base = Listing.from_dict(dict(title='【模拟】Surface Pro 7 平板', platform='模拟平台',
                url='https://example.invalid/candidate', asking_price='3000', brand='微软',
                model='Surface Pro 7', variant='16GB/256GB', condition='95新',
                completeness='完整', category='平板', is_demo=True))
            plus = replace(base, title='【模拟】Surface Pro 7+ 平板', model='Surface Pro 7+')
            for index in range(5):
                db.upsert(replace(plus, url='https://example.invalid/fixture/'+str(index),
                    state='已售', sold_at=now(), sold_price=500000, evidence_kind='订单凭证',
                    evidence='模拟凭证 '+str(index), verifier='测试', evidence_verified=True,
                    transaction_id='SIM-'+str(index)))
            wrong = analyse(base,db)
            right = analyse(plus,db)
            require(wrong['summary']['n']==0 and wrong['profit'] is None
                    and right['summary']['n']==5 and right['profit'] is not None,
                    '型号符号边界或成交门槛检查失败')
            return {'synthetic_only':True,'base_samples':wrong['summary']['n'],
                    'plus_samples':right['summary']['n'],'base_profit_blocked':True}
        finally:
            db.close()


def load_corpus(examples):
    """Read generated offline test cases. All timestamps and amounts are synthetic."""
    old = Path(examples) / 'offers'
    new = Path(examples) / 'topics'
    listings = []
    for record in json.loads((old/'sources.json').read_text(encoding='utf-8')):
        batch = read_saved_page(old/record['file'])
        require(batch.sha256 == record['sha256'] and len(batch.items) == record['records'], '历史网页摘要或条数不符')
        listings.extend(batch.items)
    original = merge_browser_items(listings)
    require(len(original)==61, '历史商品去重失败')
    manifest = json.loads((new/'sources.json').read_text(encoding='utf-8'))
    details = []
    for record in manifest['details']:
        page = read_saved_page(new/record['excerpt'])
        require(len(page.items)==1 and not page.observed_at, '普通保存页不应自动生成观察时间')
        item = page.items[0]
        require(page.sha256==record['excerpt_sha256'] and item.url==record['url']
                and item.asking_price==record['first_asking_cents']
                and item.published_at==record['published_at'] and item.state==record['state'], '模拟帖校验失败')
        # Fixture-provided timestamp, distinct from publication and file time.
        observed = record['observed_at']
        item = replace(item, page_observed_at=observed, observation_time_basis='离线模拟时间',
                       collected_at=observed, price_kind='挂牌快照' if item.price_kind=='观察时间未知' else item.price_kind)
        item.validate()
        require(item.price_kind==record['price_kind'], '历史报价标记错误')
        details.append(item)
    feed = manifest['feed']
    data = (new/feed['excerpt']).read_bytes()
    require(sha256(data).hexdigest()==feed['excerpt_sha256'], '订阅节录摘要不符')
    subscription = parse_feed(data,feed['observed_at']).items
    require({i.url:i.asking_price for i in subscription} ==
            {i.url:i.asking_price for i in details if i.url in {j.url for j in subscription}},
            '订阅金额与详情未能逐条对应')
    require(len(subscription)==4 and len({i.url for i in details})==12, '模拟样本数不符')
    return original, subscription, details


def verify_public_projects(examples):
    """Cross-check generated HTML and JSON in an isolated store."""
    folder=Path(examples)/'lots'
    manifest=json.loads((folder/'sources.json').read_text(encoding='utf-8'))
    batch=read_saved_page(folder/manifest['excerpt'],observation_confirmed=False)
    records={r['external_id']:r for r in manifest['records'] if r['included']}
    require(batch.sha256==manifest['excerpt_sha256'] and len(manifest['records'])==16 and
            len(records)==len(batch.items)==15,'处置项目节录不全或摘要不一致')
    require(all(not i.page_observed_at and i.file_saved_at for i in batch.items),
            '保存时间不得充当观察时间')
    archived=read_file(folder/'projects.json')
    for corpus in (batch.items,archived):
        require(len(corpus)==15 and {i.external_id for i in corpus}==set(records),'项目编号不符')
        for i in corpus:
            r=records[i.external_id]
            require((i.title,i.url,yuan(i.asking_price),yuan(i.project_price),i.project_unit)==
                    (r['title'],r['url'],r['asking_yuan'],r['project_result_yuan'],r['unit']),
                    '标题、来源、挂牌、项目成交金额或原单位核对失败')
    require(all(i.capture_hash==manifest['sample']['sha256'] and
                i.page_observed_at==manifest['sample']['utc'] for i in archived),'项目读取证据不符')
    with TemporaryDirectory(prefix='项目核对_') as tmp:
        path=Path(tmp)/'历史.sqlite3'
        db=Store(path)
        try:
            require(import_items(db,batch.items)['new']==15,'历史公示写入失败')
            for items in (archived,batch.items,archived):
                require(import_items(db,items)=={'new':0,'changed':0,'unchanged':15},'历史公示重复写入')
        finally:
            db.close()
        db=Store(path)
        try:
            rows=db.listings()
            differences=sum(i.asking_price!=i.project_price for i in rows)
            require(len(rows)==15 and differences==7 and not db.active_sample_count() and
                    all(i.state=='已售' and i.price_kind=='历史挂牌' and not i.group and
                        not i.published_at and not i.sold_at and i.sold_price is None and
                        i.page_observed_at==manifest['sample']['utc'] and
                        analyse(i,db)['profit'] is None for i in rows),'历史公示被当成单件成交或利润')
        finally:
            db.close()
    return {'records':len(rows),'different_prices':differences,'verified_unit_sales':0,
            'profit_outputs':0,'unconfirmed_times':len(batch.items)}


def exercise_app(app, source_html=None, *, bundled=False):
    app.update_idletasks()
    require(not app.store.listings() and not app.demo, '启动检查必须使用空白隔离观察库')
    if bundled:
        from .smoke_fixtures import corpus
        require(source_html is None, '内置模拟测试不能混用外部文件')
        with corpus() as root:
            return _exercise_app(app, root / 'offers/A_G304.html', full=True)
    return _exercise_app(app, source_html, full=False)


def _exercise_app(app, source_html, full):
    result = runtime_info()
    result['synthetic_only'] = full
    # Test packed decoders with a generated two-colour pattern. It is never
    # inserted into an observation or counted as a real product photograph.
    result['image_decoder'] = False
    try:
        from io import BytesIO
        from PIL import Image
        pattern = Image.new('RGB', (64, 48), 'white')
        pattern.paste((20, 80, 160), (5, 5, 30, 40))
        formats = []
        for fmt in ('PNG', 'JPEG', 'WEBP'):
            buffer = BytesIO()
            pattern.save(buffer, format=fmt)
            decoded = decode_product_image(buffer.getvalue())
            require((decoded['width'], decoded['height'], decoded['format']) == (64, 48, fmt), '图像解码失败')
            formats.append(fmt)
        result.update(image_decoder=True, synthetic_image_formats=formats)
    except ImportError:
        if result['frozen']:
            raise
    if full:
        result['published_projects']=verify_public_projects(Path(source_html).parent.parent)
        original, subscription, details = load_corpus(Path(source_html).parent.parent)
        for part in (original, subscription, details):
            import_items(app.store,part)
        # CSV with no external_id must resolve to the existing public topic.
        topic = next(i for i in details if i.external_id=='980000000007')
        csv_row = parse_text('title,platform,url,asking_price\n'+topic.title+','+
                             topic.platform+','+topic.url+'#reply1,8050\n','csv')
        csv_result = import_items(app.store,csv_row)
        require(csv_result=={'new':0,'changed':0,'unchanged':1}
                and csv_row[0].key==topic.key,'同一 V2EX 主题重复入库')
        result.update(topic_csv_deduplicated=True,model_boundary=verify_strict_model_pricing())
        repeat = import_items(app.store, original+subscription+details)
        require(repeat['new']==repeat['changed']==0, '重复观察产生额外记录或变价')
        result.update(original_goofish=len(original), public_v2ex=len(details),
                      overlapping_feed_rows=len(subscription), duplicate_import=repeat)
    elif source_html:
        import_items(app.store, read_saved_page(source_html).items)
    app.refresh()
    app.update_idletasks()
    rows=app.store.listings()
    if source_html:
        require(bool(rows),'未导入测试网页')
    require(not any(i.sold_price is not None for i in rows) and not app.store.active_sample_count(),
            '网页导入不得产生成交价')
    require(all(not a['profit'] for a in app.analyses.values()), '没有成交凭证时不能输出利润')
    require(all('tps-2-2' not in x.image_urls for x in rows),'占位图不得计入候选图片')
    require(len(app.book.tabs())==9 and app.winfo_exists(),'桌面页面或窗口初始化异常')
    opened=[]
    if full:
        require(len(rows)==73 and len({i.url for i in rows})==73, '未保留73个独立来源')
        by_id={item.external_id:item for item in rows}
        require(any('罗技' in x.title for x in rows),'中文商品名异常')
        require(sum(bool(i.published_at) for i in rows)==12, '发布时间混淆')
        require(sum(i.state=='已售' for i in rows)==5, '已售历史报价识别异常')
        require(image_counts(original)['candidate_url_records']==10 and
                image_counts(original)['filtered_url_records']==51,'原61条的图片计数异常')
        for number in ('990000000000000025','990000000000000026','990000000000000024'):
            require(app.analyses[by_id[number].key]['decision_status']=='明确风险排除','明确风险没有被排除')
        require(any(r['level']=='排除' for r in risks('【模拟】定金，尾款另付')),'定金测试失败')
        require(len({by_id[s].variant for s in ['990000000000000018','990000000000000019','990000000000000020']})==3,
                '不同版本被合并')
        key=by_id['990000000000000002'].key
        require(app.analyses[by_id['990000000000000001'].key]['asking_comparison']['outlier']=='偏低',
                '模拟挂牌异常未识别')
        result.update(versions=True, known_risks=True, asking_outlier=True, synthetic_deposit=True)
    else:
        key=app.rank.get_children()[0] if app.rank.get_children() else None
    if key:
        app.rank.selection_set(key)
        app.show_detail()
        with patch('radar.app.webbrowser.open', side_effect=lambda url:opened.append(url) or True):
            app.open_selected()
        require(opened==[app.items[key].url], '链接与原记录不一致')
    # A synthetic exit is isolated from the market analysis and from the ledger.
    calc=profit(4500,{'base':9000},{'buy_shipping':800,'sell_shipping':800,'packaging':300,
                                  'reserve':1500,'fee_rate':'2'})
    require((calc['base']['fee'],calc['base']['net'],calc['base']['after_reserve'])==(180,2420,920),
            '模拟费用回归失败')
    second=Store(app.store.path,app.demo)
    try:
        require(len(second.listings())==len(rows), 'SQLite 再打开条数不一致')
        require(second.conn.execute('PRAGMA integrity_check').fetchone()[0]=='ok', 'SQLite 损坏')
    finally:
        second.close()
    require(not app.ui_errors,'Tk 回调异常')
    result.update(status='PASSED', gui_title=app.title(), page_count=len(app.book.tabs()),
                  imported_records=len(rows), sqlite_persistence=True, no_false_sold_prices=True,
                  no_market_profit=True, synthetic_cost_check_cents=calc['base'], placeholder_urls_filtered=True,
                  image_counts=image_counts(rows), source_publication_times=sum(bool(x.published_at) for x in rows),
                  decision_counts=dict(Counter(r['decision_status'] for r in app.analyses.values())),
                  url_dispatch=opened, default_browser_launch='本检查仅拦截并核对传出的原 URL，不打开系统浏览器',
                  network_required=False, chinese_path=str(app.store.path))
    return result
