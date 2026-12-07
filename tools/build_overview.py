"""把整个项目打包成一个自包含的 HTML 概览页（离线可看，不依赖任何 CDN）。

用法：
    python tools/build_overview.py

产物：项目概览.html
- 文件树 + 全部源码（Python 用 tokenize 做真实语法高亮，不会把字符串里的内容染错）
- 真实采集结果表格（直接读 data/jobs.db）
- 架构、打分逻辑、命令、限制说明

源码改了以后重跑一次即可，不用手改 HTML。
"""

from __future__ import annotations

import ast
import html as html_mod
import io
import json
import keyword
import re
import sqlite3
import tokenize
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "项目概览.html"

SKIP_DIRS = {".pkgs", ".venv", "data", "__pycache__", ".git", "node_modules", ".idea"}
SHOW_EXT = {".py", ".json", ".md", ".txt", ".bat", ".ps1"}
# 私人文件不进概览页：resume.md 是你自己的简历，这页可能会发给别人看
SKIP_FILES = {"resume.md"}

# 几个需要在概览里优先展示的文件（其余按目录顺序排在后面）
ORDER = [
    "README.md",
    "run.bat",
    "setup.ps1",
    "config.example.json",
    "requirements.txt",
    "shixiseng/__init__.py",
    "shixiseng/__main__.py",
    "shixiseng/cli.py",
    "shixiseng/config.py",
    "shixiseng/resume.py",
    "shixiseng/matcher.py",
    "shixiseng/site.py",
    "shixiseng/htmlsite.py",
    "shixiseng/minidom.py",
    "shixiseng/collector.py",
    "shixiseng/applier.py",
    "shixiseng/store.py",
    "shixiseng/reporter.py",
    "shixiseng/humanize.py",
    "tests/test_core.py",
]

# 文件说明：优先人工写的一句话，没有就用模块 docstring 首行
MANUAL_DESC = {
    "README.md": "使用说明全文",
    "run.bat": "一键入口，自动找一个能用的 Python",
    "setup.ps1": "建虚拟环境、装依赖、下载浏览器",
    "config.example.json": "配置模板（每一项都能改）",
    "config.json": "当前生效的配置（只写了要改的几项）",
    "requirements.txt": "只有投递功能需要的第三方包",
    "tests/test_core.py": "离线单元测试，20 个用例",
}


# --------------------------------------------------------------------- 高亮

PY_TOKEN_CLASS = {
    "COMMENT": "c",
    "STRING": "s",
    "NUMBER": "m",
    "OP": "o",
}
EXTRA_KEYWORDS = {"self", "cls", "True", "False", "None", "print"}


def _py_class_map(source: str) -> list[list[str]]:
    """给每个字符标上语义类别，返回逐行的类别数组。

    用 tokenize 而不是正则：多行字符串、f-string、注释里的引号都不会染错。
    """
    text = source if source.endswith("\n") else source + "\n"
    lines = text.split("\n")
    marks: list[list[str]] = [[""] * len(line) for line in lines]

    fstring_names = {name for name in ("FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END") if hasattr(tokenize, name)}
    fstring_types = {getattr(tokenize, name) for name in fstring_names}

    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            cls = PY_TOKEN_CLASS.get(tokenize.tok_name.get(token.type, ""), "")
            if token.type in fstring_types:
                cls = "s"
            elif token.type == tokenize.NAME:
                cls = "k" if (keyword.iskeyword(token.string) or token.string in EXTRA_KEYWORDS) else "n"
            if not cls:
                continue
            (srow, scol), (erow, ecol) = token.start, token.end
            for row in range(srow, erow + 1):
                if row - 1 >= len(marks):
                    break
                line_len = len(marks[row - 1])
                start = scol if row == srow else 0
                end = ecol if row == erow else line_len
                for col in range(start, min(end, line_len)):
                    marks[row - 1][col] = cls
    except (tokenize.TokenError, IndentationError):
        pass
    return marks[: len(source.splitlines())]


