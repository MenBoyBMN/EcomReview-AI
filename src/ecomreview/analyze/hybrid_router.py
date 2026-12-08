"""Smart Hybrid Tiered Routing to cut LLM tokens on trivial clear-cut reviews."""

from __future__ import annotations

import re

from ecomreview.schemas import Polarity, ReviewAnalysis

_NEGATIVE_OR_NUANCE_RE = re.compile(
    r"(?:\b(?:nhưng|tuy nhiên|tiếc|hơi|bị|(?<!chống\s)thấm|rách|lỗi|chậm|sai|kém|mùi|hôi|"
    r"trả|hoàn|tệ|lừa|thất vọng|không giống|giả|nhái|bẩn|dơ|chật|rộng|"
    r"ngắn|dài|mỏng|đắt|mắc|phí|đừng|nên|cần|chưa|chẳng|không|k)\b|\?)",
    re.IGNORECASE,
)

_SARCASM_RE = re.compile(
    r"(?:🙄|😒|🤡|😏|\b(?:dữ lắm|cạn lời|chịu thua|bái phục|hết nước chấm|quá đáng khen)\b)",
    re.IGNORECASE,
)

_GENERIC_PRAISE_RE = re.compile(
    r"^[\s\W]*(?:ok|oke|okie|tốt|đẹp|rất đẹp|đẹp lắm|rất tốt|hài lòng|rất hài lòng|"
    r"giao nhanh|giao hàng nhanh|đóng gói kỹ|đóng gói cẩn thận|chất lượng tốt|"
    r"sản phẩm tốt|5 sao|5\*|tuyệt vời|ưng ý|sẽ ủng hộ|ủn[g] hộ shop|"
    r"đáng tiền|xịn|xịn sò|chuẩn|giống mô tả|như mô tả)[\s\W,!.]*$",
    re.IGNORECASE,
)

_FACEBOOK_LEAD_HINT_RE = re.compile(
    r"\b(?:giá|bao nhiêu|bn|ib|inbox|tư vấn|còn hàng|còn size|ship|đặt hàng|mua sao|zalo|sđt)\b",
    re.IGNORECASE,
)


def should_use_rule_fast_path(
    text: str,
    rating: int | None,
    b1_result: ReviewAnalysis | None = None,
    *,
    shop_type: str | None = None,
) -> bool:
    """Return True when a review can be safely analyzed by B1RuleAnalyzer at 0 LLM tokens.

    Keeps 1-3 star reviews, long/nuanced reviews, sarcasm/complaints, and unrated
    Facebook comments (which may need Lead vs Complaint triage) on the LLM path.
    """
    clean = " ".join((text or "").strip().split())
    if not clean:
        return True

    # Unrated Facebook social interactions need LLM for Lead vs Complaint nuance unless empty
    if shop_type == "facebook" and rating is None:
        return False

    if _FACEBOOK_LEAD_HINT_RE.search(clean):
        return False

    if _SARCASM_RE.search(clean):
        return False

    if rating is None or int(rating) < 4:
        return False

    if _NEGATIVE_OR_NUANCE_RE.search(clean):
        return False

    words = clean.split()
    word_count = len(words)

    if b1_result is not None and any(op.polarity == Polarity.NEG for op in b1_result.opinions):
        return False

    if _GENERIC_PRAISE_RE.match(clean):
        return True

    if int(rating) == 5 and word_count <= 18:
        return True

    return False


# CreBy: MenBoyBMN
