#!/usr/bin/env python3
"""Claude Box - Private Configuration Renderer & Fail-Closed Invariant Validator.

Validates per-instance instance.env + sing-box.json against strict anti-leak invariants:
  - No unreplaced placeholders in live validation mode
  - Literal IPv4 for RELAY_IP, EXPECTED_ISP_IP, and every sing-box server/peer address
  - Exact consistency between instance.env (RELAY_IP/RELAY_PORT) and sing-box front-hop
  - Zero domestic DNS resolvers, zero DIRECT/selector/urltest outbounds, zero IPv6/UDP pass-through
  - Mandatory default_mark=666 (0x29a) matching net-entrypoint.sh nftables single-destination lock
  - Mandatory STRICT_EXIT_IP_CHECK=1 and WATCHDOG_ENABLED=1
  - Clean randomized realistic BOX_HOSTNAME (no project/brand/generic-default fingerprints)

Renders runtime.env (for docker compose) and LaunchAgent plist for the instance watchdog.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import secrets
import shlex
import sys
from pathlib import Path

ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
ARRAY_START_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\((.*)$")
PLACEHOLDER_RE = re.compile(r"<[A-Z0-9_]+>")
INSTANCE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
HOSTNAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,31}$")
MOUNT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

FORBIDDEN_DNS_SERVERS = {
    "223.5.5.5",
    "223.6.6.6",
    "119.29.29.29",
    "119.28.28.28",
    "114.114.114.114",
    "114.114.115.115",
    "180.76.76.76",
    "1.2.4.8",
    "dns.alidns.com",
    "doh.pub",
    "dot.pub",
    "dns.pub",
}

FORBIDDEN_OUTBOUND_TYPES = {"direct", "selector", "urltest"}

FORBIDDEN_HOSTNAMES = {
    "localhost",
    "debian",
    "debian-desktop",
    "ubuntu",
    "claude",
    "claude-box",
    "claudebox",
    "goldcage",
    "webtop",
}

UNSUPPORTED_COUNTRIES = {
    "CN", "HK", "MO", "RU", "BY", "IR", "KP", "CU", "SY", "VE",
    "MM", "AF", "SD", "SS", "SO", "LY", "YE", "ER", "CF", "CD", "ML", "NI",
}

DEFAULT_SINGBOX_BASE = "ghcr.io/sagernet/sing-box:v1.14.13@sha256:1a70a8100855b246cbb83194608c3f00053a534b22e0de1e0447a9e7422dc2c6"
DEFAULT_WEBTOP_BASE = "lscr.io/linuxserver/webtop:debian-xfce-51e92fb6-ls231@sha256:a7c5bbc1e58740703f8cd317eaa3a2b019d611f9c99520c7928752a36ec48531"

HOST_PREFIXES = (
    "alex", "emma", "liam", "maya", "noah", "olivia", "ethan", "chloe",
    "lucas", "grace", "henry", "claire", "owen", "nora", "caleb", "hannah",
    "mason", "audrey", "logan", "stella", "ryan", "zoey", "dylan", "alice",
)
HOST_SUFFIXES = (
    "desktop", "workstation", "studio", "pc", "linux", "office", "dev", "home",
)


def generate_realistic_hostname() -> str:
    prefix = secrets.choice(HOST_PREFIXES)
    suffix = secrets.choice(HOST_SUFFIXES)
    num = secrets.randbelow(90) + 10
    return f"{prefix}-{suffix}-{num}"


def _expand_home(val: str) -> str:
    home = str(Path.home())
    val = val.replace("$HOME", home).replace("${HOME}", home)
    if val == "~" or val.startswith("~/"):
        val = os.path.expanduser(val)
    return val


def _find_unquoted_array_close(text: str) -> int:
    in_single = False
    in_double = False
    escape = False
    for idx, ch in enumerate(text):
        if escape:
            escape = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if in_double:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_double = False
            continue
        if ch == "\\":
            escape = True
        elif ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "#":
            break
        elif ch == ")":
            return idx
    return -1


def parse_env_file(path: Path) -> dict[str, str | list[str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}")
    cfg: dict[str, str | list[str]] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        lineno = i + 1
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        arr_m = ARRAY_START_RE.match(raw)
        if arr_m:
            key = arr_m.group(1)
            first_rest = arr_m.group(2)
            chunks: list[str] = []
            start_lineno = lineno
            cur_text = first_rest
            while True:
                close_idx = _find_unquoted_array_close(cur_text)
                if close_idx >= 0:
                    chunks.append(cur_text[:close_idx])
                    trailing = cur_text[close_idx + 1 :].strip()
                    if trailing and not trailing.startswith("#"):
                        raise ValueError(f"{path}:{i + 1}: unexpected trailing content after array close for {key}")
                    break
                chunks.append(cur_text)
                i += 1
                if i >= len(lines):
                    raise ValueError(f"{path}:{start_lineno}: unclosed array for {key}")
                cur_text = lines[i]
            body = "\n".join(chunks)
            try:
                tokens = shlex.split(body, comments=True, posix=True)
            except ValueError as exc:
                raise ValueError(f"{path}:{start_lineno}: invalid array syntax for {key}: {exc}") from exc
            cfg[key] = [_expand_home(tok) for tok in tokens]
            i += 1
            continue

        m = ENV_LINE_RE.match(raw)
        if not m:
            raise ValueError(f"{path}:{lineno}: invalid config line")
        key, val = m.group(1), m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        elif "#" in val:
            val = val.split("#", 1)[0].strip()
        cfg[key] = _expand_home(val)
        i += 1
    return cfg


FORBIDDEN_IP_NETS = (
    ipaddress.ip_network("198.18.0.0/15"),   # Clash / Mihomo Fake-IP (RFC 2544)
    ipaddress.ip_network("10.0.0.0/8"),      # RFC 1918
    ipaddress.ip_network("172.16.0.0/12"),   # RFC 1918
    ipaddress.ip_network("192.168.0.0/16"),  # RFC 1918
    ipaddress.ip_network("100.64.0.0/10"),   # CGNAT / Tailscale
    ipaddress.ip_network("127.0.0.0/8"),     # Loopback
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local
    ipaddress.ip_network("0.0.0.0/8"),       # Unspecified
)


def _validate_ipv4(name: str, val: str) -> str:
    if not val or PLACEHOLDER_RE.search(val):
        raise ValueError(f"{name} is empty or still contains a placeholder: {val!r}")
    try:
        ip_obj = ipaddress.ip_address(val)
    except ValueError as exc:
        raise ValueError(f"{name} must be a literal IPv4 address: {exc}") from exc
    if ip_obj.version != 4:
        raise ValueError(f"{name} must be IPv4 (got IPv6: {val!r})")
    if ip_obj.is_multicast or any(ip_obj in net for net in FORBIDDEN_IP_NETS):
        raise ValueError(
            f"{name}={val!r} is a non-public or Clash Fake-IP (198.18.0.0/15) address; "
            "resolve the real public IPv4 via DoH instead of ping/dig under TUN Fake-IP"
        )
    return str(ip_obj)


def _validate_single_code_dir(raw_path: str, label: str = "CODE_DIR", allow_placeholders: bool = False) -> str:
    if not raw_path or not raw_path.strip():
        raise ValueError(f"{label} must be set (dedicated workspace or specific project directory)")
    raw_path = raw_path.strip()
    if any(ch in raw_path for ch in ("\n", "\r", "\t", "\x00")):
        raise ValueError(f"{label}={raw_path!r} contains forbidden control characters")
    if not allow_placeholders and PLACEHOLDER_RE.search(raw_path):
        raise ValueError(f"{label} still contains a placeholder: {raw_path!r}")
    expanded = _expand_home(raw_path)
    if not os.path.isabs(expanded):
        raise ValueError(f"{label}={raw_path!r} must be an absolute path")
    resolved = os.path.realpath(expanded)
    home = os.path.realpath(str(Path.home()))
    forbidden = {
        "/",
        "/Users",
        "/etc",
        "/var",
        "/private",
        home,
        os.path.join(home, "Desktop"),
        os.path.join(home, "Documents"),
        os.path.join(home, "Downloads"),
        os.path.join(home, "Library"),
        os.path.join(home, ".ssh"),
        os.path.join(home, ".config"),
    }
    if resolved in forbidden:
        raise ValueError(
            f"{label}={raw_path!r} is too broad or sensitive; mount a dedicated workspace "
            "(e.g. $HOME/Github/workspace) or specific project directories"
        )
    for sensitive in (os.path.join(home, ".ssh"), os.path.join(home, ".config"), os.path.join(home, "Library")):
        if resolved.startswith(sensitive + os.sep):
            raise ValueError(f"{label}={raw_path!r} must not mount inside sensitive directory {sensitive}")
    return resolved


def _parse_code_dir_entry(raw_entry: str, default_alias: str | None = None, allow_placeholders: bool = False) -> tuple[str, str]:
    entry = raw_entry.strip()
    if not entry:
        raise ValueError("CODE_DIRS entry must not be empty")
    if ":" in entry:
        host_part, alias = entry.rsplit(":", 1)
        alias = alias.strip()
        if not alias or alias in (".", "..") or not MOUNT_NAME_RE.match(alias):
            raise ValueError(
                f"Invalid mount alias {alias!r} in CODE_DIRS entry {raw_entry!r}; "
                "use [A-Za-z0-9._-] starting with alphanumeric"
            )
    else:
        host_part = entry
        alias = default_alias or ""

    resolved_host = _validate_single_code_dir(host_part, label="CODE_DIRS", allow_placeholders=allow_placeholders)
    if not alias:
        base = os.path.basename(resolved_host.rstrip("/"))
        if not base or base in (".", "..") or not MOUNT_NAME_RE.match(base):
            raise ValueError(
                f"Cannot derive safe mount name from {raw_entry!r}; "
                "specify an explicit alias like '/path/to/dir:project-name'"
            )
        alias = base
    return resolved_host, f"/workspace/{alias}"


def _validate_code_mounts(
    cfg: dict[str, str | list[str]],
    allow_placeholders: bool = False,
) -> list[tuple[str, str]]:
    mounts: list[tuple[str, str]] = []
    if "CODE_DIRS" in cfg:
        raw_dirs = cfg["CODE_DIRS"]
        if isinstance(raw_dirs, str):
            raw_list = [x for x in shlex.split(raw_dirs, comments=False, posix=True) if x.strip()]
        else:
            raw_list = list(raw_dirs)
        if not raw_list:
            raise ValueError("CODE_DIRS must contain at least one directory")
        for item in raw_list:
            mounts.append(_parse_code_dir_entry(item, default_alias=None, allow_placeholders=allow_placeholders))
    else:
        raw_single = cfg.get("CODE_DIR", str(Path.home() / "Github/workspace"))
        if isinstance(raw_single, list):
            raise ValueError("CODE_DIR must be a single path string (use CODE_DIRS=(...) for multiple directories)")
        single_val = raw_single.strip()
        if ":" in single_val:
            mounts.append(_parse_code_dir_entry(single_val, default_alias=None, allow_placeholders=allow_placeholders))
        else:
            resolved_host = _validate_single_code_dir(single_val, label="CODE_DIR", allow_placeholders=allow_placeholders)
            mounts.append((resolved_host, "/workspace/code"))

    seen_targets: dict[str, str] = {}
    seen_hosts: list[tuple[str, str]] = []
    for host_path, target_path in mounts:
        if target_path in seen_targets:
            raise ValueError(
                f"Duplicate container mount target {target_path!r} for {host_path!r} and {seen_targets[target_path]!r}; "
                "add an explicit ':custom-name' alias to disambiguate"
            )
        seen_targets[target_path] = host_path

        for prev_host, _ in seen_hosts:
            if host_path == prev_host:
                raise ValueError(f"Duplicate host directory in CODE_DIRS: {host_path!r}")
            if host_path.startswith(prev_host + os.sep) or prev_host.startswith(host_path + os.sep):
                raise ValueError(
                    f"Overlapping/nested host directories are forbidden in CODE_DIRS: {prev_host!r} and {host_path!r}"
                )
        seen_hosts.append((host_path, target_path))

    return mounts


def _validate_pinned_image(name: str, val: str) -> str:
    s = val.strip()
    if not s:
        raise ValueError(f"{name} must not be empty")
    if not re.search(r"@sha256:[0-9a-f]{64}$", s):
        raise ValueError(
            f"{name}={s!r} must be pinned by immutable @sha256:<64-hex-digest> (mutable tags are forbidden)"
        )
    return s


def _cfg_str(cfg: dict[str, str | list[str]], key: str, default: str = "") -> str:
    val = cfg.get(key, default)
    if isinstance(val, list):
        raise ValueError(f"{key} must be a scalar string, not an array")
    return val.strip()


def validate_instance_env(cfg: dict[str, str | list[str]], allow_placeholders: bool = False) -> dict[str, object]:
    instance = _cfg_str(cfg, "INSTANCE_NAME", "main")
    if not INSTANCE_RE.match(instance):
        raise ValueError(f"Invalid INSTANCE_NAME: {instance!r}")

    hostname = _cfg_str(cfg, "BOX_HOSTNAME", "").lower()
    if not allow_placeholders:
        if not hostname or PLACEHOLDER_RE.search(hostname) or not HOSTNAME_RE.match(hostname):
            raise ValueError(f"Invalid BOX_HOSTNAME: {hostname!r}")
        if hostname in FORBIDDEN_HOSTNAMES or "claude" in hostname or "goldcage" in hostname:
            raise ValueError(f"BOX_HOSTNAME must be a realistic non-fingerprinted name, got: {hostname!r}")

    port_str = _cfg_str(cfg, "DESKTOP_PORT", "13000")
    if not port_str.isdigit() or not (1024 <= int(port_str) <= 65535):
        raise ValueError(f"DESKTOP_PORT must be in 1024..65535, got {port_str!r}")
    desktop_port = int(port_str)

    default_vol = "claude-box" if instance == "main" else f"claude-box-{instance}"
    data_volume = _cfg_str(cfg, "DATA_VOLUME", default_vol)
    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}$", data_volume):
        raise ValueError(f"Invalid DATA_VOLUME: {data_volume!r}")

    code_mounts = _validate_code_mounts(cfg, allow_placeholders=allow_placeholders)
    code_dir = code_mounts[0][0]
    default_workspace_cwd = code_mounts[0][1] if len(code_mounts) == 1 else "/workspace"

    platform = _cfg_str(cfg, "CONTAINER_PLATFORM", "linux/arm64")
    if platform not in ("linux/arm64", "linux/amd64"):
        raise ValueError(f"CONTAINER_PLATFORM must be linux/arm64 or linux/amd64, got {platform!r}")

    singbox_base = _validate_pinned_image(
        "SINGBOX_BASE_IMAGE",
        _cfg_str(cfg, "SINGBOX_BASE_IMAGE", DEFAULT_SINGBOX_BASE),
    )
    webtop_base = _validate_pinned_image(
        "WEBTOP_BASE_IMAGE",
        _cfg_str(cfg, "WEBTOP_BASE_IMAGE", DEFAULT_WEBTOP_BASE),
    )

    relay_transport = _cfg_str(cfg, "RELAY_TRANSPORT", "tcp").lower()
    if relay_transport not in ("tcp", "udp"):
        raise ValueError(f"RELAY_TRANSPORT must be 'tcp' or 'udp', got {relay_transport!r}")

    for mandatory in ("STRICT_EXIT_IP_CHECK", "WATCHDOG_ENABLED"):
        if _cfg_str(cfg, mandatory, "1") != "1":
            raise ValueError(f"{mandatory} must remain 1 for fail-closed operation")

    interval_str = _cfg_str(cfg, "WATCHDOG_INTERVAL_SECONDS", "60")
    if not interval_str.isdigit() or int(interval_str) < 30:
        raise ValueError(f"WATCHDOG_INTERVAL_SECONDS must be >= 30, got {interval_str!r}")

    threshold_str = _cfg_str(cfg, "WATCHDOG_FAIL_THRESHOLD", "1")
    if not threshold_str.isdigit() or int(threshold_str) < 1:
        raise ValueError(f"WATCHDOG_FAIL_THRESHOLD must be >= 1, got {threshold_str!r}")

    lock_country = _cfg_str(cfg, "LOCK_COUNTRY", "auto")
    if lock_country.lower() != "auto" and lock_country.upper() in UNSUPPORTED_COUNTRIES:
        raise ValueError(f"LOCK_COUNTRY={lock_country!r} is unsupported by Claude")

    relay_ip = _cfg_str(cfg, "RELAY_IP", "")
    relay_port_str = _cfg_str(cfg, "RELAY_PORT", "")
    expected_isp_ip = _cfg_str(cfg, "EXPECTED_ISP_IP", "")
    relay_port = 0

    if not allow_placeholders:
        relay_ip = _validate_ipv4("RELAY_IP", relay_ip)
        expected_isp_ip = _validate_ipv4("EXPECTED_ISP_IP", expected_isp_ip)
        if not relay_port_str.isdigit() or not (1 <= int(relay_port_str) <= 65535):
            raise ValueError(f"RELAY_PORT must be in 1..65535, got {relay_port_str!r}")
        relay_port = int(relay_port_str)
    elif relay_port_str.isdigit():
        relay_port = int(relay_port_str)

    project_prefix = "claude-box" if instance == "main" else f"claude-box-{instance}"
    return {
        "INSTANCE_NAME": instance,
        "PROJECT_PREFIX": project_prefix,
        "BOX_HOSTNAME": hostname or "alex-desktop-42",
        "DESKTOP_PORT": desktop_port,
        "DATA_VOLUME": data_volume,
        "CODE_DIR": code_dir,
        "CODE_MOUNTS": code_mounts,
        "DEFAULT_WORKSPACE_CWD": default_workspace_cwd,
        "CONTAINER_PLATFORM": platform,
        "NET_IMAGE": _cfg_str(cfg, "NET_IMAGE", "claude-box-net:arm64"),
        "DESKTOP_IMAGE": _cfg_str(cfg, "DESKTOP_IMAGE", "claude-box-desktop:arm64"),
        "SINGBOX_BASE_IMAGE": singbox_base,
        "WEBTOP_BASE_IMAGE": webtop_base,
        "MEM_LIMIT": _cfg_str(cfg, "MEM_LIMIT", "6g"),
        "BOX_SCALE": _cfg_str(cfg, "BOX_SCALE", "2"),
        "BOX_FPS": _cfg_str(cfg, "BOX_FPS", "60"),
        "BOX_VIDEO_CRF": _cfg_str(cfg, "BOX_VIDEO_CRF", "18"),
        "RELAY_IP": relay_ip,
        "RELAY_PORT": relay_port,
        "RELAY_TRANSPORT": relay_transport,
        "EXPECTED_ISP_IP": expected_isp_ip,
        "LOCK_COUNTRY": lock_country,
        "LOCK_TZ": _cfg_str(cfg, "LOCK_TZ", "auto"),
        "LOCK_CITY": _cfg_str(cfg, "LOCK_CITY", ""),
        "LOCK_LANG": _cfg_str(cfg, "LOCK_LANG", "auto"),
        "BUILD_HTTP_PROXY": _cfg_str(cfg, "BUILD_HTTP_PROXY", ""),
        "WATCHDOG_INTERVAL_SECONDS": int(interval_str),
        "WATCHDOG_FAIL_THRESHOLD": int(threshold_str),
    }


def _check_literal_ipv4(val: object, label: str, errors: list[str]) -> str | None:
    if not isinstance(val, str) or not val.strip():
        errors.append(f"{label} must be a non-empty literal IPv4 string")
        return None
    s = val.strip()
    if PLACEHOLDER_RE.search(s):
        errors.append(f"{label} still contains placeholder: {s}")
        return None
    try:
        ip_obj = ipaddress.ip_address(s)
    except ValueError:
        errors.append(f"{label} must be a literal IPv4 address (domains forbidden to prevent local DNS bootstrap): {s}")
        return None
    if ip_obj.version != 4:
        errors.append(f"{label} must be IPv4, got IPv6: {s}")
        return None
    if ip_obj.is_multicast or any(ip_obj in net for net in FORBIDDEN_IP_NETS):
        errors.append(f"{label} must be a real public IPv4 (got private/Fake-IP: {s})")
        return None
    return str(ip_obj)


def validate_singbox_json(
    json_path: Path,
    relay_ip: str = "",
    relay_port: int = 0,
    relay_transport: str = "tcp",
) -> list[str]:
    """Validate strict single-exit, zero-leak, zero-domestic-DNS invariants on sing-box.json."""
    errors: list[str] = []
    if not json_path.is_file():
        return [f"sing-box config file not found: {json_path}"]

    raw_text = json_path.read_text(encoding="utf-8")
    placeholders = sorted(set(PLACEHOLDER_RE.findall(raw_text)))
    if placeholders:
        errors.append(f"Unreplaced placeholders in {json_path}: {', '.join(placeholders)}")

    try:
        doc = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return [f"Invalid JSON in {json_path}: {exc}"]

    if not isinstance(doc, dict):
        return [f"{json_path} top-level JSON must be an object"]

    # 1. DNS invariants: ipv4_only, remote over tunnel, zero domestic DNS servers
    dns = doc.get("dns")
    if not isinstance(dns, dict):
        errors.append("dns section is required")
    else:
        if dns.get("strategy") != "ipv4_only":
            errors.append("dns.strategy must be 'ipv4_only'")
        if dns.get("final") != "remote":
            errors.append("dns.final must be 'remote'")
        servers = dns.get("servers")
        if not isinstance(servers, list) or not servers:
            errors.append("dns.servers must be a non-empty list")
        else:
            has_remote = False
            for srv in servers:
                if not isinstance(srv, dict):
                    errors.append("dns.servers entry must be an object")
                    continue
                s_addr = str(srv.get("server", "")).strip().lower()
                if s_addr in FORBIDDEN_DNS_SERVERS or any(d in s_addr for d in FORBIDDEN_DNS_SERVERS):
                    errors.append(f"Forbidden domestic DNS server in sing-box config: {s_addr}")
                if srv.get("type") == "hosts":
                    errors.append("hosts DNS server is unnecessary and forbidden in zero-host-access mode")
                if srv.get("tag") == "remote":
                    has_remote = True
                    if srv.get("type") != "https":
                        errors.append("dns server 'remote' must use encrypted DoH (type: 'https')")
                    if srv.get("detour") != "isp-exit":
                        errors.append("dns server 'remote' must detour through 'isp-exit'")
                    _check_literal_ipv4(srv.get("server"), "dns server 'remote'.server", errors)
                elif srv.get("detour") not in ("isp-exit", "front-proxy"):
                    errors.append(f"All DNS servers must detour through tunnel (bad server: {srv.get('tag')!r})")
            if not has_remote:
                errors.append("dns.servers must define a 'remote' DoH server")

    # 2. Inbound invariants: strictly single tun0 with auto_route + strict_route
    inbounds = doc.get("inbounds")
    if not isinstance(inbounds, list) or len(inbounds) != 1:
        errors.append("inbounds must contain ONLY 1 tun inbound")
    else:
        inb = inbounds[0]
        if not isinstance(inb, dict) or inb.get("type") != "tun":
            errors.append("inbound must have type='tun'")
        else:
            if inb.get("interface_name") != "tun0":
                errors.append("tun inbound interface_name must be 'tun0'")
            if inb.get("auto_route") is not True or inb.get("strict_route") is not True:
                errors.append("tun inbound must set auto_route=true and strict_route=true")

    # 3. Outbounds & endpoints invariants:
    #    Mode A: outbounds=[isp-exit], endpoints=[]
    #    Mode B (future L3 WG): outbounds=[front-proxy], endpoints=[wireguard isp-exit detour=front-proxy]
    outbounds = doc.get("outbounds") or []
    endpoints = doc.get("endpoints") or []
    if not isinstance(outbounds, list) or not isinstance(endpoints, list):
        errors.append("outbounds and endpoints must be arrays")
        return errors

    for item in [*outbounds, *endpoints]:
        if not isinstance(item, dict):
            errors.append("outbound/endpoint entry must be an object")
            continue
        t = str(item.get("type", "")).lower()
        if t in FORBIDDEN_OUTBOUND_TYPES:
            errors.append(f"Outbound type {t!r} is forbidden in single-exit fail-closed config")

    front_hop: dict | None = None
    if len(outbounds) == 1 and len(endpoints) == 0:
        ob = outbounds[0]
        if ob.get("tag") != "isp-exit":
            errors.append(f"Single-hop outbound tag must be 'isp-exit', got {ob.get('tag')!r}")
        if relay_transport == "tcp" and ob.get("network") != "tcp":
            errors.append("Single-hop TCP outbound must explicitly set network='tcp' (no UDP relay)")
        front_hop = ob
    elif len(outbounds) == 1 and len(endpoints) == 1:
        ob = outbounds[0]
        ep = endpoints[0]
        if ob.get("tag") != "front-proxy":
            errors.append(f"Two-hop WireGuard mode requires outbound tag='front-proxy', got {ob.get('tag')!r}")
        if ep.get("type") != "wireguard" or ep.get("tag") != "isp-exit":
            errors.append("Two-hop mode requires a wireguard endpoint with tag='isp-exit'")
        if ep.get("detour") != "front-proxy":
            errors.append("WireGuard endpoint 'isp-exit' must set detour='front-proxy'")
        peers = ep.get("peers")
        if not isinstance(peers, list) or len(peers) != 1:
            errors.append("WireGuard endpoint must contain exactly 1 peer")
        else:
            _check_literal_ipv4(peers[0].get("address"), "wireguard peer.address", errors)
        front_hop = ob
    elif len(outbounds) == 0 and len(endpoints) == 1:
        ep = endpoints[0]
        if ep.get("type") != "wireguard" or ep.get("tag") != "isp-exit":
            errors.append("Direct endpoint mode requires wireguard endpoint with tag='isp-exit'")
        peers = ep.get("peers")
        if not isinstance(peers, list) or len(peers) != 1:
            errors.append("WireGuard endpoint must contain exactly 1 peer")
        else:
            p0 = peers[0]
            srv_ip = _check_literal_ipv4(p0.get("address"), "wireguard peer.address", errors)
            srv_port = p0.get("port")
            if relay_ip and srv_ip and srv_ip != relay_ip:
                errors.append(f"WireGuard peer address ({srv_ip}) does not match instance RELAY_IP ({relay_ip})")
            if relay_port and srv_port != relay_port:
                errors.append(f"WireGuard peer port ({srv_port}) does not match instance RELAY_PORT ({relay_port})")
    else:
        errors.append(
            "Config must define ONLY single-hop ['isp-exit'] outbound, "
            "direct ['isp-exit'] WireGuard endpoint, or ['front-proxy'] + WireGuard ['isp-exit']"
        )

    if front_hop is not None:
        srv_ip = _check_literal_ipv4(front_hop.get("server"), "front-hop outbound.server", errors)
        srv_port = front_hop.get("server_port")
        if not isinstance(srv_port, int) or not (1 <= srv_port <= 65535):
            errors.append(f"front-hop outbound.server_port must be integer 1..65535, got {srv_port!r}")
        if relay_ip and srv_ip and srv_ip != relay_ip:
            errors.append(
                f"sing-box front-hop server ({srv_ip}) does not match instance.env RELAY_IP ({relay_ip}); "
                "nftables kill-switch would block it"
            )
        if relay_port and isinstance(srv_port, int) and srv_port != relay_port:
            errors.append(
                f"sing-box front-hop server_port ({srv_port}) does not match instance.env RELAY_PORT ({relay_port}); "
                "nftables kill-switch would block it"
            )

    # 4. Route invariants: default_mark=666, final='isp-exit', sniff -> hijack-dns -> reject udp -> reject ::/0
    route = doc.get("route")
    if not isinstance(route, dict):
        errors.append("route section is required")
    else:
        if route.get("default_mark") != 666:
            errors.append(f"route.default_mark must be 666 (0x29a) to match nftables kill-switch, got {route.get('default_mark')!r}")
        if route.get("final") != "isp-exit":
            errors.append(f"route.final must be 'isp-exit', got {route.get('final')!r}")
        rules = route.get("rules")
        if not isinstance(rules, list):
            errors.append("route.rules must be a list")
        else:
            idx_dns = -1
            idx_udp_reject = -1
            has_sniff = False
            has_v6_reject = False
            for idx, r in enumerate(rules):
                if not isinstance(r, dict):
                    continue
                if r.get("action") == "sniff":
                    has_sniff = True
                if r.get("protocol") == "dns" and r.get("action") == "hijack-dns":
                    idx_dns = idx
                if r.get("network") == "udp" and r.get("action") == "reject":
                    idx_udp_reject = idx
                cidrs = r.get("ip_cidr")
                if isinstance(cidrs, list) and "::/0" in cidrs and r.get("action") == "reject":
                    has_v6_reject = True
                if r.get("outbound") == "direct":
                    errors.append("route.rules must never route to 'direct'")
            if not has_sniff:
                errors.append("route.rules must include {action: 'sniff'}")
            if idx_dns < 0:
                errors.append("route.rules must include {protocol: 'dns', action: 'hijack-dns'}")
            if idx_udp_reject < 0:
                errors.append("route.rules must include {network: 'udp', action: 'reject'}")
            elif idx_dns >= 0 and idx_udp_reject < idx_dns:
                errors.append("route.rules must place hijack-dns BEFORE network=udp reject")
            if not has_v6_reject:
                errors.append("route.rules must include {ip_cidr: ['::/0'], action: 'reject'}")

    return errors


def render_runtime_files(
    repo_dir: Path,
    instance_dir: Path,
    validated: dict[str, object],
    singbox_path: Path,
) -> tuple[Path, Path, Path, Path]:
    runtime_env = instance_dir / "runtime.env"
    lines = [
        "# Auto-generated by render-config.py; do not edit manually",
        f"INSTANCE_NAME={validated['INSTANCE_NAME']}",
        f"PROJECT_PREFIX={validated['PROJECT_PREFIX']}",
        f"BOX_HOSTNAME={validated['BOX_HOSTNAME']}",
        f"DESKTOP_PORT={validated['DESKTOP_PORT']}",
        f"DATA_VOLUME={validated['DATA_VOLUME']}",
        f"CODE_DIR={validated['CODE_DIR']}",
        f"DEFAULT_WORKSPACE_CWD={validated['DEFAULT_WORKSPACE_CWD']}",
        f"CONTAINER_PLATFORM={validated['CONTAINER_PLATFORM']}",
        f"NET_IMAGE={validated['NET_IMAGE']}",
        f"DESKTOP_IMAGE={validated['DESKTOP_IMAGE']}",
        f"SINGBOX_BASE_IMAGE={validated['SINGBOX_BASE_IMAGE']}",
        f"WEBTOP_BASE_IMAGE={validated['WEBTOP_BASE_IMAGE']}",
        f"MEM_LIMIT={validated['MEM_LIMIT']}",
        f"BOX_SCALE={validated['BOX_SCALE']}",
        f"BOX_FPS={validated['BOX_FPS']}",
        f"BOX_VIDEO_CRF={validated['BOX_VIDEO_CRF']}",
        f"RELAY_IP={validated['RELAY_IP']}",
        f"RELAY_PORT={validated['RELAY_PORT']}",
        f"RELAY_TRANSPORT={validated['RELAY_TRANSPORT']}",
        f"EXPECTED_ISP_IP={validated['EXPECTED_ISP_IP']}",
        f"LOCK_COUNTRY={validated['LOCK_COUNTRY']}",
        f"LOCK_TZ={validated['LOCK_TZ']}",
        f"LOCK_CITY={validated['LOCK_CITY']}",
        f"LOCK_LANG={validated['LOCK_LANG']}",
        f"BUILD_HTTP_PROXY={validated['BUILD_HTTP_PROXY']}",
        f"SINGBOX_CONFIG={singbox_path.resolve()}",
    ]
    runtime_env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(runtime_env, 0o600)

    # Render dynamic workspace bind-mounts into per-instance compose.override.yaml
    code_mounts: list[tuple[str, str]] = validated["CODE_MOUNTS"]  # type: ignore[assignment]
    override_lines = [
        "# Auto-generated by render-config.py; do not edit manually",
        "services:",
        "  desktop:",
        "    volumes:",
    ]
    for host_path, target_path in code_mounts:
        override_lines.extend([
            "      - type: bind",
            f"        source: {json.dumps(host_path)}",
            f"        target: {json.dumps(target_path)}",
        ])
    compose_override = instance_dir / "compose.override.yaml"
    compose_override.write_text("\n".join(override_lines) + "\n", encoding="utf-8")
    os.chmod(compose_override, 0o600)

    mounts_tsv = instance_dir / "mounts.tsv"
    mounts_tsv.write_text(
        "".join(f"{host_path}\t{target_path}\n" for host_path, target_path in code_mounts),
        encoding="utf-8",
    )
    os.chmod(mounts_tsv, 0o600)

    tmpl_plist = (repo_dir / "templates/local.claude-box-watchdog.plist.tmpl").read_text(encoding="utf-8")
    replacements = {
        "{{INSTANCE_NAME}}": str(validated["INSTANCE_NAME"]),
        "{{INSTANCE_DIR}}": str(instance_dir.resolve()),
        "{{REPO_DIR}}": str(repo_dir.resolve()),
        "{{HOME_DIR}}": str(Path.home()),
    }
    for k, v in replacements.items():
        tmpl_plist = tmpl_plist.replace(k, v)
    leftover = re.findall(r"\{\{[A-Z0-9_]+\}\}", tmpl_plist)
    if leftover:
        raise RuntimeError(f"Unreplaced template tokens in watchdog plist: {leftover}")

    plist_out = instance_dir / f"local.claude-box-watchdog.{validated['INSTANCE_NAME']}.plist"
    plist_out.write_text(tmpl_plist, encoding="utf-8")
    os.chmod(plist_out, 0o600)
    return runtime_env, plist_out, compose_override, mounts_tsv


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate and render Claude Box instance configs.")
    ap.add_argument("--instance-dir", help="Path to ~/.config/claude-box/instances/<name>")
    ap.add_argument("--repo-dir", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--allow-placeholders", action="store_true", help="Allow <...> placeholders (pre-ISP init check)")
    ap.add_argument("--render", action="store_true", help="Write runtime.env, compose.override.yaml, mounts.tsv, and watchdog plist")
    ap.add_argument("--print-mounts", action="store_true", help="Print resolved '<host_path>\\t<container_target>' mount lines and exit")
    ap.add_argument("--gen-hostname", action="store_true", help="Print a realistic random hostname and exit")
    args = ap.parse_args()

    if args.gen_hostname:
        print(generate_realistic_hostname())
        return 0

    if not args.instance_dir:
        ap.error("--instance-dir is required unless --gen-hostname is set")

    inst_dir = Path(args.instance_dir).resolve()
    env_path = inst_dir / "instance.env"
    sb_path = inst_dir / "sing-box.json"

    cfg = parse_env_file(env_path)
    validated = validate_instance_env(cfg, allow_placeholders=args.allow_placeholders or args.print_mounts)

    if args.print_mounts:
        for host_path, target_path in validated["CODE_MOUNTS"]:  # type: ignore[attr-defined]
            print(f"{host_path}\t{target_path}")
        return 0

    if not args.allow_placeholders:
        errs = validate_singbox_json(
            sb_path,
            relay_ip=str(validated["RELAY_IP"]),
            relay_port=int(validated["RELAY_PORT"]),  # type: ignore[arg-type]
            relay_transport=str(validated["RELAY_TRANSPORT"]),
        )
        if errs:
            print("sing-box.json invariant check FAILED:", file=sys.stderr)
            for e in errs:
                print(f"  - {e}", file=sys.stderr)
            return 2

    if args.render:
        runtime_env, plist_out, compose_override, mounts_tsv = render_runtime_files(
            Path(args.repo_dir).resolve(),
            inst_dir,
            validated,
            sb_path,
        )
        print(f"Rendered: {runtime_env}")
        print(f"Rendered: {compose_override}")
        print(f"Rendered: {mounts_tsv}")
        print(f"Rendered: {plist_out}")
    else:
        mounts_count = len(validated["CODE_MOUNTS"])  # type: ignore[arg-type]
        print(
            f"Config OK: instance={validated['INSTANCE_NAME']}, "
            f"relay={validated['RELAY_IP']}:{validated['RELAY_PORT']}/{validated['RELAY_TRANSPORT']}, "
            f"mounts={mounts_count}"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
