"""One bounded research pass for explicitly selected existing subject questions."""
import argparse,json,time
from behive.engine.db import connect
from behive.engine.controller import run_next_action
from behive.engine.spark_inference import cloud_authorized

def run(root, project):
    if cloud_authorized():
        raise RuntimeError("Local subject continuation requires Spark-only inference")
    # Wait for the authorized saved-evidence replay, not another research scan.
    for _ in range(40):
        with connect(read_only=True) as db:
            link=db.execute("SELECT project_id FROM hive_missions WHERE id=?", [root]).fetchone()
            if not link or link[0]!=project: raise ValueError("Root project mismatch")
            ready=db.execute("SELECT 1 FROM hive_analysis WHERE mission_id=?", [root]).fetchone()
        if ready: break
        time.sleep(15)
    else: raise RuntimeError("Saved-evidence analysis did not finish; no child research started")
    with connect(read_only=True) as db:
        questions=[r[0] for r in db.execute("SELECT id FROM hive_questions WHERE project_id=? "
                   "AND status IN ('open','queued','blocked','evidence_boundary') "
                   "ORDER BY priority DESC,depth,id", [project]).fetchall()]
    print(json.dumps({"state":"started","root":root,"project":project,"target_count":len(questions),"questions":questions}),flush=True)
    outcomes=[]
    for q in questions:
        if cloud_authorized(): raise RuntimeError("Cloud authorization changed; stopping local-only batch")
        with connect(read_only=True) as db:
            status=db.execute("SELECT status FROM hive_questions WHERE id=? AND project_id=?", [q,project]).fetchone()[0]
        if status in ("covered","answered","evidence_found","archived","paused"):
            outcomes.append({"question_id":q,"status":status,"already_terminal":True}); continue
        print(json.dumps({"state":"researching","question_id":q,"completed":len(outcomes),"total":len(questions)}),flush=True)
        try:
            r=run_next_action(root,"explicit_subject_continuation",[q])
        except Exception as exc:
            print(json.dumps({"state":"blocked","question_id":q,"error":str(exc)[:500],"completed":len(outcomes)}),flush=True)
            raise
        detail=r.get("result") or {}
        o={"question_id":q,"status":detail.get("status",r.get("status")),"mission_id":detail.get("child_mission_id"),
           "claims":detail.get("claims",0),"completeness":detail.get("completeness",{})}
        outcomes.append(o); print(json.dumps({"state":"question_finished",**o}),flush=True)
        if r.get("status")!="complete" or o["status"] not in ("done","insufficient"):
            raise RuntimeError("A branch did not reach a truthful terminal status; stop and diagnose before repeating")
    print(json.dumps({"state":"batch_finished","outcomes":outcomes}),flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--root",required=True);parser.add_argument("--project",required=True)
    a=parser.parse_args();run(a.root,a.project)
