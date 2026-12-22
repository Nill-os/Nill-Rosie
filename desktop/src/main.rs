#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .invoke_handler(tauri::generate_handler![get_server_url])
        .run(tauri::generate_context!())
        .expect("failed to start rosie desktop");
}

#[tauri::command]
fn get_server_url() -> String {
    std::env::var("ROSIE_URL").unwrap_or_else(|_| "http://localhost:8765".to_string())
}
