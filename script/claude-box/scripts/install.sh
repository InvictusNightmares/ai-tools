#!/usr/bin/env bash
# Claude Box - Idempotent macOS Installer
# 1. Installs ~/.local/bin/{claude-box,claude-box-ctl,claude-box-check}
# 2. Initializes ~/.config/claude-box/instances/main (never overwrites existing private configs)
# 3. Checks OrbStack / Docker CLI availability
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.orbstack/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BIN_DIR="$HOME/.local/bin"

echo "=== [1/3] Setting executable permissions & linking ~/.local/bin commands ==="
mkdir -p "$BIN_DIR"
chmod +x \
  "${REPO_DIR}/bin/claude-box" \
  "${REPO_DIR}/bin/claude-box-ctl" \
  "${REPO_DIR}/bin/claude-box-check" \
  "${REPO_DIR}/scripts/render-config.py" \
  "${REPO_DIR}/scripts/watchdog.py" \
  "${REPO_DIR}/scripts/install.sh" \
  "${REPO_DIR}/scripts/uninstall.sh" \
  "${REPO_DIR}/docker/net/net-entrypoint.sh"

ln -sf "${REPO_DIR}/bin/claude-box" "${BIN_DIR}/claude-box"
ln -sf "${REPO_DIR}/bin/claude-box-ctl" "${BIN_DIR}/claude-box-ctl"
ln -sf "${REPO_DIR}/bin/claude-box-check" "${BIN_DIR}/claude-box-check"
echo "  Linked: ${BIN_DIR}/{claude-box,claude-box-ctl,claude-box-check}"

echo "=== [2/3] Checking Docker runtime (OrbStack recommended) ==="
if command -v docker >/dev/null 2>&1; then
  if docker info >/dev/null 2>&1; then
    echo "  Docker daemon is reachable."
  else
    echo "  NOTE: docker CLI found, but daemon is not running. Launch OrbStack before building/starting."
  fi
else
  echo "  NOTE: docker CLI not found yet. Install OrbStack via:"
  echo "        brew install --cask orbstack"
fi

echo "=== [3/3] Initializing default private instance ('main') ==="
"${REPO_DIR}/bin/claude-box-ctl" init main
