"""实习僧自动搜索投递助手。"""

from __future__ import annotations

import pathlib
import sys

__version__ = "1.0.0"

# 项目里如果带了一份已下载好的依赖（.pkgs 目录，例如 pip 装不上时手动放的
# playwright），先把它加进搜索路径，这样不用设置 PYTHONPATH 也能直接跑。
_vendored = pathlib.Path(__file__).resolve().parent.parent / ".pkgs"
if _vendored.is_dir() and str(_vendored) not in sys.path:
    sys.path.insert(0, str(_vendored))
