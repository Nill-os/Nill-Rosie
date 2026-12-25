use crate::reply::{Body, BoxError, json, not_ready};
use http_body_util::{BodyExt, Limited};
use hyper::body::{Body as _, Incoming};
use hyper::client::conn::http1;
use hyper::header::{
    CONNECTION, EXPECT, FORWARDED, HeaderName, HeaderValue, PROXY_AUTHENTICATE,
    PROXY_AUTHORIZATION, TE, TRAILER, TRANSFER_ENCODING, UPGRADE,
};
use hyper::{HeaderMap, Request, Response, StatusCode, Uri, Version};
use hyper_util::rt::TokioIo;
use std::io;
use std::net::IpAddr;
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;
use tokio::net::UnixStream;
use tokio::time::{Instant, sleep};

const KEEP_ALIVE: HeaderName = HeaderName::from_static("keep-alive");
const PROXY_CONNECTION: HeaderName = HeaderName::from_static("proxy-connection");
const FORWARDED_FOR: HeaderName = HeaderName::from_static("x-forwarded-for");
const FORWARDED_PROTO: HeaderName = HeaderName::from_static("x-forwarded-proto");
const REAL_IP: HeaderName = HeaderName::from_static("x-real-ip");

pub struct Route<'a> {
    pub socket: &'a Path,
    pub max_body: u64,
    pub hold: Duration,
    pub peer: IpAddr,
    pub local: bool,
    pub page: bool,
}

fn drop_hop_by_hop(headers: &mut HeaderMap) {
    let named: Vec<HeaderName> = headers
        .get_all(CONNECTION)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .filter_map(|n| n.trim().parse().ok())
        .collect();
    let fixed = [CONNECTION, KEEP_ALIVE, PROXY_AUTHENTICATE, PROXY_AUTHORIZATION, PROXY_CONNECTION, TE, TRAILER, TRANSFER_ENCODING, UPGRADE];
    for name in named.iter().chain(fixed.iter()) {
        headers.remove(name);
    }
}

fn has_token(headers: &HeaderMap, name: HeaderName, token: &str) -> bool {
    headers
        .get_all(name)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .any(|t| t.trim().eq_ignore_ascii_case(token))
}

pub fn wants_websocket(headers: &HeaderMap) -> bool {
    has_token(headers, CONNECTION, "upgrade") && has_token(headers, UPGRADE, "websocket")
}

fn claimed(headers: &HeaderMap) -> Option<IpAddr> {
    let last = headers.get_all(FORWARDED_FOR).iter().next_back()?.to_str().ok()?;
    last.rsplit(',').next()?.trim().parse().ok()
}

fn restate_client(headers: &mut HeaderMap, peer: IpAddr, local: bool) {
    let secure = !local && headers.get(FORWARDED_PROTO).is_some_and(|v| v == "https");
    let client = claimed(headers).filter(|_| peer.is_loopback()).unwrap_or(peer);
    for name in [FORWARDED, FORWARDED_FOR, FORWARDED_PROTO, REAL_IP] {
        headers.remove(name);
    }
    if let (false, Ok(v)) = (local, HeaderValue::from_str(&client.to_string())) {
        headers.insert(FORWARDED_FOR, v);
    }
    headers.insert(FORWARDED_PROTO, HeaderValue::from_static(if secure { "https" } else { "http" }));
}

fn join_upgrade(headers: &mut HeaderMap) {
    headers.insert(CONNECTION, HeaderValue::from_static("Upgrade"));
    headers.insert(UPGRADE, HeaderValue::from_static("websocket"));
}

fn down(e: &io::Error) -> bool {
    matches!(e.kind(), io::ErrorKind::NotFound | io::ErrorKind::ConnectionRefused)
}

async fn connect(socket: &Path, hold: Duration) -> io::Result<UnixStream> {
    let end = Instant::now() + hold;
    loop {
        match UnixStream::connect(socket).await {
            Err(e) if down(&e) && Instant::now() < end => sleep(Duration::from_millis(100)).await,
            other => return other,
        }
    }
}

