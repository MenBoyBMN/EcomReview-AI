"""Offline Store Branches, Counter QR SVG, Public Feedback & CSKH Templates/Export router."""

from __future__ import annotations

import csv
import io
import os
import secrets
from collections.abc import Callable
from typing import Any

import openpyxl
import segno
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ecomreview.api.rate_limit import client_ip_from_request, rate_limiter
from ecomreview.api.security_deps import AuthPrincipal, assert_shop_access, require_roles
from ecomreview.channels import normalize_shop_type
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import ingest_review_batch
from ecomreview.security import scrub_pii


class OfflineBranchCreateRequest(BaseModel):
    """Create a physical branch + QR token for an Offline Store shop."""

    branch_name: str = Field(min_length=1, max_length=120)
    address: str = Field(default="", max_length=300)


class OfflineBranchUpdateRequest(BaseModel):
    """Update offline branch name, address, or active toggle."""

    branch_name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=300)
    is_active: bool | None = None


class PublicFeedbackSubmitRequest(BaseModel):
    """Customer submission on an Offline Store Counter QR feedback page."""

    rating: int = Field(ge=1, le=5)
    text: str = Field(min_length=2, max_length=1500)
    customer_contact: str | None = Field(default=None, max_length=120)
    customer_name: str | None = Field(default=None, max_length=120)


class ReplyTemplateCreateRequest(BaseModel):
    """Create a reusable CSKH quick reply template snippet."""

    title: str = Field(min_length=1, max_length=120)
    category: str = Field(default="general", max_length=60)
    content: str = Field(min_length=5, max_length=1000)
    shop_type: str | None = None


class ReplyTemplateUpdateRequest(BaseModel):
    """Edit an existing CSKH quick reply template snippet."""

    title: str | None = Field(default=None, min_length=1, max_length=120)
    category: str | None = Field(default=None, max_length=60)
    content: str | None = Field(default=None, min_length=5, max_length=1000)


