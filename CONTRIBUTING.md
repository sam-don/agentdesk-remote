# Contributing

Thanks for helping with agentdesk-remote.

## Scope

This repo is the remote wrapper around [enricofranke/omarchy-computer-use](https://github.com/enricofranke/omarchy-computer-use). Compositor, roles, and the stdio MCP server stay upstream. HTTP, auth, live view, and remote latency knobs live here.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install ruff pytest pillow
.venv/bin/ruff check .
.venv/bin/pytest -q
```

## Pull requests

- Keep PRs stacked by milestone when a change depends on an earlier branch.
- Do not commit tokens, cookies, or laptop hostnames with credentials.
- Do not add Funnel, public tunnels, or a non-loopback bind.
- Label any benchmark as measured on a named host, or as estimated.

## Security reports

Do not file a public issue with a live token or a way to reach someone else's sandbox. Rotate the token and open a private report with the maintainer.
