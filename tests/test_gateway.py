import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))
import slots  # noqa: E402  (ops is not a package)


def script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(0o755)
    return path


def crate(slot_dir):
    (slot_dir / "gateway").mkdir(parents=True, exist_ok=True)
    (slot_dir / "gateway" / "Cargo.toml").write_text("")
    return slot_dir / "gateway" / "target" / "release" / "rosie-gateway"


@pytest.fixture
def launch(tmp_path):
    a, ops = tmp_path / "A", tmp_path / "ops"
    (a / "app").mkdir(parents=True)
    (a / "app" / "server.py").write_text("")
    ops.mkdir()
    (ops / "active").write_text("A\n")
    (ops / "launch.sh").write_text((ROOT / "ops" / "launch.sh").read_text(encoding="utf-8"))
    script(a / ".venv" / "bin" / "uvicorn", 'echo "python $PWD $*"\n')

    def go(**env):
        base = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ROSIE_SLOT_A": str(a), "ROSIE_SLOT_B": str(tmp_path / "B")}
        return subprocess.run(["bash", str(ops / "launch.sh")], env={**base, **env}, capture_output=True, text=True).stdout.strip()
    go.slot, go.ops = a, ops
    return go


WORKING = '[ "$1" = "--check" ] && exit 0\necho "gateway $PWD $ROSIE_SLOT $ROSIE_UVICORN"\n'


def test_launch_uses_the_gateway_only_when_it_is_built_and_allowed(launch):
    a = launch.slot
    python = f"python {a}/app server:app --host 127.0.0.1 --port 8765 --timeout-graceful-shutdown 3"
    gateway = f"gateway {a}/app A {a}/.venv/bin/uvicorn"
    assert launch() == python
    binary = crate(a)
    assert launch() == python
    script(binary, WORKING)
    assert launch() == gateway
    assert launch(ROSIE_GATEWAY="0") == python
    assert launch(ROSIE_GATEWAY="1") == gateway
    (a / "gateway" / "Cargo.toml").unlink()
    assert launch() == python
    print("PASS: the gateway runs only when it is built, has its source and is not turned off")


def test_launch_falls_back_when_the_gateway_cannot_run(launch):
    binary = script(crate(launch.slot), "exit 2\n")
    assert launch().startswith("python ")
    binary.write_bytes(b"\x7fELFbroken")
    assert launch().startswith("python ")
    assert (launch.ops / "events.log").read_text().count("using Python alone") == 2
    binary.unlink()
    assert launch().startswith("python ")
    assert "not built, using Python alone" in (launch.ops / "events.log").read_text()
    print("PASS: a gateway that cannot run falls back to Python and leaves a note")


@pytest.fixture
def world(tmp_path, monkeypatch):
    a, b, ops = tmp_path / "A", tmp_path / "B", tmp_path / "ops"
    for d in (a, b, ops):
        d.mkdir()
    monkeypatch.setattr(slots, "SLOT", {"A": a, "B": b})
    monkeypatch.setattr(slots, "OPS", ops)
    monkeypatch.setattr(slots, "STATE", ops / "state.json")
    monkeypatch.setattr(slots, "active", lambda: "A")
    monkeypatch.setattr(slots, "head", lambda slot: "abc")
    monkeypatch.setattr(slots, "claimed", lambda slot: "")
    monkeypatch.setattr(slots, "commit", lambda message="": {"ok": True})
    monkeypatch.setattr(slots, "ensure_venv", lambda slot: {"venv": "ok"})
    monkeypatch.setattr(slots, "_stage", lambda idle, with_eval: {"ok": True})
    monkeypatch.delenv("ROSIE_GATEWAY", raising=False)
    return b


def cargo(tmp_path, monkeypatch, text):
    path = script(tmp_path / "cargo", text)
    monkeypatch.setattr(slots, "find_cargo", lambda: str(path))


BUILDS = 'echo "$@" > args; mkdir -p target/release; printf "#!/bin/sh\\n" > target/release/rosie-gateway; chmod +x target/release/rosie-gateway\n'


