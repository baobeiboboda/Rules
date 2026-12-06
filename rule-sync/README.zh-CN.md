# Rule Sync

[English](README.md) | 简体中文

轻量级 Docker 规则同步服务：自动监听 Git 仓库变更、拉取并校验 Clash 与 Surge 的全部外部规则库，原子发布到你自己的 **Cloudflare Pages**，彻底解决上游限流（`HTTP 429`）、第三方源失效以及云服务器 IP 被反爬屏蔽的问题。

## 核心特性

- **零 Git 污染**：外部规则与构建产物仅保存在本地 `./data`（已被 `.gitignore` 忽略）及 Cloudflare Pages，不产生任何自动 commit。
- **自动感知 `git push`**：每 5 分钟通过极轻量的 `git ls-remote` 检测远端 `main` 分支，发现新提交立即自动拉取代码、执行 `build.py`、同步规则并发布到 CF。
- **每日错峰全量刷新**：默认每天北京时间 `08:20`（UTC `00:20`，Cloudflare 每日额度刚重置后错峰）刷新上游规则。
- **严格校验与缓存兜底**：
  - 串行拉取 + 随机抖动间隔 + 指数退避重试 + `ETag` / `304 Not Modified` 条件请求；
  - 自动拦截空文件及 HTML / 限流报错页；
  - 单条上游临时故障时自动沿用本地上次成功的缓存（`./data/cache`）；首次缺失无缓存时中止发布，绝不覆盖残缺版。
- **可选私密托管完整配置**：支持在私密路径下自动发布可直接远程订阅更新的 `clash.yaml` 与带 `#!MANAGED-CONFIG` 头的 `surge.conf`（不会暴露在公开的 `index.html` 与 `manifest.json` 中）。

---

## 1. 准备 Cloudflare Pages（约 2 分钟）

登录 [dash.cloudflare.com](https://dash.cloudflare.com/)：

1. **获取 Account ID**（`CF_ACCOUNT_ID`）：控制台地址栏 `dash.cloudflare.com/<32位AccountID>/...` 中间那段。
2. **创建 Pages 项目**（`CF_PAGES_PROJECT`）：
   - 进入 **Workers & Pages** → **Create（创建）**；
   - **注意选择 Pages**（新版界面默认显示 Workers，请点底部小字 *「Looking to deploy Pages? Get started / 想要部署 Pages？开始使用」*）→ 选择 **Direct Upload / Upload assets（直接上传）**；
   - 填写全小写项目名（如 `my-rules`），如提示首次需上传文件，随便传一个空文件占位即可；
   - *(可选)* 在项目 **Custom domains（自定义域）** 中绑定自己的域名（如 `rules.example.com`）。
3. **生成 API Token**（`CF_API_TOKEN`）：
   - 右上角头像 → **My Profile** → **API Tokens** → **Create Token** → **Create Custom Token**；
   - 权限选择：`Account` → `Cloudflare Pages` → `Edit`。

---

## 2. 使用 Docker Compose 部署

```bash
git clone --depth 1 https://github.com/baobeiboboda/Rules.git
cd Rules/rule-sync
cp .env.example .env
nano .env
```

填好必填的 Cloudflare 凭据（以及可选的私密托管配置变量）后启动：

```bash
docker compose up -d --build
docker compose logs -f
```

看到 **`Cloudflare Pages deploy succeeded.`** 后，打开 `https://<你的项目名>.pages.dev/` 即可查看实时同步状态页与 `/manifest.json`。

---

## 3. 环境变量说明（`.env`）

| 变量名 | 必填 | 默认值 | 说明 |
| :--- | :---: | :--- | :--- |
| `CF_API_TOKEN` | 是 | — | Cloudflare API Token（`Cloudflare Pages: Edit`） |
| `CF_ACCOUNT_ID` | 是 | — | Cloudflare 32 位 Account ID |
| `CF_PAGES_PROJECT` | 是 | — | Pages 项目名（不要带 `https://` 和 `.pages.dev`） |
| `CF_PAGES_BRANCH` | 否 | `main` | 发布的目标分支名 |
| `REPO_URL` | 否 | `https://github.com/baobeiboboda/Rules.git` | 监听的规则源码仓库地址 |
| `REPO_BRANCH` | 否 | `main` | 监听和构建的分支 |
| `SYNC_CRON` | 否 | `20 8 * * *` | 每日全量同步定时（容器时区默认 `Asia/Shanghai`） |
| `GIT_POLL_CRON` | 否 | `*/5 * * * *` | 检测远端 Git 新提交的轮询间隔 |
| `RUN_ON_START` | 否 | `true` | 容器启动时是否立即同步一次 |
| `REQUEST_DELAY_MIN` / `MAX` | 否 | `0.3` / `0.8` | 串行请求上游时的随机间隔（秒） |
| `FAIL_ON_MISSING` | 否 | `true` | 无本地缓存且上游失败时是否中止发布 |
| `CF_BASE_URL` | 否 | — | 托管配置使用的对外域名（如 `https://rules.example.com`） |
| `CONFIG_SECRET_PATH` | 否 | — | 托管配置的私密随机路径前缀（如 `cfg-8f3a9c21`） |
| `CLASH_PROVIDER_URL` | 否 | — | 注入到托管 `clash.yaml` 的订阅链接 |
| `SURGE_POLICY_PATH` | 否 | — | 注入到托管 `surge.conf` 的主订阅链接 |
| `SURGE_HOMEPROXY` | 否 | — | 可选：Surge 独立 HomeProxy 订阅链接或单条 `[Proxy]` 节点行 |
| `HTTP_PROXY` / `HTTPS_PROXY` | 否 | — | 若宿主机未走透明代理，可在此显式指定 HTTP 代理 |

---

## 4. 私密托管配置链接（可选）

当 `.env` 中同时配置了 `CF_BASE_URL` 和 `CONFIG_SECRET_PATH` 时，每次同步会顺带生成可直接导入客户端的完整配置（不会出现在公开的 `index.html` 和 `manifest.json` 中）：

- **OpenClash / Mihomo 配置文件订阅**：`https://<CF_BASE_URL>/<CONFIG_SECRET_PATH>/clash.yaml`
- **Surge 5 托管配置**（自动带 `#!MANAGED-CONFIG` 自动更新头）：`https://<CF_BASE_URL>/<CONFIG_SECRET_PATH>/surge.conf`

修改 `.env` 后执行下面命令即可生效：

```bash
docker compose up -d
```

---

## 5. 常用运维命令

```bash
# 随时手动立刻触发一次同步与发布
docker compose exec rule-sync sync-now

# 仅同步并校验到本地 ./data/dist，不推 Cloudflare（调试用）
docker compose exec rule-sync sync-now --no-deploy

# 查看最近日志
docker compose logs --tail=100 -f
```
