#!/usr/bin/env python3
"""Generate config/shadowrocket/dmit.conf from config/clash/dmit-rules.yaml."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
CLASH_RULES_PATH = REPO_ROOT / "config/clash/dmit-rules.yaml"
SHADOWROCKET_CONF_PATH = REPO_ROOT / "config/shadowrocket/dmit.conf"

REPO_RAW = "https://raw.githubusercontent.com/InvictusNightmares/ai-tools/main"
BM7_RAW = "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Shadowrocket"

PRIVATE_CIDRS = (
    "127.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.168.0.0/16",
)

GOOGLE_CN_DOMAINS = (
    "google.cn",
    "googleapis.cn",
    "gstatic.cn",
    "gvt1.com",
    "gvt2.com",
    "xn--ngstr-lra8j.com",
)

# Plaintext HTTP URL-REGEX rules for Shadowrocket (no MITM required).
# Catch Bilibili raw-IP :8000/v1/resource/ and :4480 PCDN edge proxies (regardless of origin os= tag),
# explicit os=mcdn/302ppio URLs, and HTTPDNS PCDN lookups (including Alibaba HTTPDNS IP fallback)
# before USER-AGENT,*bili*,DIRECT.
SHADOWROCKET_PCDN_URL_REGEXES = (
    r"URL-REGEX,^http://(?:[0-9.]+:(?:8000|4480)/(?:v1/resource/)?upgcxcode/|[^/]+/(?:[^/?]+/)*upgcxcode/.*[?&]os=(?:mcdn|302ppio)(?:&|$)),REJECT",
    r"URL-REGEX,^http://(?:httpdns\.bilivideo\.com|[0-9.]+/\d+)/resolve\?.*host=[^&]*(?:mcdn|302ppio|nexusedgeio|szbdyd|xycdn|kuiniuca|onethingpcs|pkoplink|uhabo|bsccdn|ppio|onething|xycloud|p2cdn),REJECT",
)


def translate_rule(rule: str) -> list[str]:
    parts = [p.strip() for p in rule.split(",")]
    kind = parts[0].upper()

    if kind in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR", "IP-CIDR6"):
        return [",".join(parts)]

    if kind == "GEOIP":
        if len(parts) >= 3 and parts[1].lower() == "private" and parts[2].upper() == "DIRECT":
            return [f"IP-CIDR,{cidr},DIRECT,no-resolve" for cidr in PRIVATE_CIDRS]
        if len(parts) >= 3 and parts[1].upper() == "CN" and parts[2].upper() == "DIRECT":
            return ["GEOIP,CN,DIRECT"]
        raise ValueError(f"unsupported GEOIP rule for Shadowrocket translation: {rule!r}")

    if kind == "GEOSITE":
        site = parts[1]
        policy = parts[2].upper()
        if site == "private" and policy == "DIRECT":
            return [f"RULE-SET,{BM7_RAW}/Lan/Lan.list,DIRECT"]
        if site == "category-ads-all" and policy == "REJECT":
            # Covered by the Johnshall 53k+ DOMAIN-SET + IP-CIDR set below to stay well inside iOS NE memory limits.
            return []
        if site == "apple-cn" and policy == "DIRECT":
            return [f"DOMAIN-SET,{BM7_RAW}/Apple/Apple_Domain.list,DIRECT"]
        if site == "google-cn" and policy == "DIRECT":
            return [f"DOMAIN-SUFFIX,{d},DIRECT" for d in GOOGLE_CN_DOMAINS]
        if site == "steam@cn" and policy == "DIRECT":
            return [f"RULE-SET,{BM7_RAW}/SteamCN/SteamCN.list,DIRECT"]
        if site == "CN" and policy == "DIRECT":
            return [
                f"DOMAIN-SET,{BM7_RAW}/ChinaMaxNoIP/ChinaMaxNoIP_Domain.list,DIRECT",
                f"RULE-SET,{BM7_RAW}/ChinaMaxNoIP/ChinaMaxNoIP.list,DIRECT",
            ]
        if site == "geolocation-!cn" and policy == "PROXY":
            return [
                f"DOMAIN-SET,{BM7_RAW}/Global/Global_Domain.list,PROXY",
                f"RULE-SET,{BM7_RAW}/Global/Global.list,PROXY",
            ]
        raise ValueError(f"unsupported GEOSITE rule for Shadowrocket translation: {rule!r}")

    if kind == "RULE-SET":
        name = parts[1]
        policy = parts[2].upper()
        if name == "johnshall-shadowrocket-ad-domain" and policy == "REJECT":
            return [f"DOMAIN-SET,{REPO_RAW}/config/shadowrocket/rule-providers/johnshall-ad-domain.list,REJECT"]
        if name == "johnshall-shadowrocket-ad-ip" and policy == "REJECT":
            return [f"RULE-SET,{REPO_RAW}/config/clash/rule-providers/johnshall-shadowrocket-ad-ip.txt,REJECT,no-resolve"]
        if name == "pcdn-domain" and policy == "REJECT":
            return [f"DOMAIN-SET,{REPO_RAW}/config/shadowrocket/rule-providers/pcdn-domain.list,REJECT"]
        if name == "pcdn-classical" and policy == "REJECT":
            return [
                f"RULE-SET,{REPO_RAW}/config/shadowrocket/rule-providers/pcdn-wildcard.list,REJECT",
                *SHADOWROCKET_PCDN_URL_REGEXES,
            ]
        raise ValueError(f"unsupported RULE-SET for Shadowrocket translation: {rule!r}")

    if kind == "AND":
        # Overseas UDP/443 QUIC rejection is handled natively by `block-quic = all-proxy` in [General].
        if "(NETWORK,UDP)" in rule and "(DST-PORT,443)" in rule and parts[-1].upper() == "REJECT":
            return []
        # Mihomo-only Bilibili :8000/:4480 PCDN rules are handled more precisely by
        # SHADOWROCKET_PCDN_URL_REGEXES (plaintext HTTP path inspection without PROCESS-NAME).
        if (
            ("(DST-PORT,8000/4480)" in rule or "(DST-PORT,4480)" in rule)
            and parts[-1].upper() == "REJECT"
        ):
            return []
        raise ValueError(f"unsupported AND rule for Shadowrocket translation: {rule!r}")

    if kind == "MATCH":
        if len(parts) == 2 and parts[1].upper() in ("PROXY", "DIRECT", "REJECT"):
            return [f"FINAL,{parts[1].upper()}"]
        raise ValueError(f"unsupported MATCH rule for Shadowrocket translation: {rule!r}")

    raise ValueError(f"unsupported rule type for Shadowrocket translation: {rule!r}")


def render_shadowrocket_conf(clash_overlay: dict) -> str:
    rules = clash_overlay.get("rules")
    if not isinstance(rules, list) or not rules:
        raise ValueError("source Clash overlay has no rules")

    translated: list[str] = []
    seen: set[str] = set()
    for raw_rule in rules:
        if not isinstance(raw_rule, str) or not raw_rule.strip():
            raise ValueError(f"invalid rule entry: {raw_rule!r}")
        for line in translate_rule(raw_rule):
            if line not in seen:
                seen.add(line)
                translated.append(line)

    if not translated or not translated[-1].startswith("FINAL,"):
        raise ValueError("translated Shadowrocket config must end with a FINAL rule")

    header = [
        f"#!MANAGED-CONFIG {REPO_RAW}/config/shadowrocket/dmit.conf interval=86400 strict=false",
        "# Shadowrocket configuration synchronized from config/clash/dmit-rules.yaml",
        "# Generated by script/clash/generate-shadowrocket-conf.py; do not edit manually.",
        "",
        "[General]",
        "bypass-system = true",
        "skip-proxy = 192.168.0.0/16, 10.0.0.0/8, 172.16.0.0/12, 100.64.0.0/10, 127.0.0.1, localhost, *.local, captive.apple.com, *.ccb.com, *.abchina.com.cn, *.psbc.com",
        "tun-excluded-routes = 10.0.0.0/8, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.0.0.0/24, 192.0.2.0/24, 192.88.99.0/24, 192.168.0.0/16, 198.51.100.0/24, 203.0.113.0/24, 224.0.0.0/4, 255.255.255.255/32, 239.255.255.250/32, ff02::fb/128",
        "dns-server = https://223.5.5.5/dns-query, https://doh.pub/dns-query",
        "fallback-dns-server = system",
        "dns-direct-system = false",
        "dns-direct-fallback-proxy = true",
        "private-ip-answer = true",
        "ipv6 = false",
        "prefer-ipv6 = false",
        "icmp-auto-reply = true",
        "always-reject-url-rewrite = false",
        "udp-policy-not-supported-behaviour = REJECT",
        "block-quic = all-proxy",
        f"update-url = {REPO_RAW}/config/shadowrocket/dmit.conf",
        "",
        "[Rule]",
    ]

    footer = [
        "",
        "[Host]",
        "localhost = 127.0.0.1",
        "*.apple.com = server:system",
        "*.icloud.com = server:system",
        "",
        "[URL Rewrite]",
        "^https?://(www\\.)?g\\.cn https://www.google.com 302",
        "^https?://(www\\.)?google\\.cn https://www.google.com 302",
        "",
    ]

    return "\n".join(header + translated + footer)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify generated Shadowrocket config is up to date")
    parser.add_argument("--source", type=Path, default=CLASH_RULES_PATH, help="source Clash rules YAML")
    parser.add_argument("--target", type=Path, default=SHADOWROCKET_CONF_PATH, help="target Shadowrocket .conf file")
    args = parser.parse_args(argv)

    overlay = yaml.safe_load(args.source.read_text(encoding="utf-8"))
    if not isinstance(overlay, dict):
        raise ValueError("source Clash overlay must be a YAML mapping")
    rendered = render_shadowrocket_conf(overlay)

    current = args.target.read_text(encoding="utf-8") if args.target.exists() else None
    if current == rendered:
        print(f"Shadowrocket config is current: {args.target}")
        return 0
    if args.check:
        print(f"Shadowrocket config is out of date: {args.target}", file=sys.stderr)
        return 1

    args.target.parent.mkdir(parents=True, exist_ok=True)
    args.target.write_text(rendered, encoding="utf-8")
    print(f"Updated Shadowrocket config: {args.target}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
