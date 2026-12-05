"""节奏控制：让自动化操作的速度接近真人，降低触发风控的概率。"""

from __future__ import annotations

import random
import time


def pause(lo: float, hi: float) -> float:
    """在 [lo, hi] 之间随机停顿，返回实际停顿秒数。"""
    lo, hi = max(0.0, float(lo)), max(0.0, float(hi))
    if hi < lo:
        lo, hi = hi, lo
    seconds = random.uniform(lo, hi)
    if seconds > 0:
        time.sleep(seconds)
    return seconds


def short_pause() -> float:
    """页面内小动作之间的停顿。"""
    return pause(0.3, 0.9)


def between_applies(lo: float, hi: float) -> None:
    """两次投递之间的长停顿。"""
    pause(lo, hi)


def type_like_human(page, selector: str, text: str) -> None:
    """逐字输入，模拟真人打字；失败时退化为直接填充。"""
    try:
        locator = page.locator(selector).first
        locator.click()
        locator.fill("")
        for ch in text:
            page.keyboard.type(ch)
            time.sleep(random.uniform(0.02, 0.08))
    except Exception:
        try:
            page.locator(selector).first.fill(text)
        except Exception:
            pass
