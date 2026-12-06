# Rules

English | [简体中文](README.zh-CN.md)

Clean, source-only routing rulesets and configuration templates for **Clash / Mihomo (OpenClash)** and **Surge 5 (iOS & macOS)** — with a single interactive Python builder (`build.py`) and an optional Docker-based Cloudflare Pages mirror (`rule-sync/`) to prevent upstream rate-limiting (HTTP 429) and broken updates.

## Highlights

- **Source-Only Repository**: Generated configs (`*.substore.yaml`, `Kenco_Surge_SubStore.conf`, `*.cf.*`) are ignored by Git so the repository stays clean and easy to fork/customize.
- **Unified Builder (`build.py`)**: One zero-dependency Python 3 script generates both Clash/Mihomo and Surge 5 configs, validates proxy-group references automatically, and offers an interactive menu.
- **No Sub-Store Required**: Works directly with native Clash / Surge subscription URLs. For Surge users who need a separate back-home proxy (`HomeProxy`), `build.py` supports injecting a standalone subscription URL, a single `[Proxy]` node line, or stripping `HomeProxy` completely.
- **Anti-Rate-Limit Mirror (`rule-sync/`)**: Optional self-hosted Docker service that watches Git commits, fetches & validates all external rulesets with local cache fallback, and atomically deploys to your own **Cloudflare Pages** (plus optional private hosted `clash.yaml` & `#!MANAGED-CONFIG` `surge.conf`).

---

## Repository Structure

```text
Rules/
├── build.py                                  # Unified interactive & CLI config generator
├── Rule/                                     # Custom rulesets (Synology, Futu, Longbridge, PT, HomeProxy, etc.)
├── Clash/
│   ├── clash_rule_base.yaml                  # Mihomo / OpenClash base template (DNS, ports, core options)
│   └── Kenco_Online_Full_Without_Back_Home.ini  # Clash rulesets & proxy groups source
├── Surge5/
│   ├── surge_base.conf                       # Surge base template ([General], [SSID Setting], [URL Rewrite], [MITM])
│   └── Kenco_Surge_Rules.conf                # Surge [Proxy], [Proxy Group], and [Rule] source
└── rule-sync/                                # Optional Docker service for syncing rules to Cloudflare Pages
    ├── sync.py                               # Fetcher, integrity validator, cache fallback & CF deployer
    ├── Dockerfile
    ├── compose.yaml
    ├── entrypoint.sh
    └── .env.example
```

---

## Quick Start (DIY Local Build)

Requires **Python 3.10+** (standard library only, no `pip install` needed).

### 1. Interactive Mode (Recommended)

```bash
git clone https://github.com/baobeiboboda/Rules.git
cd Rules
python3 build.py
```

Follow the prompts to choose:
1. Target platform (`Clash + Surge`, `Clash` only, or `Surge 5` only)
2. Whether to include `HomeProxy` in Surge (and optionally enter a standalone HomeProxy URL or single node line)
3. Whether to rewrite ruleset URLs to your own mirror domain (e.g. Cloudflare Pages)
4. Optional subscription URLs (or leave blank to keep placeholders)

### 2. CLI Mode (Non-Interactive)

```bash
# Build both Clash & Surge configs
python3 build.py all

# Build Clash only with your subscription URL
python3 build.py clash --clash-url "https://your-clash-subscription-url"

# Build Surge without HomeProxy
python3 build.py surge --no-homeproxy --surge-url "https://your-surge-subscription-url"

# Build Surge with a standalone HomeProxy subscription or single node line
python3 build.py surge \
  --surge-url "https://your-main-surge-url" \
  --homeproxy "https://your-homeproxy-surge-url"

# Also generate *.cf.yaml / *.cf.conf pointing to your own mirror domain
python3 build.py all --cf-url "https://your-project.pages.dev"
```

Generated files (git-ignored):
- `Clash/Kenco_Online_Full_Without_Back_Home.substore.yaml` (and `.cf.yaml`)
- `Surge5/Kenco_Surge_SubStore.conf` (and `.cf.conf`)

---

## Customization

- **Custom domain/IP lists**: Edit files under `Rule/`.
- **Clash / OpenClash**:
  - Edit `Clash/clash_rule_base.yaml` for DNS, ports, and Mihomo core settings.
  - Edit `Clash/Kenco_Online_Full_Without_Back_Home.ini` for rulesets and proxy groups.
- **Surge 5 (iOS & macOS)**:
  - Edit `Surge5/surge_base.conf` for `[General]`, `[SSID Setting]` (e.g. auto-suspend on home Wi-Fi), `[URL Rewrite]`, and `[MITM]`.
  - Edit `Surge5/Kenco_Surge_Rules.conf` for `[Proxy Group]` and `[Rule]`.

Run `python3 build.py` after any edit to validate and regenerate configs.

---

## Self-Hosted Cloudflare Pages Mirror (Optional)

If your OpenClash or Surge clients frequently hit upstream rate limits (e.g. GitHub `429`) or third-party downtime, you can run `rule-sync/` on any Docker host:

```bash
cd rule-sync
cp .env.example .env
# Fill in CF_API_TOKEN, CF_ACCOUNT_ID, CF_PAGES_PROJECT
# (Optional) Fill in CF_BASE_URL, CONFIG_SECRET_PATH, CLASH_PROVIDER_URL, SURGE_POLICY_PATH
# to also host private clash.yaml & managed surge.conf
docker compose up -d --build
```

Key features of `rule-sync/`:
- **Auto Git Sync**: Polls `main` every 5 minutes and automatically rebuilds & deploys on new commits.
- **Scheduled Refresh**: Refreshes upstream rules daily at `08:20` Asia/Shanghai (`00:20` UTC, right after Cloudflare's daily UTC quota reset).
- **Atomic Fallback**: Validates every downloaded file (status, size, non-HTML error check). If an upstream fails, it falls back to the last known good local cache instead of publishing broken rules.

See [rule-sync/README.md](rule-sync/README.md) for full setup instructions.
