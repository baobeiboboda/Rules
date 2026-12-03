#!/usr/bin/env python3
"""Generate a Sub-Store Mihomo override from a subconverter INI file.

The generated YAML deliberately omits ``proxies``. In Sub-Store, create a
Mihomo configuration whose source is a subscription/collection, then apply
the generated file as an override. Sub-Store supplies the proxies.
"""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
DEFAULT_INI = ROOT / "Kenco_Online_Full_Without_Back_Home.ini"
DEFAULT_BASE = ROOT / "clash_rule_base.yaml"
DEFAULT_OUTPUT = ROOT / "Kenco_Online_Full_Without_Back_Home.substore.yaml"


def yaml_string(value: str) -> str:
    """Return a YAML-safe, single-quoted scalar."""
    return "'" + value.replace("'", "''") + "'"


def provider_format(source: str) -> tuple[str, str, str]:
    """Return URL, Mihomo behavior and format for a subconverter ruleset."""
    behavior = "classical"
    explicit_behavior = False
    for prefix, candidate in (
        ("clash-classic:", "classical"),
        ("clash-domain:", "domain"),
        ("clash-ipcidr:", "ipcidr"),
    ):
        if source.startswith(prefix):
            source = source[len(prefix) :]
            behavior = candidate
            explicit_behavior = True
            break

    # GitHub's /blob/ URL serves an HTML page. Rule providers need the raw
    # file, so normalize accidental web-page links during conversion.
    github_blob = re.fullmatch(
        r"https://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.*)", source
    )
    if github_blob:
        owner, repo, ref, path = github_blob.groups()
        source = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"

    parsed_path = urlparse(source).path
    path_lower = parsed_path.lower()
    suffix = Path(parsed_path).suffix.lower()
    if suffix == ".mrs":
        file_format = "mrs"
    elif suffix in {".yaml", ".yml"}:
        file_format = "yaml"
    else:
        file_format = "text"

    if not explicit_behavior and file_format == "mrs":
        if "ipcidr" in path_lower or "/geoip/" in path_lower:
            behavior = "ipcidr"
        elif "domain" in path_lower or "/geosite/" in path_lower:
            behavior = "domain"
        else:
            raise ValueError(
                f"Cannot infer Mihomo behavior (domain/ipcidr) for .mrs ruleset: {source}"
            )

    if file_format == "mrs" and behavior == "classical":
        raise ValueError(f"Mihomo .mrs does not support classical behavior: {source}")

    return source, behavior, file_format


def provider_name(index: int, url: str, used: Counter[str]) -> str:
    stem = Path(urlparse(url).path).stem.lower()
    stem = re.sub(r"[^a-z0-9]+", "_", stem).strip("_") or "rules"
    stem = stem[:32]
    used[stem] += 1
    suffix = f"_{used[stem]}" if used[stem] > 1 else ""
    return f"r{index:03d}_{stem}{suffix}"


def parse_rules(lines: list[str]) -> tuple[list[dict[str, str]], list[str]]:
    providers: list[dict[str, str]] = []
    rules: list[str] = []
    seen_inline_rules: set[str] = set()
    used: Counter[str] = Counter()

    for line in lines:
        if not line.startswith("ruleset="):
            continue
        policy, source = line[len("ruleset=") :].split(",", 1)
        if source == "[]FINAL":
            rule = f"MATCH,{policy}"
            if rule not in seen_inline_rules:
                rules.append(rule)
                seen_inline_rules.add(rule)
            continue
        if source.startswith("[]"):
            inline = source[2:]
            if inline.endswith(",no-resolve"):
                rule = f"{inline[:-len(',no-resolve')]},{policy},no-resolve"
            else:
                rule = f"{inline},{policy}"
            if rule not in seen_inline_rules:
                rules.append(rule)
                seen_inline_rules.add(rule)
            continue

        url, behavior, file_format = provider_format(source)
        name = provider_name(len(providers) + 1, url, used)
        providers.append(
            {
                "name": name,
                "policy": policy,
                "url": url,
                "behavior": behavior,
                "format": file_format,
            }
        )
        if behavior == "ipcidr":
            rules.append(f"RULE-SET,{name},{policy},no-resolve")
        else:
            rules.append(f"RULE-SET,{name},{policy}")

    return providers, rules


