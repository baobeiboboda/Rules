#!/usr/bin/env python3
"""Sync Clash & Surge rule-sets with validation, cache fallback, and Cloudflare Pages deploy.

Usage:
    # Full sync + deploy to Cloudflare Pages (used inside Docker)
    python3 rule-sync/sync.py

    # Dry run: only parse sources and print planned target paths
    python3 rule-sync/sync.py --dry-run

    # Sync & validate locally without deploying to Cloudflare
    python3 rule-sync/sync.py --no-deploy

    # Generate rewritten Clash & Surge configs pointing to your Cloudflare domain
    python3 rule-sync/sync.py --rewrite-only --rewrite-base-url https://your-project.pages.dev
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_REPO_ROOT = Path(os.environ.get("REPO_ROOT", SCRIPT_DIR.parent))
DEFAULT_DATA_DIR = Path(os.environ.get("DATA_DIR", SCRIPT_DIR / "data"))

CLASH_SOURCE_REL = Path("Clash/Kenco_Online_Full_Without_Back_Home.substore.yaml")
SURGE_SOURCE_REL = Path("Surge5/Kenco_Surge_SubStore.conf")

OWN_REPO_RULE_RE = re.compile(
    r"^https://raw\.githubusercontent\.com/baobeiboboda/Rules/(?:refs/heads/)?main/Rule/(.+)$"
)
CLASH_PROVIDER_RE = re.compile(
    r"^\s{2}([A-Za-z0-9_.-]+):\s*\{[^}]*\burl:\s*['\"](https?://[^'\"]+)['\"][^}]*\}\s*$"
)
SURGE_RULE_RE = re.compile(
    r"^(RULE-SET|DOMAIN-SET),(https?://[^,\s]+)(.*)$"
)
HASH_SUFFIX_RE = re.compile(r"_[0-9a-f]{12,}$", re.IGNORECASE)

USER_AGENT = "RulesMirrorSync/1.0 (+https://github.com/baobeiboboda/Rules)"
HTML_ERROR_MARKERS = (
    b"<!doctype html",
    b"<html",
    b"<head",
    b"404: not found",
    b"rate limit exceeded",
    b"too many requests",
    b"access denied",
)


@dataclass
class RuleItem:
    client: str  # "clash" or "surge"
    key: str  # provider name or surge rule label
    url: str
    rel_path: str  # relative path inside dist/, e.g. "clash/r011_openai.mrs"


def log(level: str, message: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [{level}] {message}", flush=True)


def parse_clash_rules(clash_file: Path) -> list[RuleItem]:
    items: list[RuleItem] = []
    if not clash_file.exists():
        log("WARN", f"Clash config not found: {clash_file}")
        return items

    in_providers = False
    for raw_line in clash_file.read_text(encoding="utf-8").splitlines():
        if raw_line.startswith("rule-providers:"):
            in_providers = True
            continue
        if in_providers and raw_line and not raw_line.startswith((" ", "#")):
            break
        if not in_providers:
            continue

        m = CLASH_PROVIDER_RE.match(raw_line)
        if not m:
            continue
        name, url = m.group(1), m.group(2)
        ext = Path(urlparse(url).path).suffix.lower() or ".list"
        items.append(
            RuleItem(
                client="clash",
                key=name,
                url=url,
                rel_path=f"clash/{name}{ext}",
            )
        )
    return items


def clean_surge_filename(url: str, used: set[str]) -> str:
    parsed = urlparse(url)
    base = Path(parsed.path).name or "rule.list"
    stem = Path(base).stem
    ext = Path(base).suffix or ".list"

    # Strip volatile hash suffixes like OpenAI_rules_f362ba1006ae0e0c -> OpenAI_rules
    cleaned_stem = HASH_SUFFIX_RE.sub("", stem)
    cleaned_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", cleaned_stem).strip("_") or "rule"

    candidate = f"{cleaned_stem}{ext}"
    if candidate not in used:
        used.add(candidate)
        return candidate

    short_hash = hashlib.sha1(url.encode("utf-8")).hexdigest()[:6]
    candidate = f"{cleaned_stem}_{short_hash}{ext}"
    used.add(candidate)
    return candidate


def parse_surge_rules(surge_file: Path) -> list[RuleItem]:
    items: list[RuleItem] = []
    if not surge_file.exists():
        log("WARN", f"Surge config not found: {surge_file}")
        return items

    used_names: set[str] = set()
    seen_urls: dict[str, str] = {}
    for raw_line in surge_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = SURGE_RULE_RE.match(line)
        if not m:
            continue
        url = m.group(2)
        if url in seen_urls:
            continue
        filename = clean_surge_filename(url, used_names)
        rel_path = f"surge/{filename}"
        seen_urls[url] = rel_path
        items.append(
            RuleItem(
                client="surge",
                key=Path(filename).stem,
                url=url,
                rel_path=rel_path,
            )
        )
    return items


def validate_payload(rel_path: str, data: bytes) -> tuple[bool, str]:
    ext = Path(rel_path).suffix.lower()
    if ext == ".mrs":
        if len(data) < 16:
            return False, f"mrs payload too small ({len(data)} bytes)"
        head = data[:512].lstrip().lower()
        if head.startswith((b"<!doctype", b"<html", b"{", b"404")):
            return False, "mrs payload looks like an error page"
        return True, "ok"

    if len(data) < 8:
        return False, f"text payload too small ({len(data)} bytes)"

    head = data[:512].lstrip().lower()
    for marker in HTML_ERROR_MARKERS:
        if marker in head:
            return False, f"payload contains error marker: {marker.decode('ascii', 'ignore')}"

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False, "text rule is not valid UTF-8"

    non_empty_lines = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not non_empty_lines:
        return False, "text rule contains no active entries"

    return True, "ok"


def fetch_url(
    url: str,
    etag: str | None,
    last_modified: str | None,
    timeout: int,
    retries: int,
) -> tuple[str, bytes | None, dict[str, str]]:
    """Return (status, payload, headers). status in {'ok', 'not_modified', 'error'}."""
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    last_err = "unknown error"
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status == 304:
                    return "not_modified", None, {}
                if status != 200:
                    last_err = f"HTTP {status}"
                else:
                    payload = resp.read()
                    resp_meta = {
                        "etag": resp.headers.get("ETag", ""),
                        "last_modified": resp.headers.get("Last-Modified", ""),
                    }
                    return "ok", payload, resp_meta
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return "not_modified", None, {}
            last_err = f"HTTP {e.code} {e.reason}"
            if e.code in (400, 401, 403, 404):
                # Non-retryable client error (except 429)
                break
        except Exception as e:  # noqa: BLE001
            last_err = str(e)

        if attempt < retries:
            backoff = min(30, (2 ** attempt) + random.uniform(0.5, 2.0))
            log("WARN", f"Retry {attempt}/{retries} for {url} in {backoff:.1f}s ({last_err})")
            time.sleep(backoff)

    return "error", last_err.encode("utf-8", errors="ignore"), {}


def sync_all(
    repo_root: Path,
    data_dir: Path,
    items: list[RuleItem],
    delay_min: float,
    delay_max: float,
    timeout: int,
    retries: int,
    fail_on_missing: bool,
) -> tuple[bool, Path, dict]:
    cache_dir = data_dir / "cache"
    staging_dir = data_dir / "staging"
    dist_dir = data_dir / "dist"
    meta_file = data_dir / "cache_meta.json"

    cache_dir.mkdir(parents=True, exist_ok=True)
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)

    meta: dict[str, dict[str, str]] = {}
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}

    stats = {
        "local": 0,
        "updated": 0,
        "not_modified": 0,
        "fallback_cache": 0,
        "missing": 0,
    }
    manifest_entries: list[dict] = []
    # Deduplicate network downloads when the exact same URL appears in both Clash & Surge
    downloaded_urls: dict[str, tuple[str, bytes | None, dict[str, str]]] = {}

    for idx, item in enumerate(items, start=1):
        cache_path = cache_dir / item.rel_path
        stage_path = staging_dir / item.rel_path
        stage_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.parent.mkdir(parents=True, exist_ok=True)

        # 1. Prefer local Rule/ file for own repository rules
        own_match = OWN_REPO_RULE_RE.match(item.url)
        if own_match:
            local_rule = repo_root / "Rule" / own_match.group(1)
            if local_rule.is_file():
                payload = local_rule.read_bytes()
                valid, reason = validate_payload(item.rel_path, payload)
                if valid:
                    stage_path.write_bytes(payload)
                    cache_path.write_bytes(payload)
                    stats["local"] += 1
                    manifest_entries.append(
                        {
                            "client": item.client,
                            "path": item.rel_path,
                            "source": item.url,
                            "status": "local",
                            "size": len(payload),
                        }
                    )
                    log("INFO", f"[{idx}/{len(items)}] LOCAL   {item.rel_path} ({len(payload)} B)")
                    continue
                log("WARN", f"Local rule invalid ({reason}), falling back to HTTP: {local_rule}")

        # 2. Fetch remotely (with per-run URL deduplication and gentle pacing)
        if item.url in downloaded_urls:
            status, payload, resp_meta = downloaded_urls[item.url]
        else:
            if idx > 1 and delay_max > 0:
                time.sleep(random.uniform(delay_min, delay_max))
            url_meta = meta.get(item.url, {})
            has_cache = cache_path.is_file()
            status, payload, resp_meta = fetch_url(
                item.url,
                etag=url_meta.get("etag") if has_cache else None,
                last_modified=url_meta.get("last_modified") if has_cache else None,
                timeout=timeout,
                retries=retries,
            )
            downloaded_urls[item.url] = (status, payload, resp_meta)

        if status == "not_modified" and cache_path.is_file():
            cached = cache_path.read_bytes()
            valid, _ = validate_payload(item.rel_path, cached)
            if valid:
                stage_path.write_bytes(cached)
                stats["not_modified"] += 1
                manifest_entries.append(
                    {
                        "client": item.client,
                        "path": item.rel_path,
                        "source": item.url,
                        "status": "not_modified",
                        "size": len(cached),
                    }
                )
                log("INFO", f"[{idx}/{len(items)}] 304 OK  {item.rel_path} ({len(cached)} B)")
                continue

        if status == "ok" and payload is not None:
            valid, reason = validate_payload(item.rel_path, payload)
            if valid:
                stage_path.write_bytes(payload)
                cache_path.write_bytes(payload)
                if resp_meta.get("etag") or resp_meta.get("last_modified"):
                    meta[item.url] = resp_meta
                stats["updated"] += 1
                manifest_entries.append(
                    {
                        "client": item.client,
                        "path": item.rel_path,
                        "source": item.url,
                        "status": "updated",
                        "size": len(payload),
                    }
                )
                log("INFO", f"[{idx}/{len(items)}] UPDATED {item.rel_path} ({len(payload)} B)")
                continue
            err_msg = f"validation failed: {reason}"
        else:
            err_msg = (payload or b"fetch failed").decode("utf-8", errors="ignore")

        # 3. Fallback to last known good cache on failure
        if cache_path.is_file():
            cached = cache_path.read_bytes()
            valid, _ = validate_payload(item.rel_path, cached)
            if valid:
                stage_path.write_bytes(cached)
                stats["fallback_cache"] += 1
                manifest_entries.append(
                    {
                        "client": item.client,
                        "path": item.rel_path,
                        "source": item.url,
                        "status": "fallback_cache",
                        "size": len(cached),
                        "error": err_msg,
                    }
                )
                log("WARN", f"[{idx}/{len(items)}] CACHE   {item.rel_path} (upstream failed: {err_msg})")
                continue

        stats["missing"] += 1
        manifest_entries.append(
            {
                "client": item.client,
                "path": item.rel_path,
                "source": item.url,
                "status": "missing",
                "error": err_msg,
            }
        )
        log("ERROR", f"[{idx}/{len(items)}] MISSING {item.rel_path} ({err_msg})")

    meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    summary = {
        "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total": len(items),
        "stats": stats,
        "entries": manifest_entries,
    }

    if stats["missing"] > 0 and fail_on_missing:
        log("ERROR", f"Aborting publish: {stats['missing']} rule(s) missing with no local cache.")
        return False, dist_dir, summary

    # Write manifest & simple status page into staging
    (staging_dir / "manifest.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (staging_dir / "index.html").write_text(render_index_html(summary), encoding="utf-8")
    (staging_dir / "_headers").write_text(
        "/*\n"
        "  Cache-Control: public, max-age=300\n"
        "  X-Robots-Tag: noindex, nofollow\n",
        encoding="utf-8",
    )

    # Atomic swap staging -> dist
    backup_dir = data_dir / "dist_prev"
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    if dist_dir.exists():
        dist_dir.rename(backup_dir)
    staging_dir.rename(dist_dir)
    if backup_dir.exists():
        shutil.rmtree(backup_dir)

    log(
        "INFO",
        f"Sync complete: total={len(items)} local={stats['local']} updated={stats['updated']} "
        f"304={stats['not_modified']} cache_fallback={stats['fallback_cache']} missing={stats['missing']}",
    )
    return True, dist_dir, summary


def render_index_html(summary: dict) -> str:
    st = summary["stats"]
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>Rules Mirror Status</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem;}"
        "code{background:#f3f4f6;padding:2px 6px;border-radius:4px;}</style></head><body>"
        "<h1>Rules Mirror Status</h1>"
        f"<p>Last Sync (UTC): <code>{summary['updated_at_utc']}</code></p>"
        f"<p>Total: <b>{summary['total']}</b> | Local: {st['local']} | Updated: {st['updated']} | "
        f"Unchanged(304): {st['not_modified']} | Cache Fallback: {st['fallback_cache']} | Missing: {st['missing']}</p>"
        "<p><a href='/manifest.json'>View manifest.json</a></p>"
        "</body></html>\n"
    )


def deploy_cf_pages(dist_dir: Path) -> bool:
    api_token = os.environ.get("CF_API_TOKEN", "").strip()
    account_id = os.environ.get("CF_ACCOUNT_ID", "").strip()
    project = os.environ.get("CF_PAGES_PROJECT", "").strip()
    branch = os.environ.get("CF_PAGES_BRANCH", "main").strip() or "main"

    if not (api_token and account_id and project):
        log("ERROR", "Missing CF_API_TOKEN, CF_ACCOUNT_ID, or CF_PAGES_PROJECT; skipping deploy.")
        return False

    env = os.environ.copy()
    env["CLOUDFLARE_API_TOKEN"] = api_token
    env["CLOUDFLARE_ACCOUNT_ID"] = account_id

    wrangler_bin = shutil.which("wrangler")
    if not wrangler_bin:
        log("ERROR", "wrangler CLI not found in PATH.")
        return False

    cmd = [
        wrangler_bin,
        "pages",
        "deploy",
        str(dist_dir),
        "--project-name",
        project,
        "--branch",
        branch,
        "--commit-dirty=true",
    ]
    log("INFO", f"Deploying {dist_dir} to Cloudflare Pages project '{project}' (branch: {branch})...")
    result = subprocess.run(cmd, env=env, check=False)
    if result.returncode != 0:
        log("ERROR", f"wrangler deploy failed with exit code {result.returncode}")
        return False

    log("INFO", "Cloudflare Pages deploy succeeded.")
    return True


def render_rewritten_clash(
    clash_src: Path, clash_items: list[RuleItem], base_url: str
) -> str:
    base = base_url.rstrip("/")
    clash_map = {item.key: item for item in clash_items}
    out_lines: list[str] = []
    in_providers = False
    for line in clash_src.read_text(encoding="utf-8").splitlines():
        # Relax interval from 86400 -> 259200 (3 days) in rule-anchor
        if "interval: 86400" in line and "rule-anchor" not in line and "&" in line:
            line = line.replace("interval: 86400", "interval: 259200")
        if line.startswith("rule-providers:"):
            in_providers = True
            out_lines.append(line)
            continue
        if in_providers and line and not line.startswith((" ", "#")):
            in_providers = False
        if in_providers:
            m = CLASH_PROVIDER_RE.match(line)
            if m and m.group(1) in clash_map:
                item = clash_map[m.group(1)]
                new_url = f"{base}/{item.rel_path}"
                line = line.replace(item.url, new_url, 1)
                if "path:" not in line:
                    cache_rel = f"./rule_providers/{Path(item.rel_path).name}"
                    line = line[:-1] + f", path: '{cache_rel}'}}"
        out_lines.append(line)
    return "\n".join(out_lines) + "\n"


def render_rewritten_surge(
    surge_src: Path, surge_items: list[RuleItem], base_url: str, managed_url: str = ""
) -> str:
    base = base_url.rstrip("/")
    surge_url_map = {item.url: f"{base}/{item.rel_path}" for item in surge_items}
    out_lines: list[str] = []
    if managed_url:
        out_lines.append(f"#!MANAGED-CONFIG {managed_url} interval=86400 strict=false")
        out_lines.append("")
    for line in surge_src.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("#!MANAGED-CONFIG"):
            continue
        m = SURGE_RULE_RE.match(line.strip())
        if m and m.group(2) in surge_url_map:
            line = f"{m.group(1)},{surge_url_map[m.group(2)]}{m.group(3)}"
        out_lines.append(line)
    return "\n".join(out_lines) + "\n"


def rewrite_client_configs(
    repo_root: Path,
    clash_items: list[RuleItem],
    surge_items: list[RuleItem],
    base_url: str,
) -> None:
    clash_src = repo_root / CLASH_SOURCE_REL
    if clash_src.exists():
        clash_dst = clash_src.with_name(clash_src.stem + ".cf.yaml")
        clash_dst.write_text(render_rewritten_clash(clash_src, clash_items, base_url), encoding="utf-8")
        log("INFO", f"Generated Clash CF config: {clash_dst}")

    surge_src = repo_root / SURGE_SOURCE_REL
    if surge_src.exists():
        surge_dst = surge_src.with_name(surge_src.stem + ".cf.conf")
        surge_dst.write_text(render_rewritten_surge(surge_src, surge_items, base_url), encoding="utf-8")
        log("INFO", f"Generated Surge CF config: {surge_dst}")


def publish_hosted_configs(
    repo_root: Path,
    dist_dir: Path,
    clash_items: list[RuleItem],
    surge_items: list[RuleItem],
) -> None:
    """Optionally emit private hosted clash.yaml & surge.conf inside dist/<CONFIG_SECRET_PATH>/."""
    cf_base_url = os.environ.get("CF_BASE_URL", "").strip().rstrip("/")
    secret_path = os.environ.get("CONFIG_SECRET_PATH", "").strip().strip("/")
    if not (cf_base_url and secret_path):
        return

    out_dir = dist_dir / secret_path
    out_dir.mkdir(parents=True, exist_ok=True)

    clash_src = repo_root / CLASH_SOURCE_REL
    if clash_src.exists():
        (out_dir / "clash.yaml").write_text(
            render_rewritten_clash(clash_src, clash_items, cf_base_url), encoding="utf-8"
        )
        log("INFO", "Prepared private hosted Clash config (clash.yaml).")

    surge_src = repo_root / SURGE_SOURCE_REL
    if surge_src.exists():
        managed_url = f"{cf_base_url}/{secret_path}/surge.conf"
        (out_dir / "surge.conf").write_text(
            render_rewritten_surge(surge_src, surge_items, cf_base_url, managed_url=managed_url),
            encoding="utf-8",
        )
        log("INFO", "Prepared private hosted Surge managed config (surge.conf).")


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Clash & Surge rules and deploy to Cloudflare Pages.")
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--dry-run", action="store_true", help="Only parse configs and print planned targets.")
    parser.add_argument("--no-deploy", action="store_true", help="Sync locally without deploying to Cloudflare.")
    parser.add_argument("--rewrite-base-url", default="", help="Generate *.cf.yaml / *.cf.conf using this base URL.")
    parser.add_argument("--rewrite-only", action="store_true", help="Only rewrite client configs, do not download.")
    parser.add_argument("--delay-min", type=float, default=float(os.environ.get("REQUEST_DELAY_MIN", "0.4")))
    parser.add_argument("--delay-max", type=float, default=float(os.environ.get("REQUEST_DELAY_MAX", "1.0")))
    parser.add_argument("--timeout", type=int, default=int(os.environ.get("REQUEST_TIMEOUT", "25")))
    parser.add_argument("--retries", type=int, default=int(os.environ.get("REQUEST_RETRIES", "3")))
    args = parser.parse_args()

    clash_items = parse_clash_rules(args.repo_root / CLASH_SOURCE_REL)
    surge_items = parse_surge_rules(args.repo_root / SURGE_SOURCE_REL)
    all_items = clash_items + surge_items
    log("INFO", f"Discovered {len(clash_items)} Clash rules and {len(surge_items)} Surge rules (total {len(all_items)}).")

    if args.rewrite_base_url:
        rewrite_client_configs(args.repo_root, clash_items, surge_items, args.rewrite_base_url)
        if args.rewrite_only:
            return 0

    if args.dry_run:
        for item in all_items:
            print(f"  [{item.client:5s}] {item.rel_path:45s} <- {item.url}")
        return 0

    if not all_items:
        log("ERROR", "No rules discovered. Check REPO_ROOT mount.")
        return 1

    fail_on_missing = os.environ.get("FAIL_ON_MISSING", "true").lower() not in ("0", "false", "no")
    ok, dist_dir, _ = sync_all(
        repo_root=args.repo_root,
        data_dir=args.data_dir,
        items=all_items,
        delay_min=args.delay_min,
        delay_max=args.delay_max,
        timeout=args.timeout,
        retries=args.retries,
        fail_on_missing=fail_on_missing,
    )
    if not ok:
        return 1

    publish_hosted_configs(args.repo_root, dist_dir, clash_items, surge_items)

    if args.no_deploy:
        log("INFO", "Skipping Cloudflare Pages deploy (--no-deploy).")
        return 0

    return 0 if deploy_cf_pages(dist_dir) else 1


if __name__ == "__main__":
    sys.exit(main())
