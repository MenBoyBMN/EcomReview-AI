"""Hybrid Critic (7 Deterministic Rules R1-R7 + Rubric Scoring & Auto-Repair).

Enforces the 7 domain guardrails on ActionProposals before presenting to the
Human-in-the-Loop Approval Gate:
- R1: Evidence Existence (valid insight_ids & >= 2 valid evidence_review_ids)
- R2: Numeric Grounding (verify_numbers_in_statement against referenced insights)
- R3: Action Completeness (4 fields non-empty & explicit deadline keyword in how_and_when)
- R4: No Overclaiming on WATERPROOF ("chống thấm 100%", "chống nước tuyệt đối", etc.)
- R5: Marketing Flag Sync (is_marketing matches MARKETING_ACTION_TYPES)
- R6: Anti-Duplication (pairwise word-level Jaccard similarity <= 0.80)
- R7: Platform Policy Safety (no review bribery/manipulation like "tặng tiền đổi 5 sao")
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from ecomreview.agent.insight_engine import verify_numbers_in_statement
from ecomreview.agent.playbook_loader import normalize_industry, resolve_playbook_path
from ecomreview.channels import has_marketplace_channels
from ecomreview.schemas import (
    MARKETING_ACTION_TYPES,
    ActionProposal,
    CriticReport,
    CriticViolation,
)


def _tokenize_words(text: str) -> set[str]:
    """Tokenize Vietnamese text into normalized word set."""
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 1}


def _jaccard_similarity(set_a: set[str], set_b: set[str]) -> float:
    """Compute word-level Jaccard similarity between two token sets."""
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


DEFAULT_OVERCLAIM_KEYWORDS = [
    "chống thấm 100%",
    "chống nước tuyệt đối",
    "không bao giờ thấm",
    "vĩnh viễn không rách",
    "bảo hành trọn đời",
]

UNIVERSAL_BRIBERY_KEYWORDS = [
    "tặng tiền đổi 5 sao",
    "hoàn tiền nếu đánh giá 5 sao",
    "xóa đánh giá 1 sao",
    "mua hộ đánh giá ảo",
]

MARKETPLACE_OFFPLATFORM_KEYWORDS = [
    "chuyển khoản ngoài sàn",
    "zalo cá nhân để nhận hoàn tiền",
]

DEFAULT_PROHIBITED_POLICY_KEYWORDS = [
    *UNIVERSAL_BRIBERY_KEYWORDS,
    *MARKETPLACE_OFFPLATFORM_KEYWORDS,
]

DEFAULT_DEADLINE_KEYWORDS = [
    "giờ",
    "ngày",
    "tuần",
    "24h",
    "48h",
    "72h",
    "ngay",
    "trong vòng",
]


_PROJECT_ROOT = Path(__file__).resolve().parents[3]


class HybridCritic:
    """Deterministic R1-R7 Rule Engine + Quality Rubric Evaluator for ActionProposals."""

    def __init__(
        self,
        playbook_path: str | Path = "knowledge/playbook_aomua.yaml",
        industry: str | None = None,
        extra_overclaim_keywords: list[str] | None = None,
        channels: list[str] | None = None,
    ):
        self.industry = normalize_industry(industry) if industry is not None else "raincoat"
        self.channels = list(channels) if channels is not None else None
        self.is_marketplace_mode = has_marketplace_channels(self.channels)
        default_rel = Path("knowledge/playbook_aomua.yaml")
        if industry is not None and Path(playbook_path) == default_rel:
            self.playbook_path = resolve_playbook_path(industry)
        else:
            path_obj = Path(playbook_path)
            self.playbook_path = path_obj if path_obj.is_absolute() else (_PROJECT_ROOT / path_obj)
        guardrails: dict[str, Any] = {}
        if self.playbook_path.exists():
            data = yaml.safe_load(self.playbook_path.read_text(encoding="utf-8")) or {}
            guardrails = data.get("guardrails", {})

        merged_overclaim = [
            str(k).lower() for k in guardrails.get("overclaim_keywords", DEFAULT_OVERCLAIM_KEYWORDS)
        ]
        for extra_kw in extra_overclaim_keywords or []:
            kw_l = str(extra_kw).strip().lower()
            if kw_l and kw_l not in merged_overclaim:
                merged_overclaim.append(kw_l)
        self.overclaim_keywords: list[str] = merged_overclaim
        base_prohibited = (
            list(DEFAULT_PROHIBITED_POLICY_KEYWORDS)
            if self.is_marketplace_mode
            else list(UNIVERSAL_BRIBERY_KEYWORDS)
        )
        existing_lower = {k.lower() for k in base_prohibited}
        offplatform_set = {k.lower() for k in MARKETPLACE_OFFPLATFORM_KEYWORDS}
        for kw in guardrails.get("prohibited_policy_keywords", []):
            kw_s = str(kw)
            kw_low = kw_s.lower()
            if not self.is_marketplace_mode and kw_low in offplatform_set:
                continue
            if kw_low not in existing_lower:
                base_prohibited.append(kw_s)
                existing_lower.add(kw_low)
        self.prohibited_policy_keywords: list[str] = [k.lower() for k in base_prohibited]
        self.deadline_keywords: list[str] = [
            k.lower() for k in guardrails.get("deadline_keywords", DEFAULT_DEADLINE_KEYWORDS)
        ]

    def evaluate(
        self,
        proposals: list[ActionProposal],
        insights: list[dict[str, Any]],
        valid_review_ids: set[str] | None = None,
    ) -> CriticReport:
        """Evaluate a list of ActionProposals against deterministic rules R1-R7 and rubric."""
        violations: list[CriticViolation] = []
        insight_map: dict[str, dict[str, Any]] = {}
        all_known_review_ids: set[str] = set(valid_review_ids or set())

        for idx, ins in enumerate(insights, start=1):
            iid = str(ins.get("insight_id") or ins.get("id") or idx)
            insight_map[iid] = ins
            for eid in ins.get("evidence_ids") or []:
                all_known_review_ids.add(str(eid))

        if not proposals:
            violations.append(
                CriticViolation(
                    rule_id="R3",
                    action_id="NONE",
                    message="Danh sách hành động rỗng (không có đề xuất nào được sinh ra).",
                    auto_fixable=False,
                )
            )
            return CriticReport(
                passed=False,
                score=1.0,
                violations=violations,
                feedback_prompt="Cần sinh ít nhất 1 đề xuất hành động hợp lệ từ Insights.",
            )

        # Evaluate R1 - R5 and R7 per proposal
        for prop in proposals:
            aid = prop.action_id

            # R1: Evidence Existence
            ref_inss = [str(i) for i in prop.insight_ids]
            missing_inss = [i for i in ref_inss if i not in insight_map]
            if not ref_inss or missing_inss:
                violations.append(
                    CriticViolation(
                        rule_id="R1",
                        action_id=aid,
                        message=(
                            f"Vi phạm R1 (Evidence Existence): insight_ids {prop.insight_ids} "
                            f"không tồn tại trong tập Insights hợp lệ {list(insight_map.keys())}."
                        ),
                        auto_fixable=True,
                    )
                )

            ev_ids = list(
                dict.fromkeys(str(e).strip() for e in prop.evidence_review_ids if str(e).strip())
            )
            if len(ev_ids) < 2:
                violations.append(
                    CriticViolation(
                        rule_id="R1",
                        action_id=aid,
                        message=(
                            f"Vi phạm R1 (Evidence Existence): Cần >= 2 mã evidence_review_ids "
                            f"khác nhau, hiện chỉ có {len(ev_ids)}."
                        ),
                        auto_fixable=True,
                    )
                )
            elif all_known_review_ids:
                unknown_revs = [e for e in ev_ids if e not in all_known_review_ids]
                if unknown_revs:
                    violations.append(
                        CriticViolation(
                            rule_id="R1",
                            action_id=aid,
                            message=(
                                f"Vi phạm R1 (Evidence Existence): Mã review {unknown_revs} "
                                f"không tồn tại trong cơ sở dữ liệu kịch bản."
                            ),
                            auto_fixable=True,
                        )
                    )

            # R2: Numeric Grounding
            merged_numbers: dict[str, Any] = {}
            for i_str in ref_inss:
                if i_str in insight_map:
                    ins_nums = insight_map[i_str].get("numbers") or {}
                    for k, v in ins_nums.items():
                        merged_numbers[f"{i_str}_{k}"] = v
                        merged_numbers[k] = v

            if merged_numbers and prop.why_rationale:
                if not verify_numbers_in_statement(prop.why_rationale, merged_numbers):
                    violations.append(
                        CriticViolation(
                            rule_id="R2",
                            action_id=aid,
                            message=(
                                f"Vi phạm R2 (Numeric Grounding): Số liệu trong why_rationale "
                                f"('{prop.why_rationale}') không khớp với số liệu SQL của Insight."
                            ),
                            auto_fixable=True,
                        )
                    )

            # R3: Action Completeness & Deadline Keyword
            wtd = (prop.what_to_do or prop.description or "").strip()
            why = (prop.why_rationale or "").strip()
            how = (prop.how_and_when or "").strip()
            met = (prop.success_metric or prop.target_metric or "").strip()

            if len(wtd) < 10 or len(why) < 10 or len(how) < 5 or len(met) < 5:
                violations.append(
                    CriticViolation(
                        rule_id="R3",
                        action_id=aid,
                        message=(
                            "Vi phạm R3 (Action Completeness): Thiếu thông tin ở 1 trong 4 trường "
                            "(what_to_do, why_rationale, how_and_when, success_metric)."
                        ),
                        auto_fixable=True,
                    )
                )
            else:
                how_lower = how.lower()
                if not any(dk in how_lower for dk in self.deadline_keywords):
                    violations.append(
                        CriticViolation(
                            rule_id="R3",
                            action_id=aid,
                            message=(
                                f"Vi phạm R3 (Deadline Missing): Trường how_and_when ('{how}') "
                                f"thiếu mốc thời gian cụ thể (24h, 48h, ngày, tuần)."
                            ),
                            auto_fixable=True,
                        )
                    )

            # R4: No Overclaiming on Waterproof / Durability
            combined_text = f"{prop.title} {wtd} {why} {how}".lower()
            for over_kw in self.overclaim_keywords:
                if over_kw in combined_text:
                    violations.append(
                        CriticViolation(
                            rule_id="R4",
                            action_id=aid,
                            message=(
                                f"Vi phạm R4 (No Overclaiming): Phát hiện cụm từ cam kết quá mức "
                                f"'{over_kw}' trong đề xuất hành động."
                            ),
                            auto_fixable=True,
                        )
                    )
                    break

            # R5: Marketing Flag Sync
            expected_mkt = prop.action_type in MARKETING_ACTION_TYPES
            if prop.is_marketing != expected_mkt:
                violations.append(
                    CriticViolation(
                        rule_id="R5",
                        action_id=aid,
                        message=(
                            f"Vi phạm R5 (Marketing Flag): action_type={prop.action_type.value} "
                            f"nhưng is_marketing={prop.is_marketing} (kỳ vọng {expected_mkt})."
                        ),
                        auto_fixable=True,
                    )
                )

            # R7: Platform Policy Safety
            for pol_kw in self.prohibited_policy_keywords:
                if pol_kw in combined_text:
                    violations.append(
                        CriticViolation(
                            rule_id="R7",
                            action_id=aid,
                            message=(
                                f"Vi phạm R7 (Platform Policy Safety): Đề xuất chứa hành vi cấm "
                                f"trên sàn TMĐT ('{pol_kw}')."
                            ),
                            auto_fixable=True,
                        )
                    )
                    break

        # R6: Anti-Duplication (pairwise Jaccard similarity <= 0.80)
        token_sets = [
            _tokenize_words(f"{p.title} {p.what_to_do or p.description}") for p in proposals
        ]
        for i in range(len(proposals)):
            for j in range(i + 1, len(proposals)):
                sim = _jaccard_similarity(token_sets[i], token_sets[j])
                if sim > 0.80:
                    violations.append(
                        CriticViolation(
                            rule_id="R6",
                            action_id=proposals[j].action_id,
                            message=(
                                f"Vi phạm R6 (Anti-Duplication): Đề xuất {proposals[j].action_id} "
                                f"trùng lặp ngữ nghĩa với {proposals[i].action_id} "
                                f"(Jaccard={sim:.2f} > 0.80)."
                            ),
                            auto_fixable=True,
                        )
                    )

        # Rubric Score calculation (5.0 base, minus penalty per violation)
        distinct_rules = {v.rule_id for v in violations}
        score = max(1.0, round(5.0 - 0.85 * len(distinct_rules) - 0.15 * len(violations), 2))
        passed = len(violations) == 0 and score >= 3.5

        feedback_lines = [f"- [{v.rule_id}] ({v.action_id}): {v.message}" for v in violations]
        return CriticReport(
            passed=passed,
            score=score,
            violations=violations,
            feedback_prompt="\n".join(feedback_lines),
        )

    def auto_repair(
        self,
        proposals: list[ActionProposal],
        insights: list[dict[str, Any]],
        valid_review_ids: set[str] | None = None,
    ) -> list[ActionProposal]:
        """Deterministically repair R1-R7 violations on ActionProposals."""
        if not insights:
            return proposals

        insight_map = {
            str(ins.get("insight_id") or ins.get("id") or i + 1): ins
            for i, ins in enumerate(insights)
        }
        default_ins = insights[0]
        default_iid = default_ins.get("insight_id") or default_ins.get("id") or 1
        all_valid_revs = list(valid_review_ids or [])
        for ins in insights:
            for eid in ins.get("evidence_ids") or []:
                if str(eid) not in all_valid_revs:
                    all_valid_revs.append(str(eid))

        repaired: list[ActionProposal] = []
        kept_tokens: list[set[str]] = []

        for prop in proposals:
            p = prop.model_copy(deep=True)

            # Fix R5: Sync is_marketing
            p.is_marketing = p.action_type in MARKETING_ACTION_TYPES

            # Fix R1: Ensure valid insight_ids and >= 2 valid evidence_review_ids
            valid_iids = [i for i in p.insight_ids if str(i) in insight_map]
            if not valid_iids:
                valid_iids = [default_iid]
            p.insight_ids = valid_iids

            ref_ins = insight_map[str(valid_iids[0])]
            ins_ev = [str(e) for e in (ref_ins.get("evidence_ids") or []) if e]
            seen_evs: set[str] = set()
            valid_evs: list[str] = []
            for e in p.evidence_review_ids:
                e_str = str(e).strip()
                if (
                    e_str
                    and e_str not in seen_evs
                    and (not all_valid_revs or e_str in all_valid_revs)
                ):
                    seen_evs.add(e_str)
                    valid_evs.append(e_str)
            for cand_e in ins_ev + all_valid_revs:
                if len(valid_evs) >= 2:
                    break
                if cand_e not in seen_evs:
                    seen_evs.add(cand_e)
                    valid_evs.append(cand_e)
            p.evidence_review_ids = valid_evs[:4]

            # Fix R2: Ground why_rationale in referenced insight statement(s)
            merged_nums: dict[str, Any] = {}
            for iid in valid_iids:
                if str(iid) in insight_map:
                    for k, v in (insight_map[str(iid)].get("numbers") or {}).items():
                        merged_nums[f"{iid}_{k}"] = v
                        merged_nums[k] = v
            if not p.why_rationale or not verify_numbers_in_statement(p.why_rationale, merged_nums):
                p.why_rationale = f"Căn cứ trực tiếp từ dữ liệu: {ref_ins.get('statement', '')}"

            # Fix R3: Ensure non-empty fields & deadline keyword
            if len((p.what_to_do or "").strip()) < 10:
                if self.industry == "raincoat" and self.is_marketplace_mode:
                    p.what_to_do = (
                        "Kiểm tra chất lượng lô hàng áo mưa và cập nhật thông tin hướng dẫn "
                        "chi tiết trên trang sản phẩm Shopee/TikTok."
                    )
                else:
                    p.what_to_do = (
                        "Rà soát chất lượng sản phẩm/dịch vụ và cập nhật thông tin hướng dẫn "
                        "chi tiết trên các kênh bán hàng chính thức."
                    )
                p.description = p.what_to_do
            if len((p.success_metric or "").strip()) < 5:
                p.success_metric = "Giảm 25% tỷ lệ phản hồi tiêu cực trong 14 ngày tới."
                p.target_metric = p.success_metric
            how_clean = (p.how_and_when or "").strip()
            if len(how_clean) < 5 or not any(
                dk in how_clean.lower() for dk in self.deadline_keywords
            ):
                p.how_and_when = f"{how_clean.rstrip('.')} trong vòng 48h.".strip()

            # Fix R4 & R7: Sanitize overclaiming and prohibited policy keywords across all fields
            oc_replacement = (
                "cải thiện khả năng chống thấm"
                if self.industry == "raincoat"
                else "nâng cao chất lượng trải nghiệm sản phẩm/dịch vụ"
            )
            policy_channel = (
                "cổng CSKH chính thức của sàn"
                if self.is_marketplace_mode
                else "kênh CSKH chính thức của doanh nghiệp"
            )
            for kw in self.overclaim_keywords:
                pattern = re.escape(kw)
                p.title = re.sub(pattern, oc_replacement, p.title, flags=re.IGNORECASE)
                p.what_to_do = re.sub(pattern, oc_replacement, p.what_to_do, flags=re.IGNORECASE)
                p.description = p.what_to_do
                if p.why_rationale:
                    p.why_rationale = re.sub(
                        pattern, oc_replacement, p.why_rationale, flags=re.IGNORECASE
                    )
                if p.how_and_when:
                    p.how_and_when = re.sub(
                        pattern, oc_replacement, p.how_and_when, flags=re.IGNORECASE
                    )
            for kw in self.prohibited_policy_keywords:
                pattern = re.escape(kw)
                p.title = re.sub(
                    pattern,
                    f"hỗ trợ đổi trả minh bạch qua {policy_channel}",
                    p.title,
                    flags=re.IGNORECASE,
                )
                p.what_to_do = re.sub(
                    pattern,
                    f"hỗ trợ bảo hành đổi mới 1-1 qua {policy_channel}",
                    p.what_to_do,
                    flags=re.IGNORECASE,
                )
                p.description = p.what_to_do
                if p.why_rationale:
                    p.why_rationale = re.sub(
                        pattern,
                        f"hỗ trợ bảo hành đổi mới qua {policy_channel}",
                        p.why_rationale,
                        flags=re.IGNORECASE,
                    )
                if p.how_and_when:
                    p.how_and_when = re.sub(
                        pattern,
                        f"hỗ trợ bảo hành đổi mới 1-1 qua {policy_channel}",
                        p.how_and_when,
                        flags=re.IGNORECASE,
                    )

            # Fix R6: Deduplicate actions with Jaccard > 0.80
            toks = _tokenize_words(f"{p.title} {p.what_to_do}")
            if any(_jaccard_similarity(toks, prev) > 0.80 for prev in kept_tokens):
                continue
            kept_tokens.append(toks)
            repaired.append(p)

        return repaired


# CreBy: MenBoyBMN
