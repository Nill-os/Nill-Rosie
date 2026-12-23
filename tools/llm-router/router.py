#!/usr/bin/env python3
"""LLM Router — routes requests to PC (Ollama 35B) or PS4 (GarlicLLM 9B).

Smart routing: keyword classification, token-count heuristic, latency tracking,
route history learning, Kev decision model tiebreaker, load-aware dispatch,
and automatic fallback.
"""

import asyncio
import collections
import json
import time
from pathlib import Path

import httpx
import yaml
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

CONFIG_PATH = Path(__file__).parent / "config.yaml"
HISTORY_PATH = Path(__file__).parent / "route_history.json"

with open(CONFIG_PATH) as f:
    CFG = yaml.safe_load(f)

app = FastAPI(title="LLM Router")

BACKENDS = {}
STATS = {"requests": 0, "routed_pc": 0, "routed_ps4": 0, "fallbacks": 0, "kev_calls": 0, "kev_decided": 0, "started": time.time()}

TOKEN_THRESHOLD = CFG.get("routing", {}).get("token_threshold", 2000)
HISTORY_MAX = 500

KEV_URL = CFG.get("routing", {}).get("kev_url", "http://127.0.0.1:8009")
KEV_ENABLED = CFG.get("routing", {}).get("kev_enabled", False)
KEV_CONFIDENCE_THRESHOLD = CFG.get("routing", {}).get("kev_confidence_threshold", 0.3)


class Backend:
    def __init__(self, key, conf):
        self.key = key
        self.name = conf["name"]
        self.url = conf["url"].rstrip("/")
        self.api_style = conf["api_style"]
        self.model = conf["model"]
        self.priority = conf["priority"]
        self.health_interval = conf.get("health_interval", 30)
        self.healthy = True
        self.busy = False
        self.last_check = 0.0
        self.inflight = 0
        self.latency_ms = collections.deque(maxlen=20)
        self.avg_latency = 0.0

    async def check_health(self):
        now = time.time()
        if now - self.last_check < self.health_interval:
            return
        self.last_check = now
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                t0 = time.time()
                if self.api_style == "ollama":
                    r = await client.get(f"{self.url}/api/tags")
                    self.healthy = r.status_code == 200
                else:
                    r = await client.get(f"{self.url}/health")
                    self.healthy = r.status_code == 200
                    if self.healthy:
                        data = r.json()
                        self.busy = data.get("busy", False)
                ping = (time.time() - t0) * 1000
                self.latency_ms.append(ping)
                self.avg_latency = sum(self.latency_ms) / len(self.latency_ms)
        except Exception:
            self.healthy = False


for key, conf in CFG["backends"].items():
    BACKENDS[key] = Backend(key, conf)

LIGHT_KW = [k.lower() for k in CFG["routing"].get("light_keywords", [])]
HEAVY_KW = [k.lower() for k in CFG["routing"].get("heavy_keywords", [])]


class RouteHistory:
    """Tracks past routing decisions and their outcomes (latency) per keyword pattern."""

    def __init__(self):
        self.records: list[dict] = []
        self.keyword_perf: dict[str, dict[str, list[float]]] = {}
        self._load()

    def _load(self):
        try:
            data = json.loads(HISTORY_PATH.read_text())
            self.records = data.get("records", [])[-HISTORY_MAX:]
            self.keyword_perf = data.get("keyword_perf", {})
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            HISTORY_PATH.write_text(json.dumps({
                "records": self.records[-HISTORY_MAX:],
                "keyword_perf": self.keyword_perf,
            }, indent=1))
        except OSError:
            pass

    def record(self, keywords: list[str], backend_key: str, latency_s: float, tokens_in: int):
        self.records.append({
            "t": int(time.time()), "backend": backend_key,
            "latency": round(latency_s, 2), "tokens": tokens_in,
        })
        for kw in keywords[:5]:
            bucket = self.keyword_perf.setdefault(kw, {})
            bucket.setdefault(backend_key, [])
            entries = bucket[backend_key]
            entries.append(round(latency_s, 2))
            if len(entries) > 30:
                bucket[backend_key] = entries[-30:]
        if len(self.records) % 10 == 0:
            self.save()

    def suggest(self, keywords: list[str]) -> str | None:
        """If history shows one backend is consistently faster for these keywords, suggest it."""
        scores: dict[str, list[float]] = {}
        for kw in keywords[:5]:
            bucket = self.keyword_perf.get(kw, {})
            for bk, times in bucket.items():
                if len(times) >= 3:
                    scores.setdefault(bk, []).append(sum(times[-5:]) / len(times[-5:]))
        if not scores:
            return None
        avgs = {bk: sum(v) / len(v) for bk, v in scores.items()}
        if len(avgs) < 2:
            return None
        best = min(avgs, key=avgs.get)
        runner_up = min(v for k, v in avgs.items() if k != best)
        if avgs[best] < runner_up * 0.7:
            return best
        return None


HISTORY = RouteHistory()


