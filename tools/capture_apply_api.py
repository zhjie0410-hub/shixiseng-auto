"""抓"投递"接口：拦下请求并中止，只记录不真投。

原理：在 Playwright 里挂路由拦截，凡是 POST 到实习僧的请求，抄下 URL / 请求体 /
关键请求头，然后 route.abort() —— 请求不会真的到达服务器，所以不会产生投递。

用法：
    python tools/capture_apply_api.py                 # 用分数最高的岗位试
    python tools/capture_apply_api.py --job-id inn_xxx

产物：data/apply-trace/api-capture-<时间>.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shixiseng import site  # noqa: E402
from shixiseng.applier import browser_session, ensure_login, is_logged_in, login_state  # noqa: E402
from shixiseng.config import load_config  # noqa: E402
from shixiseng.store import Store  # noqa: E402

SKIP_SUFFIX = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", ".woff2", ".ico")
INTEREST_WORDS = ("deliver", "apply", "resume", "intern", "delivery", "post")


def main() -> int:
    parser = argparse.ArgumentParser(description="抓投递接口（拦截并中止，不会真投）")
    parser.add_argument("--job-id", help="用哪个岗位试，默认取分数最高的")
    args = parser.parse_args()

    cfg = load_config()
    store = Store(cfg.path_of("output.sqlite"))
    jobs = store.list_jobs()
    if not jobs:
        raise SystemExit("库里没有岗位，先 collect")
    job = next((item for item in jobs if item.job_id == args.job_id), jobs[0])
    store.close()
    print(f"目标岗位：{job.one_line()}\n{job.url}")

    captured: list[dict] = []
    others: list[dict] = []
    gets: list[dict] = []

    with browser_session(cfg) as page:
        ensure_login(page, cfg)
        if not is_logged_in(login_state(page)):
            print("没登录，先跑 run.bat login")
            return 1

        def handler(route):
            try:
                request = route.request
                url = request.url

                # GET 里找 group_uuid 之类的上下文（投递弹窗打开时会拉数据）
                if request.method == "GET" and any(
                    word in url.lower() for word in ("deliver", "group", "resume", "intern/detail")
                ):
                    try:
                        response = route.fetch()
                        body = response.text()[:4000]
                        if "grp_" in body or "group" in body.lower():
                            gets.append({"url": url, "body": body})
                        route.fulfill(response=response)
                        return
                    except Exception:
                        route.continue_()
                        return

                if request.method != "POST" or url.endswith(SKIP_SUFFIX):
                    route.continue_()
                    return
                entry = {
                    "url": url,
                    "method": request.method,
                    "post_data": (request.post_data or "")[:1500],
                    "headers": {
                        key: value
                        for key, value in (request.headers or {}).items()
                        if key.lower() in {"content-type", "x-requested-with", "referer", "origin", "x-csrf-token", "authorization"}
                    },
                }
                if any(word in url.lower() for word in INTEREST_WORDS):
                    captured.append(entry)
                    print(f"  [拦截] POST {url}")
                    route.abort()          # ← 关键：中止，不发给服务器
                else:
                    others.append({"url": url, "post_data": entry["post_data"][:200]})
                    route.continue_()
            except Exception:  # 拦截器里绝不能抛
                try:
                    route.continue_()
                except Exception:
                    pass

        page.route("**/*", handler)
        page.goto(job.url, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)

        button = page.locator(".resume_apply").first
        if not button.count():
            print("页面上没找到投递按钮")
            return 1
        print(f"按钮文字：{(button.inner_text() or '').strip()}")
        button.click()
        page.wait_for_timeout(2000)

        # 选附件简历
        try:
            attachments = page.locator(".user-resume", has_text="附件简历").first
            if attachments.count():
                attachments.click()
                page.wait_for_timeout(600)
                print("已点选「附件简历」")
        except Exception as exc:
            print(f"点附件简历失败：{exc}")

        confirm = page.locator(".common-deliver__footer .btn").first
        if not confirm.count():
            confirm = page.locator('text="确认投递"').first
        if confirm.count():
            print("点确认投递（请求会被拦截并中止，不会真投）")
            confirm.click()
            page.wait_for_timeout(2500)
        else:
            print("没找到确认按钮")

        page.wait_for_timeout(800)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = ROOT / "data" / "apply-trace"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"api-capture-{stamp}.json"
    path.write_text(
        json.dumps(
            {"job": job.one_line(), "deliver_candidates": captured, "other_posts": others, "get_bodies": gets},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n抓到 {len(captured)} 个投递候选接口，{len(others)} 个其他 POST，{len(gets)} 个含 group 的 GET")
    print(f"已保存：{path}")
    for entry in captured:
        print(f"  - {entry['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
