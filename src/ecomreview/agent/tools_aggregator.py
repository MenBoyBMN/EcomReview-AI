"""Read-Only Aggregator & Statistical Tools with Wilson Score 95% Confidence Intervals.

Implements Week 5 Task 5.3:
- Zero-Hallucination Metrics: 100% of counts, percentages, and confidence intervals
  are computed deterministically via SQL/Python on READ-ONLY database connections.
- Enforces minimum sample threshold `min_n = 5` and assigns confidence tiers:
  - `low`: 5 <= n < 15
  - `medium`: 15 <= n < 30
  - `high`: n >= 30
"""

import json
from datetime import datetime, timedelta
from math import erf, sqrt
from typing import Any

from ecomreview.channels import get_channel_label, normalize_channel
from ecomreview.db.database import DatabaseManager


def wilson_ci_pct(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Compute 95% Wilson Score Confidence Interval (in %) for proportion k/n."""
    if n <= 0:
        return 0.0, 0.0
    k = max(0, min(int(k), int(n)))
    p = k / n
    denom = 1.0 + (z * z) / n
    center = p + (z * z) / (2.0 * n)
    margin = z * sqrt((p * (1.0 - p) / n) + (z * z) / (4.0 * n * n))
    low = max(0.0, (center - margin) / denom) * 100.0
    high = min(100.0, (center + margin) / denom) * 100.0
    return round(low, 1), round(high, 1)


def _confidence_tier(n: int) -> str:
    """Assign statistical confidence tier based on sample size n."""
    if n >= 30:
        return "high"
    if n >= 15:
        return "medium"
    return "low"


def _daily_metrics_in_sync(conn: Any, scenario_tag: str) -> bool:
    """Return True when daily_aspect_metrics exists and matches total opinions count."""
    try:
        agg_row = conn.execute(
            "SELECT COALESCE(SUM(total_count), 0) AS agg_sum "
            "FROM daily_aspect_metrics WHERE scenario_tag = ?",
            (scenario_tag,),
        ).fetchone()
        agg_sum = int(agg_row["agg_sum"] or 0) if agg_row else 0
        if agg_sum <= 0:
            return False
        op_row = conn.execute(
            "SELECT COUNT(*) AS op_cnt FROM opinions WHERE scenario_tag = ?",
            (scenario_tag,),
        ).fetchone()
        op_cnt = int(op_row["op_cnt"] or 0) if op_row else 0
        return agg_sum == op_cnt
    except Exception:
        return False


def get_aspect_sentiment_stats(
    scenario_tag: str = "real_shop",
    platform: str | None = None,
    product: str | None = None,
    min_n: int = 5,
    db: DatabaseManager | None = None,
) -> list[dict[str, Any]]:
    """Query aspect sentiment counts, percentages, and Wilson 95% CI (Read-Only)."""
    db_mgr = db or DatabaseManager()
    stats: list[dict[str, Any]] = []
    with db_mgr.get_connection(read_only=True) as conn:
        if not product and _daily_metrics_in_sync(conn, scenario_tag):
            m_filters = ["scenario_tag = ?", "aspect != 'GENERAL'"]
            m_params: list[Any] = [scenario_tag]
            if platform:
                m_filters.append("platform = ?")
                m_params.append(platform.strip().lower())
            m_where = " AND ".join(m_filters)
            rows = conn.execute(
                f"""
                SELECT
                    aspect,
                    SUM(pos_count) AS pos_count,
                    SUM(neg_count) AS neg_count,
                    SUM(neu_count) AS neu_count,
                    SUM(total_count) AS total
                FROM daily_aspect_metrics
                WHERE {m_where}
                GROUP BY aspect
                HAVING SUM(total_count) >= ?
                ORDER BY neg_count DESC, total DESC
                """,
                (*m_params, min_n),
            ).fetchall()
        else:
            filters = ["o.scenario_tag = ?"]
            params: list[Any] = [scenario_tag]

            if platform:
                filters.append("r.platform = ?")
                params.append(platform)
            if product:
                filters.append("r.product = ?")
                params.append(product)

            where_sql = " AND ".join(filters)
            sql = f"""
                SELECT
                    o.aspect AS aspect,
                    SUM(CASE WHEN o.polarity = 'positive' THEN 1 ELSE 0 END) AS pos_count,
                    SUM(CASE WHEN o.polarity = 'negative' THEN 1 ELSE 0 END) AS neg_count,
                    SUM(CASE WHEN o.polarity = 'neutral' THEN 1 ELSE 0 END) AS neu_count,
                    COUNT(*) AS total
                FROM opinions o
                JOIN reviews r
                  ON o.review_id = r.review_id AND o.scenario_tag = r.scenario_tag
                WHERE {where_sql} AND o.aspect != 'GENERAL'
                GROUP BY o.aspect
                HAVING COUNT(*) >= ?
                ORDER BY neg_count DESC, total DESC
            """
            params.append(min_n)
            rows = conn.execute(sql, params).fetchall()

        for row in rows:
            total = int(row["total"])
            pos_c = int(row["pos_count"])
            neg_c = int(row["neg_count"])
            neu_c = int(row["neu_count"])
            neg_pct = round((neg_c / total) * 100.0, 1) if total > 0 else 0.0
            pos_pct = round((pos_c / total) * 100.0, 1) if total > 0 else 0.0
            ci_low, ci_high = wilson_ci_pct(neg_c, total)
            pos_ci_low, pos_ci_high = wilson_ci_pct(pos_c, total)

            stats.append(
                {
                    "aspect": str(row["aspect"]),
                    "pos_count": pos_c,
                    "neg_count": neg_c,
                    "neu_count": neu_c,
                    "total": total,
                    "neg_pct": neg_pct,
                    "pos_pct": pos_pct,
                    "wilson_ci_low": ci_low,
                    "wilson_ci_high": ci_high,
                    "ci_low": ci_low,
                    "ci_high": ci_high,
                    "pos_ci_low": pos_ci_low,
                    "pos_ci_high": pos_ci_high,
                    "confidence": _confidence_tier(total),
                }
            )
    return stats


def get_platform_gap_stats(
    scenario_tag: str = "real_shop",
    min_n: int = 5,
    db: DatabaseManager | None = None,
) -> list[dict[str, Any]]:
    """Compare negative rates per aspect across active channels (gap >= 20 pp)."""
    return [
        {
            "aspect": item["aspect"],
            "channel_a": item.get("channel_a", "shopee"),
            "channel_b": item.get("channel_b", "tiktok"),
            "channel_a_label": item.get("channel_a_label", "Shopee"),
            "channel_b_label": item.get("channel_b_label", "TikTok Shop"),
            "channel_a_neg_pct": item.get("channel_a_neg_pct", 0.0),
            "channel_a_total": item.get("channel_a_total", 0),
            "channel_b_neg_pct": item.get("channel_b_neg_pct", 0.0),
            "channel_b_total": item.get("channel_b_total", 0),
            "shopee_neg_pct": item["shopee_neg_pct"],
            "shopee_total": item["shopee_total"],
            "tiktok_neg_pct": item["tiktok_neg_pct"],
            "tiktok_total": item["tiktok_total"],
            "gap_pct": item["gap_pct"],
            "higher_platform": item["higher_platform"],
            "confidence": item["confidence"],
        }
        for item in get_platform_comparison(scenario_tag=scenario_tag, min_n=min_n, db=db)
        if item["gap_pct"] >= 20.0 and item["higher_platform"] not in {"", "equal"}
    ]


def get_hidden_complaints(
    scenario_tag: str = "real_shop",
    db: DatabaseManager | None = None,
) -> list[dict[str, Any]]:
    """Find 4-5 star reviews that contain at least one negative aspect opinion."""
    db_mgr = db or DatabaseManager()
    sql = """
        SELECT
            r.review_id,
            r.platform,
            r.rating,
            r.text_raw,
            o.aspect,
            o.evidence
        FROM reviews r
        JOIN opinions o
          ON r.review_id = o.review_id AND r.scenario_tag = o.scenario_tag
        WHERE r.scenario_tag = ?
          AND r.rating >= 4
          AND o.polarity = 'negative'
        ORDER BY r.rating DESC, r.review_id ASC
    """
    with db_mgr.get_connection(read_only=True) as conn:
        rows = conn.execute(sql, (scenario_tag,)).fetchall()
        return [
            {
                "review_id": str(r["review_id"]),
                "platform": str(r["platform"]),
                "rating": int(r["rating"]),
                "text_raw": str(r["text_raw"]),
                "aspect": str(r["aspect"]),
                "evidence": str(r["evidence"]),
            }
            for r in rows
        ]


def two_proportion_ztest(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float]:
    """Compute pooled two-proportion z-statistic and two-sided p-value.

    Tests null hypothesis H0: p1 == p2 against two-sided alternative H1: p1 != p2.

    Args:
        k1: Positive/event occurrences in sample 1.
        n1: Total observations in sample 1.
        k2: Positive/event occurrences in sample 2.
        n2: Total observations in sample 2.

    Returns:
        (z_score, p_value) rounded to 4 decimal places.
    """
    if n1 <= 0 or n2 <= 0:
        return 0.0, 1.0

    p1 = k1 / n1
    p2 = k2 / n2
    pooled_p = (k1 + k2) / (n1 + n2)

    se = sqrt(pooled_p * (1.0 - pooled_p) * (1.0 / n1 + 1.0 / n2))
    if se <= 1e-9:
        return 0.0, 1.0

    z = (p2 - p1) / se
    # Two-sided p-value from standard normal distribution
    p_val = max(0.0, min(1.0, 1.0 - erf(abs(z) / sqrt(2.0))))
    return round(z, 4), round(p_val, 4)


def get_aspect_trend(
    scenario_tag: str = "real_shop",
    aspect: str | None = None,
    period: str = "month",
    min_n: int = 3,
    as_of: str | None = None,
    db: DatabaseManager | None = None,
) -> list[dict[str, Any]]:
    """Aggregate review opinions by chronological period (month or week) with Wilson 95% CI.

    Args:
        scenario_tag: Target scenario partition.
        aspect: Optional aspect filter. If None, computes overall and aspect breakdown.
        period: 'month' (YYYY-MM) or 'week' (YYYY-Www).
        min_n: Minimum sample size per period bucket to include.
        as_of: Optional cutoff date for evaluation (defaults to latest available date).
        db: DatabaseManager instance.

    Returns:
        Sorted list of period stats with total, negative count, negative pct, and CI.
    """
    db_mgr = db or DatabaseManager()
    buckets: dict[str, dict[str, int]] = {}
    with db_mgr.get_connection(read_only=True) as conn:
        if _daily_metrics_in_sync(conn, scenario_tag):
            m_query = """
                SELECT
                    metric_date,
                    SUM(pos_count) AS pos_c,
                    SUM(neg_count) AS neg_c,
                    SUM(neu_count) AS neu_c,
                    SUM(total_count) AS tot_c
                FROM daily_aspect_metrics
                WHERE scenario_tag = ? AND metric_date != 'unknown'
            """
            m_params: list[Any] = [scenario_tag]
            if as_of:
                m_query += " AND metric_date <= ?"
                m_params.append(str(as_of)[:10])
            if aspect and aspect != "ALL":
                m_query += " AND aspect = ?"
                m_params.append(aspect)
            m_query += " GROUP BY metric_date"
            m_rows = conn.execute(m_query, tuple(m_params)).fetchall()
            for r in m_rows:
                raw_dt = str(r["metric_date"])[:10]
                try:
                    dt = datetime.strptime(raw_dt, "%Y-%m-%d")
                except ValueError:
                    continue
                if period == "week":
                    bucket_key = f"{dt.isocalendar().year}-W{dt.isocalendar().week:02d}"
                else:
                    bucket_key = dt.strftime("%Y-%m")
                if bucket_key not in buckets:
                    buckets[bucket_key] = {"total": 0, "pos": 0, "neg": 0, "neu": 0}
                buckets[bucket_key]["total"] += int(r["tot_c"] or 0)
                buckets[bucket_key]["pos"] += int(r["pos_c"] or 0)
                buckets[bucket_key]["neg"] += int(r["neg_c"] or 0)
                buckets[bucket_key]["neu"] += int(r["neu_c"] or 0)
        else:
            query = """
                SELECT r.created_at, o.aspect, o.polarity
                FROM reviews r
                JOIN opinions o ON r.review_id = o.review_id AND r.scenario_tag = o.scenario_tag
                WHERE r.scenario_tag = ? AND r.created_at IS NOT NULL AND r.created_at != ''
            """
            params: list[Any] = [scenario_tag]
            if as_of:
                query += " AND r.created_at <= ?"
                params.append(str(as_of)[:10])
            if aspect and aspect != "ALL":
                query += " AND o.aspect = ?"
                params.append(aspect)

            rows = conn.execute(query, tuple(params)).fetchall()
            for r in rows:
                raw_dt = str(r["created_at"])[:10]
                try:
                    dt = datetime.strptime(raw_dt, "%Y-%m-%d")
                except ValueError:
                    continue

                if period == "week":
                    bucket_key = f"{dt.isocalendar().year}-W{dt.isocalendar().week:02d}"
                else:
                    bucket_key = dt.strftime("%Y-%m")

                if bucket_key not in buckets:
                    buckets[bucket_key] = {"total": 0, "pos": 0, "neg": 0, "neu": 0}

                pol = str(r["polarity"]).lower()
                buckets[bucket_key]["total"] += 1
                if pol == "positive":
                    buckets[bucket_key]["pos"] += 1
                elif pol == "negative":
                    buckets[bucket_key]["neg"] += 1
                else:
                    buckets[bucket_key]["neu"] += 1

    trend_list = []
    for b_key in sorted(buckets.keys()):
        data = buckets[b_key]
        tot = data["total"]
        if tot < min_n:
            continue
        neg_c = data["neg"]
        pos_c = data["pos"]
        neg_pct = round((neg_c / tot) * 100.0, 1) if tot > 0 else 0.0
        pos_pct = round((pos_c / tot) * 100.0, 1) if tot > 0 else 0.0
        ci_low, ci_high = wilson_ci_pct(neg_c, tot)
        trend_list.append(
            {
                "period": b_key,
                "aspect": aspect or "ALL",
                "total": tot,
                "neg_count": neg_c,
                "pos_count": pos_c,
                "neu_count": data["neu"],
                "neg_pct": neg_pct,
                "pos_pct": pos_pct,
                "wilson_ci_low": ci_low,
                "wilson_ci_high": ci_high,
                "confidence": _confidence_tier(tot),
            }
        )

    return trend_list


def detect_trend_alerts(
    scenario_tag: str = "real_shop",
    period: str = "month",
    baseline_periods: int = 3,
    min_n: int = 5,
    min_delta_pp: float = 10.0,
    alpha: float = 0.05,
    as_of: str | None = None,
    db: DatabaseManager | None = None,
) -> list[dict[str, Any]]:
    """Detect statistical spike alerts when recent negative rate exceeds historical baseline.

    Uses two-proportion one-sided z-test comparing latest period against pooled baseline.

    Args:
        scenario_tag: Target scenario partition.
        period: 'month' or 'week'.
        baseline_periods: Number of preceding periods to pool as baseline.
        min_n: Minimum sample size in both baseline and latest period.
        min_delta_pp: Minimum increase in percentage points (e.g. 10.0 for +10%).
        alpha: Statistical significance threshold.
        as_of: Optional cutoff date for evaluation (defaults to latest available date).
        db: DatabaseManager instance.

    Returns:
        List of alert dictionaries sorted by delta_pp descending.
    """
    db_mgr = db or DatabaseManager()
    # Discover all distinct aspects
    with db_mgr.get_connection(read_only=True) as conn:
        aspect_rows = conn.execute(
            "SELECT DISTINCT aspect FROM opinions WHERE scenario_tag = ? AND aspect != 'GENERAL'",
            (scenario_tag,),
        ).fetchall()
        aspects = [str(r["aspect"]) for r in aspect_rows]

    alerts: list[dict[str, Any]] = []

    for asp in aspects:
        trend = get_aspect_trend(
            scenario_tag=scenario_tag,
            aspect=asp,
            period=period,
            min_n=1,
            as_of=as_of,
            db=db_mgr,
        )
        if len(trend) < 2:
            continue

        latest_bucket = trend[-1]
        preceding = trend[:-1][-baseline_periods:]

        base_tot = sum(p["total"] for p in preceding)
        base_neg = sum(p["neg_count"] for p in preceding)
        if latest_bucket["total"] < min_n or base_tot < min_n:
            continue

        base_pct = round((base_neg / base_tot) * 100.0, 1)
        latest_pct = latest_bucket["neg_pct"]
        delta_pp = round(latest_pct - base_pct, 1)

        if delta_pp >= min_delta_pp:
            # One-sided z-test for increase
            z, two_sided_p = two_proportion_ztest(
                base_neg, base_tot, latest_bucket["neg_count"], latest_bucket["total"]
            )
            one_sided_p = (
                max(0.0, min(1.0, 0.5 * (1.0 - erf(z / sqrt(2.0)))))
                if z > 0
                else 1.0 - 0.5 * (1.0 - erf(abs(z) / sqrt(2.0)))
            )
            if one_sided_p <= alpha:
                severity = "HIGH" if (one_sided_p < 0.01 and delta_pp >= 20.0) else "MEDIUM"
                alerts.append(
                    {
                        "aspect": asp,
                        "period": latest_bucket["period"],
                        "severity": severity,
                        "delta_pp": delta_pp,
                        "latest_neg_pct": latest_pct,
                        "baseline_neg_pct": base_pct,
                        "latest_n": latest_bucket["total"],
                        "baseline_n": base_tot,
                        "z_score": z,
                        "p_value": round(one_sided_p, 4),
                        "message": (
                            f"Cảnh báo {severity}: Khía cạnh {asp} tăng đột biến +{delta_pp}pp "
                            f"(từ {base_pct}% lên {latest_pct}%, p={round(one_sided_p, 4)})."
                        ),
                    }
                )

    return sorted(alerts, key=lambda a: a["delta_pp"], reverse=True)


def get_platform_comparison(
    scenario_tag: str = "real_shop",
    min_n: int = 5,
    db: DatabaseManager | None = None,
) -> list[dict[str, Any]]:
    """Compare negative sentiment rates across active channels with two-sided z-test.

    Prefers Shopee vs TikTok Shop when both are present, otherwise compares the
    top two active channels by review volume (or worst-vs-best per aspect).
    """
    db_mgr = db or DatabaseManager()
    with db_mgr.get_connection(read_only=True) as conn:
        plat_rows = conn.execute(
            """
            SELECT
                LOWER(COALESCE(NULLIF(platform, ''), 'other')) AS plat,
                COUNT(*) AS cnt
            FROM reviews
            WHERE scenario_tag = ?
            GROUP BY LOWER(COALESCE(NULLIF(platform, ''), 'other'))
            ORDER BY cnt DESC, plat ASC
            """,
            (scenario_tag,),
        ).fetchall()

    ordered_plats = [str(r["plat"]) for r in plat_rows if str(r["plat"])]
    if len(ordered_plats) < 2:
        return []

    stats_by_plat: dict[str, dict[str, dict[str, Any]]] = {}
    for plat in ordered_plats:
        stats_by_plat[plat] = {
            s["aspect"]: s
            for s in get_aspect_sentiment_stats(
                scenario_tag=scenario_tag, platform=plat, min_n=min_n, db=db_mgr
            )
        }

    all_aspects = sorted({asp for pmap in stats_by_plat.values() for asp in pmap.keys()})
    results: list[dict[str, Any]] = []
    for asp in all_aspects:
        present_plats = [p for p in ordered_plats if asp in stats_by_plat[p]]
        if len(present_plats) < 2:
            continue

        if "shopee" in present_plats and "tiktok" in present_plats:
            ch_a, ch_b = "shopee", "tiktok"
        else:
            ranked_by_neg = sorted(
                present_plats,
                key=lambda p: (
                    stats_by_plat[p][asp]["neg_pct"],
                    stats_by_plat[p][asp]["total"],
                ),
                reverse=True,
            )
            ch_a, ch_b = ranked_by_neg[0], ranked_by_neg[-1]
            if ch_a == ch_b:
                continue

        sa_stat = stats_by_plat[ch_a][asp]
        sb_stat = stats_by_plat[ch_b][asp]
        a_neg, a_tot = sa_stat["neg_count"], sa_stat["total"]
        b_neg, b_tot = sb_stat["neg_count"], sb_stat["total"]

        z, p_val = two_proportion_ztest(a_neg, a_tot, b_neg, b_tot)
        diff_pp = round(abs(sa_stat["neg_pct"] - sb_stat["neg_pct"]), 1)
        higher = (
            ch_a
            if sa_stat["neg_pct"] > sb_stat["neg_pct"]
            else ch_b
            if sb_stat["neg_pct"] > sa_stat["neg_pct"]
            else "equal"
        )

        channels_map = {
            p: {
                "label": get_channel_label(p),
                "neg_count": stats_by_plat[p][asp]["neg_count"],
                "total": stats_by_plat[p][asp]["total"],
                "neg_pct": stats_by_plat[p][asp]["neg_pct"],
                "ci_95": [
                    stats_by_plat[p][asp]["wilson_ci_low"],
                    stats_by_plat[p][asp]["wilson_ci_high"],
                ],
            }
            for p in present_plats
        }
        sh = stats_by_plat.get("shopee", {}).get(asp)
        tk = stats_by_plat.get("tiktok", {}).get(asp)

        results.append(
            {
                "aspect": asp,
                "channel_a": ch_a,
                "channel_b": ch_b,
                "channel_a_label": get_channel_label(ch_a),
                "channel_b_label": get_channel_label(ch_b),
                "channel_a_neg_pct": sa_stat["neg_pct"],
                "channel_a_total": a_tot,
                "channel_a_ci_95": [sa_stat["wilson_ci_low"], sa_stat["wilson_ci_high"]],
                "channel_b_neg_pct": sb_stat["neg_pct"],
                "channel_b_total": b_tot,
                "channel_b_ci_95": [sb_stat["wilson_ci_low"], sb_stat["wilson_ci_high"]],
                "channels": channels_map,
                "shopee_neg_pct": sh["neg_pct"] if sh else 0.0,
                "shopee_total": sh["total"] if sh else 0,
                "shopee_ci_95": ([sh["wilson_ci_low"], sh["wilson_ci_high"]] if sh else [0.0, 0.0]),
                "tiktok_neg_pct": tk["neg_pct"] if tk else 0.0,
                "tiktok_total": tk["total"] if tk else 0,
                "tiktok_ci_95": ([tk["wilson_ci_low"], tk["wilson_ci_high"]] if tk else [0.0, 0.0]),
                "gap_pct": diff_pp,
                "higher_platform": higher,
                "z_score": z,
                "p_value": p_val,
                "significant": bool(p_val < 0.05),
                "confidence": _confidence_tier(min(a_tot, b_tot)),
            }
        )

    return sorted(results, key=lambda r: r["gap_pct"], reverse=True)


def get_action_impact(
    action_id: int,
    window_days: int = 30,
    since: str | None = None,
    min_n: int = 3,
    db: DatabaseManager | None = None,
) -> dict[str, Any]:
    """Measure pre vs post intervention sentiment for aspects targeted by an approved action.

    Args:
        action_id: ID of the action proposal.
        window_days: Observation window before and after intervention.
        since: Optional intervention date (ISO YYYY-MM-DD). If omitted, uses decision date.
        min_n: Minimum sample size required in both pre and post windows.
        db: DatabaseManager instance.

    Returns:
        Impact analysis report with pre/post negative rates, Wilson CI, and status.
    """
    window_days = max(1, int(window_days))
    min_n = max(1, int(min_n))
    db_mgr = db or DatabaseManager()
    with db_mgr.get_connection(read_only=True) as conn:
        act_row = conn.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
        if not act_row:
            return {"action_id": action_id, "status": "action_not_found"}

        dec_row = conn.execute(
            "SELECT * FROM action_feedback "
            "WHERE action_id = ? AND decision IN ('APPROVED', 'EDITED') "
            "ORDER BY id DESC LIMIT 1",
            (action_id,),
        ).fetchone()

    scenario_tag = str(act_row["scenario_tag"])
    impl_at = (
        str(act_row["implemented_at"])[:10]
        if "implemented_at" in act_row.keys() and act_row["implemented_at"]
        else None
    )
    milestone_raw = (
        since
        or impl_at
        or (str(dec_row["decided_at"])[:10] if dec_row and dec_row["decided_at"] else None)
        or (str(act_row["created_at"])[:10] if act_row["created_at"] else None)
    )

    if not milestone_raw:
        return {"action_id": action_id, "status": "missing_milestone_date"}

    try:
        milestone_dt = datetime.strptime(milestone_raw[:10], "%Y-%m-%d")
    except ValueError:
        return {"action_id": action_id, "status": "invalid_date_format"}

    pre_start = (milestone_dt - timedelta(days=window_days)).strftime("%Y-%m-%d")
    post_end = (milestone_dt + timedelta(days=window_days)).strftime("%Y-%m-%d")
    milestone_str = milestone_dt.strftime("%Y-%m-%d")

    # Discover target aspects from insight_ids
    insight_ids = []
    try:
        raw_iids = act_row["insight_ids"]
        raw_list = json.loads(raw_iids) if isinstance(raw_iids, str) else list(raw_iids)
        insight_ids = [int(x) for x in raw_list if str(x).isdigit()]
    except Exception:
        insight_ids = []

    target_aspects = []
    if insight_ids:
        with db_mgr.get_connection(read_only=True) as conn:
            ph = ",".join(["?"] * len(insight_ids))
            i_rows = conn.execute(
                f"SELECT aspect FROM insights WHERE id IN ({ph}) AND scenario_tag = ?",
                (*insight_ids, scenario_tag),
            ).fetchall()
            for i_row in i_rows:
                if i_row and i_row["aspect"]:
                    target_aspects.append(str(i_row["aspect"]))

    target_aspects = list(dict.fromkeys(target_aspects))

    aspect_filter = ""
    params_pre: list[Any] = [scenario_tag, pre_start, milestone_str]
    params_post: list[Any] = [scenario_tag, milestone_str, post_end]
    if target_aspects:
        placeholders = ",".join(["?"] * len(target_aspects))
        aspect_filter = f" AND o.aspect IN ({placeholders})"
        params_pre.extend(target_aspects)
        params_post.extend(target_aspects)

    query_base = f"""
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN o.polarity = 'negative' THEN 1 ELSE 0 END) AS neg_count
        FROM reviews r
        JOIN opinions o ON r.review_id = o.review_id AND r.scenario_tag = o.scenario_tag
        WHERE r.scenario_tag = ?
          AND substr(r.created_at, 1, 10) >= ?
          AND substr(r.created_at, 1, 10) < ? {aspect_filter}
    """

    with db_mgr.get_connection(read_only=True) as conn:
        pre_res = conn.execute(query_base, tuple(params_pre)).fetchone()
        post_res = conn.execute(query_base.replace("< ?", "<= ?"), tuple(params_post)).fetchone()

    pre_tot = int(pre_res["total"] or 0)
    pre_neg = int(pre_res["neg_count"] or 0)
    post_tot = int(post_res["total"] or 0)
    post_neg = int(post_res["neg_count"] or 0)

    if pre_tot == 0 or post_tot == 0 or pre_tot < min_n or post_tot < min_n:
        return {
            "action_id": action_id,
            "scenario_tag": scenario_tag,
            "target_aspects": target_aspects,
            "milestone_date": milestone_str,
            "window_days": window_days,
            "pre_window": {"total": pre_tot, "neg_count": pre_neg},
            "post_window": {"total": post_tot, "neg_count": post_neg},
            "status": "insufficient_data",
            "note": f"Cần tối thiểu {min_n} mẫu trong cả 2 cửa sổ trước/sau để kiểm định.",
        }

    pre_pct = round((pre_neg / pre_tot) * 100.0, 1)
    post_pct = round((post_neg / post_tot) * 100.0, 1)
    delta_pp = round(post_pct - pre_pct, 1)
    z, p_val = two_proportion_ztest(pre_neg, pre_tot, post_neg, post_tot)

    if delta_pp < 0 and p_val < 0.05:
        impact_status = "improved"
    elif delta_pp > 0 and p_val < 0.05:
        impact_status = "worsened"
    else:
        impact_status = "no_significant_change"

    return {
        "action_id": action_id,
        "scenario_tag": scenario_tag,
        "target_aspects": target_aspects,
        "milestone_date": milestone_str,
        "window_days": window_days,
        "pre_window": {
            "total": pre_tot,
            "neg_count": pre_neg,
            "neg_pct": pre_pct,
            "ci_95": wilson_ci_pct(pre_neg, pre_tot),
        },
        "post_window": {
            "total": post_tot,
            "neg_count": post_neg,
            "neg_pct": post_pct,
            "ci_95": wilson_ci_pct(post_neg, post_tot),
        },
        "delta_pp": delta_pp,
        "z_score": z,
        "p_value": p_val,
        "status": impact_status,
        "disclaimer": (
            "Quan sát đối chứng trước/sau can thiệp; không mang tính quy kết nhân quả tuyệt đối."
        ),
    }


def get_sku_variation_stats(
    scenario_tag: str = "real_shop",
    platform: str | None = None,
    min_n: int = 2,
    limit: int = 20,
    db: DatabaseManager | None = None,
) -> list[dict[str, Any]]:
    """Aggregate deterministic complaint rate, Wilson 95% CI & anomalies per SKU/variation."""
    db_mgr = db or DatabaseManager()
    filters = ["r.scenario_tag = ?"]
    params: list[Any] = [scenario_tag]
    if platform:
        filters.append("r.platform = ?")
        params.append(platform.strip().lower())
    where_sql = " AND ".join(filters)

    with db_mgr.get_connection(read_only=True) as conn:
        rows = conn.execute(
            f"""
            SELECT
                r.product AS product,
                COALESCE(NULLIF(r.variation, ''), '(Mặc định)') AS variation,
                COUNT(*) AS total_reviews,
                COUNT(r.rating) AS rated_reviews,
                AVG(r.rating) AS avg_rating,
                SUM(
                    CASE WHEN r.rating <= 2 OR LOWER(COALESCE(r.overall_sentiment, '')) = 'negative'
                    THEN 1 ELSE 0 END
                ) AS negative_reviews,
                SUM(
                    CASE WHEN COALESCE(r.anomaly_flags, '[]') NOT IN ('', '[]')
                    THEN 1 ELSE 0 END
                ) AS anomaly_count
            FROM reviews r
            WHERE {where_sql}
            GROUP BY r.product, COALESCE(NULLIF(r.variation, ''), '(Mặc định)')
            HAVING COUNT(*) >= ?
            """,
            (*params, max(1, int(min_n))),
        ).fetchall()

        neg_op_rows = conn.execute(
            """
            SELECT
                r.product AS product,
                COALESCE(NULLIF(r.variation, ''), '(Mặc định)') AS variation,
                o.aspect AS aspect,
                COUNT(*) AS cnt
            FROM opinions o
            JOIN reviews r
              ON o.review_id = r.review_id AND o.scenario_tag = r.scenario_tag
            WHERE o.scenario_tag = ? AND o.polarity = 'negative' AND o.aspect != 'GENERAL'
            GROUP BY r.product, COALESCE(NULLIF(r.variation, ''), '(Mặc định)'), o.aspect
            """,
            (scenario_tag,),
        ).fetchall()

    top_aspect_map: dict[tuple[str, str], tuple[str, int]] = {}
    for nrow in neg_op_rows:
        key = (str(nrow["product"]), str(nrow["variation"]))
        cnt = int(nrow["cnt"] or 0)
        if key not in top_aspect_map or cnt > top_aspect_map[key][1]:
            top_aspect_map[key] = (str(nrow["aspect"]), cnt)

    results: list[dict[str, Any]] = []
    for row in rows:
        tot = int(row["total_reviews"] or 0)
        neg = int(row["negative_reviews"] or 0)
        neg_pct = round((neg / tot) * 100.0, 1) if tot > 0 else 0.0
        ci_low, ci_high = wilson_ci_pct(neg, tot)
        prod_s = str(row["product"])
        var_s = str(row["variation"])
        top_asp = top_aspect_map.get((prod_s, var_s), (None, 0))[0]
        results.append(
            {
                "product": prod_s,
                "variation": var_s,
                "total_reviews": tot,
                "rated_reviews": int(row["rated_reviews"] or 0),
                "avg_rating": (
                    round(float(row["avg_rating"]), 2) if row["avg_rating"] is not None else None
                ),
                "negative_reviews": neg,
                "negative_rate_pct": neg_pct,
                "wilson_ci_low": ci_low,
                "wilson_ci_high": ci_high,
                "anomaly_count": int(row["anomaly_count"] or 0),
                "top_negative_aspect": top_asp,
            }
        )

    results.sort(key=lambda x: (-x["negative_rate_pct"], -x["total_reviews"], x["product"]))
    return results[: max(1, min(100, int(limit)))]


def get_executive_multi_shop_summary(
    shop_slugs: list[str],
    shop_meta: dict[str, dict[str, Any]] | None = None,
    db: DatabaseManager | None = None,
) -> dict[str, Any]:
    """Compute cross-shop agency executive summary using strict Read-Only analytics tables."""
    db_mgr = db or DatabaseManager()
    meta_map = shop_meta or {}
    unique_slugs = [str(s).strip() for s in dict.fromkeys(shop_slugs) if str(s).strip()]

    if not unique_slugs:
        return {
            "portfolio": {
                "total_shops": 0,
                "total_reviews": 0,
                "portfolio_avg_rating": 0.0,
                "portfolio_neg_rate_pct": 0.0,
                "portfolio_cskh_sla_pct": 100.0,
                "total_pending_cskh": 0,
                "total_pending_actions": 0,
            },
            "channel_summary": {
                "shopee": {"reviews": 0, "avg_rating": 0.0, "neg_rate_pct": 0.0},
                "tiktok": {"reviews": 0, "avg_rating": 0.0, "neg_rate_pct": 0.0},
            },
            "shops": [],
        }

    ph = ", ".join("?" for _ in unique_slugs)
    with db_mgr.get_connection(read_only=True) as conn:
        rev_rows = conn.execute(
            f"""
            SELECT
                scenario_tag,
                COUNT(*) AS total_reviews,
                COUNT(rating) AS rated_reviews,
                AVG(rating) AS avg_rating,
                SUM(CASE WHEN overall_sentiment = 'negative' THEN 1 ELSE 0 END) AS neg_reviews,
                SUM(CASE WHEN platform = 'shopee' THEN 1 ELSE 0 END) AS shopee_reviews,
                AVG(CASE WHEN platform = 'shopee' THEN rating ELSE NULL END) AS shopee_avg_rating,
                SUM(
                    CASE WHEN platform = 'shopee' AND overall_sentiment = 'negative'
                    THEN 1 ELSE 0 END
                ) AS shopee_neg,
                SUM(CASE WHEN platform = 'tiktok' THEN 1 ELSE 0 END) AS tiktok_reviews,
                AVG(CASE WHEN platform = 'tiktok' THEN rating ELSE NULL END) AS tiktok_avg_rating,
                SUM(
                    CASE WHEN platform = 'tiktok' AND overall_sentiment = 'negative'
                    THEN 1 ELSE 0 END
                ) AS tiktok_neg,
                SUM(
                    CASE WHEN rating <= 3
                         OR (rating IS NULL AND LOWER(COALESCE(overall_sentiment, '')) = 'negative')
                    THEN 1 ELSE 0 END
                ) AS low_star_total
            FROM reviews
            WHERE scenario_tag IN ({ph})
            GROUP BY scenario_tag
            """,
            tuple(unique_slugs),
        ).fetchall()

        plat_rows = conn.execute(
            f"""
            SELECT
                scenario_tag,
                LOWER(COALESCE(NULLIF(platform, ''), 'other')) AS plat,
                COUNT(*) AS cnt,
                COUNT(rating) AS rated_cnt,
                AVG(rating) AS avg_rat,
                SUM(CASE WHEN overall_sentiment = 'negative' THEN 1 ELSE 0 END) AS neg_cnt
            FROM reviews
            WHERE scenario_tag IN ({ph})
            GROUP BY scenario_tag, LOWER(COALESCE(NULLIF(platform, ''), 'other'))
            """,
            tuple(unique_slugs),
        ).fetchall()

        sla_rows = conn.execute(
            f"""
            SELECT r.scenario_tag, COUNT(DISTINCT r.review_id) AS low_star_replied
            FROM reviews r
            JOIN review_replies rr
              ON r.review_id = rr.review_id AND r.scenario_tag = rr.scenario_tag
            WHERE r.scenario_tag IN ({ph})
              AND (r.rating <= 3
                   OR (r.rating IS NULL AND LOWER(COALESCE(r.overall_sentiment, '')) = 'negative'))
              AND rr.status = 'SENT'
            GROUP BY r.scenario_tag
            """,
            tuple(unique_slugs),
        ).fetchall()

        act_rows = conn.execute(
            f"""
            SELECT scenario_tag, COUNT(*) AS pending_actions
            FROM actions
            WHERE scenario_tag IN ({ph})
              AND COALESCE(is_archived, 0) = 0
              AND status = 'PENDING'
            GROUP BY scenario_tag
            """,
            tuple(unique_slugs),
        ).fetchall()

    rev_by_slug = {str(r["scenario_tag"]): r for r in rev_rows}
    sla_by_slug = {str(r["scenario_tag"]): int(r["low_star_replied"] or 0) for r in sla_rows}
    act_by_slug = {str(r["scenario_tag"]): int(r["pending_actions"] or 0) for r in act_rows}

    shop_plat_counts: dict[str, dict[str, int]] = {}
    ch_acc: dict[str, dict[str, Any]] = {
        "shopee": {"tot": 0, "rated": 0, "neg": 0, "rat_sum": 0.0},
        "tiktok": {"tot": 0, "rated": 0, "neg": 0, "rat_sum": 0.0},
    }
    for pr in plat_rows:
        slug_k = str(pr["scenario_tag"])
        plat_k = normalize_channel(str(pr["plat"]), default="other")
        cnt = int(pr["cnt"] or 0)
        rated_c = int(pr["rated_cnt"] or 0)
        avg_c = float(pr["avg_rat"] or 0.0) if pr["avg_rat"] is not None else 0.0
        neg_c = int(pr["neg_cnt"] or 0)
        shop_plat_counts.setdefault(slug_k, {})[plat_k] = (
            shop_plat_counts.get(slug_k, {}).get(plat_k, 0) + cnt
        )
        bucket = ch_acc.setdefault(plat_k, {"tot": 0, "rated": 0, "neg": 0, "rat_sum": 0.0})
        bucket["tot"] += cnt
        bucket["rated"] += rated_c
        bucket["neg"] += neg_c
        bucket["rat_sum"] += avg_c * rated_c

    shops_out: list[dict[str, Any]] = []
    tot_reviews_all = 0
    tot_rated_all = 0
    tot_neg_all = 0
    weighted_rating_sum = 0.0
    tot_low_star_all = 0
    tot_low_replied_all = 0
    tot_pending_act_all = 0

    for slug in unique_slugs:
        row = rev_by_slug.get(slug)
        meta = meta_map.get(slug) or {}
        tot = int(row["total_reviews"] or 0) if row else 0
        rated = int(row["rated_reviews"] or 0) if row else 0
        neg = int(row["neg_reviews"] or 0) if row else 0
        avg_r: float | None = (
            round(float(row["avg_rating"]), 2)
            if row and row["avg_rating"] is not None and rated > 0
            else None
        )
        neg_pct = round((neg / tot) * 100.0, 1) if tot > 0 else 0.0
        ci_low, ci_high = wilson_ci_pct(neg, tot)

        sh_tot = int(row["shopee_reviews"] or 0) if row else 0
        sh_neg = int(row["shopee_neg"] or 0) if row else 0
        sh_avg = (
            round(float(row["shopee_avg_rating"] or 0.0), 2)
            if row and row["shopee_avg_rating"]
            else 0.0
        )
        sh_neg_pct = round((sh_neg / sh_tot) * 100.0, 1) if sh_tot > 0 else 0.0

        tk_tot = int(row["tiktok_reviews"] or 0) if row else 0
        tk_neg = int(row["tiktok_neg"] or 0) if row else 0
        tk_avg = (
            round(float(row["tiktok_avg_rating"] or 0.0), 2)
            if row and row["tiktok_avg_rating"]
            else 0.0
        )
        tk_neg_pct = round((tk_neg / tk_tot) * 100.0, 1) if tk_tot > 0 else 0.0

        low_tot = int(row["low_star_total"] or 0) if row else 0
        low_rep = sla_by_slug.get(slug, 0)
        pending_cskh = max(0, low_tot - low_rep)
        sla_pct = round((low_rep / low_tot) * 100.0, 1) if low_tot > 0 else 100.0
        pending_act = act_by_slug.get(slug, 0)

        asp_stats = get_aspect_sentiment_stats(scenario_tag=slug, min_n=1, db=db_mgr)
        pain_asps = [s for s in asp_stats if s.get("neg_count", 0) > 0]
        top_pain = str(pain_asps[0]["aspect"]) if pain_asps else None

        if tot > 0:
            if avg_r is not None:
                raw_score = (avg_r / 5.0) * 60.0 + (100.0 - neg_pct) * 0.25 + sla_pct * 0.15
            else:
                raw_score = (100.0 - neg_pct) * 0.75 + sla_pct * 0.25
            health_score = round(max(0.0, min(100.0, raw_score)), 1)
        else:
            health_score = 100.0

        shops_out.append(
            {
                "slug": slug,
                "name": str(meta.get("name") or slug),
                "industry": str(meta.get("industry") or "raincoat"),
                "total_reviews": tot,
                "rated_reviews": rated,
                "avg_rating": avg_r,
                "negative_reviews": neg,
                "negative_rate_pct": neg_pct,
                "wilson_ci_95": [ci_low, ci_high],
                "channel_counts": shop_plat_counts.get(slug, {}),
                "shopee_reviews": sh_tot,
                "shopee_avg_rating": sh_avg,
                "shopee_neg_rate_pct": sh_neg_pct,
                "tiktok_reviews": tk_tot,
                "tiktok_avg_rating": tk_avg,
                "tiktok_neg_rate_pct": tk_neg_pct,
                "low_star_total": low_tot,
                "low_star_replied": low_rep,
                "pending_cskh": pending_cskh,
                "cskh_sla_pct": sla_pct,
                "pending_actions_count": pending_act,
                "top_pain_aspect": top_pain,
                "health_score": health_score,
            }
        )

        tot_reviews_all += tot
        tot_rated_all += rated
        tot_neg_all += neg
        if avg_r is not None and rated > 0:
            weighted_rating_sum += avg_r * rated
        tot_low_star_all += low_tot
        tot_low_replied_all += low_rep
        tot_pending_act_all += pending_act

    shops_out.sort(
        key=lambda s: (
            -s["negative_rate_pct"],
            s["avg_rating"] if s["avg_rating"] is not None else 5.0,
            -s["total_reviews"],
            s["slug"],
        )
    )

    port_avg: float | None = (
        round(weighted_rating_sum / tot_rated_all, 2) if tot_rated_all > 0 else None
    )
    port_neg_pct = round((tot_neg_all / tot_reviews_all) * 100.0, 1) if tot_reviews_all > 0 else 0.0
    port_sla_pct = (
        round((tot_low_replied_all / tot_low_star_all) * 100.0, 1)
        if tot_low_star_all > 0
        else 100.0
    )

    channel_summary = {}
    for ch_name, acc in ch_acc.items():
        ctot = acc["tot"]
        crated = acc["rated"]
        channel_summary[ch_name] = {
            "label": get_channel_label(ch_name),
            "reviews": ctot,
            "rated_reviews": crated,
            "avg_rating": round(acc["rat_sum"] / crated, 2) if crated > 0 else None,
            "neg_rate_pct": round((acc["neg"] / ctot) * 100.0, 1) if ctot > 0 else 0.0,
        }

    return {
        "portfolio": {
            "total_shops": len(shops_out),
            "total_reviews": tot_reviews_all,
            "portfolio_rated_reviews": tot_rated_all,
            "portfolio_avg_rating": port_avg,
            "portfolio_neg_rate_pct": port_neg_pct,
            "portfolio_cskh_sla_pct": port_sla_pct,
            "total_pending_cskh": max(0, tot_low_star_all - tot_low_replied_all),
            "total_pending_actions": tot_pending_act_all,
        },
        "channel_summary": channel_summary,
        "shops": shops_out,
    }


# CreBy: MenBoyBMN
