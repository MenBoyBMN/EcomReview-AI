"""Review ingestion service for the EcomReview AI FastAPI Backend."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import os
import re
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import openpyxl

from ecomreview.agent.playbook_loader import normalize_industry
from ecomreview.analyze.factory import get_analyzer
from ecomreview.billing.quota_service import (
    assert_method_quota,
    build_quota_guard,
    record_batch_usage,
)
from ecomreview.channels import normalize_channel, normalize_shop_type
from ecomreview.db.database import DatabaseManager
from ecomreview.normalize import normalize_social_text
from ecomreview.schemas import AspectOpinion, Polarity
from ecomreview.security import scrub_pii

logger = logging.getLogger(__name__)

MAX_UPLOAD_FILE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_UPLOAD_ROWS = 1000
MAX_ASYNC_UPLOAD_ROWS = 5000
DEFAULT_ANALYSIS_WORKERS = 6
DEFAULT_OLLAMA_ANALYSIS_WORKERS = 1
DEFAULT_DB_BATCH_SIZE = 100


def _resolve_int_env(var_name: str, default: int, low: int = 1, high: int = 1000) -> int:
    raw = os.getenv(var_name, "").strip()
    if raw.isdigit():
        return max(low, min(high, int(raw)))
    return default


_INVALID_RATING = object()

_COLUMN_ALIASES: dict[str, set[str]] = {
    "review_id": {
        "review_id",
        "id",
        "ma danh gia",
        "ma don hang",
        "ma don",
        "ma phieu",
        "order_id",
        "order id",
        "order sn",
        "order number",
        "review id",
        "comment id",
        "stt",
    },
    "text": {
        "text",
        "text_raw",
        "comment",
        "binh luan",
        "noi dung",
        "noi dung danh gia",
        "noi dung phan hoi",
        "danh gia",
        "danh gia cua nguoi mua",
        "review",
        "review text",
        "review content",
        "buyer comment",
        "content",
        "phan hoi",
        "gop y",
        "y kien khach hang",
        "nhan xet",
        "feedback",
        "tin nhan",
        "mo ta",
    },
    "rating": {
        "rating",
        "star",
        "stars",
        "so sao",
        "danh gia sao",
        "diem",
        "diem danh gia",
        "score",
        "buyer rating",
        "rating star",
        "product rating",
        "muc do hai long",
        "chat luong",
    },
    "platform": {"platform", "san", "kenh", "channel", "kenh ban", "kenh ban hang", "nguon"},
    "shop": {"shop", "gian hang", "store", "shop name", "ten shop", "chi nhanh", "cua hang"},
    "product": {
        "product",
        "ten san pham",
        "san pham",
        "ten mat hang",
        "ten hang",
        "mat hang",
        "dich vu",
        "sku",
        "product name",
        "item name",
    },
    "variation": {
        "variation",
        "phan loai",
        "phan loai hang",
        "variant",
        "model name",
        "mau size",
    },
    "created_at": {
        "created_at",
        "date",
        "ngay",
        "ngay danh gia",
        "ngay tao",
        "thoi gian",
        "thoi gian danh gia",
        "dau thoi gian",
        "timestamp",
        "review time",
        "review date",
        "create time",
    },
}

IMPORT_PRESETS: dict[str, dict[str, Any]] = {
    "generic": {
        "preset": "generic",
        "label": "Chuẩn 3 kênh (Shopee / TikTok / Facebook)",
        "description": (
            "Mẫu chuẩn hỗ trợ 3 kênh đồng bộ 2 chiều: Shopee, TikTok Shop và Facebook."
        ),
        "default_platform": "shopee",
        "sample_headers": ["review_id", "platform", "product", "rating", "text", "created_at"],
        "sample_rows": [
            [
                "rev_001",
                "facebook",
                "Áo thun Cotton",
                "",
                "Vải mát mặc thích, nhưng rep inbox hơi chậm",
                "2026-12-01",
            ],
            [
                "rev_002",
                "shopee",
                "Áo khoác gió",
                "5",
                "Đóng gói cẩn thận, giao hàng nhanh",
                "2026-12-02",
            ],
        ],
    },
    "facebook_export": {
        "preset": "facebook_export",
        "label": "Facebook / Pancake Export",
        "description": (
            "Bình luận & đánh giá khách từ Fanpage / Pancake "
            "(Comment ID, San pham, Binh luan, Thoi gian)."
        ),
        "default_platform": "facebook",
        "sample_headers": ["Comment ID", "San pham", "Binh luan", "Thoi gian"],
        "sample_rows": [
            [
                "FB_5001",
                "Set váy công sở",
                "Form đẹp lắm shop ơi nhưng inbox hỏi size hơi lâu rep",
                "2026-12-01",
            ],
        ],
    },
}


def list_import_presets() -> list[dict[str, Any]]:
    """Return metadata for supported Vietnamese SME CSV/Excel import presets."""
    return [
        {
            "preset": meta["preset"],
            "label": meta["label"],
            "description": meta["description"],
            "default_platform": meta["default_platform"],
            "sample_headers": list(meta["sample_headers"]),
        }
        for meta in IMPORT_PRESETS.values()
    ]


def build_import_template_csv(preset: str = "generic") -> bytes:
    """Build a UTF-8 BOM CSV template file for a given import preset."""
    key = (preset or "generic").strip().lower()
    meta = IMPORT_PRESETS.get(key) or IMPORT_PRESETS["generic"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(meta["sample_headers"])
    for row in meta["sample_rows"]:
        writer.writerow(row)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _normalize_header(raw: Any) -> str:
    """Normalize spreadsheet/CSV column header to lowercase ASCII tokens."""
    txt = str(raw or "").strip().lower().replace("_", " ")
    txt = unicodedata.normalize("NFD", txt)
    txt = "".join(ch for ch in txt if unicodedata.category(ch) != "Mn")
    txt = txt.replace("đ", "d")
    return re.sub(r"\s+", " ", txt)


def _map_headers(headers: list[Any]) -> dict[str, int]:
    """Map canonical review fields to 0-based column indices."""
    col_map: dict[str, int] = {}
    for idx, h in enumerate(headers):
        norm_h = _normalize_header(h)
        if not norm_h:
            continue
        for canonical, aliases in _COLUMN_ALIASES.items():
            norm_aliases = {a.replace("_", " ") for a in aliases}
            if norm_h in norm_aliases and canonical not in col_map:
                col_map[canonical] = idx
                break
    return col_map


def _parse_rating(raw_val: Any) -> int | None | object:
    """Parse optional integer rating 1..5; return None when empty or _INVALID_RATING on error."""
    if isinstance(raw_val, bool):
        return _INVALID_RATING
    if raw_val is None or str(raw_val).strip() == "":
        return None
    txt = str(raw_val).strip()
    try:
        fval = float(txt)
        if 1.0 <= fval <= 5.0:
            return round(fval)
        return _INVALID_RATING
    except ValueError:
        m = re.match(r"^([1-5])(?:\s*(?:sao|/5))?$", txt, re.IGNORECASE)
        return int(m.group(1)) if m else _INVALID_RATING


def parse_review_file(
    filename: str,
    content: bytes,
    default_platform: str = "shopee",
    default_shop: str = "",
    default_product: str = "",
    max_rows: int = MAX_UPLOAD_ROWS,
    preset: str = "generic",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse an uploaded .csv or .xlsx review batch into valid records and skipped rows."""
    if len(content) > MAX_UPLOAD_FILE_BYTES:
        raise ValueError("Kích thước tệp vượt quá giới hạn 5 MB.")

    suffix = Path(filename or "").suffix.lower()
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(filename or "upload").stem)[:24] or "upload"

    raw_rows: list[list[Any]] = []
    if suffix == ".csv":
        decoded = ""
        for enc in ("utf-8-sig", "utf-8", "cp1258", "latin-1"):
            try:
                decoded = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not decoded.strip():
            raise ValueError("Tệp CSV rỗng hoặc không thể giải mã ký tự.")
        reader = csv.reader(io.StringIO(decoded))
        raw_rows = [list(r) for r in reader]
    elif suffix == ".xlsx":
        try:
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:
            raise ValueError(f"Không thể đọc tệp Excel (.xlsx): {exc}") from exc
        try:
            ws = wb.active
            if ws is None:
                raise ValueError("Tệp Excel không có sheet dữ liệu hợp lệ.")
            raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    else:
        raise ValueError("Định dạng không được hỗ trợ. Chỉ chấp nhận tệp .csv hoặc .xlsx.")

    non_empty_rows = [r for r in raw_rows if any(c is not None and str(c).strip() for c in r)]
    if len(non_empty_rows) < 2:
        raise ValueError("Tệp phải có ít nhất 1 dòng tiêu đề và 1 dòng dữ liệu đánh giá.")

    col_map = _map_headers(non_empty_rows[0])
    if "text" not in col_map:
        raise ValueError(
            "Không tìm thấy cột nội dung đánh giá (hỗ trợ: text, binh_luan, noi_dung, comment)."
        )

    data_rows = non_empty_rows[1:]
    if len(data_rows) > max_rows:
        raise ValueError(f"Số lượng dòng vượt quá giới hạn tối đa {max_rows} dòng/lần tải.")

    valid_reviews: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []

    def _cell(row: list[Any], field: str) -> Any:
        idx = col_map.get(field)
        return row[idx] if idx is not None and idx < len(row) else None

    preset_meta = IMPORT_PRESETS.get((preset or "generic").strip().lower())
    eff_default_plat = normalize_channel(
        default_platform or (preset_meta or {}).get("default_platform") or "shopee",
        default="shopee",
    )

    seen_content_counts: dict[str, int] = {}
    for row_idx, row in enumerate(data_rows, start=2):
        text_val = str(_cell(row, "text") or "").strip()
        if not text_val:
            skipped_rows.append({"row": row_idx, "reason": "Nội dung bình luận trống"})
            continue

        rating_parsed = _parse_rating(_cell(row, "rating"))
        if rating_parsed is _INVALID_RATING:
            skipped_rows.append({"row": row_idx, "reason": "Số sao (rating) không hợp lệ (1-5)"})
            continue
        rating_val: int | None = rating_parsed if isinstance(rating_parsed, int) else None

        platform_val = normalize_channel(
            _cell(row, "platform") or eff_default_plat,
            default=eff_default_plat,
        )
        shop_val = str(_cell(row, "shop") or default_shop).strip() or default_shop
        raw_prod = str(_cell(row, "product") or "").strip()
        raw_var = str(_cell(row, "variation") or "").strip()
        product_val = raw_prod or raw_var or default_product
        variation_val = raw_var
        created_raw = _cell(row, "created_at")
        created_str = str(created_raw).strip() if created_raw is not None else ""
        created_val = created_str[:10] if created_str else None

        raw_rid = _cell(row, "review_id")
        if raw_rid is not None and str(raw_rid).strip():
            review_id = str(raw_rid).strip()
        else:
            sig = f"{platform_val}|{rating_val}|{created_val or ''}|{text_val}"
            occ = seen_content_counts.get(sig, 0)
            seen_content_counts[sig] = occ + 1
            dedup_input = sig if occ == 0 else f"{sig}#{occ}"
            review_id = f"{stem}_{hashlib.sha256(dedup_input.encode('utf-8')).hexdigest()[:8]}"

        valid_reviews.append(
            {
                "review_id": review_id,
                "platform": platform_val,
                "shop": shop_val,
                "product": product_val,
                "variation": variation_val,
                "rating": rating_val,
                "text": text_val,
                "created_at": created_val,
                "source": f"file_{suffix.lstrip('.')}",
            }
        )

    return valid_reviews, skipped_rows


