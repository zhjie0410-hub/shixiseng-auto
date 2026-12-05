"""从"公司的在招职位列表"直接扫岗位（相当于点进公司主页看实习职位）。

外层关键词搜索只能搜到公司的一部分岗位（实习僧的搜索是模糊匹配 + 有截断）；
点进公司主页的「实习职位」标签页，能看到该公司的全部实习岗。实测快手：
外层关键词搜「快手」= 60 个，公司主页 = 425 个。

这条路径用到的接口（2026-11 实测）：

  1) 从任意岗位详情页拿公司 id
     GET https://www.shixiseng.com/intern/inn_xxx  → 页面 JS 里 k.cuuid="com_xxx"

  2) 公司实习岗位列表（分页）
     GET /proxy-prefix/new-intern-api-host/api/interns/v3.0/company/interns/wxz
         ?uuid=com_xxx&type=全部&page=1&pagesize=10&intention=0
     → {"code":100,"msg":{"data":[{"name","uuid","salary_desc","city","day",
                                   "month_num","degree","refresh_time","is_xz"}],
                          "total":425,"pageNumber":1}}

公司页上的岗位标题是**明文**（不像搜索列表页那样被字体混淆），
所以可以直接按标题筛，不用先抓详情。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

COMPANY_JOBS_API = (
    "https://www.shixiseng.com/proxy-prefix/new-intern-api-host/api/interns/v3.0/company/interns/wxz"
)
COM_UUID_RE = re.compile(r'cuuid="(com_[a-z0-9]{6,})"|c_uuid:"(com_[a-z0-9]{6,})"')


@dataclass
class CompanyJob:
    job_id: str
    title: str
    salary_desc: str = ""
    city: str = ""
    days_per_week: int | None = None
    months: int | None = None
    degree: str = ""
    published: str = ""

    def to_card(self, company: str, industry: str = "") -> dict:
        """转成 collector 里用的卡片结构，方便复用详情抓取和打分。"""
        return {
            "job_id": self.job_id,
            "title": self.title,
            "href": f"https://www.shixiseng.com/intern/{self.job_id}",
            "company": company,
            "industry": industry,
            "city": self.city,
            "tags": [],
        }


def resolve_com_uuid(request_ctx, job_url: str) -> str:
    """从一个岗位详情页里挖出公司 id（com_xxx）。"""
    try:
        response = request_ctx.get(job_url, headers={"referer": "https://www.shixiseng.com/"}, timeout=20000)
        html = response.text()
    except Exception:
        return ""
    match = COM_UUID_RE.search(html)
    if not match:
        # 兜底：页面里任意一处 com_ 串
        fallback = re.search(r"(com_[a-z0-9]{8,})", html)
        return fallback.group(1) if fallback else ""
    return match.group(1) or match.group(2) or ""


def _parse_int(value) -> int | None:
    match = re.search(r"\d+", str(value or ""))
    return int(match.group()) if match else None


def list_company_jobs(
    request_ctx,
    com_uuid: str,
    *,
    pagesize: int = 50,
    max_pages: int = 20,
    referer: str = "",
    verbose: bool = True,
) -> list[CompanyJob]:
    """把公司「实习职位」列表翻完，返回全部岗位（标题是明文）。"""
    out: list[CompanyJob] = []
    total: int | None = None
    headers = {"referer": referer or f"https://www.shixiseng.com/com/{com_uuid}"}

    for page in range(1, max_pages + 1):
        url = (
            f"{COMPANY_JOBS_API}?build_time={int(time.time() * 1000)}"
            f"&uuid={com_uuid}&type=%E5%85%A8%E9%83%A8&page={page}&pagesize={pagesize}&intention=0"
        )
        try:
            payload = request_ctx.get(url, headers=headers, timeout=20000).json()
        except Exception as exc:
            if verbose:
                print(f"      第 {page} 页请求失败：{exc}")
            break
        msg = payload.get("msg") or {}
        items = msg.get("data") or []
        if total is None:
            total = msg.get("total")
            if verbose:
                print(f"      公司共 {total} 个实习岗位（每页 {pagesize}）")
        if not items:
            break
        for item in items:
            out.append(
                CompanyJob(
                    job_id=str(item.get("uuid") or ""),
                    title=str(item.get("name") or ""),
                    salary_desc=str(item.get("salary_desc") or ""),
                    city=str(item.get("city") or ""),
                    days_per_week=_parse_int(item.get("day")),
                    months=_parse_int(item.get("month_num")),
                    degree=str(item.get("degree") or ""),
                    published=str(item.get("refresh_time") or "")[:10],
                )
            )
        if total and page * pagesize >= int(total):
            break
        time.sleep(0.6)  # 温柔一点

    return [job for job in out if job.job_id and job.title]
