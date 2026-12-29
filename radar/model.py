"""Validated, explicit provenance. Money is integer cents; no network side effects."""
from dataclasses import dataclass, asdict, fields
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import re
import unicodedata
import json
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, unquote

V2EX_PLATFORM = 'V2EX 二手交易'
PROJECT_PLATFORM = 'e交易二手设备'
MONEY_FIELDS = ('asking_price','negotiated_price','sold_price','new_price','project_price')


def project_id(link):
    m = re.fullmatch(r'https://www\.ejy365\.com/info/(ejy[1-9][0-9]{1,13})/?', link)
    return m[1] if m else ''


def zhuanzhuan_id(link):
    """Only a public HTTPS detail URL can establish product identity."""
    try:
        p=urlsplit(safe_url(link))
        if p.scheme!='https' or p.netloc.lower() not in ('www.zhuanzhuan.com','m.zhuanzhuan.com','zhuanzhuan.com'):
            return ''
        match=re.fullmatch(r'/(?:detail|item|goods|info)/([1-9][0-9]{2,31})(?:\.html)?/?',p.path)
        keys=[v for k,v in parse_qsl(p.query,keep_blank_values=True,max_num_fields=25)
              if k in ('id','infoId','itemId','goodsId','productId')]
        if match:
            if keys and keys!=[match[1]]:return ''
            return match[1]
        if p.path.rstrip('/') not in ('/detail','/item','/goods','/info','/zz/transfer/detail',
                                     '/zz/transfer/item','/zz/transfer/detail.html'):
            return ''
        return keys[0] if len(keys)==1 and re.fullmatch('[1-9][0-9]{2,31}',keys[0]) else ''
    except (ValueError,TypeError):
        return ''


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def date(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d
    except ValueError as e:
        raise ValueError('时间需为 ISO 格式，例如 2026-11-09T12:00:00+08:00') from e


def explicit_time(value):
    """A date alone or a timezone-less local clock is not an observation instant."""
    if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:[0-5]\d)', value):
        raise ValueError('观察时间须含日期、时分和时区，例如 2026-01-02T15:30:00+08:00')
    result = date(value)
    if result > datetime.now(timezone.utc):
        raise ValueError('网页观察时间不能在未来，请检查时区和系统时钟')
    return result


def goofish_id(value):
    """Use the same identity for a product card, a detail URL and a basic CSV."""
    try:
        p = urlsplit(safe_url(value))
        if p.hostname not in ('www.goofish.com', 'goofish.com') or p.path.rstrip('/') != '/item':
            return ''
        ids = [v for k, v in parse_qsl(p.query, keep_blank_values=True) if k == 'id']
        return ids[0] if len(ids) == 1 and re.fullmatch(r'[0-9]{1,32}', ids[0]) else ''
    except ValueError:
        return ''


def v2ex_id(value):
    """Same public topic as the feed, including copied query and fragment links."""
    try:
        p = urlsplit(safe_url(value))
    except ValueError:
        return ''
    if p.scheme != 'https' or p.netloc.lower() not in ('www.v2ex.com', 'v2ex.com'):
        return ''
    match = re.fullmatch(r'/t/([0-9]{1,12})/?', p.path)
    return match[1] if match else ''


def source_listing_id(platform, url):
    if not isinstance(url, str):
        return ''
    if platform == '闲鱼':
        return goofish_id(url)
    if platform == V2EX_PLATFORM:
        return v2ex_id(url)
    if platform == PROJECT_PLATFORM:
        return project_id(url)
    if platform == '转转':
        return zhuanzhuan_id(url)
    return ''


def observation_time(item):
    """Only return an actually known observation time, never an import fallback."""
    if item.price_kind == '观察时间未知':
        return ''
    if item.page_observed_at or item.source_method.startswith(('浏览器', 'V2EX')):
        return item.page_observed_at
    return item.collected_at