def register_offline_and_cskh_routes(
    app: FastAPI,
    get_db: Callable[[], DatabaseManager],
) -> None:
    """Register Offline Store branches/QR/public feedback and CSKH reply export/templates routes."""

    # --- Offline Store Branches, Counter QR SVG & Public Feedback ---
    @app.get("/api/v1/shops/{slug}/branches", tags=["Offline Store"])
    def list_shop_offline_branches(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """List physical store branches and their QR tokens."""
        assert_shop_access(principal, slug)
        return {"scenario_tag": slug, "branches": get_db().list_offline_branches(slug)}

    @app.post("/api/v1/shops/{slug}/branches", tags=["Offline Store"], status_code=201)
    def create_shop_offline_branch(
        slug: str,
        payload: OfflineBranchCreateRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Create a physical branch for an Offline Store shop."""
        assert_shop_access(principal, slug)
        db = get_db()
        shop = db.get_pilot_shop(slug, include_secret=False)
        if not shop or normalize_shop_type(shop.get("shop_type")) != "offline_store":
            raise HTTPException(
                status_code=400,
                detail="Chỉ gian hàng loại Cửa hàng Offline mới tạo được chi nhánh.",
            )
        return db.create_offline_branch(
            slug, name=payload.branch_name.strip(), address=payload.address.strip()
        )

    @app.patch("/api/v1/shops/{slug}/branches/{branch_id}", tags=["Offline Store"])
    def update_shop_offline_branch(
        slug: str,
        branch_id: int,
        payload: OfflineBranchUpdateRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Update branch details or toggle QR form availability."""
        assert_shop_access(principal, slug)
        updated = get_db().update_offline_branch(
            slug,
            branch_id,
            name=payload.branch_name.strip() if payload.branch_name is not None else None,
            address=payload.address.strip() if payload.address is not None else None,
            is_active=payload.is_active,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Branch {branch_id} not found")
        return updated

    @app.delete("/api/v1/shops/{slug}/branches/{branch_id}", tags=["Offline Store"])
    def delete_shop_offline_branch(
        slug: str,
        branch_id: int,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Delete a physical branch from an Offline Store shop."""
        assert_shop_access(principal, slug)
        ok = get_db().delete_offline_branch(slug, branch_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Branch {branch_id} not found")
        return {"deleted": True, "branch_id": branch_id}

    @app.get("/api/v1/shops/{slug}/branches/{branch_id}/qr.svg", tags=["Offline Store"])
    def get_offline_branch_qr_svg(
        slug: str,
        branch_id: int,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> Response:
        """Render printable Counter QR SVG linking to the branch's public feedback form."""
        assert_shop_access(principal, slug)
        branch = get_db().get_offline_branch_by_id(slug, branch_id)
        if not branch:
            raise HTTPException(status_code=404, detail=f"Branch {branch_id} not found")
        pub_origin = os.getenv("ECOMREVIEW_PUBLIC_ORIGIN", "").strip().rstrip("/") or str(
            request.base_url
        ).rstrip("/")
        feedback_url = f"{pub_origin}/feedback/{branch['qr_token']}"
        qr = segno.make(feedback_url, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=6, border=2, xmldecl=True)
        return Response(
            content=buf.getvalue(),
            media_type="image/svg+xml",
            headers={
                "Content-Disposition": f'inline; filename="qr_{slug}_{branch_id}.svg"',
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/v1/public/feedback/{qr_token}", tags=["Public Feedback"])
    def get_public_feedback_branch_info(qr_token: str, request: Request) -> dict[str, Any]:
        """Public metadata lookup for an Offline Store Counter QR scan."""
        rate_limiter.check(
            f"pub_qr_get:{client_ip_from_request(request)}", max_requests=60, window_seconds=60
        )
        db = get_db()
        branch = db.get_offline_branch_by_qr(qr_token.strip())
        if not branch or not branch.get("is_active"):
            raise HTTPException(
                status_code=404, detail="Mã QR góp ý không hợp lệ hoặc đã tạm ngưng."
            )
        shop = db.get_pilot_shop(str(branch["scenario_tag"]), include_secret=False)
        return {
            "shop_slug": branch["scenario_tag"],
            "shop_name": str((shop or {}).get("name") or branch["scenario_tag"]),
            "branch_name": branch["name"],
            "address": branch["address"],
        }

    @app.post("/api/v1/public/feedback/{qr_token}", tags=["Public Feedback"], status_code=201)
    def submit_public_feedback(
        qr_token: str,
        payload: PublicFeedbackSubmitRequest,
        request: Request,
    ) -> dict[str, Any]:
        """Accept customer walk-in feedback submitted from a Counter QR form."""
        rate_limiter.check(
            f"pub_qr_post:{client_ip_from_request(request)}", max_requests=20, window_seconds=60
        )
        db = get_db()
        branch = db.get_offline_branch_by_qr(qr_token.strip())
        if not branch or not branch.get("is_active"):
            raise HTTPException(
                status_code=404, detail="Mã QR góp ý không hợp lệ hoặc đã tạm ngưng."
            )
        slug = str(branch["scenario_tag"])
        shop = db.get_pilot_shop(slug, include_secret=False)
        contact_clean = (payload.customer_contact or "").strip()[:120] or None
        rid = f"qr_{secrets.token_hex(6)}"
        review_item = {
            "review_id": rid,
            "platform": "offline_store",
            "shop": str((shop or {}).get("name") or slug),
            "product": str((payload.customer_name or "").strip()[:80] or "Góp ý tại quầy"),
            "branch_name": str(branch["name"]),
            "customer_contact": contact_clean,
            "rating": payload.rating,
            "text": payload.text.strip(),
            "source": "qr_form",
        }
        res = ingest_review_batch(
            db=db,
            reviews=[review_item],
            scenario_tag=slug,
            analyzer_method="auto",
            shop_type="offline_store",
        )
        return {
            "status": "thank_you",
            "review_id": rid,
            "branch_name": branch["name"],
            "inserted_count": int(res.get("inserted_count") or 0),
        }

    # --- CSKH Reply Export & Quick Reply Templates ---
    @app.get("/api/v1/shops/{slug}/replies/export", tags=["Customer Care"])
    def export_shop_replies(
        slug: str,
        format: str = Query(default="csv"),
        limit: int = Query(default=500, ge=1, le=2000),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> Response:
        """Download CSKH reply scripts/responses as UTF-8-BOM CSV or Excel (.xlsx)."""
        assert_shop_access(principal, slug)
        fmt = format.strip().lower()
        if fmt not in {"csv", "xlsx"}:
            raise HTTPException(status_code=400, detail="format must be 'csv' or 'xlsx'")
        rows = get_db().list_shop_replies_for_export(slug, limit=limit)
        headers_cols = [
            "review_id",
            "platform",
            "branch_name",
            "customer_contact",
            "rating",
            "review_text",
            "reply_text",
            "reply_status",
            "external_sync_status",
            "created_by",
            "updated_at",
        ]
        if fmt == "csv":
            sio = io.StringIO()
            writer = csv.writer(sio)
            writer.writerow(headers_cols)
            for r in rows:
                writer.writerow([r.get(col, "") or "" for col in headers_cols])
            csv_bytes = ("\ufeff" + sio.getvalue()).encode("utf-8")
            return Response(
                content=csv_bytes,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="replies_{slug}.csv"'},
            )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Replies"
        ws.append(headers_cols)
        for r in rows:
            ws.append([r.get(col, "") or "" for col in headers_cols])
        xbuf = io.BytesIO()
        wb.save(xbuf)
        return Response(
            content=xbuf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="replies_{slug}.xlsx"'},
        )

    @app.get("/api/v1/shops/{slug}/reply-templates", tags=["Customer Care"])
    def list_shop_reply_templates(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """List saved CSKH quick reply snippet templates for a shop."""
        assert_shop_access(principal, slug)
        return {"scenario_tag": slug, "templates": get_db().list_reply_templates(slug)}

    @app.post("/api/v1/shops/{slug}/reply-templates", tags=["Customer Care"], status_code=201)
    def create_shop_reply_template(
        slug: str,
        payload: ReplyTemplateCreateRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Create a reusable CSKH quick reply template snippet."""
        assert_shop_access(principal, slug)
        return get_db().create_reply_template(
            slug,
            title=scrub_pii(payload.title.strip()),
            content=scrub_pii(payload.content.strip()),
            category=payload.category.strip(),
            created_by=principal.email,
        )

    @app.patch("/api/v1/shops/{slug}/reply-templates/{template_id}", tags=["Customer Care"])
    def update_shop_reply_template(
        slug: str,
        template_id: int,
        payload: ReplyTemplateUpdateRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Update an existing CSKH quick reply template snippet."""
        assert_shop_access(principal, slug)
        updated = get_db().update_reply_template(
            slug,
            template_id,
            title=scrub_pii(payload.title.strip()) if payload.title is not None else None,
            content=scrub_pii(payload.content.strip()) if payload.content is not None else None,
            category=payload.category.strip() if payload.category is not None else None,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
        return updated

    @app.delete("/api/v1/shops/{slug}/reply-templates/{template_id}", tags=["Customer Care"])
    def delete_shop_reply_template(
        slug: str,
        template_id: int,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Delete a CSKH quick reply template snippet."""
        assert_shop_access(principal, slug)
        ok = get_db().delete_reply_template(slug, template_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
        return {"deleted": True, "template_id": template_id}


# CreBy: MenBoyBMN
