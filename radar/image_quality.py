"""Separate raw references, candidate URLs and successfully decoded images.

No requests are issued here. Browser-saved assets are restricted to the chosen
HTML document's sibling asset directory. NEVER open a path supplied by a CSV.
"""
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit
import hashlib
import json
import re
import stat

MIN_SIDE = 9
# Bytes need enough resolution to distinguish a small thumbnail from an icon.
MIN_RASTER_SIDE = 32
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 24_000_000
FORMATS = ('JPEG', 'WEBP', 'PNG', 'GIF', 'AVIF', 'BMP')
DIMENSIONS = re.compile(r'(?:^|[/_.=&-])(\d{1,7})[x×](\d{1,7})(?!\d)|'
                        r'(?:tps|tfs)-(\d{1,7})-(\d{1,7})(?!\d)', re.I)
PLACEHOLDER = re.compile(
    r'(?:^|[/_.\-])(placeholder|transparent|spacer|blank|pixel|loading|lazyload|'
    r'default[_-]?(?:image|img|pic|avatar)|avatar|no[_-]?image)(?:[./_\-]|$)', re.I)
TINY = '微小占位图（标示尺寸≤8像素）'


def image_url_reason(url):
    try:
        p = urlsplit(url)
        if (p.scheme not in ('http', 'https') or not p.hostname or p.username is not None
                or p.password is not None or '\\' in url or any(ord(c) < 32 for c in url)):
            return '无效或非公开HTTP图片链接'
    except ValueError:
        return '无效图片链接'
    path = unquote(p.path).lower()
    params = unquote(p.query).lower()
    if any(min(int(n) for n in dims if n) < MIN_SIDE for dims in DIMENSIONS.findall(path+'&'+params)):
        return TINY
    for size in re.findall(r'(?:^|[?&/,_])(?:w|width|h|height)(?:[=_/])(\d{1,7})(?!\d)', params):
        if 0 < int(size) < MIN_SIDE:
            return TINY
    if PLACEHOLDER.search(path):
        return '占位/默认图或头像'
    return ''


def screen_image_urls(raw):
    accepted, rejected, seen = [], [], set()
    for value in raw.splitlines():
        url = value.strip()
        if not url or url in seen:
            continue
        seen.add(url)
        reason = image_url_reason(url)
        if reason:
            rejected.append({'url':url,'reason':reason})
        else:
            accepted.append(url)
    return {'url_present':bool(seen),'raw_count':len(seen),'candidate_count':len(accepted),
            'candidate_urls':accepted,'rejected':rejected,'verified_image_count':0,
            'note':'候选URL仅通过占位图规则，未下载/解码，不证明商品实拍、真伪或图像完整'}


def decode_product_image(raw):
    """Validate raster bytes, not their extension, status code or Content-Type."""
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError('图像为空或超过8MB')
    from PIL import Image
    with Image.open(BytesIO(raw), formats=[f for f in FORMATS if f in Image.registered_extensions().values()]) as im:
        if min(im.size) < MIN_RASTER_SIDE:
            raise ValueError('图片短边不足32像素，无法作为商品缩略图')
        if im.width * im.height > MAX_PIXELS:
            raise ValueError('像素超出解码上限')
        im.load()
        rgb = im.convert('RGB')
        if 'A' in im.getbands() or 'transparency' in im.info:
            alpha = im.convert('RGBA').getchannel('A')
            box = alpha.getbbox()
            if not box or min(box[2]-box[0], box[3]-box[1]) < MIN_RASTER_SIDE:
                raise ValueError('全透明或有效内容过小')
            visible = Image.new('RGB', im.size, 'white')
            visible.paste(rgb, mask=alpha)
            rgb = visible
        if all(lo == hi for lo, hi in rgb.getextrema()):
            raise ValueError('单色空白图')
        return {'sha256':hashlib.sha256(raw).hexdigest(), 'width':im.width,
                'height':im.height, 'format':im.format}


