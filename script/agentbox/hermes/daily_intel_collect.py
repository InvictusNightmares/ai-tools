#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hermes 每日晨报确定性一手源预采集脚本（零 Firecrawl 额度消耗）。

并行拉取：
  1. 隔夜美股指数、波动率、美债收益率、汇率、大宗商品、加密与科技权重股精确收盘快照（CNBC）
  2. AI 前沿与开源趋势：Bloomberg Technology、Hugging Face Daily Papers、arXiv cs.AI/cs.CL、
     GitHub Trending Daily、Hacker News、OpenAI & DeepMind 官方博客
  3. 世界热点与实时趋势：Reuters/AP 24h 快讯、Bloomberg Politics、WSJ World、Financial Times、
     Google Trends (US)、BBC World、The Guardian World、Al Jazeera、NPR World、CNBC World
  4. 美股、宏观与量化投资：ForexFactory 高影响宏观日历、Nasdaq 美股财报日历（昨日盘后+今日重点）、
     Bloomberg Markets/Economics、WSJ Markets、CNBC Finance/Economy、MarketWatch、
     Federal Reserve 官方公告、Finviz、Quantocracy、arXiv q-fin、Alpha Architect

标准输出直接由 Hermes cron `--script` 注入 Agent 上下文，供 Agent 结合 Firecrawl MCP
完成动态源补齐、突发检索、原文核验与跨日去重。
"""

import html
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

TZ_CST = timezone(timedelta(hours=8))
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HTTP_TIMEOUT = 12
MAX_TOTAL_CHARS = 50000

CNBC_SYMBOLS = (
    ".SPX|.IXIC|.DJI|.SOX|.RUT|.VIX|"
    "US2Y|US10Y|.DXY|@GC.1|@CL.1|BTC.CM=|"
    "NVDA|MSFT|AAPL|GOOGL|AMZN|META|TSLA"
)
CNBC_URL = (
    "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
    f"?symbols={CNBC_SYMBOLS}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json"
)


def fetch_bytes(url, timeout=HTTP_TIMEOUT):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/xml, text/xml, text/html, */*",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(1_500_000)


def clean_text(raw, limit=180):
    text = html.unescape(str(raw or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def parse_dt(raw):
    if not raw:
        return None
    s = str(raw).strip()
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TZ_CST)
    except Exception:
        pass
    for fmt in (
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(TZ_CST)
        except ValueError:
            continue
    return None


def fmt_age(dt, now_cst):
    if dt is None:
        return "时间未知"
    delta = now_cst - dt
    hours = delta.total_seconds() / 3600.0
    stamp = dt.strftime("%m-%d %H:%M")
    if hours < 0:
        return f"{stamp} CST"
    if hours < 1:
        mins = max(1, int(delta.total_seconds() // 60))
        return f"{stamp} CST / {mins}m前"
    if hours < 48:
        return f"{stamp} CST / {hours:.0f}h前"
    days = int(hours // 24)
    return f"{stamp} CST / {days}d前"


def fetch_cnbc_markets():
    raw = fetch_bytes(CNBC_URL)
    data = json.loads(raw.decode("utf-8", "replace"))
    quotes = data.get("FormattedQuoteResult", {}).get("FormattedQuote", [])
    if isinstance(quotes, dict):
        quotes = [quotes]
    by_sym = {str(q.get("symbol") or ""): q for q in quotes if isinstance(q, dict)}

    groups = [
        ("核心股指与波动率", [
            (".SPX", "标普500"),
            (".IXIC", "纳斯达克"),
            (".DJI", "道琼斯"),
            (".SOX", "费城半导体SOX"),
            (".RUT", "罗素2000"),
            (".VIX", "VIX恐慌指数"),
        ]),
        ("利率、汇率与大宗/加密", [
            ("US10Y", "美债10Y"),
            ("US2Y", "美债2Y"),
            (".DXY", "美元指数DXY"),
            ("@GC.1", "COMEX黄金"),
            ("@CL.1", "WTI原油"),
            ("BTC.CM=", "比特币BTC"),
        ]),
        ("科技与AI权重股", [
            ("NVDA", "NVDA"),
            ("MSFT", "MSFT"),
            ("AAPL", "AAPL"),
            ("GOOGL", "GOOGL"),
            ("AMZN", "AMZN"),
            ("META", "META"),
            ("TSLA", "TSLA"),
        ]),
    ]

    lines = []
    for title, items in groups:
        lines.append(f"**{title}**")
        for sym, label in items:
            q = by_sym.get(sym)
            if not q:
                lines.append(f"- {label} ({sym}): 暂缺")
                continue
            last = str(q.get("last") or "?").strip()
            chg = str(q.get("change") or "").strip()
            chg_pct = str(q.get("change_pct") or "").strip()
            t_raw = str(q.get("last_time") or "").strip()
            t_dt = parse_dt(t_raw)
            t_str = t_dt.strftime("%m-%d %H:%M CST") if t_dt else t_raw[:19]
            if sym in ("US10Y", "US2Y"):
                bps_str = chg
                try:
                    bps = float(chg.replace("+", "")) * 100.0
                    bps_str = f"{bps:+.1f} bps"
                except ValueError:
                    pass
                lines.append(f"- {label}: {last} ({bps_str}) [更新: {t_str}]")
            else:
                lines.append(f"- {label}: {last} ({chg_pct}, {chg}) [更新: {t_str}]")
    return "\n".join(lines)


def _local_tag(tag):
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _child_text(elem, *names):
    want = {n.lower() for n in names}
    for child in elem:
        if _local_tag(child.tag) in want:
            text = (child.text or "").strip()
            if text:
                return text
    return ""


def _child_link(elem):
    for child in elem:
        tag = _local_tag(child.tag)
        if tag == "link":
            href = (child.attrib.get("href") or "").strip()
            if href:
                return href
            text = (child.text or "").strip()
            if text:
                return text
    return ""


def fetch_rss_feed(url, now_cst, *, limit=6, max_age_hours=36, include_summary=True):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    entries = []
    max_scan = max(20, limit * 4)
    parser = ET.XMLPullParser(["end"])
    read_bytes = 0
    max_bytes = 6_000_000
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        while read_bytes < max_bytes and len(entries) < max_scan:
            chunk = resp.read(65536)
            if not chunk:
                break
            read_bytes += len(chunk)
            parser.feed(chunk)
            for _event, elem in parser.read_events():
                tag = _local_tag(elem.tag)
                if tag in ("item", "entry"):
                    title = clean_text(_child_text(elem, "title"), 150)
                    link = _child_link(elem)
                    pub_raw = _child_text(elem, "pubdate", "published", "updated", "date")
                    dt = parse_dt(pub_raw)
                    summary = ""
                    if include_summary:
                        summary = clean_text(_child_text(elem, "description", "summary", "content"), 140)
                    if title and link:
                        entries.append((dt, title, link, summary))
                    elem.clear()
                    if len(entries) >= max_scan:
                        break

    # 优先过滤时效内条目；若周更源无时效内条目，保留最新 2 条并明示真实时间
    fresh = []
    stale = []
    for item in entries:
        dt = item[0]
        if dt is None or (now_cst - dt).total_seconds() <= max_age_hours * 3600:
            fresh.append(item)
        else:
            stale.append(item)

    chosen = fresh[:limit] if fresh else stale[: min(2, limit)]
    out = []
    for dt, title, link, summary in chosen:
        age = fmt_age(dt, now_cst)
        line = f"- [{age}] {title} | {link}"
        if summary and summary.lower() != title.lower():
            line += f"\n  摘要: {summary}"
        out.append(line)
    if not out:
        return "- （当前无条目）"
    return "\n".join(out)


def fetch_hf_daily_papers(now_cst, limit=8):
    raw = fetch_bytes("https://huggingface.co/api/daily_papers")
    items = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(items, list):
        return "- （返回格式异常）"
    ranked = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        paper = entry.get("paper") if isinstance(entry.get("paper"), dict) else {}
        pid = str(paper.get("id") or "").strip()
        title = clean_text(entry.get("title") or paper.get("title"), 150)
        upvotes = int(paper.get("upvotes") or 0)
        pub_dt = parse_dt(entry.get("publishedAt") or paper.get("publishedAt"))
        summary = clean_text(paper.get("ai_summary") or entry.get("summary") or paper.get("summary"), 160)
        if pid and title:
            ranked.append((upvotes, pub_dt, pid, title, summary))
    ranked.sort(key=lambda x: x[0], reverse=True)
    lines = []
    for upvotes, pub_dt, pid, title, summary in ranked[:limit]:
        url = f"https://huggingface.co/papers/{pid}"
        age = fmt_age(pub_dt, now_cst)
        line = f"- [▲{upvotes} | {age}] {title} | {url}"
        if summary:
            line += f"\n  要点: {summary}"
        lines.append(line)
    return "\n".join(lines) if lines else "- （暂无当日论文）"


def fetch_github_trending(limit=10):
    raw = fetch_bytes("https://github.com/trending?since=daily").decode("utf-8", "replace")
    articles = re.findall(r"<article class=\"Box-row\">(.*?)</article>", raw, flags=re.S)
    lines = []
    for block in articles[:limit]:
        m_repo = re.search(r'<h2[^>]*>.*?href="/([^"]+)"', block, flags=re.S)
        if not m_repo:
            continue
        repo = m_repo.group(1).strip()
        m_desc = re.search(r'<p class="col-9[^"]*">(.*?)</p>', block, flags=re.S)
        desc = clean_text(m_desc.group(1), 140) if m_desc else ""
        m_lang = re.search(r'itemprop="programmingLanguage">(.*?)</span>', block, flags=re.S)
        lang = clean_text(m_lang.group(1), 30) if m_lang else "-"
        m_today = re.search(r"([0-9,]+)\s+stars\s+today", block, flags=re.I)
        today_stars = m_today.group(1) if m_today else "?"
        url = f"https://github.com/{repo}"
        line = f"- {repo} ({lang}, +{today_stars} stars today) | {url}"
        if desc:
            line += f"\n  简介: {desc}"
        lines.append(line)
    return "\n".join(lines) if lines else "- （未解析到条目）"


def _parse_traffic_num(raw):
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    return int(digits) if digits else 0


SPORTS_NOISE_DOMAINS = (
    "espn.com", "nhl.com", "nba.com", "nfl.com", "mlb.com",
    "247sports.com", "bvmsports.com", "sports.yahoo.com",
    "nbcsports", "bleacherreport.com", "cbssports.com", "basketballnetwork.net",
)


def fetch_google_trends_rss(now_cst, geo="US", limit=10):
    url = f"https://trends.google.com/trending/rss?geo={geo}"
    raw = fetch_bytes(url)
    root = ET.fromstring(raw)
    ns = {"ht": "https://trends.google.com/trending/rss"}
    primary = []
    fallback = []
    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title"), 80)
        traffic = clean_text(item.findtext("ht:approx_traffic", namespaces=ns), 20)
        dt = parse_dt(item.findtext("pubDate"))
        news_item = item.find("ht:news_item", namespaces=ns)
        news_title = clean_text(news_item.findtext("ht:news_item_title", namespaces=ns), 120) if news_item is not None else ""
        news_url = (news_item.findtext("ht:news_item_url", namespaces=ns) or "").strip() if news_item is not None else ""
        news_src = clean_text(news_item.findtext("ht:news_item_source", namespaces=ns), 30) if news_item is not None else ""
        if not title:
            continue
        row = (_parse_traffic_num(traffic), dt, traffic, title, news_title, news_src, news_url)
        if any(dom in news_url.lower() for dom in SPORTS_NOISE_DOMAINS):
            fallback.append(row)
        else:
            primary.append(row)
    primary.sort(key=lambda x: x[0], reverse=True)
    fallback.sort(key=lambda x: x[0], reverse=True)
    chosen = (primary + fallback)[:limit]
    lines = []
    for _num, dt, traffic, title, news_title, news_src, news_url in chosen:
        age = fmt_age(dt, now_cst)
        line = f"- [{traffic} | {age}] {title}"
        if news_title:
            line += f" — {news_title} ({news_src})"
        if news_url:
            line += f" | {news_url}"
        lines.append(line)
    return "\n".join(lines) if lines else "- （无热搜条目）"


def fetch_finviz_news(limit=10):
    raw = fetch_bytes("https://finviz.com/news.ashx").decode("utf-8", "replace")
    rows = re.findall(
        r'<a[^>]+href="(https?://[^"]+)"[^>]*class="[^"]*nn-tab-link[^"]*"[^>]*>(.*?)</a>',
        raw,
        flags=re.S,
    )
    lines = []
    seen = set()
    for url, title_raw in rows:
        title = clean_text(title_raw, 140)
        if not title or url in seen:
            continue
        seen.add(url)
        lines.append(f"- {title} | {url}")
        if len(lines) >= limit:
            break
    return "\n".join(lines) if lines else "- （未解析到 Finviz 条目）"


def fetch_macro_calendar(now_cst, limit=12):
    """拉取 ForexFactory 本周宏观经济日历，筛出未来 36 小时内高影响事件与美国中影响事件。"""
    raw = fetch_bytes("https://nfs.faireconomy.media/ff_calendar_thisweek.json")
    events = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(events, list):
        return "- （宏观日历格式异常）"
    start_win = now_cst - timedelta(hours=6)
    end_win = now_cst + timedelta(hours=36)
    picked = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        impact = str(ev.get("impact") or "").strip()
        country = str(ev.get("country") or "").strip().upper()
        if impact != "High" and not (country == "USD" and impact == "Medium"):
            continue
        dt = parse_dt(ev.get("date"))
        if dt is None or not (start_win <= dt <= end_win):
            continue
        title = clean_text(ev.get("title"), 100)
        fc = clean_text(ev.get("forecast"), 24)
        prev = clean_text(ev.get("previous"), 24)
        picked.append((dt, country, impact, title, fc, prev))
    picked.sort(key=lambda x: x[0])
    lines = []
    for dt, country, impact, title, fc, prev in picked[:limit]:
        tag = "高影响" if impact == "High" else "中影响"
        extra = []
        if fc:
            extra.append(f"预期 {fc}")
        if prev:
            extra.append(f"前值 {prev}")
        suffix = f"（{' / '.join(extra)}）" if extra else ""
        lines.append(f"- [{dt.strftime('%m-%d %H:%M CST')} | {country} {tag}] {title}{suffix}")
    return "\n".join(lines) if lines else "- （未来 36 小时无高影响宏观数据）"


def _parse_market_cap(raw):
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    return int(digits) if digits else 0


def _fetch_nasdaq_day(date_str):
    url = f"https://api.nasdaq.com/api/calendar/earnings?date={date_str}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.nasdaq.com",
            "Referer": "https://www.nasdaq.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        data = json.loads(resp.read(800_000).decode("utf-8", "replace"))
    rows = ((data.get("data") or {}).get("rows") or [])
    return [r for r in rows if isinstance(r, dict)]


def fetch_earnings_calendar(now_cst, per_day_limit=6):
    """拉取美东昨日（重点盘后已发）与美东今日（即将发布）按市值排序的重点美股财报。"""
    et_tz = timezone(timedelta(hours=-5))
    now_et = now_cst.astimezone(et_tz)
    # 北京时间 08:00 对应美东前一日 19:00（冬令时）/ 20:00（夏令时）：昨日盘后刚发，次日为即将开盘的交易日
    us_prev = now_et.date() if now_et.hour >= 16 else (now_et.date() - timedelta(days=1))
    us_next = us_prev + timedelta(days=1)

    lines = []
    for label, day_obj in [("刚结束交易日重点财报（含盘后）", us_prev), ("下一交易日重点财报预告", us_next)]:
        d_str = day_obj.strftime("%Y-%m-%d")
        try:
            rows = _fetch_nasdaq_day(d_str)
        except Exception as exc:  # noqa: BLE001
            lines.append(f"**{label} ({d_str})**: [暂不可达: {type(exc).__name__}]")
            continue
        rows.sort(key=lambda r: _parse_market_cap(r.get("marketCap")), reverse=True)
        lines.append(f"**{label}（美东 {d_str}）**")
        if not rows:
            lines.append("- （无重点财报或休市）")
            continue
        for r in rows[:per_day_limit]:
            sym = clean_text(r.get("symbol"), 12)
            name = clean_text(r.get("name"), 45)
            mcap = clean_text(r.get("marketCap"), 20)
            timing = str(r.get("time") or "").replace("time-", "")
            eps = clean_text(r.get("epsForecast"), 16)
            bits = [b for b in [timing if timing and timing != "not-supplied" else "", f"EPS预期 {eps}" if eps else "", f"市值 {mcap}" if mcap else ""] if b]
            lines.append(f"- {sym}（{name}）" + (f"：{'｜'.join(bits)}" if bits else ""))
    return "\n".join(lines)


def main():
    now_cst = datetime.now(TZ_CST)
    cutoff_cst = now_cst - timedelta(hours=24)

    tasks = [
        ("MARKET:CNBC", "隔夜美股与跨资产行情（CNBC 实时）", lambda: fetch_cnbc_markets()),
        # AI 前沿与开源趋势（news.smol.ai / The Batch / alphaXiv / LMArena / Artificial Analysis / Anthropic 由 Agent 经 Firecrawl 补齐）
        ("AI:bbg_tech", "Bloomberg Technology", lambda: fetch_rss_feed("https://feeds.bloomberg.com/technology/news.rss", now_cst, limit=5, max_age_hours=24)),
        ("AI:hf_papers", "Hugging Face Daily Papers（按点赞排序）", lambda: fetch_hf_daily_papers(now_cst, limit=6)),
        ("AI:github", "GitHub Trending Daily", lambda: fetch_github_trending(limit=10)),
        ("AI:hn", "Hacker News Frontpage", lambda: fetch_rss_feed("https://hnrss.org/frontpage", now_cst, limit=8, max_age_hours=30, include_summary=False)),
        ("AI:arxiv_ai", "arXiv cs.AI 最新论文", lambda: fetch_rss_feed("https://rss.arxiv.org/rss/cs.AI", now_cst, limit=5, max_age_hours=48, include_summary=False)),
        ("AI:arxiv_cl", "arXiv cs.CL 最新论文", lambda: fetch_rss_feed("https://rss.arxiv.org/rss/cs.CL", now_cst, limit=5, max_age_hours=48, include_summary=False)),
        ("AI:openai", "OpenAI 官方博客", lambda: fetch_rss_feed("https://openai.com/news/rss.xml", now_cst, limit=3, max_age_hours=96, include_summary=False)),
        ("AI:deepmind", "Google DeepMind 官方博客", lambda: fetch_rss_feed("https://deepmind.google/blog/rss.xml", now_cst, limit=3, max_age_hours=96, include_summary=False)),
        # 世界热点与全球趋势
        ("WORLD:reuters", "Reuters 24h 快讯（via Google News）", lambda: fetch_rss_feed("https://news.google.com/rss/search?q=site:reuters.com+when:1d&hl=en-US&gl=US&ceid=US:en", now_cst, limit=6, max_age_hours=24, include_summary=False)),
        ("WORLD:ap", "AP News 24h 快讯（via Google News）", lambda: fetch_rss_feed("https://news.google.com/rss/search?q=site:apnews.com+when:1d&hl=en-US&gl=US&ceid=US:en", now_cst, limit=6, max_age_hours=24, include_summary=False)),
        ("WORLD:bbg_pol", "Bloomberg Politics", lambda: fetch_rss_feed("https://feeds.bloomberg.com/politics/news.rss", now_cst, limit=5, max_age_hours=24)),
        ("WORLD:wsj_world", "WSJ World News", lambda: fetch_rss_feed("https://feeds.content.dowjones.io/public/rss/RSSWorldNews", now_cst, limit=5, max_age_hours=24, include_summary=False)),
        ("WORLD:ft", "Financial Times Home", lambda: fetch_rss_feed("https://www.ft.com/rss/home", now_cst, limit=5, max_age_hours=24, include_summary=False)),
        ("WORLD:gtrends", "Google Trends 实时热搜（US，已预滤纯体育）", lambda: fetch_google_trends_rss(now_cst, geo="US", limit=8)),
        ("WORLD:bbc", "BBC World News", lambda: fetch_rss_feed("https://feeds.bbci.co.uk/news/world/rss.xml", now_cst, limit=6, max_age_hours=24, include_summary=False)),
        ("WORLD:guardian", "The Guardian World", lambda: fetch_rss_feed("https://www.theguardian.com/world/rss", now_cst, limit=6, max_age_hours=24, include_summary=False)),
        ("WORLD:aljazeera", "Al Jazeera World", lambda: fetch_rss_feed("https://www.aljazeera.com/xml/rss/all.xml", now_cst, limit=5, max_age_hours=24, include_summary=False)),
        ("WORLD:npr", "NPR World", lambda: fetch_rss_feed("https://feeds.npr.org/1004/rss.xml", now_cst, limit=4, max_age_hours=24, include_summary=False)),
        ("WORLD:cnbc", "CNBC World", lambda: fetch_rss_feed("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100727362", now_cst, limit=4, max_age_hours=24, include_summary=False)),
        # 美股、宏观与量化投资
        ("FIN:macro_cal", "未来 36 小时高影响宏观日历（ForexFactory）", lambda: fetch_macro_calendar(now_cst, limit=12)),
        ("FIN:earn_cal", "美股重点财报日历（Nasdaq 官方）", lambda: fetch_earnings_calendar(now_cst, per_day_limit=6)),
        ("FIN:bbg_mkt", "Bloomberg Markets", lambda: fetch_rss_feed("https://feeds.bloomberg.com/markets/news.rss", now_cst, limit=6, max_age_hours=24)),
        ("FIN:bbg_econ", "Bloomberg Economics", lambda: fetch_rss_feed("https://feeds.bloomberg.com/economics/news.rss", now_cst, limit=5, max_age_hours=24)),
        ("FIN:wsj_mkt", "WSJ Markets", lambda: fetch_rss_feed("https://feeds.content.dowjones.io/public/rss/RSSMarketsMain", now_cst, limit=5, max_age_hours=24, include_summary=False)),
        ("FIN:cnbc_fin", "CNBC Finance", lambda: fetch_rss_feed("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664", now_cst, limit=6, max_age_hours=24, include_summary=False)),
        ("FIN:cnbc_econ", "CNBC Economy & Macro", lambda: fetch_rss_feed("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258", now_cst, limit=5, max_age_hours=24, include_summary=False)),
        ("FIN:mw", "MarketWatch Top Stories", lambda: fetch_rss_feed("https://feeds.content.dowjones.io/public/rss/mw_topstories", now_cst, limit=5, max_age_hours=24, include_summary=False)),
        ("FIN:fed", "Federal Reserve 官方公告", lambda: fetch_rss_feed("https://www.federalreserve.gov/feeds/press_all.xml", now_cst, limit=4, max_age_hours=120, include_summary=False)),
        ("FIN:finviz", "Finviz 实时美股与主流媒体聚合（WSJ/Reuters/Bloomberg等）", lambda: fetch_finviz_news(limit=8)),
        ("QUANT:quantocracy", "Quantocracy 每日量化精选", lambda: fetch_rss_feed("https://quantocracy.com/feed/", now_cst, limit=6, max_age_hours=72, include_summary=False)),
        ("QUANT:arxiv_qfin", "arXiv q-fin 量化金融最新论文", lambda: fetch_rss_feed("https://rss.arxiv.org/rss/q-fin", now_cst, limit=6, max_age_hours=48, include_summary=False)),
        ("QUANT:alpha", "Alpha Architect 因子与量化研究", lambda: fetch_rss_feed("https://alphaarchitect.com/feed/", now_cst, limit=3, max_age_hours=168, include_summary=False)),
    ]

    results = {}
    ok_count = 0
    failed = []

    def run_one(item):
        key, label, fn = item
        try:
            return key, label, True, fn()
        except Exception as exc:  # noqa: BLE001
            return key, label, False, f"- [暂不可达: {type(exc).__name__}: {str(exc)[:80]}]"

    with ThreadPoolExecutor(max_workers=12) as pool:
        for key, label, ok, body in pool.map(run_one, tasks):
            results[key] = (label, ok, body)
            if ok:
                ok_count += 1
            else:
                failed.append(label)

    sections = [
        (
            "零、隔夜行情快照（精确收盘数据）",
            ["MARKET:CNBC"],
        ),
        (
            "一、AI 前沿与开源趋势（一手源站 + 实时趋势）",
            ["AI:bbg_tech", "AI:hf_papers", "AI:github", "AI:hn", "AI:arxiv_ai", "AI:arxiv_cl", "AI:openai", "AI:deepmind"],
        ),
        (
            "二、世界热点与全球热搜",
            ["WORLD:reuters", "WORLD:ap", "WORLD:bbg_pol", "WORLD:wsj_world", "WORLD:ft", "WORLD:gtrends", "WORLD:bbc", "WORLD:guardian", "WORLD:aljazeera", "WORLD:npr", "WORLD:cnbc"],
        ),
        (
            "三、美股、宏观与量化投资",
            ["FIN:macro_cal", "FIN:earn_cal", "FIN:bbg_mkt", "FIN:bbg_econ", "FIN:wsj_mkt", "FIN:cnbc_fin", "FIN:cnbc_econ", "FIN:mw", "FIN:fed", "FIN:finviz", "QUANT:quantocracy", "QUANT:arxiv_qfin", "QUANT:alpha"],
        ),
    ]

    buf = [
        f"# 晨报一手源预采集快照",
        f"- 采集时间（北京时间）：{now_cst.strftime('%Y-%m-%d %H:%M CST')}（周{'一二三四五六日'[now_cst.weekday()]}）",
        f"- 24小时严格时效窗口：{cutoff_cst.strftime('%Y-%m-%d %H:%M CST')} 至 {now_cst.strftime('%Y-%m-%d %H:%M CST')}",
        f"- 预采集状态：{ok_count}/{len(tasks)} 源成功" + (f"；失败源：{', '.join(failed)}" if failed else ""),
        "",
    ]

    for sec_title, keys in sections:
        buf.append(f"## {sec_title}")
        for key in keys:
            label, _ok, body = results[key]
            buf.append(f"### {label}")
            buf.append(body)
            buf.append("")

    output = "\n".join(buf).strip()
    if len(output) > MAX_TOTAL_CHARS:
        output = output[:MAX_TOTAL_CHARS] + "\n\n[注：预采集输出已按上限截断]"
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