def _estimate_tokens(body: dict) -> int:
    """Rough token estimate: ~4 chars per token."""
    text = ""
    for msg in body.get("messages", []):
        text += msg.get("content", "")
    text += body.get("prompt", "")
    return len(text) // 4


def _extract_keywords(text: str) -> list[str]:
    """Extract matching keywords from text for history tracking."""
    t = text.lower()
    return [kw for kw in LIGHT_KW + HEAVY_KW if kw in t]


KEV_QUESTION = {
    "route": {
        "type": "choice",
        "instructions": (
            "Which backend should handle this LLM request? "
            "A powerful 35B model for complex tasks (debugging, code, analysis, security, multi-step reasoning) "
            "or a fast 9B model for simple tasks (summarize, translate, format, extract, draft, short answers)."
        ),
        "criteria": {
            "pc_heavy": "Complex: debugging, code writing, security review, architecture, multi-step analysis, long reasoning",
            "ps4_light": "Simple: summarize, translate, rewrite, format, extract, classify, draft, short answer, one-liner",
        },
    }
}


async def _kev_classify(text: str) -> str | None:
    if not KEV_ENABLED:
        return None
    STATS["kev_calls"] += 1
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            resp = await client.post(
                f"{KEV_URL}/v1/systemone",
                json={"state": f"User prompt: {text[:4000]}", "model": "kev-latest", "questions": KEV_QUESTION},
            )
        if resp.status_code != 200:
            return None
        data = resp.json()
        answer = data.get("answers", {}).get("route", {})
        confidence = answer.get("confidence", 0)
        if confidence < KEV_CONFIDENCE_THRESHOLD:
            return None
        choice = answer.get("choice", "")
        if choice == "pc_heavy":
            STATS["kev_decided"] += 1
            return "pc"
        if choice == "ps4_light":
            STATS["kev_decided"] += 1
            return "ps4"
    except Exception:
        pass
    return None


async def classify_request(body: dict, headers: dict) -> str:
    forced = headers.get("x-task-tier", "").lower()
    if forced in ("pc", "heavy"):
        return "pc"
    if forced in ("ps4", "light"):
        return "ps4"

    text = ""
    for msg in body.get("messages", []):
        text += " " + msg.get("content", "")
    prompt = body.get("prompt", "")
    text = (text + " " + prompt).lower()

    light_score = sum(1 for kw in LIGHT_KW if kw in text)
    heavy_score = sum(1 for kw in HEAVY_KW if kw in text)

    tokens = _estimate_tokens(body)
    if tokens > TOKEN_THRESHOLD:
        heavy_score += 2
    elif tokens < 20:
        light_score += 1

    keywords = _extract_keywords(text)
    history_pick = HISTORY.suggest(keywords)

    if heavy_score > light_score:
        return "pc"
    if light_score > heavy_score:
        return "ps4"
    if history_pick:
        return history_pick

    kev_pick = await _kev_classify(text)
    if kev_pick:
        return kev_pick
    return "auto"


def pick_backend(tier: str) -> Backend:
    pc = BACKENDS["pc"]
    ps4 = BACKENDS["ps4"]

    if tier == "pc":
        return pc if pc.healthy else ps4
    if tier == "ps4":
        return ps4 if ps4.healthy else pc

    if ps4.healthy and not ps4.busy:
        if pc.inflight > 0 and ps4.inflight == 0:
            return ps4

    if pc.healthy and ps4.healthy and pc.inflight == 0 and ps4.inflight == 0:
        if ps4.avg_latency > 0 and pc.avg_latency > 0:
            if ps4.avg_latency < pc.avg_latency * 0.6:
                return ps4

    return pc if pc.healthy else ps4


def _ollama_to_openai(body: dict) -> dict:
    """Translate Ollama /api/chat request body to OpenAI /v1/chat/completions."""
    result = {"messages": body.get("messages", []), "stream": body.get("stream", False)}
    opts = body.get("options", {})
    if "num_predict" in opts:
        result["max_tokens"] = opts["num_predict"]
    if "temperature" in opts:
        result["temperature"] = opts["temperature"]
    return result


def _openai_to_ollama(data: dict) -> dict:
    """Translate OpenAI response to Ollama /api/chat response format."""
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message", {})
    usage = data.get("usage", {})
    return {
        "model": data.get("model", ""),
        "message": {"role": msg.get("role", "assistant"), "content": msg.get("content", "")},
        "done": True,
        "prompt_eval_count": usage.get("prompt_tokens", 0),
        "eval_count": usage.get("completion_tokens", 0),
    }


