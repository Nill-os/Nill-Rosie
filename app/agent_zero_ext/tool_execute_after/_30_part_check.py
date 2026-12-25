import asyncio
import os
import re
import struct
import time

from helpers.extension import Extension

PARTS = "rosie_part_facts"
MESH = re.compile(r"(?<![\w/:.])(/(?:host/home|a0/usr/workdir)/[^\s`'\"<>|*?,;()\[\]]*?\.stl)\b", re.I)
VERTEX = re.compile(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)")
BAD_SHAPE = re.compile(r"TypeError: (?:Box|Cylinder|Cone|Sphere|Torus|Wedge|Hole)\.__init__\(\) got an unexpected keyword argument")
FRESH_S, MAX_BYTES, MAX_PARTS = 300, 30_000_000, 4


def triangles(path):
    with open(path, "rb") as f:
        b = f.read()
    n = struct.unpack("<I", b[80:84])[0] if len(b) >= 84 else 0
    if n and len(b) == 84 + 50 * n:
        return [struct.unpack_from("<9f", b, 96 + 50 * i) for i in range(n)]
    v = [tuple(map(float, m)) for m in VERTEX.findall(b.decode("ascii", "replace"))]
    return [v[i] + v[i + 1] + v[i + 2] for i in range(0, len(v) - 2, 3)]


def measure(path):
    tri = triangles(path)
    if not tri:
        return None
    six = sum(a * (e * k - h * f) - b * (d * k - g * f) + c * (d * h - g * e) for a, b, c, d, e, f, g, h, k in tri)
    size = [max(max(t[i], t[i + 3], t[i + 6]) for t in tri) - min(min(t[i], t[i + 3], t[i + 6]) for t in tri) for i in range(3)]
    return round(abs(six) / 6, 1), [round(s, 2) for s in size]


def fresh_parts(text: str) -> dict:
    out = {}
    for p in list(dict.fromkeys(MESH.findall(text)))[:MAX_PARTS]:
        try:
            st = os.stat(p)
            if time.time() - st.st_mtime < FRESH_S and st.st_size < MAX_BYTES:
                got = measure(p)
                if got:
                    out[p] = got
        except (OSError, ValueError, struct.error):
            continue
    return out


def note(parts: dict) -> str:
    lines = [f"{p}: volume {v} mm3, size {' x '.join(str(s) for s in size)} mm" for p, (v, size) in parts.items()]
    return ("\n\n[Part check] Measured from the saved file:\n" + "\n".join(lines) + "\nIf this is not what you expect, the part is wrong: fix the "
            "shape or its position and save it again. Report these measured numbers, never your own formula.") if lines else ""


class PartCheck(Extension):
    async def execute(self, response=None, tool_name="", **kwargs):
        try:
            text = getattr(response, "message", None)
            if not isinstance(text, str) or not self.agent or tool_name != "code_execution_tool":
                return
            loop = self.agent.loop_data
            args = getattr(getattr(loop, "current_tool", None), "args", None)
            code = str(args.get("code") or "") if isinstance(args, dict) else ""
            more = ""
            if BAD_SHAPE.search(text):
                more = ("\n\n[Shape check] build123d shapes take no position. Every shape starts with its middle at 0,0,0, so a hole through the "
                        "middle of a block needs no move: Box(50, 30, 8) - Cylinder(radius=2, height=8). To move a shape, write "
                        "Pos(x, y, z) * shape; x, y, z count from the middle of the block, not from a corner.")
            parts = await asyncio.to_thread(fresh_parts, f"{code}\n{text}")
            if parts:
                loop.params_persistent[PARTS] = {**loop.params_persistent.get(PARTS, {}), **parts}
                more += note(parts)
            response.message = text + more
        except Exception as e:
            print(f"part check skipped: {type(e).__name__}: {e}")
