"""核心逻辑的离线测试（不联网、不用浏览器）。

运行：
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import copy
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shixiseng import htmlsite, site  # noqa: E402
from shixiseng.config import DEFAULT_CONFIG, Cfg  # noqa: E402
from shixiseng.matcher import Job, parse_degree, parse_salary, score_job  # noqa: E402
from shixiseng.resume import Resume, extract_skills  # noqa: E402
from shixiseng.store import Store  # noqa: E402


def make_cfg(**overrides) -> Cfg:
    data = copy.deepcopy(DEFAULT_CONFIG)
    for dotted, value in overrides.items():
        node = data
        parts = dotted.split("__")
        for part in parts[:-1]:
            node = node[part]
        node[parts[-1]] = value
    return Cfg(data)


def make_job(**kwargs) -> Job:
    base = dict(job_id="inn_test", title="数据分析实习生")
    base.update(kwargs)
    return Job(**base)


class TestParsing(unittest.TestCase):
    def test_salary_per_day(self):
        self.assertEqual(parse_salary("200-300/天"), (200.0, 300.0))
        self.assertEqual(parse_salary("150元/天"), (150.0, 150.0))

    def test_salary_per_month(self):
        low, high = parse_salary("3-5K/月")
        self.assertAlmostEqual(low, 137.9, places=1)
        self.assertAlmostEqual(high, 229.9, places=1)

    def test_salary_unknown(self):
        self.assertEqual(parse_salary("薪资面议"), (None, None))
        self.assertEqual(parse_salary(""), (None, None))

    def test_degree(self):
        self.assertEqual(parse_degree("本科及以上"), "本科")
        self.assertEqual(parse_degree("硕士"), "硕士")
        self.assertEqual(parse_degree("学历不限"), "不限")

    def test_days_and_months(self):
        self.assertEqual(site.parse_days_per_week("5天／周"), 5)
        self.assertEqual(site.parse_months(["实习3个月", "提供转正机会"]), 3)
        self.assertIsNone(site.parse_months(["提供转正机会"]))

    def test_city_and_obfuscation(self):
        self.assertEqual(site.clean_city("省-石家庄市"), "石家庄市")
        self.assertTrue(site.is_obfuscated("\ue88c\uec20"))
        self.assertFalse(site.is_obfuscated("200-300/天"))

    def test_search_url_keeps_key_params(self):
        url = site.search_url(keyword="数据分析", page=2, city="上海")
        self.assertIn("page=2", url)
        self.assertIn("keyword=", url)
        self.assertIn("city=", url)


LIST_HTML = """
<html><body>
<div data-intern-id="inn_abc123" class="intern-wrap interns-point intern-item">
  <div class="clearfix intern-detail">
    <div class="f-l intern-detail__job">
      <p><a href="https://www.shixiseng.com/intern/inn_abc123?pcm=pc" class="title ellipsis font">数据分析</a>
         <span class="day font">200-300/天</span></p>
      <p class="tip"><span class="city ellipsis">省-石家庄市</span><span>|</span>
         <span class="font">5天/周</span><span>|</span><span class="font">3个月</span></p>
    </div>
    <div class="f-r intern-detail__company">
      <p><a title="京东" class="title ellipsis">京东</a></p>
    </div>
  </div>
  <div class="clearfix advantage-wrap tip">
    <div class="f-l"><span class="intern-label">导师制</span><span class="intern-label">餐补</span></div>
  </div>
</div>
</body></html>
"""

DETAIL_HTML = """
<html><body>
<div class="new_job_name"><span>数据分析</span></div>
<div class="job_date"><span>2026-08-12 09:07:53</span><span>刷新</span></div>
<div class="job_msg">
  <span class="job_money cutom_font">200-300/天</span>
  <span title="省-石家庄市" class="job_position">省-石家庄市</span>
  <span class="job_academic">本科</span>
  <span class="job_week cutom_font">5天／周</span>
  <span class="job_time cutom_font">实习3个月</span>
