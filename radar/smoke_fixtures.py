"""Synthetic HTML, JSON Feed and JSON files for offline tests only.

Temporary files exercise the real adapters. No seller's text or photograph is
bundled. Platform host names exercise the URL allowlist. Identifiers are made
up. Never follow these URLs, submit this data or merge it into a user's store.
"""
from contextlib import contextmanager
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .model import PROJECT_PLATFORM
from .project_results import SOURCE
from .public_feed import FEED_URL, HOME_URL

STAMP = "2025-02-10T11:00:00+00:00"
EARLIER = "2025-02-09T11:00:00+00:00"
LABEL = "【离线模拟】"


def _write(path, obj):
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2)
    data = (text + "\n").encode("utf-8")
    path.write_bytes(data)
    return sha256(data).hexdigest()


def _goofish(directory):
    # The 17 unambiguous base-model quotes give independent quartile oracles.
    group = [12, 45, 47, 49, 50, 51, 52, 54, 55, 56, 59, 61, 63, 65, 67, 68, 120]
    rows = {i: ("罗技 G304 鼠标", str(price)) for i, price in enumerate(group, 1)}
    rows.update({
        18: ("罗技 G304 海外版鼠标", "60.41"),
        19: ("罗技 G304 国行鼠标", "9.60"),
        20: ("罗技 G304 改装鼠标", "49.99"),
        21: ("罗技 GPW 二代鼠标", "82"),
        22: ("罗技 GPW 四代鼠标", "92"),
        23: ("雷柏 VT2 鼠标普通版，不是max", "46"),
        24: ("高仿罗技 G304 鼠标", "12"),
        25: ("罗技 G304 鼠标外壳打包", "4"),
        26: ("罗技 G304 鼠标滚轮失灵", "9"),
        27: ("罗技 G304 鼠标缺接收器", "18"),
        28: ("罗技 G102 鼠标无维修", "44"),
        29: ("罗技 G304 鼠标", "39"),
        30: ("罗技 G102 鼠标", "59"),
        31: ("罗技 G304 鼠标测试勿拍", "1"),
        32: ("罗技 G304 鼠标定金", "5"),
        33: ("罗技 G304 鼠标仅裸机", "27"),
    })
    for i in range(34, 62):
        rows[i] = (f"通用键盘 样式 {i}", str(2 * i))

    def url(i):
        return f"https://www.goofish.com/item?id=9900000000000000{i:02d}&amp;categoryId=0"

    def image(i):
        filename = f"photo-{i}.jpg" if i <= 10 else "tps-2-2.png"
        return f'<img class="image--fixture" src="https://img.example.invalid/{filename}">'

    def card(i):
        text, price = rows[i]
        note = '<span class="price-desc--f">另示 66 元</span>' if i == 30 else ""
        return (f'<a href="{url(i)}"><b class="main-title--f">{LABEL}{text}</b>'
                f'<span class="price-wrap--f"><span>¥</span>{price}</span>{note}{image(i)}</a>')

    # Duplicate 2 tests that a dated detail wins over a weaker card, in either order.
    outputs = []
    pages = [
        ("A_G304.html", 2, STAMP, [i for i in range(1, 33) if i not in (2, 29)]),
        ("B_sold.html", 29, EARLIER, [2, *range(33, 62)]),
    ]
    for name, number, stamp, cards in pages:
        text, price = rows[number]
        title = LABEL + text
        state = "立即购买" if number == 2 else "已售"
        html = (f'<!doctype html><html><head><meta name="radar-source-url" content="{url(number)}">'
                f'<meta name="radar-observed-at" content="{stamp}"><title>{title}_闲鱼</title></head>'
                f'<body><div class="item-main-container--f"><span class="symbol--f">¥</span>'
                f'<span class="price--f">{price}</span><span class="desc--f">{title} 仅自提</span>'
                f'<span class="item-user-info-label--f">吉安</span><button>{state}</button>'
                f'{image(number)}</div>' + "\n".join(map(card, cards)) + '</body></html>')
        outputs.append(dict(file=name, sha256=_write(directory / name, html), records=len(cards) + 1))
    _write(directory / "sources.json", outputs)


