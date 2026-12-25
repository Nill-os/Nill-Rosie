import asyncio
import os
import re
import stat
import time

from helpers.extension import Extension

HOME = "/host/home"
RECENT_S, MAX_ENTRIES, DEPTH = 1800, 3000, 5


def named(args, output: str, home: str = HOME) -> list[str]:
    values = [str(v) for v in args.values()] if isinstance(args, dict) else [str(args or "")]
    whole = [v for v in values if v.startswith(home + "/") and "\n" not in v and len(v) < 1000]
    found = re.findall(re.escape(home) + r"/[^\s`'\"<>|*?,;:()\[\]{}\\]+", "\n".join(values) + "\n" + (output or "")[:20000])
    return list(dict.fromkeys(os.path.normpath(p.rstrip(".")) for p in whole + found))[:40]


def give(path: str, owner, since: float) -> bool:
    try:
        st = os.lstat(path)
        if st.st_uid != 0 or st.st_ctime < since or st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):
            return False
        if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
            return False
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            now = os.fstat(fd)
            if (now.st_ino, now.st_dev) != (st.st_ino, st.st_dev):
                return False
            os.fchown(fd, *owner)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def hand_over(paths: list[str], since: float, home: str = HOME) -> int:
    try:
        top = os.stat(home)
    except OSError:
        return 0
    if top.st_uid == 0:
        return 0
    owner, root, seen, done = (top.st_uid, top.st_gid), os.path.realpath(home), 0, 0
    for path in paths:
        real = os.path.realpath(os.path.dirname(path))
        if real != root and not real.startswith(root + os.sep):
            continue
        path = os.path.join(real, os.path.basename(path))
        up = real
        while up.startswith(root + os.sep):
            done += give(up, owner, since)
            up = os.path.dirname(up)
        done += give(path, owner, since)
        if os.path.islink(path) or not os.path.isdir(path) or path == root:
            continue
        base = path.count(os.sep)
        for folder, dirs, files in os.walk(path, followlinks=False):
            if folder.count(os.sep) - base >= DEPTH:
                dirs[:] = []
            for name in dirs + files:
                seen += 1
                if seen > MAX_ENTRIES:
                    return done
                done += give(os.path.join(folder, name), owner, since)
    return done


class OwnFiles(Extension):
    async def execute(self, response=None, tool_name="", **kwargs):
        try:
            tool = getattr(getattr(self.agent, "loop_data", None), "current_tool", None)
            paths = named(getattr(tool, "args", None), str(getattr(response, "message", "") or ""))
            if paths:
                await asyncio.to_thread(hand_over, paths, time.time() - RECENT_S)
        except Exception as e:
            print(f"owner hook: {type(e).__name__}: {e}")
