"""把投递失败的原因归类，写进数据库，方便事后统计。

为什么要分类：投递失败的原始文案五花八门（"职位已下线，去看看其他职位吧～"、
"附件简历不可投（站点提示：请完善中&英文简历后投递）"…），直接统计等于没法统计。
这里把文案归成 6 类，原始文案仍保留在 note 里，分类结果放进 fail_reason。

分类是"按关键字顺序命中"，越靠前越具体，避免"简历"这种宽词吃掉别的分类。
"""

from __future__ import annotations

import re

# (分类码, 中文标签, 关键字)
RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("offline", "职位已下线", ("职位已下线", "已下线", "已下架", "已关闭", "职位不存在", "no longer")),
    ("resume", "简历不可投", ("附件简历不可投", "完善中&英文", "完善中英文", "简历不可投", "没有可投的简历",
                            "请先完善简历", "简历不完整")),
    ("risk", "风控/验证", ("验证码", "操作过于频繁", "账号异常", "网络环境存在风险", "安全验证",
                        "访问受限", "拦截")),
    ("login", "未登录", ("未登录", "请登录", "401", "登录已失效", "登录态")),
    ("applied", "已投递过", ("已经投过", "已投递过", "重复投递")),
    ("quota", "投递次数上限", ("上限", "次数已用完", "额度")),
    ("notfound", "页面/按钮异常", ("没有找到投递按钮", "按钮", "页面结构")),
]

LABELS = {code: label for code, label, _ in RULES}
LABELS["unknown"] = "未分类"

_CODE_BY_LABEL = {label: code for code, label, _ in RULES}


def classify(text: str | None) -> tuple[str, str]:
    """返回 (分类码, 中文标签)。示例：

    >>> classify("接口预检失败：职位已下线，去看看其他职位吧～")
    ('offline', '职位已下线')
    >>> classify("附件简历不可投（站点提示：请完善中&英文简历后投递）")
    ('resume', '简历不可投')
    >>> classify("")
    ('unknown', '未分类')
    """
    raw = str(text or "").strip()
    if not raw:
        return "unknown", LABELS["unknown"]
    for code, label, words in RULES:
        if any(word in raw for word in words):
            return code, label
    return "unknown", LABELS["unknown"]


def describe(status: str | None, note: str | None) -> tuple[str, str]:
    """给一条投递记录生成 (fail_reason, 展示用文案)。

    - 成功/跳过等非失败状态：fail_reason 留空
    - 失败状态：分类 + 原始文案（截断，避免注释字段过长）
    """
    if status != "failed":
        return "", ""
    code, label = classify(note)
    clean = re.sub(r"\s+", " ", str(note or "")).strip()
    if len(clean) > 120:
        clean = clean[:117] + "…"
    return label, clean