def _topics(directory):
    # Fixed publication times differ from both filesystem time and simulated observation.
    offers = [
        ("惠普 战 66 五代 R5-5625U 笔记本", 2100, ""),
        ("联想笔记本", 2400, "已出"),
        ("贝尔金扩展坞", 166, "已出"),
        ("掌机", 1699, ""),
        ("显示器打包", 500, "已出"),
        ("平板电脑", 1600, "降价"),
        ("苹果 MacBook Pro M3 笔记本", 8050, ""),
        ("TP-LINK 路由器 1台", 450, ""),
        ("联想主机", 5050, "已出"),
        ("显示器", 4000, "改价"),
        ("金士顿内存条", 760, "调价"),
        ("机械键盘", 400, "降价"),
    ]
    topics, feed = [], dict(feed_url=FEED_URL, home_page_url=HOME_URL, items=[])
    for i, (name, price, reply) in enumerate(offers, 1):
        url = f"https://www.v2ex.com/t/9800000000{i:02d}"
        published = f"2025-02-03T07:{i:02d}:00+00:00"
        title = LABEL + "出" + name
        quote = f"{price} 元"
        body = ("<p>购入价 645 元。</p>" if i == 5 else "") + f"<p>{quote}</p>"
        if i <= 4:
            feed["items"].append(dict(url=url, title=title, content_html=body, date_published=published))
        update = ('<div data-reply-id="1"><b class="badge op">OP</b>'
                  f'<div class="reply_content">{reply}</div></div>') if reply else ""
        html = (f'<!doctype html>\n<!-- saved from url=({len(url):04d}){url} -->\n'
                f'<html><head><meta property="og:url" content="{url}">'
                f'<meta property="article:tag" content="all4all">'
                f'<meta property="article:section" content="二手交易">'
                f'<meta property="article:published_time" content="{published}"></head>'
                f'<body><h1>{title}</h1><div class="topic_content">{body}</div>{update}</body></html>')
        path = f"topic_{i:02d}.html"
        topics.append(dict(excerpt=path, excerpt_sha256=_write(directory / path, html),
                           url=url, first_asking_cents=price * 100, literal=quote, published_at=published,
                           state="已售" if reply == "已出" else "未知", observed_at=STAMP,
                           price_kind="历史挂牌" if reply else "挂牌快照"))
    digest = _write(directory / "feed_excerpt.json", feed)
    _write(directory / "sources.json", dict(synthetic_only=True, details=topics,
           feed=dict(excerpt="feed_excerpt.json", excerpt_sha256=digest, observed_at=EARLIER)))


def _projects(directory):
    facts, html, archive = [], [], []
    for i in range(1, 17):
        number = f"ejy9700000000{i:02d}"
        url = "https://www.ejy365.com/info/" + number
        name = LABEL + ("LED 设备 51项" if i == 2 else f"二手设备组 {i}")
        unit = "元/34个" if i == 3 else "元"
        ask = {1: 236196, 2: 13900, 3: 444000}.get(i, 1500 + 20 * i)
        amount = {2: 92100, 3: 499606}.get(i, ask + 100 if 4 <= i <= 8 else ask)
        valid = i != 16
        first = f"挂牌价： {ask:,.2f} {unit}" if valid else "挂牌价： 未公布"
        last = f"成交价： {amount:,.2f} {unit}"
        html.append(f'<li><div class="title"><a href="{url}">{name}</a></div>'
                    f'<div class="item">{first}</div><div class="item">{last}</div>'
                    f'<div class="pic"><img class="p" data-src="https://img.example.invalid/p{i}.jpg"></div>'
                    f'<a class="state-btn" href="{url}">已成交</a></li>')
        facts.append(dict(external_id=number, url=url, title=name, unit=unit, included=valid,
                          asking_text=first, reported_text=last, asking_yuan=f"{ask:.2f}" if valid else None,
                          project_result_yuan=f"{amount:.2f}", reason="" if valid else "缺少挂牌金额"))
        if valid:
            archive.append(dict(platform=PROJECT_PLATFORM, title=name, external_id=number, url=url,
                                project_unit=unit, asking_price=f"{ask:.2f}", project_price=f"{amount:.2f}",
                                state="已售", price_kind="历史挂牌", source_page=SOURCE,
                                category="二手设备处置项目", source_method="离线模拟项目列表",
                                asking_evidence=first + " | " + last, page_observed_at=STAMP,
                                collected_at=STAMP, observation_time_basis="离线模拟"))
    doc = (f'<!doctype html><html><head><link rel="canonical" href="{escape(SOURCE)}"></head>'
           '<body><ul id="cqjyUl">' + "\n".join(html) + '</ul></body></html>')
    digest = _write(directory / "projects.html", doc)
    _write(directory / "sources.json", dict(synthetic_only=True, excerpt="projects.html",
           excerpt_sha256=digest, records=facts, sample=dict(url=SOURCE, sha256=digest, utc=STAMP)))
    _write(directory / "projects.json", dict(synthetic_only=True, listings=[
        dict(row, capture_hash=digest) for row in archive]))


@contextmanager
def corpus():
    """Generate the corpus inside a private temporary directory, cleaned on exit."""
    with TemporaryDirectory(prefix="radar_synthetic_") as folder:
        root = Path(folder)
        for name, write in (("offers", _goofish), ("topics", _topics), ("lots", _projects)):
            (root / name).mkdir()
            write(root / name)
        yield root
