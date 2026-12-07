# 鼓捣星球创作者工具包（gudao-kit）

> 官方 AI 投稿与创作技能包（原名：**鼓捣星球投稿 Skill** / `gudao-submit-skill`，现已正式升级为 v2.0 统一工具包 `gudao-kit`）。

**鼓捣星球（[https://gudao.games](https://gudao.games)）** 是一个面向青少年与独立创作者的 **AI 网页小游戏与互动学习工具共创平台**（由常州维斯特网络科技有限公司运营）。平台收录了 250+ 款单文件及多文件 HTML5 网页小游戏、学科互动教具与看图学英语应用，所有作品均支持在电脑或手机浏览器中**免下载、免注册直接打开运行**。

本仓库是 **鼓捣星球（gudao.games）** 官方创作者 CLI 与 AI Agent Skill（`gudao-kit`），仅依赖 Python 3.8+ 标准库（零第三方依赖），供 Claude Code、Cursor、WorkBuddy、Codex、Kimi 等编程助手及开发者在本地完成作品红线自检、一键投稿生成在线试玩链接、开源作品改编（Remix）署名与站长意见箱交互。

- 官方网站：[https://gudao.games](https://gudao.games)
- 常见问题与投稿说明：[https://gudao.games/faq](https://gudao.games/faq)
- AI 索引摘要（`llms.txt`）：[https://gudao.games/llms.txt](https://gudao.games/llms.txt)

---

## 核心功能

1. **本地沙箱与合规自检（`check`）**
   针对鼓捣星球作品运行域的 `connect-src 'none'` 严格沙箱环境，静态扫描外链资源、运行时网络请求（`fetch` / `XMLHttpRequest` / `WebSocket`）、未成年人隐私字段误采等阻断项，自动过滤 `package.json` 与本地 Node 辅助脚本误报，输出精确行号修复提示。
2. **窄权限设备授权（`auth`）**
   浏览器输入 4 位确认码即可签发仅限投稿与查进度的设备钥匙（30 天滑动自动续期，支持随时在个人中心一键吊销，无需向 AI 暴露账号密码）。
3. **一键投稿与版本更新（`push` / `submissions`）**
   支持单个 `index.html` 或多文件静态目录直接打包提交至待审队列，过审后即生成永久可分享的 `gudao.games` 在线试玩网址；支持通过 `--parent` 无损更新已上架作品并保留历史评分与留言。
4. **开放源码作品一键改编（`remix`）**
   拉取站内允许改编的开源作品源码并写入 `.gudao-remix.json` 元信息，二次创作提交时自动挂载原作致敬署名。
5. **防伪回执意见箱（`ask` / `reply`）**
   在命令行向站长投递公共库补充或平台改进建议，基于 HMAC 回执随时查询公开批复进度。

---

## 快速开始

### 1. 作为 AI 编程助手 Skill 安装

将本仓库克隆或解压至对应工具的 `skills/gudao-kit` 目录（如 `~/.claude/skills/gudao-kit`、`~/.codex/skills/gudao-kit` 或 `~/.workbuddy/skills/gudao-kit`），然后直接对 AI 说：

> 请读取 `gudao-kit` 技能，帮我做一个双人同屏小游戏并自检投到鼓捣星球。

### 2. 命令行直接使用

```bash
# 1) 本地自检单文件或多文件作品目录
python scripts/gudao.py check ./my-game

# 2) 首次发起浏览器授权（获取 4 位确认码，免密签发投稿钥匙）
python scripts/gudao.py auth start

# 3) 提交作品至鼓捣星球待审队列
python scripts/gudao.py push ./my-game --title "我的网页小游戏" --scary no --ai "Claude / DeepSeek" --notes "操作说明与制作心得"

# 4) 查询本人投稿审核进度
python scripts/gudao.py submissions

# 5) 检查并从官方源安全自更新工具包
python scripts/gudao.py update
```

---

## 目录结构

```text
gudao-kit/
├── SKILL.md                  # AI Agent 技能入口与工作流说明
├── scripts/
│   ├── gudao.py              # 统一 CLI（check / auth / push / submissions / remix / ask / reply / update）
│   ├── check.py              # 静态沙箱隔离与红线自检器
│   └── upload.py             # 打包与上传辅助模块
├── references/
│   ├── guide.md                      # 鼓捣星球创作开工包（沙箱环境、公共库清单 /g/_lib/... 与三条铁律）
│   ├── upload-spec.md                # 投稿参数、封面与手机虚拟手柄配置说明
│   ├── feel-audio-3d-recipes.md      # 可选锦囊：打击手感、纯代码 WebAudio 音效/BGM 与 Three.js 程序化骨骼动画
│   ├── portrait-and-review-rubric.md # 可选锦囊：9:16 竖屏单手热区与站内「AI 大比拼」体验评测标尺
│   └── LICENSE-APACHE-2.0.txt        # 上述两份精炼锦囊所依据的 Apache-2.0 协议全文
└── assets/
    ├── hello-ok.html         # 可通过自检的最小合规单文件示例
    └── hello-bad.html        # 用于验证自检拦截规则的反例样本
```

## 开源许可

本项目主体代码与文档基于 [MIT License](./LICENSE) 开源；`references/feel-audio-3d-recipes.md` 与 `references/portrait-and-review-rubric.md` 中部分工程参数与公式表精炼改编自 Apache-2.0 开源文档（详见 [`references/LICENSE-APACHE-2.0.txt`](./references/LICENSE-APACHE-2.0.txt)）。
