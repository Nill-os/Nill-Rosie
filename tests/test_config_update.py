import os
import subprocess
import sys
import threading
from pathlib import Path

import config

APP = Path(__file__).resolve().parent.parent / "app"


def add(key, n):
    for i in range(n):
        config.update(lambda cfg, k=f"{key}{i}": cfg.setdefault("seen", {}).update({k: 1}))


def test_updates_from_many_threads_are_all_kept():
    threads = [threading.Thread(target=add, args=(f"t{t}-", 20)) for t in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(config.load()["seen"]) == 100


def test_updates_from_many_processes_are_all_kept():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; import config; config.PATH = Path(sys.argv[2]); "
            "[config.update(lambda c, i=i: c.setdefault('seen', {}).update({sys.argv[3] + str(i): 1})) for i in range(30)]")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    procs = [subprocess.Popen([sys.executable, "-c", code, str(APP), str(config.PATH), f"p{p}-"], env=env) for p in range(4)]
    assert [p.wait(timeout=120) for p in procs] == [0, 0, 0, 0]
    assert len(config.load()["seen"]) == 120


def test_update_keeps_nothing_when_the_change_fails():
    config.update(lambda cfg: cfg.update(owner_name="Kept"))

    def change(cfg):
        cfg["owner_name"] = "Lost"
        raise ValueError("no")

    try:
        config.update(change)
    except ValueError:
        pass
    assert config.load()["owner_name"] == "Kept"


def test_two_places_saving_settings_at_once_lose_nothing():
    import corner
    import mailorganize
    import security_watch
    errors = []

    def run(fn):
        try:
            for _ in range(25):
                fn()
        except Exception as e:
            errors.append(e)

    def check():
        config.update(lambda c: c.update(counter=c.get("counter", 0) + 1))

    jobs = [check, check, lambda: security_watch.set_server("", ""), lambda: corner.set_nonstop(False), check]
    threads = [threading.Thread(target=run, args=(f,)) for f in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert config.load()["counter"] == 75