def expand_renamed_filter(name: str, pattern: str) -> str:
    """Keep region groups working even when Sub-Store does not rename nodes.

    subconverter first adds a flag and then evaluates the group regex. A YAML
    override cannot rename injected proxies, so include the original prefix as
    an equivalent alternative for legacy emoji-prefixed region regexes.
    """
    original_prefix = {
        "🇯🇵 日本节点": "^日本",
        "🇰🇷 韩国节点": "^韩国",
        "🇺🇲 美国节点": "^美国",
        "🇺🇸 美国节点": "^美国",
        "🇨🇦 加拿大节点": "^加拿大",
        "🇬🇧 英国节点": "^英国",
        "🇫🇷 法国节点": "^法国",
        "🇩🇪 德国节点": "^德国",
        "🇹🇷 土耳其节点": "^土耳其",
    }.get(name)
    if original_prefix and original_prefix.lstrip("^") not in pattern:
        return f"(?:{pattern}|{original_prefix})"
    return pattern


def extract_exclude_filter(pattern: str) -> str | None:
    """Convert subconverter's ^(?!(...)).* negative lookahead to Mihomo exclude-filter."""
    match = re.fullmatch(r"\^\(\?!\((.+)\)\)\.\*", pattern)
    if not match:
        return None
    parts = [part[2:] if part.startswith(".*") else part for part in match.group(1).split("|")]
    return "|".join(parts)


def parse_groups(lines: list[str]) -> list[dict[str, object]]:
    groups: list[dict[str, object]] = []
    for line in lines:
        if not line.startswith("custom_proxy_group="):
            continue
        fields = line[len("custom_proxy_group=") :].split("`")
        if len(fields) < 3:
            raise ValueError(f"Invalid custom_proxy_group: {line}")

        name, group_type, *args = fields
        group: dict[str, object] = {"name": name, "type": group_type}

        if group_type == "select":
            if args == [".*"]:
                group["include-all"] = True
            else:
                group["proxies"] = [arg[2:] if arg.startswith("[]") else arg for arg in args]
        elif group_type in {"url-test", "fallback", "load-balance"}:
            if len(args) != 3:
                raise ValueError(f"Invalid {group_type} group: {line}")
            pattern, url, timing = args
            timing_fields = timing.split(",")
            group["include-all"] = True
            exclude_filter = extract_exclude_filter(pattern)
            if exclude_filter is not None:
                group["exclude-filter"] = exclude_filter
            else:
                group["filter"] = expand_renamed_filter(name, pattern)
            group["url"] = url
            group["interval"] = int(timing_fields[0])
            if len(timing_fields) >= 3 and timing_fields[2]:
                group["tolerance"] = int(timing_fields[2])
        else:
            raise ValueError(f"Unsupported group type {group_type!r}: {line}")
        groups.append(group)

    return groups


def render_group(group: dict[str, object]) -> list[str]:
    result = [f"  - name: {yaml_string(str(group['name']))}", f"    type: {group['type']}"]
    if "proxies" in group:
        proxies = ", ".join(yaml_string(str(item)) for item in group["proxies"])
        result.append(f"    proxies: [{proxies}]")
    if group.get("include-all"):
        result.append("    include-all: true")
    for key in ("filter", "exclude-filter", "url"):
        if key in group:
            result.append(f"    {key}: {yaml_string(str(group[key]))}")
    for key in ("interval", "tolerance"):
        if key in group:
            result.append(f"    {key}: {group[key]}")
    return result


def validate(providers: list[dict[str, str]], rules: list[str], groups: list[dict[str, object]]) -> None:
    group_names = [str(group["name"]) for group in groups]
    duplicates = sorted(name for name, count in Counter(group_names).items() if count > 1)
    if duplicates:
        raise ValueError(f"Duplicate proxy groups: {duplicates}")

    builtins = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"}
    available = set(group_names) | builtins
    missing: set[str] = set()
    for group in groups:
        for target in group.get("proxies", []):
            if str(target) not in available:
                missing.add(str(target))
    for provider in providers:
        if provider["policy"] not in available:
            missing.add(provider["policy"])
    for rule in rules:
        parts = rule.split(",")
        policy = parts[-2] if parts[-1] == "no-resolve" else parts[-1]
        if policy not in available:
            missing.add(policy)
    if missing:
        raise ValueError(f"References to missing proxy groups: {sorted(missing)}")


