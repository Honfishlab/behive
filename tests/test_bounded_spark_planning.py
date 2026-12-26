import asyncio
import json
from unittest.mock import MagicMock, AsyncMock, Mock
import pytest
from behive import server
from behive.engine import orchestrator as orch, spark_inference as spark

@pytest.mark.parametrize("scale, calls",[(10,2),(30,4)])
def test_compact_planner_respects_budget(scale,calls,monkeypatch):
    i=0
    def fake(prompt, **kwargs):
        nonlocal i
        i+=1
        assert kwargs["json_mode"] is True
        # Overproducing model cannot exceed per-batch or mission budget.
        return json.dumps({"tasks":[{"query":f"primary study {i}-{j}","method":"ddg_academic"} for j in range(25)]})
    monkeypatch.setattr(orch,"_llm_complete",fake)
    q=orch.QueenPlanner("Methylene blue and gut microbiota in mammalian models",scale=scale)
    assert q.task_type=="scientific_research"
    result=q._compact_spark_plan({})
    assert len(result)==scale and i==calls
    assert [t["id"] for t in result]==list(range(1,scale+1))
    assert len({t["query"] for t in result})==scale

def test_fallback_is_bounded_and_relevant(monkeypatch):
    monkeypatch.setattr(orch,"_llm_complete",Mock(side_effect=spark.SparkUnavailable("bad response")))
    q=orch.QueenPlanner("gut microbiota and methylene blue",scale=10)
    result=q._compact_spark_plan({})
    assert 0<len(result)<=10
    assert all("gut microbiota" in r["query"] and r["method"]=="ddg_academic" for r in result)

@pytest.mark.asyncio
async def test_start_research_passes_scale(monkeypatch):
    db=MagicMock()
    monkeypatch.setattr(server,"get_db",lambda:db)
    monkeypatch.setattr(spark,"inference_status",lambda:{"ready":True,"mode":"spark"})
    run=AsyncMock()
    monkeypatch.setattr(server,"_run_pipeline",run)
    out=await server.start_research(server.ResearchRequest(query="controlled field research",scale=30))
    await asyncio.sleep(0)
    run.assert_awaited_once_with(out["job_id"],"controlled field research",3,30)
    assert out["scale"]==30

@pytest.mark.asyncio
async def test_worker_forwarding(monkeypatch):
    semaphore=asyncio.Semaphore(1)
    monkeypatch.setattr(server,"_get_semaphore",lambda:semaphore)
    inner=AsyncMock()
    monkeypatch.setattr(server,"_run_pipeline_inner",inner)
    await server._run_pipeline("test-mission","topic",1,10)
    inner.assert_awaited_once_with("test-mission","topic",1,10)

@pytest.mark.asyncio
async def test_local_scout_does_not_fan_out(monkeypatch):
    from behive.engine.scout import SwarmScout
    scout=SwarmScout.__new__(SwarmScout)
    scout.topic="test topic"
    scout._local_mode=True
    scout._lock=asyncio.Lock()
    scout._total_saved=0
    scout._ddg_academic=AsyncMock(return_value=[])
    scout._ddg_text=AsyncMock(return_value=[])
    scout._ddg_news=AsyncMock(return_value=[])
    scout._google_rss=AsyncMock(return_value=[])
    await scout._run_task({"method":"ddg_academic","query":"specific scientific study"})
    scout._ddg_academic.assert_awaited_once_with("specific scientific study")
    scout._ddg_text.assert_not_called()
    scout._ddg_news.assert_not_called()
    scout._google_rss.assert_not_called()
