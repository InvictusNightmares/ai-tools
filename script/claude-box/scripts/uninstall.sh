#!/usr/bin/env bash
# Claude Box - Clean Uninstaller
# Stops running containers & watchdog LaunchAgents and removes ~/.local/bin shims.
# By default, preserves ~/.config/claude-box private configs and Docker data volumes.
# Pass --purge-private to delete ~/.config/claude-box; --purge-volumes to delete Docker volumes.
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.orbstack/bin:$PATH"

CONFIG_ROOT="${CLAUDE_BOX_CONFIG_ROOT:-$HOME/.config/claude-box}"
UID_NUM="$(id -u)"
PURGE_PRIVATE="0"
PURGE_VOLUMES="0"

for arg in "$@"; do
  case "$arg" in
    --purge-private) PURGE_PRIVATE="1" ;;
    --purge-volumes) PURGE_VOLUMES="1" ;;
    -h|--help)
      echo "Usage: scripts/uninstall.sh [--purge-private] [--purge-volumes]"
      exit 0 ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1 ;;
  esac
done

echo "=== Stopping instances & unloading watchdog LaunchAgents ==="
if [[ -d "${CONFIG_ROOT}/instances" ]]; then
  for d in "${CONFIG_ROOT}"/instances/*; do
    [[ -d "$d" ]] || continue
    name="$(basename "$d")"
    plist="$HOME/Library/LaunchAgents/local.claude-box-watchdog.${name}.plist"
    launchctl bootout "gui/${UID_NUM}/local.claude-box-watchdog.${name}" >/dev/null 2>&1 || true
    launchctl bootout "gui/${UID_NUM}" "$plist" >/dev/null 2>&1 || true
    rm -f "$plist"

    if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
      pfx="claude-box-${name}"
      [[ "$name" == "main" ]] && pfx="claude-box"
      docker rm -f "${pfx}-desktop" "${pfx}-net" "cb-${name}-desktop" "cb-${name}-net" >/dev/null 2>&1 || true
      if [[ "$PURGE_VOLUMES" == "1" ]]; then
        vol="$(awk -F= '/^DATA_VOLUME=/{gsub(/"/,"",$2); print $2}' "$d/instance.env" 2>/dev/null || echo "${pfx}")"
        docker volume rm "$vol" >/dev/null 2>&1 || true
      fi
    fi
  done
fi

echo "=== Removing ~/.local/bin symlinks ==="
rm -f "$HOME/.local/bin/claude-box" "$HOME/.local/bin/claude-box-ctl" "$HOME/.local/bin/claude-box-check"

if [[ "$PURGE_PRIVATE" == "1" ]]; then
  echo "=== Purging private config directory: ${CONFIG_ROOT} ==="
  rm -rf "$CONFIG_ROOT"
else
  echo "Preserved private configs in ${CONFIG_ROOT} (re-run with --purge-private to remove)."
fi

echo "Uninstall complete."
