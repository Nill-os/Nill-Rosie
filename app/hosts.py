import ipaddress
import os
import re
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "data" / "gateway_hosts.txt"
AUTHORITY = re.compile(r"(\[[A-Za-z0-9:._-]+\]|[A-Za-z0-9._-]+)(?::[0-9]*)?")


def parse(text: str) -> list[str]:
    words = (w for line in text.splitlines() for w in re.split(r"[,\s]+", line.split("#")[0]))
    return [w.rstrip(".").lower() for w in words if w.rstrip(".")]


def listed() -> list[str]:
    found = parse(os.environ.get("ROSIE_ALLOWED_HOSTS", ""))
    try:
        found += parse(FILE.read_text())
    except (OSError, UnicodeDecodeError):
        pass
    return found


def name(authority: str) -> str:
    m = AUTHORITY.fullmatch(authority.strip())
    return m.group(1).rstrip(".").lower() if m else ""


def _address(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def problem(values: list[str]) -> tuple[int, str] | None:
    # board #4490 why-release-security
    host = name(values[0]) if len(values) == 1 else ""
    if not host:
        return 400, "bad host"
    if "." not in host or _address(host) or host.endswith(".ts.net"):
        return None
    if any(host.endswith(a) and len(host) > len(a) if a.startswith(".") else host == a for a in listed()):
        return None
    return 403, "This address is not on Rosie's list. Add it to ROSIE_ALLOWED_HOSTS or data/gateway_hosts.txt."
