# Rosie's gateway

The gateway is a small Rust server in `gateway/`. It listens on `127.0.0.1:$ROSIE_PORT`, starts the Python app on a private Unix socket, and forwards requests to it. Python keeps every check it had.

## What it does

- Serves `/icon.svg` and the scripts, styles, fonts, and images in `static/` without waiting for Python.
- Sends `/` and every `.html` file to Python, so the Content-Security-Policy that Python sets reaches the page unchanged.
- Checks the login cookie before an `/api/` request reaches Python. It reads `secrets/session_key` on every request, so signing out everywhere works at once.
- Refuses requests for unknown host names, and changes or WebSockets that another site's page starts.
- Starts Python again when it stops. The wait grows from 0.5 to 30 seconds.
- Answers 503 while Python is starting. A browser that opens a page sees "Rosie is starting.", and the page reloads every 2 seconds. API calls and other programs get JSON.
- Answers 502 when Python stops in the middle of a request.

## Allow another host name

Loopback names and Tailscale names always work. IP addresses and one-word names work too, and the log shows the first use of each. To allow another name, use one of these:

- Set `ROSIE_ALLOWED_HOSTS=rosie.example,.lan.example`. A leading dot allows every name under that domain.
- Add one name per line to `data/gateway_hosts.txt`.

Restart Rosie after a change.

## Turn it off

Set `ROSIE_GATEWAY=0` in the service environment and restart. `ops/launch.sh` then starts Python directly. It does the same when the gateway is not built or cannot run.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `ROSIE_GATEWAY` | `1` | `0` turns the gateway off. |
| `ROSIE_ALLOWED_HOSTS` | empty | More host names to allow. |
| `ROSIE_GATEWAY_MAX_BODY` | 512 MB | Largest request body, in bytes. |
| `ROSIE_GATEWAY_HOLD_MS` | `5000` | How long `/healthz` waits for Python before it answers 503. |
| `ROSIE_GATEWAY_GRACE_MS` | `30000` | How long Python gets to stop. |
| `ROSIE_GATEWAY_RESTART` | `1` | `0` ends the gateway when Python ends. The stage check uses this. |

## Build and test

`slots.py stage` builds the gateway in the idle slot, and a failed build fails the stage. To build and test it yourself, run these in `gateway/`:

```
cargo build --release --locked
cargo test
cargo clippy --all-targets -- -D warnings
```
