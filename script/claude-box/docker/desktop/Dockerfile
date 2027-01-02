# Claude Box - Isolated Desktop Image (native linux/arm64, also builds on amd64)
# Base: LinuxServer.io webtop Debian XFCE (Selkies web desktop)
# Installed: official claude-desktop apt package (GPG verified), Chromium (or Chrome on amd64),
#            standard Western + Noto CJK display fonts (ZERO Chinese IME, ZERO zh_* locales),
#            US keyboard layout, GNOME keyring, and core developer CLI tools.
ARG BASE_IMAGE=lscr.io/linuxserver/webtop:debian-xfce-51e92fb6-ls231@sha256:a7c5bbc1e58740703f8cd317eaa3a2b019d611f9c99520c7928752a36ec48531
FROM ${BASE_IMAGE}

ARG CLAUDE_KEY_FPR=31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE
ARG CLAUDE_DESKTOP_VERSION=
ARG CHROMIUM_VERSION=
ARG FIREFOX_VERSION=

ENV TZ=America/Los_Angeles \
    LANG=en_US.UTF-8 \
    LC_ALL=en_US.UTF-8 \
    LANGUAGE=en_US:en

RUN set -eux; \
    printf 'Acquire::Retries "5";\nAcquire::http::Pipeline-Depth "0";\n' > /etc/apt/apt.conf.d/80retries; \
    retry() { n=0; until "$@"; do n=$((n+1)); [ "$n" -ge 3 ] && return 1; sleep 2; done; }; \
    retry apt-get update; \
    retry env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        tzdata locales \
        ca-certificates curl gnupg sudo git openssh-client jq procps iproute2 \
        python3 python3-venv ripgrep \
        fonts-liberation fonts-dejavu-core fonts-noto-cjk fontconfig \
        gnome-keyring libsecret-1-0 libsecret-tools dbus-x11 xfce4-terminal; \
    \
    # Lock system keyboard configuration strictly to standard US English (pc105 / us)
    mkdir -p /etc/default; \
    printf 'XKBMODEL="pc105"\nXKBLAYOUT="us"\nXKBVARIANT=""\nXKBOPTIONS=""\nBACKSPACE="guess"\n' > /etc/default/keyboard; \
    \
    # Generate strictly Western English locales only (ZERO CJK/Chinese locales)
    for loc in en_US.UTF-8 en_GB.UTF-8 en_AU.UTF-8 en_CA.UTF-8 en_IE.UTF-8 en_NZ.UTF-8; do \
        sed -i -E "s/^# *(${loc} UTF-8)/\1/" /etc/locale.gen; \
    done; \
    locale-gen; \
    ln -snf /usr/share/zoneinfo/America/Los_Angeles /etc/localtime; \
    echo "America/Los_Angeles" > /etc/timezone; \
    update-locale LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 LANGUAGE=en_US:en; \
    \
    # Install official Claude Desktop apt repository with GPG fingerprint verification
    retry curl -fsSLo /usr/share/keyrings/claude-desktop-archive-keyring.asc \
        https://downloads.claude.ai/claude-desktop/key.asc; \
    gpg --show-keys --with-colons /usr/share/keyrings/claude-desktop-archive-keyring.asc \
        | grep -q "fpr:::::::::${CLAUDE_KEY_FPR}:"; \
    echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/claude-desktop-archive-keyring.asc] https://downloads.claude.ai/claude-desktop/apt/stable stable main" \
        > /etc/apt/sources.list.d/claude-desktop.list; \
    retry apt-get update; \
    CLAUDE_PKG="claude-desktop${CLAUDE_DESKTOP_VERSION:+=${CLAUDE_DESKTOP_VERSION}}"; \
    retry env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$CLAUDE_PKG"; \
    \
    # Browser for OAuth / account auth: Chromium on arm64 (Chrome stable if available on amd64)
    ARCH="$(dpkg --print-architecture)"; \
    CHROMIUM_PKG="chromium${CHROMIUM_VERSION:+=${CHROMIUM_VERSION}}"; \
    if [ "$ARCH" = "amd64" ] && [ -z "$CHROMIUM_VERSION" ]; then \
        retry curl -fsSL https://dl.google.com/linux/linux_signing_key.pub \
            | gpg --dearmor -o /usr/share/keyrings/google-chrome.gpg; \
        echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" \
            > /etc/apt/sources.list.d/google-chrome.list; \
        retry apt-get update; \
        retry env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends google-chrome-stable \
            || retry env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$CHROMIUM_PKG"; \
    else \
        retry env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$CHROMIUM_PKG"; \
    fi; \
    \
    # Secondary isolated browser: Firefox ESR (pure English, no zh_* l10n packs)
    FIREFOX_PKG="firefox-esr${FIREFOX_VERSION:+=${FIREFOX_VERSION}}"; \
    retry env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$FIREFOX_PKG"; \
    \
    # Record exact installed application versions for auditability
    { \
      echo "built_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"; \
      echo "arch=${ARCH}"; \
      echo "claude_desktop=$(dpkg-query -W -f='${Version}' claude-desktop 2>/dev/null || echo none)"; \
      echo "chromium=$(dpkg-query -W -f='${Version}' chromium 2>/dev/null || echo none)"; \
      echo "google_chrome=$(dpkg-query -W -f='${Version}' google-chrome-stable 2>/dev/null || echo none)"; \
      echo "firefox_esr=$(dpkg-query -W -f='${Version}' firefox-esr 2>/dev/null || echo none)"; \
    } > /etc/claude-box-build-manifest.txt; \
    chmod 444 /etc/claude-box-build-manifest.txt; \
    \
    # Defensive purge of any Chinese IME packages if present in base image
    apt-get purge -y '*fcitx*' '*ibus*' '*rime*' '*scim*' 2>/dev/null || true; \
    fc-cache -f >/dev/null 2>&1 || true; \
    # Remove any build-time apt proxy files & clean apt cache
    rm -f /etc/apt/apt.conf.d/99proxy; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/*

# Preserve base webtop startwm.sh and install our clean-environment wrapper
RUN test -f /defaults/startwm.sh && mv /defaults/startwm.sh /defaults/startwm.base.sh

COPY root/ /
RUN find /custom-cont-init.d /usr/local/bin /usr/local/lib/no-auto-browser /defaults/startwm.sh -type f \
        -exec sed -i 's/\r$//' {} + -exec chmod 755 {} + && \
    ln -sf /usr/local/lib/no-auto-browser/no-auto-open /usr/local/lib/no-auto-browser/xdg-open && \
    ln -sf /usr/local/lib/no-auto-browser/no-auto-open /usr/local/lib/no-auto-browser/exo-open && \
    chmod 644 /usr/local/lib/region.sh
