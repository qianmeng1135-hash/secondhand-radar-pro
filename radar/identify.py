"""Conservative text hints, never rewrite user models or infer condition."""
import re
from .model import spec_key

PATTERN=(r'(?<![A-Z0-9])(?:(?:G\d{3}(?:\s*X)?|Surface\s*Pro\s*\d{1,2})(?:\s*(?:PLUS|[+＋]))?'
         r'|R[1-9](?:\s*PRO(?:\s*MAX)?)?|IT\d{2}[A-Z]?|V\d{3}(?:\s*PRO)?)(?![A-Z0-9])')


def text_hints(item):
    text=item.title+' '+item.description
    # An AMD R5-5625U is a CPU, not a conflicting R5 mouse model.
    model_text = re.sub(r'\bR[3579]\s*[- ]\s*\d{4}[A-Z]{0,3}\b','',text,flags=re.I)
    models=sorted(set(re.findall(PATTERN,model_text,re.I)))
    issues=[]
    declared = spec_key(item.model)
    declared_with_variant = declared + spec_key(item.variant)
    observed = {spec_key(x) for x in models}
    if models and item.model and not {declared,declared_with_variant} & observed:
        issues.append('标题/描述可见型号 '+', '.join(models)+' 与录入型号 '+item.model+' 不一致，禁止自动混价')
    elif len(observed) > 1:
        issues.append('标题或描述列出多个型号，须核实整件报价对应的版本')
    if re.search(r'(?:(?<![\d.])[2-9二两三四五六七八九十]\s*(?:只|个|件|把|台)|打包|套装|一套)',item.title):
        issues.append('可能为打包/套装；需核对数量、是否单件价及可独立转售性，系统不自动拆价')
    if not item.brand:
        issues.append('标题遗漏或未确认品牌；需查看铭牌，不自动补全')
    return models,issues
