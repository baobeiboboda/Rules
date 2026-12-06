# Rules

[English](README.md) | 简体中文

面向 **Clash / Mihomo（OpenClash）** 与 **Surge 5（iOS & macOS）** 的精简分流规则与配置模板仓库。提供统一的交互式 Python 构建脚本（`build.py`）以及可选的 Docker + Cloudflare Pages 规则镜像服务（`rule-sync/`），彻底解决规则库访问超限（429）与更新失败问题。

## 核心特性

- **源码与产物分离**：仓库只保留干净的规则与配置源码，生成的最终配置（`*.substore.yaml`、`Kenco_Surge_SubStore.conf`、`*.cf.*`）均已加入 `.gitignore`，方便任何人拉取后自由 DIY。
- **统一构建脚本（`build.py`）**：零第三方依赖的 Python 3 脚本，支持交互式中文菜单和命令行参数，一键生成并自动校验 Clash 与 Surge 配置的策略组引用。
- **零 Sub-Store 依赖**：直接使用机场原生 Clash / Surge 订阅链接即可。Surge 端内置 `HomeProxy`（回家代理）开关，支持直接填独立回家订阅、单条 `[Proxy]` 节点行，或一键彻底移除 `HomeProxy`。
- **自建防限流镜像（`rule-sync/`）**：可选的 Docker 服务，自动监听 Git 新提交 + 每日错峰全量刷新上游规则，校验通过并配合本地缓存兜底后直推你自己的 **Cloudflare Pages**（还支持私密托管 `clash.yaml` 和带 `#!MANAGED-CONFIG` 的 `surge.conf`）。

---

## 目录结构

```text
Rules/
├── build.py                                  # Clash & Surge 统一构建脚本（交互菜单 + CLI）
├── Rule/                                     # 自定义分流规则（群晖、富途、长桥、PT、HomeProxy 等）
├── Clash/
│   ├── clash_rule_base.yaml                  # Mihomo / OpenClash 基础配置（DNS、端口、内核参数）
│   └── Kenco_Online_Full_Without_Back_Home.ini  # Clash 规则与策略组源码
├── Surge5/
│   ├── surge_base.conf                       # Surge 基础配置（[General]、[SSID Setting]、[URL Rewrite]、[MITM]）
│   └── Kenco_Surge_Rules.conf                # Surge [Proxy]、[Proxy Group] 与 [Rule] 源码
└── rule-sync/                                # 可选：Docker 定时同步规则到 Cloudflare Pages
    ├── sync.py                               # 规则拉取、完整性校验、缓存兜底与 CF 部署脚本
    ├── Dockerfile
    ├── compose.yaml
    ├── entrypoint.sh
    └── .env.example
```

---

## 快速开始（本地 DIY 构建）

需要 **Python 3.10+**（仅使用标准库，无需 `pip install`）。

### 1. 交互式菜单（推荐）

```bash
git clone https://github.com/baobeiboboda/Rules.git
cd Rules
python3 build.py
```

按屏幕提示数字选择即可：
1. 选择生成目标（`Clash + Surge` / 仅 `Clash` / 仅 `Surge 5`）
2. Surge 是否需要 `HomeProxy`（需要时可直接输入独立订阅链接或单条节点行）
3. 是否将规则源替换为自建镜像域名（如 Cloudflare Pages）
4. 可选填入你的订阅链接（直接回车则保留占位符）

### 2. 命令行模式（适合自动化脚本）

```bash
# 同时生成 Clash 和 Surge 配置
python3 build.py all

# 只生成 Clash 并填入订阅链接
python3 build.py clash --clash-url "https://你的Clash订阅链接"

# 只生成 Surge（不包含 HomeProxy）
python3 build.py surge --no-homeproxy --surge-url "https://你的Surge订阅链接"

# 生成 Surge 并指定独立的 HomeProxy 订阅或单条节点
python3 build.py surge \
  --surge-url "https://你的主订阅链接" \
  --homeproxy "https://你的HomeProxy订阅链接"

# 同时生成指向自建镜像域名的 *.cf.yaml / *.cf.conf
python3 build.py all --cf-url "https://your-project.pages.dev"
```

生成的配置文件（默认不进 Git）：
- `Clash/Kenco_Online_Full_Without_Back_Home.substore.yaml`（及 `.cf.yaml`）
- `Surge5/Kenco_Surge_SubStore.conf`（及 `.cf.conf`）

---

## 自定义修改指引

- **自定义域名 / IP 列表**：直接编辑 `Rule/` 目录下的规则文件。
- **Clash / OpenClash**：
  - 修改 DNS、端口、内核参数 → 编辑 `Clash/clash_rule_base.yaml`。
  - 增删规则集、调整策略组 → 编辑 `Clash/Kenco_Online_Full_Without_Back_Home.ini`。
- **Surge 5（iOS & macOS 共用）**：
  - 修改基础项、在家 Wi-Fi 自动暂停（`[SSID Setting]`）、重写与 MITM → 编辑 `Surge5/surge_base.conf`。
  - 增删规则集、调整策略组 → 编辑 `Surge5/Kenco_Surge_Rules.conf`。

修改完成后执行 `python3 build.py` 即可校验并重新生成最终配置。

---

## 自建 Cloudflare Pages 规则镜像（可选）

如果客户端直连上游规则库经常遇到限流（429）或第三方源失效，可以在自己的 Docker 服务器上部署 `rule-sync/`：

```bash
cd rule-sync
cp .env.example .env
# 填入 CF_API_TOKEN、CF_ACCOUNT_ID、CF_PAGES_PROJECT
# （可选）填入 CF_BASE_URL、CONFIG_SECRET_PATH、CLASH_PROVIDER_URL、SURGE_POLICY_PATH
# 即可顺带托管私密 clash.yaml 和支持自动更新的 surge.conf
docker compose up -d --build
```

`rule-sync/` 核心机制：
- **Git 变更自动感知**：每 5 分钟轻量检查远端 `main` 分支，推送新代码后自动重建并部署到 CF。
- **每日错峰刷新**：默认每天北京时间 `08:20`（UTC `00:20`，CF 每日额度重置后）全量刷新上游规则。
- **缓存兜底防损坏**：逐条校验文件非空与非错误页，单条上游异常时自动沿用本地上次成功的缓存，绝不把残缺规则推到线上。

详细部署说明见 [rule-sync/README.zh-CN.md](rule-sync/README.zh-CN.md)。
