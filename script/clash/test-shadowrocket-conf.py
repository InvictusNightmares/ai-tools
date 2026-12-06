#!/usr/bin/env python3
"""Offline tests for script/clash/generate-shadowrocket-conf.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sys
import tempfile
import unittest
import yaml


SCRIPT_PATH = Path(__file__).resolve().parent / "generate-shadowrocket-conf.py"
SPEC = importlib.util.spec_from_file_location("generate_shadowrocket_conf", SCRIPT_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


class ShadowrocketConfTests(unittest.TestCase):
    def test_translates_live_dmit_rules_preserving_order_and_invariants(self):
        overlay = yaml.safe_load(MOD.CLASH_RULES_PATH.read_text(encoding="utf-8"))
        rendered = MOD.render_shadowrocket_conf(overlay)

        self.assertIn("ipv6 = false", rendered)
        self.assertIn("block-quic = all-proxy", rendered)
        self.assertIn("dns-server = https://223.5.5.5/dns-query, https://doh.pub/dns-query", rendered)
        self.assertIn("update-url = https://raw.githubusercontent.com/InvictusNightmares/ai-tools/main/config/shadowrocket/dmit.conf", rendered)

        rules = [
            line for line in rendered.split("[Rule]\n", 1)[1].split("\n[Host]", 1)[0].splitlines()
            if line.strip() and not line.startswith("#")
        ]
        # No Clash-only keywords leaked into Shadowrocket config.
        self.assertFalse(any(r.startswith(("GEOSITE,", "MATCH,")) for r in rules))

        priv_idx = rules.index("IP-CIDR,192.168.0.0/16,DIRECT,no-resolve")
        ad_dom_idx = rules.index(f"DOMAIN-SET,{MOD.REPO_RAW}/config/shadowrocket/rule-providers/johnshall-ad-domain.list,REJECT")
        ad_ip_idx = rules.index(f"RULE-SET,{MOD.REPO_RAW}/config/clash/rule-providers/johnshall-shadowrocket-ad-ip.txt,REJECT,no-resolve")
        pcdn_dom_idx = rules.index(f"DOMAIN-SET,{MOD.REPO_RAW}/config/shadowrocket/rule-providers/pcdn-domain.list,REJECT")
        pcdn_wc_idx = rules.index(f"RULE-SET,{MOD.REPO_RAW}/config/shadowrocket/rule-providers/pcdn-wildcard.list,REJECT")
        url_re_mcdn_idx = rules.index(MOD.SHADOWROCKET_PCDN_URL_REGEXES[0])
        url_re_httpdns_idx = rules.index(MOD.SHADOWROCKET_PCDN_URL_REGEXES[1])
        deepseek_idx = rules.index("DOMAIN-SUFFIX,deepseek.com,PROXY")
        cn_dom_idx = rules.index(f"DOMAIN-SET,{MOD.BM7_RAW}/ChinaMaxNoIP/ChinaMaxNoIP_Domain.list,DIRECT")
        global_dom_idx = rules.index(f"DOMAIN-SET,{MOD.BM7_RAW}/Global/Global_Domain.list,PROXY")
        geoip_cn_idx = rules.index("GEOIP,CN,DIRECT")
        final_idx = rules.index("FINAL,PROXY")

        self.assertTrue(
            priv_idx < ad_dom_idx < ad_ip_idx < pcdn_dom_idx < pcdn_wc_idx < url_re_mcdn_idx < url_re_httpdns_idx < deepseek_idx < cn_dom_idx < global_dom_idx < geoip_cn_idx < final_idx,
            "Shadowrocket rule precedence order broken",
        )
        self.assertEqual(final_idx, len(rules) - 1)

    def test_pcdn_url_regexes_match_mcdn_and_spare_official_cdns(self):
        mcdn_re = re.compile(MOD.SHADOWROCKET_PCDN_URL_REGEXES[0].split(",", 2)[1])
        httpdns_re = re.compile(MOD.SHADOWROCKET_PCDN_URL_REGEXES[1].split(",", 2)[1])

        # Must block raw-IP :8000/v1/resource/ & :4480 PCDN proxies (even when origin os= is estgoss/cosbv/bcache),
        # explicit mcdn/302ppio URLs, and both bilivideo & Alibaba IP HTTPDNS PCDN lookups.
        for bad_url in (
            "http://180.153.163.184:8000/v1/resource/upgcxcode/83/59/1-1.m4s?os=mcdn&og=hw",
            "http://1.58.218.153:8000/v1/resource/upgcxcode/46/56/1-1.m4s?os=estgoss&og=ali",
            "http://116.196.142.99:8000/v1/resource/upgcxcode/46/56/1-1.m4s?os=cosbv&og=hw",
            "http://180.153.163.246:8000/v1/resource/upgcxcode/06/37/1-1.m4s?os=bcache&og=cos",
            "http://117.186.78.114:4480/upgcxcode/31/38/1-1.m4s?a=1&os=mcdn",
            "http://222.73.154.194:8000/v1/resource/upgcxcode/89/28/1-1.m4s?os=302ppio&nbs=1",
            "http://upos-sz-302ppio.bilivideo.com/upgcxcode/27/18/1-1.m4s?os=302ppio&og=hw",
        ):
            self.assertRegex(bad_url, mcdn_re)
        for bad_dns in (
            "http://httpdns.bilivideo.com/resolve?host=upos-sz-302ppio.bilivideo.com&sign=abc",
            "http://httpdns.bilivideo.com/resolve?host=foo.nexusedgeio.com&sign=abc",
            "http://203.119.238.240/191607/resolve?host=upos-sz-302ppio.bilivideo.com&query=4,6",
        ):
            self.assertRegex(bad_dns, httpdns_re)

        # Must NOT block port-80 commercial CDNs, port-80 bcache, live streams, or normal HTTPDNS API resolution.
        for safe_url in (
            "http://upos-sz-estgoss.bilivideo.com/upgcxcode/72/52/1-1.m4s?os=estgoss&og=ali",
            "http://upos-sz-mirrorcos.bilivideo.com/upgcxcode/06/37/1-1.m4s?os=cosbv&og=cos",
            "http://61.147.236.2/upgcxcode/21/97/1-1.m4s?os=bcache&og=hw",
            "http://116.207.163.6/upgcxcode/06/37/1-1.m4s?os=bcache&og=hw",
            "http://zz12.yirujs.com/upgcxcode/26/97/1-1.m4s?os=hwbv&og=hw",
            "http://d1--cn-gotcha208.bilivideo.com/live-bvc/123/index.m3u8?expires=1",
            "http://113.240.104.55/live-bvc/717323/index.m3u8?expires=1",
        ):
            self.assertNotRegex(safe_url, mcdn_re)
        for safe_dns in (
            "http://httpdns.bilivideo.com/resolve?host=api.bilibili.com&sign=abc",
            "http://httpdns.bilivideo.com/resolve?host=upos-sz-mirrorcos.bilivideo.com&sign=abc",
            "http://203.119.206.8/191607/resolve?host=upos-sz-mirrorhw.bilivideo.com&query=4,6",
            "http://httpdns.bilivideo.com/resolve?host=zz12.yirujs.com&sign=abc",
        ):
            self.assertNotRegex(safe_dns, httpdns_re)

    def test_unknown_rule_fails_closed(self):
        with self.assertRaises(ValueError):
            MOD.translate_rule("GEOSITE,unknown-new-site,PROXY")
        with self.assertRaises(ValueError):
            MOD.translate_rule("RULE-SET,unknown-provider,REJECT")
        with self.assertRaises(ValueError):
            MOD.translate_rule("AND,((DST-PORT,9999),(NETWORK,TCP)),REJECT")

    def test_cli_generates_and_check_detects_drift(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "dmit.conf"
            self.assertEqual(MOD.main(["--source", str(MOD.CLASH_RULES_PATH), "--target", str(target)]), 0)
            self.assertEqual(MOD.main(["--check", "--source", str(MOD.CLASH_RULES_PATH), "--target", str(target)]), 0)
            target.write_text("# stale\n", encoding="utf-8")
            self.assertEqual(MOD.main(["--check", "--source", str(MOD.CLASH_RULES_PATH), "--target", str(target)]), 1)


if __name__ == "__main__":
    unittest.main()
