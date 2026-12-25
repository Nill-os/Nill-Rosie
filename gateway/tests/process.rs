mod common;

use common::ask;
use nix::sys::signal::{Signal, kill};
use nix::unistd::Pid;
use std::net::{SocketAddr, TcpListener};
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};
use std::{fs, thread};
use tempfile::TempDir;

const FAKE: &str = r#"#!/usr/bin/env python3
import os, signal, socket, sys, time
root = os.path.dirname(os.getcwd())
open(root + "/pids", "a").write(f"{os.getpid()}\n")
open(root + "/args", "w").write("\n".join([os.getcwd(), os.environ.get("ROSIE_SLOT", "")] + sys.argv[1:]))
if os.path.exists(root + "/crash"):
    sys.exit(7)
def stop(*_):
    if os.path.exists(root + "/stubborn"):
        return
    open(root + "/stopped", "w").write("yes")
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
s = socket.socket(socket.AF_UNIX)
s.bind(sys.argv[sys.argv.index("--uds") + 1])
s.listen()
while True:
    c, _ = s.accept()
    c.recv(65536)
    c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{\"ok\":true}")
    c.close()
"#;

struct World {
    dir: TempDir,
    addr: SocketAddr,
    gateway: Child,
}

impl World {
    fn new(files: &[&str], env: &[(&str, &str)]) -> Self {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        for d in ["app", "static", "run"] {
            fs::create_dir(root.join(d)).unwrap();
        }
        fs::write(root.join("app/server.py"), "").unwrap();
        fs::write(root.join("static/index.html"), "home").unwrap();
        for f in files {
            fs::write(root.join(f), "").unwrap();
        }
        let fake = root.join("uvicorn");
        fs::write(&fake, FAKE).unwrap();
        fs::set_permissions(&fake, fs::Permissions::from_mode(0o755)).unwrap();
        let addr = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap();
        let mut command = Command::new(env!("CARGO_BIN_EXE_rosie-gateway"));
        for (name, value) in [("ROSIE_GATEWAY_GRACE_MS", "1000")].iter().chain(env) {
            command.env(name, value);
        }
        let gateway = command
            .current_dir(root.join("app"))
            .env("ROSIE_PORT", addr.port().to_string())
            .env("ROSIE_UVICORN", &fake)
            .env("ROSIE_SLOT", "T")
            .env("XDG_RUNTIME_DIR", root.join("run"))
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        Self { dir, addr, gateway }
    }

    fn pids(&self) -> Vec<i32> {
        fs::read_to_string(self.dir.path().join("pids"))
            .unwrap_or_default()
            .lines()
            .filter_map(|l| l.parse().ok())
            .collect()
    }

    fn signal(&self, s: Signal) {
        kill(Pid::from_raw(self.gateway.id() as i32), s).unwrap();
    }

    fn sockets(&self) -> usize {
        fs::read_dir(self.dir.path().join("run/rosie-gateway")).unwrap().count()
    }
}

impl Drop for World {
    fn drop(&mut self) {
        let _ = self.gateway.kill();
        let _ = self.gateway.wait();
    }
}

fn running(pid: i32) -> bool {
    fs::read_to_string(format!("/proc/{pid}/stat")).is_ok_and(|s| !s.rsplit(") ").next().unwrap().starts_with('Z'))
}

fn until(what: &str, mut ready: impl FnMut() -> bool) {
    let end = Instant::now() + Duration::from_secs(20);
    while !ready() {
        assert!(Instant::now() < end, "waited too long for {what}");
        thread::sleep(Duration::from_millis(30));
    }
}

async fn healthy(w: &World) {
    until("the port", || std::net::TcpStream::connect(w.addr).is_ok());
    assert_eq!(ask(w.addr, "GET /healthz", &[]).await.status, 200);
}

fn mode(path: &Path) -> u32 {
    fs::metadata(path).unwrap().permissions().mode() & 0o777
}

#[tokio::test]
async fn python_starts_as_before_and_comes_back_after_a_crash() {
    let w = World::new(&[], &[]);
    healthy(&w).await;
    let root = w.dir.path().canonicalize().unwrap();
    let args = fs::read_to_string(root.join("args")).unwrap();
    let args: Vec<&str> = args.lines().collect();
    assert_eq!(args[..4], [root.join("app").to_str().unwrap(), "T", "server:app", "--uds"]);
    assert_eq!(args[5..], ["--timeout-graceful-shutdown", "3", "--forwarded-allow-ips", "*"]);
    assert_eq!(mode(&root.join("run/rosie-gateway")), 0o700);
    let first = w.pids()[0];
    kill(Pid::from_raw(first), Signal::SIGKILL).unwrap();
    until("a second Python", || w.pids().len() == 2);
    healthy(&w).await;
    assert!(!running(first) && running(w.pids()[1]));
    println!("PASS: Python starts with the same settings and comes back after a crash");
}

#[tokio::test]
async fn sigterm_and_sigint_stop_python_cleanly() {
    for s in [Signal::SIGTERM, Signal::SIGINT] {
        let mut w = World::new(&[], &[]);
        healthy(&w).await;
        w.signal(s);
        assert!(w.gateway.wait().unwrap().success());
        assert!(w.dir.path().join("stopped").exists());
        assert!(!running(w.pids()[0]));
        assert_eq!(w.sockets(), 0);
    }
    println!("PASS: both stop signals end Python cleanly and leave no socket");
}

#[tokio::test]
async fn a_stubborn_python_is_ended() {
    let mut w = World::new(&["stubborn"], &[]);
    healthy(&w).await;
    w.signal(Signal::SIGTERM);
    w.gateway.wait().unwrap();
    assert!(!running(w.pids()[0]));
    println!("PASS: a Python that ignores the stop signal is ended");
}

#[tokio::test]
async fn a_killed_gateway_leaves_no_orphan() {
    let mut w = World::new(&["stubborn"], &[]);
    healthy(&w).await;
    w.signal(Signal::SIGKILL);
    w.gateway.wait().unwrap();
    until("Python to end", || !running(w.pids()[0]));
    println!("PASS: killing the gateway leaves no orphan");
}

#[tokio::test]
async fn a_crash_loop_slows_down_and_the_page_stays_up() {
    let w = World::new(&["crash"], &[("ROSIE_GATEWAY_HOLD_MS", "0")]);
    until("two starts", || w.pids().len() >= 2);
    let down = ask(w.addr, "GET /healthz", &[]).await;
    assert_eq!((down.status, down.header("retry-after")), (503, Some("2")));
    assert!(ask(w.addr, "GET /", &[("Accept", "text/html")]).await.text().contains("Rosie is starting."));
    thread::sleep(Duration::from_secs(2));
    assert!(w.pids().len() <= 4, "{:?}", w.pids());
    println!("PASS: a crash loop slows down, and the port stays findable");
}

#[test]
fn stage_mode_ends_with_python() {
    let mut w = World::new(&["crash"], &[("ROSIE_GATEWAY_RESTART", "0")]);
    assert_eq!(w.gateway.wait().unwrap().code(), Some(7));
    assert_eq!(w.pids().len(), 1);
    println!("PASS: in stage mode the gateway ends when Python does");
}
