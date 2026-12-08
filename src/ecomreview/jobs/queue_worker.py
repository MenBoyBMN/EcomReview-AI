"""Durable background job execution via Redis + RQ with local fallback."""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import BackgroundTasks

from ecomreview.agent.graph_runner import EcomReviewGraphRunner
from ecomreview.agent.insight_engine import InsightEngine
from ecomreview.agent.reply_assistant import auto_reply_eligible_five_star_reviews
from ecomreview.agent.tools_aggregator import detect_trend_alerts
from ecomreview.alerts.notifier import dispatch_alert, notify_critical_reviews, notify_trend_alerts
from ecomreview.connectors.factory import ensure_fresh_connector
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import analyze_unparsed_reviews, ingest_review_batch

logger = logging.getLogger(__name__)

QUEUE_CRITICAL = "ecomreview_critical"
QUEUE_DEFAULT = "ecomreview_default"
QUEUE_LOW = "ecomreview_low"
PRIORITY_QUEUES: tuple[str, ...] = (QUEUE_CRITICAL, QUEUE_DEFAULT, QUEUE_LOW)
DEFAULT_QUEUE_NAME = QUEUE_DEFAULT
DLQ_REDIS_KEY = "ecomreview:dlq"
_REDIS_RETRY_COOLDOWN_SEC = 30.0
_REDIS_DOWN_UNTIL: dict[str, float] = {}


def resolve_queue_name(priority: str = "default") -> str:
    """Map logical priority ('critical'|'high'|'default'|'low') to an RQ queue name."""
    norm = (priority or "default").strip().lower()
    if norm in {"critical", "high"}:
        return QUEUE_CRITICAL
    if norm == "low":
        return QUEUE_LOW
    return QUEUE_DEFAULT


def _get_redis_client():
    redis_url = os.getenv("REDIS_URL", "").strip()
    if not redis_url or os.getenv("ECOMREVIEW_QUEUE_DISABLE", "false").lower() == "true":
        return None
    now = time.monotonic()
    if _REDIS_DOWN_UNTIL.get(redis_url, 0.0) > now:
        return None
    try:
        import redis

        conn = redis.Redis.from_url(redis_url, socket_connect_timeout=0.5, socket_timeout=0.5)
        conn.ping()
        _REDIS_DOWN_UNTIL.pop(redis_url, None)
        return conn
    except Exception as exc:
        _REDIS_DOWN_UNTIL[redis_url] = time.monotonic() + _REDIS_RETRY_COOLDOWN_SEC
        logger.warning("Redis/RQ unavailable (%s); falling back to FastAPI BackgroundTasks.", exc)
        return None


def _get_rq_queue(queue_name: str = DEFAULT_QUEUE_NAME):
    """Return an RQ Queue connected to REDIS_URL if configured and reachable."""
    conn = _get_redis_client()
    if conn is None:
        return None
    try:
        from rq import Queue

        return Queue(queue_name, connection=conn, default_timeout=900)
    except Exception as exc:
        logger.warning("RQ Queue init failed (%s); falling back to FastAPI BackgroundTasks.", exc)
        return None


def record_dlq_failure(
    job: Any,
    connection: Any,
    exc_type: Any,
    exc_value: Any,
    traceback_obj: Any,
) -> None:
    """RQ failure callback persisting terminal job failures to Redis Dead-Letter Queue."""
    try:
        kwargs = getattr(job, "kwargs", {}) or {}
        entry = {
            "rq_job_id": str(getattr(job, "id", "")),
            "func": str(getattr(job, "func_name", "")),
            "queue": str(getattr(job, "origin", DEFAULT_QUEUE_NAME)),
            "scenario_tag": kwargs.get("scenario_tag"),
            "job_id": kwargs.get("job_id"),
            "error_type": getattr(exc_type, "__name__", str(exc_type)),
            "error": str(exc_value)[:500],
            "failed_at": datetime.now(timezone.utc).isoformat(),
        }
        if connection is not None:
            connection.lpush(DLQ_REDIS_KEY, json.dumps(entry, ensure_ascii=False))
            connection.ltrim(DLQ_REDIS_KEY, 0, 499)
    except Exception as exc:
        logger.debug("DLQ callback failed: %s", exc)


