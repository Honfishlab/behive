"""Controller policy tests. Run offline with --noconftest."""
import json
from contextlib import nullcontext
from unittest.mock import Mock, patch

import pytest

from behive.engine import controller, dispatch_policy


class PolicyDB:
    def __init__(self, *, active=0, used=0, action=None, **overrides):
        self.policy = dict(autonomy="continuous", status="running", daily_budget=2, max_agents=2)
        self.policy.update(overrides)
        self.used, self.active, self.action = used, active, action
        self.calls = []
        self.commit, self.rollback = Mock(), Mock()

    def cursor(self):
        return nullcontext(self)

    def execute(self, sql, params):
        sql = " ".join(sql.split())
        self.calls.append((sql, params))
        assert sql.count("?") + sql.count("%s") == len(params)
        if sql.startswith("SELECT p.id"):
            self.row = ("p", self.policy)
        elif sql.startswith("SELECT today"):
            assert "AT TIME ZONE 'UTC'" in sql and params == ["p", "p"]
            self.row = ("2026-01-01", self.used, self.active)
        elif sql.startswith("SELECT a.id"):
            self.row = self.action
        elif sql.startswith("SELECT d.id"):
            self.row = None
        elif sql.startswith("INSERT INTO hive_dispatch_credits"):
            if self.used >= self.policy["daily_budget"]:
                raise AssertionError("overspend")
        elif sql.startswith("UPDATE hive_research_actions SET status='running'") and self.action[0] == -1:
            raise RuntimeError("injected claim failure")
        return self

    def fetchone(self):
        return self.row


@pytest.mark.parametrize("trigger", ["mission_complete", "continuous", "continuous_cadence", "unknown"])
@pytest.mark.parametrize("overrides", [dict(autonomy="guarded"), dict(status="paused")])
def test_no_automatic_work_while_paused(trigger, overrides):
    db = PolicyDB(**overrides)
    with patch.object(controller, "connect", return_value=nullcontext(db)), \
         patch.object(controller, "ensure_schema"), patch.object(controller, "_recover_stale_actions"), \
         patch.object(controller, "reconcile") as reconcile:
        result = controller._run_next_action_locked("mission", trigger)
    assert result["status"] == "blocked" and result["reason"] == "paused"
    assert result["policy"]["message"]
    reconcile.assert_not_called()


@pytest.mark.parametrize("trigger", sorted(dispatch_policy.MANUAL_TRIGGERS))
def test_manual_work_respects_project_limits(trigger):
    db = PolicyDB(autonomy="assisted", status="paused", primary_sources_required=False)
    state = dispatch_policy.policy_state(db, "m", trigger)
    assert state["allowed"] and state["primary_sources_required"] is False
    assert state["budget_remaining"] == 2 and state["budget_unit"] == "action credits"
    db.active = 2
    assert dispatch_policy.policy_state(db, "m", trigger)["reason"] == "concurrency_limit"
    db.used, db.active = 2, 0
    assert dispatch_policy.policy_state(db, "m", trigger)["reason"] == "budget_exhausted"


def test_no_charge_without_an_action_and_no_synthesis_when_policy_changed():
    db = PolicyDB()
    policy, action = controller._claim_action(db, "m", "continuous", None, "")
    assert policy["allowed"] and not action
    assert not any(sql.startswith("INSERT") for sql, _ in db.calls)
    db.policy["daily_budget"] = 0
    policy, action = controller._claim_action(db, "m", "continuous", None, "synthesis-key")
    assert policy["reason"] == "budget_exhausted" and not action
    assert not any(sql.startswith("INSERT") for sql, _ in db.calls)


def test_retry_charges_once_inside_project_lock_and_rollback_on_failure():
    db = PolicyDB(action=(7, "branch", "research_question", "why", 2, 3, "title"))
    state, row = controller._claim_action(db, "m", "continuous", None, "")
    assert state["allowed"] and row == db.action
    assert "FOR UPDATE OF p" in db.calls[0][0]
    reservation = [p for sql, p in db.calls if sql.startswith("INSERT INTO hive_dispatch_credits")]
    assert reservation == [["p", 7, 2, "2026-01-01"]]
    db.commit.assert_called_once()
    db.action = (-1, "b", "research_question", "", 1, 3, "")
    with pytest.raises(RuntimeError, match="injected"):
        controller._claim_action(db, "m", "continuous", None, "")
    db.rollback.assert_called_once()
    db.commit.assert_called_once()


def test_child_coverage_never_changes_parent_workflow_or_evidence_score():
    db = Mock()
    db.execute.return_value.fetchone.side_effect = [("parent",), (None,)]
    db.execute.return_value.fetchall.return_value = [("covered", {"score": 1})]
    controller._propagate_question_state(db, "child")
    writes = [c.args for c in db.execute.call_args_list if c.args[0].startswith("UPDATE")]
    [(sql, values)] = writes
    assert "status=" not in sql and "confidence=" not in sql
    assert json.loads(values[0]) == {"child_coverage": 1, "children_covered": 1,
                                    "children_researching": 0, "children_total": 1}


@pytest.mark.parametrize("policy", [{}, dict(approval_new_branches=True)])
def test_no_legacy_gap_creation_when_approval_required(policy):
    db = Mock()
    db.execute.return_value.fetchone.return_value = (policy,)
    assert controller._expand_residual_unknowns(db, "p", "q", "title",
                                               {"gaps": ["No direct evidence identified"]}) == 0
    assert db.execute.call_count == 1


@pytest.mark.parametrize(("attempt", "status"), [(1, "retrying"), (3, "failed")])
def test_worker_failure_releases_slot_with_attempt_fence(attempt, status):
    db = Mock()
    policy = {"allowed": True, "project_id": "p", "primary_sources_required": True}
    action = (22, "branch", "research_question", "rationale", attempt, 3, "Title")
    with patch.object(controller, "connect", side_effect=[nullcontext(db), nullcontext(db), db]), \
         patch.object(controller, "ensure_schema"), patch.object(controller, "_recover_stale_actions"), \
         patch.object(dispatch_policy, "policy_state", return_value=policy), \
         patch.object(controller, "reconcile", return_value={"after": {}}), \
         patch.object(controller, "_claim_action", return_value=(policy, action)), \
         patch.object(controller, "_action_heartbeat", return_value=nullcontext()), \
         patch.object(controller, "_research_question", side_effect=RuntimeError("lab fault")) as worker:
        result = controller._run_next_action_locked("mission", "user_controller_cycle")
    worker.assert_called_once_with("mission", "branch", 22, primary_sources_required=True)
    assert result["status"] == status and result["recoverable"] == (attempt < 3)
    sql, params = db.execute.call_args_list[0].args
    assert "status='running' AND attempt=?" in sql
    assert params[0] == status and params[-2:] == [22, attempt]


def test_retrieval_alone_is_not_progress_and_synthesis_is_counted():
    after = {"sources": 30, "documents": 30, "findings": 0}
    assert controller._progress({}, after, "research_question", {}) == 0
    assert controller._progress({}, after, "synthesize_paths", {"generated": 2}) == 2


def test_research_now_on_root_reuses_root_controller():
    db = Mock()
    db.execute.return_value.fetchone.side_effect = [("project", None, "root"), ("root",)]
    assert controller._controller_anchor(db, "question_action_2") == "root"
    assert "m.config->>'parent_mission' IS NULL" in db.execute.call_args.args[0]
