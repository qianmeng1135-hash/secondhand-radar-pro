"""Offline CLI for reproducible import and analysis. All monetary results use integer cents."""
import argparse
import json
from pathlib import Path
from .db import Store
from .imports import import_file, export_file
from .engine import analyse, prepare_asking_index
from .paths import user_data


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--data-dir', type=Path)
    p.add_argument('--demo', action='store_true')
    p.add_argument('--import-file', type=Path)
    p.add_argument('--export-file', type=Path)
    p.add_argument('--import-browser', type=Path, help='离线导入用户保存的网页')
    p.add_argument('--observed-at', default='', help='实际观察时刻，必须含时区并同时确认')
    p.add_argument('--confirm-observation', action='store_true', help='本人确认上述实际观察时间')
    p.add_argument('--analyse', action='store_true')
    p.add_argument('--init', action='store_true')
    a = p.parse_args()
    if bool(a.observed_at) != a.confirm_observation or (a.confirm_observation and not a.import_browser):
        p.error('--import-browser 需要同时指定 --observed-at 和 --confirm-observation，或同时省略')
    if a.import_browser and a.demo:
        p.error('真实网页导入不得放入模拟库')
    batch = None
    if a.import_browser:
        from .browser_import import read_saved_page
        from .imports import import_items
        from .image_quality import image_counts
        batch = read_saved_page(a.import_browser, observed_at=a.observed_at,
                                observation_confirmed=a.confirm_observation)
    store = Store((a.data_dir or user_data(a.demo))/'radar.sqlite3', a.demo)
    try:
        if a.import_file:
            print(json.dumps(import_file(store,a.import_file),ensure_ascii=False))
        if batch:
            print(json.dumps({'browser_import':import_items(store,batch.items),
                              'page_observed_at':batch.observed_at,'file_saved_at':batch.file_saved_at,
                              'images':image_counts(batch.items),'warnings':batch.warnings},ensure_ascii=False))
        if a.export_file:
            export_file(store,a.export_file)
        if a.analyse:
            items = store.listings()
            index = prepare_asking_index(items)
            costs = store.get_setting('costs',{})
            for item in items:
                result = analyse(item,store,costs,asking_rows=index)
                row = {'title':item.title,'url':item.url,'state':item.state,'price_kind':item.price_kind,
                       'asking_price_cents':item.asking_price,'sold_price_cents':item.sold_price,
                       'project_price_cents':item.project_price,'project_unit':item.project_unit,
                       'grade':result['grade'],'score':result['score'],'decision_status':result['decision_status'],
                       'pending_checks':result['pending_checks'],'sample_count':result['summary']['n'],
                       'profit':result['profit'],'reasons':result['reasons']}
                print(json.dumps(row,ensure_ascii=False))
        if a.init:
            print('数据库初始化成功，演示数据隔离 '+str(a.demo))
    finally:
        store.close()


if __name__=='__main__':
    from .console import configure_output
    configure_output()
    main()
