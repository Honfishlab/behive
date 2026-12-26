"""Question-local comparisons. A second LLM response is not replication."""
from __future__ import annotations

import json
from behive.engine.db import connect
from behive.engine.study_registry import hash_text


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS hive_pair_checks (
        id BIGSERIAL PRIMARY KEY, project_id TEXT NOT NULL, question_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, left_id BIGINT NOT NULL, right_id BIGINT NOT NULL,
        confirmed BOOLEAN NOT NULL, note TEXT NOT NULL, checked_at TIMESTAMPTZ DEFAULT NOW())""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_pair_checks ON hive_pair_checks(question_id, fingerprint, id DESC)")


def candidates(reviews):
    """Only two separate, directionally comparable, scoped, full texts can be attested."""
    from behive.engine.research_quality import compare_observations
    by_id = {f"C{r['claim_id']}": r for r in reviews
             if r["verdict"] == "direct" and r.get("material_level") == "full_text"
             and r.get("scope_check", {}).get("status") == "matched"
             and r.get("review_hash") and r.get("source_url") and r.get("study_key")}
    for match in compare_observations(list(by_id.values()))["agreements"]:
        a, b = sorted((by_id[i] for i in match["evidence_claim_ids"]), key=lambda r:r["claim_id"])
        if any(a[key] == b[key] for key in ("study_key", "quote_key", "source_url")):
            continue
        key = hash_text(json.dumps([[r[k] for k in ("claim_id", "review_hash", "study_key", "source_url",
                                                     "quote_key", "fields")] for r in (a, b)], sort_keys=True))
        yield key, a, b


def reviewed_rows(db, *, project=None, missions=None):
    """Load current reviews and join human decisions without trusting legacy c.verified."""
    from behive.engine.research_quality import reviewed_direct_is_current
    from behive.engine.review_queue import ensure_schema as ensure_reviews
    ensure_reviews(db)
    ensure_schema(db)
    where = "m.project_id=?" if project else "m.id=ANY(?)"
    rows = db.execute("""SELECT r.review, q.id,
                 CASE WHEN h.decision='approved' AND h.review_hash IS DISTINCT FROM r.review->>'review_hash'
                      THEN 'pending' ELSE h.decision END, a.study_key, c.integrity_status,
                 c.is_garbage, c.claim, c.source_url, m.project_id, q.question,
                 COALESCE(audit.supporting_quote,c.evidence,''), body.raw_text, audit.status
           FROM hive_quality_reviews r JOIN hive_missions m ON m.id=r.mission_id
           JOIN hive_claims c ON c.id=r.claim_id AND c.mission_id=m.id
           JOIN hive_questions q ON q.id=m.question_id AND q.project_id=m.project_id
           LEFT JOIN hive_claim_reviews h ON h.mission_id=m.id AND h.claim_id=c.id
           LEFT JOIN hive_study_aliases a ON a.scope=m.project_id AND a.alias=r.study_key
           LEFT JOIN hive_citation_audits audit ON audit.claim_id=c.id AND audit.mission_id=m.id
           LEFT JOIN LATERAL (SELECT raw_text FROM hive_content WHERE mission_id=m.id AND url=c.source_url
                        ORDER BY length(raw_text) DESC NULLS LAST LIMIT 1) body ON TRUE
           WHERE m.status IN ('done','insufficient') AND q.status<>'archived' AND """ + where +
           " ORDER BY q.id,r.claim_id", [project or missions]).fetchall()
    groups = {}
    for review, qid, decision, key, integrity, hidden, claim, url, pid, question, quote, body, audit in rows:
        if key:
            review["study_key"] = key
        if review["verdict"] == "direct" and (
            integrity != "supported" or hidden or decision == "rejected" or
            not reviewed_direct_is_current(review,question,claim,url,quote,body or "",audit)
        ):
            reason = ("Rejected by human reviewer" if decision=="rejected" else
                      "Missing current blind scope check; review required" if not review.get("scope_check") else
                      "Source, question or citation changed, or observation withheld")
            review.update(verdict="rejected", reason=reason)
        review["human_approved"] = decision == "approved" and review["verdict"] == "direct"
        review["independently_corroborated"] = False
        groups.setdefault((pid,qid), []).append(review)
    pairs = {}
    for (pid,qid), group in groups.items():
        checks = dict(db.execute("""SELECT DISTINCT ON (fingerprint) fingerprint, json_build_object(
                  'confirmed',confirmed,'note',note,'checked_at',checked_at)
              FROM hive_pair_checks WHERE project_id=? AND question_id=?
              ORDER BY fingerprint,id DESC""", [pid,qid]).fetchall())
        for key,a,b in candidates(group):
            check = checks.get(key, {})
            pairs[key] = (pid,qid,a,b,check)
            if check.get("confirmed"):
                a["independently_corroborated"] = b["independently_corroborated"] = True
    return [(r, qid) for (_, qid), group in groups.items() for r in group], pairs


