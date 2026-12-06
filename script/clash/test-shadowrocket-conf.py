#!/usr/bin/env python3
"""Offline tests for script/clash/generate-shadowrocket-conf.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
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
        deepseek_idx = rules.index("DOMAIN-SUFFIX,deepseek.com,PROXY")
        cn_dom_idx = rules.index(f"DOMAIN-SET,{MOD.BM7_RAW}/ChinaMaxNoIP/ChinaMaxNoIP_Domain.list,DIRECT")
        global_dom_idx = rules.index(f"DOMAIN-SET,{MOD.BM7_RAW}/Global/Global_Domain.list,PROXY")
        geoip_cn_idx = rules.index("GEOIP,CN,DIRECT")
        final_idx = rules.index("FINAL,PROXY")

        self.assertTrue(
            priv_idx < ad_dom_idx < ad_ip_idx < pcdn_dom_idx < pcdn_wc_idx < deepseek_idx < cn_dom_idx < global_dom_idx < geoip_cn_idx < final_idx,
            "Shadowrocket rule precedence order broken",
        )
        self.assertEqual(final_idx, len(rules) - 1)

    def test_unknown_rule_fails_closed(self):
        with self.assertRaises(ValueError):
            MOD.translate_rule("GEOSITE,unknown-new-site,PROXY")
        with self.assertRaises(ValueError):
            MOD.translate_rule("RULE-SET,unknown-provider,REJECT")

    def test_cli_generates_and_check_detects_drift(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "dmit.conf"
            self.assertEqual(MOD.main(["--source", str(MOD.CLASH_RULES_PATH), "--target", str(target)]), 0)
            self.assertEqual(MOD.main(["--check", "--source", str(MOD.CLASH_RULES_PATH), "--target", str(target)]), 0)
            target.write_text("# stale\n", encoding="utf-8")
            self.assertEqual(MOD.main(["--check", "--source", str(MOD.CLASH_RULES_PATH), "--target", str(target)]), 1)


if __name__ == "__main__":
    unittest.main()
