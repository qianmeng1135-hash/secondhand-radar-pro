"""Parse user-saved/clipboard HTML offline. No browser control or network requests.

Accept only rendered public product markup, never scripts, cookies, page state or
private network responses. Hashed CSS suffixes are deliberately not hard-coded.
"""
from dataclasses import dataclass,field
from datetime import datetime,timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit,urljoin
from html import unescape
import json
import os
import hashlib
import re
from .model import Listing,now,date,safe_url,goofish_id,explicit_time,prefer_observation
from .image_quality import SavedImageReader,screen_image_urls

MAX_HTML=50*1024*1024
MAX_NODES=200000
VOID={'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}
SKIP={'script','style','noscript','iframe','form','textarea','input','template','svg','object'}


@dataclass
class Node:
    tag:str
    attrs:dict=field(default_factory=dict)
    children:list=field(default_factory=list)
    def all(self):
        yield self
        for child in self.children:
            if isinstance(child,Node):yield from child.all()
    def text(self,sep=' '):
        return sep.join(c.text(sep) if isinstance(c,Node) else c for c in self.children)
    def prefix(self,name):
        return any(c.startswith(name) for c in self.attrs.get('class','').split())
    def first(self,prefix):
        return next((x for x in self.all() if x.prefix(prefix)),None)


class SavedHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root=Node('root');self.stack=[self.root];self.skip=[];self.count=0
    def handle_starttag(self,tag,attrs):
        self.count+=1
        if self.count>MAX_NODES:raise ValueError('网页节点过多，请只复制商品区域')
        if len(self.stack)+len(self.skip)>220:
            raise ValueError('网页嵌套过深，请缩小选择区域')
        attrs={k:v or '' for k,v in attrs}
        hidden='hidden' in attrs or attrs.get('aria-hidden')=='true' or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden',attrs.get('style',''),re.I)
        if self.skip:
            if tag not in VOID:self.skip.append(tag)
            return
        if tag in SKIP or hidden:
            if tag not in VOID:self.skip.append(tag)
            return
        n=Node(tag,attrs);self.stack[-1].children.append(n)
        if tag not in VOID:self.stack.append(n)
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in VOID:self.handle_endtag(tag)
    def handle_endtag(self,tag):
        if self.skip:
            if tag in self.skip:
                while self.skip:
                    if self.skip.pop()==tag:break
            return
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag==tag:self.stack=self.stack[:i];break
    def handle_data(self,data):
        if not self.skip:self.stack[-1].children.append(data)


def clean(text):return re.sub(r'\s+',' ',text).strip()


def product_id(url):
    return goofish_id(url)


def identity(title,brand_text=''):
    """Deterministic hints from explicit visible text; unknowns stay unknown."""
    brand='';model='';variant='未知'
    t=clean(title);b=brand_text+' '+t
    for name,pattern in [('罗技',r'罗技|逻技|Logitech'),('雷柏',r'雷柏|Rapoo'),('VXE',r'VXE'),
       ('戴尔',r'Dell|戴尔'),('雷蛇',r'Razer|雷蛇'),('联想',r'Lenovo|联想|ThinkPad'),
       ('神牛',r'Godox|神牛'),('华硕',r'Asus|华硕|ROG'),('CHERRY',r'CHERRY'),('苹果',r'Apple|苹果'),
       ('Xtrfy',r'Xtrfy'),('英菲克',r'INPHIC|英菲克'),('达摩鲨',r'达摩鲨'),('多彩',r'多彩'),('外星人',r'外星人|Alienware')]:
        if re.search(pattern,b,re.I):brand=name;break
    # Remove explicitly negated versions before identifying a version.
    v=re.sub(r'(?:不是|非|不含|并非)\s*(?:pro\s*max|max|pro|二代|三代)', '',t,flags=re.I)
    patterns=[r'MX\s*Master\s*[234](?:S)?',r'MX\s*Anywhere(?:\s*[23](?:S)?)?',
       r'(?<![A-Z0-9])G\d{3}(?:\s*X)?(?:\s*(?:PLUS|[+＋]))?(?![A-Z0-9])',r'GPW\s*(?:[1-4一二三四](?:代)?)?',
       r'(?<![A-Z0-9])R1(?:\s*PRO(?:\s*MAX)?)?(?![A-Z0-9])',
       r'VT\d(?:\s*(?:MAX|PRO))?(?![A-Z0-9])',r'IT\d{2}[A-Z]?',r'TT\d{3}(?:II)?[CSFNOP]?',
       r'毒蝰\s*V\d\s*PRO',r'MS\d{3}',r'SC\d{3}',r'AW\d{3}M',r'MW\d{4}(?:PRO)?',
       r'MORFMNO',r'4Y51A24585',r'月刃\s*AP',r'M6P',r'M618\s*PLUS',r'Magic\s*Mouse',r'M8W',r'M5(?![A-Z0-9])']
    for pattern in patterns:
        m=re.search(pattern,v,re.I)
        if m:model=clean(m.group(0));break
    if model:
        if re.search(r'改色|改装|换微动|魔改',t):variant='改色/改装（需核验）'
        elif re.search(r'海外版',t):variant='海外版（卖家描述，未验真）'
        elif re.search(r'国行',t) and not re.search(r'非国行|不是国行',t):variant='国行（卖家描述，未验真）'
        elif re.search(r'for\s*Mac',t,re.I):variant='for Mac'
        elif re.search(r'R1\s*PRO\s*MAX',model,re.I):model='R1';variant='Pro Max'
        elif re.search(r'R1\s*PRO',model,re.I):model='R1';variant='Pro'
        elif re.search(r'VT\d',model,re.I):
            variant='Max' if re.search('MAX',v,re.I) else ('Pro' if re.search('PRO',v,re.I) else ('标准版' if re.search('普通|标准|不是max',t,re.I) else '未知'))
            model=re.sub(r'\s*(MAX|PRO)','',model,flags=re.I)
        elif re.search(r'GPW',model,re.I):
            if re.search(r'二代|狗二|GPW\s*2',v,re.I):model='GPW';variant='二代'
            elif re.search(r'三代|GPW\s*3',v,re.I):model='GPW';variant='三代'
            elif re.search(r'四代|GPW\s*4',v,re.I):model='GPW';variant='四代'
        elif re.fullmatch(r'G\d{3}',model,re.I):variant='版本未明'
        elif re.search(r'MX\s*Master\s*\d',model,re.I):variant='标准版（未核验）'
    return brand,model,variant


def attach_images(item, node, assets=None):
    """Ctrl+S often rewrites src to a file under <page>_files."""
    raw, candidates, proofs = [], [], {}
    classes = ('feeds-image--', 'image--', 'item-main-window-image--', 'fadeInImg--',
               'ant-image-img', 'embedded_image')
    for n in node.all():
        if n.tag != 'img' or not any(n.prefix(c) for c in classes):
            continue
        attrs = n.attrs
        sizes = [attrs.get(dim, '').strip() for dim in ('width','height')]
        sizes.extend(re.findall(r'(?:^|;)\s*(?:width|height)\s*:\s*(\d+px)', attrs.get('style',''), re.I))
        tiny = any(re.fullmatch(r'0*[0-8](?:\.0+)?(?:px)?', v, re.I) for v in sizes)
        for key in ('src','data-src','data-original','data-lazy-src'):
            url = attrs.get(key, '').strip()
            if not url or len(url)>1800 or url.startswith(('data:', 'blob:')):
                continue
            if url.startswith('//'):
                url='https:'+url
            try:
                url=safe_url(url)
            except ValueError:
                if not tiny and assets and len(proofs)<12:
                    proof=assets.read(url,item.capture_hash)
                    if proof:
                        proofs[proof['sha256']]=proof
                continue
            if url not in raw and len(raw)<12:
                raw.append(url)
            if not tiny and url not in candidates and len(candidates)<12:
                candidates.append(url)
    item.raw_image_urls='\n'.join(raw)
    item.image_urls='\n'.join(screen_image_urls('\n'.join(candidates))['candidate_urls'])
    if proofs:
        item.local_image_proofs=json.dumps(list(proofs.values()),ensure_ascii=False)


def publication(node, observed='', page_value=''):
    """Only product-scoped publish fields with an unambiguous timezone qualify."""
    values = [page_value] if page_value else []
    def scoped(n):
        if n is not node and (n.tag in ('a','aside','footer') or n.prefix('item-user-info')
                              or n.prefix('seller-') or n.prefix('reply_') or n.prefix('recommend')):
            return
        yield n
        for child in n.children:
            if isinstance(child,Node):
                yield from scoped(child)
    for n in scoped(node):
        attrs = n.attrs
        if attrs.get('data-published-at'):
            values.append(attrs['data-published-at'])
        published = (attrs.get('itemprop','').lower() == 'datepublished'
                     or n.prefix('publish-time--') or n.prefix('published-at--')
                     or (n.tag=='time' and n.prefix('publish')))
        if published and not n.prefix('item-user-info-label--'):
            text = attrs.get('datetime') or attrs.get('content') or clean(n.text())
            values.append(re.sub(r'^(?:商品)?发布(?:时间|于)?\s*[:：]?\s*', '', text))
    valid = {}
    for value in values:
        try:
            value=value.strip()
            d=explicit_time(value)
            if not observed or d<=date(observed):
                valid[d]=value
        except ValueError:
            continue
    return next(iter(valid.values())) if len(valid)==1 else ''


def product_link(source_url, href):
    try:
        if href.startswith('//'):
            href='https:'+href
        url=urljoin(source_url,href)
        return url if href and product_id(url) else ''
    except ValueError:
        return ''


def card_item(card,source_url,observed,sha,known_time,assets=None):
    url=product_link(source_url,card.attrs.get('href',''));pid=product_id(url)
    if not pid:return None
    title_node=card.first('row1-wrap-title--') or card.first('main-title--')
    title=title_node.attrs.get('title') or clean(title_node.text()) if title_node else ''
    price_node=card.first('price-wrap--')
    if not title or not price_node:raise ValueError('商品卡缺标题或独立价格区域；未猜测价格')
    raw=re.sub(r'\s+','',price_node.text(''))
    match=re.fullmatch(r'[¥￥]((?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.\d{1,2})?)',raw)
    if not match:raise ValueError('商品卡价格有歧义；需重新保存或打开详情')
    attrs=[clean(n.text()) for n in card.all() if n.prefix('cpv--')]
    brand_text=next((v for v in attrs if '/' in v),'')
    brand,model,variant=identity(title,brand_text)
    condition=next((v for v in attrs if re.search('全新|使用痕迹|成新|磨损',v)),'未知')
    price_desc=card.first('price-desc--')
    extra=clean(price_desc.text()) if price_desc else ''
    shipping='不包邮，费用待核' if '不包邮' in title else ('包邮（卖家展示，未核验）' if '包邮' in title else '卡片未显示运费，按费用设置假设')
    category='鼠标' if re.search('鼠标|Mouse',title,re.I) else ('摄影配件' if re.search('神牛|Godox|闪光灯',title,re.I) else '')
    item = Listing.from_dict({'title':title,'platform':'闲鱼','url':url,'external_id':pid,
       'asking_price':match.group(1),'brand':brand,'model':model,'variant':variant,'condition':condition,
       'completeness':'未知','description':title+'；'+('；'.join(attrs)), 'category':category,
       'collected_at':observed,'state':'未知','price_kind':'挂牌快照' if known_time else '观察时间未知',
       'source_method':'浏览器辅助导入：公开推荐/搜索卡','source_trust':35,
       'source_page':source_url,'capture_hash':sha,'shipping_text':shipping,'asking_evidence':raw,
       'published_at':publication(card,observed if known_time else ''),
       'notes':'仅验证页面展示，未确认仍在售；发布时间/配件未公开则留空。'+
          ('另示文本（不作成交或新品价）：'+extra if extra else '')})
    attach_images(item,card,assets)
    return item


@dataclass
class BrowserBatch:
    items:list
    warnings:list
    source_url:str
    observed_at:str
    sha256:str
    file_saved_at:str=''


def merge_browser_items(items):
    unique={}
    for item in items:
        old=unique.get(item.key)
        if old and old.project_price is not None and (
                old.asking_price,old.project_price,old.project_unit) != (
                item.asking_price,item.project_price,item.project_unit):
            raise ValueError('同一项目的多个页面金额或计价单位冲突，本批未导入')
        if old is None or prefer_observation(item,old):
            unique[item.key]=item
    return list(unique.values())


def _source(html, root, meta, supplied):
    # Accept Chrome/Edge's ordinary Mark of the Web and the Windows CF_HTML header.
    head = re.split(r'<(?:head|body|title|script|style|textarea|template|form)\b', html[:12000],
                    maxsplit=1, flags=re.I)[0]
    match = re.search(r'(?im)^SourceURL:([^\r\n]+)|<!--\s*saved from url=\(\d+\)([^\s>]+?)\s*-->', head)
    detected = unescape(next(v for v in match.groups() if v).strip()) if match else ''
    canonical = next((n.attrs.get('href','') for n in root.all()
                      if n.tag=='link' and n.attrs.get('rel','').lower()=='canonical'), '')
    base = next((n.attrs.get('href','') for n in root.all() if n.tag=='base'), '')
    for candidate in (supplied, detected, meta.get('radar-source-url'), canonical, meta.get('og:url'), base):
        if not candidate:
            continue
        if candidate.startswith('//'):
            candidate='https:'+candidate
        try:
            return safe_url(candidate)
        except ValueError:
            if supplied:
                raise
    return ''


def _time(observed_at, confirmed, suggested, warnings):
    if confirmed is True:
        observed_at=observed_at.strip()
        explicit_time(observed_at)
        return observed_at, '用户确认'
    if confirmed is False:
        return '', '未知'
    if observed_at:
        raise ValueError('观察时间需用户确认，不能仅传入时间')
    if suggested:
        try:
            explicit_time(suggested)
            return suggested, '网页快照声明'
        except ValueError:
            warnings.append('快照时间无效或在未来，未采用该声明')
    return '', '未知'


def _goofish_detail(root, source, observed, imported, sha, page_published, assets):
    main = root.first('item-main-container--')
    if main is None or not product_id(source):
        return None
    price, symbol = main.first('price--'), main.first('symbol--')
    desc = next((n for n in main.all() if n.tag in ('span','div') and n.prefix('desc--')), None)
    if price is None or desc is None or symbol is None or clean(symbol.text()) not in ('¥','￥'):
        return None
    raw, description = clean(price.text()), clean(desc.text())
    if not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?',raw) or not description:
        return None
    title_tag = next((n.text() for n in root.all() if n.tag=='title'), '')
    title = clean(title_tag).removesuffix('_闲鱼') if title_tag else description[:160]
    brand, model, variant = identity(description)
    # Do not treat “立即购买” inside the seller's description as an active control.
    # Links inside seller descriptions are text, not the platform's buy controls.
    description_nodes = {id(n) for n in desc.all()}
    controls = [n for n in main.all() if id(n) not in description_nodes and
                (n.tag in ('a','button') or n.prefix('buy--') or n.prefix('banned--'))]
    sold = any(clean(n.text()) in ('卖掉了','已卖出','已售','已售出') for n in controls)
    removed = any(clean(n.text()) in ('已下架','商品已下架') for n in controls)
    available = any(clean(n.text()) in ('我想要','立即购买') and 'disabled' not in n.attrs
                    and n.attrs.get('aria-disabled')!='true' and not n.prefix('disabled') for n in controls)
    state = '已售' if sold else '下架' if removed else '在售' if observed and available else '未知'
    labels = [clean(n.text()) for n in root.all() if n.prefix('item-user-info-label--')]
    region = next((v for v in labels if v and not re.search(r'\d|来过|卖出|好评',v)), '')
    text = main.text()
    shipping = ('仅自提，需核实交通成本' if re.search('仅自提|仅限自提', text) else
                '不包邮，费用待核' if '不包邮' in text else '包邮（展示信息，未核验）' if '包邮' in text else '未公开运费')
    item = Listing.from_dict({'title':title, 'platform':'闲鱼', 'url':source, 'external_id':product_id(source),
        'asking_price':raw, 'asking_evidence':clean(symbol.text())+raw, 'brand':brand, 'model':model, 'variant':variant,
        'description':description,'collected_at':observed or imported, 'state':state,
        'price_kind':'历史挂牌' if sold or removed else ('挂牌快照' if observed else '观察时间未知'),
        'published_at':publication(main, observed, page_published), 'source_page':source,
        'capture_hash':sha,'region':region,'shipping_text':shipping,'source_method':'浏览器辅助导入：公开详情',
        'notes':'页面已售或下架标签不能证明成交金额。' if sold or removed else '页面观察，不是成交凭证。'})
    attach_images(item,main,assets)
    return item


def parse_browser_html(html, source_url='', observed_at='', fresh_clipboard=False, *,
                       observation_confirmed=None, file_saved_at='', _digest='', _assets=None):
    encoded = html.encode('utf-8')
    if len(encoded)>MAX_HTML:
        raise ValueError('网页超过50MB')
    parser = SavedHTML()
    parser.feed(html)
    parser.close()
    root = parser.root
    meta = {(n.attrs.get('name') or n.attrs.get('property','')).lower():n.attrs.get('content','')
            for n in root.all() if n.tag=='meta'}
    source = _source(html,root,meta,source_url)
    warnings, items = [], []
    observed, basis = _time(observed_at, observation_confirmed, meta.get('radar-observed-at',''), warnings)
    imported = now()
    sha = _digest or hashlib.sha256(encoded).hexdigest()
    if urlsplit(source).hostname == 'www.ejy365.com':
        from .project_results import parse_projects
        items, notices, source = parse_projects(root,source,observed,imported,sha,_assets)
        warnings.extend(notices)
    elif urlsplit(source).hostname in ('www.v2ex.com','v2ex.com'):
        from .public_feed import parse_topic
        items.append(parse_topic(root, source, meta, observed, imported, sha, _assets))
    else:
        for card in root.all():
            if card.tag!='a' or not product_link(source,card.attrs.get('href','')):
                continue
            if not card.first('price-wrap--'):
                continue
            try:
                item = card_item(card,source,observed or imported,sha,bool(observed),_assets)
                if item:
                    items.append(item)
            except ValueError as e:
                warnings.append(str(e))
        detail = _goofish_detail(root,source,observed,imported,sha,meta.get('article:published_time',''),_assets)
        if detail:
            items.append(detail)
        if not items:
            from .structured_html import parse_products
            items,more=parse_products(root,source,observed,imported,sha,_assets)
            warnings.extend(more)
    items = merge_browser_items(items)
    if not items:
        raise ValueError('未解析到可核查商品。请等待商品加载，用“网页，全部”保存 HTML，或复制含链接的商品区域。'
                         '不支持网页壳、MHTML、登录或验证码页面。')
    for item in items:
        item.page_observed_at = observed
        item.observation_time_basis = basis
        item.file_saved_at = file_saved_at
        item.imported_at = imported
        item.validate()
    if _assets:
        warnings.extend(f'{reason} × {count}' for reason,count in _assets.errors.items())
    if not observed:
        warnings.append('网页观察时间未确认，保存时间和导入时间不能代替观察时间或商品发布时间')
    if basis == '网页快照声明':
        warnings.append('网页自带时间只是快照声明，未获用户确认')
    if not all(item.is_disposal for item in items):
        warnings.append('卡片或首帖不能证明仍在售，已售标签不能证明成交金额')
    return BrowserBatch(items,warnings,source,observed,sha,file_saved_at)


@dataclass(frozen=True)
class SavedPage:
    path: Path
    text: str
    digest: str
    saved_at: str
    suggested_at: str

    def parse(self, *, observed_at='', observation_confirmed=None):
        return parse_browser_html(self.text, observed_at=observed_at, observation_confirmed=observation_confirmed,
                                  file_saved_at=self.saved_at, _digest=self.digest, _assets=SavedImageReader(self.path))


def open_saved_page(path):
    """Read once so the file the user confirms is exactly the file that is hashed."""
    p = Path(path)
    if p.suffix.lower() not in ('.html','.htm'):
        raise ValueError('请选择浏览器保存的.html/.htm网页')
    with p.open('rb') as stream:
        raw = stream.read(MAX_HTML+1)
        saved = datetime.fromtimestamp(os.fstat(stream.fileno()).st_mtime,timezone.utc).isoformat(timespec='seconds')
    if len(raw)>MAX_HTML:
        raise ValueError('网页超过50MB')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('gb18030')
    head = SavedHTML()
    head.feed(text[:32768])
    suggested = next((n.attrs.get('content','') for n in head.root.all() if n.tag=='meta'
                      and n.attrs.get('name','').lower()=='radar-observed-at'), '')
    if suggested:
        try:
            explicit_time(suggested)
        except ValueError:
            suggested = ''
    return SavedPage(p, text, hashlib.sha256(raw).hexdigest(), saved, suggested)


def read_saved_page(path, *, observed_at='', observation_confirmed=None):
    return open_saved_page(path).parse(observed_at=observed_at, observation_confirmed=observation_confirmed)
