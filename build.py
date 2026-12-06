#!/usr/bin/env python3
"""Unified config builder for Clash (Mihomo/OpenClash) and Surge 5.

Source files (tracked in Git):
    Clash/clash_rule_base.yaml
    Clash/Kenco_Online_Full_Without_Back_Home.ini
    Surge5/surge_base.conf
    Surge5/Kenco_Surge_Rules.conf

Generated outputs (ignored by Git):
    Clash/Kenco_Online_Full_Without_Back_Home.substore.yaml
    Surge5/Kenco_Surge_SubStore.conf

Usage:
    python3 build.py                                  # Build both Clash & Surge
    python3 build.py clash                            # Build Clash only
    python3 build.py surge                            # Build Surge only
    python3 build.py --clash-url https://...          # Inject Clash subscription URL
    python3 build.py --surge-url https://...          # Inject Surge policy-path URL
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent

DEFAULT_CLASH_INI = ROOT / "Clash/Kenco_Online_Full_Without_Back_Home.ini"
DEFAULT_CLASH_BASE = ROOT / "Clash/clash_rule_base.yaml"
DEFAULT_CLASH_OUTPUT = ROOT / "Clash/Kenco_Online_Full_Without_Back_Home.substore.yaml"

DEFAULT_SURGE_BASE = ROOT / "Surge5/surge_base.conf"
DEFAULT_SURGE_RULES = ROOT / "Surge5/Kenco_Surge_Rules.conf"
DEFAULT_SURGE_OUTPUT = ROOT / "Surge5/Kenco_Surge_SubStore.conf"

SURGE_SECTION_ORDER = (
    "[General]",
    "[Proxy]",
    "[Proxy Group]",
    "[Rule]",
    "[Host]",
    "[SSID Setting]",
    "[URL Rewrite]",
    "[Header Rewrite]",
    "[Script]",
    "[MITM]",
)


# ---------------------------------------------------------------------------
# Clash / Mihomo builder
# ---------------------------------------------------------------------------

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


def parse_clash_rules(lines: list[str]) -> tuple[list[dict[str, str]], list[str]]:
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
    match = re.fullmatch(r"\^\(\?!\((.+)\)\)\.\*", pattern)
    if not match:
        return None
    parts = [part[2:] if part.startswith(".*") else part for part in match.group(1).split("|")]
    return "|".join(parts)


def parse_clash_groups(lines: list[str]) -> list[dict[str, object]]:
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


def render_clash_group(group: dict[str, object]) -> list[str]:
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


def validate_clash(
    providers: list[dict[str, str]], rules: list[str], groups: list[dict[str, object]]
) -> None:
    group_names = [str(group["name"]) for group in groups]
    duplicates = sorted(name for name, count in Counter(group_names).items() if count > 1)
    if duplicates:
        raise ValueError(f"Duplicate Clash proxy groups: {duplicates}")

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
        raise ValueError(f"Clash references missing proxy groups: {sorted(missing)}")


def build_clash(ini_path: Path, base_path: Path, output_path: Path, provider_url: str) -> None:
    raw_lines = ini_path.read_text(encoding="utf-8").splitlines()
    active_lines = [line.strip() for line in raw_lines if line.strip() and not line.lstrip().startswith(";")]
    providers, rules = parse_clash_rules(active_lines)
    groups = parse_clash_groups(active_lines)
    validate_clash(providers, rules, groups)

    base = base_path.read_text(encoding="utf-8").rstrip()
    output = [
        f"# Generated from {ini_path.name} + {base_path.name} via build.py.",
        "# OpenClash / Mihomo usage: pass --clash-url or replace YOUR_CLASH_SUBSCRIPTION_URL.",
        "# Regenerate with: python3 build.py clash",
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
        output.extend(render_clash_group(group))

    output.extend(["", "rules:"])
    output.extend(f"  - {yaml_string(rule)}" for rule in rules)
    output.append("")

    output_path.write_text("\n".join(output), encoding="utf-8")
    print(f"[Clash] Generated {output_path} ({len(providers)} providers, {len(groups)} groups)")


# ---------------------------------------------------------------------------
# Surge 5 builder
# ---------------------------------------------------------------------------

def parse_surge_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            current = stripped
            sections.setdefault(current, [])
            continue
        if current is not None:
            sections[current].append(line)
    # Trim trailing blank lines inside each section
    for key, lines in sections.items():
        while lines and not lines[-1].strip():
            lines.pop()
    return sections


def apply_surge_homeproxy(sections: dict[str, list[str]], homeproxy_spec: str) -> None:
    """Configure HomeProxy from a standalone subscription URL or a single Surge [Proxy] node line."""
    spec = homeproxy_spec.strip()
    if not spec:
        return

    if spec.startswith(("http://", "https://")):
        # Standalone subscription URL -> use policy-path directly on HomeProxy group
        if "[Proxy Group]" in sections:
            updated: list[str] = []
            for line in sections["[Proxy Group]"]:
                if line.strip().startswith("HomeProxy"):
                    updated.append(
                        f"HomeProxy = select, policy-path={spec}, update-interval=86400, hidden=1"
                    )
                else:
                    updated.append(line)
            sections["[Proxy Group]"] = updated
        return

    # Single Surge proxy node definition -> put into [Proxy] and remove redundant [Proxy Group]
    proxy_line = spec if "=" in spec.split(",", 1)[0] else f"HomeProxy = {spec}"
    proxy_name = proxy_line.split("=", 1)[0].strip()
    sections.setdefault("[Proxy]", []).append(proxy_line)
    if "[Proxy Group]" in sections:
        updated = []
        for line in sections["[Proxy Group]"]:
            if line.strip().startswith("HomeProxy"):
                if proxy_name != "HomeProxy":
                    updated.append(f"HomeProxy = select, {proxy_name}, hidden=1")
                # If proxy_name == "HomeProxy", [Proxy] itself provides the policy name directly.
                continue
            updated.append(line)
        sections["[Proxy Group]"] = updated


def validate_surge(sections: dict[str, list[str]]) -> tuple[int, int]:
    proxy_names: list[str] = []
    for line in sections.get("[Proxy]", []):
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        proxy_names.append(s.split("=", 1)[0].strip())

    group_names: list[str] = []
    for line in sections.get("[Proxy Group]", []):
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        group_names.append(s.split("=", 1)[0].strip())

    duplicates = sorted(name for name, count in Counter(group_names).items() if count > 1)
    if duplicates:
        raise ValueError(f"Duplicate Surge proxy groups: {duplicates}")

    builtins = {"DIRECT", "REJECT", "REJECT-TINYGIF", "REJECT-NO-DROP", "REJECT-DROP"}
    available = set(group_names) | set(proxy_names) | builtins
    rule_count = 0
    missing: set[str] = set()
    for line in sections.get("[Rule]", []):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        rule_count += 1
        parts = [p.strip() for p in s.split(",")]
        if parts[0] == "FINAL" and len(parts) >= 2:
            policy = parts[1]
        elif len(parts) >= 3:
            policy = parts[2]
        else:
            continue
        if policy not in available:
            missing.add(policy)

    if missing:
        raise ValueError(f"Surge rules reference missing proxy groups: {sorted(missing)}")

    return len(group_names), rule_count


def strip_surge_homeproxy(sections: dict[str, list[str]]) -> None:
    """Remove HomeProxy group and HomeProxy rules when the user does not need back-home proxy."""
    if "[Proxy Group]" in sections:
        sections["[Proxy Group]"] = [
            line
            for line in sections["[Proxy Group]"]
            if not line.strip().startswith("HomeProxy")
        ]
    if "[Rule]" in sections:
        cleaned_rules: list[str] = []
        for line in sections["[Rule]"]:
            s = line.strip()
            if "HomeProxy" in s:
                continue
            if s.startswith("# ---- 1. 回家与局域网"):
                cleaned_rules.append("# ---- 1. 局域网（最高优先级）")
                continue
            cleaned_rules.append(line)
        sections["[Rule]"] = cleaned_rules


def build_surge(
    base_path: Path,
    rules_path: Path,
    output_path: Path,
    surge_url: str,
    include_homeproxy: bool = True,
    homeproxy_spec: str = "",
) -> None:
    merged: dict[str, list[str]] = {}
    for src in (base_path, rules_path):
        for sec, lines in parse_surge_sections(src.read_text(encoding="utf-8")).items():
            merged[sec] = lines

    if not include_homeproxy:
        strip_surge_homeproxy(merged)
    elif homeproxy_spec:
        apply_surge_homeproxy(merged, homeproxy_spec)

    group_count, rule_count = validate_surge(merged)

    ordered_keys = [k for k in SURGE_SECTION_ORDER if k in merged]
    ordered_keys.extend(k for k in merged if k not in ordered_keys)

    blocks: list[str] = []
    for key in ordered_keys:
        body = "\n".join(merged[key])
        blocks.append(f"{key}\n{body}" if body else key)

    content = "\n\n".join(blocks) + "\n"
    if surge_url and surge_url != "YOUR_SUBSTORE_SURGE_URL":
        content = content.replace("YOUR_SUBSTORE_SURGE_URL", surge_url)

    output_path.write_text(content, encoding="utf-8")
    hp_note = "with HomeProxy" if include_homeproxy else "without HomeProxy"
    print(f"[Surge] Generated {output_path} ({rule_count} rules, {group_count} groups, {hp_note})")


# ---------------------------------------------------------------------------
# CLI & interactive menu
# ---------------------------------------------------------------------------

def prompt_choice(title: str, options: list[str], default: str = "1") -> str:
    print(f"\n{title}")
    for idx, label in enumerate(options, start=1):
        print(f"  {idx}. {label}")
    valid = {str(i) for i in range(1, len(options) + 1)}
    while True:
        raw = input(f"请选择 [{'/'.join(sorted(valid))}] (默认 {default}): ").strip()
        choice = raw or default
        if choice in valid:
            return choice
        print("输入无效，请重新选择。")


def run_interactive() -> tuple[str, str, str, str, bool, str]:
    print("=== Rules 配置生成工具 ===")

    t_choice = prompt_choice(
        "要生成哪一端的配置？",
        [
            "Clash + Surge（全部）",
            "仅 Clash（OpenClash / Mihomo）",
            "仅 Surge 5（iOS / Mac 通用）",
        ],
        default="1",
    )
    target = {"1": "all", "2": "clash", "3": "surge"}[t_choice]

    include_homeproxy = True
    homeproxy_spec = ""
    if target in ("all", "surge"):
        hp_choice = prompt_choice(
            "Surge 是否包含 HomeProxy（回家代理）？",
            [
                "不需要（移除 HomeProxy 策略组与规则）",
                "需要（保留 HomeProxy 回家分流）",
            ],
            default="1",
        )
        include_homeproxy = hp_choice == "2"
        if include_homeproxy:
            print("  可选：输入 HomeProxy 独立订阅链接（http/https）或单条 Surge 节点行")
            homeproxy_spec = input("  HomeProxy 订阅/节点（直接回车默认从主订阅过滤）: ").strip()

    env_cf_url = os.environ.get("CF_BASE_URL", "").strip()
    cf_choice = prompt_choice(
        "是否将规则源替换为自定义镜像域名（如自建 Cloudflare Pages）？",
        [
            "否（使用默认上游规则地址）",
            "是（额外生成 .cf.yaml / .cf.conf 镜像版配置）",
        ],
        default="1",
    )
    cf_base_url = ""
    if cf_choice == "2":
        hint = f" (直接回车使用环境变量 {env_cf_url})" if env_cf_url else " (例如 https://rules.example.com)"
        while not cf_base_url:
            entered = input(f"请输入镜像域名{hint}: ").strip()
            cf_base_url = entered or env_cf_url
            if not cf_base_url:
                print("域名不能为空，请重新输入（或按 Ctrl+C 取消）。")

    clash_url = "YOUR_CLASH_SUBSCRIPTION_URL"
    surge_url = "YOUR_SUBSTORE_SURGE_URL"
    print("\n可选：填入主订阅链接（直接回车跳过，保留占位符）")
    if target in ("all", "clash"):
        entered = input("  Clash 订阅链接: ").strip()
        if entered:
            clash_url = entered
    if target in ("all", "surge"):
        entered = input("  Surge 订阅链接: ").strip()
        if entered:
            surge_url = entered

    print()
    return target, clash_url, surge_url, cf_base_url, include_homeproxy, homeproxy_spec


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Clash & Surge configs from source templates.")
    parser.add_argument(
        "target",
        nargs="?",
        choices=("all", "clash", "surge"),
        default=None,
        help="Which target to build (omit in terminal for interactive menu).",
    )
    parser.add_argument(
        "--clash-url",
        default=os.environ.get("CLASH_PROVIDER_URL", "YOUR_CLASH_SUBSCRIPTION_URL"),
        help="Clash proxy-provider subscription URL.",
    )
    parser.add_argument(
        "--surge-url",
        default=os.environ.get("SURGE_POLICY_PATH", "YOUR_SUBSTORE_SURGE_URL"),
        help="Surge policy-path subscription URL.",
    )
    parser.add_argument(
        "--cf-url",
        default="",
        help="Also generate *.cf.yaml / *.cf.conf pointing to this custom mirror base URL.",
    )
    parser.add_argument(
        "--no-homeproxy",
        action="store_true",
        help="Exclude HomeProxy group and rules from generated Surge config.",
    )
    parser.add_argument(
        "--homeproxy",
        default=os.environ.get("SURGE_HOMEPROXY", ""),
        help="Standalone Surge HomeProxy subscription URL or single [Proxy] node line.",
    )
    args = parser.parse_args()

    # Interactive menu when invoked with no arguments in a terminal
    if len(sys.argv) == 1 and sys.stdin.isatty():
        try:
            target, clash_url, surge_url, cf_url, include_homeproxy, homeproxy_spec = run_interactive()
        except (KeyboardInterrupt, EOFError):
            print("\n已取消。")
            return
    else:
        target = args.target or "all"
        clash_url = args.clash_url
        surge_url = args.surge_url
        cf_url = args.cf_url
        include_homeproxy = not args.no_homeproxy
        homeproxy_spec = args.homeproxy

    if target in ("all", "clash"):
        build_clash(DEFAULT_CLASH_INI, DEFAULT_CLASH_BASE, DEFAULT_CLASH_OUTPUT, clash_url)
    if target in ("all", "surge"):
        build_surge(
            DEFAULT_SURGE_BASE,
            DEFAULT_SURGE_RULES,
            DEFAULT_SURGE_OUTPUT,
            surge_url,
            include_homeproxy=include_homeproxy,
            homeproxy_spec=homeproxy_spec,
        )

    if cf_url:
        sync_script = ROOT / "rule-sync" / "sync.py"
        if sync_script.exists():
            subprocess.run(
                [sys.executable, str(sync_script), "--rewrite-only", "--rewrite-base-url", cf_url],
                check=True,
            )


if __name__ == "__main__":
    main()
