"""Exercise synthetic quotations offline in a temporary database."""
import argparse
from collections import Counter
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from radar import __version__
from radar.smoke_fixtures import corpus
from radar.build_smoke import load_corpus,require
from radar.db import Store
from radar.engine import analyse,prepare_asking_index,profit,risks
from radar.image_quality import image_counts,verified_count,screen_image_urls
from radar.imports import import_items
from radar.model import observation_time,yuan
from radar.runtime import runtime_info


def safe_field(value):
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@','\t','\r')):
        return "'"+value
    return value


def export_table(path,records):
    labels={'platform':'来源平台','id':'商品或主题ID','title':'原始标题','url':'测试链接（禁止访问）','asking_yuan':'挂牌价（元）',
            'literal':'报价原文','price_kind':'价格性质','state':'记录状态','sold_yuan':'核验成交价（元）',
            'brand':'品牌','model':'型号线索','variant':'版本或配置线索','published_at':'发布时间',
            'observed_at':'网页观察时间','basis':'观察依据','saved_at':'文件mtime','imported_at':'测试入库时间',
            'decision':'研究状态','pending':'待办','risk':'风险命中','outlier':'同型挂牌偏离','market_profit':'市场利润',
            'raw_images':'原始URL数','candidate_images':'候选URL数','local_images':'本次离线解码张数',
            'image_audit':'独立首图检查','sha256':'导入文件SHA256','source_page':'来源页','image_url':'首个候选图片URL'}
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(labels.values())
        for row in records:
            writer.writerow([safe_field(row[field]) for field in labels])


def stats(seq,key):
    return dict(Counter(item[key] for item in seq))


def replay(output):
    with corpus() as examples:
        return _replay(output, examples)


