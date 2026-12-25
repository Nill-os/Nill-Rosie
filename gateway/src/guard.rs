use hyper::header::{HOST, HeaderName, ORIGIN};
use hyper::{HeaderMap, Method, Uri};
use std::collections::HashSet;
use std::net::IpAddr;
use std::sync::Mutex;

const FETCH_SITE: HeaderName = HeaderName::from_static("sec-fetch-site");
const FORWARDED_HOST: HeaderName = HeaderName::from_static("x-forwarded-host");
const EXTENSIONS: [&str; 2] = ["chrome-extension://", "moz-extension://"];
const MAX_NOTED: usize = 64;

#[derive(Debug, PartialEq)]
pub enum HostVerdict {
    Known,
    Unsure,
    Foreign,
}

#[derive(Default)]
pub struct Noted(Mutex<HashSet<String>>);

impl Noted {
    pub fn first_time(&self, host: &str) -> bool {
        let mut seen = self.0.lock().unwrap_or_else(|e| e.into_inner());
        seen.len() < MAX_NOTED && seen.insert(host.to_string())
    }
}

fn split_port(authority: &str) -> Option<(&str, &str)> {
    let (host, port) = if authority.starts_with('[') {
        let end = authority.find(']')?;
        let rest = &authority[end + 1..];
        let port = match rest {
            "" => "",
            _ => rest.strip_prefix(':')?,
        };
        (&authority[..=end], port)
    } else {
        authority.split_once(':').unwrap_or((authority, ""))
    };
    let fine = |b: u8| b.is_ascii_alphanumeric() || b"-._[]:".contains(&b);
    let valid = !host.is_empty() && host.bytes().all(fine) && port.bytes().all(|b| b.is_ascii_digit());
    valid.then_some((host, port))
}

pub fn host_name(authority: &str) -> Option<String> {
    let (host, _) = split_port(authority.trim())?;
    let name = host.trim_end_matches('.').to_ascii_lowercase();
    (!name.is_empty()).then_some(name)
}

fn address(name: &str) -> Option<IpAddr> {
    name.trim_start_matches('[').trim_end_matches(']').parse().ok()
}

pub fn loopback(name: &str) -> bool {
    name == "localhost" || address(name).is_some_and(|ip| ip.is_loopback())
}

fn tailnet(name: &str) -> bool {
    name.strip_suffix("ts.net").is_some_and(|rest| rest.len() > 1 && rest.ends_with('.'))
}

pub fn judge(name: &str, allowed: &[String]) -> HostVerdict {
    let listed = allowed.iter().any(|a| match a.strip_prefix('.') {
        Some(_) => name.len() > a.len() && name.ends_with(a.as_str()),
        None => name == a,
    });
    if loopback(name) || tailnet(name) || listed {
        HostVerdict::Known
    } else if address(name).is_some() || !name.contains('.') {
        HostVerdict::Unsure
    } else {
        HostVerdict::Foreign
    }
}

pub fn request_host(headers: &HeaderMap, uri: &Uri) -> Option<String> {
    let mut all = headers.get_all(HOST).iter();
    let host = all.next()?.to_str().ok()?.trim().to_string();
    if all.next().is_some() {
        return None;
    }
    if let Some(a) = uri.authority()
        && !a.as_str().eq_ignore_ascii_case(&host)
    {
        return None;
    }
    Some(host)
}

fn same_place(origin: &str, host: &str) -> bool {
    let Some((scheme, rest)) = origin.split_once("://") else {
        return false;
    };
    let default = match scheme {
        "http" => "80",
        "https" => "443",
        _ => return false,
    };
    let part = |s: &str| {
        let (_, port) = split_port(s)?;
        let port = if port.is_empty() { default } else { port };
        Some((host_name(s)?, port.to_string()))
    };
    match (part(rest), part(host)) {
        (Some(a), Some(b)) => a == b,
        _ => false,
    }
}

pub fn changes_state(method: &Method) -> bool {
    !matches!(*method, Method::GET | Method::HEAD | Method::OPTIONS)
}

