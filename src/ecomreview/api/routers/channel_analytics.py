"""Channel analytics router tailored to each shop's single canonical shop_type."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from ecomreview.agent.tools_aggregator import get_sku_variation_stats
from ecomreview.api.security_deps import AuthPrincipal, assert_shop_access, require_roles
from ecomreview.channels import normalize_shop_type
from ecomreview.db.database import DatabaseManager


def register_channel_analytics_routes(
    app: FastAPI,
    get_db: Callable[[], DatabaseManager],
) -> None:
    """Register specialized shop-type analytics routes."""

    # 18. Channel Analytics & Specialized 5 Shop-Type Endpoints (Stage 3)
    @app.get("/api/v1/shops/{slug}/channel-analytics", tags=["Shop Channels"])
    def get_shop_channel_analytics(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Return specialized KPIs tailored to the shop's single canonical shop_type."""
        assert_shop_access(principal, slug)
        db = get_db()
        shop = db.get_pilot_shop(slug, include_secret=False)
        if not shop:
            raise HTTPException(status_code=404, detail=f"Shop '{slug}' not found")
        st = normalize_shop_type(shop.get("shop_type"))

        with db.get_connection(read_only=True) as conn:
            ov = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COUNT(rating) AS rated_total,
                    AVG(rating) AS avg_rating,
                    SUM(CASE WHEN rating IS NOT NULL AND rating <= 2 THEN 1 ELSE 0 END) AS low_star,
                    SUM(CASE WHEN overall_sentiment = 'negative' THEN 1 ELSE 0 END) AS neg_cnt,
                    SUM(
                        CASE WHEN rating = 5 AND COALESCE(overall_sentiment, '') <> 'negative'
                        THEN 1 ELSE 0 END
                    ) AS five_star_clean
                FROM reviews
                WHERE scenario_tag = ?
                """,
                (slug,),
            ).fetchone()
            unrep_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM reviews r
                WHERE r.scenario_tag = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM review_replies rr
                      WHERE rr.scenario_tag = r.scenario_tag
                        AND rr.review_id = r.review_id
                        AND rr.status = 'SENT'
                  )
                """,
                (slug,),
            ).fetchone()
            unrep_low = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM reviews r
                WHERE r.scenario_tag = ?
                  AND (r.rating IS NOT NULL AND r.rating <= 2)
                  AND NOT EXISTS (
                      SELECT 1 FROM review_replies rr
                      WHERE rr.scenario_tag = r.scenario_tag
                        AND rr.review_id = r.review_id
                        AND rr.status = 'SENT'
                  )
                """,
                (slug,),
            ).fetchone()

        total = int(ov["total"] or 0)
        rated_total = int(ov["rated_total"] or 0)
        avg_rating = round(float(ov["avg_rating"]), 2) if ov["avg_rating"] is not None else None
        low_star = int(ov["low_star"] or 0)
        sla_summary = {
            "unreplied_total": int(unrep_row["cnt"] or 0),
            "unreplied_low_star": int(unrep_low["cnt"] or 0),
            "five_star_auto_eligible": int(ov["five_star_clean"] or 0),
        }

        if st == "shopee":
            skus = get_sku_variation_stats(scenario_tag=slug, min_n=1, limit=15, db=db)
            low_share = round((low_star / rated_total) * 100, 1) if rated_total else 0.0
            risk_level = (
                "HIGH"
                if (avg_rating is not None and avg_rating < 4.5) or low_share >= 10.0
                else ("MEDIUM" if low_share >= 5.0 else "LOW")
            )
            return {
                "scenario_tag": slug,
                "shop_type": st,
                "variation_health": skus,
                "shop_rating_risk": {
                    "avg_rating": avg_rating,
                    "low_star_count": low_star,
                    "low_star_pct": low_share,
                    "risk_level": risk_level,
                },
                "sla_summary": sla_summary,
            }

        if st == "tiktok":
            nrr = round((low_star / rated_total) * 100, 1) if rated_total else 0.0
            with db.get_connection(read_only=True) as conn:
                mismatch_rows = conn.execute(
                    """
                    SELECT review_id, product, variation, rating, text_raw, created_at
                    FROM reviews
                    WHERE scenario_tag = ?
                      AND (
                        LOWER(text_raw) LIKE '%live%'
                        OR LOWER(text_raw) LIKE '%video%'
                        OR LOWER(text_raw) LIKE '%không giống%'
                        OR LOWER(text_raw) LIKE '%sai mẫu%'
                        OR LOWER(text_raw) LIKE '%trả hàng%'
                        OR LOWER(text_raw) LIKE '%hoàn hàng%'
                      )
                    ORDER BY created_at_ts DESC NULLS LAST, review_id ASC
                    LIMIT 15
                    """,
                    (slug,),
                ).fetchall()
            skus = get_sku_variation_stats(scenario_tag=slug, min_n=1, limit=15, db=db)
            return {
                "scenario_tag": slug,
                "shop_type": st,
                "negative_review_rate": nrr,
                "nrr_risk_level": "HIGH" if nrr >= 8.0 else ("MEDIUM" if nrr >= 4.0 else "LOW"),
                "live_video_mismatch_signals": {
                    "count": len(mismatch_rows),
                    "samples": [dict(r) for r in mismatch_rows],
                },
                "variation_health": skus,
                "sla_summary": sla_summary,
            }

        if st == "facebook":
            with db.get_connection(read_only=True) as conn:
                intent_rows = conn.execute(
                    """
                    SELECT
                        COALESCE(NULLIF(intent_type, ''), 'review') AS intent_type,
                        COUNT(*) AS cnt
                    FROM reviews WHERE scenario_tag = ?
                    GROUP BY COALESCE(NULLIF(intent_type, ''), 'review')
                    """,
                    (slug,),
                ).fetchall()
                post_rows = conn.execute(
                    """
                    SELECT
                        COALESCE(NULLIF(source_post_id, ''), 'page_direct') AS source_post_id,
                        MAX(product) AS post_title,
                        COUNT(*) AS total_interactions,
                        SUM(CASE WHEN intent_type = 'lead' THEN 1 ELSE 0 END) AS lead_count,
                        SUM(
                            CASE WHEN intent_type = 'complaint' OR overall_sentiment = 'negative'
                            THEN 1 ELSE 0 END
                        ) AS complaint_count
                    FROM reviews WHERE scenario_tag = ?
                    GROUP BY COALESCE(NULLIF(source_post_id, ''), 'page_direct')
                    ORDER BY total_interactions DESC
                    LIMIT 15
                    """,
                    (slug,),
                ).fetchall()
            threads = db.list_fb_messenger_threads(slug, limit=100)
            intent_map = {str(r["intent_type"]): int(r["cnt"]) for r in intent_rows}
            return {
                "scenario_tag": slug,
                "shop_type": st,
                "intent_breakdown": {
                    "review": intent_map.get("review", 0),
                    "lead": intent_map.get("lead", 0),
                    "complaint": intent_map.get("complaint", 0),
                    "spam": intent_map.get("spam", 0),
                },
                "post_insights": [dict(r) for r in post_rows],
                "messenger_summary": {
                    "total_threads": len(threads),
                    "open_threads": sum(1 for t in threads if str(t.get("status")) == "OPEN"),
                    "unread_messages": sum(int(t.get("unread_count") or 0) for t in threads),
                },
                "sla_summary": sla_summary,
            }

        if st == "website":
            cfg = db.get_website_bridge_config(slug, include_secrets=False)
            logs = db.list_reply_delivery_logs(slug, limit=100)
            with db.get_connection(read_only=True) as conn:
                prod_rows = conn.execute(
                    """
                    SELECT
                        COALESCE(NULLIF(product, ''), '(Chưa gắn sản phẩm)') AS product,
                        COUNT(*) AS total,
                        AVG(rating) AS avg_rating,
                        SUM(CASE WHEN overall_sentiment = 'negative' THEN 1 ELSE 0 END) AS neg_count
                    FROM reviews WHERE scenario_tag = ?
                    GROUP BY COALESCE(NULLIF(product, ''), '(Chưa gắn sản phẩm)')
                    ORDER BY neg_count DESC, total DESC
                    LIMIT 15
                    """,
                    (slug,),
                ).fetchall()
            return {
                "scenario_tag": slug,
                "shop_type": st,
                "bridge_status": {
                    "configured": cfg is not None,
                    "has_pull_url": bool(cfg and cfg.get("pull_url")),
                    "has_reply_webhook": bool(cfg and cfg.get("reply_webhook_url")),
                    "last_pull_at": cfg.get("last_pull_at") if cfg else None,
                    "last_pull_status": cfg.get("last_pull_status") if cfg else "NEVER",
                },
                "delivery_summary": {
                    "total_logs": len(logs),
                    "sent_count": sum(1 for lg in logs if str(lg.get("status")) == "SENT"),
                    "failed_count": sum(1 for lg in logs if str(lg.get("status")) == "FAILED"),
                },
                "product_health": [
                    {
                        "product": str(r["product"]),
                        "total": int(r["total"]),
                        "avg_rating": round(float(r["avg_rating"]), 2)
                        if r["avg_rating"] is not None
                        else None,
                        "neg_count": int(r["neg_count"] or 0),
                    }
                    for r in prod_rows
                ],
                "sla_summary": sla_summary,
            }

        # offline_store
        branches = db.list_offline_branches(slug)
        with db.get_connection(read_only=True) as conn:
            br_rows = conn.execute(
                """
                SELECT
                    COALESCE(NULLIF(branch_name, ''), '(Chưa rõ chi nhánh)') AS branch_name,
                    COUNT(*) AS total,
                    AVG(rating) AS avg_rating,
                    SUM(CASE WHEN overall_sentiment = 'negative' THEN 1 ELSE 0 END) AS neg_count,
                    SUM(CASE WHEN source = 'qr_form' THEN 1 ELSE 0 END) AS qr_count
                FROM reviews WHERE scenario_tag = ?
                GROUP BY COALESCE(NULLIF(branch_name, ''), '(Chưa rõ chi nhánh)')
                ORDER BY total DESC
                """,
                (slug,),
            ).fetchall()
            qr_tot = conn.execute(
                "SELECT COUNT(*) AS cnt FROM reviews WHERE scenario_tag = ? AND source = 'qr_form'",
                (slug,),
            ).fetchone()
        stats_by_name = {str(r["branch_name"]): dict(r) for r in br_rows}
        comparison = []
        for b in branches:
            b_stat = stats_by_name.get(str(b["name"]), {})
            b_tot = int(b_stat.get("total") or 0)
            b_neg = int(b_stat.get("neg_count") or 0)
            comparison.append(
                {
                    "branch_id": b["id"],
                    "branch_name": b["name"],
                    "address": b["address"],
                    "is_active": b["is_active"],
                    "qr_token": b["qr_token"],
                    "total_reviews": b_tot,
                    "avg_rating": round(float(b_stat["avg_rating"]), 2)
                    if b_stat.get("avg_rating") is not None
                    else None,
                    "neg_pct": round((b_neg / b_tot) * 100, 1) if b_tot else 0.0,
                }
            )
        return {
            "scenario_tag": slug,
            "shop_type": st,
            "active_branches_count": sum(1 for b in branches if b.get("is_active")),
            "total_branches_count": len(branches),
            "qr_feedback_count": int(qr_tot["cnt"] or 0),
            "total_feedback_count": total,
            "branch_comparison": comparison,
            "sla_summary": sla_summary,
        }


# CreBy: MenBoyBMN
