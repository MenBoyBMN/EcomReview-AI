"""Website 2-Way REST API Bridge (Pull, Push, HMAC Webhook Callback & Delivery Logs)."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import requests  # noqa: F401
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import AliasChoices, BaseModel, Field

from ecomreview.api.routers import sign_hmac_sha256
from ecomreview.api.security_deps import (
    AuthPrincipal,
    assert_shop_access,
    get_current_principal,
    require_roles,
)
from ecomreview.channels import normalize_shop_type
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import ingest_review_batch
from ecomreview.security import validate_webhook_url


class WebsiteBridgeConfigRequest(BaseModel):
    """Configure 2-way REST API Pull + Reply Webhook HMAC for a Website shop."""

    pull_url: str | None = Field(
        default=None,
        max_length=500,
        validation_alias=AliasChoices("pull_url", "pull_reviews_url"),
    )
    pull_auth_header: str | None = Field(default=None, max_length=500)
    pull_headers: dict[str, str] | None = None
    reply_webhook_url: str | None = Field(default=None, max_length=500)
    reply_webhook_secret: str | None = Field(
        default=None,
        max_length=200,
        validation_alias=AliasChoices("reply_webhook_secret", "webhook_secret"),
    )
    regenerate_secret: bool = False
    pull_field_map: dict[str, str] | None = Field(
        default=None,
        validation_alias=AliasChoices("pull_field_map", "field_map_json"),
    )
    auto_push_reply: bool | None = None


class BridgeReviewItem(BaseModel):
    """Flexible review payload accepted from external Website REST bridges."""

    review_id: str | None = None
    product: str = ""
    variation: str = ""
    rating: int | None = Field(default=5, ge=1, le=5)
    text: str = Field(
        min_length=1, max_length=1500, validation_alias=AliasChoices("text", "text_raw")
    )
    author: str | None = None
    created_at: str | None = None


class BridgeReviewsUploadRequest(BaseModel):
    """Push-mode review batch from an owner's Website backend."""

    reviews: list[BridgeReviewItem] = Field(min_length=1, max_length=1000)
    analyzer_method: str = "auto"


class WebsiteBridgeTestRequest(BaseModel):
    """Test Website pull URL and/or signed reply webhook endpoint."""

    test_pull: bool = True
    test_webhook: bool = True


