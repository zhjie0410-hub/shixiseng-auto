"""把 HTML 解析成结构化字段（列表页 / 详情页）。

与 site.py 里的 JS 抽取逻辑一一对应：浏览器后端和纯 HTTP 后端最终都产出同样的字典，
上层的打分、入库、报表完全不关心数据是从哪条路径来的。
"""

from __future__ import annotations

import re

from . import minidom, site


def _text(node: minidom.Node | None) -> str:
    return node.clean_text() if node else ""


def _first_text(root: minidom.Node, cls: str) -> str:
    return _text(root.find(cls=cls))


def parse_list(html: str) -> list[dict]:
    """列表页 -> [{job_id,title,company,city,tags,href}]"""
    root = minidom.parse(html)
    cards: list[dict] = []
    for item in root.find_all(cls="intern-item"):
        job_area = item.find(cls="intern-detail__job")
        company_area = item.find(cls="intern-detail__company")
        title_link = job_area.find(cls="title") if job_area else None
        company_link = company_area.find(cls="title") if company_area else None
        city_node = job_area.find(cls="city") if job_area else None
        # 公司那一栏的 tip 是「行业 / 规模」，例如「互联网/游戏/软件 / 1000-9999人」
        industry = ""
        if company_area:
            tip = company_area.find(cls="tip")
            if tip:
                spans = [
                    node.clean_text()
                    for node in tip.find_all(tag="span")
                    if node.clean_text() and node.clean_text() not in {"/", "|"}
                ]
                industry = spans[0] if spans else ""
        cards.append(
            {
                "job_id": site.normalize_id(item.attrs.get("data-intern-id", "")),
                "title": _text(title_link),
                "href": (title_link.attrs.get("href", "") if title_link else ""),
                "company": _text(company_link),
                "industry": industry,
                "city": site.clean_city(_text(city_node)),
                "tags": [_text(tag) for tag in item.find_all(cls="intern-label")],
            }
        )
    return [card for card in cards if card["job_id"]]


def parse_detail(html: str) -> dict:
    """详情页 -> 岗位正文与要求（薪资、天数在这里是明文）。"""
    root = minidom.parse(html)

    times = [_text(node) for node in root.find_all(cls="job_time")]
    good = root.find(cls="job_good_list")
    description_node = root.find(cls="job_detail")
    description = description_node.text() if description_node else ""
    description = re.sub(r"[ \t]+", " ", description).strip()

    apply_button = None
    for node in root.find_all(cls="resume_apply"):
        apply_button = node
        break

    return {
        "title": _first_text(root, "new_job_name"),
        "salary": _first_text(root, "job_money"),
        "city": (root.find(cls="job_position").attrs.get("title", "") if root.find(cls="job_position") else "")
        or _first_text(root, "job_position"),
        "address": _first_text(root, "com_position"),
        "degree": _first_text(root, "job_academic"),
        "week": _first_text(root, "job_week"),
        "times": times,
        "published": site.parse_published(_first_text(root, "job_date")),
        "tags": [_text(node) for node in good.find_all(tag="span")] if good else [],
        "description": description,
        "company": _first_text(root, "com-name"),
        "apply_text": _text(apply_button),
    }


BLOCK_MARKERS = (
    "acw_sc__v2",
    "请开启JavaScript",
    "访问过于频繁",
    "安全验证",
    "captcha",
    "网络环境存在风险",
)


def detect_block(html: str) -> str | None:
    """识别被反爬拦截 / 需要验证的页面，返回原因；正常返回 None。"""
    if not html:
        return "响应为空"
    lowered = html.lower()
    for marker in BLOCK_MARKERS:
        if marker.lower() in lowered:
            return f"页面命中风控特征「{marker}」"
    if 'class="intern-item"' not in html and "intern-item" not in html:
        return "页面里没有岗位卡片，可能被拦截或搜索无结果"
    return None
