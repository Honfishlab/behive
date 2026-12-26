"""Local synthetic investigation: no network, inference server, or live database."""

import json
from unittest.mock import Mock

import duckdb
import pytest

from behive.engine import branch_synthesis as synthesis, discovery_paths as paths
from behive.engine.research_quality import review_fingerprint
from behive.engine.study_registry import hash_text


def probe(a=11, b=22):
    return {"claim_ids": [a,b], "question": "Could pavement shade alter pedestrian waiting times?",
            "proposed_link": "Does shade near crossings change waiting patterns?",
            "lens": "unseen_bridge", "rationale": "Comfort may matter at crossings.",
            "queries": ["pavement shade junction", "pedestrian waiting times shade"]}


class MemoryDB:
    """Exercise the actual selection, evidence and upsert queries using in-memory SQL."""
    def __init__(self):
        self.raw = duckdb.connect(":memory:")
        self.raw.execute("""
            CREATE TABLE hive_projects(id TEXT PRIMARY KEY,root_question TEXT,status TEXT,agent_policy JSON);
            CREATE TABLE hive_questions(id TEXT,project_id TEXT,parent_id TEXT,depth INT,question TEXT,status TEXT);
            CREATE TABLE hive_missions(id TEXT,project_id TEXT,question_id TEXT,topic TEXT,status TEXT);
            CREATE TABLE hive_findings(id INT,project_id TEXT,question_id TEXT,claim_id INT,summary TEXT,source_url TEXT,status TEXT);
            CREATE TABLE hive_claims(id INT,mission_id TEXT,claim TEXT,source_url TEXT,evidence TEXT,integrity_status TEXT,is_garbage BOOLEAN);
            CREATE TABLE hive_quality_reviews(mission_id TEXT,claim_id INT,review JSON,study_key TEXT,verdict TEXT);
            CREATE TABLE hive_study_aliases(scope TEXT,alias TEXT,study_key TEXT);
            CREATE TABLE hive_claim_reviews(mission_id TEXT,claim_id INT,decision TEXT);
            CREATE TABLE hive_citation_audits(mission_id TEXT,claim_id INT,status TEXT,supporting_quote TEXT);
            CREATE TABLE hive_sources(mission_id TEXT,url TEXT,is_primary BOOLEAN,verification_status TEXT);
            CREATE TABLE hive_content(mission_id TEXT,url TEXT,raw_text TEXT);
        """)
        self.execute(paths.SCHEMA)
        policy = {"autonomy": "continuous", "status": "running", "approval_new_branches": True,
                  "max_depth": 4, "primary_sources_required": True}
        for pid in ("city", "other"):
            self.execute("INSERT INTO hive_projects VALUES (?,?,'active',?)", [pid,"Urban life?",json.dumps(policy)])
            self.execute("INSERT INTO hive_questions VALUES (?,?,NULL,0,'Urban life?','open')", [pid,pid])
            self.execute("INSERT INTO hive_missions VALUES (?,?,?,'Urban life?','done')",[pid,pid,pid])
        self.add(11, "Pavement shade reduced surface temperatures.")
        self.add(22, "Pedestrian waiting times increased near schools.")
        self.add(33, "Different project must stay private.", project="other")

    def add(self, cid, claim, project="city", parent=None):
        question = f"Observed changes in district {cid}?"
        mid, qid, url = f"m{cid}", f"q{cid}", f"https://example.org/{cid}"
        review = {"verdict":"direct", "scope_check":{"status":"matched"}, "primary_status":"registry_primary",
                  "primary_required":True, "material_level":"full_text", "claim":claim, "source_url":url,
                  "quote_key":hash_text(claim.casefold()),
                  "review_hash":review_fingerprint(question, claim, claim, claim, "full_text", "supported",
                                                   primary_required=True)}
        self.execute("INSERT INTO hive_questions VALUES (?,?,?,?,?,'evidence_found')",
                     [qid, project, parent or project, 2 if parent else 1, question])
        self.execute("INSERT INTO hive_missions VALUES (?,?,?,?,'done')", [mid,project,qid,question])
        self.execute("INSERT INTO hive_findings VALUES (?,?,?,?,?,?,'supported')", [cid+1,project,qid,cid,claim,url])
        self.execute("INSERT INTO hive_claims VALUES (?,?,?,?,?,'supported',FALSE)", [cid,mid,claim,url,claim])
        self.execute("INSERT INTO hive_quality_reviews VALUES (?,?,?,?,'direct')", [mid,cid,json.dumps(review),f"key{cid}"])
        self.execute("INSERT INTO hive_citation_audits VALUES (?,?,'supported',?)",[mid,cid,claim])
        self.execute("INSERT INTO hive_content VALUES (?,?,?)", [mid,url,claim])
        self.execute("INSERT INTO hive_sources VALUES (?,?,TRUE,'registry_verified')",[mid,url])

    def execute(self, sql, params=None):
        sql = sql.replace("JSONB","JSON").replace("::jsonb","::JSON").replace(" ON DELETE CASCADE","")
        sql = sql.replace("TIMESTAMPTZ","TIMESTAMP")
        self.raw.execute(sql, params or [])
        return self

    def fetchone(self):
        row = self.raw.fetchone()
        if row:
            return tuple(json.loads(v) if t == "JSON" and v else v for v,(_,t,*_) in zip(row,self.raw.description))

    def fetchall(self):
        return [row for row in iter(self.fetchone,None)]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def close(self):
        pass

    def commit(self):
        pass