def register_website_bridge_routes(
    app: FastAPI,
    get_db: Callable[[], DatabaseManager],
    record_audit: Callable[..., None],
    validate_analyzer_method: Callable[[str], str],
    http_post_fn: Callable[..., Any],
    http_get_fn: Callable[..., Any],
) -> None:
    """Register Website 2-way REST bridge settings, test, pull, push, and delivery retry routes."""

    # --- Website 2-Way REST API Bridge & Reply Webhook Callback ---
    @app.get("/api/v1/shops/{slug}/website-bridge", tags=["Website Bridge"])
    def get_website_bridge_settings(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Return Website 2-way REST API endpoints, field map, and masked webhook secrets."""
        assert_shop_access(principal, slug)
        db = get_db()
        shop = db.get_pilot_shop(slug, include_secret=False)
        if not shop or normalize_shop_type(shop.get("shop_type")) != "website":
            raise HTTPException(status_code=404, detail=f"Website shop '{slug}' not found")
        cfg = db.get_website_bridge_config(slug, include_secrets=False) or {
            "scenario_tag": slug,
            "pull_url": "",
            "pull_headers_configured": False,
            "pull_field_map": {},
            "reply_webhook_url": "",
            "reply_webhook_secret_configured": False,
            "auto_push_reply": True,
            "last_pull_at": None,
            "last_pull_status": "NEVER",
        }
        return {
            **cfg,
            "bridge_endpoints": {
                "push_reviews": f"/api/v1/bridge/{slug}/reviews",
                "pull_replies": f"/api/v1/bridge/{slug}/replies",
            },
        }

    @app.put("/api/v1/shops/{slug}/website-bridge", tags=["Website Bridge"])
    def update_website_bridge_settings(
        slug: str,
        payload: WebsiteBridgeConfigRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Configure Website pull endpoint, reply webhook URL (SSRF-validated), and HMAC secret."""
        assert_shop_access(principal, slug)
        db = get_db()
        shop = db.get_pilot_shop(slug, include_secret=False)
        if not shop or normalize_shop_type(shop.get("shop_type")) != "website":
            raise HTTPException(status_code=404, detail=f"Website shop '{slug}' not found")
        for url_cand in (payload.pull_url, payload.reply_webhook_url):
            if url_cand and url_cand.strip():
                try:
                    validate_webhook_url(url_cand.strip())
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

        eff_headers = payload.pull_headers
        if eff_headers is None and payload.pull_auth_header is not None:
            hdr_val = payload.pull_auth_header.strip()
            eff_headers = {"Authorization": hdr_val} if hdr_val else {}

        eff_secret = (
            secrets.token_hex(24)
            if payload.regenerate_secret
            else (
                payload.reply_webhook_secret if payload.reply_webhook_secret is not None else None
            )
        )
        saved = db.upsert_website_bridge_config(
            slug,
            pull_url=payload.pull_url,
            pull_headers=eff_headers,
            pull_field_map=payload.pull_field_map,
            reply_webhook_url=payload.reply_webhook_url,
            reply_webhook_secret=eff_secret,
            auto_push_reply=payload.auto_push_reply,
        )
        record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="website_bridge.update",
            scenario_tag=slug,
            target_type="website_bridge",
            target_id=slug,
        )
        out = {**saved}
        if payload.regenerate_secret:
            out["new_webhook_secret"] = eff_secret
        return out

    @app.post("/api/v1/shops/{slug}/website-bridge/test", tags=["Website Bridge"])
    def test_website_bridge_connection(
        slug: str,
        payload: WebsiteBridgeTestRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Ping configured Website Pull URL and/or signed HMAC Reply Webhook URL."""
        assert_shop_access(principal, slug)
        db = get_db()
        cfg = db.get_website_bridge_config(slug, include_secrets=True)
        if not cfg:
            raise HTTPException(
                status_code=404, detail="Chưa cấu hình Website Bridge cho shop này."
            )
        report: dict[str, Any] = {"scenario_tag": slug}

        if payload.test_pull and cfg.get("pull_url"):
            try:
                validate_webhook_url(str(cfg["pull_url"]))
                t0 = time.monotonic()
                resp = http_get_fn(
                    str(cfg["pull_url"]), headers=cfg.get("pull_headers") or {}, timeout=8
                )
                report["pull_test"] = {
                    "ok": 200 <= resp.status_code < 300,
                    "http_status": resp.status_code,
                    "latency_ms": round((time.monotonic() - t0) * 1000, 1),
                }
            except Exception as exc:
                report["pull_test"] = {"ok": False, "error": str(exc)[:200]}

        if payload.test_webhook and cfg.get("reply_webhook_url"):
            try:
                wh_url = str(cfg["reply_webhook_url"])
                validate_webhook_url(wh_url)
                ping_body = json.dumps(
                    {
                        "event": "bridge.ping",
                        "shop_slug": slug,
                        "sent_at": datetime.now(timezone.utc).isoformat(),
                    }
                ).encode("utf-8")
                hdrs = {"Content-Type": "application/json", "X-EcomReview-Event": "bridge.ping"}
                if cfg.get("reply_webhook_secret"):
                    hdrs["X-EcomReview-Signature"] = sign_hmac_sha256(
                        str(cfg["reply_webhook_secret"]), ping_body
                    )
                t0 = time.monotonic()
                resp = http_post_fn(wh_url, data=ping_body, headers=hdrs, timeout=8)
                report["webhook_test"] = {
                    "ok": 200 <= resp.status_code < 300,
                    "http_status": resp.status_code,
                    "latency_ms": round((time.monotonic() - t0) * 1000, 1),
                }
            except Exception as exc:
                report["webhook_test"] = {"ok": False, "error": str(exc)[:200]}

        return report

    @app.post("/api/v1/shops/{slug}/website-bridge/pull", tags=["Website Bridge"])
    def pull_reviews_from_website_bridge(
        slug: str,
        analyzer_method: str = Query(default="auto"),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Pull JSON reviews from owner's configured REST endpoint and run ABSA analysis."""
        assert_shop_access(principal, slug)
        validate_analyzer_method(analyzer_method)
        db = get_db()
        cfg = db.get_website_bridge_config(slug, include_secrets=True)
        if not cfg or not str(cfg.get("pull_url") or "").strip():
            raise HTTPException(status_code=400, detail="Chưa cấu hình Pull Reviews URL.")
        pull_url = str(cfg["pull_url"]).strip()
        try:
            validate_webhook_url(pull_url)
            resp = http_get_fn(pull_url, headers=cfg.get("pull_headers") or {}, timeout=15)
            resp.raise_for_status()
            raw_json = resp.json()
        except ValueError as ssrf_exc:
            db.update_website_bridge_pull_status(slug, f"BLOCKED: {ssrf_exc}")
            raise HTTPException(status_code=400, detail=str(ssrf_exc)) from ssrf_exc
        except Exception as exc:
            db.update_website_bridge_pull_status(slug, f"ERROR: {str(exc)[:100]}")
            raise HTTPException(status_code=502, detail=f"Pull failed: {exc}") from exc

        rows = (
            raw_json
            if isinstance(raw_json, list)
            else list((raw_json or {}).get("data") or (raw_json or {}).get("reviews") or [])
        )
        fmap = cfg.get("pull_field_map") or {}
        id_k = fmap.get("review_id", "review_id")
        txt_k = fmap.get("text", "text")
        rat_k = fmap.get("rating", "rating")
        prod_k = fmap.get("product", "product")
        date_k = fmap.get("created_at", "created_at")

        mapped: list[dict[str, Any]] = []
        for it in rows[:1000]:
            if not isinstance(it, dict):
                continue
            txt = str(it.get(txt_k) or it.get("comment") or it.get("content") or "").strip()
            if not txt:
                continue
            mapped.append(
                {
                    "review_id": str(it.get(id_k) or it.get("id") or "") or None,
                    "platform": "website",
                    "shop": slug,
                    "product": str(it.get(prod_k) or ""),
                    "rating": it.get(rat_k),
                    "text": txt,
                    "created_at": str(it.get(date_k) or "")[:10] or None,
                    "source": "website_pull",
                }
            )
        if not mapped:
            db.update_website_bridge_pull_status(slug, "OK (0 new)")
            return {"scenario_tag": slug, "pulled_count": 0, "inserted_count": 0}
        res = ingest_review_batch(
            db=db,
            reviews=mapped,
            scenario_tag=slug,
            analyzer_method=analyzer_method,
            shop_type="website",
        )
        db.update_website_bridge_pull_status(slug, f"OK ({res.get('inserted_count', 0)} rows)")
        return {"scenario_tag": slug, "pulled_count": len(mapped), **res}

    @app.get("/api/v1/shops/{slug}/website-bridge/delivery-logs", tags=["Website Bridge"])
    def list_website_delivery_logs(
        slug: str,
        limit: int = Query(default=50, ge=1, le=200),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """List outgoing Website reply callback delivery attempts."""
        assert_shop_access(principal, slug)
        logs = get_db().list_reply_delivery_logs(slug, limit=limit)
        return {"scenario_tag": slug, "logs": logs}

    @app.post(
        "/api/v1/shops/{slug}/website-bridge/delivery-logs/{log_id}/retry",
        tags=["Website Bridge"],
    )
    def retry_website_delivery_log(
        slug: str,
        log_id: int,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Retry a failed outgoing Website reply webhook callback."""
        assert_shop_access(principal, slug)
        db = get_db()
        log_row = db.get_reply_delivery_log(slug, log_id)
        if not log_row:
            raise HTTPException(status_code=404, detail=f"Delivery log {log_id} not found")
        cfg = db.get_website_bridge_config(slug, include_secrets=True)
        target_url = str(
            (cfg or {}).get("reply_webhook_url") or log_row.get("target_url") or ""
        ).strip()
        if not target_url:
            raise HTTPException(status_code=400, detail="Missing reply_webhook_url")

        replies = db.list_review_replies(str(log_row["review_id"]), slug)
        rep_match = next(
            (
                r
                for r in replies
                if log_row.get("reply_id") and int(r["id"]) == int(log_row["reply_id"])
            ),
            replies[0] if replies else None,
        )
        reply_text = str((rep_match or {}).get("reply_text") or "")
        payload_dict = {
            "event": "reply.sent",
            "shop_slug": slug,
            "review_id": log_row["review_id"],
            "reply_id": log_row.get("reply_id"),
            "reply_text": reply_text,
            "sent_by": principal.email,
            "retried_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            validate_webhook_url(target_url)
            body_bytes = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
            hdrs = {"Content-Type": "application/json", "X-EcomReview-Event": "reply.sent"}
            secret_plain = str((cfg or {}).get("reply_webhook_secret") or "").strip()
            if secret_plain:
                hdrs["X-EcomReview-Signature"] = sign_hmac_sha256(secret_plain, body_bytes)
            resp = http_post_fn(target_url, data=body_bytes, headers=hdrs, timeout=8)
            snip = (resp.text or "")[:200]
            if 200 <= resp.status_code < 300:
                updated_log = db.update_reply_delivery_log(
                    log_id,
                    status="SENT",
                    http_status=resp.status_code,
                    error_message="",
                    response_snippet=snip,
                )
                if log_row.get("reply_id"):
                    db.update_review_reply_external_sync(int(log_row["reply_id"]), "PUSHED", None)
                return {"status": "SENT", "log": updated_log}
            err_msg = f"HTTP {resp.status_code}: {snip[:160]}"
            updated_log = db.update_reply_delivery_log(
                log_id,
                status="FAILED",
                http_status=resp.status_code,
                error_message=err_msg,
                response_snippet=snip,
            )
            return {"status": "FAILED", "log": updated_log}
        except Exception as exc:
            updated_log = db.update_reply_delivery_log(
                log_id, status="FAILED", http_status=None, error_message=str(exc)[:200]
            )
            return {"status": "FAILED", "log": updated_log}

    @app.post("/api/v1/bridge/{slug}/reviews", tags=["Website Bridge"])
    def bridge_push_website_reviews(
        slug: str,
        payload: BridgeReviewsUploadRequest,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Developer REST Bridge endpoint (X-API-Key or JWT) to push Website reviews."""
        assert_shop_access(principal, slug)
        if principal.auth_type != "api_key" and principal.role not in {"admin", "owner"}:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        validate_analyzer_method(payload.analyzer_method)
        db = get_db()
        shop = db.get_pilot_shop(slug, include_secret=False)
        if not shop or normalize_shop_type(shop.get("shop_type")) != "website":
            raise HTTPException(
                status_code=400,
                detail="Bridge REST API chỉ khả dụng cho gian hàng loại 'website'.",
            )
        review_dicts = []
        for idx, item in enumerate(payload.reviews):
            review_dicts.append(
                {
                    "review_id": item.review_id or f"web_{slug}_{secrets.token_hex(4)}_{idx}",
                    "platform": "website",
                    "shop": str(shop.get("name") or slug),
                    "product": item.product,
                    "variation": item.variation,
                    "rating": item.rating,
                    "text": item.text,
                    "created_at": item.created_at,
                    "source": "website_api",
                }
            )
        ingest_res = ingest_review_batch(
            db=db,
            reviews=review_dicts,
            scenario_tag=slug,
            analyzer_method=payload.analyzer_method,
            shop_type="website",
        )
        return {"scenario_tag": slug, "status": "completed", **ingest_res}

    @app.get("/api/v1/bridge/{slug}/replies", tags=["Website Bridge"])
    def bridge_pull_website_replies(
        slug: str,
        since: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Developer REST Bridge endpoint allowing Websites to pull SENT CSKH replies."""
        assert_shop_access(principal, slug)
        db = get_db()
        shop = db.get_pilot_shop(slug, include_secret=False)
        if not shop or normalize_shop_type(shop.get("shop_type")) != "website":
            raise HTTPException(
                status_code=400,
                detail="Bridge REST API chỉ khả dụng cho gian hàng loại 'website'.",
            )
        replies = db.list_bridge_replies_for_pull(slug, since=since, status="SENT", limit=limit)
        return {"scenario_tag": slug, "count": len(replies), "replies": replies}


# CreBy: MenBoyBMN
