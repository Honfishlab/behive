"""Targeted study-level replay of a source already acquired in a mission.

No external search or new branch is started. Existing review decisions stay
intact except newly extracted candidates; previous report revisions are saved.
"""
import argparse,json
from behive.engine.db import connect
from behive.engine.spark_inference import cloud_authorized,inference_status
from behive.engine.claim_extractor import extract_mission_claims
from behive.engine.citation_auditor import audit_mission
from behive.engine.research_quality import review_mission,publish_quality_report
from behive.engine.controller import finalize_question_mission

def run(mid,keys):
    if cloud_authorized() or not inference_status()["ready"]:raise RuntimeError("Spark-only readiness required")
    with connect() as db:
        row=db.execute("SELECT status,project_id FROM hive_missions WHERE id=?",[mid]).fetchone()
        if not row or row[0] not in ("done","insufficient","error"):raise RuntimeError("Mission is not terminal; do not duplicate worker")
        before={r[0] for r in db.execute("SELECT id FROM hive_claims WHERE mission_id=?",[mid]).fetchall()}
        db.execute("UPDATE hive_missions SET status='process',phase='process' WHERE id=?",[mid]);db.commit()
    try:
        added=extract_mission_claims(mid,40,set(keys))
        with connect(read_only=True) as db:
            after={r[0] for r in db.execute("SELECT id FROM hive_claims WHERE mission_id=?",[mid]).fetchall()}
        audit=audit_mission(mid,100,only_unaudited=True)
        if audit["errors"]:raise RuntimeError("Citation audit incomplete")
        reviews=review_mission(mid,after-before)
        metrics=publish_quality_report(mid,reviews)
        handoff=finalize_question_mission(mid)
        return {"mission_id":mid,"target_studies":keys,"new_candidates":added,
                "new_review_ids":sorted(after-before),"metrics":metrics,"handoff":handoff.get("status")}
    except Exception:
        with connect() as db:
            db.execute("UPDATE hive_missions SET status='error',phase='process' WHERE id=?",[mid]);db.commit()
        raise

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mission",required=True)
    parser.add_argument("--study",action="append",required=True)
    args=parser.parse_args()
    print(json.dumps(run(args.mission,args.study),indent=2),flush=True)
