"""Finding-to-question discovery paths with bounded autonomous activation."""

from __future__ import annotations

import json
import re
from hashlib import sha1

from behive.engine.db import connect
from behive.engine.branch_synthesis import (
    SCHEMA as SYNTHESIS_SCHEMA,
    needs_path_synthesis as needs_path_synthesis,
    references_current,
    synthesize_project_paths as synthesize_project_paths,
)

PATH_TYPES = (
    "adjacent_system", "downstream_consequence", "cross_domain", "intervention_opportunity",
    "convergence", "scale_shift", "emerging_signal", "population_context",
    "unexplained_link", "practical_direction", "mechanism", "boundary", "modifier",
    "contradiction", "translation", "combination", "measurement", "missing_link", "replication",
    "cross_branch",
)
MAX_ACTIVE_PATHS = 6
EXPLORATION_STRATEGY_VERSION = 2
NARROW_REVIEW_TYPES = ("mechanism", "boundary", "contradiction", "translation", "measurement", "replication")

SCHEMA = """
CREATE TABLE IF NOT EXISTS hive_discovery_paths (
 id VARCHAR PRIMARY KEY, mission_id VARCHAR NOT NULL, project_id VARCHAR NOT NULL,
 finding_id BIGINT NOT NULL, claim_id BIGINT, source_question_id VARCHAR,
 child_question_id VARCHAR, path_type VARCHAR NOT NULL, question TEXT NOT NULL,
 rationale TEXT NOT NULL, status VARCHAR NOT NULL DEFAULT 'proposed',
 uncertainty DOUBLE PRECISION DEFAULT .5, impact DOUBLE PRECISION DEFAULT .5,
 connection_value DOUBLE PRECISION DEFAULT .5, testability DOUBLE PRECISION DEFAULT .5,
 source_availability DOUBLE PRECISION DEFAULT .5, cost DOUBLE PRECISION DEFAULT .5,
 duplication DOUBLE PRECISION DEFAULT 0, discovery_score DOUBLE PRECISION DEFAULT .5,
 competing_explanations JSONB DEFAULT '[]'::jsonb,
 research_plan JSONB DEFAULT '{}'::jsonb, outcome JSONB DEFAULT '{}'::jsonb,
 created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW(),
 activated_at TIMESTAMPTZ, completed_at TIMESTAMPTZ,
 UNIQUE(project_id,finding_id,path_type)
);
CREATE INDEX IF NOT EXISTS idx_discovery_paths_rank
 ON hive_discovery_paths(project_id,status,discovery_score DESC);
CREATE INDEX IF NOT EXISTS idx_discovery_paths_question
 ON hive_discovery_paths(child_question_id);
""" + SYNTHESIS_SCHEMA


def ensure_schema(db=None) -> None:
    owned = db is None; db = db or connect()
    for statement in (part.strip() for part in SCHEMA.split(";") if part.strip()):
        db.execute(statement)
    if owned: db.close()


def _words(text: str) -> set[str]:
    stop = {"that","this","with","from","into","through","between","which","their",
            "have","has","does","what","when","where","under","finding","effect"}
    return {w for w in re.findall(r"[a-z0-9-]{4,}", (text or "").lower()) if w not in stop}


def _topic_label(topic: str) -> str:
    value = " ".join((topic or "the main research topic").strip().rstrip("?").split())
    value = re.sub(r"^(?:how|what|which|why|when|where)\s+(?:does|do|did|is|are|can|could|might|will|would)\s+",
                   "", value, flags=re.IGNORECASE)
    return value[:220]


