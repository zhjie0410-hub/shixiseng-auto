"""回填历史投递失败分类：从 data/*.log 里把当时的失败原因捞回来。

背景：早期版本只把 status 记成 "failed"，真实原因只打在日志里。
这个脚本按"岗位标题 + 公司"把日志里的失败文案匹配回数据库，
补上 fail_reason 字段；补不到的标记为"未分类"。

用法：python tools/backfill_fail_reason.py [--dry-run]
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shixiseng.failreason import classify  # noqa: E402

JOB_HEADER = re.compile(r"^\s*([\d.]+)\s*分\s*(?:\[[^\]]*\])?\s+(.+?)\s*\|\s*(.+?)\s*\|")
REASON_HINTS = ("预检失败", "不可投", "已下线", "验证码", "未登录", "已经投过", "上限")


def read_log(path: Path) -> list[tuple[str, str, str]]:
    """从日志里抽出 [(company, title, reason)]，只取结果为 failed 的段落。"""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    lines = text.splitlines()
    found: list[tuple[str, str, str]] = []
    for i, line in enumerate(lines):
        if "结果：failed" not in line:
            continue
        # 往前找最近的岗位标题行
        company = title = ""
        for back in range(i - 1, max(-1, i - 14), -1):
            match = JOB_HEADER.match(lines[back])
            if match:
                title, company = match.group(2).strip(), match.group(3).strip()
                break
        # 在这一段里找失败原因
        reason = ""
        for near in range(max(0, i - 6), min(len(lines), i + 2)):
            candidate = lines[near].strip()
            if any(hint in candidate for hint in REASON_HINTS):
                reason = candidate
                break
        if company and title:
            found.append((company, title, reason or "failed"))
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--db", default=str(ROOT / "data" / "jobs.db"))
    args = parser.parse_args()

    reasons: dict[tuple[str, str], str] = {}
    logs = sorted((ROOT / "data").glob("*.log"))
    for log in logs:
        for company, title, reason in read_log(log):
            # 同一岗位多次出现时，优先保留有具体原因的
            if reasons.get((company, title)) in (None, "failed") or len(reason) > len(reasons[(company, title)]):
                reasons[(company, title)] = reason
    print(f"从 {len(logs)} 个日志里解析出 {len(reasons)} 条失败原因")

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    pending = conn.execute(
        """SELECT a.id, j.company, j.title, a.note FROM applications a
           JOIN jobs j ON j.job_id = a.job_id
           WHERE a.status='failed' AND (a.fail_reason IS NULL OR a.fail_reason='' OR a.fail_reason='未分类'
                                        OR a.note='failed'
                                        OR a.fail_reason IN ('offline','resume','risk','login','applied','quota','notfound','unknown'))"""
    ).fetchall()
    print(f"待回填的失败记录：{len(pending)} 条")

    updated = 0
    for row in pending:
        reason = reasons.get((row["company"], row["title"]), "")
        if not reason:
            continue
        _, label = classify(reason)
        if args.dry_run:
            print(f"  [dry] {row['company']} / {row['title']}  ←  {reason[:40]}  →  {label}")
        else:
            conn.execute(
                "UPDATE applications SET fail_reason=?, note=? WHERE id=?",
                (label, reason[:160], row["id"]),
            )
        updated += 1
    if not args.dry_run:
        conn.commit()
    conn.close()
    print(f"{'将更新' if args.dry_run else '已更新'} {updated} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
