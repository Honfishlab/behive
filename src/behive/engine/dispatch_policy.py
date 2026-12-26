"""Project-level admission control for the research controller.

One credit is one dispatched attempt, not a price or an estimate of model cost.
Reservations are permanent even for failed or abandoned attempts. Only running
actions occupy concurrency slots; recovering an orphan frees that slot.
"""

from __future__ import annotations

from contextlib import contextmanager


MANUAL_TRIGGERS = frozenset({
    "manual", "user_controller_cycle", "manual_frontier", "copilot_confirmed",
    "explicit_subject_continuation",
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS hive_dispatch_credits (
    project_id TEXT NOT NULL,
    action_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    charged_on DATE NOT NULL,
    PRIMARY KEY (action_id, attempt)
);
CREATE INDEX IF NOT EXISTS idx_dispatch_daily_usage ON hive_dispatch_credits(project_id, charged_on);
"""


def _state(run, mission_id: str, trigger: str, *, lock: bool) -> dict:
    # Lock first, then read counts in a separate READ COMMITTED statement so
    # a concurrent dispatch on a different root cannot spend the last credit.
    project = run(
        "SELECT p.id,p.agent_policy FROM hive_projects p JOIN hive_missions m "
        "ON m.project_id=p.id WHERE m.id=?" + (" FOR UPDATE OF p" if lock else ""),
        [mission_id],
    ).fetchone()
    project_id, policy = project or (None, {})
    policy = policy or {}
    day, used, active = run(
        """SELECT today,
            (SELECT COUNT(*) FROM hive_dispatch_credits WHERE project_id=? AND charged_on=today),
            (SELECT COUNT(*) FROM hive_research_actions a JOIN hive_missions m ON m.id=a.mission_id
             WHERE m.project_id=? AND a.status='running')
           FROM (SELECT (statement_timestamp() AT TIME ZONE 'UTC')::date AS today) d""",
        [project_id, project_id],
    ).fetchone()
    budget = float(policy.get("daily_budget", 10))
    limit = int(policy.get("max_agents", 3))
    autonomy = policy.get("autonomy", "assisted")
    status = policy.get("status", "paused")
    reason, message = None, "Controller can dispatch one action."
    if not project_id:
        reason, message = "missing_project", "Link the mission to a project before dispatching work."
    elif trigger not in MANUAL_TRIGGERS and (autonomy != "continuous" or status != "running"):
        reason, message = "paused", "Automatic research requires a running continuous policy."
    elif used + 1 > budget:
        reason, message = "budget_exhausted", "Daily action credits exhausted. Credits reset at 00:00 UTC."
    elif active >= limit:
        reason, message = "concurrency_limit", "All project controller slots are in use."
    return {
        **policy, "project_id": project_id, "autonomy": autonomy, "status": status,
        "allowed": reason is None, "reason": reason, "message": message,
        "daily_budget": budget, "budget_used": used, "budget_remaining": max(0, budget - used),
        "budget_unit": "action credits", "cost_per_action": 1, "budget_date_utc": str(day),
        "max_agents": limit, "active_actions": active,
        "primary_sources_required": policy.get("primary_sources_required", True),
    }


def policy_state(db, mission_id: str, trigger: str = "continuous") -> dict:
    """Report eligibility without reserving anything, including before first use."""
    return _state(db.execute, mission_id, trigger, lock=False)


@contextmanager
def admission(db, mission_id: str, trigger: str):
    """Serialize budget check, credit reservation and running status as one transaction.

    PgConnection.execute commits every statement. Use its raw cursor here to
    hold the project lock until the action and reservation are both durable.
    """
    try:
        with db.cursor() as cursor:
            def run(sql, params):
                cursor.execute(sql.replace("?", "%s"), params)
                return cursor

            state = _state(run, mission_id, trigger, lock=True)
            yield run, state
        db.commit()
    except BaseException:
        db.rollback()
        raise


def reserve(run, state: dict, action_id: int, attempt: int) -> None:
    """Record a single attempt; conflicts abort the claim rather than overspend."""
    if not state["allowed"]:
        raise RuntimeError(state["message"])
    run(
        "INSERT INTO hive_dispatch_credits(project_id,action_id,attempt,charged_on) VALUES (?,?,?,?)",
        [state["project_id"], action_id, attempt, state["budget_date_utc"]],
    )
