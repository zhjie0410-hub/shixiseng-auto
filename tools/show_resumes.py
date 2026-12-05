"""查实习僧账号里当前可投的简历（名称/类型/是否可投），不发任何投递请求。"""
from __future__ import annotations
import sys, json, pathlib

ROOT = pathlib.Path(r"D:\ds开题报告\shixiseng-auto")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / ".pkgs"))
sys.path.insert(0, str(ROOT / "src"))

from shixiseng.config import load_config          # noqa: E402
from shixiseng.applier import browser_session     # noqa: E402
from shixiseng.api_apply import fetch_options     # noqa: E402

JOB_ID = "inn_ibmxnbgkv0u8"   # 哈啰 数据分析实习生（商分）
JOB_URL = f"https://www.shixiseng.com/intern/{JOB_ID}"

def main() -> int:
    cfg = load_config(ROOT / "config.json")
    with browser_session(cfg) as page:
        ctx = page.context.request
        opts = fetch_options(ctx, JOB_ID, JOB_URL)
        print("ok:", opts.ok, "| can_deliver:", opts.can_deliver, "| tip:", opts.tip_text)
        print("实习时长:", opts.internship_time, "| 到岗:", opts.report_time)
        print(f"\n账号内简历共 {len(opts.resumes)} 份：")
        for r in opts.resumes:
            print("  -", json.dumps(r, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