pub fn origin_ok(headers: &HeaderMap, host: &str, path: &str, own_token: &[String], websocket: bool) -> bool {
    let site = headers.get(FETCH_SITE).and_then(|v| v.to_str().ok());
    let mut origins = headers.get_all(ORIGIN).iter();
    let Some(first) = origins.next() else {
        return !websocket && !matches!(site, Some("cross-site" | "same-site"));
    };
    let (Ok(origin), None) = (first.to_str(), origins.next()) else {
        return false;
    };
    if origin == "null" {
        return !websocket && site == Some("same-origin");
    }
    if same_place(origin, host) {
        return true;
    }
    if host_name(host).is_some_and(|h| loopback(&h))
        && let Some(outer) = headers.get(FORWARDED_HOST).and_then(|v| v.to_str().ok())
        && same_place(origin, outer)
    {
        return true;
    }
    !websocket
        && EXTENSIONS.iter().any(|e| origin.starts_with(e))
        && own_token.iter().any(|p| path.starts_with(p.as_str()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use hyper::header::HeaderValue;

    fn head(pairs: &[(&'static str, &str)]) -> HeaderMap {
        let mut h = HeaderMap::new();
        for (k, v) in pairs {
            h.append(*k, HeaderValue::from_str(v).unwrap());
        }
        h
    }

    fn verdict(authority: &str) -> HostVerdict {
        let allowed = vec!["rosie.home.example".to_string(), ".lan.example".to_string()];
        host_name(authority).map_or(HostVerdict::Foreign, |n| judge(&n, &allowed))
    }

    #[test]
    fn hosts_are_sorted_into_known_unsure_and_foreign() {
        let tail = format!("my-pc.tail1.{}", "ts.net");
        for h in ["localhost:8765", "LOCALHOST", "localhost.", "127.0.0.1:1", "127.9.9.9", "[::1]:8765", &tail, "rosie.home.example", "a.lan.example:80"] {
            assert_eq!(verdict(h), HostVerdict::Known, "{h}");
        }
        for h in ["my-pc", "10.1.2.3:8765", "[fd7a::1]", "0.0.0.0:8765"] {
            assert_eq!(verdict(h), HostVerdict::Unsure, "{h}");
        }
        for h in ["evil.example", "localhost.evil.example", "127.0.0.1.evil.example", "evil-ts.net", "ts.net", &format!(".{}", "ts.net"), "xrosie.home.example",
                  "lan.example", "a/b", "a@localhost", "localhost:80x", "[::1", "", "a b", "[::1]x"] {
            assert_eq!(verdict(h), HostVerdict::Foreign, "{h}");
        }
        println!("PASS: hosts sort into known, unsure and foreign");
    }

    #[test]
    fn two_hosts_or_a_different_target_are_refused() {
        let plain: Uri = "/x".parse().unwrap();
        let full: Uri = "http://evil.example/x".parse().unwrap();
        assert_eq!(request_host(&head(&[("host", "localhost")]), &plain).as_deref(), Some("localhost"));
        assert_eq!(request_host(&head(&[("host", "localhost"), ("host", "b")]), &plain), None);
        assert_eq!(request_host(&head(&[]), &plain), None);
        assert_eq!(request_host(&head(&[("host", "localhost")]), &full), None);
        println!("PASS: an unclear host is refused");
    }

    #[test]
    fn origins_follow_the_page_that_sent_them() {
        let own = vec!["/api/own/".to_string()];
        let http = |pairs: &[(&'static str, &str)], host: &str, path: &str| origin_ok(&head(pairs), host, path, &own, false);
        let ws = |pairs: &[(&'static str, &str)], host: &str| origin_ok(&head(pairs), host, "/ws/term/a", &own, true);
        assert!(http(&[], "127.0.0.1:8765", "/api/chat"));
        assert!(http(&[("origin", "http://127.0.0.1:8765")], "127.0.0.1:8765", "/api/chat"));
        assert!(http(&[("origin", "https://pc.example")], "pc.example", "/api/chat"));
        assert!(http(&[("origin", "https://pc.example")], "pc.example:443", "/api/chat"));
        assert!(http(&[("origin", "https://pc.example"), ("x-forwarded-host", "pc.example")], "127.0.0.1:8765", "/api/chat"));
        assert!(http(&[("origin", "null"), ("sec-fetch-site", "same-origin")], "localhost", "/api/chat"));
        assert!(http(&[("origin", "chrome-extension://abc")], "127.0.0.1:8765", "/api/own/x"));
        assert!(!http(&[("origin", "chrome-extension://abc")], "127.0.0.1:8765", "/api/chat"));
        assert!(!http(&[("origin", "https://evil.example")], "127.0.0.1:8765", "/api/chat"));
        assert!(!http(&[("origin", "https://evil.example")], "127.0.0.1:8765", "/api/own/x"));
        assert!(!http(&[("origin", "http://127.0.0.1:8771")], "127.0.0.1:8765", "/api/chat"));
        assert!(!http(&[("origin", "http://localhost:8765")], "127.0.0.1:8765", "/api/chat"));
        assert!(!http(&[("origin", "null")], "127.0.0.1:8765", "/api/chat"));
        assert!(!http(&[("sec-fetch-site", "cross-site")], "127.0.0.1:8765", "/api/chat"));
        assert!(!http(&[("origin", "http://localhost"), ("origin", "http://b.example")], "localhost", "/api/chat"));
        assert!(!http(&[("origin", "https://evil.example"), ("x-forwarded-host", "evil.example")], "pc.example", "/api/chat"));
        assert!(ws(&[("origin", "http://127.0.0.1:8765")], "127.0.0.1:8765"));
        assert!(!ws(&[], "127.0.0.1:8765"));
        assert!(!ws(&[("origin", "https://evil.example")], "127.0.0.1:8765"));
        println!("PASS: only the page's own origin may change things");
    }
}