def list_dlq_entries(db: DatabaseManager, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent failed jobs from Redis DLQ combined with failed system_jobs_audit rows."""
    safe_limit = max(1, min(200, limit))
    entries: list[dict[str, Any]] = []
    seen_job_ids: set[int] = set()

    conn = _get_redis_client()
    if conn is not None:
        try:
            raw_items = conn.lrange(DLQ_REDIS_KEY, 0, safe_limit - 1)
            for raw in raw_items:
                txt = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                parsed = json.loads(txt)
                parsed["source"] = "redis_dlq"
                entries.append(parsed)
                if parsed.get("job_id") is not None:
                    seen_job_ids.add(int(parsed["job_id"]))
        except Exception as exc:
            logger.debug("Failed reading Redis DLQ: %s", exc)

    with db.get_connection(read_only=True) as db_conn:
        rows = db_conn.execute(
            """
            SELECT id, job_type, scenario_tag, status, details, created_at, completed_at
            FROM system_jobs_audit
            WHERE LOWER(status) = 'failed'
            ORDER BY id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    for r in rows:
        jid = int(r["id"])
        if jid in seen_job_ids:
            continue
        raw_d = r["details"]
        details = json.loads(raw_d or "{}") if isinstance(raw_d, str) else (raw_d or {})
        entries.append(
            {
                "source": "jobs_audit",
                "job_id": jid,
                "job_type": str(r["job_type"]),
                "scenario_tag": r["scenario_tag"],
                "error": details.get("error", ""),
                "failed_at": str(r["completed_at"] or r["created_at"] or ""),
            }
        )
    return entries[:safe_limit]


def task_ingest_review_batch(
    job_id: int,
    scenario_tag: str,
    reviews: list[dict[str, Any]],
    analyzer_method: str,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Worker task: ingest, sanitize, analyze a review batch and dispatch critical alerts."""
    db = DatabaseManager(database_url=database_url)
    total = len(reviews)

    def _on_progress(processed: int, total_items: int) -> None:
        if processed == total_items or processed % 10 == 0:
            db.update_job_progress(
                job_id,
                {
                    "scenario_tag": scenario_tag,
                    "analyzer_method": analyzer_method,
                    "processed_count": processed,
                    "total_count": total_items,
                },
            )

    try:
        ingest_res = ingest_review_batch(
            db=db,
            reviews=reviews,
            scenario_tag=scenario_tag,
            analyzer_method=analyzer_method,
            progress_callback=_on_progress,
        )
        try:
            dispatches = notify_critical_reviews(db=db, scenario_tag=scenario_tag, reviews=reviews)
        except Exception as alert_exc:
            logger.warning(
                "Critical alert dispatch skipped/failed for %s: %s", scenario_tag, alert_exc
            )
            dispatches = []
        alerts_sent = len([d for d in dispatches if d.get("status") == "SENT"])
        auto_plan_res: dict[str, Any] = {"triggered": False}
        if alerts_sent > 0 or total >= 5:
            try:
                auto_plan_res = maybe_trigger_auto_plan(
                    db=db,
                    scenario_tag=scenario_tag,
                    trigger_reason="ingest_batch",
                    min_n=3,
                )
            except Exception as ap_exc:
                logger.warning(
                    "Auto-plan trigger failed after ingest for %s: %s", scenario_tag, ap_exc
                )
        details = {
            **ingest_res,
            "processed_count": ingest_res["inserted_count"],
            "total_count": total,
            "alerts_dispatched": alerts_sent,
            "auto_plan_triggered": bool(auto_plan_res.get("triggered")),
        }
        db.log_job_complete(job_id, status="completed", details=details)
        return details
    except Exception as exc:
        logger.exception("Ingest job %d failed: %s", job_id, exc)
        db.log_job_complete(
            job_id,
            status="failed",
            details={"scenario_tag": scenario_tag, "error": str(exc)},
        )
        raise


def task_run_analysis(
    job_id: int,
    scenario_tag: str,
    analyzer_method: str,
    min_n: int,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Worker task: run ABSA on unparsed reviews, generate insights, and push Z-test alerts."""
    db = DatabaseManager(database_url=database_url)
    try:

        def _on_progress(processed: int, total_items: int) -> None:
            if processed == total_items or processed % 10 == 0:
                db.update_job_progress(
                    job_id,
                    {
                        "scenario_tag": scenario_tag,
                        "processed_count": processed,
                        "total_count": total_items,
                    },
                )

        analysis_res = analyze_unparsed_reviews(
            db=db,
            scenario_tag=scenario_tag,
            analyzer_method=analyzer_method,
            progress_callback=_on_progress,
        )
        engine = InsightEngine(db=db)
        insights = engine.generate_insights(scenario_tag=scenario_tag, min_n=min_n, persist=True)
        alerts = detect_trend_alerts(scenario_tag=scenario_tag, min_n=min_n, db=db)
        try:
            dispatches = notify_trend_alerts(db=db, scenario_tag=scenario_tag, alerts=alerts)
        except Exception as alert_exc:
            logger.warning(
                "Trend alert dispatch skipped/failed for %s: %s", scenario_tag, alert_exc
            )
            dispatches = []

        auto_plan_res: dict[str, Any] = {"triggered": False}
        if alerts:
            try:
                auto_plan_res = maybe_trigger_auto_plan(
                    db=db,
                    scenario_tag=scenario_tag,
                    trigger_reason="ztest_spike",
                    min_n=min_n,
                )
            except Exception as ap_exc:
                logger.warning(
                    "Auto-plan trigger failed on analysis for %s: %s", scenario_tag, ap_exc
                )

        details = {
            "scenario_tag": scenario_tag,
            "analyzer_method": analysis_res["analyzer_method"],
            "fallback_triggered": analysis_res["fallback_triggered"],
            "analyzer_breakdown": analysis_res["analyzer_breakdown"],
            "switch_reasons": analysis_res["switch_reasons"],
            "unparsed_count": analysis_res["unparsed_count"],
            "insights_generated": len(insights),
            "alerts_detected": len(alerts),
            "alerts_dispatched": len([d for d in dispatches if d.get("status") == "SENT"]),
            "auto_plan_triggered": bool(auto_plan_res.get("triggered")),
        }
        db.log_job_complete(job_id, status="completed", details=details)
        return details
    except Exception as exc:
        logger.exception("Analysis job %d failed: %s", job_id, exc)
        db.log_job_complete(
            job_id,
            status="failed",
            details={"scenario_tag": scenario_tag, "error": str(exc)},
        )
        raise


def enqueue_background_job(
    func: Callable[..., Any],
    background_tasks: BackgroundTasks | None,
    *,
    priority: str = "default",
    max_retries: int = 3,
    **kwargs: Any,
) -> str:
    """Enqueue a task to a priority Redis/RQ queue when available, else local fallback."""
    queue_name = resolve_queue_name(priority)
    q = _get_rq_queue(queue_name=queue_name)
    if q is not None:
        from rq import Callback, Retry

        rq_job = q.enqueue(
            func,
            kwargs=kwargs,
            retry=Retry(max=max_retries, interval=[10, 30, 60]),
            on_failure=Callback(record_dlq_failure),
        )
        return f"rq:{queue_name}:{rq_job.id}"

    if background_tasks is not None:
        background_tasks.add_task(func, **kwargs)
        return "background_tasks"

    func(**kwargs)
    return "inline"


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def task_sync_marketplace_reviews(
    job_id: int,
    scenario_tag: str,
    platform: str,
    analyzer_method: str = "auto",
    limit: int = 100,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Worker task: pull new reviews from connected Shopee/TikTok shop, analyze & alert."""
    db = DatabaseManager(database_url=database_url)
    clean_plat = platform.strip().lower()
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        conn = db.get_marketplace_connection(scenario_tag, clean_plat, include_tokens=True)
        if not conn:
            raise RuntimeError(
                f"Không tìm thấy kết nối {clean_plat} đang hoạt động cho shop '{scenario_tag}'."
            )

        connector = ensure_fresh_connector(db, conn)
        since_dt = _parse_iso_dt(conn.get("last_synced_at"))
        fetched = connector.fetch_reviews(since=since_dt, limit=limit)

        inserted_count = 0
        alerts_sent = 0
        auto_replied_count = 0
        if fetched:
            ingest_res = ingest_review_batch(
                db=db,
                reviews=fetched,
                scenario_tag=scenario_tag,
                analyzer_method=analyzer_method,
            )
            inserted_count = int(ingest_res.get("inserted_count", 0))
            try:
                dispatches = notify_critical_reviews(
                    db=db, scenario_tag=scenario_tag, reviews=fetched
                )
            except Exception as alert_exc:
                logger.warning(
                    "Critical alert dispatch skipped/failed for %s: %s", scenario_tag, alert_exc
                )
                dispatches = []
            alerts_sent = len([d for d in dispatches if d.get("status") == "SENT"])

            shop_info = db.get_pilot_shop(scenario_tag, include_secret=False)
            if shop_info and (shop_info.get("alert_config") or {}).get("auto_reply_5star_enabled"):
                fetched_ids = [str(item.get("review_id") or "") for item in fetched]
                auto_res = auto_reply_eligible_five_star_reviews(
                    db=db,
                    scenario_tag=scenario_tag,
                    review_ids=fetched_ids,
                )
                auto_replied_count = int(auto_res.get("replied_count", 0))
                for rid_reply in auto_res.get("created_reply_ids") or []:
                    db.update_review_reply_external_sync(int(rid_reply), "QUEUED", None)
                    enqueue_background_job(
                        task_push_marketplace_reply,
                        None,
                        priority="critical",
                        reply_id=int(rid_reply),
                        scenario_tag=scenario_tag,
                        database_url=database_url,
                    )
            if inserted_count > 0:
                try:
                    maybe_trigger_auto_plan(
                        db=db,
                        scenario_tag=scenario_tag,
                        trigger_reason=f"sync_{clean_plat}",
                        min_n=3,
                    )
                except Exception as ap_exc:
                    logger.warning("Auto-plan failed after sync for %s: %s", scenario_tag, ap_exc)

        db.record_marketplace_sync_result(
            scenario_tag=scenario_tag,
            platform=clean_plat,
            status="OK",
            synced_at=now_iso,
            error_message=None,
        )
        details = {
            "scenario_tag": scenario_tag,
            "platform": clean_plat,
            "fetched_count": len(fetched),
            "inserted_count": inserted_count,
            "alerts_dispatched": alerts_sent,
            "auto_replied_5star": auto_replied_count,
            "synced_at": now_iso,
        }
        db.log_job_complete(job_id, status="completed", details=details)
        return details
    except Exception as exc:
        logger.exception(
            "Marketplace sync job %d failed (%s/%s): %s", job_id, scenario_tag, clean_plat, exc
        )
        db.record_marketplace_sync_result(
            scenario_tag=scenario_tag,
            platform=clean_plat,
            status="FAILED",
            synced_at=None,
            error_message=str(exc)[:300],
        )
        db.log_job_complete(
            job_id,
            status="failed",
            details={"scenario_tag": scenario_tag, "platform": clean_plat, "error": str(exc)},
        )
        raise


def task_push_marketplace_reply(
    reply_id: int,
    scenario_tag: str,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Worker task: push a G1-G6 verified CSKH reply directly to Shopee or TikTok Shop."""
    db = DatabaseManager(database_url=database_url)
    with db.get_connection(read_only=True) as conn:
        row = conn.execute(
            """
            SELECT rr.id, rr.review_id, rr.scenario_tag, rr.reply_text,
                   rr.guardrail_passed, rr.external_sync_status, r.platform
            FROM review_replies rr
            JOIN reviews r
              ON r.review_id = rr.review_id AND r.scenario_tag = rr.scenario_tag
            WHERE rr.id = ? AND rr.scenario_tag = ?
            """,
            (reply_id, scenario_tag),
        ).fetchone()

    if not row:
        return {"reply_id": reply_id, "status": "not_found"}

    if str(row["external_sync_status"] or "") == "PUSHED":
        return {"reply_id": reply_id, "status": "already_pushed"}

    if not bool(row["guardrail_passed"]):
        db.update_review_reply_external_sync(
            reply_id, "FAILED", "Nội dung chưa vượt qua kiểm duyệt an toàn G1-G6."
        )
        return {"reply_id": reply_id, "status": "blocked_guardrail"}

    platform = str(row["platform"] or "").strip().lower()
    mp_conn = db.get_marketplace_connection(scenario_tag, platform, include_tokens=True)
    if not mp_conn:
        db.update_review_reply_external_sync(reply_id, "LOCAL_ONLY", None)
        return {"reply_id": reply_id, "status": "local_only"}

    try:
        connector = ensure_fresh_connector(db, mp_conn)
        if not getattr(connector, "supports_reply", True):
            db.update_review_reply_external_sync(
                reply_id,
                "LOCAL_ONLY",
                "Kênh này chỉ hỗ trợ đồng bộ phản hồi một chiều.",
            )
            return {
                "reply_id": reply_id,
                "platform": platform,
                "status": "local_only",
            }
        resp = connector.post_reply(str(row["review_id"]), str(row["reply_text"]))
        db.update_review_reply_external_sync(reply_id, "PUSHED", None)
        return {"reply_id": reply_id, "status": "pushed", "platform": platform, "response": resp}
    except Exception as exc:
        logger.warning(
            "Push marketplace reply %d (%s/%s) failed: %s",
            reply_id,
            scenario_tag,
            platform,
            exc,
        )
        db.update_review_reply_external_sync(reply_id, "FAILED", str(exc)[:300])
        return {"reply_id": reply_id, "status": "failed", "error": str(exc)[:300]}


def run_scheduled_marketplace_sync(
    analyzer_method: str = "auto",
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    """Scan active auto-sync shop connections and enqueue due marketplace sync jobs."""
    db = DatabaseManager(database_url=database_url)
    connections = db.list_marketplace_connections(only_auto_sync=True, include_tokens=False)
    now_dt = datetime.now(timezone.utc)
    triggered: list[dict[str, Any]] = []

    for mp in connections:
        last_dt = _parse_iso_dt(mp.get("last_synced_at"))
        interval_min = max(5, int(mp.get("sync_interval_minutes") or 30))
        if last_dt is not None and (now_dt - last_dt) < timedelta(minutes=interval_min):
            continue

        scenario_tag = str(mp["scenario_tag"])
        platform = str(mp["platform"])
        job_id = db.log_job_start(
            job_type="marketplace_sync",
            scenario_tag=scenario_tag,
            details={"scenario_tag": scenario_tag, "platform": platform, "scheduled": True},
        )
        backend = enqueue_background_job(
            task_sync_marketplace_reviews,
            None,
            job_id=job_id,
            scenario_tag=scenario_tag,
            platform=platform,
            analyzer_method=analyzer_method,
            database_url=database_url,
        )
        triggered.append(
            {
                "job_id": job_id,
                "scenario_tag": scenario_tag,
                "platform": platform,
                "queue_backend": backend,
            }
        )
    return triggered


def task_send_weekly_digest(
    scenario_tag: str,
    force: bool = False,
    as_of: str | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Worker task: compile deterministic weekly digest and dispatch to configured channels."""
    from ecomreview.alerts.notifier import dispatch_alert
    from ecomreview.reporting import build_weekly_digest

    db = DatabaseManager(database_url=database_url)
    digest = build_weekly_digest(scenario_tag=scenario_tag, db=db, as_of=as_of)
    dedup_key = f"weekly_digest:{scenario_tag}:{digest['week_key']}"
    dispatches = dispatch_alert(
        db=db,
        scenario_tag=scenario_tag,
        dedup_key=dedup_key,
        severity="INFO",
        title=digest["title"],
        message_text=digest["message_text"],
        payload={"type": "weekly_digest", "week_key": digest["week_key"], **digest["metrics"]},
        force=force,
    )
    return {"digest": digest, "dispatches": dispatches}


def run_scheduled_weekly_digests(
    database_url: str | None = None,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Trigger Monday morning ICT weekly digests for opted-in shops with per-week dedup."""
    ref_utc = now_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)
    ict_now = ref_utc.astimezone(timezone(timedelta(hours=7)))
    if ict_now.weekday() != 0 or ict_now.hour < 8:
        return []

    iso_cal = ict_now.isocalendar()
    week_key = f"{iso_cal.year}-W{iso_cal.week:02d}"
    db = DatabaseManager(database_url=database_url)
    shops = db.list_pilot_shops()
    triggered: list[dict[str, Any]] = []

    for shop in shops:
        cfg = dict(shop.get("alert_config") or {})
        if not cfg.get("weekly_digest_enabled"):
            continue
        stag = str(shop["slug"])
        has_tg = bool(
            (cfg.get("telegram_bot_token_configured") or cfg.get("telegram_bot_token"))
            and cfg.get("telegram_chat_id")
        )
        has_wh = bool(cfg.get("webhook_url"))
        if not has_tg and not has_wh:
            continue

        dedup_base = f"weekly_digest:{stag}:{week_key}"
        pending_channel = (has_tg and not db.has_alert_dispatch(f"{dedup_base}:telegram")) or (
            has_wh and not db.has_alert_dispatch(f"{dedup_base}:webhook")
        )
        if not pending_channel:
            continue

        backend = enqueue_background_job(
            task_send_weekly_digest,
            None,
            priority="low",
            scenario_tag=stag,
            force=False,
            as_of=ict_now.strftime("%Y-%m-%d"),
            database_url=database_url,
        )
        triggered.append({"scenario_tag": stag, "week_key": week_key, "queue_backend": backend})
    return triggered


def maybe_trigger_auto_plan(
    db: DatabaseManager,
    scenario_tag: str,
    trigger_reason: str = "event",
    min_n: int = 3,
    force: bool = False,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    """Run EcomReviewGraphRunner autonomously when shop enabled auto_plan and cooldown elapsed."""
    shop = db.get_pilot_shop(scenario_tag, include_secret=False)
    if not shop or not shop.get("is_active", True):
        return {"triggered": False, "reason": "shop_inactive"}
    cfg = dict(shop.get("alert_config") or {})
    if not force and not cfg.get("auto_plan_enabled"):
        return {"triggered": False, "reason": "disabled"}

    cooldown_hours = max(1, min(168, int(cfg.get("auto_plan_cooldown_hours") or 24)))
    cutoff_dt = datetime.now(timezone.utc) - timedelta(hours=cooldown_hours)
    if not force:
        with db.get_connection(read_only=True) as conn:
            recent = conn.execute(
                """
                SELECT id, completed_at, created_at FROM system_jobs_audit
                WHERE scenario_tag = ? AND job_type = 'auto_plan' AND LOWER(status) = 'completed'
                ORDER BY id DESC LIMIT 1
                """,
                (scenario_tag,),
            ).fetchone()
        if recent:
            last_dt = _parse_iso_dt(recent["completed_at"] or recent["created_at"])
            if last_dt is not None and last_dt > cutoff_dt:
                return {"triggered": False, "reason": "cooldown_active"}

    job_id = db.log_job_start(
        job_type="auto_plan",
        scenario_tag=scenario_tag,
        details={"scenario_tag": scenario_tag, "trigger_reason": trigger_reason},
    )
    try:
        runner = EcomReviewGraphRunner(db=db, use_llm=use_llm)
        res = runner.run_scenario(
            scenario_tag=scenario_tag,
            min_n=min_n,
            max_actions=5,
            persist_db=True,
        )
        actions_cnt = int(res.get("actions_count") or len(res.get("actions") or []))
        db.log_job_complete(
            job_id,
            status="completed",
            details={
                "scenario_tag": scenario_tag,
                "trigger_reason": trigger_reason,
                "actions_count": actions_cnt,
                "run_id": res.get("run_id"),
            },
        )
        if actions_cnt > 0:
            try:
                dispatch_alert(
                    db=db,
                    scenario_tag=scenario_tag,
                    dedup_key=f"auto_plan:{scenario_tag}:{res.get('run_id')}",
                    severity="INFO",
                    title=f"AI Agent đã tự động lập {actions_cnt} đề xuất hành động mới",
                    message_text=(
                        f"Nguồn kích hoạt: {trigger_reason}. "
                        "Vui lòng mở mục Kế hoạch Hành động để xem xét và phê duyệt."
                    ),
                    payload={
                        "type": "auto_plan",
                        "actions_count": actions_cnt,
                        "run_id": res.get("run_id"),
                    },
                )
            except Exception:
                pass
        return {"triggered": True, "job_id": job_id, "actions_count": actions_cnt}
    except Exception as exc:
        db.log_job_complete(
            job_id,
            status="failed",
            details={"scenario_tag": scenario_tag, "error": str(exc)},
        )
        raise


def run_scheduled_auto_plans(
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    """Scan shops with auto_plan_enabled and run autonomous planning when cooldown elapsed."""
    db = DatabaseManager(database_url=database_url)
    results: list[dict[str, Any]] = []
    for shop in db.list_pilot_shops():
        cfg = dict(shop.get("alert_config") or {})
        if not cfg.get("auto_plan_enabled"):
            continue
        stag = str(shop["slug"])
        try:
            res = maybe_trigger_auto_plan(
                db=db,
                scenario_tag=stag,
                trigger_reason="scheduled",
                min_n=3,
            )
            if res.get("triggered"):
                results.append({"scenario_tag": stag, **res})
        except Exception as exc:
            logger.warning("Scheduled auto-plan failed for %s: %s", stag, exc)
    return results


# CreBy: MenBoyBMN