def generate(ini_path: Path, base_path: Path, provider_url: str) -> str:
    raw_lines = ini_path.read_text(encoding="utf-8").splitlines()
    active_lines = [line.strip() for line in raw_lines if line.strip() and not line.lstrip().startswith(";")]
    providers, rules = parse_rules(active_lines)
    groups = parse_groups(active_lines)
    validate(providers, rules, groups)

    base = base_path.read_text(encoding="utf-8").rstrip()
    output = [
        "# Generated from Kenco_Online_Full_Without_Back_Home.ini.",
        "# OpenClash / Mihomo usage: replace YOUR_CLASH_SUBSCRIPTION_URL under",
        "# proxy-providers with your Clash/Mihomo (or Sub-Store) subscription URL.",
        "# Regenerate with: python3 Clash/generate_substore_config.py",
        "",
        base,
        "",
        "# 订阅节点自动拉取与后台热更新（类似 Surge 的 policy-path，不断网）",
        "proxy-providers:",
        "  Boslife:",
        "    type: http",
        f"    url: {yaml_string(provider_url)}",
        "    path: ./proxy_providers/boslife.yaml",
        "    interval: 3600",
        "    proxy: DIRECT",
        "    exclude-filter: '剩余流量|距离下次|套餐到期|官网|重置'",
        "    health-check:",
        "      enable: true",
        "      url: 'https://www.gstatic.com/generate_204'",
        "      interval: 300",
        "",
        "# Reusable YAML anchors for remote rule providers.",
        "rule-anchor:",
        "  classical-yaml: &classical-yaml {type: http, interval: 86400, behavior: classical, format: yaml, proxy: '♻️ 非港台自动'}",
        "  classical-text: &classical-text {type: http, interval: 86400, behavior: classical, format: text, proxy: '♻️ 非港台自动'}",
        "  domain-mrs: &domain-mrs {type: http, interval: 86400, behavior: domain, format: mrs, proxy: '♻️ 非港台自动'}",
        "  domain-yaml: &domain-yaml {type: http, interval: 86400, behavior: domain, format: yaml, proxy: '♻️ 非港台自动'}",
        "  domain-text: &domain-text {type: http, interval: 86400, behavior: domain, format: text, proxy: '♻️ 非港台自动'}",
        "  ipcidr-mrs: &ipcidr-mrs {type: http, interval: 86400, behavior: ipcidr, format: mrs, proxy: '♻️ 非港台自动'}",
        "  ipcidr-yaml: &ipcidr-yaml {type: http, interval: 86400, behavior: ipcidr, format: yaml, proxy: '♻️ 非港台自动'}",
        "  ipcidr-text: &ipcidr-text {type: http, interval: 86400, behavior: ipcidr, format: text, proxy: '♻️ 非港台自动'}",
        "",
        "rule-providers:",
    ]

    for provider in providers:
        anchor = f"{provider['behavior']}-{provider['format']}"
        output.append(
            f"  {provider['name']}: {{<<: *{anchor}, url: {yaml_string(provider['url'])}}}"
        )

    output.extend(["", "proxy-groups:"])
    for group in groups:
        output.extend(render_group(group))

    output.extend(["", "rules:"])
    output.extend(f"  - {yaml_string(rule)}" for rule in rules)
    output.append("")
    return "\n".join(output)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ini", type=Path, default=DEFAULT_INI)
    parser.add_argument("--base", type=Path, default=DEFAULT_BASE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--provider-url", default="YOUR_CLASH_SUBSCRIPTION_URL")
    args = parser.parse_args()

    content = generate(args.ini, args.base, args.provider_url)
    args.output.write_text(content, encoding="utf-8")
    print(f"Generated {args.output}")


if __name__ == "__main__":
    main()
