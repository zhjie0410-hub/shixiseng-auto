"""岗位信息模型与匹配打分。

打分拆成两个可以解释的维度：

- 相关性 relevance：岗位本身是不是我想找的方向（标题 + 方向关键词）
- 匹配度 fit：这个岗位要求的技能，我简历里覆盖了多少（按技能权重加权）

最终分 = 100 * (w_rel * relevance + w_fit * fit)，再叠加硬性过滤的"拦截项"。
拦截项非空时，无论分数多高都不会进入投递候选。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .config import Cfg
from .resume import Resume, contains_keyword, norm_key

DEGREE_RANK = {"不限": 0, "学历不限": 0, "专科": 1, "大专": 1, "本科": 2, "硕士": 3, "研究生": 3, "博士": 4}

# 命中这些前缀说明是否定说法（"不加班""无双休"），不该当成风险词
NEGATION_PREFIX = ("不", "无", "免", "没有", "无需")


def _occurrences(text: str, word: str):
    start = 0
    while True:
        index = text.find(word, start)
        if index < 0:
            return
        yield index
        start = index + 1


def find_phrase(text: str, word: str) -> bool:
    """文本里是否出现该词；出现在"不/无/免"后面不算。"""
    if not word:
        return False
    for index in _occurrences(text, word):
        prefix = text[max(0, index - 2): index]
        if any(prefix.endswith(neg) for neg in NEGATION_PREFIX):
            continue
        return True
    return False


def detect_red_flags(text: str, red_flags: dict) -> list[str]:
    """按类别返回命中的风险项，例如 ["外包/驻场（驻场）", "作息（单休）"]。"""
    hits: list[str] = []
    for label, words in (red_flags or {}).items():
        for word in words if isinstance(words, list) else [words]:
            if find_phrase(text, str(word)):
                hits.append(f"{label}（{word}）")
                break
    return hits


@dataclass
class Job:
    job_id: str
    title: str
    company: str = ""
    industry: str = ""
    city: str = ""
    salary_raw: str = ""
    salary_min_day: float | None = None
    salary_max_day: float | None = None
    degree: str = ""
    days_per_week: int | None = None
    months: int | None = None
    tags: list[str] = field(default_factory=list)
    url: str = ""
    published: str = ""
    description: str = ""
    score: float = 0.0
    verdict: str = ""
    reasons: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    def heat_text(self) -> str:
        """参与技能匹配的文本：标题 + 标签 + 职位描述。"""
        return " ".join([self.title, *self.tags, self.description]).lower()

    def one_line(self) -> str:
        bits = [self.title]
        if self.company:
            bits.append(self.company)
        if self.city:
            bits.append(self.city)
        if self.salary_raw:
            bits.append(self.salary_raw)
        return " | ".join(bits)


# ---------------------------------------------------------------- 字段解析

_SALARY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[-~—]\s*(\d+(?:\.\d+)?)")
_SALARY_SINGLE_RE = re.compile(r"(\d+(?:\.\d+)?)")


def parse_salary(raw: str, workdays_per_month: float = 21.75) -> tuple[float | None, float | None]:
    """把 "200-300元/天"、"3-5K/月" 统一换算成元/天，便于横向比较。"""
    if not raw:
        return None, None
    text = raw.replace(" ", "").upper()
    unit_is_month = ("月" in text) or ("K" in text) or ("千" in text and "天" not in text)
    scale = 1.0
    if "K" in text or "千" in text:
        scale = 1000.0

    match = _SALARY_RE.search(text)
    if match:
        lo, hi = float(match.group(1)) * scale, float(match.group(2)) * scale
    else:
        single = _SALARY_SINGLE_RE.search(text)
        if not single:
            return None, None
        lo = hi = float(single.group(1)) * scale

    if unit_is_month:
        lo, hi = lo / workdays_per_month, hi / workdays_per_month
    return round(lo, 1), round(hi, 1)


def parse_degree(raw: str) -> str:
    if not raw:
        return ""
    for key in ("博士", "硕士", "研究生", "本科", "大专", "专科"):
        if key in raw:
            return "硕士" if key == "研究生" else ("大专" if key == "专科" else key)
    if "不限" in raw:
        return "不限"
    return raw.strip()[:8]


def parse_int(text: str) -> int | None:
    match = re.search(r"\d+", text or "")
    return int(match.group()) if match else None


# ---------------------------------------------------------------- 打分

def _title_similarity(job_title: str, targets: list[str]) -> tuple[float, str]:
    """返回 (0~1 的相似度, 命中的目标岗位名)。"""
    title = (job_title or "").lower()
    if not title:
        return 0.0, ""
    best_score, best_target = 0.0, ""
    for target in targets:
        t = target.lower()
        if t and t in title:
            return 1.0, target
        ratio = SequenceMatcher(None, t, title).ratio()
        # 目标词被拆开也算部分命中，例如 "数据 分析实习生"
        compact_title = title.replace(" ", "")
        if t and t in compact_title:
            ratio = max(ratio, 0.85)
        if ratio > best_score:
            best_score, best_target = ratio, target
    return min(best_score, 1.0), best_target


def _skill_hits(text: str, skills: dict[str, int]) -> dict[str, int]:
    """在文本里找出命中的技能词，长词优先，归一化后去重（Power BI / powerbi 只算一次）。"""
    hits: dict[str, int] = {}
    seen: set[str] = set()
    lowered = text.lower()
    for skill, weight in sorted(skills.items(), key=lambda kv: -len(kv[0])):
        key = norm_key(skill)
        if not key or key in seen:
            continue
        if contains_keyword(lowered, skill) or contains_keyword(lowered.replace(" ", ""), key):
            hits[skill] = int(weight)
            seen.add(key)
    return hits


def score_job(job: Job, resume: Resume, cfg: Cfg) -> Job:
    match_cfg = cfg.section("match")
    targets = [str(t) for t in match_cfg.get("target_titles", [])]
    skills: dict[str, int] = dict(match_cfg.get("skills", {}))
    weight_rel = float(match_cfg.get("weight_relevance", 0.45))
    weight_fit = float(match_cfg.get("weight_fit", 0.55))

    haystack = job.heat_text()

    # --- 相关性
    sim, target = _title_similarity(job.title, targets)
    direction_hits = [t for t in targets if t.lower() in haystack]
    direction_score = min(len(direction_hits) / 2.0, 1.0)
    relevance = 0.75 * sim + 0.25 * direction_score

    # --- 匹配度（岗位要的技能，我覆盖了多少）
    job_skills = _skill_hits(haystack, skills)
    resume_keys = {norm_key(item) for item in resume.skills}
    # 平滑：岗位只写了一两个技能时，命中率不能直接当 100%，
    # 用先验把样本量小的岗位往中间拉，避免"信息越少分越高"。
    prior_weight = 4.0
    prior_fit = 0.35
    if job_skills:
        total = sum(job_skills.values())
        covered = {s: w for s, w in job_skills.items() if norm_key(s) in resume_keys}
        fit = (sum(covered.values()) + prior_weight * prior_fit) / (total + prior_weight)
    else:
        total = 0
        covered = {}
        fit = prior_fit  # 岗位没写技术要求，只能靠相关性决定

    score = 100.0 * (weight_rel * relevance + weight_fit * fit)

    # --- 解释
    reasons: list[str] = []
    blockers: list[str] = []

    title_low = (job.title or "").lower()
    # 排除词用 title_scope（标题+公司，不含福利标签）；脏活/风险词用 haystack_all（含正文）
    title_scope = f"{job.title} {job.company}"
    haystack_all = f"{title_scope} {' '.join(job.tags)} {haystack}"

    # --- 方向白名单（硬门槛）：标题必须含方向词之一
    # 移植自 BOSS 面板的 job.direction_words：排除词永远堵不全，
    # 只有要求"标题本身就是这个方向"才稳。
    direction_words = [str(w) for w in match_cfg.get("direction_words", []) or []]
    direction_hits_title = [w for w in direction_words if w and w.lower() in title_low]
    exceptions = [str(w) for w in match_cfg.get("direction_exceptions", []) or []]
    exception_hits = [w for w in exceptions if w and w.lower() in title_low]
    if direction_words and not (direction_hits_title or exception_hits):
        blockers.append(f"标题不是目标方向（{job.title}）")

    # --- 岗位类型排除（只查标题）
    # 搜"数据分析"会混进数据标注/数据采集/运维/产品等，排除后只留分析方向。
    # 两种豁免：
    #   1) direction_exceptions（数据产品/数据运营 这类名不副实的）
    #   2) 标题里已经出现强方向词（"数据分析（消费内容策略）"不该被"内容"误杀）
    exclude_roles = [str(w) for w in match_cfg.get("exclude_roles", []) or []]
    role_hits = [w for w in exclude_roles if w and w.lower() in title_low]

    strong_words = [str(w) for w in match_cfg.get("strong_direction_words", []) or []]
    strong_hits = [w for w in strong_words if w and w.lower() in title_low]

    # 硬排除词（销售/地推/中介…）优先级最高：不能被强方向词豁免，
    # 否则"销售数据分析"会因为含"数据分析"而混进来
    hard_words = [str(k) for k in match_cfg.get("exclude_keywords", []) or []]
    hard_in_title = [k for k in hard_words if k and k in title_low]

    if role_hits and not (exception_hits or (strong_hits and not hard_in_title)):
        blockers.append("岗位类型不符：" + "、".join(role_hits[:3]))

    if target and sim >= 0.85:
        reasons.append(f"标题命中方向「{target}」")
    elif sim >= 0.5:
        reasons.append(f"标题接近「{target or targets[0]}」")
    if covered:
        names = "、".join(sorted(covered)[:6])
        reasons.append(f"技能命中 {len(covered)}/{len(job_skills)}（{names}）")
    elif job_skills:
        reasons.append("岗位要的技能简历里都没写")
    else:
        reasons.append("岗位描述里没有可识别的技能要求，匹配度无法评估")
    gaps = sorted(set(job_skills) - set(covered))
    if gaps:
        reasons.append("待补：" + "、".join(gaps[:5]))

    if not job_skills and not bool(match_cfg.get("allow_unknown", True)):
        blockers.append("岗位未写技能要求（allow_unknown=false）")

    # 只投大厂（search.only_big_companies=true 时生效）：
    # 小公司同名岗位分数往往更高，但不该占额度。
    if bool(cfg.section("search").get("only_big_companies", False)):
        big_names = [str(n) for n in (match_cfg.get("big_company_names", []) or [])]
        company_str = str(job.company or "")
        if big_names and not any(n and n.lower() in company_str.lower() for n in big_names):
            blockers.append(f"非目标大厂（{company_str}）")

    allowed_cities = [str(c) for c in match_cfg.get("cities", []) or []]
    if allowed_cities and job.city and not any(c in job.city for c in allowed_cities):
        blockers.append(f"城市不符（{job.city}）")

    # 排除词只查"标题 + 公司名"：很多正经数据岗的 JD 里会出现
    # "支持销售团队""赋能销售"，扫全文会把它们误杀；
    # 也不能查福利标签——"补充医疗保险""五险一金"会让"保险"误伤一片。
    exclude = [str(k) for k in match_cfg.get("exclude_keywords", [])]
    hit_exclude = [k for k in exclude if k and k in title_scope]

    deep_exclude = [str(k) for k in match_cfg.get("exclude_in_description", [])]
    hit_deep = [k for k in deep_exclude if k and k in haystack_all]

    if hit_exclude or hit_deep:
        blockers.append("排除词命中：" + "、".join((hit_exclude + hit_deep)[:3]))

    # 风险词：扣分 + 提示，不直接判死（外包、单休这类要看人判断）
    flags = detect_red_flags(haystack_all, match_cfg.get("red_flags", {}))

    # 机构和行业单独判断：只比对"行业""公司名"这两个字段，
    # 避免正文里"与人力资源部协作"这种误报
    industry_hits = [
        word for word in match_cfg.get("red_flag_industries", []) or []
        if word and word in (job.industry or "")
    ]
    if industry_hits:
        flags.append(f"行业「{job.industry}」可能是外包/中介/派遣")

    company_hits = [
        word for word in match_cfg.get("red_flag_companies", []) or []
        if word and word in (job.company or "")
    ]
    if company_hits:
        flags.append(f"公司「{job.company}」是人力资源服务商，确认是自有岗位还是派驻")
    penalty = float(match_cfg.get("red_flag_penalty", 0) or 0) * len(flags)
    if flags:
        reasons.append("风险提示：" + "、".join(flags) + (f"（-{penalty:.0f} 分）" if penalty else ""))

    # 公司拉黑：手动点名不投的公司（比"排除词"更精确）
    ban_companies = [str(w) for w in match_cfg.get("exclude_companies", []) or []]
    ban_hits = [w for w in ban_companies if w and w in (job.company or "")]
    if ban_hits:
        blockers.append("公司拉黑：" + "、".join(ban_hits[:3]))

    must = [str(k) for k in match_cfg.get("must_have", [])]
    missing_must = [k for k in must if not contains_keyword(haystack, k)]
    if missing_must:
        blockers.append("缺少必需技能：" + "、".join(missing_must))

    # 命中任一即可（专业名称这种同义词场景用这个，别用 must_have 的全命中）
    must_any = [str(k) for k in match_cfg.get("must_have_any", []) or []]
    if must_any and not any(contains_keyword(haystack, k) for k in must_any if k):
        blockers.append("JD 未提到任一关键词：" + "、".join(must_any[:4]))

    salary_floor = float(match_cfg.get("min_day_salary", 0) or 0)
    # 公司白名单：命中的公司不看日薪门槛（用于字节/百度/小红书这类大厂低薪岗）
    _exempt = [str(x) for x in (match_cfg.get("salary_exempt_companies") or []) if str(x).strip()]
    if salary_floor > 0 and any(e in (job.company or "") for e in _exempt):
        reasons.append("薪资门槛豁免（重点公司）")
        salary_floor = 0
    salary_unknown = False
    if salary_floor > 0:
        # 规则移植自 BOSS 面板的 core/salary.py：
        #   上限必须够到门槛；下限允许低 tolerance 元以内。
        #   标准 200、容差 10 → 190-210 收；180-200 不收；200-300 收。
        # salary_compare="max" 是放宽开关：只要求上限达到，不看下限。
        compare = str(match_cfg.get("salary_compare", "min")).lower()
        tolerance = float(match_cfg.get("salary_tolerance", 0) or 0)
        low, high = job.salary_min_day, job.salary_max_day
        if low is None:
            low = high
        if high is None:
            high = low
        shown = job.salary_raw or ""
        if high is None:
            mode = str(match_cfg.get("salary_unknown", "skip")).lower()
            if mode == "skip":
                blockers.append(f"薪资未知，无法确认是否 ≥{salary_floor:.0f} 元/天")
            elif mode == "watch":
                salary_unknown = True
        elif high < salary_floor:
            blockers.append(f"日薪上限不到 {salary_floor:.0f}（{shown or f'{high:.0f} 元/天'}）")
        elif compare != "max" and low < salary_floor - tolerance:
            blockers.append(
                f"日薪下限 {low:.0f} 低于 {salary_floor - tolerance:.0f}"
                f"（{shown or f'{low:.0f} 元/天'}）"
            )

    max_days = match_cfg.get("max_work_days_per_week")
    if max_days and job.days_per_week and job.days_per_week > int(max_days):
        blockers.append(f"到岗天数过多（{job.days_per_week} 天/周）")

    max_months = match_cfg.get("max_months")
    if max_months and job.months and job.months > int(max_months):
        blockers.append(f"实习期过长（{job.months} 个月）")

    my_degree = str(cfg.get("profile.degree", "")).strip()
    if my_degree in DEGREE_RANK and job.degree and job.degree in DEGREE_RANK:
        if DEGREE_RANK[job.degree] > DEGREE_RANK[my_degree]:
            blockers.append(f"学历要求高于我的学历（{job.degree}）")

    if salary_unknown:
        reasons.append("薪资面议，需自己确认是否达到门槛")

    # ---- 加分 / 扣分调整（移植自 BOSS 面板 core/scorer.py 的打分规则）
    adjust = 0.0

    # 1) 脏活扣分：纯取数、搬运、标注这类岗位成长性差，分数再高也不该排前面
    dirty = match_cfg.get("dirty_keywords", {}) or {}
    dirty_hits = [(str(k), float(v)) for k, v in dirty.items() if find_phrase(haystack_all, str(k))]
    if dirty_hits:
        cut = sum(v for _, v in dirty_hits)
        adjust -= cut
        reasons.append("脏活扣分：" + "、".join(f"{k} -{v:.0f}" for k, v in dirty_hits) + f"（合计 -{cut:.0f}）")

    # 2) 大厂加分
    big_bonus = float(match_cfg.get("big_company_bonus", 0) or 0)
    big_names = [str(n) for n in match_cfg.get("big_company_names", []) or []]
    big_hit = next((n for n in big_names if n and n.lower() in (job.company or "").lower()), "")
    if big_hit and big_bonus:
        adjust += big_bonus
        reasons.append(f"大厂（{big_hit}）+{big_bonus:.0f}")

    # 3) 薪资梯度：日薪越高于门槛越优先
    step = float(match_cfg.get("salary_bonus_step", 0) or 0)
    step_pts = float(match_cfg.get("salary_bonus_pts", 0) or 0)
    if step > 0 and step_pts > 0 and salary_floor > 0 and job.salary_min_day is not None:
        steps = int(max(0.0, job.salary_min_day - salary_floor) // step)
        if steps > 0:
            adjust += steps * step_pts
            reasons.append(f"日薪高出门槛 {job.salary_min_day - salary_floor:.0f} 元 +{steps * step_pts:.0f}")

    # 4) 风险词扣分
    adjust -= penalty

    # 5) 工程向词：标题是数据方向时只轻扣（JD 里"C/C++、Java、Python 均可"很常见）；
    #    标题不是数据方向又出现两个以上，说明岗位跑偏，直接判死。
    wrong = [str(w) for w in match_cfg.get("wrong_direction_keywords", []) or []]
    wrong_hits = [w for w in wrong if w and w.lower() in haystack_all]
    if wrong_hits:
        if direction_hits_title:
            per = float(match_cfg.get("wrong_direction_penalty", 5) or 0)
            cap = float(match_cfg.get("wrong_direction_max_penalty", 15) or 0)
            cut = min(len(wrong_hits) * per, cap)
            adjust -= cut
            reasons.append(f"JD 带工程向词（{'/'.join(wrong_hits[:3])}）-{cut:.0f}")
        elif len(wrong_hits) >= 2:
            blockers.append("方向不符：JD 偏工程（" + "、".join(wrong_hits[:4]) + "）")

    # 分数不设上限：加分后可能超过 100（小红书 79.9 + 大厂 6 + 薪资 15 = 100.9），
    # 封顶会让头部岗位并列、失去排序意义
    job.score = round(max(0.0, score + adjust), 1)
    job.reasons = reasons
    job.blockers = blockers
    verdict = _verdict(job, float(match_cfg.get("min_score", 55)))
    if salary_unknown and verdict == "推荐":
        verdict = "观望"  # 薪资没法确认，不直接当"推荐"
    if not job_skills and bool(match_cfg.get("unknown_skills_watch", True)) and verdict == "推荐":
        # 岗位描述里认不出任何技能要求 → 匹配度是蒙的，不该算"推荐"直接投
        verdict = "观望"
    if flags and bool(match_cfg.get("red_flag_downgrade", True)) and verdict == "推荐":
        verdict = "观望"  # 有风险词的岗位留给人工判断，不自动投
    job.verdict = verdict
    return job


def _verdict(job: Job, min_score: float) -> str:
    if job.blockers:
        return "跳过"
    if job.score >= min_score:
        return "推荐"
    if job.score >= min_score - 12:
        return "观望"
    return "跳过"


def explain(job: Job) -> str:
    """多行解释，用于 --explain 输出。"""
    lines = [f"{job.score:5.1f} 分  [{job.verdict}]  {job.one_line()}"]
    if job.reasons:
        lines.append("        理由：" + "；".join(job.reasons))
    if job.blockers:
        lines.append("        拦截：" + "；".join(job.blockers))
    if job.url:
        lines.append(f"        链接：{job.url}")
    return "\n".join(lines)
