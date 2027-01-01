# agentdesk-remote

Authenticated remote MCP access to the [agentdesk](https://github.com/enricofranke/omarchy-computer-use) nested Hyprland sandbox.

A remote assistant such as Grok Bot can drive the sandbox through one persistent Streamable HTTP `/mcp` session, instead of a new SSH login and `scp` for every click. The host desktop stays with the person at the laptop. The nested compositor still has its own seat, cursor, and windows.

This is a thin wrapper. It does not fork upstream. `agentdesk mcp --role operator` remains the desktop driver.

The live viewer is at `/` on the local port, which Tailscale Serve publishes as `/agentdesk/`. Sign in with the same token. The stream is MJPEG so iPhone Safari can play it in an `<img>` tag.

## Security model

Read this before exposing the service.

- **The sandbox isolates display and input only.** Apps inside it run as your user and can read and write your files. Browser profile isolation and a private D-Bus session reduce accidents. They are not a security boundary.
- **Remote role is `operator`.** That role can click, type, open allowlisted-or-any URLs, and arrange windows. It cannot launch arbitrary commands through `open.command`. `admin` plus `open.command` is remote code execution as your user.
- **Roles are guardrails, not a jail.** An agent with the keyboard permission can still type a URL. Anyone who can call this MCP port can operate the sandbox.
- **Bearer token is required.** The server refuses to start if the token is missing. Comparison is constant-time. The token is read from `AGENTDESK_REMOTE_TOKEN` or `~/.config/agentdesk-remote/token` and is never logged.
- **Bind is loopback only.** Default listen address is `127.0.0.1:8765`. The server refuses to start on `0.0.0.0` or any non-loopback address.
- **Tailnet only.** Publish with Tailscale Serve. Do not use Funnel, a public tunnel, or an unauthenticated HTTP port.
- **Same user as the Hyprland session.** The wrapper and `agentdesk` need the host Wayland socket. A second Unix user would not see that session without extra sharing, which is why network auth matters.
- **T3 Code already owns `/` and `/mcp` on this laptop.** Serve this wrapper at `/agentdesk`. Do not replace those paths.

HTTP sessions come and go. The stdio child stays up, and `stop_on_exit` is false, so closing a connector does not tear the desktop down. Idle-stop inside agentdesk is left at its own default.

## Design choices

### Bridge

This repo uses a small Python bridge instead of `mcp-proxy` or `supergateway`.

Those tools can turn a stdio MCP server into Streamable HTTP, and they would be enough for a dumb pipe. The lighter remote path also needs JPEG screenshots, optional scaling with click mapping, a `batch` tool, skip-screenshot, loopback refusal, and token checks that fail closed. Doing that in-process keeps one runtime (Python, already required by agentdesk), one persistent child, and no Node dependency. The HTTP side speaks MCP Streamable HTTP (`POST /mcp`, JSON responses, `Mcp-Session-Id`). `GET /mcp` returns 405 because this server does not offer a server-push SSE stream.

### Auth

Static Bearer is the first shippable auth that Grok Bot can send as a connector header. Tailscale identity headers are not enough: Serve sets `Tailscale-User-Login` only for user-owned nodes, tagged nodes are common, and the header is spoofable unless the backend is localhost-only. OAuth like T3 Code would be a better long-term pairing UX and is left for later.

The token lives in the connector config, not in chat.

## What the wrapper adds

Without forking upstream:

| Knob | How it is done here |
|------|---------------------|
| Persistent MCP child | One `agentdesk mcp --role operator` process, restarted on crash |
| JPEG screenshots | Dedicated screenshots use `grim -t jpeg -q 75` on the nested socket when it is available. Other tool images are converted from the PNG agentdesk already returns. |
| Optional scale | `AGENTDESK_REMOTE_SCALE` (0–1]. Clicks, drags, zoom regions, and `cursor_position` are mapped back to the 1280×800 desktop. |
| Skip screenshot | `screenshot: false` on `computer`, `open`, `windows`, and `desktop`. The image is omitted from the tool result. |
| `batch` | Several actions, intermediate images dropped, one screenshot at the end. |
| Remote defaults | `cursor_glide_ms=0`, `settle_ms=150`, `stop_on_exit=false`, role `operator`. |

A true skip of `grim` on intermediate actions, and a batch that settles once, are cleaner as small upstream patches. See [Proposed upstream PRs](#proposed-upstream-prs).

## Requirements

- The laptop already running Omarchy / Hyprland and [omarchy-computer-use](https://github.com/enricofranke/omarchy-computer-use) (`agentdesk` on `PATH` or in the usual plugin paths)
- Python 3.11+
- Optional: Pillow, ffmpeg, or ImageMagick for PNG→JPEG conversion when grim is not used
- Tailscale, with Serve already used for T3 Code on this host
- Run as the same user as the graphical session

## Install

Installation is home-only. Do not use sudo.

```bash
git clone https://github.com/sam-don/agentdesk-remote.git
cd agentdesk-remote
./scripts/install.sh
```

The script:

1. Copies the package to `~/.local/share/agentdesk-remote`
2. Installs `~/.local/bin/agentdesk-remote`
3. Creates `~/.config/agentdesk-remote/token` (mode 600) if it does not exist
4. Installs systemd `--user` units `agentdesk-mcp.service` and `agentdesk-remote.service`
5. Enables and starts those units

`agentdesk-mcp.service` discovers the host Hyprland session from `/run/user/$UID/hypr/*/hyprland.lock` and skips nested instances, including the agentdesk sandbox. That is the same lock-file scan the laptop SSH wrapper uses. `agentdesk-remote.service` then starts the HTTP server, which launches the persistent `agentdesk mcp --role operator` child.

Check:

```bash
systemctl --user status agentdesk-mcp.service agentdesk-remote.service
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/mcp
# 401 without a Bearer token is expected
```

## Tailscale Serve

T3 Code already serves `/` and `/mcp` on the laptop HTTPS name. Add a separate path:

```bash
tailscale serve --bg --set-path=/agentdesk http://127.0.0.1:8765
```

Do **not** run `tailscale funnel`. Funnel would put computer-use on the public internet.

The remote MCP URL is then:

```text
https://<laptop>.<tailnet>.ts.net/agentdesk/mcp
```

Confirm T3 Code still answers at `https://<laptop>.<tailnet>.ts.net/mcp`.

## Add as a remote MCP connector

In Grok Bot, add a remote MCP connector:

- URL: `https://<laptop>.<tailnet>.ts.net/agentdesk/mcp`
- Header: `Authorization: Bearer <token>`

Read the token on the laptop with `cat ~/.config/agentdesk-remote/token`. Put it in the connector, not in chat.

The connector should then see `computer`, `open`, `windows`, `desktop`, and `batch`. Coordinates are pixels in the latest screenshot.

## Configuration

| Variable | Default | Meaning |
|----------|---------|---------|
| `AGENTDESK_REMOTE_BIND` | `127.0.0.1:8765` | Listen address. Must be loopback. |
| `AGENTDESK_REMOTE_TOKEN` | unset | Bearer token. Wins over the token file. |
| `AGENTDESK_REMOTE_TOKEN_FILE` | `~/.config/agentdesk-remote/token` | Token file path. |
| `AGENTDESK_REMOTE_ROLE` | `operator` | Role passed to `agentdesk mcp --role`. |
| `AGENTDESK_REMOTE_COMMAND` | discovered `agentdesk mcp --role operator` | Override the stdio child command. |
| `AGENTDESK_BIN` | discovered | Path to the `agentdesk` executable. |
| `AGENTDESK_REMOTE_SCALE` | `1` | Screenshot scale in `(0, 1]`. |
| `AGENTDESK_REMOTE_JPEG_QUALITY` | `75` | JPEG quality. |
| `AGENTDESK_REMOTE_SETTLE_MS` | `150` | Remote settle default passed to agentdesk. |
| `AGENTDESK_REMOTE_CURSOR_GLIDE_MS` | `0` | Remote cursor glide. `0` jumps. |
| `AGENTDESK_REMOTE_SCREENSHOT_FORMAT` | `jpeg` | `jpeg` or `png`. |

Rotate the token by writing a new value to the token file and restarting `agentdesk-remote.service`. Update the connector header at the same time.

## Proposed upstream PRs

These belong in [enricofranke/omarchy-computer-use](https://github.com/enricofranke/omarchy-computer-use). They are not opened from this repo.

1. **JPEG screenshots in agentdesk itself.** `grim -t jpeg -q 75` avoids a PNG round-trip and a second encoder.
2. **`screenshot: false` on computer actions.** Skipping the image in the wrapper still pays for the upstream PNG capture.
3. **A `batch` action with one settle and one screenshot.** The wrapper can chain existing tools, but each action still waits `settle_ms`.
4. **Keep PNG for `zoom`.** Small text can suffer in JPEG; zoom is the exception.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install ruff pytest pillow
.venv/bin/ruff check .
.venv/bin/pytest -q
```

Tests cover auth, coordinate mapping, batch parsing, loopback refusal, Hyprland lock discovery, and an MCP smoke test against a fake stdio server.

## Credit

The nested desktop, roles, and stdio MCP server come from [enricofranke/omarchy-computer-use](https://github.com/enricofranke/omarchy-computer-use) (MIT). This wrapper only adds remote transport, auth, and latency knobs.

## License

MIT
