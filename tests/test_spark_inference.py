"""Spark is the default even when legacy paid keys/model settings exist."""
import asyncio
import json
from unittest.mock import Mock
import pytest
from behive.engine import spark_inference as spark, llm


@pytest.fixture(autouse=True)
def spark_mode(monkeypatch):
    for var in ("BEHIVE_LLM_MODE", "BEHIVE_ALLOW_CLOUD_LLM", "BEHIVE_SPARK_URL", "BEHIVE_SPARK_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-unused")
    monkeypatch.setenv("BEHIVE_MODEL", "openai/gpt-4o-mini")


def test_defaults_ignore_paid_key(monkeypatch):
    cloud = Mock(side_effect=AssertionError("cloud called"))
    monkeypatch.setattr(llm, "_direct_call", cloud)
    calls = []
    def request(url, body=None, timeout=4):
        calls.append((url, body))
        if url.endswith("/health"): return {}
        if url.endswith("/models"): return {"data":[{"id":spark.DEFAULT_MODEL}]}
        return {"choices":[{"message":{"content":'{"verdict":"supported"}'}, "finish_reason":"stop"}]}
    monkeypatch.setattr(spark, "_request", request)
    assert llm._get_configured_model("process") == spark.DEFAULT_MODEL
    assert json.loads(llm.complete("test", json_mode=True))["verdict"] == "supported"
    payload = calls[-1][1]
    assert calls[-1][0] == spark.DEFAULT_URL + "/chat/completions"
    assert payload["model"] == spark.DEFAULT_MODEL
    assert payload["response_format"] == {"type":"json_object"}
    assert payload["chat_template_kwargs"]["enable_thinking"] is False
    assert cloud.call_count == 0


def test_offline_fails_closed(monkeypatch):
    cloud = Mock(side_effect=AssertionError("cloud called"))
    monkeypatch.setattr(llm, "_direct_call", cloud)
    monkeypatch.setattr(spark, "_request", Mock(side_effect=spark.SparkUnavailable("offline")))
    assert not spark.inference_status()["ready"]
    with pytest.raises(spark.SparkUnavailable):
        llm.complete("test")
    with pytest.raises(spark.SparkUnavailable):
        asyncio.run(llm.complete_async("test"))
    assert cloud.call_count == 0


def test_exact_model_required(monkeypatch):
    monkeypatch.setattr(spark, "_request", Mock(return_value={"data":[{"id":"wrong-model"}]}))
    assert not spark.inference_status()["ready"]


@pytest.mark.parametrize("url", ["https://api.openai.com/v1", "http://8.8.8.8/v1", "http://127.0.0.1:8001/v1?x=y"])
def test_block_non_private_or_invalid_url(monkeypatch, url):
    monkeypatch.setenv("BEHIVE_SPARK_URL", url)
    request = Mock()
    monkeypatch.setattr(spark, "_request", request)
    assert not spark.inference_status()["ready"]
    request.assert_not_called()


def test_cloud_needs_two_explicit_settings(monkeypatch):
    monkeypatch.setenv("BEHIVE_LLM_MODE","cloud")
    assert not spark.cloud_authorized()
    monkeypatch.setenv("BEHIVE_ALLOW_CLOUD_LLM","1")
    assert spark.cloud_authorized()
    monkeypatch.setenv("BEHIVE_LLM_MODE","spark")
    assert not spark.cloud_authorized()


def test_no_cloud_embeddings(monkeypatch):
    with pytest.raises(RuntimeError, match="Cloud embeddings disabled"):
        llm.embed(["test"],model="text-embedding-3-small")


def test_direct_cloud_helpers_rejected():
    for fn in (llm._call_openai, llm._call_anthropic, llm._call_bedrock, llm._direct_call):
        with pytest.raises(RuntimeError, match="explicit owner authorization"):
            fn("openai/gpt-4o-mini", "test", "", 32, 0)


def test_json_truncation_fails_closed(monkeypatch):
    monkeypatch.setattr(spark, "_request", Mock(side_effect=[
        {}, {"data":[{"id":spark.DEFAULT_MODEL}]},
        {"choices":[{"message":{"content":"{"},"finish_reason":"length"}]}
    ]))
    with pytest.raises(spark.SparkUnavailable, match="invalid"):
        llm.complete("test", json_mode=True)
