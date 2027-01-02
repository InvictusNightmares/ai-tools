# Claude Box - Pinned Single-Exit Gateway Image (sing-box + explicit iproute2/netcat/nftables)
# Official ghcr.io/sagernet/sing-box only installs bash/tzdata/ca-certificates/nftables and relies
# on BusyBox for ip/nc. Pinning by version+digest and explicitly installing GNU/OpenBSD tooling
# guarantees deterministic behavior in net-entrypoint.sh.
ARG SINGBOX_BASE_IMAGE=ghcr.io/sagernet/sing-box:v1.14.13@sha256:1a70a8100855b246cbb83194608c3f00053a534b22e0de1e0447a9e7422dc2c6
FROM ${SINGBOX_BASE_IMAGE}

RUN set -eux; \
    apk add --no-cache iproute2 netcat-openbsd nftables
