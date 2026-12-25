# Rosie Desktop (Tauri/Rust)

## One-time setup

```bash
sudo apt install -y \
  libwebkit2gtk-4.1-dev \
  libgtk-3-dev \
  libayatana-appindicator3-dev \
  libsoup-3.0-dev \
  libjavascriptcoregtk-4.1-dev \
  libgdk-pixbuf-2.0-dev
```

## Build

```bash
cd ~/assistant/desktop
cargo build --release
```

The binary lands at `target/release/rosie-desktop`.

## Run

Make sure Rosie's server is running (`localhost:8765`), then:

```bash
./target/release/rosie-desktop
```

Or set a custom URL:

```bash
ROSIE_URL=https://your-tailscale-hostname ./target/release/rosie-desktop
```

## Package as .deb or AppImage

```bash
cargo install tauri-cli
cargo tauri build
```

Output goes to `target/release/bundle/`.

## What the app does

- Shows a waiting screen until the server answers, then opens Rosie.
- Keeps Rosie's own host in the window. Other web addresses open in your browser.
- Has a tray menu: Open Rosie, Today, Talk, Calls, Work queue, Reload, and Quit.
- Runs once. Starting it again brings the open window to the front.
- Remembers the window size.
