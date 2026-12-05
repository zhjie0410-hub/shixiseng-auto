"""采集：搜索列表 -> 逐条打开详情 -> 打分 -> 入库。

只用标准库发请求，因此不需要装任何包就能跑。两点刻意的克制：
- 每两次请求之间都有随机间隔，默认单次运行只抓几十个岗位；
- 命中风控特征立刻停止，不重试、不绕过。
"""

from __future__ import annotations

import gzip
import random
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from typing import Callable

from . import htmlsite, site
from .config import Cfg
from .matcher import Job, explain, parse_degree, parse_salary, score_job
from .resume import Resume
from .store import Store

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class Blocked(Exception):
    """站点返回风控/验证页，程序应停止而不是硬闯。"""


class HttpClient:
    def __init__(
        self,
        *,
        timeout: float = 25.0,
        min_delay: float = 2.5,
        max_delay: float = 5.0,
        bypass_proxy: bool = True,
    ):
        self.timeout = timeout
        self.min_delay = min_delay
        self.max_delay = max_delay
        self._jar = CookieJar()
        # 绕过系统代理：Windows 上挂着 Clash 但没启动时，系统代理指向
        # 127.0.0.1:7890 会让所有请求直接 Connection refused
        handlers = [urllib.request.HTTPCookieProcessor(self._jar)]
        if bypass_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)
        self._last = 0.0

    def _polite_wait(self) -> None:
        gap = random.uniform(self.min_delay, self.max_delay)
        elapsed = time.time() - self._last
        if elapsed < gap:
            time.sleep(gap - elapsed)

    def get(self, url: str, *, referer: str = "") -> str:
        self._polite_wait()
        headers = {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept-Encoding": "gzip",
            "Connection": "keep-alive",
        }
        if referer:
            headers["Referer"] = referer
        request = urllib.request.Request(url, headers=headers)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                html = raw.decode("utf-8", "ignore")
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 412, 429):
                raise Blocked(f"HTTP {exc.code}：站点拒绝了请求（多半是访问过快）") from exc
            raise
        except urllib.error.URLError as exc:
            raise Blocked(f"网络请求失败：{exc.reason}") from exc
        finally:
            self._last = time.time()

        # gzip 解压后若还是二进制（极少见），直接放弃这一条
        if "\x00" in html[:200]:
            raise Blocked("返回内容无法解码")
        return html


def build_job(card: dict, detail: dict, cfg: Cfg) -> Job:
    salary_raw = str(detail.get("salary", "") or "")
    if site.is_obfuscated(salary_raw):
        salary_raw = ""  # 字体混淆的薪资不做猜测
    lo, hi = parse_salary(salary_raw)
    job = Job(
        job_id=card["job_id"],
        title=str(detail.get("title") or card.get("title") or ""),
        company=str(detail.get("company") or card.get("company") or ""),
        industry=str(card.get("industry", "") or ""),
        city=site.clean_city(str(detail.get("city") or card.get("city") or "")),
        salary_raw=salary_raw,
        salary_min_day=lo,
        salary_max_day=hi,
        degree=parse_degree(str(detail.get("degree", "") or "")),
        days_per_week=site.parse_days_per_week(str(detail.get("week", "") or "")),
        months=site.parse_months(list(detail.get("times") or [])),
        tags=list(detail.get("tags") or card.get("tags") or []),
        url=site.job_url(card["job_id"]),
        published=str(detail.get("published", "") or ""),
        description=str(detail.get("description", "") or ""),
    )
    if not job.title:
        job.title = card.get("title", "")
    return job


