#!/usr/bin/env python3
"""Offline unit tests for script/clash/update-pcdn-rules.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest


SCRIPT_PATH = Path(__file__).resolve().parent / "update-pcdn-rules.py"
SPEC = importlib.util.spec_from_file_location("update_pcdn_rules", SCRIPT_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


SAMPLE_ANTI_AD = "\n".join(
    ["# PCDN domains"]
    + [f"vendor{i:02d}.pcdn.invalid" for i in range(1, 31)]
    + ["xycdn.com", "kuiniuca.com", "p2p.qq.com"]
)

SAMPLE_CATS = """\
! Unrelated ad block
||ads.example.com^

! Pcdn BlockList by MkQtS and tianming25
! PCDN domains
||mcdn.bilivideo.cn^
||mcdn.bilivideo.com^
||xycdn.com^
||qn-*pcdn.cdn.huya.com^
||ali-p2p*pull*com^
||p2pup*.gamedl.qq.com^

! HTTPDNS by MkQtS
||doh.dns.apple.com^
||dns.weixin.qq.com^
"""

SAMPLE_WOMSXD = """\
! Bilibili
||*-pcdn-*.biliapi.net^
||stun*.chat.bilibili.com^
! Redundant subdomains covered by xycdn.com and p2p.qq.com
||conf-darwin.xycdn.com^
||seeds*-darwin.xycdn.com^
||musicstun.p2p.qq.com^
||*.p2p.huya.com^
! Kuaishou regex
/^(.+)-p2p-pull\\.(video|live)-voip\\.com$/
! Additional vendor domains
""" + "\n".join(f"||extra{i:02d}.pcdn.invalid^" for i in range(1, 15))

SHAS = [
    "anti-ad=" + "a" * 40,
    "cats-team=" + "b" * 40,
    "womsxd=" + "c" * 40,
]


class PcdnRulesUpdaterTests(unittest.TestCase):
    def write_fixtures(self, root: Path, anti_ad=SAMPLE_ANTI_AD, cats=SAMPLE_CATS, womsxd=SAMPLE_WOMSXD):
        (root / "anti-ad.txt").write_text(anti_ad, encoding="utf-8")
        (root / "cats-team.txt").write_text(cats, encoding="utf-8")
        (root / "womsxd.txt").write_text(womsxd, encoding="utf-8")

    def test_generates_pruned_providers_and_check_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.write_fixtures(root)
            domain_out = root / "pcdn-domain.txt"
            classical_out = root / "pcdn-classical.txt"
            sr_domain_out = root / "sr-pcdn-domain.list"
            sr_wildcard_out = root / "sr-pcdn-wildcard.list"
            argv = [
                "--source-dir", str(root),
                "--domain-target", str(domain_out),
                "--classical-target", str(classical_out),
                "--sr-domain-target", str(sr_domain_out),
                "--sr-wildcard-target", str(sr_wildcard_out),
            ]
            for s in SHAS:
                argv.extend(["--source-commit", s])

            self.assertEqual(MOD.run(argv), 0)
            self.assertEqual(MOD.run(["--check", *argv]), 0)

            domains = [l for l in domain_out.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
            classical = [l for l in classical_out.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
            sr_domains = [l for l in sr_domain_out.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
            sr_wildcards = [l for l in sr_wildcard_out.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]

            # Core domains included; Cats-Team HTTPDNS & ads must NEVER bleed in.
            self.assertIn("+.mcdn.bilivideo.cn", domains)
            self.assertIn("+.mcdn.bilivideo.com", domains)
            self.assertIn("+.xycdn.com", domains)
            self.assertIn("+.p2p.huya.com", domains)
            self.assertIn("+.pcdn.xmcdn.com", domains)
            self.assertIn("+.upos-sz-302ppio.bilivideo.com", domains)
            self.assertIn("+.ppio.cloud", domains)
            self.assertIn("+.onething.net", domains)
            self.assertIn("+.xycloud.com", domains)
            self.assertIn("+.p2cdn.com", domains)
            self.assertIn("+.pcdn.video.qq.com", domains)
            self.assertIn("+.hcdn.video.qq.com", domains)
            self.assertIn("+.p2p-v.byteoversea.com", domains)
            self.assertNotIn("+.doh.dns.apple.com", domains)
            self.assertNotIn("+.dns.weixin.qq.com", domains)
            self.assertNotIn("+.ads.example.com", domains)

            # Redundant subdomains & regexes already covered by xycdn.com / p2p.qq.com are pruned.
            self.assertNotIn("+.conf-darwin.xycdn.com", domains)
            self.assertNotIn("+.musicstun.p2p.qq.com", domains)
            self.assertFalse(any("xycdn" in r for r in classical))

            # Non-redundant dynamic regexes preserved as DOMAIN-REGEX.
            self.assertTrue(any("biliapi\\.net" in r for r in classical))
            self.assertTrue(any("302ppio" in r for r in classical))
            self.assertTrue(any("live)-voip\\.com" in r for r in classical))
            self.assertTrue(all(r.startswith("DOMAIN-REGEX,") for r in classical))

            # Shadowrocket outputs match DOMAIN-SET (.domain) and DOMAIN-WILDCARD syntax.
            self.assertIn(".mcdn.bilivideo.cn", sr_domains)
            self.assertIn(".upos-sz-302ppio.bilivideo.com", sr_domains)
            self.assertEqual(len(sr_domains), len(domains))
            self.assertTrue(all(w.startswith("DOMAIN-WILDCARD,") for w in sr_wildcards))
            self.assertIn("DOMAIN-WILDCARD,*-p2p-pull.live-voip.com", sr_wildcards)
            self.assertIn("DOMAIN-WILDCARD,*-p2p-pull.video-voip.com", sr_wildcards)
            self.assertIn("DOMAIN-WILDCARD,*-pcdn-*.biliapi.net", sr_wildcards)
            self.assertIn("DOMAIN-WILDCARD,*302ppio*.bilivideo.com", sr_wildcards)

    def test_rejects_broad_root_domains(self):
        for bad in ("qq.com", "bilivideo.cn", "apple.com", "smtcdns.net", "douyucdn.cn"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                MOD.check_domain_safe(bad, "test")

    def test_rejects_unscoped_wildcards_and_non_re2_regexes(self):
        for bad_wc in ("*stun*", "*pcdn*", "*.com", "*.*"):
            with self.subTest(bad_wc=bad_wc), self.assertRaises(ValueError):
                MOD.adguard_wildcard_to_regex(bad_wc, "test")
        for bad_re in ("^.*stun.*$", "(?=foo)\\.bar\\.com", "foo\\1\\.bar\\.com"):
            with self.subTest(bad_re=bad_re), self.assertRaises(ValueError):
                MOD.validate_regex(bad_re, "test")

    def test_check_fails_when_provider_is_stale(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.write_fixtures(root)
            domain_out = root / "pcdn-domain.txt"
            classical_out = root / "pcdn-classical.txt"
            sr_domain_out = root / "sr-pcdn-domain.list"
            sr_wildcard_out = root / "sr-pcdn-wildcard.list"
            domain_out.write_text("# stale\n", encoding="utf-8")
            classical_out.write_text("# stale\n", encoding="utf-8")
            sr_domain_out.write_text("# stale\n", encoding="utf-8")
            sr_wildcard_out.write_text("# stale\n", encoding="utf-8")
            argv = [
                "--check",
                "--source-dir", str(root),
                "--domain-target", str(domain_out),
                "--classical-target", str(classical_out),
                "--sr-domain-target", str(sr_domain_out),
                "--sr-wildcard-target", str(sr_wildcard_out),
            ]
            for s in SHAS:
                argv.extend(["--source-commit", s])
            self.assertEqual(MOD.run(argv), 1)

    def test_missing_cats_section_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "Pcdn BlockList"):
            MOD.extract_cats_pcdn_section("! Only ads\n||ad.example.com^\n")


if __name__ == "__main__":
    unittest.main()
