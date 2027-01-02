#!/bin/sh
# Claude Box - Fail-Closed Kernel Single-Destination Kill-Switch Entrypoint
#
# Runs inside the `net` container (which owns NET_ADMIN and /dev/net/tun).
# Before sing-box starts, mounts a strict default-drop nftables ruleset on the shared
# network namespace:
#   - Outbound on eth0 permits ONLY:
#       1) established/related reply traffic (for host loopback -> port 3000 web desktop)
#       2) sing-box marked packets (0x29a) to the EXACT literal IPv4 <RELAY_IP>:<RELAY_PORT>
#          using ONLY the declared transport (tcp or udp)
#   - All other eth0 outbound traffic (other IPs, other ports, IPv6, DNS, UDP, ICMP,
#     Docker LAN, host.docker.internal) is dropped in kernel.
#   - Runs a live fail-closed probe (before tun0 exists) proving bare-network egress to
#     1.1.1.1:80 is blocked; refuses to start if nft is missing or the probe succeeds.
set -eu

die() {
  echo "[claude-box-net] FATAL: $*" >&2
  exit 1
}

command -v nft >/dev/null 2>&1 || die "nft binary not found in net image; refusing to start without kernel kill-switch"
command -v ip >/dev/null 2>&1 || die "iproute2 (ip) not found in net image"
command -v nc >/dev/null 2>&1 || die "netcat (nc) not found in net image; refusing to skip bare-net leak probe"
command -v sing-box >/dev/null 2>&1 || die "sing-box binary not found"

RELAY_IP="${RELAY_IP:-}"
RELAY_PORT="${RELAY_PORT:-}"
RELAY_TRANSPORT="${RELAY_TRANSPORT:-tcp}"
DESKTOP_INTERNAL_PORT="${DESKTOP_INTERNAL_PORT:-3000}"

# Validate literal IPv4, port, and transport strictly before touching nftables
case "$RELAY_IP" in
  ""|*[!0-9.]*) die "RELAY_IP must be a literal IPv4 address (got: ${RELAY_IP})" ;;
esac
if ! printf '%s\n' "$RELAY_IP" | awk -F. 'NF==4 && $1>=0 && $1<=255 && $2>=0 && $2<=255 && $3>=0 && $3<=255 && $4>=0 && $4<=255 { ok=1 } END { exit !ok }'; then
  die "Invalid IPv4 RELAY_IP: ${RELAY_IP}"
fi

case "$RELAY_PORT" in
  ""|*[!0-9]*) die "RELAY_PORT must be numeric (got: ${RELAY_PORT})" ;;
esac
if [ "$RELAY_PORT" -lt 1 ] || [ "$RELAY_PORT" -gt 65535 ]; then
  die "RELAY_PORT out of range: ${RELAY_PORT}"
fi

case "$RELAY_TRANSPORT" in
  tcp|udp) ;;
  *) die "RELAY_TRANSPORT must be 'tcp' or 'udp' (got: ${RELAY_TRANSPORT})" ;;
esac

case "$DESKTOP_INTERNAL_PORT" in
  ""|*[!0-9]*) die "DESKTOP_INTERNAL_PORT must be numeric" ;;
esac

ETH_IFACE="$(ip -4 route show default 2>/dev/null | awk '{for (i=1; i<=NF; i++) if ($i=="dev") { print $(i+1); exit }}')"
[ -n "$ETH_IFACE" ] || ETH_IFACE="eth0"
GATEWAY_IP="$(ip -4 route show default 2>/dev/null | awk '$2 == "via" { print $3; exit }')"
ETH_CIDR="$(ip -o -4 addr show dev "$ETH_IFACE" 2>/dev/null | awk '{print $4; exit}')"

# 1. Install strict default-drop single-destination kernel kill-switch
nft delete table inet claude_box_killswitch 2>/dev/null || true
nft -f - <<EOF
table inet claude_box_killswitch {
  chain input {
    type filter hook input priority 0; policy drop;
    iifname "lo" accept
    iifname "tun0" accept
    ct state established,related accept
    iifname "${ETH_IFACE}" tcp dport ${DESKTOP_INTERNAL_PORT} accept
  }

  chain output {
    type filter hook output priority 0; policy drop;
    oifname "lo" accept
    oifname "tun0" accept
    oifname "${ETH_IFACE}" ct state established,related accept
    oifname "${ETH_IFACE}" meta mark 0x0000029a ip daddr ${RELAY_IP} ${RELAY_TRANSPORT} dport ${RELAY_PORT} accept
  }

  chain forward {
    type filter hook forward priority 0; policy drop;
  }
}
EOF

# 2. Startup bare-network leak self-test (before tun0 exists)
if nc -z -w 2 1.1.1.1 80 >/dev/null 2>&1; then
  die "Bare-network egress self-test FAILED (1.1.1.1:80 reachable without tun0); aborting!"
