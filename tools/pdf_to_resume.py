"""PDF 简历转 resume.md —— 独立脚本入口。

等价命令（推荐，不用记路径）：
    python -m shixiseng import-resume --pdf "D:\\简历.pdf" --force

直接跑本脚本：
    python tools/pdf_to_resume.py "D:\\简历.pdf" --out resume.md --force
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shixiseng.pdfresume import convert  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="PDF 简历转 resume.md")
    parser.add_argument("pdf", help="PDF 路径")
    parser.add_argument("--out", default=str(ROOT / "resume.md"), help="输出文件，默认 resume.md")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的输出文件")
    args = parser.parse_args()

    out, length = convert(Path(args.pdf).expanduser(), Path(args.out), force=args.force)
    print(f"已写入 {out}（{length} 字符）")
    print("请打开看一眼：段落顺序、折行、表格是否正常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
