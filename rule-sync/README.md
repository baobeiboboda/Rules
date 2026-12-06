# Rule Sync

English | [简体中文](README.zh-CN.md)

A lightweight Docker service that watches your Git repository, fetches and validates all external Clash & Surge rulesets, and atomically deploys them to your own **Cloudflare Pages** — eliminating upstream rate limits (`HTTP 429`), broken third-party mirrors, and cloud-IP blocking.

## Features

- **Zero Git Pollution**: External rulesets and build outputs stay strictly inside `./data` (git-ignored) and Cloudflare Pages.
- **Git Commit Auto-Watch**: Polls `main` every 5 minutes via lightweight `git ls-remote`; automatically pulls, runs `build.py`, syncs rules, and deploys whenever you push new changes.
- **Daily Scheduled Refresh**: Refreshes upstream rules daily at `08:20` Asia/Shanghai (`00:20` UTC, right after Cloudflare's daily UTC quota reset).
- **Resilient Validation & Cache Fallback**:
  - Serial downloads with jittered pacing, exponential backoff retries, and `ETag` / `304 Not Modified` support.
  - Rejects empty payloads and HTML/rate-limit error pages.
  - Falls back to the last known good local cache (`./data/cache`) if an upstream temporarily fails; aborts publish if a brand-new rule is missing.
- **Optional Private Hosted Configs**: Automatically publishes ready-to-subscribe `clash.yaml` and `#!MANAGED-CONFIG` `surge.conf` under a secret path (hidden from `index.html` and `manifest.json`).

---

## 1. Prepare Cloudflare Pages (2 Minutes)

Log in to [dash.cloudflare.com](https://dash.cloudflare.com/):

1. **Copy Account ID** (`CF_ACCOUNT_ID`): The 32-character ID in the dashboard URL `dash.cloudflare.com/<AccountID>/...`.
2. **Create a Pages Project** (`CF_PAGES_PROJECT`):
   - Go to **Workers & Pages** → **Create**.
   - Make sure to select **Pages** (look for *"Looking to deploy Pages? Get started"* at the bottom if the UI defaults to Workers) → **Direct Upload / Upload assets**.
   - Enter a lowercase project name (e.g. `my-rules`). Upload any placeholder file if prompted for initial creation.
   - *(Optional)* Bind a custom domain under **Custom domains** (e.g. `rules.example.com`).
3. **Create an API Token** (`CF_API_TOKEN`):
   - Profile icon → **My Profile** → **API Tokens** → **Create Token** → **Create Custom Token**.
   - Permission: `Account` → `Cloudflare Pages` → `Edit`.

---

## 2. Deploy with Docker Compose

```bash
git clone --depth 1 https://github.com/baobeiboboda/Rules.git
cd Rules/rule-sync
cp .env.example .env
nano .env
```

Fill in the required Cloudflare credentials (and optional private hosted config variables), then start:

```bash
docker compose up -d --build
docker compose logs -f
```

When you see `Cloudflare Pages deploy succeeded.`, open `https://<your-project>.pages.dev/` to view the live sync status page and `/manifest.json`.

---

## 3. Environment Variables (`.env`)

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `CF_API_TOKEN` | Yes | — | Cloudflare API Token (`Cloudflare Pages: Edit`) |
| `CF_ACCOUNT_ID` | Yes | — | Cloudflare 32-char Account ID |
| `CF_PAGES_PROJECT` | Yes | — | Pages project name (without `https://` or `.pages.dev`) |
| `CF_PAGES_BRANCH` | No | `main` | Target Cloudflare Pages deployment branch |
| `REPO_URL` | No | `https://github.com/baobeiboboda/Rules.git` | Source repository URL to watch |
| `REPO_BRANCH` | No | `main` | Branch to watch and build |
| `SYNC_CRON` | No | `20 8 * * *` | Daily full refresh schedule (container timezone: `Asia/Shanghai`) |
| `GIT_POLL_CRON` | No | `*/5 * * * *` | Remote Git commit check interval |
| `RUN_ON_START` | No | `true` | Run a full sync immediately on container start |
| `REQUEST_DELAY_MIN` / `MAX` | No | `0.3` / `0.8` | Random delay (seconds) between upstream requests |
| `FAIL_ON_MISSING` | No | `true` | Abort publish if any rule fails with no local cache |
| `CF_BASE_URL` | No | — | Public base URL (e.g. `https://rules.example.com`) for hosted configs |
| `CONFIG_SECRET_PATH` | No | — | Random secret path prefix for hosted configs (e.g. `cfg-8f3a9c21`) |
| `CLASH_PROVIDER_URL` | No | — | Subscription URL injected into hosted `clash.yaml` |
| `SURGE_POLICY_PATH` | No | — | Main Surge subscription URL injected into hosted `surge.conf` |
| `SURGE_HOMEPROXY` | No | — | Optional standalone Surge HomeProxy subscription URL or single `[Proxy]` node line |
| `HTTP_PROXY` / `HTTPS_PROXY` | No | — | Optional proxy if Docker host does not use transparent proxy |

---

## 4. Private Hosted Config URLs (Optional)

When `CF_BASE_URL` and `CONFIG_SECRET_PATH` are both configured in `.env`, every sync also deploys ready-to-use client configs (excluded from `index.html` and `manifest.json`):

- **OpenClash / Mihomo**: `https://<CF_BASE_URL>/<CONFIG_SECRET_PATH>/clash.yaml`
- **Surge 5 Managed Config** (auto-includes `#!MANAGED-CONFIG`): `https://<CF_BASE_URL>/<CONFIG_SECRET_PATH>/surge.conf`

After editing `.env`, apply changes with:

```bash
docker compose up -d
```

---

## 5. Useful Commands

```bash
# Trigger an immediate sync & deploy manually
docker compose exec rule-sync sync-now

# Sync & validate locally to ./data/dist without deploying to Cloudflare
docker compose exec rule-sync sync-now --no-deploy

# View recent logs
docker compose logs --tail=100 -f
```
