use nix::sys::prctl;
use nix::sys::signal::{Signal, kill};
use nix::unistd::{Pid, getpid, getppid};
use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::process::ExitStatus;
use std::time::Duration;
use std::{env, fs, io};
use tokio::process::{Child, Command};
use tokio::time::{Instant, sleep, timeout};

const FIRST_WAIT: Duration = Duration::from_millis(500);
const LONGEST_WAIT: Duration = Duration::from_secs(30);
const STEADY: Duration = Duration::from_secs(60);

pub fn uvicorn() -> PathBuf {
    env::var_os("ROSIE_UVICORN")
        .filter(|v| !v.is_empty())
        .map_or_else(|| PathBuf::from("uvicorn"), PathBuf::from)
}

pub fn arguments(socket: &Path) -> Vec<OsString> {
    let mut args: Vec<OsString> = ["server:app", "--uds"].map(OsString::from).to_vec();
    args.push(socket.into());
    args.extend(["--timeout-graceful-shutdown", "3", "--forwarded-allow-ips", "*"].map(OsString::from));
    args
}

pub fn next_wait(last: Duration, ran_for: Duration) -> Duration {
    if ran_for >= STEADY {
        FIRST_WAIT
    } else {
        (last * 2).clamp(FIRST_WAIT, LONGEST_WAIT)
    }
}

pub struct Supervisor {
    program: PathBuf,
    socket: PathBuf,
    child: Option<Child>,
}

impl Supervisor {
    pub fn new(program: PathBuf, socket: PathBuf) -> Self {
        Self { program, socket, child: None }
    }

    fn start(&mut self) -> io::Result<&mut Child> {
        let _ = fs::remove_file(&self.socket);
        let gateway = getpid();
        let mut command = Command::new(&self.program);
        command.args(arguments(&self.socket));
        let tie = move || {
            prctl::set_pdeathsig(Signal::SIGKILL)?;
            if getppid() == gateway {
                Ok(())
            } else {
                Err(io::ErrorKind::BrokenPipe.into())
            }
        };
        #[allow(unsafe_code, reason = "tying the child to the gateway needs a pre-exec hook")]
        unsafe {
            command.pre_exec(tie);
        }
        Ok(self.child.insert(command.spawn()?))
    }

    async fn once(&mut self) -> io::Result<ExitStatus> {
        let status = self.start()?.wait().await;
        self.child = None;
        status
    }

    pub async fn run(&mut self, restart: bool) -> i32 {
        let mut wait = Duration::ZERO;
        loop {
            let began = Instant::now();
            let ended = self.once().await;
            match &ended {
                Ok(status) => eprintln!("gateway: Python stopped ({status})"),
                Err(e) => eprintln!("gateway: Python did not start: {e}"),
            }
            if !restart {
                return ended.ok().and_then(|s| s.code()).filter(|c| *c != 0).unwrap_or(1);
            }
            wait = next_wait(wait, began.elapsed());
            eprintln!("gateway: starting Python again in {} ms", wait.as_millis());
            sleep(wait).await;
        }
    }

    pub async fn stop(&mut self, grace: Duration) {
        if let Some(child) = self.child.as_mut() {
            if let Some(pid) = child.id().and_then(|p| i32::try_from(p).ok()) {
                let _ = kill(Pid::from_raw(pid), Signal::SIGTERM);
            }
            if timeout(grace, child.wait()).await.is_err() {
                eprintln!("gateway: Python did not stop in time, ending it");
                let _ = child.kill().await;
            }
        }
        self.child = None;
        let _ = fs::remove_file(&self.socket);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn waits_grow_and_reset() {
        let quick = Duration::from_secs(1);
        let mut waits = vec![next_wait(Duration::ZERO, quick)];
        for _ in 0..8 {
            waits.push(next_wait(*waits.last().unwrap(), quick));
        }
        assert_eq!(waits[..3], [500, 1000, 2000].map(Duration::from_millis));
        assert_eq!(waits[8], LONGEST_WAIT);
        assert_eq!(next_wait(LONGEST_WAIT, STEADY), FIRST_WAIT);
        println!("PASS: restarts slow down and reset after a steady run");
    }
}