def prefer_observation(new, old):
    """A late file copy must not outrank a dated observation of the same product."""
    if (old.platform == V2EX_PLATFORM and old.price_kind == '历史挂牌'
            and new.price_kind != '历史挂牌' and new.state == '未知'):
        # An undated/ambiguous CSV or a first-post-only refresh is weaker than
        # the author's later sale or amendment, even if the file is newer.
        return False
    if new.source_method.startswith('V2EX') and '详情' in old.source_method and old.price_kind == '历史挂牌':
        # The public feed contains no follow-up replies. It cannot reverse an
        # author's later "sold" announcement or revive an amended quote.
        return False
    if (old.state in ('已售','下架') and new.state == '未知'
            and not old.sold_price and new.source_method.startswith(('浏览器','V2EX'))):
        return False
    new_at, old_at = observation_time(new), observation_time(old)
    if bool(new_at) != bool(old_at):
        return bool(new_at)
    if new_at and date(new_at) != date(old_at):
        return date(new_at) > date(old_at)
    if new.page_observed_at and old.page_observed_at:
        if old.observation_time_basis == '用户确认' and new.observation_time_basis != '用户确认':
            return False
    if '详情' in old.source_method and '搜索卡' in new.source_method:
        return False
    return True


def cents(value, allow_negative=False):
    try:
        d = Decimal(str(value).replace('¥', '').replace('￥', '').replace(',', '').strip())
        if not d.is_finite() or abs(d) > 100000000 or (d < 0 and not allow_negative):
            raise ValueError('金额必须为有限非负数，且不超过一亿元')
        return int((d * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError) as e:
        raise ValueError('金额格式错误') from e


def yuan(value):
    return f'{value / 100:.2f}' if value is not None else '—'


def norm(value):
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '', unicodedata.normalize('NFKC', str(value)).lower())


def spec_key(value):
    """Price comparisons retain +, decimal points, slashes and other meaningful symbols."""
    text = ' '.join(unicodedata.normalize('NFKC', str(value)).lower().split())
    # Normalize layout spaces, but keep separate numbers separate.
    return re.sub(r'(?<!\d) | (?!\d)', '', text)


def group_index(group):
    """Use the old lossy schema-3 key only to look up candidates, never to accept one."""
    return '|'.join(norm(unquote(part)) for part in group.split('|')) if group else ''


def safe_url(value):
    if not value:
        return ''
    p = urlsplit(str(value).strip())
    if p.scheme not in ('http', 'https') or not p.hostname or p.username is not None or p.password is not None:
        raise ValueError('商品链接只允许无凭据的 HTTP/HTTPS 链接')
    if any(ord(c) < 32 for c in value) or '\\' in value or any(c.isspace() for c in p.netloc):
        raise ValueError('链接含控制字符')
    if p.port is not None and not 1 <= p.port <= 65535:
        raise ValueError('链接包含无效端口')
    return str(value).strip()


def canonical_url(value):
    if not value:
        return ''
    p = urlsplit(safe_url(value))
    # Preserve product-identifying query fields. Remove only known trackers.
    args = sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                  if not k.lower().startswith(('utm_', 'spm', 'scm')) and k not in ('shareToken', 'shareFrom'))
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip('/'), urlencode(args), ''))