def _path_specs(claim: str, index: int, topic: str = "") -> list[tuple[str, str, str]]:
    """Fan findings outward into a diverse frontier portfolio.

    Validation still happens inside the evidence pipeline. Discovery paths are
    deliberately optimized for reach: neighboring systems, consequences,
    combinations, translations, and opportunities that a curious researcher
    would inspect before narrowing back down.
    """
    claim = claim.strip().rstrip(".")
    subject = _topic_label(topic)
    observation = f'“{claim}”'
    frontiers = [
        ("adjacent_system", f"Which neighboring biological systems or processes could connect the observation {observation} to unexplored parts of {subject}?",
         "Searches one conceptual step beyond the finding for overlooked biological neighbors."),
        ("downstream_consequence", f"What downstream consequences could follow from the observation {observation}, and which might matter most for {subject}?",
         "Follows the finding forward into effects that the current literature may not connect explicitly."),
        ("cross_domain", f"What ideas from adjacent fields could open new ways to understand or use the observation {observation}?",
         "Imports useful models from neighboring disciplines instead of staying inside one literature silo."),
        ("intervention_opportunity", f"What compounds, behaviors, technologies, or environmental changes could influence the pathway implied by the observation {observation}?",
         "Turns the finding into a broad opportunity search without assuming one preferred intervention."),
        ("convergence", f"Where might the observation {observation} converge with other mechanisms, exposures, or risk factors in {subject} to create unexpected combined effects?",
         "Looks for multi-factor interactions that isolated studies commonly miss."),
        ("scale_shift", f"How could the observation {observation} connect molecular events to cells, tissues, whole-body function, or lived outcomes in {subject}?",
         "Moves across levels of explanation to find missing links between laboratory and real-world observations."),
        ("emerging_signal", f"What emerging datasets, technologies, or research communities point to new directions related to the observation {observation}?",
         "Scans the edge of the field for weak signals and newly possible lines of inquiry."),
        ("population_context", f"Which populations, life stages, disease stages, or physiological states could make the observation {observation} especially consequential for {subject}?",
         "Broadens the people and contexts considered rather than optimizing only for an average effect."),
        ("unexplained_link", f"What apparently separate findings about {subject} become connected if the observation {observation} is treated as a bridge?",
         "Uses the finding to join disconnected islands in the evidence graph."),
        ("practical_direction", f"What new prevention, diagnostic, monitoring, or treatment directions become plausible if the observation {observation} is important?",
         "Explores practical possibilities while keeping them explicitly provisional."),
    ]
    first = (index * 2) % len(frontiers)
    pair = [frontiers[first], frontiers[(first + 1) % len(frontiers)]]
    if index % 10 == 9:
        pair[-1] = ("boundary_check", f"Under which conditions does the observation {observation} cease to hold?",
                    "Tests a boundary condition while reserving most paths for exploration.")
    return pair


def _plan(path_type: str, question: str, claim: str, topic: str = "") -> dict:
    terms = sorted(_words(claim), key=len, reverse=True)[:6]
    topic_terms = sorted(_words(topic), key=len, reverse=True)[:3]
    query_terms = list(dict.fromkeys(topic_terms + terms[:4]))
    suffixes = {
        "adjacent_system": ("pathway network review", "related processes emerging research", "systems biology dataset"),
        "downstream_consequence": ("downstream outcomes", "longitudinal observations", "clinical implications"),
        "cross_domain": ("cross disciplinary analogy", "shared mechanism other fields", "novel conceptual model"),
        "intervention_opportunity": ("interventions compounds technology", "modifiable factors", "therapeutic opportunities"),
        "convergence": ("combined mechanisms interaction", "multi factor model", "synergy comorbidity exposure"),
        "scale_shift": ("molecular cellular organism outcomes", "translational bridge", "multiscale model"),
        "emerging_signal": ("emerging research dataset", "preprint conference patent", "new technology measurement"),
        "population_context": ("population subgroup life stage", "disease stage phenotype", "precision medicine cohort"),
        "unexplained_link": ("knowledge graph connection", "shared pathway disconnected findings", "latent relationship"),
        "practical_direction": ("prevention diagnosis monitoring treatment", "clinical development", "real world application"),
    }.get(path_type, ("primary study", "systematic review", "authoritative dataset"))
    return {
        "objective": question,
        "queries": [" ".join(query_terms + [suffix]) for suffix in suffixes],
        "required_source_types": ["primary research", "authoritative dataset", "high-quality synthesis", "adjacent-field literature"],
        "minimum_independent_sources": 2,
        "support_criterion": "Two credible observations establish a meaningful connection worth mapping or deepening.",
        "refutation_criterion": "Evidence shows the proposed connection is biologically or contextually incompatible.",
        "completion_criterion": "Map at least one evidence-linked connection, consequence, opportunity, or explicit unknown.",
        "abandonment_criterion": "Pause after three distinct search angles produce only duplicates or no credible connection.",
        "revisit_when": "A new dataset, technology, neighboring mechanism, population signal, or intervention appears.",
        "max_attempts": 3, "path_type": path_type,
        "strategy": "frontier_fanout", "strategy_version": EXPLORATION_STRATEGY_VERSION,
    }


