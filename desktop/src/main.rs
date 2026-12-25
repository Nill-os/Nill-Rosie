#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod nav;

use std::fs;
use std::net::{TcpStream, ToSocketAddrs};
use std::panic::{self, AssertUnwindSafe};
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};
use std::thread;
use std::time::Duration;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::webview::NewWindowResponse;
use tauri::window::Color;
use tauri::{App, AppHandle, Manager, Theme, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};

const TALK: &str = "classicOnce=true; go('#/chat'); setTimeout(function(){ if (!talking) toggleTalk(); }, 500);";
#[cfg(target_os = "windows")]
const SPLASH: &str = "http://tauri.localhost/index.html";
#[cfg(not(target_os = "windows"))]
const SPLASH: &str = "tauri://localhost/index.html";
const RETRY_MS: [u64; 5] = [250, 500, 1000, 2000, 3000];

struct State {
    server: Url,
    wanted: AtomicU64,
}

fn reachable(server: &Url) -> bool {
    let (Some(host), Some(port)) = (server.host_str(), server.port_or_known_default()) else {
        return false;
    };
    let host = host.trim_start_matches('[').trim_end_matches(']');
    (host, port)
        .to_socket_addrs()
        .map(|mut all| all.any(|a| TcpStream::connect_timeout(&a, Duration::from_secs(1)).is_ok()))
        .unwrap_or(false)
}

fn outside(url: &Url) {
    #[cfg(target_os = "windows")]
    let mut open = Command::new("explorer");
    #[cfg(target_os = "macos")]
    let mut open = Command::new("open");
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    let mut open = Command::new("xdg-open");
    if let Ok(mut child) = open.arg(url.as_str()).spawn() {
        thread::spawn(move || child.wait());
    }
}

fn connect(app: AppHandle, target: Url, script: Option<&'static str>) {
    thread::spawn(move || {
        let state = app.state::<State>();
        let mine = state.wanted.fetch_add(1, Ordering::SeqCst) + 1;
        let Some(window) = app.get_webview_window("main") else {
            return;
        };
        let mut tries = 0;
        while !reachable(&state.server) {
            if tries == 0
                && let Ok(splash) = Url::parse(SPLASH)
            {
                let _ = window.navigate(splash);
            }
            thread::sleep(Duration::from_millis(RETRY_MS[tries.min(RETRY_MS.len() - 1)]));
            tries += 1;
            if state.wanted.load(Ordering::SeqCst) != mine {
                return;
            }
        }
        go(&window, &state.server, target, script);
    });
}

fn go(window: &WebviewWindow, server: &Url, target: Url, script: Option<&'static str>) {
    let loaded = window.url().map(|u| nav::is_server(server, &u)).unwrap_or(false);
    let fragment = target.fragment().unwrap_or("/home").to_string();
    if !loaded {
        let _ = window.navigate(target);
    } else if let Some(script) = script {
        let _ = window.eval(script);
    } else {
        let _ = window.eval(format!("location.hash='#{fragment}';"));
    }
}

fn show(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn size_file(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join("window.json"))
}

fn save_size(app: &AppHandle) {
    let (Some(window), Some(file)) = (app.get_webview_window("main"), size_file(app)) else {
        return;
    };
    let max = window.is_maximized().unwrap_or(false);
    let mut old = nav::saved_size(&fs::read_to_string(&file).unwrap_or_default());
    if !max
        && let (Ok(size), Ok(scale)) = (window.inner_size(), window.scale_factor())
    {
        let size = size.to_logical::<f64>(scale);
        old = (size.width, size.height, false);
    }
    if let Some(dir) = file.parent() {
        let _ = fs::create_dir_all(dir);
    }
    let _ = fs::write(file, serde_json::json!({ "w": old.0, "h": old.1, "max": max }).to_string());
}

#[cfg(unix)]
mod single {
    use std::io::Write;
    use std::os::unix::net::{UnixListener, UnixStream};
    use std::path::PathBuf;

    fn path() -> Option<PathBuf> {
        std::env::var_os("XDG_RUNTIME_DIR").map(|d| PathBuf::from(d).join("rosie-desktop.sock"))
    }

