#!/usr/bin/env python3
"""Offline unit tests for scan_store.py."""

import datetime as dt
import unittest

from scan_store import (
    build_base_opportunity,
    classify_actor,
    enrich_from_detail,
    format_pricing,
    generate_markdown_report,
    score_opportunity,
)


class ScanStoreTest(unittest.TestCase):
    def test_format_pricing_models(self):
        self.assertEqual(format_pricing(None), ("FREE", "FREE", False))
        self.assertEqual(
            format_pricing({"pricingModel": "FLAT_PRICE_PER_MONTH", "pricePerUnitUsd": 29}),
            ("FLAT_PRICE_PER_MONTH", "FLAT $29/mo", True),
        )
        self.assertEqual(
            format_pricing({"pricingModel": "PRICE_PER_DATASET_ITEM", "pricePerUnitUsd": 0.002}),
            ("PRICE_PER_DATASET_ITEM", "PPDI $2.00/1k", True),
        )
        ppe = {
            "pricingModel": "PAY_PER_EVENT",
            "pricingPerEvent": {
                "actorChargeEvents": {
                    "result": {
                        "isPrimaryEvent": True,
                        "eventTieredPricingUsd": {"FREE": {"tieredEventPriceUsd": 0.003}},
                    }
                }
            },
        }
        self.assertEqual(format_pricing(ppe), ("PAY_PER_EVENT", "PPE $3.00/1k", True))

    def test_classify_actor(self):
        self.assertEqual(
            classify_actor("1688 Products Search", "1688-search", "Wholesale prices", []),
            ("china_apac", False),
        )
        self.assertEqual(
            classify_actor("TikTok Scraper", "tiktok-scraper", "Extract tiktok videos", []),
            ("mega_social_search", True),
        )
        self.assertEqual(
            classify_actor("Greenhouse Job Scraper", "gh-jobs", "ATS jobs", []),
            ("ats_b2b_gov", False),
        )
        self.assertEqual(
            classify_actor("Leboncoin Scraper", "leboncoin-scraper", "French classifieds", []),
            ("regional_vertical", False),
        )

    def test_enrich_and_score_weak_incumbent(self):
        item = {
            "id": "abc123",
            "title": "1688 Wholesale Scraper",
            "name": "1688-scraper",
            "username": "indie_dev",
            "description": "Scrape 1688 wholesale prices and MOQ",
            "categories": ["ECOMMERCE"],
            "currentPricingInfo": {
                "pricingModel": "FLAT_PRICE_PER_MONTH",
                "pricePerUnitUsd": 25,
            },
            "stats": {
                "totalUsers": 1200,
                "totalRuns": 25000,
                "totalUsers7Days": 45,
                "totalUsers30Days": 180,
                "actorReviewRating": 3.4,
                "actorReviewCount": 8,
            },
        }
        detail = {
            "data": {
                "isDeprecated": False,
                "modifiedAt": "2025-10-01T00:00:00.000Z",
                "taggedBuilds": {"latest": {"finishedAt": "2025-09-01T00:00:00.000Z"}},
                "stats": {
                    "bookmarkCount": 14,
                    "publicActorRunStats30Days": {
                        "TOTAL": 500,
                        "SUCCEEDED": 280,
                        "FAILED": 170,
                        "TIMED-OUT": 50,
                    },
                },
            }
        }
        now = dt.datetime(2026, 12, 13, 0, 0, tzinfo=dt.timezone.utc)
        opp = build_base_opportunity(item, matched_query="1688")
        enrich_from_detail(opp, detail, now)
        score_opportunity(opp)

        self.assertAlmostEqual(opp.fail_rate_30d, 0.44, places=4)
        self.assertGreater(opp.days_since_build, 400)
        self.assertGreater(opp.opportunity_score, 20.0)
        self.assertTrue(any("失败超时" in t for t in opp.weakness_tags))
        self.assertTrue(any("低分" in t for t in opp.weakness_tags))
        self.assertTrue(any("未构建" in t for t in opp.weakness_tags))
        self.assertTrue(any("包月" in t for t in opp.weakness_tags))

        md = generate_markdown_report(now, 100, 1, [opp], [opp])
        self.assertIn("1688 Wholesale Scraper", md)
        self.assertIn("44.0%", md)

    def test_zero_review_rating_treated_as_none(self):
        item = {
            "id": "z1",
            "title": "Zero Review Tool",
            "name": "zero-review-tool",
            "username": "dev",
            "stats": {
                "totalUsers30Days": 90,
                "actorReviewRating": 0,
                "actorReviewCount": 0,
            },
        }
        opp = build_base_opportunity(item)
        self.assertIsNone(opp.rating)
        score_opportunity(opp)
        self.assertIn("高用零评(无强头部)", opp.weakness_tags)

    def test_healthy_actor_gets_no_weakness_tags(self):
        item = {
            "id": "good1",
            "title": "Ashby Jobs Extractor",
            "name": "ashby-jobs",
            "username": "clean_dev",
            "description": "Public Ashby job listings",
            "currentPricingInfo": {"pricingModel": "PAY_PER_EVENT"},
            "stats": {
                "totalUsers30Days": 120,
                "actorReviewRating": 4.9,
                "actorReviewCount": 12,
            },
        }
        detail = {
            "data": {
                "taggedBuilds": {"latest": {"finishedAt": "2026-12-01T00:00:00.000Z"}},
                "stats": {
                    "publicActorRunStats30Days": {
                        "TOTAL": 1000,
                        "SUCCEEDED": 985,
                        "FAILED": 10,
                        "TIMED-OUT": 5,
                    }
                },
            }
        }
        now = dt.datetime(2026, 12, 13, 0, 0, tzinfo=dt.timezone.utc)
        opp = build_base_opportunity(item)
        enrich_from_detail(opp, detail, now)
        score_opportunity(opp)

        self.assertEqual(opp.weakness_tags, [])
        self.assertLess(opp.opportunity_score, 6.0)


if __name__ == "__main__":
    unittest.main()