def _explanations(claim: str) -> list[dict]:
    subject = claim.strip().rstrip(".")
    return [
        {"type":"network", "statement":f"The observation may be one node in a wider biological network: {subject}.", "weight":.3},
        {"type":"downstream", "statement":"The most important discovery may be a consequence several steps beyond the measured effect.", "weight":.25},
        {"type":"context", "statement":"A population, life stage, exposure, or disease stage may reveal a stronger connection.", "weight":.25},
        {"type":"opportunity", "statement":"A new measurement or intervention may make a previously hidden relationship observable.", "weight":.2},
    ]


def retire_unstarted_narrow_paths(project_id: str) -> dict:
    """Archive v1 review-style paths only when no research mission started.

    This preserves completed/in-flight evidence while removing repetitive queued
    questions that would otherwise crowd out the new frontier portfolio.
    """
    db = connect(); ensure_schema(db)
    rows = db.execute(
        "SELECT p.id,p.child_question_id FROM hive_discovery_paths p "
        "LEFT JOIN hive_questions q ON q.id=p.child_question_id "
        "WHERE p.project_id=? AND p.path_type=ANY(?) AND p.status IN ('proposed','queued') "
        "AND COALESCE((p.research_plan->>'strategy_version')::integer,1) < ? "
        "AND (p.child_question_id IS NULL OR NOT EXISTS (SELECT 1 FROM hive_missions m WHERE m.question_id=p.child_question_id))",
        [project_id, list(NARROW_REVIEW_TYPES), EXPLORATION_STRATEGY_VERSION],
    ).fetchall()
    path_ids = [row[0] for row in rows]
    question_ids = [row[1] for row in rows if row[1]]
    if path_ids:
        db.execute("UPDATE hive_discovery_paths SET status='deferred',outcome=?::jsonb,updated_at=NOW() WHERE id=ANY(?)",
                   [json.dumps({"reason":"superseded by frontier-fanout strategy","strategy_version":2}), path_ids])
    if question_ids:
        db.execute("UPDATE hive_questions SET status='archived',updated_at=NOW() WHERE id=ANY(?) AND status IN ('open','queued','paused','evidence_boundary')",
                   [question_ids])
        db.execute(
            "UPDATE hive_research_actions a SET status='superseded',completed_at=NOW(),error_message='Superseded by frontier-fanout discovery strategy' "
            "FROM hive_research_branches b WHERE a.branch_id=b.id AND b.subject_id=ANY(?) "
            "AND a.status IN ('queued','retrying')", [question_ids],
        )
        db.execute("UPDATE hive_research_branches SET status='satisfied',updated_at=NOW() WHERE subject_id=ANY(?)", [question_ids])
    db.commit(); db.close()
    return {"paths_deferred": len(path_ids), "questions_archived": len(question_ids)}


