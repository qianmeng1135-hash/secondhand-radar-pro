"""V2EX 二手交易. Explicit public feed read or user-saved topic, no polling.

Only clearly labelled CNY asking prices for physical goods qualify. An author
saying 已出 is a status, never a verified transaction or a sale amount.
"""
from datetime import datetime, timezone
import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, HTTPRedirectHandler, build_opener

from .browser_import import BrowserBatch, SavedHTML, attach_images, clean, merge_browser_items, publication
from .model import Listing, cents, now, v2ex_id, V2EX_PLATFORM

FEED_URL = 'https://www.v2ex.com/feed/all4all.json'
HOME_URL = 'https://www.v2ex.com/go/all4all'
MAX_FEED = 4 * 1024 * 1024
AMOUNT = r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,8})(?:\.[0-9]{1,2})?'
QUOTE = re.compile(r'(?<![\d.,+\-])(?:[¥￥]\s*(?P<before>'+AMOUNT+r')(?![.\d])|'
                   r'(?P<after>'+AMOUNT+r')\]?\s*(?:元(?!素)|人民币))')
NOT_OFFER = re.compile(r'求购|想收|有[人谁].*出|有人.*卖|有.*出.*吗|^收|^\[收\]|收一|收个|估价|值多少钱|'
                       r'询价|出租|日租|月租|租赁|能出多少|代购|回收|抽奖|预订|定金|订金|补差价|尾款')
VIRTUAL = re.compile(r'帐号|账户|账号|副卡|会员|卡券|优惠码|礼品卡|礼品码|激活码|订阅|套餐|授权|'
                     r'虚拟|代充|服务费|流量卡|宽带|域名|云主机|话费|家政|拼车|权益|年卡|合租|VPS|GPT|VPN|VIP', re.I)
PHYSICAL = re.compile(r'鼠标|键盘|耳机|显示器|相机|镜头|硬盘|内存|笔记本|游戏机|掌机|手机|主机|'
                      r'电脑|显卡|主板|平板|扩展坞|拓展坞|投影|电源|充电器|音箱|音响|钢琴|路由|'
                      r'自行车|球拍|手表|手环|手柄|屏幕|音频|摄像|打印机|台式机|吸顶\s*AP|'
                      r'Mac\s*(?:Book|mini)|iPad|iPhone|ThinkPad|AirPods|Switch|Apple Watch|Pixel|NAS\b', re.I)
CONTACT = re.compile(r'https?://|www\.|(?:联系|私信|微信|绿色软件|base64|QQ[:：]|手机号|电话|加微)|'
                     r'(?<![a-z])(?:vx|wx|wechat)\s*[:：]|[\w.\-]+@[\w.\-]+|\d{9,}|[a-zA-Z0-9+/]{12,}={1,2}', re.I)
SOLD = re.compile(r'^[【\[(（\s]*(?:已出(?:掉|售)?|已售(?:出|罄)?|已卖(?:掉|出)?|已下架|已转出)(?:[】\]）)。！.!，,\s]|$)')


def _topic_url(value):
    topic = v2ex_id(value)
    if not topic:
        raise ValueError('非 V2EX 公开主题原链接或无独立主题 ID')
    return 'https://www.v2ex.com/t/' + topic, topic


def _price(title, body):
    """Refuse unlabeled numbers, ranges, conflicting quotes and old purchase prices."""
    if (not re.search(r'出|出售|转让|闲置|甩卖', title)
            or NOT_OFFER.search(title) or VIRTUAL.search(title) or CONTACT.search(title)
            or not PHYSICAL.search(title)):
        raise ValueError('非明确实物出售帖')
    text = title + '。' + body
    if re.search(r'美元|日元|港币|美金|港元|台币|欧元|USD|JPY|HKD|[＄$]|'
                 r'\d\s*(?:元)?\s*[-－~～至到–—]\s*[¥￥]?\s*[\d,.]+\s*(?:元|人民币)|'
                 r'[¥￥]\s*[\d,.]+\s*[-－~～至到–—]\s*[¥￥]?\s*\d|'
                 r'定金|订金|补差价|尾款|仅收|参考价待定|报价私聊|价格私聊|价格另议|先试用', text, re.I):
        raise ValueError('金额范围、币种或报价用途不明确')
    found = {}
    for match in QUOTE.finditer(text):
        before = text[max(0, match.start()-16):match.start()]
        after = text[match.end():match.end()+18]
        if re.search(r'(?:原价|购入|购于|买入|入手价|首发价|购买价|历史价|参考价|买成|'
                     r'新品价|运费|邮费|快递费|便宜|直降|优惠|酌减|立减|补贴|定价|押金|成本|预算|加价|'
                     r'购置价|抵扣|维修费|检测费|手续费|平台费|服务费|包装费|租金|每月|每天|'
                     r'保价费|邮资|付费|加收|差价|收购价|置换价|到手价约)[^，。；\n]{0,8}$', before):
            continue
        if re.match(r'\s*(?:收的|买的|购入|购买|买入|入手|收来|邮费|运费|快递费|差价|押金|'
                    r'维修费|服务费|补贴|以内|以上|左右|上下|起|/(?:天|月|年)|每月|每件起)',after):
            continue
        if re.match(r'[^，。；\n\d]{1,8}(?:收的|买的|购入|入手的)',after):
            continue
        amount = match['before'] or match['after']
        if cents(amount) > 0:
            found.setdefault(cents(amount), (amount,match[0]))
    if len(found) != 1:
        raise ValueError('未发现唯一的人民币挂牌价')
    return next(iter(found.values()))


