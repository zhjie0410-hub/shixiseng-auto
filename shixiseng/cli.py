"""命令行入口：python -m shixiseng <命令>"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import reporter
from .config import PROJECT_ROOT, Cfg, load_config
from .matcher import explain
from .resume import load_resume, resume_digest
from .store import Store

BANNER = """
实习僧 · 自动搜索投递助手
------------------------------------------------------------------
先采集（不需要登录）→ 按简历打分 → 再投递（需要登录，浏览器完成）
默认只采集+打分，不会自动投递；投递默认逐条确认。
"""


def _open_store(cfg: Cfg, db_override: str | None = None) -> Store:
    path = PROJECT_ROOT / db_override if db_override else cfg.path_of("output.sqlite")
    return Store(path)


def _cutoff(days: int) -> str:
    """最近 N 天对应的日期字符串（YYYY-MM-DD）。"""
    from datetime import date, timedelta

    return (date.today() - timedelta(days=int(days))).isoformat()


def cmd_collect(args, cfg: Cfg) -> int:
    from .collector import Blocked, collect, summarise

    store = _open_store(cfg, args.db)
    resume = load_resume(cfg)
    print(BANNER)
    print(f"简历：{resume_digest(resume)}")
    print(f"数据库：{store.path}")

    keywords = args.keyword or None
    try:
        gathered = collect(
            cfg,
            store,
            resume,
            keywords=keywords,
            pages=args.pages,
            max_details=args.max_details,
            refresh=args.refresh,
            publish_time=args.publish_time,
            only_title=args.only_title,
            company=args.company,
            must_have=args.must_have,
            must_have_any=args.must_have_any,
        )
    except Blocked as exc:
        print(f"\n[停止] {exc}")
        print("建议：隔一会儿再跑，把 search.pages 调小，或把间隔改大。")
        return 2
    except KeyboardInterrupt:
        print("\n已中断。已抓到的岗位都已经存进数据库，下次会自动跳过。")
        return 130

    print("\n" + "=" * 60)
    print(summarise(gathered))
    if gathered and not args.no_export:
        files = reporter.export(store.list_jobs(), store.application_status(), cfg.path_of("output.dir"))
        print("\n报表已生成：")
        for path in files:
            print(f"  {path}")
    store.close()
    return 0


def cmd_apply(args, cfg: Cfg) -> int:
    from .applier import run_apply

    store = _open_store(cfg, args.db)
    resume = load_resume(cfg)

    auto = bool(args.auto)
    confirm = bool(args.confirm)
    dry_run = not (auto or confirm)

    if auto and not cfg.get("apply.enabled"):
        print("apply.enabled 还是 false，自动投递需要先把它设为 true（这是故意的安全开关）。")
        return 1

    print(BANNER)
    if getattr(args, "via", None):
        cfg.raw.setdefault("apply", {})["backend"] = args.via
    backend = str(cfg.get("apply.backend", "api") or "api").lower()
    print(f"投递方式：{'接口（不操作页面）' if backend == 'api' else '浏览器点击'}"
          f"｜简历：{'附件简历' if str(cfg.get('apply.resume_type', '')).lower().startswith('attach') else '在线简历'}")
    if dry_run:
        print("[试运行] 只检查能否投递，不会真的投出简历。加上 --confirm 逐条确认投递。")
    elif auto:
        print("[自动投递] 会连续投递，注意控制数量，别把自己账号送进风控。")
    else:
        print("[逐条确认] 每投一份都会先问你。")

    jobs = store.list_jobs()
    if not jobs:
        print("数据库里还没有岗位，先运行：python -m shixiseng collect")
        return 1

    jobs = [job for job in jobs if not args.verdict or job.verdict == args.verdict]
    if getattr(args, "company", None):
        jobs = [job for job in jobs if args.company in (job.company or "")]
        print(f"只投公司名含「{args.company}」的岗位：{len(jobs)} 个")
    if getattr(args, "title", None):
        jobs = [job for job in jobs if any(w and w in (job.title or "") for w in args.title)]
        print(f"只投标题含 {args.title} 的岗位：{len(jobs)} 个")
    if getattr(args, "publish_days", None):
        cutoff = _cutoff(args.publish_days)
        old = len(jobs)
        jobs = [job for job in jobs if (job.published or "") >= cutoff]
        print(f"只投 {cutoff} 之后发布的岗位：{len(jobs)}/{old} 个")
    if getattr(args, "publish_since", None):
        old = len(jobs)
        since = str(args.publish_since)
        jobs = [job for job in jobs if (job.published or "") >= since]
        print(f"只投 {since} 之后发布的岗位：{len(jobs)}/{old} 个")
    try:
        run_apply(
            cfg,
            store,
            jobs,
            resume,
            auto=auto,
            dry_run=dry_run,
            limit=args.limit,
            min_score=args.min_score,
            include_watch=bool(args.include_watch),
            assume_yes=bool(getattr(args, "yes", False)),
        )
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130

    status = store.application_status()
    files = reporter.export(store.list_jobs(), status, cfg.path_of("output.dir"))
    print("\n报表已更新：")
    for path in files:
        print(f"  {path}")
    store.close()
    return 0


def cmd_login(args, cfg: Cfg) -> int:
    """打开浏览器登录。--wait N：等你扫码最多 N 秒，扫完自动关。"""
    import time

    from . import site
    from .applier import browser_session, ensure_login, is_logged_in, login_state

    print(BANNER)

    if not args.wait:
        print("即将打开浏览器，请在窗口里登录实习僧。登录态会保存在本地浏览器目录里。")
        with browser_session(cfg) as page:
            ensure_login(page, cfg)
            try:
                input("确认已登录后按回车关闭浏览器…")
            except EOFError:
                pass
        print("完成。")
        return 0

    # 等待模式：适合"我帮你把窗口打开，你扫码"的场景
    print(f"浏览器即将打开，请在里面扫码/短信登录。最多等 {args.wait} 秒，登录成功会自动关闭。")
    with browser_session(cfg) as page:
        page.goto(f"{site.BASE}/", wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        # 关掉首页推广弹窗、点开登录框：扫码框大一点，省得在角落里找
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
        except Exception:
            pass
        for selector in (".el-dialog__headerbtn", ".modal-close", ".close-btn"):
            try:
                button = page.locator(selector).first
                if button.count() and button.is_visible():
                    button.click()
                    page.wait_for_timeout(400)
                    break
            except Exception:
                continue
        try:
            page.get_by_text("登录/注册", exact=True).first.click()
            page.wait_for_timeout(1500)
        except Exception:
            print("  （没能自动点开登录框，请点右上角「登录/注册」）")

        shot = PROJECT_ROOT / "data" / "login-screen.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        try:
            page.screenshot(path=str(shot))
            print(f"登录页截图已保存：{shot}")
        except Exception:
            pass

        deadline = time.time() + args.wait
        logged_in = False
        last_note = 0
        try:
            while time.time() < deadline:
                if is_logged_in(login_state(page)):
                    logged_in = True
                    break
                waited = int(args.wait - (deadline - time.time()))
                if waited // 15 > last_note:
                    last_note = waited // 15
                    print(f"  等待扫码… 已等 {waited} 秒（剩余 {int(deadline - time.time())} 秒）")
                time.sleep(3)
        except KeyboardInterrupt:
            print("\n已中断。")

    if logged_in:
        print("登录成功，登录态已保存。之后 apply 不需要再登录。")
        return 0
    print("没检测到登录态（可能没扫，或者超时）。重跑：run.bat login --wait 300")
    return 1


def cmd_import_resume(args, cfg: Cfg) -> int:
    """把 PDF 简历转成 resume.md（之后打分就看这份）。"""
    from .pdfresume import convert

    out = PROJECT_ROOT / args.out if not Path(args.out).is_absolute() else Path(args.out)
    path, length = convert(Path(args.pdf).expanduser(), out, force=args.force)
    print(f"已写入 {path}（{length} 字符）")
    print("打开看一眼段落顺序；确认没问题后跑 run.bat rescore 重新打分。")
    return 0


def cmd_report(args, cfg: Cfg) -> int:
    store = _open_store(cfg, args.db)
    jobs = store.list_jobs()
    status = store.application_status()
    if not jobs:
        print("数据库里还没有岗位。")
        return 1
    files = reporter.export(jobs, status, cfg.path_of("output.dir"), stamp=args.stamp)
    print("已生成：")
    for path in files:
        print(f"  {path}")
    store.close()
    return 0


def cmd_rescore(args, cfg: Cfg) -> int:
    """用当前配置和简历重新给库里已有岗位打分，不用重新抓页面。"""
    from .matcher import score_job

    # 允许命令行临时覆盖门槛，方便对比 "200 起" 和 "最高能到 200" 的差别
    match_cfg = cfg.raw.setdefault("match", {})
    if args.salary_floor is not None:
        match_cfg["min_day_salary"] = args.salary_floor
    if args.salary_compare:
        match_cfg["salary_compare"] = args.salary_compare
    if getattr(args, "salary_tolerance", None) is not None:
        match_cfg["salary_tolerance"] = args.salary_tolerance
    if getattr(args, "must_have", None):
        match_cfg["must_have"] = list(args.must_have)
        print(f"JD 必须含：{args.must_have}")
    if getattr(args, "must_have_any", None):
        match_cfg["must_have_any"] = list(args.must_have_any)
        print(f"JD 命中任一即可：{args.must_have_any}")

    store = _open_store(cfg, args.db)
    resume = load_resume(cfg)
    jobs = store.list_jobs()
    if not jobs:
        print("数据库里还没有岗位，先运行：python -m shixiseng collect")
        return 1

    before = {job.job_id: (job.verdict, round(job.score, 1)) for job in jobs}
    for job in jobs:
        score_job(job, resume, cfg)
        store.upsert_job(job)

    after = store.list_jobs()
    changed = sum(1 for job in after if before.get(job.job_id) != (job.verdict, round(job.score, 1)))
    usable = [job for job in after if job.verdict != "跳过"]

    print(f"简历：{resume_digest(resume)}")
    print(f"重新打分 {len(after)} 个岗位，{changed} 个的结论或分数有变化。")
    print(f"日薪门槛：{cfg.get('match.min_day_salary')} 元/天"
          f"（比较方式 {cfg.get('match.salary_compare')}）"
          f"｜学历：{cfg.get('profile.degree')}")
    print(f"\n符合条件（非跳过）：{len(usable)} 个")
    for job in after[: args.limit]:
        print(explain(job))

    # 提示"只差下限"的岗位：这些用 --salary-compare max 就能进来
    barely = [
        job for job in after
        if job.verdict == "跳过" and len(job.blockers) == 1 and "日薪下限" in job.blockers[0]
    ]
    if barely:
        floor = cfg.get("match.min_day_salary")
        tol = cfg.get("match.salary_tolerance", 0)
        print(
            f"\n另有 {len(barely)} 个岗位上限够到门槛、但下限低于 {float(floor) - float(tol):.0f} 元"
            f"（例：{barely[0].one_line()}）。"
        )
        print("  想放宽就加参数：run.bat rescore --salary-compare max")

    files = reporter.export(after, store.application_status(), cfg.path_of("output.dir"))
    print("\n报表已更新：")
    for path in files:
        print(f"  {path}")
    store.close()
    return 0


def cmd_list(args, cfg: Cfg) -> int:
    store = _open_store(cfg, args.db)
    jobs = store.list_jobs()
    if args.verdict:
        jobs = [job for job in jobs if job.verdict == args.verdict]
    if args.min_score is not None:
        jobs = [job for job in jobs if job.score >= args.min_score]
    if getattr(args, "company", None):
        jobs = [job for job in jobs if args.company in (job.company or "")]
    if getattr(args, "title", None):
        jobs = [job for job in jobs if any(w and w in (job.title or "") for w in args.title)]
    if getattr(args, "publish_days", None):
        cutoff = _cutoff(args.publish_days)
        jobs = [job for job in jobs if (job.published or "") >= cutoff]
    if getattr(args, "publish_since", None):
        jobs = [job for job in jobs if (job.published or "") >= str(args.publish_since)]
    if not jobs:
        print("没有符合条件的岗位。")
        return 1
    for job in jobs[: args.limit]:
        print(explain(job))
    print(f"\n共 {len(jobs)} 个。")
    store.close()
    return 0


def cmd_scan(args, cfg: Cfg) -> int:
    """进公司主页的「实习职位」列表扫岗位（比外层关键词搜得全）。"""
    from datetime import date, timedelta

    from . import htmlsite, site
    from .company_scan import list_company_jobs, resolve_com_uuid
    from .applier import browser_session
    from .collector import HttpClient, build_job
    from .matcher import explain, score_job

    store = _open_store(cfg, args.db)
    resume = load_resume(cfg)
    known = store.known_ids()
    client = HttpClient(min_delay=1.5, max_delay=3.0)

    titles = [str(w) for w in (args.title or ["数据", "分析"]) if w]
    cutoff = None
    if args.publish_days:
        cutoff = (date.today() - timedelta(days=int(args.publish_days))).isoformat()
    print(f"标题筛选：{titles}｜发布时间 >= {cutoff or '不限'}")

    total_new = 0
    with browser_session(cfg) as page:
        ctx = page.context.request
        for company in args.company:
            print(f"\n== {company} ==")
            # 1) 找公司 id：优先用库里已有的岗位反查；库里没有就搜一次关键词，拿个岗位当种子
            seed = next((j for j in store.list_jobs() if (j.company or "") == company), None)
            # 只认完全同名：库里"网易有道"不该被当成"网易"
            seed_url = seed.url if seed else ""
            seed_industry = seed.industry if seed else ""
            if not seed_url:
                print("   库里没有这家公司，先搜一个岗位当种子…")
                try:
                    cards = htmlsite.parse_list(
                        client.get(
                            site.search_url(keyword=company, page=1, city=str(cfg.get("search.city", "全国"))),
                            referer=f"{site.BASE}/interns",
                        )
                    )
                    # 优先完全同名（避免"网易"抓到"网易有道"、"阿里巴巴"抓到"阿里巴巴皮革"）
                    card = next((c for c in cards if (c.get("company") or "") == company), None)
                    if card is None:
                        card = next((c for c in cards if company in (c.get("company") or "")), None)
                except Exception as exc:
                    card = None
                    print(f"   搜索失败：{exc}")
                if card:
                    seed_url = card.get("href") or site.job_url(card["job_id"])
                    seed_industry = card.get("industry", "")
                    print(f"   种子岗位：{card.get('title', '')[:30]}（{seed_url[-18:]}）")
                else:
                    print("   搜不到这家公司的岗位，跳过（可用 --com-uuid 直接指定）")
                    continue

            com_uuid = args.com_uuid or resolve_com_uuid(ctx, seed_url)
            if not com_uuid:
                print("   拿不到公司 id，跳过")
                continue
            print(f"   公司 id: {com_uuid}")

            # 2) 拉公司全部实习岗位（标题是明文）
            jobs = list_company_jobs(ctx, com_uuid, referer=f"https://www.shixiseng.com/com/{com_uuid}")
            matched = [j for j in jobs if any(w in j.title for w in titles)]
            if cutoff:
                matched = [j for j in matched if j.published and j.published >= cutoff]
            fresh = [j for j in matched if j.job_id not in known]
            print(f"   标题命中 {len(matched)} 个，其中库里没有的 {len(fresh)} 个")

            # 3) 只给命中的抓详情、打分、入库
            for cj in fresh[: args.max_details]:
                card = cj.to_card(company, seed_industry)
                try:
                    detail_html = client.get(card["href"], referer=f"https://www.shixiseng.com/com/{com_uuid}")
                except Exception as exc:
                    print(f"     ! {cj.title[:26]} 详情失败：{exc}")
                    continue
                job = build_job(card, htmlsite.parse_detail(detail_html), cfg)
                if not job.published:
                    job.published = cj.published
                score_job(job, resume, cfg)
                store.upsert_job(job)
                known.add(job.job_id)
                total_new += 1
                print("     " + explain(job).replace("\n", "\n     "))

    print(f"\n本轮新增 {total_new} 个岗位。")
    if total_new:
        files = reporter.export(store.list_jobs(), store.application_status(), cfg.path_of("output.dir"))
        print("报表已更新：")
        for path in files:
            print(f"  {path}")
    store.close()
    return 0


def cmd_failures(args, cfg: Cfg) -> int:
    """投递失败原因分布：不用再翻日志。"""
    from collections import Counter

    store = _open_store(cfg, args.db)
    rows = store.failure_rows(days=args.days)
    store.close()

    if not rows:
        print("没有失败记录。")
        return 0

    span = f"最近 {args.days} 天" if args.days else "全部时间"
    print(f"投递失败 {len(rows)} 条（{span}）")
    print("")
    counter = Counter((r["fail_reason"] or "未分类") for r in rows)
    for label, n in counter.most_common():
        share = n / len(rows) * 100
        print(f"  {label:<12} {n:>3}  条  {share:>5.1f}%  {'█' * max(1, round(share / 4))}")

    print("")
    print(f"{'时间':<12}{'公司':<12}{'岗位':<30}{'原因':<10}详细说明")
    print("-" * 96)
    for row in rows[: args.limit]:
        when = (row["created_at"] or "")[:10]
        print(
            f"{when:<12}{(row['company'] or '')[:10]:<12}{(row['title'] or '')[:28]:<30}"
            f"{(row['fail_reason'] or '未分类'):<10}{(row['note'] or '')[:40]}"
        )
    if len(rows) > args.limit:
        print(f"… 还有 {len(rows) - args.limit} 条，用 --limit 调大")
    return 0


def cmd_companies(args, cfg: Cfg) -> int:
    """按公司汇总：有多少匹配岗位、投了几个、日薪多少、是不是大厂。"""
    store = _open_store(cfg, args.db)
    jobs = store.list_jobs()
    status = store.application_status()
    store.close()

    titles = [str(w) for w in (args.title or []) if w]
    if titles:
        jobs = [job for job in jobs if any(w in (job.title or "") for w in titles)]
    if args.company:
        jobs = [job for job in jobs if args.company in (job.company or "")]
    if not jobs:
        print("没有匹配的岗位。")
        return 1

    big_names = [str(n) for n in cfg.get("match.big_company_names", []) or []]
    applied_ids = {jid for jid, st in status.items() if st == "sent"}

    agg: dict[str, dict] = {}
    for job in jobs:
        key = job.company or "未知公司"
        item = agg.setdefault(
            key,
            {"total": 0, "free": 0, "sent": 0, "low": None, "high": None,
             "industry": job.industry or "", "best": 0.0},
        )
        item["total"] += 1
        if job.job_id in applied_ids:
            item["sent"] += 1
        elif job.verdict in ("推荐", "观望"):
            item["free"] += 1
        if job.salary_min_day is not None:
            item["low"] = job.salary_min_day if item["low"] is None else min(item["low"], job.salary_min_day)
        if job.salary_max_day is not None:
            item["high"] = job.salary_max_day if item["high"] is None else max(item["high"], job.salary_max_day)
        item["best"] = max(item["best"], job.score)

    def is_big(name: str) -> bool:
        return any(word and word.lower() in name.lower() for word in big_names)

    rows = sorted(agg.items(), key=lambda kv: (not is_big(kv[0]), -kv[1]["free"], -kv[1]["best"]))

    print("")
    print(f"{'公司':<16}{'匹配':>4}{'待投':>4}{'已投':>4}  {'日薪':<14}{'最高分':>7}  {'行业':<16}大厂")
    print("-" * 92)
    for name, item in rows:
        pay = "未知"
        if item["low"] is not None or item["high"] is not None:
            low = f"{item['low']:.0f}" if item["low"] is not None else "?"
            high = f"{item['high']:.0f}" if item["high"] is not None else "?"
            pay = f"{low}-{high}/天" if low != high else f"{low}/天"
        mark = "★" if is_big(name) else ""
        print(
            f"{name[:15]:<16}{item['total']:>4}{item['free']:>4}{item['sent']:>4}  "
            f"{pay:<14}{item['best']:>7.1f}  {(item['industry'] or '-')[:15]:<16}{mark}"
        )
    total_free = sum(item["free"] for item in agg.values())
    big_free = sum(item["free"] for name, item in agg.items() if is_big(name))
    print("")
    print(f"{len(agg)} 家公司，待投 {total_free} 个岗位（其中大厂 {big_free} 个）")
    print("按公司投：run.bat apply --company 公司名 --confirm --yes")
    return 0


def cmd_inspect(args, cfg: Cfg) -> int:
    """把投递弹窗的真实结构打印出来，页面改版时用它定位改哪里。"""
    import json

    from .applier import browser_session, ensure_login, probe_apply, save_failure

    store = _open_store(cfg, args.db)
    jobs = store.list_jobs()
    if not jobs:
        print("数据库里还没有岗位，先运行 collect。")
        return 1
    job = next((item for item in jobs if item.job_id == args.job_id), jobs[0])

    print(f"要检查的岗位：{job.one_line()}\n{job.url}")
    with browser_session(cfg) as page:
        ensure_login(page, cfg)
        report = probe_apply(page, job)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        files = save_failure(page, job.job_id, PROJECT_ROOT / "data" / "probe")
        if files:
            print("\n现场已保存：")
            for path in files:
                print(f"  {path}")
        if report.get("login_state", {}).get("login_overlay") or not report.get("dialogs"):
            print(
                "\n提示：如果这里没有出现投递弹窗，说明当前是未登录状态"
                "（未登录时点投递只会弹登录框）。先确认登录后再跑一次。"
            )
    store.close()
    return 0


def cmd_doctor(args, cfg: Cfg) -> int:
    """自检：把环境问题一次说清楚。"""
    import importlib
    import sys

    print(BANNER)
    print(f"Python：{sys.version.split()[0]}  ({sys.executable})")
    ok = True

    try:
        importlib.import_module("playwright")
        print("Playwright：已安装（投递/登录可用）")
    except ImportError:
        ok = False
        print("Playwright：未安装 —— 只能采集，不能投递。安装：")
        print("  .venv\\Scripts\\python -m pip install -r requirements.txt")
        print("  .venv\\Scripts\\python -m playwright install chromium")

    resume_path = cfg.path_of("resume.path")
    print(f"简历文件：{resume_path} —— {'存在' if resume_path.exists() else '缺失（先编辑一份 resume.md）'}")
    ok = ok and resume_path.exists()

    db = cfg.path_of("output.sqlite")
    print(f"数据库：{db} —— {'存在' if db.exists() else '尚未创建（跑一次 collect 就会生成）'}")

    print(f"关键词：{cfg.get('search.keywords')}  城市：{cfg.get('search.city')}")
    print(f"评分门槛：{cfg.get('match.min_score')}  每次投递上限：{cfg.get('apply.max_per_run')}")
    print(f"自动投递开关 apply.enabled：{cfg.get('apply.enabled')}")
    return 0 if ok else 1


def cmd_status(args, cfg: Cfg) -> int:
    store = _open_store(cfg, args.db)
    stats = store.stats()
    print(f"数据库：{store.path}")
    print(f"岗位总数：{stats['jobs']}")
    print(f"按结论：{stats['verdicts'] or '无'}")
    print(f"投递记录：{stats['applications'] or '无'}")
    print(f"今天已投递：{store.count_today()} 份")
    store.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m shixiseng",
        description="实习僧自动搜索与投递助手",
    )
    parser.add_argument("--config", help="配置文件路径，默认项目下的 config.json")
    parser.add_argument("--db", help="数据库路径，默认取配置里的 output.sqlite")
    sub = parser.add_subparsers(dest="command")

    p_collect = sub.add_parser("collect", help="搜索岗位并按简历打分入库（不需要登录）")
    p_collect.add_argument("--pages", type=int, help="每个关键词抓几页")
    p_collect.add_argument("--keyword", action="append", help="临时指定关键词，可重复")
    p_collect.add_argument("--max-details", type=int, help="本次最多打开多少个岗位详情")
    p_collect.add_argument("--refresh", action="store_true", help="已采集过的岗位也重新打分")
    p_collect.add_argument("--publish-time", help="发布时间筛选：1=一天内 / 3=三天内 / 7=一周内")
    p_collect.add_argument("--only-title", "--title", dest="only_title", action="append",
                           help="只抓标题含该词的岗位，可重复（--title 是别名）")
    p_collect.add_argument("--company", help="只保留公司名含该词的岗位（同时用它当搜索词），例如 快手")
    p_collect.add_argument("--must-have", action="append",
                           help="JD 正文必须含该词，可重复（用来按专业名筛，如 统计学/数学）")
    p_collect.add_argument("--must-have-any", action="append",
                           help="JD 正文命中任一即可，可重复（专业名称用这个，如 统计学/数学）")
    p_collect.add_argument("--no-export", action="store_true", help="不生成报表")
    p_collect.set_defaults(func=cmd_collect)

    p_apply = sub.add_parser("apply", help="对候选岗位投递（需要登录，用浏览器）")
    p_apply.add_argument("--confirm", action="store_true", help="逐条人工确认后投递")
    p_apply.add_argument("--auto", action="store_true", help="自动投递（需 apply.enabled=true）")
    p_apply.add_argument("--dry-run", action="store_true", help="只检查能否投递，不真正投（默认行为）")
    p_apply.add_argument("--limit", type=int, help="本次最多投几份")
    p_apply.add_argument("--min-score", type=float, help="只投不低于该分数的岗位")
    p_apply.add_argument("--verdict", help="只投某个结论的岗位，如 推荐")
    p_apply.add_argument("--include-watch", action="store_true",
                         help="连'观望'（如薪资面议）也投，默认只投'推荐'")
    p_apply.add_argument("--yes", action="store_true",
                         help="自动回答 y（省去逐条敲回车，策略不变）")
    p_apply.add_argument("--company", help="只投公司名含该词的岗位，例如 快手")
    p_apply.add_argument("--title", action="append", help="只投标题含该词的岗位，可重复")
    p_apply.add_argument("--publish-days", type=int, help="只投最近 N 天发布的岗位，例如 7")
    p_apply.add_argument("--publish-since", help="只投该日期之后发布的岗位，例如 2026-10-25")
    p_apply.add_argument("--via", choices=["api", "browser"],
                         help="投递方式：api=走接口不操作页面（默认）/ browser=模拟点击")
    p_apply.set_defaults(func=cmd_apply)

    p_login = sub.add_parser("login", help="打开浏览器登录实习僧并保存登录态")
    p_login.add_argument("--wait", type=int, default=0,
                         help="等你扫码最多多少秒（登录成功自动关闭），例如 300")
    p_login.set_defaults(func=cmd_login)

    p_report = sub.add_parser("report", help="导出 CSV / Excel 报表")
    p_report.add_argument("--stamp", help="文件名时间戳，例如 20260101-0930")
    p_report.set_defaults(func=cmd_report)

    p_rescore = sub.add_parser("rescore", help="用当前配置重新给已有岗位打分（不重新抓页面）")
    p_rescore.add_argument("--limit", type=int, default=20, help="打印前几个")
    p_rescore.add_argument("--salary-floor", type=float, help="临时改日薪门槛，例如 200")
    p_rescore.add_argument("--salary-compare", choices=["min", "max"], help="min=下限达到；max=上限达到")
    p_rescore.add_argument("--salary-tolerance", type=float, help="下限容差，例如 20")
    p_rescore.add_argument("--must-have", action="append",
                           help="JD 正文必须含该词，可重复（按专业重筛，如 统计学/数学）")
    p_rescore.add_argument("--must-have-any", action="append",
                           help="JD 正文命中任一即可，可重复（按专业重筛用这个）")
    p_rescore.set_defaults(func=cmd_rescore)

    p_import = sub.add_parser("import-resume", help="把 PDF 简历转成 resume.md")
    p_import.add_argument("--pdf", required=True, help="PDF 路径")
    p_import.add_argument("--out", default="resume.md", help="输出文件，默认 resume.md")
    p_import.add_argument("--force", action="store_true", help="覆盖已有文件")
    p_import.set_defaults(func=cmd_import_resume)

    p_list = sub.add_parser("list", help="在终端查看岗位池")
    p_list.add_argument("--verdict", help="只看某个结论，如 推荐")
    p_list.add_argument("--min-score", type=float)
    p_list.add_argument("--limit", type=int, default=30)
    p_list.add_argument("--company", help="只看公司名含该词的岗位")
    p_list.add_argument("--title", action="append", help="只看标题含该词的岗位，可重复")
    p_list.add_argument("--publish-days", type=int, help="只看最近 N 天发布的岗位")
    p_list.add_argument("--publish-since", help="只看该日期之后发布的岗位，例如 2026-10-25")
    p_list.set_defaults(func=cmd_list)

    p_status = sub.add_parser("status", help="查看采集与投递统计")
    p_status.set_defaults(func=cmd_status)

    p_scan = sub.add_parser("scan", help="进公司主页的在招列表扫岗位（比关键词搜得全）")
    p_scan.add_argument("--company", action="append", required=True, help="公司名，可重复")
    p_scan.add_argument("--title", action="append", help="标题必须含其中之一，可重复")
    p_scan.add_argument("--publish-days", type=int, help="只要最近 N 天发布的")
    p_scan.add_argument("--max-details", type=int, default=40, help="每家公司最多抓多少个详情")
    p_scan.add_argument("--com-uuid", help="直接指定 com_xxx（库里没有该公司岗位时用）")
    p_scan.set_defaults(func=cmd_scan)

    p_failures = sub.add_parser("failures", help="投递失败原因分布（已下线/简历/风控…）")
    p_failures.add_argument("--days", type=int, help="只看最近 N 天")
    p_failures.add_argument("--limit", type=int, default=20, help="明细最多显示多少条")
    p_failures.set_defaults(func=cmd_failures)

    p_companies = sub.add_parser("companies", help="按公司汇总岗位数与投递进度")
    p_companies.add_argument("--title", action="append", help="只统计标题含该词的岗位，可重复")
    p_companies.add_argument("--company", help="只看某家公司")
    p_companies.set_defaults(func=cmd_companies)

    p_inspect = sub.add_parser("inspect", help="打开某个岗位并打印投递弹窗结构（适配改版用）")
    p_inspect.add_argument("--job-id", help="指定 inn_xxx，默认取分数最高的那个")
    p_inspect.set_defaults(func=cmd_inspect)

    p_doctor = sub.add_parser("doctor", help="环境自检")
    p_doctor.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    cfg = load_config(args.config)
    try:
        return int(args.func(args, cfg) or 0)
    except SystemExit as exc:
        print(exc)
        return 1
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
