"""PDF 简历 -> 纯文本 markdown。

单独放一个模块，是为了让两个入口共用同一份实现：
- 命令行：`python -m shixiseng import-resume --pdf 简历.pdf`
- 独立脚本：`python tools/pdf_to_resume.py 简历.pdf`

转换只搬文字，不做理解：表格、多栏排版可能串行，转完必须自己读一遍。
"""

from __future__ import annotations

import re
from pathlib import Path

# 常见中文简历的段落标题，用来加 markdown 标题
SECTION_WORDS = (
    "教育背景", "实习经历", "工作经历", "项目经历", "专业技能", "技能",
    "荣誉奖项", "获奖情况", "校园经历", "自我评价", "论文", "科研成果",
    "求职意向", "个人信息",
)


def extract_pymupdf(path: Path) -> str:
    try:
        import pymupdf as fitz  # pymupdf >= 1.24
    except ImportError:
        import fitz  # 旧包名
    doc = fitz.open(str(path))
    try:
        return "\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


def extract_pypdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def extract(path: Path) -> str:
    try:
        if extract_pymupdf(path).strip():
            return extract_pymupdf(path)
    except ImportError:
        pass
    try:
        return extract_pypdf(path)
    except ImportError as exc:
        raise SystemExit(
            "需要一个 PDF 解析库：\n"
            "  python -m pip install pymupdf\n"
            "或 .venv\\Scripts\\python -m pip install pypdf"
        ) from exc


def _starts_with_section(line: str) -> bool:
    return any(line.startswith(word) for word in SECTION_WORDS)


def tidy(text: str) -> str:
    """按行清理：去掉首尾空白，把被 PDF 折行打断的句子接回去。

    合并条件刻意收紧：只有上一行足够长（说明是正文段落）才拼接，
    否则"姓名/微信/2025.09 – 2028.01"这类短行会被粘成一条。
    """
    lines = [line.strip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if not line:
            if out and out[-1] != "":
                out.append("")
            continue
        prev = out[-1] if out else ""
        if (
            prev
            and len(prev) >= 40                                    # 上一行是正文
            and not prev.endswith(("。", "；", "：", ".", "!", "?", "）"))
            and not line.startswith(("•", "-", "#", "|"))
            and not _starts_with_section(line)
            and not re.match(r"^\d{4}[.\-/年]", line)               # 日期行不并
        ):
            out[-1] = prev + line
            continue
        out.append(line)
    return "\n".join(out).strip()


def to_markdown(text: str, source: Path) -> str:
    body = tidy(text)
    rendered: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            rendered.append("")
            continue
        if stripped.rstrip("：:") in SECTION_WORDS:
            rendered.extend(["", f"## {stripped.rstrip('：:')}", ""])
            continue
        if stripped.startswith("•"):
            rendered.append("- " + stripped.lstrip("• ").strip())
            continue
        rendered.append(stripped)
    header = (
        f"<!-- 由 {source.name} 转换而来。\n"
        f"     转换只搬文字，表格/多栏可能串行，请自己通读一遍再用。 -->\n"
    )
    return header + "\n".join(rendered).strip() + "\n"


def convert(pdf_path: Path, out_path: Path, *, force: bool = False) -> tuple[Path, int]:
    """把 PDF 转成 markdown 写盘，返回 (输出路径, 字符数)。"""
    if not pdf_path.exists():
        raise SystemExit(f"找不到文件：{pdf_path}")
    if out_path.exists() and not force:
        raise SystemExit(f"{out_path} 已存在。确认要覆盖就把 force 打开（命令行加 --force）")

    text = extract(pdf_path)
    if len(text.strip()) < 80:
        raise SystemExit(
            f"只取到 {len(text.strip())} 个字符，这份 PDF 可能是扫描件（图片）而不是文字版，需要先 OCR。"
        )
    markdown = to_markdown(text, pdf_path)
    out_path.write_text(markdown, encoding="utf-8")
    return out_path, len(markdown)
