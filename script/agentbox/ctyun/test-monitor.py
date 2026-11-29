#!/usr/bin/env python3
"""Unit tests for the agentbox-ctyun keepalive watchdog."""

import datetime as dt
import http.client
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).with_name("monitor.py")
SPEC = importlib.util.spec_from_file_location("ctyun_monitor", MODULE_PATH)
assert SPEC and SPEC.loader
monitor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(monitor)


class CtyunMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ctyun-monitor-test-")
        self.health = pathlib.Path(self.tmp.name) / "health.json"
        self.now = dt.datetime(2026, 11, 28, 4, 0, 0, tzinfo=dt.timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def write_health(self, state: str, delta_seconds: int):
        ts = self.now - dt.timedelta(seconds=delta_seconds)
        self.health.write_text(json.dumps({"State": state, "Time": ts.isoformat()}), encoding="utf-8")

    def test_healthy_stays_quiet(self):
        self.write_health("connected", 30)
        verdict = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        self.assertTrue(verdict["ok"])
        sent = []
        action, state = monitor.decide_and_act(
            verdict, {"status": "healthy", "reason": None, "last_alert_ts": 0},
            self.now, 3600, "agentbox", lambda t, m: sent.append((t, m)) or "mid-1",
        )
        self.assertEqual(action, "healthy_quiet")
        self.assertEqual(sent, [])
        self.assertEqual(state["status"], "healthy")

    def test_stale_health_alerts_once_then_cools_down_and_recovers(self):
        self.write_health("connected", 400)
        verdict = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason_key"], "health=health_stale")
        sent = []
        sender = lambda t, m: sent.append((t, m)) or f"mid-{len(sent)}"

        action1, state1 = monitor.decide_and_act(
            verdict, {"status": "healthy", "reason": None, "reason_key": None, "last_alert_ts": 0},
            self.now, 3600, "agentbox", sender,
        )
        self.assertEqual(action1, "alert_sent")
        self.assertEqual(len(sent), 1)
        self.assertEqual(state1["status"], "alerting")
        self.assertEqual(state1["reason_key"], "health=health_stale")

        # 5 minutes later, re-evaluating produces a larger age (700s vs 400s) -> must STILL suppress by cooldown
        later = self.now + dt.timedelta(minutes=5)
        verdict_later = monitor.evaluate("agentbox-ctyun", self.health, later, 240, lambda _: (True, "running:healthy"))
        self.assertNotEqual(verdict_later["reason"], verdict["reason"])
        self.assertEqual(verdict_later["reason_key"], "health=health_stale")
        action2, state2 = monitor.decide_and_act(verdict_later, state1, later, 3600, "agentbox", sender)
        self.assertEqual(action2, "suppressed_cooldown")
        self.assertEqual(len(sent), 1)

        # If a different root cause appears during cooldown (e.g. container exits), alert immediately
        escalated = monitor.evaluate("agentbox-ctyun", self.health, later, 240, lambda _: (False, "container_not_running:false"))
        self.assertEqual(escalated["reason_key"], "container=container_not_running:false; health=health_stale")
        action_esc, state_esc = monitor.decide_and_act(escalated, state2, later, 3600, "agentbox", sender)
        self.assertEqual(action_esc, "alert_sent")
        self.assertEqual(len(sent), 2)

        # After cooldown expires on original state -> re-alerts
        after_cd = self.now + dt.timedelta(seconds=3601)
        verdict_after = monitor.evaluate("agentbox-ctyun", self.health, after_cd, 240, lambda _: (True, "running:healthy"))
        action3, state3 = monitor.decide_and_act(verdict_after, state2, after_cd, 3600, "agentbox", sender)
        self.assertEqual(action3, "alert_sent")
        self.assertEqual(len(sent), 3)

        # Recovery -> sends one recovery notice and resets state
        self.write_health("connected", 10)
        ok_verdict = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        action4, state4 = monitor.decide_and_act(ok_verdict, state3, after_cd, 3600, "agentbox", sender)
        self.assertEqual(action4, "recovered_notified")
        self.assertEqual(len(sent), 4)
        self.assertIn("恢复", sent[-1][0])
        self.assertEqual(state4["status"], "healthy")

    def test_unhealthy_container_or_retrying_state_triggers_alert(self):
        self.write_health("retrying", 5)
        verdict = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (False, "container_unhealthy:unhealthy"))
        self.assertFalse(verdict["ok"])
        self.assertIn("container=container_unhealthy:unhealthy", verdict["reason"])
        self.assertIn("health=keepalive_state_retrying", verdict["reason"])

    def test_future_timestamp_rejected_and_deduped(self):
        self.write_health("connected", -500)
        verdict1 = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        self.assertFalse(verdict1["ok"])
        self.assertIn("health_future_timestamp", verdict1["reason"])
        self.assertEqual(verdict1["reason_key"], "health=health_future_timestamp")
        sent = []
        sender = lambda t, m: sent.append((t, m)) or f"mid-{len(sent)}"
        a1, st1 = monitor.decide_and_act(verdict1, {"status": "healthy", "reason": None, "reason_key": None, "last_alert_ts": 0}, self.now, 3600, "agentbox", sender)
        self.assertEqual(a1, "alert_sent")
        later = self.now + dt.timedelta(seconds=60)
        verdict2 = monitor.evaluate("agentbox-ctyun", self.health, later, 240, lambda _: (True, "running:healthy"))
        self.assertNotEqual(verdict2["reason"], verdict1["reason"])
        a2, _ = monitor.decide_and_act(verdict2, st1, later, 3600, "agentbox", sender)
        self.assertEqual(a2, "suppressed_cooldown")
        self.assertEqual(len(sent), 1)

    def test_non_dict_health_json_handled_cleanly(self):
        self.health.write_text("[]", encoding="utf-8")
        verdict = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason_key"], "health=health_file_schema_invalid")

    def test_dry_run_never_sends(self):
        self.write_health("login-required", 10)
        verdict = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        sent = []
        action, _ = monitor.decide_and_act(
            verdict, {"status": "healthy", "reason": None, "last_alert_ts": 0},
            self.now, 3600, "agentbox", lambda t, m: sent.append((t, m)) or "mid", dry_run=True,
        )
        self.assertEqual(action, "alert_sent")
        self.assertEqual(sent, [])

    def test_transient_retrying_debounces_single_sample_and_recovers_quietly(self):
        self.write_health("retrying", 5)
        verdict = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        self.assertFalse(verdict["ok"])
        sent = []
        sender = lambda t, m: sent.append((t, m)) or f"mid-{len(sent)}"

        # First retrying sample while container is still healthy -> record streak=1, no alert
        a1, st1 = monitor.decide_and_act(verdict, monitor._default_state(), self.now, 3600, "agentbox", sender)
        self.assertEqual(a1, "retrying_pending")
        self.assertEqual(st1["status"], "healthy")
        self.assertEqual(st1["retrying_streak"], 1)
        self.assertEqual(sent, [])

        # Next sample recovers -> resets streak quietly, no false recovery alert
        t2 = self.now + dt.timedelta(minutes=5)
        self.now = t2
        self.write_health("connected", 5)
        ok_verdict = monitor.evaluate("agentbox-ctyun", self.health, t2, 240, lambda _: (True, "running:healthy"))
        a2, st2 = monitor.decide_and_act(ok_verdict, st1, t2, 3600, "agentbox", sender)
        self.assertEqual(a2, "healthy_quiet")
        self.assertEqual(st2["retrying_streak"], 0)
        self.assertEqual(sent, [])

    def test_consecutive_retrying_alerts_on_second_sample_despite_fresh_timestamp(self):
        sent = []
        sender = lambda t, m: sent.append((t, m)) or f"mid-{len(sent)}"

        # Sample 1: retrying with fresh 5s timestamp (Program.cs refreshes Time every 60s)
        self.write_health("retrying", 5)
        v1 = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        a1, st1 = monitor.decide_and_act(v1, monitor._default_state(), self.now, 3600, "agentbox", sender)
        self.assertEqual(a1, "retrying_pending")
        self.assertEqual(st1["retrying_streak"], 1)
        self.assertEqual(len(sent), 0)

        # Sample 2 (5 minutes later, still fresh timestamp) -> streak=2 -> alert!
        t2 = self.now + dt.timedelta(minutes=5)
        self.now = t2
        self.write_health("retrying", 8)
        v2 = monitor.evaluate("agentbox-ctyun", self.health, t2, 240, lambda _: (True, "running:healthy"))
        a2, st2 = monitor.decide_and_act(v2, st1, t2, 3600, "agentbox", sender)
        self.assertEqual(a2, "alert_sent")
        self.assertEqual(st2["status"], "alerting")
        self.assertEqual(st2["retrying_streak"], 2)
        self.assertEqual(len(sent), 1)
        self.assertIn("第 2 次", sent[0][1])

        # Sample 3 within cooldown -> suppressed, but retrying_streak keeps incrementing
        t3 = t2 + dt.timedelta(minutes=5)
        self.now = t3
        self.write_health("retrying", 6)
        v3 = monitor.evaluate("agentbox-ctyun", self.health, t3, 240, lambda _: (True, "running:healthy"))
        a3, st3 = monitor.decide_and_act(v3, st2, t3, 3600, "agentbox", sender)
        self.assertEqual(a3, "suppressed_cooldown")
        self.assertEqual(st3["retrying_streak"], 3)
        self.assertEqual(len(sent), 1)

        # Sample 4 after cooldown -> re-alerts with accurate streak count (4, not frozen at 3)
        t3b = t2 + dt.timedelta(seconds=3601)
        self.now = t3b
        self.write_health("retrying", 6)
        v3b = monitor.evaluate("agentbox-ctyun", self.health, t3b, 240, lambda _: (True, "running:healthy"))
        a3b, st3b = monitor.decide_and_act(v3b, st3, t3b, 3600, "agentbox", sender)
        self.assertEqual(a3b, "alert_sent")
        self.assertEqual(st3b["retrying_streak"], 4)
        self.assertIn("第 4 次", sent[-1][1])
        self.assertEqual(len(sent), 2)

        # Recovery after alerting -> notifies and resets streak
        t4 = t3b + dt.timedelta(minutes=5)
        self.now = t4
        self.write_health("connected", 4)
        v4 = monitor.evaluate("agentbox-ctyun", self.health, t4, 240, lambda _: (True, "running:healthy"))
        a4, st4 = monitor.decide_and_act(v4, st3b, t4, 3600, "agentbox", sender)
        self.assertEqual(a4, "recovered_notified")
        self.assertEqual(st4["status"], "healthy")
        self.assertEqual(st4["retrying_streak"], 0)
        self.assertEqual(len(sent), 3)

    def test_retrying_with_unhealthy_container_or_fatal_state_alerts_immediately(self):
        sent = []
        sender = lambda t, m: sent.append((t, m)) or f"mid-{len(sent)}"
        self.write_health("retrying", 5)
        v_unhealthy = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (False, "container_unhealthy:unhealthy"))
        a1, st1 = monitor.decide_and_act(v_unhealthy, monitor._default_state(), self.now, 3600, "agentbox", sender)
        self.assertEqual(a1, "alert_sent")
        self.assertEqual(st1["retrying_streak"], 0)
        self.assertEqual(len(sent), 1)

        self.write_health("login-required", 5)
        v_fatal = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        a2, st2 = monitor.decide_and_act(v_fatal, monitor._default_state(), self.now, 3600, "agentbox", sender)
        self.assertEqual(a2, "alert_sent")
        self.assertEqual(st2["retrying_streak"], 0)
        self.assertEqual(len(sent), 2)

    def test_network_error_during_send_is_caught_and_preserves_retryable_state(self):
        def failing_sender(_t, _m):
            raise urllib.error.URLError("temporary dns failure")

        self.write_health("retrying", 5)
        v = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        st_pending = {**monitor._default_state(), "retrying_streak": 1}
        a_fail, st_after = monitor.decide_and_act(v, st_pending, self.now, 3600, "agentbox", failing_sender)
        self.assertEqual(a_fail, "alert_notify_failed")
        self.assertEqual(st_after["status"], "healthy")
        self.assertEqual(st_after["retrying_streak"], 2)

        # Recovery send failure keeps status=alerting so next run retries recovery notification
        self.write_health("connected", 5)
        ok_v = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        alerting_state = {"status": "alerting", "reason": "health=health_stale", "reason_key": "health=health_stale", "last_alert_ts": 100, "retrying_streak": 0}
        a_rec_fail, st_rec = monitor.decide_and_act(ok_v, alerting_state, self.now, 3600, "agentbox", failing_sender)
        self.assertEqual(a_rec_fail, "recovery_notify_failed")
        self.assertEqual(st_rec["status"], "alerting")

    def test_feishu_post_json_retries_transient_errors_and_reuses_message_uuid(self):
        class FakeResp:
            def __init__(self, payload: dict):
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        seen_uuids = []
        sleeps = []
        calls = {"auth": 0, "msg": 0}

        def fake_urlopen(req, timeout=20):
            if "tenant_access_token" in req.full_url:
                calls["auth"] += 1
                if calls["auth"] == 1:
                    raise urllib.error.URLError("EAI_AGAIN")
                return FakeResp({"code": 0, "tenant_access_token": "tok-synth"})
            calls["msg"] += 1
            body = json.loads(req.data.decode("utf-8"))
            seen_uuids.append(body["uuid"])
            if calls["msg"] == 1:
                raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, io.BytesIO(b""))
            if calls["msg"] == 2:
                raise TimeoutError("timed out")
            return FakeResp({"code": 0, "data": {"message_id": "om_synth_1"}})

        env = {
            "FEISHU_APP_ID": "cli_synth",
            "FEISHU_APP_SECRET": "sec_synth",
            "FEISHU_OPEN_ID": "ou_synth123",
        }
        with mock.patch.object(monitor.urllib.request, "urlopen", side_effect=fake_urlopen):
            msg_id = monitor.send_feishu_direct(
                "title",
                "body",
                env=env,
                retries=2,
                backoff_seconds=0.5,
                sleep_fn=sleeps.append,
            )
        self.assertEqual(msg_id, "om_synth_1")
        self.assertEqual(calls, {"auth": 2, "msg": 3})
        self.assertEqual(len(set(seen_uuids)), 1, "message retries must reuse idempotency uuid")
        self.assertEqual(sleeps, [0.5, 0.5, 1.0])

        # 400 Bad Request must NOT retry
        bad_calls = 0

        def fail_400(req, timeout=20):
            nonlocal bad_calls
            bad_calls += 1
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b""))

        with mock.patch.object(monitor.urllib.request, "urlopen", side_effect=fail_400):
            with self.assertRaises(urllib.error.HTTPError):
                monitor._feishu_post_json("https://open.feishu.cn/test", {}, retries=2, sleep_fn=lambda _: None)
        self.assertEqual(bad_calls, 1)

        # http.client.IncompleteRead (mid-body drop, not an OSError) must also retry and stay within bounded timeout
        inc_calls = 0
        seen_timeouts = []

        def fail_incomplete_once(req, timeout=10):
            nonlocal inc_calls
            inc_calls += 1
            seen_timeouts.append(timeout)
            if inc_calls == 1:
                raise http.client.IncompleteRead(b"partial")
            return FakeResp({"code": 0, "ok": True})

        with mock.patch.object(monitor.urllib.request, "urlopen", side_effect=fail_incomplete_once):
            res = monitor._feishu_post_json("https://open.feishu.cn/test", {}, retries=2, sleep_fn=lambda _: None)
        self.assertEqual(res["ok"], True)
        self.assertEqual(inc_calls, 2)
        self.assertEqual(seen_timeouts, [10.0, 10.0])

        # Corrupted non-numeric retrying_streak in state.json must not crash decide_and_act
        self.write_health("retrying", 5)
        v_bad = monitor.evaluate("agentbox-ctyun", self.health, self.now, 240, lambda _: (True, "running:healthy"))
        a_bad, st_bad = monitor.decide_and_act(
            v_bad, {"status": "healthy", "retrying_streak": "corrupt"}, self.now, 3600, "agentbox", lambda *_: "mid"
        )
        self.assertEqual(a_bad, "retrying_pending")
        self.assertEqual(st_bad["retrying_streak"], 1)


if __name__ == "__main__":
    unittest.main()