def detect_review_anomalies(
    text_raw: str,
    norm_text: str,
    rating: int | None,
    opinions: list[dict[str, Any]],
    dup_count: int = 1,
) -> list[str]:
    """Flag spam, seeding duplicates, and hidden complaints in 4-5 star reviews."""
    flags: list[str] = []
    raw_s = (text_raw or "").strip()
    if re.search(r"(.)\1{5,}", raw_s):
        flags.append("SPAM_REPEATED_CHARS")
    elif len(raw_s) >= 8:
        non_space = [ch for ch in raw_s if not ch.isspace()]
        if non_space and (sum(1 for ch in non_space if ch.isalpha()) / len(non_space)) < 0.30:
            flags.append("SPAM_REPEATED_CHARS")

    if len((norm_text or "").strip()) >= 20 and dup_count >= 3:
        flags.append("SEEDING_DUPLICATE")

    if (
        rating is not None
        and int(rating) >= 4
        and any(str(op.get("polarity", "")).lower() == "negative" for op in opinions)
    ):
        flags.append("HIDDEN_COMPLAINT")

    return flags


def ingest_review_batch(
    db: DatabaseManager,
    reviews: list[dict[str, Any]],
    scenario_tag: str = "real_shop",
    analyzer_method: str = "a1_gemini_v2",
    progress_callback: Callable[[int, int], None] | None = None,
    max_workers: int | None = None,
    shop_type: str | None = None,
) -> dict[str, Any]:
    """Process, sanitize, analyze (batch/hybrid/cache), and bulk-upsert a batch of reviews.

    Args:
        db: DatabaseManager instance.
        reviews: List of review dictionaries containing text, platform, rating, etc.
        scenario_tag: Target scenario partition.
        analyzer_method: Method identifier ('auto', 'a1_gemini_v2', 'a1_ollama', 'b1_rule').
        progress_callback: Optional callback invoked with (processed_count, total_count).
        max_workers: Optional bounded worker thread count for LLM/rule ABSA extraction.
        shop_type: Optional canonical single shop_type ('shopee', 'tiktok',
            'facebook', 'website', or 'offline_store').

    Returns:
        Summary dict containing inserted_count, analyzer_method, and ai_optimization_stats.
    """
    effective_method = analyzer_method
    is_auto = effective_method.strip().lower() == "auto"
    quota_guard: Any = None
    eff_industry = "raincoat"
    eff_shop_type: str | None = normalize_shop_type(shop_type) if shop_type else None
    try:
        shop_meta = db.get_pilot_shop(scenario_tag, include_secret=False)
        if shop_meta:
            if shop_meta.get("industry"):
                eff_industry = normalize_industry(str(shop_meta["industry"]))
            if eff_shop_type is None and shop_meta.get("shop_type"):
                eff_shop_type = normalize_shop_type(str(shop_meta["shop_type"]))
    except Exception:
        eff_industry = "raincoat"
    analyzer = (
        get_analyzer(effective_method)
        if eff_industry == "raincoat"
        else get_analyzer(effective_method, industry=eff_industry)
    )
    actual_method = effective_method
    fallback_triggered = False
    ai_optimization_stats: dict[str, Any] = {}

    seen_batch_sigs: dict[str, int] = {}
    prepared: list[dict[str, Any]] = []
    need_analysis_indices: list[int] = []

    for item in reviews:
        raw_text = str(item.get("text") or item.get("text_raw") or "").strip()
        if not raw_text:
            continue

        clean_raw = scrub_pii(raw_text)
        norm_txt = normalize_social_text(clean_raw, enable=True)
        platform = normalize_channel(item.get("platform"), default="tiktok")
        shop = str(item.get("shop") or "").strip() or scenario_tag
        product = str(item.get("product") or "").strip()
        variation = str(item.get("variation") or "").strip()[:160]
        parsed_rating = _parse_rating(item.get("rating"))
        rating: int | None = parsed_rating if isinstance(parsed_rating, int) else None
        created_at = item.get("created_at")

        raw_rid = item.get("review_id")
        if raw_rid is not None and str(raw_rid).strip() and str(raw_rid).strip().lower() != "none":
            review_id = str(raw_rid).strip()
        else:
            sig = f"{platform}|{rating}|{clean_raw}"
            occ = seen_batch_sigs.get(sig, 0)
            seen_batch_sigs[sig] = occ + 1
            dedup_key = sig if occ == 0 else f"{sig}#{occ}"
            review_id = f"rev_{hashlib.sha256(dedup_key.encode('utf-8')).hexdigest()[:10]}"

        opinions = item.get("opinions")
        if opinions:
            ops: list[dict[str, Any]] = []
            raw_lower = clean_raw.lower()
            norm_lower = norm_txt.lower()
            for op in opinions:
                if not isinstance(op, dict):
                    continue
                ev_str = scrub_pii(str(op.get("evidence") or clean_raw[:30])).strip()
                validated_op = AspectOpinion.model_validate(
                    {
                        "aspect": str(op.get("aspect", "GENERAL")).upper(),
                        "polarity": str(op.get("polarity", "neutral")).lower(),
                        "evidence": ev_str or clean_raw[:30],
                    }
                )
                ev_lower = validated_op.evidence.strip().lower()
                ev_ok = bool(ev_lower and (ev_lower in raw_lower or ev_lower in norm_lower))
                ops.append(
                    {
                        "aspect": validated_op.aspect.value,
                        "polarity": validated_op.polarity.value,
                        "evidence": validated_op.evidence,
                        "evidence_ok": ev_ok,
                    }
                )
            if item.get("overall_sentiment"):
                ov_sent = str(item.get("overall_sentiment")).lower()
            elif rating is not None and rating <= 2:
                ov_sent = "negative"
            elif rating == 3:
                ov_sent = "neutral"
            elif ops and any(op.get("polarity") == "negative" for op in ops):
                ov_sent = "negative"
            else:
                ov_sent = "positive"
            prepared.append(
                {
                    "review_id": review_id,
                    "scenario_tag": scenario_tag,
                    "platform": platform,
                    "shop": shop,
                    "product": product,
                    "variation": variation,
                    "rating": rating,
                    "text_raw": clean_raw,
                    "text_norm": norm_txt,
                    "source": str(item.get("source") or "upload"),
                    "intent_type": str(item.get("intent_type") or "review"),
                    "source_post_id": item.get("source_post_id"),
                    "branch_name": item.get("branch_name"),
                    "customer_contact": item.get("customer_contact"),
                    "external_author_id": item.get("external_author_id"),
                    "overall_sentiment": ov_sent,
                    "informative": bool(item.get("informative", True)),
                    "opinions": ops,
                    "analyzer_method": analyzer_method,
                    "created_at": str(created_at) if created_at else None,
                    "used_fallback": False,
                }
            )
        else:
            idx = len(prepared)
            prepared.append(
                {
                    "review_id": review_id,
                    "scenario_tag": scenario_tag,
                    "platform": platform,
                    "shop": shop,
                    "product": product,
                    "variation": variation,
                    "rating": rating,
                    "text_raw": clean_raw,
                    "text_norm": norm_txt,
                    "source": str(item.get("source") or "upload"),
                    "intent_type": item.get("intent_type"),
                    "source_post_id": item.get("source_post_id"),
                    "branch_name": item.get("branch_name"),
                    "customer_contact": item.get("customer_contact"),
                    "external_author_id": item.get("external_author_id"),
                    "overall_sentiment_override": item.get("overall_sentiment"),
                    "overall_sentiment": "neutral",
                    "informative": True,
                    "opinions": [],
                    "analyzer_method": analyzer_method,
                    "created_at": str(created_at) if created_at else None,
                    "used_fallback": False,
                }
            )
            need_analysis_indices.append(idx)

    def _analyze_one(rec_idx: int) -> tuple[int, dict[str, Any]]:
        rec = prepared[rec_idx]
        if is_auto:
            res = analyzer.analyze_review(rec["text_raw"], quota_guard=quota_guard)
        else:
            res = analyzer.analyze_review(rec["text_raw"])
        used_fb = (
            bool(getattr(analyzer, "last_used_fallback", False))
            if hasattr(analyzer, "last_used_fallback")
            else bool(getattr(analyzer, "quota_exhausted", False))
        )
        fb_flag = bool(effective_method.startswith("a1") and used_fb)
        item_method = f"{effective_method}+b1_fallback" if fb_flag else effective_method
        switch_reasons: list[str] = []
        if is_auto:
            item_method = str(getattr(analyzer, "last_method_used", "b1_rule"))
            switch_reasons = list(getattr(analyzer, "last_switch_reasons", []))
            fb_flag = False
        ov_sent = rec["overall_sentiment_override"] or (
            res.overall_sentiment.value
            if isinstance(res.overall_sentiment, Polarity)
            else str(res.overall_sentiment)
        )
        ops = [
            {
                "aspect": op.aspect.value if hasattr(op.aspect, "value") else str(op.aspect),
                "polarity": op.polarity.value
                if hasattr(op.polarity, "value")
                else str(op.polarity),
                "evidence": op.evidence,
                "evidence_ok": getattr(op, "evidence_ok", True),
            }
            for op in res.opinions
        ]
        return rec_idx, {
            "overall_sentiment": ov_sent,
            "informative": bool(res.informative),
            "opinions": ops,
            "analyzer_method": item_method,
            "used_fallback": fb_flag,
            "switch_reasons": switch_reasons,
        }

    if need_analysis_indices:
        if is_auto:
            quota_guard = build_quota_guard(db, scenario_tag)
        else:
            assert_method_quota(
                db, scenario_tag, effective_method, needed=len(need_analysis_indices)
            )
        if hasattr(analyzer, "analyze_batch"):
            batch_inputs = [
                {
                    "review_id": prepared[rec_idx]["review_id"],
                    "text_raw": prepared[rec_idx]["text_raw"],
                    "rating": prepared[rec_idx]["rating"],
                }
                for rec_idx in need_analysis_indices
            ]
            batch_kw: dict[str, Any] = {
                "batch_size": 8 if "ollama" in effective_method.lower() else 12,
                "shop_type": eff_shop_type,
                "enable_hybrid_routing": True,
            }
            if is_auto:
                batch_kw["quota_guard"] = quota_guard
            batch_results, batch_stats = analyzer.analyze_batch(batch_inputs, **batch_kw)
            ai_optimization_stats = {
                k: v for k, v in batch_stats.items() if k not in {"intent_by_rid", "method_by_rid"}
            }
            method_by_rid = batch_stats.get("method_by_rid") or {}
            intent_by_rid = batch_stats.get("intent_by_rid") or {}
            shared_switch_reasons = list(batch_stats.get("switch_reasons") or [])

            for rec_idx in need_analysis_indices:
                rec = prepared[rec_idx]
                rid = rec["review_id"]
                res = batch_results[rid]
                raw_m = str(method_by_rid.get(rid) or effective_method)
                if is_auto:
                    item_method = (
                        "a1_gemini_v2"
                        if "gemini" in raw_m
                        else ("a1_ollama" if "ollama" in raw_m else "b1_rule")
                    )
                    fb_flag = False
                    item_reasons = shared_switch_reasons if item_method != "a1_gemini_v2" else []
                else:
                    fb_flag = bool(effective_method.startswith("a1") and "+b1_fallback" in raw_m)
                    item_method = f"{effective_method}+b1_fallback" if fb_flag else effective_method
                    item_reasons = []
                    if fb_flag:
                        fallback_triggered = True
                ov_sent = rec["overall_sentiment_override"] or (
                    res.overall_sentiment.value
                    if isinstance(res.overall_sentiment, Polarity)
                    else str(res.overall_sentiment)
                )
                ops = [
                    {
                        "aspect": op.aspect.value
                        if hasattr(op.aspect, "value")
                        else str(op.aspect),
                        "polarity": op.polarity.value
                        if hasattr(op.polarity, "value")
                        else str(op.polarity),
                        "evidence": op.evidence,
                        "evidence_ok": getattr(op, "evidence_ok", True),
                    }
                    for op in res.opinions
                ]
                patch = {
                    "overall_sentiment": ov_sent,
                    "informative": bool(res.informative),
                    "opinions": ops,
                    "analyzer_method": item_method,
                    "used_fallback": fb_flag,
                    "switch_reasons": item_reasons,
                }
                if not rec.get("intent_type"):
                    patch["intent_type"] = str(intent_by_rid.get(rid) or "review")
                rec.update(patch)
        else:
            if max_workers is not None:
                configured_workers = max_workers
            elif effective_method.strip().lower() in {"a1_ollama", "ollama", "ollama_qwen"}:
                configured_workers = _resolve_int_env(
                    "OLLAMA_ANALYSIS_WORKERS", DEFAULT_OLLAMA_ANALYSIS_WORKERS, 1, 4
                )
            else:
                configured_workers = _resolve_int_env(
                    "ECOMREVIEW_ANALYSIS_WORKERS", DEFAULT_ANALYSIS_WORKERS, 1, 16
                )
            eff_workers = max(1, min(16, configured_workers, len(need_analysis_indices)))
            if eff_workers > 1 and len(need_analysis_indices) > 1:
                with ThreadPoolExecutor(max_workers=eff_workers) as pool:
                    for rec_idx, patch in pool.map(_analyze_one, need_analysis_indices):
                        prepared[rec_idx].update(patch)
                        if not prepared[rec_idx].get("intent_type"):
                            prepared[rec_idx]["intent_type"] = "review"
                        if patch["used_fallback"]:
                            fallback_triggered = True
            else:
                for rec_idx in need_analysis_indices:
                    _, patch = _analyze_one(rec_idx)
                    prepared[rec_idx].update(patch)
                    if not prepared[rec_idx].get("intent_type"):
                        prepared[rec_idx]["intent_type"] = "review"
                    if patch["used_fallback"]:
                        fallback_triggered = True
    for rec in prepared:
        if not rec.get("intent_type"):
            rec["intent_type"] = "review"

    norm_counts: dict[str, int] = {}
    for rec in prepared:
        key_n = str(rec.get("text_norm") or "").strip().lower()
        if key_n:
            norm_counts[key_n] = norm_counts.get(key_n, 0) + 1

    for rec in prepared:
        key_n = str(rec.get("text_norm") or "").strip().lower()
        rec["anomaly_flags"] = detect_review_anomalies(
            text_raw=str(rec.get("text_raw") or ""),
            norm_text=key_n,
            rating=rec.get("rating"),
            opinions=list(rec.get("opinions") or []),
            dup_count=norm_counts.get(key_n, 1),
        )

    batch_size = _resolve_int_env("ECOMREVIEW_DB_BATCH_SIZE", DEFAULT_DB_BATCH_SIZE, 10, 500)
    inserted = 0
    total_prepared = len(prepared)
    for start in range(0, total_prepared, batch_size):
        chunk = prepared[start : start + batch_size]
        inserted += db.bulk_upsert_reviews_and_opinions(chunk, chunk_size=batch_size)
        if progress_callback is not None:
            progress_callback(inserted, len(reviews))

    if fallback_triggered:
        actual_method = f"{effective_method}+b1_fallback"

    auto_breakdown: dict[str, int] = {}
    auto_reasons: list[str] = []
    if is_auto:
        for idx in need_analysis_indices:
            rec = prepared[idx]
            m_used = str(rec.get("analyzer_method") or "b1_rule")
            auto_breakdown[m_used] = auto_breakdown.get(m_used, 0) + 1
            for reason in rec.get("switch_reasons") or []:
                if reason not in auto_reasons:
                    auto_reasons.append(reason)
        fallback_triggered = bool(auto_reasons)
        if auto_breakdown:
            actual_method = max(auto_breakdown, key=lambda k: auto_breakdown[k])

    llm_used_cnt = 0
    rule_used_cnt = 0
    gemini_used_cnt = 0
    ollama_used_cnt = 0
    for rec in prepared:
        rec_m = str(rec.get("analyzer_method") or "")
        if rec.get("used_fallback") or not rec_m.startswith("a1"):
            rule_used_cnt += 1
        else:
            llm_used_cnt += 1
            if "ollama" in rec_m:
                ollama_used_cnt += 1
            else:
                gemini_used_cnt += 1
    if inserted > 0:
        record_batch_usage(
            db=db,
            scenario_tag=scenario_tag,
            llm_count=llm_used_cnt,
            rule_count=rule_used_cnt,
            gemini_count=gemini_used_cnt,
            ollama_count=ollama_used_cnt,
        )

    return {
        "scenario_tag": scenario_tag,
        "inserted_count": inserted,
        "analyzer_method": actual_method if inserted > 0 else effective_method,
        "fallback_triggered": fallback_triggered,
        "analyzer_requested": effective_method,
        "analyzer_breakdown": auto_breakdown,
        "switch_reasons": auto_reasons[:6],
        "ai_optimization_stats": ai_optimization_stats,
    }


