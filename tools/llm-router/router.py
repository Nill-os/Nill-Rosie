#!/usr/bin/env python3
"""LLM Router — routes requests to PC (Ollama 35B) or PS4 (GarlicLLM 9B)."""

import asyncio
import json
import time
from pathlib import Path

import httpx
import yaml
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

CONFIG_PATH = Path(__file__).parent / "config.yaml"

with open(CONFIG_PATH) as f:
    CFG = yaml.safe_load(f)

app = FastAPI(title="LLM Router")

BACKENDS = {}
STATS = {"requests": 0, "routed_pc": 0, "routed_ps4": 0, "fallbacks": 0, "started": time.time()}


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

    async def check_health(self):
        now = time.time()
        if now - self.last_check < self.health_interval:
            return
        self.last_check = now
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                if self.api_style == "ollama":
                    r = await client.get(f"{self.url}/api/tags")
                    self.healthy = r.status_code == 200
                else:
                    r = await client.get(f"{self.url}/health")
                    self.healthy = r.status_code == 200
                    if self.healthy:
                        data = r.json()
                        self.busy = data.get("busy", False)
        except Exception:
            self.healthy = False


for key, conf in CFG["backends"].items():
    BACKENDS[key] = Backend(key, conf)

LIGHT_KW = [k.lower() for k in CFG["routing"].get("light_keywords", [])]
HEAVY_KW = [k.lower() for k in CFG["routing"].get("heavy_keywords", [])]


def classify_request(body: dict, headers: dict) -> str:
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

    if heavy_score > light_score:
        return "pc"
    if light_score > heavy_score:
        return "ps4"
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

            return StreamingResponse(
                stream_gen(),
                status_code=resp.status_code,
                media_type=resp.headers.get("content-type", "text/event-stream"),
            )
        else:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10)) as client:
                resp = await client.request(method, target_url, json=req_body, headers=fwd_headers)
            backend.inflight -= 1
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
        "backends": {
            k: {"name": b.name, "healthy": b.healthy, "busy": b.busy, "inflight": b.inflight, "model": b.model}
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
    tier = classify_request(body, hdrs)

    for b in BACKENDS.values():
        await b.check_health()

    backend = pick_backend(tier)
    chosen_key = backend.key

    try:
        resp = await proxy_request(backend, request.method, f"/{path}", body, hdrs)
        STATS[f"routed_{chosen_key}"] += 1
        return resp
    except Exception:
        other_key = "ps4" if chosen_key == "pc" else "pc"
        other = BACKENDS[other_key]
        if other.healthy:
            STATS["fallbacks"] += 1
            STATS[f"routed_{other_key}"] += 1
            return await proxy_request(other, request.method, f"/{path}", body, hdrs)
        return JSONResponse({"error": "All backends unavailable"}, status_code=503)


async def health_loop():
    while True:
        for b in BACKENDS.values():
            await b.check_health()
        await asyncio.sleep(15)


@app.on_event("startup")
async def on_startup():
    asyncio.create_task(health_loop())
