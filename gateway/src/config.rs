use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::time::Duration;
use std::{env, fs, io, process};

pub const MAX_BODY: u64 = 512 * 1024 * 1024;

#[derive(Clone, Debug)]
pub struct Config {
    pub root: PathBuf,
    pub port: u16,
    pub socket: PathBuf,
    pub allowed_hosts: Vec<String>,
    pub own_token: Vec<String>,
    pub max_body: u64,
    pub hold: Duration,
    pub restart: bool,
    pub grace: Duration,
}

impl Config {
    pub fn from_env() -> io::Result<Self> {
        let app = env::current_dir()?;
        let root = app
            .parent()
            .ok_or_else(|| bad("run this from Rosie's app folder"))?
            .to_path_buf();
        for need in ["app/server.py", "static/index.html"] {
            if !root.join(need).is_file() {
                return Err(bad(&format!("{need} is missing under {}", root.display())));
            }
        }
        let port = match env::var("ROSIE_PORT") {
            Ok(v) if !v.trim().is_empty() => v
                .trim()
                .parse()
                .map_err(|_| bad("ROSIE_PORT is not a port number"))?,
            _ => 8765,
        };
        let mut allowed_hosts = parse_hosts(&env::var("ROSIE_ALLOWED_HOSTS").unwrap_or_default());
        if let Ok(text) = fs::read_to_string(root.join("data/gateway_hosts.txt")) {
            allowed_hosts.extend(parse_hosts(&text));
        }
        let socket = socket_dir()?.join(format!("{port}-{}.sock", process::id()));
        Ok(Self {
            root,
            port,
            socket,
            allowed_hosts,
            own_token: own_token_prefixes(),
            max_body: number("ROSIE_GATEWAY_MAX_BODY", MAX_BODY),
            hold: Duration::from_millis(number("ROSIE_GATEWAY_HOLD_MS", 5000)),
            restart: env::var("ROSIE_GATEWAY_RESTART").as_deref() != Ok("0"),
            grace: Duration::from_millis(number("ROSIE_GATEWAY_GRACE_MS", 30_000)),
        })
    }
}

fn number(name: &str, default: u64) -> u64 {
    env::var(name)
        .ok()
        .and_then(|v| v.trim().parse().ok())
        .unwrap_or(default)
}

fn bad(text: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, text)
}

pub fn own_token_prefixes() -> Vec<String> {
    include_str!("../own-token.txt")
        .lines()
        .filter_map(|l| l.split('#').next())
        .map(str::trim)
        .filter(|l| l.starts_with("/api/") && l.ends_with('/'))
        .map(str::to_string)
        .collect()
}

pub fn parse_hosts(text: &str) -> Vec<String> {
    text.lines()
        .filter_map(|l| l.split('#').next())
        .flat_map(|l| l.split([',', ' ', '\t']))
        .map(|h| h.trim().trim_end_matches('.').to_ascii_lowercase())
        .filter(|h| !h.is_empty())
        .collect()
}

fn private_dir(dir: &Path) -> io::Result<()> {
    match fs::DirBuilder::new().mode(0o700).create(dir) {
        Err(e) if e.kind() != io::ErrorKind::AlreadyExists => return Err(e),
        _ => {}
    }
    let meta = fs::symlink_metadata(dir)?;
    if !meta.is_dir() || meta.uid() != nix::unistd::getuid().as_raw() {
        return Err(bad(&format!("{} is not my own folder", dir.display())));
    }
    if meta.permissions().mode() & 0o777 != 0o700 {
        fs::set_permissions(dir, fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}

pub fn socket_dir() -> io::Result<PathBuf> {
    let uid = nix::unistd::getuid();
    let bases = [
        env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from),
        Some(PathBuf::from(format!("/run/user/{uid}"))),
    ];
    for base in bases.into_iter().flatten().filter(|b| b.is_absolute()) {
        let dir = base.join("rosie-gateway");
        if private_dir(&dir).is_ok() {
            return Ok(dir);
        }
    }
    let dir = env::temp_dir().join(format!("rosie-gateway-{uid}"));
    private_dir(&dir)?;
    Ok(dir)
}

pub fn clear_stale_sockets(dir: &Path) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for path in entries.flatten().map(|e| e.path()) {
        let owner = path
            .file_stem()
            .and_then(|s| s.to_str())
            .and_then(|s| s.split_once('-'))
            .and_then(|(_, pid)| pid.parse::<u32>().ok());
        if let Some(pid) = owner
            && !Path::new(&format!("/proc/{pid}")).exists()
        {
            let _ = fs::remove_file(&path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hosts_are_read_from_lists_and_lines() {
        assert_eq!(
            parse_hosts("Rosie.Home., .lan\n# note\nbox.example # why\n"),
            ["rosie.home", ".lan", "box.example"]
        );
        println!("PASS: the host allow list accepts commas, lines and notes");
    }

    #[test]
    fn the_socket_folder_is_private_and_not_a_link() {
        let t = tempfile::tempdir().unwrap();
        let dir = t.path().join("d");
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
        private_dir(&dir).unwrap();
        assert_eq!(fs::metadata(&dir).unwrap().permissions().mode() & 0o777, 0o700);
        let link = t.path().join("link");
        std::os::unix::fs::symlink(&dir, &link).unwrap();
        assert!(private_dir(&link).is_err());
        println!("PASS: the socket folder is 0700 and a link is refused");
    }

    #[test]
    fn only_dead_owners_sockets_are_cleared() {
        let t = tempfile::tempdir().unwrap();
        let mine = t.path().join(format!("9-{}.sock", process::id()));
        let dead = t.path().join("9-4294967294.sock");
        fs::write(&mine, "").unwrap();
        fs::write(&dead, "").unwrap();
        clear_stale_sockets(t.path());
        assert!(mine.exists() && !dead.exists());
        println!("PASS: a live gateway's socket stays and a dead one's is removed");
    }
}
