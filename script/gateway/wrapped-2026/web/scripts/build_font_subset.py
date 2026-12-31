#!/usr/bin/env python3
"""Rebuild hans.woff2 (Noto Sans SC 900) subset covering all wrapped copy & team names."""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent.parent
COPY_FILE = WEB_DIR / "src" / "wrapped" / "copy.ts"
FONTS_DIR = WEB_DIR / "src" / "wrapped" / "fonts"

EXTRA_TEXT = (
    "数字科技部AI网关全部门云平台研发测试大数据架构产品嵌入式运营端边产品"
    "系列豆包混元阶跃美西东京年度回顾总结海报切换视角"
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    "·×–—…≈%，。：/+-$.()!?"
)


def extract_chars() -> str:
    text = COPY_FILE.read_text(encoding="utf-8") + EXTRA_TEXT
    # Keep all CJK, full-width punctuation, symbols, and basic ASCII needed in titles/posters.
    chars = sorted({
        ch
        for ch in text
        if ("\u4e00" <= ch <= "\u9fff")
        or ch in "·×–—…≈%，。：！？（）“”‘’、$+-.:/%"
        or ("0" <= ch <= "9")
        or ("A" <= ch <= "Z")
        or ("a" <= ch <= "z")
    })
    return "".join(chars)


def fetch_subset_woff2(chars: str) -> bytes:
    params = urllib.parse.urlencode({
        "family": "Noto Sans SC:wght@900",
        "text": chars,
    })
    css_url = f"https://fonts.googleapis.com/css2?{params}"
    req = urllib.request.Request(
        css_url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        css = resp.read().decode("utf-8")
    urls = re.findall(r"url\((https://[^)]+)\)\s*format\('woff2'\)", css)
    if not urls:
        urls = re.findall(r"url\((https://[^)]+)\)", css)
    if not urls:
        raise RuntimeError(f"No woff2 URL found in Google Fonts CSS:\n{css[:500]}")
    if len(urls) > 1:
        raise RuntimeError(f"Expected single subset woff2, got {len(urls)} blocks")
    with urllib.request.urlopen(urls[0], timeout=30) as font_resp:
        return font_resp.read()


def main() -> int:
    chars = extract_chars()
    print(f"Extracted {len(chars)} unique characters for Noto Sans SC 900 subset")
    data = fetch_subset_woff2(chars)
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    out_font = FONTS_DIR / "hans.woff2"
    out_font.write_bytes(data)
    (FONTS_DIR / "charset.json").write_text(
        json.dumps({"hans": chars}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {out_font} ({len(data) / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
