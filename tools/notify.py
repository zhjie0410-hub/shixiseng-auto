"""微信 / IM 通知（GitHub Actions 用），支持多渠道，配哪个用哪个。

优先级：WECOM_WEBHOOK > WXPUSHER > SERVERCHAN > PUSHPLUS

环境变量（任选其一）：
    WECOM_WEBHOOK     企业微信群机器人 webhook 完整 URL（无需实名，免费无限）
    WXPUSHER_APP_TOKEN + WXPUSHER_UID   WxPusher（微信扫码关注，无需实名）
    SERVERCHAN_KEY    Server酱 SendKey（微信服务号，免费版每天 5 条）
    PUSHPLUS_TOKEN    PushPlus token（需实名认证）

用法：
    python tools/notify.py --title "标题" --content "正文"
    python tools/notify.py --title "标题" --content-file /tmp/msg.md

没配任何通道时只打印一行提示并返回 0，绝不因为通知失败让整个 job 挂掉。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import urllib.parse
import urllib.request


def _post(url: str, payload: dict, *, form: bool = False) -> str:
    if form:
        data = urllib.parse.urlencode(payload).encode()
        ctype = "application/x-www-form-urlencoded"
    else:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ctype = "application/json"
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": ctype, "User-Agent": "shixiseng-auto"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=20) as resp:
        return resp.read().decode("utf-8", "ignore")


def send_wecom(webhook: str, title: str, content: str) -> tuple[bool, str]:
    """企业微信群机器人：markdown 消息。"""
    body = {"msgtype": "markdown", "markdown": {"content": f"### {title}\n{content}"}}
    raw = _post(webhook, body)
    ok = '"errcode":0' in raw.replace(" ", "")
    return ok, raw[:200]


def send_wxpusher(app_token: str, uid: str, title: str, content: str) -> tuple[bool, str]:
    body = {
        "appToken": app_token,
        "content": f"### {title}\n{content}",
        "contentType": 3,          # 3 = markdown
        "uids": [u.strip() for u in uid.split(",") if u.strip()],
    }
    raw = _post("https://wxpusher.zjiecode.com/api/send/message", body)
    ok = '"success":true' in raw.replace(" ", "")
    return ok, raw[:200]


def send_serverchan(key: str, title: str, content: str) -> tuple[bool, str]:
    raw = _post(f"https://sctapi.ftqq.com/{key}.send",
                {"title": title, "desp": content}, form=True)
    ok = '"code":0' in raw.replace(" ", "") or '"errno":0' in raw.replace(" ", "")
    return ok, raw[:200]


def send_pushplus(token: str, title: str, content: str) -> tuple[bool, str]:
    raw = _post("https://www.pushplus.plus/send",
                {"token": token, "title": title[:100], "content": content, "template": "markdown"})
    ok = '"code":200' in raw.replace(" ", "")
    return ok, raw[:200]


def notify(title: str, content: str) -> bool:
    content = (content or "").strip() or title

    wecom = os.environ.get("WECOM_WEBHOOK", "").strip()
    if wecom:
        ok, msg = send_wecom(wecom, title, content)
        print(("✅ 企业微信已发送：" if ok else "⚠️ 企业微信发送异常：") + title + ("" if ok else f" | {msg}"))
        return ok

    wx_token = os.environ.get("WXPUSHER_APP_TOKEN", "").strip()
    wx_uid = os.environ.get("WXPUSHER_UID", "").strip()
    if wx_token and wx_uid:
        ok, msg = send_wxpusher(wx_token, wx_uid, title, content)
        print(("✅ WxPusher 已发送：" if ok else "⚠️ WxPusher 发送异常：") + title + ("" if ok else f" | {msg}"))
        return ok

    sc = os.environ.get("SERVERCHAN_KEY", "").strip()
    if sc:
        ok, msg = send_serverchan(sc, title, content)
        print(("✅ Server酱 已发送：" if ok else "⚠️ Server酱 发送异常：") + title + ("" if ok else f" | {msg}"))
        return ok

    pp = os.environ.get("PUSHPLUS_TOKEN", "").strip()
    if pp:
        ok, msg = send_pushplus(pp, title, content)
        print(("✅ PushPlus 已发送：" if ok else "⚠️ PushPlus 发送异常：") + title + ("" if ok else f" | {msg}"))
        return ok

    print("跳过通知：未配置任何通道（WECOM_WEBHOOK / WXPUSHER / SERVERCHAN_KEY / PUSHPLUS_TOKEN）")
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", required=True)
    ap.add_argument("--content", default="")
    ap.add_argument("--content-file", default="")
    args = ap.parse_args()

    content = args.content
    if args.content_file:
        p = pathlib.Path(args.content_file)
        if p.exists():
            content = p.read_text(encoding="utf-8")
    notify(args.title, content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
