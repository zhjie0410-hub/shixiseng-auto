"""站点适配层：URL 构造、页面字段抽取、文本清洗。

所有和"实习僧页面长什么样"有关的知识都集中在这里。页面改版时只需要改这个文件。

抽取方式说明：
- 用 Playwright 在真实浏览器里执行一小段 JS 读 DOM，而不是请求接口。
  好处是不依赖站点的私有接口和签名，行为与真人浏览一致。
- 列表页的薪资/天数会被站点用自定义字体的私用区字符（\ue000-\uf8ff）替换掉，
  属于字体混淆。因此列表页只取标题/公司/城市等文本字段，
  薪资、每周天数、实习月数一律到详情页读取（详情页是明文）。
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

BASE = "https://www.shixiseng.com"
SEARCH_PATH = "/interns"

PUA_RE = re.compile(r"[\ue000-\uf8ff]")

# 列表页：一个岗位卡片
JS_LIST = r"""
() => {
  const text = (el) => (el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const items = Array.from(document.querySelectorAll('.intern-item'));
  return items.map((el) => {
    const titleEl = el.querySelector('.intern-detail__job a.title');
    const companyEl = el.querySelector('.intern-detail__company a.title');
    const cityEl = el.querySelector('.intern-detail__job .city');
    const labels = Array.from(el.querySelectorAll('.intern-label')).map(text);
    return {
      job_id: el.getAttribute('data-intern-id') || '',
      title: titleEl ? text(titleEl) : '',
      href: titleEl ? titleEl.href : '',
      company: companyEl ? text(companyEl) : '',
      city: cityEl ? text(cityEl) : '',
      tags: labels,
    };
  });
}
"""

# 详情页：岗位正文与要求
JS_DETAIL = r"""
() => {
  const text = (el) => (el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const first = (sel) => text(document.querySelector(sel));
  const all = (sel) => Array.from(document.querySelectorAll(sel)).map(text).filter(Boolean);
  return {
    title: first('.new_job_name'),
    salary: first('.job_money'),
    city: first('.job_position') || (document.querySelector('.job_position') || {}).title || '',
    company_position: first('.com_position'),
    degree: first('.job_academic'),
    week: first('.job_week'),
    times: all('.job_time'),
    published: first('.job_date'),
    tags: all('.job_good_list span'),
    description: first('.job_detail'),
    company: first('.com_intro .com-name'),
    body: text(document.body).slice(0, 4000),
  };
}
"""

# 判断页面是否处于未登录状态（多套特征一起看，够用就行）
JS_LOGIN_HINT = r"""
() => {
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const has = (sel) => { const el = document.querySelector(sel); return !!el && vis(el); };
  const txt = ((document.body && document.body.innerText) || '').slice(0, 3000);
  const loginWords = ['登录/注册', '扫码登录', '密码登录', '立即登录', '微信扫一扫'];
  return {
    // 未登录时页面右上角一定是"登录/注册"
    login_button: has('.login-btn, .header-login, .login-text') ||
                  loginWords.some((w) => txt.includes(w)),
    // 点投递会弹出登录浮层
    login_overlay: has('.footer-login--is-show'),
    avatar: has('.user-avatar, .header-avatar, .user-info, .avatar-wrap'),
    cookie_names: document.cookie.split(';').map((c) => c.split('=')[0].trim()),
  };
}
"""

# 投递弹窗：把可见弹窗的结构吐出来，便于人工核对/适配改版
JS_DIALOG = r"""
() => {
  const text = (el) => (el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const dialogs = Array.from(document.querySelectorAll('.el-dialog, .ant-modal, [role="dialog"], .dialog-wrap'))
    .filter(visible);
  return dialogs.map((d) => ({
    cls: d.className,
    text: text(d).slice(0, 600),
    buttons: Array.from(d.querySelectorAll('button, .el-button, .btn')).map(text).filter(Boolean),
    radios: Array.from(d.querySelectorAll('input[type=radio], .el-radio')).map((r) => text(r) || r.value),
    textareas: Array.from(d.querySelectorAll('textarea, input[type=text]')).map((t) => t.placeholder || ''),
  }));
}
"""

CONFIRM_TEXTS = ("确认投递", "确定投递", "确认申请", "立即投递", "投递简历", "确认", "确定", "提交")
SUCCESS_TEXTS = ("投递成功", "已投递", "简历已送达", "投递已完成", "申请成功")

# 页面顶部的浮动提示（投递成功/失败都在这里）
JS_TOAST = r"""
() => {
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const nodes = Array.from(document.querySelectorAll(
    '.el-message, .el-notification, .el-message-box, [class*="toast"], [class*="Toast"]'
  )).filter(vis);
  return nodes.map((el) => (el.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).slice(0, 5);
}
"""


def search_url(
    *,
    keyword: str,
    page: int = 1,
    city: str = "全国",
    type_: str = "intern",
    degree: str = "",
    months: str = "",
    days: str = "",
    salary: str = "-0",
    official: str = "",
    publish_time: str = "",
    sort_type: str = "",
) -> str:
    """按站点实际参数拼搜索地址，空参数不拼（避免被当成筛选条件）。"""
    params: list[tuple[str, str]] = [
        ("page", str(page)),
        ("type", type_),
        ("keyword", keyword),
    ]
    optional = {
        "months": months,
        "days": days,
        "degree": degree,
        "official": official,
        "salary": salary,
        "publishTime": publish_time,
        "sortType": sort_type,
        "city": city,
    }
    for key, value in optional.items():
        if value not in (None, ""):
            params.append((key, str(value)))
    return f"{BASE}{SEARCH_PATH}?{urlencode(params)}"


def job_url(job_id: str) -> str:
    return f"{BASE}/intern/{job_id}"


def normalize_id(href_or_id: str) -> str:
    """从链接里取出 inn_xxx 形式的岗位 id。"""
    if not href_or_id:
        return ""
    match = re.search(r"(inn_[A-Za-z0-9]+)", href_or_id)
    return match.group(1) if match else href_or_id.strip()


def is_obfuscated(text: str) -> bool:
    return bool(PUA_RE.search(text or ""))


def clean_city(text: str) -> str:
    """列表页城市形如 "省-石家庄市"，去掉省份前缀。"""
    text = (text or "").strip()
    if "-" in text:
        text = text.split("-")[-1]
    return text.replace(" ", "")


def parse_days_per_week(text: str) -> int | None:
    """'5天／周' -> 5"""
    if not text or is_obfuscated(text):
        return None
    match = re.search(r"(\d+)\s*天", text)
    return int(match.group(1)) if match else None


def parse_months(texts: list[str]) -> int | None:
    """['实习3个月', '提供转正机会'] -> 3"""
    for text in texts or []:
        if not text or is_obfuscated(text):
            continue
        match = re.search(r"(\d+)\s*个月", text)
        if match:
            return int(match.group(1))
    return None


def parse_published(text: str) -> str:
    """'2026-08-12 09:07:53 刷新' -> '2026-08-12'"""
    if not text:
        return ""
    match = re.search(r"\d{4}-\d{2}-\d{2}", text)
    return match.group(0) if match else text.strip()[:20]