@pytest.fixture
def city(monkeypatch):
    db = MemoryDB()
    mock = Mock(return_value=json.dumps({"paths":[probe()]}))
    monkeypatch.setattr(synthesis.spark_inference, "complete", mock)
    monkeypatch.setattr(synthesis.spark_inference, "cloud_authorized", lambda: False)
    monkeypatch.setattr(synthesis, "connect", lambda: db)
    monkeypatch.setattr(paths, "connect", lambda: db)
    yield db, mock
    db.raw.close()


def test_one_project_isolated_from_others_and_proposal_not_an_observation(city):
    db, spark = city
    key = paths.needs_path_synthesis("city")
    assert key and not paths.needs_path_synthesis("city", "other")
    assert not paths.synthesize_project_paths("city", expected_fingerprint="stale")["generated"]
    spark.assert_not_called()
    assert paths.synthesize_project_paths("city", "city", expected_fingerprint=key)["generated"] == 1
    assert "stay private" not in spark.call_args.args[0]
    assert spark.call_args.kwargs["json_mode"]
    plan, status = db.execute("SELECT research_plan,status FROM hive_discovery_paths").fetchone()
    assert plan["evidence_status"] == "unverified_proposal" and status == "proposed"
    assert {r["claim_id"] for r in plan["references"]} == {11,22}
    assert db.execute("SELECT COUNT(*) FROM hive_claims").fetchone()[0] == 3
    assert db.execute("SELECT COUNT(*) FROM hive_questions").fetchone()[0] == 5
    db.execute("UPDATE hive_path_synthesis SET retry_at=NOW()-INTERVAL '1 day'")
    assert not paths.needs_path_synthesis("city")
    assert not paths.synthesize_project_paths("city")["generated"]
    spark.assert_called_once()
    db.add(44, "Tree cover doubled in the city.")
    assert paths.needs_path_synthesis("city") not in ("",key)


@pytest.mark.parametrize("change", [
    "UPDATE hive_questions SET parent_id='q11',depth=2 WHERE id='q22'",
    "UPDATE hive_questions SET status='paused' WHERE id='q11'",
    "UPDATE hive_claims SET integrity_status='unsupported' WHERE id=22",
    "UPDATE hive_quality_reviews SET verdict='background' WHERE claim_id=11",
    "INSERT INTO hive_claim_reviews VALUES ('m22',22,'rejected')",
    "INSERT INTO hive_study_aliases VALUES ('city','key22','key11')",
    "UPDATE hive_sources SET is_primary=FALSE WHERE mission_id='m22'",
    "UPDATE hive_content SET raw_text='no longer current' WHERE mission_id='m11'",
])
def test_require_independent_current_sources(city,change):
    db, spark = city
    db.execute(change)
    assert paths.synthesize_project_paths("city")["generated"] == 0
    spark.assert_not_called()


def test_skip_duplicates_unreferenced_unsafe_or_shallow_ideas(city):
    db, _ = city
    records = synthesis._records(db,"city")
    assert not synthesis._rank([probe(11,33),probe(22,22),None,{},dict(probe(),query=1,queries=[]),
                                dict(probe(),question="An invented conclusion."),
                                dict(probe(),question="Can railway networks alter the park?")],records,[],set(),4)
    assert not synthesis._rank([probe()],records,[probe()["question"]],set(),4)
    assert not synthesis._rank([probe()],records,[],set(),1)
    assert len(synthesis._rank([probe(),dict(probe(),lens="context_shift")],records,[],set(),4)) == 1