def test_stage_builds_the_gateway(world, tmp_path, monkeypatch):
    assert slots.stage(False) == {"ok": True}
    binary = crate(world)
    cargo(tmp_path, monkeypatch, BUILDS)
    assert slots.stage(False) == {"ok": True, "gateway": "built"}
    assert os.access(binary, os.X_OK) and slots.uses_gateway("B")
    assert (world / "gateway" / "args").read_text().split() == ["build", "--release", "--locked", "--target-dir", str(world / "gateway" / "target")]
    assert "live" in slots.ensure_gateway("A")["error"]
    print("PASS: stage builds the gateway in the idle slot, and never in the live one")


def test_a_failed_build_fails_the_stage(world, tmp_path, monkeypatch):
    binary = script(crate(world), "old\n")
    ran = []
    monkeypatch.setattr(slots, "_stage", lambda *a: ran.append(a) or {"ok": True})
    cargo(tmp_path, monkeypatch, "echo broken code >&2; exit 101\n")
    r = slots.stage(False)
    assert r["ok"] is False and "broken code" in r["error"] and not ran and not binary.exists()
    assert slots.load_state()["last_stage"]["ok"] is False
    cargo(tmp_path, monkeypatch, "exit 0\n")
    assert "no binary" in slots.stage(False)["error"]
    print("PASS: a failed build fails the stage and leaves no old gateway behind")


def test_without_rust_the_stage_goes_on_with_python(world, monkeypatch):
    binary = script(crate(world), "old\n")
    monkeypatch.setattr(slots, "find_cargo", lambda: "")
    r = slots.stage(False)
    assert r["ok"] and r["gateway"] == "skipped" and not binary.exists() and not slots.uses_gateway("B")
    print("PASS: without Rust the new version stays on Python alone and says so")


def test_smoke_checks_what_launch_would_run(world, tmp_path, monkeypatch):
    popen = []

    class P:
        stderr = type("E", (), {"read": lambda self: b""})()
        poll = lambda self: 1
        terminate = wait = kill = lambda self, *a: None

    monkeypatch.setattr(slots, "healthz", lambda port=None, timeout=3: None)
    monkeypatch.setattr(slots.time, "sleep", lambda s: None)
    monkeypatch.setattr(slots, "_build_stage", lambda idle: tmp_path / "copy")
    monkeypatch.setattr(slots.subprocess, "Popen", lambda cmd, **kw: popen.append((cmd, kw["env"])) or P())
    uvicorn = str(world / ".venv" / "bin" / "uvicorn")
    binary = script(crate(world), WORKING)
    slots.smoke("B")
    monkeypatch.setenv("ROSIE_GATEWAY", "0")
    slots.smoke("B")
    (cmd, env), (plain, _) = popen
    assert cmd == [str(binary)] and env["ROSIE_UVICORN"] == uvicorn and env["ROSIE_PORT"] == str(slots.STAGE_PORT)
    assert env["ROSIE_GATEWAY_RESTART"] == "0" and env["ROSIE_SANDBOX"] == "1"
    assert plain[0] == uvicorn
    print("PASS: the smoke check runs the same server that launch.sh would")


def test_prepare_drops_an_old_gateway(tmp_path, monkeypatch):
    a, b, ops = tmp_path / "A", tmp_path / "B", tmp_path / "ops"
    (a / "app").mkdir(parents=True)
    (a / "app" / "server.py").write_text("")
    (a / ".gitignore").write_text("gateway/target/\n.venv/\n")
    crate(a)
    for cmd in (["init", "-q", "-b", "main"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "v1"]):
        subprocess.run(["git", *cmd], cwd=a, check=True, capture_output=True)
    ops.mkdir()
    monkeypatch.setattr(slots, "SLOT", {"A": a, "B": b})
    monkeypatch.setattr(slots, "OPS", ops)
    monkeypatch.setattr(slots, "STATE", ops / "state.json")
    monkeypatch.setattr(slots, "ensure_venv", lambda slot: {"venv": "ok"})
    assert slots.prepare("one")["slot"] == "B"
    binary = script(crate(b), "old\n")
    r = slots.prepare("two")
    assert r.get("slot") == "B", r
    assert not binary.exists()
    print("PASS: prepare never leaves an older build in the new copy")
