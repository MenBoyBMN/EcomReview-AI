"""FastAPI Backend Service exposing 15 RESTful Endpoints for EcomReview AI.

Endpoints:
1.  GET  /api/v1/health
2.  POST /api/v1/reviews/upload
3.  POST /api/v1/analyze/run
4.  GET  /api/v1/jobs/{job_id}
5.  GET  /api/v1/stats/overview
6.  GET  /api/v1/insights
7.  POST /api/v1/actions/generate
8.  GET  /api/v1/actions
9.  POST /api/v1/actions/{action_id}/decision
10. GET  /api/v1/reviews
11. GET  /api/v1/trends
12. GET  /api/v1/alerts
13. POST /api/v1/reviews/{review_id}/reply-draft
14. GET  /api/v1/actions/{action_id}/impact
15. GET  /api/v1/reports/export
"""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jwt
import requests
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import AliasChoices, BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from ecomreview.agent.graph_runner import EcomReviewGraphRunner
from ecomreview.agent.insight_engine import InsightEngine
from ecomreview.agent.marketing_assets import (
    VALID_ASSET_TYPES,
    generate_marketing_assets_for_action,
)
from ecomreview.agent.playbook_loader import list_industry_templates, normalize_industry
from ecomreview.agent.reply_assistant import (
    auto_reply_eligible_five_star_reviews,
    check_reply_guardrails,
    generate_customer_reply,
)
from ecomreview.agent.tools_aggregator import (
    detect_trend_alerts,
    get_action_impact,
    get_aspect_sentiment_stats,
    get_aspect_trend,
    get_executive_multi_shop_summary,
    get_hidden_complaints,
    get_platform_comparison,
    get_sku_variation_stats,
    wilson_ci_pct,
)
from ecomreview.alerts.notifier import (
    VALID_WEBHOOK_FORMATS,
    dispatch_alert,
    notify_critical_reviews,
    notify_trend_alerts,
)
from ecomreview.analyze.factory import get_analyzer
from ecomreview.api.auth import (
    REFRESH_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    create_access_token,
    generate_refresh_token,
    get_jwt_secret,
    hash_password,
    hash_token,
    is_production_env,
    refresh_token_expiry_iso,
    verify_password,
)
from ecomreview.api.logging_utils import RequestLoggingMiddleware, configure_logging
from ecomreview.api.metrics import init_sentry_if_configured, metrics_registry
from ecomreview.api.rate_limit import (
    account_lockout,
    client_ip_from_request,
    rate_limiter,
    tenant_job_quota,
    webhook_replay_guard,
)
from ecomreview.api.routers import sign_hmac_sha256
from ecomreview.api.routers.channel_analytics import register_channel_analytics_routes
from ecomreview.api.routers.facebook import register_facebook_routes
from ecomreview.api.routers.offline_cskh import register_offline_and_cskh_routes
from ecomreview.api.routers.website_bridge import register_website_bridge_routes
from ecomreview.api.security_deps import (
    VALID_ROLES,
    AuthPrincipal,
    assert_shop_access,
    get_current_principal,
    get_current_reviewer,
    require_roles,
)
from ecomreview.billing.quota_service import (
    EngineQuotaExceeded,
    assert_method_quota,
    build_engine_status,
    current_month_key,
    get_ai_engine_capacity,
    get_engine_monthly_quotas,
    get_workspace_capacity_limits,
    record_reply_usage,
)
from ecomreview.channels import (
    is_manual_entry_allowed,
    list_channels,
    list_shop_types,
    normalize_channel,
    normalize_shop_type,
)
from ecomreview.connectors.factory import (
    OAUTH_PLATFORMS,
    SUPPORTED_PLATFORMS,
    get_connector_class,
)
from ecomreview.crypto import get_encryption_keys
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import (
    MAX_ASYNC_UPLOAD_ROWS,
    MAX_UPLOAD_FILE_BYTES,
    MAX_UPLOAD_ROWS,
    analyze_unparsed_reviews,
    build_import_template_csv,
    ingest_review_batch,
    list_import_presets,
    parse_review_file,
)
from ecomreview.jobs.queue_worker import (
    PRIORITY_QUEUES,
    _get_redis_client,
    enqueue_background_job,
    list_dlq_entries,
    task_ingest_review_batch,
    task_push_marketplace_reply,
    task_run_analysis,
    task_sync_marketplace_reviews,
)
from ecomreview.reporting import build_excel_report, build_html_report, build_weekly_digest
from ecomreview.schemas import Aspect, Polarity
from ecomreview.security import scrub_pii, validate_webhook_url

logger = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _validate_analyzer_method(analyzer_method: str) -> None:
    """Validate analyzer_method early so unknown values fail cleanly with HTTP 400."""
    try:
        get_analyzer(analyzer_method)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))


def _enforce_engine_quota(
    db: DatabaseManager, scenario_tag: str, analyzer_method: str, needed: int
) -> None:
    """Reject work on an AI engine whose monthly quota is exhausted (HTTP 429)."""
    try:
        assert_method_quota(db, scenario_tag, analyzer_method, needed=needed)
    except EngineQuotaExceeded as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))


class ReviewUploadItem(BaseModel):
    """Single review record for batch ingestion."""

    review_id: str
    platform: str = "tiktok"
    shop: str = ""
    product: str = ""
    variation: str = ""
    rating: int | None = Field(default=5, ge=1, le=5)
    text: str = Field(validation_alias=AliasChoices("text", "text_raw"))
    source: str = "upload"
    intent_type: str | None = None
    source_post_id: str | None = None
    branch_name: str | None = None
    customer_contact: str | None = None
    external_author_id: str | None = None
    overall_sentiment: str | None = None
    created_at: str | None = None
    opinions: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("opinions")
    @classmethod
    def _validate_opinions(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        validated: list[dict[str, Any]] = []
        for idx, op in enumerate(value):
            if not isinstance(op, dict):
                raise ValueError(f"opinions[{idx}] must be an object")
            try:
                asp = Aspect(str(op.get("aspect", "")).strip().upper()).value
                pol = Polarity(str(op.get("polarity", "")).strip().lower()).value
            except ValueError as exc:
                raise ValueError(f"opinions[{idx}] has invalid aspect/polarity: {exc}") from exc
            validated.append(
                {
                    **op,
                    "aspect": asp,
                    "polarity": pol,
                    "evidence": str(op.get("evidence") or ""),
                }
            )
        return validated


class ReviewUploadRequest(BaseModel):
    """Batch review upload request payload."""

    scenario_tag: str = "real_shop"
    analyzer_method: str = "a1_gemini_v2"
    manual_entry: bool = False
    reviews: list[ReviewUploadItem] = Field(min_length=1, max_length=1000)


class AnalyzeRunRequest(BaseModel):
    """Request payload to trigger ABSA + InsightEngine on a scenario."""

    scenario_tag: str = "real_shop"
    analyzer_method: str = "a1_gemini_v2"
    min_n: int = Field(default=5, ge=1, le=1000)
    async_mode: bool = False


class ActionGenerateRequest(BaseModel):
    """Request payload to trigger the State-Graph ActionPlanner + HybridCritic."""

    scenario_tag: str = "real_shop"
    min_n: int = Field(default=5, ge=1, le=1000)
    max_actions: int = Field(default=5, ge=1, le=20)


class ActionDecisionRequest(BaseModel):
    """Human-in-the-loop approval/edit/rejection payload."""

    decision: str = Field(description="APPROVED, EDITED, or REJECTED")
    note: str = ""
    edited_content: str = ""
    reason_category: str = ""


class ReviewReplyStatusRequest(BaseModel):
    """Payload for updating a customer care reply status (DRAFT/APPROVED/SENT)."""

    status: str = Field(description="DRAFT, APPROVED, or SENT")
    reply_text: str | None = None
    push_to_marketplace: bool = True


class LoginRequest(BaseModel):
    """User login payload for Pilot JWT/Cookie authentication."""

    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=160)


class CreateShopRequest(BaseModel):
    """Payload to register a Pilot shop (1 shop = 1 canonical shop_type)."""

    slug: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=2, max_length=120)
    industry: str = "raincoat"
    shop_type: str | None = None
    platforms: list[str] | None = None
    initial_branch_name: str | None = Field(default=None, max_length=120)
    initial_branch_address: str | None = Field(default=None, max_length=240)
    reply_webhook_url: str | None = Field(default=None, max_length=400)


class UpdateShopAlertsRequest(BaseModel):
    """Outbound Telegram / Webhook alerting configuration for a Pilot shop."""

    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    webhook_url: str | None = None
    webhook_format: str | None = None
    zalo_oa_recipient_id: str | None = None
    weekly_digest_enabled: bool | None = None
    min_rating_alert: int = Field(default=2, ge=1, le=5)
    enable_critical_review_alert: bool = True
    enable_ztest_alert: bool = True
    auto_reply_5star_enabled: bool | None = None
    auto_plan_enabled: bool | None = None
    auto_plan_cooldown_hours: int | None = Field(default=None, ge=1, le=168)


class UpdateShopProfileRequest(BaseModel):
    """Industry template, active channels, and per-shop CSKH/Planner Brand Voice config."""

    industry: str | None = None
    platforms: list[str] | None = None
    tone: str | None = Field(default=None, max_length=200)
    shop_signature: str | None = Field(default=None, max_length=120)
    return_policy: str | None = Field(default=None, max_length=200)
    cskh_notes: str | None = Field(default=None, max_length=400)
    custom_overclaim_keywords: list[str] | None = None


class CreateUserRequest(BaseModel):
    """Admin payload to provision an Owner, CSKH, or Admin user."""

    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=6, max_length=160)
    full_name: str = Field(min_length=1, max_length=120)
    role: str = Field(default="owner", description="admin, owner, or cskh")
    allowed_shops: list[str] = Field(default_factory=list)


class ActionImplementedRequest(BaseModel):
    """Payload to record actual implementation date on an approved action."""

    implemented_at: str | None = Field(
        default=None, description="ISO date YYYY-MM-DD; defaults to today UTC"
    )


class AlertStatusUpdateRequest(BaseModel):
    """Payload to acknowledge or resolve an outbound alert dispatch."""

    status: str = Field(description="ACK or RESOLVED")


class ChangePasswordRequest(BaseModel):
    """Payload to change the authenticated user's password."""

    current_password: str = Field(min_length=1, max_length=160)
    new_password: str = Field(min_length=8, max_length=160)


class UpdateUserStatusRequest(BaseModel):
    """Admin payload to activate or suspend a user account."""

    is_active: bool
    reason: str | None = Field(default=None, max_length=300)


class AdminUpdateUserRequest(BaseModel):
    """Admin payload to update user full name, role, and allowed shops."""

    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = None
    allowed_shops: list[str] | None = None


class AdminResetPasswordRequest(BaseModel):
    """Admin payload to reset a user's password and revoke active tokens."""

    new_password: str = Field(min_length=8, max_length=160)


class UpdateShopStatusRequest(BaseModel):
    """Admin payload to activate or suspend a Pilot shop tenant."""

    is_active: bool
    reason: str | None = Field(default=None, max_length=300)


class DismissJobRequest(BaseModel):
    """Admin payload to acknowledge/dismiss a failed background job."""

    note: str = Field(default="", max_length=300)


class TeamUpdateUserRequest(BaseModel):
    """Owner/Admin payload to update CSKH staff name and assigned shops."""

    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    allowed_shops: list[str] | None = None


class CreateShopApiKeyRequest(BaseModel):
    """Payload to mint a scoped API key restricted to a single shop."""

    name: str = Field(min_length=2, max_length=120)
    role: str = Field(default="owner", description="'owner' or 'cskh'")
    scopes: list[str] = Field(default_factory=lambda: ["read", "write"])


class RefreshTokenRequest(BaseModel):
    """Optional JSON body for refresh token rotation when not using cookies."""

    refresh_token: str | None = None


class AuthorizeConnectorRequest(BaseModel):
    """Payload to generate an OAuth authorization URL for Shopee or TikTok Shop."""

    redirect_url: str = Field(min_length=8, max_length=500)


class ManualConnectorRequest(BaseModel):
    """Payload to save or update a shop channel connection directly."""

    external_shop_id: str = Field(min_length=1, max_length=300)
    access_token: str = Field(default="", max_length=1000)
    refresh_token: str | None = None
    expires_in_seconds: int = Field(default=14400, ge=60, le=31536000)
    shop_name: str | None = None
    auto_sync_enabled: bool = True
    sync_interval_minutes: int = Field(default=30, ge=5, le=1440)
    config_json: dict[str, Any] = Field(default_factory=dict)


class GenerateMarketingAssetsRequest(BaseModel):
    """Request payload to generate ready-to-use marketing assets for an action."""

    scenario_tag: str = "real_shop"
    asset_types: list[str] = Field(default_factory=lambda: list(VALID_ASSET_TYPES))
    channel: str | None = None


class UpdateMarketingAssetRequest(BaseModel):
    """Payload to update status, title, or content of a generated marketing asset."""

    scenario_tag: str = "real_shop"
    status: str | None = Field(default=None, description="DRAFT, APPROVED, or PUBLISHED")
    title: str | None = Field(default=None, max_length=180)
    content: str | None = Field(default=None, max_length=3000)


class SyncConnectorRequest(BaseModel):
    """Payload to trigger an on-demand marketplace review sync."""

    analyzer_method: str = "a1_gemini_v2"
    limit: int = Field(default=100, ge=1, le=500)


class BulkReplyDraftRequest(BaseModel):
    """Payload to generate G1-G6 CSKH reply drafts for up to 50 reviews."""

    scenario_tag: str = "real_shop"
    review_ids: list[str] = Field(min_length=1, max_length=50)
    mode: str = "template"


class BulkReplyStatusRequest(BaseModel):
    """Payload to approve or send up to 50 CSKH reply drafts in one batch."""

    scenario_tag: str = "real_shop"
    reply_ids: list[int] = Field(min_length=1, max_length=50)
    status: str = Field(description="APPROVED or SENT")
    push_to_marketplace: bool = True
    safe_only: bool = False


class ReviewAssignRequest(BaseModel):
    """Owner/Admin payload to assign or reassign a review to a CSKH staff member."""

    scenario_tag: str = "real_shop"
    assigned_to_user_id: int
    owner_note: str = Field(default="", max_length=600)
    priority: str = Field(default="NORMAL", description="NORMAL or URGENT")
    require_owner_approval: bool = False


class ReviewCaseUpdateRequest(BaseModel):
    """Update CSKH internal case notes/outcome or Owner revision feedback."""

    scenario_tag: str = "real_shop"
    internal_note: str | None = Field(default=None, max_length=800)
    resolution_outcome: str | None = Field(default=None, max_length=120)
    status: str | None = Field(default=None, description="NEEDS_REVISION, IN_PROGRESS, or DONE")
    owner_feedback: str | None = Field(default=None, max_length=600)


class NotificationReadRequest(BaseModel):
    """Payload to mark one notification or all notifications as read."""

    notification_id: int | None = None


class AutoReply5StarRequest(BaseModel):
    """Payload to trigger G1-G6 compliant auto-reply for clean 5-star reviews."""

    scenario_tag: str = "real_shop"
    review_ids: list[str] | None = None
    limit: int = Field(default=50, ge=1, le=100)
    push_to_marketplace: bool = True


class RegisterAccountRequest(BaseModel):
    """Self-service account and isolated workspace registration payload."""

    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=6, max_length=160)
    full_name: str = Field(min_length=1, max_length=120)
    shop_name: str = Field(min_length=2, max_length=120)
    shop_slug: str | None = Field(default=None, max_length=64)
    industry: str = "raincoat"


def _is_sla_overdue(
    rating: int | None,
    reply_status: str,
    created_at: str | None,
    overall_sentiment: str | None = None,
) -> bool:
    """Flag negative or <=3-star reviews unanswered for >24 hours."""
    is_neg = (rating is not None and rating <= 3) or (
        rating is None and str(overall_sentiment or "").strip().lower() == "negative"
    )
    if not is_neg or reply_status.upper() == "SENT" or not created_at:
        return False
    raw = created_at.strip()[:10]
    try:
        rev_dt = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - rev_dt > timedelta(hours=24)
    except ValueError:
        return False


def _assert_cskh_case_writable(
    db: DatabaseManager,
    review_id: str,
    scenario_tag: str,
    principal: AuthPrincipal,
) -> dict[str, Any] | None:
    """Enforce soft-lock: prevent a CSKH from modifying a case actively assigned to another CSKH."""
    assignment = db.get_review_assignment(review_id=review_id, scenario_tag=scenario_tag)
    if (
        principal.role == "cskh"
        and assignment
        and assignment.get("assigned_to_user_id") is not None
        and assignment.get("status") != "DONE"
        and principal.user_id is not None
        and int(assignment["assigned_to_user_id"]) != int(principal.user_id)
    ):
        assignee_label = assignment.get("assigned_to_name") or assignment.get("assigned_to_email")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Đánh giá #{review_id} đang được giao cho {assignee_label}.",
        )
    return assignment


def _notify_shop_owners(
    db: DatabaseManager,
    scenario_tag: str,
    review_id: str,
    event_type: str,
    title: str,
    body: str = "",
) -> None:
    """Send an in-app notification to all active Owners of a shop."""
    for owner_id in db.list_shop_owner_ids(scenario_tag):
        try:
            db.create_notification(
                recipient_user_id=owner_id,
                scenario_tag=scenario_tag,
                review_id=review_id,
                event_type=event_type,
                title=title,
                body=body,
            )
        except Exception as exc:
            logger.warning("Failed to notify owner %s for %s: %s", owner_id, review_id, exc)


def _execute_analysis_task(
    job_id: int,
    scenario_tag: str,
    analyzer_method: str,
    min_n: int,
    db: DatabaseManager,
) -> None:
    """Internal task runner for synchronous or background analysis jobs."""
    try:
        analysis_res = analyze_unparsed_reviews(
            db=db, scenario_tag=scenario_tag, analyzer_method=analyzer_method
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
        db.log_job_complete(
            job_id,
            status="completed",
            details={
                "scenario_tag": scenario_tag,
                "analyzer_method": analysis_res["analyzer_method"],
                "fallback_triggered": analysis_res["fallback_triggered"],
                "analyzer_breakdown": analysis_res["analyzer_breakdown"],
                "switch_reasons": analysis_res["switch_reasons"],
                "unparsed_count": analysis_res["unparsed_count"],
                "insights_generated": len(insights),
                "alerts_detected": len(alerts),
                "alerts_dispatched": len([d for d in dispatches if d.get("status") == "SENT"]),
            },
        )
    except Exception as e:
        logger.exception("Analysis job %d failed: %s", job_id, e)
        try:
            db.log_job_complete(
                job_id,
                status="failed",
                details={"scenario_tag": scenario_tag, "error": str(e)},
            )
        except Exception:
            logger.exception("Failed to mark analysis job %d as failed", job_id)


_sign_hmac_sha256 = sign_hmac_sha256


def _dispatch_website_reply_webhook(
    db: DatabaseManager,
    slug: str,
    review_id: str,
    reply_text: str,
    reviewer: str,
    reply_id: int | None = None,
    *,
    force: bool = False,
) -> dict[str, Any] | None:
    """Sign and POST reply callback to Website shop's configured reply_webhook_url."""
    shop = db.get_pilot_shop(slug, include_secret=False)
    if not shop or normalize_shop_type(shop.get("shop_type")) != "website":
        return None
    cfg = db.get_website_bridge_config(slug, include_secrets=True)
    if not cfg or not str(cfg.get("reply_webhook_url") or "").strip():
        return None
    if not force and not cfg.get("auto_push_reply", True):
        return None

    target_url = str(cfg["reply_webhook_url"]).strip()
    payload_dict = {
        "event": "reply.sent",
        "shop_slug": slug,
        "review_id": review_id,
        "reply_id": reply_id,
        "reply_text": reply_text,
        "sent_by": reviewer,
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }

    try:
        validate_webhook_url(target_url)
    except ValueError as ssrf_exc:
        err_msg = str(ssrf_exc)
        log_row = db.create_reply_delivery_log(
            scenario_tag=slug,
            reply_id=reply_id,
            review_id=review_id,
            target_url=target_url,
            http_status=None,
            status="FAILED",
            error_message=err_msg,
        )
        if reply_id is not None:
            db.update_review_reply_external_sync(reply_id, "FAILED", err_msg)
        return {"log_id": log_row["id"], "status": "FAILED", "error": err_msg}

    secret_plain = str(cfg.get("reply_webhook_secret") or "").strip()
    body_bytes = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "X-EcomReview-Event": "reply.sent"}
    if secret_plain:
        headers["X-EcomReview-Signature"] = _sign_hmac_sha256(secret_plain, body_bytes)

    try:
        resp = requests.post(target_url, data=body_bytes, headers=headers, timeout=8)
        snippet = (resp.text or "")[:200]
        if 200 <= resp.status_code < 300:
            log_row = db.create_reply_delivery_log(
                scenario_tag=slug,
                reply_id=reply_id,
                review_id=review_id,
                target_url=target_url,
                http_status=resp.status_code,
                status="SENT",
                error_message="",
                response_snippet=snippet,
            )
            if reply_id is not None:
                db.update_review_reply_external_sync(reply_id, "PUSHED", None)
            return {"log_id": log_row["id"], "status": "SENT", "http_status": resp.status_code}
        err_msg = f"HTTP {resp.status_code}: {snippet[:180]}"
        log_row = db.create_reply_delivery_log(
            scenario_tag=slug,
            reply_id=reply_id,
            review_id=review_id,
            target_url=target_url,
            http_status=resp.status_code,
            status="FAILED",
            error_message=err_msg,
            response_snippet=snippet,
        )
        if reply_id is not None:
            db.update_review_reply_external_sync(reply_id, "FAILED", err_msg)
        return {
            "log_id": log_row["id"],
            "status": "FAILED",
            "http_status": resp.status_code,
            "error": err_msg,
        }
    except Exception as exc:
        err_msg = str(exc)[:220]
        log_row = db.create_reply_delivery_log(
            scenario_tag=slug,
            reply_id=reply_id,
            review_id=review_id,
            target_url=target_url,
            http_status=None,
            status="FAILED",
            error_message=err_msg,
        )
        if reply_id is not None:
            db.update_review_reply_external_sync(reply_id, "FAILED", err_msg)
        return {"log_id": log_row["id"], "status": "FAILED", "error": err_msg}


