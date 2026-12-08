"""Facebook Page Graph API connector for ratings, recommendations, and post comments."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from typing import Any

import requests

from ecomreview.connectors.base import BasePlatformConnector

_VALID_PAGE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{3,120}$")

_FB_LEAD_RE = re.compile(
    r"(?:\b(?:giá|bao nhiêu|bn|ib|inbox|tư vấn|còn hàng|còn size|ship|đặt hàng|"
    r"mua sao|mấy màu|màu nào|bảng size|chốt đơn|sỉ|lẻ|địa chỉ|ở đâu)\b|\?)",
    re.IGNORECASE,
)
_FB_COMPLAINT_RE = re.compile(
    r"\b(?:thấm|rách|lỗi|hỏng|tệ|lừa|thất vọng|sai mẫu|giao sai|thiếu|"
    r"trả hàng|hoàn tiền|mùi hôi|kém|chậm|bực|chán)\b",
    re.IGNORECASE,
)
_FB_SPAM_RE = re.compile(
    r"(?:vay vốn|lãi suất|tuyển dụng|cộng tác viên|kiếm tiền tại nhà|"
    r"http[s]?://bit\.ly|casino|xổ số)",
    re.IGNORECASE,
)


def classify_facebook_intent(text: str, rating: int | None = None) -> str:
    """Classify Facebook rating/comment text into 'lead', 'complaint', 'spam', or 'review'."""
    clean = " ".join((text or "").strip().split())
    if not clean:
        return "review"
    if _FB_SPAM_RE.search(clean):
        return "spam"
    has_complaint = bool(_FB_COMPLAINT_RE.search(clean))
    if rating is not None and int(rating) <= 2:
        return "complaint"
    if has_complaint:
        return "complaint"
    if rating is None and _FB_LEAD_RE.search(clean):
        return "lead"
    return "review"


class FacebookPageConnector(BasePlatformConnector):
    """Two-way connector for Facebook Page ratings and post comments via Graph API."""

    platform_name = "facebook"
    supports_reply = True
    auth_mode = "manual"

    def __init__(
        self,
        page_id: str | None = None,
        access_token: str | None = None,
        shop_name: str = "",
        include_comments: bool = True,
        graph_base_url: str | None = None,
    ) -> None:
        self.page_id = (page_id or "").strip()
        self.access_token = (access_token or "").strip()
        self.shop_name = shop_name.strip()
        self.include_comments = bool(include_comments)
        self.graph_base_url = (
            graph_base_url
            or os.getenv("FACEBOOK_GRAPH_BASE_URL", "https://graph.facebook.com/v20.0")
        ).rstrip("/")

    @classmethod
    def from_connection(cls, conn: dict[str, Any]) -> FacebookPageConnector:
        """Instantiate connector from an encrypted shop_marketplace_connections record."""
        cfg = conn.get("config_json") or {}
        return cls(
            page_id=str(conn.get("external_shop_id") or ""),
            access_token=str(conn.get("access_token") or ""),
            shop_name=str(conn.get("shop_name") or ""),
            include_comments=bool(cfg.get("include_comments", True)),
        )

    def is_configured(self) -> bool:
        return bool(self.page_id and _VALID_PAGE_ID_RE.match(self.page_id) and self.access_token)

    def fetch_reviews(
        self, since: datetime | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Pull Facebook Page ratings/recommendations and optionally feed comments."""
        if not self.is_configured():
            raise RuntimeError("FacebookPageConnector requires Page ID and Page Access Token.")

        max_items = max(1, min(200, int(limit)))
        since_utc: datetime | None = None
        if since is not None:
            since_utc = since if since.tzinfo else since.replace(tzinfo=timezone.utc)

        results: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        def _within_since(ts_str: str) -> bool:
            if not since_utc or not ts_str:
                return True
            try:
                dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt >= since_utc
            except ValueError:
                return True

        # 1. Page ratings / recommendations
        try:
            r_resp = requests.get(
                f"{self.graph_base_url}/{self.page_id}/ratings",
                params={
                    "access_token": self.access_token,
                    "fields": (
                        "created_time,rating,recommendation_type,review_text,open_graph_story"
                    ),
                    "limit": min(100, max_items),
                },
                timeout=15,
            )
            r_resp.raise_for_status()
            for item in (r_resp.json() or {}).get("data") or []:
                txt = str(item.get("review_text") or "").strip()
                if not txt:
                    continue
                created_raw = str(item.get("created_time") or "")
                if not _within_since(created_raw):
                    continue
                raw_rat = item.get("rating")
                if raw_rat is not None:
                    rating_val: int | None = max(1, min(5, round(float(raw_rat))))
                else:
                    rec_type = str(item.get("recommendation_type") or "").lower()
                    rating_val = (
                        5 if rec_type == "positive" else (1 if rec_type == "negative" else None)
                    )
                story_id = str((item.get("open_graph_story") or {}).get("id") or "")
                raw_id = (
                    story_id
                    or hashlib.sha256(f"{created_raw}|{txt}".encode("utf-8")).hexdigest()[:12]
                )
                rid = f"fb_{raw_id}"
                if rid in seen_ids:
                    continue
                seen_ids.add(rid)
                results.append(
                    {
                        "review_id": rid,
                        "platform": "facebook",
                        "shop": self.shop_name or self.page_id,
                        "product": self.shop_name or "Fanpage Review",
                        "rating": rating_val,
                        "text": txt,
                        "intent_type": classify_facebook_intent(txt, rating=rating_val),
                        "created_at": created_raw[:10] if len(created_raw) >= 10 else None,
                        "source": "facebook_api",
                    }
                )
        except Exception as exc:
            if not self.include_comments:
                raise exc

        # 2. Page post comments (unrated social feedback)
        if self.include_comments and len(results) < max_items:
            f_resp = requests.get(
                f"{self.graph_base_url}/{self.page_id}/feed",
                params={
                    "access_token": self.access_token,
                    "fields": "id,message,comments.limit(50){id,message,created_time}",
                    "limit": 20,
                },
                timeout=15,
            )
            f_resp.raise_for_status()
            for post in (f_resp.json() or {}).get("data") or []:
                post_snippet = str(post.get("message") or "").strip()[:50] or "Bài viết Fanpage"
                comments = ((post.get("comments") or {}).get("data")) or []
                for cm in comments:
                    if len(results) >= max_items:
                        break
                    c_txt = str(cm.get("message") or "").strip()
                    if not c_txt:
                        continue
                    c_time = str(cm.get("created_time") or "")
                    if not _within_since(c_time):
                        continue
                    cid = str(
                        cm.get("id")
                        or hashlib.sha256(f"{c_time}|{c_txt}".encode("utf-8")).hexdigest()[:12]
                    )
                    rid = f"fb_{cid}"
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    results.append(
                        {
                            "review_id": rid,
                            "platform": "facebook",
                            "shop": self.shop_name or self.page_id,
                            "product": post_snippet,
                            "rating": None,
                            "text": c_txt,
                            "intent_type": classify_facebook_intent(c_txt, rating=None),
                            "source_post_id": str(post.get("id") or "") or None,
                            "created_at": c_time[:10] if len(c_time) >= 10 else None,
                            "source": "facebook_api",
                        }
                    )

        return results[:max_items]

    def post_reply(self, external_review_id: str, reply_text: str) -> dict[str, Any]:
        """Reply to a Facebook Page comment/story via Graph API."""
        if not self.is_configured():
            raise RuntimeError("FacebookPageConnector requires Page ID and Page Access Token.")
        clean_id = str(external_review_id or "").strip()
        if clean_id.startswith("fb_"):
            clean_id = clean_id[3:]
        if not clean_id:
            raise ValueError("external_review_id cannot be empty.")

        resp = requests.post(
            f"{self.graph_base_url}/{clean_id}/comments",
            data={"message": reply_text, "access_token": self.access_token},
            timeout=15,
        )
        resp.raise_for_status()
        return {"status": "sent", "platform": "facebook", "response": resp.json() or {}}

    def fetch_messenger_conversations(self, limit: int = 25) -> list[dict[str, Any]]:
        """Fetch Messenger conversation threads for the configured Facebook Page."""
        if not self.is_configured():
            raise RuntimeError("FacebookPageConnector requires Page ID and Page Access Token.")
        resp = requests.get(
            f"{self.graph_base_url}/{self.page_id}/conversations",
            params={
                "access_token": self.access_token,
                "fields": "id,updated_time,unread_count,participants,snippet",
                "limit": max(1, min(100, int(limit))),
            },
            timeout=15,
        )
        resp.raise_for_status()
        return list((resp.json() or {}).get("data") or [])

    def fetch_thread_messages(self, thread_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Fetch recent Messenger messages inside a conversation thread."""
        if not self.is_configured():
            raise RuntimeError("FacebookPageConnector requires Page ID and Page Access Token.")
        resp = requests.get(
            f"{self.graph_base_url}/{thread_id}/messages",
            params={
                "access_token": self.access_token,
                "fields": "id,message,from,created_time",
                "limit": max(1, min(100, int(limit))),
            },
            timeout=15,
        )
        resp.raise_for_status()
        return list((resp.json() or {}).get("data") or [])

    def send_messenger_message(self, recipient_psid: str, text: str) -> dict[str, Any]:
        """Send a 1-to-1 Messenger reply to a Page-Scoped User ID (PSID)."""
        if not self.is_configured():
            raise RuntimeError("FacebookPageConnector requires Page ID and Page Access Token.")
        if not recipient_psid.strip():
            raise ValueError("recipient_psid cannot be empty.")
        resp = requests.post(
            f"{self.graph_base_url}/{self.page_id}/messages",
            params={"access_token": self.access_token},
            json={
                "messaging_type": "RESPONSE",
                "recipient": {"id": recipient_psid.strip()},
                "message": {"text": text.strip()},
            },
            timeout=15,
        )
        resp.raise_for_status()
        return {"status": "sent", "platform": "facebook_messenger", "response": resp.json() or {}}

    def send_private_reply(self, comment_id: str, text: str) -> dict[str, Any]:
        """Send a private inbox DM directly in response to a public Page comment."""
        if not self.is_configured():
            raise RuntimeError("FacebookPageConnector requires Page ID and Page Access Token.")
        clean_id = str(comment_id or "").strip()
        if clean_id.startswith("fb_"):
            clean_id = clean_id[3:]
        if not clean_id:
            raise ValueError("comment_id cannot be empty.")
        resp = requests.post(
            f"{self.graph_base_url}/{clean_id}/private_replies",
            data={"message": text.strip(), "access_token": self.access_token},
            timeout=15,
        )
        resp.raise_for_status()
        return {
            "status": "sent",
            "platform": "facebook_private_reply",
            "response": resp.json() or {},
        }

    def hide_comment(self, comment_id: str, is_hidden: bool = True) -> dict[str, Any]:
        """Hide or unhide a Page comment (useful for spam or off-topic harassment)."""
        if not self.is_configured():
            raise RuntimeError("FacebookPageConnector requires Page ID and Page Access Token.")
        clean_id = str(comment_id or "").strip()
        if clean_id.startswith("fb_"):
            clean_id = clean_id[3:]
        if not clean_id:
            raise ValueError("comment_id cannot be empty.")
        resp = requests.post(
            f"{self.graph_base_url}/{clean_id}",
            data={"is_hidden": "true" if is_hidden else "false", "access_token": self.access_token},
            timeout=15,
        )
        resp.raise_for_status()
        return {"status": "ok", "is_hidden": bool(is_hidden), "response": resp.json() or {}}


# CreBy: MenBoyBMN