def generate_paths(mission_id: str, project_id: str | None = None, limit: int = 12) -> dict:
    """Create two traceable, typed discovery paths per finding, within a hard cap."""
    db = connect(); ensure_schema(db)
    row = db.execute("SELECT p.id,p.root_question FROM hive_missions m JOIN hive_projects p "
                     "ON p.id=m.project_id WHERE m.id=?", [mission_id]).fetchone()
    if not row or (project_id is not None and row[0] != project_id):
        db.close(); return {"generated":0, "reason":"Mission is not linked to a project"}
    project_id, topic = row
    db.close()
    retired = retire_unstarted_narrow_paths(project_id)
    db = connect(); ensure_schema(db)
    rows = db.execute(
        "SELECT f.id,f.claim_id,f.question_id,f.summary,f.confidence,f.novelty "
        "FROM hive_findings f JOIN hive_questions q ON q.id=f.question_id AND f.project_id=q.project_id "
        "JOIN hive_claims c ON c.id=f.claim_id AND c.claim=f.summary AND c.source_url=f.source_url "
        "JOIN hive_missions m ON m.id=c.mission_id AND m.project_id=q.project_id AND m.question_id=q.id "
        "WHERE f.project_id=? AND f.status='supported' AND q.status NOT IN ('paused','archived') "
        "AND c.integrity_status='supported' AND NOT COALESCE(c.is_garbage,FALSE) "
        "AND c.quality_details->>'quality_verdict'='direct' AND m.topic=q.question "
        "ORDER BY COALESCE(f.novelty,0) DESC,COALESCE(f.confidence,0) DESC LIMIT ?",
        [project_id, min(12,max(1, limit))],
    ).fetchall()
    all_terms = [_words(r[3]) for r in rows]
    generated = 0
    known = [_words(r[0]) for r in db.execute(
        "SELECT question FROM hive_questions WHERE project_id=? AND status<>'archived'", [project_id]
    ).fetchall()]
    for index, (finding_id, claim_id, question_id, claim, confidence, novelty) in enumerate(rows):
        overlap = max((len(all_terms[index] & terms) / max(1, len(all_terms[index] | terms))
                       for j, terms in enumerate(all_terms) if j != index), default=0)
        for path_type, question, rationale in _path_specs(claim, index, topic):
            terms = _words(question)
            similarity = max((len(terms & k)/max(1,len(terms | k)) for k in known), default=0)
            if similarity >= .82:
                continue
            known.append(terms)
            rationale += f" New direction: {path_type.replace('_',' ')}; closest question shares {similarity:.0%} of its distinct terms."
            uncertainty = max(.2, 1-float(confidence or .5))
            impact = min(1, .55 + float(novelty or .5)*.35)
            connection = min(1, .35 + overlap)
            testability = .68
            availability = .72 if path_type in ("adjacent_system","cross_domain","emerging_signal") else .65
            cost = .42 if path_type in ("emerging_signal","unexplained_link") else .5
            duplication = max(overlap*.45, similarity)
            score = round(.16*uncertainty+.25*impact+.29*connection+.1*testability+
                          .13*availability-.03*cost-.10*duplication, 4)
            path_id = "dp_" + sha1(f"{project_id}|{finding_id}|{path_type}".encode()).hexdigest()[:18]
            result = db.execute(
                "INSERT INTO hive_discovery_paths (id,mission_id,project_id,finding_id,claim_id,source_question_id,"
                "path_type,question,rationale,uncertainty,impact,connection_value,testability,source_availability,"
                "cost,duplication,discovery_score,competing_explanations,research_plan) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?::jsonb,?::jsonb) "
                "ON CONFLICT (project_id,finding_id,path_type) DO UPDATE SET question=EXCLUDED.question,"
                "rationale=EXCLUDED.rationale,discovery_score=EXCLUDED.discovery_score,"
                "competing_explanations=EXCLUDED.competing_explanations,"
                "research_plan=EXCLUDED.research_plan,updated_at=NOW() "
                "WHERE hive_discovery_paths.status='proposed' AND hive_discovery_paths.child_question_id IS NULL "
                "RETURNING id",
                [path_id,mission_id,project_id,finding_id,claim_id,question_id,path_type,question,rationale,
                 uncertainty,impact,connection,testability,availability,cost,duplication,score,
                 json.dumps(_explanations(claim)),json.dumps({**_plan(path_type,question,claim,topic),
                                                            "root_question": topic})],
            ).fetchone()
            generated += bool(result)
    db.commit(); db.close()
    return {"mission_id":mission_id,"project_id":project_id,"generated":generated,"retired":retired}


