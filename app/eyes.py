import httpx

import corner_browse
import ctxsize
import ollama_url

TIMEOUT_S = 240
_sees: dict[str, bool] = {}


def sees(model: str) -> bool:
    if model not in _sees:
        try:
            r = httpx.post(ollama_url.BASE + "/api/show", json={"model": model}, timeout=15)
            if r.status_code != 200:
                return False
            _sees[model] = "vision" in (r.json().get("capabilities") or [])
        except (httpx.HTTPError, ValueError, AttributeError):
            return False
    return _sees[model]


def pick(model: str) -> tuple[str, dict]:
    if sees(model):
        return model, ctxsize.options(model)
    return corner_browse.VISION_MODEL, dict(corner_browse.VISION_OPTIONS)
