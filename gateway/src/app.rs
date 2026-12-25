use crate::config::Config;
use crate::files::Files;
use crate::guard::{HostVerdict, Noted, changes_state, host_name, judge, loopback, origin_ok, request_host};
use crate::proxy::{Route, forward, wants_websocket};
use crate::reply::{Body, accepts, finish, json};
use crate::auth;
use hyper::body::Incoming;
use hyper::header::ACCEPT;
use hyper::service::service_fn;
use hyper::{Method, Request, Response, StatusCode};
use hyper_util::rt::{TokioIo, TokioTimer};
use percent_encoding::percent_decode_str;
use std::convert::Infallible;
use std::net::IpAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tokio::net::TcpListener;
use tokio::time::sleep;

pub struct App {
    config: Config,
    secrets: PathBuf,
    files: Arc<Files>,
    noted: Noted,
}

fn refuse(text: &'static str) -> Response<Body> {
    json(StatusCode::FORBIDDEN, text)
}

impl App {
    pub fn new(config: Config) -> Self {
        Self {
            secrets: config.root.join("secrets"),
            files: Arc::new(Files::new(&config.root)),
            noted: Noted::default(),
            config,
        }
    }

    fn check(&self, req: &Request<Incoming>, path: &str) -> Result<String, Response<Body>> {
        let foreign = || refuse(r#"{"error":"This address is not on Rosie's list. Add it to ROSIE_ALLOWED_HOSTS or data/gateway_hosts.txt."}"#);
        let Some(host) = request_host(req.headers(), req.uri()) else {
            return Err(json(StatusCode::BAD_REQUEST, r#"{"error":"bad host"}"#));
        };
        let Some(name) = host_name(&host) else {
            return Err(json(StatusCode::BAD_REQUEST, r#"{"error":"bad host"}"#));
        };
        match judge(&name, &self.config.allowed_hosts) {
            HostVerdict::Known => {}
            HostVerdict::Unsure => {
                if self.noted.first_time(&name) {
                    eprintln!("gateway: allowed an unlisted host {name:?}");
                }
            }
            HostVerdict::Foreign => {
                if self.noted.first_time(&name) {
                    eprintln!("gateway: refused a foreign host {name:?}");
                }
                return Err(foreign());
            }
        }
        let websocket = wants_websocket(req.headers());
        if (websocket || changes_state(req.method()))
            && !origin_ok(req.headers(), &host, path, &self.config.own_token, websocket)
        {
            return Err(refuse(r#"{"error":"Request origin not allowed."}"#));
        }
        Ok(name)
    }

    async fn route(&self, req: Request<Incoming>, path: &str, peer: IpAddr) -> Response<Body> {
        let name = match self.check(&req, path) {
            Ok(n) => n,
            Err(r) => return r,
        };
        if auth::needs_login(path, &self.config.own_token) && !auth::logged_in(req.headers(), &self.secrets) {
            return json(StatusCode::UNAUTHORIZED, r#"{"error":"login required"}"#);
        }
        let reads = matches!(*req.method(), Method::GET | Method::HEAD) && !wants_websocket(req.headers());
        let program = ["/api", "/ws"].iter().any(|p| path.strip_prefix(p).is_some_and(|r| r.is_empty() || r.starts_with('/')));
        let page = reads && !program && accepts(req.headers(), ACCEPT, "text/html");
        if reads {
            let (files, wanted, headers) = (self.files.clone(), path.to_string(), req.headers().clone());
            if let Ok(Some(r)) = tokio::task::spawn_blocking(move || files.answer(&wanted, &headers)).await {
                return r;
            }
        }
        let route = Route {
            socket: &self.config.socket,
            max_body: self.config.max_body,
            hold: if path == "/healthz" { self.config.hold } else { Duration::ZERO },
            peer,
            local: loopback(&name),
            page,
        };
        forward(req, route).await
    }

    pub async fn handle(&self, req: Request<Incoming>, peer: IpAddr) -> Response<Body> {
        let path = percent_decode_str(req.uri().path()).decode_utf8_lossy().into_owned();
        let mut res = self.route(req, &path, peer).await;
        finish(res.headers_mut(), path.starts_with("/api/"));
        res
    }
}

pub async fn serve(listener: TcpListener, app: Arc<App>) {
    loop {
        let (stream, peer) = match listener.accept().await {
            Ok(x) => x,
            Err(e) => {
                eprintln!("gateway: accept failed: {e}");
                sleep(Duration::from_millis(100)).await;
                continue;
            }
        };
        let _ = stream.set_nodelay(true);
        let app = app.clone();
        tokio::spawn(async move {
            let service = service_fn(move |req| {
                let app = app.clone();
                async move { Ok::<_, Infallible>(app.handle(req, peer.ip()).await) }
            });
            let _ = hyper::server::conn::http1::Builder::new()
                .timer(TokioTimer::new())
                .serve_connection(TokioIo::new(stream), service)
                .with_upgrades()
                .await;
        });
    }
}
