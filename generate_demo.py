"""Generate SYNTHETIC examples, never load them into the real store."""
import argparse
import json
from pathlib import Path
from radar.paths import resource,user_data
from radar.db import Store
from radar.imports import import_items
from radar.model import Listing
from tests.fixtures import fixture,sold


def demo_rows():
    rows=[sold(i,p,i+1).export() for i,p in enumerate(['95','100','105','110','115','120'])]
    rows.extend([fixture(50,item_checked=True).export(),fixture(51,title='【模拟】DEMO-01 空盒 定金').export(),
                 fixture(52,model='DEMO-02',title='【模拟】另一个版本，证据不足').export()])
    return rows


def main():
    p=argparse.ArgumentParser();p.add_argument('--seed',action='store_true');p.add_argument('--output',type=Path)
    p.add_argument('--data-dir',type=Path);args=p.parse_args();rows=demo_rows()
    if args.output:args.output.write_text(json.dumps({'notice':'全部为模拟测试数据，不代表真实商品、市场价格或成交','listings':rows},ensure_ascii=False,indent=2),encoding='utf-8')
    if args.seed:
        store=Store((args.data_dir or user_data(True))/'radar.sqlite3',True)
        try:
            if not store.listings():
                import_items(store,[Listing.from_dict(r) for r in rows])
                for t in json.loads(resource('data/task_templates.json').read_text(encoding='utf-8')):store.save_task(t)
        finally:store.close()
        print('仅在独立demo库初始化模拟数据；真实库未改动')


if __name__=='__main__':main()
