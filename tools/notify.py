"""PushPlus 微信通知（GitHub Actions 用）。

用法：
    python tools/notify.py --title "标题" --content "正文"
    python tools/notify.py --title "标题" --content-file /tmp/msg.md --template markdown

环境变量：
    PUSHPLUS_TOKEN   PushPlus 的 token（https://www.pushplus.plus/ 微信扫码获取）

没配置 token 时只打印一行提示并返回 0，绝不因为通知失败让整个 job 挂掉。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import urllib.request

ENDPOINT = "https://www.pushplus.plus/send"


def send(token: str, title: str, content: str, template: str = "markdown") -> bool:
    payload = json.dumps({
        "token": token,
        "title": title[:100],
        "content": content,
        "template": template,
    }, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        ENDPOINT, data=payload, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "shixiseng-auto"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", "ignore")
        data = json.loads(body) if body.strip().startswith("{") else {}
        code = data.get("code")
        if code == 200:
            print(f"✅ 微信通知已发送：{title}")
            return True
        print(f"⚠️ PushPlus 返回异常：{body[:200]}")
        return False
    except Exception as exc:
        print(f"⚠️ 微信通知失败（{type(exc).__name__}: {exc}），不影响主流程")
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", required=True)
    ap.add_argument("--content", default="")
    ap.add_argument("--content-file", default="")
    ap.add_argument("--template", default="markdown", choices=["markdown", "html", "txt", "json"])
    args = ap.parse_args()

    token = os.environ.get("PUSHPLUS_TOKEN", "").strip()
    if not token:
        print("跳过微信通知：未配置 PUSHPLUS_TOKEN")
        return 0

    content = args.content
    if args.content_file:
        p = pathlib.Path(args.content_file)
        content = p.read_text(encoding="utf-8") if p.exists() else content
    content = (content or "").strip()
    if not content:
        content = args.title

    send(token, args.title, content, args.template)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
