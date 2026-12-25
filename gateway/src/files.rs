use crate::reply::{Body, accepts, full, json};
use bytes::Bytes;
use flate2::Compression;
use flate2::write::GzEncoder;
use hyper::header::{
    ACCEPT_ENCODING, ACCEPT_RANGES, CONTENT_ENCODING, CONTENT_LENGTH, CONTENT_SECURITY_POLICY,
    CONTENT_TYPE, ETAG, HeaderValue, IF_NONE_MATCH, LAST_MODIFIED, RANGE, VARY,
};
use hyper::{HeaderMap, Response, StatusCode};
use std::collections::HashMap;
use std::io::Write;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::{fs, io};

const MIN_GZIP: usize = 1000;
const ICON_MAX: u64 = 512_000;
const ICON_CSP: &str = "default-src 'none'; style-src 'unsafe-inline'; img-src data:";

#[derive(Clone, PartialEq)]
struct Stamp {
    inode: u64,
    size: u64,
    seconds: i64,
    nanos: i64,
}

struct Kept {
    stamp: Stamp,
    plain: Bytes,
    gzip: Option<Bytes>,
    modified: Option<String>,
}

pub struct Files {
    root: PathBuf,
    icon: PathBuf,
    kept: Mutex<HashMap<PathBuf, Arc<Kept>>>,
}

#[derive(Debug, PartialEq)]
enum Found {
    File(PathBuf),
    Refused,
    Missing,
}

fn content_type(path: &Path) -> Option<&'static str> {
    let Some(ext) = path.extension() else {
        return Some("text/plain; charset=utf-8");
    };
    Some(match ext.to_str()?.to_ascii_lowercase().as_str() {
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "txt" => "text/plain; charset=utf-8",
        "json" => "application/json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "ttf" => "font/ttf",
        "woff" => "font/woff",
        "woff2" => "font/woff2",
        _ => return None,
    })
}

fn compressible(kind: &str) -> bool {
    kind.starts_with("text/") || matches!(kind, "application/json" | "image/svg+xml" | "font/ttf")
}

fn takes_gzip(headers: &HeaderMap) -> bool {
    accepts(headers, ACCEPT_ENCODING, "gzip")
}

fn squeeze(plain: &[u8]) -> io::Result<Bytes> {
    let mut gz = GzEncoder::new(Vec::new(), Compression::best());
    gz.write_all(plain)?;
    Ok(gz.finish()?.into())
}

fn stamp(meta: &fs::Metadata) -> Stamp {
    Stamp {
        inode: meta.ino(),
        size: meta.size(),
        seconds: meta.mtime(),
        nanos: meta.mtime_nsec(),
    }
}

impl Files {
    pub fn new(root: &Path) -> Self {
        Self {
            root: root.join("static"),
            icon: root.join("data/icon.svg"),
            kept: Mutex::default(),
        }
    }

    fn find(&self, path: &str) -> Found {
        if path == "/icon.svg" {
            let own = fs::metadata(&self.icon).is_ok_and(|m| m.is_file() && m.len() < ICON_MAX);
            return Found::File(if own { self.icon.clone() } else { self.root.join("icon.svg") });
        }
        if path == "/healthz" || path.starts_with("/api/") || path.starts_with("/ws/") {
            return Found::Missing;
        }
        if path.contains(['\0', '\\']) || path.split('/').any(|s| s == "..") {
            return Found::Refused;
        }
        let Some(rest) = path.strip_prefix('/').filter(|r| !r.starts_with('/')) else {
            return Found::Missing;
        };
        let (Ok(root), Ok(real)) = (self.root.canonicalize(), self.root.join(rest).canonicalize()) else {
            return Found::Missing;
        };
        if !real.starts_with(&root) {
            return Found::Refused;
        }
        if real.is_file() && !path.ends_with('/') {
            Found::File(real)
        } else {
            Found::Missing
        }
    }

    fn load(&self, path: &Path, squeezable: bool) -> io::Result<Arc<Kept>> {
        let now = stamp(&fs::metadata(path)?);
        let mut kept = self.kept.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(k) = kept.get(path).filter(|k| k.stamp == now) {
            return Ok(k.clone());
        }
        let plain: Bytes = fs::read(path)?.into();
        let gzip = if squeezable && plain.len() >= MIN_GZIP {
            Some(squeeze(&plain)?)
        } else {
            None
        };
        let modified = fs::metadata(path)?.modified().ok().map(httpdate::fmt_http_date);
        let fresh = Arc::new(Kept { stamp: now, plain, gzip, modified });
        kept.insert(path.to_path_buf(), fresh.clone());
        Ok(fresh)
    }

