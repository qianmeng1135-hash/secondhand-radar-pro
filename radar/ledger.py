"""Record-keeping only. Nothing here can order, pay, message or publish."""
import json
import uuid
from .model import cents, now, date

COST_FIELDS=('buy_shipping','sell_shipping','packaging','testing','repair','other','platform_fee','refund_loss')


def validate_trade(data):
    d=dict(data)
    if d.get('mode') not in ('模拟','实际'):
        raise ValueError('交易类型必须为模拟或实际')
    if not d.get('title'):
        raise ValueError('请填写商品')
    for key in ('buy_price','sale_price','cash_received',*COST_FIELDS):
        d[key]=int(d.get(key,0))
        if not 0<=d[key]<=10**10:
            raise ValueError('金额必须非负')
    if d['buy_price']<=0:
        raise ValueError('买入价需大于零')
    if d['cash_received']>d['sale_price']:
        raise ValueError('实际到账不得超过已记录卖价；额外收款应单列资金流入')
    if d.get('closed') and d['cash_received']!=d['sale_price'] and d['mode']=='实际':
        raise ValueError('实际交易结算完成前需确认全部货款已到账')
    if d['mode']=='实际' and not d.get('cash_evidence'):
        raise ValueError('实际记录须填写支付/收款凭证说明（不上传）')
    if d.get('exit_verified') and not d.get('exit_evidence'):
        raise ValueError('可验证退出机会需记录证据')
    d['id']=d.get('id') or uuid.uuid4().hex
    d['at']=d.get('at') or now()
    if date(d['at'])>date(now()):
        raise ValueError('买入/记账时间不能在未来')
    return d


def save_trade(store,data):
    d=validate_trade(data)
    with store.conn:
        store.conn.execute('INSERT OR REPLACE INTO trades VALUES(?,?,?)',(d['id'],d['mode'],json.dumps(d,ensure_ascii=False)))
    return d['id']


def trades(store):
    return [json.loads(r[0]) for r in store.conn.execute('SELECT payload FROM trades ORDER BY rowid DESC')]


def trade_cost(d):
    return d['buy_price']+sum(d.get(k,0) for k in COST_FIELDS)


def totals(store):
    rows=trades(store)
    actual=[d for d in rows if d['mode']=='实际']
    sims=[d for d in rows if d['mode']=='模拟']
    initial=store.get_setting('initial_capital',0)
    events=[dict(r) for r in store.conn.execute('SELECT * FROM cash_events')]
    inflows=sum(e['amount'] for e in events if e['kind']=='资金流入')
    repaid=sum(e['amount'] for e in events if e['kind']=='还款')
    withdrawn=sum(e['amount'] for e in events if e['kind']=='资金取出')
    spent=sum(trade_cost(d) for d in actual)
    received=sum(d.get('cash_received',0) for d in actual)
    closed=[d for d in actual if d.get('closed')]
    realised=[d.get('cash_received',0)-trade_cost(d) for d in closed]
    return {'initial':initial,'cash':initial+inflows+received-spent-repaid-withdrawn,
      'occupied':sum(trade_cost(d) for d in actual if not d.get('closed')),
      'received':received,'profit':sum(realised),'loss':-sum(min(0,x) for x in realised),
      'fees':sum(d.get('platform_fee',0) for d in actual),
      'refund_loss':sum(d.get('refund_loss',0) for d in actual),'inventory':len(actual)-len(closed),
      'repaid':repaid,'goal':store.get_setting('repayment_goal',150000),
      'simulation':sum(d.get('sale_price',0)-trade_cost(d) for d in sims if d.get('closed')),
      'simulation_verified':sum(d.get('sale_price',0)-trade_cost(d) for d in sims if d.get('closed') and d.get('exit_verified')),
      'pending_estimate':sum(d.get('sale_price',0)-trade_cost(d) for d in actual if not d.get('closed')),
      'events':events}


def cash_event(store,kind,amount,note):
    if kind not in ('资金流入','资金取出','还款') or amount<=0 or not note:
        raise ValueError('请填写有效资金类型、正数金额和凭证说明')
    if kind in ('还款','资金取出') and amount>totals(store)['cash']:
        raise ValueError('记录金额超过已收到的可支配现金，预计利润和模拟利润不能用于还款')
    with store.conn:
        store.conn.execute('INSERT INTO cash_events VALUES(?,?,?,?,?)',(uuid.uuid4().hex,now(),kind,amount,note))
