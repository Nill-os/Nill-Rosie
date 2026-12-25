import re

import config

LOCAL_AGENT = "local"
LOCAL_TEMPLATE = "qc -i {prompt}"
WHY = "Rosie is local only: she doesn't start or contact Claude, Codex, Gemini, Groq or any other outside AI."
START = re.compile(r"(?:^|[;&|(`\n]|\b(?:nohup|exec|sudo|env|time|setsid|npx|bunx|xargs)\b(?:\s+-\S+)*|\btimeout\s+\S+|-l?c\s+['\"])\s*"
                   r"(?:\w+=\S*\s+)*(?:[\w.~$@/{}-]*/)?(claude|claude-code|codex|gemini|gemini-cli|opencode)(?=$|[\s;&|)'\"])", re.I)


def on() -> bool:
    return bool(config.load().get("local_only", True))


def refuses(command: str) -> str:
    return WHY if on() and START.search(command or "") else ""
