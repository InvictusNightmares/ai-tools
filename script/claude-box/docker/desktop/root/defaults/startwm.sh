#!/bin/bash
# Claude Box - Clean-Environment Desktop Session Wrapper
# Strips container/Selkies/LSIO/proxy/IME environment variables and applies
# the permanently locked ISP-matched timezone, pure English locale, and US keyboard.

for v in $(compgen -e); do
  case "$v" in
    SELKIES_*|LSIO_*|S6_*|BOX_*|CLAUDE_BOX_*|TITLE|PUID|PGID|START_DOCKER|VIRTUAL_ENV|DISABLE_DRI3|NVIDIA_*|FAKE_UDEV_LIB|HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|NO_PROXY|http_proxy|https_proxy|all_proxy|no_proxy|GTK_IM_MODULE|QT_IM_MODULE|XMODIFIERS)
      unset "$v" ;;
  esac
done

export HOME="/config"
export USER="abc"
export LOGNAME="abc"
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1"

LANG="en_US.UTF-8"
LC_ALL="en_US.UTF-8"
LANGUAGE="en_US:en"
# shellcheck disable=SC1091
[ -r /etc/default/locale ] && . /etc/default/locale
TZ="$(cat /etc/timezone 2>/dev/null || true)"
export LANG="${LANG:-en_US.UTF-8}"
export LC_ALL="${LC_ALL:-$LANG}"
export LANGUAGE="${LANGUAGE:-en_US:en}"
export TZ="${TZ:-America/Los_Angeles}"

clean_path=""
IFS=: read -r -a parts <<<"${PATH:-/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin}"
for p in "${parts[@]}"; do
  case "$p" in
    /lsiopy/bin|/command|/config/.local/bin|"") continue ;;
  esac
  clean_path="${clean_path:+$clean_path:}$p"
done
export PATH="/config/.local/bin${clean_path:+:$clean_path}"

# Enforce standard US English keyboard layout
setxkbmap us 2>/dev/null || true

exec /defaults/startwm.base.sh "$@"
