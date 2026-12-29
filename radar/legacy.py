"""Migrate the audited v1.0 shape. Old 'verified' flags are not sale evidence."""
import json
from .model import Listing


def convert_legacy(text,demo=False):
    obj=json.loads(text)
    if not isinstance(obj,dict) or not isinstance(obj.get('candidates'),list):
        raise ValueError('不是旧版 candidates/comps 格式；请从旧HTML的导出JSON按钮获取')
    items=[];warnings=[]
    for row in obj['candidates']:
        items.append(Listing.from_dict({'title':row.get('title') or row.get('model','旧版候选'),
           'model':row.get('model',''),'platform':row.get('source') or '旧版导入','url':row.get('url',''),
           'external_id':'legacy-'+str(row.get('id','')),'asking_price':row.get('buy',0),
           'notes':'旧版预计售价与利润未作为价格证据；原备注：'+str(row.get('notes','')),
           'description':row.get('notes',''),'source_method':'旧版手动迁移','source_trust':20,'is_demo':demo}))
    if obj.get('comps'):warnings.append(f"旧版 {len(obj['comps'])} 条参照未导入成交库：缺少版本/成色/订单与核验人，请重新补证据。")
    return items,warnings
