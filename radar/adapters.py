"""Small read-only adapter contract; no hidden marketplace fetch implementation."""
from typing import Protocol
from urllib.request import Request,urlopen
from urllib.error import URLError,HTTPError
import json
from .imports import read_file


class Source(Protocol):
    name: str
    mode: str
    def fetch(self): ...


class LocalFileSource:
    name='用户主动提供的本地文件'
    mode='manual-file'
    def __init__(self,path):self.path=path
    def fetch(self):return read_file(self.path)


def probe_zhuanzhuan_discovery(opener=urlopen):
    """Explicit developer diagnostic, not automatic polling or product access."""
    payload={'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}}
    req=Request('https://mcp.zhuanzhuan.com/zai/zai-transfer',data=json.dumps(payload).encode(),
       headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'},method='POST')
    try:
        with opener(req,timeout=15) as response:
            raw=response.read(1024*1024)
        data=json.loads(raw)
        if 'error' in data:return {'state':'unavailable','message':'官方接口返回错误；未获取商品'}
        return {'state':'discovery-only','tools':[t['name'] for t in data.get('result',{}).get('tools',[])],
                'message':'工具发现成功不等于商品搜索已授权；没有获取商品'}
    except (URLError,OSError,ValueError,KeyError) as e:
        return {'state':'unavailable','message':'接口不可用/网络异常；保留离线数据。'+type(e).__name__}
