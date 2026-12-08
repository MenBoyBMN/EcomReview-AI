"""Tests for pure PostgreSQL 16 database backend and read-only enforcement."""

import psycopg
import pytest

from ecomreview.db.database import DatabaseManager


class TestDatabaseBackend:
    """Validate PostgreSQL initialization, querying, and security boundaries."""

    def test_postgres_initialization_and_crud(self):
        """Verify PostgreSQL backend initializes tables and supports CRUD + RETURNING id."""
        db = DatabaseManager()
        assert db.backend == "postgres"

        db.upsert_review_and_opinions(
            review_id="test_001",
            platform="tiktok",
            shop="shop_a",
            product="ao_mua",
            rating=5,
            text_raw="Ao mua dep lam",
            text_norm="ao mua dep lam",
            source="test",
            scenario_tag="test_scenario",
            overall_sentiment="positive",
            informative=True,
            opinions=[{"aspect": "MATERIAL_DURABILITY", "polarity": "positive", "evidence": "dep"}],
            analyzer_method="test",
        )

        with db.get_connection(read_only=True) as conn:
            row = conn.execute(
                "SELECT * FROM reviews WHERE review_id = ?", ("test_001",)
            ).fetchone()
            assert row is not None
            assert row["rating"] == 5
            assert row["platform"] == "tiktok"

    def test_postgres_read_only_mode_blocks_writes(self):
        """Verify read_only=True blocks write transactions in PostgreSQL."""
        db = DatabaseManager()

        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            with db.get_connection(read_only=True) as conn:
                conn.execute(
                    "INSERT INTO reviews (review_id, scenario_tag, text_raw, text_norm) "
                    "VALUES (?, ?, ?, ?)",
                    ("fail_01", "test", "raw", "norm"),
                )

    def test_postgres_ro_role_blocks_sensitive_tables(self):
        """Verify ecom_agent_ro role cannot SELECT sensitive credential/user tables."""
        db = DatabaseManager()
        if "ecom_agent_ro" not in db.database_url_ro:
            pytest.skip("DATABASE_URL_RO is not using ecom_agent_ro role.")

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.get_connection(read_only=True) as conn:
                conn.execute("SELECT email FROM users LIMIT 1").fetchall()

    def test_record_action_decision_with_decided_by(self):
        """Verify decided_by is persisted in action_feedback."""
        db = DatabaseManager()

        aid = db.insert_action(
            scenario_tag="test_scenario",
            action_type="LISTING_UPDATE",
            is_marketing=True,
            title="Cap nhat mo ta",
            what_to_do="Sua mo ta",
            why_rationale="Ly do",
            how_and_when="Trong 24h",
            success_metric="Giam loi",
            effort="LOW",
            impact="MEDIUM",
            priority_score=4.5,
            insight_ids=["1"],
            evidence_review_ids=["test_001", "test_002"],
        )

        res = db.record_action_decision(
            action_id=aid,
            decision="APPROVED",
            note="Duyet qua UI",
            decided_by="admin_user",
        )

        assert res["decision"] == "APPROVED"
        assert res["decided_by"] == "admin_user"

        with db.get_connection(read_only=True) as conn:
            fb = conn.execute(
                "SELECT * FROM action_feedback WHERE action_id = ?", (aid,)
            ).fetchone()
            assert fb is not None
            assert fb["decided_by"] == "admin_user"

    def test_action_archiving_preserves_feedback_and_review_replies(self, tmp_path):
        """Re-running graph archives previous actions instead of deleting action_feedback."""
        from ecomreview.agent.graph_runner import EcomReviewGraphRunner

        db = DatabaseManager()

        for i in range(6):
            pol = "negative" if i < 4 else "positive"
            db.upsert_review_and_opinions(
                review_id=f"arc_{i:03d}",
                platform="shopee",
                shop="shop_a",
                product="ao_mua",
                rating=2 if i < 4 else 5,
                text_raw=f"Đánh giá {i} về khả năng chống thấm nước đường may áo mưa",
                text_norm=f"đánh giá {i} về khả năng chống thấm nước đường may áo mưa",
                source="review",
                scenario_tag="arc_scen",
                overall_sentiment=pol,
                informative=True,
                opinions=[{"aspect": "WATERPROOF", "polarity": pol, "evidence": "chống thấm nước"}],
            )

        runner = EcomReviewGraphRunner(db=db, trace_dir=tmp_path / "traces", use_llm=False)
        runner.run_scenario(scenario_tag="arc_scen", min_n=5, max_actions=3)

        with db.get_connection(read_only=True) as conn:
            act1 = conn.execute(
                "SELECT id FROM actions WHERE scenario_tag = 'arc_scen' AND is_archived = 0"
            ).fetchone()
        assert act1 is not None
        first_id = int(act1["id"])
        db.record_action_decision(action_id=first_id, decision="APPROVED", decided_by="owner")

        # Run again: old action must be archived, feedback must stay intact
        runner.run_scenario(scenario_tag="arc_scen", min_n=5, max_actions=3)
        with db.get_connection(read_only=True) as conn:
            old_row = conn.execute(
                "SELECT status, is_archived FROM actions WHERE id = ?", (first_id,)
            ).fetchone()
            fb_row = conn.execute(
                "SELECT decision FROM action_feedback WHERE action_id = ?", (first_id,)
            ).fetchone()
            active_rows = conn.execute(
                "SELECT id FROM actions WHERE scenario_tag = 'arc_scen' AND is_archived = 0"
            ).fetchall()
        assert old_row is not None and old_row["is_archived"] == 1
        assert old_row["status"] == "APPROVED"
        assert fb_row is not None and fb_row["decision"] == "APPROVED"
        assert all(int(r["id"]) != first_id for r in active_rows)

        # Verify review_replies insert and list
        rep_id = db.insert_review_reply(
            review_id="arc_000",
            scenario_tag="arc_scen",
            reply_text="Dạ shop xin lỗi và hỗ trợ đổi mới 1-1 qua chat sàn ạ.",
            mode_used="template",
            guardrail_passed=True,
            violations=[],
            created_by="cskh_staff",
        )
        assert rep_id > 0
        replies = db.list_review_replies("arc_000", "arc_scen")
        assert len(replies) == 1
        assert replies[0]["created_by"] == "cskh_staff"


# CreBy: MenBoyBMN
