import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, Mock
import pytest
from fastapi import HTTPException
from behive import discovery_api as api
from behive.engine import llm, spark_inference as spark

def fake_db(monkeypatch, rows):
    db=MagicMock()
    cur=db.__enter__.return_value.cursor.return_value.__enter__.return_value
    cur.fetchone.side_effect=rows
    monkeypatch.setattr(api, "_db", lambda: db)
    return cur

def test_recover_latest_unapplied_draft_project_scoped(monkeypatch):
    architecture={"root_question":"What can be measured?", "questions":[{"question":"What was counted?"}]}
    cur=fake_db(monkeypatch,[("hive_question_architectures",),("draft-1","Original input",architecture,datetime.now(timezone.utc))])
    out=api.latest_question_architecture("project-1")["draft"]
    assert out["id"]=="draft-1" and out["project_id"]=="project-1"
    assert out["brain_dump"]=="Original input" and out["architecture"]==architecture
    sql,parameters=cur.execute.call_args.args
    assert "project_id=%s" in sql and "status='draft'" in sql and parameters==("project-1",)
    assert all("UPDATE" not in c.args[0] and "INSERT" not in c.args[0] for c in cur.execute.call_args_list)

def test_recover_no_draft(monkeypatch):
    fake_db(monkeypatch,[("hive_question_architectures",),None])
    assert api.latest_question_architecture("project-2")=={"draft":None}

def test_architect_requests_longer_spark_timeout_and_preserves_gate(monkeypatch):
    cur=fake_db(monkeypatch,[("Project root",)])
    output={"root_question":"What is the outcome?", "questions":[{"id":"q1","question":"What is the baseline?", "kind":"descriptive"}]}
    completion=Mock(return_value=json.dumps(output))
    monkeypatch.setattr(llm,"complete",completion)
    draft=api.architect_questions("project-1",api.QuestionArchitectRequest(brain_dump="A sufficiently detailed investigation.",max_questions=12,max_depth=3))
    assert completion.call_args.kwargs["spark_timeout"]==360
    assert completion.call_args.kwargs["json_mode"] is True
    assert "primary source" in draft["architecture"]["questions"][0]["evidence_target"]
    assert draft["status"]=="draft"
    assert any("INSERT INTO hive_question_architectures" in c.args[0] for c in cur.execute.call_args_list)

def test_spark_failure_returns_503_without_draft(monkeypatch):
    cur=fake_db(monkeypatch,[("Project root",)])
    monkeypatch.setattr(llm,"complete",Mock(side_effect=spark.SparkUnavailable("offline")))
    with pytest.raises(HTTPException) as exc:
        api.architect_questions("project-1",api.QuestionArchitectRequest(brain_dump="A sufficiently detailed investigation."))
    assert exc.value.status_code==503 and "No cloud fallback" in exc.value.detail
    assert not any("INSERT" in c.args[0] for c in cur.execute.call_args_list)

def test_long_timeout_reaches_spark(monkeypatch):
    monkeypatch.setattr(spark,"cloud_authorized",lambda:False)
    request=Mock(return_value={"choices":[{"message":{"content":"ok"},"finish_reason":"stop"}]})
    monkeypatch.setattr(spark,"inference_status",lambda:{"ready":True,"mode":"spark"})
    monkeypatch.setattr(spark,"_request",request)
    assert llm.complete("test",spark_timeout=360)=="ok"
    assert request.call_args.kwargs["timeout"]==360