fn broken() -> Response<Body> {
    json(StatusCode::BAD_GATEWAY, r#"{"ok":false,"error":"Rosie stopped before she finished answering."}"#)
}

fn too_large() -> Response<Body> {
    json(StatusCode::PAYLOAD_TOO_LARGE, r#"{"error":"That upload is too big."}"#)
}

pub async fn forward(mut req: Request<Incoming>, route: Route<'_>) -> Response<Body> {
    if req.body().size_hint().lower() > route.max_body {
        return too_large();
    }
    let stream = match connect(route.socket, route.hold).await {
        Ok(s) => s,
        Err(e) if down(&e) => return not_ready(route.page),
        Err(e) => {
            eprintln!("gateway: could not reach Python: {e}");
            return broken();
        }
    };
    let websocket = wants_websocket(req.headers());
    let browser = websocket.then(|| hyper::upgrade::on(&mut req));
    let (mut head, body) = req.into_parts();
    drop_hop_by_hop(&mut head.headers);
    head.headers.remove(EXPECT);
    restate_client(&mut head.headers, route.peer, route.local);
    if websocket {
        join_upgrade(&mut head.headers);
    }
    let target = head.uri.path_and_query().map_or("/", |p| p.as_str());
    let Ok(uri) = target.parse::<Uri>() else {
        return json(StatusCode::BAD_REQUEST, r#"{"error":"bad address"}"#);
    };
    head.uri = uri;
    head.version = Version::HTTP_11;
    let over = Arc::new(AtomicBool::new(false));
    let flag = over.clone();
    let limit = usize::try_from(route.max_body).unwrap_or(usize::MAX);
    let body: Body = Limited::new(body, limit)
        .map_err(move |e: BoxError| {
            if e.is::<http_body_util::LengthLimitError>() {
                flag.store(true, Ordering::Relaxed);
            }
            e
        })
        .boxed_unsync();
    let Ok((mut sender, conn)) = http1::handshake(TokioIo::new(stream)).await else {
        return broken();
    };
    tokio::spawn(conn.with_upgrades());
    let mut res = match sender.send_request(Request::from_parts(head, body)).await {
        Ok(r) => r,
        Err(_) if over.load(Ordering::Relaxed) => return too_large(),
        Err(e) => {
            eprintln!("gateway: Python did not answer: {e}");
            return broken();
        }
    };
    let switching = res.status() == StatusCode::SWITCHING_PROTOCOLS;
    if let (true, Some(browser)) = (switching, browser) {
        let python = hyper::upgrade::on(&mut res);
        tokio::spawn(async move {
            if let (Ok(a), Ok(b)) = tokio::join!(browser, python) {
                let _ = tokio::io::copy_bidirectional(&mut TokioIo::new(a), &mut TokioIo::new(b)).await;
            }
        });
    } else if switching {
        return broken();
    }
    let (mut head, body) = res.into_parts();
    drop_hop_by_hop(&mut head.headers);
    if switching {
        join_upgrade(&mut head.headers);
    }
    head.version = Version::HTTP_11;
    Response::from_parts(head, body.map_err(|e| Box::new(e) as BoxError).boxed_unsync())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hop_by_hop_headers_are_dropped() {
        let mut h = HeaderMap::new();
        for (k, v) in [("connection", "close, X-Secret-Hop"), ("x-secret-hop", "1"), ("keep-alive", "5"), ("te", "trailers"), ("upgrade", "h2c"), ("accept", "*/*")] {
            h.insert(k, HeaderValue::from_static(v));
        }
        drop_hop_by_hop(&mut h);
        assert_eq!(h.len(), 1);
        assert!(h.contains_key("accept"));
        println!("PASS: hop-by-hop headers are dropped, named ones too");
    }

    fn restated(peer: &str, local: bool, claims: &[&'static str]) -> HeaderMap {
        let mut h = HeaderMap::new();
        for c in claims {
            h.append("x-forwarded-for", HeaderValue::from_static(c));
        }
        h.insert("x-forwarded-proto", HeaderValue::from_static("https"));
        h.insert("forwarded", HeaderValue::from_static("for=203.0.113.9"));
        h.insert("x-real-ip", HeaderValue::from_static("203.0.113.9"));
        restate_client(&mut h, peer.parse().unwrap(), local);
        assert!(!h.contains_key("forwarded") && !h.contains_key("x-real-ip"));
        h
    }

    #[test]
    fn a_tailnet_device_keeps_the_address_the_proxy_added() {
        for (peer, claims, want) in [
            ("127.0.0.1", vec!["192.0.2.7"], "192.0.2.7"),
            ("127.0.0.1", vec!["junk, 192.0.2.7"], "192.0.2.7"),
            ("127.0.0.1", vec!["203.0.113.9,192.0.2.7 "], "192.0.2.7"),
            ("127.0.0.1", vec!["203.0.113.9", "198.51.100.4, 192.0.2.7"], "192.0.2.7"),
            ("127.0.0.1", vec!["2001:db8::7"], "2001:db8::7"),
            ("::1", vec!["192.0.2.7"], "192.0.2.7"),
            ("127.0.0.1", vec!["192.0.2.7, junk"], "127.0.0.1"),
            ("127.0.0.1", vec!["192.0.2.7", "junk"], "127.0.0.1"),
            ("127.0.0.1", vec!["192.0.2.7:5000"], "127.0.0.1"),
            ("127.0.0.1", vec!["192.0.2.7,"], "127.0.0.1"),
            ("127.0.0.1", vec![""], "127.0.0.1"),
            ("127.0.0.1", vec![], "127.0.0.1"),
            ("::1", vec![], "::1"),
            ("192.0.2.5", vec!["192.0.2.7"], "192.0.2.5"),
        ] {
            let h = restated(peer, false, &claims);
            let sent: Vec<_> = h.get_all("x-forwarded-for").iter().collect();
            assert_eq!(sent, [want], "{peer} {claims:?}");
            assert_eq!(h["x-forwarded-proto"], "https");
        }
        println!("PASS: only the last address, from a loopback proxy, is believed");
    }

    #[test]
    fn a_loopback_host_sends_no_forwarded_address() {
        for peer in ["127.0.0.1", "::1", "192.0.2.5"] {
            for claims in [vec![], vec!["192.0.2.7"], vec!["junk", "192.0.2.7"]] {
                let h = restated(peer, true, &claims);
                assert!(!h.contains_key("x-forwarded-for"), "{peer} {claims:?}");
                assert_eq!(h["x-forwarded-proto"], "http");
            }
        }
        println!("PASS: a loopback host never carries a forwarded address");
    }
}