def _visible(node):
    """Keep paragraph boundaries for redaction. Do not store contacts or follow short links."""
    chunks=[]
    def visit(n):
        if isinstance(n,str):
            chunks.append(n)
        elif n.tag in ('a','img','script','iframe'):
            chunks.append(' ')
        else:
            for child in n.children:
                visit(child)
            if n.tag in ('p','li','h1','h2','h3','br','tr','div'):
                chunks.append('\n')
            if n.tag in ('td','th'):
                chunks.append(' ')
    visit(node)
    return '\n'.join(clean(line) for line in ''.join(chunks).splitlines() if clean(line))


def _fields(title, text):
    """Extract literal model hints only. A mixed lot is never split into single units."""
    if re.search(r'打包|合集|[2-9]\s*台显示器',title):
        return '', '', '整批报价（未核验）'
    brand = ''
    for label, pattern in (('惠普',r'\bhp\b|惠普'),('联想','ThinkPad|联想'),('贝尔金','Belkin|贝尔金'),
                           ('Retroid','Retroid'),('苹果',r'Apple|MacBook|iPhone|iPad|Mac mini'),
                           ('零刻','零刻|Beelink'),('TP-LINK','TP-LINK'),('来酷','来酷|Lecoo'),
                           ('泰坦军团','泰坦军团'),('金士顿','金士顿|Kingston')):
        if re.search(pattern,title,re.I):
            brand=label
            break
    pattern = (r'X\d+\s*Carbon\s*Gen\d+|战\s*\d+\s*[一二三四五六七八九十\d]+代|'
               r'F4U\d+|Pocket\s+\w+|(?:20\d{2}\s*款\s*)?iPad\s*(?:Pro|Air|mini)?|'
               r'GTi\d+\s*(?:Ultra|Pro)?|TL-[A-Z0-9/-]+|MacBook\s*(?:Air|Pro)\s*M\d(?:\s*(?:Pro|Max))?|'
               r'MINI\s*PRO|P\d{3,4}[A-Z]\b|FURY\b|iPhone\s*\d+\s*(?:Pro\s*Max|Pro|Plus)?')
    model = re.search(pattern, title+' '+text[:150], re.I)
    variant = re.findall(r'美版|国行|蜂窝|(?:i[3579]|R[3579])-\d+[A-Z]*|'
                         r'\d+\s*(?:GB?|TB?)?\s*[/+＋]\s*\d+\s*(?:GB?|TB?)?|\d+(?:\.\d+)?\s*寸|'
                         r'(?<![\w.])\d+\s*(?:GB|TB|G)\b|DDR\d',title, re.I)
    if not variant:
        variant=re.findall(r'(?:i[3579]|R[3579])-\d+[A-Z]*|(?<![\d.])\d+\s*(?:GB|TB|G)\b|DDR\d',text[:150],re.I)
    if brand=='金士顿':
        variant.extend(re.findall(r'DDR\d(?:\s*\d{4})?',text[:160],re.I))
    return brand, clean(model[0]) if model else '', ' / '.join(dict.fromkeys(clean(v) for v in variant)) or '未知'


def _make_item(title,node,url,published,observed,imported,sha,*,feed=False,update='',assets=None):
    url,external_id = _topic_url(url)
    title=clean(title)
    body=_visible(node)
    amount,quote=_price(title,body)
    published=publication(node,observed,published)
    if not published:
        raise ValueError('缺少可信的发帖时间或时间晚于观察时间')
    clean_body = '\n'.join(line for line in body.splitlines() if not CONTACT.search(line)
                           and '点击链接直接打开' not in line and '[闲鱼]' not in line)[:2000]
    brand,model,variant=_fields(title,clean_body)
    sold=bool(SOLD.match(title) or SOLD.match(update)) or any(SOLD.match(line) for line in body.splitlines())
    amended=bool(update) and not sold
    shipping = ('运费或交付条件需核实' if re.search('不包邮|到付|运费自理',body+title) else
                '包邮（发帖人声明）' if '包邮' in body+title else
                '有自提条件，需核实交通成本' if '自提' in body+title else '未确认运费')
    category = next((cat for cat, pattern in (
        ('手机','iPhone|手机'),('显卡','显卡'),('平板','iPad|平板'),('内存','内存条'),
        ('显示器','显示器'),('笔记本','笔记本|ThinkPad|MacBook'),('扩展坞','扩展坞|拓展坞'),
        ('掌机','掌机'),('主机','主机'),('网络设备','吸顶\\s*AP|路由器'))
        if re.search(pattern,title,re.I)), '')
    notes='首帖展示价。' + ('作者后来表示已出，不代表成交金额。' if sold else
                            '作者另有调价或条件价，首帖价格只作历史记录。' if amended else
                            '未验证仍在售，请查看原帖及后续回复。')
    item = Listing.from_dict(dict(title=title,platform=V2EX_PLATFORM,url=url,external_id=external_id,
        asking_price=amount,asking_evidence=quote,brand=brand,model=model,variant=variant,description=clean_body,
        category=category,state='已售' if sold else '未知',notes=notes,source_trust=25,
        price_kind='历史挂牌' if sold or amended else '挂牌快照' if observed else '观察时间未知',
        published_at=published, page_observed_at=observed, collected_at=observed or imported, imported_at=imported,
        source_method='V2EX 公开订阅（用户单次读取）' if feed else '浏览器辅助导入：V2EX 主题详情',
        source_page=FEED_URL if feed else url, capture_hash=sha,shipping_text=shipping))
    attach_images(item,node,assets)
    item.validate()
    return item


