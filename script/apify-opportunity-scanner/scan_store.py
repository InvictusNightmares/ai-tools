#!/usr/bin/env python3
"""Read-only Apify Store opportunity scanner.

Fetches public catalog entries from https://api.apify.com/v2/store and enriches
shortlisted candidates via https://api.apify.com/v2/acts/<id> to surface
high-demand, weak-incumbent opportunities (high 30-day failure/timeout rate,
low review rating, stale builds, deprecation, or high-friction flat pricing).

Uses Python 3 standard library only and honors HTTP_PROXY / HTTPS_PROXY.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

STORE_API = "https://api.apify.com/v2/store"
ACTOR_API = "https://api.apify.com/v2/acts"
USER_AGENT = "apify-opportunity-scanner/1.0 (read-only market research)"

DEFAULT_NICHE_QUERIES = [
    "1688",
    "xiaohongshu",
    "rednote",
    "taobao",
    "xianyu",
    "aliexpress",
    "temu",
    "shopee",
    "mercari",
    "rakuten",
    "naver",
    "leboncoin",
    "idealista",
    "greenhouse",
    "lever",
    "ashby",
    "capterra",
    "trustpilot",
    "sec",
    "tender",
    "mcp",
    "seo audit",
    "shopify",
]

MEGA_RED_OCEAN_RE = re.compile(
    r"\b("
    r"instagram|tiktok|facebook|twitter|tweet|youtube|google\s+maps|"
    r"linkedin|amazon|threads|snapchat|pinterest|spotify|reddit|"
    r"google\s+search|google\s+trends|whatsapp|telegram"
    r")\b",
    re.IGNORECASE,
)

CHINA_APAC_RE = re.compile(
    r"\b("
    r"1688|taobao|tmall|xiaohongshu|rednote|xianyu|goofish|jd\.com|pinduoduo|"
    r"douyin|bilibili|zhihu|wechat|aliexpress|alibaba|temu|shein|shopee|"
    r"lazada|rakuten|mercari|naver|coupang|china|chinese|yiwu|dhgate"
    r")\b",
    re.IGNORECASE,
)

ATS_B2B_GOV_RE = re.compile(
    r"\b("
    r"greenhouse|lever|ashby|workday|smartrecruiters|recruiter|jobs?|"
    r"indeed|glassdoor|g2|capterra|trustpilot|clutch|crunchbase|"
    r"sec\b|edgar|tender|sam\.gov|grants|companies\s+house|fda|"
    r"patent|trademark|court|yellow\s+pages|directory|b2b|lead"
    r")\b",
    re.IGNORECASE,
)

REGIONAL_CLASSIFIED_RE = re.compile(
    r"\b("
    r"leboncoin|idealista|mobile\.de|autoscout|immoscout|rightmove|zoopla|"
    r"zillow|realtor|redfin|immowelt|seloger|fotocasa|olx|vinted|depop|"
    r"poshmark|grailed|wallapop|subito|kleinanzeigen|marktplaats|gumtree|"
    r"real\s+estate|property|classifieds|automotive"
    r")\b",
    re.IGNORECASE,
)

AI_MCP_UTILITY_RE = re.compile(
    r"\b("
    r"mcp|model\s+context|rag|markdown|llm|seo|lighthouse|dmarc|spf|dns|"
    r"whois|ssl|screenshot|pdf|audit|checker|validator|enrichment|webhook|"
    r"shopify|woocommerce|merchant"
    r")\b",
    re.IGNORECASE,
)


@dataclass
class ActorOpportunity:
    actor_id: str
    slug: str
    title: str
    username: str
    url: str
    bucket: str
    is_official: bool
    is_mega_red_ocean: bool
    pricing_model: str
    pricing_summary: str
    is_paid: bool
    users_7d: int
    users_30d: int
    total_users: int
    total_runs: int
    rating: float | None
    review_count: int
    runs_30d: int | None = None
    succeeded_30d: int | None = None
    failed_30d: int | None = None
    timed_out_30d: int | None = None
    fail_rate_30d: float | None = None
    last_build_at: str | None = None
    modified_at: str | None = None
    days_since_build: int | None = None
    is_deprecated: bool = False
    bookmark_count: int | None = None
    notice: str = "NONE"
    matched_queries: list[str] = field(default_factory=list)
    weakness_tags: list[str] = field(default_factory=list)
    opportunity_score: float = 0.0
    description: str = ""


def parse_iso_utc(raw: str | None) -> dt.datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def format_pricing(pricing_info: dict[str, Any] | None) -> tuple[str, str, bool]:
    if not isinstance(pricing_info, dict):
        return "FREE", "FREE", False

    model = str(pricing_info.get("pricingModel") or "FREE").upper()
    if model == "FREE":
        return model, "FREE", False

    if model == "FLAT_PRICE_PER_MONTH":
        usd = pricing_info.get("pricePerUnitUsd")
        if usd is None:
            usd = pricing_info.get("pricePerMonthUsd")
        if isinstance(usd, (int, float)):
            return model, f"FLAT ${usd:g}/mo", True
        return model, "FLAT/mo", True

    if model == "PRICE_PER_DATASET_ITEM":
        usd = pricing_info.get("pricePerUnitUsd")
        if isinstance(usd, (int, float)):
            per_k = usd * 1000.0
            return model, f"PPDI ${per_k:.2f}/1k", True
        return model, "PPDI", True

    if model == "PAY_PER_EVENT":
        events = (
            pricing_info.get("pricingPerEvent", {}).get("actorChargeEvents")
            if isinstance(pricing_info.get("pricingPerEvent"), dict)
            else None
        )
        if isinstance(events, dict) and events:
            chosen = None
            for ev in events.values():
                if isinstance(ev, dict) and ev.get("isPrimaryEvent"):
                    chosen = ev
                    break
            if chosen is None:
                chosen = next(
                    (ev for ev in events.values() if isinstance(ev, dict)),
                    None,
                )
            if isinstance(chosen, dict):
                price = chosen.get("eventPriceUsd")
                if price is None and isinstance(chosen.get("eventTieredPricingUsd"), dict):
                    free_tier = chosen["eventTieredPricingUsd"].get("FREE")
                    if isinstance(free_tier, dict):
                        price = free_tier.get("tieredEventPriceUsd")
                if isinstance(price, (int, float)):
                    return model, f"PPE ${price * 1000.0:.2f}/1k", True
        return model, "PPE", True

    return model, model, True


def classify_actor(title: str, name: str, description: str, categories: list[str]) -> tuple[str, bool]:
    haystack = " ".join([title, name, description, " ".join(categories)])
    title_name = f"{title} {name}"
    is_mega = bool(MEGA_RED_OCEAN_RE.search(title_name))

    if CHINA_APAC_RE.search(haystack):
        return "china_apac", is_mega
    if ATS_B2B_GOV_RE.search(title_name) or (
        ATS_B2B_GOV_RE.search(haystack) and not is_mega
    ):
        return "ats_b2b_gov", is_mega
    if REGIONAL_CLASSIFIED_RE.search(title_name) or (
        REGIONAL_CLASSIFIED_RE.search(haystack) and not is_mega
    ):
        return "regional_vertical", is_mega
    if AI_MCP_UTILITY_RE.search(title_name):
        return "ai_mcp_utility", is_mega
    if is_mega:
        return "mega_social_search", True
    return "other_niche", False


def build_base_opportunity(
    item: dict[str, Any], matched_query: str | None = None
) -> ActorOpportunity:
    actor_id = str(item.get("id") or "")
    username = str(item.get("username") or "")
    name = str(item.get("name") or "")
    title = str(item.get("title") or name)
    description = str(item.get("description") or "").strip()
    categories = [str(c) for c in (item.get("categories") or []) if isinstance(c, str)]
    stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}

    review_count = int(stats.get("actorReviewCount") or 0)
    rating_raw = stats.get("actorReviewRating")
    rating = (
        float(rating_raw)
        if (review_count > 0 and isinstance(rating_raw, (int, float)))
        else None
    )
    users_7d = int(stats.get("totalUsers7Days") or 0)
    users_30d = int(stats.get("totalUsers30Days") or 0)
    total_users = int(stats.get("totalUsers") or 0)
    total_runs = int(stats.get("totalRuns") or 0)

    pricing_model, pricing_summary, is_paid = format_pricing(
        item.get("currentPricingInfo")
    )
    bucket, is_mega = classify_actor(title, name, description, categories)

    slug = f"{username}/{name}" if username and name else actor_id
    url = str(item.get("url") or f"https://apify.com/{slug}")
    queries = [matched_query] if matched_query else []

    return ActorOpportunity(
        actor_id=actor_id,
        slug=slug,
        title=title,
        username=username,
        url=url,
        bucket=bucket,
        is_official=(username.lower() == "apify"),
        is_mega_red_ocean=is_mega,
        pricing_model=pricing_model,
        pricing_summary=pricing_summary,
        is_paid=is_paid,
        users_7d=users_7d,
        users_30d=users_30d,
        total_users=total_users,
        total_runs=total_runs,
        rating=rating,
        review_count=review_count,
        notice=str(item.get("notice") or "NONE"),
        matched_queries=queries,
        description=description[:220],
    )


def enrich_from_detail(
    opp: ActorOpportunity, detail: dict[str, Any], now: dt.datetime
) -> ActorOpportunity:
    data = detail.get("data") if isinstance(detail.get("data"), dict) else detail
    if not isinstance(data, dict):
        return opp

    opp.is_deprecated = bool(data.get("isDeprecated"))
    opp.modified_at = data.get("modifiedAt")

    tagged = data.get("taggedBuilds")
    last_build_at = None
    if isinstance(tagged, dict):
        latest = tagged.get("latest")
        if isinstance(latest, dict):
            last_build_at = latest.get("finishedAt")
    opp.last_build_at = last_build_at

    ref_ts = parse_iso_utc(last_build_at) or parse_iso_utc(opp.modified_at)
    if ref_ts is not None:
        opp.days_since_build = max(0, int((now - ref_ts).total_seconds() // 86400))

    stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    if isinstance(stats.get("bookmarkCount"), int):
        opp.bookmark_count = stats["bookmarkCount"]

    run_stats = stats.get("publicActorRunStats30Days")
    if isinstance(run_stats, dict):
        total = int(run_stats.get("TOTAL") or 0)
        succeeded = int(run_stats.get("SUCCEEDED") or 0)
        failed = int(run_stats.get("FAILED") or 0)
        timed_out = int(run_stats.get("TIMED-OUT") or 0)
        opp.runs_30d = total
        opp.succeeded_30d = succeeded
        opp.failed_30d = failed
        opp.timed_out_30d = timed_out
        if total > 0:
            opp.fail_rate_30d = (failed + timed_out) / total

    return opp


def score_opportunity(opp: ActorOpportunity) -> ActorOpportunity:
    """Score weak-incumbent opportunity transparently and populate weakness_tags."""
    tags: list[str] = []
    weakness = 0.0

    # 1. Reliability vulnerability (strongest real-world signal)
    if (
        opp.fail_rate_30d is not None
        and opp.runs_30d is not None
        and opp.runs_30d >= 20
    ):
        pct = opp.fail_rate_30d * 100.0
        if opp.fail_rate_30d >= 0.35:
            weakness += 4.5
            tags.append(f"30d失败超时{pct:.0f}%({opp.runs_30d}次)")
        elif opp.fail_rate_30d >= 0.20:
            weakness += 3.2
            tags.append(f"30d失败超时{pct:.0f}%({opp.runs_30d}次)")
        elif opp.fail_rate_30d >= 0.12:
            weakness += 1.8
            tags.append(f"30d失败超时{pct:.0f}%")

    # 2. User dissatisfaction via ratings
    if opp.rating is not None and opp.review_count >= 2:
        if opp.rating < 3.5:
            weakness += 4.2
            tags.append(f"低分{opp.rating:.1f}({opp.review_count}评)")
        elif opp.rating < 4.0:
            weakness += 3.0
            tags.append(f"偏低分{opp.rating:.1f}({opp.review_count}评)")
        elif opp.rating < 4.35:
            weakness += 1.4
            tags.append(f"中庸分{opp.rating:.1f}({opp.review_count}评)")
    elif opp.review_count == 0 and opp.users_30d >= 40:
        weakness += 1.2
        tags.append("高用零评(无强头部)")

    # 3. Abandonment / maintenance lag
    if opp.is_deprecated or opp.notice.upper() == "DEPRECATED":
        weakness += 4.0
        tags.append("已标记废弃")
    if opp.days_since_build is not None:
        if opp.days_since_build >= 365:
            weakness += 3.5
            tags.append(f"{opp.days_since_build}天未构建")
        elif opp.days_since_build >= 180:
            weakness += 2.2
            tags.append(f"{opp.days_since_build}天未构建")
        elif opp.days_since_build >= 120:
            weakness += 0.9
            tags.append(f"{opp.days_since_build}天未构建")

    # 4. Pricing friction (flat monthly rent easily undercut by Pay-Per-Event)
    if opp.pricing_model == "FLAT_PRICE_PER_MONTH":
        weakness += 1.5
        tags.append("包月门槛(可按次降维)")

    # Demand proof (log-scaled so mega actors do not swamp mid-tier goldmines)
    demand = 1.8 * math.log10(max(opp.users_30d, 1) + 1.0)
    if opp.runs_30d is not None and opp.runs_30d > 0:
        demand += 0.7 * math.log10(opp.runs_30d + 1.0)
    else:
        demand += 0.35 * math.log10(max(opp.total_runs, 1) + 1.0)

    paid_bonus = 1.4 if opp.is_paid else 0.0
    bucket_bonus = 0.8 if opp.bucket in {"china_apac", "ats_b2b_gov", "regional_vertical", "ai_mcp_utility"} else 0.0

    # Require at least one concrete weakness signal for high opportunity score
    if weakness <= 0.0:
        total = round((demand * 0.35 + paid_bonus * 0.3 + bucket_bonus), 2)
    else:
        total = round(demand + weakness * 1.45 + paid_bonus + bucket_bonus, 2)

    opp.weakness_tags = tags
    opp.opportunity_score = total
    return opp


def http_get_json(url: str, timeout: float = 15.0, retries: int = 3) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(1.2 * (attempt + 1))
                continue
            raise
    assert last_err is not None
    raise last_err


def fetch_store_page(limit: int, offset: int, search: str | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if search:
        params["search"] = search
    url = f"{STORE_API}?{urllib.parse.urlencode(params)}"
    payload = http_get_json(url)
    items = payload.get("data", {}).get("items", [])
    return items if isinstance(items, list) else []


def pre_rank_for_enrichment(opp: ActorOpportunity) -> float:
    """Fast heuristic before /v2/acts enrichment to pick the best candidates to inspect."""
    score = math.log10(max(opp.users_30d, 1) + 1.0) * 2.0
    if opp.is_paid:
        score += 1.5
    if opp.rating is not None and opp.review_count >= 2 and opp.rating < 4.35:
        score += (4.5 - opp.rating) * 3.0
    if opp.review_count == 0 and opp.users_30d >= 40:
        score += 1.2
    if opp.pricing_model == "FLAT_PRICE_PER_MONTH":
        score += 1.5
    if opp.matched_queries:
        score += 1.8
    if opp.bucket in {"china_apac", "ats_b2b_gov", "regional_vertical", "ai_mcp_utility"}:
        score += 1.0
    if opp.is_official or opp.is_mega_red_ocean:
        score -= 4.0
    return score


def render_markdown_table(rows: list[ActorOpportunity]) -> list[str]:
    lines = [
        "| # | Actor | 赛道 | 30天活跃 | 30天运行 | 失败/超时率 | 评分(评数) | 距上次构建 | 定价 | 切入信号 | 得分 |",
        "|---:|---|---|---:|---:|---:|---:|---:|---|---|---:|",
    ]
    for idx, r in enumerate(rows, start=1):
        runs_s = f"{r.runs_30d:,}" if r.runs_30d is not None else "-"
        fail_s = (
            f"{r.fail_rate_30d * 100:.1f}%"
            if (r.fail_rate_30d is not None and (r.runs_30d or 0) >= 20)
            else "-"
        )
        rating_s = (
            f"{r.rating:.2f} ({r.review_count})"
            if r.rating is not None
            else f"- ({r.review_count})"
        )
        days_s = f"{r.days_since_build}d" if r.days_since_build is not None else "-"
        signals = " / ".join(r.weakness_tags) if r.weakness_tags else "高需求细分"
        title_clean = r.title.replace("|", "/")
        lines.append(
            f"| {idx} | [{title_clean}]({r.url}) (`{r.slug}`) | `{r.bucket}` | "
            f"{r.users_30d:,} | {runs_s} | {fail_s} | {rating_s} | {days_s} | "
            f"`{r.pricing_summary}` | {signals} | **{r.opportunity_score:.1f}** |"
        )
    return lines


def generate_markdown_report(
    now: dt.datetime,
    total_scanned: int,
    enriched_count: int,
    top_weak: list[ActorOpportunity],
    top_niche: list[ActorOpportunity],
) -> str:
    lines = [
        f"# Apify Store 选品缺口扫描报告（{now.strftime('%Y-%m-%d %H:%M UTC')}）",
        "",
        f"- 扫描公开目录去重样本：**{total_scanned}** 个 Actor",
        f"- 深度拉取 `/v2/acts/<id>`（真实 30 天失败率与最近构建时间）：**{enriched_count}** 个高潜候选",
        "- 筛选口径：排除 `apify/` 官方自营与通用超大社交/搜索红海，优先识别「有真实月活/付费 + 高失败超时率 / 低评分 / 长期未构建 / 包月门槛」的弱竞品。",
        "",
        "## 一、全站非红海「弱竞品高需求」Top 20 缺口",
        "",
    ]
    lines.extend(render_markdown_table(top_weak))
    lines.extend(
        [
            "",
            "## 二、定向细分赛道（中国/跨境/ATS/区域/MCP）高潜 Top 15",
            "",
        ]
    )
    lines.extend(render_markdown_table(top_niche))
    lines.append("")
    return "\n".join(lines)


def write_csv(path: Path, rows: list[ActorOpportunity]) -> None:
    if not rows:
        return
    fieldnames = [
        "opportunity_score",
        "slug",
        "title",
        "bucket",
        "users_30d",
        "users_7d",
        "runs_30d",
        "fail_rate_30d",
        "rating",
        "review_count",
        "days_since_build",
        "is_deprecated",
        "pricing_model",
        "pricing_summary",
        "weakness_tags",
        "matched_queries",
        "url",
        "description",
    ]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    "opportunity_score": r.opportunity_score,
                    "slug": r.slug,
                    "title": r.title,
                    "bucket": r.bucket,
                    "users_30d": r.users_30d,
                    "users_7d": r.users_7d,
                    "runs_30d": r.runs_30d if r.runs_30d is not None else "",
                    "fail_rate_30d": (
                        f"{r.fail_rate_30d:.4f}" if r.fail_rate_30d is not None else ""
                    ),
                    "rating": f"{r.rating:.2f}" if r.rating is not None else "",
                    "review_count": r.review_count,
                    "days_since_build": (
                        r.days_since_build if r.days_since_build is not None else ""
                    ),
                    "is_deprecated": r.is_deprecated,
                    "pricing_model": r.pricing_model,
                    "pricing_summary": r.pricing_summary,
                    "weakness_tags": "; ".join(r.weakness_tags),
                    "matched_queries": "; ".join(r.matched_queries),
                    "url": r.url,
                    "description": r.description,
                }
            )


def run_scan(args: argparse.Namespace) -> int:
    now = dt.datetime.now(dt.timezone.utc)
    catalog: dict[str, ActorOpportunity] = {}

    # 1. Fetch top popular catalog pages
    for page in range(args.pages):
        offset = page * args.page_size
        try:
            items = fetch_store_page(limit=args.page_size, offset=offset)
        except Exception as exc:
            print(f"[warn] popular page {page} failed: {exc}", file=sys.stderr)
            break
        if not items:
            break
        for item in items:
            opp = build_base_opportunity(item)
            if opp.actor_id and opp.actor_id not in catalog:
                catalog[opp.actor_id] = opp

    # 2. Fetch targeted niche keyword searches
    queries = args.queries if args.queries is not None else DEFAULT_NICHE_QUERIES
    for kw in queries:
        try:
            items = fetch_store_page(limit=args.query_limit, offset=0, search=kw)
        except Exception as exc:
            print(f"[warn] search query '{kw}' failed: {exc}", file=sys.stderr)
            continue
        for item in items:
            actor_id = str(item.get("id") or "")
            if not actor_id:
                continue
            if actor_id in catalog:
                if kw not in catalog[actor_id].matched_queries:
                    catalog[actor_id].matched_queries.append(kw)
            else:
                catalog[actor_id] = build_base_opportunity(item, matched_query=kw)

    all_opps = list(catalog.values())

    # 3. Shortlist candidates for /v2/acts/<id> enrichment
    shortlist_pool = [
        o
        for o in all_opps
        if (not o.is_official)
        and (not o.is_mega_red_ocean)
        and (
            o.users_30d >= args.min_users_30d
            or (o.matched_queries and o.users_30d >= args.min_niche_users_30d)
        )
    ]
    shortlist_pool.sort(key=pre_rank_for_enrichment, reverse=True)
    to_enrich = shortlist_pool[: args.enrich_limit]

    def _fetch_detail(opp: ActorOpportunity) -> tuple[str, dict[str, Any] | None]:
        try:
            return opp.actor_id, http_get_json(f"{ACTOR_API}/{opp.actor_id}", timeout=15.0)
        except Exception as exc:
            print(f"[warn] detail fetch failed for {opp.slug}: {exc}", file=sys.stderr)
            return opp.actor_id, None

    enriched_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(_fetch_detail, o) for o in to_enrich]
        for fut in concurrent.futures.as_completed(futures):
            actor_id, detail = fut.result()
            if detail is not None and actor_id in catalog:
                enrich_from_detail(catalog[actor_id], detail, now)
                enriched_count += 1

    # 4. Score all enriched candidates
    enriched_opps = [score_opportunity(o) for o in to_enrich]

    top_weak = sorted(
        [
            o
            for o in enriched_opps
            if o.weakness_tags and o.users_30d >= args.min_users_30d
        ],
        key=lambda o: (o.opportunity_score, o.users_30d),
        reverse=True,
    )[: args.top]

    top_niche = sorted(
        [
            o
            for o in enriched_opps
            if (
                o.bucket in {"china_apac", "ats_b2b_gov", "regional_vertical", "ai_mcp_utility"}
                or bool(o.matched_queries)
            )
            and o.users_30d >= args.min_niche_users_30d
        ],
        key=lambda o: (o.opportunity_score, o.users_30d),
        reverse=True,
    )[: args.niche_top]

    report_md = generate_markdown_report(
        now=now,
        total_scanned=len(all_opps),
        enriched_count=enriched_count,
        top_weak=top_weak,
        top_niche=top_niche,
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "opportunities.md"
    json_path = out_dir / "opportunities.json"
    csv_path = out_dir / "opportunities.csv"

    md_path.write_text(report_md, encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "generatedAt": now.isoformat(),
                "totalScanned": len(all_opps),
                "enrichedCount": enriched_count,
                "topWeak": [asdict(o) for o in top_weak],
                "topNiche": [asdict(o) for o in top_niche],
                "allEnriched": [asdict(o) for o in enriched_opps],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    write_csv(
        csv_path,
        sorted(enriched_opps, key=lambda o: (o.opportunity_score, o.users_30d), reverse=True),
    )

    print(report_md)
    print(f"\nSaved: {md_path}, {json_path}, {csv_path}", file=sys.stderr)
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only Apify Store opportunity scanner")
    p.add_argument("--pages", type=int, default=10, help="Number of popular store pages to fetch (default: 10)")
    p.add_argument("--page-size", type=int, default=100, help="Items per popular page (default: 100)")
    p.add_argument("--query-limit", type=int, default=25, help="Items per niche search query (default: 25)")
    p.add_argument("--queries", nargs="*", default=None, help="Override default niche search queries")
    p.add_argument("--min-users-30d", type=int, default=40, help="Min 30d users for general weak-incumbent table")
    p.add_argument("--min-niche-users-30d", type=int, default=15, help="Min 30d users for niche query table")
    p.add_argument("--enrich-limit", type=int, default=140, help="Max shortlisted actors to enrich via /v2/acts")
    p.add_argument("--workers", type=int, default=6, help="Concurrent workers for /v2/acts enrichment")
    p.add_argument("--top", type=int, default=20, help="Rows in Top weak-incumbent table")
    p.add_argument("--niche-top", type=int, default=15, help="Rows in Top niche table")
    p.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parent / "output"),
        help="Output directory for markdown/json/csv reports",
    )
    return p


if __name__ == "__main__":
    sys.exit(run_scan(build_arg_parser().parse_args()))
