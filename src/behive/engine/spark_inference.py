"""Private Spark inference. Cloud calls require an explicit owner opt-in."""
import ipaddress
import json
import os
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request

DEFAULT_URL = "http://127.0.0.1:8001/v1"
DEFAULT_MODEL = "nvidia/Qwen3.6-35B-A3B-NVFP4"
_slots = threading.BoundedSemaphore(4)


class SparkUnavailable(RuntimeError):
    """The configured Spark is not ready; do not try a cloud model."""


def cloud_authorized():
    return (os.environ.get("BEHIVE_LLM_MODE", "spark").strip().lower() == "cloud"
            and os.environ.get("BEHIVE_ALLOW_CLOUD_LLM", "").strip() == "1")


def spark_model():
    return os.environ.get("BEHIVE_SPARK_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


def spark_url():
    url = os.environ.get("BEHIVE_SPARK_URL", DEFAULT_URL).strip().rstrip("/")
    p = urlsplit(url)
    try:
        addr = ipaddress.ip_address(p.hostname or "")
        private = addr.is_loopback or any(addr in ipaddress.ip_network(net) for net in
                   ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    except ValueError:
        private = False
    if (p.scheme not in ("http", "https") or not private or p.username or p.password
            or p.query or p.fragment or p.path != "/v1"):
        raise SparkUnavailable("Spark URL must be a private LAN IP ending in /v1.")
    return url


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(url, body=None, timeout=4):
    # Never use OS proxy settings or follow redirects to other services.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(url, data=json.dumps(body).encode() if body is not None else None,
                  headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except (HTTPError, URLError, OSError, ValueError) as exc:
        raise SparkUnavailable("Spark API unavailable or returned an invalid response.") from exc


def inference_status():
    """Readiness probe: both server health and exact model availability."""
    if cloud_authorized():
        return {"mode": "cloud", "ready": True, "model": "Explicit cloud opt-in",
                "cloud_authorized": True, "detail": "Owner enabled cloud mode; not probed."}
    model = spark_model()
    base = {"mode": "spark", "model": model, "cloud_authorized": False}
    try:
        url = spark_url()
        _request(url[:-3] + "/health")
        models = _request(url + "/models")
        if not isinstance(models, dict) or not any(
            isinstance(item, dict) and item.get("id") == model for item in models.get("data", [])
        ):
            raise SparkUnavailable("Spark is responding but the configured Qwen model is not loaded.")
        return {**base, "ready": True, "detail": "Spark model ready; cloud inference disabled."}
    except (SparkUnavailable, TypeError) as exc:
        return {**base, "ready": False, "detail": str(exc)}


def complete(prompt, system="", max_tokens=4096, temperature=0.3, json_mode=False, *, timeout=180):
    with _slots:
        status = inference_status()
        if not status["ready"] or status["mode"] != "spark":
            raise SparkUnavailable(status["detail"])
        messages = ([{"role": "system", "content": system}] if system else [])
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": spark_model(), "messages": messages, "max_tokens": max_tokens,
            "temperature": temperature, "chat_template_kwargs": {"enable_thinking": False},
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        result = _request(spark_url() + "/chat/completions", payload, timeout=timeout)
        try:
            choice = result["choices"][0]
            text = choice["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("empty output")
            if json_mode:
                if choice.get("finish_reason") == "length" or not isinstance(json.loads(text), dict):
                    raise ValueError("incomplete JSON")
            return text
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise SparkUnavailable("Spark returned incomplete or invalid inference output.") from exc