    pub fn answer(&self, path: &str, headers: &HeaderMap) -> Option<Response<Body>> {
        if headers.contains_key(RANGE) {
            return match self.find(path) {
                Found::Refused => Some(missing()),
                _ => None,
            };
        }
        let file = match self.find(path) {
            Found::File(f) => f,
            Found::Refused => return Some(missing()),
            Found::Missing => return None,
        };
        let kind = content_type(&file)?;
        let kept = self.load(&file, compressible(kind)).ok()?;
        let gzip = kept.gzip.as_ref().filter(|_| takes_gzip(headers));
        let tag = format!(
            "\"{:x}-{:x}-{:x}{}\"",
            kept.stamp.seconds,
            kept.stamp.nanos,
            kept.stamp.size,
            if gzip.is_some() { "-gz" } else { "" }
        );
        let same = headers
            .get(IF_NONE_MATCH)
            .and_then(|v| v.to_str().ok())
            .is_some_and(|v| v.split(',').any(|t| t.trim().trim_start_matches("W/") == tag));
        let body = gzip.unwrap_or(&kept.plain).clone();
        let mut r = Response::new(full(if same { Bytes::new() } else { body.clone() }));
        let h = r.headers_mut();
        h.insert(ETAG, HeaderValue::from_str(&tag).ok()?);
        if let Some(m) = kept.modified.as_deref().and_then(|m| HeaderValue::from_str(m).ok()) {
            h.insert(LAST_MODIFIED, m);
        }
        if kept.gzip.is_some() {
            h.insert(VARY, HeaderValue::from_static("Accept-Encoding"));
        }
        if path == "/icon.svg" {
            h.insert(CONTENT_SECURITY_POLICY, HeaderValue::from_static(ICON_CSP));
        }
        if same {
            *r.status_mut() = StatusCode::NOT_MODIFIED;
            return Some(r);
        }
        h.insert(CONTENT_TYPE, HeaderValue::from_static(kind));
        h.insert(CONTENT_LENGTH, HeaderValue::from(body.len()));
        h.insert(ACCEPT_RANGES, HeaderValue::from_static("bytes"));
        if gzip.is_some() {
            h.insert(CONTENT_ENCODING, HeaderValue::from_static("gzip"));
        }
        Some(r)
    }
}

fn missing() -> Response<Body> {
    json(StatusCode::NOT_FOUND, r#"{"detail":"Not Found"}"#)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn world() -> (tempfile::TempDir, Files) {
        let t = tempfile::tempdir().unwrap();
        for d in ["static/deck", "data", "secrets"] {
            fs::create_dir_all(t.path().join(d)).unwrap();
        }
        fs::write(t.path().join("static/index.html"), "<p>home</p>").unwrap();
        fs::write(t.path().join("static/app.js"), "x".repeat(5000)).unwrap();
        fs::write(t.path().join("static/icon.svg"), "<svg/>").unwrap();
        fs::write(t.path().join("static/deck/index.html"), "deck").unwrap();
        fs::write(t.path().join("static/odd.zzz"), "odd").unwrap();
        fs::write(t.path().join("secrets/session_key"), "secret").unwrap();
        let f = Files::new(t.path());
        (t, f)
    }

    #[test]
    fn nothing_outside_static_is_served() {
        let (t, f) = world();
        std::os::unix::fs::symlink(t.path().join("secrets"), t.path().join("static/leak")).unwrap();
        std::os::unix::fs::symlink(t.path().join("static/app.js"), t.path().join("static/inside.js")).unwrap();
        for p in ["/../secrets/session_key", "/deck/../../secrets/session_key", "/..", "/leak/session_key", "/a\\..\\b", "/a\0b"] {
            assert_eq!(f.find(p), Found::Refused, "{p:?}");
        }
        for p in ["/", "//etc/passwd", "/deck", "/deck/", "/nope.js", "/app.js/", "/healthz", "/api/app.js"] {
            assert_eq!(f.find(p), Found::Missing, "{p:?}");
        }
        assert!(matches!(f.find("/inside.js"), Found::File(_)));
        println!("PASS: traversal and links out of static are refused");
    }

    #[test]
    fn the_owner_icon_wins_unless_it_is_too_big() {
        let (t, f) = world();
        assert_eq!(f.find("/icon.svg"), Found::File(t.path().join("static/icon.svg")));
        fs::write(t.path().join("data/icon.svg"), "<svg>own</svg>").unwrap();
        assert_eq!(f.find("/icon.svg"), Found::File(t.path().join("data/icon.svg")));
        fs::write(t.path().join("data/icon.svg"), "x".repeat(512_000)).unwrap();
        assert_eq!(f.find("/icon.svg"), Found::File(t.path().join("static/icon.svg")));
        println!("PASS: the owner's icon wins unless it is too big");
    }

    #[test]
    fn a_changed_file_is_served_fresh() {
        let (t, f) = world();
        let app = t.path().join("static/app.js");
        assert_eq!(f.load(&app, true).unwrap().plain.len(), 5000);
        fs::write(&app, "new").unwrap();
        assert_eq!(&f.load(&app, true).unwrap().plain[..], b"new");
        println!("PASS: a changed file is served fresh");
    }

    #[test]
    fn unknown_types_and_ranges_go_to_python() {
        let (_t, f) = world();
        for p in ["/odd.zzz", "/", "/index.html", "/deck/index.html"] {
            assert!(f.answer(p, &HeaderMap::new()).is_none(), "{p}");
        }
        let mut h = HeaderMap::new();
        h.insert(RANGE, HeaderValue::from_static("bytes=0-1"));
        assert!(f.answer("/app.js", &h).is_none());
        assert_eq!(f.answer("/../x", &h).unwrap().status(), 404);
        println!("PASS: unknown types and ranges go to Python");
    }

    #[test]
    fn gzip_is_used_only_when_asked_for() {
        for (v, want) in [("gzip, deflate, br", true), ("br", false), ("gzip;q=0", false), ("GZIP;q=0.5", true), ("identity", false)] {
            let mut h = HeaderMap::new();
            h.insert(ACCEPT_ENCODING, HeaderValue::from_str(v).unwrap());
            assert_eq!(takes_gzip(&h), want, "{v}");
        }
        println!("PASS: gzip is used only when the client accepts it");
    }
}
