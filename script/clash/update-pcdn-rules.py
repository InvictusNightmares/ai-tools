#!/usr/bin/env python3
"""Sync and validate Mihomo PCDN blocklist rule-providers from upstream GitHub sources."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import urllib.request


REPO_ROOT = Path(__file__).resolve().parents[2]
DOMAIN_TARGET = REPO_ROOT / "config/clash/rule-providers/pcdn-domain.txt"
CLASSICAL_TARGET = REPO_ROOT / "config/clash/rule-providers/pcdn-classical.txt"
SR_DOMAIN_TARGET = REPO_ROOT / "config/shadowrocket/rule-providers/pcdn-domain.list"
SR_WILDCARD_TARGET = REPO_ROOT / "config/shadowrocket/rule-providers/pcdn-wildcard.list"

DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")

# Broad root/platform domains that must never be blocked wholesale by a PCDN list.
FORBIDDEN_DOMAINS = frozenset({
    "apple.com",
    "baidu.com",
    "biliapi.net",
    "bilibili.com",
    "bilivideo.cn",
    "bilivideo.com",
    "douyin.com",
    "douyucdn.cn",
    "douyucdn2.cn",
    "github.com",
    "google.com",
    "huya.com",
    "icloud.com",
    "iqiyi.com",
    "jd.com",
    "ksyun.com",
    "kwaicdn.com",
    "live-voip.com",
    "msstatic.com",
    "myqcloud.com",
    "qcloud.com",
    "qq.com",
    "qvb.qcloud.com",
    "scdn.co",
    "smtcdns.net",
    "taobao.com",
    "tencent-cloud.net",
    "tencent.com",
    "vcloud.ks-live.com",
    "video-voip.com",
    "weixin.qq.com",
    "xmcdn.com",
    "xxpkg.com",
    "youku.com",
    "yximgs.com",
})

# High-risk wildcards without a domain anchor must never enter the classical regex list.
FORBIDDEN_REGEX_PATTERNS = (
    re.compile(r"^\^?\(?(\.\*)?stun(\.\*)?\$?$", re.I),
    re.compile(r"^\^?\(?(\.\*)?[pmh]cdn(\.\*)?\$?$", re.I),
)

# Small curated additions not present in the three primary upstream feeds.
CURATED_DOMAINS = (
    "hcdn.video.qq.com",
    "onething.net",
    "p2cdn.com",
    "p2p-v.byteoversea.com",
    "pcdn.video.qq.com",
    "pcdn.xmcdn.com",
    "ppio.cloud",
    "upos-sz-302ppio.bilivideo.com",
    "xycloud.com",
)
CURATED_REGEXES = (
    r"^.*302ppio.*\.bilivideo\.com$",
    r"^.*pcdn.*youku\.com$",
)


@dataclass(frozen=True)
class UpstreamSource:
    key: str
    repo: str
    branch: str
    path: str
    kind: str
    license_id: str


SOURCES: tuple[UpstreamSource, ...] = (
    UpstreamSource(
        key="anti-ad",
        repo="privacy-protection-tools/anti-AD",
        branch="master",
        path="discretion/pcdn.txt",
        kind="domain_lines",
        license_id="MIT",
    ),
    UpstreamSource(
        key="cats-team",
        repo="Cats-Team/AdRules",
        branch="main",
        path="mod/rules/dns-rules.txt",
        kind="cats_pcdn_section",
        license_id="0BSD",
    ),
    UpstreamSource(
        key="womsxd",
        repo="Womsxd/MyAdBlockRules",
        branch="master",
        path="p2pcdnblock.txt",
        kind="adguard",
        license_id="CC0-1.0",
    ),
)


def valid_domain(domain: str) -> bool:
    if not domain or len(domain) > 253 or "." not in domain:
        return False
    labels = domain.split(".")
    if len(labels) < 2:
        return False
    return all(bool(DOMAIN_LABEL_RE.fullmatch(label)) for label in labels)


def check_domain_safe(domain: str, source_key: str) -> str:
    d = domain.strip().lower().rstrip(".")
    if not valid_domain(d):
        raise ValueError(f"{source_key}: invalid domain {domain!r}")
    if d in FORBIDDEN_DOMAINS:
        raise ValueError(f"{source_key}: refusing overly broad domain {d!r}")
    return d


def adguard_wildcard_to_regex(pattern: str, source_key: str) -> str:
    """Convert an AdGuard ||wildcard.domain^ expression to an anchored RE2-safe regex."""
    raw = pattern.strip().lower().rstrip(".")
    if "*" not in raw:
        raise ValueError(f"{source_key}: expected wildcard in {pattern!r}")
    pull_match = re.fullmatch(r"([a-z]{2,4}-p2p)\*pull\*com", raw)
    if pull_match:
        return f"^(?:[^.]+\\.)*{re.escape(pull_match.group(1))}.*pull.*\\.com$"
    if "." not in raw:
        raise ValueError(f"{source_key}: refusing unscoped wildcard {pattern!r}")
    # Ensure the wildcard has a concrete domain suffix (at least two fixed trailing labels).
    parts = raw.split(".")
    if len(parts) < 2 or "*" in parts[-1] or "*" in parts[-2]:
        raise ValueError(f"{source_key}: refusing overly broad wildcard suffix {pattern!r}")
    escaped = ".*".join(re.escape(chunk) for chunk in raw.split("*"))
    return f"^(?:[^.]+\\.)*{escaped}$"


def validate_regex(pattern: str, source_key: str) -> str:
    if not pattern or any(ch in pattern for ch in ("\n", "\r", ",")):
        raise ValueError(f"{source_key}: invalid regex syntax {pattern!r}")
    for forbidden in FORBIDDEN_REGEX_PATTERNS:
        if forbidden.fullmatch(pattern):
            raise ValueError(f"{source_key}: refusing overly broad regex {pattern!r}")
    if "\\." not in pattern:
        raise ValueError(f"{source_key}: regex must anchor to a dotted hostname: {pattern!r}")
    # Verify RE2 compatibility (disallow PCRE lookarounds and backreferences).
    if re.search(r"\(\?[=!<]|\\[1-9]", pattern):
        raise ValueError(f"{source_key}: regex uses non-RE2 construct: {pattern!r}")
    try:
        re.compile(pattern)
    except re.error as err:
        raise ValueError(f"{source_key}: invalid regex {pattern!r}: {err}") from None
    return pattern


def parse_adguard_lines(lines: list[str], source_key: str) -> tuple[list[str], list[str]]:
    domains: list[str] = []
    regexes: list[str] = []
    for lineno, raw_line in enumerate(lines, 1):
        # Strip inline comments only after whitespace (never inside URL/regex tokens).
        line = raw_line.strip()
        if not line or line.startswith(("!", "#")):
            continue
        if line.startswith("@@"):
            continue
        if " !" in line:
            line = line.split(" !", 1)[0].strip()
        if line.startswith("/") and line.endswith("/") and len(line) > 2:
            regexes.append(validate_regex(line[1:-1], f"{source_key}:{lineno}"))
            continue
        if line.startswith("||") and line.endswith("^"):
            body = line[2:-1].strip()
            if body.startswith("*."):
                body = body[2:]
            if "*" in body:
                regexes.append(validate_regex(adguard_wildcard_to_regex(body, f"{source_key}:{lineno}"), f"{source_key}:{lineno}"))
            else:
                domains.append(check_domain_safe(body, f"{source_key}:{lineno}"))
            continue
        raise ValueError(f"{source_key}:{lineno}: unsupported AdGuard rule {raw_line!r}")
    return domains, regexes


def extract_cats_pcdn_section(text: str) -> list[str]:
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*!\s*Pcdn\s+BlockList\b", line, re.I):
            start = i + 1
            break
    if start is None:
        raise ValueError("cats-team: could not locate '! Pcdn BlockList' section header")
    section: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            if section:
                break
            continue
        if stripped.startswith("!"):
            # Allow sub-header comments inside the PCDN block, stop on unrelated sections.
            if "pcdn" in stripped.lower():
                continue
            break
        section.append(stripped)
    if not section:
        raise ValueError("cats-team: PCDN section is empty")
    return section


def parse_source(source: UpstreamSource, content: str) -> tuple[list[str], list[str]]:
    if source.kind == "domain_lines":
        domains: list[str] = []
        for lineno, raw_line in enumerate(content.splitlines(), 1):
            line = raw_line.strip()
            if not line or line.startswith(("#", "!")):
                continue
            domains.append(check_domain_safe(line, f"{source.key}:{lineno}"))
        return domains, []
    if source.kind == "cats_pcdn_section":
        return parse_adguard_lines(extract_cats_pcdn_section(content), source.key)
    if source.kind == "adguard":
        return parse_adguard_lines(content.splitlines(), source.key)
    raise ValueError(f"unsupported source kind: {source.kind}")


def is_covered_by_domain_set(hostname: str, domains: set[str]) -> bool:
    parts = hostname.split(".")
    for i in range(1, len(parts) - 1):
        if ".".join(parts[i:]) in domains:
            return True
    return False


def regex_tail_domain(pattern: str) -> str | None:
    """Extract a concrete dotted suffix from the end of a regex if unambiguous."""
    m = re.search(r"\\\.([a-z0-9-]+(?:\\\.[a-z0-9-]+)+)\$?$", pattern)
    if not m:
        return None
    return m.group(1).replace("\\.", ".")


def consolidate(
    all_domains: list[str],
    all_regexes: list[str],
) -> tuple[list[str], list[str], int]:
    unique_domains = set(all_domains)
    pruned_domains = sorted(
        d for d in unique_domains if not is_covered_by_domain_set(d, unique_domains)
    )
    pruned_domain_set = set(pruned_domains)

    # Deduplicate regexes and drop any regex whose fixed tail is already covered by a domain suffix.
    seen_regexes: set[str] = set()
    kept_regexes: list[str] = []
    for pattern in sorted(set(all_regexes)):
        tail = regex_tail_domain(pattern)
        if tail and (tail in pruned_domain_set or is_covered_by_domain_set(tail, pruned_domain_set)):
            continue
        if pattern not in seen_regexes:
            seen_regexes.add(pattern)
            kept_regexes.append(pattern)

    # Drop exact Cats-Team specific-prefix pull*com patterns already subsumed by Womsxd's generic pull regexes?
    # Keep them distinct since Cats-Team matches additional TLDs/patterns like ts-p2p*pull*com.
    dropped_redundant = (len(all_domains) - len(pruned_domains)) + (len(all_regexes) - len(kept_regexes))
    return pruned_domains, kept_regexes, dropped_redundant


def regex_to_shadowrocket_wildcards(pattern: str) -> list[str]:
    """Translate our validated RE2 PCDN regexes into Shadowrocket DOMAIN-WILDCARD patterns."""
    # Expand explicit small literal alternations like (video|live) before stripping anchors.
    alt = re.search(r"\(([a-z0-9-]+(?:\|[a-z0-9-]+)+)\)", pattern)
    if alt:
        expanded: list[str] = []
        for choice in alt.group(1).split("|"):
            variant = pattern[:alt.start()] + choice + pattern[alt.end():]
            expanded.extend(regex_to_shadowrocket_wildcards(variant))
        return expanded

    s = pattern
    if s.startswith("^"):
        s = s[1:]
    if s.endswith("$"):
        s = s[:-1]
    if s.startswith("(?:[^.]+\\.)*"):
        s = "*" + s[len("(?:[^.]+\\.)*"):]
    elif not s.startswith(("*", "(.+)", ".*")):
        s = "*" + s
    # Replace regex wildcard expressions with Shadowrocket '*' wildcards.
    s = re.sub(r"\(\.\+\)|\.\*|\(\[0-9\\-]+\+\)|\[0-9\\-]+\+", "*", s)
    s = s.replace("\\.", ".").replace("\\-", "-")
    s = re.sub(r"\*+", "*", s).lower()
    if any(ch in s for ch in ("(", ")", "[", "]", "\\", "|", "^", "$", "+")) or "." not in s:
        raise ValueError(f"could not translate regex to Shadowrocket DOMAIN-WILDCARD: {pattern!r} -> {s!r}")
    return [s]


def resolve_commit(repo: str, branch: str) -> str:
    out = subprocess.check_output(
        ["git", "ls-remote", "--exit-code", f"https://github.com/{repo}.git", f"refs/heads/{branch}"],
        text=True,
        timeout=30,
    )
    sha = out.splitlines()[0].split()[0]
    if not SHA40_RE.fullmatch(sha):
        raise RuntimeError(f"could not resolve commit for {repo}@{branch}")
    return sha


def fetch_source(source: UpstreamSource, sha: str) -> str:
    url = f"https://raw.githubusercontent.com/{source.repo}/{sha}/{source.path}"
    req = urllib.request.Request(url, headers={"User-Agent": "ai-tools-pcdn-sync"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        if resp.status != 200:
            raise RuntimeError(f"{source.key}: unexpected HTTP {resp.status}")
        data = resp.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise RuntimeError(f"{source.key}: upstream file exceeds 2 MiB safety limit")
        return data.decode("utf-8")


def render_provider(
    title: str,
    transform_note: str,
    metadata: list[tuple[UpstreamSource, str, str]],
    payload_lines: list[str],
    total_domains: int,
    total_regexes: int,
) -> str:
    header = [
        f"# {title}",
        "# Generated by script/clash/update-pcdn-rules.py; do not edit manually.",
        f"# Transform: {transform_note}",
        f"# Effective rules: {len(payload_lines)} entries ({total_domains} domains + {total_regexes} regexes across PCDN providers).",
        "# Upstream sources:",
    ]
    for src, sha, digest in metadata:
        header.append(
            f"# - {src.repo} ({src.license_id}): https://github.com/{src.repo}/blob/{sha}/{src.path} (sha256={digest})"
        )
    header.append("")
    return "\n".join(header + payload_lines) + "\n"


def parse_commit_overrides(items: list[str]) -> dict[str, str]:
    commits: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"--source-commit expects key=SHA, got {item!r}")
        key, sha = item.split("=", 1)
        if not SHA40_RE.fullmatch(sha):
            raise ValueError(f"invalid 40-char SHA for {key}: {sha!r}")
        commits[key] = sha
    return commits


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify generated providers match upstream without modifying files")
    parser.add_argument("--source-dir", type=Path, help="directory containing offline fixtures named <key>.txt")
    parser.add_argument("--source-commit", action="append", default=[], help="pin upstream commit as <key>=<40-char-sha> (required with --source-dir)")
    parser.add_argument("--domain-target", type=Path, default=DOMAIN_TARGET, help=argparse.SUPPRESS)
    parser.add_argument("--classical-target", type=Path, default=CLASSICAL_TARGET, help=argparse.SUPPRESS)
    parser.add_argument("--sr-domain-target", type=Path, default=SR_DOMAIN_TARGET, help=argparse.SUPPRESS)
    parser.add_argument("--sr-wildcard-target", type=Path, default=SR_WILDCARD_TARGET, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    commit_overrides = parse_commit_overrides(args.source_commit)
    if args.source_dir is not None:
        missing = [s.key for s in SOURCES if s.key not in commit_overrides]
        if missing:
            parser.error(f"--source-dir requires --source-commit for: {', '.join(missing)}")

    all_domains: list[str] = [check_domain_safe(d, "curated") for d in CURATED_DOMAINS]
    all_regexes: list[str] = [validate_regex(r, "curated") for r in CURATED_REGEXES]
    metadata: list[tuple[UpstreamSource, str, str]] = []

    for src in SOURCES:
        if args.source_dir is not None:
            fixture = args.source_dir / f"{src.key}.txt"
            raw = fixture.read_text(encoding="utf-8")
            sha = commit_overrides[src.key]
        else:
            sha = commit_overrides.get(src.key) or resolve_commit(src.repo, src.branch)
            raw = fetch_source(src, sha)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        domains, regexes = parse_source(src, raw)
        if not domains and not regexes:
            raise RuntimeError(f"{src.key}: extracted 0 rules")
        all_domains.extend(domains)
        all_regexes.extend(regexes)
        metadata.append((src, sha, digest))

    domains, regexes, dropped = consolidate(all_domains, all_regexes)
    if len(domains) < 40 or len(domains) > 2000:
        raise RuntimeError(f"unexpected PCDN domain count: {len(domains)}")
    if len(regexes) < 5 or len(regexes) > 200:
        raise RuntimeError(f"unexpected PCDN regex count: {len(regexes)}")

    sr_wildcards: list[str] = []
    for regex in regexes:
        for wc in regex_to_shadowrocket_wildcards(regex):
            if wc not in sr_wildcards:
                sr_wildcards.append(wc)
    sr_wildcards.sort()

    domain_content = render_provider(
        title="PCDN domain blocklist for Mihomo domain rule-provider.",
        transform_note="merged permissive upstream PCDN domain rules as +.domain, pruned redundant subdomains, enforced broad-domain guardrails.",
        metadata=metadata,
        payload_lines=[f"+.{d}" for d in domains],
        total_domains=len(domains),
        total_regexes=len(regexes),
    )
    classical_content = render_provider(
        title="PCDN regex blocklist for Mihomo classical rule-provider.",
        transform_note="extracted non-redundant PCDN wildcard/regex rules as RE2-safe DOMAIN-REGEX entries, pruned entries covered by pcdn-domain.",
        metadata=metadata,
        payload_lines=[f"DOMAIN-REGEX,{r}" for r in regexes],
        total_domains=len(domains),
        total_regexes=len(regexes),
    )
    sr_domain_content = render_provider(
        title="PCDN domain blocklist for Shadowrocket DOMAIN-SET.",
        transform_note="merged permissive upstream PCDN domain rules as .domain entries for Shadowrocket O(1) DOMAIN-SET.",
        metadata=metadata,
        payload_lines=[f".{d}" for d in domains],
        total_domains=len(domains),
        total_regexes=len(sr_wildcards),
    )
    sr_wildcard_content = render_provider(
        title="PCDN wildcard blocklist for Shadowrocket RULE-SET.",
        transform_note="translated non-redundant PCDN dynamic patterns into native Shadowrocket DOMAIN-WILDCARD rules.",
        metadata=metadata,
        payload_lines=[f"DOMAIN-WILDCARD,{w}" for w in sr_wildcards],
        total_domains=len(domains),
        total_regexes=len(sr_wildcards),
    )

    targets = [
        (args.domain_target, domain_content),
        (args.classical_target, classical_content),
        (args.sr_domain_target, sr_domain_content),
        (args.sr_wildcard_target, sr_wildcard_content),
    ]
    if all(path.exists() and path.read_text(encoding="utf-8") == content for path, content in targets):
        print(f"PCDN providers are current: {len(domains)} domains + {len(regexes)} regexes / {len(sr_wildcards)} wildcards ({dropped} redundant/duplicate entries pruned)")
        return 0

    if args.check:
        print(
            f"PCDN providers are stale: expected {len(domains)} domains + {len(regexes)} regexes / {len(sr_wildcards)} wildcards",
            file=sys.stderr,
        )
        return 1

    for path, content in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    print(f"Updated PCDN providers: {len(domains)} domains + {len(regexes)} regexes / {len(sr_wildcards)} wildcards ({dropped} redundant/duplicate entries pruned)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