def collect(
    cfg: Cfg,
    store: Store,
    resume: Resume,
    *,
    keywords: list[str] | None = None,
    pages: int | None = None,
    max_details: int | None = None,
    refresh: bool = False,
    publish_time: str | None = None,
    only_title: list[str] | None = None,
    company: str | None = None,
    must_have: list[str] | None = None,
    must_have_any: list[str] | None = None,
    client: HttpClient | None = None,
    on_job: Callable[[Job], None] | None = None,
) -> list[Job]:
    """采集并入库，返回本轮新增/更新的岗位（按分数降序）。

    publish_time: 站点自带的时间筛选，"7"=一周内 / "3"=三天内 / "1"=一天内
    only_title:   只给标题包含这些词之一的岗位抓详情（列表页标题有字体混淆，
                  但常用词基本没被换掉，用来省请求足够）
    company:      只保留公司名含该词的岗位；同时把它当作搜索词（站点按公司名能搜到）
    must_have:    JD 正文必须含其一（用来按"专业名称"筛，如 统计学/应用统计/数学）
    """
    search = cfg.section("search")
    # 关键词搜索是否只保留大厂（search.only_big_companies）
    only_big = bool(search.get("only_big_companies", False))
    if company and not keywords:
        # 站点搜索会匹配公司名，所以"只搜这家公司"直接用公司名当关键词
        keywords = [company]
    keywords = keywords or [str(k) for k in search.get("keywords", [])]
    pages = pages or int(search.get("pages", 3))
    if must_have:
        cfg.raw.setdefault("match", {})["must_have"] = list(must_have)
        print(f"JD 必须全部包含：{must_have}")
    if must_have_any:
        cfg.raw.setdefault("match", {})["must_have_any"] = list(must_have_any)
        print(f"JD 命中任一即可：{must_have_any}")
    client = client or HttpClient(
        min_delay=2.0, max_delay=4.5,
        bypass_proxy=bool(cfg.get("network.bypass_proxy", True)),
    )

    known = store.known_ids()
    gathered: list[Job] = []
    details_done = 0

    for keyword in keywords:
        print(f"\n== 关键词「{keyword}」 ==")
        for page in range(1, pages + 1):
            url = site.search_url(
                keyword=keyword,
                page=page,
                city=str(search.get("city", "全国")),
                type_=str(search.get("type", "intern")),
                degree=str(search.get("degree", "")),
                months=str(search.get("months", "")),
                days=str(search.get("days", "")),
                salary=str(search.get("salary", "-0")),
                official=str(search.get("official", "")),
                publish_time=publish_time if publish_time is not None else str(search.get("publish_time", "")),
                sort_type=str(search.get("sort_type", "")),
            )
            print(f"[列表] 第 {page} 页 {url}")
            html = client.get(url, referer=f"{site.BASE}/interns")
            cards = htmlsite.parse_list(html)

            if not cards:
                reason = htmlsite.detect_block(html)
                if reason and "没有岗位卡片" not in reason:
                    raise Blocked(reason)
                print("      这一页没有岗位了，结束该关键词的分页")
                break

            fresh = [card for card in cards if refresh or card["job_id"] not in known]
            print(f"      本页 {len(cards)} 个岗位，其中 {len(fresh)} 个是新岗位")

            if only_big:
                before_b = len(fresh)
                big_names = [str(n) for n in (cfg.get("match.big_company_names", []) or [])]
                fresh = [
                    card for card in fresh
                    if any(n and n.lower() in (card.get("company") or "").lower() for n in big_names)
                ]
                print(f"      只留大厂 {len(fresh)}/{before_b} 个")

            if company:
                before_c = len(fresh)
                fresh = [card for card in fresh if company in (card.get("company") or "")]
                print(f"      公司名含「{company}」的 {len(fresh)}/{before_c} 个")

            if only_title:
                before = len(fresh)
                fresh = [
                    card for card in fresh
                    if any(word and word in card["title"] for word in only_title)
                ]
                print(f"      标题含 {only_title} 的 {len(fresh)}/{before} 个，其余跳过（省请求）")

            # 已知岗位也顺手刷新一下列表页字段（行业/公司名），不额外发请求
            fresh_ids = {card["job_id"] for card in fresh}
            for card in cards:
                if card["job_id"] in known and card["job_id"] not in fresh_ids:
                    store.update_card(card)

            if not fresh:
                continue

            for card in fresh:
                if max_details is not None and details_done >= max_details:
                    print(f"      已达到本次详情抓取上限 {max_details}，停止")
                    return sorted(gathered, key=lambda job: -job.score)
                try:
                    detail_html = client.get(card["href"] or site.job_url(card["job_id"]), referer=url)
                except Blocked:
                    raise
                except Exception as exc:  # 单条失败不影响整体
                    print(f"      ! 详情抓取失败 {card['job_id']}：{exc}")
                    continue
                details_done += 1
                detail = htmlsite.parse_detail(detail_html)
                job = build_job(card, detail, cfg)
                score_job(job, resume, cfg)
                store.upsert_job(job)
                known.add(job.job_id)
                gathered.append(job)
                if on_job:
                    on_job(job)
                else:
                    print("      " + explain(job).replace("\n", "\n      "))

    return sorted(gathered, key=lambda job: -job.score)


def summarise(gathered: list[Job]) -> str:
    if not gathered:
        return "本轮没有新增岗位。"
    usable = [job for job in gathered if job.verdict != "跳过"]
    lines = [
        f"本轮新增 {len(gathered)} 个岗位，其中 {len(usable)} 个值得投。",
        "分数最高的几条：",
    ]
    for job in sorted(gathered, key=lambda item: -item.score)[:8]:
        lines.append(f"  {job.score:5.1f}  [{job.verdict}]  {job.one_line()}")
    return "\n".join(lines)
