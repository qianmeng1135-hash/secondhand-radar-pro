"""Offline MCP protocol test helper. Caller must inject a simulated transport."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from radar import __version__

URL = 'https://mcp.zhuanzhuan.com/zai/zai-transfer'
PROTOCOL = '2025-03-26'
HEADERS = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
           'MCP-Protocol-Version': PROTOCOL}
CALLS = [
    ('initialize', {'protocolVersion': PROTOCOL, 'capabilities': {},
                    'clientInfo': {'name': 'SecondhandRadarPro', 'version': __version__}}),
    ('tools/list', {}),
    ('tools/call', {'name': 'search', 'arguments': {'keyword': '罗技 G304', 'priceRange': '0_200', 'priceOrder': 0}}),
]


def probe(opener):
    records = []
    for number, (method, params) in enumerate(CALLS, 1):
        payload = {'jsonrpc': '2.0', 'id': number, 'method': method, 'params': params}
        raw_request = json.dumps(payload, ensure_ascii=False).encode()
        request = Request(URL, data=raw_request, headers=HEADERS, method='POST')
        record = {'at_utc': datetime.now(timezone.utc).isoformat(), 'url': URL,
                  'method': 'POST', 'request_headers': HEADERS, 'request_body': payload,
                  'authentication': '未携带 Authorization、Cookie 或其他凭据，不重试'}
        records.append(record)
        try:
            try:
                response = opener(request, timeout=20)
            except HTTPError as error:
                response = error
            with response:
                data = response.read(1024*1024+1)
                record.update(status=response.status, content_type=response.headers.get('Content-Type'),
                              server_date=response.headers.get('Date'), size=len(data),
                              sha256=hashlib.sha256(data).hexdigest())
            if len(data) > 1024*1024:
                record['error'] = '响应超出诊断上限'
                break
            body = data.decode('utf-8', 'replace')
            # Keep only server/tool metadata and error messages. Do not publish a product response.
            if 'text/event-stream' in (record['content_type'] or ''):
                body = next((line[5:].strip() for line in body.splitlines() if line.startswith('data:')), '')
            result = json.loads(body)
            if 'error' in result:
                record['error'] = result['error']
                break
            if not 200 <= response.status < 300 or 'result' not in result:
                record['error'] = '响应不是有效的成功结果'
                break
            if method == 'tools/list':
                tools = result['result'].get('tools', [])
                record['tool_names'] = [tool['name'] for tool in tools]
                record['search_schema'] = next((tool['inputSchema'] for tool in tools if tool['name']=='search'), None)
                if not record['search_schema']:
                    break
            elif method == 'initialize':
                record['server_info'] = result['result'].get('serverInfo')
                record['protocol_version'] = result['result'].get('protocolVersion')
            else:
                record['isError'] = result['result'].get('isError', False)
                record['note'] = '搜索响应未作为本地商品或成交凭证导入'
        except (OSError, ValueError, KeyError, TypeError) as exc:
            record['error'] = type(exc).__name__ + ': ' + str(exc)[:250]
            break
    return records
