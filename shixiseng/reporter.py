"""结果输出：CSV + Excel 报表。

Excel 是给人看的：一行一个岗位，带分数、理由、投递状态，方便直接对照筛选。
CSV 是给程序/表格工具二次处理用的。
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from .matcher import Job

COLUMNS = [
    ("score", "匹配分"),
    ("verdict", "结论"),
    ("title", "岗位"),
    ("company", "公司"),
    ("city", "城市"),
    ("salary_raw", "薪资"),
    ("degree", "学历要求"),
    ("days_per_week", "每周天数"),
    ("months", "月数"),
    ("status", "投递状态"),
    ("reasons", "匹配理由"),
    ("blockers", "拦截原因"),
    ("url", "链接"),
    ("published", "发布时间"),
]


def _rows(jobs: list[Job], status: dict[str, str]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for job in jobs:
        rows.append(
            {
                "score": job.score,
                "verdict": job.verdict,
                "title": job.title,
                "company": job.company,
                "city": job.city,
                "salary_raw": job.salary_raw,
                "degree": job.degree,
                "days_per_week": job.days_per_week or "",
                "months": job.months or "",
                "status": status.get(job.job_id, "未投递"),
                "reasons": "；".join(job.reasons),
                "blockers": "；".join(job.blockers),
                "url": job.url,
                "published": job.published,
            }
        )
    return rows


def write_csv(jobs: list[Job], status: dict[str, str], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=[name for _, name in COLUMNS])
        writer.writeheader()
        for row in _rows(jobs, status):
            writer.writerow({label: row[key] for key, label in COLUMNS})
    return path


def write_xlsx(jobs: list[Job], status: dict[str, str], path: Path) -> Path | None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        return None

    path.parent.mkdir(parents=True, exist_ok=True)
    rows = _rows(jobs, status)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "岗位池"

    headers = [name for _, name in COLUMNS]
    sheet.append(headers)
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for col, _ in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    fill_recommend = PatternFill("solid", fgColor="E8F5E9")
    fill_watch = PatternFill("solid", fgColor="FFF8E1")
    fill_skip = PatternFill("solid", fgColor="F5F5F5")
    fills = {"推荐": fill_recommend, "观望": fill_watch, "跳过": fill_skip}

    for row in rows:
        sheet.append([row[key] for key, _ in COLUMNS])
        excel_row = sheet.max_row
        fill = fills.get(str(row["verdict"]))
        if fill:
            for col in range(1, len(headers) + 1):
                sheet.cell(row=excel_row, column=col).fill = fill
        sheet.cell(row=excel_row, column=headers.index("链接") + 1).hyperlink = str(row["url"] or "")
        sheet.cell(row=excel_row, column=headers.index("匹配理由") + 1).alignment = Alignment(wrap_text=True)
        sheet.cell(row=excel_row, column=headers.index("拦截原因") + 1).alignment = Alignment(wrap_text=True)

    widths = {
        "匹配分": 8, "结论": 8, "岗位": 34, "公司": 22, "城市": 10, "薪资": 14,
        "学历要求": 10, "每周天数": 10, "月数": 8, "投递状态": 10,
        "匹配理由": 52, "拦截原因": 30, "链接": 46, "发布时间": 14,
    }
    for col, name in enumerate(headers, start=1):
        sheet.column_dimensions[get_column_letter(col)].width = widths.get(name, 14)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{sheet.max_row}"

    workbook.save(path)
    return path


def export(jobs: list[Job], status: dict[str, str], out_dir: Path, stamp: str | None = None) -> list[Path]:
    """同时导出 CSV 与 Excel，返回实际生成的文件路径。"""
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M")
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    written.append(write_csv(jobs, status, out_dir / f"岗位池-{stamp}.csv"))
    xlsx = write_xlsx(jobs, status, out_dir / f"岗位池-{stamp}.xlsx")
    if xlsx:
        written.append(xlsx)
    return written
