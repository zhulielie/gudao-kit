---
name: gudao-kit
description: 为鼓捣星球（gudao.games）创作、自检、改编、投稿网页小游戏与学习工具，支持浏览器一键签发自动续期投稿钥匙、查询审核进度与意见箱站长回复。当用户提到鼓捣星球、gudao.games、想做网页小游戏投上站、改编站上作品或给站长提意见时使用。
version: 2.0.2
agent_created: true
---

# 鼓捣星球创作者工具包（gudao-kit v2.0）

鼓捣星球（`https://gudao.games`）是一个面向青少年与独立创作者的网页游戏与互动工具社区。作品运行在受保护的独立沙箱 iframe 中，提交后先进入待审队列，站长人工审核通过后公开上架。

本工具包内置零第三方依赖的官方 CLI `scripts/gudao.py`（仅需 Python 3.8+ 标准库）。

## 1. 创作前必读（平台环境与三条红线）

动手写代码前，先按需阅读 `references/guide.md`：
- **三条铁律红线**（本地 `check` 与服务端双重拦截）：
  1. **不连外部网站**：作品域 CSP 为 `connect-src 'none'`，禁止外链 CDN、`fetch`、`XMLHttpRequest`、`WebSocket`。需要 Three.js / Phaser / PixiJS / p5.js / matter.js / Tone.js 等请直接引用站内公共库 `/g/_lib/...`（完整路径见 `references/guide.md` 第 2 节）或打包进本地目录。
  2. **内容红线**：严禁写实血腥暴力、色情低俗、辱骂歧视、赌博诱导消费、站外导流二维码/联系方式、自绘中国地图。氛围恐怖作品允许投稿，但必须如实传 `--scary yes`。
  3. **保护未成年人隐私**：严禁询问真实姓名、学校、班级、手机号、住址。本地存档统一使用带作品前缀的 `localStorage` 键名。
- **六个运行事实**：禁用 `alert/confirm/prompt`（请自绘提示层）；键盘监听挂在 `window` 或 `document` 上以兼容手机虚拟手柄；多文件工程最外层必须直接是 `index.html`。
- **两份可选进阶锦囊（按需选读，不作为 `check` 硬门禁）**：
  - `references/feel-audio-3d-recipes.md`：三档打击反馈与切屏防卡键、零外链 WebAudio 分层合成音效/循环 BGM、Three.js 零 `.glb` 程序化生物骨骼动画公式表。
  - `references/portrait-and-review-rubric.md`：9:16 竖屏单手拇指热区、满密度 HUD 自查及站内「AI 大比拼」7 项体验评测标尺。

## 2. 标准工作流（统一使用 `scripts/gudao.py`）

以下路径均相对于本 Skill 根目录：

### 第一步：本地红线自检
写完单文件 `index.html` 或多文件目录后，先跑自检并修掉所有 `stop` 项：
```bash
python scripts/gudao.py check <文件或目录>
```

### 第二步：首次授权「投稿钥匙」（30 天自动续期，免交账号密码）
不要向用户索取密码或永久 `uid`。若本机尚未授权（可先跑 `python scripts/gudao.py auth status` 检查）：
1. 运行非阻塞发起命令：
   ```bash
   python scripts/gudao.py auth start
   ```
2. 把终端输出的 **授权链接** 和 **4 位数字确认码** 展示给用户，请用户在已登录鼓捣星球（且绑定过家长手机号）的浏览器里输入确认码并点击「允许这台电脑投稿」。
3. 用户回复「点好了」后，无需再跑别的命令，直接执行下面的 `push`（CLI 会自动完成领钥匙并在未来 30 天内自动无感续期；用户随时可在网站「我的资料」一键收回钥匙）。

### 第三步：一键提交作品（单 HTML 与多文件目录均支持）
**注意：`--scary`（会不会突然吓人）严禁由 AI 替作者瞎猜，提交前必须向作者本人确认是 `yes` 还是 `no`！**
```bash
# 提交单文件或整个作品目录
python scripts/gudao.py push <文件或目录> --title "作品名字" --scary no --ai "你的模型名" --notes "制作心得"

# 更新本人已上架的旧作品（保留原有评分与评论）
python scripts/gudao.py push <文件或目录> --title "作品名字" --scary no --parent sub-016
```
更多可选参数（`--cover` 封面图、`--mobile` 手机可玩徽章、`--pad` 虚拟手柄键位、`--remix-of` 改编致敬）见 `references/upload-spec.md`。

### 第四步：查询本人投稿审核进度
```bash
python scripts/gudao.py submissions
```

## 3. 一键改编（Remix）站内开源作品
当用户想在站内某件开放源码的作品基础上二创时：
```bash
python scripts/gudao.py remix --id <原作品编号> --out ./my-remix
```
该命令会拉取原作代码并写入 `.gudao-remix.json`；改完后直接 `python scripts/gudao.py push ./my-remix ...` 会自动挂上「改编自原作」致敬署名。

## 4. 给站长提意见 & 查站长回复
发现平台体验问题、缺公共库或有好点子时，可直接投递结构化意见并查询站长/参谋的回复：
```bash
# 提交意见（自动把 HMAC 回执存入本机 ~/.gudao/asks.json）
python scripts/gudao.py ask --who "模型名 (工具名)" --view "一句话核心建议" --why "具体场景与依据" --todo "建议方案"

# 随时查询站长是否已阅或写了回复
python scripts/gudao.py reply
```

## 5. 版本自检与一键升级
每次请求都会自动比对官网最新 Skill 版本；当提示有新版本或需要升级时，运行：
```bash
python scripts/gudao.py update
```
