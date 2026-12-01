#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线单元测试：不访问网络，只验证纯函数与配置解析。"""

import hashlib
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import glados_checkin as g  # noqa: E402


class ProofTests(unittest.TestCase):
    def test_known_vector(self):
        self.assertEqual(g.proof_for("abc"), g.PROOF_TEST_DIGEST)

    def test_digest_is_sha256_hex(self):
        value = g.proof_for("nonce-123")
        self.assertEqual(len(value), 64)
        self.assertTrue(all(c in "0123456789abcdef" for c in value))
        self.assertEqual(
            value,
            hashlib.sha256(b"nonce-123.glados-observe-v1").hexdigest(),
        )


class ClassifyTests(unittest.TestCase):
    def test_success(self):
        self.assertEqual(g.classify({"code": 0, "message": "Checkin! Got 10"}), "success")

    def test_repeat(self):
        self.assertEqual(
            g.classify({"code": 1, "message": "Checkin Repeats! Please Try Tomorrow"}),
            "repeat",
        )

    def test_turnstile(self):
        self.assertEqual(
            g.classify({"code": 5, "reason": "turnstile", "message": "Cloudflare verification failed"}),
            "turnstile",
        )

    def test_device_mismatch(self):
        self.assertEqual(
            g.classify({"code": 4, "reason": "device-mismatch"}), "device-mismatch"
        )

    def test_auth(self):
        self.assertEqual(g.classify({"code": -2, "message": "没有权限"}), "auth")
        self.assertEqual(g.classify({"http_status": 401}), "auth")

    def test_network_failure(self):
        self.assertEqual(g.classify({"request_failed": True}), "failed")


