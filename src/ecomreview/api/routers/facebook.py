"""Facebook Webhook, Messenger 1-to-1 Inbox, Post Insights & Comment Moderation router."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from ecomreview.agent.reply_assistant import check_reply_guardrails
from ecomreview.analyze.factory import get_analyzer
from ecomreview.api.routers import sign_hmac_sha256
from ecomreview.api.security_deps import AuthPrincipal, assert_shop_access, require_roles
from ecomreview.connectors.facebook import FacebookPageConnector, classify_facebook_intent
from ecomreview.crypto import decrypt_secret
from ecomreview.db.database import DatabaseManager
from ecomreview.ingest_service import ingest_review_batch
from ecomreview.security import scrub_pii


class MessengerReplyRequest(BaseModel):
    """Send a 1-to-1 reply in a Facebook Messenger thread."""

    message_text: str = Field(min_length=1, max_length=2000)


class MessengerDraftRequest(BaseModel):
    """Generate an AI CSKH suggestion for the latest customer message in a thread."""

    intent: str = "general"
    mode: str = "template"


class FacebookPrivateReplyRequest(BaseModel):
    """Send a Private Reply DM to a public Facebook comment author."""

    message_text: str = Field(min_length=1, max_length=1000)


class FacebookHideCommentRequest(BaseModel):
    """Toggle hidden status on a Facebook Page comment."""

    is_hidden: bool = True


def _get_live_facebook_connector(db: DatabaseManager, slug: str) -> FacebookPageConnector | None:
    """Return configured FacebookPageConnector if the shop has connected credentials."""
    conn_rec = db.get_marketplace_connection(slug, "facebook", include_tokens=True)
    if not conn_rec or str(conn_rec.get("status") or "").upper() == "REVOKED":
        return None
    try:
        access_tok = decrypt_secret(str(conn_rec.get("access_token_enc") or ""))
    except Exception:
        return None
    if not access_tok:
        return None
    conn_copy = {**conn_rec, "access_token": access_tok}
    fb = FacebookPageConnector.from_connection(conn_copy)
    return fb if fb.is_configured() else None


def register_facebook_routes(
    app: FastAPI,
    get_db: Callable[[], DatabaseManager],
    record_audit: Callable[..., None],
) -> None:
    """Register Facebook webhook, Messenger, post insights, and comment moderation routes."""

    # --- Facebook Webhook, Messenger, Post Insights & Moderation ---
    @app.get("/api/v1/webhooks/facebook", tags=["Facebook"])
    def verify_facebook_webhook(
        hub_mode: str = Query(default="", alias="hub.mode"),
        hub_verify_token: str = Query(default="", alias="hub.verify_token"),
        hub_challenge: str = Query(default="", alias="hub.challenge"),
    ) -> Response:
        """Meta Webhook URL verification handshake."""
        expected_tok = os.getenv("FACEBOOK_WEBHOOK_VERIFY_TOKEN", "").strip()
        if (
            hub_mode == "subscribe"
            and expected_tok
            and hmac.compare_digest(hub_verify_token, expected_tok)
        ):
            return PlainTextResponse(content=hub_challenge, status_code=200)
        raise HTTPException(status_code=403, detail="Facebook webhook verify_token mismatch.")

    @app.post("/api/v1/webhooks/facebook", tags=["Facebook"])
    async def receive_facebook_webhook(
        request: Request,
        x_hub_signature_256: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """Receive Meta Page feed comments & Messenger webhook events."""
        raw_body = await request.body()
        app_secret = os.getenv("FACEBOOK_APP_SECRET", "").strip()
        if app_secret:
            expected_sig = sign_hmac_sha256(app_secret, raw_body)
            if not x_hub_signature_256 or not hmac.compare_digest(
                x_hub_signature_256.strip(), expected_sig
            ):
                raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256")
        try:
            body_json = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

        db = get_db()
        ingested_comments = 0
        ingested_messages = 0
        for entry in body_json.get("entry") or []:
            page_id = str(entry.get("id") or "").strip()
            if not page_id:
                continue
            shop = db.find_shop_by_fb_page_id(page_id)
            if not shop:
                continue
            slug = str(shop["slug"])

            # Feed comments / ratings
            feed_batch: list[dict[str, Any]] = []
            for ch in entry.get("changes") or []:
                val = ch.get("value") or {}
                if ch.get("field") not in {"feed", "ratings"}:
                    continue
                msg_txt = str(val.get("message") or val.get("review_text") or "").strip()
                if not msg_txt:
                    continue
                cid = str(
                    val.get("comment_id")
                    or val.get("open_graph_story_id")
                    or hashlib.sha256(msg_txt.encode("utf-8")).hexdigest()[:12]
                )
                r_val = val.get("rating")
                parsed_r = int(r_val) if isinstance(r_val, int) and 1 <= r_val <= 5 else None
                feed_batch.append(
                    {
                        "review_id": f"fb_{cid}",
                        "platform": "facebook",
                        "shop": str(shop.get("name") or page_id),
                        "product": str(val.get("post_id") or "Bài viết Fanpage"),
                        "rating": parsed_r,
                        "text": msg_txt,
                        "intent_type": classify_facebook_intent(msg_txt, rating=parsed_r),
                        "source_post_id": str(val.get("post_id") or "") or None,
                        "external_author_id": str((val.get("from") or {}).get("id") or "") or None,
                        "source": "facebook_webhook",
                    }
                )
            if feed_batch:
                res = ingest_review_batch(
                    db=db,
                    reviews=feed_batch,
                    scenario_tag=slug,
                    analyzer_method="auto",
                    shop_type="facebook",
                )
                ingested_comments += int(res.get("inserted_count") or 0)

            # Messenger events
            for msg_ev in entry.get("messaging") or []:
                sender_id = str((msg_ev.get("sender") or {}).get("id") or "").strip()
                recipient_id = str((msg_ev.get("recipient") or {}).get("id") or "").strip()
                msg_obj = msg_ev.get("message") or {}
                m_txt = str(msg_obj.get("text") or "").strip()
                mid = str(msg_obj.get("mid") or f"mid_{secrets.token_hex(8)}")
                if not sender_id or not m_txt:
                    continue
                is_page_sender = sender_id == page_id or bool(msg_obj.get("is_echo"))
                psid = recipient_id if is_page_sender else sender_id
                thread_id = f"t_{page_id}_{psid}"
                intent_tag = classify_facebook_intent(m_txt) if not is_page_sender else "lead"
                db.upsert_fb_messenger_thread(
                    scenario_tag=slug,
                    thread_id=thread_id,
                    psid=psid,
                    customer_name=f"Khách FB ({psid[-6:]})",
                    last_message_text=scrub_pii(m_txt)[:240],
                    intent_tag=intent_tag,
                    unread_delta=0 if is_page_sender else 1,
                    status="OPEN",
                )
                db.insert_fb_messenger_message(
                    scenario_tag=slug,
                    thread_id=thread_id,
                    mid=mid,
                    sender_type="page" if is_page_sender else "customer",
                    message_text=scrub_pii(m_txt),
                    sent_by="page" if is_page_sender else psid,
                )
                ingested_messages += 1

        return {
            "status": "ok",
            "ingested_comments": ingested_comments,
            "ingested_messages": ingested_messages,
        }

    @app.get("/api/v1/shops/{slug}/facebook/post-insights", tags=["Facebook"])
    def get_facebook_post_insights(
        slug: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Return Facebook comment & sentiment metrics grouped per post."""
        assert_shop_access(principal, slug)
        db = get_db()
        with db.get_connection(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT
                    COALESCE(NULLIF(source_post_id, ''), 'page_direct') AS source_post_id,
                    MAX(product) AS post_title,
                    COUNT(*) AS total_interactions,
                    SUM(CASE WHEN intent_type = 'lead' THEN 1 ELSE 0 END) AS lead_count,
                    SUM(
                        CASE WHEN intent_type = 'complaint' OR overall_sentiment = 'negative'
                        THEN 1 ELSE 0 END
                    ) AS complaint_count,
                    SUM(CASE WHEN intent_type = 'spam' THEN 1 ELSE 0 END) AS spam_count
                FROM reviews WHERE scenario_tag = ?
                GROUP BY COALESCE(NULLIF(source_post_id, ''), 'page_direct')
                ORDER BY total_interactions DESC
                LIMIT 30
                """,
                (slug,),
            ).fetchall()
        return {"scenario_tag": slug, "posts": [dict(r) for r in rows]}

    @app.get("/api/v1/shops/{slug}/facebook/messenger/threads", tags=["Facebook"])
    def list_facebook_messenger_threads(
        slug: str,
        intent_tag: str | None = Query(default=None),
        status_filter: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=200),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """List synced/webhook Messenger conversations for a Facebook shop."""
        assert_shop_access(principal, slug)
        threads = get_db().list_fb_messenger_threads(
            slug, intent_tag=intent_tag, status=status_filter, limit=limit
        )
        return {"scenario_tag": slug, "threads": threads}

    @app.get(
        "/api/v1/shops/{slug}/facebook/messenger/threads/{thread_id}/messages", tags=["Facebook"]
    )
    def list_facebook_messenger_thread_messages(
        slug: str,
        thread_id: str,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Return chronological Messenger conversation history for a thread."""
        assert_shop_access(principal, slug)
        db = get_db()
        thread = db.get_fb_messenger_thread(slug, thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found")
        msgs = db.list_fb_messenger_messages(slug, thread_id, limit=100)
        return {"scenario_tag": slug, "thread": thread, "messages": msgs}

    @app.post(
        "/api/v1/shops/{slug}/facebook/messenger/threads/{thread_id}/reply", tags=["Facebook"]
    )
    def reply_facebook_messenger_thread(
        slug: str,
        thread_id: str,
        payload: MessengerReplyRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Send a reply to a Messenger customer (Graph API if connected, else saved locally)."""
        assert_shop_access(principal, slug)
        db = get_db()
        thread = db.get_fb_messenger_thread(slug, thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found")

        text_clean = payload.message_text.strip()
        report = check_reply_guardrails(text_clean, negative_aspects=[], platform="facebook")
        if not report.passed:
            raise HTTPException(
                status_code=400,
                detail=f"Tin nhắn vi phạm quy tắc an toàn: {'; '.join(report.violations)}",
            )

        fb = _get_live_facebook_connector(db, slug)
        delivery_mode = "local_recorded"
        if fb is not None:
            fb.send_messenger_message(str(thread["psid"]), text_clean)
            delivery_mode = "facebook_graph_api"

        msg = db.insert_fb_messenger_message(
            scenario_tag=slug,
            thread_id=thread_id,
            mid=f"out_{secrets.token_hex(8)}",
            sender_type="page",
            message_text=text_clean,
            sent_by=principal.email,
        )
        updated_thread = db.upsert_fb_messenger_thread(
            scenario_tag=slug,
            thread_id=thread_id,
            psid=str(thread["psid"]),
            customer_name=str(thread.get("customer_name") or ""),
            last_message_text=text_clean[:240],
            intent_tag=str(thread.get("intent_tag") or "lead"),
            unread_delta=-int(thread.get("unread_count") or 0),
            status="REPLIED",
        )
        record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="facebook.messenger_reply",
            scenario_tag=slug,
            target_type="fb_messenger_thread",
            target_id=thread_id,
            details={"delivery_mode": delivery_mode},
        )
        return {
            "status": "sent",
            "delivery_mode": delivery_mode,
            "message": msg,
            "thread": updated_thread,
        }

    @app.post(
        "/api/v1/shops/{slug}/facebook/messenger/threads/{thread_id}/reply-draft",
        tags=["Facebook"],
    )
    def draft_facebook_messenger_reply(
        slug: str,
        thread_id: str,
        payload: MessengerDraftRequest,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Generate an AI-assisted reply suggestion for the latest Messenger customer turn."""
        assert_shop_access(principal, slug)
        db = get_db()
        thread = db.get_fb_messenger_thread(slug, thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found")
        msgs = db.list_fb_messenger_messages(slug, thread_id, limit=20)
        last_cust = next(
            (m for m in reversed(msgs) if str(m.get("sender_type")) == "customer"), None
        )
        cust_text = str(
            (last_cust or {}).get("message_text") or thread.get("last_message_text") or ""
        )
        intent_tag = classify_facebook_intent(cust_text)
        b1_res = get_analyzer("b1_rule").analyze_review(cust_text)
        neg_asps = [
            op.aspect.value if hasattr(op.aspect, "value") else str(op.aspect)
            for op in b1_res.opinions
            if str(op.polarity.value if hasattr(op.polarity, "value") else op.polarity)
            == "negative"
        ]
        if intent_tag == "lead":
            suggestion = (
                "Dạ Shop chào anh/chị ạ! Cảm ơn anh/chị đã quan tâm sản phẩm của Shop. "
                "Anh/chị cho Shop xin chiều cao/cân nặng hoặc mẫu mình đang ưng để Shop tư vấn "
                "chi tiết size, màu còn hàng và báo giá ưu đãi ngay hôm nay nhé ạ!"
            )
        else:
            from ecomreview.agent.reply_assistant import build_template_reply

            suggestion = build_template_reply(
                neg_aspects=neg_asps,
                intent=payload.intent,
                platform="facebook",
            )
        report = check_reply_guardrails(suggestion, neg_asps, platform="facebook")
        return {
            "thread_id": thread_id,
            "detected_intent": intent_tag,
            "negative_aspects": neg_asps,
            "reply_text": suggestion,
            "guardrail_report": report.model_dump(),
        }

    @app.post("/api/v1/shops/{slug}/facebook/messenger/sync", tags=["Facebook"])
    def sync_facebook_messenger(
        slug: str,
        limit: int = Query(default=20, ge=1, le=50),
        principal: AuthPrincipal = Depends(require_roles("admin", "owner")),
    ) -> dict[str, Any]:
        """Pull Messenger threads & recent messages from connected Facebook Page."""
        assert_shop_access(principal, slug)
        db = get_db()
        fb = _get_live_facebook_connector(db, slug)
        if fb is None:
            raise HTTPException(
                status_code=400,
                detail="Gian hàng Facebook chưa kết nối Page Access Token hợp lệ.",
            )
        convs = fb.fetch_messenger_conversations(limit=limit)
        synced_threads = 0
        synced_msgs = 0
        for conv in convs:
            tid = str(conv.get("id") or "").strip()
            if not tid:
                continue
            parts = ((conv.get("participants") or {}).get("data")) or []
            cust = next((p for p in parts if str(p.get("id") or "") != fb.page_id), {})
            psid = str(cust.get("id") or tid)
            cname = str(cust.get("name") or f"Khách FB ({psid[-6:]})")
            snippet = str(conv.get("snippet") or "")
            db.upsert_fb_messenger_thread(
                scenario_tag=slug,
                thread_id=tid,
                psid=psid,
                customer_name=cname,
                last_message_text=scrub_pii(snippet)[:240],
                last_message_at=str(conv.get("updated_time") or "") or None,
                intent_tag=classify_facebook_intent(snippet),
                unread_delta=int(conv.get("unread_count") or 0),
                status="OPEN",
            )
            synced_threads += 1
            for m in fb.fetch_thread_messages(tid, limit=25):
                mid = str(m.get("id") or "").strip()
                m_txt = str(m.get("message") or "").strip()
                if not mid or not m_txt:
                    continue
                sender_id = str((m.get("from") or {}).get("id") or "")
                db.insert_fb_messenger_message(
                    scenario_tag=slug,
                    thread_id=tid,
                    mid=mid,
                    sender_type="page" if sender_id == fb.page_id else "customer",
                    message_text=scrub_pii(m_txt),
                    sent_by=sender_id or None,
                    created_at=str(m.get("created_time") or "") or None,
                )
                synced_msgs += 1
        return {
            "scenario_tag": slug,
            "synced_threads": synced_threads,
            "synced_messages": synced_msgs,
        }

    @app.post("/api/v1/shops/{slug}/facebook/comments/{review_id}/private-reply", tags=["Facebook"])
    def send_facebook_private_reply(
        slug: str,
        review_id: str,
        payload: FacebookPrivateReplyRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Send a Private Reply DM from a public Facebook comment and log it."""
        assert_shop_access(principal, slug)
        db = get_db()
        with db.get_connection(read_only=True) as conn:
            rev = conn.execute(
                "SELECT review_id FROM reviews WHERE review_id = ? AND scenario_tag = ?",
                (review_id, slug),
            ).fetchone()
        if not rev:
            raise HTTPException(status_code=404, detail=f"Review '{review_id}' not found")
        text_clean = payload.message_text.strip()
        report = check_reply_guardrails(text_clean, negative_aspects=[], platform="facebook")
        if not report.passed:
            raise HTTPException(
                status_code=400, detail=f"Nội dung vi phạm G1-G6: {'; '.join(report.violations)}"
            )
        fb = _get_live_facebook_connector(db, slug)
        delivery_mode = "local_recorded"
        if fb is not None:
            fb.send_private_reply(review_id, text_clean)
            delivery_mode = "facebook_graph_api"
        new_id = db.insert_review_reply(
            review_id=review_id,
            scenario_tag=slug,
            reply_text=text_clean,
            mode_used="facebook_private_reply",
            guardrail_passed=True,
            violations=[],
            status="SENT",
            created_by=principal.email,
        )
        record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="facebook.private_reply",
            scenario_tag=slug,
            target_type="review",
            target_id=review_id,
            details={"delivery_mode": delivery_mode, "reply_id": new_id},
        )
        return {"status": "sent", "reply_id": new_id, "delivery_mode": delivery_mode}

    @app.post("/api/v1/shops/{slug}/facebook/comments/{review_id}/hide", tags=["Facebook"])
    def hide_facebook_comment(
        slug: str,
        review_id: str,
        payload: FacebookHideCommentRequest,
        request: Request,
        principal: AuthPrincipal = Depends(require_roles("admin", "owner", "cskh")),
    ) -> dict[str, Any]:
        """Hide/unhide a Facebook Page comment (synced to Graph API when connected)."""
        assert_shop_access(principal, slug)
        db = get_db()
        fb = _get_live_facebook_connector(db, slug)
        delivery_mode = "local_recorded"
        if fb is not None:
            fb.hide_comment(review_id, is_hidden=payload.is_hidden)
            delivery_mode = "facebook_graph_api"
        updated = db.set_review_hidden(slug, review_id, payload.is_hidden)
        if not updated:
            raise HTTPException(status_code=404, detail=f"Review '{review_id}' not found")
        record_audit(
            request,
            actor=principal.email,
            actor_role=principal.role,
            action="facebook.hide_comment",
            scenario_tag=slug,
            target_type="review",
            target_id=review_id,
            details={"is_hidden": payload.is_hidden, "delivery_mode": delivery_mode},
        )
        return {"review": updated, "delivery_mode": delivery_mode}


# CreBy: MenBoyBMN
