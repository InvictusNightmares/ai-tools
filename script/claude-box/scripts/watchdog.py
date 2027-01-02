#!/usr/bin/env python3
"""Claude Box - Continuous Exit-IP Drift Circuit Breaker (Watchdog).

Probes the isolated container's live exit IP through its locked sing-box tunnel.
- Idle & non-intrusive when the instance containers are intentionally stopped.
- When running, probes configured WATCHDOG_PROBE_URLS sequentially every 60s (default).
- Exit IP drift (live IP != EXPECTED_ISP_IP) or consecutive probe failures >= threshold:
    1. Immediately inserts a high-priority nftables DROP rule on `net` container (ms cutoff)
    2. Writes persistent `watchdog.tripped` lock file
    3. Cleanly stops `desktop` and `net` containers (terminating all Claude sessions)
    4. Sends a macOS desktop notification alert
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
ARRAY_START_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\((.*)$")
PLACEHOLDER_RE = re.compile(r"<[A-Z0-9_]+>")


def _find_array_close(text: str) -> int:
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


def parse_env(path: Path) -> dict[str, str]:
    cfg: dict[str, str] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        s = raw.strip()
        if not s or s.startswith("#"):
            i += 1
            continue
        arr_m = ARRAY_START_RE.match(raw)
        if arr_m:
            rest = arr_m.group(2)
            while _find_array_close(rest) < 0:
                i += 1
                if i >= len(lines):
                    break
                rest = lines[i]
            i += 1
            continue
        m = ENV_LINE_RE.match(raw)
        if not m:
            i += 1
            continue
        k, v = m.group(1), m.group(2).strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        elif "#" in v:
            v = v.split("#", 1)[0].strip()
        v = v.replace("$HOME", str(Path.home())).replace("${HOME}", str(Path.home()))
        cfg[k] = v
        i += 1
    return cfg


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def resolve_docker_bin() -> str:
    for cand in (
        shutil.which("docker"),
        "/opt/homebrew/bin/docker",
        "/usr/local/bin/docker",
        str(Path.home() / ".orbstack/bin/docker"),
    ):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return "docker"


def run_cmd(cmd: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 124, "", str(exc)


def container_is_running(docker_bin: str, name: str) -> bool:
    rc, out, _ = run_cmd([docker_bin, "inspect", "-f", "{{.State.Running}}", name], timeout=5.0)
    return rc == 0 and out.strip().lower() == "true"


def probe_container_exit_ip(
    docker_bin: str,
    desktop_container: str,
    urls: list[str],
    timeout: float = 8.0,
) -> tuple[str | None, str]:
    last_err = "no probe URLs configured"
    max_time = str(max(2, int(timeout)))
    for url in urls:
        rc, out, err = run_cmd(
            [
                docker_bin,
                "exec",
                "-u",
                "root",
                desktop_container,
                "curl",
                "-fsSL",
                "--max-time",
                max_time,
                url,
            ],
            timeout=timeout + 4.0,
        )
        if rc == 0 and out:
            candidate = out.splitlines()[0].strip()
            try:
                ip_obj = ipaddress.ip_address(candidate)
                if ip_obj.version == 4:
                    return str(ip_obj), url
                last_err = f"{url}: returned non-IPv4 address {candidate!r}"
            except ValueError:
                last_err = f"{url}: invalid IP payload {candidate!r}"
        else:
            last_err = f"{url}: rc={rc} {err or out}"
    return None, last_err


def send_macos_notification(title: str, message: str) -> None:
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
    safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')[:220]
    script = f'display notification "{safe_msg}" with title "{safe_title}" sound name "Basso"'
    run_cmd(["/usr/bin/osascript", "-e", script], timeout=5.0)


def project_prefix(instance_name: str) -> str:
    return "claude-box" if instance_name == "main" else f"claude-box-{instance_name}"


def trip_circuit_breaker(
    instance_dir: Path,
    instance_name: str,
    reason: str,
    docker_bin: str,
    notify: bool = True,
) -> None:
    prefix = project_prefix(instance_name)
    net_container = f"{prefix}-net"
    desktop_container = f"{prefix}-desktop"
    ts = datetime.now().isoformat(timespec="seconds")

    log(f"CIRCUIT BREAKER TRIPPED (instance={instance_name}): {reason}")

    # 1. Millisecond kernel network cutoff inside `net` container before stopping processes
    rc_nft, _, err_nft = run_cmd(
        [
            docker_bin,
            "exec",
            net_container,
            "nft",
            "insert",
            "rule",
            "inet",
            "claude_box_killswitch",
            "output",
            "position",
            "0",
            "oifname",
            "!=",
            "lo",
            "drop",
        ],
        timeout=5.0,
    )
    if rc_nft == 0:
        log(f"Inserted emergency nftables DROP rule on {net_container}")
    else:
        log(f"WARN: emergency nftables rule skipped ({err_nft or f'rc={rc_nft}'})")

    # 2. Persist fail-closed circuit-breaker lock file
    tripped_file = instance_dir / "watchdog.tripped"
    tripped_file.write_text(
        f"instance={instance_name}\ntripped_at={ts}\nreason={reason}\n",
        encoding="utf-8",
    )
    os.chmod(tripped_file, 0o600)

    # 3. Stop both desktop and net containers to terminate all Claude sessions
    for cname in (desktop_container, net_container):
        rc_s, _, err_s = run_cmd([docker_bin, "stop", "-t", "5", cname], timeout=15.0)
        if rc_s == 0:
            log(f"Stopped container: {cname}")
        else:
            log(f"WARN: stop {cname} returned rc={rc_s}: {err_s}")

    # 4. Alert user on macOS desktop
    if notify:
        send_macos_notification(
            f"Claude Box [{instance_name}] Circuit Breaker Tripped",
            f"Containers stopped to prevent IP leak. Reason: {reason}",
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="Claude Box exit-IP drift watchdog")
    ap.add_argument("--instance-dir", required=True, help="Path to ~/.config/claude-box/instances/<name>")
    ap.add_argument("--once", action="store_true", help="Run a single exit-IP probe (0=match, 1=fail, 2=drift)")
    ap.add_argument("--loop", action="store_true", help="Run continuously and trip circuit breaker on drift/failures")
    ap.add_argument("--force-trip", action="store_true", help="Explicitly trip circuit breaker for acceptance tests")
    ap.add_argument("--reason", default="forced acceptance test", help="Reason recorded on --force-trip")
    ap.add_argument("--no-notify", action="store_true", help="Suppress macOS desktop notification")
    ap.add_argument("--timeout", type=float, default=8.0, help="Per-URL curl timeout in seconds")
    args = ap.parse_args()

    inst_dir = Path(args.instance_dir).resolve()
    env_path = inst_dir / "instance.env"
    if not env_path.is_file():
        log(f"ERROR: instance.env not found: {env_path}")
        return 1

    cfg = parse_env(env_path)
    if cfg.get("WATCHDOG_ENABLED", "1").strip() != "1":
        log("ERROR: WATCHDOG_ENABLED must be 1 (cannot be disabled)")
        return 1

    instance_name = cfg.get("INSTANCE_NAME", inst_dir.name).strip() or inst_dir.name
    docker_bin = resolve_docker_bin()

    if args.force_trip:
        trip_circuit_breaker(
            inst_dir,
            instance_name,
            args.reason,
            docker_bin=docker_bin,
            notify=not args.no_notify,
        )
        return 2

    expected_ip = cfg.get("EXPECTED_ISP_IP", "").strip()
    if not expected_ip or PLACEHOLDER_RE.search(expected_ip):
        log("ERROR: EXPECTED_ISP_IP is not configured")
        return 1

    interval = max(30, int(cfg.get("WATCHDOG_INTERVAL_SECONDS", "60")))
    threshold = max(1, int(cfg.get("WATCHDOG_FAIL_THRESHOLD", "1")))
    urls = [
        u.strip()
        for u in cfg.get(
            "WATCHDOG_PROBE_URLS",
            "https://api.ipify.org,https://ifconfig.me/ip,https://icanhazip.com",
        ).split(",")
        if u.strip()
    ]

    prefix = project_prefix(instance_name)
    net_container = f"{prefix}-net"
    desktop_container = f"{prefix}-desktop"

    if args.once or not args.loop:
        if not container_is_running(docker_bin, desktop_container):
            log(f"PROBE FAILED: container {desktop_container} is not running")
            return 1
        ip, detail = probe_container_exit_ip(docker_bin, desktop_container, urls, timeout=args.timeout)
        if ip is None:
            log(f"PROBE FAILED: {detail}")
            return 1
        if ip != expected_ip:
            log(f"EXIT IP DRIFT DETECTED: expected={expected_ip}, actual={ip} (via {detail})")
            return 2
        log(f"PROBE OK: exit_ip={ip} matches EXPECTED_ISP_IP (via {detail})")
        return 0

    consecutive_fails = 0
    log(
        f"Watchdog started: instance={instance_name}, expected_ip={expected_ip}, "
        f"interval={interval}s, fail_threshold={threshold}"
    )

    while True:
        if (inst_dir / "watchdog.tripped").is_file():
            time.sleep(interval)
            continue

        # Remain idle if the user intentionally stopped the instance containers
        if not container_is_running(docker_bin, desktop_container) or not container_is_running(docker_bin, net_container):
            consecutive_fails = 0
            time.sleep(interval)
            continue

        ip, detail = probe_container_exit_ip(docker_bin, desktop_container, urls, timeout=args.timeout)
        if ip is None:
            consecutive_fails += 1
            log(f"Probe failed ({consecutive_fails}/{threshold}): {detail}")
            if consecutive_fails >= threshold:
                trip_circuit_breaker(
                    inst_dir,
                    instance_name,
                    f"{consecutive_fails} consecutive exit probe failure(s); last error: {detail}",
                    docker_bin=docker_bin,
                    notify=not args.no_notify,
                )
                consecutive_fails = 0
        elif ip != expected_ip:
            trip_circuit_breaker(
                inst_dir,
                instance_name,
                f"Exit IP drift detected: expected {expected_ip}, got {ip} (via {detail})",
                docker_bin=docker_bin,
                notify=not args.no_notify,
            )
            consecutive_fails = 0
        else:
            if consecutive_fails > 0:
                log(f"Probe recovered: exit_ip={ip}")
            consecutive_fails = 0

        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
