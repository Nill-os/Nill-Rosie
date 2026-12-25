use hmac::{Hmac, KeyInit, Mac};
use hyper::HeaderMap;
use hyper::header::COOKIE;
use sha2::Sha256;
use std::fs;
use std::path::Path;
use subtle::ConstantTimeEq;

const COOKIE_NAME: &str = "assistant_session";

pub fn needs_login(path: &str, own_token: &[String]) -> bool {
    path.starts_with("/api/")
        && path != "/api/login"
        && !own_token.iter().any(|p| path.starts_with(p.as_str()))
}

fn python_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

pub fn session_value(secrets: &Path) -> Option<String> {
    let text = fs::read_to_string(secrets.join("session_key")).ok()?;
    let key = text.trim_matches(python_space).as_bytes();
    if key.len() < 32 {
        return None;
    }
    let mut mac = Hmac::<Sha256>::new_from_slice(key).ok()?;
    mac.update(b"assistant-ok");
    Some(
        mac.finalize()
            .into_bytes()
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect(),
    )
}

fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|b| char::from(*b)).collect()
}

fn unquote(value: &str) -> String {
    let Some(inner) = value
        .strip_prefix('"')
        .filter(|v| !v.is_empty())
        .and_then(|v| v.strip_suffix('"'))
    else {
        return value.to_string();
    };
    let chars: Vec<char> = inner.chars().collect();
    let mut out = String::new();
    let mut i = 0;
    while i < chars.len() {
        if chars[i] != '\\' || i + 1 == chars.len() {
            out.push(chars[i]);
            i += 1;
            continue;
        }
        let octal: String = chars[i + 1..].iter().take(3).collect();
        match u32::from_str_radix(&octal, 8) {
            Ok(n) if octal.len() == 3 && n <= 0o377 => {
                out.push(char::from_u32(n).unwrap_or('?'));
                i += 4;
            }
            _ => {
                out.push(chars[i + 1]);
                i += 2;
            }
        }
    }
    out
}

pub fn session_cookie(headers: &HeaderMap) -> String {
    let mut found = String::new();
    for header in headers.get_all(COOKIE) {
        let text = latin1(header.as_bytes());
        for chunk in text.split(';') {
            let (name, value) = chunk.split_once('=').unwrap_or(("", chunk));
            if name.trim_matches(python_space) == COOKIE_NAME {
                found = unquote(value.trim_matches(python_space));
            }
        }
    }
    found
}

pub fn logged_in(headers: &HeaderMap, secrets: &Path) -> bool {
    match session_value(secrets) {
        Some(want) => session_cookie(headers)
            .as_bytes()
            .ct_eq(want.as_bytes())
            .into(),
        None => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hyper::header::HeaderValue;

    fn jar(values: &[&str]) -> HeaderMap {
        let mut h = HeaderMap::new();
        for v in values {
            h.append(COOKIE, HeaderValue::from_str(v).unwrap());
        }
        h
    }

    #[test]
    fn login_rules_match_the_app() {
        let own = vec!["/api/own/".to_string()];
        for (path, want) in [
            ("/api/home", true),
            ("/api/", true),
            ("/api/login", false),
            ("/api/login/", true),
            ("/api/loginx", true),
            ("/api/own/x", false),
            ("/api/own", true),
            ("/api", false),
            ("/healthz", false),
        ] {
            assert_eq!(needs_login(path, &own), want, "{path}");
        }
        println!("PASS: the login rule and its exemptions match the app");
    }

    #[test]
    fn the_session_value_matches_python() {
        let t = tempfile::tempdir().unwrap();
        fs::write(t.path().join("session_key"), format!("  {}\n", "a".repeat(32))).unwrap();
        assert_eq!(
            session_value(t.path()).unwrap(),
            "9d96634376c8b40dd541bdb37f11c39172cb57d603ffc6eec4c5882dd174c164"
        );
        fs::write(t.path().join("session_key"), "a".repeat(31)).unwrap();
        assert_eq!(session_value(t.path()), None);
        assert!(!logged_in(&jar(&["assistant_session="]), t.path()));
        println!("PASS: the session value matches sessionkey.py and a short key is refused");
    }

    #[test]
    fn cookies_parse_like_starlette() {
        for (values, want) in [
            (vec!["assistant_session=abc"], "abc"),
            (vec!["a=1; assistant_session = abc ;b=2"], "abc"),
            (vec!["assistant_session=old; assistant_session=new"], "new"),
            (vec!["assistant_session=old", "assistant_session=new"], "new"),
            (vec!["assistant_session=\"a\\142c\""], "abc"),
            (vec!["assistant_session=\""], "\""),
            (vec!["Assistant_Session=abc"], ""),
            (vec!["xassistant_session=abc"], ""),
            (vec![], ""),
        ] {
            assert_eq!(session_cookie(&jar(&values)), want, "{values:?}");
        }
        println!("PASS: the cookie is read the way Starlette reads it");
    }

    #[test]
    fn a_changed_key_signs_everyone_out() {
        let t = tempfile::tempdir().unwrap();
        fs::write(t.path().join("session_key"), "k".repeat(40)).unwrap();
        let old = jar(&[&format!("assistant_session={}", session_value(t.path()).unwrap())]);
        assert!(logged_in(&old, t.path()));
        fs::write(t.path().join("session_key"), "j".repeat(40)).unwrap();
        assert!(!logged_in(&old, t.path()));
        println!("PASS: a new key refuses the old cookie at once");
    }
}
