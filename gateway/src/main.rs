use rosie_gateway::app::{App, serve};
use rosie_gateway::config::{Config, clear_stale_sockets};
use rosie_gateway::supervisor::{Supervisor, uvicorn};
use std::io;
use std::net::Ipv4Addr;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;
use tokio::net::TcpListener;
use tokio::signal::unix::{SignalKind, signal};

const FLUSH: Duration = Duration::from_millis(200);

async fn run(config: Config) -> io::Result<u8> {
    let mut term = signal(SignalKind::terminate())?;
    let mut interrupt = signal(SignalKind::interrupt())?;
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, config.port)).await?;
    if let Some(dir) = config.socket.parent() {
        clear_stale_sockets(dir);
    }
    let mut python = Supervisor::new(uvicorn(), config.socket.clone());
    let (restart, grace) = (config.restart, config.grace);
    let front = tokio::spawn(serve(listener, Arc::new(App::new(config))));
    let ended = tokio::select! {
        code = python.run(restart) => Some(code),
        _ = term.recv() => None,
        _ = interrupt.recv() => None,
    };
    front.abort();
    python.stop(grace).await;
    tokio::time::sleep(FLUSH).await;
    Ok(ended.map_or(0, |c| u8::try_from(c).unwrap_or(1)))
}

fn main() -> ExitCode {
    let config = match Config::from_env() {
        Ok(c) => c,
        Err(e) => {
            eprintln!("gateway: {e}");
            return ExitCode::from(2);
        }
    };
    if std::env::args().nth(1).as_deref() == Some("--check") {
        return ExitCode::SUCCESS;
    }
    let ended = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .and_then(|rt| {
            let code = rt.block_on(run(config));
            rt.shutdown_background();
            code
        });
    match ended {
        Ok(code) => ExitCode::from(code),
        Err(e) => {
            eprintln!("gateway: {e}");
            ExitCode::FAILURE
        }
    }
}
