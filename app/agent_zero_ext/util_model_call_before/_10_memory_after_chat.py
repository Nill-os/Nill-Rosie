import asyncio
import sys
import time
from datetime import datetime, timezone

from helpers.extension import Extension

QUIET_S = 45
LONGEST_S = 600
STEP_S = 3


def from_memorizing():
    frame = sys._getframe(1)
    while frame:
        if "/_memory/extensions/python/monologue_end/" in frame.f_code.co_filename:
            return True
        frame = frame.f_back
    return False


def busy(contexts, now=None):
    now = now or datetime.now(timezone.utc)
    for context in contexts:
        if context.is_running():
            return True
        last = context.last_message
        if last.tzinfo is None:
            last = last.astimezone()
        if 0 <= (now - last).total_seconds() < QUIET_S:
            return True
    return False


class MemoryAfterChat(Extension):
    async def execute(self, **kwargs):
        if not from_memorizing():
            return
        from agent import AgentContext

        end = time.monotonic() + LONGEST_S
        while time.monotonic() < end and busy(AgentContext.all()):
            await asyncio.sleep(STEP_S)