def _automatic_allowed(policy):
    return (policy.get("approval_new_branches") is False and policy.get("autonomy") == "continuous"
            and policy.get("status") == "running")


def activate_path(path_id: str, mission_id: str | None = None, *, automatic=False) -> dict:
    """A manual activation is explicit approval; neither mode overrides depth or stale evidence."""
    with connect() as db:
        ensure_schema(db)
        row = db.execute("""
            SELECT d.project_id,d.source_question_id,d.question,d.path_type,d.status,d.child_question_id,
                   d.research_plan,d.finding_id,d.claim_id,q.depth,p.agent_policy,p.root_question
            FROM hive_discovery_paths d JOIN hive_projects p ON p.id=d.project_id
            JOIN hive_questions q ON q.project_id=p.id AND q.id=d.source_question_id
            JOIN hive_missions m ON m.project_id=p.id AND m.id=d.mission_id
            WHERE d.id=? AND d.mission_id=COALESCE(?,d.mission_id)
              AND p.status='active' AND q.status NOT IN ('paused','archived')
        """, [path_id,mission_id]).fetchone()
        if not row:
            raise ValueError("Discovery path or active parent not found in this mission")
        project_id,parent_id,question,path_type,status,child_id,plan,fid,cid,depth,policy,topic = row
        if child_id:
            return {"id":path_id,"status":status,"question_id":child_id,"reused":True}
        if status != "proposed":
            raise ValueError("Only proposed paths can be activated")
        if automatic and not _automatic_allowed(policy or {}):
            raise ValueError("Branch approval required or continuous research paused")
        if depth >= int((policy or {}).get("max_depth",5)):
            raise ValueError("This path exceeds the project's maximum question depth")
        if (not plan or plan.get("root_question") != topic or
                (path_type == "cross_branch" and not plan.get("references")) or
                not references_current(db, project_id, plan, fid, cid, parent_id)):
            raise ValueError("The evidence changed or needs a current direct review. Recheck the source questions.")
        child_id = "question_" + sha1(f"discovery-path|{path_id}".encode()).hexdigest()[:16]
        # PgConnection commits each execute: attach the child and recheck policy
        # in a single statement, so an interrupted activation cannot orphan work.
        saved = db.execute("""
            WITH child AS (
                INSERT INTO hive_questions (id,project_id,parent_id,question,depth,kind,priority,status)
                SELECT ?,p.id,q.id,d.question,q.depth+1,?,.9,'open'
                FROM hive_discovery_paths d JOIN hive_projects p ON p.id=d.project_id
                JOIN hive_questions q ON q.project_id=p.id AND q.id=d.source_question_id
                WHERE d.id=? AND p.id=? AND p.status='active' AND p.root_question=?
                  AND d.status='proposed' AND d.child_question_id IS NULL AND d.question=?
                  AND q.status NOT IN ('paused','archived')
                  AND q.depth<COALESCE((p.agent_policy->>'max_depth')::integer,5)
                  AND (? OR (p.agent_policy->>'approval_new_branches'='false'
                       AND p.agent_policy->>'autonomy'='continuous' AND p.agent_policy->>'status'='running'))
                ON CONFLICT(id) DO NOTHING RETURNING id
            )
            UPDATE hive_discovery_paths d SET child_question_id=child.id,status='queued',
                   activated_at=NOW(),updated_at=NOW() FROM child WHERE d.id=? RETURNING child.id
        """, [child_id,f"discovery path:{path_type}",path_id,project_id,topic,question,not automatic,path_id]).fetchone()
        if not saved:
            raise ValueError("Path or policy changed. Refresh discovery paths.")
    return {"id":path_id,"status":"queued","question_id":child_id}


