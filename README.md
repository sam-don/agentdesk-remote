# agentdesk-remote

Live remote computer use for the [agentdesk](https://github.com/enricofranke/omarchy-computer-use) nested Hyprland sandbox.

A remote assistant such as Grok Bot watches a live view of the sandbox and acts through a persistent MCP session. Sam can watch the same view on a phone, take over, or stop the agent with Esc Esc. The host desktop stays with the person at the laptop.

This project aims at the interaction model shown by OpenAI Skydive (December 2026): a live feed instead of screenshot-act-screenshot, fast interrupt, review before risky actions, and on-screen annotations. It is not Skydive, and it does not drive the real Hyprland session.

## Security model

- **The sandbox isolates display and input only.** Apps inside it run as your user and can read and write your files.
- **Default role is `operator`.** `open.command` stays denied. `admin` plus command launch is remote code execution as your user.
- **Bearer token is required.** The server refuses to start without one. Comparison is constant-time. The token is never logged.
- **Bind is loopback only.** Default `127.0.0.1:8765`.
- **Tailnet only.** Use Tailscale Serve. Never Funnel.
- **Same user as the Hyprland session.** Host session discovery reads `/run/user/$UID/hypr/*/hyprland.lock` and skips nested instances.
- **T3 Code already owns `/` and `/mcp`.** Publish this service at `/agentdesk`.
- **Confirm gates** hold send, delete, and pay-like actions until `confirm`.
- **Audit log** at `~/.local/share/agentdesk-remote/audit.jsonl` redacts secrets.

## Architecture

```mermaid
flowchart LR
  grok[Grok Bot / remote MCP client]
  phone[iPhone Safari viewer]
  serve[Tailscale Serve /agentdesk]
  http[agentdesk-remote HTTP]
  child[agentdesk mcp --role operator]
  nest[nested Hyprland sandbox]
  grok --> serve
  phone --> serve
  serve --> http
  http --> child
  child --> nest
  http --> nest
```

Tailscale Serve strips the `/agentdesk` prefix, so the local server listens on `/`, `/mcp`, `/stream.mjpeg`, and `/observe`.

## Live view

The supported stream is **MJPEG** (`/stream.mjpeg`) plus a latest-frame JPEG (`/frame.jpg`). iPhone Safari can show MJPEG in an `<img>` tag. SSE `/observe` carries frame, action, and annotation events.

Capture order:

1. `grim -t jpeg` against the nested Wayland socket, when that socket exists.
2. Synthetic frames for tests and benches when no sandbox is running.

**Not verified on the laptop from this build machine:**

- PipeWire capture of a nested Hyprland 0.57 output. `pw-cli` is absent here, and nested PipeWire export is compositor-specific.
- `wf-recorder` against the nested socket.
- WebRTC via aiortc or GStreamer. `/webrtc` returns 501 and points at MJPEG.

If those paths work on the laptop later, they can replace the grim loop. Until then, grim is the capture method agentdesk already uses successfully.

Open the viewer at `https://<laptop>.<tailnet>.ts.net/agentdesk/`, sign in with the token, and use Take over, Hand back, Pause, Show, Hide, and Stop. Esc Esc stops the agent. A mouse entering the viewer pauses it.

## Speed

The v0.1 path already keeps one `agentdesk mcp` child alive. This release adds:

- live `observe` so a client can act without requesting a screenshot
- adaptive settle that waits for capture damage to stop
- remote defaults `cursor_glide_ms=0` and `settle_ms=0`
- an optional in-process driver if the upstream `agentdesk` package is importable, which keeps a persistent pointer
- `elements` from AT-SPI when a bus is reachable, otherwise OCR if `tesseract` exists

A private nested accessibility bus is **not** started automatically. Earlier nested D-Bus mistakes stole the host document portal.

### Benchmarks

Measured on **agentfarm** with the synthetic capture source and the fake stdio server. These are **not** laptop Hyprland timings. The laptop was not reachable for this build.

| Path | p50 | p95 | Label |
|------|-----|-----|-------|
| `GET /frame.jpg` + short settle | 61.13 ms | 91.38 ms | measured on agentfarm, synthetic frames |

Re-run on the laptop after install:

```bash
python3 scripts/bench.py
```

Laptop grim capture and real click-to-frame latency are still unmeasured.

## High-level `act(goal)`

If `AGENTDESK_REMOTE_VISION_URL` points at an OpenAI-compatible `/chat/completions` endpoint, `act` runs a local vision loop and returns the micro-step log. The remote agent supervises. Without that URL the tool fails closed. The vision key is read from `AGENTDESK_REMOTE_VISION_KEY` and is never logged.

## Tools

| Tool | Role |
|------|------|
| `computer`, `open`, `windows`, `desktop` | Upstream sandbox tools, with JPEG, scale mapping, and `screenshot: false` |
| `batch` | Several actions, one final frame |
| `observe` | Latest live frame |
| `elements` | AT-SPI or OCR click targets |
| `act` | Optional local vision loop |
| `annotate` | Circles, arrows, boxes, and labels on the viewer |
| `confirm` | Approve a held risky action |
| `identity` | Set, get, or clear the bot name and avatar on the cursor |

## Bot identity

Several assistants can share the sandbox one at a time. The nested cursor shows the active bot's avatar or the default avatar. The viewer header and action log show the active bot's name (`The Don: click 600,142`).

Identity is stored on the laptop under `~/.local/share/agentdesk-remote/identities/<slug>/` and stays until it is changed or cleared. A connector can declare its name with the `X-Agent-Name` header on `/mcp`. The avatar is set once through the `identity` tool or the CLI.

The cursor is just a map pin, with no name tag: a circle filled with the bot's avatar, with a point toward the top-left. The tip is the click hotspot. agentdesk-remote writes a per-identity XCursor theme into the sandbox icon path and runs `hyprctl --instance <nested> setcursor <theme> <size>` against the nested Hyprland socket only. The host session cursor is left alone, and the nested desktop does not need a restart.

Bots without an avatar, and the cursor used when no identity is set, show the default avatar from `~/.local/share/agentdesk-remote/default-avatar.png` (PNG, JPEG or WebP, at most 256 KB, validated like any other avatar). Changes to that file apply live. If the file is missing or invalid, the pin shows the bot's initials, or a white G when no identity is set.

```bash
# On the laptop, including over SSH:
agentdesk-remote identity set --name "The Don" --avatar /path/to/avatar.png
agentdesk-remote identity show
agentdesk-remote identity apply
agentdesk-remote identity clear
```

MCP (after initialize, with the Bearer token):

```json
{"name": "identity", "arguments": {"action": "set", "name": "The Don", "avatar_base64": "<png-or-jpeg-or-webp>"}}
```

Names are sanitised and capped at 24 characters. Avatars must be PNG, JPEG, or WebP, at most 256 KB, checked by magic bytes. SVG is rejected.

## Install on the laptop

Run as the Hyprland user. No sudo. Do this only after review.

```bash
git clone https://github.com/sam-don/agentdesk-remote.git
cd agentdesk-remote
git checkout build/m5-launch
./scripts/install.sh
tailscale serve --bg --set-path=/agentdesk http://127.0.0.1:8765
```

Do **not** run `tailscale funnel`. Do **not** replace Serve paths `/` or `/mcp`.

Then:

```bash
systemctl --user status agentdesk-mcp.service agentdesk-remote.service
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/mcp
```

`401` without a Bearer token is expected.

Add a remote MCP connector:

- URL: `https://<laptop>.<tailnet>.ts.net/agentdesk/mcp`
- Header: `Authorization: Bearer <token from ~/.config/agentdesk-remote/token>`

Put the token in the connector, not in chat.

## Screenshots and GIF placeholders

These assets are not recorded yet. Capture them on the laptop after install:

1. Viewer on iPhone Safari showing the nested desktop
2. Action log overlay during a batch
3. Take-over / blue-frame handoff
4. Annotate circle guiding a click
5. Confirm prompt before a send-like type
6. Short GIF of live MJPEG while the agent clicks
7. Nested cursor and viewer header showing a bot identity (name + circular avatar)

## Roadmap

- Verify grim vs PipeWire vs wf-recorder on Hyprland 0.57
- WebRTC if a nested capture path can feed it with lower latency than MJPEG
- Private AT-SPI bus that cannot steal the host portal
- OAuth pairing like T3 Code
- Record the placeholder screenshots and GIF

## Proposed upstream PRs

Not opened from this repo:

1. Native JPEG screenshots in agentdesk
2. `screenshot: false` so grim is skipped, not just omitted
3. Upstream `batch` with one settle
4. Keep PNG for `zoom`

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install ruff pytest pillow
.venv/bin/ruff check .
.venv/bin/pytest -q
.venv/bin/python scripts/bench.py
```

## Credit

Nested desktop, roles, and stdio MCP: [enricofranke/omarchy-computer-use](https://github.com/enricofranke/omarchy-computer-use) (MIT). Interaction goals inspired by [OpenAI Skydive](https://openai.com/index/meet-skydive/).

## License

MIT