async def proxy_request(backend: Backend, method: str, path: str, body: dict, headers: dict):
    is_ollama_req = not path.startswith("/v1/")
    needs_translate = is_ollama_req and backend.api_style == "openai"

    if needs_translate:
        target_url = f"{backend.url}/v1/chat/completions"
        req_body = _ollama_to_openai(body)
        req_body["model"] = backend.model
    elif backend.api_style == "ollama" and path.startswith("/v1/"):
        target_url = f"{backend.url}{path}"
        req_body = dict(body)
        req_body["model"] = backend.model
    else:
        target_url = f"{backend.url}{path}"
        req_body = dict(body)
        req_body["model"] = backend.model

    is_stream = req_body.get("stream", False)
    fwd_headers = {"Content-Type": "application/json"}

    t0 = time.time()
    backend.inflight += 1
    try:
        if is_stream:
            client = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10))
            req = client.build_request(method, target_url, json=req_body, headers=fwd_headers)
            resp = await client.send(req, stream=True)

            async def stream_gen():
                try:
                    async for chunk in resp.aiter_bytes():
                        yield chunk
                finally:
                    await resp.aclose()
                    await client.aclose()
                    backend.inflight -= 1
                    lat = time.time() - t0
                    backend.latency_ms.append(lat * 1000)
                    backend.avg_latency = sum(backend.latency_ms) / len(backend.latency_ms)

            return StreamingResponse(
                stream_gen(),
                status_code=resp.status_code,
                media_type=resp.headers.get("content-type", "text/event-stream"),
            )
        else:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10)) as client:
                resp = await client.request(method, target_url, json=req_body, headers=fwd_headers)
            backend.inflight -= 1
            lat = time.time() - t0
            backend.latency_ms.append(lat * 1000)
            backend.avg_latency = sum(backend.latency_ms) / len(backend.latency_ms)
            if needs_translate and resp.status_code == 200:
                try:
                    translated = _openai_to_ollama(resp.json())
                    return JSONResponse(content=translated, status_code=200)
                except Exception:
                    pass
            return Response(content=resp.content, status_code=resp.status_code,
                            media_type=resp.headers.get("content-type", "application/json"))
    except Exception as e:
        backend.inflight -= 1
        backend.healthy = False
        raise e


@app.get("/status")
async def status():
    for b in BACKENDS.values():
        await b.check_health()
    return {
        "uptime_s": int(time.time() - STATS["started"]),
        "requests": STATS["requests"],
        "routed": {"pc": STATS["routed_pc"], "ps4": STATS["routed_ps4"]},
        "fallbacks": STATS["fallbacks"],
        "history_records": len(HISTORY.records),
        "kev": {"enabled": KEV_ENABLED, "calls": STATS["kev_calls"], "decided": STATS["kev_decided"]},
        "backends": {
            k: {
                "name": b.name, "healthy": b.healthy, "busy": b.busy,
                "inflight": b.inflight, "model": b.model,
                "avg_latency_ms": round(b.avg_latency, 1),
            }
            for k, b in BACKENDS.items()
        },
    }


@app.get("/v1/models")
@app.get("/api/tags")
async def list_models():
    models = []
    for b in BACKENDS.values():
        await b.check_health()
        if b.healthy:
            models.append({"id": b.model, "object": "model", "owned_by": b.key, "backend": b.name})
    return {"object": "list", "data": models}


@app.get("/history")
async def get_history():
    return {
        "total_records": len(HISTORY.records),
        "recent": HISTORY.records[-20:],
        "keyword_perf": {
            kw: {bk: round(sum(t[-5:]) / len(t[-5:]), 2) for bk, t in backends.items() if t}
            for kw, backends in HISTORY.keyword_perf.items()
        },
    }


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def catch_all(path: str, request: Request):
    STATS["requests"] += 1

    body = {}
    if request.method in ("POST", "PUT"):
        try:
            body = await request.json()
        except Exception:
            body = {}

    hdrs = dict(request.headers)
    tier = await classify_request(body, hdrs)

    for b in BACKENDS.values():
        await b.check_health()

    backend = pick_backend(tier)
    chosen_key = backend.key

    text = ""
    for msg in body.get("messages", []):
        text += " " + msg.get("content", "")
    text += " " + body.get("prompt", "")
    keywords = _extract_keywords(text)
    tokens_est = _estimate_tokens(body)

    t0 = time.time()
    try:
        resp = await proxy_request(backend, request.method, f"/{path}", body, hdrs)
        STATS[f"routed_{chosen_key}"] += 1
        HISTORY.record(keywords, chosen_key, time.time() - t0, tokens_est)
        return resp
    except Exception:
        other_key = "ps4" if chosen_key == "pc" else "pc"
        other = BACKENDS[other_key]
        if other.healthy:
            STATS["fallbacks"] += 1
            STATS[f"routed_{other_key}"] += 1
            resp = await proxy_request(other, request.method, f"/{path}", body, hdrs)
            HISTORY.record(keywords, other_key, time.time() - t0, tokens_est)
            return resp
        return JSONResponse({"error": "All backends unavailable"}, status_code=503)


async def health_loop():
    while True:
        for b in BACKENDS.values():
            await b.check_health()
        await asyncio.sleep(15)


@app.on_event("startup")
async def on_startup():
    asyncio.create_task(health_loop())