    pub fn claim() -> Result<Option<UnixListener>, ()> {
        let Some(path) = path() else {
            return Ok(None);
        };
        if let Ok(mut other) = UnixStream::connect(&path) {
            let _ = other.write_all(b"show");
            return Err(());
        }
        let _ = std::fs::remove_file(&path);
        Ok(UnixListener::bind(path).ok())
    }
}

fn open_page(app: &AppHandle, page: &str) {
    let server = app.state::<State>().server.clone();
    show(app);
    connect(app.clone(), nav::page_url(&server, page), (page == "talk").then_some(TALK));
}

fn build_tray(app: &App) -> tauri::Result<()> {
    let items = [
        ("open", "Open Rosie"),
        ("today", "Today"),
        ("talk", "Talk"),
        ("calls", "Calls"),
        ("queue", "Work queue"),
        ("reload", "Reload"),
        ("quit", "Quit"),
    ]
    .map(|(id, label)| MenuItem::with_id(app, id, label, true, None::<&str>));
    let items = items.into_iter().collect::<Result<Vec<_>, _>>()?;
    let refs: Vec<&dyn tauri::menu::IsMenuItem<_>> = items.iter().map(|i| i as _).collect();
    let menu = Menu::with_items(app, &refs)?;
    let mut tray = TrayIconBuilder::with_id("main")
        .tooltip("Rosie")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => show(app),
            "reload" => {
                show(app);
                if let Some(window) = app.get_webview_window("main") {
                    let server = app.state::<State>().server.clone();
                    if window.url().map(|u| nav::is_server(&server, &u)).unwrap_or(false) && reachable(&server) {
                        let _ = window.eval("location.reload();");
                    } else {
                        connect(app.clone(), server, None);
                    }
                }
            }
            "quit" => {
                save_size(app);
                app.exit(0);
            }
            page => open_page(app, page),
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

fn add_tray(app: &App) {
    let usual = panic::take_hook();
    panic::set_hook(Box::new(|_| {}));
    let made = panic::catch_unwind(AssertUnwindSafe(|| build_tray(app)));
    panic::set_hook(usual);
    let why = match made {
        Ok(Ok(())) => return,
        Ok(Err(error)) => error.to_string(),
        Err(cause) => cause.downcast_ref::<String>().cloned().unwrap_or_default(),
    };
    eprintln!("rosie-desktop: starting without a tray icon: {}", why.lines().next().unwrap_or_default());
}

fn main() {
    #[cfg(unix)]
    let Ok(listener) = single::claim() else {
        return;
    };
    let server = nav::server_url(std::env::var("ROSIE_URL").ok());
    let state = State { server: server.clone(), wanted: AtomicU64::new(0) };
    tauri::Builder::default()
        .manage(state)
        .setup(move |app| {
            let handle = app.handle().clone();
            let (width, height, max) = nav::saved_size(
                &size_file(&handle).and_then(|f| fs::read_to_string(f).ok()).unwrap_or_default(),
            );
            let limit = server.clone();
            let popup = server.clone();
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Rosie")
                .inner_size(width, height)
                .min_inner_size(400.0, 500.0)
                .maximized(max)
                .theme(Some(Theme::Dark))
                .background_color(Color(4, 7, 12, 255))
                .on_navigation(move |url| match nav::verdict(&limit, url) {
                    nav::Verdict::Stay => true,
                    nav::Verdict::Outside => {
                        outside(url);
                        false
                    }
                    nav::Verdict::Block => false,
                })
                .on_new_window(move |url, _| {
                    if nav::verdict(&popup, &url) != nav::Verdict::Block {
                        outside(&url);
                    }
                    NewWindowResponse::Deny
                })
                .build()?;

            add_tray(app);

            #[cfg(unix)]
            if let Some(listener) = listener {
                let other = handle.clone();
                thread::spawn(move || {
                    for _ in listener.incoming().flatten() {
                        show(&other);
                    }
                });
            }
            connect(handle, server, None);
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { .. } = event {
                save_size(window.app_handle());
            }
        })
        .run(tauri::generate_context!())
        .expect("failed to start rosie desktop");
}