def parse_topic(root, source, meta, observed, imported, sha, assets):
    if meta.get('article:tag')!='all4all' or meta.get('article:section')!='二手交易':
        raise ValueError('仅支持 V2EX 二手交易节点的公开实物出售帖')
    if meta.get('og:url') and _topic_url(meta['og:url']) != _topic_url(source):
        raise ValueError('来源与主题链接不一致')
    title=next((n.text() for n in root.all() if n.tag=='h1'), '')
    content=root.first('topic_content')
    if not title or not content:
        raise ValueError('缺少首帖标题或内容')
    update=''
    for reply in root.all():
        if not reply.attrs.get('data-reply-id') or not any(
                'op' in n.attrs.get('class','').split() and 'badge' in n.attrs.get('class','').split()
                and clean(n.text())=='OP' for n in reply.all()):
            continue
        text=reply.first('reply_content')
        if not text:
            continue
        line=_visible(text).strip()
        if SOLD.match(line):
            update=line
            break
        if re.search(r'降价|调价|改价|减\s*\d+|刀到|最新价格',line):
            update=line
    return _make_item(title,content,source,meta.get('article:published_time',''),observed,imported,sha,
                      update=update,assets=assets)


def parse_feed(raw, observed_at, *, basis='公开订阅读取时间'):
    """Parse an official JSON Feed response, retaining only the selected offer fields."""
    from .model import explicit_time
    explicit_time(observed_at)
    if len(raw)>MAX_FEED:
        raise ValueError('订阅响应过大')
    feed=json.loads(raw)
    if not isinstance(feed,dict) or feed.get('feed_url')!=FEED_URL or feed.get('home_page_url')!=HOME_URL:
        raise ValueError('不是 V2EX 二手交易公开订阅')
    rows=feed.get('items')
    if not isinstance(rows,list) or len(rows)>200:
        raise ValueError('订阅格式或条数异常')
    sha=hashlib.sha256(raw).hexdigest()
    imported=now()
    items=[]
    for row in rows:
        if not isinstance(row,dict):
            continue
        if not all(isinstance(row.get(field), str) for field in ('title','url','date_published','content_html')):
            continue
        try:
            parser=SavedHTML()
            parser.feed(row['content_html'])
            parser.close()
            item=_make_item(row['title'],parser.root,row['url'],row['date_published'],observed_at,imported,sha,feed=True)
            item.observation_time_basis=basis
            items.append(item)
        except ValueError:
            continue
    items=merge_browser_items(items)
    if not items:
        raise ValueError('订阅中没有同时具备实物、原帖、明确人民币单价或整批价及发布时间的记录，未写库')
    warnings = [f'公开订阅共 {len(rows)} 个主题，保留 {len(items)} 个实物报价，其余跳过。',
                '仅解析首帖。后续降价、已出回复或下架须打开原链接核查，状态默认未知，不产生交易或利润。']
    return BrowserBatch(items,warnings,FEED_URL,observed_at,sha)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_once(opener=None):
    """One explicit GET, fixed host and path, no redirects, cookies or retries."""
    open_url=opener or build_opener(_NoRedirect()).open
    request=Request(FEED_URL,headers={'Accept':'application/json, application/feed+json'},method='GET')
    try:
        with open_url(request,timeout=15) as response:
            if response.status!=200 or response.geturl()!=FEED_URL:
                raise ValueError('公开订阅地址或响应异常，未写库')
            if response.headers.get_content_type() not in ('application/json','application/feed+json'):
                raise ValueError('未返回 JSON 订阅，请稍后人工检查来源')
            data=response.read(MAX_FEED+1)
        return parse_feed(data,datetime.now(timezone.utc).isoformat(timespec='seconds'))
    except HTTPError as exc:
        exc.close()
        raise ValueError(f'公开订阅返回 HTTP {exc.code}，已停止，未写库或重试') from exc
    except (URLError, OSError) as exc:
        raise ValueError('网络连接失败，保留本地数据，网络恢复后可再次手动读取') from exc