def validated_proofs(item):
    if not item.local_image_proofs or not item.capture_hash:
        return []
    try:
        rows = json.loads(item.local_image_proofs)
        if not isinstance(rows, list) or len(rows) > 12:
            return []
        seen = {}
        for row in rows:
            if (isinstance(row, dict) and row.get('capture_hash') == item.capture_hash
                    and row.get('format') in FORMATS and re.fullmatch('[0-9a-f]{64}', row.get('sha256',''))
                    and min(row['width'], row['height']) >= MIN_RASTER_SIDE
                    and row['width'] * row['height'] <= MAX_PIXELS):
                seen[row['sha256']] = row
        return list(seen.values())
    except (TypeError, ValueError, KeyError):
        return []


def verified_count(item):
    return len(validated_proofs(item))


def screen_listing(item):
    """Recompute derived fields on validation and when reading a legacy row."""
    item.raw_image_urls = item.raw_image_urls or item.image_urls
    current = screen_image_urls(item.image_urls)
    item.image_urls = '\n'.join(current['candidate_urls'])
    info = screen_image_urls(item.raw_image_urls)
    info.update(current_candidate_count=current['candidate_count'],
                current_candidate_urls=current['candidate_urls'],
                verified_image_count=verified_count(item))
    item.image_screening = json.dumps(info, ensure_ascii=False)


def image_counts(items):
    """Record counts and file counts are deliberately different denominators."""
    items = list(items)
    raw = [screen_image_urls(i.raw_image_urls or i.image_urls) for i in items]
    return {'records':len(items), 'raw_url_records':sum(s['url_present'] for s in raw),
            'filtered_url_records':sum(bool(s['rejected'] or
                set(s['candidate_urls'])-set(i.image_urls.splitlines())) for s,i in zip(raw,items)),
            'candidate_url_records':sum(bool(i.image_urls) for i in items),
            'decoded_image_records':sum(bool(verified_count(i)) for i in items),
            'unique_decoded_images':len({p['sha256'] for i in items for p in validated_proofs(i)})}


class SavedImageReader:
    """Bound work and refuse URLs, absolute paths, traversal and reparse points."""
    def __init__(self, page):
        self.page = Path(page)
        self.cache = {}
        self.errors = {}
        self.remaining = 64 * 1024 * 1024

    def _asset(self, src):
        parsed = urlsplit(src)
        if parsed.scheme or parsed.netloc:
            return None
        path = unquote(parsed.path)
        if path.startswith('./'):
            path = path[2:]
        parts = path.split('/')
        if (len(parts) != 2 or not all(parts) or any(c in path for c in ('\\', ':', '\0'))
                or any(part in ('.', '..') or part[-1] in ' .' for part in parts)):
            return None
        if parts[0].casefold() not in {(self.page.stem+s).casefold() for s in ('_files', '.files', '_文件')}:
            return None
        if Path(parts[1]).suffix.lower() not in ('.jpg','.jpeg','.jfif','.png','.gif','.webp','.avif','.bmp'):
            return None
        if re.fullmatch(r'(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?', parts[1]):
            return None
        if image_url_reason('https://local.invalid/'+parts[1]):
            return None
        folder = self.page.parent / parts[0]
        target = folder / parts[1]
        for part in (folder, target):
            st = part.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return None
        if not stat.S_ISREG(st.st_mode) or target.resolve().parent != folder.resolve():
            return None
        return target

    def read(self, src, capture_hash):
        if src in self.cache:
            return self.cache[src]
        if len(self.cache) >= 256 or self.remaining <= 0:
            self.errors['达到单页本地图片检查上限'] = 1
            return None
        self.cache[src] = None
        try:
            target = self._asset(src)
            if not target:
                return None
            limit = min(self.remaining, MAX_BYTES)
            if target.stat().st_size > limit:
                raise ValueError('超过体积上限')
            with target.open('rb') as stream:
                data = stream.read(limit+1)
            self.remaining -= len(data)
            if len(data) > limit:
                raise ValueError('超过体积上限')
            proof = decode_product_image(data)
            proof.update(file=target.name[:200], capture_hash=capture_hash)
            self.cache[src] = proof
            return proof
        except ImportError:
            self.errors['未安装 Pillow，未解码本地图片'] = 1
        except Exception as exc:
            # A bad, missing or unsupported thumbnail cannot invalidate a good price.
            message = '本地图片不可用或已过滤（' + type(exc).__name__ + '）'
            self.errors[message] = self.errors.get(message, 0) + 1
        return None
