"""Synthetic building research: real DB, service, scheduler and review pipeline.
Defaults to deterministic independent readings. --spark uses real local path inference.
Never send test records to external literature providers.
"""
import json
import sys
from unittest.mock import patch
from uuid import uuid4
from discovery_acceptance import setup


def run():
    setup()
    from fastapi.testclient import TestClient
    from behive import server
    from behive.engine import db, controller, research_quality as quality, discovery_paths as paths
    from behive.engine import branch_synthesis, authority, dispatch_policy
    client = TestClient(server.app)
    pid = "roof_" + uuid4().hex[:10]
    root = pid + "_root"
    q1, q2 = pid+"_temperature", pid+"_demand"
    topic = "How do roof coatings change building temperatures and electricity demand?"
    questions = {root:topic,q1:"What is the effect of reflective coating on roof temperature?",
                 q2:"What is the effect of shading on electricity demand?"}
    settings = dict(autonomy="continuous",status="running",daily_budget=1,max_agents=1,
                    primary_sources_required=True,approval_new_branches=True)
    with db.connect() as con:
        con.execute("INSERT INTO hive_projects(id,title,root_question) VALUES (?,?,?)",[pid,"Synthetic roofs",topic])
        for mid,text in questions.items():
            con.execute("INSERT INTO hive_questions(id,project_id,question,depth,parent_id,status) VALUES (?,?,?,?,?,'evidence_found')",
                        [mid,pid,text,int(mid!=root),root if mid!=root else None])
            con.execute("INSERT INTO hive_missions(id,topic,project_id,question_id,status,phase) VALUES (?,?,?,?,'done','done')",
                        [mid,text,pid,mid])
            con.execute("UPDATE hive_questions SET mission_id=? WHERE id=?",[mid,mid])
        assert client.put(f"/projects/{pid}/policy",json=settings).is_success
        assert client.get(f"/projects/{pid}/map").json()["policy"]["approval_new_branches"]
        assert not authority._save(con,q1,url="https://example.org/unrelated",title="Accounting forecasts",
            abstract="Unrelated sales data",source_type="report", method="other",persistent_id="other",
            tier=1,authority=20,open_access=True,primary=True,provenance={})
        cases={}
        for index,(mid,name,exposure,outcome,number,primary) in enumerate([
            (q1,"coast","reflective coating","roof temperature",12,True),
            (q1,"desert","reflective coating","roof temperature",10,True),
            (q2,"valley","shading","electricity demand",9,True),
            (q1,"index","reflective coating","roof temperature",18,False)]):
            url=f"https://example.org/{pid}/{name}"
            quote=f"In test buildings {exposure} reduced {outcome} by {number}% compared with untreated controls."
            body=("Synthetic source for integration testing only. "*94+
                  f"Methods: test buildings, one layer, 30 days. Results: {quote}")
            title=f"Experimental {name} study of {exposure} and {outcome}"
            con.execute("""INSERT INTO hive_sources(mission_id,url,title,verification_status,is_primary,persistent_id)
                VALUES (?,?,?,'registry_verified',?,?)""",[mid,url,title,primary,"doi:10.1234/"+pid+name])
            con.execute("""INSERT INTO hive_content(mission_id,title,url,raw_text,word_count,harvest_method)
                VALUES (?,?,?,?,?,'europe_pmc_fulltext')""",[mid,title,url,body,len(body.split())])
            cid=con.execute("""INSERT INTO hive_claims(mission_id,claim,evidence,source_url,integrity_status,verified)
                VALUES (?,?,?,?,'supported',TRUE) RETURNING id""",[mid,quote,quote,url]).fetchone()[0]
            con.execute("""INSERT INTO hive_citation_audits(mission_id,claim_id,status,supporting_quote,source_url)
                VALUES (?,?,'supported',?,?)""",[mid,cid,quote,url])
            fields=dict(population="test buildings",intervention=exposure,dose="one layer",duration="30 days",
                        comparator="untreated controls",measured_outcome=outcome,effect_size=f"{number}%")
            cases[cid]=(mid,quote,fields,url)
    def review(question,items):
        return [dict(claim_id=r["claim_id"],verdict="direct",design="engineering_test",
                     relation="exposure_to_outcome",fields=cases[r["claim_id"]][2]) for r in items]
    def blind(items):
        assert all("claim" not in row and "verdict" not in row for row in items)
        return [dict(claim_id=i,status="measured",result=quote,contrast=f["intervention"],experiment=None,**f)
                for row in items for i in [row["claim_id"]] for _,quote,f,_ in [cases[i]]]
    with patch.object(quality,"review_batch",review),patch.object(quality,"blind_scope_batch",blind):
        for mid in questions:
            reviews=quality.review_mission(mid)
            quality.publish_quality_report(mid,reviews)
            if mid!=root:
                assert all(r["verdict"]=="direct" or r.get("primary_status")=="unconfirmed" for r in reviews),reviews
    quality.consolidate_project(pid)
    with db.connect() as con:
        assert controller._promote_supported_project_findings(con,root)==3
        assert quality.quality_question_score(con,[q1])["score"]==.65
    page=f"/projects/{pid}/questions/{q1}"
    response=client.get(page+"/comparisons")
    assert response.is_success,response.text
    data=response.json()
    assert len(data["pairs"])==1 and data["coverage"]["independently_corroborated"]==0,data
    pair=data["pairs"][0]
    decision=dict(fingerprint=pair["fingerprint"],confirmed=True,note="Synthetic distinct sites and matched outcomes checked")
    assert client.post(f"/projects/{pid}/questions/{q2}/comparisons",json=decision).status_code==409
    assert client.post(page+"/comparisons",json=decision).json()["coverage"]["score"]==.85
    first=next(iter(cases))
    assert client.post(f"/research/{q1}/reviews/{first}",json={"decision":"approved"}).json()["coverage"]["status"]=="covered"
    assert client.post(page+"/comparisons",json={**decision,"confirmed":False}).json()["coverage"]["score"]==.8
    assert "withheld or background" in client.get(page+"/evidence").text
    run=client.get(f"/research/{root}").json()
    assert not run["claims"] and run["metrics"]["total_claims"]==0,run
    assert len(run["project_claims"])==3,run
    assert {r["mission_id"] for r in run["project_claims"]}=={q1,q2}
    sources=client.get(f"/research/{root}/evidence").json()
    assert len(sources["library"])==len(sources["bibliography"])==3,sources
    queue=client.get(f"/research/{root}/reviews").json()
    assert {r["mission_id"] for r in queue["items"]}=={q1,q2},queue
    assert queue["metrics"]["approved"]==1 and queue["metrics"]["pending"]==2,queue
    assert 'Approve observation' in client.get(page+"/evidence").text
    from behive.engine import living_summary
    with patch.object(living_summary,"complete",return_value='{"sections":[{"title":"Buildings","subjects":[]}]}'):
        summary=living_summary.get_living_summary(root)
    assert summary["metrics"]["findings"]==3,summary
    print("PASS: source filtering, two-stage review, primary gate, paired corroboration, approval and withdrawal")
    def ask(topic,records,previous):
        ids=[next(r["claim_id"] for r in records if r["question_id"]==q) for q in (q1,q2)]
        return [dict(claim_ids=ids,question="Could reducing roof temperature change the timing of peak electricity demand?",
            proposed_link="Does shading modify the temperature relationship?",lens="unseen_bridge",
            rationale="The separate observations do not establish a connection.",queries=["roof temperature peak electricity demand"])]
    model_ask=branch_synthesis._ask
    def infer(topic,records,previous):
        if "--spark" not in sys.argv:
            return ask(topic,records,previous)
        proposals=model_ask(topic,records,previous)
        if not branch_synthesis._rank(proposals,records,previous,set(),5):
            print("No eligible proposal from synthetic records:", proposals)
        return proposals
    with patch.object(branch_synthesis,"_ask",side_effect=infer):
        result=controller.run_next_action(root)
    assert result.get("action_type")=="synthesize_paths" and result["result"]["generated"]>0,result
    assert controller.run_next_action(root)["reason"]=="budget_exhausted"
    assert client.post(f"/research/{root}/controller/cycles").status_code==409
    listed=client.get(f"/research/{root}/discovery-paths").json()["paths"]
    bridge=next(p for p in listed if p["path_type"]=="cross_branch")
    print("PROPOSED:",bridge["question"])
    assert bridge["status"]=="proposed" and not bridge["child_question_id"]
    api=f"/research/{root}/discovery-paths/{bridge['id']}/actions"
    assert client.post(api.replace(root,q1),json={"action":"activate"}).status_code==409
    response=client.post(api,json={"action":"activate"})
    assert response.is_success,response.text
    assert response.json()["question_id"]
    child=response.json()["question_id"]
    assert client.post(api,json={"action":"defer"}).is_success
    with db.connect() as con:
        assert con.execute("SELECT status FROM hive_questions WHERE id=?",[child]).fetchone()[0]=="paused"
    assert client.post(api,json={"action":"resume"}).is_success
    with db.connect() as con:
        assert con.execute("SELECT status FROM hive_questions WHERE id=?",[child]).fetchone()[0]=="open"
        assert con.execute("SELECT COUNT(*) FROM hive_questions WHERE project_id=?",[pid]).fetchone()[0]==4
        assert con.execute("SELECT COUNT(*) FROM hive_findings WHERE project_id=?",[pid]).fetchone()[0]==3
        assert not dispatch_policy.policy_state(con,root)["allowed"]
    print("PASS: synthesis, branch approval, cross-mission rejection, no fabricated findings, budget",pid)
    reviewer=f"/research/{q1}/reviews/{first}"
    assert client.post(reviewer,json={"decision":"rejected"}).json()["coverage"]["findings"]==1
    assert client.get(f"/research/{q1}/analysis").json()["claim_count"]==1
    assert len(client.get(f"/research/{root}").json()["project_claims"])==2
    assert client.post(reviewer,json={"decision":"pending"}).json()["coverage"]["findings"]==2
    assert client.get(f"/research/{q1}/analysis").json()["claim_count"]==2
    assert client.post(page+"/comparisons",json=decision).json()["coverage"]["confirmed_pairs"]==1
    with db.connect() as con:
        original=con.execute("SELECT raw_text FROM hive_content WHERE mission_id=? AND url=?",
                             [q1,cases[first][3]]).fetchone()[0]
        con.execute("UPDATE hive_content SET raw_text='Correction: previous passage withdrawn' WHERE mission_id=? AND url=?",
                    [q1,cases[first][3]])
    state=client.get(page+"/comparisons").json()
    assert not state["pairs"] and state["coverage"]["confirmed_pairs"]==0,state
    assert client.post(page+"/comparisons",json=decision).status_code==409
    assert client.post(reviewer,json={"decision":"approved"}).status_code>=400
    assert len(client.get(f"/research/{root}").json()["project_claims"])==2
    assert '1 finding' in client.get(page+"/evidence").text
    latest=client.get(f"/research/{root}/analysis").json()
    assert latest["claim_count"]==2 and latest["analysis"]["review_notice"]
    assert client.get(f"/research/{q1}/analysis").json()["claim_count"]==1
    assert client.get(f"/research/{root}/reviews").json()["metrics"]["pending"]==2
    shown=client.get(f"/projects/{pid}/map").json()["nodes"]
    assert len([n for n in shown if n["type"]=="finding"])==2
    print("PASS: cross-view totals, reversible rejection and stale source invalidation")
    from behive.engine.study_registry import select_documents
    with db.connect() as con:
        retry=pid+"_retry"
        con.execute("""INSERT INTO hive_missions(id,topic,project_id,question_id,status,phase)
                       VALUES (?,?,?,?,'running','harvest')""",[retry,questions[q1],pid,q1])
        alias=f"https://example.org/{pid}/abstract"
        title="Experimental desert study of reflective coating and roof temperature"
        con.execute("""INSERT INTO hive_sources(mission_id,url,title,persistent_id) VALUES (?,?,?,?)""",
                    [retry,alias,title,"doi:10.1234/"+pid+"desert"])
        con.execute("""INSERT INTO hive_content(mission_id,title,url,raw_text,word_count,harvest_method)
                       VALUES (?,?,?,?,180,'abstract')""",[retry,title,alias,"reflective coating and roof temperature. "*36])
        docs=select_documents(con,retry)
        assert len(docs)==1 and docs[0]["level"]=="full_text"
        assert con.execute("""SELECT COUNT(*) FROM hive_sources WHERE mission_id=? AND url=?
                              AND is_primary AND verification_status='registry_verified'""",
                           [retry,docs[0]["url"]]).fetchone()[0]==1
        assert not con.execute("SELECT 1 FROM hive_sources WHERE mission_id=? AND url=? AND is_primary",
                               [retry,alias]).fetchone()
    print("PASS: same-study reuse carries verified provenance only on the exact full-text URL")
    # One of the two branches is no longer eligible, even if the other
    # temperature observation is the one that the private model selected.
    with db.connect() as con:
        con.execute("UPDATE hive_questions SET status='paused' WHERE id=?",[q2])
        assert client.put(f"/projects/{pid}/policy",json={**settings,"daily_budget":3}).is_success
        policy,action=controller._claim_action(con,root,"user_controller_cycle",[child],"")
        assert policy["reason"]=="path_needs_review" and action is None
        assert con.execute("SELECT status FROM hive_questions WHERE id=?",[child]).fetchone()[0]=="paused"
        assert dispatch_policy.policy_state(con,root)["budget_used"]==1
    print("PASS: a paused source branch blocks already queued work without spending another credit")
    paths.sync_path_states(pid)
    assert client.post(api,json={"action":"resume"}).status_code==409
    with db.connect() as con:
        con.execute("UPDATE hive_content SET raw_text=? WHERE mission_id=? AND url=?",
                    [original,q1,cases[first][3]])
        con.execute("UPDATE hive_questions SET status='evidence_found' WHERE id=?",[q2])
    assert client.post(api,json={"action":"resume"}).is_success
    with db.connect() as con:
        policy,action=controller._claim_action(con,root,"user_controller_cycle",[child],"")
        assert action and action[2]=="research_question",action
        assert dispatch_policy.policy_state(con,root)["budget_used"]==2
        con.execute("UPDATE hive_research_actions SET status='complete',completed_at=NOW() WHERE id=?",[action[0]])
    print("PASS: after restoration the same path is eligible, with one credit reserved for the child")


if __name__=="__main__":
    run()