def analyze_unparsed_reviews(
    db: DatabaseManager,
    scenario_tag: str,
    analyzer_method: str = "a1_gemini_v2",
    progress_callback: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Analyze reviews without opinions, enforcing per-engine quota and usage tracking."""
    with db.get_connection(read_only=True) as conn:
        unparsed = conn.execute(
            """
            SELECT r.* FROM reviews r
            LEFT JOIN opinions o
              ON r.review_id = o.review_id AND r.scenario_tag = o.scenario_tag
            WHERE r.scenario_tag = ?
            GROUP BY r.review_id, r.scenario_tag
            HAVING COUNT(o.id) = 0
            """,
            (scenario_tag,),
        ).fetchall()

    if not unparsed:
        return {
            "unparsed_count": 0,
            "analyzer_method": analyzer_method,
            "fallback_triggered": False,
            "analyzer_breakdown": {},
            "switch_reasons": [],
        }

    review_dicts = []
    for r in unparsed:
        row_map = dict(r)
        review_dicts.append(
            {
                "review_id": str(row_map["review_id"]),
                "platform": str(row_map["platform"]),
                "shop": str(row_map["shop"]),
                "product": str(row_map["product"]),
                "variation": str(row_map.get("variation") or ""),
                "rating": row_map.get("rating"),
                "text": str(row_map["text_raw"]),
                "source": str(row_map.get("source") or "api_upload"),
                "overall_sentiment": row_map.get("overall_sentiment"),
                "created_at": str(row_map["created_at"]) if row_map.get("created_at") else None,
            }
        )

    res = ingest_review_batch(
        db=db,
        reviews=review_dicts,
        scenario_tag=scenario_tag,
        analyzer_method=analyzer_method,
        progress_callback=progress_callback,
    )
    return {
        "unparsed_count": len(unparsed),
        "analyzer_method": res["analyzer_method"],
        "fallback_triggered": res.get("fallback_triggered", False),
        "analyzer_breakdown": res.get("analyzer_breakdown", {}),
        "switch_reasons": res.get("switch_reasons", []),
    }


# CreBy: MenBoyBMN
