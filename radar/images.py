"""Optional offline image/OCR checks. Does not establish authenticity or functionality."""
from pathlib import Path
import hashlib
import re
import shutil
import subprocess


def inspect_image(path,title='',ocr=False):
    p=Path(path)
    if not p.is_file() or p.stat().st_size>25*1024*1024:
        raise ValueError('请选择不超过25MB的本地图片')
    result={'path':str(p.resolve()),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
            'dhash':None,'ocr':'','models':[],'flags':[],'confidence':'低',
            'limitation':'不具备真伪、损坏或完整性视觉鉴定能力；只提供重复图和OCR线索'}
    try:
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS=20000000
        with Image.open(p) as im:
            im.load()
            result['dimensions']=im.size
            grey=ImageOps.exif_transpose(im).convert('L').resize((9,8))
            pix=list(grey.get_flattened_data() if hasattr(grey,'get_flattened_data') else grey.getdata())
            bits=0
            for y in range(8):
                for x in range(8):
                    bits=(bits<<1)|int(pix[y*9+x]>pix[y*9+x+1])
            result['dhash']=f'{bits:016x}'
    except ImportError:
        result['flags'].append('未安装Pillow，仅计算文件SHA256；可选安装requirements-optional.txt')
    if ocr:
        executable=shutil.which('tesseract')
        if not executable:
            result['flags'].append('本机未安装Tesseract，未进行OCR')
        else:
            completed=subprocess.run([executable,str(p.resolve()),'stdout','-l','eng','--psm','11'],
                      capture_output=True,text=True,timeout=30,creationflags=0x08000000 if __import__('os').name=='nt' else 0)
            if completed.returncode:
                result['flags'].append('OCR失败：'+completed.stderr[:200])
            else:
                result['ocr']=completed.stdout[:20000]
                result['models']=sorted(set(re.findall(r'\b(?:G\d{3}|R[1-9](?:\s*PRO(?:\s*MAX)?)?|IT\d{2}[A-Z]?|V\d{3}(?:PRO)?)\b',completed.stdout,re.I)))
                if result['models'] and not any(m.lower().replace(' ','') in title.lower().replace(' ','') for m in result['models']):
                    result['flags'].append('OCR型号与标题可能不同，必须人工确认；不自动修正型号')
                if re.search('empty box|packaging only|accessory only',completed.stdout,re.I):
                    result['flags'].append('OCR发现包装/配件文字线索，需人工核验')
    return result


def duplicates(result,previous):
    hits=[]
    for p in previous:
        if p.get('sha256')==result['sha256']:
            hits.append({'path':p['path'],'type':'完全相同文件'})
        elif p.get('dhash') and result.get('dhash'):
            distance=(int(p['dhash'],16)^int(result['dhash'],16)).bit_count()
            if distance<=5:
                hits.append({'path':p['path'],'type':f'相似图线索，dHash距离{distance}；不证明同一实物'})
    return hits
