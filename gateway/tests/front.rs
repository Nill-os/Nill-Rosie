mod common;

use bytes::Bytes;
use common::{LIMIT, ask, read_head, send};
use http_body_util::combinators::UnsyncBoxBody;
use http_body_util::{BodyExt, Channel, Full};
use hyper::body::Incoming;
use hyper::service::service_fn;
use hyper::{Request, Response};
use hyper_util::rt::TokioIo;
use rosie_gateway::app::{App, serve};
use rosie_gateway::auth::session_value;
use rosie_gateway::config::Config;
use std::convert::Infallible;
use std::net::SocketAddr;
use std::os::unix::fs::symlink;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;
use std::{fs, io};
use tempfile::TempDir;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, UnixListener};
use tokio::time::{sleep, timeout};

type Out = UnsyncBoxBody<Bytes, io::Error>;

fn plain(text: impl Into<Bytes>) -> Out {
    Full::new(text.into()).map_err(|n| match n {}).boxed_unsync()
}

static LEFT: AtomicUsize = AtomicUsize::new(0);

const POLICY: &str = "default-src 'self'; script-src 'sha256-abc='; frame-src http://127.0.0.1:8771";

struct Leaving;

impl Drop for Leaving {
    fn drop(&mut self) {
        LEFT.fetch_add(1, Ordering::SeqCst);
    }
}

