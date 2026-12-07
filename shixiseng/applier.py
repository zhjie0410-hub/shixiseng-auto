"""投递：用真实浏览器打开岗位详情页，点"投个简历"，处理弹窗，确认投递。

这一层必须用浏览器，因为投递需要登录态、页面 token 和前端交互，
直接拼请求既不可靠也容易触发风控。

默认策略是"逐条人工确认"（apply.mode=confirm）：
每投一份都会把岗位打出来，你按 y 才真正点下去。
只有把 apply.enabled 打开、mode 改成 auto，才会自动连投。
"""

from __future__ import annotations

import os

import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from . import site
from .api_apply import ApiAuthError, apply_via_api as api_apply_func
from .config import PROJECT_ROOT, Cfg
from .humanize import pause
from .matcher import Job
from .resume import Resume
from .store import Store


class LoginRequired(Exception):
    """未登录，或登录态失效。"""


class RiskBlocked(Exception):
    """命中风控/验证，需要人工介入。"""


class Trace:
    """记录投递过程中真正发生的 POST 请求和弹窗结构。

    目的：第一次投通之后，把"点投递时到底调了哪个接口、弹窗长什么样"落到
    data/apply-trace/ 里，以后再改代码/页面改版就有依据，不用重新猜。
    只记录 URL、请求体（截断）和状态码，不记录 Cookie。
    """

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.dialogs_saved: set[str] = set()

    def attach(self, page) -> None:
        def on_request(request):
            try:
                if request.method != "POST":
                    return
                entry = {"url": request.url, "post": (request.post_data or "")[:600]}
                self.requests.append(entry)
            except Exception:
                pass

        try:
            page.on("request", on_request)
        except Exception:
            pass

    def save_dialog(self, page, job_id: str, out_dir: Path) -> Path | None:
        if job_id in self.dialogs_saved:
            return None
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"dialog-{job_id}.html"
            path.write_text(page.content(), encoding="utf-8")
            self.dialogs_saved.add(job_id)
            return path
        except Exception:
            return None

    def dump(self, out_dir: Path) -> Path | None:
        if not self.requests:
            return None
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            path = out_dir / f"requests-{stamp}.json"
            path.write_text(
                json.dumps(self.requests, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return path
        except Exception:
            return None


def require_playwright():
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 取决于本机环境
        raise SystemExit(
            "投递功能需要 Playwright：\n"
            "  1) .venv\\Scripts\\python -m pip install -r requirements.txt\n"
            "  2) .venv\\Scripts\\python -m playwright install chromium\n"
            "（采集功能不受影响，不需要浏览器。）"
        ) from exc


def _state_from_env() -> dict | None:
    """从环境变量读登录态（GitHub Actions 用）。

    约定：环境变量 SHIXISENG_STATE 存一段 JSON：
        {"cookies": [...], "localStorage": {"sxsToken": "..."}}
    cookies 用 Playwright 的 add_cookies 格式（name/value/domain/path）。
    """
    raw = os.environ.get("SHIXISENG_STATE", "").strip()
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except Exception as exc:
        print(f"⚠️ SHIXISENG_STATE 不是合法 JSON（{exc}），改用本地 profile")
        return None
    if not isinstance(state, dict) or not state.get("cookies"):
        print("⚠️ SHIXISENG_STATE 缺少 cookies 字段，改用本地 profile")
        return None
    print(f"登录态：从环境变量注入（cookie {len(state['cookies'])} 条）")
    return state


@contextmanager
def browser_session(cfg: Cfg) -> Iterator["object"]:
    require_playwright()
    from playwright.sync_api import sync_playwright

    profile = cfg.path_of("browser.profile_dir")
    profile.mkdir(parents=True, exist_ok=True)
    # 浏览器通道：config 优先，但允许环境变量覆盖（云端用 chromium，本机用 msedge）
    configured = str(cfg.get("browser.channel", "") or "")
    env_channel = (os.environ.get("BROWSER_CHANNEL") or "").strip()
    if env_channel:
        configured = env_channel
    if configured.lower() in ("chromium", "bundled", "none", "default"):
        configured = ""   # 空 = 用 playwright 自带 chromium
    # 没装 Playwright 自带 chromium 时，退而使用本机的 Edge / Chrome
    channels = [configured] if configured else ["", "msedge", "chrome"]

    env_state = _state_from_env()

    with sync_playwright() as play:
        context = None
        last_error: Exception | None = None

        if env_state:
            # 云端模式：普通 context + 注入 cookie/localStorage，不依赖本机 profile
            channel = configured or "chromium"
            try:
                browser = play.chromium.launch(
                    channel=None if channel == "chromium" else channel,
                    headless=True,
                    args=["--no-proxy-server", "--disable-blink-features=AutomationControlled"],
                )
            except Exception as exc:
                raise SystemExit(f"启动浏览器失败：{exc}") from exc
            context = browser.new_context(
                locale=str(cfg.get("browser.locale", "zh-CN")),
                viewport={"width": 1440, "height": 900},
            )
            cookies = []
            for c in env_state.get("cookies") or []:
                item = {k: c[k] for k in ("name", "value", "domain", "path") if k in c}
                if item.get("name") and item.get("domain"):
                    cookies.append(item)
            context.add_cookies(cookies)
            ls = env_state.get("localStorage") or {}
            if ls:
                script = "try{const o=" + json.dumps(ls, ensure_ascii=False) + ";for(const k in o){localStorage.setItem(k,o[k]);}}catch(e){}"
                context.add_init_script(script)
            page = context.new_page()
            page.set_default_timeout(int(cfg.get("browser.timeout_ms", 30000)))
            try:
                yield page
            finally:
                try:
                    context.close()
                finally:
                    browser.close()
            return
        for channel in channels:
            kwargs = {
                "user_data_dir": str(profile),
                "headless": bool(cfg.get("browser.headless", False)),
                "locale": str(cfg.get("browser.locale", "zh-CN")),
                "slow_mo": int(cfg.get("browser.slow_mo_ms", 0) or 0),
                "viewport": {"width": 1440, "height": 900},
                "args": ["--disable-blink-features=AutomationControlled"]
                + (["--no-proxy-server"] if bool(cfg.get("network.bypass_proxy", True)) else []),
            }
            if channel:
                kwargs["channel"] = channel
            try:
                context = play.chromium.launch_persistent_context(**kwargs)
                print(f"浏览器：{'内置 chromium' if not channel else channel}")
                break
            except Exception as exc:
                last_error = exc
                continue

        if context is None:
            raise SystemExit(
                "启动浏览器失败：{}\n"
                "请先执行一次：.venv\\Scripts\\python -m playwright install chromium\n"
                "或在 config.json 里把 browser.channel 设为 \"msedge\"（用本机 Edge，不用下载）。".format(last_error)
            )

        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(int(cfg.get("browser.timeout_ms", 30000)))
        try:
            yield page
        finally:
            context.close()


def login_state(page) -> dict:
    try:
        return page.evaluate(site.JS_LOGIN_HINT) or {}
    except Exception:
        return {}


def is_logged_in(state: dict) -> bool:
    """未登录时页面一定有"登录/注册"入口，且点投递会弹登录浮层。

    取不到状态（页面还没加载完 / 读取失败）时按"未登录"处理：
    多问一次登录总比盲点投递安全。
    """
    if not state:
        return False
    if state.get("login_overlay"):
        return False
    if state.get("login_button"):
        return False
    return True


def ensure_login(page, cfg: Cfg) -> None:
    page.goto(f"{site.BASE}/", wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    state = login_state(page)
    if is_logged_in(state):
        print("已检测到登录状态。")
        return

    print(
        "\n检测到还没登录。请在弹出的浏览器窗口里完成登录"
        "（短信 / 密码 / 扫码都可以），登录后回到这里按回车继续。\n"
        "登录信息会保存在 browser.profile_dir 里，下次不用再登。"
    )
    try:
        input("登录完成后按回车继续…")
    except EOFError:
        print("（没有交互输入，继续）")

    state = login_state(page)
    if not is_logged_in(state):
        print(
            "仍然没有检测到登录态。如果页面右上角已经显示你的账号，可以直接继续，"
            "投递时程序会再判断一次；否则请重新登录。"
        )


def render_message(cfg: Cfg, job: Job, resume: Resume) -> str:
    template = str(cfg.get("apply.message", "") or "")
    profile = cfg.section("profile")
    matched = "、".join([tag for tag in job.tags[:3]]) or "SQL"
    values = {
        "title": job.title,
        "company": job.company,
        "city": job.city,
        "degree": profile.get("degree", ""),
        "graduate_year": profile.get("graduate_year", ""),
        "days_per_week": profile.get("days_per_week", ""),
        "months": profile.get("months", ""),
        "match_skills": matched,
    }
    try:
        text = template.format(**values)
    except (KeyError, ValueError):
        text = template
    return text[:300]


def _has_any_text(page_text: str, words: tuple[str, ...]) -> bool:
    return any(word in page_text for word in words)


def _dialog_info(page) -> list[dict]:
    try:
        return page.evaluate(site.JS_DIALOG) or []
    except Exception:
        return []


def _page_text(page) -> str:
    try:
        return page.evaluate("() => (document.body.innerText || '').slice(0, 4000)")
    except Exception:
        return ""


def _click_confirm(page) -> bool:
    """在弹窗里点确认。投递弹窗的按钮是 .common-deliver__footer .btn，优先用它。"""
    try:
        button = page.locator(".common-deliver__footer .btn").first
        if button.count() and button.is_visible():
            button.click()
            return True
    except Exception:
        pass

    scopes = [page.locator(".el-dialog").last, page]
    for scope in scopes:
        for text in site.CONFIRM_TEXTS:
            try:
                target = scope.locator(f'text="{text}"').first
                if target.count() and target.is_visible():
                    target.click()
                    return True
            except Exception:
                continue
        try:
            button = scope.locator(".el-dialog__footer .el-button--primary, .el-dialog__footer .el-button").first
            if button.count() and button.is_visible():
                button.click()
                return True
        except Exception:
            continue
    return False


RESUME_LABELS = {"attachment": "附件简历", "online": "在线简历"}


def _choose_resume(page, cfg: Cfg) -> str:
    """选简历：附件简历 / 在线简历。

    实习僧的投递弹窗里有两个 .user-resume 块，左边文字分别是「在线简历」「附件简历」，
    选中的那个图片是 radio-choosed.png，没选中的是 radio-choose.png。
    默认投附件简历（apply.resume_type=attachment）；apply.resume_name 可再点名某一份。
    """
    want = str(cfg.get("apply.resume_type", "attachment") or "attachment").lower()
    label = RESUME_LABELS.get(want, "")
    name = str(cfg.get("apply.resume_name", "") or "")

    for scope in (page.locator(".el-dialog").last, page):
        try:
            if label:
                option = scope.locator(".user-resume", has_text=label).first
                if option.count():
                    image = option.locator("img").first
                    src = image.get_attribute("src") if image.count() else ""
                    if src and "radio-choosed" in src:
                        return label  # 已经是选中状态，别再点（避免取消选择）
                    option.click()
                    page.wait_for_timeout(500)
                    return label
        except Exception:
            pass

        if name:
            try:
                option = scope.locator(f'text="{name}"').first
                if option.count() and option.is_visible():
                    option.click()
                    return name
            except Exception:
                pass
    return ""


def _fill_greeting(page, message: str) -> bool:
    for scope in (page.locator(".el-dialog").last, page):
        try:
            box = scope.locator("textarea").first
            if box.count() and box.is_visible():
                box.fill("")
                box.fill(message)
                return True
        except Exception:
            continue
    return False


def save_failure(page, job_id: str, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%H%M%S")
    written: list[Path] = []
    try:
        shot = out_dir / f"{job_id}-{stamp}.png"
        page.screenshot(path=str(shot), full_page=False)
        written.append(shot)
    except Exception:
        pass
    try:
        html = out_dir / f"{job_id}-{stamp}.html"
        html.write_text(page.content(), encoding="utf-8")
        written.append(html)
    except Exception:
        pass
    return written


def _toasts(page) -> list[str]:
    try:
        return page.evaluate(site.JS_TOAST) or []
    except Exception:
        return []


def apply_one(page, cfg: Cfg, job: Job, message: str, *, dry_run: bool, trace: "Trace | None" = None) -> str:
    """对单个岗位执行投递，返回状态字符串。"""
    page.goto(job.url, wait_until="domcontentloaded")
    page.wait_for_timeout(random_ms(1200, 2200))

    # 先判断登录态：未登录时点"投个简历"只会弹登录浮层，白跑一趟
    if not is_logged_in(login_state(page)):
        raise LoginRequired("当前页面未登录")

    body = _page_text(page)
    risk_words = tuple(cfg.get("apply.risk_keywords", []) or ())
    if _has_any_text(body, risk_words):
        raise RiskBlocked("页面出现风控/验证提示")

    button = page.locator(".resume_apply").first
    try:
        button.wait_for(state="visible", timeout=8000)
    except Exception:
        return "no_button"

    label = ""
    try:
        label = (button.inner_text() or "").strip()
    except Exception:
        pass
    if "已投递" in label or "已申请" in label:
        return "already"

    if dry_run:
        return "dry_run"

    button.click()
    page.wait_for_timeout(random_ms(1200, 2000))

    if (login_state(page) or {}).get("login_overlay"):
        raise LoginRequired("点击投递后弹出登录框")

    if _has_any_text(" ".join(_toasts(page)), site.SUCCESS_TEXTS):
        return "sent"

    dialogs = [item for item in _dialog_info(page) if "登录" not in (item.get("text") or "")]
    if dialogs:
        # 第一次遇到投递弹窗就把结构和现场存下来，以后改选择器有依据
        if trace is not None:
            saved = trace.save_dialog(page, job.job_id, PROJECT_ROOT / "data" / "apply-trace")
            if saved:
                print(f"      弹窗结构已记录：{saved}")
        chosen = _choose_resume(page, cfg)
        if chosen:
            print(f"      简历：{chosen}")
        else:
            print("      ! 没找到简历选项，按页面默认投")
        pause(0.4, 1.0)
        if _fill_greeting(page, message):
            pause(0.6, 1.4)
        if not _click_confirm(page):
            return "manual"
        page.wait_for_timeout(random_ms(1500, 2500))

        if _has_any_text(" ".join(_toasts(page)), site.SUCCESS_TEXTS):
            return "sent"
        dialog_text = " ".join((item.get("text") or "") for item in _dialog_info(page))
        if _has_any_text(dialog_text, site.SUCCESS_TEXTS):
            return "sent"
        if _dialog_info(page):
            return "manual"
        return "sent"

    # 没有弹窗就走完了（部分岗位直接提交）
    try:
        label_after = (button.inner_text() or "").strip()
    except Exception:
        label_after = ""
    if "已投递" in label_after or _has_any_text(_page_text(page), site.SUCCESS_TEXTS):
        return "sent"
    return "unknown"


def probe_apply(page, job: Job) -> dict:
    """把投递弹窗的真实结构打印出来，页面改版时用它定位改哪里。"""
    page.goto(job.url, wait_until="domcontentloaded")
    page.wait_for_timeout(random_ms(1500, 2500))
    state = login_state(page)
    report: dict = {"job": job.one_line(), "url": job.url, "login_state": state}

    button = page.locator(".resume_apply").first
    report["button_found"] = button.count() > 0
    if not report["button_found"]:
        return report
    report["button_text"] = (button.inner_text() or "").strip()
    button.click()
    page.wait_for_timeout(random_ms(1800, 2600))
    report["dialogs"] = _dialog_info(page)
    report["toasts"] = _toasts(page)
    report["login_after_click"] = login_state(page)
    return report


def random_ms(lo: int, hi: int) -> int:
    import random

    return random.randint(lo, hi)


def ask(prompt: str) -> str:
    """读一次用户输入；没有输入（例如被脚本调用）时按退出处理。"""
    try:
        return input(prompt).strip().lower()
    except EOFError:
        return "q"


def run_apply(
    cfg: Cfg,
    store: Store,
    jobs: list[Job],
    resume: Resume,
    *,
    auto: bool,
    dry_run: bool,
    limit: int | None = None,
    min_score: float | None = None,
    include_watch: bool = False,
    assume_yes: bool = False,
) -> dict:
    """批量投递。返回统计信息。"""
    apply_cfg = cfg.section("apply")
    max_per_run = limit or int(apply_cfg.get("max_per_run", 6))
    max_per_day = int(apply_cfg.get("max_per_day", 12))
    delay_lo = float(apply_cfg.get("min_delay_sec", 15))
    delay_hi = float(apply_cfg.get("max_delay_sec", 40))
    threshold = float(min_score if min_score is not None else cfg.get("match.min_score", 55))

    today_done = store.count_today()
    print(f"今天已投递 {today_done} 份（每日上限 {max_per_day}）。")

    # 只投"推荐"；"观望"（例如薪资面议）要人工看过才投
    # 关键词 → 公司白名单：某些方向（经营分析/策略运营…）只投指定大厂，
    # 避免小公司同类岗位占满投递额度。
    kw_company = dict(cfg.get("apply.keyword_company_whitelist", {}) or {})

    def _pass_company_rule(job) -> bool:
        if not kw_company:
            return True
        title = str(job.title or "")
        company = str(job.company or "")
        for kw, companies in kw_company.items():
            if kw and kw in title:
                allowed = [str(c) for c in (companies or [])]
                if not allowed:
                    return True
                return any(c and c in company for c in allowed)
        return True

    candidates = [
        job
        for job in sorted(jobs, key=lambda item: -item.score)
        if (job.verdict == "推荐" or (include_watch and job.verdict == "观望"))
        and job.score >= threshold
        and not store.has_success(job.job_id)
        and _pass_company_rule(job)
    ]
    if not candidates:
        print("没有符合条件的待投岗位，先跑 collect 采集一批吧。")
        return {"sent": 0, "skipped": 0, "failed": 0}

    print(f"候选 {len(candidates)} 个，本次最多投 {max_per_run} 个。")
    stats = {"sent": 0, "skipped": 0, "failed": 0, "already": 0}
    sent = 0

    with browser_session(cfg) as page:
        trace = Trace()
        trace.attach(page)
        backend = str(cfg.get("apply.backend", "api") or "api").lower()
        if backend == "api":
            print("投递方式：接口（只发请求，不操作页面）")
        else:
            print("投递方式：浏览器点击")
            ensure_login(page, cfg)

        for job in candidates:
            if sent >= max_per_run:
                print(f"已达到本次上限 {max_per_run} 个，停止。")
                break
            if today_done + sent >= max_per_day:
                print(f"已达到每日上限 {max_per_day} 个，停止。")
                break

            print("\n" + "-" * 60)
            print(f"{job.score:5.1f} 分  {job.one_line()}")
            print(f"      理由：{'；'.join(job.reasons) or '无'}")
            print(f"      链接：{job.url}")

            # 试运行：只确认"这个岗位能不能投"，不投、不写投递记录
            if dry_run:
                try:
                    if backend == "api":
                        status, _ = api_apply_func(page.context.request, cfg, job, dry_run=True)
                    else:
                        status = apply_one(page, cfg, job, "", dry_run=True)
                except (LoginRequired, ApiAuthError):
                    print("      需要登录才能投递，先跑一次 login：python -m shixiseng login")
                    stats["skipped"] += 1
                    continue
                except RiskBlocked as exc:
                    print(f"      触发风控（{exc}），停止。")
                    break
                except Exception as exc:
                    print(f"      检查失败：{exc}")
                    stats["failed"] += 1
                    continue
                if status not in ("dry_run", "already"):
                    print(f"      试运行：{status}")
                if status == "dry_run":
                    stats["skipped"] += 1
                elif status == "already":
                    print("      试运行：已经投过了")
                    stats["already"] += 1
                elif status == "no_button":
                    stats["failed"] += 1
                continue

            if not auto and not assume_yes:
                answer = ask("要投这个岗位吗？[y=投 / 回车=跳过 / q=退出] ")
                if answer == "q":
                    print("已退出。")
                    break
                if answer != "y":
                    store.record_application(job.job_id, "skipped", note="人工跳过")
                    stats["skipped"] += 1
                    continue
            elif assume_yes and not auto:
                print("      --yes：自动确认投递")

            message = render_message(cfg, job, resume)
            try:
                if backend == "api":
                    status, raw = api_apply_func(page.context.request, cfg, job, dry_run=False)
                else:
                    status = apply_one(page, cfg, job, message, dry_run=dry_run, trace=trace)
            except (LoginRequired, ApiAuthError):
                print("登录态失效，请重新登录后再跑一次。")
                break
            except RiskBlocked as exc:
                print(f"触发风控（{exc}），立即停止。")
                store.record_application(job.job_id, "blocked", note=str(exc))
                break
            except Exception as exc:
                files = save_failure(page, job.job_id, PROJECT_ROOT / "data" / "apply-fail")
                print(f"投递出错：{exc}（现场已保存到 {', '.join(str(f) for f in files) or '无'}）")
                detail = f"{type(exc).__name__}: {exc}"
                store.record_application(job.job_id, "failed", note=detail)
                stats["failed"] += 1
                continue

            if status == "already":
                # 之前投过：记成 sent，这样以后不会再重复检查这个岗位，但不算进本次投递数
                store.record_application(job.job_id, "sent", note="之前已投递过")
                print("      结果：之前已经投过了，跳过")
                stats["already"] += 1
                continue

            mapping = {
                "sent": ("sent", "已投递"),
                "already": ("sent", "之前已投递过"),
                "dry_run": ("manual", "试运行未点击"),
                "manual": ("manual", "需要人工在页面上点确认"),
                "no_button": ("failed", "页面上没有找到投递按钮"),
                "unknown": ("failed", "投递结果未知"),
            }
            record_status, note = mapping.get(status, ("failed", status))
            # 失败时优先用接口带回来的真实原因（例如"职位已下线"），再退到默认文案
            if record_status == "failed":
                reason = ""
                if isinstance(locals().get("raw"), dict):
                    reason = str(raw.get("reason") or "")
                if reason:
                    note = reason
            store.record_application(job.job_id, record_status, message=message, note=note)
            print(f"      结果：{note}")
            if record_status == "sent":
                stats["sent"] += 1
                sent += 1
                pause(delay_lo, delay_hi)
            elif record_status == "failed":
                stats["failed"] += 1
            else:
                stats["skipped"] += 1

        # 把这次投递过程中真正调用的接口存下来（不含 Cookie），供以后对照
        dump_path = trace.dump(PROJECT_ROOT / "data" / "apply-trace")
        if dump_path:
            print(f"\n投递接口已记录：{dump_path}（{len(trace.requests)} 个 POST 请求）")

    print(
        f"\n本次结果：成功 {stats['sent']} 份，跳过 {stats['skipped']} 份，失败 {stats['failed']} 份，"
        f"其中已投过 {stats['already']} 份。"
    )
    return stats
