"""User-owned CSV/JSON only. No cookies, scraping, macros or external execution."""
from dataclasses import fields
from pathlib import Path
import csv
import hashlib
import io
import json
from .model import Listing

MAX_BYTES=50*1024*1024
MAX_ROWS=50000


def parse_text(text,kind='json'):
    if len(text.encode('utf-8'))>MAX_BYTES:
        raise ValueError('文件超过50MB，请拆分导入')
    if kind=='csv':
        reader=csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
        rows=[]
        for row in reader:
            rows.append(row)
            if len(rows)>MAX_ROWS:
                raise ValueError('超过50000条导入上限')
    else:
        obj=json.loads(text)
        if isinstance(obj,dict):
            rows=obj.get('listings',[obj] if 'title' in obj or '标题' in obj else None)
        else:
            rows=obj
        if not isinstance(rows,list):
            raise ValueError('JSON应为商品对象数组或含listings数组的对象')
    if len(rows)>MAX_ROWS:
        raise ValueError('超过50000条导入上限')
    output=[];errors=[]
    for i,row in enumerate(rows,2 if kind=='csv' else 1):
        try:
            if not isinstance(row,dict):
                raise ValueError('每条商品应为对象')
            row = dict(row)
            if not (row.get('state') or row.get('状态')):
                row.pop('状态', None)
                row['state'] = '未知'
            if not (row.get('page_observed_at') or row.get('collected_at')):
                row['price_kind'] = '历史挂牌' if (row.get('state') or row.get('状态')) in ('已售', '下架') else '观察时间未知'
            if not row.get('source_method'):
                row['source_method'] = '用户主动' + kind.upper() + '导入'
            output.append(Listing.from_dict(row))
        except (ValueError,TypeError) as e:
            errors.append(f'第{i}行：{e}')
    if errors:
        raise ValueError('本批未导入（先修正格式再重试）：\n'+'\n'.join(errors[:12]))
    return output


def read_file(path):
    p=Path(path)
    if p.suffix.lower() not in ('.json','.csv'):
        raise ValueError('仅接受.csv或.json文件')
    if p.stat().st_size>MAX_BYTES:
        raise ValueError('文件超过50MB')
    raw=p.read_bytes()
    try:
        text=raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text=raw.decode('gb18030')
    items=parse_text(text,p.suffix.lower()[1:])
    for item in items:
        if item.source_method=='用户手动录入':item.source_method='用户主动'+p.suffix.lower()[1:].upper()+'导入'
    return items


def import_items(store,items,*,mode='observation',actor='',reason=''):
    counts={'new':0,'changed':0,'unchanged':0}
    # All-or-nothing, including transaction-identity conflicts.
    with store.transaction():
        for item in items:
            counts[store.upsert(item,commit=False,mode=mode,actor=actor,reason=reason)]+=1
    return counts


def import_file(store,path):
    return import_items(store,read_file(path))


def export_file(store,path):
    p=Path(path)
    rows=[i.export() for i in store.listings()]
    if p.suffix.lower()=='.csv':
        with p.open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=[field.name for field in fields(Listing)])
            writer.writeheader()
            for row in rows:
                # Spreadsheet formula injection defense. JSON retains original exact text.
                safe={k: ("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@','\t','\r')) else v)
                      for k,v in row.items()}
                writer.writerow(safe)
    else:
        p.write_text(json.dumps({'format':'SecondhandRadarPro/1','dataset':'demo' if store.demo else 'real',
                                 'listings':rows},ensure_ascii=False,indent=2),encoding='utf-8')


def file_digest(path):
    p=Path(path)
    if p.stat().st_size>MAX_BYTES:
        raise ValueError('文件超过50MB')
    return hashlib.sha256(p.read_bytes()).hexdigest()
