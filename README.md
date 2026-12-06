# 🌍 全网热点情报雷达（`global-hot-radar`）

基于开源多源社会舆情引擎 [`mvanhorn/last30days-skill`](https://github.com/mvanhorn/last30days-skill) + 中文社区热榜（百度热搜 / V2EX / 掘金）+ 多模型全能路由（支持 Agnes AI 及自定义中转）+ 每日 QQ 邮箱/微信推送与 GitHub Pages 静态看板。

---

## 核心特性

1. **全球全领域热点发现**：在云端自动拉取 `last30days-skill`，以无头全领域模式（`--discover --emit=json --no-browser-cookies`）扫遍 Reddit、Hacker News、Polymarket、YouTube、GitHub、arXiv、Techmeme 等社区，输出经过多平台交叉印证的爆发热点，自动提炼事件背景与网友高赞原话。
2. **双板块融合**：
   - **🌍 全球全领域爆发热点**（自动兜底：深挖失败自动切浅扫，再兜底 Hacker News 热榜）
   - **🇨🇳 中文社区今日热议**（百度热搜 + V2EX + 掘金交错聚合）
3. **全中文 AI 情报提炼**：复用多模型故障降级路由器与批量节流机制（默认首选 **Agnes AI `agnes-3.0-flash`**），全中文结构化解读，配 3 天缓存不重复耗费 Token。
4. **双推送 + 静态看板**：支持 SMTP HTML 图文早报（配合个人微信「QQ邮箱提醒」直接看正文）+ GitHub Pages 免费 Web UI 看板。

---

## 为什么有时 GitHub Actions 会晚点，怎么用 Cloudflare 解决？

GitHub 官方内置的 `schedule`（cron）在每日高峰期经常会**排队延迟数小时甚至偶发丢单**，而手动/API 调用 `workflow_dispatch` 几乎 **3 秒内立即启动**。

本仓库在 [`cloudflare-cron/worker.js`](cloudflare-cron/worker.js) 附带了一个不到 70 行的零依赖 Cloudflare Worker，可在每天早上 **08:15（GitHub 星标雷达）** 和 **08:30（全网热点雷达）** 准点精准发车，配合程序内置的日内去重（`docs/data/history/YYYY-MM-DD.json`），绝不重复推送。

### 3 分钟配置 Cloudflare 准点定时（免费版永久够用）

1. **生成 GitHub 访问令牌（PAT）**
   - 打开 GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → **Generate new token**
   - **Repository access** 选择 `Only select repositories` → 勾选 `github-star-radar` 和 `global-hot-radar`
   - **Permissions → Repository permissions** 中将 **`Actions`** 设为 **`Read and write`**（其余保持默认），生成并复制该 Token。
2. **创建 Cloudflare Worker**
   - 登录 [Cloudflare Dashboard](https://dash.cloudflare.com/) → 左侧 **Workers & Pages** → **Create** → **Create Worker** → 起名如 `radar-morning-cron` → **Deploy**。
   - 点 **Edit code**，把本项目 [`cloudflare-cron/worker.js`](cloudflare-cron/worker.js) 的代码完整粘贴替换进去，点 **Deploy** 保存。
3. **填入密钥与定时规则**
   - 进入该 Worker 的 **Settings → Variables and Secrets** → **Add**：
     - Type 选 `Secret`，Name 填 `GH_PAT`，Value 粘入第 1 步生成的 GitHub Token，保存。
   - 进入 **Settings → Triggers → Cron Triggers** → **Add Cron Trigger**，依次添加两条（注意填的是 UTC 时间，对应北京时间减 8 小时）：
     - `15 0 * * *`（北京时间 **08:15** 准点触发 `github-star-radar`）
     - `30 0 * * *`（北京时间 **08:30** 准点触发 `global-hot-radar`）
4. **立即验证**
   - 在 Cron Triggers 页面点一下 **Trigger** 测试，几秒后去 GitHub 两个仓库的 Actions 页面就能看到工作流已立即启动运行。

---

## 本地运行与测试

```bash
# 1. 安装依赖（需 Python 3.12+）
pip install -r requirements.txt

# 2. 复制环境变量模板并按需填写
copy .env.example .env

# 3. 运行单元测试
python -m unittest discover -s tests -v

# 4. 本地试跑（不发邮件、不调大模型，快速生成看板数据）
python src/main.py --dry-run --no-llm

# 5. 启动本地静态 Web UI 预览
python -m http.server -d docs 8081
# 浏览器打开 http://localhost:8081
```
