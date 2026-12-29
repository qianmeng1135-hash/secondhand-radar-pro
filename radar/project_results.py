"""Read an explicitly saved public e交易 equipment result list. No network or scripts."""
import re
from urllib.parse import parse_qsl, urljoin, urlsplit, urlencode
from .model import PROJECT_PLATFORM, Listing, project_id, cents
from .browser_import import Node, clean, attach_images

HOME='https://www.ejy365.com'
SOURCE=HOME+'/jygg_more?project_type=ESSB&status=YES_CJ'
VALUE=re.compile(r'((?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|0|[1-9][0-9]*)(?:\.[0-9]{1,2})?)\s*'
                 r'(元(?:/(?:[1-9][0-9]{0,5})?(?:个|台|套|批|件|项|辆|组))?)')


def canonical_source(source):
    p=urlsplit(source)
    fields=parse_qsl(p.query,keep_blank_values=True,max_num_fields=20)
    criteria={}
    for key,value in fields:
        if key not in ('project_type','status','page'):continue
        if key in criteria:raise ValueError('结果页筛选条件重复')
        criteria[key]=value
    if (p.scheme!='https' or p.netloc.lower()!='www.ejy365.com' or p.path!='/jygg_more'
            or criteria.get('project_type')!='ESSB' or criteria.get('status')!='YES_CJ'
            or not re.fullmatch('[1-9][0-9]{0,4}',criteria.get('page','1'))):
        raise ValueError('请选择 e交易的二手设备已成交结果列表，保留含筛选条件的原网址')
    return SOURCE+('&'+urlencode({'page':criteria['page']}) if 'page' in criteria else '')


def _field(card,name):
    nodes=[n for n in card.children if isinstance(n,Node) and 'item' in n.attrs.get('class','').split()
           and re.match(name+r'\s*[：:]',clean(n.text()))]
    if len(nodes)!=1:raise ValueError('价格字段不唯一')
    text=clean(nodes[0].text())
    value=VALUE.fullmatch(re.sub('^'+name+r'\s*[：:]\s*','',text))
    if not value or cents(value[1])<=0:raise ValueError('未披露完整的人民币金额或单位')
    for n in nodes[0].all():
        if n.attrs.get('title'):
            other=VALUE.fullmatch(clean(n.attrs['title']))
            if not other or (cents(other[1]),other[2])!=(cents(value[1]),value[2]):
                raise ValueError('悬浮文本与可见价格不一致')
    return value[1],value[2],text


def _card(li,source,observed,imported,sha,assets):
    title_boxes=[n for n in li.children if isinstance(n,Node) and 'title' in n.attrs.get('class','').split()]
    if len(title_boxes)!=1:raise ValueError('项目标题缺失或重复')
    titles=[n for n in title_boxes[0].all() if n.tag=='a']
    states=[n for n in li.all() if n.tag=='a' and 'state-btn' in n.attrs.get('class','').split()]
    if len(titles)!=1 or len(states)!=1 or clean(states[0].text())!='已成交':
        raise ValueError('无明确成交状态')
    title=clean(titles[0].text())
    if not title or len(title)>420:raise ValueError('标题不明确')
    url=urljoin(HOME+'/',titles[0].attrs.get('href',''))
    number=project_id(url)
    if not number or any(project_id(urljoin(HOME+'/',a.attrs.get('href','')))!=number
                         for a in li.all() if a.tag=='a'):
        raise ValueError('项目与成交链接不一致')
    ask,unit,ask_label=_field(li,'挂牌价')
    result,result_unit,result_label=_field(li,'成交价')
    if unit!=result_unit:raise ValueError('挂牌与公示单位不同')
    entry=Listing.from_dict(dict(platform=PROJECT_PLATFORM,title=title,external_id=number,
          category='二手设备处置项目',url=HOME+'/info/'+number,asking_price=ask,project_price=result,
          project_unit=unit,asking_evidence=ask_label+' | '+result_label,price_kind='历史挂牌',
          state='已售',source_page=source,source_method='浏览器辅助导入：e交易项目结果列表',
          page_observed_at=observed,collected_at=observed or imported,imported_at=imported,capture_hash=sha,
          notes='仅记录平台披露的项目金额。可能是多件、报废或成套设备，未核验逐件价格、付款或履约。'))
    # Pass only the card's own product thumbnail to the existing local decoder.
    picture=next((n for n in li.children if isinstance(n,Node) and n.tag=='div'
                  and 'pic' in n.attrs.get('class','').split()),None)
    if picture:
        images=[Node('img',{**n.attrs,'class':'embedded_image'}) for n in picture.all()
                if n.tag=='img' and 'p' in n.attrs.get('class','').split()]
        attach_images(entry,Node('div',children=images),assets)
    return entry


def parse_projects(root,source,observed,imported,sha,assets):
    source=canonical_source(source)
    lists=[n for n in root.all() if n.tag=='ul' and n.attrs.get('id')=='cqjyUl']
    if len(lists)!=1:raise ValueError('未找到唯一的二手设备结果列表，请保存已加载的完整页面')
    items={};ignored=0
    for li in lists[0].children:
        if not isinstance(li,Node) or li.tag!='li':continue
        try:
            item=_card(li,source,observed,imported,sha,assets)
        except ValueError:
            ignored+=1
            continue
        prev=items.get(item.key)
        if prev and (prev.asking_price,prev.project_price,prev.project_unit,prev.title)!=(
                item.asking_price,item.project_price,item.project_unit,item.title):
            raise ValueError('同一项目出现冲突的价格或标题，整页未导入')
        items[item.key]=item
    if not items:raise ValueError('没有同时披露历史挂牌、明确成交金额、相同计价单位与原链接的项目')
    return list(items.values()),[f'e交易可核查项目 {len(items)} 条，因价格、单位、链接或状态不完整跳过 {ignored} 条。',
            '公示的是原项目金额，未提供准确成交时间。请在“已售或下架”中查看，不作为单件成交或利润依据。'],source
