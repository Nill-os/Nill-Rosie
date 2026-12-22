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
