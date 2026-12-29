"""Single, expressly authorized official search. No web sessions or persistent credentials."""
from decimal import Decimal
import hashlib
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit,parse_qsl,unquote
from urllib.request import build_opener, HTTPRedirectHandler, Request

from . import __version__
from .browser_import import BrowserBatch, clean, identity
from .model import Listing, cents, explicit_time, now, safe_url, yuan, zhuanzhuan_id

ENDPOINT = 'https://mcp.zhuanzhuan.com/zai/zai-transfer'
PROTOCOL = '2025-03-26'
LIMIT = 4 * 1024 * 1024
AUTH_ERROR = '转转授权不可用或权限不足。已停止，请通过官方渠道核对授权。'
FORMAT_ERROR = '转转响应未包含可核对的人民币商品卡。未猜测金额、链接或字段格式。'
SECRET_KEYS = re.compile(r'token|cookie|signature|authorization|access[-_]?key|bearer|session|credential',re.I)


class SearchError(ValueError):
    """Only local, fixed messages can reach the job queue."""


def _decode(data):
    def unique(fields):
        output=dict(fields)
        if len(output)!=len(fields):raise SearchError(FORMAT_ERROR)
        return output
    def invalid(_):
        raise SearchError(FORMAT_ERROR)
    return json.loads(data,parse_float=Decimal,object_pairs_hook=unique,parse_constant=invalid)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def _public_link(value):
    if not isinstance(value,str) or len(value)>1500:
        raise ValueError
    value=safe_url(value)
    p=urlsplit(value)
    if p.fragment or not zhuanzhuan_id(value) or SECRET_KEYS.search(unquote(value)):
        raise ValueError
    params=parse_qsl(p.query,keep_blank_values=True,max_num_fields=15)
    if any(k not in ('id','infoId','itemId','goodsId','productId') for k,v in params):
        raise ValueError
    return value


def _price(obj):
    currencies={str(obj[key]).strip().upper() for key in ('currency','currencyCode') if key in obj}
    if not currencies.issubset({'RMB','CNY','人民币','元'}):
        raise ValueError
    unit=str(obj.get('priceUnit','')).strip().lower()
    if unit not in ('','元','yuan','cny','分','fen','cent','cents'):raise ValueError
    fen=unit in ('分','fen','cent','cents')
    amounts=set()
    for name in ('priceYuan','salePriceYuan','priceCent','priceCents','priceFen','priceText',
                 'displayPrice','price','salePrice'):
        if name not in obj:continue
        value=str(obj[name]).strip()
        if name in ('priceCent','priceCents','priceFen') or fen:
            if name.endswith('Yuan') or (unit and not fen):raise ValueError
            if not re.fullmatch('[0-9]{1,11}',value):raise ValueError
            amount=int(value)
        else:
            m=re.fullmatch(r'(¥|￥|CNY)?\s*((?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|0|[1-9][0-9]*)(?:\.[0-9]{1,2})?)\s*(元)?',value)
            if not m:raise ValueError
            if not (name.endswith('Yuan') or m[1] or m[3] or unit):
                # Even a CNY-denominated integer can represent fen. Require a unit.
                raise ValueError
            amount=cents(m[2])
        if not 0<amount<=10**10:raise ValueError
        amounts.add(amount)
    if len(amounts)!=1:raise ValueError
    return amounts.pop()


def _card(obj,observed,sha):
    if not isinstance(obj,dict):raise ValueError
    title=obj.get('title') or obj.get('infoTitle') or obj.get('productName')
    if not isinstance(title,str) or not 1<=len(title.strip())<=300 or SECRET_KEYS.search(title):
        raise ValueError
    if re.search(r'已售|已出(?:售|掉)|已下架|求购|回收估价|成交均价|市场均价|https?://|<[^>]+>',title):
        raise ValueError
    if obj.get('isSold') or obj.get('sold') or str(obj.get('status','')).upper() in (
            '已售','下架','已下架','SOLD','OFFLINE','SOLD_OUT','SOLDOUT','OUT_OF_STOCK','REMOVED'):
        raise ValueError
    links={_public_link(obj[k]) for k in ('url','detailUrl','infoUrl','productUrl','itemUrl') if obj.get(k)}
    if len(links)!=1:raise ValueError
    link=links.pop()
    ident=zhuanzhuan_id(link)
    if any(str(obj[k])!=ident for k in ('infoId','goodsId','productId','itemId') if obj.get(k) is not None):
        raise ValueError
    amount=_price(obj)
    pub=obj.get('publishedAt') or obj.get('publishTime') or ''
    if pub:
        try:
            if explicit_time(pub)>explicit_time(observed):pub=''
        except (ValueError,TypeError):pub=''
    image=obj.get('imageUrl') or obj.get('picUrl') or ''
    if not (isinstance(image,str) and len(image)<1800 and image.startswith('https://')
            and not SECRET_KEYS.search(unquote(image)) and not urlsplit(image).query
            and not urlsplit(image).fragment
            and (urlsplit(image).hostname or '').endswith(('.zhuanstatic.com','.zhuanzhuan.com'))):
        image=''
    brand,model,variant=identity(title)
    return Listing.from_dict(dict(platform='转转',title=clean(title),url=link,external_id=ident,
        asking_price=yuan(amount),asking_evidence='官方授权搜索商品卡，按明确单位折合人民币 '+yuan(amount)+' 元',
        brand=brand,model=model,variant=variant,price_kind='挂牌快照',state='未知',
        page_observed_at=observed,observation_time_basis='官方接口响应时间',published_at=pub,
        collected_at=observed,capture_hash=sha,source_page=ENDPOINT,source_method='转转官方授权单次搜索',
        image_urls=image,raw_image_urls=image,notes='仅保留可核对原链接的标价。库存、成交及实物状况未核实。'))