def truth(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', '是')


@dataclass
class Listing:
    title: str
    platform: str
    url: str
    asking_price: int
    brand: str = ''
    model: str = ''
    variant: str = ''
    condition: str = '未知'
    completeness: str = '未知'
    category: str = ''
    description: str = ''
    region: str = ''
    published_at: str = ''
    collected_at: str = ''
    external_id: str = ''
    seller_id: str = ''
    state: str = '在售'
    negotiated_price: int | None = None
    sold_price: int | None = None
    new_price: int | None = None
    sold_at: str = ''
    evidence: str = ''
    evidence_verified: bool = False
    evidence_kind: str = ''
    transaction_id: str = ''
    verifier: str = ''
    source_trust: int = 30
    source_method: str = '用户手动录入'
    item_checked: bool = False
    holding_days: int | None = None
    image_paths: str = ''
    review_state: str = '待核实'
    notes: str = ''
    is_demo: bool = False
    price_kind: str = '挂牌价'
    source_page: str = ''
    capture_hash: str = ''
    image_urls: str = ''
    shipping_text: str = ''
    page_observed_at: str = ''
    observation_time_basis: str = '未知'
    file_saved_at: str = ''
    imported_at: str = ''
    raw_image_urls: str = ''
    image_screening: str = ''
    observation_notes: str = ''
    observation_state: str = ''
    local_image_proofs: str = ''
    asking_evidence: str = ''
    # A published project amount is neither a verified unit sale nor a sale date.
    project_price: int | None = None
    project_unit: str = ''

    @classmethod
    def from_dict(cls, row):
        aliases = {'标题':'title', '商品':'title', '平台':'platform', '链接':'url', '价格':'asking_price',
                   '挂牌价':'asking_price', '品牌':'brand', '型号':'model', '版本':'variant', '成色':'condition',
                   '配件':'completeness', '描述':'description', '地区':'region', '发布时间':'published_at',
                   '成交价':'sold_price', '成交时间':'sold_at', '证据':'evidence', '类别':'category', '状态':'state'}
        source = {aliases.get(k, k):v for k,v in row.items() if k}
        allowed = {f.name for f in fields(cls)}
        data = {k:v for k,v in source.items() if k in allowed}
        # Only successful local decoding may add these proofs. Text and CSV cannot.
        data.pop('local_image_proofs', None)
        if not data.get('external_id'):
            data['external_id'] = source_listing_id(data.get('platform'),data.get('url',''))
        if not data.get('price_kind'):data.pop('price_kind',None)
        # External JSON/CSV monetary amounts are always yuan, never inferred as cents.
        for k in MONEY_FIELDS:
            if k in data:
                data[k] = cents(data[k]) if data[k] not in ('', None) else None
        for k in ('evidence_verified', 'item_checked', 'is_demo'):
            if k in data:
                data[k] = truth(data[k])
        for k in ('source_trust', 'holding_days'):
            if k in data:
                data[k] = int(data[k]) if data[k] not in ('',None) else (30 if k=='source_trust' else None)
        try:
            obj = cls(**data)
        except TypeError as e:
            raise ValueError('至少填写 title/platform/url/asking_price') from e
        obj.validate()
        return obj

    def validate(self):
        numeric=set(MONEY_FIELDS) | {'source_trust','holding_days'}
        booleans={'evidence_verified','item_checked','is_demo'}
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name not in numeric|booleans and not isinstance(v,str):
                raise ValueError(f'{f.name} 必须为文本')
            if isinstance(v, str) and len(v) > 50000:
                raise ValueError(f'{f.name} 字段过长')
        if not self.title.strip() or not self.platform.strip() or self.asking_price is None or self.asking_price <= 0:
            raise ValueError('标题、平台和大于零的挂牌价为必填项')
        if not all(isinstance(getattr(self, k), bool) for k in booleans):
            raise ValueError('核验及数据集标志必须为布尔值')
        self.transaction_id = self.transaction_id.strip()
        for k in MONEY_FIELDS:
            v = getattr(self,k)
            if v is not None and (not isinstance(v,int) or isinstance(v,bool) or v < 0 or v > 10**10):
                raise ValueError('金额内部格式错误')
        self.url = safe_url(self.url)
        self.source_page = safe_url(self.source_page)
        source_id = source_listing_id(self.platform, self.url)
        if self.external_id and source_id and source_id != self.external_id:
            raise ValueError(self.platform+'原链接与填写的商品 ID 不一致')
        if self.is_disposal and (self.sold_price is not None or self.evidence_verified or self.transaction_id):
            raise ValueError('处置项目公示不得充当单件成交证据')
        if self.platform == PROJECT_PLATFORM or self.project_price is not None or self.project_unit:
            if (self.platform != PROJECT_PLATFORM or not source_id or self.external_id != source_id
                    or not self.project_price or not re.fullmatch(r'元(?:/(?:[1-9]\d{0,5})?(?:个|台|套|批|件|项|辆|组))?',self.project_unit)):
                raise ValueError('e交易项目须有原项目链接、对应编号、正数的公示成交价及原始单位')
            if self.state != '已售' or self.price_kind != '历史挂牌' or self.sold_at:
                raise ValueError('项目公示只作已售历史记录，不能变成在售商品或单件核验成交')
        if self.price_kind not in ('挂牌价','挂牌快照','历史挂牌','未知性质','观察时间未知'):
            raise ValueError('价格性质无效')
        for link in self.image_urls.splitlines():
            if link.strip():safe_url(link.strip())
        from .image_quality import screen_listing
        screen_listing(self)
        self.collected_at = self.collected_at or now()
        if self.page_observed_at:
            explicit_time(self.page_observed_at)
        for k in ('published_at','collected_at','sold_at','imported_at'):
            v = getattr(self,k)
            if v and date(v) > datetime.now(timezone.utc):
                raise ValueError(f'{k} 不能在未来')
        if self.file_saved_at:date(self.file_saved_at)
        if self.state not in ('在售','已售','未知','下架'):
            raise ValueError('状态需为 在售/已售/未知/下架')
        if not 0 <= self.source_trust <= 100:
            raise ValueError('来源可信度应为 0–100')
        if self.holding_days is not None and not 0 <= self.holding_days <= 3650:
            raise ValueError('持有天数无效')
        if self.sold_price is not None and not (self.sold_price > 0 and self.state == '已售' and self.sold_at and self.evidence.strip()
                  and self.evidence_verified and self.evidence_kind in ('订单凭证','收款凭证','官方逐笔成交')
                  and self.verifier.strip() and self.transaction_id):
            raise ValueError('成交价须为正数并附已售状态、成交时间、凭证、核验人、交易标识及人工核验确认；仅售出标签不算成交证据')

    @property
    def key(self):
        identity = self.external_id or canonical_url(self.url)
        if not identity:
            identity = '|'.join([self.title,self.description,self.region,self.seller_id])
        return hashlib.sha256((self.platform+'|'+identity).encode()).hexdigest()

    @property
    def identity_key(self):
        """A comparison identity independent of an older URL-based storage key."""
        ident = self.external_id or source_listing_id(self.platform, self.url)
        return hashlib.sha256((self.platform+'|'+ident).encode()).hexdigest() if ident else self.key

    @property
    def group(self):
        if self.is_disposal:
            return ''
        fields = (self.brand,self.model,self.variant,self.condition,self.completeness)
        parts = [norm(p) for p in fields]
        if any(not p or p in ('未知','不详','版本未明','未确认','待确认','未核验','不明','unknown','na') for p in parts):
            return ''
        # Escape field delimiters before joining so that e.g. A|B / C cannot
        # accidentally match A / B|C. group_index() can recover the old index.
        return '|'.join(spec_key(p).replace('%','%25').replace('|','%7C') for p in fields)

    @property
    def is_disposal(self):
        return (self.platform == PROJECT_PLATFORM or self.project_price is not None
                or (bool(self.url) and urlsplit(self.url).hostname in ('www.ejy365.com','ejy365.com')))

    def payload(self):
        d=asdict(self)
        if self.project_price is None and not self.project_unit:
            d.pop('project_price')
            d.pop('project_unit')
        return d

    def export(self):
        d = self.payload()
        for k in MONEY_FIELDS:
            if k in d:
                d[k] = yuan(d[k]) if d[k] is not None else ''
        return d
