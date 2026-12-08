"""Database connection, schema initialization, and repository helpers.

PostgreSQL 16 pure backend via psycopg v3 & psycopg_pool with strict
READ-ONLY connection mode enforcement for AI Agent tools.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import re
import secrets
import threading
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from ecomreview.channels import get_shop_type_meta, normalize_channel, normalize_shop_type
from ecomreview.crypto import decrypt_secret, encrypt_secret
from ecomreview.db.channel_repo import ChannelRepositoriesMixin

load_dotenv(override=False)

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

try:
    from psycopg_pool import ConnectionPool
except ImportError:
    ConnectionPool = None

logger = logging.getLogger(__name__)

_INITIALIZED_TARGETS: set[str] = set()
_INIT_LOCK = threading.Lock()
_PG_POOLS: dict[tuple[str, bool], Any] = {}
_POOL_LOCK = threading.Lock()

_QMARK_RE = re.compile(r"\?")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_created_at_ts(raw_created_at: str | None, fallback_iso: str) -> str:
    """Normalize arbitrary date/datetime string into UTC ISO-8601 timestamp."""
    raw = str(raw_created_at or "").strip()
    if not raw:
        return fallback_iso
    if len(raw) == 10:
        try:
            dt = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat()
    except ValueError:
        return fallback_iso


def _extract_metric_date(raw_created_at: str | None) -> str:
    """Extract YYYY-MM-DD bucket or 'unknown' from a review created_at string."""
    val = str(raw_created_at or "").strip()
    return val[:10] if len(val) >= 10 else "unknown"


class _PgConnection:
    """Adapter exposing ?-placeholder execute() interface over a psycopg connection."""

    def __init__(self, conn: Any):
        self._conn = conn

    def cursor(self) -> Any:
        return self._conn.cursor(row_factory=dict_row)

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        cur = self._conn.cursor(row_factory=dict_row)
        if params:
            escaped_sql = sql.replace("%", "%%")
            pg_sql = _QMARK_RE.sub("%s", escaped_sql)
            cur.execute(pg_sql, tuple(params))
        else:
            cur.execute(sql)
        return cur

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


class DatabaseManager(ChannelRepositoriesMixin):
    """Pure PostgreSQL 16 Database Manager enforcing Read-Write vs Read-Only separation."""

    def __init__(
        self,
        database_url: str | None = None,
        database_url_ro: str | None = None,
    ):
        self.backend = "postgres"
        self.database_url = (database_url or os.getenv("DATABASE_URL") or "").strip()
        self.database_url_ro = (
            database_url_ro or os.getenv("DATABASE_URL_RO") or self.database_url
        ).strip()
        if not self.database_url:
            raise ValueError("DATABASE_URL is required for PostgreSQL backend.")
        self.init_db()

    def init_db(self) -> None:
        """Initialize PostgreSQL tables and indexes (cached per process)."""
        target_key = f"pg:{self.database_url}"
        with _INIT_LOCK:
            if target_key in _INITIALIZED_TARGETS:
                return

            if not psycopg:
                raise ImportError("psycopg is required for PostgreSQL backend.")
            init_sql_path = Path(__file__).resolve().parents[3] / "docker" / "db" / "init.sql"
            if not init_sql_path.exists():
                init_sql_path = Path("docker/db/init.sql")
            if init_sql_path.exists():
                sql_content = init_sql_path.read_text(encoding="utf-8")
                with psycopg.connect(self.database_url) as conn:
                    with conn.cursor() as cur:
                        cur.execute(sql_content)
                    conn.commit()
            _INITIALIZED_TARGETS.add(target_key)

    def _get_pg_pool(self, url: str, read_only: bool) -> Any:
        """Return or initialize a shared psycopg_pool.ConnectionPool for PostgreSQL."""
        if (
            ConnectionPool is None
            or os.getenv("ECOMREVIEW_DB_POOL_DISABLE", "false").strip().lower() == "true"
        ):
            return None
        key = (url, read_only)
        with _POOL_LOCK:
            pool = _PG_POOLS.get(key)
            if pool is None:
                min_size = int(os.getenv("ECOMREVIEW_PG_POOL_MIN", "1"))
                max_size = int(os.getenv("ECOMREVIEW_PG_POOL_MAX", "10"))
                pool = ConnectionPool(
                    conninfo=url,
                    min_size=max(1, min_size),
                    max_size=max(2, max_size),
                    open=True,
                )
                _PG_POOLS[key] = pool
            return pool

    @staticmethod
    def close_pools() -> None:
        """Close all open PostgreSQL connection pools cleanly on application shutdown."""
        with _POOL_LOCK:
            for pool in _PG_POOLS.values():
                try:
                    pool.close()
                except Exception as exc:
                    logger.debug("Error closing PG pool: %s", exc)
            _PG_POOLS.clear()

    @contextmanager
    def get_connection(self, read_only: bool = False) -> Iterator[Any]:
        """Context manager returning a PostgreSQL connection; enforces read_only protection."""
        if not psycopg:
            raise ImportError("psycopg is required for PostgreSQL backend.")
        url = self.database_url_ro if (read_only and self.database_url_ro) else self.database_url
        if not url:
            raise ValueError("DATABASE_URL is not configured for PostgreSQL.")
        pool = self._get_pg_pool(url, read_only=read_only)
        if pool is not None:
            with pool.connection() as conn:
                try:
                    if read_only:
                        with conn.cursor() as cur:
                            cur.execute("SET TRANSACTION READ ONLY;")
                    yield _PgConnection(conn)
                    if read_only:
                        conn.rollback()
                    else:
                        conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            return

        conn = psycopg.connect(url)
        try:
            if read_only:
                try:
                    conn.read_only = True
                except Exception as exc:
                    logger.debug("Could not set psycopg conn.read_only=True: %s", exc)
                with conn.cursor() as cur:
                    cur.execute("SET TRANSACTION READ ONLY;")
            yield _PgConnection(conn)
            if not read_only:
                conn.commit()
        except Exception:
            if not read_only:
                conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _extract_returning_id(cur: Any) -> int:
        """Extract inserted row ID from a RETURNING id cursor in PostgreSQL."""
        row = cur.fetchone()
        if row is not None:
            return int(row["id"] if isinstance(row, dict) else row[0])
        return int(getattr(cur, "lastrowid", 0) or 0)

    def log_job_start(
        self,
        job_type: str,
        details: dict[str, Any] | None = None,
        scenario_tag: str | None = None,
    ) -> int:
        """Create a running job record in system_jobs_audit and return job_id."""
        resolved_scenario = scenario_tag or (details or {}).get("scenario_tag")
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO system_jobs_audit (job_type, scenario_tag, status, details, created_at)
                VALUES (?, ?, 'running', ?, ?)
                RETURNING id
                """,
                (
                    job_type,
                    resolved_scenario,
                    json.dumps(details or {}, ensure_ascii=False),
                    _now_iso(),
                ),
            )
            return self._extract_returning_id(cur)

    def update_job_progress(self, job_id: int, details: dict[str, Any]) -> None:
        """Update details JSON for an in-flight background job."""
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                "UPDATE system_jobs_audit SET details = ? WHERE id = ?",
                (json.dumps(details, ensure_ascii=False), job_id),
            )

    def log_job_complete(
        self, job_id: int, status: str = "completed", details: dict[str, Any] | None = None
    ) -> None:
        """Update job record upon completion or failure."""
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                UPDATE system_jobs_audit
                SET status = ?, details = COALESCE(?, details), completed_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    json.dumps(details, ensure_ascii=False) if details is not None else None,
                    _now_iso(),
                    job_id,
                ),
            )

    def upsert_review_and_opinions(
        self,
        review_id: str,
        platform: str,
        shop: str,
        product: str,
        rating: int | None,
        text_raw: str,
        text_norm: str,
        source: str,
        scenario_tag: str,
        overall_sentiment: str,
        informative: bool,
        opinions: list[dict[str, Any]],
        analyzer_method: str = "gemini_v2",
        created_at: str | None = None,
        variation: str = "",
        anomaly_flags: list[str] | None = None,
        intent_type: str = "review",
        source_post_id: str | None = None,
        branch_name: str | None = None,
        customer_contact: str | None = None,
        is_hidden: bool = False,
        external_author_id: str | None = None,
    ) -> None:
        """Idempotently insert or update a review and its ABSA opinions for a scenario."""
        now_str = _now_iso()
        eff_created_at = created_at or now_str[:10]
        eff_created_ts = _normalize_created_at_ts(eff_created_at, now_str)
        flags_json = json.dumps(list(anomaly_flags or []), ensure_ascii=False)
        with self.get_connection(read_only=False) as conn:
            prev_row = conn.execute(
                "SELECT created_at FROM reviews WHERE review_id = ? AND scenario_tag = ?",
                (review_id, scenario_tag),
            ).fetchone()
            affected_dates = {_extract_metric_date(eff_created_at)}
            if prev_row:
                affected_dates.add(_extract_metric_date(prev_row["created_at"]))

            conn.execute(
                """
                INSERT INTO reviews (
                    review_id, scenario_tag, platform, shop, product, rating,
                    text_raw, text_norm, source, overall_sentiment, informative,
                    created_at, created_at_ts, imported_at, variation, anomaly_flags,
                    intent_type, source_post_id, branch_name, customer_contact,
                    is_hidden, external_author_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (review_id, scenario_tag) DO UPDATE SET
                    platform = EXCLUDED.platform,
                    shop = EXCLUDED.shop,
                    product = EXCLUDED.product,
                    rating = EXCLUDED.rating,
                    text_raw = EXCLUDED.text_raw,
                    text_norm = EXCLUDED.text_norm,
                    source = EXCLUDED.source,
                    overall_sentiment = EXCLUDED.overall_sentiment,
                    informative = EXCLUDED.informative,
                    created_at = EXCLUDED.created_at,
                    created_at_ts = EXCLUDED.created_at_ts,
                    imported_at = EXCLUDED.imported_at,
                    variation = EXCLUDED.variation,
                    anomaly_flags = EXCLUDED.anomaly_flags,
                    intent_type = EXCLUDED.intent_type,
                    source_post_id = COALESCE(EXCLUDED.source_post_id, reviews.source_post_id),
                    branch_name = COALESCE(EXCLUDED.branch_name, reviews.branch_name),
                    customer_contact = COALESCE(
                        EXCLUDED.customer_contact, reviews.customer_contact
                    ),
                    external_author_id = COALESCE(
                        EXCLUDED.external_author_id, reviews.external_author_id
                    )
                """,
                (
                    review_id,
                    scenario_tag,
                    platform,
                    shop,
                    product,
                    rating,
                    text_raw,
                    text_norm,
                    source,
                    overall_sentiment,
                    1 if informative else 0,
                    eff_created_at,
                    eff_created_ts,
                    now_str,
                    str(variation or "")[:160],
                    flags_json,
                    str(intent_type or "review")[:32],
                    source_post_id,
                    branch_name,
                    customer_contact,
                    1 if is_hidden else 0,
                    external_author_id,
                ),
            )
            conn.execute(
                "DELETE FROM opinions WHERE review_id = ? AND scenario_tag = ?",
                (review_id, scenario_tag),
            )
            for op in opinions:
                conn.execute(
                    """
                    INSERT INTO opinions (
                        review_id, scenario_tag, aspect, polarity,
                        evidence, evidence_ok, analyzer_method, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        review_id,
                        scenario_tag,
                        str(op["aspect"]),
                        str(op["polarity"]),
                        str(op.get("evidence", "")),
                        1 if op.get("evidence_ok", True) else 0,
                        analyzer_method,
                        now_str,
                    ),
                )
            self._refresh_daily_aspect_metrics_on_conn(conn, scenario_tag, sorted(affected_dates))

    def bulk_upsert_reviews_and_opinions(
        self,
        records: Sequence[dict[str, Any]],
        chunk_size: int = 200,
    ) -> int:
        """Upsert reviews and their opinions in batched transactions for high throughput."""
        items = list(records)
        if not items:
            return 0
        step = max(1, int(chunk_size))
        total_written = 0
        now_str = _now_iso()

        review_sql = """
            INSERT INTO reviews (
                review_id, scenario_tag, platform, shop, product, rating,
                text_raw, text_norm, source, overall_sentiment, informative,
                created_at, created_at_ts, imported_at, variation, anomaly_flags,
                intent_type, source_post_id, branch_name, customer_contact,
                is_hidden, external_author_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (review_id, scenario_tag) DO UPDATE SET
                platform = EXCLUDED.platform,
                shop = EXCLUDED.shop,
                product = EXCLUDED.product,
                rating = EXCLUDED.rating,
                text_raw = EXCLUDED.text_raw,
                text_norm = EXCLUDED.text_norm,
                source = EXCLUDED.source,
                overall_sentiment = EXCLUDED.overall_sentiment,
                informative = EXCLUDED.informative,
                created_at = EXCLUDED.created_at,
                created_at_ts = EXCLUDED.created_at_ts,
                imported_at = EXCLUDED.imported_at,
                variation = EXCLUDED.variation,
                anomaly_flags = EXCLUDED.anomaly_flags,
                intent_type = EXCLUDED.intent_type,
                source_post_id = COALESCE(EXCLUDED.source_post_id, reviews.source_post_id),
                branch_name = COALESCE(EXCLUDED.branch_name, reviews.branch_name),
                customer_contact = COALESCE(EXCLUDED.customer_contact, reviews.customer_contact),
                external_author_id = COALESCE(
                    EXCLUDED.external_author_id, reviews.external_author_id
                )
        """
        opinion_sql = """
            INSERT INTO opinions (
                review_id, scenario_tag, aspect, polarity,
                evidence, evidence_ok, analyzer_method, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """

        for start in range(0, len(items), step):
            chunk = items[start : start + step]
            affected_by_scenario: dict[str, set[str]] = {}
            with self.get_connection(read_only=False) as conn:
                by_stag_rids: dict[str, list[str]] = {}
                for rec in chunk:
                    by_stag_rids.setdefault(str(rec["scenario_tag"]), []).append(
                        str(rec["review_id"])
                    )
                for stag_key, rids in by_stag_rids.items():
                    ph = ", ".join("?" for _ in rids)
                    prev_rows = conn.execute(
                        f"SELECT created_at FROM reviews "
                        f"WHERE scenario_tag = ? AND review_id IN ({ph})",
                        (stag_key, *rids),
                    ).fetchall()
                    for prow in prev_rows:
                        affected_by_scenario.setdefault(stag_key, set()).add(
                            _extract_metric_date(prow["created_at"])
                        )

                for rec in chunk:
                    rid = str(rec["review_id"])
                    stag = str(rec["scenario_tag"])
                    eff_created_at = rec.get("created_at") or now_str[:10]
                    eff_created_ts = _normalize_created_at_ts(eff_created_at, now_str)
                    affected_by_scenario.setdefault(stag, set()).add(
                        _extract_metric_date(eff_created_at)
                    )
                    flags_json = json.dumps(
                        list(rec.get("anomaly_flags") or []), ensure_ascii=False
                    )
                    conn.execute(
                        review_sql,
                        (
                            rid,
                            stag,
                            str(rec["platform"]),
                            str(rec["shop"]),
                            str(rec["product"]),
                            int(rec["rating"]) if rec.get("rating") is not None else None,
                            str(rec["text_raw"]),
                            str(rec["text_norm"]),
                            str(rec["source"]),
                            str(rec["overall_sentiment"]),
                            1 if rec.get("informative", True) else 0,
                            eff_created_at,
                            eff_created_ts,
                            now_str,
                            str(rec.get("variation") or "")[:160],
                            flags_json,
                            str(rec.get("intent_type") or "review")[:32],
                            rec.get("source_post_id"),
                            rec.get("branch_name"),
                            rec.get("customer_contact"),
                            1 if rec.get("is_hidden") else 0,
                            rec.get("external_author_id"),
                        ),
                    )
                    conn.execute(
                        "DELETE FROM opinions WHERE review_id = ? AND scenario_tag = ?",
                        (rid, stag),
                    )
                    method = str(rec.get("analyzer_method") or "gemini_v2")
                    for op in rec.get("opinions") or []:
                        conn.execute(
                            opinion_sql,
                            (
                                rid,
                                stag,
                                str(op["aspect"]),
                                str(op["polarity"]),
                                str(op.get("evidence", "")),
                                1 if op.get("evidence_ok", True) else 0,
                                method,
                                now_str,
                            ),
                        )
                for stag_key, dates_set in affected_by_scenario.items():
                    self._refresh_daily_aspect_metrics_on_conn(conn, stag_key, sorted(dates_set))
            total_written += len(chunk)
        return total_written

    def _refresh_daily_aspect_metrics_on_conn(
        self,
        conn: Any,
        scenario_tag: str,
        metric_dates: Sequence[str] | None = None,
    ) -> int:
        """Recompute daily_aspect_metrics buckets for scenario_tag (optionally scoped to dates)."""
        now_str = _now_iso()
        date_expr = (
            "CASE WHEN r.created_at IS NOT NULL AND LENGTH(TRIM(r.created_at)) >= 10 "
            "THEN SUBSTR(TRIM(r.created_at), 1, 10) ELSE 'unknown' END"
        )
        plat_expr = "LOWER(COALESCE(NULLIF(r.platform, ''), 'unknown'))"
        if metric_dates is not None:
            clean_dates = sorted({(str(d).strip()[:10] or "unknown") for d in metric_dates})
            if not clean_dates:
                return 0
            ph = ", ".join("?" for _ in clean_dates)
            conn.execute(
                f"DELETE FROM daily_aspect_metrics "
                f"WHERE scenario_tag = ? AND metric_date IN ({ph})",
                (scenario_tag, *clean_dates),
            )
            cur = conn.execute(
                f"""
                INSERT INTO daily_aspect_metrics (
                    scenario_tag, metric_date, platform, aspect,
                    pos_count, neg_count, neu_count, total_count, updated_at
                )
                SELECT
                    r.scenario_tag,
                    {date_expr} AS metric_date,
                    {plat_expr} AS platform,
                    o.aspect AS aspect,
                    SUM(CASE WHEN o.polarity = 'positive' THEN 1 ELSE 0 END) AS pos_count,
                    SUM(CASE WHEN o.polarity = 'negative' THEN 1 ELSE 0 END) AS neg_count,
                    SUM(CASE WHEN o.polarity = 'neutral' THEN 1 ELSE 0 END) AS neu_count,
                    COUNT(*) AS total_count,
                    ? AS updated_at
                FROM opinions o
                JOIN reviews r
                  ON o.review_id = r.review_id AND o.scenario_tag = r.scenario_tag
                WHERE r.scenario_tag = ?
                  AND ({date_expr}) IN ({ph})
                GROUP BY r.scenario_tag, ({date_expr}), ({plat_expr}), o.aspect
                """,
                (now_str, scenario_tag, *clean_dates),
            )
            return int(getattr(cur, "rowcount", 0) or 0)

        conn.execute("DELETE FROM daily_aspect_metrics WHERE scenario_tag = ?", (scenario_tag,))
        cur = conn.execute(
            f"""
            INSERT INTO daily_aspect_metrics (
                scenario_tag, metric_date, platform, aspect,
                pos_count, neg_count, neu_count, total_count, updated_at
            )
            SELECT
                r.scenario_tag,
                {date_expr} AS metric_date,
                {plat_expr} AS platform,
                o.aspect AS aspect,
                SUM(CASE WHEN o.polarity = 'positive' THEN 1 ELSE 0 END) AS pos_count,
                SUM(CASE WHEN o.polarity = 'negative' THEN 1 ELSE 0 END) AS neg_count,
                SUM(CASE WHEN o.polarity = 'neutral' THEN 1 ELSE 0 END) AS neu_count,
                COUNT(*) AS total_count,
                ? AS updated_at
            FROM opinions o
            JOIN reviews r
              ON o.review_id = r.review_id AND o.scenario_tag = r.scenario_tag
            WHERE r.scenario_tag = ?
            GROUP BY r.scenario_tag, ({date_expr}), ({plat_expr}), o.aspect
            """,
            (now_str, scenario_tag),
        )
        return int(getattr(cur, "rowcount", 0) or 0)

    def refresh_daily_aspect_metrics(
        self,
        scenario_tag: str,
        metric_dates: Sequence[str] | None = None,
    ) -> int:
        """Public helper to refresh daily_aspect_metrics for one scenario."""
        with self.get_connection(read_only=False) as conn:
            return self._refresh_daily_aspect_metrics_on_conn(conn, scenario_tag, metric_dates)

    def backfill_daily_aspect_metrics(self, scenario_tag: str | None = None) -> dict[str, Any]:
        """Backfill created_at_ts on existing reviews and rebuild daily_aspect_metrics."""
        now_str = _now_iso()
        updated_ts = 0
        scenarios: list[str] = []
        with self.get_connection(read_only=False) as conn:
            if scenario_tag:
                rows = conn.execute(
                    "SELECT review_id, scenario_tag, created_at FROM reviews "
                    "WHERE scenario_tag = ? AND created_at_ts IS NULL",
                    (scenario_tag,),
                ).fetchall()
                scenarios = [scenario_tag]
            else:
                rows = conn.execute(
                    "SELECT review_id, scenario_tag, created_at FROM reviews "
                    "WHERE created_at_ts IS NULL"
                ).fetchall()
                sc_rows = conn.execute("SELECT DISTINCT scenario_tag FROM reviews").fetchall()
                scenarios = [str(r["scenario_tag"]) for r in sc_rows]

            for row in rows:
                norm_ts = _normalize_created_at_ts(row["created_at"], now_str)
                conn.execute(
                    "UPDATE reviews SET created_at_ts = ? WHERE review_id = ? AND scenario_tag = ?",
                    (norm_ts, str(row["review_id"]), str(row["scenario_tag"])),
                )
                updated_ts += 1

            rebuilt_rows = 0
            for stag in scenarios:
                rebuilt_rows += self._refresh_daily_aspect_metrics_on_conn(conn, stag, None)
        return {
            "scenarios": scenarios,
            "updated_created_at_ts": updated_ts,
            "daily_metric_rows": rebuilt_rows,
        }

    def _insert_action_on_conn(
        self,
        conn: Any,
        *,
        scenario_tag: str,
        action_type: str,
        is_marketing: bool,
        title: str,
        what_to_do: str,
        why_rationale: str,
        how_and_when: str,
        success_metric: str,
        effort: str,
        impact: str,
        priority_score: float,
        insight_ids: list[int | str],
        evidence_review_ids: list[str],
        critic_passed: bool = True,
        critic_score: float = 5.0,
        critic_violations: list[dict[str, Any]] | None = None,
        retries: int = 0,
        status: str = "PENDING",
        run_id: str | None = None,
    ) -> int:
        """Insert a single action proposal using an existing writable DB connection."""
        trace_obj = {
            "critic_score": critic_score,
            "retries": retries,
            "violations": critic_violations or [],
        }
        cur = conn.execute(
            """
            INSERT INTO actions (
                scenario_tag, action_type, is_marketing, title,
                what_to_do, why_rationale, how_and_when, success_metric,
                effort, impact, priority_score, insight_ids,
                evidence_review_ids, critic_passed, critic_trace, status,
                run_id, is_archived, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            RETURNING id
            """,
            (
                scenario_tag,
                action_type,
                1 if is_marketing else 0,
                title,
                what_to_do,
                why_rationale,
                how_and_when,
                success_metric,
                effort,
                impact,
                priority_score,
                json.dumps([str(i) for i in insight_ids], ensure_ascii=False),
                json.dumps(list(evidence_review_ids), ensure_ascii=False),
                1 if critic_passed else 0,
                json.dumps(trace_obj, ensure_ascii=False),
                status,
                run_id,
                _now_iso(),
            ),
        )
        return self._extract_returning_id(cur)

    def insert_action(
        self,
        scenario_tag: str,
        action_type: str,
        is_marketing: bool,
        title: str,
        what_to_do: str,
        why_rationale: str,
        how_and_when: str,
        success_metric: str,
        effort: str,
        impact: str,
        priority_score: float,
        insight_ids: list[int | str],
        evidence_review_ids: list[str],
        critic_passed: bool = True,
        critic_score: float = 5.0,
        critic_violations: list[dict[str, Any]] | None = None,
        retries: int = 0,
        status: str = "PENDING",
        run_id: str | None = None,
    ) -> int:
        """Persist a verified ActionProposal into the actions table and return its row id."""
        with self.get_connection(read_only=False) as conn:
            return self._insert_action_on_conn(
                conn,
                scenario_tag=scenario_tag,
                action_type=action_type,
                is_marketing=is_marketing,
                title=title,
                what_to_do=what_to_do,
                why_rationale=why_rationale,
                how_and_when=how_and_when,
                success_metric=success_metric,
                effort=effort,
                impact=impact,
                priority_score=priority_score,
                insight_ids=insight_ids,
                evidence_review_ids=evidence_review_ids,
                critic_passed=critic_passed,
                critic_score=critic_score,
                critic_violations=critic_violations,
                retries=retries,
                status=status,
                run_id=run_id,
            )

    def replace_scenario_actions(
        self, scenario_tag: str, action_records: list[dict[str, Any]]
    ) -> list[int]:
        """Atomically archive existing active actions and insert a new batch."""
        saved_ids: list[int] = []
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                "UPDATE actions SET is_archived = 1 "
                "WHERE scenario_tag = ? AND COALESCE(is_archived, 0) = 0",
                (scenario_tag,),
            )
            for rec in action_records:
                saved_ids.append(
                    self._insert_action_on_conn(conn, scenario_tag=scenario_tag, **rec)
                )
        return saved_ids

    def record_action_decision(
        self,
        action_id: int,
        decision: str,
        note: str = "",
        edited_content: str = "",
        reason_category: str = "",
        decided_by: str = "",
    ) -> dict[str, Any]:
        """Record human decision (APPROVED, EDITED, REJECTED) and compute edit distance."""
        dec_upper = decision.strip().upper()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT what_to_do FROM actions WHERE id = ?", (action_id,)
            ).fetchone()
            if not row:
                raise ValueError(f"Action {action_id} not found.")
            orig_text = str(row["what_to_do"])
            if edited_content.strip():
                matcher = difflib.SequenceMatcher(None, orig_text.strip(), edited_content.strip())
                edit_dist = max(len(orig_text.strip()), len(edited_content.strip())) - sum(
                    block.size for block in matcher.get_matching_blocks()
                )
            else:
                edit_dist = 0

            if dec_upper == "EDITED" and edited_content.strip():
                conn.execute(
                    "UPDATE actions SET status = ?, what_to_do = ? WHERE id = ?",
                    (dec_upper, edited_content.strip(), action_id),
                )
            else:
                conn.execute(
                    "UPDATE actions SET status = ? WHERE id = ?",
                    (dec_upper, action_id),
                )
            cur = conn.execute(
                """
                INSERT INTO action_feedback (
                    action_id, decision, reason_category, note,
                    edited_content, decided_by, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    action_id,
                    dec_upper,
                    reason_category or f"edit_dist:{edit_dist}",
                    note,
                    edited_content,
                    decided_by,
                    _now_iso(),
                ),
            )
            feedback_id = self._extract_returning_id(cur)
        return {
            "feedback_id": feedback_id,
            "action_id": action_id,
            "decision": dec_upper,
            "decided_by": decided_by,
            "edit_distance_chars": edit_dist,
        }

    def insert_review_reply(
        self,
        review_id: str,
        scenario_tag: str,
        reply_text: str,
        mode_used: str = "template",
        guardrail_passed: bool = True,
        violations: list[str] | None = None,
        status: str = "DRAFT",
        created_by: str = "",
    ) -> int:
        """Persist a customer care reply draft for audit and status tracking."""
        norm_status = status.strip().upper()
        sent_at = _now_iso() if norm_status == "SENT" else None
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO review_replies (
                    review_id, scenario_tag, reply_text, mode_used,
                    guardrail_passed, violations, status, created_by, created_at, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    review_id,
                    scenario_tag,
                    reply_text,
                    mode_used,
                    1 if guardrail_passed else 0,
                    json.dumps(violations or [], ensure_ascii=False),
                    norm_status,
                    created_by,
                    _now_iso(),
                    sent_at,
                ),
            )
            return self._extract_returning_id(cur)

    def update_review_reply_status(
        self,
        reply_id: int,
        status: str,
        reply_text: str | None = None,
        guardrail_passed: bool | None = None,
        violations: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Update status (DRAFT/APPROVED/SENT) and optional edited text for a reply."""
        norm_status = status.strip().upper()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute("SELECT * FROM review_replies WHERE id = ?", (reply_id,)).fetchone()
            if not row:
                return None

            new_text = (
                reply_text.strip()
                if (reply_text and reply_text.strip())
                else str(row["reply_text"])
            )
            new_passed = (
                (1 if guardrail_passed else 0)
                if guardrail_passed is not None
                else int(row["guardrail_passed"])
            )
            new_viol = (
                json.dumps(violations or [], ensure_ascii=False)
                if violations is not None
                else str(row["violations"] or "[]")
            )
            sent_at = _now_iso() if norm_status == "SENT" else None
            conn.execute(
                """
                UPDATE review_replies
                SET status = ?, reply_text = ?, guardrail_passed = ?, violations = ?, sent_at = ?
                WHERE id = ?
                """,
                (norm_status, new_text, new_passed, new_viol, sent_at, reply_id),
            )
            updated = conn.execute(
                "SELECT * FROM review_replies WHERE id = ?", (reply_id,)
            ).fetchone()
        if not updated:
            return None
        raw_viol = updated["violations"]
        viol_list = (
            json.loads(raw_viol or "[]") if isinstance(raw_viol, str) else list(raw_viol or [])
        )
        return {
            "id": int(updated["id"]),
            "review_id": str(updated["review_id"]),
            "scenario_tag": str(updated["scenario_tag"]),
            "reply_text": str(updated["reply_text"]),
            "mode_used": str(updated["mode_used"]),
            "guardrail_passed": bool(updated["guardrail_passed"]),
            "violations": viol_list,
            "status": str(updated["status"]),
            "created_by": str(updated["created_by"] or ""),
            "created_at": str(updated["created_at"] or ""),
            "sent_at": str(updated["sent_at"]) if updated["sent_at"] else None,
            "external_sync_status": (
                str(updated["external_sync_status"] or "LOCAL_ONLY")
                if "external_sync_status" in updated.keys()
                else "LOCAL_ONLY"
            ),
            "external_sync_error": (
                updated["external_sync_error"] if "external_sync_error" in updated.keys() else None
            ),
            "external_synced_at": (
                str(updated["external_synced_at"])
                if ("external_synced_at" in updated.keys() and updated["external_synced_at"])
                else None
            ),
        }

    def list_review_replies(
        self, review_id: str, scenario_tag: str = "real_shop"
    ) -> list[dict[str, Any]]:
        """Retrieve persisted customer care reply drafts for a review, newest first."""
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT id, review_id, scenario_tag, reply_text, mode_used,
                       guardrail_passed, violations, status, created_by, created_at, sent_at,
                       external_sync_status, external_sync_error, external_synced_at
                FROM review_replies
                WHERE review_id = ? AND scenario_tag = ?
                ORDER BY id DESC
                """,
                (review_id, scenario_tag),
            ).fetchall()

        result: list[dict[str, Any]] = []
        for r in rows:
            raw_viol = r["violations"]
            viol_list = (
                json.loads(raw_viol or "[]") if isinstance(raw_viol, str) else list(raw_viol or [])
            )
            result.append(
                {
                    "id": int(r["id"]),
                    "review_id": str(r["review_id"]),
                    "scenario_tag": str(r["scenario_tag"]),
                    "reply_text": str(r["reply_text"]),
                    "mode_used": str(r["mode_used"]),
                    "guardrail_passed": bool(r["guardrail_passed"]),
                    "violations": viol_list,
                    "status": str(r["status"]),
                    "created_by": str(r["created_by"] or ""),
                    "created_at": str(r["created_at"] or ""),
                    "sent_at": str(r["sent_at"]) if r["sent_at"] else None,
                    "external_sync_status": str(r["external_sync_status"] or "LOCAL_ONLY"),
                    "external_sync_error": r["external_sync_error"],
                    "external_synced_at": (
                        str(r["external_synced_at"]) if r["external_synced_at"] else None
                    ),
                }
            )
        return result

    def mark_action_implemented(
        self, action_id: int, implemented_at: str | None = None
    ) -> dict[str, Any] | None:
        """Record actual implementation date on an action for Pre/Post Impact Tracking."""
        impl_date = (implemented_at or _now_iso())[:10]
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT id, scenario_tag, status FROM actions WHERE id = ?", (action_id,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE actions SET implemented_at = ? WHERE id = ?",
                (impl_date, action_id),
            )
        return {
            "action_id": action_id,
            "scenario_tag": str(row["scenario_tag"]),
            "status": str(row["status"]),
            "implemented_at": impl_date,
        }

    # --- Pilot Shops, Users & Alert Dispatches CRUD ---

    @staticmethod
    def _encrypt_alert_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
        """Return a shallow copy of alert_config with sensitive tokens encrypted at-rest."""
        out = dict(cfg or {})
        raw_tg = str(out.get("telegram_bot_token") or "").strip()
        if raw_tg:
            out["telegram_bot_token"] = encrypt_secret(raw_tg)
        return out

    @staticmethod
    def _row_to_shop(row: Any, include_secret: bool = False) -> dict[str, Any]:
        raw_plat = row["platforms"]
        platforms = (
            json.loads(raw_plat or "[]") if isinstance(raw_plat, str) else list(raw_plat or [])
        )
        raw_shop_type = row.get("shop_type") if isinstance(row, dict) else None
        if not raw_shop_type:
            raw_shop_type = platforms[0] if platforms else "shopee"
        shop_type = normalize_shop_type(str(raw_shop_type), default="shopee")
        if not platforms:
            platforms = [shop_type]
        raw_settings = row.get("settings_json") if isinstance(row, dict) else "{}"
        settings_cfg = (
            json.loads(raw_settings or "{}")
            if isinstance(raw_settings, str)
            else dict(raw_settings or {})
        )
        owner_id_val = row.get("owner_id") if isinstance(row, dict) else None
        raw_alert = row["alert_config"]
        alert_cfg = (
            json.loads(raw_alert or "{}") if isinstance(raw_alert, str) else dict(raw_alert or {})
        )
        has_tg_token = bool(alert_cfg.get("telegram_bot_token"))
        if include_secret:
            if has_tg_token:
                try:
                    alert_cfg["telegram_bot_token"] = decrypt_secret(
                        str(alert_cfg["telegram_bot_token"])
                    )
                except RuntimeError:
                    logger.warning(
                        "Failed to decrypt telegram_bot_token for shop '%s'; clearing token.",
                        row["slug"],
                    )
                    alert_cfg["telegram_bot_token"] = ""
        else:
            alert_cfg["telegram_bot_token_configured"] = has_tg_token
            alert_cfg["telegram_bot_token"] = ""

        data = {
            "id": int(row["id"]),
            "slug": str(row["slug"]),
            "name": str(row["name"]),
            "industry": str(row["industry"] or "raincoat"),
            "shop_type": shop_type,
            "shop_type_meta": get_shop_type_meta(shop_type),
            "owner_id": int(owner_id_val) if owner_id_val is not None else None,
            "settings": settings_cfg,
            "platforms": [shop_type],
            "alert_config": alert_cfg,
            "is_active": bool(row["is_active"]),
            "locked_reason": (
                str(row["locked_reason"])
                if "locked_reason" in row.keys() and row["locked_reason"]
                else None
            ),
            "created_at": str(row["created_at"] or ""),
        }
        if include_secret:
            try:
                data["webhook_secret"] = decrypt_secret(str(row["webhook_secret"] or ""))
            except RuntimeError:
                logger.warning(
                    "Failed to decrypt webhook_secret for shop '%s'; clearing secret.",
                    row["slug"],
                )
                data["webhook_secret"] = ""
        return data

    def create_pilot_shop(
        self,
        slug: str,
        name: str,
        industry: str = "raincoat",
        platforms: list[str] | None = None,
        alert_config: dict[str, Any] | None = None,
        webhook_secret: str | None = None,
        shop_type: str | None = None,
        owner_id: int | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create or update a Pilot shop record (1 shop = 1 canonical shop_type)."""
        clean_slug = re.sub(r"[^a-zA-Z0-9_\-]", "_", slug.strip().lower())[:64]
        if not clean_slug:
            raise ValueError("Shop slug cannot be empty.")
        inferred_type = shop_type or (platforms[0] if platforms else "shopee")
        norm_type = normalize_shop_type(inferred_type, default="shopee")
        secret_val = webhook_secret or secrets.token_hex(24)
        enc_secret = encrypt_secret(secret_val)
        plat_json = json.dumps([norm_type], ensure_ascii=False)
        enc_alert = self._encrypt_alert_config(alert_config)
        alert_json = json.dumps(enc_alert, ensure_ascii=False)
        settings_json = json.dumps(dict(settings or {}), ensure_ascii=False)
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                INSERT INTO pilot_shops (
                    slug, name, industry, platforms, shop_type, owner_id,
                    settings_json, alert_config, webhook_secret, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT (slug) DO UPDATE SET
                    name = EXCLUDED.name,
                    industry = EXCLUDED.industry,
                    platforms = EXCLUDED.platforms,
                    shop_type = EXCLUDED.shop_type,
                    owner_id = COALESCE(EXCLUDED.owner_id, pilot_shops.owner_id),
                    settings_json = EXCLUDED.settings_json,
                    is_active = 1
                """,
                (
                    clean_slug,
                    name.strip(),
                    industry,
                    plat_json,
                    norm_type,
                    int(owner_id) if owner_id is not None else None,
                    settings_json,
                    alert_json,
                    enc_secret,
                    now_str,
                ),
            )
            if owner_id is not None:
                conn.execute(
                    """
                    INSERT INTO user_shop_assignments (user_id, shop_slug, assigned_by_owner_id)
                    VALUES (?, ?, ?)
                    ON CONFLICT (user_id, shop_slug) DO NOTHING
                    """,
                    (int(owner_id), clean_slug, int(owner_id)),
                )
            row = conn.execute("SELECT * FROM pilot_shops WHERE slug = ?", (clean_slug,)).fetchone()
        return self._row_to_shop(row, include_secret=True)

    def get_pilot_shop(self, slug: str, include_secret: bool = False) -> dict[str, Any] | None:
        """Fetch a single Pilot shop by slug."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM pilot_shops WHERE slug = ?", (slug.strip(),)
            ).fetchone()
        return self._row_to_shop(row, include_secret=include_secret) if row else None

    def list_pilot_shops(
        self,
        allowed_slugs: list[str] | None = None,
        include_inactive: bool = False,
        owner_id: int | None = None,
        shop_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """List Pilot shops with optional active, allowed_slugs, owner_id, or shop_type filters."""
        where_clauses: list[str] = []
        params: list[Any] = []
        if not include_inactive:
            where_clauses.append("is_active = 1")
        if owner_id is not None:
            where_clauses.append("owner_id = ?")
            params.append(int(owner_id))
        if shop_type:
            where_clauses.append("shop_type = ?")
            params.append(normalize_shop_type(shop_type))
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        sql = f"SELECT * FROM pilot_shops {where_sql} ORDER BY id ASC"
        with self.get_connection(read_only=False) as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        shops = [self._row_to_shop(r, include_secret=False) for r in rows]
        if allowed_slugs is not None and "*" not in allowed_slugs:
            allowed_set = set(allowed_slugs)
            shops = [s for s in shops if s["slug"] in allowed_set]
        return shops

    @staticmethod
    def _sanitize_lock_reason(reason: str | None) -> str | None:
        if not reason:
            return None
        clean = " ".join(
            "".join(c for c in str(reason) if c.isprintable() and c not in "\r\n\t").split()
        ).strip()
        return clean[:300] or None

    def set_pilot_shop_active(
        self,
        slug: str,
        is_active: bool,
        locked_reason: str | None = None,
    ) -> dict[str, Any] | None:
        """Activate or suspend a Pilot shop; suspending revokes tokens of zero-shop users."""
        clean_slug = slug.strip()
        active_val = 1 if is_active else 0
        clean_reason = None if is_active else self._sanitize_lock_reason(locked_reason)
        now_str = _now_iso()
        revoked_user_ids: list[int] = []
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT id FROM pilot_shops WHERE slug = ?", (clean_slug,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE pilot_shops SET is_active = ?, locked_reason = ? WHERE slug = ?",
                (active_val, clean_reason, clean_slug),
            )
            if not is_active:
                shop_rows = conn.execute("SELECT slug, is_active FROM pilot_shops").fetchall()
                active_map = {str(sr["slug"]): bool(sr["is_active"]) for sr in shop_rows}
                user_rows = conn.execute(
                    "SELECT id, role, allowed_shops FROM users "
                    "WHERE is_active = 1 AND LOWER(role) IN ('owner', 'cskh')"
                ).fetchall()
                for urow in user_rows:
                    raw_shops = urow["allowed_shops"]
                    u_shops = (
                        json.loads(raw_shops or "[]")
                        if isinstance(raw_shops, str)
                        else list(raw_shops or [])
                    )
                    clean_shops = [str(s) for s in u_shops if str(s) and str(s) != "*"]
                    if clean_slug not in clean_shops:
                        continue
                    known = [s for s in clean_shops if s in active_map]
                    if known and all(not active_map[s] for s in known):
                        uid = int(urow["id"])
                        conn.execute(
                            "UPDATE users SET token_version = token_version + 1 WHERE id = ?",
                            (uid,),
                        )
                        conn.execute(
                            "UPDATE refresh_tokens SET revoked_at = ? "
                            "WHERE user_id = ? AND revoked_at IS NULL",
                            (now_str, uid),
                        )
                        revoked_user_ids.append(uid)
            updated = conn.execute(
                "SELECT * FROM pilot_shops WHERE slug = ?", (clean_slug,)
            ).fetchone()
        if not updated:
            return None
        res = self._row_to_shop(updated, include_secret=False)
        res["revoked_user_ids"] = revoked_user_ids
        return res

    def update_pilot_shop_alerts(
        self, slug: str, alert_config: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Update outbound alert configuration JSON for a Pilot shop."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM pilot_shops WHERE slug = ?", (slug.strip(),)
            ).fetchone()
            if not row:
                return None
            existing = json.loads(row["alert_config"] or "{}")
            merged = self._encrypt_alert_config({**existing, **alert_config})
            conn.execute(
                "UPDATE pilot_shops SET alert_config = ? WHERE slug = ?",
                (json.dumps(merged, ensure_ascii=False), slug.strip()),
            )
            updated = conn.execute(
                "SELECT * FROM pilot_shops WHERE slug = ?", (slug.strip(),)
            ).fetchone()
        return self._row_to_shop(updated, include_secret=False) if updated else None

    def update_pilot_shop_profile(
        self,
        slug: str,
        *,
        industry: str | None = None,
        brand_voice: dict[str, Any] | None = None,
        platforms: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Update shop industry, single shop_type/platforms, settings, and brand_voice config."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM pilot_shops WHERE slug = ?", (slug.strip(),)
            ).fetchone()
            if not row:
                return None
            new_ind = str(industry or row["industry"] or "raincoat").strip().lower()
            existing = json.loads(row["alert_config"] or "{}")
            if brand_voice is not None:
                prev_bv = existing.get("brand_voice")
                merged_bv = {**(prev_bv if isinstance(prev_bv, dict) else {}), **brand_voice}
                existing["brand_voice"] = merged_bv
            merged_cfg = self._encrypt_alert_config(existing)

            existing_settings = json.loads(row.get("settings_json") or "{}")
            if settings is not None:
                existing_settings = {**existing_settings, **settings}
            settings_json = json.dumps(existing_settings, ensure_ascii=False)

            cur_type = normalize_shop_type(str(row.get("shop_type") or "shopee"), default="shopee")
            if platforms is not None:
                first_plat = next(
                    (str(p).strip() for p in platforms if str(p or "").strip()), cur_type
                )
                cur_type = normalize_shop_type(first_plat, default=cur_type)
            conn.execute(
                "UPDATE pilot_shops SET industry = ?, shop_type = ?, platforms = ?, "
                "settings_json = ?, alert_config = ? WHERE slug = ?",
                (
                    new_ind,
                    cur_type,
                    json.dumps([cur_type], ensure_ascii=False),
                    settings_json,
                    json.dumps(merged_cfg, ensure_ascii=False),
                    slug.strip(),
                ),
            )
            updated = conn.execute(
                "SELECT * FROM pilot_shops WHERE slug = ?", (slug.strip(),)
            ).fetchone()
        return self._row_to_shop(updated, include_secret=False) if updated else None

    @staticmethod
    def _row_to_user(row: Any, include_hash: bool = False) -> dict[str, Any]:
        raw_shops = row["allowed_shops"]
        shops = (
            json.loads(raw_shops or "[]") if isinstance(raw_shops, str) else list(raw_shops or [])
        )
        tv_raw = row["token_version"] if "token_version" in row.keys() else 1
        lbo_raw = row["locked_by_owner_id"] if "locked_by_owner_id" in row.keys() else None
        data = {
            "id": int(row["id"]),
            "email": str(row["email"]),
            "full_name": str(row["full_name"]),
            "role": str(row["role"]),
            "allowed_shops": shops,
            "is_active": bool(row["is_active"]),
            "token_version": int(tv_raw or 1),
            "locked_reason": (
                str(row["locked_reason"])
                if "locked_reason" in row.keys() and row["locked_reason"]
                else None
            ),
            "locked_by_owner_id": int(lbo_raw) if lbo_raw is not None else None,
            "created_at": str(row["created_at"] or ""),
            "last_login_at": str(row["last_login_at"]) if row["last_login_at"] else None,
        }
        if include_hash:
            data["password_hash"] = str(row["password_hash"])
        return data

    def upsert_user(
        self,
        email: str,
        password_hash: str,
        full_name: str,
        role: str = "owner",
        allowed_shops: list[str] | None = None,
        is_active: bool = True,
    ) -> dict[str, Any]:
        """Create or update a Pilot user account."""
        clean_email = email.strip().lower()
        clean_role = role.strip().lower()
        shops_json = json.dumps(list(allowed_shops or []), ensure_ascii=False)
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                INSERT INTO users (
                    email, password_hash, full_name, role, allowed_shops, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (email) DO UPDATE SET
                    password_hash = EXCLUDED.password_hash,
                    full_name = EXCLUDED.full_name,
                    role = EXCLUDED.role,
                    allowed_shops = EXCLUDED.allowed_shops,
                    is_active = EXCLUDED.is_active,
                    locked_reason = CASE
                        WHEN EXCLUDED.is_active = 1 THEN NULL ELSE users.locked_reason
                    END,
                    locked_by_owner_id = CASE
                        WHEN EXCLUDED.is_active = 1 THEN NULL ELSE users.locked_by_owner_id
                    END
                """,
                (
                    clean_email,
                    password_hash,
                    full_name.strip() or clean_email,
                    clean_role,
                    shops_json,
                    1 if is_active else 0,
                    now_str,
                ),
            )
            row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if row is not None:
                self._sync_user_shop_assignments_on_conn(
                    conn, int(row["id"]), list(allowed_shops or [])
                )
        return self._row_to_user(row, include_hash=False)

    def get_user_by_email(self, email: str, include_hash: bool = False) -> dict[str, Any] | None:
        """Lookup a user by normalized email address."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
        return self._row_to_user(row, include_hash=include_hash) if row else None

    def update_user_allowed_shops(
        self,
        user_id: int,
        allowed_shops: list[str],
        assigned_by_owner_id: int | None = None,
    ) -> dict[str, Any] | None:
        """Update allowed_shops list for a user and synchronize user_shop_assignments."""
        clean_list = list(dict.fromkeys(str(s).strip() for s in allowed_shops if str(s).strip()))
        shops_json = json.dumps(clean_list, ensure_ascii=False)
        with self.get_connection(read_only=False) as conn:
            row = conn.execute("SELECT id FROM users WHERE id = ?", (int(user_id),)).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE users SET allowed_shops = ? WHERE id = ?",
                (shops_json, int(user_id)),
            )
            self._sync_user_shop_assignments_on_conn(
                conn,
                int(user_id),
                clean_list,
                assigned_by_owner_id=assigned_by_owner_id,
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
        return self._row_to_user(updated, include_hash=False) if updated else None

    def count_active_admins(self) -> int:
        """Return number of currently active Admin accounts."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE LOWER(role) = 'admin' AND is_active = 1"
            ).fetchone()
        return int(row["cnt"] or 0) if row else 0

    def update_user_admin(
        self,
        user_id: int,
        *,
        full_name: str | None = None,
        role: str | None = None,
        allowed_shops: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Update user profile/role/shops and revoke active sessions if privileges shrink."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
            if not row:
                return None
            old_role = str(row["role"]).lower()
            raw_old_shops = row["allowed_shops"]
            old_shops = (
                json.loads(raw_old_shops or "[]")
                if isinstance(raw_old_shops, str)
                else list(raw_old_shops or [])
            )
            new_name = (
                full_name.strip()
                if full_name is not None and full_name.strip()
                else str(row["full_name"])
            )[:120]
            new_role = role.strip().lower() if role is not None else old_role
            if new_role == "admin":
                new_shops = ["*"]
            elif allowed_shops is not None:
                new_shops = list(
                    dict.fromkeys(str(s).strip() for s in allowed_shops if str(s).strip())
                )
            else:
                new_shops = [s for s in old_shops if s != "*"]

            should_revoke = (new_role != old_role) or (
                new_role != "admin" and not set(old_shops).issubset(set(new_shops))
            )
            shops_json = json.dumps(new_shops, ensure_ascii=False)
            if should_revoke:
                conn.execute(
                    "UPDATE users SET full_name = ?, role = ?, allowed_shops = ?, "
                    "token_version = token_version + 1 WHERE id = ?",
                    (new_name, new_role, shops_json, int(user_id)),
                )
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = ? "
                    "WHERE user_id = ? AND revoked_at IS NULL",
                    (now_str, int(user_id)),
                )
            else:
                conn.execute(
                    "UPDATE users SET full_name = ?, role = ?, allowed_shops = ? WHERE id = ?",
                    (new_name, new_role, shops_json, int(user_id)),
                )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
            if updated is not None:
                self._sync_user_shop_assignments_on_conn(conn, int(user_id), new_shops)
        return self._row_to_user(updated, include_hash=False) if updated else None

    def list_users(self) -> list[dict[str, Any]]:
        """List all Pilot users (password hashes excluded)."""
        with self.get_connection(read_only=False) as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
        return [self._row_to_user(r, include_hash=False) for r in rows]

    def update_user_last_login(self, user_id: int) -> None:
        """Record latest login timestamp for audit visibility."""
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                "UPDATE users SET last_login_at = ? WHERE id = ?",
                (_now_iso(), user_id),
            )

    def record_alert_dispatch(
        self,
        scenario_tag: str,
        dedup_key: str,
        channel: str,
        severity: str,
        title: str,
        payload: dict[str, Any],
        status: str = "SENT",
        error_message: str | None = None,
    ) -> int | None:
        """Atomically record an alert dispatch; returns None if dedup_key already exists."""
        now_str = _now_iso()
        sent_at = now_str if status.upper() == "SENT" else None
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO alert_dispatches (
                    scenario_tag, dedup_key, channel, severity, title,
                    payload, status, error_message, created_at, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (dedup_key) DO NOTHING
                RETURNING id
                """,
                (
                    scenario_tag,
                    dedup_key,
                    channel,
                    severity,
                    title,
                    json.dumps(payload, ensure_ascii=False),
                    status.upper(),
                    error_message,
                    now_str,
                    sent_at,
                ),
            )
            row = cur.fetchone()
            if row is None:
                return None
            return int(row["id"] if isinstance(row, dict) else row[0])

    def has_alert_dispatch(self, dedup_key: str) -> bool:
        """Check whether an alert with the given dedup_key was already dispatched."""
        with self.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT 1 FROM alert_dispatches WHERE dedup_key = ?", (dedup_key,)
            ).fetchone()
        return row is not None

    def list_alert_dispatches(self, scenario_tag: str, limit: int = 50) -> list[dict[str, Any]]:
        """List outbound alert history for a shop, newest first."""
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT id, scenario_tag, dedup_key, channel, severity, title,
                       payload, status, error_message, created_at, sent_at
                FROM alert_dispatches
                WHERE scenario_tag = ?
                ORDER BY id DESC LIMIT ?
                """,
                (scenario_tag, max(1, min(200, limit))),
            ).fetchall()
        out = []
        for r in rows:
            raw_p = r["payload"]
            out.append(
                {
                    "id": int(r["id"]),
                    "scenario_tag": str(r["scenario_tag"]),
                    "dedup_key": str(r["dedup_key"]),
                    "channel": str(r["channel"]),
                    "severity": str(r["severity"]),
                    "title": str(r["title"]),
                    "payload": json.loads(raw_p or "{}") if isinstance(raw_p, str) else raw_p,
                    "status": str(r["status"]),
                    "error_message": r["error_message"],
                    "created_at": str(r["created_at"] or ""),
                    "sent_at": str(r["sent_at"]) if r["sent_at"] else None,
                }
            )
        return out

    def update_alert_dispatch_status(self, dispatch_id: int, status: str) -> dict[str, Any] | None:
        """Transition alert dispatch status (ACK / RESOLVED)."""
        norm = status.strip().upper()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM alert_dispatches WHERE id = ?", (dispatch_id,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE alert_dispatches SET status = ? WHERE id = ?",
                (norm, dispatch_id),
            )
        return {
            "id": int(row["id"]),
            "scenario_tag": str(row["scenario_tag"]),
            "status": norm,
        }

    # --- User Lifecycle, Refresh Token Rotation, Scoped Shop API Keys & Audit Logs ---

    def get_user_by_id(self, user_id: int, include_hash: bool = False) -> dict[str, Any] | None:
        """Lookup a user by numeric primary key."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._row_to_user(row, include_hash=include_hash) if row else None

    def update_user_password(self, user_id: int, new_password_hash: str) -> bool:
        """Update user password, bump token_version, and revoke all refresh tokens."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE users SET password_hash = ?, token_version = token_version + 1 "
                "WHERE id = ?",
                (new_password_hash, user_id),
            )
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (now_str, user_id),
            )
        return True

    def set_user_active(
        self,
        user_id: int,
        is_active: bool,
        locked_reason: str | None = None,
        cascade_owner: bool = False,
    ) -> dict[str, Any] | None:
        """Enable/disable a user with optional Owner->CSKH cascade lock & auto-unlock."""
        now_str = _now_iso()
        clean_reason = None if is_active else self._sanitize_lock_reason(locked_reason)
        cascaded_cskh: list[dict[str, Any]] = []
        restored_cskh: list[dict[str, Any]] = []
        with self.get_connection(read_only=False) as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return None
            target_role = str(row["role"] or "").lower()
            raw_target_shops = row["allowed_shops"]
            target_shops = (
                json.loads(raw_target_shops or "[]")
                if isinstance(raw_target_shops, str)
                else list(raw_target_shops or [])
            )
            owner_shops = {str(s) for s in target_shops if str(s) and str(s) != "*"}

            if is_active:
                conn.execute(
                    "UPDATE users SET is_active = 1, locked_reason = NULL, "
                    "locked_by_owner_id = NULL WHERE id = ?",
                    (user_id,),
                )
                if cascade_owner and target_role == "owner":
                    cskh_rows = conn.execute(
                        "SELECT id, email FROM users WHERE locked_by_owner_id = ?",
                        (user_id,),
                    ).fetchall()
                    if cskh_rows:
                        conn.execute(
                            "UPDATE users SET is_active = 1, locked_reason = NULL, "
                            "locked_by_owner_id = NULL WHERE locked_by_owner_id = ?",
                            (user_id,),
                        )
                        restored_cskh = [
                            {"id": int(cr["id"]), "email": str(cr["email"])} for cr in cskh_rows
                        ]
            else:
                conn.execute(
                    "UPDATE users SET is_active = 0, locked_reason = ?, "
                    "locked_by_owner_id = NULL, token_version = token_version + 1 "
                    "WHERE id = ?",
                    (clean_reason, user_id),
                )
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = ? "
                    "WHERE user_id = ? AND revoked_at IS NULL",
                    (now_str, user_id),
                )
                if cascade_owner and target_role == "owner" and owner_shops:
                    all_rows = conn.execute(
                        "SELECT id, email, role, allowed_shops, is_active FROM users"
                    ).fetchall()
                    other_active_owners: list[set[str]] = []
                    for r in all_rows:
                        if (
                            int(r["id"]) != int(user_id)
                            and str(r["role"] or "").lower() == "owner"
                            and bool(r["is_active"])
                        ):
                            raw_os = r["allowed_shops"]
                            os_list = (
                                json.loads(raw_os or "[]")
                                if isinstance(raw_os, str)
                                else list(raw_os or [])
                            )
                            other_active_owners.append({str(s) for s in os_list if str(s)})
                    for r in all_rows:
                        if (
                            int(r["id"]) == int(user_id)
                            or str(r["role"] or "").lower() != "cskh"
                            or not bool(r["is_active"])
                        ):
                            continue
                        raw_cs = r["allowed_shops"]
                        cs_list = (
                            json.loads(raw_cs or "[]")
                            if isinstance(raw_cs, str)
                            else list(raw_cs or [])
                        )
                        cskh_shops = {str(s) for s in cs_list if str(s) and str(s) != "*"}
                        if not cskh_shops or not cskh_shops.issubset(owner_shops):
                            continue
                        covered_by_other = any(
                            "*" in o_shops or cskh_shops.issubset(o_shops)
                            for o_shops in other_active_owners
                        )
                        if covered_by_other:
                            continue
                        cid = int(r["id"])
                        conn.execute(
                            "UPDATE users SET is_active = 0, locked_by_owner_id = ?, "
                            "locked_reason = ?, token_version = token_version + 1 "
                            "WHERE id = ?",
                            (user_id, clean_reason, cid),
                        )
                        conn.execute(
                            "UPDATE refresh_tokens SET revoked_at = ? "
                            "WHERE user_id = ? AND revoked_at IS NULL",
                            (now_str, cid),
                        )
                        cascaded_cskh.append({"id": cid, "email": str(r["email"])})
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not updated:
            return None
        res = self._row_to_user(updated, include_hash=False)
        res["cascaded_cskh"] = cascaded_cskh
        res["restored_cskh"] = restored_cskh
        return res

    def evaluate_user_lock_state(self, user: dict[str, Any]) -> dict[str, Any] | None:
        """Check whether user is blocked by account lock, owner cascade lock, or shop lock."""
        role = str(user.get("role") or "owner").lower()
        email = str(user.get("email") or "")
        if not user.get("is_active"):
            owner_id = user.get("locked_by_owner_id")
            if owner_id is not None:
                owner = self.get_user_by_id(int(owner_id))
                return {
                    "code": "ACCOUNT_LOCKED",
                    "scope": "owner_cascade",
                    "title": "Tài khoản CSKH tạm khóa theo Chủ shop",
                    "reason": user.get("locked_reason")
                    or (
                        "Tài khoản Chủ shop (Owner) quản lý bạn hiện đang bị tạm khóa. "
                        "Tài khoản của bạn sẽ tự động mở khóa khi Chủ shop được kích hoạt lại."
                    ),
                    "email": email,
                    "role": role,
                    "locked_by_owner_email": owner["email"] if owner else None,
                    "locked_shops": [],
                }
            return {
                "code": "ACCOUNT_LOCKED",
                "scope": "account",
                "title": "Tài khoản đã bị tạm khóa",
                "reason": user.get("locked_reason")
                or "Tài khoản của bạn đã bị Quản trị viên tạm khóa quyền truy cập hệ thống.",
                "email": email,
                "role": role,
                "locked_by_owner_email": None,
                "locked_shops": [],
            }

        raw_allowed = [str(s) for s in (user.get("allowed_shops") or []) if str(s)]
        if role in ("owner", "cskh") and "*" not in raw_allowed:
            shop_slugs = [s for s in raw_allowed if s != "*"]
            if shop_slugs:
                shop_rows = self.list_pilot_shops(allowed_slugs=shop_slugs, include_inactive=True)
                if shop_rows and all(not s.get("is_active") for s in shop_rows):
                    locked_shops = [
                        {
                            "slug": s["slug"],
                            "name": s["name"],
                            "locked_reason": s.get("locked_reason"),
                        }
                        for s in shop_rows
                    ]
                    reasons = [str(s["locked_reason"]) for s in shop_rows if s.get("locked_reason")]
                    reason_text = (
                        "; ".join(dict.fromkeys(reasons))
                        if reasons
                        else (
                            "Gian hàng thuộc quyền truy cập của bạn hiện đang bị "
                            "Quản trị viên tạm khóa."
                        )
                    )
                    return {
                        "code": "ACCOUNT_LOCKED",
                        "scope": "shop",
                        "title": "Gian hàng hiện đang bị tạm khóa",
                        "reason": reason_text,
                        "email": email,
                        "role": role,
                        "locked_by_owner_email": None,
                        "locked_shops": locked_shops,
                    }
        return None

    def create_refresh_token(
        self,
        user_id: int,
        token_hash: str,
        family_id: str,
        expires_at: str,
    ) -> None:
        """Persist a newly issued refresh token hash."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                INSERT INTO refresh_tokens (
                    user_id, token_hash, family_id, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, token_hash, family_id, expires_at, now_str),
            )

    def rotate_refresh_token(
        self,
        old_token_hash: str,
        new_token_hash: str,
        new_expires_at: str,
    ) -> dict[str, Any]:
        """Atomically rotate a refresh token; revokes entire family on reuse detection."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM refresh_tokens WHERE token_hash = ?",
                (old_token_hash,),
            ).fetchone()
            if not row:
                return {"status": "invalid"}

            user_id = int(row["user_id"])
            family_id = str(row["family_id"])
            if row["revoked_at"] is not None:
                # Reuse attack detected: revoke all tokens in this family
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = ? "
                    "WHERE family_id = ? AND revoked_at IS NULL",
                    (now_str, family_id),
                )
                return {"status": "reused", "user_id": user_id, "family_id": family_id}

            if str(row["expires_at"]) <= now_str:
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = ? WHERE id = ?",
                    (now_str, int(row["id"])),
                )
                return {"status": "expired", "user_id": user_id}

            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = ?, replaced_by_hash = ? WHERE id = ?",
                (now_str, new_token_hash, int(row["id"])),
            )
            conn.execute(
                """
                INSERT INTO refresh_tokens (
                    user_id, token_hash, family_id, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, new_token_hash, family_id, new_expires_at, now_str),
            )
        return {"status": "ok", "user_id": user_id, "family_id": family_id}

    def revoke_refresh_token(self, token_hash: str) -> None:
        """Revoke a single refresh token (e.g. on logout)."""
        if not token_hash:
            return
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = ? "
                "WHERE token_hash = ? AND revoked_at IS NULL",
                (_now_iso(), token_hash),
            )

    @staticmethod
    def _row_to_shop_api_key(row: Any) -> dict[str, Any]:
        raw_scopes = row["scopes"]
        scopes = (
            json.loads(raw_scopes or "[]")
            if isinstance(raw_scopes, str)
            else list(raw_scopes or [])
        )
        return {
            "id": int(row["id"]),
            "scenario_tag": str(row["scenario_tag"]),
            "name": str(row["name"]),
            "key_prefix": str(row["key_prefix"]),
            "role": str(row["role"]),
            "scopes": scopes,
            "created_by": row["created_by"],
            "is_active": bool(row["is_active"]),
            "created_at": str(row["created_at"] or ""),
            "last_used_at": str(row["last_used_at"]) if row["last_used_at"] else None,
            "revoked_at": str(row["revoked_at"]) if row["revoked_at"] else None,
        }

    def create_shop_api_key(
        self,
        scenario_tag: str,
        name: str,
        role: str = "owner",
        scopes: list[str] | None = None,
        created_by: str | None = None,
    ) -> dict[str, Any]:
        """Create a scoped API key bound strictly to a single shop (never global admin)."""
        clean_role = role.strip().lower()
        if clean_role not in {"owner", "cskh"}:
            raise ValueError("Shop API key role must be 'owner' or 'cskh'.")
        clean_name = name.strip()[:120]
        if not clean_name:
            raise ValueError("API key name cannot be empty.")

        raw_key = f"ek_live_{secrets.token_hex(24)}"
        key_prefix = raw_key[:14]
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        scopes_json = json.dumps(list(scopes or ["read", "write"]), ensure_ascii=False)
        now_str = _now_iso()

        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO shop_api_keys (
                    scenario_tag, name, key_prefix, key_hash, role,
                    scopes, created_by, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                RETURNING id
                """,
                (
                    scenario_tag.strip(),
                    clean_name,
                    key_prefix,
                    key_hash,
                    clean_role,
                    scopes_json,
                    created_by,
                    now_str,
                ),
            )
            inserted = cur.fetchone()
            kid = int(inserted["id"] if isinstance(inserted, dict) else inserted[0])
            row = conn.execute("SELECT * FROM shop_api_keys WHERE id = ?", (kid,)).fetchone()
        data = self._row_to_shop_api_key(row)
        data["api_key"] = raw_key
        return data

    def list_shop_api_keys(self, scenario_tag: str) -> list[dict[str, Any]]:
        """List metadata of API keys belonging to a shop (hashes omitted)."""
        with self.get_connection(read_only=False) as conn:
            rows = conn.execute(
                "SELECT * FROM shop_api_keys WHERE scenario_tag = ? ORDER BY id DESC",
                (scenario_tag.strip(),),
            ).fetchall()
        return [self._row_to_shop_api_key(r) for r in rows]

    def revoke_shop_api_key(self, key_id: int, scenario_tag: str) -> dict[str, Any] | None:
        """Revoke an existing shop-scoped API key."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM shop_api_keys WHERE id = ? AND scenario_tag = ?",
                (key_id, scenario_tag.strip()),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE shop_api_keys SET is_active = 0, revoked_at = ? WHERE id = ?",
                (now_str, key_id),
            )
            updated = conn.execute("SELECT * FROM shop_api_keys WHERE id = ?", (key_id,)).fetchone()
        return self._row_to_shop_api_key(updated) if updated else None

    def verify_shop_api_key(self, raw_key: str) -> dict[str, Any] | None:
        """Verify an incoming raw shop API key against stored SHA-256 hash."""
        clean = (raw_key or "").strip()
        if not clean:
            return None
        key_hash = hashlib.sha256(clean.encode("utf-8")).hexdigest()
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM shop_api_keys "
                "WHERE key_hash = ? AND is_active = 1 AND revoked_at IS NULL",
                (key_hash,),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE shop_api_keys SET last_used_at = ? WHERE id = ?",
                (now_str, int(row["id"])),
            )
        return self._row_to_shop_api_key(row)

    def record_audit_log(
        self,
        actor: str,
        actor_role: str,
        action: str,
        scenario_tag: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> int:
        """Append an immutable audit log entry for sensitive operations."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_logs (
                    actor, actor_role, action, scenario_tag, target_type,
                    target_id, ip_address, request_id, details, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    actor[:160],
                    actor_role[:32],
                    action[:100],
                    scenario_tag,
                    target_type,
                    str(target_id)[:120] if target_id is not None else None,
                    ip_address,
                    request_id,
                    json.dumps(details or {}, ensure_ascii=False),
                    now_str,
                ),
            )
            row = cur.fetchone()
        return int(row["id"] if isinstance(row, dict) else row[0])

    def list_audit_logs(
        self,
        scenario_tag: str | None = None,
        allowed_shops: list[str] | None = None,
        limit: int = 100,
        actor_role: str | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        """List audit log records filtered by shop, role, or keyword, newest first."""
        safe_limit = max(1, min(500, limit))
        clauses: list[str] = []
        params: list[Any] = []
        if scenario_tag:
            clauses.append("scenario_tag = ?")
            params.append(scenario_tag.strip())
        elif allowed_shops is not None and "*" not in allowed_shops:
            if not allowed_shops:
                return []
            placeholders = ", ".join("?" for _ in allowed_shops)
            clauses.append(f"scenario_tag IN ({placeholders})")
            params.extend(allowed_shops)

        if actor_role and actor_role.strip():
            clauses.append("LOWER(actor_role) = ?")
            params.append(actor_role.strip().lower())

        if search and search.strip():
            kw = f"%{search.strip().lower()}%"
            clauses.append(
                "(LOWER(actor) LIKE ? OR LOWER(action) LIKE ? "
                "OR LOWER(COALESCE(target_id, '')) LIKE ?)"
            )
            params.extend([kw, kw, kw])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM audit_logs {where_sql} ORDER BY id DESC LIMIT ?"
        params.append(safe_limit)

        with self.get_connection(read_only=False) as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

        out: list[dict[str, Any]] = []
        for r in rows:
            raw_d = r["details"]
            out.append(
                {
                    "id": int(r["id"]),
                    "actor": str(r["actor"]),
                    "actor_role": str(r["actor_role"]),
                    "action": str(r["action"]),
                    "scenario_tag": r["scenario_tag"],
                    "target_type": r["target_type"],
                    "target_id": r["target_id"],
                    "ip_address": r["ip_address"],
                    "request_id": r["request_id"],
                    "details": json.loads(raw_d or "{}") if isinstance(raw_d, str) else raw_d,
                    "created_at": str(r["created_at"] or ""),
                }
            )
        return out

    # --- Per-Shop Two-Way Marketplace Connections & Reply Push Sync ---

    @staticmethod
    def _row_to_marketplace_connection(row: Any, include_tokens: bool = False) -> dict[str, Any]:
        raw_access = str(row["access_token"] or "")
        raw_refresh = str(row["refresh_token"] or "")
        raw_cfg = row["config_json"] if "config_json" in row.keys() else "{}"
        try:
            cfg_dict = (
                json.loads(raw_cfg or "{}") if isinstance(raw_cfg, str) else dict(raw_cfg or {})
            )
        except Exception:
            cfg_dict = {}
        data: dict[str, Any] = {
            "id": int(row["id"]),
            "scenario_tag": str(row["scenario_tag"]),
            "platform": str(row["platform"]),
            "external_shop_id": str(row["external_shop_id"]),
            "shop_name": str(row["shop_name"] or ""),
            "has_access_token": bool(raw_access),
            "has_refresh_token": bool(raw_refresh),
            "token_expires_at": str(row["token_expires_at"]) if row["token_expires_at"] else None,
            "refresh_expires_at": (
                str(row["refresh_expires_at"]) if row["refresh_expires_at"] else None
            ),
            "auto_sync_enabled": bool(row["auto_sync_enabled"]),
            "sync_interval_minutes": int(row["sync_interval_minutes"] or 30),
            "last_synced_at": str(row["last_synced_at"]) if row["last_synced_at"] else None,
            "last_sync_status": str(row["last_sync_status"] or "NEVER"),
            "last_sync_error": row["last_sync_error"],
            "is_active": bool(row["is_active"]),
            "config_json": cfg_dict,
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }
        if include_tokens:
            data["access_token"] = decrypt_secret(raw_access)
            data["refresh_token"] = decrypt_secret(raw_refresh)
        return data

    def upsert_marketplace_connection(
        self,
        scenario_tag: str,
        platform: str,
        external_shop_id: str,
        access_token: str,
        refresh_token: str | None = None,
        token_expires_at: str | None = None,
        refresh_expires_at: str | None = None,
        shop_name: str | None = None,
        auto_sync_enabled: bool = True,
        sync_interval_minutes: int = 30,
        config_json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Store or update an encrypted OAuth or manual connection for a shop & channel."""
        clean_plat = platform.strip().lower()
        clean_tag = scenario_tag.strip()
        enc_access = encrypt_secret(access_token.strip()) if access_token.strip() else ""
        enc_refresh = encrypt_secret(refresh_token.strip()) if refresh_token else ""
        cfg_str = json.dumps(dict(config_json or {}), ensure_ascii=False)
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                INSERT INTO shop_marketplace_connections (
                    scenario_tag, platform, external_shop_id, shop_name,
                    access_token, refresh_token, token_expires_at, refresh_expires_at,
                    auto_sync_enabled, sync_interval_minutes, last_sync_status,
                    is_active, config_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'NEVER', 1, ?, ?, ?)
                ON CONFLICT (scenario_tag, platform) DO UPDATE SET
                    external_shop_id = EXCLUDED.external_shop_id,
                    shop_name = COALESCE(
                        NULLIF(EXCLUDED.shop_name, ''),
                        shop_marketplace_connections.shop_name
                    ),
                    access_token = CASE
                        WHEN EXCLUDED.access_token <> '' THEN EXCLUDED.access_token
                        ELSE shop_marketplace_connections.access_token
                    END,
                    refresh_token = CASE
                        WHEN EXCLUDED.refresh_token <> '' THEN EXCLUDED.refresh_token
                        ELSE shop_marketplace_connections.refresh_token
                    END,
                    token_expires_at = EXCLUDED.token_expires_at,
                    refresh_expires_at = COALESCE(
                        EXCLUDED.refresh_expires_at,
                        shop_marketplace_connections.refresh_expires_at
                    ),
                    auto_sync_enabled = EXCLUDED.auto_sync_enabled,
                    sync_interval_minutes = EXCLUDED.sync_interval_minutes,
                    config_json = EXCLUDED.config_json,
                    is_active = 1,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    clean_tag,
                    clean_plat,
                    external_shop_id.strip(),
                    (shop_name or "").strip(),
                    enc_access,
                    enc_refresh,
                    token_expires_at,
                    refresh_expires_at,
                    1 if auto_sync_enabled else 0,
                    max(5, int(sync_interval_minutes)),
                    cfg_str,
                    now_str,
                    now_str,
                ),
            )
            row = conn.execute(
                "SELECT * FROM shop_marketplace_connections "
                "WHERE scenario_tag = ? AND platform = ?",
                (clean_tag, clean_plat),
            ).fetchone()
        return self._row_to_marketplace_connection(row, include_tokens=False)

    def get_marketplace_connection(
        self,
        scenario_tag: str,
        platform: str,
        include_tokens: bool = False,
    ) -> dict[str, Any] | None:
        """Fetch an active marketplace connection for a shop & platform."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM shop_marketplace_connections "
                "WHERE scenario_tag = ? AND platform = ? AND is_active = 1",
                (scenario_tag.strip(), platform.strip().lower()),
            ).fetchone()
        return (
            self._row_to_marketplace_connection(row, include_tokens=include_tokens) if row else None
        )

    def list_marketplace_connections(
        self,
        scenario_tag: str | None = None,
        only_auto_sync: bool = False,
        include_tokens: bool = False,
    ) -> list[dict[str, Any]]:
        """List active marketplace connections optionally filtered by shop or auto-sync."""
        clauses = ["is_active = 1"]
        params: list[Any] = []
        if scenario_tag:
            clauses.append("scenario_tag = ?")
            params.append(scenario_tag.strip())
        if only_auto_sync:
            clauses.append("auto_sync_enabled = 1")
        where_sql = " AND ".join(clauses)
        with self.get_connection(read_only=False) as conn:
            rows = conn.execute(
                f"SELECT * FROM shop_marketplace_connections WHERE {where_sql} ORDER BY id ASC",
                tuple(params),
            ).fetchall()
        return [self._row_to_marketplace_connection(r, include_tokens=include_tokens) for r in rows]

    def delete_marketplace_connection(self, scenario_tag: str, platform: str) -> bool:
        """Disconnect a marketplace integration and wipe stored encrypted tokens."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT id FROM shop_marketplace_connections "
                "WHERE scenario_tag = ? AND platform = ? AND is_active = 1",
                (scenario_tag.strip(), platform.strip().lower()),
            ).fetchone()
            if not row:
                return False
            conn.execute(
                """
                UPDATE shop_marketplace_connections
                SET is_active = 0, auto_sync_enabled = 0, access_token = '',
                    refresh_token = '', updated_at = ?
                WHERE id = ?
                """,
                (_now_iso(), int(row["id"])),
            )
        return True

    def record_marketplace_sync_result(
        self,
        scenario_tag: str,
        platform: str,
        status: str,
        synced_at: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """Update sync status and cursor timestamp after a marketplace fetch run."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                UPDATE shop_marketplace_connections
                SET last_sync_status = ?,
                    last_synced_at = COALESCE(?, last_synced_at),
                    last_sync_error = ?,
                    updated_at = ?
                WHERE scenario_tag = ? AND platform = ?
                """,
                (
                    status.strip().upper(),
                    synced_at,
                    error_message,
                    now_str,
                    scenario_tag.strip(),
                    platform.strip().lower(),
                ),
            )

    def update_review_reply_external_sync(
        self,
        reply_id: int,
        external_sync_status: str,
        error_message: str | None = None,
    ) -> dict[str, Any] | None:
        """Record the outcome of pushing an approved CSKH reply to Shopee/TikTok."""
        norm = external_sync_status.strip().upper()
        synced_at = _now_iso() if norm == "PUSHED" else None
        with self.get_connection(read_only=False) as conn:
            row = conn.execute("SELECT id FROM review_replies WHERE id = ?", (reply_id,)).fetchone()
            if not row:
                return None
            conn.execute(
                """
                UPDATE review_replies
                SET external_sync_status = ?,
                    external_sync_error = ?,
                    external_synced_at = COALESCE(?, external_synced_at)
                WHERE id = ?
                """,
                (norm, error_message, synced_at, reply_id),
            )
            updated = conn.execute(
                "SELECT * FROM review_replies WHERE id = ?", (reply_id,)
            ).fetchone()
        if not updated:
            return None
        return {
            "id": int(updated["id"]),
            "review_id": str(updated["review_id"]),
            "scenario_tag": str(updated["scenario_tag"]),
            "status": str(updated["status"]),
            "external_sync_status": str(updated["external_sync_status"] or "LOCAL_ONLY"),
            "external_sync_error": updated["external_sync_error"],
            "external_synced_at": (
                str(updated["external_synced_at"]) if updated["external_synced_at"] else None
            ),
        }

    # --- Monthly Usage Metering ---

    def increment_monthly_usage(
        self,
        scenario_tag: str,
        month_key: str,
        *,
        llm_reviews: int = 0,
        rule_reviews: int = 0,
        replies_generated: int = 0,
        gemini_reviews: int = 0,
        ollama_reviews: int = 0,
    ) -> dict[str, Any]:
        """Atomically increment monthly usage counters for a shop."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                INSERT INTO usage_monthly (
                    scenario_tag, month_key, llm_reviews_used,
                    rule_reviews_used, replies_generated, updated_at,
                    gemini_reviews_used, ollama_reviews_used
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (scenario_tag, month_key) DO UPDATE SET
                    llm_reviews_used = (
                        usage_monthly.llm_reviews_used + EXCLUDED.llm_reviews_used
                    ),
                    rule_reviews_used = (
                        usage_monthly.rule_reviews_used + EXCLUDED.rule_reviews_used
                    ),
                    replies_generated = (
                        usage_monthly.replies_generated + EXCLUDED.replies_generated
                    ),
                    gemini_reviews_used = (
                        usage_monthly.gemini_reviews_used + EXCLUDED.gemini_reviews_used
                    ),
                    ollama_reviews_used = (
                        usage_monthly.ollama_reviews_used + EXCLUDED.ollama_reviews_used
                    ),
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    scenario_tag.strip(),
                    month_key.strip(),
                    max(0, int(llm_reviews)),
                    max(0, int(rule_reviews)),
                    max(0, int(replies_generated)),
                    now_str,
                    max(0, int(gemini_reviews)),
                    max(0, int(ollama_reviews)),
                ),
            )
            row = conn.execute(
                "SELECT * FROM usage_monthly WHERE scenario_tag = ? AND month_key = ?",
                (scenario_tag.strip(), month_key.strip()),
            ).fetchone()
        return {
            "scenario_tag": str(row["scenario_tag"]),
            "month_key": str(row["month_key"]),
            "llm_reviews_used": int(row["llm_reviews_used"] or 0),
            "rule_reviews_used": int(row["rule_reviews_used"] or 0),
            "gemini_reviews_used": int(row["gemini_reviews_used"] or 0),
            "ollama_reviews_used": int(row["ollama_reviews_used"] or 0),
            "replies_generated": int(row["replies_generated"] or 0),
            "updated_at": str(row["updated_at"] or ""),
        }

    def get_monthly_usage(self, scenario_tags: Sequence[str], month_key: str) -> dict[str, Any]:
        """Aggregate monthly usage totals across one or more shop scenario_tags."""
        tags = sorted({str(t).strip() for t in scenario_tags if str(t).strip()})
        if not tags:
            return {
                "month_key": month_key,
                "llm_reviews_used": 0,
                "rule_reviews_used": 0,
                "gemini_reviews_used": 0,
                "ollama_reviews_used": 0,
                "replies_generated": 0,
                "shops": {},
            }
        ph = ", ".join("?" for _ in tags)
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                f"SELECT * FROM usage_monthly WHERE month_key = ? AND scenario_tag IN ({ph})",
                (month_key, *tags),
            ).fetchall()
        by_shop: dict[str, dict[str, int]] = {}
        tot_llm = 0
        tot_rule = 0
        tot_rep = 0
        tot_gem = 0
        tot_oll = 0
        for row in rows:
            llm_u = int(row["llm_reviews_used"] or 0)
            rule_u = int(row["rule_reviews_used"] or 0)
            rep_u = int(row["replies_generated"] or 0)
            gem_u = int(row["gemini_reviews_used"] or 0)
            oll_u = int(row["ollama_reviews_used"] or 0)
            tot_llm += llm_u
            tot_rule += rule_u
            tot_rep += rep_u
            tot_gem += gem_u
            tot_oll += oll_u
            by_shop[str(row["scenario_tag"])] = {
                "llm_reviews_used": llm_u,
                "rule_reviews_used": rule_u,
                "gemini_reviews_used": gem_u,
                "ollama_reviews_used": oll_u,
                "replies_generated": rep_u,
            }
        return {
            "month_key": month_key,
            "llm_reviews_used": tot_llm,
            "rule_reviews_used": tot_rule,
            "gemini_reviews_used": tot_gem,
            "ollama_reviews_used": tot_oll,
            "replies_generated": tot_rep,
            "shops": by_shop,
        }

    def list_recent_jobs(
        self,
        limit: int = 50,
        status_filter: str | None = None,
        scenario_tag: str | None = None,
    ) -> list[dict[str, Any]]:
        """List recent background jobs from system_jobs_audit with optional filters."""
        safe_limit = max(1, min(200, limit))
        clauses: list[str] = []
        params: list[Any] = []
        if status_filter and status_filter.strip():
            clauses.append("LOWER(status) = ?")
            params.append(status_filter.strip().lower())
        if scenario_tag and scenario_tag.strip():
            clauses.append("scenario_tag = ?")
            params.append(scenario_tag.strip())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT id, job_type, scenario_tag, status, details, created_at, completed_at "
            f"FROM system_jobs_audit {where_sql} ORDER BY id DESC LIMIT ?"
        )
        params.append(safe_limit)
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            raw_d = r["details"]
            try:
                parsed_d = json.loads(raw_d or "{}") if isinstance(raw_d, str) else (raw_d or {})
            except (TypeError, ValueError):
                parsed_d = {"raw": str(raw_d)}
            out.append(
                {
                    "id": int(r["id"]),
                    "job_type": str(r["job_type"]),
                    "scenario_tag": r["scenario_tag"],
                    "status": str(r["status"]),
                    "details": parsed_d if isinstance(parsed_d, dict) else {},
                    "created_at": str(r["created_at"] or ""),
                    "completed_at": str(r["completed_at"]) if r["completed_at"] else None,
                }
            )
        return out

    def dismiss_failed_job(self, job_id: int, actor: str, note: str = "") -> dict[str, Any] | None:
        """Mark a background job as dismissed by an admin with audit metadata."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT id, job_type, scenario_tag, status, details, created_at, completed_at "
                "FROM system_jobs_audit WHERE id = ?",
                (int(job_id),),
            ).fetchone()
            if not row:
                return None
            raw_d = row["details"]
            try:
                parsed_d = json.loads(raw_d or "{}") if isinstance(raw_d, str) else (raw_d or {})
            except (TypeError, ValueError):
                parsed_d = {}
            if not isinstance(parsed_d, dict):
                parsed_d = {}
            parsed_d["dismissed_by"] = actor
            parsed_d["dismissed_at"] = now_str
            if note.strip():
                parsed_d["dismiss_note"] = note.strip()[:300]
            conn.execute(
                "UPDATE system_jobs_audit "
                "SET status = 'dismissed', details = ?, completed_at = COALESCE(completed_at, ?) "
                "WHERE id = ?",
                (json.dumps(parsed_d, ensure_ascii=False), now_str, int(job_id)),
            )
            updated = conn.execute(
                "SELECT id, job_type, scenario_tag, status, details, created_at, completed_at "
                "FROM system_jobs_audit WHERE id = ?",
                (int(job_id),),
            ).fetchone()
        raw_ud = updated["details"]
        return {
            "id": int(updated["id"]),
            "job_type": str(updated["job_type"]),
            "scenario_tag": updated["scenario_tag"],
            "status": str(updated["status"]),
            "details": json.loads(raw_ud or "{}") if isinstance(raw_ud, str) else (raw_ud or {}),
            "created_at": str(updated["created_at"] or ""),
            "completed_at": str(updated["completed_at"]) if updated["completed_at"] else None,
        }

    def get_admin_platform_snapshot(self, month_key: str) -> dict[str, Any]:
        """Aggregate platform-wide technical metrics for the System Admin Portal."""
        shops = self.list_pilot_shops(allowed_slugs=None, include_inactive=True)
        users = self.list_users()
        usage = self.get_monthly_usage([s["slug"] for s in shops], month_key)

        users_by_role = {"admin": 0, "owner": 0, "cskh": 0}
        active_users = 0
        assigned_per_shop: dict[str, int] = defaultdict(int)
        for u in users:
            r = str(u.get("role") or "owner").lower()
            if r in users_by_role:
                users_by_role[r] += 1
            if u.get("is_active"):
                active_users += 1
            if r != "admin":
                for slug in u.get("allowed_shops") or []:
                    if slug and slug != "*":
                        assigned_per_shop[str(slug)] += 1

        review_counts: dict[str, int] = {}
        connectors_by_shop: dict[str, list[dict[str, Any]]] = defaultdict(list)
        failed_pushes_by_shop: dict[str, int] = {}
        failed_jobs = 0
        running_jobs = 0
        total_jobs = 0
        total_reviews = 0

        with self.get_connection(read_only=False) as conn:
            for row in conn.execute(
                "SELECT scenario_tag, COUNT(*) AS cnt FROM reviews GROUP BY scenario_tag"
            ).fetchall():
                cnt = int(row["cnt"] or 0)
                review_counts[str(row["scenario_tag"])] = cnt
                total_reviews += cnt

            for row in conn.execute(
                "SELECT scenario_tag, platform, auto_sync_enabled, last_synced_at "
                "FROM shop_marketplace_connections WHERE is_active = 1 ORDER BY id ASC"
            ).fetchall():
                connectors_by_shop[str(row["scenario_tag"])].append(
                    {
                        "platform": str(row["platform"]),
                        "auto_sync_enabled": bool(row["auto_sync_enabled"]),
                        "last_synced_at": row["last_synced_at"],
                    }
                )

            try:
                for row in conn.execute(
                    "SELECT scenario_tag, COUNT(*) AS cnt FROM review_replies "
                    "WHERE external_sync_status = 'FAILED' GROUP BY scenario_tag"
                ).fetchall():
                    failed_pushes_by_shop[str(row["scenario_tag"])] = int(row["cnt"] or 0)
            except Exception:
                failed_pushes_by_shop = {}

            for row in conn.execute(
                "SELECT LOWER(status) AS st, COUNT(*) AS cnt FROM system_jobs_audit "
                "GROUP BY LOWER(status)"
            ).fetchall():
                cnt = int(row["cnt"] or 0)
                total_jobs += cnt
                st = str(row["st"] or "")
                if st == "failed":
                    failed_jobs += cnt
                elif st == "running":
                    running_jobs += cnt

        usage_by_shop = usage.get("shops") or {}
        empty_usage = {
            "llm_reviews_used": 0,
            "rule_reviews_used": 0,
            "gemini_reviews_used": 0,
            "ollama_reviews_used": 0,
            "replies_generated": 0,
        }
        tenants: list[dict[str, Any]] = []
        active_shops = 0
        total_failed_reply_pushes = 0
        for s in shops:
            slug = str(s["slug"])
            if s.get("is_active"):
                active_shops += 1
            f_push = failed_pushes_by_shop.get(slug, 0)
            total_failed_reply_pushes += f_push
            tenants.append(
                {
                    "slug": slug,
                    "name": str(s["name"]),
                    "industry": str(s.get("industry") or "raincoat"),
                    "platforms": list(s.get("platforms") or []),
                    "is_active": bool(s.get("is_active", True)),
                    "locked_reason": s.get("locked_reason"),
                    "created_at": str(s.get("created_at") or ""),
                    "review_count": review_counts.get(slug, 0),
                    "assigned_users_count": assigned_per_shop.get(slug, 0),
                    "connectors": connectors_by_shop.get(slug, []),
                    "failed_reply_pushes": f_push,
                    "monthly_usage": usage_by_shop.get(slug, empty_usage),
                }
            )

        return {
            "month_key": month_key,
            "users_summary": {
                "total": len(users),
                "active": active_users,
                "inactive": len(users) - active_users,
                "by_role": users_by_role,
            },
            "shops_summary": {
                "total": len(shops),
                "active": active_shops,
                "inactive": len(shops) - active_shops,
            },
            "jobs_summary": {
                "total": total_jobs,
                "failed": failed_jobs,
                "running": running_jobs,
                "failed_reply_pushes": total_failed_reply_pushes,
            },
            "total_reviews": total_reviews,
            "monthly_usage_totals": {
                "llm_reviews_used": usage.get("llm_reviews_used", 0),
                "rule_reviews_used": usage.get("rule_reviews_used", 0),
                "gemini_reviews_used": usage.get("gemini_reviews_used", 0),
                "ollama_reviews_used": usage.get("ollama_reviews_used", 0),
                "replies_generated": usage.get("replies_generated", 0),
            },
            "tenants": tenants,
        }

    def get_cskh_staff_performance(self, scenario_tags: Sequence[str]) -> list[dict[str, Any]]:
        """Aggregate CSKH reply throughput, G1-G6 pass rate, and marketplace errors by staff."""
        tags = sorted({str(t).strip() for t in scenario_tags if str(t).strip()})
        if not tags:
            return []
        ph = ", ".join("?" for _ in tags)
        sql = (
            "SELECT "
            "COALESCE(NULLIF(TRIM(created_by), ''), 'unknown') AS staff_id, "
            "COUNT(*) AS replies_total, "
            "SUM(CASE WHEN UPPER(status) = 'SENT' THEN 1 ELSE 0 END) AS replies_sent, "
            "SUM(CASE WHEN UPPER(status) = 'PENDING_APPROVAL' THEN 1 ELSE 0 END) "
            "AS pending_approval_count, "
            "SUM(CASE WHEN guardrail_passed = 1 THEN 1 ELSE 0 END) AS guardrail_passed_count, "
            "SUM(CASE WHEN UPPER(COALESCE(external_sync_status, '')) = 'FAILED' THEN 1 ELSE 0 END) "
            "AS push_failed_count "
            f"FROM review_replies WHERE scenario_tag IN ({ph}) "
            "GROUP BY COALESCE(NULLIF(TRIM(created_by), ''), 'unknown') "
            "ORDER BY replies_sent DESC, replies_total DESC"
        )
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(sql, tuple(tags)).fetchall()

        user_map = {str(u["email"]).lower(): u for u in self.list_users()}
        out: list[dict[str, Any]] = []
        for r in rows:
            staff_id = str(r["staff_id"])
            total = int(r["replies_total"] or 0)
            passed = int(r["guardrail_passed_count"] or 0)
            u_info = user_map.get(staff_id.lower())
            out.append(
                {
                    "staff_email": staff_id,
                    "full_name": str(u_info["full_name"]) if u_info else staff_id,
                    "role": str(u_info["role"]) if u_info else "cskh",
                    "replies_total": total,
                    "replies_sent": int(r["replies_sent"] or 0),
                    "pending_approval_count": int(r["pending_approval_count"] or 0),
                    "guardrail_pass_rate_pct": round((passed / total) * 100.0, 1) if total else 0.0,
                    "push_failed_count": int(r["push_failed_count"] or 0),
                }
            )
        return out

    # --- Owner -> CSKH Review Assignments & Two-Way Notifications ---

    @staticmethod
    def _row_to_assignment(
        row: Any,
        available_cskh_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        uid_raw = row["assigned_to_user_id"]
        uid = int(uid_raw) if uid_raw is not None else None
        unavailable = bool(
            uid is not None and available_cskh_ids is not None and uid not in available_cskh_ids
        )
        return {
            "id": int(row["id"]),
            "review_id": str(row["review_id"]),
            "scenario_tag": str(row["scenario_tag"]),
            "assigned_to_user_id": uid,
            "assigned_to_email": str(row["assigned_to_email"] or ""),
            "assigned_to_name": str(row["assigned_to_name"] or ""),
            "assigned_by_email": str(row["assigned_by_email"] or ""),
            "owner_note": str(row["owner_note"] or ""),
            "priority": str(row["priority"] or "NORMAL").upper(),
            "require_owner_approval": bool(row["require_owner_approval"]),
            "status": str(row["status"] or "OPEN").upper(),
            "owner_feedback": str(row["owner_feedback"] or ""),
            "internal_note": str(row["internal_note"] or ""),
            "resolution_outcome": str(row["resolution_outcome"] or ""),
            "assigned_at": row["assigned_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
            "assignee_unavailable": unavailable,
        }

    def _active_cskh_ids_for_shop(self, scenario_tag: str) -> set[int]:
        """Return user IDs of active CSKH accounts authorized for a shop."""
        allowed_ids: set[int] = set()
        for u in self.list_users():
            if not u.get("is_active"):
                continue
            if str(u.get("role") or "").lower() != "cskh":
                continue
            shops = [str(s) for s in (u.get("allowed_shops") or [])]
            if "*" in shops or scenario_tag in shops:
                allowed_ids.add(int(u["id"]))
        return allowed_ids

    def list_shop_owner_ids(self, scenario_tag: str) -> list[int]:
        """Return active Owner user IDs authorized for a given shop."""
        owner_ids: list[int] = []
        for u in self.list_users():
            if not u.get("is_active"):
                continue
            if str(u.get("role") or "").lower() != "owner":
                continue
            shops = [str(s) for s in (u.get("allowed_shops") or [])]
            if "*" in shops or scenario_tag in shops:
                owner_ids.append(int(u["id"]))
        return owner_ids

    def get_review_assignment(self, review_id: str, scenario_tag: str) -> dict[str, Any] | None:
        """Fetch assignment/case record for a single review if it exists."""
        with self.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT * FROM review_assignments WHERE review_id = ? AND scenario_tag = ?",
                (review_id, scenario_tag),
            ).fetchone()
        if not row:
            return None
        active_ids = self._active_cskh_ids_for_shop(scenario_tag)
        return self._row_to_assignment(row, available_cskh_ids=active_ids)

    def list_review_assignments_map(
        self,
        scenario_tag: str,
        review_ids: Sequence[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Return a mapping of review_id -> assignment dict for a shop."""
        active_ids = self._active_cskh_ids_for_shop(scenario_tag)
        with self.get_connection(read_only=True) as conn:
            if review_ids is not None:
                clean_ids = [str(r) for r in review_ids if str(r)]
                if not clean_ids:
                    return {}
                ph = ", ".join("?" for _ in clean_ids)
                rows = conn.execute(
                    f"SELECT * FROM review_assignments "
                    f"WHERE scenario_tag = ? AND review_id IN ({ph})",
                    (scenario_tag, *clean_ids),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM review_assignments WHERE scenario_tag = ?",
                    (scenario_tag,),
                ).fetchall()
        return {
            str(r["review_id"]): self._row_to_assignment(r, available_cskh_ids=active_ids)
            for r in rows
        }

    def upsert_review_assignment(
        self,
        review_id: str,
        scenario_tag: str,
        assigned_to_user_id: int,
        assigned_to_email: str,
        assigned_to_name: str,
        assigned_by_email: str,
        owner_note: str = "",
        priority: str = "NORMAL",
        require_owner_approval: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Assign or reassign a review to a CSKH user; returns (new_record, prev_record)."""
        prev = self.get_review_assignment(review_id, scenario_tag)
        now_str = _now_iso()
        norm_prio = priority.strip().upper()
        if norm_prio not in {"NORMAL", "URGENT"}:
            norm_prio = "NORMAL"
        req_app = 1 if require_owner_approval else 0

        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                INSERT INTO review_assignments (
                    review_id, scenario_tag, assigned_to_user_id, assigned_to_email,
                    assigned_to_name, assigned_by_email, owner_note, priority,
                    require_owner_approval, status, owner_feedback, internal_note,
                    resolution_outcome, assigned_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', '', '', '', ?, ?, NULL)
                ON CONFLICT (review_id, scenario_tag) DO UPDATE SET
                    assigned_to_user_id = EXCLUDED.assigned_to_user_id,
                    assigned_to_email = EXCLUDED.assigned_to_email,
                    assigned_to_name = EXCLUDED.assigned_to_name,
                    assigned_by_email = EXCLUDED.assigned_by_email,
                    owner_note = EXCLUDED.owner_note,
                    priority = EXCLUDED.priority,
                    require_owner_approval = EXCLUDED.require_owner_approval,
                    status = 'OPEN',
                    owner_feedback = '',
                    assigned_at = EXCLUDED.assigned_at,
                    updated_at = EXCLUDED.updated_at,
                    completed_at = NULL
                """,
                (
                    review_id,
                    scenario_tag,
                    int(assigned_to_user_id),
                    assigned_to_email.strip().lower(),
                    assigned_to_name.strip(),
                    assigned_by_email.strip().lower(),
                    owner_note.strip(),
                    norm_prio,
                    req_app,
                    now_str,
                    now_str,
                ),
            )
            row = conn.execute(
                "SELECT * FROM review_assignments WHERE review_id = ? AND scenario_tag = ?",
                (review_id, scenario_tag),
            ).fetchone()
        active_ids = self._active_cskh_ids_for_shop(scenario_tag)
        return self._row_to_assignment(row, available_cskh_ids=active_ids), prev

    def update_review_assignment_case(
        self,
        review_id: str,
        scenario_tag: str,
        status: str | None = None,
        owner_feedback: str | None = None,
        internal_note: str | None = None,
        resolution_outcome: str | None = None,
    ) -> dict[str, Any] | None:
        """Update case tracking fields or status; inserts a lightweight case row if needed."""
        now_str = _now_iso()
        existing = self.get_review_assignment(review_id, scenario_tag)
        if not existing:
            if internal_note is None and resolution_outcome is None and status is None:
                return None
            init_status = (status or "IN_PROGRESS").strip().upper()
            comp_at = now_str if init_status == "DONE" else None
            with self.get_connection(read_only=False) as conn:
                conn.execute(
                    """
                    INSERT INTO review_assignments (
                        review_id, scenario_tag, assigned_to_user_id, assigned_to_email,
                        assigned_to_name, assigned_by_email, owner_note, priority,
                        require_owner_approval, status, owner_feedback, internal_note,
                        resolution_outcome, assigned_at, updated_at, completed_at
                    ) VALUES (?, ?, NULL, '', '', '', '', 'NORMAL', 0, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        review_id,
                        scenario_tag,
                        init_status,
                        (owner_feedback or "").strip(),
                        (internal_note or "").strip(),
                        (resolution_outcome or "").strip(),
                        now_str,
                        comp_at,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM review_assignments WHERE review_id = ? AND scenario_tag = ?",
                    (review_id, scenario_tag),
                ).fetchone()
            return self._row_to_assignment(row)

        next_status = status.strip().upper() if status is not None else existing["status"]
        next_feedback = (
            owner_feedback.strip() if owner_feedback is not None else existing["owner_feedback"]
        )
        next_note = (
            internal_note.strip() if internal_note is not None else existing["internal_note"]
        )
        next_outcome = (
            resolution_outcome.strip()
            if resolution_outcome is not None
            else existing["resolution_outcome"]
        )
        comp_at = (
            now_str
            if next_status == "DONE"
            else (None if status is not None else existing["completed_at"])
        )
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                """
                UPDATE review_assignments
                SET status = ?,
                    owner_feedback = ?,
                    internal_note = ?,
                    resolution_outcome = ?,
                    updated_at = ?,
                    completed_at = ?
                WHERE review_id = ? AND scenario_tag = ?
                """,
                (
                    next_status,
                    next_feedback,
                    next_note,
                    next_outcome,
                    now_str,
                    comp_at,
                    review_id,
                    scenario_tag,
                ),
            )
            row = conn.execute(
                "SELECT * FROM review_assignments WHERE review_id = ? AND scenario_tag = ?",
                (review_id, scenario_tag),
            ).fetchone()
        active_ids = self._active_cskh_ids_for_shop(scenario_tag)
        return self._row_to_assignment(row, available_cskh_ids=active_ids) if row else None

    def get_cskh_workload_for_shop(self, scenario_tag: str) -> list[dict[str, Any]]:
        """List active CSKH staff for a shop along with their current open case count."""
        staff: list[dict[str, Any]] = []
        for u in self.list_users():
            if not u.get("is_active"):
                continue
            if str(u.get("role") or "").lower() != "cskh":
                continue
            shops = [str(s) for s in (u.get("allowed_shops") or [])]
            if "*" in shops or scenario_tag in shops:
                staff.append(u)

        if not staff:
            return []

        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT assigned_to_user_id,
                       SUM(
                           CASE WHEN scenario_tag = ?
                                AND status IN ('OPEN', 'IN_PROGRESS', 'NEEDS_REVISION')
                           THEN 1 ELSE 0 END
                       ) AS shop_open_count,
                       SUM(
                           CASE WHEN status IN ('OPEN', 'IN_PROGRESS', 'NEEDS_REVISION')
                           THEN 1 ELSE 0 END
                       ) AS total_open_count,
                       SUM(
                           CASE WHEN scenario_tag = ? AND status = 'DONE'
                           THEN 1 ELSE 0 END
                       ) AS shop_done_count
                FROM review_assignments
                WHERE assigned_to_user_id IS NOT NULL
                GROUP BY assigned_to_user_id
                """,
                (scenario_tag, scenario_tag),
            ).fetchall()

        counts_by_uid = {
            int(r["assigned_to_user_id"]): {
                "open_count": int(r["shop_open_count"] or 0),
                "total_open_count": int(r["total_open_count"] or 0),
                "done_count": int(r["shop_done_count"] or 0),
            }
            for r in rows
            if r["assigned_to_user_id"] is not None
        }
        out = []
        for u in staff:
            uid = int(u["id"])
            c = counts_by_uid.get(uid, {"open_count": 0, "total_open_count": 0, "done_count": 0})
            out.append(
                {
                    "user_id": uid,
                    "email": str(u["email"]),
                    "full_name": str(u["full_name"]),
                    "open_count": c["open_count"],
                    "total_open_count": c["total_open_count"],
                    "done_count": c["done_count"],
                }
            )
        out.sort(key=lambda item: (item["open_count"], item["full_name"].lower()))
        return out

    def create_notification(
        self,
        recipient_user_id: int,
        scenario_tag: str,
        review_id: str,
        event_type: str,
        title: str,
        body: str = "",
    ) -> int:
        """Persist an in-app notification for an Owner or CSKH user."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO notifications (
                    recipient_user_id, scenario_tag, review_id,
                    event_type, title, body, is_read, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                RETURNING id
                """,
                (
                    int(recipient_user_id),
                    scenario_tag.strip(),
                    review_id.strip(),
                    event_type.strip().upper(),
                    title.strip(),
                    body.strip(),
                    now_str,
                ),
            )
            row = cur.fetchone()
            return int(row["id"] if isinstance(row, dict) else row[0])

    def list_notifications(
        self,
        recipient_user_id: int,
        limit: int = 30,
        unread_only: bool = False,
    ) -> dict[str, Any]:
        """List recent notifications and unread count for a user."""
        safe_limit = max(1, min(100, int(limit)))
        where_extra = " AND is_read = 0" if unread_only else ""
        with self.get_connection(read_only=False) as conn:
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM notifications "
                "WHERE recipient_user_id = ? AND is_read = 0",
                (int(recipient_user_id),),
            ).fetchone()
            unread_count = int(cnt_row["cnt"] or 0) if cnt_row else 0
            rows = conn.execute(
                f"SELECT * FROM notifications "
                f"WHERE recipient_user_id = ?{where_extra} "
                f"ORDER BY id DESC LIMIT ?",
                (int(recipient_user_id), safe_limit),
            ).fetchall()
        return {
            "unread_count": unread_count,
            "notifications": [
                {
                    "id": int(r["id"]),
                    "recipient_user_id": int(r["recipient_user_id"]),
                    "scenario_tag": str(r["scenario_tag"] or ""),
                    "review_id": str(r["review_id"] or ""),
                    "event_type": str(r["event_type"] or ""),
                    "title": str(r["title"] or ""),
                    "body": str(r["body"] or ""),
                    "is_read": bool(r["is_read"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ],
        }

    def mark_notifications_read(
        self,
        recipient_user_id: int,
        notification_id: int | None = None,
    ) -> int:
        """Mark one or all notifications as read for the user."""
        with self.get_connection(read_only=False) as conn:
            if notification_id is not None:
                cur = conn.execute(
                    "UPDATE notifications SET is_read = 1 "
                    "WHERE id = ? AND recipient_user_id = ? AND is_read = 0",
                    (int(notification_id), int(recipient_user_id)),
                )
            else:
                cur = conn.execute(
                    "UPDATE notifications SET is_read = 1 "
                    "WHERE recipient_user_id = ? AND is_read = 0",
                    (int(recipient_user_id),),
                )
            return int(cur.rowcount or 0)

    # --- Marketing Assets (Stage 3) ---

    @staticmethod
    def _row_to_marketing_asset(row: Any) -> dict[str, Any]:
        raw_ev = row["evidence_ids"]
        ev_list = json.loads(raw_ev or "[]") if isinstance(raw_ev, str) else list(raw_ev or [])
        return {
            "id": int(row["id"]),
            "action_id": int(row["action_id"]),
            "scenario_tag": str(row["scenario_tag"]),
            "asset_type": str(row["asset_type"]),
            "channel": str(row["channel"] or "facebook"),
            "title": str(row["title"]),
            "content": str(row["content"]),
            "evidence_ids": [str(x) for x in ev_list],
            "mode_used": str(row["mode_used"] or "template"),
            "status": str(row["status"] or "DRAFT"),
            "created_by": str(row["created_by"] or "system"),
            "created_at": str(row["created_at"] or ""),
        }

    def save_marketing_assets(
        self,
        action_id: int,
        scenario_tag: str,
        assets: list[dict[str, Any]],
        created_by: str = "system",
    ) -> list[dict[str, Any]]:
        """Persist generated marketing assets for an action and return stored rows."""
        now_str = _now_iso()
        saved: list[dict[str, Any]] = []
        with self.get_connection(read_only=False) as conn:
            for item in assets:
                cur = conn.execute(
                    """
                    INSERT INTO marketing_assets (
                        action_id, scenario_tag, asset_type, channel, title,
                        content, evidence_ids, mode_used, status, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING *
                    """,
                    (
                        int(action_id),
                        scenario_tag.strip(),
                        str(item.get("asset_type") or "social_post"),
                        normalize_channel(item.get("channel"), default="facebook"),
                        str(item.get("title") or "").strip(),
                        str(item.get("content") or "").strip(),
                        json.dumps(list(item.get("evidence_ids") or []), ensure_ascii=False),
                        str(item.get("mode_used") or "template"),
                        str(item.get("status") or "DRAFT").upper(),
                        created_by.strip() or "system",
                        now_str,
                    ),
                )
                row = cur.fetchone()
                if row is not None:
                    saved.append(self._row_to_marketing_asset(row))
        return saved

    def list_marketing_assets(
        self,
        scenario_tag: str,
        action_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """List saved marketing assets for a shop, optionally filtered by action_id."""
        with self.get_connection(read_only=True) as conn:
            if action_id is not None:
                rows = conn.execute(
                    "SELECT * FROM marketing_assets "
                    "WHERE scenario_tag = ? AND action_id = ? ORDER BY id DESC",
                    (scenario_tag.strip(), int(action_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM marketing_assets WHERE scenario_tag = ? ORDER BY id DESC",
                    (scenario_tag.strip(),),
                ).fetchall()
        return [self._row_to_marketing_asset(r) for r in rows]

    def update_marketing_asset(
        self,
        asset_id: int,
        scenario_tag: str,
        *,
        status: str | None = None,
        content: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any] | None:
        """Update status, title, or content of a saved marketing asset."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM marketing_assets WHERE id = ? AND scenario_tag = ?",
                (int(asset_id), scenario_tag.strip()),
            ).fetchone()
            if not row:
                return None
            new_status = str(status or row["status"]).strip().upper()
            new_title = str(title if title is not None else row["title"]).strip()
            new_content = str(content if content is not None else row["content"]).strip()
            conn.execute(
                "UPDATE marketing_assets SET status = ?, title = ?, content = ? "
                "WHERE id = ? AND scenario_tag = ?",
                (new_status, new_title, new_content, int(asset_id), scenario_tag.strip()),
            )
            updated = conn.execute(
                "SELECT * FROM marketing_assets WHERE id = ? AND scenario_tag = ?",
                (int(asset_id), scenario_tag.strip()),
            ).fetchone()
        return self._row_to_marketing_asset(updated) if updated else None


# CreBy: MenBoyBMN
