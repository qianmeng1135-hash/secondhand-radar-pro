"""Fallback for user-saved, rendered Product / Offer microdata. No script or JSON state."""
import re
from urllib.parse import urlsplit,urljoin
from .browser_import import Node,clean,identity,attach_images
from .model import Listing,goofish_id,zhuanzhuan_id,cents,explicit_time,yuan


def _type(node,name):
    return node.attrs.get('itemtype','').rstrip('/') in ('http://schema.org/'+name,'https://schema.org/'+name)


def _marked(scope,key):
    return [node for node in scope.all() if key in node.attrs.get('itemprop','').split()]


def _value(scope,key,*,visible=False,optional=False):
    vals=set()
    for node in _marked(scope,key):
        if visible and node.tag in ('link','meta'):continue
        text=clean(node.text())
        value=text if visible else (node.attrs.get('content') or node.attrs.get('datetime') or
                node.attrs.get('href') or text)
        if value:vals.add(value.strip())
    if not vals and optional:return ''
    if len(vals)!=1:raise ValueError('公开属性缺失或冲突')
    return vals.pop()


def _link(value,site):
    from .zhuanzhuan import _public_link
    if site=='闲鱼':
        p=urlsplit(value)
        ident=goofish_id(value)
        if not ident or p.scheme!='https' or p.port is not None:raise ValueError
        return 'https://www.goofish.com/item?id='+ident,ident
    url=_public_link(value)
    return url,zhuanzhuan_id(url)


def _one(product,source,site,observed,imported,digest,assets):
    offers=[n for n in product.all() if _type(n,'Offer')]
    if len(offers)!=1 or any(_type(n,'AggregateOffer') for n in product.all()):
        raise ValueError
    offer=offers[0]
    title=_value(product,'name',visible=True)
    if not 2<=len(title)<=300 or re.search(r'登录|验证后|验证码|请输入密码|求购',title):
        raise ValueError
    hrefs={n.attrs['href'] for n in _marked(product,'url') if n.attrs.get('href')}
    if not hrefs:raise ValueError
    links={_link(urljoin(source,v),site) for v in hrefs}
    if len(links)!=1:raise ValueError
    url,ident=links.pop()
    # A saved detail page must not be relabelled with a recommendation's ID.
    current=(goofish_id if site=='闲鱼' else zhuanzhuan_id)(source)
    if current and current!=ident:raise ValueError
    codes={v.strip().upper() for n in _marked(offer,'priceCurrency')
           for v in (n.attrs.get('content',''),clean(n.text())) if v.strip()}
    if not codes or not codes.issubset({'CNY','RMB'}):raise ValueError
    nodes=_marked(offer,'price')
    if not nodes or len(nodes)>4:raise ValueError
    prices=set()
    visible=False
    for node in nodes:
        for v in (clean(node.text()),node.attrs.get('content','').strip()):
            if not v:continue
            m=re.fullmatch(r'(?:¥|￥|CNY)?\s*((?:[1-9]\d{0,2}(?:,\d{3})+|0|[1-9]\d*)(?:\.\d{1,2})?)\s*元?',v)
            if not m:raise ValueError
            prices.add(cents(m[1]))
        if clean(node.text()) and node.tag not in ('meta','link'):visible=True
    if not visible or len(prices)!=1 or not min(prices):raise ValueError
    price=prices.pop()
    available=_value(offer,'availability',optional=True).split('/')[-1].lower()
    if available in ('soldout','outofstock','discontinued') or re.search('已售|已下架|已卖出',title):
        state='下架'
    else:state='未知'
    stamp=_value(product,'datePublished',optional=True)
    if stamp:
        try:
            posted=explicit_time(stamp)
            if observed and posted>explicit_time(observed):stamp=''
        except ValueError:stamp=''
    brand,model,variant=identity(title)
    p=urlsplit(source)
    record=Listing.from_dict(dict(title=title,platform=site,url=url,external_id=ident,
        asking_price=yuan(price),asking_evidence='Product / Offer：CNY '+yuan(price),
        brand=brand,model=model,variant=variant,source_method='浏览器辅助导入：公开商品属性',
        source_page=site_source(p),capture_hash=digest,state=state,source_trust=20,
        price_kind='历史挂牌' if state=='下架' else '挂牌快照' if observed else '观察时间未知',
        published_at=stamp,collected_at=observed or imported,page_observed_at=observed,
        notes='页面公开商品属性，未确认在售或成交。不读取账号、脚本或网页内部状态。'))
    imgs=[Node('img',{**n.attrs,'class':'embedded_image'}) for n in _marked(product,'image') if n.tag=='img']
    attach_images(record,Node('div',children=imgs),assets)
    return record


def site_source(p):
    # Do not persist search parameters, tracking fragments or session material.
    return 'https://'+p.hostname+'/'


def parse_products(root,source,observed,imported,digest,assets):
    p=urlsplit(source)
    domains={'www.goofish.com':'闲鱼','goofish.com':'闲鱼','www.zhuanzhuan.com':'转转',
             'm.zhuanzhuan.com':'转转','zhuanzhuan.com':'转转'}
    if p.scheme!='https' or p.netloc.lower() not in domains:return [],[]
    products=[n for n in root.all() if _type(n,'Product')]
    if len(products)>500:raise ValueError('单页商品块太多，请缩小浏览器选择范围')
    items={}
    for block in products:
        if any(n is not block and _type(n,'Product') for n in block.all()):continue
        try:item=_one(block,source,domains[p.netloc.lower()],observed,imported,digest,assets)
        except (ValueError,TypeError):continue
        old=items.get(item.key)
        if old and (old.asking_price!=item.asking_price or old.title!=item.title):
            raise ValueError('同一链接有多个不一致的公开商品报价，整页未导入')
        items[item.key]=item
    return list(items.values()),([f'可见 Product / Offer 商品块 {len(products)} 个，保留 {len(items)} 条。'] if products else [])