def _rows(value,depth=0):
    if depth>4:return []
    if isinstance(value,list):return value
    if not isinstance(value,dict):return []
    groups=[value[k] for k in ('items','list','goodsList','cards','products','productList','infoList','data') if k in value]
    if len(groups)>1:raise SearchError(FORMAT_ERROR)
    if not groups:return [value] if any(k in value for k in ('title','infoTitle','productName')) else []
    return _rows(groups[0],depth+1)


def parse_result(result,observed,sha):
    """Conservative compatibility parser. No claim of a published output schema."""
    explicit_time(observed)
    if not isinstance(result,dict) or result.get('isError'):raise SearchError(FORMAT_ERROR)
    payload=result.get('structuredContent')
    if payload is not None:
        rows=_rows(payload)
    else:
        rows=[]
        for block in result.get('content',[]):
            if not isinstance(block,dict) or block.get('type')!='text':continue
            try:obj=_decode(block.get('text',''))
            except SearchError:raise
            except (TypeError,ValueError):continue
            rows.extend(_rows(obj))
    if not 1<=len(rows)<=200:raise SearchError(FORMAT_ERROR)
    items={}
    for row in rows:
        try:card=_card(row,observed,sha)
        except (ValueError,TypeError,OverflowError):continue
        previous=items.get(card.key)
        if previous and (previous.asking_price,previous.title)!=(card.asking_price,card.title):
            raise SearchError('转转同一商品出现冲突报价，整批未写入。')
        items[card.key]=card
    if not items:raise SearchError(FORMAT_ERROR)
    return BrowserBatch(list(items.values()),[f'仅本次官方搜索。收到 {len(rows)} 张候选卡，保留 {len(items)} 条，其余不完整或重复。',
                       '结果仅作挂牌观察，需打开原链接确认在售。'],ENDPOINT,observed,sha)


def _json_response(raw,mime,rpc_id):
    if mime=='application/json':
        obj=_decode(raw)
    elif mime=='text/event-stream':
        matches=[]
        blocks=raw.decode('utf-8-sig').replace('\r\n','\n').split('\n\n')
        for block in blocks:
            s='\n'.join(line[5:].lstrip() for line in block.splitlines() if line.startswith('data:'))
            if not s or s=='[DONE]':continue
            message=_decode(s)
            if isinstance(message,dict) and message.get('id')==rpc_id:matches.append(message)
        if len(matches)!=1:raise SearchError(FORMAT_ERROR)
        obj=matches[0]
    else:
        raise SearchError(FORMAT_ERROR)
    if not isinstance(obj,dict) or obj.get('jsonrpc')!='2.0' or type(obj.get('id'))!=int or obj['id']!=rpc_id:
        raise SearchError(FORMAT_ERROR)
    if 'error' in obj:
        err=obj['error']
        if isinstance(err,dict) and err.get('code') in (-31999,401,403):
            raise SearchError(AUTH_ERROR)
        raise SearchError('转转服务拒绝本次调用，未导入，未重试。')
    if not isinstance(obj.get('result'),dict):raise SearchError(FORMAT_ERROR)
    return obj['result']