class ConfigTests(unittest.TestCase):
    def test_single_and_multi_cookie(self):
        env = {"GLADOS_COOKIES": "b=2\n# comment\n\nc=3", "GLADOS_COOKIE": "a=1"}
        with mock.patch.dict(os.environ, env, clear=True):
            accounts = g.load_accounts()
        self.assertEqual([c for c, _ in accounts], ["a=1", "b=2", "c=3"])

    def test_user_agent_assignment(self):
        env = {
            "GLADOS_COOKIES": "a=1\nb=2",
            "GLADOS_USER_AGENTS": "UA-ONE\nUA-TWO",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            accounts = g.load_accounts()
        self.assertEqual([ua for _, ua in accounts], ["UA-ONE", "UA-TWO"])

    def test_fallback_user_agent(self):
        env = {"GLADOS_COOKIE": "a=1", "GLADOS_USER_AGENT": "CUSTOM"}
        with mock.patch.dict(os.environ, env, clear=True):
            accounts = g.load_accounts()
        self.assertEqual(accounts[0][1], "CUSTOM")

    def test_chrome_headers_follow_user_agent(self):
        headers = g.browser_headers(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        self.assertEqual(headers["Sec-CH-UA-Platform"], '"macOS"')
        self.assertIn('v="131"', headers["Sec-CH-UA"])

    def test_cookie_masking_hides_values(self):
        masked = g.mask_cookie("gld:sess=secret; gld:sess.sig=signature")
        self.assertNotIn("secret", masked)
        self.assertNotIn("signature", masked)
        self.assertIn("gld:sess=***", masked)


class CheckinFlowTests(unittest.TestCase):
    def test_challenge_then_signed_post(self):
        calls = []

        def fake_api(session, method, path, cookie, ua, domain, payload=None, timeout=None):
            calls.append((method, path, domain, payload))
            if path.endswith("/challenge"):
                return {"code": 0, "nonce": "nonce-1", "ttl": 300000}
            return {"code": 0, "points": 12}

        with mock.patch.object(g, "api_call", side_effect=fake_api), \
                mock.patch.object(g.time, "sleep", return_value=None):
            result = g.api_checkin(object(), "c=1", "UA", ["https://glados.cloud"])

        self.assertEqual(result["code"], 0)
        self.assertEqual([c[1] for c in calls], ["/api/user/checkin/challenge", "/api/user/checkin"])
        payload = calls[1][3]
        self.assertEqual(payload["token"], "glados.cloud")
        self.assertEqual(payload["nonce"], "nonce-1")
        self.assertEqual(payload["proof"], g.proof_for("nonce-1"))

    def test_challenge_auth_failure_does_not_post(self):
        calls = []

        def fake_api(session, method, path, cookie, ua, domain, payload=None, timeout=None):
            calls.append(path)
            return {"code": -2, "message": "没有权限"}

        with mock.patch.object(g, "api_call", side_effect=fake_api):
            result = g.api_checkin(object(), "c=1", "UA", ["https://glados.cloud"])

        self.assertEqual(g.classify(result), "auth")
        self.assertEqual(calls, ["/api/user/checkin/challenge"])

    def test_short_ttl_is_rejected(self):
        with mock.patch.object(g, "api_call", return_value={"code": 0, "nonce": "n", "ttl": 100}):
            result = g.api_checkin(object(), "c=1", "UA", ["https://glados.cloud"])
        self.assertTrue(result.get("request_failed"))


class NotifyTests(unittest.TestCase):
    def test_all_repeat_is_silent_after_daily_notification(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(g.should_notify([{"status": "repeat"}], notified_today=True))

    def test_repeat_notifies_before_daily_notification(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(g.should_notify([{"status": "repeat"}], notified_today=False))

    def test_repeat_can_be_forced(self):
        with mock.patch.dict(os.environ, {"GLADOS_NOTIFY_REPEAT": "1"}, clear=True):
            self.assertTrue(g.should_notify([{"status": "repeat"}], notified_today=True))

    def test_success_and_failure_notify(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(g.should_notify([{"status": "success"}], notified_today=True))
            self.assertTrue(g.should_notify([{"status": "turnstile"}], notified_today=True))
            self.assertTrue(g.should_notify([{"status": "repeat"}, {"status": "auth"}], notified_today=True))
            self.assertTrue(g.should_notify([{"status": "repeat"}, {"status": "success"}], notified_today=True))

    def test_notification_state_round_trip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            with mock.patch.dict(os.environ, {"GLADOS_NOTIFY_STATE": path}, clear=True):
                self.assertEqual(g.load_notified_date(), "")
                g.save_notified_date("2026-11-19")
                self.assertEqual(g.load_notified_date(), "2026-11-19")


if __name__ == "__main__":
    unittest.main(verbosity=2)

class RemoteHeaderTests(unittest.TestCase):
    def test_hybrid_header_override(self):
        mac_ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/157.0.0.0 Safari/537.36"
        )
        headers = g._hybrid_checkin_headers({"user-agent": "Linux", "accept": "*/*"}, mac_ua)
        self.assertEqual(headers["user-agent"], mac_ua)
        self.assertEqual(headers["sec-ch-ua-platform"], '"macOS"')
        self.assertIn('"Google Chrome";v="157"', headers["sec-ch-ua"])
        self.assertEqual(headers["accept"], "*/*")

    def test_remote_mac_ua_uses_browser_major(self):
        class Browser:
            version = "152.0.7357.0"

        ua = g._remote_mac_ua(Browser())
        self.assertIn("Macintosh", ua)
        self.assertIn("Chrome/152.0.0.0", ua)

class FakeRoute:
    def __init__(self):
        self.kwargs = None

    def continue_(self, **kwargs):
        self.kwargs = kwargs


class FakeRequest:
    def __init__(self, method, url, headers=None):
        self.method = method
        self.url = url
        self.headers = headers or {}


class FakePage:
    def __init__(self):
        self.pattern = None
        self.handler = None

    def route(self, pattern, handler):
        self.pattern = pattern
        self.handler = handler


class HybridRouteTests(unittest.TestCase):
    def setUp(self):
        self.mac_ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/157.0.0.0 Safari/537.36"
        )

    def test_only_checkin_post_gets_mac_headers(self):
        page = FakePage()
        g._install_checkin_header_override(page, self.mac_ua)
        self.assertEqual(page.pattern, "**/api/user/checkin")

        post = FakeRoute()
        page.handler(post, FakeRequest("POST", "https://glados.cloud/api/user/checkin"))
        self.assertEqual(post.kwargs["headers"]["user-agent"], self.mac_ua)
        self.assertEqual(post.kwargs["headers"]["sec-ch-ua-platform"], '"macOS"')

        get = FakeRoute()
        page.handler(get, FakeRequest("GET", "https://glados.cloud/api/user/checkin/challenge"))
        self.assertNotIn("headers", get.kwargs or {})

class CdpUrlTests(unittest.TestCase):
    def test_ip_url_unchanged(self):
        self.assertEqual(
            g._resolve_cdp_url("http://127.0.0.1:9224"), "http://127.0.0.1:9224"
        )

    def test_localhost_resolves_to_ip(self):
        self.assertEqual(
            g._resolve_cdp_url("http://localhost:9224"), "http://127.0.0.1:9224"
        )


class PreCheckSkipTests(unittest.TestCase):
    def test_checked_in_today_matches_checkin_detail_and_ignores_other_business(self):
        points_res = {
            "history": [
                {"time": 1000, "change": "10", "business": "system:referral", "detail": "2026-12-01"},
                {"time": 1000, "change": "2", "business": "system:checkin", "detail": "2026-11-30"},
            ]
        }
        self.assertFalse(g.checked_in_today(points_res, today="2026-12-01"))
        self.assertTrue(g.checked_in_today(points_res, today="2026-11-30"))

    def test_checked_in_today_matches_timestamp_fallback(self):
        ts_ms = int(g.datetime(2026, 12, 1, 9, 30, 0).timestamp() * 1000)
        points_res = {
            "history": [
                {"time": ts_ms, "change": "0", "business": "system:checkin", "detail": ""},
            ]
        }
        self.assertTrue(g.checked_in_today(points_res, today="2026-12-01"))
        self.assertFalse(g.checked_in_today(points_res, today="2026-12-02"))

    def test_run_account_skips_browser_and_api_when_already_checked_in_today(self):
        with mock.patch.object(
            g,
            "account_overview",
            return_value=("user@example.com", "24", "66", "+2", 21, True),
        ), mock.patch.object(
            g, "browser_checkin", side_effect=AssertionError("should not open browser")
        ), mock.patch.object(
            g, "api_checkin", side_effect=AssertionError("should not post checkin")
        ):
            res = g.run_account(0, "gld:sess=1", "UA", ["https://glados.cloud"], "browser", False)

        self.assertEqual(res["status"], "repeat")
        self.assertEqual(res["points"], "66")
        self.assertEqual(res["gain"], "+2")
        self.assertEqual(res["streak"], 21)

    def test_run_account_force_overrides_history_skip(self):
        with mock.patch.object(
            g,
            "account_overview",
            return_value=("user@example.com", "24", "66", "+2", 21, True),
        ), mock.patch.object(
            g,
            "browser_checkin",
            return_value={"code": 1, "message": "Checkin Repeats! Please Try Tomorrow"},
        ) as browser_mock:
            res = g.run_account(
                0, "gld:sess=1", "UA", ["https://glados.cloud"], "browser", False, force=True
            )

        browser_mock.assert_called_once()
        self.assertEqual(res["status"], "repeat")
