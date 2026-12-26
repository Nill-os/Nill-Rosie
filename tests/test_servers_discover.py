import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import servers  # noqa: E402


def _container_ip(tmp_path, addresses):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, body in {"pct": 'case "$1" in list) printf "VMID Status Lock Name\\n7 running x\\n";; config) echo "hostname: notes";; esac',
                       "lxc-info": f'printf "{addresses}"', "ss": "true"}.items():
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)
    sh = servers.DISCOVER_SH.replace('PATH="$PATH:', f'PATH="{tools}:$PATH:')
    out = subprocess.run(["sh", "-s"], input=sh, capture_output=True, text=True, env={**os.environ}).stdout
    return next(x for x in out.splitlines() if x.startswith("MACHINE 7")).split()[-1]


def test_a_container_with_docker_keeps_its_real_address(tmp_path):
    assert _container_ip(tmp_path, "172.17.0.1\\n172.18.0.1\\n10.77.4.58\\nfe80::1\\n") == "10.77.4.58"


def test_a_home_network_in_the_docker_range_still_works(tmp_path):
    assert _container_ip(tmp_path, "172.20.4.8\\n") == "172.20.4.8"


def test_the_home_address_comes_before_tailscale(tmp_path):
    assert _container_ip(tmp_path, "100.64.0.1\\n172.17.0.1\\n10.77.4.56\\n") == "10.77.4.56"


def test_tailscale_comes_before_docker(tmp_path):
    assert _container_ip(tmp_path, "172.17.0.1\\n100.64.0.1\\n") == "100.64.0.1"
