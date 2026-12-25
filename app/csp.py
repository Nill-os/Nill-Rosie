import base64
import hashlib
import re
from pathlib import Path

import a0_proxy

INDEX = Path(__file__).parent.parent / "static" / "index.html"
INLINE = re.compile(r"<script>(.*?)</script>", re.S)
HOST = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(:\d{1,5})?")


def script_hashes(path: Path = INDEX) -> list[str]:
    found = INLINE.findall(path.read_bytes().decode("utf-8"))
    return ["'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in found]


def policy(scheme: str, host: str) -> str:
    socket, agent = "", ""
    m = HOST.fullmatch(host)
    if m:
        socket = f" {'wss' if scheme == 'https' else 'ws'}://{host}"
        agent = f" {scheme}://{m.group(1)}:{a0_proxy.port()}"
    return "; ".join([
        "default-src 'self'",
        " ".join(["script-src 'self'", *script_hashes()]),
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self'" + socket + agent,
        "frame-src 'self'" + agent,
        "manifest-src 'self'",
        "worker-src 'none'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'self'",
    ])
