import asyncio
import os
import time

from helpers.extension import Extension

LEASE = os.environ.get("LLM_LEASE", "/host/home/.local/state/llm-lease/companion")
FRESH_S = 90


def active():
    try:
        return -FRESH_S < time.time() - os.stat(LEASE).st_mtime < FRESH_S
    except OSError:
        return False


class CompanionPause(Extension):
    async def execute(self, **kwargs):
        while active():
            await asyncio.sleep(3)
