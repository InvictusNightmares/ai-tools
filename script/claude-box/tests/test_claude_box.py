#!/usr/bin/env python3
"""Offline unit & compliance test suite for Claude Box."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_DIR = Path(__file__).resolve().parent.parent


def load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


render_mod = load_module("render_config", REPO_DIR / "scripts/render-config.py")
watchdog_mod = load_module("watchdog", REPO_DIR / "scripts/watchdog.py")


def make_valid_singbox_single_hop(relay_ip: str = "198.51.100.10", relay_port: int = 8443) -> dict:
    tmpl = json.loads((REPO_DIR / "templates/sing-box-single-hop.json.tmpl").read_text(encoding="utf-8"))
    ob = tmpl["outbounds"][0]
    ob["server"] = relay_ip
    ob["server_port"] = relay_port
    ob["uuid"] = "11111111-2222-3333-4444-555555555555"
    ob["tls"]["server_name"] = "example.com"
    ob["tls"]["reality"]["public_key"] = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    ob["tls"]["reality"]["short_id"] = "abcd1234"
    return tmpl


def make_valid_singbox_wireguard(
    relay_ip: str = "198.51.100.10",
    relay_port: int = 8443,
    wg_ip: str = "203.0.113.20",
) -> dict:
    tmpl = json.loads((REPO_DIR / "templates/sing-box-wireguard.json.tmpl").read_text(encoding="utf-8"))
    ob = tmpl["outbounds"][0]
    ob["server"] = relay_ip
    ob["server_port"] = relay_port
    ob["uuid"] = "11111111-2222-3333-4444-555555555555"
    ob["tls"]["server_name"] = "example.com"
    ob["tls"]["reality"]["public_key"] = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    ob["tls"]["reality"]["short_id"] = "abcd1234"
    ep = tmpl["endpoints"][0]
    ep["private_key"] = "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB="
    ep["peers"][0]["address"] = wg_ip
    ep["peers"][0]["public_key"] = "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC="
    return tmpl


def make_valid_env_text(
    instance: str = "main",
    hostname: str = "maya-desktop-42",
    relay_ip: str = "198.51.100.10",
    relay_port: str = "8443",
    isp_ip: str = "203.0.113.55",
) -> str:
    txt = (REPO_DIR / "templates/instance.env.example").read_text(encoding="utf-8")
    default_vol = "claude-box" if instance == "main" else f"claude-box-{instance}"
    replacements = {
        'INSTANCE_NAME="main"': f'INSTANCE_NAME="{instance}"',
        'BOX_HOSTNAME="<BOX_HOSTNAME>"': f'BOX_HOSTNAME="{hostname}"',
        'DATA_VOLUME="claude-box"': f'DATA_VOLUME="{default_vol}"',
        'RELAY_IP="<RELAY_IP>"': f'RELAY_IP="{relay_ip}"',
        'RELAY_PORT="<RELAY_PORT>"': f'RELAY_PORT="{relay_port}"',
        'EXPECTED_ISP_IP="<EXPECTED_ISP_IP>"': f'EXPECTED_ISP_IP="{isp_ip}"',
    }
    for k, v in replacements.items():
        txt = txt.replace(k, v)
    return txt


class TestConfigAndSingboxValidation(unittest.TestCase):
    def test_valid_single_hop_and_render(self):
        with tempfile.TemporaryDirectory() as td:
            inst_dir = Path(td) / "main"
            inst_dir.mkdir(parents=True)
            env_path = inst_dir / "instance.env"
            sb_path = inst_dir / "sing-box.json"
            env_path.write_text(make_valid_env_text(), encoding="utf-8")
            sb_path.write_text(json.dumps(make_valid_singbox_single_hop(), indent=2), encoding="utf-8")

            cfg = render_mod.parse_env_file(env_path)
            validated = render_mod.validate_instance_env(cfg)
            errs = render_mod.validate_singbox_json(
                sb_path,
                relay_ip=validated["RELAY_IP"],
                relay_port=validated["RELAY_PORT"],
                relay_transport=validated["RELAY_TRANSPORT"],
            )
            self.assertEqual(errs, [])

            runtime_env, plist, compose_override, mounts_tsv = render_mod.render_runtime_files(
                REPO_DIR, inst_dir, validated, sb_path
            )
            self.assertTrue(runtime_env.is_file())
            self.assertTrue(plist.is_file())
            self.assertTrue(compose_override.is_file())
            self.assertTrue(mounts_tsv.is_file())
            self.assertEqual(stat.S_IMODE(runtime_env.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(plist.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(compose_override.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(mounts_tsv.stat().st_mode), 0o600)
            plist_text = plist.read_text(encoding="utf-8")
            self.assertIn("local.claude-box-watchdog.main", plist_text)
            self.assertNotIn("{{", plist_text)
            override_text = compose_override.read_text(encoding="utf-8")
            self.assertIn('target: "/workspace/workspace"', override_text)
            self.assertIn("/workspace/workspace", mounts_tsv.read_text(encoding="utf-8"))

    def test_valid_wireguard_two_hop(self):
        with tempfile.TemporaryDirectory() as td:
            sb_path = Path(td) / "sing-box.json"
            sb_path.write_text(json.dumps(make_valid_singbox_wireguard(), indent=2), encoding="utf-8")
            errs = render_mod.validate_singbox_json(
                sb_path,
                relay_ip="198.51.100.10",
                relay_port=8443,
                relay_transport="tcp",
            )
            self.assertEqual(errs, [])

    def test_singbox_rejects_domestic_dns_direct_domains_and_mismatches(self):
        with tempfile.TemporaryDirectory() as td:
            sb_path = Path(td) / "sing-box.json"

            # 1. Domestic bootstrap DNS rejected
            bad = make_valid_singbox_single_hop()
            bad["dns"]["servers"].append({"tag": "bootstrap", "type": "https", "server": "223.5.5.5"})
            sb_path.write_text(json.dumps(bad), encoding="utf-8")
            errs = render_mod.validate_singbox_json(sb_path, "198.51.100.10", 8443, "tcp")
            self.assertTrue(any("223.5.5.5" in e for e in errs), errs)

            # 2. Direct outbound rejected
            bad = make_valid_singbox_single_hop()
            bad["outbounds"].append({"type": "direct", "tag": "direct"})
            sb_path.write_text(json.dumps(bad), encoding="utf-8")
            errs = render_mod.validate_singbox_json(sb_path, "198.51.100.10", 8443, "tcp")
            self.assertTrue(any("direct" in e.lower() for e in errs), errs)

            # 3. Domain server rejected (must be literal IPv4)
            bad = make_valid_singbox_single_hop()
            bad["outbounds"][0]["server"] = "relay.example.com"
            sb_path.write_text(json.dumps(bad), encoding="utf-8")
            errs = render_mod.validate_singbox_json(sb_path, "198.51.100.10", 8443, "tcp")
            self.assertTrue(any("literal IPv4" in e for e in errs), errs)

            # 4. RELAY_IP / RELAY_PORT mismatch rejected
            bad = make_valid_singbox_single_hop(relay_ip="198.51.100.99", relay_port=9999)
            sb_path.write_text(json.dumps(bad), encoding="utf-8")
            errs = render_mod.validate_singbox_json(sb_path, "198.51.100.10", 8443, "tcp")
            self.assertTrue(any("RELAY_IP" in e for e in errs), errs)
            self.assertTrue(any("RELAY_PORT" in e for e in errs), errs)

            # 5. Wrong default_mark rejected
            bad = make_valid_singbox_single_hop()
            bad["route"]["default_mark"] = 123
            sb_path.write_text(json.dumps(bad), encoding="utf-8")
            errs = render_mod.validate_singbox_json(sb_path, "198.51.100.10", 8443, "tcp")
            self.assertTrue(any("default_mark" in e for e in errs), errs)

            # 6. UDP reject placed BEFORE hijack-dns rejected
            bad = make_valid_singbox_single_hop()
            bad["route"]["rules"] = [
                {"action": "sniff"},
                {"network": "udp", "action": "reject"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"ip_cidr": ["::/0"], "action": "reject"},
            ]
            sb_path.write_text(json.dumps(bad), encoding="utf-8")
            errs = render_mod.validate_singbox_json(sb_path, "198.51.100.10", 8443, "tcp")
            self.assertTrue(any("BEFORE" in e for e in errs), errs)

            # 7. Missing network=tcp on single-hop TCP outbound rejected
            bad = make_valid_singbox_single_hop()
            del bad["outbounds"][0]["network"]
            sb_path.write_text(json.dumps(bad), encoding="utf-8")
            errs = render_mod.validate_singbox_json(sb_path, "198.51.100.10", 8443, "tcp")
            self.assertTrue(any("network='tcp'" in e for e in errs), errs)

    def test_instance_env_invariants(self):
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / "instance.env"

            # Disabling watchdog rejected
            env_path.write_text(make_valid_env_text().replace('WATCHDOG_ENABLED="1"', 'WATCHDOG_ENABLED="0"'), encoding="utf-8")
            with self.assertRaises(ValueError):
                render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            # Fingerprinted hostname rejected
            env_path.write_text(make_valid_env_text(hostname="claude-box"), encoding="utf-8")
            with self.assertRaises(ValueError):
                render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            # Clash Fake-IP (198.18.x.x) and private IPs rejected for RELAY_IP / EXPECTED_ISP_IP
            for bad_ip in ("198.18.0.55", "192.168.1.10", "10.0.0.5", "100.64.0.1", "127.0.0.1"):
                env_path.write_text(make_valid_env_text(relay_ip=bad_ip), encoding="utf-8")
                with self.assertRaises(ValueError, msg=f"Expected rejection for RELAY_IP={bad_ip}"):
                    render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            # Unsupported country rejected
            env_path.write_text(make_valid_env_text().replace('LOCK_COUNTRY="auto"', 'LOCK_COUNTRY="CN"'), encoding="utf-8")
            with self.assertRaises(ValueError):
                render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            # Dangerous overly broad CODE_DIRS / legacy CODE_DIR rejected
            for broad in ("/", "$HOME", "$HOME/Desktop", "$HOME/.ssh", "$HOME/.config", "$HOME/.config/claude-box"):
                env_path.write_text(
                    make_valid_env_text().replace('"$HOME/Github/workspace"', f'"{broad}"'),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError, msg=f"Expected rejection for CODE_DIRS entry {broad}"):
                    render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

                legacy_txt = re.sub(
                    r"CODE_DIRS=\(.*?\)",
                    f'CODE_DIR="{broad}"',
                    make_valid_env_text(),
                    flags=re.DOTALL,
                )
                env_path.write_text(legacy_txt, encoding="utf-8")
                with self.assertRaises(ValueError, msg=f"Expected rejection for legacy CODE_DIR={broad}"):
                    render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            # Any unpinned / mutable base image tag (including :latest, :main, :1.14.13) MUST be rejected
            for bad_sb in (
                "ghcr.io/sagernet/sing-box:latest",
                "ghcr.io/sagernet/sing-box:main",
                "ghcr.io/sagernet/sing-box:v1.14.13",
                "ghcr.io/sagernet/sing-box:1.14.13",
                "ghcr.io/sagernet/sing-box:v1.14.13@sha256:notadigest",
            ):
                env_path.write_text(
                    make_valid_env_text().replace(render_mod.DEFAULT_SINGBOX_BASE, bad_sb),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError, msg=f"Expected rejection for SINGBOX_BASE_IMAGE={bad_sb}"):
                    render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            for bad_wt in (
                "lscr.io/linuxserver/webtop:debian-xfce",
                "lscr.io/linuxserver/webtop:debian-xfce-51e92fb6-ls231",
            ):
                env_path.write_text(
                    make_valid_env_text().replace(render_mod.DEFAULT_WEBTOP_BASE, bad_wt),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError, msg=f"Expected rejection for WEBTOP_BASE_IMAGE={bad_wt}"):
                    render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            # Hostname generator produces clean realistic values
            for _ in range(10):
                h = render_mod.generate_realistic_hostname()
                self.assertRegex(h, r"^[a-z]+-[a-z]+-\d{2}$")
                self.assertNotIn("claude", h)
                self.assertNotIn("goldcage", h)

    def test_code_dirs_array_aliases_legacy_and_parsers(self):
        check_mod = load_module("claude_box_check_env", REPO_DIR / "bin/claude-box-check")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dir_a = root / "workspace"
            dir_b = root / "ecube-app"
            dir_c = root / "My App (v2)"
            dir_d = root / "other" / "ecube-app"
            for d in (dir_a, dir_b, dir_c, dir_d):
                d.mkdir(parents=True)

            env_path = root / "instance.env"
            sb_path = root / "sing-box.json"
            sb_path.write_text(json.dumps(make_valid_singbox_single_hop(), indent=2), encoding="utf-8")

            multi_block = (
                "CODE_DIRS=(\n"
                f'  "{dir_a}/"\n'
                "  # commented-out entry\n"
                f'  "{dir_b}"  # inline comment\n'
                f'  "{dir_c}:my-app"\n'
                f'  "{dir_d}:ecube-alt"\n'
                ") # end array"
            )
            txt = re.sub(r"CODE_DIRS=\(.*?\)", multi_block, make_valid_env_text(), flags=re.DOTALL)
            env_path.write_text(txt, encoding="utf-8")

            cfg = render_mod.parse_env_file(env_path)
            validated = render_mod.validate_instance_env(cfg)
            self.assertEqual(validated["DEFAULT_WORKSPACE_CWD"], "/workspace")
            self.assertEqual(
                validated["CODE_MOUNTS"],
                [
                    (os.path.realpath(str(dir_a)), "/workspace/workspace"),
                    (os.path.realpath(str(dir_b)), "/workspace/ecube-app"),
                    (os.path.realpath(str(dir_c)), "/workspace/my-app"),
                    (os.path.realpath(str(dir_d)), "/workspace/ecube-alt"),
                ],
            )

            _, _, override_path, mounts_path = render_mod.render_runtime_files(REPO_DIR, root, validated, sb_path)
            override_text = override_path.read_text(encoding="utf-8")
            self.assertIn(f'source: {json.dumps(os.path.realpath(str(dir_c)))}', override_text)
            self.assertIn('target: "/workspace/my-app"', override_text)
            self.assertEqual(len(mounts_path.read_text(encoding="utf-8").splitlines()), 4)

            # Watchdog & claude-box-check parsers safely ignore multi-line arrays (including parens in quotes)
            wd_cfg = watchdog_mod.parse_env(env_path)
            chk_cfg = check_mod.parse_env(env_path)
            self.assertEqual(wd_cfg["EXPECTED_ISP_IP"], "203.0.113.55")
            self.assertEqual(wd_cfg["WATCHDOG_ENABLED"], "1")
            self.assertEqual(chk_cfg["RELAY_IP"], "198.51.100.10")
            self.assertEqual(chk_cfg["RELAY_PORT"], "8443")

            # Legacy single CODE_DIR backward compatibility mounts to /workspace/code
            legacy_txt = re.sub(
                r"CODE_DIRS=\(.*?\)",
                f'CODE_DIR="{dir_a}"',
                make_valid_env_text(),
                flags=re.DOTALL,
            )
            env_path.write_text(legacy_txt, encoding="utf-8")
            legacy_val = render_mod.validate_instance_env(render_mod.parse_env_file(env_path))
            self.assertEqual(legacy_val["CODE_MOUNTS"], [(os.path.realpath(str(dir_a)), "/workspace/code")])
            self.assertEqual(legacy_val["DEFAULT_WORKSPACE_CWD"], "/workspace/code")

    def test_code_dirs_rejects_invalid_duplicate_nested_empty_and_unclosed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p1 = root / "a" / "app"
            p2 = root / "b" / "app"
            sub = p1 / "sub"
            for d in (p1, p2, sub):
                d.mkdir(parents=True)
            env_path = root / "instance.env"

            def check_bad(code_block: str, msg: str) -> None:
                txt = re.sub(r"CODE_DIRS=\(.*?\)", code_block, make_valid_env_text(), flags=re.DOTALL)
                env_path.write_text(txt, encoding="utf-8")
                with self.assertRaises(ValueError, msg=msg):
                    render_mod.validate_instance_env(render_mod.parse_env_file(env_path))

            check_bad("CODE_DIRS=()", "empty CODE_DIRS must fail")
            check_bad(f'CODE_DIRS=(\n  "{p1}"\n', "unclosed CODE_DIRS must fail")
            check_bad(f'CODE_DIRS=("{p1}" "{p2}")', "duplicate target basename must fail without alias")
            check_bad(f'CODE_DIRS=("{p1}:one" "{p1}:two")', "duplicate host path must fail")
            check_bad(f'CODE_DIRS=("{p1}" "{sub}")', "nested/overlapping host paths must fail")
            check_bad(f'CODE_DIRS=("{p1}:../escape")', "path-traversal alias must fail")
            check_bad(f'CODE_DIRS=("{p1}:a/b")', "slash in alias must fail")
            check_bad(f'CODE_DIRS=("{p1}:")', "empty alias must fail")
            check_bad('CODE_DIRS=("relative/path")', "relative path must fail")


class TestWatchdogCircuitBreaker(unittest.TestCase):
    def test_trip_order_nft_lock_stop_notify(self):
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], timeout: float = 15.0):
            calls.append(cmd)
            return 0, "", ""

        with tempfile.TemporaryDirectory() as td:
            inst_dir = Path(td) / "main"
            inst_dir.mkdir(parents=True)
            with mock.patch.object(watchdog_mod, "run_cmd", side_effect=fake_run):
                watchdog_mod.trip_circuit_breaker(
                    inst_dir,
                    "main",
                    "Exit IP drift detected",
                    docker_bin="/usr/local/bin/docker",
                    notify=True,
                )

            tripped = inst_dir / "watchdog.tripped"
            self.assertTrue(tripped.is_file())
            self.assertEqual(stat.S_IMODE(tripped.stat().st_mode), 0o600)
            self.assertIn("Exit IP drift detected", tripped.read_text(encoding="utf-8"))

            # Verify exact fail-closed ordering:
            # 1) nft insert drop on claude-box-net
            # 2) docker stop claude-box-desktop
            # 3) docker stop claude-box-net
            # 4) osascript notification
            self.assertEqual(len(calls), 4)
            self.assertEqual(calls[0][:4], ["/usr/local/bin/docker", "exec", "claude-box-net", "nft"])
            self.assertIn("drop", calls[0])
            self.assertEqual(calls[1], ["/usr/local/bin/docker", "stop", "-t", "5", "claude-box-desktop"])
            self.assertEqual(calls[2], ["/usr/local/bin/docker", "stop", "-t", "5", "claude-box-net"])
            self.assertEqual(calls[3][0], "/usr/bin/osascript")


class TestShellScriptsAndCLI(unittest.TestCase):
    def test_shell_syntax_all_scripts(self):
        bash_scripts = [
            REPO_DIR / "bin/claude-box",
            REPO_DIR / "bin/claude-box-ctl",
            REPO_DIR / "scripts/install.sh",
            REPO_DIR / "scripts/uninstall.sh",
            REPO_DIR / "docker/desktop/root/defaults/startwm.sh",
            REPO_DIR / "docker/desktop/root/usr/local/lib/region.sh",
            REPO_DIR / "docker/desktop/root/usr/local/bin/claude-cli-entry",
            REPO_DIR / "docker/desktop/root/usr/local/bin/claude-desktop-launch",
            REPO_DIR / "docker/desktop/root/usr/local/bin/box-audit",
            REPO_DIR / "docker/desktop/root/usr/local/bin/box-update",
            REPO_DIR / "docker/desktop/root/usr/local/lib/no-auto-browser/no-auto-open",
            REPO_DIR / "docker/desktop/root/custom-cont-init.d/05-region-lock",
            REPO_DIR / "docker/desktop/root/custom-cont-init.d/10-identity-lock",
            REPO_DIR / "docker/desktop/root/custom-cont-init.d/20-user-setup",
        ]
        for s in bash_scripts:
            p = subprocess.run(["/bin/bash", "-n", str(s)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, f"bash -n failed for {s}: {p.stderr}")

        sh_script = REPO_DIR / "docker/net/net-entrypoint.sh"
        p = subprocess.run(["/bin/sh", "-n", str(sh_script)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, f"sh -n failed for {sh_script}: {p.stderr}")

    def test_ctl_init_multi_instance_and_list(self):
        with tempfile.TemporaryDirectory() as td:
            env = os.environ.copy()
            env["HOME"] = td
            env["CLAUDE_BOX_CONFIG_ROOT"] = os.path.join(td, ".config/claude-box")
            ctl = str(REPO_DIR / "bin/claude-box-ctl")

            p1 = subprocess.run(["/bin/bash", ctl, "init", "main"], env=env, capture_output=True, text=True)
            self.assertEqual(p1.returncode, 0, p1.stderr)
            p2 = subprocess.run(["/bin/bash", ctl, "init", "backup"], env=env, capture_output=True, text=True)
            self.assertEqual(p2.returncode, 0, p2.stderr)

            main_env = Path(td) / ".config/claude-box/instances/main/instance.env"
            bak_env = Path(td) / ".config/claude-box/instances/backup/instance.env"
            self.assertTrue((Path(td) / "Github/workspace").is_dir())
            self.assertEqual(stat.S_IMODE(main_env.stat().st_mode), 0o600)
            self.assertIn('DESKTOP_PORT="13000"', main_env.read_text(encoding="utf-8"))
            self.assertIn('DATA_VOLUME="claude-box"', main_env.read_text(encoding="utf-8"))
            self.assertIn('DESKTOP_PORT="13001"', bak_env.read_text(encoding="utf-8"))
            self.assertIn('DATA_VOLUME="claude-box-backup"', bak_env.read_text(encoding="utf-8"))

            p_list = subprocess.run(["/bin/bash", ctl, "list"], env=env, capture_output=True, text=True)
            self.assertEqual(p_list.returncode, 0, p_list.stderr)
            self.assertIn("main", p_list.stdout)
            self.assertIn("backup", p_list.stdout)

    def test_route_check_and_cwd_mapping(self):
        script = f"""
        set -euo pipefail
        eval "$(sed -n '/^verify_relay_route_output()/,/^}}/p' '{REPO_DIR / 'bin/claude-box'}')"
        eval "$(sed -n '/^normalize_container_term()/,/^}}/p' '{REPO_DIR / 'bin/claude-box'}')"
        eval "$(sed -n '/^map_host_cwd_to_container()/,/^}}/p' '{REPO_DIR / 'bin/claude-box'}')"
        verify_relay_route_output $'route to: 198.51.100.10\\ninterface: en0\\n'
        ! verify_relay_route_output $'route to: 198.51.100.10\\ninterface: utun4\\n'
        [ "$(normalize_container_term "xterm-ghostty")" = "xterm-256color" ]
        [ "$(normalize_container_term "")" = "xterm-256color" ]
        [ "$(normalize_container_term "dumb")" = "xterm-256color" ]
        [ "$(normalize_container_term "xterm-256color")" = "xterm-256color" ]
        [ "$(normalize_container_term "tmux-256color")" = "tmux-256color" ]
        tmp_root="$(mktemp -d)"
        mkdir -p "$tmp_root/workspace/myrepo/sub" "$tmp_root/ecube-app/h5/src" "$tmp_root/My App/pkg" "$tmp_root/unmounted"
        # Legacy single-dir compatibility
        mapped_legacy="$(map_host_cwd_to_container "$tmp_root/workspace/myrepo/sub" "$tmp_root/workspace")"
        [ "$mapped_legacy" = "/workspace/code/myrepo/sub" ]
        # Multi-mount array specs (tab-delimited host_dir<TAB>container_dir)
        s1="$tmp_root/workspace"$'\\t'"/workspace/workspace"
        s2="$tmp_root/ecube-app"$'\\t'"/workspace/ecube-app"
        s3="$tmp_root/My App"$'\\t'"/workspace/my-app"
        [ "$(map_host_cwd_to_container "$tmp_root/ecube-app" "$s1" "$s2" "$s3")" = "/workspace/ecube-app" ]
        [ "$(map_host_cwd_to_container "$tmp_root/ecube-app/h5/src" "$s1" "$s2" "$s3")" = "/workspace/ecube-app/h5/src" ]
        [ "$(map_host_cwd_to_container "$tmp_root/My App/pkg" "$s1" "$s2" "$s3")" = "/workspace/my-app/pkg" ]
        [ "$(map_host_cwd_to_container "/workspace/ecube-app" "$s1" "$s2" "$s3")" = "/workspace/ecube-app" ]
        ! map_host_cwd_to_container "$tmp_root/unmounted" "$s1" "$s2" "$s3"
        rm -rf "$tmp_root"
        """
        p = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_geoip_strict_majority_voting(self):
        region_sh = REPO_DIR / "docker/desktop/root/usr/local/lib/region.sh"

        def vote(lines: list[str]) -> tuple[int, str]:
            payload = "\n".join(lines) + "\n"
            p = subprocess.run(
                ["/bin/bash", "-c", f"source '{region_sh}' && region_vote_candidates"],
                input=payload,
                capture_output=True,
                text=True,
            )
            return p.returncode, p.stdout.strip()

        # Case 1: 1 candidate with city vs 2 candidates without city -> 2-vote consensus MUST win
        rc, out = vote([
            "203.0.113.55|US|America/Chicago|Dallas, Texas|1",
            "203.0.113.55|US|America/Los_Angeles||0",
            "203.0.113.55|US|America/Los_Angeles||0",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(out, "203.0.113.55|US|America/Los_Angeles|")

        # Case 2: 2-vote consensus where one of the 2 has a city label -> picks consensus TZ + city label
        rc, out = vote([
            "203.0.113.55|US|America/Los_Angeles||0",
            "203.0.113.55|US|America/Chicago|Dallas, Texas|1",
            "203.0.113.55|US|America/Los_Angeles|Los Angeles, California|1",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(out, "203.0.113.55|US|America/Los_Angeles|Los Angeles, California")

        # Case 3: 3-way disagreement (1/1/1) -> MUST fail closed
        rc, out = vote([
            "203.0.113.55|US|America/Los_Angeles|Los Angeles, California|1",
            "203.0.113.55|US|America/Chicago|Dallas, Texas|1",
            "203.0.113.55|US|America/New_York|New York, New York|1",
        ])
        self.assertNotEqual(rc, 0, f"3-way split must fail closed, got: {out!r}")

        # Case 4: Single source only (1/3) -> MUST fail closed
        rc, out = vote([
            "203.0.113.55|US|America/Los_Angeles|Los Angeles, California|1",
        ])
        self.assertNotEqual(rc, 0, f"Single source must fail closed, got: {out!r}")

    def test_pinned_base_images_and_explicit_net_deps(self):
        net_df = (REPO_DIR / "docker/net/Dockerfile").read_text(encoding="utf-8")
        desk_df = (REPO_DIR / "docker/desktop/Dockerfile").read_text(encoding="utf-8")
        compose = (REPO_DIR / "docker/compose.yaml").read_text(encoding="utf-8")

        self.assertIn("@sha256:", net_df)
        self.assertIn("iproute2", net_df)
        self.assertIn("netcat-openbsd", net_df)
        self.assertIn("nftables", net_df)
        self.assertIn("@sha256:", desk_df)
        self.assertIn("firefox-esr", desk_df)
        self.assertIn("/etc/claude-box-build-manifest.txt", desk_df)
        self.assertNotIn("sing-box:latest", compose)
        self.assertNotIn("webtop:debian-xfce\n", compose)

    def test_seccomp_profile_and_no_disable_sandbox_flags(self):
        seccomp_path = REPO_DIR / "docker/desktop/seccomp-chromium.json"
        doc = json.loads(seccomp_path.read_text(encoding="utf-8"))
        self.assertEqual(doc["defaultAction"], "SCMP_ACT_ERRNO")

        unconditional_allowed: set[str] = set()
        for rule in doc["syscalls"]:
            if rule.get("action") == "SCMP_ACT_ALLOW" and not rule.get("includes") and not rule.get("args"):
                unconditional_allowed.update(rule.get("names", []))

        for req in ("clone", "clone3", "unshare", "setns", "chroot"):
            self.assertIn(req, unconditional_allowed, f"Missing sandbox syscall {req}")
        for dangerous in ("bpf", "mount", "umount2", "sethostname", "reboot", "init_module", "kexec_load", "keyctl"):
            self.assertNotIn(dangerous, unconditional_allowed, f"Dangerous syscall {dangerous} must stay denied")

        compose = (REPO_DIR / "docker/compose.yaml").read_text(encoding="utf-8")
        self.assertIn("seccomp=./desktop/seccomp-chromium.json", compose)

        launch = (REPO_DIR / "docker/desktop/root/usr/local/bin/claude-desktop-launch").read_text(encoding="utf-8")
        setup = (REPO_DIR / "docker/desktop/root/custom-cont-init.d/20-user-setup").read_text(encoding="utf-8")
        cli_entry = (REPO_DIR / "docker/desktop/root/usr/local/bin/claude-cli-entry").read_text(encoding="utf-8")
        self.assertNotIn("--no-sandbox", launch)
        self.assertNotIn("--no-sandbox", setup)
        self.assertNotIn("https://claude.ai", setup)
        self.assertIn("/usr/local/lib/no-auto-browser", launch)
        self.assertIn("/usr/local/lib/no-auto-browser", cli_entry)
        self.assertIn("Firefox.desktop", setup)

        region_sh = (REPO_DIR / "docker/desktop/root/usr/local/lib/region.sh").read_text(encoding="utf-8")
        self.assertIn("/etc/firefox/policies", region_sh)
        self.assertIn('"DNSOverHTTPS"', region_sh)
        self.assertIn('"network.http.http3.enable"', region_sh)
        self.assertIn('"media.peerconnection.ice.no_host"', region_sh)

    def test_nftables_checker_accepts_priority_filter(self):
        check_mod = load_module("claude_box_check", REPO_DIR / "bin/claude-box-check")
        sample_nft = """
        table inet claude_box_killswitch {
            chain input {
                type filter hook input priority filter; policy drop;
            }
            chain output {
                type filter hook output priority filter; policy drop;
                oifname "eth0" meta mark 0x0000029a ip daddr 198.51.100.10 tcp dport 443 accept
            }
            chain forward {
                type filter hook forward priority filter; policy drop;
            }
        }
        """
        chk = check_mod.Checker()
        with mock.patch.object(check_mod, "run", return_value=(0, sample_nft, "")):
            check_mod.verify_nftables_rules("docker", "claude-box-net", "198.51.100.10", "443", "tcp", chk)
        self.assertEqual(chk.failed, 0)
        self.assertEqual(chk.passed, 4)


class TestPureUSEnvironmentAndPrivacyAudit(unittest.TestCase):
    def test_zero_chinese_or_cjk_in_docker_layer(self):
        docker_dir = REPO_DIR / "docker"
        cjk_re = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
        forbidden_tokens = [
            "fcitx5",
            "myip.ipip.net",
            "223.5.5.5",
            "119.29.29.29",
            "doh.pub",
        ]
        for path in docker_dir.rglob("*"):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            m = cjk_re.search(text)
            self.assertIsNone(m, f"CJK character found in container file {path}: {m.group(0) if m else ''}")
            for tok in forbidden_tokens:
                self.assertNotIn(tok, text, f"Forbidden token {tok!r} found in container file {path}")

    def test_privacy_audit_no_real_public_ips_in_repo(self):
        ipv4_re = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
        allowed_public = {
            "1.1.1.1",
            "8.8.8.8",
            "223.5.5.5",
            "223.6.6.6",
            "119.29.29.29",
            "119.28.28.28",
            "114.114.114.114",
            "114.114.115.115",
            "180.76.76.76",
            "1.2.4.8",
        }
        test_nets = [
            ipaddress.ip_network("192.0.2.0/24"),
            ipaddress.ip_network("198.51.100.0/24"),
            ipaddress.ip_network("203.0.113.0/24"),
            ipaddress.ip_network("198.18.0.0/15"),
            ipaddress.ip_network("100.64.0.0/10"),
        ]
        for path in REPO_DIR.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for match in ipv4_re.findall(text):
                try:
                    ip_obj = ipaddress.ip_address(match)
                except ValueError:
                    continue
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_link_local:
                    continue
                if any(ip_obj in net for net in test_nets):
                    continue
                if str(ip_obj) in allowed_public:
                    continue
                self.fail(f"Potential real public IPv4 {ip_obj} found in tracked file {path}")


if __name__ == "__main__":
    unittest.main()
