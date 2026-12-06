# Rule Sync（GitHub Actions 定时同步规则并发布到 Cloudflare Pages）

通过 GitHub Actions 云端定时拉取 Clash & Surge 规则库，经完整性校验后直推到你自己的 Cloudflare Pages（**不会向 Git 提交任何外部规则文件，仓库保持干净**）。

### 核心特性
- **零 Git 污染**：所有拉取的规则直接发布到 Cloudflare Pages，不产生任何自动 commit。
- **海外机房直连**：由 GitHub 官方机房拉取上游规则，不走机场共享出口，彻底规避 429 限流。
- **自动联动**：每天北京时间早上 `08:20`（UTC `00:20`，CF 每日额度重置后错峰）自动同步；你修改 `Rule/` 或配置文件并 `git push` 时也会自动触发发布。
- **失败兜底**：通过 `actions/cache` 保留上一次成功缓存；单条上游异常时自动沿用旧缓存，首次缺失则中止发布，线上旧版本永远不受影响。

---

## 第一步：在 Cloudflare 准备 3 个值（约 2 分钟）

登录 [dash.cloudflare.com](https://dash.cloudflare.com/)：

1. **获取 Account ID**：浏览器地址栏 `dash.cloudflare.com/<这一串就是 Account ID>/...`。
2. **创建 Pages 项目**：左侧 **Workers & Pages** → **Create** → 切到 **Pages** 标签 → **Use direct upload（Upload assets）** → 填项目名（例如 `my-rules`）→ **Create project**。
   - *(可选)* 如果你有自定义域名在 CF 上，进项目 **Custom domains** 绑一个子域名（如 `rules.你的域名.com`）。
3. **创建 API Token**：右上角头像 → **My Profile** → **API Tokens** → **Create Token** → 最底部 **Create Custom Token**：
   - Permissions 选择：`Account` → `Cloudflare Pages` → `Edit`
   - 点击生成并复制 Token。

---

## 第二步：在 GitHub 仓库填入 Secrets

打开你的 GitHub 仓库 `baobeiboboda/Rules`：

进入 **Settings** → **Secrets and variables** → **Actions** → 点击 **New repository secret**，依次添加这 3 个 Secret：

| Name | Value |
| :--- | :--- |
| `CF_API_TOKEN` | 第一步生成的 Cloudflare API Token |
| `CF_ACCOUNT_ID` | 第一步复制的 Cloudflare Account ID |
| `CF_PAGES_PROJECT` | 第一步创建的 Pages 项目名（如 `my-rules`） |

---

## 第三步：推送并手动触发首次同步

1. 把当前改动 `git push` 到 `main` 分支。
2. 打开 GitHub 仓库顶部的 **Actions** 标签页 → 左侧选择 **Sync Rules to Cloudflare Pages** → 点 **Run workflow** 手动跑一次。
3. 大约 30 秒后看到绿勾 ✅，打开 `https://<你的域名或项目>.pages.dev/` 即可看到同步状态页。

---

## 第四步：一键生成指向 Cloudflare 的客户端配置

在本地运行下面命令（不会覆盖原配置文件）：

```bash
python3 rule-sync/sync.py --rewrite-only --rewrite-base-url https://你的域名或项目.pages.dev
```

会生成：
- `Clash/Kenco_Online_Full_Without_Back_Home.substore.cf.yaml`（已自动为每条 `rule-providers` 加上固定 `path` 本地缓存，且刷新间隔放宽到 3 天）
- `Surge5/Kenco_Surge_SubStore.cf.conf`

导入 OpenClash 和 Surge 测试无误即可切换使用。