def _replay(output, examples):
    output.mkdir(parents=True,exist_ok=True)
    original,feed,details=load_corpus(examples)
    result={'version':__version__,'checked_utc':datetime.now(timezone.utc).isoformat(),**runtime_info(),
        'synthetic_data_only':True, 'scope':'全部为离线合成输入。未访问平台，不提供市场证据。yuan 为元，cents 为分。',
        'inputs':{'goofish_pages':2,'old_distinct':len(original),'public_details':len(details),
                  'feed_also_in_details':len(feed)},'old_images':image_counts(original),
        'public_images':image_counts(details)}
    with tempfile.TemporaryDirectory(prefix='来源复测_') as temp:
        root=Path(temp)
        path=root/'中文目录'/'报价观察.sqlite3'
        store=Store(path)
        try:
            result['imports']={label:import_items(store,part) for label,part in (
                ('historical_html',original),('public_feed_excerpt',feed),('public_html_excerpts',details))}
            history=lambda:store.conn.execute('SELECT count(*) FROM price_history').fetchone()[0]
            before=history()
            result['repeated_import']=import_items(store,original+feed+details)
            require(result['repeated_import']=={'new':0,'changed':0,'unchanged':77} and before==history(),
                    '重复导入产生变价或者虚增历史')
            result['price_history_count']=before
        finally:
            store.close()
        store=Store(path)
        try:
            rows=store.listings()
            require(len(rows)==len(set(i.url for i in rows))==73,'独立商品数错误')
            result['sqlite']={'reopened_records':len(rows),'integrity':store.conn.execute(
                'PRAGMA integrity_check').fetchone()[0],'foreign_key_errors':len(store.conn.execute(
                'PRAGMA foreign_key_check').fetchall()),'schema':store.conn.execute('PRAGMA user_version').fetchone()[0]}
            require(result['sqlite']['integrity']=='ok' and not result['sqlite']['foreign_key_errors'],'数据库异常')
            index=prepare_asking_index(rows)
            result['asking_groups']=[{'brand_model_variant':list(key),**group} for key,group in index.items()]
            records=[]
            for i in sorted(rows,key=lambda x:(x.platform,x.external_id),reverse=True):
                a=analyse(i,store,asking_rows=index)
                require(i.sold_price is None and a['profit'] is None and not i.evidence_verified and a['grade']!='A',
                        '网页信息不足却被当成成交或高优先级机会')
                comparison=a['asking_comparison'] or {}
                url_info=screen_image_urls(i.raw_image_urls)
                diagnosis='模拟地址，未联网'
                records.append({'id':i.external_id,'platform':i.platform,'title':i.title,'url':i.url,'source_page':i.source_page,
                    'sha256':i.capture_hash,'brand':i.brand,'model':i.model,'variant':i.variant,'condition':i.condition,
                    'completeness':i.completeness,'asking_yuan':yuan(i.asking_price),'literal':i.asking_evidence,
                    'price_kind':i.price_kind,'state':i.state,'sold_yuan':None,'observed_at':observation_time(i),
                    'basis':i.observation_time_basis,'published_at':i.published_at,'saved_at':i.file_saved_at,
                    'imported_at':i.imported_at,'shipping':i.shipping_text,'raw_images':url_info['raw_count'],
                    'candidate_images':len(i.image_urls.splitlines()),'local_images':verified_count(i),
                    'image_audit':diagnosis,'image_url':next(iter(i.image_urls.splitlines()),''),
                    'decision':a['decision_status'],'grade':a['grade'],'pending':' / '.join(a['pending_checks']),
                    'risk':' / '.join(x['name'] for x in a['risk_flags']),'outlier':comparison.get('outlier',''),
                    'market_profit':None,'reasons':a['reasons']})
            result.update(distinct_urls=len({i.url for i in rows}),decision_counts=stats(records,'decision'),
                          grades=stats(records,'grade'),states=stats(records,'state'),price_kinds=stats(records,'price_kind'),
                          verified_sales=store.active_sample_count(),nonempty_profit_outputs=0,
                          observed_publications=sum(bool(i.published_at) for i in rows),images=image_counts(rows))
            require(not result['verified_sales'] and result['observed_publications']==12,'成交或发布时间与来源不符')
            require(result['old_images']['filtered_url_records']==51 and result['old_images']['candidate_url_records']==10,
                    '历史图片统计异常')
            require({r['id']:r['outlier'] for r in records if r['outlier']}==
                    {'990000000000000001':'偏低','990000000000000017':'偏高'},'挂牌异常筛选不符')
            require({r['id'] for r in records if r['decision']=='明确风险排除'}==
                    {'990000000000000025','990000000000000032','990000000000000024','990000000000000026','990000000000000031'},'风险排除异常')
            require(len({r['variant'] for r in records if r['id'] in ('990000000000000018','990000000000000019','990000000000000020')})==3,
                    '海外、国行、改装未分开')
            row=next(i for i in rows if i.external_id=='990000000000000002')
            hypothetical={'buy_shipping':800,'sell_shipping':800,'packaging':300,'reserve':1500,'fee_rate':'2'}
            calc=profit(row.asking_price,{'base':9000},hypothetical)
            require((calc['base']['fee'],calc['base']['net'],calc['base']['after_reserve'])==(180,2420,920),
                    '模拟费用不符')
            result['synthetic_only']={'notice':'取模拟45元挂牌，仅为计算测试假设90元卖出及以下费用，未写成交库。',
                'asking_url':row.url,'assumed_costs':hypothetical,'scenario_cents':calc,
                'deposit_rule':risks('【模拟】定金，尾款另付')}
            require(any(f['level']=='排除' for f in result['synthetic_only']['deposit_rule']),'定金未拦截')
        finally:
            store.close()
        result.update(status='PASSED',records=records)
    export_table(output/'模拟报价_73条.csv',records)
    (output/'模拟回放结果.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


if __name__=='__main__':
    from radar.console import configure_output
    configure_output()
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'reports/replay')
    args=parser.parse_args()
    result=replay(args.output)
    print(result['status'],result['distinct_urls'],result['decision_counts'],result['sqlite'])
