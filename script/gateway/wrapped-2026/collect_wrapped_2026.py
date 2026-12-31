#!/usr/bin/env python3
"""Read-only collector for the 2026 Department AI Gateway Annual Review.

Combines pre-migration legacy archive dumps (.sql.gz) with the 8 isolated
multi-team Sub2API PostgreSQL databases across both gateway regions, keeping
all aggregation read-only and on-host with <50 MB peak RAM so only anonymized
aggregate statistics ever leave the servers.

Privacy & Attribution Rules:
- Zero PII in output: no personal names, emails, API keys, IPs, or server info.
- Reuses server definitions and exclusion rules from the daily token-usage
  reporting script (excludes 张成, 研发Claude, and cn-model-pool double counting).
- Maps pre-migration legacy users back to the 8 current business groups using
  the live 8-DB member roster + historical person_group_mapping.csv + optional
  local override CSV. Unmatched legacy records stay in Department Overview and
  are never guessed into a team.
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import re
import subprocess
import sys
import time
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DAILY_DIR = SCRIPT_DIR.parent / "token-usage" / "daily"
if str(DAILY_DIR) not in sys.path:
    sys.path.insert(0, str(DAILY_DIR))

import sub2api_daily_person_token_usage as daily_mod  # noqa: E402

REPORT_TEAMS: tuple[tuple[str, str, str], ...] = (
    ("cloud_dev", "云平台研发", "美西"),
    ("qa", "测试", "东京"),
    ("bigdata", "大数据", "东京"),
    ("arch", "架构", "东京"),
    ("pm", "产品", "东京"),
    ("iot", "嵌入式", "东京"),
    ("ops", "运营", "东京"),
    ("edge_pm", "端边产品", "东京"),
)

SERVER_REPORT_TEAMS: dict[str, tuple[str, ...]] = {
    "west": ("cloud_dev",),
    "tokyo": ("qa", "bigdata", "arch", "pm", "iot", "ops", "edge_pm"),
}

LEGACY_TOKYO_GROUP_TO_TEAM: dict[str, str] = {
    "架构": "arch",
    "大数据": "bigdata",
    "嵌入式": "iot",
    "产品": "pm",
    "UI": "pm",
    "端边产品": "edge_pm",
    "端边与运营": "ops",
    "端边": "ops",
    "运营": "ops",
    "运维": "ops",
    "测试": "qa",
}

TEAM_LABELS: dict[str, tuple[str, str]] = {
    tid: (name, region) for tid, name, region in REPORT_TEAMS
}

DEFAULT_LEGACY_DUMP_GLOBS: dict[str, tuple[str, ...]] = {
    "west": ("/opt/backups/sub2api-next-final-*.sql.gz",),
    "tokyo": ("/data/backups/sub2api-tokyo-final-*.sql.gz",),
}

# ---------------------------------------------------------------------------
# Client User-Agent classifier (aligned with CPA Usage Keeper usage_client.go)
# ---------------------------------------------------------------------------

CLIENT_PREFIX_RULES: tuple[tuple[str, str], ...] = (
    ("codingprofessionalagent/", "cdpa"),
    ("cdpa/", "cdpa"),
    ("claude-cli/", "claude-code"),
    ("claude-code/", "claude-code"),
    ("codex desktop/", "codex"),
    ("codex_cli_rs/", "codex-cli"),
    ("codex-tui/", "codex-cli"),
    ("codex_exec/", "codex-cli"),
    ("codex_vscode/", "codex"),
    ("codex_sdk_ts/", "codex"),
    ("codex_chatgpt_desktop/", "codex"),
    ("codex_chatgpt_ios_remote/", "codex"),
    ("codex_atlas/", "codex"),
    ("antigravity/", "antigravity"),
    ("geminicli/", "gemini-cli"),
    ("qwencode/", "qwen-code"),
    ("zcode/", "zcode"),
    ("zcode-cli/", "zcode"),
    ("codegeex/", "codegeex"),
    ("workbuddy/", "workbuddy"),
    ("workbuddy-ai/", "workbuddy"),
    ("codebuddy/", "codebuddy"),
    ("codebuddy-code/", "codebuddy"),
    ("grok-build/", "grok-build"),
    ("grok-shell/", "grok-build"),
    ("grok-pager/", "grok-build"),
    ("opencode/", "opencode"),
    ("cline/", "cline"),
    ("roo-code/", "roo-code"),
    ("continue/", "continue"),
    ("kimicli/", "kimi-cli"),
    ("pi/", "pi"),
    ("deepseek-harness/", "deepseek-harness"),
    ("githubcopilotchat/", "github-copilot-chat"),
    ("zed/", "zed"),
    ("t3 code/", "t3-code"),
    ("orca_desktop/", "orca"),
    ("cindy/", "cindy"),
    ("cindy-codexchatbridge/", "cindy"),
)

_CODEX_WB_RE = re.compile(r" \((t3 code|orca_desktop|cindy);\s*[^\s;()]+\)$")
_AGY_WB_RE = re.compile(r"(?:\(|;)\s*host_path=(t3-code|orca|cindy)/[^\s;/()]+\s*[;)]")
_CLAUDE_WB_RE = re.compile(r"^claude-(?:cli|code)/\S+ \((?:external|internal),\s*(t3-code|orca)\s*[,)]")


def _apply_workbench(ua: str, cid: str) -> str:
    m = None
    if cid in ("codex", "codex-cli"):
        if ua.startswith("codex_cli_rs/cindy ("):
            return "cindy"
        m = _CODEX_WB_RE.search(ua)
    elif cid == "antigravity" and ua.startswith("antigravity/cli/"):
        m = _AGY_WB_RE.search(ua)
    elif cid == "claude-code":
        m = _CLAUDE_WB_RE.search(ua)
    if m:
        wb = m.group(1)
        if wb == "t3 code":
            return "t3-code"
        if wb == "orca_desktop":
            return "orca"
        return wb
    return cid


def classify_user_agent(user_agent: str) -> str:
    """Return canonical client id matching web brand registry, or ''."""
    ua = user_agent.strip().lower()
    if not ua:
        return ""
    if ua == "pi" or (ua.startswith("pi (") and ua.endswith(")") and len(ua) > 4):
        return "pi"
    for prefix, cid in CLIENT_PREFIX_RULES:
        if ua.startswith(prefix) and len(ua) > len(prefix):
            return _apply_workbench(ua, cid)
    if " " in ua:
        first, rest = ua.split(" ", 1)
        rest = rest.strip()
        if first.startswith("cli/") and len(first) > 4:
            if rest.startswith("codebuddy/") and len(rest) > 10:
                return "codebuddy"
            if rest.startswith("workbuddy/") and len(rest) > 10:
                return "workbuddy"
        if first.startswith("grok-pager/") and rest.startswith("grok-shell/"):
            return "grok-build"
    if ua.startswith("codex "):
        tail = ua[6:]
        if "/" in tail:
            surface, ver = tail.split("/", 1)
            if surface.strip() and ver.strip():
                return _apply_workbench(ua, "codex")
    if ua == "codex":
        return "codex"
    if ua.startswith("geminicli-"):
        tail = ua[10:]
        if "/" in tail:
            client, ver = tail.split("/", 1)
            if client and ver:
                return "gemini-cli"
    return ""


def pick_effective_model(
    requested_model: str,
    model: str,
    upstream_model: str,
    upstream_response_model: str,
) -> str:
    candidates = (requested_model, model, upstream_model, upstream_response_model)
    cleaned = [c.strip() for c in candidates if c and c.strip()]
    for c in cleaned:
        if c.lower() != "auto":
            return c
    return cleaned[0] if cleaned else "unknown"


def sweep_line_peak(intervals: list[tuple[int, int]]) -> tuple[int, int | None]:
    if not intervals:
        return 0, None
    events: list[tuple[int, int]] = []
    for start_ms, end_ms in intervals:
        if end_ms <= start_ms:
            continue
        events.append((start_ms, 1))
        events.append((end_ms, -1))
    if not events:
        return 0, None
    events.sort(key=lambda item: (item[0], item[1]))
    cur = 0
    best = 0
    best_ts: int | None = None
    for ts, delta in events:
        cur += delta
        if cur > best:
            best = cur
            best_ts = ts
    return best, best_ts


# ---------------------------------------------------------------------------
# Fast single-pass server-side worker (Python 3.6+ compatible, read-only)
# ---------------------------------------------------------------------------

REMOTE_WORKER_SCRIPT = r'''
import base64, csv, glob, hashlib, json, os, re, subprocess, sys, zlib
from collections import defaultdict
from datetime import date, datetime, timezone, timedelta

cfg = _CFG
YEAR = int(cfg["year"])
TZ_OFFSET_SEC = int(cfg["tz_offset_sec"])
SERVER_KEY = cfg["server_key"]
PG_CONTAINER = cfg["postgres_container"]
PG_USER = cfg["postgres_user"]
TEAMS = cfg["teams"]
REPORT_TEAM_KEYS = cfg["report_team_keys"]
LEGACY_DUMP_PATH = cfg.get("legacy_dump_path") or ""
LEGACY_DUMP_GLOBS = cfg.get("legacy_dump_globs") or []
EXCLUDED_PEOPLE = set(cfg["excluded_people"])
EXCLUDED_EMAIL_PREFIXES = set(cfg["excluded_email_prefixes"])
EXCLUDED_GROUPS = set(cfg["excluded_groups"])
LEGACY_MAPPING = cfg["legacy_mapping"]
NAME_ALIASES = cfg["name_aliases"]
EXTRA_TEAM_MAP = cfg["extra_team_map"]
TOKYO_GROUP_TO_TEAM = cfg["tokyo_group_to_team"]

TZ = timezone(timedelta(seconds=TZ_OFFSET_SEC))
YEAR_START_MS = int(datetime(YEAR, 1, 1, 0, 0, 0, tzinfo=TZ).timestamp() * 1000)
YEAR_END_MS = int(datetime(YEAR + 1, 1, 1, 0, 0, 0, tzinfo=TZ).timestamp() * 1000)
YEAR_START_ISO = f"{YEAR}-01-01"
YEAR_END_ISO = f"{YEAR + 1}-01-01"

DAY_EPOCH_UTC = {}
d = date(YEAR - 1, 12, 30)
end_d = date(YEAR + 1, 1, 3)
while d <= end_d:
    DAY_EPOCH_UTC[d.isoformat()] = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    d += timedelta(days=1)

LOCAL_DAYS = []
d = date(YEAR, 1, 1)
while d.year == YEAR:
    LOCAL_DAYS.append((d.isoformat(), d.isoformat()[:7], d.weekday() >= 5))
    d += timedelta(days=1)
LOCAL_DAY_COUNT = len(LOCAL_DAYS)
LOCAL_YEAR_START_SEC = YEAR_START_MS // 1000

CLIENT_PREFIX_RULES = (
    ("codingprofessionalagent/", "cdpa"),
    ("cdpa/", "cdpa"),
    ("claude-cli/", "claude-code"),
    ("claude-code/", "claude-code"),
    ("codex desktop/", "codex"),
    ("codex_cli_rs/", "codex-cli"),
    ("codex-tui/", "codex-cli"),
    ("codex_exec/", "codex-cli"),
    ("codex_vscode/", "codex"),
    ("codex_sdk_ts/", "codex"),
    ("codex_chatgpt_desktop/", "codex"),
    ("codex_chatgpt_ios_remote/", "codex"),
    ("codex_atlas/", "codex"),
    ("antigravity/", "antigravity"),
    ("geminicli/", "gemini-cli"),
    ("qwencode/", "qwen-code"),
    ("zcode/", "zcode"),
    ("zcode-cli/", "zcode"),
    ("codegeex/", "codegeex"),
    ("workbuddy/", "workbuddy"),
    ("workbuddy-ai/", "workbuddy"),
    ("codebuddy/", "codebuddy"),
    ("codebuddy-code/", "codebuddy"),
    ("grok-build/", "grok-build"),
    ("grok-shell/", "grok-build"),
    ("grok-pager/", "grok-build"),
    ("opencode/", "opencode"),
    ("cline/", "cline"),
    ("roo-code/", "roo-code"),
    ("continue/", "continue"),
    ("kimicli/", "kimi-cli"),
    ("pi/", "pi"),
    ("deepseek-harness/", "deepseek-harness"),
    ("githubcopilotchat/", "github-copilot-chat"),
    ("zed/", "zed"),
    ("t3 code/", "t3-code"),
    ("orca_desktop/", "orca"),
    ("cindy/", "cindy"),
    ("cindy-codexchatbridge/", "cindy"),
)
CODEX_WB_RE = re.compile(r" \((t3 code|orca_desktop|cindy);\s*[^\s;()]+\)$")
AGY_WB_RE = re.compile(r"(?:\(|;)\s*host_path=(t3-code|orca|cindy)/[^\s;/()]+\s*[;)]")
CLAUDE_WB_RE = re.compile(r"^claude-(?:cli|code)/\S+ \((?:external|internal),\s*(t3-code|orca)\s*[,)]")

ua_cache = {}
def classify_ua(raw):
    if not raw:
        return ""
    cached = ua_cache.get(raw)
    if cached is not None:
        return cached
    ua = raw.strip().lower()
    cid = ""
    if ua == "pi" or (ua.startswith("pi (") and ua.endswith(")") and len(ua) > 4):
        cid = "pi"
    else:
        for prefix, target in CLIENT_PREFIX_RULES:
            if ua.startswith(prefix) and len(ua) > len(prefix):
                cid = target
                break
        if not cid and " " in ua:
            first, rest = ua.split(" ", 1)
            rest = rest.strip()
            if first.startswith("cli/") and len(first) > 4:
                if rest.startswith("codebuddy/") and len(rest) > 10:
                    cid = "codebuddy"
                elif rest.startswith("workbuddy/") and len(rest) > 10:
                    cid = "workbuddy"
            elif first.startswith("grok-pager/") and rest.startswith("grok-shell/"):
                cid = "grok-build"
        if not cid and ua.startswith("codex "):
            tail = ua[6:]
            if "/" in tail:
                s, v = tail.split("/", 1)
                if s.strip() and v.strip():
                    cid = "codex"
        if not cid and ua == "codex":
            cid = "codex"
        if not cid and ua.startswith("geminicli-"):
            tail = ua[10:]
            if "/" in tail:
                c, v = tail.split("/", 1)
                if c and v:
                    cid = "gemini-cli"
    if cid:
        m = None
        if cid in ("codex", "codex-cli"):
            if ua.startswith("codex_cli_rs/cindy ("):
                cid = "cindy"
            else:
                m = CODEX_WB_RE.search(ua)
        elif cid == "antigravity" and ua.startswith("antigravity/cli/"):
            m = AGY_WB_RE.search(ua)
        elif cid == "claude-code":
            m = CLAUDE_WB_RE.search(ua)
        if m:
            wb = m.group(1)
            cid = "t3-code" if wb == "t3 code" else ("orca" if wb == "orca_desktop" else wb)
    if len(ua_cache) < 20000:
        ua_cache[raw] = cid
    return cid

import time as _time
_T0 = _time.time()
def _progress(msg):
    sys.stderr.write(f"[{SERVER_KEY} {_time.time()-_T0:5.1f}s] {msg}\n")
    sys.stderr.flush()

_sec_cache = {}
def parse_pg_ts_ms(ts):
    sec_key = ts[:19]
    rest = ts[19:]
    ms = 0
    if rest.startswith("."):
        dot_end = 1
        rlen = len(rest)
        while dot_end < rlen and "0" <= rest[dot_end] <= "9":
            dot_end += 1
        frac = rest[1:dot_end]
        ms = int((frac + "000")[:3])
        tz_part = rest[dot_end:]
    else:
        tz_part = rest
    ckey = (sec_key, tz_part)
    epoch_sec = _sec_cache.get(ckey)
    if epoch_sec is None:
        base = DAY_EPOCH_UTC.get(ts[:10])
        if base is None:
            return None
        hh = int(ts[11:13])
        mm = int(ts[14:16])
        ss = int(ts[17:19])
        if tz_part == "+08" or tz_part == "+08:00":
            offset_sec = 28800
        elif tz_part == "+00" or tz_part == "+00:00" or tz_part == "Z" or tz_part == "z" or not tz_part:
            offset_sec = 0
        else:
            sign = 1 if tz_part[0] == "+" else -1
            tz_digits = tz_part[1:]
            if ":" in tz_digits:
                th, tm = tz_digits.split(":", 1)
                offset_sec = sign * (int(th) * 3600 + int(tm) * 60)
            elif len(tz_digits) == 4:
                offset_sec = sign * (int(tz_digits[:2]) * 3600 + int(tz_digits[2:]) * 60)
            else:
                offset_sec = sign * int(tz_digits) * 3600
        epoch_sec = base + hh * 3600 + mm * 60 + ss - offset_sec
        if len(_sec_cache) > 50000:
            _sec_cache.clear()
        _sec_cache[ckey] = epoch_sec
    return epoch_sec * 1000 + ms

def pick_model(req_m, mod, up_m, up_resp_m):
    for m in (req_m, mod, up_m, up_resp_m):
        if m and m != "\\N":
            s = m.strip()
            if s and s.lower() != "auto":
                return s
    for m in (mod, req_m):
        if m and m != "\\N" and m.strip():
            return m.strip()
    return "unknown"

def make_bucket():
    return {
        "requests": 0,
        "total_tokens": 0,
        "read_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cost_usd": 0.0,
        "unpriced_requests": 0,
        "unpriced_tokens": 0,
        "weekend_requests": 0,
        "top_effort_tokens": 0,
        "hourly_requests": [0] * 24,
        "active_days": set(),
        "models": {},
        "months": {},
        "activity": defaultdict(int),
        "clients": defaultdict(int),
        "client_first_day": None,
        "people": set(),
        "longest": None,
        "minute_ivs": {},  # minute_epoch -> [[start_ms, end_ms], ...]; pruned periodically to top 25 + recent 8!
    }

buckets = {"dept": make_bucket()}
for rk in REPORT_TEAM_KEYS:
    buckets[rk] = make_bucket()

legacy_group_by_person = {}
for _kid, _pair in LEGACY_MAPPING.items():
    _pn = (_pair[0] or "").strip().lower()
    _pg = (_pair[1] or "").strip()
    if _pn and _pg:
        legacy_group_by_person[_pn] = _pg

def prune_minute_ivs(keep_top=25, keep_recent=8):
    for b in buckets.values():
        m_map = b["minute_ivs"]
        if len(m_map) <= keep_top + keep_recent + 20:
            continue
        keys = list(m_map.keys())
        recent = set(sorted(keys)[-keep_recent:])
        top = set(k for k, _ in sorted(m_map.items(), key=lambda kv: len(kv[1]), reverse=True)[:keep_top])
        keep = top | recent
        b["minute_ivs"] = {k: m_map[k] for k in keep}

person_hash_cache = {}
def hash_person(canonical_name):
    h = person_hash_cache.get(canonical_name)
    if h is None:
        h = hashlib.blake2b(canonical_name.encode("utf-8"), digest_size=8).hexdigest()
        person_hash_cache[canonical_name] = h
    return h

row_counter = 0

def record_row(
    target_keys,
    epoch_ms,
    model,
    in_tok,
    out_tok,
    cc_tok,
    cr_tok,
    img_in_tok,
    img_out_tok,
    in_cost,
    cr_cost,
    total_cost,
    duration_ms,
    effort,
    ua,
    person_hash,
):
    global row_counter
    if epoch_ms < YEAR_START_MS or epoch_ms >= YEAR_END_MS:
        return
    local_sec = (epoch_ms // 1000) - LOCAL_YEAR_START_SEC
    day_idx = local_sec // 86400
    if day_idx < 0 or day_idx >= LOCAL_DAY_COUNT:
        return
    hour_in_day = (local_sec % 86400) // 3600
    hour_of_year = day_idx * 24 + hour_in_day
    day_iso, month_iso, is_weekend = LOCAL_DAYS[day_idx]

    read_tok = in_tok + cc_tok + cr_tok + img_in_tok
    write_tok = out_tok + img_out_tok
    tot_tok = read_tok + write_tok
    is_top_effort = effort == "xhigh" or effort == "max"
    cid = classify_ua(ua) if ua else ""
    valid_dur = 0 < duration_ms <= 3_600_000
    iv = None
    m0 = 0
    m1 = 0
    if valid_dur:
        start_ms = epoch_ms - duration_ms
        iv = [start_ms, epoch_ms]
        m0 = start_ms // 60000
        m1 = min(epoch_ms // 60000, m0 + 15)

    for key in target_keys:
        b = buckets[key]
        b["requests"] += 1
        b["total_tokens"] += tot_tok
        b["read_tokens"] += read_tok
        b["output_tokens"] += write_tok
        b["cache_read_tokens"] += cr_tok
        if total_cost > 0:
            b["cost_usd"] += total_cost
        elif tot_tok > 0:
            b["unpriced_requests"] += 1
            b["unpriced_tokens"] += tot_tok
        if is_weekend:
            b["weekend_requests"] += 1
        if is_top_effort:
            b["top_effort_tokens"] += tot_tok
        b["hourly_requests"][hour_in_day] += 1
        b["active_days"].add(day_idx)

        m_entry = b["models"].get(model)
        if m_entry is None:
            b["models"][model] = [tot_tok, total_cost, day_iso, in_tok, in_cost, cr_tok, cr_cost]
        else:
            m_entry[0] += tot_tok
            m_entry[1] += total_cost
            if day_iso < m_entry[2]:
                m_entry[2] = day_iso
            m_entry[3] += in_tok
            m_entry[4] += in_cost
            m_entry[5] += cr_tok
            m_entry[6] += cr_cost

        mo = b["months"].get(month_iso)
        if mo is None:
            b["months"][month_iso] = [total_cost, tot_tok, {person_hash}]
        else:
            mo[0] += total_cost
            mo[1] += tot_tok
            mo[2].add(person_hash)

        if tot_tok > 0:
            b["activity"][(hour_of_year, model)] += tot_tok

        if ua:
            if b["client_first_day"] is None or day_iso < b["client_first_day"]:
                b["client_first_day"] = day_iso
            b["clients"][cid] += 1

        b["people"].add(person_hash)

        if valid_dur:
            if write_tok > 0:
                cur_long = b["longest"]
                if cur_long is None or duration_ms > cur_long[0]:
                    b["longest"] = [duration_ms, epoch_ms, model, write_tok]
            m_ivs = b["minute_ivs"]
            for m_idx in range(m0, m1 + 1):
                lst = m_ivs.get(m_idx)
                if lst is None:
                    m_ivs[m_idx] = [iv]
                else:
                    lst.append(iv)

    row_counter += 1
    if (row_counter & 65535) == 0:
        prune_minute_ivs()

def run_psql_copy(database, sql):
    proc = subprocess.Popen(
        ["docker", "exec", "-i", PG_CONTAINER, "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-U", PG_USER, "-d", database],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        encoding="utf-8",
        errors="replace",
    )
    proc.stdin.write(sql)
    proc.stdin.close()
    return proc

# ---------------------------------------------------------------------------
# Phase 1: Scan running new team DBs (1 scan per DB)
# ---------------------------------------------------------------------------
live_roster_by_email = {}
live_roster_by_name = {}
seen_request_ids = set()
new_db_rows_count = 0
new_db_excluded_count = 0

def canonicalize_person(raw_name, email_prefix):
    ep = (email_prefix or "").strip().lower()
    if ep and ep in NAME_ALIASES:
        return NAME_ALIASES[ep].strip()
    rn = (raw_name or "").strip()
    if rn:
        return rn
    return ep or "unknown"

def is_excluded_person(name, email_prefix, key_name):
    ep = (email_prefix or "").strip().lower()
    if ep in EXCLUDED_EMAIL_PREFIXES:
        return True
    for cand in (name, key_name):
        if cand and cand.strip() in EXCLUDED_PEOPLE:
            return True
    return False

def resolve_db_report_team(db_tkey, person_name, email_prefix):
    ep = (email_prefix or "").strip().lower()
    pn = (person_name or "").strip().lower()
    for cand in (ep, pn):
        if cand and cand in EXTRA_TEAM_MAP:
            return EXTRA_TEAM_MAP[cand]
    if SERVER_KEY == "west":
        return "cloud_dev"
    if db_tkey == "bd":
        return "arch" if legacy_group_by_person.get(pn) == "架构" else "bigdata"
    if db_tkey == "ops":
        return "edge_pm" if legacy_group_by_person.get(pn) == "产品" else "ops"
    return db_tkey

_progress("Phase 1 start: scanning running team DBs")
for team in TEAMS:
    tkey = team["team_key"]
    db = team["postgres_database"]
    shared_emails = set(e.strip().lower() for e in team.get("shared_key_emails", []) if e.strip())

    roster_sql = """COPY (
SELECT u.id, COALESCE(BTRIM(u.username), ''), LOWER(BTRIM(COALESCE(split_part(u.email, '@', 1), ''))),
       COALESCE(k.id, 0), COALESCE(BTRIM(k.name), '')
FROM public.users u
LEFT JOIN public.api_keys k ON k.user_id = u.id
) TO STDOUT WITH (FORMAT CSV);
"""
    p = run_psql_copy(db, roster_sql)
    for row in csv.reader(p.stdout):
        if len(row) < 5:
            continue
        _uid, uname, ep, _kid, kname = row
        if ep in shared_emails:
            if kname and not is_excluded_person(kname, "", kname):
                rkey = resolve_db_report_team(tkey, kname, "")
                live_roster_by_name[kname.strip().lower()] = rkey
        else:
            if not is_excluded_person(uname, ep, kname):
                cn = canonicalize_person(uname, ep)
                rkey = resolve_db_report_team(tkey, cn, ep)
                if ep:
                    live_roster_by_email[ep] = rkey
                if cn and cn != "unknown":
                    live_roster_by_name[cn.lower()] = rkey
                if uname:
                    live_roster_by_name[uname.strip().lower()] = rkey
    err = p.stderr.read()
    if p.wait() != 0:
        raise RuntimeError(f"psql roster failed on {db}: {err}")

    usage_sql = f"""COPY (
SELECT
    COALESCE(ul.request_id, ''),
    COALESCE(BTRIM(u.username), ''),
    LOWER(BTRIM(COALESCE(split_part(u.email, '@', 1), ''))),
    COALESCE(BTRIM(k.name), ''),
    (EXTRACT(EPOCH FROM ul.created_at) * 1000)::bigint,
    COALESCE(ul.requested_model, ''),
    COALESCE(ul.model, ''),
    COALESCE(ul.upstream_model, ''),
    COALESCE(ul.upstream_response_model, ''),
    COALESCE(ul.input_tokens, 0),
    COALESCE(ul.output_tokens, 0),
    COALESCE(ul.cache_creation_tokens, 0),
    COALESCE(ul.cache_read_tokens, 0),
    COALESCE(ul.image_input_tokens, 0),
    COALESCE(ul.image_output_tokens, 0),
    COALESCE(ul.input_cost, 0),
    COALESCE(ul.cache_read_cost, 0),
    COALESCE(ul.total_cost, 0),
    COALESCE(ul.duration_ms, 0),
    LOWER(COALESCE(NULLIF(BTRIM(ul.reasoning_effort), ''), NULLIF(BTRIM(ul.requested_reasoning_effort), ''), '')),
    COALESCE(ul.user_agent, '')
FROM public.usage_logs ul
LEFT JOIN public.users u ON u.id = ul.user_id
LEFT JOIN public.api_keys k ON k.id = ul.api_key_id
WHERE ul.created_at >= (TIMESTAMP '{YEAR_START_ISO} 00:00:00' AT TIME ZONE 'Asia/Shanghai')
  AND ul.created_at < (TIMESTAMP '{YEAR_END_ISO} 00:00:00' AT TIME ZONE 'Asia/Shanghai')
) TO STDOUT WITH (FORMAT CSV);
"""
    p = run_psql_copy(db, usage_sql)
    for row in csv.reader(p.stdout):
        if len(row) < 21:
            continue
        req_id, uname, ep, kname = row[0], row[1], row[2], row[3]
        if req_id:
            seen_request_ids.add(req_id)
        if ep in shared_emails:
            person_name = kname or f"key-{req_id}"
            eff_ep = ""
        else:
            person_name = canonicalize_person(uname, ep)
            eff_ep = ep
        if is_excluded_person(person_name, eff_ep, kname):
            new_db_excluded_count += 1
            continue
        new_db_rows_count += 1
        rkey = resolve_db_report_team(tkey, person_name, eff_ep)
        record_row(
            ("dept", rkey),
            int(row[4]),
            pick_model(row[5], row[6], row[7], row[8]),
            int(row[9]), int(row[10]), int(row[11]), int(row[12]),
            int(row[13]), int(row[14]),
            float(row[15]), float(row[16]), float(row[17]),
            int(row[18]), row[19], row[20],
            hash_person(person_name.lower()),
        )
    err = p.stderr.read()
    if p.wait() != 0:
        raise RuntimeError(f"psql usage scan failed on {db}: {err}")

prune_minute_ivs()
_progress(f"Phase 1 done: {new_db_rows_count:,} new DB rows")

# ---------------------------------------------------------------------------
# Phase 2: Fast 2-pass stream over legacy .sql.gz dump (binary Pass 1 + fast Pass 2)
# ---------------------------------------------------------------------------
dump_path = LEGACY_DUMP_PATH
if not dump_path:
    for pattern in LEGACY_DUMP_GLOBS:
        matches = sorted(glob.glob(pattern))
        if matches:
            dump_path = matches[-1]
            break

legacy_stats = {
    "used_dump": bool(dump_path and os.path.exists(dump_path)),
    "rows_scanned": 0,
    "rows_included": 0,
    "rows_deduped": 0,
    "rows_excluded": 0,
    "rows_matched_team": 0,
    "rows_unmatched_team": 0,
    "unmatched_people_count": 0,
}

legacy_users = {}
legacy_api_keys = {}
owner_cache = {}

if legacy_stats["used_dump"]:
    # Tokyo legacy dump maps 100% by api_key_id (which precedes usage_logs alphabetically),
    # so Tokyo only needs ONE gzip pass! West needs users (after usage_logs), so West runs fast binary Pass 1.
    if SERVER_KEY != "tokyo":
        _progress("Legacy Pass 1 (binary users/api_keys scan) start")
        proc = subprocess.Popen(["gzip", "-dc", dump_path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=2 * 1024 * 1024)
        mode = None
        cols = {}
        for raw_line in proc.stdout:
            if mode is None:
                if raw_line.startswith(b"COPY public.users ("):
                    line = raw_line.decode("utf-8", "replace")
                    mode = "users"
                    cols[mode] = [c.strip().strip('"') for c in line[19:line.index(")")].split(",")]
                elif raw_line.startswith(b"COPY public.api_keys ("):
                    line = raw_line.decode("utf-8", "replace")
                    mode = "api_keys"
                    cols[mode] = [c.strip().strip('"') for c in line[22:line.index(")")].split(",")]
            else:
                if raw_line == b"\\.\n":
                    mode = None
                    continue
                parts = raw_line.decode("utf-8", "replace").rstrip("\n").split("\t")
                c = cols[mode]
                if mode == "users":
                    uid = parts[c.index("id")]
                    uname = parts[c.index("username")] if "username" in c else ""
                    email = parts[c.index("email")] if "email" in c else ""
                    uname = "" if uname == "\\N" else uname.strip()
                    email = "" if email == "\\N" else email.strip()
                    ep = email.split("@", 1)[0].strip().lower() if email else ""
                    legacy_users[uid] = (uname, ep)
                elif mode == "api_keys":
                    kid = parts[c.index("id")]
                    uid = parts[c.index("user_id")] if "user_id" in c else ""
                    kname = parts[c.index("name")] if "name" in c else ""
                    kname = "" if kname == "\\N" else kname.strip()
                    legacy_api_keys[kid] = (uid, kname)
        proc.stdout.close()
        proc.wait()
        _progress(f"Legacy Pass 1 done: users={len(legacy_users)} keys={len(legacy_api_keys)}")

    unmatched_people = set()

    def resolve_legacy_owner(uid, kid):
        key = (uid, kid)
        cached = owner_cache.get(key)
        if cached is not None:
            return cached
        uname, ep = legacy_users.get(uid, ("", ""))
        _kuid, kname = legacy_api_keys.get(kid, ("", ""))
        mapped = LEGACY_MAPPING.get(kid)
        mapped_person = mapped[0].strip() if mapped else ""
        mapped_group = mapped[1].strip() if mapped else ""

        if mapped_group in EXCLUDED_GROUPS:
            res = (True, None, "")
            owner_cache[key] = res
            return res

        if SERVER_KEY == "tokyo":
            person_name = mapped_person or kname or canonicalize_person(uname, ep)
            eff_ep = ""
        else:
            person_name = canonicalize_person(uname, ep)
            if person_name == "unknown" and mapped_person:
                person_name = mapped_person
            elif person_name == "unknown" and kname:
                person_name = kname
            eff_ep = ep

        if is_excluded_person(person_name, eff_ep, kname) or is_excluded_person(mapped_person, eff_ep, kname):
            res = (True, None, "")
            owner_cache[key] = res
            return res

        tkey = None
        for cand in (eff_ep, person_name.lower(), mapped_person.lower(), uname.lower(), kname.lower()):
            if cand and cand in EXTRA_TEAM_MAP:
                tkey = EXTRA_TEAM_MAP[cand]
                break
        if tkey is None and eff_ep and eff_ep in live_roster_by_email:
            tkey = live_roster_by_email[eff_ep]
        if tkey is None:
            for cand in (person_name.lower(), mapped_person.lower(), uname.lower(), kname.lower()):
                if cand and cand in live_roster_by_name:
                    tkey = live_roster_by_name[cand]
                    break
        if tkey is None and SERVER_KEY == "tokyo" and mapped_group:
            tkey = TOKYO_GROUP_TO_TEAM.get(mapped_group)
        if tkey is None and SERVER_KEY == "west":
            tkey = "cloud_dev"

        ph = hash_person(person_name.lower())
        if tkey is None:
            unmatched_people.add(ph)
        res = (False, tkey, ph)
        owner_cache[key] = res
        return res

    # Pass 2 (on Tokyo: also captures COPY public.api_keys inline before usage_logs!)
    _progress("Legacy usage_logs streaming scan start")
    proc = subprocess.Popen(["gzip", "-dc", dump_path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True, encoding="utf-8", errors="replace", bufsize=2 * 1024 * 1024)
    in_usage = False
    in_keys = False
    key_cols = []
    i_req = i_uid = i_kid = i_ts = i_req_m = i_mod = i_up_m = i_up_rm = -1
    i_in = i_out = i_cc = i_cr = i_imin = i_imout = -1
    i_icost = i_crcost = i_tcost = i_dur = i_eff = i_reff = i_ua = -1

    for line in proc.stdout:
        if not in_usage:
            if in_keys:
                if line == "\\.\n":
                    in_keys = False
                    continue
                parts = line[:-1].split("\t")
                kid = parts[key_cols.index("id")]
                uid = parts[key_cols.index("user_id")] if "user_id" in key_cols else ""
                kname = parts[key_cols.index("name")] if "name" in key_cols else ""
                legacy_api_keys[kid] = (uid, "" if kname == "\\N" else kname.strip())
                continue
            if SERVER_KEY == "tokyo" and line.startswith("COPY public.api_keys ("):
                key_cols = [c.strip().strip('"') for c in line[22:line.index(")")].split(",")]
                in_keys = True
                continue
            if line.startswith("COPY public.usage_logs ("):
                col_list = [c.strip().strip('"') for c in line[24:line.index(")")].split(",")]
                idx = {name: i for i, name in enumerate(col_list)}
                i_req = idx.get("request_id", -1)
                i_uid = idx["user_id"]
                i_kid = idx["api_key_id"]
                i_ts = idx["created_at"]
                i_req_m = idx.get("requested_model", -1)
                i_mod = idx.get("model", -1)
                i_up_m = idx.get("upstream_model", -1)
                i_up_rm = idx.get("upstream_response_model", -1)
                i_in = idx.get("input_tokens", -1)
                i_out = idx.get("output_tokens", -1)
                i_cc = idx.get("cache_creation_tokens", -1)
                i_cr = idx.get("cache_read_tokens", -1)
                i_imin = idx.get("image_input_tokens", -1)
                i_imout = idx.get("image_output_tokens", -1)
                i_icost = idx.get("input_cost", -1)
                i_crcost = idx.get("cache_read_cost", -1)
                i_tcost = idx.get("total_cost", -1)
                i_dur = idx.get("duration_ms", -1)
                i_eff = idx.get("reasoning_effort", -1)
                i_reff = idx.get("requested_reasoning_effort", -1)
                i_ua = idx.get("user_agent", -1)
                in_usage = True
            continue
        if line == "\\.\n":
            break
        legacy_stats["rows_scanned"] += 1
        if (legacy_stats["rows_scanned"] % 500000) == 0:
            _progress(f"Legacy scanned {legacy_stats['rows_scanned']:,} rows")
        parts = line[:-1].split("\t")

        if i_req >= 0:
            req_id = parts[i_req]
            if req_id != "\\N" and req_id and req_id in seen_request_ids:
                legacy_stats["rows_deduped"] += 1
                continue

        excluded, tkey, ph = resolve_legacy_owner(parts[i_uid], parts[i_kid])
        if excluded:
            legacy_stats["rows_excluded"] += 1
            continue

        ts_str = parts[i_ts]
        if not ts_str or ts_str == "\\N":
            continue
        epoch_ms = parse_pg_ts_ms(ts_str)
        if epoch_ms is None or epoch_ms < YEAR_START_MS or epoch_ms >= YEAR_END_MS:
            continue

        legacy_stats["rows_included"] += 1
        if tkey is not None:
            legacy_stats["rows_matched_team"] += 1
            targets = ("dept", tkey)
        else:
            legacy_stats["rows_unmatched_team"] += 1
            targets = ("dept",)

        v = parts[i_in] if i_in >= 0 else ""
        in_tok = int(v) if v and v != "\\N" else 0
        v = parts[i_out] if i_out >= 0 else ""
        out_tok = int(v) if v and v != "\\N" else 0
        v = parts[i_cc] if i_cc >= 0 else ""
        cc_tok = int(v) if v and v != "\\N" else 0
        v = parts[i_cr] if i_cr >= 0 else ""
        cr_tok = int(v) if v and v != "\\N" else 0
        v = parts[i_imin] if i_imin >= 0 else ""
        imin_tok = int(v) if v and v != "\\N" else 0
        v = parts[i_imout] if i_imout >= 0 else ""
        imout_tok = int(v) if v and v != "\\N" else 0

        v = parts[i_icost] if i_icost >= 0 else ""
        in_cost = float(v) if v and v != "\\N" else 0.0
        v = parts[i_crcost] if i_crcost >= 0 else ""
        cr_cost = float(v) if v and v != "\\N" else 0.0
        v = parts[i_tcost] if i_tcost >= 0 else ""
        tot_cost = float(v) if v and v != "\\N" else 0.0
        v = parts[i_dur] if i_dur >= 0 else ""
        dur_ms = int(v) if v and v != "\\N" else 0

        eff = parts[i_eff] if i_eff >= 0 else ""
        if not eff or eff == "\\N":
            eff = parts[i_reff] if i_reff >= 0 else ""
        eff = "" if (not eff or eff == "\\N") else eff.strip().lower()

        ua = parts[i_ua] if i_ua >= 0 else ""
        if ua == "\\N":
            ua = ""

        model = pick_model(
            parts[i_req_m] if i_req_m >= 0 else "",
            parts[i_mod] if i_mod >= 0 else "",
            parts[i_up_m] if i_up_m >= 0 else "",
            parts[i_up_rm] if i_up_rm >= 0 else "",
        )

        record_row(
            targets, epoch_ms, model,
            in_tok, out_tok, cc_tok, cr_tok, imin_tok, imout_tok,
            in_cost, cr_cost, tot_cost, dur_ms, eff, ua, ph,
        )
    proc.stdout.close()
    proc.terminate()
    proc.wait()
    legacy_stats["unmatched_people_count"] = len(unmatched_people)

prune_minute_ivs(keep_top=25, keep_recent=0)

def _sweep_peak(ivs):
    if not ivs:
        return None
    events = []
    for s, e in ivs:
        if e > s:
            events.append((s, 1))
            events.append((e, -1))
    if not events:
        return None
    events.sort(key=lambda it: (it[0], it[1]))
    cur = best = 0
    best_ts = None
    for ts, delta in events:
        cur += delta
        if cur > best:
            best = cur
            best_ts = ts
    return [best, best_ts] if best > 0 else None

out_scopes = {}
for skey, b in buckets.items():
    # For each team, compute exact sweep-line peak directly on-host (30 bytes vs 1.5 MB!).
    # For dept, also export only the top 5 busiest minutes' intervals for exact cross-region merge.
    m_items = sorted(b["minute_ivs"].items(), key=lambda kv: len(kv[1]), reverse=True)
    all_ivs = set()
    for _m, iv_list in m_items:
        for iv in iv_list:
            all_ivs.add((iv[0], iv[1]))
    local_peak = _sweep_peak(all_ivs)
    dept_top_ivs = []
    if skey == "dept":
        top5 = set()
        for _m, iv_list in m_items[:5]:
            for iv in iv_list:
                top5.add((iv[0], iv[1]))
        dept_top_ivs = [[s, e] for s, e in top5]

    model_list = list(b["models"].keys())
    model_to_idx = {m: i for i, m in enumerate(model_list)}
    out_scopes[skey] = {
        "requests": b["requests"],
        "total_tokens": b["total_tokens"],
        "read_tokens": b["read_tokens"],
        "output_tokens": b["output_tokens"],
        "cache_read_tokens": b["cache_read_tokens"],
        "cost_usd": b["cost_usd"],
        "unpriced_requests": b["unpriced_requests"],
        "unpriced_tokens": b["unpriced_tokens"],
        "weekend_requests": b["weekend_requests"],
        "top_effort_tokens": b["top_effort_tokens"],
        "hourly_requests": b["hourly_requests"],
        "active_days": sorted(b["active_days"]),
        "models": b["models"],
        "model_list": model_list,
        "months": {m: [v[0], v[1], sorted(v[2])] for m, v in b["months"].items()},
        "activity_idx": [[h, model_to_idx[m], tok] for (h, m), tok in b["activity"].items()],
        "clients": dict(b["clients"]),
        "client_first_day": b["client_first_day"],
        "people": sorted(b["people"]),
        "longest": b["longest"],
        "local_peak": local_peak,
        "hot_intervals": dept_top_ivs,
    }

result = {
    "server_key": SERVER_KEY,
    "new_db_rows_count": new_db_rows_count,
    "new_db_excluded_count": new_db_excluded_count,
    "legacy_stats": legacy_stats,
    "scopes": out_scopes,
}
payload_bytes = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
compressed_b64 = base64.b64encode(zlib.compress(payload_bytes, 9)).decode("ascii")
_progress(f"Done! Sending {len(compressed_b64):,}B compressed payload")
sys.stdout.write("\n__WRAPPED_ZLIB_BEGIN__\n")
for off in range(0, len(compressed_b64), 1024):
    sys.stdout.write(compressed_b64[off:off + 1024] + "\n")
sys.stdout.write("__WRAPPED_ZLIB_END__\n")
sys.stdout.flush()
'''


def load_legacy_mappings(
    mapping_path: Path,
    aliases_path: Path,
    extra_team_path: Path | None,
) -> tuple[dict[str, dict[str, list[str]]], dict[str, str], dict[str, str]]:
    by_server: dict[str, dict[str, list[str]]] = {"west": {}, "tokyo": {}}
    if mapping_path.exists():
        with mapping_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                srv = (row.get("server") or "").strip().lower()
                kid = (row.get("api_key_id") or "").strip()
                if srv in by_server and kid:
                    by_server[srv][kid] = [
                        (row.get("person_name") or "").strip(),
                        (row.get("business_group") or "").strip(),
                    ]

    aliases: dict[str, str] = {}
    if aliases_path.exists():
        with aliases_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                ep = (row.get("email_prefix") or "").strip().lower()
                name = (row.get("person_name") or "").strip()
                if ep and name:
                    aliases[ep] = name

    extra_team: dict[str, str] = {}
    if extra_team_path and extra_team_path.exists():
        with extra_team_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                ident = (row.get("identifier") or row.get("email_prefix") or row.get("person_name") or "").strip().lower()
                tkey = (row.get("team_key") or "").strip()
                if ident and tkey in TEAM_LABELS:
                    extra_team[ident] = tkey

    return by_server, aliases, extra_team


def compute_streak(day_indices: list[int]) -> int:
    if not day_indices:
        return 0
    best = 1
    cur = 1
    for i in range(1, len(day_indices)):
        if day_indices[i] == day_indices[i - 1] + 1:
            cur += 1
            if cur > best:
                best = cur
        elif day_indices[i] != day_indices[i - 1]:
            cur = 1
    return best


def build_scope_payload(
    scope_id: str,
    scope_name: str,
    scope_kind: str,
    region: str,
    year: int,
    tz: timezone,
    raw_parts: list[dict[str, Any]],
) -> dict[str, Any]:
    local_days = []
    d = date(year, 1, 1)
    while d.year == year:
        local_days.append(d.isoformat())
        d += timedelta(days=1)

    requests = 0
    total_tokens = 0
    read_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    cost_usd = 0.0
    unpriced_requests = 0
    unpriced_tokens = 0
    weekend_requests = 0
    top_effort_tokens = 0
    hourly_requests = [0] * 24
    active_days_set: set[int] = set()
    models_map: dict[str, list[Any]] = {}
    months_map: dict[str, list[Any]] = {}
    activity_map: dict[tuple[int, str], int] = defaultdict(int)
    clients_map: dict[str, int] = defaultdict(int)
    client_first_day: str | None = None
    people_set: set[str] = set()
    longest: list[Any] | None = None
    intervals: list[tuple[int, int]] = []
    best_local_peak: tuple[int, int] | None = None

    for part in raw_parts:
        requests += int(part["requests"])
        total_tokens += int(part["total_tokens"])
        read_tokens += int(part["read_tokens"])
        output_tokens += int(part["output_tokens"])
        cache_read_tokens += int(part["cache_read_tokens"])
        cost_usd += float(part["cost_usd"])
        unpriced_requests += int(part["unpriced_requests"])
        unpriced_tokens += int(part.get("unpriced_tokens", 0))
        weekend_requests += int(part["weekend_requests"])
        top_effort_tokens += int(part["top_effort_tokens"])
        for h in range(24):
            hourly_requests[h] += int(part["hourly_requests"][h])
        active_days_set.update(int(x) for x in part["active_days"])
        for m_id, vals in part["models"].items():
            cur = models_map.get(m_id)
            if cur is None:
                models_map[m_id] = [
                    int(vals[0]), float(vals[1]), str(vals[2]),
                    int(vals[3]), float(vals[4]), int(vals[5]), float(vals[6]),
                ]
            else:
                cur[0] += int(vals[0])
                cur[1] += float(vals[1])
                if str(vals[2]) < cur[2]:
                    cur[2] = str(vals[2])
                cur[3] += int(vals[3])
                cur[4] += float(vals[4])
                cur[5] += int(vals[5])
                cur[6] += float(vals[6])
        for mo, vals in part["months"].items():
            cur = months_map.get(mo)
            if cur is None:
                months_map[mo] = [float(vals[0]), int(vals[1]), set(vals[2])]
            else:
                cur[0] += float(vals[0])
                cur[1] += int(vals[1])
                cur[2].update(vals[2])
        if "activity_idx" in part and "model_list" in part:
            mlist = part["model_list"]
            for h_idx, m_idx, tok in part["activity_idx"]:
                activity_map[(int(h_idx), str(mlist[int(m_idx)]))] += int(tok)
        else:
            for h_idx, m_id, tok in part.get("activity", []):
                activity_map[(int(h_idx), str(m_id))] += int(tok)
        for cid, cnt in part["clients"].items():
            clients_map[str(cid)] += int(cnt)
        cfd = part.get("client_first_day")
        if cfd and (client_first_day is None or cfd < client_first_day):
            client_first_day = cfd
        people_set.update(part["people"])
        lg = part.get("longest")
        if lg and (longest is None or lg[0] > longest[0]):
            longest = lg
        lp = part.get("local_peak")
        if lp and (best_local_peak is None or int(lp[0]) > best_local_peak[0]):
            best_local_peak = (int(lp[0]), int(lp[1]))
        for start_ms, end_ms in part.get("hot_intervals", []):
            intervals.append((int(start_ms), int(end_ms)))

    active_days_sorted = sorted(active_days_set)
    if not active_days_sorted or total_tokens <= 0:
        return {
            "id": scope_id,
            "name": scope_name,
            "kind": scope_kind,
            "region": region,
            "summary": {
                "year": year,
                "first_used": "",
                "from": "",
                "to": "",
                "days": 0,
                "active_days": 0,
                "streak_days": 0,
                "totals": {
                    "requests": 0,
                    "total_tokens": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "cost_usd": None,
                    "actual_cost_usd": None,
                    "saved_cost_usd": None,
                    "unpriced_requests": 0,
                    "unpriced_tokens": 0,
                },
                "models": [],
                "months": [],
                "hourly_requests": [0] * 24,
                "weekend_requests": 0,
                "top_effort_tokens": 0,
                "cache_saving_usd": 0.0,
                "activity": [],
            },
            "highlights": {"since": "", "concurrency": None, "longest": None, "clients": None},
            "crew": {"active_users": 0, "avg_tokens_per_user": 0, "peak_month": None, "monthly": []},
        }

    first_day_idx = active_days_sorted[0]
    last_day_idx = active_days_sorted[-1]
    from_iso = local_days[first_day_idx]
    to_iso = local_days[last_day_idx]
    days_span = last_day_idx - first_day_idx + 1
    streak_days = compute_streak(active_days_sorted)

    sorted_models = sorted(models_map.items(), key=lambda kv: kv[1][0], reverse=True)
    model_index = {m_id: idx for idx, (m_id, _) in enumerate(sorted_models)}
    cache_saving_usd = 0.0
    models_out = []
    for m_id, vals in sorted_models:
        m_tok, m_cost, first_day, in_tok, in_cost, cr_tok, cr_cost = vals
        if cr_tok > 0 and in_tok > 0 and in_cost > 0:
            unit_in = in_cost / in_tok
            saving = cr_tok * unit_in - cr_cost
            if saving > 0:
                cache_saving_usd += saving
        models_out.append({
            "id": m_id,
            "total_tokens": m_tok,
            "cost_usd": round(m_cost, 4),
            "first_day": first_day,
        })

    base_hour = first_day_idx * 24
    activity_out = []
    for (h_idx, m_id), tok in sorted(activity_map.items()):
        rel_h = h_idx - base_hour
        if rel_h >= 0 and tok > 0:
            activity_out.append([rel_h, model_index[m_id], tok])

    months_sorted = sorted(months_map.items())
    months_out = [{"month": mo, "cost_usd": round(vals[0], 4)} for mo, vals in months_sorted]
    crew_monthly = [{"month": mo, "active_users": len(vals[2]), "tokens": vals[1]} for mo, vals in months_sorted]
    peak_month_entry = max(crew_monthly, key=lambda x: x["active_users"]) if crew_monthly else None

    peak_conc, peak_ts_ms = sweep_line_peak(intervals)
    if best_local_peak and best_local_peak[0] > peak_conc:
        peak_conc, peak_ts_ms = best_local_peak
    concurrency_out = None
    if peak_conc > 0 and peak_ts_ms is not None:
        dt_peak = datetime.fromtimestamp(peak_ts_ms / 1000.0, tz=tz)
        concurrency_out = {"peak": peak_conc, "peak_at": dt_peak.strftime("%Y-%m-%dT%H:%M:%S")}

    longest_out = None
    if longest is not None:
        dur_ms, ts_ms, lg_model, lg_out_tok = longest
        dt_lg = datetime.fromtimestamp(ts_ms / 1000.0, tz=tz)
        longest_out = {
            "seconds": round(dur_ms / 1000.0, 2),
            "at": dt_lg.strftime("%Y-%m-%dT%H:%M:%S"),
            "model": lg_model,
            "output_tokens": int(lg_out_tok),
        }

    clients_out = None
    if clients_map:
        items = [{"id": cid, "requests": cnt} for cid, cnt in sorted(clients_map.items(), key=lambda kv: kv[1], reverse=True)]
        clients_out = {"since": client_first_day or from_iso, "items": items}

    active_users = len(people_set)

    return {
        "id": scope_id,
        "name": scope_name,
        "kind": scope_kind,
        "region": region,
        "summary": {
            "year": year,
            "first_used": from_iso,
            "from": from_iso,
            "to": to_iso,
            "days": days_span,
            "active_days": len(active_days_sorted),
            "streak_days": streak_days,
            "totals": {
                "requests": requests,
                "total_tokens": total_tokens,
                "input_tokens": read_tokens,
                "output_tokens": output_tokens,
                "cache_read_tokens": cache_read_tokens,
                "cost_usd": round(cost_usd, 4) if cost_usd > 0 else None,
                "actual_cost_usd": None,
                "saved_cost_usd": None,
                "unpriced_requests": unpriced_requests,
                "unpriced_tokens": unpriced_tokens,
            },
            "models": models_out,
            "months": months_out,
            "hourly_requests": hourly_requests,
            "weekend_requests": weekend_requests,
            "top_effort_tokens": top_effort_tokens,
            "cache_saving_usd": round(cache_saving_usd, 4),
            "activity": activity_out,
        },
        "highlights": {
            "since": from_iso,
            "concurrency": concurrency_out,
            "longest": longest_out,
            "clients": clients_out,
        },
        "crew": {
            "active_users": active_users,
            "avg_tokens_per_user": round(total_tokens / active_users) if active_users > 0 else 0,
            "peak_month": {
                "month": peak_month_entry["month"],
                "active_users": peak_month_entry["active_users"],
            } if peak_month_entry else None,
            "monthly": crew_monthly,
        },
    }


def _ssh_short(ssh_alias: str, remote_cmd: str, stdin_text: str = "", timeout: int = 45) -> tuple[int, str, str]:
    """Run a short-lived non-PTY SSH command with automatic retry on transient dial timeouts."""
    last_res = (255, "", "")
    for attempt in range(1, 4):
        try:
            proc = subprocess.run(
                [
                    "ssh",
                    "-T",
                    "-o", "BatchMode=yes",
                    "-o", "ConnectTimeout=20",
                    "-o", "ServerAliveInterval=10",
                    "-o", "ServerAliveCountMax=3",
                    ssh_alias,
                    remote_cmd,
                ],
                input=stdin_text if stdin_text else None,
                text=True,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            last_res = (proc.returncode, proc.stdout, proc.stderr)
            if proc.returncode == 0 and "i/o timeout" not in proc.stdout:
                return last_res
        except subprocess.TimeoutExpired:
            last_res = (124, "", "ssh timeout")
        if attempt < 3:
            time.sleep(3)
    return last_res


def query_server(
    server_key: str,
    year: int,
    legacy_dump_path: str,
    legacy_mapping: dict[str, list[str]],
    name_aliases: dict[str, str],
    extra_team_map: dict[str, str],
    timeout_seconds: int,
) -> dict[str, Any]:
    srv = daily_mod.SERVERS[server_key]
    payload = {
        "year": year,
        "tz_offset_sec": 8 * 3600,
        "server_key": server_key,
        "postgres_container": srv.postgres_container,
        "postgres_user": srv.postgres_user,
        "teams": [
            {
                "team_key": t.team_key,
                "business_group": t.business_group,
                "postgres_database": t.postgres_database,
                "shared_key_emails": list(t.shared_key_emails),
            }
            for t in srv.team_databases
        ],
        "report_team_keys": list(SERVER_REPORT_TEAMS.get(server_key, ())),
        "legacy_dump_path": legacy_dump_path,
        "legacy_dump_globs": list(DEFAULT_LEGACY_DUMP_GLOBS.get(server_key, ())),
        "excluded_people": ["张成"],
        "excluded_email_prefixes": ["zhangcheng"],
        "excluded_groups": list(daily_mod.ALWAYS_EXCLUDED_GROUPS),
        "legacy_mapping": legacy_mapping,
        "name_aliases": name_aliases,
        "extra_team_map": extra_team_map,
        "tokyo_group_to_team": LEGACY_TOKYO_GROUP_TO_TEAM,
    }
    envelope = json.dumps({"cfg": payload, "code": REMOTE_WORKER_SCRIPT}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    wire_b64 = base64.b64encode(zlib.compress(envelope, 9)).decode("ascii")
    wrapped_wire = "\n".join(wire_b64[i : i + 1024] for i in range(0, len(wire_b64), 1024)) + "\n"
    run_id = f"w26_{server_key}_{int(time.time())}_{os.getpid()}"
    base_tmp = f"/tmp/{run_id}"

    # 1. Short SSH: upload compressed worker & launch detached read-only job
    print(f"[{srv.display_name}] 启动远端只读聚合任务 ({len(wire_b64)} B)...", file=sys.stderr, flush=True)
    launch_cmd = (
        f"set -e; cat > {base_tmp}.b64; "
        f"nohup sh -c 'python3 -c \""
        f"import zlib,base64,json;"
        f"d=json.loads(zlib.decompress(base64.b64decode(open(\\\"{base_tmp}.b64\\\").read())).decode(\\\"utf-8\\\"));"
        f"exec(d[\\\"code\\\"],{{\\\"_CFG\\\":d[\\\"cfg\\\"]}})"
        f"\" > {base_tmp}.out 2> {base_tmp}.log; echo $? > {base_tmp}.done' </dev/null >/dev/null 2>&1 & echo LAUNCHED"
    )
    rc, out, err = _ssh_short(srv.ssh_alias, launch_cmd, stdin_text=wrapped_wire, timeout=45)
    if rc != 0 or "LAUNCHED" not in out:
        raise RuntimeError(f"Failed to launch remote collector on '{srv.display_name}': rc={rc} out={out[:300]!r} err={err[:300]!r}")

    # 2. Poll progress via short SSH calls until .done appears
    deadline = time.time() + timeout_seconds
    printed_lines = 0
    done_rc: int | None = None
    try:
        while time.time() < deadline:
            time.sleep(15)
            poll_cmd = (
                f"if [ -f {base_tmp}.done ]; then echo __DONE__:$(cat {base_tmp}.done); else echo __RUNNING__; fi; "
                f"if [ -f {base_tmp}.log ]; then cat {base_tmp}.log; fi"
            )
            rc, out, _err = _ssh_short(srv.ssh_alias, poll_cmd, timeout=30)
            if rc != 0:
                continue
            lines = out.splitlines()
            log_lines = []
            for ln in lines:
                if ln.startswith("__DONE__:"):
                    try:
                        done_rc = int(ln.split(":", 1)[1].strip())
                    except ValueError:
                        done_rc = 1
                elif ln == "__RUNNING__":
                    continue
                else:
                    log_lines.append(ln)
            for ln in log_lines[printed_lines:]:
                print(f"  {ln}", file=sys.stderr, flush=True)
            printed_lines = len(log_lines)
            if done_rc is not None:
                break

        if done_rc is None:
            raise RuntimeError(f"Remote collector on '{srv.display_name}' did not finish within {timeout_seconds}s")
        if done_rc != 0:
            raise RuntimeError(f"Remote collector on '{srv.display_name}' exited with code {done_rc}")

        # 3. Fetch compressed output via short SSH
        rc, out, err = _ssh_short(srv.ssh_alias, f"cat {base_tmp}.out", timeout=60)
        begin_marker = "__WRAPPED_ZLIB_BEGIN__\n"
        end_marker = "__WRAPPED_ZLIB_END__"
        if rc != 0 or begin_marker not in out or end_marker not in out:
            raise RuntimeError(
                f"Failed to fetch result payload from '{srv.display_name}': rc={rc} out={out[:300]!r} err={err[:300]!r}"
            )
        b64_payload = "".join(out.split(begin_marker, 1)[1].rsplit(end_marker, 1)[0].split())
        raw_json = zlib.decompress(base64.b64decode(b64_payload)).decode("utf-8")
        return json.loads(raw_json)
    finally:
        _ssh_short(srv.ssh_alias, f"rm -f {base_tmp}.b64 {base_tmp}.out {base_tmp}.log {base_tmp}.done", timeout=20)


def _is_gpt_model(model_id: str) -> bool:
    low = model_id.strip().lower().rsplit("/", 1)[-1]
    return low.startswith(("gpt", "codex", "chatgpt")) or low in ("o1", "o3", "o4") or low.startswith(("o1-", "o3-", "o4-"))


def _is_pooled_model(model_id: str) -> bool:
    low = model_id.strip().lower().rsplit("/", 1)[-1]
    return _is_gpt_model(low) or low.startswith("claude")


def _apply_gpt_imputation_and_savings(
    scopes: list[dict[str, Any]],
    fixed_cost_usd: float,
) -> None:
    """Price zero-cost token-bearing models at the global GPT average rate,
    clear zero-token unpriced counts, and compute actual cash spend & savings."""
    if not scopes:
        return
    dept = scopes[0]
    gpt_tok = sum(
        int(m["total_tokens"])
        for m in dept["summary"]["models"]
        if _is_gpt_model(m["id"]) and float(m["cost_usd"]) > 0
    )
    gpt_cost = sum(
        float(m["cost_usd"])
        for m in dept["summary"]["models"]
        if _is_gpt_model(m["id"]) and float(m["cost_usd"]) > 0
    )
    gpt_rate = (gpt_cost / gpt_tok) if gpt_tok > 0 else 0.0

    # 1. Record real pay-as-you-go API cash cost BEFORE imputing zero-cost models
    real_payg_by_scope: dict[str, float] = {}
    for sc in scopes:
        real_payg_by_scope[sc["id"]] = sum(
            float(m["cost_usd"])
            for m in sc["summary"]["models"]
            if not _is_pooled_model(m["id"]) and float(m["cost_usd"]) > 0
        )

    # 2. Impute GPT-equivalent pricing for any zero-cost token-bearing models / residual unpriced tokens
    for sc in scopes:
        totals = sc["summary"]["totals"]
        extra_usd = 0.0
        zero_model_tokens = 0
        for m in sc["summary"]["models"]:
            if float(m["cost_usd"]) <= 0 and int(m["total_tokens"]) > 0 and gpt_rate > 0:
                imputed = int(m["total_tokens"]) * gpt_rate
                m["cost_usd"] = round(imputed, 4)
                extra_usd += imputed
                zero_model_tokens += int(m["total_tokens"])
        residual_unpriced_tokens = max(0, int(totals.pop("unpriced_tokens", 0)) - zero_model_tokens)
        if residual_unpriced_tokens > 0 and gpt_rate > 0:
            extra_usd += residual_unpriced_tokens * gpt_rate
        if extra_usd > 0:
            base_cost = float(totals["cost_usd"] or 0.0)
            totals["cost_usd"] = round(base_cost + extra_usd, 4)
        # All token-bearing requests are now priced (0-token aborted rows are not unpriced requests).
        totals["unpriced_requests"] = 0

    # 3. Compute actual cash spend (fixed subscription pool + infra + real pay-as-you-go API cost) & savings
    if fixed_cost_usd <= 0:
        return

    def _payg_and_pooled(sc: dict[str, Any]) -> tuple[float, float]:
        equiv = float(sc["summary"]["totals"]["cost_usd"] or 0.0)
        payg = real_payg_by_scope.get(sc["id"], 0.0)
        return payg, max(0.0, equiv - payg)

    dept_payg, dept_pooled = _payg_and_pooled(dept)
    for sc in scopes:
        totals = sc["summary"]["totals"]
        equiv = float(totals["cost_usd"] or 0.0)
        if equiv <= 0:
            continue
        payg, pooled = _payg_and_pooled(sc)
        if sc["kind"] == "department":
            actual = fixed_cost_usd + dept_payg
        else:
            share = (pooled / dept_pooled) if dept_pooled > 0 else 0.0
            actual = fixed_cost_usd * share + payg
        saved = max(0.0, equiv - actual)
        totals["actual_cost_usd"] = round(actual, 2)
        totals["saved_cost_usd"] = round(saved, 2)


def assemble_bundle(
    year: int,
    brand_name: str,
    server_results: dict[str, dict[str, Any]],
    *,
    fixed_cost_usd: float = 0.0,
) -> dict[str, Any]:
    tz = timezone(timedelta(hours=8))
    dept_parts = [res["scopes"]["dept"] for res in server_results.values()]
    dept_scope = build_scope_payload("department", "全部门", "department", "美西 · 东京", year, tz, dept_parts)

    team_scopes: list[dict[str, Any]] = []
    for srv_key, report_keys in SERVER_REPORT_TEAMS.items():
        if srv_key not in server_results:
            continue
        res_scopes = server_results[srv_key]["scopes"]
        for tid in report_keys:
            raw = res_scopes.get(tid)
            if not raw:
                continue
            tname, tregion = TEAM_LABELS[tid]
            scope = build_scope_payload(tid, tname, "team", tregion, year, tz, [raw])
            team_scopes.append(scope)

    team_scopes.sort(key=lambda s: s["summary"]["totals"]["total_tokens"], reverse=True)
    dept_tokens = max(1, dept_scope["summary"]["totals"]["total_tokens"])
    attributed_tokens = sum(s["summary"]["totals"]["total_tokens"] for s in team_scopes)
    team_items = []
    for rank, ts in enumerate(team_scopes, start=1):
        tok = ts["summary"]["totals"]["total_tokens"]
        team_items.append({
            "id": ts["id"],
            "name": ts["name"],
            "region": ts["region"],
            "tokens": tok,
            "requests": ts["summary"]["totals"]["requests"],
            "share": round(tok / dept_tokens, 6),
            "team_pool_share": round(tok / max(1, attributed_tokens), 6),
            "active_users": ts["crew"]["active_users"],
            "rank": rank,
        })

    unattributed_tokens = max(0, dept_tokens - attributed_tokens)
    dept_scope["teams"] = {
        "total_teams": len(team_items),
        "current_id": None,
        "current_rank": None,
        "current_share": None,
        "unattributed_tokens": unattributed_tokens,
        "items": team_items,
    }
    for item, ts in zip(team_items, team_scopes):
        ts["teams"] = {
            "total_teams": len(team_items),
            "current_id": item["id"],
            "current_rank": item["rank"],
            "current_share": item["share"],
            "unattributed_tokens": unattributed_tokens,
            "items": team_items,
        }

    all_scopes = [dept_scope, *team_scopes]
    _apply_gpt_imputation_and_savings(all_scopes, fixed_cost_usd)

    return {
        "schema_version": 1,
        "year": year,
        "brand_name": brand_name,
        "generated_at": datetime.now(tz).isoformat(timespec="seconds"),
        "scopes": all_scopes,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="只读采集 2026 部门 AI 网关（新老库合并）年度回顾聚合 JSON（不含任何个人明细或私密节点配置）。"
    )
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--brand", default="数字科技部AI网关")
    parser.add_argument("--output", type=Path, default=SCRIPT_DIR / "web" / "public" / "data" / "wrapped.json")
    parser.add_argument("--west-legacy-dump", default=os.environ.get("WRAPPED_WEST_LEGACY_DUMP", ""))
    parser.add_argument("--tokyo-legacy-dump", default=os.environ.get("WRAPPED_TOKYO_LEGACY_DUMP", ""))
    parser.add_argument("--extra-team-mapping", type=Path, default=SCRIPT_DIR / "extra_team_mapping.local.csv")
    parser.add_argument("--cache-dir", type=Path, default=SCRIPT_DIR / "output" / "cache")
    parser.add_argument("--use-cache", action="store_true", help="若区域缓存存在则直接复用，跳过远程拉取")
    parser.add_argument(
        "--fixed-cost-usd",
        type=float,
        default=float(os.environ.get("WRAPPED_FIXED_COST_USD", "0")),
        help="可选：统计周期内池化订阅与基础设施固定现金成本（美元），用于结合按量 API 实耗计算实际花费与净节省金额",
    )
    parser.add_argument("--timeout-seconds", type=int, default=420)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    legacy_mappings, name_aliases, extra_team_map = load_legacy_mappings(
        daily_mod.DEFAULT_MAPPING_FILE,
        daily_mod.DEFAULT_NAME_ALIASES_FILE,
        args.extra_team_mapping,
    )
    dump_overrides = {"west": args.west_legacy_dump, "tokyo": args.tokyo_legacy_dump}
    args.cache_dir.mkdir(parents=True, exist_ok=True)

    server_results: dict[str, dict[str, Any]] = {}
    pending_keys: list[str] = []
    for srv_key in daily_mod.SERVERS:
        cache_file = args.cache_dir / f"region_{srv_key}_{args.year}.json"
        if args.use_cache and cache_file.exists():
            server_results[srv_key] = json.loads(cache_file.read_text(encoding="utf-8"))
            print(f"[{daily_mod.SERVERS[srv_key].display_name}] 复用本地缓存 {cache_file.name}", file=sys.stderr, flush=True)
        else:
            pending_keys.append(srv_key)

    if pending_keys:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {
                pool.submit(
                    query_server,
                    srv_key,
                    args.year,
                    dump_overrides[srv_key],
                    legacy_mappings.get(srv_key, {}),
                    name_aliases,
                    extra_team_map,
                    args.timeout_seconds,
                ): srv_key
                for srv_key in pending_keys
            }
            for fut in as_completed(futures):
                srv_key = futures[fut]
                res = fut.result()
                server_results[srv_key] = res
                cache_file = args.cache_dir / f"region_{srv_key}_{args.year}.json"
                cache_file.write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                ls = res["legacy_stats"]
                srv_name = daily_mod.SERVERS[srv_key].display_name
                matched_pct = 100.0 * ls["rows_matched_team"] / max(1, ls["rows_included"]) if ls["rows_included"] else 0.0
                print(
                    f"[{srv_name}] 新库={res['new_db_rows_count']:,} 条（剔除 {res['new_db_excluded_count']:,}） | "
                    f"旧档={ls['rows_included']:,} 条（去重 {ls['rows_deduped']:,}，剔除 {ls['rows_excluded']:,}，"
                    f"归组命中 {matched_pct:.1f}%，未归组历史成员 {ls['unmatched_people_count']} 人）",
                    file=sys.stderr,
                    flush=True,
                )

    bundle = assemble_bundle(args.year, args.brand, server_results, fixed_cost_usd=args.fixed_cost_usd)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    dept = bundle["scopes"][0]
    t = dept["summary"]["totals"]
    print(
        f"\n[汇总完成] 写入 {args.output} ({args.output.stat().st_size / 1024:.1f} KB)\n"
        f"  全部门 {args.year}: {dept['summary']['from']} ~ {dept['summary']['to']} "
        f"({dept['summary']['active_days']} 活跃天, 最长连续 {dept['summary']['streak_days']} 天)\n"
        f"  总请求: {t['requests']:,} | 总 Token: {t['total_tokens']:,} | "
        f"折算价值: ${t['cost_usd'] or 0:,.2f} | 缓存节省: ${dept['summary']['cache_saving_usd']:,.2f}\n"
        f"  活跃人数: {dept['crew']['active_users']} 人 | "
        f"峰值并发: {(dept['highlights']['concurrency'] or {}).get('peak', 0)} | "
        f"业务组归属覆盖率: {100.0 * (1 - dept['teams']['unattributed_tokens'] / max(1, t['total_tokens'])):.1f}%",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