def consolidated_claims(cur, mission_id, *, include_run=False):
    """Read a published root's deduplicated evidence, never another project's claims.

    None means the caller has a single run, not a consolidated investigation.
    Return the same first six columns as the living summary's run-only query.
    """
    from behive.engine.research_quality import reviewed_direct_is_current
    cur.execute("""SELECT project_id,COALESCE(quality_metrics->>'consolidated'='true',FALSE)
                FROM hive_missions WHERE id=%s AND (quality_metrics->>'consolidated'='true'
                  OR (%s AND quality_metrics->>'quality_review_version'='study-evidence-v1'))""",
                (mission_id,include_run))
    root = cur.fetchone()
    if not root or not root[0]:
        return None
    cur.execute("""SELECT c.claim,COALESCE(a.supporting_quote,c.evidence,''),c.source_url,
                 c.confidence,c.quality_score,c.claim_type,m.id,c.id,r.review,q.question,b.raw_text,a.status
            FROM hive_analysis d JOIN hive_missions m ON m.project_id=%s
            JOIN hive_questions q ON q.id=m.question_id AND q.project_id=m.project_id
            JOIN hive_claims c ON c.mission_id=m.id
            JOIN hive_quality_reviews r ON r.mission_id=m.id AND r.claim_id=c.id
            JOIN hive_citation_audits a ON a.mission_id=m.id AND a.claim_id=c.id
            JOIN LATERAL (SELECT raw_text FROM hive_content WHERE mission_id=m.id AND url=c.source_url
                          ORDER BY length(raw_text) DESC NULLS LAST LIMIT 1) b ON TRUE
            WHERE d.mission_id=%s AND q.status<>'archived' AND m.status IN ('done','insufficient')
              AND (%s OR m.id=d.mission_id)
              AND NOT COALESCE(c.is_garbage,FALSE) AND c.integrity_status='supported'
              AND d.analysis->'evidence_index'->('C'||c.id::text)->>'source_url'=c.source_url
            ORDER BY c.quality_score DESC NULLS LAST,c.id""", (root[0],mission_id,root[1]))
    return [r[:8] for r in cur.fetchall()
            if reviewed_direct_is_current(r[8],r[9],r[0],r[2],r[1],r[10] or "",r[11])]


def checked_analysis(cur, mission_id, published):
    """Don't render old conclusions as current if a source or question has changed."""
    if published.get("quality_review_version")!="study-evidence-v1":
        return published
    rows=consolidated_claims(cur,mission_id,include_run=True)
    if rows is None:
        return published
    current={f"C{r[7]}" for r in rows}
    if current==set(published.get("evidence_index",{})):
        return published
    return {
        "quality_review_version":"study-evidence-v1","depth_status":"limited" if rows else "insufficient",
        "review_notice":"Evidence has changed. Previous comparisons and totals are withheld pending a fresh review.",
        "rankings":[r for r in published.get("rankings",[]) if r.get("evidence_claim_ids")
                    and set(r["evidence_claim_ids"])<=current],
        "evidence_index":{k:v for k,v in published.get("evidence_index",{}).items() if k in current},
        "evidence_metrics":{"direct_observations":len(current)}
    }


def question_comparisons(project_id, question_id, decision=None):
    from behive.engine.research_quality import quality_question_score
    with connect() as db:
        ids = [r[0] for r in db.execute("""SELECT m.id FROM hive_missions m
            JOIN hive_questions q ON m.question_id=q.id AND m.project_id=q.project_id
            WHERE m.project_id=? AND q.id=? AND q.status<>'archived'
              AND m.status IN ('done','insufficient')""", [project_id,question_id]).fetchall()]
        if not ids:
            raise ValueError("No completed attempts for this question")
        score = quality_question_score(db, ids)
        if score is None:
            raise ValueError("No study-reviewed attempts yet")
        _, pairs = reviewed_rows(db, missions=ids)
        if decision is None:
            return {"coverage":score, "pairs":[{"fingerprint":key, "studies":[a,b], "check":check}
                for key, (_,_,a,b,check) in pairs.items()]}
        pair = pairs.get(decision.fingerprint)
        if not pair or pair[:2] != (project_id,question_id):
            raise ValueError("This comparison is not current for this question")
        if len(decision.note.strip()) < 10:
            raise ValueError("Describe how you checked independent samples and matching measurements")
        _,_,a,b,_ = pair
        db.execute("""INSERT INTO hive_pair_checks
            (project_id,question_id,fingerprint,left_id,right_id,confirmed,note)
            VALUES (?,?,?,?,?,?,?)""", [project_id,question_id,decision.fingerprint,
                                       a["claim_id"],b["claim_id"],decision.confirmed,decision.note.strip()])
    return refresh_coverage(ids[0])


def refresh_coverage(mission_id):
    """Apply a recorded review without reopening paused work or launching research."""
    from behive.engine.research_quality import consolidate_project, quality_question_score
    from behive.engine.controller import _propagate_question_state
    with connect() as db:
        row = db.execute("""SELECT project_id, question_id,quality_metrics->>'consolidated'='true' FROM hive_missions
            WHERE id=? AND quality_metrics->>'quality_review_version'='study-evidence-v1'
              AND status IN ('done','insufficient')""",[mission_id]).fetchone()
        if not row or not all(row[:2]):
            return None
        pid,qid,consolidated = row
        if consolidated:
            from behive.engine.synth import persist_evidence_memory
            mission = db.execute("SELECT topic FROM hive_missions WHERE id=?", [mission_id]).fetchone()
            persist_evidence_memory(db,mission_id,mission[0])
        else:
            from behive.engine.research_quality import publish_quality_report
            current,_ = reviewed_rows(db,missions=[mission_id])
            publish_quality_report(mission_id,[r for r,_ in current],review_update=True)
        ids = [r[0] for r in db.execute("""SELECT id FROM hive_missions WHERE project_id=?
            AND question_id=? AND status IN ('done','insufficient')""", [pid,qid]).fetchall()]
        score = quality_question_score(db,ids)
        db.execute("""UPDATE hive_questions SET evidence_completeness=COALESCE(evidence_completeness,'{}'::jsonb)
            ||?::jsonb,confidence=?,status=CASE WHEN status IN ('evidence_found','covered','evidence_boundary')
            THEN ? ELSE status END,updated_at=NOW() WHERE project_id=? AND id=?""",
            [json.dumps(score),score["score"],score["status"],pid,qid])
        _propagate_question_state(db,qid)
    consolidate_project(pid)
    return {"coverage":score}
