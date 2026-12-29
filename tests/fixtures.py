from datetime import datetime,timedelta,timezone
from radar.model import Listing


def fixture(i=0,**changes):
    row={'title':f'【模拟测试】DEMO-01 鼠标 {i}','platform':'模拟平台',
      'url':f'https://example.invalid/item?id={i}','asking_price':'40','brand':'模拟品牌','model':'DEMO-01',
      'variant':'标准版','condition':'95新','completeness':'完整','category':'鼠标','region':'模拟地区',
      'published_at':(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),
      'description':'模拟功能描述，非真实商品','seller_id':'模拟卖家'+str(i),'is_demo':True}
    row.update(changes);return Listing.from_dict(row)


def sold(i=0,amount='100',days=1,**changes):
    row={'state':'已售','sold_price':amount,'sold_at':(datetime.now(timezone.utc)-timedelta(days=days)).isoformat(),
      'evidence':f'模拟凭证-{i}，不是实际成交','evidence_kind':'订单凭证','evidence_verified':True,
      'transaction_id':f'TEST-SALE-{i}','verifier':'自动化模拟测试','holding_days':5,'source_trust':80}
    row.update(changes);return fixture(i,**row)


def seed(store):
    for i,price in enumerate(['95','100','105','110','115','120']):store.upsert(sold(i,price,i+1))
    store.upsert(fixture(50,item_checked=True))
    store.upsert(fixture(51,title='【模拟】DEMO-01 空盒 定金'))
    store.upsert(fixture(52,model='DEMO-02'))
