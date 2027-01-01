#!/usr/bin/env bash
# Install agentdesk-remote into the current user's home. No sudo.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="${HOME}/.local/share/agentdesk-remote"
BIN_DIR="${HOME}/.local/bin"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/agentdesk-remote"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
TOKEN_FILE="${CONFIG_DIR}/token"

if [[ "$(id -u)" -eq 0 ]]; then
  echo "install.sh: run as the Hyprland session user, not root" >&2
  exit 1
fi

mkdir -p "$PREFIX" "$BIN_DIR" "$CONFIG_DIR" "$SYSTEMD_DIR"

rm -rf "${PREFIX}/agentdesk_remote" "${PREFIX}/bin"
cp -a "${ROOT}/agentdesk_remote" "${PREFIX}/"
cp -a "${ROOT}/bin" "${PREFIX}/"
install -m 755 "${ROOT}/bin/agentdesk-remote" "${BIN_DIR}/agentdesk-remote"

# Point the installed launcher at the copied package.
cat > "${BIN_DIR}/agentdesk-remote" <<EOF
#!/usr/bin/env python3
import sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, "${PREFIX}")
from agentdesk_remote.cli import main
raise SystemExit(main())
EOF
chmod 755 "${BIN_DIR}/agentdesk-remote"

if [[ ! -f "$TOKEN_FILE" ]]; then
  python3 - <<PY
import secrets
from pathlib import Path
path = Path("${TOKEN_FILE}")
path.write_text(secrets.token_hex(32) + "\n", encoding="utf-8")
path.chmod(0o600)
PY
  echo "Wrote a new Bearer token to ${TOKEN_FILE} (mode 600)."
else
  chmod 600 "$TOKEN_FILE"
  echo "Keeping existing token at ${TOKEN_FILE}."
fi

if python3 -c "import PIL" >/dev/null 2>&1; then
  echo "Pillow is available for JPEG conversion."
else
  echo "Pillow is not installed. JPEG conversion will use ffmpeg or ImageMagick if present,"
  echo "otherwise screenshots stay PNG. Optional: python3 -m pip install --user pillow"
fi

install -m 644 "${ROOT}/systemd/agentdesk-mcp.service" "${SYSTEMD_DIR}/agentdesk-mcp.service"
install -m 644 "${ROOT}/systemd/agentdesk-remote.service" "${SYSTEMD_DIR}/agentdesk-remote.service"

systemctl --user daemon-reload
systemctl --user enable --now agentdesk-mcp.service agentdesk-remote.service
# enable --now does not restart a service that is already running, so upgrades
# would keep serving the old code.
systemctl --user restart agentdesk-mcp.service agentdesk-remote.service

echo
echo "agentdesk-remote is installed for user $(id -un)."
echo "HTTP listens on 127.0.0.1:8765 only."
echo
echo "Publish on the tailnet (do not use Funnel; do not replace / or /mcp):"
echo "  tailscale serve --bg --set-path=/agentdesk http://127.0.0.1:8765"
echo
echo "Remote MCP URL:"
echo "  https://<laptop>.<tailnet>.ts.net/agentdesk/mcp"
echo "Live viewer:"
echo "  https://<laptop>.<tailnet>.ts.net/agentdesk/"
echo "Send header:"
echo "  Authorization: Bearer <contents of ${TOKEN_FILE}>"
echo
echo "Token file (do not paste into chat): ${TOKEN_FILE}"
echo "Never run tailscale funnel."