def _read_response(resp,mime,rpc_id):
    if mime!='text/event-stream' or rpc_id is None:
        return resp.read(LIMIT+1)
    # Some MCP endpoints leave SSE open after a complete JSON-RPC response.
    # Stop at the matching event, not at an eventual socket timeout.
    end=time.monotonic()+25
    raw=bytearray()
    block=[]
    while len(raw)<=LIMIT and time.monotonic()<end:
        line=resp.readline(LIMIT+1-len(raw))
        if not line:break
        raw.extend(line)
        if line.strip():
            if line.startswith(b'data:'):block.append(line[5:].strip())
            continue
        if block:
            data=b'\n'.join(block)
            if data==b'[DONE]':break
            message=_decode(data)
            if isinstance(message,dict) and message.get('id')==rpc_id:break
            block.clear()
    return bytes(raw)


def _no_secrets(value,*sensitive):
    text=json.dumps(value,ensure_ascii=False,default=str)
    for _ in range(3):
        if any(s and s in text for s in sensitive):
            raise SearchError('服务响应包含不应保存的敏感内容，未导入。')
        decoded=unquote(text)
        if decoded==text:break
        text=decoded


def _post(opener,token,payload,session):
    headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream',
             'MCP-Protocol-Version':PROTOCOL}
    if session:headers['Mcp-Session-Id']=session
    req=Request(ENDPOINT,data=json.dumps(payload,ensure_ascii=False).encode(),headers=headers,method='POST')
    req.add_unredirected_header('Authorization','Bearer '+token)
    try:
        resp=opener.open(req,timeout=15)
    except HTTPError as err:
        err.close()
        raise _status(err.code) from None
    with resp:
        if resp.status not in (200,202,204):raise _status(resp.status)
        if resp.geturl()!=ENDPOINT:raise SearchError('转转服务地址发生变化，已停止。')
        handle=resp.headers.get('Mcp-Session-Id',session)
        if handle and (len(handle)>512 or not re.fullmatch(r'[\x21-\x7e]+',handle)):
            raise SearchError(FORMAT_ERROR)
        mime=resp.headers.get('Content-Type','').split(';',1)[0].strip().lower()
        raw=_read_response(resp,mime,payload.get('id'))
        if len(raw)>LIMIT:raise SearchError('转转响应过大，未导入。')
        if 'id' not in payload:
            if raw.strip():raise SearchError(FORMAT_ERROR)
            return None,None,handle
        result=_json_response(raw,mime,payload['id'])
        _no_secrets(result,token,session,handle)
        return result,hashlib.sha256(raw).hexdigest(),handle


def _status(code):
    if code in (401,403):return SearchError(f'HTTP {code}。'+AUTH_ERROR)
    if code==429:return SearchError('转转服务限流，已停止，不自动重试。')
    if 300<=code<400:return SearchError('转转接口返回重定向，已停止，未向其他地址发送凭据。')
    return SearchError('转转接口请求未成功，本地数据不变。')


def search_once(keyword,token,*,opener=None):
    """Initialize once and send exactly one search. No login or automatic retry."""
    if not isinstance(keyword,str) or not (1<=len(keyword.strip())<=80) or any(ord(c)<32 for c in keyword):
        raise SearchError('请填写 1–80 字的单次查询关键词。')
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9._~+/-]{8,4096}={0,2}',token):
        raise SearchError('缺少有效格式的官方授权。请只在本机输入平台颁发的 Bearer 值，不含前缀。')
    if token in keyword:raise SearchError('请勿将授权值填入关键词。')
    try:
        client=opener or build_opener(_NoRedirect())
        init,_,session=_post(client,token,{'jsonrpc':'2.0','id':1,'method':'initialize',
            'params':{'protocolVersion':PROTOCOL,'capabilities':{},
                      'clientInfo':{'name':'SecondhandRadarPro','version':__version__}}},'')
        if (init.get('protocolVersion')!=PROTOCOL or
                init.get('serverInfo',{}).get('name')!='zai-transfer-mcp'):
            raise SearchError('转转官方服务或协议版本与预期不符，未继续搜索。')
        _,_,current=_post(client,token,{'jsonrpc':'2.0','method':'notifications/initialized'},session)
        result,sha,last=_post(client,token,{'jsonrpc':'2.0','id':2,'method':'tools/call',
            'params':{'name':'search','arguments':{'keyword':keyword.strip(),'priceOrder':0}}},current)
        batch=parse_result(result,now(),sha)
        # Check again after decoding nested JSON in text content.
        _no_secrets([item.payload() for item in batch.items],token,session,current,last)
        return batch
    except SearchError:raise
    except Exception:
        # Do not surface response bodies, request headers, URL parameters or tracebacks.
        raise SearchError('转转网络或响应解析失败，已停止。本地数据未修改。') from None
