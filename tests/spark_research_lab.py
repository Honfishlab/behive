"""Run a new synthetic device investigation from a supplied text through private Spark."""
from uuid import uuid4
from discovery_acceptance import setup


def main():
    setup()
    from behive.engine import authority, citation_auditor, claim_extractor, controller, db
    from behive.engine import research_quality as quality, spark_inference
    from behive.engine.corroboration import consolidated_claims
    assert not spark_inference.cloud_authorized() and spark_inference.inference_status()["ready"]
    mid = "coating_" + uuid4().hex[:10]
    question = "What is the effect of reflective coating on heat loss in devices?"
    url = "https://example.org/" + mid
    observed = "Reflective coating reduced heat loss by 12% compared with untreated controls in test devices."
    text = f"""Synthetic device study for application testing. The study examined reflective coating
    and heat loss in test devices. This was a controlled engineering experiment, with matched
    test devices assigned to reflective coating or untreated controls. All devices used the same
    enclosure design, environment and instrument. Surface finish was the only condition that
    differed between groups. The measured outcome was heat loss. No other outcomes were measured.
    Results: {observed}
    Limitations: Results apply only to this test setting. Long term durability was not assessed."""
    with db.connect() as con:
        con.execute("INSERT INTO hive_projects(id,title,root_question) VALUES (?,?,?)",[mid,"Lab devices",question])
        con.execute("INSERT INTO hive_questions(id,project_id,question) VALUES (?,?,?)",
                    [mid,mid,question])
        con.execute("INSERT INTO hive_missions(id,topic,project_id,question_id,status) VALUES (?,?,?,?,'running')",
                    [mid,question,mid,mid])
        con.execute("UPDATE hive_questions SET mission_id=? WHERE id=?", [mid,mid])
        assert authority._save(con,mid,url=url,title="Effect of reflective coating on heat loss in devices",
            abstract=text,content=text,source_type="study",method="lab_abstract",persistent_id=mid,
            tier=1,authority=20,open_access=True,primary=True,provenance={"fixture":True})
    assert claim_extractor.extract_mission_claims(mid)>0, "no extracted candidates"
    audit = citation_auditor.audit_mission(mid)
    assert not audit["errors"] and audit["supported"],audit
    decisions = quality.review_mission(mid)
    metrics = quality.publish_quality_report(mid,decisions)
    assert metrics["direct_observations"] and not metrics["full_text_studies"],decisions
    controller.finalize_question_mission(mid)
    with db.connect() as con, con.cursor() as cur:
        observations = consolidated_claims(cur,mid)
        assert observations and all(o[2]==url and o[1] in text for o in observations),observations
        assert any("12%" in o[1] for o in observations)
        coverage=quality.quality_question_score(con,[mid])
        assert coverage["status"]=="evidence_found" and not coverage["confirmed_pairs"]
        print("PASS: private model extracted, audited, scope-checked and published a preliminary observation.")
        print("Verified passage:",observations[0][1])
        print("Coverage:",coverage["score"],"Outstanding:",coverage["gaps"])


if __name__ == "__main__":
    main()