def test_failure_is_bounded_no_cloud_no_fake_findings(city):
    db, spark = city
    spark.side_effect = synthesis.spark_inference.SparkUnavailable("offline")
    key = paths.needs_path_synthesis("city")
    assert not paths.synthesize_project_paths("city")["generated"]
    assert not paths.needs_path_synthesis("city")
    db.execute("UPDATE hive_path_synthesis SET retry_at=NOW()-INTERVAL '1 day'")
    retry = paths.needs_path_synthesis("city")
    assert key and retry and key != retry
    assert not paths.synthesize_project_paths("city", expected_fingerprint=retry)["generated"]
    db.execute("UPDATE hive_path_synthesis SET retry_at=NOW()-INTERVAL '1 day'")
    assert not paths.needs_path_synthesis("city")
    assert spark.call_count == 2
    assert not db.execute("SELECT id FROM hive_discovery_paths").fetchall()


def test_approvals_depth_and_second_source_rechecked_on_activation(city):
    db, _ = city
    assert paths.synthesize_project_paths("city")["generated"] == 1
    path_id = db.execute("SELECT id FROM hive_discovery_paths").fetchone()[0]
    assert not paths.activate_ranked("city", require_continuous=False)["activated"]
    with pytest.raises(ValueError, match="approval"):
        paths.activate_path(path_id,"city",automatic=True)
    with pytest.raises(ValueError, match="not found"):
        paths.activate_path(path_id,"other")
    with pytest.raises(ValueError, match="not found"):
        paths.control_path(path_id,"defer","other")
    db.execute("UPDATE hive_projects SET agent_policy=? WHERE id='city'", [json.dumps({"max_depth":1})])
    with pytest.raises(ValueError, match="depth"):
        paths.activate_path(path_id,"city")
    db.execute("UPDATE hive_projects SET agent_policy=? WHERE id='city'", [json.dumps({"max_depth":3})])
    db.execute("UPDATE hive_content SET raw_text='retracted' WHERE mission_id='m22'")
    with pytest.raises(ValueError, match="evidence changed"):
        paths.control_path(path_id,"activate","city")


def test_explicit_approval_and_auto_activation_have_the_same_evidence_gate(city, monkeypatch):
    db, _ = city
    assert paths.synthesize_project_paths("city")["generated"] == 1
    saved = paths.get_paths("city")["paths"][0]
    assert saved["mission_id"] == "city" and not paths.get_paths("other")["paths"]
    # PostgreSQL's data-modifying CTE is unsupported by DuckDB. Intercept only
    # the last statement, after the same data checks as a production activation.
    execute = db.execute
    inserts = []

    def activation(sql, params=None):
        if "WITH child AS" in sql:
            assert sql.count("?") == len(params)
            assert "approval_new_branches" in sql and "max_depth" in sql
            inserts.append(params)
            return execute("SELECT ?", [params[0]])
        return execute(sql,params)

    monkeypatch.setattr(db,"execute",activation)
    assert paths.control_path(saved["id"],"activate","city")["status"] == "queued"
    assert inserts[-1][-2] is True
    db.execute("UPDATE hive_projects SET agent_policy=? WHERE id='city'",
               [json.dumps({"autonomy":"continuous","status":"running","approval_new_branches":False})])
    assert paths.activate_ranked("city")["activated"] == 1
    assert inserts[-1][-2] is False
    db.execute("UPDATE hive_claims SET is_garbage=TRUE WHERE id=11")
    assert paths.activate_ranked("city")["activated"] == 0
    assert len(inserts) == 2


def test_cross_branch_diversity_has_a_hard_limit(city):
    db, _ = city
    for cid, characteristic in [(44,"trees"),(55,"parking"),(66,"pollen")]:
        db.add(cid,f"District {characteristic} affected street noise.")
    raw = [probe()]
    for index,(cid, characteristic) in enumerate([(44,"trees"),(55,"parking"),(66,"pollen")],1):
        raw.append(dict(probe(11,cid), lens=synthesis.LENSES[index],
                        proposed_link=f"Would shade affect exposure to {characteristic}?",
                        question=f"Could pavement shade interact with {characteristic}?"))
    ranked = synthesis._rank(raw,synthesis._records(db,"city"),[],set(),4)
    assert len(ranked) == len({p["lens"] for *_,p in ranked}) == 3
    assert all(row[0] >= ranked[-1][0] for row in ranked)
