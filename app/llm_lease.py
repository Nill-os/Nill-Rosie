import os
import time
from pathlib import Path

FRESH_S = 90
DEFAULT = "~/.local/state/llm-lease/companion"
REASON = "Paused while the companion app is in use."


def path() -> Path:
    return Path(os.environ.get("ROSIE_LLM_LEASE") or DEFAULT).expanduser()


def active() -> bool:
    try:
        age = time.time() - path().stat().st_mtime
    except OSError:
        return False
    return -FRESH_S < age < FRESH_S


def wait(limit_s: float, poll: float = 5.0, stop=None) -> bool:
    end = time.monotonic() + max(0.0, limit_s)
    while active():
        left = end - time.monotonic()
        if left <= 0 or (stop is not None and stop()):
            return False
        time.sleep(min(poll, left))
    return True
