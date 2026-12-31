#!/usr/bin/env python3
"""Generate an anonymized realistic demo bundle for offline preview & tests."""

from __future__ import annotations

import json
import math
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "public" / "data" / "demo-wrapped.json"

TEAMS = [
    ("cloud_dev", "云平台研发", "美西", 0.58, 52),
    ("qa", "测试", "东京", 0.14, 15),
    ("bigdata", "大数据", "东京", 0.08, 12),
    ("pm", "产品", "东京", 0.06, 9),
    ("arch", "架构", "东京", 0.05, 4),
    ("iot", "嵌入式", "东京", 0.04, 8),
    ("ops", "运营", "东京", 0.03, 10),
    ("edge_pm", "端边产品", "东京", 0.02, 5),
]

MODELS = [
    ("gpt-6.3-astra", 0.34, "2026-09-12", 1.8),
    ("gpt-6.1-sol", 0.24, "2026-07-11", 1.4),
    ("gpt-6.2-sol", 0.16, "2026-08-20", 1.6),
    ("deepseek-v4-pro", 0.10, "2026-07-15", 0.45),
    ("deepseek-flash", 0.07, "2026-08-02", 0.18),
    ("gpt-6-luna", 0.05, "2026-07-20", 0.9),
    ("gpt-5.6-terra", 0.025, "2026-07-11", 1.1),
    ("claude-sonnet-4-6", 0.015, "2026-10-05", 2.2),
]

CLIENTS = [
    ("codex", 0.48),
    ("deepseek-harness", 0.19),
    ("opencode", 0.13),
    ("zcode", 0.09),
    ("workbuddy", 0.06),
    ("orca", 0.05),
]


def build_scope(scope_id: str, name: str, kind: str, region: str, scale: float, users: int, team_items: list[dict], rank: int | None) -> dict:
    start = date(2026, 7, 11)
    end = date(2026, 12, 29)
    days = (end - start).days + 1
    total_tokens = int(28_600_000_000 * scale)
    requests = int(5_320_000 * scale)
    input_tokens = int(total_tokens * 0.965)
    output_tokens = total_tokens - input_tokens
    cache_read = int(input_tokens * 0.87)
    cost_usd = round(42_800 * scale, 2)
    cache_saving = round(31_400 * scale, 2)

    hourly = [int(requests * w) for w in (
        0.018, 0.012, 0.008, 0.005, 0.004, 0.005,
        0.008, 0.014, 0.028, 0.058, 0.089, 0.084,
        0.048, 0.056, 0.092, 0.098, 0.094, 0.082,
        0.052, 0.040, 0.036, 0.029, 0.022, 0.018,
    )]

    models_out = []
    for mid, share, fday, rate in MODELS:
        mtok = int(total_tokens * share)
        models_out.append({
            "id": mid,
            "total_tokens": mtok,
            "cost_usd": round(cost_usd * share * rate / 1.4, 2),
            "first_day": fday,
        })

    activity = []
    months_cost: dict[str, float] = {}
    months_tokens: dict[str, int] = {}
    for d_idx in range(days):
        cur_d = start + timedelta(days=d_idx)
        m_key = cur_d.isoformat()[:7]
        wave = 0.65 + 0.7 * (d_idx / days) + 0.35 * math.sin(d_idx * 0.43)
        if cur_d.weekday() >= 5:
            wave *= 0.36
        day_tok = int((total_tokens / days) * wave)
        months_tokens[m_key] = months_tokens.get(m_key, 0) + day_tok
        months_cost[m_key] = months_cost.get(m_key, 0.0) + cost_usd * (day_tok / max(1, total_tokens))
        lead_idx = 1 if d_idx < 55 else (2 if d_idx < 100 else 0)
        for hr, frac in ((10, 0.34), (15, 0.42), (21, 0.24)):
            activity.append([d_idx * 24 + hr, lead_idx, int(day_tok * frac * 0.72)])
            alt_idx = (lead_idx + 2 + (d_idx % 4)) % len(MODELS)
            activity.append([d_idx * 24 + hr, alt_idx, int(day_tok * frac * 0.28)])

    sorted_months = sorted(months_cost.keys())
    months_out = [{"month": m, "cost_usd": round(months_cost[m], 2)} for m in sorted_months]
    monthly_crew = []
    for idx, m in enumerate(sorted_months):
        ratio = 0.42 + 0.58 * ((idx + 1) / len(sorted_months))
        monthly_crew.append({
            "month": m,
            "active_users": max(2, round(users * ratio)),
            "tokens": months_tokens[m],
        })
    peak_m = max(monthly_crew, key=lambda x: x["active_users"])

    return {
        "id": scope_id,
        "name": name,
        "kind": kind,
        "region": region,
        "summary": {
            "year": 2026,
            "first_used": start.isoformat(),
            "from": start.isoformat(),
            "to": end.isoformat(),
            "days": days,
            "active_days": days,
            "streak_days": days,
            "totals": {
                "requests": requests,
                "total_tokens": total_tokens,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_tokens": cache_read,
                "cost_usd": cost_usd,
                "actual_cost_usd": round(cost_usd * 0.055, 2),
                "saved_cost_usd": round(cost_usd * 0.945, 2),
                "unpriced_requests": 0,
            },
            "models": models_out,
            "months": months_out,
            "hourly_requests": hourly,
            "weekend_requests": int(requests * 0.14),
            "top_effort_tokens": int(total_tokens * 0.39),
            "cache_saving_usd": cache_saving,
            "activity": activity,
        },
        "highlights": {
            "since": start.isoformat(),
            "concurrency": {"peak": max(12, int(92 * math.sqrt(scale))), "peak_at": "2026-11-18T15:42:00"},
            "longest": {"seconds": round(310 + 240 * scale, 1), "at": "2026-12-03T16:18:00", "model": "gpt-6.3-astra", "output_tokens": 18400},
            "clients": {
                "since": start.isoformat(),
                "items": [{"id": cid, "requests": int(requests * s)} for cid, s in CLIENTS],
            },
        },
        "teams": {
            "total_teams": len(team_items),
            "current_id": None if kind == "department" else scope_id,
            "current_rank": rank,
            "current_share": None if kind == "department" else scale,
            "unattributed_tokens": 0,
            "items": team_items,
        },
        "crew": {
            "active_users": users,
            "avg_tokens_per_user": round(total_tokens / max(1, users)),
            "peak_month": {"month": peak_m["month"], "active_users": peak_m["active_users"]},
            "monthly": monthly_crew,
        },
    }


def main() -> int:
    total_tokens = 28_600_000_000
    total_requests = 5_320_000
    team_items = [
        {
            "id": tid,
            "name": name,
            "region": region,
            "tokens": int(total_tokens * share),
            "requests": int(total_requests * share),
            "share": share,
            "team_pool_share": share,
            "active_users": users,
            "rank": idx + 1,
        }
        for idx, (tid, name, region, share, users) in enumerate(TEAMS)
    ]
    scopes = [
        build_scope("department", "全部门", "department", "美西 · 东京", 1.0, 96, team_items, None),
        *[
            build_scope(tid, name, "team", region, share, users, team_items, idx + 1)
            for idx, (tid, name, region, share, users) in enumerate(TEAMS)
        ],
    ]
    bundle = {
        "schema_version": 1,
        "year": 2026,
        "brand_name": "数字科技部AI网关",
        "generated_at": "2026-12-29T21:00:00+08:00",
        "scopes": scopes,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote demo bundle: {OUT} ({OUT.stat().st_size / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
