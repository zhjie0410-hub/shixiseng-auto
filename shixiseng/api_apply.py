"""走接口投递：不点页面、不跳转，纯 XHR。

这是从真实点击里抓出来的两个接口（2026-11 实测）：

1) 拿投递选项（含简历分组、默认到岗时间等）
   GET  https://www.shixiseng.com/proxy-prefix/new-deliver-api-host/api/deliver/v3.0/deliver/options?inuuid=<inn_id>
   -> {"code":100,"msg":{"can_deliver":true,"days":5,"report_time":"1周内",
                         "internship_time":"3-6个月","tip_text":"投个简历",
                         "resume":[{"group_uuid":"grp_xxx","stype":"online","resume_name":"在线简历",...},
                                   {"group_uuid":"grp_yyy","stype":"attach","resume_name":"附件简历",...}]}}

2) 真正投递
   POST https://www.shixiseng.com/proxy-prefix/new-deliver-api-host/api/deliver/v3.0/deliver
   body {"days":"5","group_uuid":"grp_yyy","internship_time":"3-6个月","inuuid":"inn_xxx",
         "report_time":"1周内","stype":"attach","position":"pc_default","act":"","deliver_type":null}

`group_uuid` 不是公司的 id，是**简历分组**的 id：在线简历一个、附件简历一个。
`stype` 决定投哪份：attach=附件简历，online=在线简历。

请求仍然走浏览器上下文（Playwright 的 context.request），因为这样会自动带上登录 Cookie、
Referer 和 Chromium 的 TLS 指纹——比手搓 urllib 更接近真人请求，也不做任何页面操作。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

DELIVER_BASE = "https://www.shixiseng.com/proxy-prefix/new-deliver-api-host/api/deliver/v3.0"
OPTIONS_URL = f"{DELIVER_BASE}/deliver/options"
DELIVER_URL = f"{DELIVER_BASE}/deliver"

RESUME_TYPE_ALIAS = {
    "attach": "attach",
    "attachment": "attach",
    "附件": "attach",
    "附件简历": "attach",
    "online": "online",
    "在线": "online",
    "在线简历": "online",
}

SUCCESS_CODES = {0, 100, 200}


class ApiAuthError(Exception):
    """接口返回未登录（Cookie 失效），需要重新 login。"""


@dataclass
class DeliverOptions:
    ok: bool
    can_deliver: bool = False
    tip_text: str = ""
    days: int | None = None
    report_time: str = ""
    internship_time: str = ""
    resumes: list[dict] = None  # type: ignore[assignment]
    message: str = ""

    def __post_init__(self) -> None:
        if self.resumes is None:
            self.resumes = []


def _headers(job_url: str) -> dict[str, str]:
    return {
        "content-type": "application/json;charset=UTF-8",
        "origin": "https://www.shixiseng.com",
        "referer": job_url,
    }


def resolve_resume_type(value: str) -> str:
    return RESUME_TYPE_ALIAS.get(str(value or "").strip().lower(), "attach")


BUTTON_RE = re.compile(r'class="[^"]*resume_apply[^"]*"[^>]*>\s*([^<]{1,16})')


def is_applied(request_ctx, job) -> bool:
    """查详情页的按钮文字：已投递 / 投个简历。

    注意：deliver/options 里的 can_deliver 字段**不能**用来判断"投过没有"
    （实测投成功后它仍然返回 true），只有详情页按钮文字是准的。
    """
    try:
        response = request_ctx.get(
            job.url, headers={"referer": "https://www.shixiseng.com/"}, timeout=20000
        )
        html = response.text()
    except Exception:
        return False
    match = BUTTON_RE.search(html)
    return bool(match and "已投递" in match.group(1))


def fetch_options(request_ctx, job_id: str, job_url: str) -> DeliverOptions:
    """查这个岗位能不能投、以及有哪些简历可选。"""
    url = f"{OPTIONS_URL}?inuuid={job_id}"
    try:
        response = request_ctx.get(url, headers=_headers(job_url), timeout=20000)
    except Exception as exc:  # 网络层失败
        return DeliverOptions(ok=False, message=f"请求失败：{exc}")

    if response.status in (401, 403):
        return DeliverOptions(ok=False, message="未登录或登录态失效")
    try:
        payload = response.json()
    except Exception:
        return DeliverOptions(ok=False, message=f"返回不是 JSON（HTTP {response.status}）")

    msg = payload.get("msg")
    if not isinstance(msg, dict):
        return DeliverOptions(ok=False, message=str(payload.get("msg") or payload)[:200])

    return DeliverOptions(
        ok=True,
        can_deliver=bool(msg.get("can_deliver")),
        tip_text=str(msg.get("tip_text") or ""),
        days=msg.get("days"),
        report_time=str(msg.get("report_time") or ""),
        internship_time=str(msg.get("internship_time") or ""),
        resumes=list(msg.get("resume") or []),
        message=str(msg.get("tip_text") or ""),
    )


def pick_resume(options: "DeliverOptions", resume_type: str, *, allow_fallback: bool = False) -> dict | None:
    """挑简历：优先要的类型；它不可投时是否退到别的类型由 allow_fallback 决定。"""
    want = resolve_resume_type(resume_type)
    deliverable = [item for item in options.resumes if item.get("deliver_able")]
    for item in deliverable:
        if str(item.get("stype") or "").lower() == want:
            return item
    if allow_fallback and deliverable:
        return deliverable[0]
    return None


def deliver(request_ctx, job, options: DeliverOptions, resume_type: str, *, cfg=None) -> tuple[bool, str, dict]:
    """真正投递。返回 (是否成功, 说明, 原始响应)。"""
    allow_fallback = bool(getattr(cfg, "get", lambda *a, **k: False)("apply.resume_fallback", False)) if cfg else False
    resume = pick_resume(options, resume_type, allow_fallback=allow_fallback)
    if not resume:
        wanted = "附件简历" if resolve_resume_type(resume_type) == "attach" else "在线简历"
        tip = options.tip_text or "该岗位当前不可投"
        return False, f"{wanted}不可投（站点提示：{tip}）", {"options": {"tip_text": tip}}

    days = ""
    report_time = ""
    internship_time = ""
    if cfg is not None:
        days = str(cfg.get("apply.deliver_days", "") or "")
        report_time = str(cfg.get("apply.deliver_report_time", "") or "")
        internship_time = str(cfg.get("apply.deliver_internship_time", "") or "")

    payload = {
        "days": days or str(options.days or 5),
        "group_uuid": resume.get("group_uuid", ""),
        "internship_time": internship_time or options.internship_time or "3-6个月",
        "inuuid": job.job_id,
        "report_time": report_time or options.report_time or "1周内",
        "stype": str(resume.get("stype") or "attach"),
        "position": "pc_default",
        "act": "",
        "deliver_type": None,
    }
    try:
        response = request_ctx.post(
            DELIVER_URL, data=json.dumps(payload, ensure_ascii=False), headers=_headers(job.url), timeout=20000
        )
    except Exception as exc:
        return False, f"投递请求失败：{exc}", {}

    try:
        data = response.json()
    except Exception:
        return False, f"投递返回不是 JSON（HTTP {response.status}）", {}

    code = data.get("code")
    message = str(data.get("msg") or data.get("message") or "")
    deliver_uuid = ""
    if isinstance(data.get("msg"), dict):
        message = str(data["msg"].get("cont") or "")
        deliver_uuid = str(data["msg"].get("deliver_uuid") or "")

    # 只看 code 不够（实测 code=100 也可能只是"已受理"），要看到 deliver_uuid 或"成功"字样
    ok = code in SUCCESS_CODES and bool(deliver_uuid or "成功" in message)
    label = f"投递成功（{resume.get('resume_name') or payload['stype']}，{deliver_uuid or '无单号'}）" if ok else f"投递失败：{code} {message}"
    return ok, label, {"request": payload, "response": data}


def apply_via_api(request_ctx, cfg, job, *, dry_run: bool) -> tuple[str, dict]:
    """给 run_apply 用的薄封装。返回 (状态字符串, 原始响应)，状态和浏览器路径同一套。"""
    # 先用详情页按钮判断有没有投过（options 的 can_deliver 不可靠）
    if is_applied(request_ctx, job):
        return "already", {}

    options = fetch_options(request_ctx, job.job_id, job.url)
    if not options.ok:
        if "未登录" in options.message or "401" in options.message:
            raise ApiAuthError(options.message)
        print(f"      接口预检失败：{options.message}")
        return "failed", {"reason": f"接口预检失败：{options.message}"}

    resume_type = str(cfg.get("apply.resume_type", "attachment") or "attachment")
    allow_fallback = bool(cfg.get("apply.resume_fallback", False))
    resume = pick_resume(options, resume_type, allow_fallback=allow_fallback)

    if dry_run:
        if resume:
            print(f"      试运行：可以投递（{resume.get('resume_name')}），本次不发送")
            return "dry_run", {}
        tip = options.tip_text or "没有可投的简历"
        print(f"      试运行：投不了（{tip}）")
        return "failed", {"reason": tip}

    ok, note, raw = deliver(request_ctx, job, options, resume_type, cfg=cfg)
    print(f"      {note}")
    # 接口的真实返回一律打出来：判断"成功"不能只看 code
    if raw.get("response") is not None:
        print(f"      服务端返回：{json.dumps(raw['response'], ensure_ascii=False)[:400]}")
    if not ok:
        raw = dict(raw or {})
        raw.setdefault("reason", note)
    return ("sent" if ok else "failed"), raw