def create_app(database_url: str | None = None) -> FastAPI:
    """Factory creating the FastAPI application backed purely by PostgreSQL 16 + Redis 7."""
    resolved_origins = [
        o.strip() for o in os.getenv("ECOMREVIEW_CORS_ORIGINS", "*").split(",") if o.strip()
    ] or ["*"]

    if is_production_env():
        get_jwt_secret()
        get_encryption_keys()
        if resolved_origins == ["*"]:
            raise RuntimeError(
                "ECOMREVIEW_CORS_ORIGINS cannot be '*' when ECOMREVIEW_ENV=production."
            )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        configure_logging()
        init_sentry_if_configured()
        try:
            yield
        finally:
            DatabaseManager.close_pools()

    app = FastAPI(
        title="EcomReview AI API",
        description=(
            "Vietnamese Aspect-Based Sentiment Analysis & Evidence-Grounded "
            "Marketing Action Planning API for Raincoat E-Commerce SMEs."
        ),
        version="1.2.0",
        lifespan=_lifespan,
    )

    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_origins,
        allow_credentials=(resolved_origins != ["*"]),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    db_instance = DatabaseManager(database_url=database_url)
    app.state.db = db_instance

    def _get_db() -> DatabaseManager:
        return db_instance

    def _resolve_cookie_secure() -> bool:
        raw_secure = os.getenv("ECOMREVIEW_COOKIE_SECURE", "").strip().lower()
        if raw_secure in {"true", "1", "yes"}:
            return True
        if raw_secure in {"false", "0", "no"}:
            return False
        return is_production_env()

    def _set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
        cookie_secure = _resolve_cookie_secure()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=access_token,
            httponly=True,
            samesite="lax",
            secure=cookie_secure,
            max_age=12 * 3600,
            path="/",
        )
        response.set_cookie(
            key=REFRESH_COOKIE_NAME,
            value=refresh_token,
            httponly=True,
            samesite="lax",
            secure=cookie_secure,
            max_age=14 * 24 * 3600,
            path="/api/v1/auth",
        )

    def _clear_auth_cookies(response: Response) -> None:
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/v1/auth")

    def _record_audit(
        request: Request,
        actor: str,
        actor_role: str,
        action: str,
        scenario_tag: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        try:
            db_instance.record_audit_log(
                actor=actor,
                actor_role=actor_role,
                action=action,
                scenario_tag=scenario_tag,
                target_type=target_type,
                target_id=target_id,
                ip_address=client_ip_from_request(request),
                request_id=getattr(request.state, "request_id", None),
                details=details,
            )
        except Exception as exc:
            logger.warning("Failed to record audit log (%s): %s", action, exc)

    # --- Pilot Authentication, Shop Management & Webhook Ingestion ---
    @app.post("/api/v1/auth/login", tags=["Auth"])
    def auth_login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        """Authenticate a Pilot user and issue HttpOnly JWT + Refresh cookies."""
        rate_limiter.check(
            f"login:{client_ip_from_request(request)}", max_requests=20, window_seconds=60
        )
        locked_sec = account_lockout.is_locked(payload.email)
        if locked_sec > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Tài khoản tạm thời bị khóa do đăng nhập sai nhiều lần. "
                    f"Vui lòng thử lại sau {locked_sec} giây."
                ),
            )
        db = _get_db()
        user = db.get_user_by_email(payload.email, include_hash=True)
        if not user or not verify_password(payload.password, user["password_hash"]):
            account_lockout.record_failure(payload.email)
            _record_audit(
                request,
                actor=payload.email.strip().lower()[:160] or "anonymous",
                actor_role="anonymous",
                action="auth.login_failed",
                target_type="user",
                target_id=payload.email.strip().lower(),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Email hoặc mật khẩu không chính xác.",
            )

        lock_info = db.evaluate_user_lock_state(user)
        if lock_info is not None:
            account_lockout.clear(payload.email)
            _record_audit(
                request,
                actor=str(user["email"]),
                actor_role=str(user["role"]),
                action="auth.login_blocked_locked",
                target_type="user",
                target_id=str(user["id"]),
                details={
                    "scope": lock_info["scope"],
                    "reason": lock_info["reason"],
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=lock_info,
                headers={"X-Account-Locked": "1"},
            )

        account_lockout.clear(payload.email)
        token = create_access_token(user)
        raw_refresh, refresh_hash = generate_refresh_token()
        family_id = secrets.token_hex(16)
        db.create_refresh_token(
            user_id=int(user["id"]),
            token_hash=refresh_hash,
            family_id=family_id,
            expires_at=refresh_token_expiry_iso(),
        )
        db.update_user_last_login(int(user["id"]))
        _set_auth_cookies(response, token, raw_refresh)
        _record_audit(
            request,
            actor=str(user["email"]),
            actor_role=str(user["role"]),
            action="auth.login",
            target_type="user",
            target_id=str(user["id"]),
        )
        public_user = {k: v for k, v in user.items() if k != "password_hash"}
        return {
            "access_token": token,
            "refresh_token": raw_refresh,
            "token_type": "bearer",
            "user": public_user,
        }

    @app.post("/api/v1/auth/refresh", tags=["Auth"])
    def auth_refresh(
        request: Request,
        response: Response,
        payload: RefreshTokenRequest | None = None,
    ) -> dict[str, Any]:
        """Rotate refresh token and issue a fresh JWT access token."""
        raw_rt = (payload.refresh_token or "").strip() if payload and payload.refresh_token else ""
        if not raw_rt:
            raw_rt = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
        if not raw_rt:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Thiếu refresh token.",
            )

        db = _get_db()
        new_raw_rt, new_rt_hash = generate_refresh_token()
        rot = db.rotate_refresh_token(
            old_token_hash=hash_token(raw_rt),
            new_token_hash=new_rt_hash,
            new_expires_at=refresh_token_expiry_iso(),
        )
        if rot.get("status") != "ok":
            _clear_auth_cookies(response)
            _record_audit(
                request,
                actor=f"user:{rot.get('user_id', 'unknown')}",
                actor_role="anonymous",
                action="auth.refresh_rejected",
                target_type="refresh_token",
                details={"reason": rot.get("status")},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Phiên làm mới không hợp lệ hoặc đã bị thu hồi.",
            )

        user = db.get_user_by_id(int(rot["user_id"]))
        if not user:
            _clear_auth_cookies(response)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Tài khoản đã bị vô hiệu hóa.",
            )
        lock_info = db.evaluate_user_lock_state(user)
        if lock_info is not None:
            _clear_auth_cookies(response)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=lock_info,
                headers={"X-Account-Locked": "1"},
            )

        new_access = create_access_token(user)
        _set_auth_cookies(response, new_access, new_raw_rt)
        _record_audit(
            request,
            actor=str(user["email"]),
            actor_role=str(user["role"]),
            action="auth.refresh",
            target_type="user",
            target_id=str(user["id"]),
        )
        return {
            "access_token": new_access,
            "refresh_token": new_raw_rt,
            "token_type": "bearer",
            "user": user,
        }

    @app.post("/api/v1/auth/logout", tags=["Auth"])
    def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        """Revoke refresh token and clear HttpOnly session cookies."""
        raw_rt = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
        if raw_rt:
            _get_db().revoke_refresh_token(hash_token(raw_rt))
        _clear_auth_cookies(response)
        _record_audit(
            request,
            actor="session_cookie",
            actor_role="user",
            action="auth.logout",
        )
        return {"status": "logged_out"}

    @app.post("/api/v1/auth/register", tags=["Auth"])
    def auth_register(
        payload: RegisterAccountRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        """Self-service account signup creating a permanent Owner and isolated workspace."""
        if os.getenv("ECOMREVIEW_ALLOW_SELF_SIGNUP", "true").strip().lower() not in {
            "true",
            "1",
            "yes",
        }:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tính năng tự đăng ký tài khoản hiện đang tạm khóa.",
            )
        rate_limiter.check(
            f"register:{client_ip_from_request(request)}", max_requests=10, window_seconds=300
        )

        clean_email = payload.email.strip().lower()
        raw_slug = (payload.shop_slug or payload.shop_name).strip().lower()
        clean_slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", raw_slug).strip("_")[:64]
        if len(clean_slug) < 2:
            clean_slug = f"shop_{secrets.token_hex(4)}"

        db = _get_db()
        if db.get_user_by_email(clean_email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email này đã được đăng ký tài khoản.",
            )
        if db.get_pilot_shop(clean_slug):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Mã gian hàng '{clean_slug}' đã tồn tại. Vui lòng chọn mã khác.",
            )

        norm_ind = normalize_industry(payload.industry)
        shop = db.create_pilot_shop(
            slug=clean_slug,
            name=payload.shop_name.strip(),
            industry=norm_ind,
            platforms=["shopee", "tiktok"],
        )
        user = db.upsert_user(
            email=clean_email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name.strip(),
            role="owner",
            allowed_shops=[clean_slug],
        )

        token = create_access_token(user)
        raw_refresh, refresh_hash = generate_refresh_token()
        db.create_refresh_token(
            user_id=int(user["id"]),
            token_hash=refresh_hash,
            family_id=secrets.token_hex(16),
            expires_at=refresh_token_expiry_iso(),
        )
        _set_auth_cookies(response, token, raw_refresh)
        _record_audit(
            request,
            actor=clean_email,
            actor_role="owner",
            action="auth.register",
            scenario_tag=clean_slug,
            target_type="pilot_shop",
            target_id=clean_slug,
            details={"industry": norm_ind},
        )
        return {
            "status": "registered",
            "user": {
                "email": user["email"],
                "full_name": user["full_name"],
                "role": user["role"],
                "allowed_shops": user["allowed_shops"],
            },
            "shop": {
                "slug": shop["slug"],
                "name": shop["name"],
                "industry": shop["industry"],
            },
        }

    @app.post("/api/v1/auth/change-password", tags=["Auth"])
    def auth_change_password(
        payload: ChangePasswordRequest,
        request: Request,
        response: Response,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Change password for current user and revoke all previously issued sessions."""
        if principal.user_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Chỉ tài khoản người dùng mới hỗ trợ đổi mật khẩu.",
            )
        db = _get_db()
        user = db.get_user_by_id(principal.user_id, include_hash=True)
        if not user or not verify_password(payload.current_password, user["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mật khẩu hiện tại không chính xác.",
            )
        db.update_user_password(principal.user_id, hash_password(payload.new_password))
        _clear_auth_cookies(response)
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="auth.change_password",
            target_type="user",
            target_id=str(principal.user_id),
        )
        return {"status": "password_changed"}

    @app.get("/api/v1/auth/me", tags=["Auth"])
    def auth_me(principal: AuthPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
        """Return currently authenticated user profile and allowed Pilot shops."""
        return {
            "user": {
                "id": principal.user_id,
                "email": principal.email,
                "full_name": principal.full_name,
                "role": principal.role,
                "allowed_shops": principal.allowed_shops,
                "auth_type": principal.auth_type,
            },
            "env": os.getenv("ECOMREVIEW_ENV", "development").strip().lower(),
        }

    @app.get("/api/v1/industries", tags=["Pilot Management"])
    def get_industry_templates(
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """List supported multi-industry Playbook templates and aspect labels."""
        return {"industries": list_industry_templates()}

    @app.get("/api/v1/shop-types", tags=["Pilot Management"])
    def get_shop_types(
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """List all 5 canonical shop types and their capabilities."""
        return {"shop_types": list_shop_types()}

    @app.get("/api/v1/shops", tags=["Pilot Management"])
    def list_shops(
        shop_type: str | None = Query(default=None),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """List active Pilot shops accessible to the authenticated user with Hub summaries."""
        db = _get_db()
        if principal.is_admin:
            shops = db.list_pilot_shops(shop_type=shop_type)
        elif principal.role == "owner" and principal.user_id is not None:
            by_allowed = db.list_pilot_shops(
                allowed_slugs=principal.allowed_shops, shop_type=shop_type
            )
            by_owner = db.list_pilot_shops(owner_id=principal.user_id, shop_type=shop_type)
            merged_map: dict[str, dict[str, Any]] = {}
            for item in [*by_allowed, *by_owner]:
                merged_map[str(item["slug"])] = item
            shops = list(merged_map.values())
        else:
            shops = db.list_pilot_shops(allowed_slugs=principal.allowed_shops, shop_type=shop_type)

        summaries = db.get_shops_hub_summaries([str(s["slug"]) for s in shops])
        sanitized = []
        for s in shops:
            acfg = dict(s.get("alert_config") or {})
            has_tg = bool(
                acfg.get("telegram_bot_token_configured") or acfg.get("telegram_bot_token")
            )
            acfg["telegram_bot_token_configured"] = has_tg
            acfg["telegram_bot_token"] = ""
            sanitized.append(
                {
                    **s,
                    "alert_config": acfg,
                    "hub_summary": summaries.get(str(s["slug"]), {}),
                }
            )
        return {"count": len(sanitized), "shops": sanitized}

    @app.post("/api/v1/shops", tags=["Pilot Management"])
    def create_shop(
        payload: CreateShopRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Register a new Pilot shop workspace (Admin only)."""
        db = _get_db()
        raw_slug = payload.slug or re.sub(r"[^a-zA-Z0-9_\-]", "_", payload.name.strip().lower())
        clean_slug = re.sub(r"[^a-zA-Z0-9_\-]", "_", raw_slug.strip().lower())[:64]
        inferred_type = payload.shop_type or (
            payload.platforms[0] if payload.platforms else "shopee"
        )
        norm_type = normalize_shop_type(inferred_type, default="shopee")
        shop = db.create_pilot_shop(
            slug=clean_slug,
            name=payload.name,
            industry=normalize_industry(payload.industry),
            shop_type=norm_type,
            platforms=[norm_type],
        )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="shop.create",
            scenario_tag=shop["slug"],
            target_type="pilot_shop",
            target_id=shop["slug"],
            details={"shop_type": norm_type},
        )
        return shop

    @app.patch("/api/v1/shops/{slug}/status", tags=["Pilot Management"])
    def update_shop_status(
        slug: str,
        payload: UpdateShopStatusRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Activate or suspend a Pilot shop tenant without deleting data (Admin only)."""
        db = _get_db()
        updated = db.set_pilot_shop_active(
            slug=slug,
            is_active=payload.is_active,
            locked_reason=payload.reason,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Shop '{slug}' not found")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="shop.status_update",
            scenario_tag=updated["slug"],
            target_type="pilot_shop",
            target_id=updated["slug"],
            details={
                "is_active": payload.is_active,
                "reason": updated.get("locked_reason"),
                "revoked_user_ids": updated.get("revoked_user_ids", []),
            },
        )
        return updated

    @app.patch("/api/v1/shops/{slug}/alerts", tags=["Pilot Management"])
    def update_shop_alerts(
        slug: str,
        payload: UpdateShopAlertsRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Configure Telegram Bot / Webhook outbound alerting for a Pilot shop."""
        assert_shop_access(principal, slug)
        db = _get_db()
        if not db.get_pilot_shop(slug):
            db.create_pilot_shop(slug=slug, name=slug)
        patch: dict[str, Any] = {
            "min_rating_alert": payload.min_rating_alert,
            "enable_critical_review_alert": payload.enable_critical_review_alert,
            "enable_ztest_alert": payload.enable_ztest_alert,
        }
        if payload.telegram_bot_token is not None and payload.telegram_bot_token.strip():
            patch["telegram_bot_token"] = payload.telegram_bot_token.strip()
        if payload.telegram_chat_id is not None:
            patch["telegram_chat_id"] = payload.telegram_chat_id.strip()
        if payload.auto_reply_5star_enabled is not None:
            patch["auto_reply_5star_enabled"] = bool(payload.auto_reply_5star_enabled)
        if payload.auto_plan_enabled is not None:
            patch["auto_plan_enabled"] = bool(payload.auto_plan_enabled)
        if payload.auto_plan_cooldown_hours is not None:
            patch["auto_plan_cooldown_hours"] = int(payload.auto_plan_cooldown_hours)
        if payload.webhook_format is not None:
            fmt = payload.webhook_format.strip().lower()
            if fmt not in VALID_WEBHOOK_FORMATS:
                raise HTTPException(
                    status_code=400,
                    detail=f"webhook_format must be one of {sorted(VALID_WEBHOOK_FORMATS)}",
                )
            patch["webhook_format"] = fmt
        if payload.zalo_oa_recipient_id is not None:
            patch["zalo_oa_recipient_id"] = payload.zalo_oa_recipient_id.strip()[:120]
        if payload.weekly_digest_enabled is not None:
            patch["weekly_digest_enabled"] = bool(payload.weekly_digest_enabled)
        if payload.webhook_url is not None:
            raw_wh = payload.webhook_url.strip()
            if raw_wh:
                try:
                    patch["webhook_url"] = validate_webhook_url(raw_wh)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            else:
                patch["webhook_url"] = ""
        updated = db.update_pilot_shop_alerts(slug, patch)
        if not updated:
            raise HTTPException(status_code=404, detail=f"Shop '{slug}' not found.")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="shop.alerts_update",
            scenario_tag=slug,
            target_type="pilot_shop",
            target_id=slug,
            details={"min_rating_alert": payload.min_rating_alert},
        )
        return updated

    @app.patch("/api/v1/shops/{slug}/profile", tags=["Pilot Management"])
    def update_shop_profile(
        slug: str,
        payload: UpdateShopProfileRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Update shop industry Playbook template and Brand Voice profile."""
        assert_shop_access(principal, slug)
        db = _get_db()
        if not db.get_pilot_shop(slug):
            db.create_pilot_shop(slug=slug, name=slug)

        norm_ind = normalize_industry(payload.industry) if payload.industry is not None else None
        bv_patch: dict[str, Any] = {}
        if payload.tone is not None:
            bv_patch["tone"] = scrub_pii(payload.tone.strip())
        if payload.shop_signature is not None:
            bv_patch["shop_signature"] = scrub_pii(payload.shop_signature.strip())
        if payload.return_policy is not None:
            bv_patch["return_policy"] = scrub_pii(payload.return_policy.strip())
        if payload.cskh_notes is not None:
            bv_patch["cskh_notes"] = scrub_pii(payload.cskh_notes.strip())
        if payload.custom_overclaim_keywords is not None:
            bv_patch["custom_overclaim_keywords"] = [
                scrub_pii(str(k).strip())[:80]
                for k in payload.custom_overclaim_keywords[:30]
                if str(k).strip()
            ]

        updated = db.update_pilot_shop_profile(
            slug,
            industry=norm_ind,
            brand_voice=bv_patch if bv_patch else None,
            platforms=payload.platforms,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Shop '{slug}' not found.")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="shop.profile_update",
            scenario_tag=slug,
            target_type="pilot_shop",
            target_id=slug,
            details={"industry": updated.get("industry")},
        )
        return updated

    @app.post("/api/v1/shops/{slug}/digest/send", tags=["Pilot Management"])
    def send_shop_weekly_digest(
        slug: str,
        request: Request,
        force: bool = Query(default=False),
        preview_only: bool = Query(default=False),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Compile verified weekly KPI digest and optionally dispatch to Telegram/Webhook."""
        assert_shop_access(principal, slug)
        db = _get_db()
        digest = build_weekly_digest(scenario_tag=slug, db=db)
        dispatches: list[dict[str, Any]] = []
        if not preview_only:
            dedup_key = f"weekly_digest:{slug}:{digest['week_key']}"
            dispatches = dispatch_alert(
                db=db,
                scenario_tag=slug,
                dedup_key=dedup_key,
                severity="INFO",
                title=digest["title"],
                message_text=digest["message_text"],
                payload={
                    "type": "weekly_digest",
                    "week_key": digest["week_key"],
                    **digest["metrics"],
                },
                force=force,
            )
            _record_audit(
                request,
                actor=principal.email,
                actor_role=principal.role,
                action="shop.weekly_digest_send",
                scenario_tag=slug,
                target_type="pilot_shop",
                target_id=slug,
                details={"week_key": digest["week_key"], "force": force},
            )
        return {"shop": slug, "digest": digest, "dispatches": dispatches}

    @app.post("/api/v1/shops/{slug}/alerts/test", tags=["Pilot Management"])
    def test_shop_alerts(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Send a test outbound alert message to verify Telegram / Webhook settings."""
        assert_shop_access(principal, slug)
        db = _get_db()
        results = dispatch_alert(
            db=db,
            scenario_tag=slug,
            dedup_key=f"test:{slug}",
            severity="INFO",
            title="Kiểm tra kết nối cảnh báo EcomReview AI",
            message_text=(
                f"Kênh cảnh báo tự động cho gian hàng '{slug}' đã hoạt động bình thường "
                f"(kích hoạt bởi {principal.email})."
            ),
            payload={"type": "test_alert", "triggered_by": principal.email},
            force=True,
        )
        if not results:
            raise HTTPException(
                status_code=400,
                detail="Chưa cấu hình Telegram Bot Token/Chat ID hoặc Webhook URL cho gian hàng.",
            )
        return {"shop": slug, "results": results}

    @app.get("/api/v1/alerts/history", tags=["Analytics"])
    def get_alert_history(
        scenario_tag: str = Query(default="real_shop"),
        limit: int = Query(default=50, ge=1, le=200),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """List persisted outbound alert dispatches for a shop."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        items = db.list_alert_dispatches(scenario_tag=scenario_tag, limit=limit)
        return {"scenario_tag": scenario_tag, "count": len(items), "dispatches": items}

    @app.patch("/api/v1/alerts/history/{dispatch_id}", tags=["Analytics"])
    def update_alert_history_status(
        dispatch_id: int,
        payload: AlertStatusUpdateRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Acknowledge or resolve a dispatched alert."""
        target = payload.status.strip().upper()
        if target not in {"ACK", "RESOLVED"}:
            raise HTTPException(status_code=400, detail="status must be 'ACK' or 'RESOLVED'")
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT id, scenario_tag FROM alert_dispatches WHERE id = ?", (dispatch_id,)
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Alert dispatch {dispatch_id} not found")
        assert_shop_access(principal, str(row["scenario_tag"]))
        updated = db.update_alert_dispatch_status(dispatch_id, target)
        return updated or {"id": dispatch_id, "status": target}

    @app.get("/api/v1/users", tags=["Pilot Management"])
    def list_users(
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """List Pilot user accounts (Admin only)."""
        db = _get_db()
        users = db.list_users()
        return {"count": len(users), "users": users}

    @app.post("/api/v1/users", tags=["Pilot Management"])
    def create_user(
        payload: CreateUserRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Provision a Pilot user account with role and allowed shops (Admin only)."""
        role = payload.role.strip().lower()
        if role not in VALID_ROLES:
            raise HTTPException(
                status_code=400, detail=f"role must be one of {sorted(VALID_ROLES)}"
            )
        db = _get_db()
        created = db.upsert_user(
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            role=role,
            allowed_shops=payload.allowed_shops,
        )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="user.upsert",
            target_type="user",
            target_id=str(created["id"]),
            details={"email": created["email"], "role": role},
        )
        return created

    @app.patch("/api/v1/users/{user_id}/status", tags=["Pilot Management"])
    def update_user_status(
        user_id: int,
        payload: UpdateUserStatusRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Activate or suspend a user; suspending immediately invalidates existing tokens."""
        if principal.user_id is not None and principal.user_id == user_id and not payload.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể tự khóa tài khoản đang đăng nhập.",
            )
        db = _get_db()
        target = db.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")
        if (
            not payload.is_active
            and str(target.get("role", "")).lower() == "admin"
            and target.get("is_active")
            and db.count_active_admins() <= 1
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể khóa tài khoản quản trị viên (Admin) hoạt động cuối cùng.",
            )
        if payload.is_active and target.get("locked_by_owner_id") is not None:
            owner_row = db.get_user_by_id(int(target["locked_by_owner_id"]))
            if owner_row and not owner_row.get("is_active"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Không thể mở khóa CSKH này khi Chủ shop ({owner_row['email']}) "
                        "vẫn đang bị khóa. Hãy mở khóa tài khoản Chủ shop trước."
                    ),
                )
        updated = db.set_user_active(
            user_id=user_id,
            is_active=payload.is_active,
            locked_reason=payload.reason,
            cascade_owner=True,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="user.status_update",
            target_type="user",
            target_id=str(user_id),
            details={
                "is_active": payload.is_active,
                "reason": updated.get("locked_reason"),
                "cascaded_cskh_ids": [c["id"] for c in updated.get("cascaded_cskh", [])],
                "restored_cskh_ids": [c["id"] for c in updated.get("restored_cskh", [])],
            },
        )
        return updated

    @app.patch("/api/v1/users/{user_id}", tags=["Pilot Management"])
    def update_user_admin_endpoint(
        user_id: int,
        payload: AdminUpdateUserRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Update user name, role, and allowed shops with Last Active Admin Guard."""
        db = _get_db()
        target = db.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")

        old_role = str(target.get("role") or "owner").lower()
        new_role = payload.role.strip().lower() if payload.role is not None else old_role
        if new_role not in VALID_ROLES:
            raise HTTPException(
                status_code=400, detail=f"role must be one of {sorted(VALID_ROLES)}"
            )
        if principal.user_id is not None and principal.user_id == user_id and new_role != "admin":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể tự hạ quyền tài khoản đang đăng nhập.",
            )
        if (
            old_role == "admin"
            and new_role != "admin"
            and target.get("is_active")
            and db.count_active_admins() <= 1
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể hạ quyền tài khoản quản trị viên (Admin) hoạt động cuối cùng.",
            )

        updated = db.update_user_admin(
            user_id=user_id,
            full_name=payload.full_name,
            role=new_role,
            allowed_shops=payload.allowed_shops,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="user.update",
            target_type="user",
            target_id=str(user_id),
            details={
                "email": updated["email"],
                "role": updated["role"],
                "allowed_shops": updated["allowed_shops"],
            },
        )
        return updated

    @app.post("/api/v1/users/{user_id}/reset-password", tags=["Pilot Management"])
    def reset_user_password_admin(
        user_id: int,
        payload: AdminResetPasswordRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Reset a user's password and immediately revoke all previous sessions (Admin only)."""
        db = _get_db()
        target = db.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")
        db.update_user_password(user_id, hash_password(payload.new_password))
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="user.reset_password",
            target_type="user",
            target_id=str(user_id),
            details={"email": target["email"]},
        )
        return {"status": "password_reset", "user_id": user_id}

    @app.get("/api/v1/team/users", tags=["Pilot Management"])
    def list_team_users(
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """List CSKH team members scoped cleanly to the Owner's authorized shops."""
        db = _get_db()
        all_users = db.list_users()
        if principal.is_admin:
            return {"count": len(all_users), "users": all_users}

        owner_shops = set(principal.allowed_shops)
        scoped = []
        for u in all_users:
            u_shops = set(u.get("allowed_shops") or [])
            if str(u["email"]).lower() == principal.email.lower():
                scoped.append(u)
            elif str(u["role"]).lower() == "cskh" and u_shops and u_shops.issubset(owner_shops):
                scoped.append(u)
        return {"count": len(scoped), "users": scoped}

    @app.post("/api/v1/team/users", tags=["Pilot Management"])
    def create_team_user(
        payload: CreateUserRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Allow an Owner to provision CSKH staff strictly within their allowed shops."""
        db = _get_db()
        req_role = payload.role.strip().lower()
        clean_email = payload.email.strip().lower()
        target_shops = [str(s).strip() for s in payload.allowed_shops if str(s).strip()]

        if not principal.is_admin:
            if req_role != "cskh":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Chủ shop chỉ được phép tạo tài khoản nhân viên CSKH.",
                )
            if not target_shops or not set(target_shops).issubset(set(principal.allowed_shops)):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Chỉ được phân quyền nhân viên cho các gian hàng thuộc sở hữu của bạn.",
                )
            existing_u = db.get_user_by_email(clean_email, include_hash=False)
            if existing_u is not None:
                ex_shops = set(existing_u.get("allowed_shops") or [])
                if str(existing_u["role"]).lower() != "cskh" or not ex_shops.issubset(
                    set(principal.allowed_shops)
                ):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Email này thuộc quyền quản lý khác hoặc có vai trò cao hơn CSKH.",
                    )
            else:
                max_users = get_workspace_capacity_limits()["max_users_per_workspace"]
                owner_shops = set(principal.allowed_shops)
                cur_team = [
                    u
                    for u in db.list_users()
                    if str(u["email"]).lower() == principal.email.lower()
                    or (
                        str(u["role"]).lower() == "cskh"
                        and set(u.get("allowed_shops") or []).issubset(owner_shops)
                    )
                ]
                if len(cur_team) >= max_users:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Đã đạt giới hạn kỹ thuật {max_users} tài khoản "
                            "cho mỗi không gian làm việc."
                        ),
                    )
        else:
            if req_role not in VALID_ROLES:
                raise HTTPException(
                    status_code=400, detail=f"role must be one of {sorted(VALID_ROLES)}"
                )

        created = db.upsert_user(
            email=clean_email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            role=req_role,
            allowed_shops=target_shops,
        )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="team.user_create",
            target_type="user",
            target_id=str(created["id"]),
            details={"email": created["email"], "role": req_role, "allowed_shops": target_shops},
        )
        return created

    @app.patch("/api/v1/team/users/{user_id}/status", tags=["Pilot Management"])
    def update_team_user_status(
        user_id: int,
        payload: UpdateUserStatusRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Allow an Owner to activate/suspend their own CSKH staff (revoking tokens)."""
        if principal.user_id is not None and principal.user_id == user_id and not payload.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể tự khóa tài khoản đang đăng nhập.",
            )
        db = _get_db()
        target_user = db.get_user_by_id(user_id)
        if not target_user:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")

        if not principal.is_admin:
            t_shops = set(target_user.get("allowed_shops") or [])
            if (
                str(target_user["role"]).lower() != "cskh"
                or not t_shops
                or not t_shops.issubset(set(principal.allowed_shops))
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Bạn không có quyền thay đổi trạng thái tài khoản này.",
                )

        if payload.is_active and target_user.get("locked_by_owner_id") is not None:
            owner_row = db.get_user_by_id(int(target_user["locked_by_owner_id"]))
            if owner_row and not owner_row.get("is_active"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Không thể mở khóa CSKH này khi Chủ shop vẫn đang bị khóa.",
                )

        updated = db.set_user_active(
            user_id=user_id,
            is_active=payload.is_active,
            locked_reason=payload.reason,
        )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="team.user_status_update",
            target_type="user",
            target_id=str(user_id),
            details={
                "is_active": payload.is_active,
                "reason": updated.get("locked_reason") if updated else None,
            },
        )
        return updated

    @app.patch("/api/v1/team/users/{user_id}", tags=["Pilot Management"])
    def update_team_user(
        user_id: int,
        payload: TeamUpdateUserRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Allow an Owner to update CSKH staff name or assigned shops within their workspace."""
        db = _get_db()
        target_user = db.get_user_by_id(user_id)
        if not target_user:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")

        clean_shops: list[str] | None = None
        if payload.allowed_shops is not None:
            clean_shops = list(
                dict.fromkeys(str(s).strip() for s in payload.allowed_shops if str(s).strip())
            )

        if not principal.is_admin:
            t_shops = set(target_user.get("allowed_shops") or [])
            if (
                str(target_user["role"]).lower() != "cskh"
                or not t_shops
                or not t_shops.issubset(set(principal.allowed_shops))
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Bạn không có quyền chỉnh sửa tài khoản này.",
                )
            if clean_shops is not None and (
                not clean_shops or not set(clean_shops).issubset(set(principal.allowed_shops))
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Chỉ được phân quyền nhân viên cho các gian hàng thuộc sở hữu của bạn.",
                )

        updated = db.update_user_admin(
            user_id=user_id,
            full_name=payload.full_name,
            role=None,
            allowed_shops=clean_shops,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="team.user_update",
            target_type="user",
            target_id=str(user_id),
            details={"allowed_shops": updated["allowed_shops"]},
        )
        return updated

    @app.post("/api/v1/team/users/{user_id}/reset-password", tags=["Pilot Management"])
    def reset_team_user_password(
        user_id: int,
        payload: AdminResetPasswordRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Allow an Owner to reset password for their own CSKH staff (revoking old tokens)."""
        db = _get_db()
        target_user = db.get_user_by_id(user_id)
        if not target_user:
            raise HTTPException(status_code=404, detail=f"User {user_id} not found")

        if not principal.is_admin:
            t_shops = set(target_user.get("allowed_shops") or [])
            if (
                str(target_user["role"]).lower() != "cskh"
                or not t_shops
                or not t_shops.issubset(set(principal.allowed_shops))
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Bạn không có quyền đặt lại mật khẩu cho tài khoản này.",
                )

        db.update_user_password(user_id, hash_password(payload.new_password))
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="team.user_reset_password",
            target_type="user",
            target_id=str(user_id),
            details={"email": target_user["email"]},
        )
        return {"status": "password_reset", "user_id": user_id}

    @app.get("/api/v1/team/cskh-performance", tags=["Pilot Management"])
    def get_team_cskh_performance(
        scenario_tag: str | None = Query(default=None),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Return deterministic CSKH reply throughput & G1-G6 pass rate for authorized shops."""
        db = _get_db()
        if scenario_tag:
            assert_shop_access(principal, scenario_tag)
            target_slugs = [scenario_tag]
        else:
            allowed = None if principal.is_admin else principal.allowed_shops
            target_slugs = [s["slug"] for s in db.list_pilot_shops(allowed_slugs=allowed)]
        staff = db.get_cskh_staff_performance(target_slugs)
        return {"scoped_shops": target_slugs, "staff": staff}

    @app.get("/api/v1/team/cskh-workload", tags=["Pilot Management"])
    def get_team_cskh_workload(
        scenario_tag: str = Query(default="real_shop"),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Return active CSKH staff for a shop along with their current open case count."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        staff = db.get_cskh_workload_for_shop(scenario_tag)
        return {"scenario_tag": scenario_tag, "staff": staff}

    @app.get("/api/v1/notifications", tags=["Customer Care"])
    def list_my_notifications(
        limit: int = Query(default=30, ge=1, le=100),
        unread_only: bool = Query(default=False),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Fetch in-app notifications and unread count for the authenticated user."""
        if principal.user_id is None:
            return {"unread_count": 0, "notifications": []}
        db = _get_db()
        return db.list_notifications(
            recipient_user_id=principal.user_id,
            limit=limit,
            unread_only=unread_only,
        )

    @app.post("/api/v1/notifications/read", tags=["Customer Care"])
    def mark_my_notifications_read(
        payload: NotificationReadRequest,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Mark one or all in-app notifications as read."""
        if principal.user_id is None:
            return {"marked_count": 0}
        db = _get_db()
        marked = db.mark_notifications_read(
            recipient_user_id=principal.user_id,
            notification_id=payload.notification_id,
        )
        return {"marked_count": marked}

    @app.post("/api/v1/workspace/shops", tags=["Pilot Management"])
    def create_workspace_shop(
        payload: CreateShopRequest,
        request: Request,
        response: Response,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Create a new isolated single-type shop within the Owner's workspace."""
        db = _get_db()
        raw_slug = (payload.slug or "").strip()
        if not raw_slug:
            base = re.sub(r"[^a-z0-9]+", "_", payload.name.strip().lower()).strip("_")[:48]
            raw_slug = f"{base or 'shop'}_{secrets.token_hex(2)}"
        clean_slug = re.sub(r"[^a-zA-Z0-9_\-]", "_", raw_slug.lower()).strip("_")[:64]
        if len(clean_slug) < 2:
            raise HTTPException(status_code=400, detail="Mã gian hàng phải có ít nhất 2 ký tự.")
        if db.get_pilot_shop(clean_slug):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Mã gian hàng '{clean_slug}' đã tồn tại.",
            )

        if not principal.is_admin:
            max_shops = get_workspace_capacity_limits()["max_shops_per_workspace"]
            current_shops = db.list_pilot_shops(allowed_slugs=principal.allowed_shops)
            if len(current_shops) >= max_shops:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(f"Đã đạt giới hạn kỹ thuật {max_shops} gian hàng cho mỗi tài khoản."),
                )

        inferred_type = payload.shop_type or (
            payload.platforms[0] if payload.platforms else "shopee"
        )
        norm_type = normalize_shop_type(inferred_type, default="shopee")
        norm_ind = normalize_industry(payload.industry)

        safe_webhook_url = ""
        if (
            norm_type == "website"
            and payload.reply_webhook_url
            and payload.reply_webhook_url.strip()
        ):
            try:
                safe_webhook_url = validate_webhook_url(payload.reply_webhook_url.strip())
            except ValueError as ve:
                raise HTTPException(
                    status_code=400, detail=f"URL Webhook không hợp lệ: {ve}"
                ) from ve

        shop = db.create_pilot_shop(
            slug=clean_slug,
            name=payload.name,
            industry=norm_ind,
            shop_type=norm_type,
            owner_id=principal.user_id if not principal.is_admin else None,
            platforms=[norm_type],
        )

        if (
            norm_type == "offline_store"
            and payload.initial_branch_name
            and payload.initial_branch_name.strip()
        ):
            db.create_offline_branch(
                clean_slug,
                name=payload.initial_branch_name.strip(),
                address=str(payload.initial_branch_address or "").strip(),
            )
        elif norm_type == "website" and safe_webhook_url:
            db.upsert_website_bridge_config(clean_slug, reply_webhook_url=safe_webhook_url)

        if not principal.is_admin:
            user_rec = db.get_user_by_email(principal.email, include_hash=False)
            if user_rec:
                new_allowed = [*user_rec["allowed_shops"], clean_slug]
                updated_user = db.update_user_allowed_shops(
                    int(user_rec["id"]),
                    new_allowed,
                    assigned_by_owner_id=principal.user_id,
                )
                if updated_user:
                    new_token = create_access_token(updated_user)
                    response.set_cookie(
                        key=SESSION_COOKIE_NAME,
                        value=new_token,
                        httponly=True,
                        samesite="lax",
                        secure=_resolve_cookie_secure(),
                        max_age=12 * 3600,
                        path="/",
                    )

        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="workspace.shop_create",
            scenario_tag=clean_slug,
            target_type="pilot_shop",
            target_id=clean_slug,
            details={"industry": norm_ind, "shop_type": norm_type},
        )
        return shop

    @app.get("/api/v1/shops/{slug}/api-keys", tags=["Pilot Management"])
    def list_shop_api_keys(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """List scoped API keys for a shop (hashes are never returned)."""
        assert_shop_access(principal, slug)
        items = _get_db().list_shop_api_keys(slug)
        return {"scenario_tag": slug, "count": len(items), "api_keys": items}

    @app.post("/api/v1/shops/{slug}/api-keys", tags=["Pilot Management"])
    def create_shop_api_key_endpoint(
        slug: str,
        payload: CreateShopApiKeyRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Mint a new API key restricted strictly to one shop."""
        assert_shop_access(principal, slug)
        db = _get_db()
        try:
            created = db.create_shop_api_key(
                scenario_tag=slug,
                name=payload.name,
                role=payload.role,
                scopes=payload.scopes,
                created_by=principal.email,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="shop.api_key_create",
            scenario_tag=slug,
            target_type="shop_api_key",
            target_id=str(created["id"]),
            details={"key_prefix": created["key_prefix"], "role": created["role"]},
        )
        return created

    @app.delete("/api/v1/shops/{slug}/api-keys/{key_id}", tags=["Pilot Management"])
    def revoke_shop_api_key_endpoint(
        slug: str,
        key_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Revoke a scoped shop API key immediately."""
        assert_shop_access(principal, slug)
        revoked = _get_db().revoke_shop_api_key(key_id=key_id, scenario_tag=slug)
        if not revoked:
            raise HTTPException(status_code=404, detail=f"API key {key_id} not found")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="shop.api_key_revoke",
            scenario_tag=slug,
            target_type="shop_api_key",
            target_id=str(key_id),
        )
        return revoked

    @app.get("/api/v1/audit-logs", tags=["Pilot Management"])
    def get_audit_logs(
        scenario_tag: str | None = Query(default=None),
        actor_role: str | None = Query(default=None),
        search: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Query immutable audit log entries scoped to authorized shops."""
        if scenario_tag:
            assert_shop_access(principal, scenario_tag)
            allowed = None
        else:
            allowed = None if principal.is_admin else principal.allowed_shops
        logs = _get_db().list_audit_logs(
            scenario_tag=scenario_tag,
            allowed_shops=allowed,
            limit=limit,
            actor_role=actor_role,
            search=search,
        )
        return {"count": len(logs), "logs": logs}

    def _create_oauth_state(scenario_tag: str, platform: str, actor: str) -> str:
        now_dt = datetime.now(timezone.utc)
        payload = {
            "purpose": "marketplace_oauth",
            "scenario_tag": scenario_tag,
            "platform": platform,
            "actor": actor,
            "iat": int(now_dt.timestamp()),
            "exp": int((now_dt + timedelta(minutes=15)).timestamp()),
        }
        return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")

    def _decode_oauth_state(state_token: str, expected_platform: str) -> dict[str, Any]:
        try:
            claims = jwt.decode(
                state_token,
                get_jwt_secret(),
                algorithms=["HS256"],
                options={"require": ["purpose", "scenario_tag", "platform", "exp"]},
            )
        except jwt.InvalidTokenError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="OAuth state không hợp lệ hoặc đã hết hạn.",
            ) from exc
        if (
            claims.get("purpose") != "marketplace_oauth"
            or str(claims.get("platform", "")).lower() != expected_platform
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="OAuth state không khớp nền tảng.",
            )
        return claims

    @app.get("/api/v1/shops/{slug}/connectors", tags=["Integrations"])
    def list_shop_connectors(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """List active channel connectors (OAuth marketplaces + Google Maps/Facebook/Sheets)."""
        assert_shop_access(principal, slug)
        items = _get_db().list_marketplace_connections(scenario_tag=slug, include_tokens=False)
        by_plat = {c["platform"]: c for c in items}
        capabilities = {}
        for p in SUPPORTED_PLATFORMS:
            cls = get_connector_class(p)
            capabilities[p] = {
                "auth_mode": getattr(cls, "auth_mode", "oauth"),
                "supports_reply": bool(getattr(cls, "supports_reply", True)),
            }
        return {
            "scenario_tag": slug,
            "supported_platforms": list(SUPPORTED_PLATFORMS),
            "oauth_platforms": list(OAUTH_PLATFORMS),
            "capabilities": capabilities,
            "connections": items,
            "platforms": {p: by_plat.get(p) for p in SUPPORTED_PLATFORMS},
        }

    @app.post("/api/v1/shops/{slug}/connectors/{platform}/authorize", tags=["Integrations"])
    def authorize_shop_connector(
        slug: str,
        platform: str,
        payload: AuthorizeConnectorRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Generate a signed OAuth 2.0 authorization URL for Shopee or TikTok Shop."""
        assert_shop_access(principal, slug)
        clean_plat = platform.strip().lower()
        if clean_plat not in OAUTH_PLATFORMS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Kênh '{clean_plat}' sử dụng cấu hình thủ công (API Key / Token / URL) "
                    f"qua endpoint /manual thay vì OAuth."
                ),
            )
        try:
            conn_cls = get_connector_class(clean_plat)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        state = _create_oauth_state(slug, clean_plat, principal.email)
        try:
            auth_url = conn_cls().build_auth_url(redirect_url=payload.redirect_url, state=state)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "scenario_tag": slug,
            "platform": clean_plat,
            "auth_url": auth_url,
            "state": state,
        }

    @app.get("/api/v1/integrations/oauth/{platform}/callback", tags=["Integrations"])
    def marketplace_oauth_callback(
        platform: str,
        request: Request,
        code: str = Query(min_length=1),
        state: str = Query(min_length=8),
        shop_id: str | None = Query(default=None),
        shop_cipher: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """Handle Shopee / TikTok OAuth callback, exchange code, and store encrypted tokens."""
        clean_plat = platform.strip().lower()
        if clean_plat not in SUPPORTED_PLATFORMS:
            raise HTTPException(status_code=400, detail=f"Unsupported platform '{platform}'.")
        claims = _decode_oauth_state(state, clean_plat)
        slug = str(claims["scenario_tag"])

        conn_cls = get_connector_class(clean_plat)
        connector = conn_cls()
        try:
            if clean_plat == "shopee":
                if not shop_id:
                    raise HTTPException(status_code=400, detail="Thiếu shop_id từ Shopee callback.")
                tok_data = connector.exchange_code_for_token(code=code, shop_id=shop_id)
            else:
                tok_data = connector.exchange_code_for_token(
                    code=code, shop_cipher=(shop_cipher or "")
                )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"OAuth token exchange failed: {exc}")

        expires_in = int(tok_data.get("expires_in") or 14400)
        now_dt = datetime.now(timezone.utc)
        exp_iso = (now_dt + timedelta(seconds=max(60, expires_in))).isoformat()
        ref_exp_in = tok_data.get("refresh_expires_in")
        ref_exp_iso = (
            (now_dt + timedelta(seconds=max(60, int(ref_exp_in)))).isoformat()
            if ref_exp_in
            else None
        )

        db = _get_db()
        if not db.get_pilot_shop(slug):
            db.create_pilot_shop(slug=slug, name=slug)
        saved = db.upsert_marketplace_connection(
            scenario_tag=slug,
            platform=clean_plat,
            external_shop_id=str(tok_data.get("external_shop_id") or shop_id or shop_cipher or ""),
            access_token=str(tok_data.get("access_token") or ""),
            refresh_token=str(tok_data.get("refresh_token") or ""),
            token_expires_at=exp_iso,
            refresh_expires_at=ref_exp_iso,
            shop_name=str(tok_data.get("shop_name") or ""),
        )
        _record_audit(
            request,
            actor=str(claims.get("actor") or "oauth_callback"),
            actor_role="owner",
            action="connector.oauth_connected",
            scenario_tag=slug,
            target_type="marketplace_connection",
            target_id=f"{slug}:{clean_plat}",
            details={"external_shop_id": saved["external_shop_id"]},
        )
        accept_header = (request.headers.get("accept") or "").lower()
        if "text/html" in accept_header and "application/json" not in accept_header:
            plat_label = "Shopee" if clean_plat == "shopee" else "TikTok Shop"
            safe_shop = html.escape(str(saved.get("external_shop_id") or ""))
            safe_name = html.escape(str(saved.get("shop_name") or slug))
            safe_plat_js = json.dumps(clean_plat)
            html_body = f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Đã kết nối {plat_label} — EcomReview AI</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, sans-serif;
      background: #f8fafc; color: #0f172a;
      display: flex; align-items: center; justify-content: center;
      min-height: 100vh; margin: 0; padding: 16px;
    }}
    .card {{
      max-width: 440px; width: 100%; background: #fff;
      border: 1px solid #e2e8f0; border-radius: 20px; padding: 28px;
      box-shadow: 0 12px 30px rgba(15, 23, 42, 0.08); text-align: center;
    }}
    .badge {{
      display: inline-block; background: #dcfce7; color: #15803d;
      font-weight: 700; font-size: 12px; padding: 4px 12px;
      border-radius: 999px; margin-bottom: 12px;
    }}
    h1 {{ font-size: 18px; margin: 0 0 8px; }}
    p {{ font-size: 13px; color: #475569; line-height: 1.6; margin: 0 0 18px; }}
    code {{ background: #f1f5f9; padding: 2px 6px; border-radius: 6px; font-size: 12px; }}
    .actions {{ display: flex; gap: 10px; justify-content: center; flex-wrap: wrap; }}
    button, a {{
      font-size: 13px; font-weight: 600; padding: 9px 16px;
      border-radius: 10px; cursor: pointer; text-decoration: none;
    }}
    button {{ background: #4f46e5; color: #fff; border: none; }}
    a {{ background: #f1f5f9; color: #334155; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="badge">Kết nối thành công</div>
    <h1>Đã ủy quyền {plat_label}</h1>
    <p>
      Gian hàng <strong>{safe_name}</strong> (ID: <code>{safe_shop}</code>)
      đã được liên kết với EcomReview AI. Bạn có thể đóng tab này và quay lại cài đặt.
    </p>
    <div class="actions">
      <button type="button" onclick="window.close()">Đóng tab này</button>
      <a href="/overview">Về bảng điều hành</a>
    </div>
  </div>
  <script>
    try {{
      if (window.opener) {{
        window.opener.postMessage(
          {{ type: 'ecomreview:oauth-connected', platform: {safe_plat_js} }},
          window.location.origin
        );
      }}
    }} catch (e) {{}}
  </script>
</body>
</html>"""
            return HTMLResponse(content=html_body, status_code=200)
        return {"status": "connected", "connection": saved}

    @app.post("/api/v1/shops/{slug}/connectors/{platform}/manual", tags=["Integrations"])
    def save_manual_shop_connector(
        slug: str,
        platform: str,
        payload: ManualConnectorRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Connect or update Shopee / TikTok credentials manually for a shop."""
        assert_shop_access(principal, slug)
        clean_plat = platform.strip().lower()
        if clean_plat not in SUPPORTED_PLATFORMS:
            raise HTTPException(status_code=400, detail=f"Unsupported platform '{platform}'.")
        if len(payload.access_token.strip()) < 4:
            raise HTTPException(
                status_code=400,
                detail="access_token / API key phải có tối thiểu 4 ký tự.",
            )
        db = _get_db()
        if not db.get_pilot_shop(slug):
            db.create_pilot_shop(slug=slug, name=slug)
        exp_iso = (
            datetime.now(timezone.utc) + timedelta(seconds=payload.expires_in_seconds)
        ).isoformat()
        saved = db.upsert_marketplace_connection(
            scenario_tag=slug,
            platform=clean_plat,
            external_shop_id=payload.external_shop_id,
            access_token=payload.access_token,
            refresh_token=payload.refresh_token,
            token_expires_at=exp_iso,
            shop_name=payload.shop_name,
            auto_sync_enabled=payload.auto_sync_enabled,
            sync_interval_minutes=payload.sync_interval_minutes,
            config_json=payload.config_json,
        )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="connector.manual_connected",
            scenario_tag=slug,
            target_type="marketplace_connection",
            target_id=f"{slug}:{clean_plat}",
            details={"external_shop_id": saved["external_shop_id"]},
        )
        return {"status": "connected", "connection": saved}

    @app.delete("/api/v1/shops/{slug}/connectors/{platform}", tags=["Integrations"])
    def disconnect_shop_connector(
        slug: str,
        platform: str,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Disconnect Shopee / TikTok Shop integration and wipe stored tokens."""
        assert_shop_access(principal, slug)
        clean_plat = platform.strip().lower()
        deleted = _get_db().delete_marketplace_connection(slug, clean_plat)
        if not deleted:
            raise HTTPException(
                status_code=404,
                detail=f"Không tìm thấy kết nối '{clean_plat}' cho gian hàng '{slug}'.",
            )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="connector.disconnected",
            scenario_tag=slug,
            target_type="marketplace_connection",
            target_id=f"{slug}:{clean_plat}",
        )
        return {"status": "disconnected", "scenario_tag": slug, "platform": clean_plat}

    @app.post("/api/v1/shops/{slug}/connectors/{platform}/sync", tags=["Integrations"])
    def sync_shop_connector_now(
        slug: str,
        platform: str,
        request: Request,
        background_tasks: BackgroundTasks,
        payload: SyncConnectorRequest | None = None,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> JSONResponse:
        """Trigger an immediate background review sync from Shopee or TikTok Shop."""
        assert_shop_access(principal, slug)
        rate_limiter.check(f"mp_sync:{slug}:{principal.email}", max_requests=10, window_seconds=60)
        clean_plat = platform.strip().lower()
        if clean_plat not in SUPPORTED_PLATFORMS:
            raise HTTPException(status_code=400, detail=f"Unsupported platform '{platform}'.")
        req = payload or SyncConnectorRequest()
        _validate_analyzer_method(req.analyzer_method)

        db = _get_db()
        if not db.get_marketplace_connection(slug, clean_plat, include_tokens=False):
            raise HTTPException(
                status_code=404,
                detail=f"Gian hàng '{slug}' chưa kết nối '{clean_plat}'.",
            )
        job_id = db.log_job_start(
            job_type="marketplace_sync",
            scenario_tag=slug,
            details={"scenario_tag": slug, "platform": clean_plat, "limit": req.limit},
        )
        backend = enqueue_background_job(
            task_sync_marketplace_reviews,
            background_tasks,
            priority="critical",
            job_id=job_id,
            scenario_tag=slug,
            platform=clean_plat,
            analyzer_method=req.analyzer_method,
            limit=req.limit,
        )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="connector.manual_sync",
            scenario_tag=slug,
            target_type="marketplace_connection",
            target_id=f"{slug}:{clean_plat}",
            details={"job_id": job_id},
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "job_id": job_id,
                "scenario_tag": slug,
                "platform": clean_plat,
                "queue_backend": backend,
                "status": "running",
            },
        )

    @app.post("/api/v1/integrations/webhook/{shop_slug}", tags=["Integrations"])
    async def webhook_ingest_reviews(
        shop_slug: str,
        request: Request,
        background_tasks: BackgroundTasks,
        x_signature: str | None = Header(default=None, alias="X-EcomReview-Signature"),
        x_timestamp: str | None = Header(default=None, alias="X-EcomReview-Timestamp"),
        x_nonce: str | None = Header(default=None, alias="X-EcomReview-Nonce"),
    ) -> Any:
        """HMAC-authenticated webhook endpoint for n8n/Sapo/Haravan/Marketplace review pushes."""
        rate_limiter.check(
            f"webhook:{shop_slug}:{client_ip_from_request(request)}",
            max_requests=60,
            window_seconds=60,
        )
        db = _get_db()
        shop = db.get_pilot_shop(shop_slug, include_secret=True)
        if not shop or not shop.get("webhook_secret"):
            raise HTTPException(status_code=404, detail=f"Webhook not enabled for '{shop_slug}'.")
        raw_body = await request.body()

        if x_timestamp is not None and x_timestamp.strip():
            try:
                ts_val = int(x_timestamp.strip())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="X-EcomReview-Timestamp không hợp lệ.",
                ) from exc
            if abs(int(time.time()) - ts_val) > 300:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Webhook timestamp đã hết hạn (vượt quá cửa sổ 5 phút).",
                )
            signed_payload = f"{ts_val}.".encode("utf-8") + raw_body
            expected_sig = hmac.new(
                shop["webhook_secret"].encode("utf-8"), signed_payload, hashlib.sha256
            ).hexdigest()
            if not x_signature or not hmac.compare_digest(x_signature.strip(), expected_sig):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid X-EcomReview-Signature.",
                )
            nonce_part = (x_nonce or expected_sig).strip()
            replay_key = f"{shop_slug}:{ts_val}:{nonce_part}"
            if not webhook_replay_guard.check_and_mark(replay_key, ttl_seconds=600):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Yêu cầu webhook bị trùng lặp (replay detected).",
                )
        else:
            if is_production_env():
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=(
                        "Thiếu header X-EcomReview-Timestamp bắt buộc trong môi trường production."
                    ),
                )
            expected_sig = hmac.new(
                shop["webhook_secret"].encode("utf-8"), raw_body, hashlib.sha256
            ).hexdigest()
            if not x_signature or not hmac.compare_digest(x_signature.strip(), expected_sig):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid X-EcomReview-Signature.",
                )
        try:
            body_json = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

        raw_reviews = body_json.get("reviews") if isinstance(body_json, dict) else body_json
        if not isinstance(raw_reviews, list) or not raw_reviews:
            raise HTTPException(status_code=400, detail="Payload must contain non-empty reviews.")
        analyzer_method = (
            str(body_json.get("analyzer_method", "a1_gemini_v2"))
            if isinstance(body_json, dict)
            else "a1_gemini_v2"
        )
        _validate_analyzer_method(analyzer_method)

        job_id = db.log_job_start(
            job_type="webhook_ingest",
            scenario_tag=shop_slug,
            details={
                "scenario_tag": shop_slug,
                "total_count": len(raw_reviews),
                "processed_count": 0,
                "analyzer_method": analyzer_method,
            },
        )
        dispatch_backend = enqueue_background_job(
            task_ingest_review_batch,
            background_tasks,
            priority="critical",
            job_id=job_id,
            scenario_tag=shop_slug,
            reviews=raw_reviews[:MAX_ASYNC_UPLOAD_ROWS],
            analyzer_method=analyzer_method,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "job_id": job_id,
                "scenario_tag": shop_slug,
                "queued_count": min(len(raw_reviews), MAX_ASYNC_UPLOAD_ROWS),
                "queue_backend": dispatch_backend,
                "status": "running",
            },
        )

    # 1. System Health & Prometheus Metrics
    @app.get("/metrics", tags=["System"])
    def prometheus_metrics(
        request: Request,
        x_metrics_token: str | None = Header(default=None, alias="X-Metrics-Token"),
    ) -> Response:
        """Expose Prometheus text exposition metrics protected by token or internal network."""
        expected_tok = os.getenv("ECOMREVIEW_METRICS_TOKEN", "").strip()
        if expected_tok:
            auth_h = request.headers.get("authorization", "").strip()
            bearer = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
            cand = (x_metrics_token or bearer or "").strip()
            if not cand or not secrets.compare_digest(cand, expected_tok):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Invalid metrics token.",
                )
        elif is_production_env():
            ip_str = client_ip_from_request(request).split("%", 1)[0]
            allowed_internal = ip_str in {"127.0.0.1", "::1", "testclient"}
            if not allowed_internal:
                try:
                    addr = ipaddress.ip_address(ip_str)
                    allowed_internal = bool(addr.is_loopback or addr.is_private)
                except ValueError:
                    allowed_internal = False
            if not allowed_internal:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Metrics endpoint restricted to internal network.",
                )

        redis_conn = _get_redis_client()
        body = metrics_registry.render_prometheus(redis_client=redis_conn)
        return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.get("/api/v1/health", tags=["System"])
    def health_check() -> dict[str, Any]:
        """1. Check API, database connection, Redis/RQ queues, and security configuration."""
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            rev_count = conn.execute("SELECT COUNT(*) AS cnt FROM reviews").fetchone()["cnt"]
        demo_mode = os.getenv("DEMO_CACHE_MODE", "true").lower() == "true"
        auth_enabled = bool(os.getenv("ECOMREVIEW_API_KEY", "").strip()) or is_production_env()
        redis_url = os.getenv("REDIS_URL", "").strip()
        redis_conn = _get_redis_client()
        rq_depths: dict[str, int] = {}
        if redis_conn is not None:
            for qname in PRIORITY_QUEUES:
                try:
                    rq_depths[qname] = int(redis_conn.llen(f"rq:queue:{qname}") or 0)
                except Exception:
                    rq_depths[qname] = -1
        queue_backend = "redis_rq" if redis_url else "in_memory"
        return {
            "status": "healthy",
            "env": os.getenv("ECOMREVIEW_ENV", "development").strip().lower(),
            "database_backend": db.backend,
            "database_status": "connected",
            "queue_backend": queue_backend,
            "total_reviews_in_db": int(rev_count),
            "demo_cache_mode": demo_mode,
            "auth_enabled": auth_enabled,
            "endpoints_count": 15,
            "extended_endpoints_count": 18,
            "components": {
                "database": {"status": "up", "backend": db.backend},
                "redis": {
                    "status": "up"
                    if redis_conn is not None
                    else ("disabled" if not redis_url else "down")
                },
                "rq_queues": rq_depths,
            },
        }

    # 2. Ingestion
    @app.post(
        "/api/v1/reviews/upload",
        tags=["Ingestion"],
    )
    def upload_reviews(
        payload: ReviewUploadRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """2. Upload, sanitize, analyze and persist a batch of customer reviews."""
        assert_shop_access(principal, payload.scenario_tag)
        rate_limiter.check(f"upload:{principal.email}", max_requests=30, window_seconds=60)
        _validate_analyzer_method(payload.analyzer_method)
        db = _get_db()
        shop_rec = db.get_pilot_shop(payload.scenario_tag, include_secret=False)
        eff_shop_type = normalize_shop_type(shop_rec["shop_type"]) if shop_rec else None
        if eff_shop_type and not is_manual_entry_allowed(eff_shop_type):
            has_manual_item = payload.manual_entry or any(
                str(item.source or "").strip().lower() == "manual" for item in payload.reviews
            )
            if has_manual_item:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"Loại shop '{eff_shop_type}' không cho phép nhập từng đánh giá thủ công. "
                        "Vui lòng đồng bộ từ sàn/API hoặc nạp qua tệp Excel/CSV."
                    ),
                )
        _enforce_engine_quota(
            db, payload.scenario_tag, payload.analyzer_method, len(payload.reviews)
        )
        job_id = db.log_job_start(
            job_type="reviews_upload",
            scenario_tag=payload.scenario_tag,
            details={
                "scenario_tag": payload.scenario_tag,
                "count": len(payload.reviews),
                "analyzer_method": payload.analyzer_method,
            },
        )

        try:
            review_dicts = [item.model_dump() for item in payload.reviews]
            if eff_shop_type:
                for rd in review_dicts:
                    rd["platform"] = eff_shop_type
            ingest_res = ingest_review_batch(
                db=db,
                reviews=review_dicts,
                scenario_tag=payload.scenario_tag,
                analyzer_method=payload.analyzer_method,
                shop_type=eff_shop_type,
            )
            try:
                notify_critical_reviews(
                    db=db, scenario_tag=payload.scenario_tag, reviews=review_dicts
                )
            except Exception as alert_exc:
                logger.warning(
                    "Critical alert dispatch skipped/failed for %s: %s",
                    payload.scenario_tag,
                    alert_exc,
                )
            db.log_job_complete(job_id, status="completed", details=ingest_res)
            return {
                "job_id": job_id,
                "scenario_tag": payload.scenario_tag,
                "inserted_count": ingest_res["inserted_count"],
                "analyzer_method": ingest_res["analyzer_method"],
                "fallback_triggered": ingest_res.get("fallback_triggered", False),
                "analyzer_breakdown": ingest_res.get("analyzer_breakdown", {}),
                "switch_reasons": ingest_res.get("switch_reasons", []),
                "ai_optimization_stats": ingest_res.get("ai_optimization_stats", {}),
                "status": "completed",
            }
        except Exception as e:
            db.log_job_complete(
                job_id,
                status="failed",
                details={"scenario_tag": payload.scenario_tag, "error": str(e)},
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Upload failed: {e}",
            )

    @app.post(
        "/api/v1/reviews/upload-file",
        tags=["Ingestion"],
    )
    async def upload_reviews_file(
        background_tasks: BackgroundTasks,
        file: UploadFile = File(...),
        scenario_tag: str = Form(default="real_shop"),
        analyzer_method: str = Form(default="b1_rule"),
        platform: str = Form(default="shopee"),
        shop: str = Form(default=""),
        product: str = Form(default=""),
        preset: str = Form(default="generic"),
        async_mode: bool = Form(default=False),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> Any:
        """16. Upload a .csv or .xlsx review file, validate rows, sanitize PII, and ingest."""
        assert_shop_access(principal, scenario_tag)
        rate_limiter.check(f"upload_file:{principal.email}", max_requests=20, window_seconds=60)
        _validate_analyzer_method(analyzer_method)
        content = await file.read()
        if len(content) > MAX_UPLOAD_FILE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Kích thước tệp vượt quá giới hạn 5 MB.",
            )

        db = _get_db()
        shop_rec = db.get_pilot_shop(scenario_tag, include_secret=False)
        eff_shop_type = normalize_shop_type(shop_rec["shop_type"]) if shop_rec else None
        eff_platform = eff_shop_type or platform
        max_rows = MAX_ASYNC_UPLOAD_ROWS if async_mode else MAX_UPLOAD_ROWS
        try:
            valid_reviews, skipped_rows = await run_in_threadpool(
                parse_review_file,
                filename=file.filename or "upload.csv",
                content=content,
                default_platform=eff_platform,
                default_shop=shop.strip() or scenario_tag,
                default_product=product.strip(),
                max_rows=max_rows,
                preset=preset,
            )
        except ValueError as ve:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))

        if eff_shop_type:
            for item in valid_reviews:
                item["platform"] = eff_shop_type

        auto_async_threshold = int(os.getenv("ECOMREVIEW_AUTO_ASYNC_THRESHOLD", "200") or 200)
        eff_async = bool(
            async_mode or (auto_async_threshold > 0 and len(valid_reviews) > auto_async_threshold)
        )
        if eff_async:
            tenant_job_quota.check(scenario_tag)
        _enforce_engine_quota(db, scenario_tag, analyzer_method, len(valid_reviews))
        job_id = db.log_job_start(
            job_type="reviews_upload_file",
            scenario_tag=scenario_tag,
            details={
                "scenario_tag": scenario_tag,
                "filename": file.filename,
                "valid_count": len(valid_reviews),
                "total_count": len(valid_reviews),
                "processed_count": 0,
                "skipped_count": len(skipped_rows),
                "analyzer_method": analyzer_method,
                "async_mode": eff_async,
                "platform": eff_platform,
            },
        )
        if eff_async:
            queue_backend = enqueue_background_job(
                task_ingest_review_batch,
                background_tasks,
                priority="low" if len(valid_reviews) > 500 else "default",
                job_id=job_id,
                scenario_tag=scenario_tag,
                reviews=valid_reviews,
                analyzer_method=analyzer_method,
            )
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED,
                content={
                    "job_id": job_id,
                    "scenario_tag": scenario_tag,
                    "platform": eff_platform,
                    "valid_count": len(valid_reviews),
                    "inserted_count": 0,
                    "skipped_count": len(skipped_rows),
                    "skipped_rows": skipped_rows[:20],
                    "analyzer_method": analyzer_method,
                    "queue_backend": queue_backend,
                    "status": "running",
                    "message": (
                        "Tệp đang được phân tích nền. Theo dõi tiến độ qua /api/v1/jobs/{job_id}."
                    ),
                },
            )

        try:
            ingest_res = await run_in_threadpool(
                ingest_review_batch,
                db=db,
                reviews=valid_reviews,
                scenario_tag=scenario_tag,
                analyzer_method=analyzer_method,
                shop_type=eff_shop_type,
            )
            try:
                await run_in_threadpool(
                    notify_critical_reviews, db=db, scenario_tag=scenario_tag, reviews=valid_reviews
                )
            except Exception as alert_exc:
                logger.warning(
                    "Critical alert dispatch skipped/failed for %s: %s",
                    scenario_tag,
                    alert_exc,
                )
            db.log_job_complete(job_id, status="completed", details=ingest_res)
            return {
                "job_id": job_id,
                "scenario_tag": scenario_tag,
                "platform": eff_platform,
                "inserted_count": ingest_res["inserted_count"],
                "skipped_count": len(skipped_rows),
                "skipped_rows": skipped_rows[:20],
                "analyzer_method": ingest_res["analyzer_method"],
                "fallback_triggered": ingest_res.get("fallback_triggered", False),
                "analyzer_breakdown": ingest_res.get("analyzer_breakdown", {}),
                "switch_reasons": ingest_res.get("switch_reasons", []),
                "ai_optimization_stats": ingest_res.get("ai_optimization_stats", {}),
                "status": "completed",
            }
        except Exception as e:
            db.log_job_complete(
                job_id,
                status="failed",
                details={"scenario_tag": scenario_tag, "error": str(e)},
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"File upload ingestion failed: {e}",
            )

    # 3. ABSA & Insight Analysis
    @app.post(
        "/api/v1/analyze/run",
        tags=["Analysis"],
    )
    def run_analysis(
        payload: AnalyzeRunRequest,
        background_tasks: BackgroundTasks,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> Any:
        """3. Run ABSA analysis and InsightEngine on a scenario (sync or async)."""
        assert_shop_access(principal, payload.scenario_tag)
        rate_limiter.check(f"analyze:{principal.email}", max_requests=20, window_seconds=60)
        _validate_analyzer_method(payload.analyzer_method)
        if payload.async_mode:
            tenant_job_quota.check(payload.scenario_tag)
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            unparsed_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM (
                    SELECT r.review_id FROM reviews r
                    LEFT JOIN opinions o
                      ON r.review_id = o.review_id AND r.scenario_tag = o.scenario_tag
                    WHERE r.scenario_tag = ?
                    GROUP BY r.review_id, r.scenario_tag
                    HAVING COUNT(o.id) = 0
                ) t
                """,
                (payload.scenario_tag,),
            ).fetchone()
        unparsed_cnt = int(unparsed_row["cnt"] or 0) if unparsed_row else 0
        _enforce_engine_quota(
            db, payload.scenario_tag, payload.analyzer_method, max(1, unparsed_cnt)
        )
        job_id = db.log_job_start(
            job_type="analyze_run",
            scenario_tag=payload.scenario_tag,
            details={
                "scenario_tag": payload.scenario_tag,
                "analyzer_method": payload.analyzer_method,
                "min_n": payload.min_n,
                "async_mode": payload.async_mode,
            },
        )

        if payload.async_mode:
            queue_backend = enqueue_background_job(
                task_run_analysis,
                background_tasks,
                priority="default",
                job_id=job_id,
                scenario_tag=payload.scenario_tag,
                analyzer_method=payload.analyzer_method,
                min_n=payload.min_n,
            )
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED,
                content={
                    "job_id": job_id,
                    "scenario_tag": payload.scenario_tag,
                    "queue_backend": queue_backend,
                    "status": "running",
                    "message": (
                        "Analysis started in background. Poll /api/v1/jobs/{job_id} for progress."
                    ),
                },
            )

        _execute_analysis_task(
            job_id=job_id,
            scenario_tag=payload.scenario_tag,
            analyzer_method=payload.analyzer_method,
            min_n=payload.min_n,
            db=db,
        )

        with db.get_connection(read_only=True) as conn:
            job_row = conn.execute(
                "SELECT * FROM system_jobs_audit WHERE id = ?", (job_id,)
            ).fetchone()
        job_details = json.loads(job_row["details"] or "{}") if job_row else {}

        if job_row and str(job_row["status"]).lower() == "failed":
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=job_details.get("error", "Analysis job failed"),
            )

        return {
            "job_id": job_id,
            "scenario_tag": payload.scenario_tag,
            "insights_generated": job_details.get("insights_generated", 0),
            "status": "completed",
        }

    # 4. System Admin Overview, Jobs Audit & Dead-Letter Queue
    @app.get(
        "/api/v1/admin/overview",
        tags=["System"],
    )
    def get_admin_overview(
        month_key: str | None = Query(default=None),
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Return platform-wide technical overview, security warnings, and tenant quotas."""
        db = _get_db()
        eff_month = (month_key or current_month_key()).strip()[:7]
        snapshot = db.get_admin_platform_snapshot(eff_month)
        ai_engine = get_ai_engine_capacity()
        limits = get_workspace_capacity_limits()
        engine_quotas = get_engine_monthly_quotas()
        dlq_entries = list_dlq_entries(db=db, limit=50)
        redis_url = os.getenv("REDIS_URL", "").strip()
        queue_backend = "redis_rq" if redis_url else "in_memory"
        allow_self_signup = os.getenv("ECOMREVIEW_ALLOW_SELF_SIGNUP", "true").strip().lower() in {
            "true",
            "1",
            "yes",
        }
        is_prod = is_production_env()

        security_warnings: list[dict[str, str]] = []
        if not is_prod:
            security_warnings.append(
                {
                    "severity": "warning",
                    "code": "non_production_env",
                    "message": (
                        "Hệ thống đang chạy ngoài chế độ production (ECOMREVIEW_ENV != production)."
                    ),
                }
            )
        if principal.auth_type == "dev_bypass":
            security_warnings.append(
                {
                    "severity": "critical",
                    "code": "dev_bypass_active",
                    "message": (
                        "Chế độ dev_bypass đang mở (không yêu cầu đăng nhập khi không có "
                        "ECOMREVIEW_API_KEY)."
                    ),
                }
            )
        if allow_self_signup:
            security_warnings.append(
                {
                    "severity": "info",
                    "code": "self_signup_enabled",
                    "message": (
                        "Tính năng tự đăng ký gian hàng (ECOMREVIEW_ALLOW_SELF_SIGNUP) đang bật."
                    ),
                }
            )
        if not ai_engine.get("engine_ready"):
            security_warnings.append(
                {
                    "severity": "warning",
                    "code": "ai_engine_fallback",
                    "message": (
                        "Động cơ AI chính chưa sẵn sàng; hệ thống đang dùng fallback "
                        "B1RuleAnalyzer."
                    ),
                }
            )

        return {
            "month_key": eff_month,
            "runtime": {
                "environment": os.getenv("ECOMREVIEW_ENV", "development").strip() or "development",
                "is_production": is_prod,
                "allow_self_signup": allow_self_signup,
                "auth_type": principal.auth_type,
                "database_backend": db.backend,
                "queue_backend": queue_backend,
                "security_warnings": security_warnings,
            },
            "ai_engine": ai_engine,
            "engine_quotas": engine_quotas,
            "limits": {
                **limits,
                "database_backend": db.backend,
                "queue_backend": queue_backend,
            },
            "summary": {
                "users": snapshot["users_summary"],
                "shops": snapshot["shops_summary"],
                "jobs": snapshot["jobs_summary"],
                "total_reviews": snapshot["total_reviews"],
                "monthly_usage": snapshot["monthly_usage_totals"],
                "dlq_count": len(dlq_entries),
            },
            "tenants": snapshot["tenants"],
        }

    @app.get(
        "/api/v1/admin/jobs",
        tags=["System"],
    )
    def get_admin_jobs(
        status: str | None = Query(default=None),
        scenario_tag: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """List recent background jobs across all tenants with optional status/shop filter."""
        jobs = _get_db().list_recent_jobs(
            limit=limit, status_filter=status, scenario_tag=scenario_tag
        )
        return {"count": len(jobs), "jobs": jobs}

    @app.post(
        "/api/v1/admin/jobs/{job_id}/dismiss",
        tags=["System"],
    )
    def dismiss_admin_job(
        job_id: int,
        payload: DismissJobRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Mark a failed background job as dismissed after admin inspection."""
        updated = _get_db().dismiss_failed_job(
            job_id=job_id, actor=principal.email, note=payload.note
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="admin.job_dismiss",
            scenario_tag=updated.get("scenario_tag"),
            target_type="system_job",
            target_id=str(job_id),
            details={"note": payload.note} if payload.note else {},
        )
        return updated

    @app.get(
        "/api/v1/admin/jobs/dlq",
        tags=["System"],
    )
    def get_admin_jobs_dlq(
        limit: int = Query(default=50, ge=1, le=200),
        principal: AuthPrincipal = Depends(require_roles("admin")),
    ) -> dict[str, Any]:
        """Return recent failed background jobs and Redis Dead-Letter Queue entries."""
        items = list_dlq_entries(db=_get_db(), limit=limit)
        return {"count": len(items), "entries": items}

    @app.get(
        "/api/v1/jobs/{job_id}",
        tags=["System"],
    )
    def get_job_status(
        job_id: int,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """4. Query audit status of a background or synchronous job."""
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            row = conn.execute("SELECT * FROM system_jobs_audit WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        details = json.loads(row["details"] or "{}")
        job_scenario = (
            row["scenario_tag"]
            if "scenario_tag" in row.keys() and row["scenario_tag"]
            else details.get("scenario_tag")
        )
        if job_scenario:
            assert_shop_access(principal, str(job_scenario))
        return {
            "job_id": int(row["id"]),
            "job_type": str(row["job_type"]),
            "scenario_tag": job_scenario,
            "status": str(row["status"]),
            "details": details,
            "created_at": row["created_at"],
            "completed_at": row["completed_at"],
        }

    # 5. Executive Overview Analytics
    @app.get(
        "/api/v1/stats/overview",
        tags=["Analytics"],
    )
    def get_overview_stats(
        scenario_tag: str = Query(default="real_shop"),
        min_n: int = Query(default=3),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """5. Return executive KPIs, Wilson 95% CI aspect stats, and platform comparison."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            total_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_reviews,
                    COUNT(rating) AS rated_reviews,
                    AVG(rating) AS avg_rating,
                    SUM(CASE WHEN overall_sentiment = 'positive' THEN 1 ELSE 0 END) AS pos_reviews,
                    SUM(CASE WHEN overall_sentiment = 'negative' THEN 1 ELSE 0 END) AS neg_reviews,
                    SUM(CASE WHEN rating >= 4 THEN 1 ELSE 0 END) AS high_rating_total
                FROM reviews
                WHERE scenario_tag = ?
                """,
                (scenario_tag,),
            ).fetchone()
            plat_rows = conn.execute(
                """
                SELECT LOWER(COALESCE(NULLIF(platform, ''), 'other')) AS plat, COUNT(*) AS cnt
                FROM reviews
                WHERE scenario_tag = ?
                GROUP BY LOWER(COALESCE(NULLIF(platform, ''), 'other'))
                ORDER BY cnt DESC, plat ASC
                """,
                (scenario_tag,),
            ).fetchall()

        total_revs = int(total_row["total_reviews"] or 0)
        rated_revs = int(total_row["rated_reviews"] or 0)
        unrated_revs = max(0, total_revs - rated_revs)
        pos_revs = int(total_row["pos_reviews"] or 0)
        neg_revs = int(total_row["neg_reviews"] or 0)
        avg_rating: float | None = (
            round(float(total_row["avg_rating"]), 2)
            if rated_revs > 0 and total_row["avg_rating"] is not None
            else None
        )
        neg_rate = round((neg_revs / total_revs) * 100.0, 1) if total_revs else 0.0
        neg_ci_low, neg_ci_high = wilson_ci_pct(neg_revs, total_revs)

        shop_rec = db.get_pilot_shop(scenario_tag, include_secret=False)
        eff_shop_type = normalize_shop_type(shop_rec.get("shop_type")) if shop_rec else None
        platform_counts: dict[str, int] = {eff_shop_type: 0} if eff_shop_type else {}
        active_channels: list[str] = []
        for pr in plat_rows:
            p_code = normalize_channel(str(pr["plat"]), default="other")
            cnt_p = int(pr["cnt"] or 0)
            platform_counts[p_code] = platform_counts.get(p_code, 0) + cnt_p
            if cnt_p > 0 and p_code not in active_channels:
                active_channels.append(p_code)

        aspect_stats = get_aspect_sentiment_stats(scenario_tag=scenario_tag, min_n=min_n, db=db)
        platform_comparison = get_platform_comparison(scenario_tag=scenario_tag, min_n=min_n, db=db)
        platform_gaps = [g for g in platform_comparison if g["gap_pct"] >= 20.0]
        hidden_items = get_hidden_complaints(scenario_tag=scenario_tag, db=db)
        hidden_rids = {h["review_id"] for h in hidden_items}
        aspect_counts: dict[str, int] = defaultdict(int)
        for h in hidden_items:
            aspect_counts[h["aspect"]] += 1
        top_hidden = [
            {"aspect": asp, "count": cnt}
            for asp, cnt in sorted(aspect_counts.items(), key=lambda x: x[1], reverse=True)
        ]
        hidden_summary = {
            "hidden_count": len(hidden_rids),
            "high_rating_total": int(total_row["high_rating_total"] or 0),
            "top_hidden_aspects": top_hidden,
            "items": hidden_items,
        }

        sku_breakdown = get_sku_variation_stats(scenario_tag=scenario_tag, min_n=1, limit=8, db=db)

        return {
            "scenario_tag": scenario_tag,
            "shop_type": eff_shop_type or "shopee",
            "total_reviews": total_revs,
            "rated_reviews": rated_revs,
            "unrated_reviews": unrated_revs,
            "avg_rating": avg_rating,
            "positive_reviews": pos_revs,
            "negative_reviews": neg_revs,
            "negative_rate_pct": neg_rate,
            "negative_ci_95": [neg_ci_low, neg_ci_high],
            "platform_counts": platform_counts,
            "active_channels": active_channels,
            "aspect_stats": aspect_stats,
            "platform_gaps": platform_gaps,
            "platform_comparison": platform_comparison,
            "hidden_complaints": hidden_summary,
            "sku_breakdown": sku_breakdown,
        }

    @app.get(
        "/api/v1/stats/sku-breakdown",
        tags=["Analytics"],
    )
    def get_sku_breakdown(
        scenario_tag: str = Query(default="real_shop"),
        platform: str | None = Query(default=None),
        min_n: int = Query(default=2, ge=1, le=1000),
        limit: int = Query(default=20, ge=1, le=100),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Return deterministic complaint statistics & Wilson 95% CI grouped by SKU/variation."""
        assert_shop_access(principal, scenario_tag)
        items = get_sku_variation_stats(
            scenario_tag=scenario_tag,
            platform=platform,
            min_n=min_n,
            limit=limit,
            db=_get_db(),
        )
        return {"scenario_tag": scenario_tag, "count": len(items), "items": items}

    @app.get(
        "/api/v1/executive/summary",
        tags=["Agency Executive"],
    )
    def get_executive_summary(
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Return cross-shop agency command summary strictly scoped to allowed_shops."""
        db = _get_db()
        allowed = None if principal.is_admin else principal.allowed_shops
        shops = db.list_pilot_shops(allowed_slugs=allowed)
        shop_meta = {s["slug"]: {"name": s["name"], "industry": s["industry"]} for s in shops}
        target_slugs = [s["slug"] for s in shops]

        if not target_slugs and principal.is_admin:
            with db.get_connection(read_only=True) as conn:
                rows = conn.execute(
                    "SELECT DISTINCT scenario_tag FROM reviews ORDER BY scenario_tag"
                ).fetchall()
            target_slugs = [str(r["scenario_tag"]) for r in rows]

        for slug in target_slugs:
            assert_shop_access(principal, slug)

        return get_executive_multi_shop_summary(
            shop_slugs=target_slugs,
            shop_meta=shop_meta,
            db=db,
        )

    @app.get("/api/v1/system/capacity", tags=["System"])
    def get_system_capacity(
        scenario_tag: str | None = Query(default=None),
        month_key: str | None = Query(default=None),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Return AI model capacity, system technical limits, and workspace usage stats."""
        db = _get_db()
        eff_month = (month_key or current_month_key()).strip()[:7]
        if scenario_tag:
            assert_shop_access(principal, scenario_tag)
            target_slugs = [scenario_tag]
        elif principal.is_admin:
            all_shops = db.list_pilot_shops()
            target_slugs = [s["slug"] for s in all_shops] or ["real_shop"]
        else:
            target_slugs = list(principal.allowed_shops)

        usage = db.get_monthly_usage(target_slugs, eff_month)
        shops_used = len(
            db.list_pilot_shops(
                allowed_slugs=None if principal.is_admin else principal.allowed_shops
            )
        )
        owner_shops = set(principal.allowed_shops)
        all_users = db.list_users()
        if principal.is_admin:
            users_used = len(all_users)
        else:
            users_used = len(
                [
                    u
                    for u in all_users
                    if str(u["email"]).lower() == principal.email.lower()
                    or (
                        str(u["role"]).lower() == "cskh"
                        and set(u.get("allowed_shops") or []).issubset(owner_shops)
                    )
                ]
            )

        workspace_reviews_total = 0
        clean_slugs = sorted({str(s).strip() for s in target_slugs if str(s).strip()})
        if clean_slugs:
            ph = ", ".join("?" for _ in clean_slugs)
            with db.get_connection(read_only=True) as conn:
                row = conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM reviews WHERE scenario_tag IN ({ph})",
                    tuple(clean_slugs),
                ).fetchone()
                workspace_reviews_total = int(row["cnt"] or 0) if row else 0

        redis_url = os.getenv("REDIS_URL", "").strip()
        queue_backend = "redis_rq" if redis_url else "in_memory"
        limits = {
            **get_workspace_capacity_limits(),
            "database_backend": db.backend,
            "queue_backend": queue_backend,
        }
        return {
            "month_key": eff_month,
            "scoped_shops": target_slugs,
            "ai_engine": get_ai_engine_capacity(),
            "ai_engines": build_engine_status(
                usage, system_scope=bool(principal.is_admin and not scenario_tag)
            ),
            "quota_scope": "system" if principal.is_admin and not scenario_tag else "workspace",
            "limits": limits,
            "usage": {
                **usage,
                "shops_used": shops_used,
                "users_used": users_used,
                "workspace_reviews_total": workspace_reviews_total,
            },
        }

    # 6. Insights Listing
    @app.get(
        "/api/v1/insights",
        tags=["Insights"],
    )
    def list_insights(
        scenario_tag: str = Query(default="real_shop"),
        kind: str | None = Query(default=None),
        include_archived: bool = Query(default=False),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """6. Retrieve numerically verified Insights for a scenario."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        arch_clause = "" if include_archived else " AND COALESCE(is_archived, 0) = 0"
        with db.get_connection(read_only=True) as conn:
            if kind:
                rows = conn.execute(
                    f"SELECT * FROM insights WHERE scenario_tag = ? AND kind = ?{arch_clause} "
                    f"ORDER BY id ASC",
                    (scenario_tag, kind),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT * FROM insights WHERE scenario_tag = ?{arch_clause} ORDER BY id ASC",
                    (scenario_tag,),
                ).fetchall()

        items = [
            {
                "insight_id": int(r["id"]),
                "scenario_tag": str(r["scenario_tag"]),
                "kind": str(r["kind"]),
                "aspect": r["aspect"],
                "statement": str(r["statement"]),
                "numbers": json.loads(r["numbers"] or "{}")
                if isinstance(r["numbers"], str)
                else r["numbers"],
                "evidence_ids": json.loads(r["evidence_ids"] or "[]")
                if isinstance(r["evidence_ids"], str)
                else r["evidence_ids"],
                "confidence": str(r["confidence"]),
                "is_archived": bool(r["is_archived"]) if "is_archived" in r.keys() else False,
            }
            for r in rows
        ]
        return {"scenario_tag": scenario_tag, "count": len(items), "insights": items}

    # 7. Action Planning
    @app.post(
        "/api/v1/actions/generate",
        tags=["Actions"],
    )
    def generate_actions(
        payload: ActionGenerateRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """7. Execute the P1 State-Graph (Planner <-> HybridCritic) to generate grounded actions."""
        assert_shop_access(principal, payload.scenario_tag)
        rate_limiter.check(f"actions_gen:{principal.email}", max_requests=20, window_seconds=60)
        db = _get_db()
        trace_raw = Path(os.getenv("ECOMREVIEW_TRACE_DIR", "results/traces"))
        trace_dir = trace_raw if trace_raw.is_absolute() else (_PROJECT_ROOT / trace_raw)
        runner = EcomReviewGraphRunner(db=db, max_retries=2, trace_dir=trace_dir)
        trace = runner.run_scenario(
            scenario_tag=payload.scenario_tag,
            min_n=payload.min_n,
            max_actions=payload.max_actions,
            persist_db=True,
        )
        return trace

    # 8. Action Listing
    @app.get(
        "/api/v1/actions",
        tags=["Actions"],
    )
    def list_actions(
        scenario_tag: str = Query(default="real_shop"),
        is_marketing: bool | None = Query(default=None),
        status: str | None = Query(default=None),
        include_archived: bool = Query(default=False),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """8. Retrieve persisted ActionProposals and their HybridCritic traces."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        query = "SELECT * FROM actions WHERE scenario_tag = ?"
        params: list[Any] = [scenario_tag]
        if not include_archived:
            query += " AND COALESCE(is_archived, 0) = 0"
        if is_marketing is not None:
            query += " AND is_marketing = ?"
            params.append(1 if is_marketing else 0)
        if status:
            query += " AND UPPER(status) = ?"
            params.append(status.strip().upper())
        query += " ORDER BY priority_score DESC, id ASC"

        with db.get_connection(read_only=True) as conn:
            rows = conn.execute(query, tuple(params)).fetchall()

        actions = [
            {
                "id": int(r["id"]),
                "scenario_tag": str(r["scenario_tag"]),
                "action_type": str(r["action_type"]),
                "is_marketing": bool(r["is_marketing"]),
                "title": str(r["title"]),
                "what_to_do": str(r["what_to_do"]),
                "why_rationale": str(r["why_rationale"]),
                "how_and_when": str(r["how_and_when"]),
                "success_metric": str(r["success_metric"]),
                "effort": str(r["effort"]),
                "impact": str(r["impact"]),
                "priority_score": float(r["priority_score"]),
                "insight_ids": json.loads(r["insight_ids"] or "[]")
                if isinstance(r["insight_ids"], str)
                else r["insight_ids"],
                "evidence_review_ids": json.loads(r["evidence_review_ids"] or "[]")
                if isinstance(r["evidence_review_ids"], str)
                else r["evidence_review_ids"],
                "critic_passed": bool(r["critic_passed"]),
                "critic_trace": json.loads(r["critic_trace"] or "{}")
                if isinstance(r["critic_trace"], str)
                else r["critic_trace"],
                "status": str(r["status"]),
                "is_archived": bool(r["is_archived"]) if "is_archived" in r.keys() else False,
                "implemented_at": (
                    str(r["implemented_at"])
                    if "implemented_at" in r.keys() and r["implemented_at"]
                    else None
                ),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        return {"scenario_tag": scenario_tag, "count": len(actions), "actions": actions}

    # 9. Human Approval Gate
    @app.post(
        "/api/v1/actions/{action_id}/decision",
        tags=["Actions"],
    )
    def submit_action_decision(
        action_id: int,
        payload: ActionDecisionRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
        reviewer: str = Depends(get_current_reviewer),
    ) -> dict[str, Any]:
        """9. Record Human Approval Gate decision with edit distance and reviewer identity."""
        valid_decisions = {"APPROVED", "EDITED", "REJECTED"}
        if payload.decision.strip().upper() not in valid_decisions:
            raise HTTPException(
                status_code=400,
                detail=f"decision must be one of {sorted(valid_decisions)}",
            )
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            exists = conn.execute(
                "SELECT id, scenario_tag FROM actions WHERE id = ?", (action_id,)
            ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail=f"Action {action_id} not found")
        assert_shop_access(principal, str(exists["scenario_tag"]))

        result = db.record_action_decision(
            action_id=action_id,
            decision=payload.decision,
            note=payload.note,
            edited_content=payload.edited_content,
            reason_category=payload.reason_category,
            decided_by=reviewer,
        )
        return result

    @app.post(
        "/api/v1/actions/{action_id}/implemented",
        tags=["Actions"],
    )
    def mark_action_implemented(
        action_id: int,
        payload: ActionImplementedRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Record actual rollout date on an approved action for Pre/Post impact measurement."""
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            exists = conn.execute(
                "SELECT id, scenario_tag FROM actions WHERE id = ?", (action_id,)
            ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail=f"Action {action_id} not found")
        assert_shop_access(principal, str(exists["scenario_tag"]))
        updated = db.mark_action_implemented(
            action_id=action_id,
            implemented_at=payload.implemented_at,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Action {action_id} not found")
        return updated

    # 10. Reviews Exploration (with batch opinions query - N+1 fix)
    @app.get(
        "/api/v1/reviews",
        tags=["Reviews"],
    )
    def query_reviews(
        scenario_tag: str = Query(default="real_shop"),
        platform: str | None = Query(default=None),
        aspect: str | None = Query(default=None),
        polarity: str | None = Query(default=None),
        rating: int | None = Query(default=None, ge=1, le=5),
        max_rating: int | None = Query(default=None, ge=1, le=5),
        unrated_only: bool = Query(default=False),
        reply_status: str | None = Query(
            default=None,
            description="NONE, DRAFT, PENDING_APPROVAL, APPROVED, SENT, PUSH_FAILED",
        ),
        sla_overdue_only: bool = Query(default=False),
        anomaly_only: bool = Query(default=False),
        intent_type: str | None = Query(default=None, description="review, lead, complaint, spam"),
        branch_name: str | None = Query(default=None),
        q: str | None = Query(default=None, description="Full-text search on ID, text, variation"),
        queue: str | None = Query(
            default=None,
            description=(
                "assigned_to_me, urgent, unreplied, pending_approval, "
                "needs_revision, unassigned, done"
            ),
        ),
        sort: str | None = Query(default=None, description="priority, newest, or id"),
        assigned_to_me: bool = Query(default=False),
        review_ids: str | None = Query(
            default=None, description="Comma-separated review IDs for evidence drill-down"
        ),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """10. Query customer reviews, CSKH work queue filters, and queue summary."""
        assert_shop_access(principal, scenario_tag)
        norm_reply_filter = (
            reply_status.strip().upper() if reply_status and reply_status.strip() else None
        )
        norm_q = q.strip().lower() if q and q.strip() else None
        norm_queue = queue.strip().lower() if queue and queue.strip() else None
        norm_sort = sort.strip().lower() if sort and sort.strip() else None
        norm_intent_filter = (
            intent_type.strip().lower() if intent_type and intent_type.strip() else None
        )
        norm_branch_filter = branch_name.strip() if branch_name and branch_name.strip() else None
        needs_post_filter = bool(
            norm_reply_filter
            or sla_overdue_only
            or norm_q
            or norm_queue
            or norm_intent_filter
            or norm_branch_filter
            or assigned_to_me
            or norm_sort in {"priority", "newest"}
        )

        db = _get_db()
        assignments_map = db.list_review_assignments_map(scenario_tag)
        with db.get_connection(read_only=True) as conn:
            # Compute deterministic CSKH queue summary for the whole shop
            all_rev_rows = conn.execute(
                "SELECT review_id, rating, overall_sentiment, created_at, anomaly_flags "
                "FROM reviews WHERE scenario_tag = ?",
                (scenario_tag,),
            ).fetchall()
            all_rep_rows = conn.execute(
                "SELECT review_id, status, external_sync_status "
                "FROM review_replies WHERE scenario_tag = ? ORDER BY id ASC",
                (scenario_tag,),
            ).fetchall()
            latest_rep_summary: dict[str, tuple[str, str]] = {}
            for rr in all_rep_rows:
                latest_rep_summary[str(rr["review_id"])] = (
                    str(rr["status"] or "DRAFT").upper(),
                    str(rr["external_sync_status"] or "LOCAL_ONLY").upper(),
                )

            unreplied_cnt = 0
            pending_app_cnt = 0
            sent_cnt = 0
            push_failed_cnt = 0
            sla_overdue_cnt = 0
            assigned_to_me_cnt = 0
            unassigned_cnt = 0
            needs_revision_cnt = 0
            urgent_cnt = 0
            for ar in all_rev_rows:
                rid_s = str(ar["review_id"])
                r_val: int | None = int(ar["rating"]) if ar["rating"] is not None else None
                ov_s = str(ar["overall_sentiment"] or "")
                c_at = str(ar["created_at"]) if ar["created_at"] else None
                raw_af_s = ar["anomaly_flags"] if "anomaly_flags" in ar.keys() else "[]"
                try:
                    af_s = (
                        json.loads(raw_af_s or "[]")
                        if isinstance(raw_af_s, str)
                        else list(raw_af_s)
                    )
                except Exception:
                    af_s = []
                st_s, sync_s = latest_rep_summary.get(rid_s, ("NONE", "LOCAL_ONLY"))
                assign_s = assignments_map.get(rid_s)
                if st_s in {"NONE", "DRAFT"}:
                    unreplied_cnt += 1
                elif st_s == "PENDING_APPROVAL":
                    pending_app_cnt += 1
                elif st_s == "SENT":
                    sent_cnt += 1
                if sync_s == "FAILED":
                    push_failed_cnt += 1
                is_sla = _is_sla_overdue(r_val, st_s, c_at, ov_s)
                if is_sla:
                    sla_overdue_cnt += 1
                if (
                    assign_s
                    and principal.user_id is not None
                    and assign_s.get("assigned_to_user_id") == principal.user_id
                    and assign_s.get("status") != "DONE"
                ):
                    assigned_to_me_cnt += 1
                if (
                    not assign_s
                    or assign_s.get("assigned_to_user_id") is None
                    or assign_s.get("assignee_unavailable")
                ) and st_s != "SENT":
                    unassigned_cnt += 1
                if assign_s and assign_s.get("status") == "NEEDS_REVISION":
                    needs_revision_cnt += 1
                if st_s != "SENT" and (
                    is_sla
                    or (r_val is not None and r_val <= 2)
                    or (r_val is None and ov_s.lower() == "negative")
                    or "HIDDEN_COMPLAINT" in af_s
                    or (
                        assign_s
                        and assign_s.get("priority") == "URGENT"
                        and assign_s.get("status") != "DONE"
                    )
                ):
                    urgent_cnt += 1

            queue_summary = {
                "total_reviews": len(all_rev_rows),
                "unreplied_count": unreplied_cnt,
                "pending_approval_count": pending_app_cnt,
                "sent_count": sent_cnt,
                "push_failed_count": push_failed_cnt,
                "sla_overdue_count": sla_overdue_cnt,
                "assigned_to_me_count": assigned_to_me_cnt,
                "unassigned_count": unassigned_cnt,
                "needs_revision_count": needs_revision_cnt,
                "urgent_count": urgent_cnt,
            }

            limit_clause = "" if needs_post_filter else " LIMIT ? OFFSET ?"

            if review_ids:
                id_list = list(
                    dict.fromkeys(i.strip() for i in review_ids.split(",") if i.strip())
                )[:200]
                if id_list:
                    placeholders = ",".join("?" for _ in id_list)
                    where_sql = f" WHERE r.scenario_tag = ? AND r.review_id IN ({placeholders})"
                    p_where = [scenario_tag, *id_list]
                    if platform:
                        where_sql += " AND r.platform = ?"
                        p_where.append(platform)
                    if rating is not None:
                        where_sql += " AND r.rating = ?"
                        p_where.append(int(rating))
                    if max_rating is not None:
                        where_sql += " AND r.rating <= ?"
                        p_where.append(int(max_rating))
                    if anomaly_only:
                        where_sql += " AND COALESCE(r.anomaly_flags, '[]') NOT IN ('', '[]')"
                    if aspect:
                        if polarity:
                            where_sql += (
                                " AND EXISTS (SELECT 1 FROM opinions o "
                                "WHERE o.review_id = r.review_id "
                                "AND o.scenario_tag = r.scenario_tag "
                                "AND o.aspect = ? AND o.polarity = ?)"
                            )
                            p_where.extend([aspect, polarity])
                        else:
                            where_sql += (
                                " AND EXISTS (SELECT 1 FROM opinions o "
                                "WHERE o.review_id = r.review_id "
                                "AND o.scenario_tag = r.scenario_tag "
                                "AND o.aspect = ?)"
                            )
                            p_where.append(aspect)
                    elif polarity:
                        where_sql += " AND LOWER(r.overall_sentiment) = ?"
                        p_where.append(polarity.strip().lower())
                    cnt_row = conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM reviews r{where_sql}",
                        tuple(p_where),
                    ).fetchone()
                    total_count = int(cnt_row["cnt"] or 0) if cnt_row else 0
                    q_params = tuple(p_where) if needs_post_filter else (*p_where, limit, offset)
                    rows = conn.execute(
                        f"SELECT r.* FROM reviews r{where_sql} "
                        f"ORDER BY r.review_id ASC{limit_clause}",
                        q_params,
                    ).fetchall()
                else:
                    rows = []
                    total_count = 0
            elif aspect:
                where_sql = " WHERE r.scenario_tag = ? AND o.aspect = ?"
                p_where: list[Any] = [scenario_tag, aspect]
                if polarity:
                    where_sql += " AND o.polarity = ?"
                    p_where.append(polarity)
                if platform:
                    where_sql += " AND r.platform = ?"
                    p_where.append(platform)
                if rating is not None:
                    where_sql += " AND r.rating = ?"
                    p_where.append(int(rating))
                if max_rating is not None:
                    where_sql += (
                        " AND (r.rating <= ? OR (r.rating IS NULL AND "
                        "LOWER(COALESCE(r.overall_sentiment, '')) = 'negative'))"
                    )
                    p_where.append(int(max_rating))
                if unrated_only:
                    where_sql += " AND r.rating IS NULL"
                if anomaly_only:
                    where_sql += " AND COALESCE(r.anomaly_flags, '[]') NOT IN ('', '[]')"
                cnt_row = conn.execute(
                    f"SELECT COUNT(DISTINCT r.review_id) AS cnt "
                    f"FROM reviews r "
                    f"JOIN opinions o ON r.review_id = o.review_id "
                    f"AND r.scenario_tag = o.scenario_tag"
                    f"{where_sql}",
                    tuple(p_where),
                ).fetchone()
                total_count = int(cnt_row["cnt"] or 0) if cnt_row else 0
                q_params = tuple(p_where) if needs_post_filter else (*p_where, limit, offset)
                rows = conn.execute(
                    f"SELECT DISTINCT r.* "
                    f"FROM reviews r "
                    f"JOIN opinions o ON r.review_id = o.review_id "
                    f"AND r.scenario_tag = o.scenario_tag"
                    f"{where_sql} ORDER BY r.review_id ASC{limit_clause}",
                    q_params,
                ).fetchall()
            else:
                where_sql = " WHERE scenario_tag = ?"
                p_where = [scenario_tag]
                if platform:
                    where_sql += " AND platform = ?"
                    p_where.append(platform)
                if polarity:
                    where_sql += " AND overall_sentiment = ?"
                    p_where.append(polarity)
                if rating is not None:
                    where_sql += " AND rating = ?"
                    p_where.append(int(rating))
                if max_rating is not None:
                    where_sql += (
                        " AND (rating <= ? OR "
                        "(rating IS NULL AND LOWER(COALESCE(overall_sentiment, '')) = 'negative'))"
                    )
                    p_where.append(int(max_rating))
                if unrated_only:
                    where_sql += " AND rating IS NULL"
                if anomaly_only:
                    where_sql += " AND COALESCE(anomaly_flags, '[]') NOT IN ('', '[]')"
                cnt_row = conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM reviews{where_sql}",
                    tuple(p_where),
                ).fetchone()
                total_count = int(cnt_row["cnt"] or 0) if cnt_row else 0
                q_params = tuple(p_where) if needs_post_filter else (*p_where, limit, offset)
                rows = conn.execute(
                    f"SELECT * FROM reviews{where_sql} ORDER BY review_id ASC{limit_clause}",
                    q_params,
                ).fetchall()

            if needs_post_filter:
                filtered_rows = []
                for r in rows:
                    rid_s = str(r["review_id"])
                    r_val: int | None = int(r["rating"]) if r["rating"] is not None else None
                    ov_r = str(r["overall_sentiment"] or "")
                    c_at = str(r["created_at"]) if r["created_at"] else None
                    st_s, sync_s = latest_rep_summary.get(rid_s, ("NONE", "LOCAL_ONLY"))
                    assign_r = assignments_map.get(rid_s)
                    raw_af_r = r["anomaly_flags"] if "anomaly_flags" in r.keys() else "[]"
                    try:
                        af_r = (
                            json.loads(raw_af_r or "[]")
                            if isinstance(raw_af_r, str)
                            else list(raw_af_r)
                        )
                    except Exception:
                        af_r = []
                    if norm_q:
                        haystack = " ".join(
                            [
                                rid_s,
                                str(r["text_raw"] or ""),
                                str(r["variation"] or "") if "variation" in r.keys() else "",
                                str(r["product"] or ""),
                                str(r["branch_name"] or "") if "branch_name" in r.keys() else "",
                                str(assign_r.get("assigned_to_name", "")) if assign_r else "",
                            ]
                        ).lower()
                        if norm_q not in haystack:
                            continue
                    if norm_intent_filter:
                        row_intent = (
                            str(r["intent_type"] or "review").lower()
                            if "intent_type" in r.keys()
                            else "review"
                        )
                        if row_intent != norm_intent_filter:
                            continue
                    if norm_branch_filter:
                        row_branch = (
                            str(r["branch_name"] or "").strip() if "branch_name" in r.keys() else ""
                        )
                        if row_branch != norm_branch_filter:
                            continue
                    if norm_reply_filter:
                        if norm_reply_filter == "PUSH_FAILED":
                            if sync_s != "FAILED":
                                continue
                        elif st_s != norm_reply_filter:
                            continue
                    if sla_overdue_only and not _is_sla_overdue(r_val, st_s, c_at, ov_r):
                        continue
                    is_mine = bool(
                        assign_r
                        and principal.user_id is not None
                        and assign_r.get("assigned_to_user_id") == principal.user_id
                        and assign_r.get("status") != "DONE"
                    )
                    if assigned_to_me and not is_mine:
                        continue
                    if norm_queue:
                        if norm_queue == "assigned_to_me" and not is_mine:
                            continue
                        elif norm_queue == "urgent":
                            is_urg = st_s != "SENT" and (
                                _is_sla_overdue(r_val, st_s, c_at, ov_r)
                                or (r_val is not None and r_val <= 2)
                                or (r_val is None and ov_r.lower() == "negative")
                                or "HIDDEN_COMPLAINT" in af_r
                                or (
                                    assign_r
                                    and assign_r.get("priority") == "URGENT"
                                    and assign_r.get("status") != "DONE"
                                )
                            )
                            if not is_urg:
                                continue
                        elif norm_queue == "unreplied" and st_s not in {"NONE", "DRAFT"}:
                            continue
                        elif norm_queue == "pending_approval" and not (
                            st_s == "PENDING_APPROVAL"
                            or (assign_r and assign_r.get("status") == "PENDING_APPROVAL")
                        ):
                            continue
                        elif norm_queue == "needs_revision" and not (
                            assign_r and assign_r.get("status") == "NEEDS_REVISION"
                        ):
                            continue
                        elif norm_queue == "unassigned" and not (
                            (
                                not assign_r
                                or assign_r.get("assigned_to_user_id") is None
                                or assign_r.get("assignee_unavailable")
                            )
                            and st_s != "SENT"
                        ):
                            continue
                        elif norm_queue == "done" and not (
                            st_s == "SENT" or (assign_r and assign_r.get("status") == "DONE")
                        ):
                            continue
                    filtered_rows.append(r)

                if norm_sort == "priority":

                    def _prio_key(row_item: Any) -> tuple[Any, ...]:
                        rid_k = str(row_item["review_id"])
                        rv_k: int | None = (
                            int(row_item["rating"]) if row_item["rating"] is not None else None
                        )
                        ov_k = str(row_item["overall_sentiment"] or "")
                        ca_k = str(row_item["created_at"] or "")
                        st_k, sync_k = latest_rep_summary.get(rid_k, ("NONE", "LOCAL_ONLY"))
                        as_k = assignments_map.get(rid_k)
                        raw_af_k = (
                            row_item["anomaly_flags"]
                            if "anomaly_flags" in row_item.keys()
                            else "[]"
                        )
                        try:
                            af_k = (
                                json.loads(raw_af_k or "[]")
                                if isinstance(raw_af_k, str)
                                else list(raw_af_k)
                            )
                        except Exception:
                            af_k = []
                        mine_k = bool(
                            as_k
                            and principal.user_id is not None
                            and as_k.get("assigned_to_user_id") == principal.user_id
                            and as_k.get("status") != "DONE"
                        )
                        rev_k = bool(mine_k and as_k.get("status") == "NEEDS_REVISION")
                        urg_mine_k = bool(mine_k and as_k.get("priority") == "URGENT")
                        sla_k = _is_sla_overdue(rv_k, st_k, ca_k or None, ov_k)
                        low_k = (
                            (rv_k is not None and rv_k <= 2)
                            or (rv_k is None and ov_k.lower() == "negative")
                        ) and st_k != "SENT"
                        hid_k = "HIDDEN_COMPLAINT" in af_k and st_k != "SENT"
                        open_k = st_k != "SENT"
                        fail_k = sync_k == "FAILED"
                        return (
                            0 if rev_k else 1,
                            0 if urg_mine_k else 1,
                            0 if mine_k else 1,
                            0 if fail_k else 1,
                            0 if sla_k else 1,
                            0 if low_k else 1,
                            0 if hid_k else 1,
                            0 if open_k else 1,
                            rid_k,
                        )

                    filtered_rows.sort(key=_prio_key)
                elif norm_sort == "newest":
                    filtered_rows.sort(
                        key=lambda x: (str(x["created_at"] or ""), str(x["review_id"])),
                        reverse=True,
                    )

                total_count = len(filtered_rows)
                rows = filtered_rows[offset : offset + limit]

            # Batch fetch opinions and latest reply status to eliminate N+1 queries
            matched_rids = [str(r["review_id"]) for r in rows]
            opinions_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
            reply_status_map: dict[str, str] = {}
            latest_reply_map: dict[str, dict[str, Any]] = {}
            if matched_rids:
                ph = ",".join("?" for _ in matched_rids)
                op_rows = conn.execute(
                    f"SELECT review_id, aspect, polarity, evidence, evidence_ok FROM opinions "
                    f"WHERE scenario_tag = ? AND review_id IN ({ph})",
                    (scenario_tag, *matched_rids),
                ).fetchall()
                for op in op_rows:
                    opinions_map[str(op["review_id"])].append(
                        {
                            "aspect": str(op["aspect"]),
                            "polarity": str(op["polarity"]),
                            "evidence": str(op["evidence"]),
                            "evidence_ok": bool(op["evidence_ok"]),
                        }
                    )
                rep_rows = conn.execute(
                    f"SELECT id, review_id, reply_text, mode_used, guardrail_passed, "
                    f"violations, status, created_by, created_at, sent_at, "
                    f"external_sync_status, external_sync_error, external_synced_at "
                    f"FROM review_replies "
                    f"WHERE scenario_tag = ? AND review_id IN ({ph}) ORDER BY id ASC",
                    (scenario_tag, *matched_rids),
                ).fetchall()
                for rep in rep_rows:
                    rid_key = str(rep["review_id"])
                    raw_v = rep["violations"]
                    viol_list = (
                        json.loads(raw_v or "[]") if isinstance(raw_v, str) else list(raw_v or [])
                    )
                    reply_status_map[rid_key] = str(rep["status"])
                    latest_reply_map[rid_key] = {
                        "reply_id": int(rep["id"]),
                        "reply_text": str(rep["reply_text"]),
                        "mode_used": str(rep["mode_used"]),
                        "guardrail_report": {
                            "passed": bool(rep["guardrail_passed"]),
                            "violations": viol_list,
                        },
                        "status": str(rep["status"]),
                        "created_by": str(rep["created_by"] or ""),
                        "created_at": str(rep["created_at"] or ""),
                        "sent_at": str(rep["sent_at"]) if rep["sent_at"] else None,
                        "external_sync_status": str(rep["external_sync_status"] or "LOCAL_ONLY"),
                        "external_sync_error": rep["external_sync_error"],
                        "external_synced_at": (
                            str(rep["external_synced_at"]) if rep["external_synced_at"] else None
                        ),
                    }

            reviews_out = []
            for r in rows:
                rid = str(r["review_id"])
                rep_st = reply_status_map.get(rid, "NONE")
                rating_val: int | None = int(r["rating"]) if r["rating"] is not None else None
                ov_val = str(r["overall_sentiment"] or "neutral")
                created_val = str(r["created_at"]) if r["created_at"] else None
                raw_af = r["anomaly_flags"] if "anomaly_flags" in r.keys() else "[]"
                try:
                    af_list = (
                        json.loads(raw_af or "[]") if isinstance(raw_af, str) else list(raw_af)
                    )
                except Exception:
                    af_list = []
                reviews_out.append(
                    {
                        "review_id": rid,
                        "platform": str(r["platform"]),
                        "product": str(r["product"]),
                        "variation": str(r["variation"] or "") if "variation" in r.keys() else "",
                        "anomaly_flags": af_list,
                        "rating": rating_val,
                        "text_raw": str(r["text_raw"]),
                        "created_at": created_val,
                        "overall_sentiment": ov_val,
                        "source": str(r["source"] or "upload")
                        if "source" in r.keys()
                        else "upload",
                        "intent_type": (
                            str(r["intent_type"] or "review")
                            if "intent_type" in r.keys()
                            else "review"
                        ),
                        "source_post_id": (
                            str(r["source_post_id"])
                            if "source_post_id" in r.keys() and r["source_post_id"]
                            else None
                        ),
                        "branch_name": (
                            str(r["branch_name"])
                            if "branch_name" in r.keys() and r["branch_name"]
                            else None
                        ),
                        "customer_contact": (
                            str(r["customer_contact"])
                            if "customer_contact" in r.keys() and r["customer_contact"]
                            else None
                        ),
                        "is_hidden": bool(r["is_hidden"]) if "is_hidden" in r.keys() else False,
                        "reply_status": rep_st,
                        "sla_overdue": _is_sla_overdue(rating_val, rep_st, created_val, ov_val),
                        "latest_reply": latest_reply_map.get(rid),
                        "assignment": assignments_map.get(rid),
                        "opinions": opinions_map.get(rid, []),
                    }
                )

        return {
            "scenario_tag": scenario_tag,
            "count": len(reviews_out),
            "total_count": total_count,
            "queue_summary": queue_summary,
            "reviews": reviews_out,
        }

    # 11. Trend Analysis
    @app.get(
        "/api/v1/trends",
        tags=["Analytics"],
    )
    def get_trends(
        scenario_tag: str = Query(default="real_shop"),
        aspect: str | None = Query(default=None),
        period: str = Query(default="month", description="'month' or 'week'"),
        min_n: int = Query(default=3),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """11. Query historical sentiment trends grouped by week or month with Wilson 95% CI."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        trend = get_aspect_trend(
            scenario_tag=scenario_tag,
            aspect=aspect,
            period=period,
            min_n=min_n,
            db=db,
        )
        return {
            "scenario_tag": scenario_tag,
            "aspect": aspect or "ALL",
            "period_type": period,
            "buckets_count": len(trend),
            "trends": trend,
        }

    # 12. Early Warning Alerts
    @app.get(
        "/api/v1/alerts",
        tags=["Analytics"],
    )
    def get_alerts(
        scenario_tag: str = Query(default="real_shop"),
        period: str = Query(default="month"),
        baseline_periods: int = Query(default=3),
        min_n: int = Query(default=5),
        min_delta_pp: float = Query(default=10.0),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """12. Detect statistical spike alerts based on two-proportion one-sided z-test."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        alerts = detect_trend_alerts(
            scenario_tag=scenario_tag,
            period=period,
            baseline_periods=baseline_periods,
            min_n=min_n,
            min_delta_pp=min_delta_pp,
            db=db,
        )
        return {
            "scenario_tag": scenario_tag,
            "alerts_count": len(alerts),
            "alerts": alerts,
        }

    # 13. Customer Reply Assistant & Owner->CSKH Delegation
    @app.post(
        "/api/v1/reviews/{review_id}/assign",
        tags=["Customer Care"],
    )
    def assign_review_to_cskh(
        review_id: str,
        payload: ReviewAssignRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Assign or reassign a customer review to an eligible CSKH user with Owner notes."""
        assert_shop_access(principal, payload.scenario_tag)
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            rev = conn.execute(
                "SELECT review_id, rating, text_raw FROM reviews "
                "WHERE review_id = ? AND scenario_tag = ?",
                (review_id, payload.scenario_tag),
            ).fetchone()
        if not rev:
            raise HTTPException(status_code=404, detail=f"Review {review_id} not found")

        target_user = db.get_user_by_id(payload.assigned_to_user_id)
        if not target_user or not target_user.get("is_active"):
            raise HTTPException(
                status_code=400,
                detail="Nhân viên CSKH được chọn không tồn tại hoặc đang bị tạm khóa.",
            )
        if str(target_user.get("role") or "").lower() != "cskh":
            raise HTTPException(
                status_code=400,
                detail="Chỉ có thể giao việc cho tài khoản vai trò CSKH.",
            )
        target_shops = [str(s) for s in (target_user.get("allowed_shops") or [])]
        if "*" not in target_shops and payload.scenario_tag not in target_shops:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Nhân viên {target_user['full_name']} chưa được phân quyền vào gian hàng này."
                ),
            )

        assignment, prev = db.upsert_review_assignment(
            review_id=review_id,
            scenario_tag=payload.scenario_tag,
            assigned_to_user_id=int(target_user["id"]),
            assigned_to_email=str(target_user["email"]),
            assigned_to_name=str(target_user["full_name"]),
            assigned_by_email=principal.email,
            owner_note=payload.owner_note,
            priority=payload.priority,
            require_owner_approval=payload.require_owner_approval,
        )

        is_urgent = assignment["priority"] == "URGENT"
        prefix = "[KHẨN] " if is_urgent else ""
        note_preview = assignment["owner_note"] or str(rev["text_raw"] or "")[:140]
        db.create_notification(
            recipient_user_id=int(target_user["id"]),
            scenario_tag=payload.scenario_tag,
            review_id=review_id,
            event_type="REVIEW_ASSIGNED",
            title=f"{prefix}Owner giao ca #{review_id} ({int(rev['rating'] or 5)}★)",
            body=note_preview,
        )
        if (
            prev
            and prev.get("assigned_to_user_id") is not None
            and int(prev["assigned_to_user_id"]) != int(target_user["id"])
            and prev.get("status") != "DONE"
        ):
            try:
                db.create_notification(
                    recipient_user_id=int(prev["assigned_to_user_id"]),
                    scenario_tag=payload.scenario_tag,
                    review_id=review_id,
                    event_type="REVIEW_REASSIGNED",
                    title=f"Ca #{review_id} đã được chuyển cho {target_user['full_name']}",
                    body="Chủ shop đã điều phối lại đánh giá này sang nhân sự khác.",
                )
            except Exception:
                pass

        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="review.assign",
            scenario_tag=payload.scenario_tag,
            target_type="review",
            target_id=review_id,
            details={
                "assigned_to": target_user["email"],
                "priority": assignment["priority"],
                "require_owner_approval": assignment["require_owner_approval"],
            },
        )
        return {"status": "assigned", "assignment": assignment}

    @app.patch(
        "/api/v1/reviews/{review_id}/case",
        tags=["Customer Care"],
    )
    def update_review_case(
        review_id: str,
        payload: ReviewCaseUpdateRequest,
        request: Request,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Update CSKH internal note/outcome or Owner revision request (NEEDS_REVISION)."""
        assert_shop_access(principal, payload.scenario_tag)
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            rev = conn.execute(
                "SELECT review_id FROM reviews WHERE review_id = ? AND scenario_tag = ?",
                (review_id, payload.scenario_tag),
            ).fetchone()
        if not rev:
            raise HTTPException(status_code=404, detail=f"Review {review_id} not found")

        target_status = payload.status.strip().upper() if payload.status else None
        if target_status == "NEEDS_REVISION":
            if principal.role not in {"admin", "owner"}:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Chỉ Chủ shop (Owner) mới được yêu cầu trả lại ca để sửa.",
                )
            fb_text = (payload.owner_feedback or "").strip()
            if not fb_text:
                raise HTTPException(
                    status_code=400,
                    detail="Vui lòng nhập góp ý để CSKH biết cần sửa gì.",
                )
            existing_assign = db.get_review_assignment(review_id, payload.scenario_tag)
            updated_assign = db.update_review_assignment_case(
                review_id=review_id,
                scenario_tag=payload.scenario_tag,
                status="NEEDS_REVISION",
                owner_feedback=fb_text,
            )
            replies = db.list_review_replies(review_id=review_id, scenario_tag=payload.scenario_tag)
            if replies and str(replies[0].get("status") or "").upper() == "PENDING_APPROVAL":
                db.update_review_reply_status(int(replies[0]["id"]), status="DRAFT")

            recipient_uid = existing_assign.get("assigned_to_user_id") if existing_assign else None
            if recipient_uid is None and replies:
                creator_email = str(replies[0].get("created_by") or "").strip().lower()
                if creator_email:
                    u_rec = db.get_user_by_email(creator_email, include_hash=False)
                    if u_rec and u_rec.get("is_active"):
                        recipient_uid = int(u_rec["id"])
            if recipient_uid is not None:
                db.create_notification(
                    recipient_user_id=int(recipient_uid),
                    scenario_tag=payload.scenario_tag,
                    review_id=review_id,
                    event_type="REPLY_RETURNED",
                    title=f"Owner trả lại nháp ca #{review_id} để sửa",
                    body=fb_text,
                )
            _record_audit(
                request,
                actor=principal.email,
                actor_role=principal.role,
                action="review.needs_revision",
                scenario_tag=payload.scenario_tag,
                target_type="review",
                target_id=review_id,
                details={"owner_feedback": fb_text},
            )
            return {"status": "updated", "assignment": updated_assign}

        _assert_cskh_case_writable(db, review_id, payload.scenario_tag, principal)
        if target_status is not None and target_status not in {"IN_PROGRESS", "DONE"}:
            raise HTTPException(
                status_code=400,
                detail="status must be NEEDS_REVISION, IN_PROGRESS, or DONE",
            )
        updated_assign = db.update_review_assignment_case(
            review_id=review_id,
            scenario_tag=payload.scenario_tag,
            status=target_status,
            internal_note=payload.internal_note,
            resolution_outcome=payload.resolution_outcome,
        )
        return {"status": "updated", "assignment": updated_assign}

    @app.post(
        "/api/v1/reviews/{review_id}/reply-draft",
        tags=["Customer Care"],
    )
    def create_reply_draft(
        review_id: str,
        scenario_tag: str = Query(default="real_shop"),
        mode: str = Query(default="template", description="'template' or 'llm'"),
        intent: str = Query(
            default="general",
            description="'general', 'apologize_exchange', 'guide_fix', or 'thank_you'",
        ),
        principal: AuthPrincipal = Depends(get_current_principal),
        reviewer: str = Depends(get_current_reviewer),
    ) -> dict[str, Any]:
        """13. Generate, verify, and persist a policy-compliant customer service reply draft."""
        assert_shop_access(principal, scenario_tag)
        norm_mode = mode.strip().lower()
        if norm_mode not in {"template", "llm"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="mode must be 'template' or 'llm'",
            )
        db = _get_db()
        assignment = _assert_cskh_case_writable(db, review_id, scenario_tag, principal)
        res = generate_customer_reply(
            review_id=review_id,
            scenario_tag=scenario_tag,
            mode=norm_mode,
            db=db,
            intent=intent,
        )
        if res.get("status") == "error":
            raise HTTPException(status_code=404, detail=res.get("message"))
        gr = res.get("guardrail_report") or {}
        reply_id = db.insert_review_reply(
            review_id=review_id,
            scenario_tag=scenario_tag,
            reply_text=str(res["reply_text"]),
            mode_used=str(res.get("mode_used", mode)),
            guardrail_passed=bool(gr.get("passed", res.get("guardrail_passed", True))),
            violations=list(gr.get("violations") or res.get("violations") or []),
            status="DRAFT",
            created_by=reviewer,
        )
        if assignment and assignment.get("status") == "OPEN":
            db.update_review_assignment_case(review_id, scenario_tag, status="IN_PROGRESS")
        record_reply_usage(db, scenario_tag, count=1)
        res["reply_id"] = reply_id
        res["status"] = "DRAFT"
        return res

    @app.get(
        "/api/v1/reviews/{review_id}/replies",
        tags=["Customer Care"],
    )
    def get_review_replies(
        review_id: str,
        scenario_tag: str = Query(default="real_shop"),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """17. Retrieve persisted customer service reply drafts for a review."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        replies = db.list_review_replies(review_id=review_id, scenario_tag=scenario_tag)
        return {
            "review_id": review_id,
            "scenario_tag": scenario_tag,
            "count": len(replies),
            "replies": replies,
        }

    @app.post(
        "/api/v1/reviews/replies/{reply_id}/status",
        tags=["Customer Care"],
    )
    def update_reply_status(
        reply_id: int,
        payload: ReviewReplyStatusRequest,
        request: Request,
        background_tasks: BackgroundTasks,
        principal: AuthPrincipal = Depends(get_current_principal),
        reviewer: str = Depends(get_current_reviewer),
    ) -> dict[str, Any]:
        """18. Transition customer reply status (DRAFT -> PENDING_APPROVAL/APPROVED -> SENT)."""
        valid_statuses = {"DRAFT", "PENDING_APPROVAL", "APPROVED", "SENT"}
        target_status = payload.status.strip().upper()
        if target_status not in valid_statuses:
            raise HTTPException(
                status_code=400,
                detail=f"status must be one of {sorted(valid_statuses)}",
            )
        logger.info("Reply %s status transition -> %s by %s", reply_id, target_status, reviewer)

        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            existing = conn.execute(
                "SELECT review_id, scenario_tag, status, reply_text, guardrail_passed, violations "
                "FROM review_replies WHERE id = ?",
                (reply_id,),
            ).fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail=f"Reply {reply_id} not found")
            rev_id_str = str(existing["review_id"])
            scen_str = str(existing["scenario_tag"])
            assert_shop_access(principal, scen_str)
            assignment = _assert_cskh_case_writable(db, rev_id_str, scen_str, principal)
            if (
                str(existing["status"] or "").upper() == "PENDING_APPROVAL"
                and target_status in {"APPROVED", "SENT"}
                and principal.role == "cskh"
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Phản hồi này đang chờ Chủ shop (Owner) phê duyệt trước khi gửi.",
                )
            if (
                principal.role == "cskh"
                and target_status in {"APPROVED", "SENT"}
                and assignment
                and assignment.get("require_owner_approval")
                and str(existing["status"] or "").upper() != "APPROVED"
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Ca này được Chủ shop đánh dấu bắt buộc phải duyệt trước khi gửi. "
                        "Vui lòng bấm 'Chuyển Owner duyệt'."
                    ),
                )
            neg_rows = conn.execute(
                "SELECT DISTINCT aspect FROM opinions "
                "WHERE review_id = ? AND scenario_tag = ? AND polarity = 'negative'",
                (existing["review_id"], existing["scenario_tag"]),
            ).fetchall()
            neg_aspects = [str(r["aspect"]) for r in neg_rows]

        shop_rec = db.get_pilot_shop(scen_str, include_secret=False)
        eff_plat = (
            normalize_shop_type(shop_rec["shop_type"])
            if shop_rec and shop_rec.get("shop_type")
            else None
        )
        with db.get_connection(read_only=True) as conn_plat:
            r_plat_row = conn_plat.execute(
                "SELECT platform FROM reviews WHERE review_id = ? AND scenario_tag = ?",
                (existing["review_id"], existing["scenario_tag"]),
            ).fetchone()
        rev_plat = (
            str(r_plat_row["platform"]).lower()
            if r_plat_row and r_plat_row["platform"]
            else (eff_plat or "shopee")
        )

        guardrail_passed: bool | None = None
        violations: list[str] | None = None
        if payload.reply_text is not None and payload.reply_text.strip():
            report = check_reply_guardrails(
                reply_text=payload.reply_text.strip(),
                negative_aspects=neg_aspects,
                platform=rev_plat,
            )
            guardrail_passed = report.passed
            violations = report.violations
            if not report.passed and target_status in {"APPROVED", "SENT"}:
                joined_viols = "; ".join(report.violations)
                raise HTTPException(
                    status_code=400,
                    detail=f"Nội dung phản hồi vi phạm quy tắc an toàn G1-G6: {joined_viols}",
                )
        elif target_status in {"APPROVED", "SENT"}:
            stored_passed = bool(existing["guardrail_passed"])
            recheck = check_reply_guardrails(
                reply_text=str(existing["reply_text"] or ""),
                negative_aspects=neg_aspects,
                platform=rev_plat,
            )
            if not stored_passed or not recheck.passed:
                existing_viols = existing["violations"]
                if isinstance(existing_viols, str):
                    try:
                        existing_viols = json.loads(existing_viols)
                    except Exception:
                        existing_viols = [existing_viols] if existing_viols else []
                viols = recheck.violations or (existing_viols or ["Chưa đạt quy tắc an toàn G1-G6"])
                raise HTTPException(
                    status_code=400,
                    detail=f"Nội dung phản hồi vi phạm quy tắc an toàn G1-G6: {'; '.join(viols)}",
                )

        updated = db.update_review_reply_status(
            reply_id=reply_id,
            status=target_status,
            reply_text=payload.reply_text,
            guardrail_passed=guardrail_passed,
            violations=violations,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Reply {reply_id} not found")

        if target_status == "SENT" and eff_plat == "website":
            cb_res = _dispatch_website_reply_webhook(
                db=db,
                slug=scen_str,
                review_id=rev_id_str,
                reply_text=str(updated.get("reply_text") or ""),
                reviewer=principal.email,
                reply_id=reply_id,
            )
            if cb_res is not None:
                refreshed = db.list_review_replies(rev_id_str, scen_str)
                matched_rep = next((x for x in refreshed if int(x["id"]) == reply_id), None)
                if matched_rep:
                    updated = matched_rep
                updated["website_delivery"] = cb_res
        elif target_status == "SENT" and payload.push_to_marketplace:
            has_conn = bool(
                rev_plat and db.get_marketplace_connection(scen_str, rev_plat, include_tokens=False)
            )
            if has_conn and updated.get("external_sync_status") != "PUSHED":
                queued_state = db.update_review_reply_external_sync(reply_id, "QUEUED", None)
                if queued_state:
                    updated["external_sync_status"] = queued_state["external_sync_status"]
                enqueue_background_job(
                    task_push_marketplace_reply,
                    background_tasks,
                    priority="critical",
                    reply_id=reply_id,
                    scenario_tag=str(existing["scenario_tag"]),
                )
                refreshed = db.list_review_replies(
                    str(existing["review_id"]), str(existing["scenario_tag"])
                )
                matched_rep = next((x for x in refreshed if int(x["id"]) == reply_id), None)
                if matched_rep:
                    updated = matched_rep

        if target_status == "PENDING_APPROVAL":
            if assignment:
                db.update_review_assignment_case(rev_id_str, scen_str, status="PENDING_APPROVAL")
            _notify_shop_owners(
                db=db,
                scenario_tag=scen_str,
                review_id=rev_id_str,
                event_type="APPROVAL_REQUESTED",
                title=f"{principal.full_name} gửi ca #{rev_id_str} chờ duyệt",
                body=str(updated.get("reply_text") or "")[:160],
            )
        elif target_status == "SENT":
            if assignment:
                db.update_review_assignment_case(rev_id_str, scen_str, status="DONE")
                if principal.role == "cskh":
                    _notify_shop_owners(
                        db=db,
                        scenario_tag=scen_str,
                        review_id=rev_id_str,
                        event_type="ASSIGNMENT_COMPLETED",
                        title=f"{principal.full_name} đã hoàn thành ca #{rev_id_str}",
                        body=str(updated.get("reply_text") or "")[:160],
                    )
                elif (
                    principal.role in {"owner", "admin"}
                    and assignment.get("assigned_to_user_id") is not None
                    and assignment.get("assigned_to_user_id") != principal.user_id
                ):
                    try:
                        db.create_notification(
                            recipient_user_id=int(assignment["assigned_to_user_id"]),
                            scenario_tag=scen_str,
                            review_id=rev_id_str,
                            event_type="ASSIGNMENT_COMPLETED",
                            title=f"Chủ shop đã duyệt & gửi phản hồi ca #{rev_id_str}",
                            body="",
                        )
                    except Exception:
                        pass

        if target_status in {"PENDING_APPROVAL", "APPROVED", "SENT"}:
            _record_audit(
                request,
                actor=principal.email,
                actor_role=principal.role,
                action=f"reply.{target_status.lower()}",
                scenario_tag=str(existing["scenario_tag"]),
                target_type="review_reply",
                target_id=str(reply_id),
                details={
                    "review_id": str(existing["review_id"]),
                    "external_sync_status": updated.get("external_sync_status", "LOCAL_ONLY"),
                },
            )
        return updated

    @app.post(
        "/api/v1/reviews/replies/{reply_id}/retry-push",
        tags=["Customer Care"],
    )
    def retry_push_reply_to_marketplace(
        reply_id: int,
        request: Request,
        background_tasks: BackgroundTasks,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Retry pushing an already approved/sent G1-G6 reply to Shopee or TikTok Shop."""
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            row = conn.execute(
                """
                SELECT rr.id, rr.review_id, rr.scenario_tag, rr.guardrail_passed,
                       rr.status, rr.external_sync_status, r.platform
                FROM review_replies rr
                JOIN reviews r
                  ON r.review_id = rr.review_id AND r.scenario_tag = rr.scenario_tag
                WHERE rr.id = ?
                """,
                (reply_id,),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Reply {reply_id} not found")
        slug = str(row["scenario_tag"])
        assert_shop_access(principal, slug)
        if not bool(row["guardrail_passed"]):
            raise HTTPException(
                status_code=400,
                detail="Phản hồi chưa đạt quy tắc an toàn G1-G6 nên không thể đẩy lên sàn.",
            )
        plat = str(row["platform"] or "").lower()
        if not db.get_marketplace_connection(slug, plat, include_tokens=False):
            raise HTTPException(
                status_code=400,
                detail=f"Gian hàng '{slug}' chưa kết nối tài khoản '{plat}'.",
            )
        if str(row["external_sync_status"] or "") == "PUSHED":
            return {"id": reply_id, "scenario_tag": slug, "external_sync_status": "PUSHED"}

        db.update_review_reply_external_sync(reply_id, "QUEUED", None)
        enqueue_background_job(
            task_push_marketplace_reply,
            background_tasks,
            priority="critical",
            reply_id=reply_id,
            scenario_tag=slug,
        )
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="reply.retry_push",
            scenario_tag=slug,
            target_type="review_reply",
            target_id=str(reply_id),
        )
        replies = db.list_review_replies(str(row["review_id"]), slug)
        matched = next((x for x in replies if int(x["id"]) == reply_id), None)
        return matched or {"id": reply_id, "scenario_tag": slug, "external_sync_status": "QUEUED"}

    @app.post("/api/v1/reviews/bulk-reply-draft", tags=["Customer Care"])
    def bulk_create_reply_drafts(
        payload: BulkReplyDraftRequest,
        principal: AuthPrincipal = Depends(get_current_principal),
        reviewer: str = Depends(get_current_reviewer),
    ) -> dict[str, Any]:
        """Generate and persist G1-G6 CSKH reply drafts for up to 50 reviews in one call."""
        assert_shop_access(principal, payload.scenario_tag)
        norm_mode = payload.mode.strip().lower()
        if norm_mode not in {"template", "llm"}:
            raise HTTPException(status_code=400, detail="mode must be 'template' or 'llm'")
        db = _get_db()
        results: list[dict[str, Any]] = []
        failed_ids: list[str] = []
        for rid in dict.fromkeys(r.strip() for r in payload.review_ids if r.strip()):
            try:
                _assert_cskh_case_writable(db, rid, payload.scenario_tag, principal)
            except HTTPException:
                failed_ids.append(rid)
                continue
            res = generate_customer_reply(
                review_id=rid,
                scenario_tag=payload.scenario_tag,
                mode=norm_mode,
                db=db,
            )
            if res.get("status") == "error":
                failed_ids.append(rid)
                continue
            gr = res.get("guardrail_report") or {}
            reply_id = db.insert_review_reply(
                review_id=rid,
                scenario_tag=payload.scenario_tag,
                reply_text=str(res["reply_text"]),
                mode_used=str(res.get("mode_used", norm_mode)),
                guardrail_passed=bool(gr.get("passed", True)),
                violations=list(gr.get("violations") or []),
                status="DRAFT",
                created_by=reviewer,
            )
            res["reply_id"] = reply_id
            res["status"] = "DRAFT"
            results.append(res)
        return {
            "scenario_tag": payload.scenario_tag,
            "created_count": len(results),
            "failed_ids": failed_ids,
            "drafts": results,
        }

    @app.post("/api/v1/reviews/replies/bulk-status", tags=["Customer Care"])
    def bulk_update_reply_status(
        payload: BulkReplyStatusRequest,
        request: Request,
        background_tasks: BackgroundTasks,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Approve or send up to 50 G1-G6 compliant CSKH replies in one batch."""
        assert_shop_access(principal, payload.scenario_tag)
        target_status = payload.status.strip().upper()
        if target_status not in {"APPROVED", "SENT"}:
            raise HTTPException(status_code=400, detail="status must be 'APPROVED' or 'SENT'")

        db = _get_db()
        updated_items: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        unique_ids = list(dict.fromkeys(payload.reply_ids))

        for rid_num in unique_ids:
            with db.get_connection(read_only=True) as conn:
                existing = conn.execute(
                    "SELECT rr.id, rr.review_id, rr.scenario_tag, rr.status, rr.reply_text, "
                    "rr.guardrail_passed, rr.external_sync_status, "
                    "r.platform, r.rating, r.anomaly_flags "
                    "FROM review_replies rr "
                    "JOIN reviews r "
                    "ON r.review_id = rr.review_id AND r.scenario_tag = rr.scenario_tag "
                    "WHERE rr.id = ?",
                    (rid_num,),
                ).fetchone()
                if not existing:
                    rejected.append({"reply_id": rid_num, "reason": "not_found"})
                    continue
                if str(existing["scenario_tag"]) != payload.scenario_tag:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Reply {rid_num} does not belong to shop '{payload.scenario_tag}'.",
                    )
                if (
                    str(existing["status"] or "").upper() == "PENDING_APPROVAL"
                    and principal.role == "cskh"
                ):
                    rejected.append(
                        {"reply_id": rid_num, "reason": "Đang chờ Chủ shop (Owner) phê duyệt"}
                    )
                    continue
                assign_b = db.get_review_assignment(
                    str(existing["review_id"]), payload.scenario_tag
                )
                if principal.role == "cskh" and assign_b:
                    if (
                        assign_b.get("assigned_to_user_id") is not None
                        and assign_b.get("status") != "DONE"
                        and principal.user_id is not None
                        and int(assign_b["assigned_to_user_id"]) != int(principal.user_id)
                    ):
                        rejected.append(
                            {
                                "reply_id": rid_num,
                                "reason": f"Đang giao cho {assign_b.get('assigned_to_name')}",
                            }
                        )
                        continue
                    if target_status == "SENT" and assign_b.get("require_owner_approval"):
                        rejected.append(
                            {
                                "reply_id": rid_num,
                                "reason": "Ca yêu cầu Chủ shop duyệt trước khi gửi",
                            }
                        )
                        continue
                if payload.safe_only:
                    rev_rating = int(existing["rating"] or 5)
                    raw_af_b = (
                        existing["anomaly_flags"] if "anomaly_flags" in existing.keys() else "[]"
                    )
                    try:
                        af_b = (
                            json.loads(raw_af_b or "[]")
                            if isinstance(raw_af_b, str)
                            else list(raw_af_b)
                        )
                    except Exception:
                        af_b = []
                    if rev_rating <= 3 or "HIDDEN_COMPLAINT" in af_b:
                        rejected.append(
                            {
                                "reply_id": rid_num,
                                "reason": "Không gửi hàng loạt đánh giá ≤3★ hoặc chê ẩn",
                            }
                        )
                        continue
                neg_rows = conn.execute(
                    "SELECT DISTINCT aspect FROM opinions "
                    "WHERE review_id = ? AND scenario_tag = ? AND polarity = 'negative'",
                    (existing["review_id"], existing["scenario_tag"]),
                ).fetchall()
                neg_aspects = [str(r["aspect"]) for r in neg_rows]

            rev_plat = str(existing["platform"] or "").lower()
            shop_rec_b = db.get_pilot_shop(payload.scenario_tag, include_secret=False)
            eff_plat_b = (
                normalize_shop_type(shop_rec_b["shop_type"])
                if shop_rec_b and shop_rec_b.get("shop_type")
                else rev_plat or "shopee"
            )
            recheck = check_reply_guardrails(
                reply_text=str(existing["reply_text"] or ""),
                negative_aspects=neg_aspects,
                platform=rev_plat or eff_plat_b,
            )
            if not bool(existing["guardrail_passed"]) or not recheck.passed:
                rejected.append(
                    {
                        "reply_id": rid_num,
                        "reason": "; ".join(recheck.violations) or "G1-G6 failed",
                    }
                )
                continue

            upd = db.update_review_reply_status(reply_id=rid_num, status=target_status)
            if not upd:
                rejected.append({"reply_id": rid_num, "reason": "update_failed"})
                continue

            if target_status == "SENT" and assign_b:
                db.update_review_assignment_case(
                    str(existing["review_id"]), payload.scenario_tag, status="DONE"
                )

            if target_status == "SENT" and eff_plat_b == "website":
                _dispatch_website_reply_webhook(
                    db=db,
                    slug=payload.scenario_tag,
                    review_id=str(existing["review_id"]),
                    reply_text=str(upd.get("reply_text") or ""),
                    reviewer=principal.email,
                    reply_id=rid_num,
                )
            elif target_status == "SENT" and payload.push_to_marketplace:
                has_conn = bool(
                    rev_plat
                    and db.get_marketplace_connection(
                        payload.scenario_tag, rev_plat, include_tokens=False
                    )
                )
                if has_conn and upd.get("external_sync_status") != "PUSHED":
                    db.update_review_reply_external_sync(rid_num, "QUEUED", None)
                    upd["external_sync_status"] = "QUEUED"
                    enqueue_background_job(
                        task_push_marketplace_reply,
                        background_tasks,
                        priority="critical",
                        reply_id=rid_num,
                        scenario_tag=payload.scenario_tag,
                    )
            updated_items.append(upd)

        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action=f"reply.bulk_{target_status.lower()}",
            scenario_tag=payload.scenario_tag,
            target_type="review_reply",
            details={"updated_count": len(updated_items), "rejected_count": len(rejected)},
        )
        return {
            "scenario_tag": payload.scenario_tag,
            "updated_count": len(updated_items),
            "rejected_count": len(rejected),
            "updated": updated_items,
            "rejected": rejected,
        }

    @app.post("/api/v1/reviews/auto-reply-5star", tags=["Customer Care"])
    def trigger_auto_reply_5star(
        payload: AutoReply5StarRequest,
        request: Request,
        background_tasks: BackgroundTasks,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Auto-reply clean 5-star reviews passing G1-G6 and optionally push to marketplace."""
        assert_shop_access(principal, payload.scenario_tag)
        db = _get_db()
        res = auto_reply_eligible_five_star_reviews(
            db=db,
            scenario_tag=payload.scenario_tag,
            review_ids=payload.review_ids,
            limit=payload.limit,
            actor=principal.email,
        )
        queued_push = 0
        if payload.push_to_marketplace and res.get("created_reply_ids"):
            conns = db.list_marketplace_connections(
                scenario_tag=payload.scenario_tag, include_tokens=False
            )
            connected_plats = {c["platform"] for c in conns}
            if connected_plats:
                for rep_id in res["created_reply_ids"]:
                    with db.get_connection(read_only=True) as conn:
                        rrow = conn.execute(
                            "SELECT r.platform FROM review_replies rr "
                            "JOIN reviews r "
                            "ON r.review_id = rr.review_id AND r.scenario_tag = rr.scenario_tag "
                            "WHERE rr.id = ?",
                            (rep_id,),
                        ).fetchone()
                    if rrow and str(rrow["platform"]).lower() in connected_plats:
                        db.update_review_reply_external_sync(rep_id, "QUEUED", None)
                        enqueue_background_job(
                            task_push_marketplace_reply,
                            background_tasks,
                            priority="critical",
                            reply_id=rep_id,
                            scenario_tag=payload.scenario_tag,
                        )
                        queued_push += 1

        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="reply.auto_5star",
            scenario_tag=payload.scenario_tag,
            target_type="review_reply",
            details={
                "replied_count": res["replied_count"],
                "skipped_count": res["skipped_count"],
                "queued_push": queued_push,
            },
        )
        return {**res, "queued_push_count": queued_push}

    # 14. Action Intervention Impact
    @app.get(
        "/api/v1/actions/{action_id}/impact",
        tags=["Actions"],
    )
    def measure_action_impact(
        action_id: int,
        window_days: int = Query(default=30, ge=1, le=365),
        since: str | None = Query(default=None),
        min_n: int = Query(default=3, ge=1, le=1000),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """14. Measure pre vs post intervention sentiment for aspects targeted by action."""
        db = _get_db()
        with db.get_connection(read_only=True) as conn:
            act_row = conn.execute(
                "SELECT scenario_tag FROM actions WHERE id = ?", (action_id,)
            ).fetchone()
        if not act_row:
            raise HTTPException(status_code=404, detail=f"Action {action_id} not found.")
        assert_shop_access(principal, str(act_row["scenario_tag"]))
        impact = get_action_impact(
            action_id=action_id,
            window_days=window_days,
            since=since,
            min_n=min_n,
            db=db,
        )
        if impact.get("status") == "action_not_found":
            raise HTTPException(status_code=404, detail=f"Action {action_id} not found.")
        return impact

    # 15. Report Export (Excel / HTML)
    @app.get(
        "/api/v1/reports/export",
        tags=["Reports"],
    )
    def export_report(
        request: Request,
        scenario_tag: str = Query(default="real_shop"),
        format: str = Query(default="xlsx", description="'xlsx' or 'html'"),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> Response:
        """15. Export executive multi-tab Excel workbook (.xlsx) or printable HTML report."""
        assert_shop_access(principal, scenario_tag)
        db = _get_db()
        fmt = format.strip().lower()
        safe_tag = re.sub(r"[^a-zA-Z0-9_\-]", "_", scenario_tag)[:64]
        if fmt in ("xlsx", "excel"):
            xlsx_bytes = build_excel_report(scenario_tag=scenario_tag, db=db)
            _record_audit(
                request,
                actor=principal.email,
                actor_role=principal.role,
                action="report.export",
                scenario_tag=scenario_tag,
                target_type="report",
                target_id=fmt,
            )
            filename = f"EcomReview_Report_{safe_tag}.xlsx"
            return Response(
                content=xlsx_bytes,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        if fmt in ("html", "htm"):
            html_text = build_html_report(scenario_tag=scenario_tag, db=db)
            _record_audit(
                request,
                actor=principal.email,
                actor_role=principal.role,
                action="report.export",
                scenario_tag=scenario_tag,
                target_type="report",
                target_id=fmt,
            )
            return Response(
                content=html_text,
                media_type="text/html; charset=utf-8",
            )
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{format}'. Choose from 'xlsx' or 'html'.",
        )

    # 16. Multi-channel Registry & SME CSV Presets
    @app.get("/api/v1/channels", tags=["Pilot Management"])
    def get_supported_channels() -> dict[str, Any]:
        """Return canonical supported customer feedback channels."""
        return {"channels": list_channels()}

    @app.get("/api/v1/reviews/import-presets", tags=["Ingestion"])
    def get_csv_import_presets() -> dict[str, Any]:
        """Return supported Vietnamese SME CSV/Excel import preset metadata."""
        return {"presets": list_import_presets()}

    @app.get("/api/v1/reviews/import-template", tags=["Ingestion"])
    def download_csv_import_template(preset: str = Query(default="generic")) -> Response:
        """Download a UTF-8 BOM CSV sample template for a chosen SME import preset."""
        safe_preset = re.sub(r"[^a-zA-Z0-9_-]", "_", preset.strip().lower()) or "generic"
        csv_bytes = build_import_template_csv(safe_preset)
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="ecomreview_template_{safe_preset}.csv"'
                )
            },
        )

    # 17. Marketing Asset Generator (Stage 3)
    @app.get("/api/v1/actions/{action_id}/assets", tags=["Actions"])
    def list_action_marketing_assets(
        action_id: int,
        scenario_tag: str = Query(default="real_shop"),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """List generated marketing assets for an action proposal."""
        assert_shop_access(principal, scenario_tag)
        assets = _get_db().list_marketing_assets(scenario_tag=scenario_tag, action_id=action_id)
        return {"action_id": action_id, "scenario_tag": scenario_tag, "assets": assets}

    @app.post("/api/v1/actions/{action_id}/assets", tags=["Actions"])
    async def generate_action_marketing_assets(
        action_id: int,
        payload: GenerateMarketingAssetsRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Generate ready-to-use Vietnamese marketing copy grounded in an ActionProposal."""
        assert_shop_access(principal, payload.scenario_tag)
        db = _get_db()
        try:
            assets = await run_in_threadpool(
                generate_marketing_assets_for_action,
                db=db,
                action_id=action_id,
                scenario_tag=payload.scenario_tag,
                asset_types=payload.asset_types,
                channel=payload.channel,
                created_by=principal.email,
            )
        except ValueError as ve:
            raise HTTPException(status_code=404, detail=str(ve)) from ve
        _record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="action.generate_marketing_assets",
            scenario_tag=payload.scenario_tag,
            target_type="action",
            target_id=str(action_id),
            details={"count": len(assets), "channel": payload.channel},
        )
        return {"action_id": action_id, "scenario_tag": payload.scenario_tag, "assets": assets}

    @app.patch("/api/v1/marketing-assets/{asset_id}", tags=["Actions"])
    def update_action_marketing_asset(
        asset_id: int,
        payload: UpdateMarketingAssetRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Update status, title, or content of a generated marketing asset."""
        assert_shop_access(principal, payload.scenario_tag)
        if payload.status is not None and payload.status.strip().upper() not in {
            "DRAFT",
            "APPROVED",
            "PUBLISHED",
        }:
            raise HTTPException(
                status_code=400, detail="status must be DRAFT, APPROVED, or PUBLISHED."
            )
        updated = _get_db().update_marketing_asset(
            asset_id=asset_id,
            scenario_tag=payload.scenario_tag,
            status=payload.status,
            title=scrub_pii(payload.title) if payload.title is not None else None,
            content=scrub_pii(payload.content) if payload.content is not None else None,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Marketing asset {asset_id} not found.")
        return updated

    register_channel_analytics_routes(app, _get_db)
    register_facebook_routes(app, _get_db, _record_audit)
    register_website_bridge_routes(
        app,
        _get_db,
        _record_audit,
        _validate_analyzer_method,
        http_post_fn=lambda *a, **kw: requests.post(*a, **kw),
        http_get_fn=lambda *a, **kw: requests.get(*a, **kw),
    )
    register_offline_and_cskh_routes(app, _get_db)

    return app


app = create_app()

# CreBy: MenBoyBMN
