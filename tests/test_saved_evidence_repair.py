"""Regression checks for PostgreSQL stage completion and evidence preservation."""
from unittest.mock import MagicMock
from behive.engine import falsifier, synth, analyst, controller
import json

def test_falsifier_types_shared_by_postgresql_and_duckdb():
    db=MagicMock()
    falsifier._ensure_tables(db)
    sql=" ".join(c.args[0] for c in db.execute.call_args_list)
    assert sql.count("DOUBLE PRECISION")==3

def test_missing_memory_tables_are_initialized():
    db=MagicMock()
    synth.ensure_synthesis_memory_schema(db)
    sql=" ".join(c.args[0] for c in db.execute.call_args_list)
    assert "CREATE TABLE IF NOT EXISTS hive3_mission_memory" in sql
    assert "CREATE TABLE IF NOT EXISTS hive3_calibration_log" in sql

def test_persist_memory_only_queries_citation_supported_findings():
    db=MagicMock()
    db.execute.return_value.fetchall.return_value=[("synthetic finding",0.7,"https://example.test")]
    db.execute.return_value.fetchone.return_value=(1,)
    assert synth.persist_evidence_memory(db,"mission","synthetic topic")==1
    assert any("integrity_status='supported'" in c.args[0] for c in db.execute.call_args_list)
    update=next(c.args for c in db.execute.call_args_list if c.args[0].startswith("UPDATE hive3_mission_memory"))
    assert json.loads(update[1][0])[0]["status"]=="citation_supported"

def test_analyst_preserves_report_and_does_not_invent_scenarios(monkeypatch):
    db=MagicMock()
    db.__enter__.return_value=db
    def execute(sql,params=None):
        r=MagicMock()
        if "SELECT topic" in sql: r.fetchone.return_value=("synthetic topic",)
        elif "SELECT claim,evidence" in sql: r.fetchall.return_value=[("finding","quote",f"https://example.test/{i}",.7,.7,False,"supported") for i in range(3)]
        elif "SELECT title,url" in sql: r.fetchall.return_value=[("title","https://example.test","example.test","word "*600,.8,"web_httpx")]
        else: r.fetchall.return_value=[]
        return r
    db.execute.side_effect=execute
    monkeypatch.setattr(analyst,"connect",lambda **kwargs:db)
    monkeypatch.setattr(analyst,"quarantine_irrelevant_claims",lambda mid:None)
    monkeypatch.setattr(analyst,"complete",lambda *a,**kw:json.dumps({"executive_assessment":"Synthetic limited evidence","scenarios":[]}))
    out=analyst.analyze_mission("synthetic")
    assert out["scenarios"]==[]
    assert out["evidence_metrics"]["citation_supported_claims"]==3
    sql=[c.args[0] for c in db.execute.call_args_list if "UPDATE hive_missions" in c.args[0]]
    assert all("status='insufficient'" in x and "COALESCE(NULLIF(synthesis" in x for x in sql)
