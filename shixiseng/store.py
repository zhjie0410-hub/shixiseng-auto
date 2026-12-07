"""SQLite 存储：岗位池 + 投递记录。

用数据库做三件事：
1. 去重——同一个岗位不会重复抓取、重复投递；
2. 断点续跑——中断后再次运行接着来；
3. 限额——统计今天已经投了几份，防止超量。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .matcher import Job

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id       TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    company      TEXT,
    industry     TEXT,
    city         TEXT,
    salary_raw   TEXT,
    salary_min   REAL,
    salary_max   REAL,
    degree       TEXT,
    days_per_week INTEGER,
    months       INTEGER,
    tags         TEXT,
    url          TEXT,
    published    TEXT,
    description  TEXT,
    score        REAL,
    verdict      TEXT,
    reasons      TEXT,
    blockers     TEXT,
    gathered_at  TEXT
);

CREATE TABLE IF NOT EXISTS applications (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id    TEXT NOT NULL,
    status    TEXT NOT NULL,      -- sent / failed / skipped / manual
    message   TEXT,
    note      TEXT,
    fail_reason TEXT,           -- 失败分类：职位已下线 / 简历不可投 / 风控验证 / …
    created_at TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(job_id)
);

CREATE INDEX IF NOT EXISTS idx_app_job ON applications(job_id);
CREATE INDEX IF NOT EXISTS idx_app_time ON applications(created_at);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """老库自动补列，不用删库重来。"""
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(jobs)")}
        for name, ddl in (("industry", "ALTER TABLE jobs ADD COLUMN industry TEXT"),):
            if name not in columns:
                self._conn.execute(ddl)

        # applications 表：补 fail_reason（失败分类），老记录回填一次
        app_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(applications)")}
        if "fail_reason" not in app_columns:
            self._conn.execute("ALTER TABLE applications ADD COLUMN fail_reason TEXT")
            from .failreason import classify

            pending = self._conn.execute(
                "SELECT id, note FROM applications WHERE status='failed'"
            ).fetchall()
            for row in pending:
                self._conn.execute(
                    "UPDATE applications SET fail_reason=? WHERE id=?",
                    (classify(row["note"])[1], row["id"]),
                )
            self._conn.commit()

    @contextmanager
    def _tx(self):
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    # ------------------------------------------------------------ jobs
    def upsert_job(self, job: Job) -> None:
        data = asdict(job)
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO jobs (job_id, title, company, industry, city, salary_raw, salary_min, salary_max,
                                  degree, days_per_week, months, tags, url, published, description,
                                  score, verdict, reasons, blockers, gathered_at)
                VALUES (:job_id,:title,:company,:industry,:city,:salary_raw,:salary_min_day,:salary_max_day,
                        :degree,:days_per_week,:months,:tags,:url,:published,:description,
                        :score,:verdict,:reasons,:blockers,:gathered_at)
                ON CONFLICT(job_id) DO UPDATE SET
                    title=excluded.title, company=excluded.company,
                    industry=COALESCE(NULLIF(excluded.industry, ''), jobs.industry),
                    city=excluded.city,
                    salary_raw=excluded.salary_raw, salary_min=excluded.salary_min,
                    salary_max=excluded.salary_max, degree=excluded.degree,
                    days_per_week=excluded.days_per_week, months=excluded.months,
                    tags=excluded.tags, url=excluded.url, published=excluded.published,
                    description=excluded.description, score=excluded.score,
                    verdict=excluded.verdict, reasons=excluded.reasons,
                    blockers=excluded.blockers, gathered_at=COALESCE(jobs.gathered_at, excluded.gathered_at)  -- 保留首次采集时间
                """,
                {
                    **data,
                    "tags": json.dumps(job.tags, ensure_ascii=False),
                    "reasons": json.dumps(job.reasons, ensure_ascii=False),
                    "blockers": json.dumps(job.blockers, ensure_ascii=False),
                    "gathered_at": datetime.now().isoformat(timespec="seconds"),
                },
            )

    def known_ids(self) -> set[str]:
        rows = self._conn.execute("SELECT job_id FROM jobs").fetchall()
        return {row["job_id"] for row in rows}

    def update_card(self, card: dict) -> None:
        """用列表页的轻量字段刷新已知岗位（不打开详情页，省请求）。

        主要用来补 industry 这类只在列表页出现的字段；行不存在时什么都不做。
        """
        with self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET industry = COALESCE(NULLIF(?, ''), industry), "
                "company = COALESCE(NULLIF(?, ''), company), "
                "city = COALESCE(NULLIF(?, ''), city) WHERE job_id = ?",
                (card.get("industry", ""), card.get("company", ""), card.get("city", ""), card["job_id"]),
            )

    def list_jobs(self) -> list[Job]:
        rows = self._conn.execute("SELECT * FROM jobs ORDER BY score DESC").fetchall()
        return [self._row_to_job(row) for row in rows]

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> Job:
        return Job(
            job_id=row["job_id"],
            title=row["title"],
            company=row["company"] or "",
            industry=row["industry"] or "",
            city=row["city"] or "",
            salary_raw=row["salary_raw"] or "",
            salary_min_day=row["salary_min"],
            salary_max_day=row["salary_max"],
            degree=row["degree"] or "",
            days_per_week=row["days_per_week"],
            months=row["months"],
            tags=json.loads(row["tags"] or "[]"),
            url=row["url"] or "",
            published=row["published"] or "",
            description=row["description"] or "",
            score=row["score"] or 0.0,
            verdict=row["verdict"] or "",
            reasons=json.loads(row["reasons"] or "[]"),
            blockers=json.loads(row["blockers"] or "[]"),
        )

    # ------------------------------------------------------------ applications
    def record_application(
        self,
        job_id: str,
        status: str,
        message: str = "",
        note: str = "",
        fail_reason: str = "",
    ) -> None:
        """记一条投递记录。

        fail_reason：失败时的分类（职位已下线 / 简历不可投 / 风控验证 / …），
        由 failreason.classify 统一产出，便于事后聚合统计；成功时留空。
        """
        if status == "failed" and not fail_reason:
            from .failreason import classify

            fail_reason = classify(note)[1]
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO applications (job_id, status, message, note, fail_reason, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (job_id, status, message, note, fail_reason,
                 datetime.now().isoformat(timespec="seconds")),
            )

    def application_status(self) -> dict[str, str]:
        """每个岗位最近一次投递状态。"""
        rows = self._conn.execute(
            """
            SELECT a.job_id, a.status FROM applications a
            JOIN (SELECT job_id, MAX(id) AS mid FROM applications GROUP BY job_id) m
              ON a.id = m.mid
            """
        ).fetchall()
        return {row["job_id"]: row["status"] for row in rows}

    def has_success(self, job_id: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM applications WHERE job_id=? AND status='sent' LIMIT 1", (job_id,)
        ).fetchone()
        return row is not None

    def failure_rows(self, days: int | None = None) -> list[dict]:
        """投递失败记录（带分类），可按最近 N 天过滤。"""
        sql = """
            SELECT j.company, j.title, j.url, j.salary_raw, a.fail_reason, a.note, a.created_at
            FROM applications a
            JOIN jobs j ON j.job_id = a.job_id
            WHERE a.status = 'failed'
        """
        params: list = []
        if days:
            sql += " AND a.created_at >= ?"
            params.append((date.today() - timedelta(days=int(days))).isoformat())
        sql += " ORDER BY a.created_at DESC"
        return [dict(row) for row in self._conn.execute(sql, params)]

    def count_today(self, statuses: tuple[str, ...] = ("sent",)) -> int:
        today = date.today().isoformat()
        placeholders = ",".join("?" for _ in statuses)
        row = self._conn.execute(
            f"SELECT COUNT(*) AS c FROM applications WHERE status IN ({placeholders}) "
            f"AND substr(created_at,1,10)=?",
            (*statuses, today),
        ).fetchone()
        return int(row["c"])

    def stats(self) -> dict[str, int]:
        total_jobs = self._conn.execute("SELECT COUNT(*) c FROM jobs").fetchone()["c"]
        by_verdict = {
            row["verdict"] or "未知": row["c"]
            for row in self._conn.execute("SELECT verdict, COUNT(*) c FROM jobs GROUP BY verdict")
        }
        by_status = {
            row["status"]: row["c"]
            for row in self._conn.execute("SELECT status, COUNT(*) c FROM applications GROUP BY status")
        }
        return {"jobs": total_jobs, "verdicts": by_verdict, "applications": by_status}

    def close(self) -> None:
        self._conn.close()