def _runs(marks: list[str], line: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not line:
        return out
    current = marks[0] if marks else ""
    buf: list[str] = []
    for index, char in enumerate(line):
        cls = marks[index] if index < len(marks) else ""
        if cls != current:
            out.append((current, "".join(buf)))
            buf = []
            current = cls
        buf.append(char)
    if buf:
        out.append((current, "".join(buf)))
    return out


def highlight_python(source: str) -> list[str]:
    marks = _py_class_map(source)
    rendered: list[str] = []
    for index, line in enumerate(source.splitlines()):
        line_marks = marks[index] if index < len(marks) else []
        pieces = []
        for cls, text in _runs(line_marks, line):
            escaped = html_mod.escape(text)
            pieces.append(f'<span class="tk-{cls}">{escaped}</span>' if cls else escaped)
        rendered.append("".join(pieces) or "&nbsp;")
    return rendered


JSON_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[{}\[\],:]|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|true|false|null')


def highlight_json(source: str) -> list[str]:
    """极简 JSON 高亮：字符串后跟冒号的当键名。"""
    out_lines: list[str] = []
    for line in source.splitlines():
        pieces: list[str] = []
        last = 0
        for match in JSON_TOKEN.finditer(line):
            if match.start() > last:
                pieces.append(html_mod.escape(line[last:match.start()]))
            token = match.group(0)
            if token.startswith('"'):
                rest = line[match.end():]
                cls = "y" if rest.lstrip().startswith(":") else "s"
            elif token in {"true", "false", "null"}:
                cls = "k"
            elif token in "{},[]:":
                cls = "o"
            else:
                cls = "m"
            pieces.append(f'<span class="tk-{cls}">{html_mod.escape(token)}</span>')
            last = match.end()
        if last < len(line):
            pieces.append(html_mod.escape(line[last:]))
        out_lines.append("".join(pieces) or "&nbsp;")
    return out_lines


def highlight_plain(source: str) -> list[str]:
    return [html_mod.escape(line) or "&nbsp;" for line in source.splitlines()]


def highlight(path: Path, source: str) -> list[str]:
    suffix = path.suffix.lower()
    if suffix == ".py":
        return highlight_python(source)
    if suffix == ".json":
        return highlight_json(source)
    return highlight_plain(source)


# --------------------------------------------------------------------- 文件

def first_docstring_line(source: str) -> str:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    doc = ast.get_docstring(tree) or ""
    return doc.strip().splitlines()[0] if doc.strip() else ""


def discover() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(ROOT).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if path.name == "__init__.py" and len(rel_parts) == 1:
            continue
        if path.name in SKIP_FILES:
            continue
        if path.suffix.lower() not in SHOW_EXT:
            continue
        files.append(path)

    def sort_key(item: Path) -> tuple[int, str]:
        rel = item.relative_to(ROOT).as_posix()
        return (ORDER.index(rel) if rel in ORDER else len(ORDER), rel)

    return sorted(files, key=sort_key)


def render_code_block(path: Path, source: str) -> str:
    lines = highlight(path, source)
    rows = []
    for number, line in enumerate(lines, start=1):
        rows.append(
            f'<div class="line"><span class="ln">{number}</span><span class="t">{line}</span></div>'
        )
    return "".join(rows)


def render_files(files: list[dict]) -> str:
    blocks = []
    for index, item in enumerate(files):
        open_attr = " open" if index < 2 else ""
        blocks.append(
            f'<details class="file"{open_attr} data-key="{html_mod.escape(item["rel"].lower())} '
            f'{html_mod.escape(item["desc"].lower())}">'
            f'<summary>'
            f'<span class="ftype t-{item["kind"]}">{item["kind"]}</span>'
            f'<span class="fpath">{html_mod.escape(item["rel"])}</span>'
            f'<span class="fdesc" title="{html_mod.escape(item["desc"])}">{html_mod.escape(item["desc"])}</span>'
            f'<span class="flines">{item["lines"]} 行</span>'
            f'</summary>'
            f'<div class="code">{item["html"]}</div>'
            f'</details>'
        )
    return "".join(blocks)


# --------------------------------------------------------------------- 数据

def load_jobs() -> tuple[list[dict], dict[str, int]]:
    db = ROOT / "data" / "jobs.db"
    if not db.exists():
        return [], {}
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM jobs ORDER BY score DESC").fetchall()
    status = {}
    try:
        status = {
            row["job_id"]: row["status"]
            for row in conn.execute(
                "SELECT a.job_id, a.status FROM applications a "
                "JOIN (SELECT job_id, MAX(id) mid FROM applications GROUP BY job_id) m ON a.id=m.mid"
            )
        }
    except sqlite3.Error:
        pass
    jobs = [dict(row) for row in rows]
    conn.close()
    return jobs, status


def render_jobs(jobs: list[dict], status: dict[str, str]) -> str:
    if not jobs:
        return '<p class="muted">还没有采集数据，先运行 run.bat collect。</p>'
    rows = []
    for job in jobs:
        verdict = job.get("verdict") or "未知"
        cls = {"推荐": "v-ok", "观望": "v-mid", "跳过": "v-no"}.get(verdict, "v-mid")
        blockers = json.loads(job.get("blockers") or "[]")
        reasons = json.loads(job.get("reasons") or "[]")
        note = "；".join(blockers) if blockers else "；".join(reasons)
        rows.append(
            "<tr>"
            f'<td class="num">{job.get("score", 0):.1f}</td>'
            f'<td><span class="tag {cls}">{html_mod.escape(verdict)}</span></td>'
            f'<td>{html_mod.escape(job.get("title") or "")}</td>'
            f'<td>{html_mod.escape(job.get("company") or "")}</td>'
            f'<td>{html_mod.escape(job.get("city") or "")}</td>'
            f'<td class="mono">{html_mod.escape(job.get("salary_raw") or "未知")}</td>'
            f'<td>{html_mod.escape(job.get("degree") or "-")}</td>'
            f'<td class="note">{html_mod.escape(note)}</td>'
            f'<td><a href="{html_mod.escape(job.get("url") or "")}" target="_blank" rel="noreferrer">打开</a></td>'
            "</tr>"
        )
    return (
        '<table class="jobs"><thead><tr>'
        "<th>分数</th><th>结论</th><th>岗位</th><th>公司</th><th>城市</th>"
        "<th>薪资</th><th>学历</th><th>理由 / 拦截</th><th>链接</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    )


# --------------------------------------------------------------------- 页面

CSS = r"""
:root{
  --bg:#f4f6f9; --card:#ffffff; --ink:#1b2733; --muted:#6b7785; --line:#e4e8ee;
  --brand:#2f6fb3; --brand-soft:#e8f1fb; --ok:#0f7b4f; --ok-soft:#e6f5ee;
  --mid:#8a5a00; --mid-soft:#fdf3e0; --no:#8a8f96; --no-soft:#f1f2f4;
  --code-bg:#0f172a; --code-ink:#dbe3ef;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0; background:var(--bg); color:var(--ink);
  font:15px/1.75 "Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;
}
a{color:var(--brand); text-decoration:none}
a:hover{text-decoration:underline}
.wrap{display:flex; gap:28px; max-width:1320px; margin:0 auto; padding:28px 24px 80px}
nav{
  position:sticky; top:24px; align-self:flex-start; flex:0 0 190px;
  background:var(--card); border:1px solid var(--line); border-radius:14px; padding:16px 12px;
  box-shadow:0 1px 2px rgba(16,24,40,.04);
}
nav .brand{font-weight:700; font-size:15px; padding:0 8px 10px; letter-spacing:.02em}
nav .brand small{display:block; font-weight:400; color:var(--muted); font-size:12px; margin-top:2px}
nav a{display:block; padding:7px 10px; border-radius:8px; color:#3a4654; font-size:14px}
nav a:hover{background:var(--brand-soft); color:var(--brand); text-decoration:none}
main{flex:1 1 auto; min-width:0}
header.hero{
  background:linear-gradient(135deg,#22456b,#2f6fb3 55%,#4a8fd4);
  color:#fff; border-radius:18px; padding:30px 32px; margin-bottom:22px;
  box-shadow:0 10px 30px rgba(34,69,107,.18);
}
header.hero h1{margin:0 0 8px; font-size:27px; letter-spacing:.01em}
header.hero p{margin:0; opacity:.92; max-width:64ch}
header.hero .pills{margin-top:16px; display:flex; flex-wrap:wrap; gap:8px}
header.hero .pill{
  background:rgba(255,255,255,.16); border:1px solid rgba(255,255,255,.25);
  padding:4px 11px; border-radius:999px; font-size:12.5px;
}
section.card{
  background:var(--card); border:1px solid var(--line); border-radius:14px;
  padding:22px 24px; margin-bottom:20px; box-shadow:0 1px 2px rgba(16,24,40,.04);
}
section.card > h2{
  margin:0 0 14px; font-size:18px; display:flex; align-items:center; gap:10px;
}
section.card > h2 .idx{
  width:24px; height:24px; border-radius:7px; background:var(--brand-soft); color:var(--brand);
  font-size:12.5px; display:grid; place-items:center; font-weight:700;
}
h3{font-size:15px; margin:20px 0 8px}
p{margin:8px 0}
.muted{color:var(--muted)}
.mono{font-family:ui-monospace,"Cascadia Code",Consolas,monospace; font-size:13px}
.stats{display:grid; grid-template-columns:repeat(auto-fit,minmax(132px,1fr)); gap:12px; margin-top:4px}
.stat{background:#fbfcfd; border:1px solid var(--line); border-radius:11px; padding:12px 14px}
.stat b{display:block; font-size:22px; line-height:1.25; letter-spacing:.01em}
.stat span{color:var(--muted); font-size:12.5px}
.flow{display:flex; flex-wrap:wrap; align-items:stretch; gap:10px; margin:14px 0 6px}
.flow .step{
  flex:1 1 160px; background:#fbfcfd; border:1px solid var(--line); border-radius:11px; padding:12px 14px;
}
.flow .step b{font-size:13.5px}
.flow .step span{display:block; color:var(--muted); font-size:12.5px; margin-top:3px}
.flow .arrow{align-self:center; color:#b6c0cc; font-size:18px}
table{border-collapse:collapse; width:100%; font-size:13.5px}
th,td{text-align:left; padding:9px 10px; border-bottom:1px solid var(--line); vertical-align:top}
th{background:#f7f9fb; color:#41505f; font-weight:600; font-size:12.5px; white-space:nowrap}
tbody tr:hover{background:#fafbfd}
td.num{font-weight:700; font-variant-numeric:tabular-nums}
td.note{color:var(--muted); font-size:12.5px; max-width:330px}
.tag{display:inline-block; padding:1px 9px; border-radius:999px; font-size:12px; white-space:nowrap}
.v-ok{background:var(--ok-soft); color:var(--ok)}
.v-mid{background:var(--mid-soft); color:var(--mid)}
.v-no{background:var(--no-soft); color:var(--no)}
.search{
  width:100%; padding:9px 13px; border:1px solid var(--line); border-radius:10px;
  font:inherit; font-size:14px; margin-bottom:12px; background:#fbfcfd;
}
.search:focus{outline:2px solid var(--brand-soft); border-color:#bcd3ea}
details.file{
  border:1px solid var(--line); border-radius:11px; margin-bottom:9px; overflow:hidden; background:#fff;
}
details.file > summary{
  display:flex; align-items:center; gap:10px; padding:10px 13px; cursor:pointer;
  list-style:none; font-size:13.5px;
}
details.file > summary::-webkit-details-marker{display:none}
details.file > summary:hover{background:#f8fafc}
details.file > summary::before{content:"▸"; color:#9aa5b1; font-size:11px; width:10px}
details.file[open] > summary::before{content:"▾"}
details.file[open] > summary{border-bottom:1px solid var(--line); background:#f8fafc}
.ftype{
  font-size:10.5px; text-transform:uppercase; letter-spacing:.04em; padding:1px 6px;
  border-radius:5px; background:#eef2f6; color:#5b6b7b; font-weight:700;
}
.t-py{background:#e9f2e6; color:#3f6b32}
.t-md{background:#eaeefb; color:#3d4c94}
.t-json{background:#fdf1e0; color:#8a5a00}
.t-bat,.t-ps1{background:#eef0f2; color:#4b5563}
.fpath{font-family:ui-monospace,Consolas,monospace; font-size:12.8px; color:#22303d}
.fdesc{color:var(--muted); font-size:12.5px; flex:1 1 auto; overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
.flines{color:#9aa5b1; font-size:12px; white-space:nowrap}
.code{
  background:var(--code-bg); color:var(--code-ink); padding:12px 0; overflow:auto; max-height:560px;
  font-family:ui-monospace,"Cascadia Code",Consolas,monospace; font-size:12.6px; line-height:1.72;
}
.code .line{display:flex; gap:14px; padding:0 16px 0 0; white-space:pre}
.code .line:hover{background:rgba(255,255,255,.04)}
.code .ln{
  flex:0 0 46px; text-align:right; color:#4b5a6f; user-select:none;
  font-variant-numeric:tabular-nums;
}
.code .t{flex:1 1 auto; white-space:pre}
.code .tk-k{color:#c792ea}
.code .tk-s{color:#9ddc9a}
.code .tk-c{color:#64748b; font-style:italic}
.code .tk-m{color:#f6a06a}
.code .tk-n{color:#dbe3ef}
.code .tk-o{color:#8fbfe0}
.code .tk-y{color:#e2c044}
.kv{display:grid; grid-template-columns:190px 1fr; gap:4px 14px; font-size:13.5px}
.kv dt{color:var(--muted)}
.kv dd{margin:0}
.warn{
  border-left:3px solid #e0b04a; background:#fffbf0; border-radius:0 10px 10px 0;
  padding:12px 16px; margin:12px 0; font-size:13.5px;
}
.warn b{color:#8a5a00}
ul.tight{margin:8px 0; padding-left:20px}
ul.tight li{margin:4px 0}
footer{color:var(--muted); font-size:12.5px; text-align:center; padding:10px 0 0}
@media (max-width:900px){
  .wrap{display:block; padding:16px}
  nav{position:static; margin-bottom:16px}
  nav a{display:inline-block}
  .kv{grid-template-columns:1fr}
}
"""

JS = r"""
const box = document.getElementById('fileSearch');
if (box) {
  box.addEventListener('input', () => {
    const q = box.value.trim().toLowerCase();
    document.querySelectorAll('details.file').forEach((el) => {
      const hit = !q || el.dataset.key.includes(q);
      el.style.display = hit ? '' : 'none';
    });
  });
}
document.querySelectorAll('.code').forEach((el) => {
  el.addEventListener('dblclick', () => {
    const text = Array.from(el.querySelectorAll('.line'))
      .map((l) => l.querySelector('.t').textContent).join('\n');
    navigator.clipboard && navigator.clipboard.writeText(text);
  });
});
"""


def build() -> Path:
    files: list[dict] = []
    total_lines = 0
    py_count = 0
    for path in discover():
        source = path.read_text(encoding="utf-8", errors="ignore")
        rel = path.relative_to(ROOT).as_posix()
        line_count = len(source.splitlines())
        total_lines += line_count
        if path.suffix == ".py":
            py_count += 1
        desc = MANUAL_DESC.get(rel) or first_docstring_line(source) or "—"
        files.append(
            {
                "rel": rel,
                "desc": desc,
                "lines": line_count,
                "kind": path.suffix.lstrip(".").lower() or "txt",
                "html": render_code_block(path, source),
            }
        )

    jobs, status = load_jobs()
    recommended = sum(1 for job in jobs if job.get("verdict") == "推荐")
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    sections = []
    sections.append(
        f"""
<header class="hero">
  <h1>实习僧 · 自动搜索投递助手</h1>
  <p>按简历自动搜索实习僧岗位 → 打分排序 → 挑出值得投的 → 用浏览器账号投递。
     采集零依赖，投递走真实浏览器；所有"页面长什么样"的知识集中在两个适配文件里。</p>
  <div class="pills">
    <span class="pill">Python 3.13</span>
    <span class="pill">标准库采集</span>
    <span class="pill">Playwright 投递</span>
    <span class="pill">SQLite 去重</span>
    <span class="pill">20 个离线测试</span>
    <span class="pill">生成于 {now}</span>
  </div>
</header>
"""
    )

    sections.append(
        f"""
<section class="card" id="overview">
  <h2><span class="idx">1</span>项目概览</h2>
  <div class="stats">
    <div class="stat"><b>{py_count}</b><span>Python 文件</span></div>
    <div class="stat"><b>{total_lines}</b><span>代码总行数</span></div>
    <div class="stat"><b>{len(jobs)}</b><span>已采集岗位</span></div>
    <div class="stat"><b>{recommended}</b><span>判为"推荐"</span></div>
    <div class="stat"><b>20</b><span>单元测试用例</span></div>
    <div class="stat"><b>0</b><span>采集所需第三方依赖</span></div>
  </div>
  <h3>三层结构，每层都能单独跑</h3>
  <div class="flow">
    <div class="step"><b>collect 采集</b><span>搜索列表 → 逐条打开详情 → 打分 → 入库<br>不需要登录，不需要装包</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>list / report 查看</b><span>终端看岗位池、导出 Excel / CSV<br>不需要登录</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>apply 投递</b><span>打开岗位页 → 点"投个简历" → 处理弹窗 → 确认<br>需要登录 + Playwright</span></div>
  </div>
  <p class="muted">去重、断点续跑、每日限额都存在本地 SQLite 里，重复运行不会重复投。</p>
</section>
"""
    )

    sections.append(
        """
<section class="card" id="pipeline">
  <h2><span class="idx">2</span>数据流</h2>
  <div class="flow">
    <div class="step"><b>resume.md</b><span>简历文本（md/txt/docx/pdf）</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>resume.py</b><span>抽技能、归一化关键词</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>collector.py</b><span>urllib 抓 SSR 页面，随机间隔 2–4.5 秒</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>htmlsite.py</b><span>解析成结构化字段</span></div>
  </div>
  <div class="flow">
    <div class="step"><b>matcher.py</b><span>相关性 45% + 匹配度 55% + 硬性拦截</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>store.py</b><span>SQLite 去重、投递记录、每日计数</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>reporter.py</b><span>CSV + Excel 报表</span></div>
    <div class="arrow">→</div>
    <div class="step"><b>applier.py</b><span>Playwright 点按钮、处理弹窗</span></div>
  </div>
  <div class="warn">
    <b>踩到的坑：</b>列表页的薪资和"5天/周"被站点用自定义字体换成了私用区字符（<span class="mono">&#xe88c;</span> 这种乱码），
    直接读会得到垃圾数据。所以程序只从列表页取标题/公司/城市，金额、天数、月数一律到<b>详情页读明文</b>，
    读不到就记"未知"，绝不猜。
  </div>
</section>
"""
    )

    sections.append(
        f"""
<section class="card" id="data">
  <h2><span class="idx">3</span>实测结果（{len(jobs)} 个岗位，来自真实页面）</h2>
  <p class="muted">直接读 data/jobs.db，和你运行 run.bat collect 得到的是同一份数据。</p>
  {render_jobs(jobs, status)}
</section>
"""
    )

    sections.append(
        r"""
<section class="card" id="score">
  <h2><span class="idx">4</span>打分怎么算</h2>
  <p>不是简单关键词命中，拆成两个能解释的维度，分数可追溯：</p>
  <div class="flow">
    <div class="step"><b>相关性 · 45%</b><span>标题与 target_titles 的相似度（75%）+ 描述里出现几个方向词（25%）</span></div>
    <div class="step"><b>匹配度 · 55%</b><span>岗位要求的技能按权重加权，简历覆盖了多少；样本太小时做平滑</span></div>
    <div class="step"><b>硬性拦截</b><span>命中即"跳过"，分数再高也没用</span></div>
  </div>
  <h3>匹配度的平滑</h3>
  <p class="muted">岗位只写了一两个技能时，命中率不能直接当 100%，否则"信息越少分越高"。
     用先验把样本量小的岗位往中间拉：
     <span class="mono">fit = (覆盖权重 + 4 × 0.35) / (要求权重 + 4)</span>。</p>
  <h3>拦截项</h3>
  <ul class="tight">
    <li>学历要求高于你（<span class="mono">profile.degree</span>，本科/硕士/博士按等级比较）</li>
    <li>城市不在 <span class="mono">match.cities</span> 里</li>
    <li>标题/公司名命中 <span class="mono">exclude_keywords</span>；正文命中 <span class="mono">exclude_in_description</span></li>
    <li>日薪达不到 <span class="mono">min_day_salary</span>、每周到岗天数过多、实习期过长</li>
    <li>缺少 <span class="mono">must_have</span> 里的必需技能</li>
  </ul>
  <h3>剔除词表（移植自 D:\ds_files\boss\boss-auto 的 BOSS 面板）</h3>
  <p class="muted">
    管线是"方向白名单 + 岗位类型排除 + 脏活扣分"，键名与 BOSS 项目的 config.yaml 一一对应：
    <span class="mono">direction_words</span>（标题必须含其一）、<span class="mono">exclude_roles</span>（46 个岗位类型词）、
    <span class="mono">direction_exceptions</span>（数据产品/数据运营 例外放行）、
    <span class="mono">dirty_keywords</span>（纯取数 -12、搬运 -10、数据标注 -12…）、
    <span class="mono">big_company_names</span>（+6）、<span class="mono">salary_bonus_step/pts</span>（超门槛每 50 元 +5）、
    <span class="mono">salary_tolerance</span>（下限容差 10 元）、<span class="mono">wrong_direction_keywords</span>（JD 偏工程时分级扣分）。
  </p>
  <div class="warn">
    <b>实测：</b>拿关键词"数据"试了一轮，10 个岗位里 9 个被 <span class="mono">direction_words</span> /
    <span class="mono">exclude_roles</span> 干掉（数据开发、数据研发、数据应用工程师、数据战略规划助理），
    只剩"数据科学实习生-TikTok"进推荐。另外修了两个误伤：福利标签"补充医疗保险"会撞"保险"排除词、
    实习岗做"数据清洗"被当成脏活扣分——都已从规则里去掉。
  </div>
  <p class="muted">
    招转培/销售马甲那批词（岗前培训、培训费、押金、包就业、提成、客户资源…）在实习僧的 JD 里一次没命中，
    留着当保险；真正能筛出问题的是公司：<span class="mono">red_flag_companies</span>（万宝盛华等
    人力资源服务商代招）+ 新采的<b>行业</b>字段。
  </p>
  <h3>日薪门槛的两种口径</h3>
  <p class="muted">
    <span class="mono">min_day_salary: 200</span> 时：<span class="mono">salary_compare: "min"</span>
    表示只有<b>下限</b>达到 200 才算（200-300 过，120-200 不过）；
    改成 <span class="mono">"max"</span> 则上限达到即可（120-200 也过）。
    不用改文件：<span class="mono">run.bat rescore --salary-compare max</span> 直接对比两种口径。
    薪资面议的岗位在 <span class="mono">salary_unknown: "watch"</span> 下降级为"观望"，不一刀切掉。
  </p>
  <p>结论分三档：<span class="tag v-ok">推荐</span> 够分且无拦截 ·
     <span class="tag v-mid">观望</span> 差一点或薪资面议 ·
     <span class="tag v-no">跳过</span> 有拦截或分数太低。
     <span class="mono">apply</span> 默认只投"推荐"。</p>
</section>
"""
    )

    sections.append(
        r"""
<section class="card" id="cli">
  <h2><span class="idx">5</span>命令</h2>
  <table>
    <thead><tr><th>命令</th><th>作用</th><th>需要登录</th></tr></thead>
    <tbody>
      <tr><td class="mono">run.bat collect --pages 2</td><td>每个关键词抓 2 页，打分入库</td><td>否</td></tr>
      <tr><td class="mono">run.bat collect --max-details 20</td><td>本次最多打开 20 个详情页</td><td>否</td></tr>
      <tr><td class="mono">run.bat collect --refresh</td><td>已采集过的也重新打分（改配置后用）</td><td>否</td></tr>
      <tr><td class="mono">run.bat list --verdict 推荐</td><td>终端查看岗位池</td><td>否</td></tr>
      <tr><td class="mono">run.bat rescore</td><td>改了门槛/权重后重新打分，不重新抓页面</td><td>否</td></tr>
      <tr><td class="mono">run.bat import-resume --pdf 简历.pdf</td><td>PDF 简历转成 resume.md</td><td>否</td></tr>
      <tr><td class="mono">run.bat report</td><td>导出 CSV + Excel</td><td>否</td></tr>
      <tr><td class="mono">run.bat login</td><td>打开浏览器登录一次，登录态本地保存</td><td>是</td></tr>
      <tr><td class="mono">run.bat apply --dry-run</td><td>预检：能不能投、投哪份简历（不发送）</td><td>否</td></tr>
      <tr><td class="mono">run.bat apply --confirm</td><td>逐条确认后投递（接口方式，不操作页面）</td><td>是</td></tr>
      <tr><td class="mono">run.bat apply --confirm --yes</td><td>逐条确认但自动回答 y</td><td>是</td></tr>
      <tr><td class="mono">run.bat apply --via browser</td><td>回退到模拟点击（接口失效时）</td><td>是</td></tr>
      <tr><td class="mono">run.bat apply --auto --limit 5</td><td>自动投 5 份（需开 apply.enabled）</td><td>是</td></tr>
      <tr><td class="mono">run.bat inspect</td><td>打印投递弹窗真实结构（适配改版用）</td><td>是</td></tr>
      <tr><td class="mono">run.bat doctor</td><td>环境自检</td><td>否</td></tr>
    </tbody>
  </table>
  <div class="warn" style="margin-top:16px">
    <b>本机 PATH 里的 python 已失效</b>（指向被删掉的 <span class="mono">D:\Python2024</span>），
    直接敲 <span class="mono">python</span> 会报 "Unable to create process"。
    用 <span class="mono">run.bat</span> 最省事，它会自己找可用的解释器。
  </div>
</section>
"""
    )

    sections.append(
        """
<section class="card" id="risk">
  <h2><span class="idx">6</span>限制与风险</h2>
  <div class="warn">
    <b>投递弹窗的结构尚未在你的账号下验证。</b>
    未登录时点"投个简历"只会弹登录框（已截图确认），所以选简历 / 打招呼语 / 确认按钮那一步
    是按 Element UI 的通用结构写的。点不到确认时，程序会把现场截图和 HTML 存进
    <span class="mono">data/apply-fail/</span>，状态记"需要人工"，不会假装成功。
    第一次请务必带 <span class="mono">--confirm</span> 盯一遍；结构不一样就跑 <span class="mono">inspect</span> 看真实 DOM。
  </div>
  <ul class="tight">
    <li><b>限速与限额是刻意的：</b>一次 6 份、一天 12 份、间隔 15–40 秒随机；命中验证码类字样立即停止，不绕过。</li>
    <li><b>批量投递本身在平台风控射程内。</b>投得准比投得多有用，建议一天不超过 10 份。</li>
    <li><b>登录必须你本人完成。</b>短信 / 密码 / 扫码都要人工输入，程序只负责保存登录态。</li>
    <li><b>页面改版会让选择器失效。</b>所有页面知识集中在 <span class="mono">site.py</span> 和 <span class="mono">htmlsite.py</span>，改版时只改这两处。</li>
    <li><b>打招呼语会随投递发出去。</b>发之前自己读一遍，别把简历里不想公开的信息带上。</li>
  </ul>
</section>
"""
    )

    sections.append(
        f"""
<section class="card" id="files">
  <h2><span class="idx">7</span>全部源码（{len(files)} 个文件 · {total_lines} 行）</h2>
  <input class="search" id="fileSearch" placeholder="搜索文件名或说明，例如 cli / 投递 / matcher">
  <p class="muted" style="font-size:12.5px">点标题展开；代码区双击可复制整段（需要浏览器授权剪贴板）。
     你的 <span class="mono">resume.md</span> 含个人信息，没有放进这一页。</p>
  {render_files(files)}
</section>
"""
    )

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>项目总览 · 实习僧自动搜索投递助手</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<nav>
  <div class="brand">实习僧助手<small>项目总览</small></div>
  <a href="#overview">概览</a>
  <a href="#pipeline">数据流</a>
  <a href="#data">实测结果</a>
  <a href="#score">打分逻辑</a>
  <a href="#cli">命令</a>
  <a href="#risk">限制与风险</a>
  <a href="#files">全部源码</a>
</nav>
<main>
{''.join(sections)}
<footer>由 tools/build_overview.py 生成 · {now} · 本页不联网，可直接双击打开</footer>
</main>
</div>
<script>{JS}</script>
</body>
</html>
"""
    OUT.write_text(doc, encoding="utf-8")
    return OUT


if __name__ == "__main__":
    path = build()
    size = path.stat().st_size / 1024
    print(f"已生成 {path}（{size:.0f} KB）")
