"""Explainable screening, no predictive success probabilities."""
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from statistics import median, quantiles
from pathlib import Path
import json
import re
from functools import lru_cache
from .model import norm, spec_key, date, cents, yuan, observation_time

DEFAULT_COSTS = {
 'buy_shipping':800,'sell_shipping':800,'packaging':300,'testing':0,'repair':0,'other':0,
 'fee_rate':'0','fee_fixed':0,'fee_min':0,'fee_cap':0,'fee_verified':False,
 'fee_source':'未核验，0%仅计算占位','fee_checked_at':'',
 'reserve':1500,'min_profit':3000,'min_roi':20,'max_loss':10000,'holding_days':None,
 'salvage':0, 'budget':0, 'liquidation_cost':0
}


def platform_fee(sale, config):
    rate = Decimal(str(config.get('fee_rate',0)))
    if not rate.is_finite() or not 0 <= rate < 100:
        raise ValueError('平台费率应在 0% 到 100% 之间')
    fee = int((Decimal(sale)*rate/100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    fee += int(config.get('fee_fixed',0))
    fee = max(fee,int(config.get('fee_min',0)))
    cap = int(config.get('fee_cap',0))
    return min(fee,cap) if cap else fee


def profit(buy, sales, config):
    c = dict(DEFAULT_COSTS,**config)
    keys = ('buy_shipping','sell_shipping','packaging','testing','repair','other','reserve',
            'fee_fixed','fee_min','fee_cap','salvage','liquidation_cost','budget')
    if any(int(c[k]) < 0 for k in keys) or buy <= 0:
        raise ValueError('买入价需大于零，各项费用不得为负')
    acquisition = buy+c['buy_shipping']+c['testing']+c['repair']+c['other']
    actual_costs = acquisition+c['sell_shipping']+c['packaging']
    output = {'capital':acquisition,'actual_costs':actual_costs,'reserve':c['reserve'],
              'worst_loss':max(0,acquisition+c['liquidation_cost']-c['salvage']),
              'holding_days':c['holding_days']}
    for label,sale in sales.items():
        fee = platform_fee(sale,c)
        net = sale-actual_costs-fee
        output[label] = {'sale':sale,'fee':fee,'net':net,
            'after_reserve':net-c['reserve'],
            'roi':round(100*(net-c['reserve'])/acquisition,2) if acquisition else None}
    def breakeven(target):
        lo,hi = 0,max(target*2,100)
        while hi-platform_fee(hi,c) < target:
            hi *= 2
            if hi > 10**13:
                raise ValueError('无法求得盈亏平衡售价')
        while lo < hi:
            mid = (lo+hi)//2
            if mid-platform_fee(mid,c) >= target:
                hi=mid
            else:
                lo=mid+1
        return lo
    output['breakeven'] = breakeven(actual_costs)
    output['breakeven_with_reserve'] = breakeven(actual_costs+c['reserve'])
    return output


def price_summary(samples, current=None):
    current=current or datetime.now(timezone.utc)
    rows=[];seen=set()
    for s in samples:
        if not s.get('reference_eligible', True):
            continue
        proof=' '.join(s['evidence'].split())
        if not proof or proof in seen:continue
        if s['amount']>0 and current-timedelta(days=90)<=date(s['sold_at'])<=current:
            rows.append(s);seen.add(proof)
    if not rows:
        return {'n':0,'sufficient':False,'reason':'无90日内同品牌、型号、版本、成色及配件的已核验成交证据'}
    vals=sorted(s['amount'] for s in rows)
    q1,q2,q3=quantiles(vals,n=4,method='inclusive') if len(vals)>1 else (vals[0],)*3
    spread=q3-q1
    # When IQR is zero retain equal values only; isolated prices never become references.
    kept=[s for s in rows if q1-1.5*spread<=s['amount']<=q3+1.5*spread]
    retained_ids={id(s) for s in kept}
    age=(current-max(date(s['sold_at']) for s in kept)).total_seconds()/86400
    sufficient=len(kept)>=5 and age<=14
    def med_in(start,end):
        v=[s['amount'] for s in kept if current-timedelta(days=end)<=date(s['sold_at'])<current-timedelta(days=start)]
        return median(v) if len(v)>=3 else None
    def change(a,b):
        return round((a/b-1)*100,1) if a is not None and b else None
    a,b=med_in(0,30),med_in(30,60)
    recent,old=med_in(0,15),med_in(75,90)
    periods=[]
    for lo in (75,60,45,30,15,0):
        v=[s['amount'] for s in kept if current-timedelta(days=lo+15)<=date(s['sold_at'])<=current-timedelta(days=lo)]
        periods.append({'days_ago':lo,'n':len(v),'median':int(median(v)) if len(v)>=3 else None})
    values=sorted(s['amount'] for s in kept)
    k1,k2,k3=quantiles(values,n=4,method='inclusive') if len(values)>1 else (values[0],)*3
    return {'n':len(rows),'retained':len(kept),'removed':len(rows)-len(kept),'sufficient':sufficient,
       'q1':round(k1),'median':round(k2),'q3':round(k3),'min':min(values),'max':max(values),
       'newest_age_days':round(age,1),'change30':change(a,b),'change90':change(recent,old),
       'trend':periods,'holding_days':median([s['holding_days'] for s in kept if s['holding_days'] is not None])
          if sum(s['holding_days'] is not None for s in kept)>=3 else None,
       'source_trust':round(sum(s['source_trust'] for s in kept)/len(kept)),
       'reason':'至少5条近期同组人工核验成交证据' if sufficient else '样本少于5条或最新样本超过14日；不输出公允价',
       'evidence':[dict(s,retained_for_pricing=id(s) in retained_ids) for s in rows]}


@lru_cache(maxsize=1)
def load_rules():
    from .paths import resource
    return json.loads(resource('data/risk_rules.json').read_text(encoding='utf-8'))


def risks(text, rules=None):
    hits=[]
    for rule in (rules if rules is not None else load_rules()):
        for match in re.finditer(rule['pattern'],text,re.I):
            context=text[max(0,match.start()-12):min(len(text),match.end()+12)]
            prefix=text[max(0,match.start()-8):match.end()]
            if not re.search('不保证|不能保证|无法保证|不确定',prefix) and any(re.search(p,prefix,re.I) for p in rule.get('negations',[])):
                continue
            hits.append({'name':rule['name'],'level':rule['level'],'evidence':context})
            break
    return hits


EXCLUDED_CATEGORIES = ('显卡','相机机身','手机','虚拟商品','大容量电池','严重故障设备')


def reference_eligible(item):
    """Keep the proof, but never use an excluded or ambiguous sale as a comparable."""
    from .identify import text_hints
    return bool(item.group and item.state == '已售' and item.evidence_verified
                and item.evidence.strip() and item.verifier.strip() and item.transaction_id.strip()
                and item.evidence_kind in ('订单凭证','收款凭证','官方逐笔成交')
                and item.review_state != '已排除' and item.category not in EXCLUDED_CATEGORIES
                and not risks(item.title+'。'+item.description) and not text_hints(item)[1])


def task_match(item,task):
    if not task.get('enabled',True):
        return False
    text=norm(item.title+' '+item.description+' '+item.model)
    keywords=[norm(s) for s in re.split('[,，;；\n]',task.get('keywords','')) if s.strip()]
    if keywords and not any(w in text for w in keywords):
        return False
    if task.get('brand') and norm(task['brand'])!=norm(item.brand):
        return False
    if task.get('category') and norm(task['category'])!=norm(item.category):
        return False
    if task.get('region') and task['region'] not in item.region:
        return False
    aliases=[spec_key(s) for s in re.split('[,，;；\n]',task.get('models','')) if s.strip()]
    if aliases and spec_key(item.model) not in aliases:
        return False
    for word in re.split('[,，;；\n]',task.get('exclude','')):
        if word.strip() and norm(word) in text:
            return False
    if item.asking_price<int(task.get('min_price',0)) or item.asking_price>int(task.get('max_price',10**10)):
        return False
    if task.get('state') and task['state']!='全部' and item.state!=task['state']:
        return False
    if task.get('max_age_hours'):
        if not item.published_at:
            return False
        age=(datetime.now(timezone.utc)-date(item.published_at)).total_seconds()/3600
        if age>float(task['max_age_hours']):
            return False
    return True


def comparable_asking(item):
    from .identify import text_hints
    return bool(not item.is_disposal and item.brand and item.model and item.url and item.state in ('在售','未知')
                and item.price_kind in ('挂牌价','挂牌快照') and observation_time(item)
                and item.review_state!='已排除' and item.category not in EXCLUDED_CATEGORIES
                and not risks(item.title+'。'+item.description) and not text_hints(item)[1])


def _asking_group(item):
    return tuple(spec_key(v) for v in (item.brand,item.model,item.variant))


def prepare_asking_index(listings):
    groups={}
    unique={}
    for x in listings:
        identity = x.identity_key
        previous = unique.setdefault(identity,x)
        if previous is not None and previous.key != x.key:
            unique[identity] = None  # Different legacy owners for the same product.
    for x in unique.values():
        if x is None or not comparable_asking(x):continue
        groups.setdefault(_asking_group(x),[]).append(x)
    result={}
    for key,rows in groups.items():
        if len(rows)<5:continue
        values=sorted(x.asking_price for x in rows);q1,mid,q3=quantiles(values,n=4,method='inclusive')
        result[key]={'n':len(rows),'median':round(mid),'q1':round(q1),'q3':round(q3),
          'sources':[{'price':x.asking_price,'url':x.url} for x in rows],
          'caveat':'仅同标题型号/版本标签的挂牌比较；成色、配件及卖家描述未全部核实，不是公允价、成交价或利润依据'}
    return result


def asking_comparison(item,listings):
    """Listing-price outlier only. Never a fair value or an exit-price estimate."""
    if not comparable_asking(item):
        return None
    index=listings if isinstance(listings,dict) else prepare_asking_index(listings)
    group=index.get(_asking_group(item))
    if not group:return None
    q1,q3=group['q1'],group['q3']
    spread=q3-q1
    low=item.asking_price<q1-1.5*spread
    high=item.asking_price>q3+1.5*spread
    return dict(group,outlier='偏低' if low else ('偏高' if high else ''))


def analyse(item,store,costs=None,task=None,summary=None,asking_rows=None):
    c=dict(DEFAULT_COSTS,**(costs or {}))
    if task:
        c['min_profit']=int(task.get('min_profit',c['min_profit']))
        c['max_loss']=int(task.get('max_loss',c['max_loss']))
    s=summary if summary is not None else price_summary(store.samples(item.group))
    flags=risks(item.title+'。'+item.description)
    reasons=[]
    if item.is_disposal:
        reasons.append('资产处置项目按原标的及单位记录。项目成交不得拆分、用于个人商品估价或利润计算')
    conflict = store.identity_conflict(item)
    if conflict:
        reasons.append('同一来源 ID 有多条旧记录，须人工核对。保留原始凭证，暂停相关价格比较')
    asking=None if conflict else asking_comparison(item,asking_rows if asking_rows is not None else store.listings())
    if asking and asking['outlier']:
        reasons.append(f"挂牌偏离线索：{asking['outlier']}，对照{asking['n']}条展示挂牌中位数¥{yuan(asking['median'])}；"+asking['caveat'])
    from .identify import text_hints
    suggested,hints=text_hints(item)
    reasons.extend(hints)
    if not item.group:
        reasons.append('型号/版本/成色/配件资料不全，不能跨组估价')
    hard=any(x['level']=='排除' for x in flags)
    if any('不一致' in h for h in hints):
        hard=True
    if s['n']==0:
        reasons.append('缺少已核验同组成交证据，不定价、不计算利润；继续补证据')
    if item.category in EXCLUDED_CATEGORIES:
        hard=True;reasons.append('初始范围排除的高风险类别')
    explicit_risk=hard
    reasons.extend(x['name']+'：'+x['evidence'] for x in flags)
    if item.state in ('已售','下架'):
        hard=True;reasons.append('商品已售或下架，不作为当前买入候选')
    elif item.state!='在售':reasons.append('尚未确认在售，不代表商品本身有明确风险')
    if item.price_kind in ('历史挂牌','未知性质','观察时间未知'):
        reasons.append('报价观察时间或价格性质未确认，不能作为当前买入价')
    if item.review_state=='已排除':
        hard=True;reasons.append('已由用户排除')
    if not item.url:
        reasons.append('缺少商品原链接')
    observed = observation_time(item)
    collected_age=(datetime.now(timezone.utc)-date(observed)).total_seconds()/86400 if observed else None
    stale = collected_age is not None and collected_age > 7
    needs_time = (not observed or item.price_kind in ('历史挂牌','未知性质','观察时间未知')
                  or (item.source_method.startswith('浏览器') and item.observation_time_basis != '用户确认'))
    if stale:
        reasons.append('挂牌信息超过7日，需重新打开确认')
    if item.source_method.startswith('浏览器') and item.page_observed_at and item.observation_time_basis != '用户确认':
        reasons.append('快照时间只作来源声明，需由用户确认观察时间后才能定价')
    if not item.item_checked:
        reasons.append('商品实物、型号及功能尚未人工核验')
    if not c['fee_verified'] or not c['fee_source'] or not c['fee_checked_at']:
        reasons.append('手续费未核验，当前为用户假设值')
    from .image_quality import verified_count
    image_count=verified_count(item)
    # Demo data may model an explicit human photo review. This never credits
    # a real item with an image based on a path string or a URL.
    has_photo = bool(image_count or (item.is_demo and item.item_checked and item.image_paths))
    if not has_photo:
        reasons.append('缺少解码有效的商品图，候选 URL 不证明已取得图片')
    confidence=min(90, round(s.get('retained',0)*6+s.get('source_trust',0)*.35)) if s['sufficient'] else min(35,s['n']*5)
    output={'summary':s,'risk_flags':flags,'reasons':reasons,'profit':None,'confidence':confidence,
            'verified_image_count':image_count,'asking_comparison':asking}
    price_score=0;profit_score=0
    can_price=(s['sufficient'] and item.group and item.url and item.state=='在售'
               and not (needs_time or stale or hard or flags or hints or conflict))
    if can_price:
        c['holding_days']=s['holding_days'] if s.get('holding_days') is not None else c.get('holding_days')
        p=profit(item.asking_price,{'ideal':s['q3'],'base':s['median'],'conservative':s['q1']},c)
        output['profit']=p
        low=p['conservative']['after_reserve']
        meets=low>=c['min_profit'] and p['conservative']['roi']>=c['min_roi']
        advantage=(s['q1']-item.asking_price)/s['q1'] if s['q1'] else 0
        price_score=max(0,min(15,round(advantage*30)))
        profit_score=max(0,min(10,round(low/1000)))
        reasons.append(f"同组样本{s['retained']}条；保守卖价假设¥{yuan(s['q1'])}；扣费用及独立准备金后¥{yuan(low)}")
        if not meets:
            hard=True;reasons.append('未达到保守净利润或ROI门槛')
        if p['worst_loss']>c['max_loss']:
            hard=True;reasons.append('无法转卖时损失超过设定上限')
        if p['capital']>c['budget']:
            reasons.append('超出可用本金，仅观察/模拟')
    elif not s['sufficient']:
        reasons.append(s['reason'])
    else:
        reasons.append('成交样本不能替代当前有效报价或单件商品核实，本条暂不计算利润')
    components={
      '价格优势':price_score,'数据可信度':round(confidence/100*15),
      '真实性核验':10 if item.item_checked else 0,'型号与版本':10 if item.group else 0,
      '成色与故障':10 if item.item_checked and not flags else 0,
      '流动性':10 if s.get('holding_days') is not None else 0,
      '卖家交易资料':5 if item.seller_id and item.url else 0,
      '资金占用':5 if output['profit'] and output['profit']['capital']<=c['budget'] else 0,
      '预期利润':profit_score,'信息完整':10 if all([item.url,item.region,item.published_at,item.description]) else 0}
    score=sum(components.values())
    if hard:
        grade='C'
    elif output['profit'] and item.item_checked and not flags and not hints and confidence>=60 and item.url and item.seller_id \
            and all([item.region,item.published_at,item.description]) and collected_age<=7 and c['fee_verified'] \
            and c['fee_source'] and c['fee_checked_at'] and s.get('holding_days') is not None \
            and output['profit']['capital']<=c['budget'] and has_photo:
        grade='A'
    else:
        grade='B'
    needs=[]
    if item.state=='未知':needs.append('尚未确认在售')
    if not s['sufficient']:needs.append('缺少成交证据')
    if needs_time:needs.append('待确认观察时间或价格性质')
    if stale and item.state not in ('已售','下架'):needs.append('待刷新在售报价')
    if conflict:needs.append('来源 ID 有多条旧记录')
    if conflict or not item.item_checked or flags or hints or not item.group or not item.url:needs.append('待人工核实')
    if not has_photo:needs.append('缺少有效商品图')
    if explicit_risk:decision='明确风险排除'
    elif item.review_state=='已排除':decision='已人工排除'
    elif item.state in ('已售','下架'):decision='已售或下架'
    elif conflict:decision='待人工核实'
    elif hard:decision='未达收益或损失门槛'
    elif grade=='A':decision='重点人工核实'
    elif item.state=='未知':decision='尚未确认在售'
    elif not s['sufficient']:decision='缺少成交证据'
    else:decision='待人工核实'
    output.update(grade=grade,score=min(100,score),components=components,
                  risk='高' if explicit_risk else ('中' if flags else '未定'),
                  label=decision,decision_status=decision,pending_checks=needs,
                  pricing_status='情景试算（不是成交承诺）' if output['profit'] else '未定价：证据或当前报价未满足要求')
    return output
