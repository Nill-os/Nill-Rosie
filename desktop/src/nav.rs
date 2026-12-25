use tauri::Url;

pub const DEFAULT_URL: &str = "http://localhost:8765";

pub fn server_url(env: Option<String>) -> Url {
    env.and_then(|raw| Url::parse(raw.trim()).ok())
        .filter(|u| matches!(u.scheme(), "http" | "https") && u.host_str().is_some())
        .unwrap_or_else(|| Url::parse(DEFAULT_URL).expect("default url"))
}

#[derive(Debug, PartialEq)]
pub enum Verdict {
    Stay,
    Outside,
    Block,
}

pub fn is_server(server: &Url, url: &Url) -> bool {
    server.origin() == url.origin()
}

pub fn verdict(server: &Url, url: &Url) -> Verdict {
    match url.scheme() {
        "tauri" | "about" | "data" | "blob" => Verdict::Stay,
        "http" | "https" if url.host_str() == Some("tauri.localhost") => Verdict::Stay,
        "http" | "https" if url.scheme() == server.scheme() && url.host_str() == server.host_str() => Verdict::Stay,
        "http" | "https" | "mailto" => Verdict::Outside,
        _ => Verdict::Block,
    }
}

pub fn page_url(server: &Url, page: &str) -> Url {
    let route = match page {
        "today" => "/today",
        "talk" => "/chat",
        "calls" => "/calls",
        "queue" => "/queue",
        _ => "/home",
    };
    let mut url = server.clone();
    url.set_fragment(Some(route));
    url
}

pub fn saved_size(text: &str) -> (f64, f64, bool) {
    let v: serde_json::Value = serde_json::from_str(text).unwrap_or_default();
    let side = |k: &str, usual: f64, least: f64| v[k].as_f64().unwrap_or(usual).clamp(least, 10000.0);
    (side("w", 1200.0, 400.0), side("h", 800.0, 500.0), v["max"].as_bool().unwrap_or(false))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn u(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn navigation_stays_on_the_server_host_only() {
        let s = u("https://pc.example.test");
        for ok in ["https://pc.example.test/#/chat", "https://pc.example.test:8771/", "tauri://localhost/index.html", "about:blank"] {
            assert_eq!(verdict(&s, &u(ok)), Verdict::Stay, "{ok}");
        }
        for out in ["https://example.com/", "https://pc.example.test.evil.test/", "http://pc.example.test/", "mailto:a@example.com"] {
            assert_eq!(verdict(&s, &u(out)), Verdict::Outside, "{out}");
        }
        for no in ["file:///etc/passwd", "javascript:alert(1)", "smb://host/share"] {
            assert_eq!(verdict(&s, &u(no)), Verdict::Block, "{no}");
        }
    }

    #[test]
    fn unknown_page_falls_back_to_home() {
        let s = u(DEFAULT_URL);
        assert_eq!(page_url(&s, "today").fragment(), Some("/today"));
        assert_eq!(page_url(&s, "queue").fragment(), Some("/queue"));
        assert_eq!(page_url(&s, "talk").fragment(), Some("/chat"));
        assert_eq!(page_url(&s, "nope").fragment(), Some("/home"));
    }

    #[test]
    fn bad_server_address_uses_the_default() {
        assert_eq!(server_url(Some("file:///tmp/x".into())), u(DEFAULT_URL));
        assert_eq!(server_url(Some("garbage".into())), u(DEFAULT_URL));
        assert_eq!(server_url(None), u(DEFAULT_URL));
    }

    #[test]
    fn window_size_is_restored_and_clamped() {
        assert_eq!(saved_size(r#"{"w":900,"h":700,"max":true}"#), (900.0, 700.0, true));
        assert_eq!(saved_size(r#"{"w":10,"h":10}"#), (400.0, 500.0, false));
        assert_eq!(saved_size("broken"), (1200.0, 800.0, false));
    }
}
