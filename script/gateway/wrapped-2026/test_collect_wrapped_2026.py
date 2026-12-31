#!/usr/bin/env python3
"""Unit tests for collect_wrapped_2026.py aggregation, dedup, and UA parsing."""

from __future__ import annotations

import unittest
from datetime import timezone, timedelta

import collect_wrapped_2026 as mod


class TestCollectWrapped2026(unittest.TestCase):
    def test_classify_user_agent(self) -> None:
        self.assertEqual(mod.classify_user_agent("Codex Desktop/1.0"), "codex")
        self.assertEqual(mod.classify_user_agent("Codex"), "codex")
        self.assertEqual(mod.classify_user_agent("codex-tui/0.177.4"), "codex-cli")
        self.assertEqual(mod.classify_user_agent("deepseek-harness/0.2.2-rc.5"), "deepseek-harness")
        self.assertEqual(mod.classify_user_agent("opencode/1.18.29"), "opencode")
        self.assertEqual(mod.classify_user_agent("ZCode/4.2.1"), "zcode")
        self.assertEqual(mod.classify_user_agent("WorkBuddy/5.12.3"), "workbuddy")
        self.assertEqual(mod.classify_user_agent("orca_desktop/0.180.0"), "orca")
        self.assertEqual(mod.classify_user_agent("claude-cli/2.1.0 (external, t3-code)"), "t3-code")
        self.assertEqual(mod.classify_user_agent("Python-urllib/3.12"), "")

    def test_pick_effective_model(self) -> None:
        self.assertEqual(mod.pick_effective_model("auto", "gpt-6.3-astra", "", ""), "gpt-6.3-astra")
        self.assertEqual(mod.pick_effective_model("gpt-6.1-sol", "gpt-6.1-sol", "", ""), "gpt-6.1-sol")
        self.assertEqual(mod.pick_effective_model("", "", "deepseek-v4-pro", ""), "deepseek-v4-pro")

    def test_sweep_line_peak_cross_region(self) -> None:
        # West has 2 overlapping, Tokyo has 2 overlapping at same time -> peak 4
        intervals = [
            (1000, 5000),
            (2000, 6000),
            (3000, 4000),
            (3500, 7000),
            (6000, 8000),  # starts exactly when (2000, 6000) ends -> not concurrent
        ]
        peak, ts = mod.sweep_line_peak(intervals)
        self.assertEqual(peak, 4)
        self.assertEqual(ts, 3500)

    def test_assemble_bundle_merges_regions_and_ranks_teams(self) -> None:
        def make_raw(req: int, tok: int, people: list[str], day: int, intervals: list[list[int]]) -> dict:
            return {
                "requests": req,
                "total_tokens": tok,
                "read_tokens": int(tok * 0.9),
                "output_tokens": int(tok * 0.1),
                "cache_read_tokens": int(tok * 0.7),
                "cost_usd": 100.0,
                "unpriced_requests": 0,
                "weekend_requests": 10,
                "top_effort_tokens": int(tok * 0.4),
                "hourly_requests": [0] * 10 + [req] + [0] * 13,
                "active_days": [day, day + 1],
                "models": {
                    "gpt-6.3-astra": [tok, 100.0, "2026-08-01", int(tok * 0.2), 40.0, int(tok * 0.7), 14.0],
                },
                "months": {"2026-08": [100.0, tok, people]},
                "activity": [[day * 24 + 10, "gpt-6.3-astra", tok]],
                "clients": {"codex": req},
                "client_first_day": "2026-08-01",
                "people": people,
                "longest": [180000, 1785550000000, "gpt-6.3-astra", 4200],
                "hot_intervals": intervals,
                "top_minute_overlaps": [],
            }

        west_res = {
            "scopes": {
                "dept": make_raw(100, 1_000_000, ["p1", "p2"], 212, [[1000, 5000], [2000, 6000]]),
                "cloud_dev": make_raw(90, 900_000, ["p1", "p2"], 212, [[1000, 5000], [2000, 6000]]),
            }
        }
        tokyo_res = {
            "scopes": {
                "dept": make_raw(50, 500_000, ["p2", "p3"], 212, [[3000, 5500]]),
                "bigdata": make_raw(30, 300_000, ["p2"], 212, [[3000, 5500]]),
                "arch": make_raw(20, 200_000, ["p3"], 212, [[3000, 5500]]),
                "iot": make_raw(0, 0, [], 212, []),
                "pm": make_raw(0, 0, [], 212, []),
                "ops": make_raw(0, 0, [], 212, []),
                "edge_pm": make_raw(0, 0, [], 212, []),
                "qa": make_raw(0, 0, [], 212, []),
            }
        }
        bundle = mod.assemble_bundle(2026, "数字科技部AI网关", {"west": west_res, "tokyo": tokyo_res}, fixed_cost_usd=10.0)
        dept = bundle["scopes"][0]
        self.assertEqual(dept["id"], "department")
        self.assertEqual(dept["summary"]["totals"]["requests"], 150)
        self.assertEqual(dept["summary"]["totals"]["total_tokens"], 1_500_000)
        self.assertEqual(dept["summary"]["totals"]["unpriced_requests"], 0)
        self.assertAlmostEqual(dept["summary"]["totals"]["actual_cost_usd"], 10.0, places=2)
        self.assertAlmostEqual(dept["summary"]["totals"]["saved_cost_usd"], 190.0, places=2)
        # Distinct users across west & tokyo: p1, p2, p3 -> 3 (p2 deduplicated!)
        self.assertEqual(dept["crew"]["active_users"], 3)
        # Cross-region simultaneous peak concurrency: 2 (west) + 1 (tokyo) = 3!
        self.assertEqual(dept["highlights"]["concurrency"]["peak"], 3)
        # Cache saving: 0.7M * (40 / 0.2M) - 14 = 140 - 14 = 126 per region -> 252
        self.assertAlmostEqual(dept["summary"]["cache_saving_usd"], 252.0, places=2)
        # Team ranking: cloud_dev (900k) #1, bigdata (300k) #2, arch (200k) #3
        ranked_ids = [item["id"] for item in dept["teams"]["items"][:3]]
        self.assertEqual(ranked_ids, ["cloud_dev", "bigdata", "arch"])
        # Unattributed legacy tokens = 1.5M - (900k+300k+200k) = 100k
        self.assertEqual(dept["teams"]["unattributed_tokens"], 100_000)


if __name__ == "__main__":
    unittest.main()