async fn upstream(mut req: Request<Incoming>) -> Result<Response<Out>, Infallible> {
    let path = req.uri().path().to_string();
    if path.starts_with("/ws/") {
        let up = hyper::upgrade::on(&mut req);
        tokio::spawn(async move {
            let mut io = TokioIo::new(up.await.unwrap());
            let mut buf = [0; 64];
            while let Ok(n) = io.read(&mut buf).await {
                if n == 0 || io.write_all(&buf[..n]).await.is_err() {
                    break;
                }
            }
        });
        let accept = req.headers()["sec-websocket-key"].clone();
        return Ok(Response::builder()
            .status(101)
            .header("connection", "upgrade")
            .header("upgrade", "websocket")
            .header("sec-websocket-accept", accept)
            .body(plain(""))
            .unwrap());
    }
    Ok(match path.as_str() {
        "/api/slow" => {
            let (mut tx, body) = Channel::<Bytes, io::Error>::new(1);
            tokio::spawn(async move {
                for part in ["first", "second"] {
                    let _ = tx.send_data(part.into()).await;
                    sleep(Duration::from_secs(2)).await;
                }
            });
            Response::new(body.boxed_unsync())
        }
        "/api/first-bytes" => {
            let first = req.body_mut().frame().await.unwrap().unwrap().into_data().unwrap();
            Response::new(plain(first))
        }
        "/api/hang" => {
            let _left = Leaving;
            sleep(LIMIT).await;
            Response::new(plain("late"))
        }
        "/api/count" => {
            let mut n = 0;
            while let Some(Ok(f)) = req.body_mut().frame().await {
                n += f.into_data().map_or(0, |d| d.len());
            }
            Response::new(plain(n.to_string()))
        }
        "/api/cut" => {
            let (mut tx, body) = Channel::<Bytes, io::Error>::new(1);
            tokio::spawn(async move {
                let _ = tx.send_data("part".into()).await;
                sleep(Duration::from_millis(100)).await;
                tx.abort(io::Error::other("cut"));
            });
            Response::new(body.boxed_unsync())
        }
        "/api/zipped" => Response::builder()
            .header("content-encoding", "gzip")
            .header("cache-control", "private")
            .header("content-security-policy", "default-src 'none'")
            .body(plain("already"))
            .unwrap(),
        "/" | "/deck/index.html" => Response::builder()
            .header("content-type", "text/html; charset=utf-8")
            .header("content-security-policy", POLICY)
            .body(plain("<p>from python</p>"))
            .unwrap(),
        "/healthz" => Response::new(plain(r#"{"ok":true,"slot":"T"}"#)),
        _ => {
            let seen: Vec<String> = req.headers().iter().map(|(k, v)| format!("{k}={}", v.to_str().unwrap())).collect();
            Response::builder()
                .header("keep-alive", "timeout=5")
                .body(plain(format!("python {} {}\n{}", req.method(), req.uri(), seen.join("\n"))))
                .unwrap()
        }
    })
}

struct World {
    dir: TempDir,
    addr: SocketAddr,
}

impl World {
    async fn new(python: bool, change: impl FnOnce(&mut Config)) -> Self {
        let dir = tempfile::tempdir().unwrap();
        for d in ["static", "secrets", "data"] {
            fs::create_dir(dir.path().join(d)).unwrap();
        }
        fs::write(dir.path().join("static/index.html"), "<p>home</p>").unwrap();
        fs::write(dir.path().join("static/app.js"), "let a = 1;\n".repeat(500)).unwrap();
        fs::write(dir.path().join("secrets/session_key"), "k".repeat(40)).unwrap();
        let mut config = Config {
            root: dir.path().into(),
            port: 0,
            socket: dir.path().join("p.sock"),
            allowed_hosts: vec!["rosie.home.example".into()],
            own_token: vec!["/api/own/".into()],
            max_body: 200 * 1024 * 1024,
            hold: Duration::ZERO,
            restart: true,
            grace: Duration::from_secs(1),
        };
        change(&mut config);
        if python {
            start_upstream(UnixListener::bind(&config.socket).unwrap());
        }
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(serve(listener, Arc::new(App::new(config))));
        Self { dir, addr }
    }

    fn cookie(&self) -> String {
        format!("assistant_session={}", session_value(&self.dir.path().join("secrets")).unwrap())
    }
}

fn start_upstream(listener: UnixListener) {
    tokio::spawn(async move {
        loop {
            let (s, _) = listener.accept().await.unwrap();
            tokio::spawn(
                hyper::server::conn::http1::Builder::new()
                    .serve_connection(TokioIo::new(s), service_fn(upstream))
                    .with_upgrades(),
            );
        }
    });
}

#[tokio::test]
async fn the_cookie_decides_and_rotation_signs_out() {
    let w = World::new(true, |_| {}).await;
    let old = w.cookie();
    let call = |cookie: String| async move { ask(w.addr, "GET /api/home", &[("Cookie", &cookie)]).await };
    let yes = call(old.clone()).await;
    assert_eq!(yes.status, 200);
    assert!(yes.text().starts_with("python GET /api/home"));
    let no = call("assistant_session=wrong".into()).await;
    assert_eq!((no.status, no.text().as_str()), (401, r#"{"error":"login required"}"#));
    assert_eq!(ask(w.addr, "GET /%61pi/home", &[]).await.status, 401);
    assert_eq!(ask(w.addr, "GET /api/own/x", &[]).await.status, 200);
    assert_eq!(ask(w.addr, "POST /api/login", &[("Content-Length", "0")]).await.status, 200);
    fs::write(w.dir.path().join("secrets/session_key"), "n".repeat(40)).unwrap();
    assert_eq!(call(old).await.status, 401);
    assert_eq!(call(w.cookie()).await.status, 200);
    fs::remove_file(w.dir.path().join("secrets/session_key")).unwrap();
    assert_eq!(call("assistant_session=".into()).await.status, 401);
    println!("PASS: the cookie decides, and a new key signs every device out");
}

#[tokio::test]
async fn static_files_come_from_the_gateway_with_fresh_cache_rules() {
    let w = World::new(false, |_| {}).await;
    let plain = ask(w.addr, "GET /app.js?v=1", &[]).await;
    assert_eq!((plain.status, plain.body.len()), (200, 5500));
    assert_eq!(plain.header("content-type"), Some("text/javascript; charset=utf-8"));
    assert_eq!(plain.header("cache-control"), Some("no-store, no-cache, must-revalidate"));
    assert_eq!(plain.header("x-content-type-options"), Some("nosniff"));
    assert_eq!(plain.header("x-frame-options"), Some("SAMEORIGIN"));
    assert_eq!(plain.header("referrer-policy"), Some("same-origin"));
    let js = ask(w.addr, "GET /app.js", &[("Accept-Encoding", "gzip")]).await;
    assert_eq!(js.header("content-encoding"), Some("gzip"));
    let mut text = String::new();
    io::Read::read_to_string(&mut flate2::read::GzDecoder::new(&js.body[..]), &mut text).unwrap();
    assert_eq!(text, "let a = 1;\n".repeat(500));
    let tag = js.header("etag").unwrap();
    let again = ask(w.addr, "GET /app.js", &[("Accept-Encoding", "gzip"), ("If-None-Match", tag)]).await;
    assert_eq!((again.status, again.body.len()), (304, 0));
    let head = ask(w.addr, "HEAD /app.js", &[]).await;
    assert_eq!((head.status, head.header("content-length"), head.body.len()), (200, Some("5500"), 0));
    println!("PASS: static files are served without Python, compressed once and never stored");
}

#[tokio::test]
async fn pages_come_from_python_with_their_own_policy() {
    let w = World::new(true, |_| {}).await;
    fs::create_dir(w.dir.path().join("static/deck")).unwrap();
    fs::write(w.dir.path().join("static/deck/index.html"), "from disk").unwrap();
    for p in ["/", "/deck/index.html"] {
        let page = ask(w.addr, &format!("GET {p}"), &[("Accept", "text/html")]).await;
        assert_eq!((page.status, page.text().as_str()), (200, "<p>from python</p>"), "{p}");
        assert_eq!(page.header("content-security-policy"), Some(POLICY));
        assert_eq!(page.head.to_lowercase().matches("content-security-policy:").count(), 1);
        assert_eq!(page.header("x-frame-options"), Some("SAMEORIGIN"));
        assert_eq!(page.header("cache-control"), Some("no-store, no-cache, must-revalidate"));
    }
    println!("PASS: pages come from Python and keep the policy it sets");
}

#[tokio::test]
async fn a_browser_sees_a_starting_page_and_programs_see_json() {
    let w = World::new(false, |_| {}).await;
    let cookie = w.cookie();
    let browser = ("Accept", "text/html,application/xhtml+xml,*/*;q=0.8");
    for line in ["GET /", "HEAD /", "GET /index.html", "GET /somewhere"] {
        let page = ask(w.addr, line, &[browser]).await;
        assert_eq!((page.status, page.header("retry-after")), (503, Some("2")), "{line}");
        assert_eq!(page.header("content-type"), Some("text/html; charset=utf-8"));
        assert_eq!(page.header("content-security-policy"), Some("default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"));
        assert_eq!(page.header("cache-control"), Some("no-store, no-cache, must-revalidate"));
        let text = page.text();
        if line.starts_with("HEAD") {
            assert_eq!(text, "");
        } else {
            assert!(text.contains("Rosie is starting.") && text.contains(r#"<meta http-equiv="refresh" content="2">"#), "{text}");
            assert!(!text.contains("<script") && !text.contains("home"), "{text}");
        }
    }
    for (line, accept) in [("GET /api/home", browser.1), ("GET /ws/term/a", browser.1), ("POST /", browser.1), ("GET /", "*/*"), ("GET /", "text/html;q=0"), ("GET /healthz", "*/*")] {
        let a = ask(w.addr, line, &[("Cookie", &cookie), ("Accept", accept), ("Content-Length", "0")]).await;
        assert_eq!((a.status, a.header("retry-after")), (503, Some("2")), "{line}");
        assert_eq!(a.header("content-type"), Some("application/json"), "{line} {accept}");
        assert!(a.text().starts_with("{\"ok\":false"), "{line}");
    }
    println!("PASS: a browser sees the starting page, and programs see JSON");
}

#[tokio::test]
async fn traversal_never_leaves_static() {
    let w = World::new(true, |_| {}).await;
    symlink(w.dir.path().join("secrets"), w.dir.path().join("static/leak")).unwrap();
    for p in ["/../secrets/session_key", "/%2e%2e/secrets/session_key", "/..%2fsecrets%2fsession_key", "/x/..%2f../secrets/session_key", "/leak/session_key", "/..%5csecrets"] {
        let a = ask(w.addr, &format!("GET {p}"), &[]).await;
        assert_eq!((a.status, a.text().as_str()), (404, r#"{"detail":"Not Found"}"#), "{p}");
    }
    assert!(ask(w.addr, "GET /nothing.js", &[]).await.text().starts_with("python GET /nothing.js"));
    println!("PASS: traversal and symlinks never leave static");
}

#[tokio::test]
async fn foreign_hosts_are_refused_and_unsure_ones_pass() {
    let w = World::new(true, |_| {}).await;
    let tail = format!("pc.tail1.{}", "ts.net");
    for (host, want) in [("localhost:8765", 200), (tail.as_str(), 200), ("rosie.home.example", 200), ("my-pc:8765", 200), ("evil.example", 403), ("127.0.0.1.evil.example", 403), ("a b", 400)] {
        assert_eq!(ask(w.addr, "GET /", &[("Host", host)]).await.status, want, "{host}");
    }
    let mut s = send(w.addr, "GET / HTTP/1.1\r\n\r\n").await;
    assert!(read_head(&mut s).await.starts_with("HTTP/1.1 400"));
    println!("PASS: a rebound name is refused before anything is served");
}

#[tokio::test]
async fn foreign_origins_cannot_change_anything() {
    let w = World::new(true, |_| {}).await;
    let (cookie, own) = (w.cookie(), format!("http://{}", w.addr));
    let post = |path: &'static str, origin: String| {
        let cookie = cookie.clone();
        async move { ask(w.addr, &format!("POST {path}"), &[("Cookie", &cookie), ("Origin", &origin), ("Content-Length", "0")]).await.status }
    };
    assert_eq!(post("/api/chat", own).await, 200);
    assert_eq!(post("/api/chat", "https://evil.example".into()).await, 403);
    assert_eq!(post("/api/login", "https://evil.example".into()).await, 403);
    assert_eq!(post("/api/own/x", "chrome-extension://abc".into()).await, 200);
    assert_eq!(ask(w.addr, "POST /api/chat", &[("Cookie", &cookie), ("Content-Length", "0")]).await.status, 200);
    println!("PASS: another site's page cannot change anything");
}

#[tokio::test]
async fn websockets_are_tunnelled_only_for_our_own_page() {
    let w = World::new(true, |_| {}).await;
    let ask_up = |origin: String| format!("GET /ws/term/a HTTP/1.1\r\nHost: {}\r\nOrigin: {origin}\r\nConnection: keep-alive, Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: abc\r\n\r\n", w.addr);
    let mut s = send(w.addr, &ask_up(format!("http://{}", w.addr))).await;
    let head = read_head(&mut s).await.to_lowercase();
    assert!(head.starts_with("http/1.1 101") && head.contains("sec-websocket-accept: abc"), "{head}");
    assert!(head.contains("\r\nupgrade: websocket\r\n") && head.contains("\r\nconnection: upgrade\r\n"), "{head}");
    for word in ["hello", "again"] {
        s.write_all(word.as_bytes()).await.unwrap();
        let mut back = vec![0; word.len()];
        timeout(LIMIT, s.read_exact(&mut back)).await.unwrap().unwrap();
        assert_eq!(back, word.as_bytes());
    }
    let mut bad = send(w.addr, &ask_up("https://evil.example".into())).await;
    assert!(read_head(&mut bad).await.starts_with("HTTP/1.1 403"));
    println!("PASS: a WebSocket flows both ways, and a foreign page gets none");
}

#[tokio::test]
async fn answers_and_uploads_are_streamed() {
    let w = World::new(true, |_| {}).await;
    let cookie = w.cookie();
    let began = std::time::Instant::now();
    let mut s = send(w.addr, &format!("GET /api/slow HTTP/1.1\r\nHost: {}\r\nCookie: {cookie}\r\nConnection: close\r\n\r\n", w.addr)).await;
    read_head(&mut s).await;
    let mut buf = [0; 64];
    let n = timeout(LIMIT, s.read(&mut buf)).await.unwrap().unwrap();
    assert!(String::from_utf8_lossy(&buf[..n]).contains("first"));
    assert!(began.elapsed() < Duration::from_millis(1500), "{:?}", began.elapsed());
    let mut up = send(w.addr, &format!("POST /api/first-bytes HTTP/1.1\r\nHost: {}\r\nCookie: {cookie}\r\nContent-Length: 1000\r\n\r\nstart", w.addr)).await;
    assert!(read_head(&mut up).await.starts_with("HTTP/1.1 200"));
    println!("PASS: the first bytes pass through in both directions before the last");
}

#[tokio::test]
async fn large_uploads_pass_and_oversized_ones_stop() {
    let w = World::new(true, |_| {}).await;
    let cookie = w.cookie();
    let size = 60 * 1024 * 1024;
    let mut s = send(w.addr, &format!("POST /api/count HTTP/1.1\r\nHost: {}\r\nCookie: {cookie}\r\nContent-Length: {size}\r\nConnection: close\r\n\r\n", w.addr)).await;
    let block = vec![7; 1024 * 1024];
    for _ in 0..60 {
        s.write_all(&block).await.unwrap();
    }
    assert!(read_head(&mut s).await.starts_with("HTTP/1.1 200"));
    let mut body = String::new();
    s.read_to_string(&mut body).await.unwrap();
    assert_eq!(body, size.to_string());

    let small = World::new(true, |c| c.max_body = 1000).await;
    let cookie = small.cookie();
    let told = ask(small.addr, "POST /api/count", &[("Cookie", &cookie), ("Content-Length", "1001")]).await;
    assert_eq!(told.status, 413);
    let mut s = send(small.addr, &format!("POST /api/count HTTP/1.1\r\nHost: {}\r\nCookie: {cookie}\r\nTransfer-Encoding: chunked\r\n\r\n7d0\r\n{}\r\n0\r\n\r\n", small.addr, "x".repeat(2000))).await;
    assert!(read_head(&mut s).await.starts_with("HTTP/1.1 413"));
    println!("PASS: a 60 MB upload passes, and one over the limit stops");
}

#[tokio::test]
async fn a_stopped_python_gives_a_clear_answer_and_recovers() {
    let w = World::new(false, |c| c.hold = Duration::from_secs(3)).await;
    let cookie = w.cookie();
    let down = ask(w.addr, "GET /api/home", &[("Cookie", &cookie)]).await;
    assert_eq!(down.status, 503);
    assert_eq!(down.header("retry-after"), Some("2"));
    let socket = w.dir.path().join("p.sock");
    let late = tokio::spawn(async move {
        sleep(Duration::from_millis(700)).await;
        start_upstream(UnixListener::bind(socket).unwrap());
    });
    let health = ask(w.addr, "GET /healthz", &[]).await;
    late.await.unwrap();
    assert_eq!((health.status, health.text().as_str()), (200, r#"{"ok":true,"slot":"T"}"#));
    let gone = World::new(false, |c| c.hold = Duration::from_millis(300)).await;
    assert_eq!(ask(gone.addr, "GET /healthz", &[]).await.status, 503);
    println!("PASS: while Python is down the answer is 503, and it recovers");
}

#[tokio::test]
async fn python_hears_when_the_client_leaves() {
    let w = World::new(true, |_| {}).await;
    let s = send(w.addr, &format!("GET /api/hang HTTP/1.1\r\nHost: {}\r\nCookie: {}\r\n\r\n", w.addr, w.cookie())).await;
    sleep(Duration::from_millis(300)).await;
    assert_eq!(LEFT.load(Ordering::SeqCst), 0);
    drop(s);
    let gone = async {
        while LEFT.load(Ordering::SeqCst) == 0 {
            sleep(Duration::from_millis(20)).await;
        }
    };
    timeout(Duration::from_secs(5), gone).await.expect("Python was not told");
    println!("PASS: Python stops working when the client leaves");
}

#[tokio::test]
async fn a_broken_answer_is_not_passed_off_as_complete() {
    let w = World::new(true, |_| {}).await;
    let mut s = send(w.addr, &format!("GET /api/cut HTTP/1.1\r\nHost: {}\r\nCookie: {}\r\n\r\n", w.addr, w.cookie())).await;
    read_head(&mut s).await;
    let mut body = Vec::new();
    let _ = timeout(LIMIT, s.read_to_end(&mut body)).await.expect("the connection stayed open");
    assert!(!body.ends_with(b"0\r\n\r\n"));
    println!("PASS: a broken answer ends without the closing chunk");
}

#[tokio::test]
async fn headers_are_restated_and_not_doubled() {
    let w = World::new(true, |_| {}).await;
    let cookie = w.cookie();
    let seen = ask(w.addr, "GET /api/echo?q=a%20b", &[("Cookie", &cookie), ("X-Forwarded-For", "203.0.113.9"), ("X-Forwarded-Proto", "https"), ("Forwarded", "for=203.0.113.9"), ("Proxy-Authorization", "x")]).await;
    let text = seen.text();
    let lines: Vec<&str> = text.lines().collect();
    for want in ["python GET /api/echo?q=a%20b", "x-forwarded-proto=http"] {
        assert_eq!(lines.iter().filter(|l| **l == want).count(), 1, "{want} in {text}");
    }
    assert!(!text.contains("x-forwarded-for"), "{text}");
    let far = ask(w.addr, "GET /api/echo", &[("Host", &format!("pc.tail1.{}", "ts.net")), ("Cookie", &cookie), ("X-Forwarded-For", "203.0.113.9"), ("X-Forwarded-For", "junk, 192.0.2.7"), ("X-Forwarded-Proto", "https")]).await.text();
    let sent: Vec<&str> = far.lines().filter(|l| l.starts_with("x-forwarded-")).collect();
    assert_eq!(sent.len(), 2, "{far}");
    assert!(sent.contains(&"x-forwarded-for=192.0.2.7") && sent.contains(&"x-forwarded-proto=https"), "{far}");
    assert!(!text.contains("203.0.113.9") && !text.contains("proxy-authorization"), "{text}");
    assert!(text.contains(&format!("host={}", w.addr)));
    assert_eq!(seen.header("keep-alive"), None);
    assert_eq!(seen.header("cache-control"), None);
    let zipped = ask(w.addr, "GET /api/zipped", &[("Cookie", &cookie), ("Accept-Encoding", "gzip")]).await;
    assert_eq!(zipped.text(), "already");
    assert_eq!(zipped.header("content-security-policy"), Some("default-src 'none'"));
    assert_eq!(zipped.header("cache-control"), Some("private"));
    println!("PASS: the client address is restated and Python's own headers are kept");
}
