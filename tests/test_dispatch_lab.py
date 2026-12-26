"""Disposable PostgreSQL acceptance checks only. No app, search, or inference calls."""
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4


def in_lab():
    url = urlsplit(os.environ.get("BEHIVE_DB_URL", ""))
    return (url.hostname, url.path) == ("labdb", "/behive_crossview_test")


@unittest.skipUnless(in_lab(), "requires isolated behive_crossview_test Docker database")
class TestDispatchLab(unittest.TestCase):
    def setUp(self):
        from behive.engine import db, controller, citation_auditor, dispatch_policy, discovery_paths
        self.assertEqual((db.PG_HOST, db.PG_DATABASE), ("labdb", "behive_crossview_test"))
        self.db = db.connect()
        self.addCleanup(self.db.close)
        self.assertEqual(self.db.execute("SELECT current_database()").fetchone()[0], "behive_crossview_test")
        self.controller, self.policy, self.connect = controller, dispatch_policy, db.connect
        controller.ensure_schema(self.db)
        discovery_paths.ensure_schema(self.db)
        citation_auditor.ensure_schema(self.db)
        project = self.project = "dispatch_" + uuid4().hex
        self.missions = (project + "_a", project + "_b")
        self.db.execute("INSERT INTO hive_projects(id,title,root_question,agent_policy) VALUES (?,?,?,?::jsonb)",
                        [project, "Lab", "Which sources?", json.dumps(dict(autonomy="continuous",
                         status="running", max_agents=1, daily_budget=3, primary_sources_required=True))])
        self.db.execute("INSERT INTO hive_questions(id,project_id,question) VALUES (?,?,?)",
                        [project, project, "Which sources?"])
        for mission in self.missions:
            self.db.execute("INSERT INTO hive_missions(id,topic,project_id,question_id,status) "
                            "VALUES (?,'test',?,?,'done')", [mission, project, project])
            self.db.execute("INSERT INTO hive_research_actions(mission_id,action_type,fingerprint) "
                            "VALUES (?,'audit_graph','test')", [mission])

    def race(self):
        barrier = Barrier(2)

        def claim(mid):
            with self.connect() as db:
                barrier.wait(timeout=10)
                return self.controller._claim_action(db, mid, "continuous", None, "")

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(claim, self.missions))
        self.assertEqual(sum(bool(r) for _, r in results), 1)
        return next(i for i, (_, r) in enumerate(results) if r), next(p["reason"] for p, r in results if not r)

    def test_concurrent_last_slot_and_stale_retry(self):
        winner, reason = self.race()
        self.assertEqual(reason, "concurrency_limit")
        mid = self.missions[winner]
        for attempt in (1, 2, 3):
            self.db.execute("UPDATE hive_research_actions SET heartbeat_at=NOW()-INTERVAL '1 hour' "
                            "WHERE mission_id=?", [mid])
            self.assertEqual(self.controller._recover_stale_actions(self.db, mid), 1)
            state = self.policy.policy_state(self.db, mid)
            self.assertEqual((state["active_actions"], state["budget_used"]), (0, attempt))
            if attempt < 3:
                _, action = self.controller._claim_action(self.db, mid, "continuous", None, "")
                self.assertEqual(action[4], attempt + 1)
        self.assertEqual(self.db.execute("SELECT status FROM hive_research_actions WHERE mission_id=?",
                                         [mid]).fetchone()[0], "failed")
        self.assertEqual(self.policy.policy_state(self.db, mid, "manual")["reason"], "budget_exhausted")

    def test_concurrent_last_credit_and_utc_reset(self):
        self.db.execute("UPDATE hive_projects SET agent_policy=agent_policy||?::jsonb WHERE id=?",
                        [json.dumps(dict(max_agents=2, daily_budget=1)), self.project])
        _, reason = self.race()
        self.assertEqual(reason, "budget_exhausted")
        self.db.execute("UPDATE hive_dispatch_credits SET charged_on=charged_on-1 WHERE project_id=?", [self.project])
        state = self.policy.policy_state(self.db, self.missions[0])
        self.assertTrue(state["allowed"])
        self.assertEqual((state["budget_used"], state["active_actions"]), (0, 1))

    def test_explicit_selection_is_exact_then_auto_synthesis_is_metered(self):
        mission = self.missions[0]
        self.db.execute("INSERT INTO hive_research_branches(id,mission_id,subject_type,subject_id,title) "
                        "VALUES (?,?,'question',?,'Target')", [self.project, mission, self.project])
        policy, action = self.controller._claim_action(
            self.db, mission, "user_controller_cycle", [self.project], "",
        )
        self.assertTrue(policy["allowed"])
        self.assertEqual(action[1:3], (self.project, "research_question"))
        state = self.controller.get_controller_state(mission)
        self.assertEqual(state["metrics"]["continuous_state"], "running")
        self.assertEqual(state["policy"]["budget_used"], 1)
        self.db.execute("UPDATE hive_research_actions SET status='complete' WHERE id=?", [action[0]])
        _, synthesis = self.controller._claim_action(self.db, mission, "continuous", None, "snapshot")
        self.assertEqual(synthesis[2], "synthesize_paths")
        self.assertEqual(self.policy.policy_state(self.db, mission)["budget_used"], 2)

    def test_primary_must_match_mission_and_claim_must_be_direct(self):
        a, b = self.missions
        self.db.execute("UPDATE hive_missions SET quality_metrics=?::jsonb WHERE id=?",
                        [json.dumps({"quality_review_version": "study-evidence-v1"}), a])
        for name, source_mission, primary, verdict, garbage in (
            ("valid", a, True, "direct", False), ("wrong_mission", b, True, "direct", False),
            ("not_primary", a, False, "direct", False), ("weak", a, True, "background", False),
            ("excluded", a, True, "direct", True),
        ):
            self.db.execute("INSERT INTO hive_sources(mission_id,url,is_primary,verification_status) "
                            "VALUES (?,?,?,'registry_verified')", [source_mission, name, primary])
            self.db.execute("INSERT INTO hive_claims(mission_id,claim,source_url,integrity_status,quality_details,is_garbage) "
                            "VALUES (?,?,?,'supported',?::jsonb,?)",
                            [a, name, name, json.dumps({"quality_verdict": verdict}), garbage])
        self.assertEqual(self.controller._promote_supported_project_findings(self.db, a), 1)
        self.assertEqual(self.db.execute("SELECT summary FROM hive_findings WHERE project_id=?",
                                         [self.project]).fetchall(), [("valid",)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