def activate_ranked(mission_id: str, limit: int = 3, require_continuous: bool = True) -> dict:
    db = connect(); ensure_schema(db)
    # Kept for call compatibility. Batch activation is never user approval.
    policy = db.execute(
        "SELECT p.agent_policy,p.id FROM hive_projects p JOIN hive_missions m ON m.project_id=p.id WHERE m.id=?",
        [mission_id],
    ).fetchone()
    policy, project_id = policy or ({}, None)
    policy = policy or {}
    if not _automatic_allowed(policy):
        reason = "Branch approval required" if policy.get("approval_new_branches", True) else "Continuous policy is paused"
        db.close(); return {"activated":0,"reason":reason}
    sync_path_states(project_id)
    active = db.execute(
        "SELECT COUNT(*) FROM hive_discovery_paths WHERE project_id=? AND status IN ('queued','running')",
        [project_id],
    ).fetchone()[0]
    available = max(0, min(max(1, limit), MAX_ACTIVE_PATHS) - int(active or 0))
    if not available:
        db.close(); return {"activated":0,"reason":"Active discovery-path limit reached","active":int(active or 0)}
    rows = db.execute(
        "SELECT p.id FROM hive_discovery_paths p JOIN hive_questions q "
        "ON q.project_id=p.project_id AND q.id=p.source_question_id WHERE p.mission_id=? "
        "AND p.status='proposed' AND p.child_question_id IS NULL AND q.depth<? "
        "AND q.status NOT IN ('paused','archived') AND p.discovery_score>=.45 "
        "ORDER BY p.discovery_score DESC,p.created_at LIMIT ?",
        [mission_id, int(policy.get("max_depth",5)), available*3],
    ).fetchall(); db.close()
    activated = []
    for (path_id,) in rows:
        try:
            activated.append(activate_path(path_id, mission_id, automatic=True))
        except ValueError:
            continue
        if len(activated) >= available:
            break
    return {"activated":len(activated),"paths":activated}


def sync_path_states(project_id: str) -> int:
    db = connect(); ensure_schema(db)
    db.execute(
        "UPDATE hive_discovery_paths p SET status=CASE q.status "
        "WHEN 'researching' THEN 'running' WHEN 'covered' THEN 'resolved' "
        "WHEN 'answered' THEN 'resolved' WHEN 'evidence_found' THEN 'evidence_found' "
        "WHEN 'evidence_boundary' THEN 'evidence_boundary' WHEN 'paused' THEN 'paused' "
        "WHEN 'archived' THEN 'archived' WHEN 'queued' THEN 'queued' WHEN 'open' THEN 'queued' "
        "WHEN 'blocked' THEN 'blocked' ELSE p.status END,"
        "completed_at=CASE WHEN q.status IN ('covered','answered','evidence_boundary','archived') "
        "THEN COALESCE(p.completed_at,NOW()) ELSE NULL END,updated_at=NOW() "
        "FROM hive_questions q WHERE p.project_id=? AND p.child_question_id=q.id AND p.project_id=q.project_id "
        "AND p.status NOT IN ('resolved','deferred')",
        [project_id],
    )
    db.commit(); db.close(); return 1


