# Rule Sync（Docker 自动检测 Git 变更 + 定时同步规则到 Cloudflare Pages）

在局域网 Docker 服务器上运行，走你家 OpenClash 出口拉取全部规则（包括屏蔽了云机房 IP 的 `magicrule.pages.dev`），校验通过后直推到你自己的 Cloudflare Pages。

### 核心特性
- **Git 保持干净**：仓库只存源码 + `build.py`，外部规则和生成产物完全不进 Git。
- **自动感知 `git push`**：容器每 5 分钟轻量检测一次远端 `main` 分支（几十字节），只要你在 Mac 上改完配置一 `git push`，几分钟内自动拉取最新代码、构建配置、同步全部 92 条规则并发布到 CF。
- **每日错峰全量刷新**：每天北京时间 `08:20`（CF UTC `00:00` 额度重置后错峰）自动刷新上游规则。
- **本地持久化兜底**：上游偶发 429 或挂掉时自动沿用 `./data/cache` 中的上一版完整缓存，客户端永远不会更新失败。

---

## 第一步：在 Docker 服务器上启动

只需把 `rule-sync/` 目录放到你的 Docker 服务器上（或在服务器上 `git clone` 仓库后进入 `rule-sync/`）：

```bash
cd rule-sync
cp .env.example .env
# 填入你的 CF_API_TOKEN、CF_ACCOUNT_ID、CF_PAGES_PROJECT
nano .env

# 构建并启动（默认启动时立刻同步并推送一次）
docker compose up -d --build

# 查看同步日志
docker compose logs -f
```

看到 **`Cloudflare Pages deploy succeeded.`** 后，打开 `https://<你的项目名>.pages.dev/` 即可看到 `Total: 92 | Missing: 0`。

### 常用运维命令

```bash
# 随时手动立刻触发一次同步与发布
docker compose exec rule-sync sync-now

# 仅同步校验到本地 ./data/dist，不推 CF（调试用）
docker compose exec rule-sync sync-now --no-deploy
```

---

## 第二步：一键生成指向 Cloudflare 的客户端配置

在本地运行一行命令（不会覆盖原文件）：

```bash
python3 build.py
python3 rule-sync/sync.py --rewrite-only --rewrite-base-url https://你的域名或项目.pages.dev
```

会生成：
- `Clash/Kenco_Online_Full_Without_Back_Home.substore.cf.yaml`（自动加上固定 `path` 本地缓存，刷新间隔放宽到 3 天）
- `Surge5/Kenco_Surge_SubStore.cf.conf`

导入 OpenClash 和 Surge 即可彻底告别规则库访问超限。
