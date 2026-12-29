"""Offline checks of synthetic project lots and quotes. No external requests."""
import argparse
from collections import Counter
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from radar import __version__
from radar.smoke_fixtures import corpus
from radar.browser_import import read_saved_page
from radar.build_smoke import load_corpus,require,verify_public_projects
from radar.db import Store
from radar.engine import analyse,prepare_asking_index
from radar.image_quality import image_counts
from radar.imports import import_items,read_file,export_file
from radar.model import now
from radar.project_results import SOURCE
from radar.runtime import runtime_info


def literal(label,text):
    match=re.fullmatch(label+r'： ([0-9.,]+) (元\S*)',text)
    require(match,'缺少独立数字和单位')
    return int(Decimal(match[1].replace(',',''))*100),match[2]


def replay():
    with corpus() as examples:
        return _replay(examples)


def _replay(examples):
    folder=examples/'lots'
    meta=json.loads((folder/'sources.json').read_text(encoding='utf-8'))
    sample=meta['sample']
    require(sample['url']==SOURCE and meta['synthetic_only'], '仅允许合成回放')
    checked=verify_public_projects(examples)
    excerpt=read_saved_page(folder/meta['excerpt'],observation_confirmed=False)
    report={'version':__version__,'checked_utc':now(),**runtime_info(),'synthetic_only':True,
            'scope':'模拟项目及报价回放，不证明线上结果或真实交易。','excerpt_sha256':excerpt.sha256,
            'input_cards':len(meta['records']),'projects':checked,'images':image_counts(excerpt.items),
            'omissions':[{k:r[k] for k in ('url','asking_text','reported_text','reason')}
                         for r in meta['records'] if not r['included']]}
    by_id={r['external_id']:r for r in meta['records'] if r['included']}
    checked_rows=[]
    for i in excerpt.items:
        rec=by_id[i.external_id]
        require(literal('成交价',rec['reported_text'])==(i.project_price,i.project_unit) and
                literal('挂牌价',rec['asking_text'])==(i.asking_price,i.project_unit),'原文金额或计价单位错误')
        checked_rows.append(dict(url=i.url,title=i.title,asking_price_cents=i.asking_price,
            project_price_cents=i.project_price,unit=i.project_unit,detail_status='未联网',
            published_at=i.published_at,sold_at=i.sold_at,sold_price_cents=i.sold_price))
    report['checked_rows']=checked_rows
    legacy,feed,details=load_corpus(examples)
    saved=read_file(folder/'projects.json')
    with tempfile.TemporaryDirectory(prefix='二手项目 联合检查_') as tmp:
        path=Path(tmp)/'观察.sqlite3'
        db=Store(path)
        try:
            report['imports']=[import_items(db,part) for part in (legacy,feed,details,excerpt.items,saved)]
            repeated=import_items(db,legacy+details+excerpt.items)
            require(repeated=={'new':0,'changed':0,'unchanged':88},'重复写入')
            report['repeat']=repeated
            first=saved[0]
            try:
                import_items(db,[replace(first,project_price=first.project_price+1)])
            except ValueError:
                require(db.get_listing(first.key).project_price==first.project_price,'冲突未回滚')
                report['conflicting_price_rejected']=True
            else:
                raise AssertionError('冲突公示金额错误覆盖')
        finally:
            db.close()
        db=Store(path)
        try:
            rows=db.listings()
            require(len(rows)==len({i.url for i in rows})==88,'联合库商品或项目重复')
            idx=prepare_asking_index(rows)
            outputs=[analyse(i,db,asking_rows=idx) for i in rows]
            require(not db.active_sample_count() and all(i.sold_price is None for i in rows) and
                    all(r['profit'] is None for r in outputs),'错误产生成交或利润')
            require(all(not i.group and r['asking_comparison'] is None for i,r in zip(rows,outputs)
                        if i.is_disposal),'处置类记录进入可比组')
            report['combined_database']=dict(rows=len(rows),distinct_urls=len({i.url for i in rows}),
                    platforms=dict(Counter(i.platform for i in rows)),decisions=dict(Counter(
                    r['decision_status'] for r in outputs)),verified_unit_sales=db.active_sample_count(),
                    profit_outputs=sum(r['profit'] is not None for r in outputs),
                    integrity=db.conn.execute('PRAGMA integrity_check').fetchone()[0],
                    fk_errors=len(db.conn.execute('PRAGMA foreign_key_check').fetchall()))
            require(report['combined_database']['integrity']=='ok' and
                    report['combined_database']['fk_errors']==0,'SQLite 检查失败')
            report['exports']={}
            for ext in ('.json','.csv'):
                dest=Path(tmp)/('历史与观察'+ext)
                export_file(db,dest)
                reloaded=read_file(dest)
                def amounts(entries):
                    return {i.url:(i.asking_price,i.project_price,i.project_unit,i.sold_price) for i in entries}
                require(amounts(reloaded)==amounts(rows),'导入导出金额或单位不一致')
                report['exports'][ext]=len(reloaded)
        finally:
            db.close()
    report['status']='PASSED'
    return report


if __name__=='__main__':
    from radar.console import configure_output
    configure_output()
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'reports/replay/project_results.json')
    args=parser.parse_args()
    result=replay()
    args.output.parent.mkdir(exist_ok=True,parents=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(result['status'],result['projects'],result['combined_database'])
