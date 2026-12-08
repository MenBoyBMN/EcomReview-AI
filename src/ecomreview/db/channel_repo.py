"""Channel-specific repository mixin for shops, Messenger, Website Bridge, Offline QR & CSKH."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from ecomreview.crypto import decrypt_secret, encrypt_secret


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChannelRepositoriesMixin:
    """Repository methods for multi-shop, Messenger, Bridge, Offline QR & CSKH."""

    # --- Many-to-Many Shop Assignments & Hub Metrics ---

    @staticmethod
    def _sync_user_shop_assignments_on_conn(
        conn: Any,
        user_id: int,
        shop_slugs: Sequence[str],
        assigned_by_owner_id: int | None = None,
    ) -> None:
        clean_slugs = [
            str(s).strip() for s in shop_slugs if str(s).strip() and str(s).strip() != "*"
        ]
        conn.execute("DELETE FROM user_shop_assignments WHERE user_id = ?", (int(user_id),))
        if not clean_slugs:
            return
        existing_rows = conn.execute(
            f"SELECT slug FROM pilot_shops WHERE slug IN ({', '.join('?' for _ in clean_slugs)})",
            tuple(clean_slugs),
        ).fetchall()
        valid_slugs = {str(r["slug"]) for r in existing_rows}
        for slug in clean_slugs:
            if slug in valid_slugs:
                conn.execute(
                    """
                    INSERT INTO user_shop_assignments (user_id, shop_slug, assigned_by_owner_id)
                    VALUES (?, ?, ?)
                    ON CONFLICT (user_id, shop_slug) DO UPDATE SET
                        assigned_by_owner_id = COALESCE(
                            EXCLUDED.assigned_by_owner_id,
                            user_shop_assignments.assigned_by_owner_id
                        )
                    """,
                    (
                        int(user_id),
                        slug,
                        int(assigned_by_owner_id) if assigned_by_owner_id else None,
                    ),
                )

    def get_shops_hub_summaries(self, slugs: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Return lightweight per-shop counts for Shop Hub cards without cross-mixing KPIs."""
        clean_slugs = [str(s).strip() for s in slugs if str(s).strip() and str(s).strip() != "*"]
        if not clean_slugs:
            return {}
        ph = ", ".join("?" for _ in clean_slugs)
        summary: dict[str, dict[str, Any]] = {
            s: {
                "review_count": 0,
                "pending_reply_count": 0,
                "pending_actions_count": 0,
                "connector_connected": False,
                "branch_count": 0,
                "open_messenger_threads": 0,
            }
            for s in clean_slugs
        }
        with self.get_connection(read_only=True) as conn:
            rev_rows = conn.execute(
                f"SELECT scenario_tag, COUNT(*) AS cnt FROM reviews "
                f"WHERE scenario_tag IN ({ph}) GROUP BY scenario_tag",
                tuple(clean_slugs),
            ).fetchall()
            for r in rev_rows:
                summary[str(r["scenario_tag"])]["review_count"] = int(r["cnt"] or 0)

            pend_rows = conn.execute(
                f"""
                SELECT r.scenario_tag, COUNT(*) AS cnt
                FROM reviews r
                WHERE r.scenario_tag IN ({ph})
                  AND r.intent_type IN ('review', 'complaint')
                  AND NOT EXISTS (
                      SELECT 1 FROM review_replies rr
                      WHERE rr.scenario_tag = r.scenario_tag
                        AND rr.review_id = r.review_id
                        AND rr.status = 'SENT'
                  )
                GROUP BY r.scenario_tag
                """,
                tuple(clean_slugs),
            ).fetchall()
            for r in pend_rows:
                summary[str(r["scenario_tag"])]["pending_reply_count"] = int(r["cnt"] or 0)

            act_rows = conn.execute(
                f"SELECT scenario_tag, COUNT(*) AS cnt FROM actions "
                f"WHERE scenario_tag IN ({ph}) AND status = 'PENDING' AND is_archived = 0 "
                f"GROUP BY scenario_tag",
                tuple(clean_slugs),
            ).fetchall()
            for r in act_rows:
                summary[str(r["scenario_tag"])]["pending_actions_count"] = int(r["cnt"] or 0)

            br_rows = conn.execute(
                f"SELECT scenario_tag, COUNT(*) AS cnt FROM offline_branches "
                f"WHERE scenario_tag IN ({ph}) AND is_active = 1 GROUP BY scenario_tag",
                tuple(clean_slugs),
            ).fetchall()
            for r in br_rows:
                summary[str(r["scenario_tag"])]["branch_count"] = int(r["cnt"] or 0)

            fb_rows = conn.execute(
                f"SELECT scenario_tag, COUNT(*) AS cnt FROM fb_messenger_threads "
                f"WHERE scenario_tag IN ({ph}) AND status = 'OPEN' GROUP BY scenario_tag",
                tuple(clean_slugs),
            ).fetchall()
            for r in fb_rows:
                summary[str(r["scenario_tag"])]["open_messenger_threads"] = int(r["cnt"] or 0)

        with self.get_connection(read_only=False) as conn:
            conn_rows = conn.execute(
                f"SELECT scenario_tag FROM shop_marketplace_connections "
                f"WHERE scenario_tag IN ({ph}) AND is_active = 1",
                tuple(clean_slugs),
            ).fetchall()
            for r in conn_rows:
                summary[str(r["scenario_tag"])]["connector_connected"] = True
            wb_rows = conn.execute(
                f"SELECT scenario_tag FROM website_bridge_configs "
                f"WHERE scenario_tag IN ({ph}) AND (pull_url <> '' OR reply_webhook_url <> '')",
                tuple(clean_slugs),
            ).fetchall()
            for r in wb_rows:
                summary[str(r["scenario_tag"])]["connector_connected"] = True
        return summary

    def set_review_hidden(
        self, scenario_tag: str, review_id: str, is_hidden: bool
    ) -> dict[str, Any] | None:
        """Update visibility state (e.g. Facebook comment hidden/unhidden) on a review row."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT review_id FROM reviews WHERE scenario_tag = ? AND review_id = ?",
                (scenario_tag.strip(), review_id.strip()),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE reviews SET is_hidden = ? WHERE scenario_tag = ? AND review_id = ?",
                (1 if is_hidden else 0, scenario_tag.strip(), review_id.strip()),
            )
        return {
            "scenario_tag": scenario_tag.strip(),
            "review_id": review_id.strip(),
            "is_hidden": bool(is_hidden),
        }

    # --- Facebook Messenger 2-way Repositories ---

    @staticmethod
    def _row_to_fb_thread(row: Any) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "scenario_tag": str(row["scenario_tag"]),
            "thread_id": str(row["thread_id"]),
            "psid": str(row["psid"]),
            "customer_name": str(row["customer_name"] or ""),
            "last_message_text": str(row["last_message_text"] or ""),
            "last_message_at": str(row["last_message_at"] or "")
            if row["last_message_at"]
            else None,
            "intent_tag": str(row["intent_tag"] or "lead"),
            "status": str(row["status"] or "OPEN"),
            "assigned_to_user_id": (
                int(row["assigned_to_user_id"]) if row["assigned_to_user_id"] is not None else None
            ),
            "unread_count": int(row["unread_count"] or 0),
            "updated_at": str(row["updated_at"] or ""),
        }

    def upsert_fb_messenger_thread(
        self,
        *,
        scenario_tag: str,
        thread_id: str,
        psid: str,
        customer_name: str = "",
        last_message_text: str = "",
        last_message_at: str | None = None,
        intent_tag: str = "lead",
        unread_delta: int = 0,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a Facebook Messenger conversation thread for a shop."""
        now_str = _now_iso()
        msg_ts = last_message_at or now_str
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO fb_messenger_threads (
                    scenario_tag, thread_id, psid, customer_name,
                    last_message_text, last_message_at, intent_tag,
                    status, unread_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (scenario_tag, thread_id) DO UPDATE SET
                    psid = COALESCE(NULLIF(EXCLUDED.psid, ''), fb_messenger_threads.psid),
                    customer_name = COALESCE(
                        NULLIF(EXCLUDED.customer_name, ''),
                        fb_messenger_threads.customer_name
                    ),
                    last_message_text = COALESCE(
                        NULLIF(EXCLUDED.last_message_text, ''),
                        fb_messenger_threads.last_message_text
                    ),
                    last_message_at = COALESCE(
                        EXCLUDED.last_message_at,
                        fb_messenger_threads.last_message_at
                    ),
                    intent_tag = EXCLUDED.intent_tag,
                    status = COALESCE(?, fb_messenger_threads.status),
                    unread_count = GREATEST(0, fb_messenger_threads.unread_count + ?),
                    updated_at = EXCLUDED.updated_at
                RETURNING *
                """,
                (
                    scenario_tag.strip(),
                    thread_id.strip(),
                    psid.strip(),
                    customer_name.strip(),
                    last_message_text.strip()[:500],
                    msg_ts,
                    str(intent_tag or "lead")[:32],
                    (status or "OPEN").upper(),
                    max(0, int(unread_delta)),
                    now_str,
                    status.upper() if status else None,
                    int(unread_delta),
                ),
            )
            row = cur.fetchone()
        return self._row_to_fb_thread(row)

    def insert_fb_messenger_message(
        self,
        *,
        scenario_tag: str,
        thread_id: str,
        mid: str,
        sender_type: str,
        message_text: str,
        sent_by: str | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        """Idempotently store a Facebook Messenger message inside a thread."""
        ts = created_at or _now_iso()
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO fb_messenger_messages (
                    scenario_tag, thread_id, mid, sender_type, message_text, sent_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (scenario_tag, mid) DO UPDATE SET
                    message_text = EXCLUDED.message_text
                RETURNING *
                """,
                (
                    scenario_tag.strip(),
                    thread_id.strip(),
                    mid.strip(),
                    sender_type.strip().lower(),
                    message_text.strip(),
                    sent_by,
                    ts,
                ),
            )
            row = cur.fetchone()
        return {
            "id": int(row["id"]),
            "scenario_tag": str(row["scenario_tag"]),
            "thread_id": str(row["thread_id"]),
            "mid": str(row["mid"]),
            "sender_type": str(row["sender_type"]),
            "message_text": str(row["message_text"]),
            "sent_by": row["sent_by"],
            "created_at": str(row["created_at"] or ""),
        }

    def list_fb_messenger_threads(
        self,
        scenario_tag: str,
        *,
        intent_tag: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List Messenger threads for a Facebook shop ordered by recent activity."""
        clauses = ["scenario_tag = ?"]
        params: list[Any] = [scenario_tag.strip()]
        if intent_tag:
            clauses.append("intent_tag = ?")
            params.append(intent_tag.strip().lower())
        if status:
            clauses.append("status = ?")
            params.append(status.strip().upper())
        params.append(max(1, min(200, int(limit))))
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                f"SELECT * FROM fb_messenger_threads WHERE {' AND '.join(clauses)} "
                "ORDER BY updated_at DESC, id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [self._row_to_fb_thread(r) for r in rows]

    def get_fb_messenger_thread(self, scenario_tag: str, thread_id: str) -> dict[str, Any] | None:
        """Fetch a single Facebook Messenger thread by thread_id."""
        with self.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT * FROM fb_messenger_threads WHERE scenario_tag = ? AND thread_id = ?",
                (scenario_tag.strip(), thread_id.strip()),
            ).fetchone()
        return self._row_to_fb_thread(row) if row else None

    def list_fb_messenger_messages(
        self, scenario_tag: str, thread_id: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        """List messages in a Facebook Messenger thread chronologically."""
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM fb_messenger_messages
                WHERE scenario_tag = ? AND thread_id = ?
                ORDER BY created_at ASC, id ASC
                LIMIT ?
                """,
                (scenario_tag.strip(), thread_id.strip(), max(1, min(500, int(limit)))),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "scenario_tag": str(r["scenario_tag"]),
                "thread_id": str(r["thread_id"]),
                "mid": str(r["mid"]),
                "sender_type": str(r["sender_type"]),
                "message_text": str(r["message_text"]),
                "sent_by": r["sent_by"],
                "created_at": str(r["created_at"] or ""),
            }
            for r in rows
        ]

    def find_shop_by_fb_page_id(self, page_id: str) -> dict[str, Any] | None:
        """Resolve a Facebook shop record from its connected external Page ID."""
        clean_pid = str(page_id or "").strip()
        if not clean_pid:
            return None
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                """
                SELECT ps.* FROM pilot_shops ps
                JOIN shop_marketplace_connections smc
                  ON smc.scenario_tag = ps.slug
                WHERE smc.platform = 'facebook'
                  AND smc.external_shop_id = ?
                  AND smc.is_active = 1
                LIMIT 1
                """,
                (clean_pid,),
            ).fetchone()
        return self._row_to_shop(row, include_secret=False) if row else None

    # --- Website 2-way REST API / Webhook Bridge ---

    def _row_to_website_bridge(self, row: Any, include_secrets: bool = False) -> dict[str, Any]:
        pull_headers: dict[str, str] = {}
        raw_hdr_enc = str(row["pull_headers_enc"] or "").strip()
        if include_secrets and raw_hdr_enc:
            try:
                pull_headers = json.loads(decrypt_secret(raw_hdr_enc) or "{}")
            except Exception:
                pull_headers = {}
        wh_secret = ""
        raw_wh_enc = str(row["reply_webhook_secret_enc"] or "").strip()
        if include_secrets and raw_wh_enc:
            try:
                wh_secret = decrypt_secret(raw_wh_enc)
            except Exception:
                wh_secret = ""
        raw_fmap = row["pull_field_map"]
        field_map = (
            json.loads(raw_fmap or "{}") if isinstance(raw_fmap, str) else dict(raw_fmap or {})
        )
        return {
            "scenario_tag": str(row["scenario_tag"]),
            "pull_url": str(row["pull_url"] or ""),
            "pull_headers_configured": bool(raw_hdr_enc),
            "pull_headers": pull_headers if include_secrets else {},
            "pull_field_map": field_map,
            "reply_webhook_url": str(row["reply_webhook_url"] or ""),
            "reply_webhook_secret_configured": bool(raw_wh_enc),
            "reply_webhook_secret": wh_secret if include_secrets else "",
            "auto_push_reply": bool(row["auto_push_reply"]),
            "last_pull_at": str(row["last_pull_at"]) if row["last_pull_at"] else None,
            "last_pull_status": str(row["last_pull_status"] or "NEVER"),
            "updated_at": str(row["updated_at"] or ""),
        }

    def get_website_bridge_config(
        self, scenario_tag: str, include_secrets: bool = False
    ) -> dict[str, Any] | None:
        """Fetch website 2-way bridge configuration for a shop."""
        with self.get_connection(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM website_bridge_configs WHERE scenario_tag = ?",
                (scenario_tag.strip(),),
            ).fetchone()
        return self._row_to_website_bridge(row, include_secrets=include_secrets) if row else None

    def upsert_website_bridge_config(
        self,
        scenario_tag: str,
        *,
        pull_url: str | None = None,
        pull_headers: dict[str, str] | None = None,
        pull_field_map: dict[str, str] | None = None,
        reply_webhook_url: str | None = None,
        reply_webhook_secret: str | None = None,
        auto_push_reply: bool | None = None,
    ) -> dict[str, Any]:
        """Save or update encrypted Website bridge configuration."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            prev = conn.execute(
                "SELECT * FROM website_bridge_configs WHERE scenario_tag = ?",
                (scenario_tag.strip(),),
            ).fetchone()
            eff_pull_url = (
                pull_url.strip()
                if pull_url is not None
                else (str(prev["pull_url"]) if prev else "")
            )
            eff_headers_enc = (
                encrypt_secret(json.dumps(pull_headers, ensure_ascii=False))
                if pull_headers is not None
                else (str(prev["pull_headers_enc"]) if prev else "")
            )
            eff_fmap = (
                json.dumps(pull_field_map, ensure_ascii=False)
                if pull_field_map is not None
                else (str(prev["pull_field_map"]) if prev else "{}")
            )
            eff_wh_url = (
                reply_webhook_url.strip()
                if reply_webhook_url is not None
                else (str(prev["reply_webhook_url"]) if prev else "")
            )
            if reply_webhook_secret is not None and reply_webhook_secret.strip():
                eff_wh_sec_enc = encrypt_secret(reply_webhook_secret.strip())
            elif prev and prev["reply_webhook_secret_enc"]:
                eff_wh_sec_enc = str(prev["reply_webhook_secret_enc"])
            else:
                eff_wh_sec_enc = encrypt_secret(secrets.token_hex(24))
            eff_auto = (
                (1 if auto_push_reply else 0)
                if auto_push_reply is not None
                else (int(prev["auto_push_reply"]) if prev else 1)
            )
            cur = conn.execute(
                """
                INSERT INTO website_bridge_configs (
                    scenario_tag, pull_url, pull_headers_enc, pull_field_map,
                    reply_webhook_url, reply_webhook_secret_enc, auto_push_reply, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (scenario_tag) DO UPDATE SET
                    pull_url = EXCLUDED.pull_url,
                    pull_headers_enc = EXCLUDED.pull_headers_enc,
                    pull_field_map = EXCLUDED.pull_field_map,
                    reply_webhook_url = EXCLUDED.reply_webhook_url,
                    reply_webhook_secret_enc = EXCLUDED.reply_webhook_secret_enc,
                    auto_push_reply = EXCLUDED.auto_push_reply,
                    updated_at = EXCLUDED.updated_at
                RETURNING *
                """,
                (
                    scenario_tag.strip(),
                    eff_pull_url,
                    eff_headers_enc,
                    eff_fmap,
                    eff_wh_url,
                    eff_wh_sec_enc,
                    eff_auto,
                    now_str,
                ),
            )
            row = cur.fetchone()
        return self._row_to_website_bridge(row, include_secrets=False)

    def update_website_bridge_pull_status(self, scenario_tag: str, status: str) -> None:
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            conn.execute(
                "UPDATE website_bridge_configs SET last_pull_at = ?, last_pull_status = ? "
                "WHERE scenario_tag = ?",
                (now_str, status[:240], scenario_tag.strip()),
            )

    def create_reply_delivery_log(
        self,
        *,
        scenario_tag: str,
        reply_id: int | None,
        review_id: str,
        target_url: str,
        http_status: int | None,
        status: str,
        error_message: str = "",
        response_snippet: str = "",
    ) -> dict[str, Any]:
        """Record an outbound reply webhook delivery attempt."""
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO reply_delivery_logs (
                    scenario_tag, reply_id, review_id, target_url,
                    http_status, status, attempt_count, error_message,
                    response_snippet, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                RETURNING *
                """,
                (
                    scenario_tag.strip(),
                    int(reply_id) if reply_id is not None else None,
                    review_id.strip(),
                    target_url.strip(),
                    http_status,
                    status.strip().upper(),
                    error_message[:500],
                    response_snippet[:500],
                    now_str,
                    now_str,
                ),
            )
            row = cur.fetchone()
        return dict(row)

    def list_reply_delivery_logs(self, scenario_tag: str, limit: int = 50) -> list[dict[str, Any]]:
        """List recent outbound reply webhook delivery logs for a Website shop."""
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                "SELECT * FROM reply_delivery_logs WHERE scenario_tag = ? ORDER BY id DESC LIMIT ?",
                (scenario_tag.strip(), max(1, min(200, int(limit)))),
            ).fetchall()
        return [
            {
                **dict(r),
                "created_at": str(r["created_at"] or ""),
                "updated_at": str(r["updated_at"] or ""),
            }
            for r in rows
        ]

    def get_reply_delivery_log(self, scenario_tag: str, log_id: int) -> dict[str, Any] | None:
        with self.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT * FROM reply_delivery_logs WHERE scenario_tag = ? AND id = ?",
                (scenario_tag.strip(), int(log_id)),
            ).fetchone()
        return dict(row) if row else None

    def update_reply_delivery_log(
        self,
        log_id: int,
        *,
        status: str,
        http_status: int | None,
        error_message: str = "",
        response_snippet: str = "",
    ) -> dict[str, Any] | None:
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                UPDATE reply_delivery_logs
                SET status = ?, http_status = ?, attempt_count = attempt_count + 1,
                    error_message = ?, response_snippet = ?, updated_at = ?
                WHERE id = ?
                RETURNING *
                """,
                (
                    status.strip().upper(),
                    http_status,
                    error_message[:500],
                    response_snippet[:500],
                    now_str,
                    int(log_id),
                ),
            )
            row = cur.fetchone()
        return dict(row) if row else None

    def list_bridge_replies_for_pull(
        self,
        scenario_tag: str,
        *,
        since: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List approved/sent CSKH replies for external Website polling."""
        clauses = ["rr.scenario_tag = ?"]
        params: list[Any] = [scenario_tag.strip()]
        if status:
            clauses.append("rr.status = ?")
            params.append(status.strip().upper())
        else:
            clauses.append("rr.status IN ('APPROVED', 'SENT')")
        if since:
            clauses.append("COALESCE(rr.sent_at, rr.created_at) >= ?")
            params.append(since.strip())
        params.append(max(1, min(500, int(limit))))
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                f"""
                SELECT rr.id AS reply_id, rr.review_id, rr.reply_text, rr.status,
                       rr.created_at, rr.sent_at, rr.external_sync_status,
                       r.product, r.external_author_id
                FROM review_replies rr
                JOIN reviews r
                  ON r.scenario_tag = rr.scenario_tag AND r.review_id = rr.review_id
                WHERE {" AND ".join(clauses)}
                ORDER BY rr.id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Offline Store Physical Branches & Counter QR ---

    def create_offline_branch(
        self,
        scenario_tag: str,
        *,
        name: str,
        branch_code: str | None = None,
        address: str = "",
    ) -> dict[str, Any]:
        """Create a physical branch for an offline_store shop with unique QR token."""
        clean_name = name.strip()[:120]
        if not clean_name:
            raise ValueError("Branch name cannot be empty.")
        raw_code = branch_code or re.sub(r"[^a-zA-Z0-9_\-]", "_", clean_name.lower())
        clean_code = re.sub(r"[^a-zA-Z0-9_\-]", "_", raw_code.strip().lower())[:48] or "branch"
        qr_token = secrets.token_urlsafe(12)
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO offline_branches (
                    scenario_tag, branch_code, name, address, qr_token, is_active
                ) VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT (scenario_tag, branch_code) DO UPDATE SET
                    name = EXCLUDED.name,
                    address = EXCLUDED.address,
                    is_active = 1
                RETURNING *
                """,
                (scenario_tag.strip(), clean_code, clean_name, address.strip()[:240], qr_token),
            )
            row = cur.fetchone()
        return {
            **dict(row),
            "is_active": bool(row["is_active"]),
            "created_at": str(row["created_at"] or ""),
        }

    def list_offline_branches(self, scenario_tag: str) -> list[dict[str, Any]]:
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                "SELECT * FROM offline_branches WHERE scenario_tag = ? ORDER BY id ASC",
                (scenario_tag.strip(),),
            ).fetchall()
        return [
            {**dict(r), "is_active": bool(r["is_active"]), "created_at": str(r["created_at"] or "")}
            for r in rows
        ]

    def get_offline_branch_by_id(self, scenario_tag: str, branch_id: int) -> dict[str, Any] | None:
        with self.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT * FROM offline_branches WHERE scenario_tag = ? AND id = ?",
                (scenario_tag.strip(), int(branch_id)),
            ).fetchone()
        return (
            {
                **dict(row),
                "is_active": bool(row["is_active"]),
                "created_at": str(row["created_at"] or ""),
            }
            if row
            else None
        )

    def get_offline_branch_by_qr(self, qr_token: str) -> dict[str, Any] | None:
        with self.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT * FROM offline_branches WHERE qr_token = ? AND is_active = 1",
                (qr_token.strip(),),
            ).fetchone()
        if not row:
            return None
        shop = self.get_pilot_shop(str(row["scenario_tag"]))
        if not shop or not shop.get("is_active"):
            return None
        return {
            **dict(row),
            "is_active": bool(row["is_active"]),
            "created_at": str(row["created_at"] or ""),
            "shop_name": shop["name"],
            "industry": shop["industry"],
            "shop_type": shop["shop_type"],
        }

    def update_offline_branch(
        self,
        scenario_tag: str,
        branch_id: int,
        *,
        name: str | None = None,
        address: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any] | None:
        with self.get_connection(read_only=False) as conn:
            prev = conn.execute(
                "SELECT * FROM offline_branches WHERE scenario_tag = ? AND id = ?",
                (scenario_tag.strip(), int(branch_id)),
            ).fetchone()
            if not prev:
                return None
            new_name = name.strip()[:120] if name and name.strip() else str(prev["name"])
            new_addr = address.strip()[:240] if address is not None else str(prev["address"] or "")
            new_active = (
                (1 if is_active else 0) if is_active is not None else int(prev["is_active"])
            )
            cur = conn.execute(
                "UPDATE offline_branches SET name = ?, address = ?, is_active = ? "
                "WHERE scenario_tag = ? AND id = ? RETURNING *",
                (new_name, new_addr, new_active, scenario_tag.strip(), int(branch_id)),
            )
            row = cur.fetchone()
        return (
            {
                **dict(row),
                "is_active": bool(row["is_active"]),
                "created_at": str(row["created_at"] or ""),
            }
            if row
            else None
        )

    def delete_offline_branch(self, scenario_tag: str, branch_id: int) -> bool:
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                "DELETE FROM offline_branches WHERE scenario_tag = ? AND id = ?",
                (scenario_tag.strip(), int(branch_id)),
            )
            return int(getattr(cur, "rowcount", 0) or 0) > 0

    # --- Per-Shop CSKH Quick Reply Templates ---

    def create_reply_template(
        self,
        scenario_tag: str,
        *,
        title: str,
        content: str,
        category: str = "general",
        created_by: str = "owner",
    ) -> dict[str, Any]:
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                """
                INSERT INTO cskh_reply_templates (
                    scenario_tag, title, category, content, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                RETURNING *
                """,
                (
                    scenario_tag.strip(),
                    title.strip()[:120],
                    category.strip().lower()[:40] or "general",
                    content.strip()[:1200],
                    created_by.strip()[:120],
                    now_str,
                    now_str,
                ),
            )
            row = cur.fetchone()
        return {
            **dict(row),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def list_reply_templates(self, scenario_tag: str) -> list[dict[str, Any]]:
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                "SELECT * FROM cskh_reply_templates WHERE scenario_tag = ? ORDER BY id DESC",
                (scenario_tag.strip(),),
            ).fetchall()
        return [
            {
                **dict(r),
                "created_at": str(r["created_at"] or ""),
                "updated_at": str(r["updated_at"] or ""),
            }
            for r in rows
        ]

    def update_reply_template(
        self,
        scenario_tag: str,
        tpl_id: int,
        *,
        title: str | None = None,
        content: str | None = None,
        category: str | None = None,
    ) -> dict[str, Any] | None:
        now_str = _now_iso()
        with self.get_connection(read_only=False) as conn:
            prev = conn.execute(
                "SELECT * FROM cskh_reply_templates WHERE scenario_tag = ? AND id = ?",
                (scenario_tag.strip(), int(tpl_id)),
            ).fetchone()
            if not prev:
                return None
            new_title = title.strip()[:120] if title and title.strip() else str(prev["title"])
            new_content = (
                content.strip()[:1200] if content and content.strip() else str(prev["content"])
            )
            new_cat = (
                category.strip().lower()[:40]
                if category and category.strip()
                else str(prev["category"])
            )
            cur = conn.execute(
                """
                UPDATE cskh_reply_templates
                SET title = ?, content = ?, category = ?, updated_at = ?
                WHERE scenario_tag = ? AND id = ?
                RETURNING *
                """,
                (new_title, new_content, new_cat, now_str, scenario_tag.strip(), int(tpl_id)),
            )
            row = cur.fetchone()
        return (
            {
                **dict(row),
                "created_at": str(row["created_at"] or ""),
                "updated_at": str(row["updated_at"] or ""),
            }
            if row
            else None
        )

    def delete_reply_template(self, scenario_tag: str, tpl_id: int) -> bool:
        with self.get_connection(read_only=False) as conn:
            cur = conn.execute(
                "DELETE FROM cskh_reply_templates WHERE scenario_tag = ? AND id = ?",
                (scenario_tag.strip(), int(tpl_id)),
            )
            return int(getattr(cur, "rowcount", 0) or 0) > 0

    def list_shop_replies_for_export(
        self, scenario_tag: str, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Return joined reviews + latest CSKH replies for Offline store call/Zalo export."""
        with self.get_connection(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT r.review_id, r.product, r.branch_name, r.rating, r.text_raw,
                       r.customer_contact, r.created_at,
                       rr.id AS reply_id, rr.reply_text, rr.status AS reply_status,
                       rr.sent_at, rr.created_by
                FROM reviews r
                LEFT JOIN LATERAL (
                    SELECT id, reply_text, status, sent_at, created_by
                    FROM review_replies
                    WHERE scenario_tag = r.scenario_tag AND review_id = r.review_id
                    ORDER BY id DESC
                    LIMIT 1
                ) rr ON TRUE
                WHERE r.scenario_tag = ?
                ORDER BY r.created_at DESC NULLS LAST, r.review_id DESC
                LIMIT ?
                """,
                (scenario_tag.strip(), max(1, min(2000, int(limit)))),
            ).fetchall()
        return [dict(r) for r in rows]


# CreBy: MenBoyBMN
