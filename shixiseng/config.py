"""配置加载、合并与校验。

设计要点：
- 所有可调参数集中在 config.json，程序内只保留一份 DEFAULT_CONFIG 作为兜底。
- 用户配置以深度合并的方式覆盖默认值，缺项不会报错。
- 配置里出现明显笔误（例如不认识的键）时给出提示，避免"改了没生效"。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 默认配置。这里的注释会同步出现在 config.example.json 里。
DEFAULT_CONFIG: dict[str, Any] = {
    "resume": {
        # 简历文本文件：支持 .md / .txt / .docx（docx 需要 python-docx）
        "path": "resume.md",
        # 简历之外需要补充的信息，例如毕业时间、可实习时长
        "extra_text": "",
    },
    "profile": {
        # 用于和岗位要求比对
        "degree": "本科",          # 专科 / 本科 / 硕士 / 博士
        "graduate_year": "2026",
        "days_per_week": 5,        # 每周可到岗天数
        "months": 3,               # 可实习月数
        "city": "",                # 期望城市，留空表示不限
    },
    "search": {
            "company_keywords": [],
        # 关键词，多个关键词用列表；程序会逐个搜索
        "keywords": ["数据分析"],
        "city": "全国",
        "pages": 3,                # 每个关键词抓取前几页
        "type": "intern",
        # 高级筛选参数，与站点 URL 参数一致，留空表示不加该筛选
        "degree": "",              # 如 "本科"
        "months": "",              # 如 "3"
        "days": "",                # 如 "4"
        "salary": "-0",            # "-0" 表示不限
        "official": "",            # "" 不限 / "1" 只看官方认证
        "publish_time": "",        # "" 不限 / "1" 一天内 / "3" 三天内 / "7" 一周内
        "sort_type": "",           # "" 默认 / "new" 最新
    },
    "match": {
        # 目标岗位方向，命中越多相关性分越高
        "target_titles": ["数据分析", "数据运营", "商业分析", "业务分析", "数据科学"],
        # 技能权重：key 会以不区分大小写的方式在岗位描述和简历中出现
        "skills": {
            "sql": 5,
            "python": 5,
            "excel": 3,
            "pandas": 3,
            "numpy": 2,
            "tableau": 3,
            "power bi": 3,
            "powerbi": 3,
            "finebi": 2,
            "帆软": 2,
            "hive": 3,
            "spark": 3,
            "clickhouse": 2,
            "ab测试": 3,
            "ab test": 3,
            "用户画像": 3,
            "数据看板": 3,
            "可视化": 2,
            "统计": 2,
            "回归": 2,
            "机器学习": 2,
            "excel 数据透视表": 3,
            "数据清洗": 2,
            "指标体系": 3,
            "r语言": 2,
            "spss": 2,
        },
        # 必须命中的技能（岗位描述里没有就直接判定不匹配），留空表示不限制
        "must_have": [],
        # 命中任一即可（专业名称这类同义词用这个：统计学/应用统计/数学 中任意一个写进JD就行）
        "must_have_any": [],
        # 岗位或公司名里出现这些词直接排除（只查标题/公司名，不查福利标签和正文）
        # 注意："保险"没放进来——保险/银行的数据岗是正经岗位，且福利标签
        # "补充医疗保险"会被误伤；保险销售靠"销售"和 exclude_roles 拦。
        "exclude_keywords": ["销售", "地推", "电话客服", "中介", "招生", "兼职代理", "医药代表"],
        # ★ 标题必须含 direction_words 之一，否则不是我们要的方向
        #   （排除词永远堵不全，正向白名单才稳）
        "direction_words": [
            "数据分析", "商业分析", "经营分析", "数据运营", "数据科学",
            "数据挖掘", "策略分析", "数据产品", "用户增长", "统计", "分析",
        ],
        # 这些标题即使命中 exclude_roles 也放行（BOSS 面板里的 scoring_exclude 特例）
        "direction_exceptions": ["数据产品", "数据运营"],
        # 标题里出现这些"强方向词"时，exclude_roles 一律不生效
        # （例："数据分析实习生（消费内容策略）"不该被"内容"误杀）
        "strong_direction_words": [
            "数据分析", "数据分析师", "商业分析", "经营分析", "战略分析",
            "数据科学", "数据挖掘", "数据运营", "数据产品", "策略分析", "用户增长",
        ],
        # ★ 岗位类型排除（只查标题）：搜"数据分析"会混进标注/采集/运维/产品/销售等
        "exclude_roles": [
            "数据标注", "数据采集", "采集", "标注", "审核", "录入", "销售", "商务", "bd",
            "跟单", "市场", "渠道", "拓展", "招商", "售前", "后端", "sre", "运维", "前端",
            "测试", "客户端", "嵌入式", "架构", "网络", "内核", "需求分析工程师",
            "研发实习生", "运营", "新媒体", "内容", "编辑", "文案", "主播", "客服",
            "etl", "数据仓库", "数仓", "数据开发", "数开", "量化开发", "量化",
            "因子策略", "量化策略", "策略研究", "产品", "医学",
        ],
        # ★ 脏活扣分（命中越多扣越多）：这类岗位成长性差，不该排在前面
        #   注意：实习岗"数据清洗"是基本功，不扣分；扣的是"只做清洗/搬运"
        "dirty_keywords": {
            "纯取数": 12, "写sql取数": 12, "取数": 8, "搬运": 10,
            "数据标注": 12, "重复性": 8,
        },
        # ★ 大厂加分 / 薪资梯度
        "big_company_names": [
            "字节跳动", "字节", "腾讯", "阿里巴巴", "阿里", "美团", "拼多多", "京东",
            "百度", "网易", "快手", "滴滴", "小红书", "蚂蚁集团", "华为", "小米",
            "bilibili", "哔哩哔哩", "携程", "顺丰", "中国平安", "蚂蚁", "shopee", "希捷",
        ],
        "big_company_bonus": 6,
        "salary_bonus_step": 50,
        "salary_bonus_pts": 5,
        # ★ JD 里堆这些词说明岗位偏工程，不是分析
        "wrong_direction_keywords": [
            "c++", "golang", "rust", "java", "嵌入式", "存储系统", "rdma",
            "分布式系统", "网络协议", "系统编程", "后端开发", "网关",
            "内核", "编译", "性能调优", "go语言", "gpu驱动", "驱动开发",
            "固件", "操作系统", "linux内核", "socket编程", "多线程",
        ],
        "wrong_direction_penalty": 5,
        "wrong_direction_max_penalty": 15,
        # 这些词连正文一起查：措辞本身说明这不是正经数据岗
        "exclude_in_description": [
            # 招转培 / 收费类（BOSS 直聘官方拆解的骗局话术）
            "岗前培训", "培训费", "学费", "押金", "保证金", "内推费", "付费内推",
            "包就业", "保offer", "包过", "包分配", "先学后付",
            # 销售马甲：岗位名叫"数据分析"，实际在卖东西
            "电话销售", "地推销售", "销售岗位", "招销售", "客户资源", "话术",
            "提成", "底薪", "成单", "开单", "拉新返佣", "招商加盟",
        ],
        # 风险词：不直接排除，而是扣分并在理由里点出来，让你自己判断
        "red_flags": {
            "外包/驻场": ["外包", "驻场", "外派", "劳务派遣", "人力派遣"],
            "作息": ["大小周", "单休", "996", "两班倒", "倒班", "上六休一", "月休4天"],
            "中介": ["人力资源服务", "猎头", "劳务"],
        },
        "red_flag_penalty": 6,      # 命中一类扣几分
        "red_flag_downgrade": True, # 命中风险词时，"推荐"降级为"观望"
        # 公司行业命中这些词也要警惕（大厂实习名额常被这类公司转手）
        "red_flag_industries": ["人力资源", "劳务派遣", "中介服务"],
        # 人力资源/外包服务商：大厂岗位常由它们代招，投前先确认是不是派驻
        "red_flag_companies": ["万宝盛华", "外服", "FESCO", "任仕达", "科锐国际", "人瑞人才", "中智"],
        # 公司拉黑：点名不投的公司（比排除词精确，命中直接"跳过"）
        "exclude_companies": [],
        # 只看这些城市（留空表示不限），例如 ["北京", "上海", "杭州"]
        "cities": [],
        # 硬性过滤
        "min_score": 55,           # 低于该分数不进入投递候选
        "min_day_salary": 0,        # 日薪门槛（元/天），0 表示不限
        "salary_compare": "min",    # min=上限够到+下限不低过容差；max=只看上限
        "salary_tolerance": 10,     # 下限容差：200 标准 + 10 → 190-210 也收
        "salary_exempt_companies": [],   # 命中这些公司时忽略日薪门槛（如 字节跳动/百度/小红书）
        "salary_unknown": "skip",   # 薪资读不到时：skip=跳过 / watch=转观望 / allow=放行
        "max_work_days_per_week": 5,
        "max_months": 6,
        "allow_unknown": True,      # 岗位信息缺失时是否放行（True 更宽松）
        "unknown_skills_watch": True,  # 岗位描述里认不出技能要求时，降级成"观望"而不是"推荐"
        # 相关性分 / 匹配度分权重
        "weight_relevance": 0.45,
        "weight_fit": 0.55,
    },
    "apply": {
            "keyword_company_whitelist": {},
        "enabled": False,           # 总开关：False 时只搜集与打分，不投递
        "mode": "confirm",          # confirm=逐条人工确认；auto=自动投递
        "max_per_run": 6,
        "max_per_day": 12,
        "min_delay_sec": 15,
        "max_delay_sec": 40,
        "message": (
            "您好，我是{graduate_year}届{degree}，专业方向与{title}高度相关，"
            "熟练使用 SQL 与 Python 做数据清洗和分析，做过完整的数据看板项目。"
            "每周可到岗{days_per_week}天，可连续实习{months}个月，期待有机会进一步沟通，谢谢！"
        ),
        # 若站点要求选择简历，按这里的名字匹配；留空则按 resume_type 选
        "resume_name": "",
        # 投哪种简历：attachment=附件简历（默认）/ online=在线简历
        "resume_type": "attachment",
        # 附件简历不可投时（例如岗位要求中英文简历）是否退到在线简历
        "resume_fallback": False,
        # 投递方式：api=走接口（不操作页面，默认）/ browser=模拟点击页面
        "backend": "api",
        # 投递时附带的信息；留空=用站点给的默认值（到岗时间/实习时长/每周出勤）
        "deliver_days": "",
        "deliver_report_time": "",
        "deliver_internship_time": "",
        # 出现这些文案视为触发风控/验证，立即停止
        "risk_keywords": ["验证码", "操作过于频繁", "账号异常", "网络环境存在风险", "请完成安全验证"],
    },
    "browser": {
        "headless": False,
        "channel": "",              # ""=内置 chromium；"chrome"/"msedge" 用本机浏览器
        "profile_dir": "data/browser-profile",
        "slow_mo_ms": 80,
        "timeout_ms": 30000,
        "locale": "zh-CN",
    },
    "network": {
        # 绕过 Windows 系统代理直连。实习僧是国内站，不需要代理；
        # 而且很多人挂着 Clash 但没启动，系统代理指向 127.0.0.1:7890 会导致全部请求被拒。
        "bypass_proxy": True,
    },
    "output": {
        "dir": "data",
        "sqlite": "data/jobs.db",
    },
}


class Cfg:
    """轻量配置对象，支持 cfg.get("a.b.c", default) 形式的点号取值。"""

    def __init__(self, data: dict[str, Any], path: Path | None = None):
        self._data = data
        self.path = path

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def section(self, name: str) -> dict[str, Any]:
        value = self._data.get(name)
        return value if isinstance(value, dict) else {}

    @property
    def raw(self) -> dict[str, Any]:
        return self._data

    def path_of(self, dotted: str) -> Path:
        """把配置里的相对路径解析成项目内的绝对路径。"""
        raw = str(self.get(dotted, "") or "")
        p = Path(raw)
        return p if p.is_absolute() else (PROJECT_ROOT / p)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


# 这些是"开放字典"：键由用户自由定义，不该报"未知配置项"
OPEN_MAPS = {"match.skills"}


def _unknown_keys(default: dict[str, Any], user: dict[str, Any], prefix: str = "") -> list[str]:
    unknown: list[str] = []
    for key, value in user.items():
        full = f"{prefix}{key}"
        if full in OPEN_MAPS:
            continue
        if key not in default:
            unknown.append(full)
        elif isinstance(value, dict) and isinstance(default.get(key), dict):
            unknown.extend(_unknown_keys(default[key], value, prefix=f"{full}."))
    return unknown


def load_config(path: str | Path | None = None) -> Cfg:
    """读取配置；文件不存在时使用默认配置（便于首次运行不报错）。"""
    cfg_path = Path(path) if path else (PROJECT_ROOT / "config.json")
    if not cfg_path.is_absolute():
        cfg_path = PROJECT_ROOT / cfg_path

    user: dict[str, Any] = {}
    if cfg_path.exists():
        text = cfg_path.read_text(encoding="utf-8")
        if text.strip():
            try:
                user = json.loads(text)
            except json.JSONDecodeError as exc:
                raise SystemExit(
                    f"配置文件 {cfg_path} 不是合法 JSON：{exc}\n"
                    f"常见原因：多了/少了逗号、用了中文引号、// 注释。"
                ) from exc
            if not isinstance(user, dict):
                raise SystemExit(f"配置文件 {cfg_path} 顶层必须是对象 {{...}}。")

    for key in _unknown_keys(DEFAULT_CONFIG, user):
        print(f"[配置提示] 未知配置项 “{key}”，可能拼写有误，已忽略。")

    cfg = Cfg(_deep_merge(DEFAULT_CONFIG, user), cfg_path)
    _validate(cfg)
    return cfg


def _validate(cfg: Cfg) -> None:
    """把运行前能发现的问题一次性说清楚，避免跑到一半才崩。"""
    problems: list[str] = []

    resume = cfg.path_of("resume.path")
    if not resume.exists():
        # 第一次运行：从模板自动生成一份，别让人卡在"文件不存在"上
        template = PROJECT_ROOT / "resume.example.md"
        if template.exists() and resume.name.lower() == "resume.md":
            try:
                resume.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(template, resume)
                print(
                    f"[提示] 没找到 {resume.name}，已从 resume.example.md 生成一份。\n"
                    f"       请打开它，把示例内容换成你自己的简历，再重新运行。"
                )
            except OSError:
                problems.append(f"简历文件不存在，且无法从模板生成：{resume}")
        else:
            problems.append(f"简历文件不存在：{resume}（可用 resume.example.md 改名起步）")

    pages = cfg.get("search.pages", 3)
    if not isinstance(pages, int) or pages < 1:
        problems.append("search.pages 必须是 >=1 的整数")

    mode = cfg.get("apply.mode", "confirm")
    if mode not in {"confirm", "auto"}:
        problems.append('apply.mode 只能是 "confirm" 或 "auto"')

    if cfg.get("apply.enabled") and mode == "auto":
        if int(cfg.get("apply.max_per_day", 0)) > 30:
            problems.append("apply.max_per_day 建议不超过 30，避免账号被风控")

    lo, hi = cfg.get("apply.min_delay_sec", 15), cfg.get("apply.max_delay_sec", 40)
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)) or lo > hi:
        problems.append("apply.min_delay_sec / max_delay_sec 不合法（需为数字且 min<=max）")

    if problems:
        raise SystemExit("配置有问题：\n  - " + "\n  - ".join(problems))