def get_paths(mission_id: str) -> dict:
    db = connect(); ensure_schema(db)
    mission = db.execute("SELECT project_id FROM hive_missions WHERE id=?", [mission_id]).fetchone()
    project_id = mission[0] if mission else None
    if project_id: sync_path_states(project_id)
    rows = db.execute(
        "SELECT p.id,p.finding_id,p.claim_id,p.source_question_id,p.child_question_id,p.path_type,p.question,"
        "p.rationale,p.status,p.uncertainty,p.impact,p.connection_value,p.testability,p.source_availability,"
        "p.cost,p.duplication,p.discovery_score,p.competing_explanations,p.research_plan,p.outcome,"
        "p.created_at,p.activated_at,p.completed_at,f.summary,f.source_url,p.mission_id "
        "FROM hive_discovery_paths p JOIN hive_findings f ON f.id=p.finding_id AND f.project_id=p.project_id "
        "JOIN hive_missions m ON m.id=p.mission_id AND m.project_id=p.project_id WHERE p.project_id=? ORDER BY "
        "CASE p.status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 WHEN 'proposed' THEN 2 ELSE 3 END,"
        "p.discovery_score DESC", [project_id]
    ).fetchall() if project_id else []
    db.close()
    keys = ("id","finding_id","claim_id","source_question_id","child_question_id","path_type","question",
            "rationale","status","uncertainty","impact","connection_value","testability","source_availability",
            "cost","duplication","discovery_score","competing_explanations","research_plan","outcome",
            "created_at","activated_at","completed_at","finding_summary","source_url","mission_id")
    paths = [dict(zip(keys,row)) for row in rows]
    counts = {}
    for path in paths: counts[path["status"]] = counts.get(path["status"],0)+1
    return {"mission_id":mission_id,"project_id":project_id,"paths":paths,
            "metrics":{"total":len(paths),"statuses":counts,"active":sum(counts.get(s,0) for s in ('queued','running'))}}


def control_path(path_id: str, action: str, mission_id: str | None = None) -> dict:
    if action == "activate": return activate_path(path_id, mission_id)
    states = {"defer":"deferred","resume":"proposed","resolve":"resolved"}
    if action not in states: raise ValueError("Unsupported discovery path action")
    with connect() as db:
        ensure_schema(db)
        row = db.execute("""SELECT d.project_id,d.child_question_id,d.status,d.research_plan,
                            d.finding_id,d.claim_id,d.source_question_id,p.root_question
                            FROM hive_discovery_paths d JOIN hive_missions m
                            ON m.id=d.mission_id AND m.project_id=d.project_id
                            JOIN hive_projects p ON p.id=d.project_id
                            WHERE d.id=? AND d.mission_id=COALESCE(?,d.mission_id)""",
                         [path_id,mission_id]).fetchone()
        if not row:
            raise ValueError("Discovery path not found in this mission")
        pid,child,old,plan,fid,cid,parent,root = row
        state=states[action]
        if action=="resume":
            if old not in ("deferred","paused"):
                raise ValueError("This path is not paused")
            if child:
                if not plan or plan.get("root_question")!=root or not references_current(db,pid,plan,fid,cid,parent):
                    raise ValueError("Restore the source questions and recheck their evidence first.")
                state="queued"
        # Deferring or ending a path stops future dispatches. It must not
        # promote the underlying question to evidence-covered.
        with db.cursor() as cur:
            cur.execute("""UPDATE hive_discovery_paths SET status=%s,updated_at=NOW(),
                        completed_at=CASE WHEN %s='resolved' THEN NOW() ELSE NULL END
                        WHERE id=%s AND status=%s AND child_question_id IS NOT DISTINCT FROM %s RETURNING id""",
                        [state,state,path_id,old,child])
            if not cur.fetchone():
                raise ValueError("The path changed. Refresh before trying again.")
            if child:
                cur.execute("""UPDATE hive_questions SET status=%s,updated_at=NOW() WHERE id=%s
                            AND project_id=%s AND status IN ('paused','open','queued','researching','blocked')""",
                            ["open" if action=="resume" else "paused",child,pid])
        db.commit()
    return {"id":path_id,"status":state}