</div>
<div class="job_good_list"><span>导师制</span></div>
<div class="job_detail">工作内容：
1. 用 SQL 和 Python 做数据分析，搭建指标体系。</div>
<div class="com_intro"><div class="com-name">京东</div></div>
<div class="resume_apply com_res">投个简历</div>
</body></html>
"""


class TestHtmlParsing(unittest.TestCase):
    def test_parse_list(self):
        cards = htmlsite.parse_list(LIST_HTML)
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["job_id"], "inn_abc123")
        self.assertEqual(card["title"], "数据分析")
        self.assertEqual(card["company"], "京东")
        self.assertEqual(card["city"], "石家庄市")
        self.assertEqual(card["tags"], ["导师制", "餐补"])

    def test_parse_detail(self):
        detail = htmlsite.parse_detail(DETAIL_HTML)
        self.assertEqual(detail["title"], "数据分析")
        self.assertEqual(detail["salary"], "200-300/天")
        self.assertEqual(detail["degree"], "本科")
        self.assertEqual(detail["week"], "5天／周")
        self.assertIn(3, [site.parse_months(detail["times"])])
        self.assertEqual(detail["published"], "2026-08-12")
        self.assertEqual(detail["company"], "京东")
        self.assertIn("SQL", detail["description"])
        self.assertEqual(detail["apply_text"], "投个简历")

    def test_detect_block(self):
        self.assertIsNotNone(htmlsite.detect_block("<html>安全验证</html>"))
        self.assertIsNone(htmlsite.detect_block(LIST_HTML))


class TestResume(unittest.TestCase):
    def test_extract_skills_dedupes_aliases(self):
        text = "熟悉 power bi 与 tableau，会 sql、python，了解 A/B 测试"
        skills = extract_skills(text, DEFAULT_CONFIG["match"]["skills"])
        self.assertIn("power bi", skills)
        self.assertNotIn("powerbi", skills)  # 同一个技能只留一个
        self.assertIn("sql", skills)

    def test_sql_not_matched_inside_mysql(self):
        skills = extract_skills("用过 mysql 建库", {"sql": 5, "mysql": 2})
        self.assertIn("mysql", skills)
        self.assertNotIn("sql", skills)


class TestScoring(unittest.TestCase):
    def setUp(self):
        self.cfg = make_cfg()
        self.resume = Resume(
            text="sql python tableau",
            raw="sql python tableau",
            skills={"sql", "python", "tableau"},
            path=Path("resume.md"),
        )

    def test_high_match(self):
        job = make_job(description="要求熟练使用 SQL、Python、Tableau 做数据分析")
        score_job(job, self.resume, self.cfg)
        self.assertGreaterEqual(job.score, 70)
        self.assertEqual(job.verdict, "推荐")
        self.assertFalse(job.blockers)

    def test_low_match(self):
        job = make_job(title="行政助理", description="负责文件整理、会议安排")
        score_job(job, self.resume, self.cfg)
        self.assertEqual(job.verdict, "跳过")

    def test_small_sample_not_perfect(self):
        """只写了一个技能且正好命中时，不应该直接满分。"""
        job = make_job(description="要求会 SQL")
        score_job(job, self.resume, self.cfg)
        self.assertLess(job.score, 90)

    def test_degree_blocker(self):
        job = make_job(description="SQL 数据分析", degree="硕士")
        score_job(job, self.resume, self.cfg)  # 我是本科
        self.assertEqual(job.verdict, "跳过")
        self.assertTrue(any("学历" in item for item in job.blockers))

    def test_exclude_keyword(self):
        job = make_job(title="数据分析（销售岗）", description="SQL")
        score_job(job, self.resume, self.cfg)
        self.assertEqual(job.verdict, "跳过")

    def test_city_filter(self):
        cfg = make_cfg(match__cities=["北京"])
        job = make_job(city="上海", description="SQL")
        score_job(job, self.resume, cfg)
        self.assertTrue(any("城市" in item for item in job.blockers))

    def test_salary_floor(self):
        cfg = make_cfg(match__min_day_salary=200)
        job = make_job(description="SQL", salary_raw="100-150/天", salary_min_day=100, salary_max_day=150)
        score_job(job, self.resume, cfg)
        self.assertTrue(any("日薪" in item for item in job.blockers))

    def test_salary_floor_uses_lower_bound_by_default(self):
        """"200 起"：200-300 过，120-200 不过。"""
        cfg = make_cfg(match__min_day_salary=200, match__salary_compare="min")
        good = make_job(description="SQL", salary_raw="200-300/天", salary_min_day=200, salary_max_day=300)
        score_job(good, self.resume, cfg)
        self.assertEqual(good.verdict, "推荐")

        borderline = make_job(description="SQL", salary_raw="120-200/天", salary_min_day=120, salary_max_day=200)
        score_job(borderline, self.resume, cfg)
        self.assertEqual(borderline.verdict, "跳过")
        self.assertTrue(any("下限" in item for item in borderline.blockers))

    def test_salary_compare_max_mode(self):
        """改成 max 后，120-200 也能进。"""
        cfg = make_cfg(match__min_day_salary=200, match__salary_compare="max")
        job = make_job(description="SQL", salary_raw="120-200/天", salary_min_day=120, salary_max_day=200)
        score_job(job, self.resume, cfg)
        self.assertEqual(job.verdict, "推荐")

    def test_salary_unknown_watch(self):
        """薪资面议：watch 模式下降级为观望，不直接判死。"""
        cfg = make_cfg(match__min_day_salary=200, match__salary_unknown="watch")
        job = make_job(description="SQL", salary_raw="薪资面议")
        score_job(job, self.resume, cfg)
        self.assertEqual(job.verdict, "观望")
        self.assertFalse(job.blockers)
        self.assertTrue(any("面议" in item for item in job.reasons))

    def test_salary_unknown_skip(self):
        cfg = make_cfg(match__min_day_salary=200, match__salary_unknown="skip")
        job = make_job(description="SQL", salary_raw="薪资面议")
        score_job(job, self.resume, cfg)
        self.assertEqual(job.verdict, "跳过")
        self.assertTrue(any("薪资未知" in item for item in job.blockers))

    def test_exclude_only_looks_at_title(self):
        """JD 正文里出现"支持销售团队"不该被误杀。"""
        job = make_job(
            title="数据分析实习生",
            company="美团",
            description="负责数据看板，支持销售团队决策，要求 SQL",
        )
        score_job(job, self.resume, self.cfg)
        self.assertFalse(job.blockers)

    def test_exclude_ignores_welfare_tags(self):
        """福利标签「补充医疗保险」不能让"保险"排除词误伤整个岗位。"""
        cfg = make_cfg(match__exclude_keywords=["保险"])
        job = make_job(
            title="数据分析实习生",
            company="某互联网公司",
            tags=["补充医疗保险", "五险一金"],
            description="SQL",
        )
        score_job(job, self.resume, cfg)
        self.assertFalse(any("排除词" in item for item in job.blockers))

    def test_exclude_hits_sales_title(self):
        job = make_job(title="销售数据分析", company="某公司", description="SQL")
        score_job(job, self.resume, self.cfg)
        self.assertTrue(any("排除词" in item for item in job.blockers))

    def test_deep_exclude_matches_description(self):
        cfg = make_cfg(match__exclude_in_description=["电话销售"])
        job = make_job(title="数据分析", description="本岗位实为电话销售，需要 SQL")
        score_job(job, self.resume, cfg)
        self.assertTrue(any("排除词" in item for item in job.blockers))

    # ---- 以下移植自 BOSS 面板的筛选逻辑 ----

    def test_direction_whitelist_blocks_off_direction(self):
        """标题必须含方向词之一。"""
        cfg = make_cfg(match__direction_words=["数据分析", "商业分析"])
        job = make_job(title="数据录入专员", description="SQL")
        score_job(job, self.resume, cfg)
        self.assertTrue(any("不是目标方向" in item for item in job.blockers))

    def test_exclude_roles_blocks_sales_and_market(self):
        cfg = make_cfg(
            match__direction_words=["分析"],
            match__exclude_roles=["市场", "销售", "数据标注"],
            match__direction_exceptions=[],
        )
        for title in ("市场分析实习生", "销售数据分析", "数据标注实习生"):
            job = make_job(title=title, description="SQL")
            score_job(job, self.resume, cfg)
            self.assertTrue(any("岗位类型不符" in item for item in job.blockers), title)

    def test_direction_exception_rescues_data_product(self):
        """「数据产品」命中排除词「产品」，但它在例外名单里，应当放行。"""
        cfg = make_cfg(
            match__direction_words=["数据"],
            match__exclude_roles=["产品", "运营"],
            match__direction_exceptions=["数据产品", "数据运营"],
        )
        allowed = make_job(title="数据产品实习生", description="SQL")
        score_job(allowed, self.resume, cfg)
        self.assertFalse(any("岗位类型不符" in item for item in allowed.blockers))

        blocked = make_job(title="产品经理实习生", description="SQL")
        score_job(blocked, self.resume, cfg)
        self.assertTrue(any("岗位类型不符" in item for item in blocked.blockers))

    def test_dirty_keywords_lower_score(self):
        cfg = make_cfg(match__dirty_keywords={"纯取数": 12, "取数": 8})
        clean = make_job(description="用 SQL 做业务分析，搭指标体系")
        score_job(clean, self.resume, cfg)

        dirty = make_job(description="用 SQL 做业务分析，纯取数为主")
        score_job(dirty, self.resume, cfg)
        self.assertLess(dirty.score, clean.score)
        self.assertTrue(any("脏活扣分" in item for item in dirty.reasons))

    def test_dirty_keyword_ignores_plain_cleaning(self):
        """实习岗做数据清洗是基本功，不该扣分。"""
        cfg = make_cfg(match__dirty_keywords={"纯取数": 12, "取数": 8})
        job = make_job(description="负责数据清洗与 SQL 分析")
        score_job(job, self.resume, cfg)
        self.assertFalse(any("脏活扣分" in item for item in job.reasons))

    def test_big_company_bonus(self):
        cfg = make_cfg(match__big_company_names=["京东", "小红书"], match__big_company_bonus=6)
        normal = make_job(company="某小公司", description="SQL")
        score_job(normal, self.resume, cfg)

        big = make_job(company="京东", description="SQL")
        score_job(big, self.resume, cfg)
        self.assertAlmostEqual(big.score - normal.score, 6, places=1)
        self.assertTrue(any("大厂" in item for item in big.reasons))

    def test_salary_bonus_scales_with_gap(self):
        cfg = make_cfg(
            match__min_day_salary=200,
            match__salary_bonus_step=50,
            match__salary_bonus_pts=5,
            match__big_company_names=[],
        )
        base = make_job(description="SQL", salary_raw="200-250/天", salary_min_day=200, salary_max_day=250)
        score_job(base, self.resume, cfg)
        high = make_job(description="SQL", salary_raw="350-400/天", salary_min_day=350, salary_max_day=400)
        score_job(high, self.resume, cfg)
        # 350 - 200 = 150 → 3 档 → +15
        self.assertAlmostEqual(high.score - base.score, 15, places=1)

    def test_salary_tolerance(self):
        """BOSS 面板的口径：上限够到门槛，下限可低 tolerance 元。"""
        cfg = make_cfg(match__min_day_salary=200, match__salary_tolerance=10)
        ok = make_job(description="SQL", salary_raw="190-210/天", salary_min_day=190, salary_max_day=210)
        score_job(ok, self.resume, cfg)
        self.assertFalse(ok.blockers)

        short = make_job(description="SQL", salary_raw="180-200/天", salary_min_day=180, salary_max_day=200)
        score_job(short, self.resume, cfg)
        self.assertTrue(any("下限" in item for item in short.blockers))

        low_max = make_job(description="SQL", salary_raw="150-180/天", salary_min_day=150, salary_max_day=180)
        score_job(low_max, self.resume, cfg)
        self.assertTrue(any("上限" in item for item in low_max.blockers))

    def test_wrong_direction_soft_when_title_is_data(self):
        """标题是数据分析、JD 里提了一句 Java（语言任选），只轻扣不判死。"""
        cfg = make_cfg(
            match__direction_words=["数据分析"],
            match__wrong_direction_keywords=["java", "c++"],
            match__wrong_direction_penalty=5,
            match__wrong_direction_max_penalty=15,
        )
        job = make_job(title="数据分析实习生", description="熟悉 Java 或 Python 均可，做 SQL 分析")
        score_job(job, self.resume, cfg)
        self.assertFalse(job.blockers)
        self.assertTrue(any("工程向词" in item for item in job.reasons))

    def test_red_flag_penalty_and_downgrade(self):
        """外包/驻场这类不直接排除，扣分并把"推荐"降成"观望"。"""
        cfg = make_cfg(
            match__red_flags={"外包/驻场": ["驻场", "外包"]},
            match__red_flag_penalty=6,
            match__red_flag_downgrade=True,
        )
        clean = make_job(description="用 SQL 做数据分析")
        score_job(clean, self.resume, cfg)
        clean_score = clean.score

        flagged = make_job(description="用 SQL 做数据分析，需要驻场客户现场")
        score_job(flagged, self.resume, cfg)
        self.assertLess(flagged.score, clean_score)
        self.assertEqual(flagged.verdict, "观望")
        self.assertTrue(any("风险提示" in item for item in flagged.reasons))
        self.assertFalse(flagged.blockers)

    def test_red_flag_ignores_negation(self):
        cfg = make_cfg(match__red_flags={"作息": ["加班", "单休"]})
        job = make_job(description="SQL，不加班，双休")
        score_job(job, self.resume, cfg)
        self.assertFalse(any("风险提示" in item for item in job.reasons))

    def test_red_flag_industry_and_company(self):
        cfg = make_cfg(
            match__red_flag_industries=["人力资源"],
            match__red_flag_companies=["万宝盛华"],
        )
        by_industry = make_job(industry="人力资源服务", description="SQL")
        score_job(by_industry, self.resume, cfg)
        self.assertTrue(any("行业" in item for item in by_industry.reasons))

        by_company = make_job(company="万宝盛华大中华", description="SQL")
        score_job(by_company, self.resume, cfg)
        self.assertTrue(any("人力资源服务商" in item for item in by_company.reasons))
        self.assertEqual(by_company.verdict, "观望")

    def test_industry_not_matched_in_description(self):
        """正文写"与人力资源部协作"不该被当成外包。"""
        cfg = make_cfg(match__red_flag_industries=["人力资源"])
        job = make_job(company="某互联网公司", industry="互联网/游戏/软件",
                       description="与人力资源部协作，用 SQL 做看板")
        score_job(job, self.resume, cfg)
        self.assertFalse(any("行业" in item for item in job.reasons))


class TestApiApply(unittest.TestCase):
    """接口投递的纯逻辑（不联网）。"""

    def _options(self, attach_able=True):
        from shixiseng.api_apply import DeliverOptions

        return DeliverOptions(
            ok=True,
            can_deliver=True,
            tip_text="投个简历",
            days=5,
            report_time="1周内",
            internship_time="3-6个月",
            resumes=[
                {"resume_name": "在线简历", "stype": "online", "deliver_able": True, "group_uuid": "grp_a"},
                {"resume_name": "附件简历", "stype": "attach", "deliver_able": attach_able, "group_uuid": "grp_b"},
            ],
        )

    def test_resume_type_alias(self):
        from shixiseng.api_apply import resolve_resume_type

        self.assertEqual(resolve_resume_type("attachment"), "attach")
        self.assertEqual(resolve_resume_type("附件简历"), "attach")
        self.assertEqual(resolve_resume_type("ONLINE"), "online")
        self.assertEqual(resolve_resume_type("乱七八糟"), "attach")  # 默认附件

    def test_pick_resume_prefers_attachment(self):
        from shixiseng.api_apply import pick_resume

        picked = pick_resume(self._options(), "attachment")
        self.assertEqual(picked["stype"], "attach")

    def test_pick_resume_refuses_when_attachment_not_deliverable(self):
        from shixiseng.api_apply import pick_resume

        options = self._options(attach_able=False)
        self.assertIsNone(pick_resume(options, "attachment"))
        fallback = pick_resume(options, "attachment", allow_fallback=True)
        self.assertEqual(fallback["stype"], "online")

    def test_deliver_payload_and_success_detection(self):
        from shixiseng.api_apply import deliver

        class FakeResponse:
            status = 200

            def __init__(self, data):
                self._data = data

            def json(self):
                return self._data

        captured = {}

        class FakeCtx:
            def __init__(self, data):
                self._data = data

            def post(self, url, data=None, headers=None, timeout=None):
                captured["url"] = url
                captured["body"] = data
                return FakeResponse(self._data)

        job = make_job(job_id="inn_test", url="https://www.shixiseng.com/intern/inn_test")
        ok_data = {"code": 100, "msg": {"cont": "投递成功", "deliver_uuid": "dlv_abc"}}
        ok, note, raw = deliver(FakeCtx(ok_data), job, self._options(), "attachment")
        self.assertTrue(ok)
        self.assertIn("dlv_abc", note)
        self.assertIn('"stype": "attach"', captured["body"])
        self.assertIn('"inuuid": "inn_test"', captured["body"])

        # 只有 code=100、没有 deliver_uuid 也不算成功
        ok2, _, _ = deliver(FakeCtx({"code": 100, "msg": {"cont": ""}}), job, self._options(), "attachment")
        self.assertFalse(ok2)


class TestStore(unittest.TestCase):
    def test_roundtrip_and_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs.db")
            job = make_job(score=77.0, verdict="推荐", tags=["导师制"], reasons=["标题命中"])
            store.upsert_job(job)
            store.upsert_job(job)  # 重复写入不会产生两条

            self.assertEqual(len(store.list_jobs()), 1)
            self.assertIn("inn_test", store.known_ids())

            self.assertFalse(store.has_success("inn_test"))
            store.record_application("inn_test", "sent", message="你好")
            self.assertTrue(store.has_success("inn_test"))
            self.assertEqual(store.count_today(), 1)
            self.assertEqual(store.application_status()["inn_test"], "sent")

            stats = store.stats()
            self.assertEqual(stats["jobs"], 1)
            store.close()

    def test_update_card_backfills_industry(self):
        """列表页刷新只补行业这类字段，不动分数和结论。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs.db")
            job = make_job(score=77.0, verdict="推荐")
            store.upsert_job(job)
            store.update_card({"job_id": "inn_test", "industry": "企业服务/咨询",
                               "company": "万宝盛华大中华", "city": "广州"})
            saved = store.list_jobs()[0]
            self.assertEqual(saved.industry, "企业服务/咨询")
            self.assertEqual(saved.company, "万宝盛华大中华")
            self.assertEqual(saved.score, 77.0)
            store.close()

    def test_old_database_gets_industry_column(self):
        """老库没有 industry 列时自动补上，不用删库。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, title TEXT NOT NULL)")
            conn.commit()
            conn.close()
            store = Store(path)  # 触发迁移
            columns = {row["name"] for row in store._conn.execute("PRAGMA table_info(jobs)")}
            self.assertIn("industry", columns)
            store.close()


class TestFailReason(unittest.TestCase):
    """投递失败原因归类：写进数据库后要能直接聚合统计。"""

    def test_classify_offline(self):
        from shixiseng.failreason import classify

        self.assertEqual(classify("接口预检失败：职位已下线，去看看其他职位吧～"), ("offline", "职位已下线"))

    def test_classify_resume(self):
        from shixiseng.failreason import classify

        self.assertEqual(classify("附件简历不可投（站点提示：请完善中&英文简历后投递）"), ("resume", "简历不可投"))

    def test_classify_risk_and_login(self):
        from shixiseng.failreason import classify

        self.assertEqual(classify("请完成安全验证")[0], "risk")
        self.assertEqual(classify("未登录")[0], "login")

    def test_classify_unknown(self):
        from shixiseng.failreason import classify

        self.assertEqual(classify("")[0], "unknown")
        self.assertEqual(classify("httpx.ConnectError: boom")[0], "unknown")

    def test_record_failure_writes_reason(self):
        import tempfile
        from pathlib import Path

        from shixiseng.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "jobs.db")
            store.record_application("inn_x", "failed", note="接口预检失败：职位已下线")
            row = store._conn.execute(
                "SELECT fail_reason FROM applications WHERE job_id='inn_x'"
            ).fetchone()
            self.assertEqual(row["fail_reason"], "职位已下线")
            # 成功记录不该有失败分类
            store.record_application("inn_y", "sent", note="已投递")
            row = store._conn.execute(
                "SELECT fail_reason FROM applications WHERE job_id='inn_y'"
            ).fetchone()
            self.assertIn(row["fail_reason"], (None, ""))
            store.close()


if __name__ == "__main__":
    unittest.main()