fi
echo "[claude-box-net] Kernel kill-switch active on ${ETH_IFACE}: outbound locked strictly to ${RELAY_IP}:${RELAY_PORT}/${RELAY_TRANSPORT} (mark 0x29a)"

# 3. Dynamically avoid TUN subnet collision with Docker bridge & ensure bridge return traffic bypasses tun0
SRC="/etc/sing-box/config.json"
RUN_CONF="/tmp/sing-box-run.json"

prepare_runtime_config() {
  ( umask 077; sing-box format -c "$SRC" > "${RUN_CONF}.fmt" ) || die "sing-box format failed on ${SRC}"
  ( umask 077
    IFACES="$(ip -o -4 addr show)" awk -v gw="$GATEWAY_IP" -v relay="$RELAY_IP" '
      function ip2num(ip,  o) { split(ip, o, "."); return ((o[1]*256+o[2])*256+o[3])*256+o[4] }
      function overlaps(a, b,  x, y, p) {
        split(a, x, "/"); split(b, y, "/")
        p = 2 ^ (32 - ((x[2]+0 < y[2]+0) ? x[2] : y[2]))
        return int(ip2num(x[1]) / p) == int(ip2num(y[1]) / p)
      }
      function busy(c,  i) { for (i in used) if (overlaps(c, i)) return i; return "" }
      BEGIN {
        FS = "\""; cidr = "^[0-9.]+/[0-9]+$"
        n = split(ENVIRON["IFACES"], row, "\n")
        for (i = 1; i <= n; i++) {
          split(row[i], f, " ")
          if (f[2] != "tun0" && f[2] != "lo" && f[4] ~ cidr) used[f[4]] = 1
        }
        if (gw != "") used[gw "/32"] = 1
        if (relay != "") used[relay "/32"] = 1
      }
      { line[NR] = $0 }
      /^  "/ { inb = ($2 == "inbounds"); key = "" }
      inb && /^    [{]/ { tun = 0 }
      inb && /^      "/ { key = $2; if (key == "type") { tun = ($4 == "tun"); if (tun) typeAt = NR } }
      inb && tun && (key == "address" || key == "route_exclude_address") {
        v = ($0 ~ /^        "/) ? $2 : $4
        if (key == "route_exclude_address" && !exAt) exAt = NR
        if (v ~ cidr) {
          if (key == "address" && !addrAt) { addr = v; addrAt = NR }
          if (key == "route_exclude_address" && gw != "" && overlaps(v, gw "/32")) gwCovered = 1
          if (key == "route_exclude_address" && relay != "" && overlaps(v, relay "/32")) relayCovered = 1
        }
      }
      END {
        if (!addrAt) exit 1
        hit = busy(addr)
        if (hit != "") {
          n = split("10.255.255.1/30 10.0.255.1/30 172.31.255.1/30 192.168.254.1/30", pool, " ")
          for (i = 1; i <= n; i++) if (busy(pool[i]) == "") break
          if (i > n) { print "[claude-box-net] All fallback TUN subnets overlap existing interfaces" > "/dev/stderr"; exit 2 }
          sub(addr, pool[i], line[addrAt])
          changed = 1
          print "[claude-box-net] TUN subnet " addr " overlapped " hit "; using " pool[i] > "/dev/stderr"
        }
        addList = ""
        if (gw != "" && !gwCovered) addList = addList (addList != "" ? ", " : "") "\"" gw "/32\""
        if (relay != "" && !relayCovered) addList = addList (addList != "" ? ", " : "") "\"" relay "/32\""
        if (addList != "") {
          changed = 1
          if (!exAt) {
            line[typeAt] = line[typeAt] "\n      \"route_exclude_address\": [" addList "],"
          } else if (line[exAt] ~ /\[$/) {
            line[exAt] = line[exAt] "\n        " addList ","
          } else {
            match(line[exAt], /: "[^"]*"/)
            old = substr(line[exAt], RSTART + 2, RLENGTH - 2)
            sub(/: "[^"]*"/, ": [" addList ", " old "]", line[exAt])
          }
        }
        if (!changed) exit 1
        for (i = 1; i <= NR; i++) print line[i]
      }
    ' "${RUN_CONF}.fmt" > "${RUN_CONF}.new"
  ) && rc=0 || rc=$?

  if [ "$rc" -eq 0 ]; then
    sing-box check -c "${RUN_CONF}.new" || die "Adjusted runtime sing-box config failed check"
    mv "${RUN_CONF}.new" "$RUN_CONF"
    return 0
  elif [ "$rc" -eq 1 ]; then
    rm -f "${RUN_CONF}.new"
    sing-box check -c "$SRC" || die "sing-box config check failed on ${SRC}"
    return 1
  else
    die "Failed to compute collision-free TUN subnet"
  fi
}

if prepare_runtime_config; then
  exec sing-box run -c "$RUN_CONF"
else
  exec sing-box "$@"
fi
