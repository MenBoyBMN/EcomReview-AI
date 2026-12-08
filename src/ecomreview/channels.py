"""Canonical 5-type shop registry, channel normalization, and policy classification."""

from __future__ import annotations

import re
from typing import Any

SHOP_TYPES: tuple[str, ...] = (
    "shopee",
    "tiktok",
    "facebook",
    "website",
    "offline_store",
)

MARKETPLACE_CHANNELS: frozenset[str] = frozenset({"shopee", "tiktok"})

CHANNEL_REGISTRY: dict[str, dict[str, Any]] = {
    "shopee": {
        "code": "shopee",
        "label": "Shopee",
        "category": "marketplace",
        "default_has_rating": True,
        "strict_offplatform_policy": True,
        "allow_manual_review_entry": False,
        "supports_excel_import": True,
        "supports_oauth_sync": True,
        "supports_reply_push": True,
        "description": (
            "Gian hàng Shopee: đồng bộ OAuth thật + Excel/CSV, phân tích SKU & rủi ro điểm sao."
        ),
    },
    "tiktok": {
        "code": "tiktok",
        "label": "TikTok Shop",
        "category": "marketplace",
        "default_has_rating": True,
        "strict_offplatform_policy": True,
        "allow_manual_review_entry": False,
        "supports_excel_import": True,
        "supports_oauth_sync": True,
        "supports_reply_push": True,
        "description": (
            "Gian hàng TikTok Shop: đồng bộ OAuth thật + Excel/CSV, "
            "giám sát NRR & sai mẫu Live/Video."
        ),
    },
    "facebook": {
        "code": "facebook",
        "label": "Facebook",
        "category": "social",
        "default_has_rating": False,
        "strict_offplatform_policy": False,
        "allow_manual_review_entry": True,
        "supports_excel_import": True,
        "supports_oauth_sync": True,
        "supports_reply_push": True,
        "description": (
            "Fanpage Facebook: gom đánh giá, comment bài viết & Messenger 2 chiều, "
            "tách Lead vs Khiếu nại."
        ),
    },
    "website": {
        "code": "website",
        "label": "Website riêng",
        "category": "web_bridge",
        "default_has_rating": True,
        "strict_offplatform_policy": False,
        "allow_manual_review_entry": False,
        "supports_excel_import": True,
        "supports_oauth_sync": False,
        "supports_reply_push": True,
        "description": (
            "Website TMĐT riêng: cầu REST API 2 chiều (Push/Pull + Reply Webhook HMAC) "
            "+ Excel/CSV dự phòng."
        ),
    },
    "offline_store": {
        "code": "offline_store",
        "label": "Cửa hàng Offline",
        "category": "offline",
        "default_has_rating": True,
        "strict_offplatform_policy": False,
        "allow_manual_review_entry": True,
        "supports_excel_import": True,
        "supports_oauth_sync": False,
        "supports_reply_push": False,
        "description": (
            "Cửa hàng ngoài đời thực: nạp Excel/CSV theo chi nhánh & mã QR góp ý tại quầy."
        ),
    },
}

_CHANNEL_ALIASES: dict[str, str] = {
    "shopee": "shopee",
    "shp": "shopee",
    "shopee_vn": "shopee",
    "tiktok": "tiktok",
    "tiktok_shop": "tiktok",
    "tiktokshop": "tiktok",
    "tts": "tiktok",
    "fb": "facebook",
    "facebook": "facebook",
    "facebook_page": "facebook",
    "fanpage": "facebook",
    "web": "website",
    "website": "website",
    "web_bridge": "website",
    "own_web": "website",
    "offline": "offline_store",
    "offline_store": "offline_store",
    "store": "offline_store",
    "cua_hang": "offline_store",
    "pos": "offline_store",
}


def normalize_channel(raw: str | None, default: str = "shopee") -> str:
    """Normalize channel/platform string into canonical supported slug."""
    cleaned = re.sub(r"[\s\-]+", "_", str(raw or "").strip().lower())
    cleaned = re.sub(r"[^a-z0-9_]", "", cleaned).strip("_")
    if not cleaned:
        return default
    if cleaned in _CHANNEL_ALIASES:
        return _CHANNEL_ALIASES[cleaned]
    if cleaned in CHANNEL_REGISTRY:
        return cleaned
    return default


def normalize_shop_type(raw: str | None, default: str = "shopee") -> str:
    """Normalize shop_type strictly to one of the 5 canonical SHOP_TYPES."""
    norm = normalize_channel(raw, default=default)
    return norm if norm in SHOP_TYPES else default


def is_manual_entry_allowed(shop_type: str | None) -> bool:
    """Return True only when single-review manual form entry is permitted for this shop_type."""
    meta = get_shop_type_meta(shop_type)
    return bool(meta.get("allow_manual_review_entry", False))


def get_shop_type_meta(shop_type: str | None) -> dict[str, Any]:
    """Return canonical metadata dictionary for a shop_type."""
    norm = normalize_shop_type(shop_type, default="shopee")
    return dict(CHANNEL_REGISTRY[norm])


def list_shop_types() -> list[dict[str, Any]]:
    """Return all 5 canonical shop types metadata in display order."""
    return [dict(CHANNEL_REGISTRY[code]) for code in SHOP_TYPES]


def is_marketplace_channel(channel: str | None) -> bool:
    """Return True if channel follows strict e-commerce marketplace off-platform rules.

    Default ``None`` returns True so existing marketplace-first callers remain strict.
    """
    if channel is None or not str(channel).strip():
        return True
    return normalize_channel(channel) in MARKETPLACE_CHANNELS


def has_marketplace_channels(channels: list[str] | tuple[str, ...] | None) -> bool:
    """Return True if any configured channel is a strict marketplace (or when unspecified)."""
    if not channels:
        return True
    return any(normalize_channel(ch) in MARKETPLACE_CHANNELS for ch in channels if str(ch).strip())


def get_channel_label(channel: str | None) -> str:
    """Return human-friendly display label for a channel code."""
    norm = normalize_channel(channel, default="shopee")
    meta = CHANNEL_REGISTRY.get(norm)
    if meta:
        return str(meta["label"])
    return norm.replace("_", " ").title()


def list_channels() -> list[dict[str, Any]]:
    """Return the 3 external two-way platform connector channels in display order."""
    return [dict(CHANNEL_REGISTRY[c]) for c in ("shopee", "tiktok", "facebook")]


# CreBy: MenBoyBMN
