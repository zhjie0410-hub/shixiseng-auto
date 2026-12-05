"""简历读取与关键词抽取。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .config import PROJECT_ROOT, Cfg


@dataclass
class Resume:
    text: str            # 归一化后的全文（小写化用于匹配）
    raw: str             # 原始文本
    skills: set[str]     # 简历里出现的技能（来自 match.skills 词表）
    path: Path

    def has(self, keyword: str) -> bool:
        return keyword.lower() in self.text


def _read_docx(path: Path) -> str:
    try:
        import docx  # python-docx
    except ImportError as exc:  # pragma: no cover - 取决于本机环境
        raise SystemExit(
            "读取 .docx 需要 python-docx：\n"
            "  .venv\\Scripts\\pip install python-docx\n"
            "或把简历另存为 .txt / .md 再运行。"
        ) from exc

    document = docx.Document(str(path))
    parts: list[str] = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(part for part in parts if part.strip())


def _read_pdf(path: Path) -> str:
    try:
        import pypdf  # 可选依赖
    except ImportError as exc:
        raise SystemExit(
            "读取 .pdf 需要 pypdf：\n"
            "  .venv\\Scripts\\pip install pypdf\n"
            "或把简历另存为 .docx / .txt 再运行。"
        ) from exc

    reader = pypdf.PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def normalize(text: str) -> str:
    """统一大小写与空白，避免全角空格、换行影响匹配。"""
    text = text.replace("\u3000", " ").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip().lower()


def norm_key(keyword: str) -> str:
    """技能词的归一化形式："Power BI" 和 "powerbi" 视为同一个词。"""
    return re.sub(r"[\s\-_]+", "", (keyword or "").lower())


def contains_keyword(haystack: str, keyword: str) -> bool:
    """技能词命中判断。

    纯英文/数字的词要求两侧不是字母，避免 "sql" 命中 "mysql"、"r" 命中 "react"；
    中文词直接子串匹配。
    """
    key = (keyword or "").strip().lower()
    if not key:
        return False
    if key.isascii():
        pattern = r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])"
        return re.search(pattern, haystack) is not None
    return key in haystack


def extract_skills(text: str, skills: dict[str, int]) -> set[str]:
    """从简历文本里抽取出"我会"的技能，长词优先，避免短词重复。"""
    found: set[str] = set()
    seen: set[str] = set()
    for skill in sorted(skills, key=len, reverse=True):
        key = norm_key(skill)
        if not key or key in seen:
            continue
        if contains_keyword(text, skill) or contains_keyword(text.replace(" ", ""), key):
            found.add(skill)
            seen.add(key)
    return found


def load_resume(cfg: Cfg) -> Resume:
    # 云端模式：简历正文放环境变量（GitHub Secret），避免公开仓库泄露手机号/微信
    env_text = os.environ.get("SHIXISENG_RESUME", "").strip()
    path = cfg.path_of("resume.path")
    if not path.is_absolute():
        path = PROJECT_ROOT / path

    if env_text:   # 环境变量优先：云端用 Secret，本地不设也不影响
        raw = env_text
        if len(raw.strip()) < 50:
            raise SystemExit(f"SHIXISENG_RESUME 太短（{len(raw.strip())} 字符）")
        text = normalize(raw)
        skills = extract_skills(text, cfg.section("match").get("skills", {}))
        print(f"简历：来自环境变量 SHIXISENG_RESUME（{len(raw)} 字符）")
        return Resume(text=text, raw=raw, skills=skills, path=Path("SHIXISENG_RESUME"))

    if not path.exists():
        raise SystemExit(f"找不到简历文件：{path}")

    suffix = path.suffix.lower()
    if suffix == ".docx":
        raw = _read_docx(path)
    elif suffix == ".pdf":
        raw = _read_pdf(path)
    else:
        raw = path.read_text(encoding="utf-8", errors="ignore")

    extra = str(cfg.get("resume.extra_text", "") or "")
    profile = cfg.section("profile")
    profile_line = " ".join(
        str(profile.get(key, "")) for key in ("degree", "graduate_year", "city")
    )
    raw = "\n".join(part for part in (raw, extra, profile_line) if part and part.strip())

    if len(raw.strip()) < 50:
        raise SystemExit(
            f"简历内容太短（{len(raw.strip())} 字符），可能没读到正文：{path}"
        )

    text = normalize(raw)
    skills = extract_skills(text, cfg.section("match").get("skills", {}))
    return Resume(text=text, raw=raw, skills=skills, path=path)


def resume_digest(resume: Resume, limit: int = 12) -> str:
    """控制台展示用的一句话摘要。"""
    shown = "、".join(sorted(resume.skills)[:limit]) or "未识别到技能词"
    return f"{resume.path.name}（{len(resume.raw)} 字符，技能：{shown}）"
