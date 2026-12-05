"""导出实习僧登录态，供 GitHub Secret: SHIXISENG_STATE 使用。

用法（本地，浏览器已登录）：
    1) 先让工具自己开一个带调试端口的 Edge：
           msedge.exe --user-data-dir="<项目>/data/browser-profile" --remote-debugging-port=9225
       在窗口里扫码登录。
    2) 运行：
           python tools/export_state.py --cdp http://127.0.0.1:9225
       输出 data/state_env.json，把里面**一行 JSON** 粘到
       GitHub → Settings → Secrets and variables → Actions → SHIXISENG_STATE

也可以不连 CDP，直接读 profile（需先关掉浏览器）：
           python tools/export_state.py
"""

from __future__ import annotations

import argparse
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROFILE = ROOT / "data" / "browser-profile"
OUT = ROOT / "data" / "state_env.json"


def dump(context) -> dict:
    cookies = [
        {k: c[k] for k in ("name", "value", "domain", "path") if k in c}
        for c in context.cookies()
        if "shixiseng" in str(c.get("domain", ""))
    ]
    page = context.pages[0] if context.pages else context.new_page()
    page.goto("https://www.shixiseng.com/", wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(2500)
    token = page.evaluate("() => localStorage.getItem('sxsToken') || ''")
    head = page.inner_text("body")[:120].replace("\n", " ")
    return {"cookies": cookies, "localStorage": {"sxsToken": token}, "probe": head}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cdp", default="", help="已开调试端口的地址，如 http://127.0.0.1:9225")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        if args.cdp:
            browser = play.chromium.connect_over_cdp(args.cdp)
            ctx = browser.contexts[0]
            state = dump(ctx)
        else:
            ctx = play.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE), channel="msedge", headless=True,
                args=["--no-proxy-server"], locale="zh-CN",
                viewport={"width": 1440, "height": 900},
            )
            state = dump(ctx)
            ctx.close()

    head = state.pop("probe", "")
    print("页面探测：", head[:100])
    if not state["cookies"] or not state["localStorage"]["sxsToken"]:
        print("❌ 没有取到登录态：cookie 数 =", len(state["cookies"]), "，token =", bool(state["localStorage"]["sxsToken"]))
        print("   请先在浏览器里登录，再重新导出。")
        return 1

    OUT.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    print(f"✅ 已写入 {OUT}（{len(state['cookies'])} 个 cookie，token {len(state['localStorage']['sxsToken'])} 字符）")
    print("   下一步：把该文件的**全部内容**（单行 JSON）贴到 GitHub Secret: SHIXISENG_STATE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
