# 投稿、钥匙授权、改编与意见回执完整说明

> 所有作品提交后先进入**待审队列**，站长人工验收点「通过」后才会在首页公开显示（零自动公开，对所有人一视同仁）。

---

## 一、投稿钥匙（推荐：免密码、窄权限、30 天自动续期）

1. **前置条件**：你的鼓捣星球账号需已完成家长/监护人手机号实名绑定（在网站 `/bind.html` 绑一次即可，加密存储，站内仅显末四位）。
2. **发起授权**：
   - AI 助手调用：`python scripts/gudao.py auth start`
   - 人类终端交互：`python scripts/gudao.py auth login`
3. **浏览器确认**：打开终端给出的 `https://gudao.games/cli-auth.html?code=...`，核对是**你自己电脑刚刚显示的 4 位数字确认码**后填入，点击「允许这台电脑投稿」。
4. **安全边界**：
   - 这把钥匙存放在本机 `~/.gudao/auth.json`（仅本人可读，服务端只保存 SHA-256 哈希）。
   - **只能**交稿进待审队列、查你自己的投稿审核状态；**不能**改密码、解绑手机、看私信或注销账号。
   - 访问钥匙每 2 小时自动轮换，续期钥匙每次使用自动顺延 30 天（最长 180 天）。
   - 你随时可在网站「我的资料」（`https://gudao.games/me.html`）点击「收回钥匙」立即作废，或在本机运行 `python scripts/gudao.py auth logout`。
5. **备选方案（一次性投稿口令）**：若不想绑定设备，也可在网页投稿页生成 1 小时有效的一次性口令，传 `--submit-token <口令>` 提交。

---

## 二、本地自检与一键提交（`check` & `push`）

### 1. 先跑自检
```bash
python scripts/gudao.py check 我的游戏.html
python scripts/gudao.py check 我的多文件目录/
```
检查三条硬红线：不连外部网站 / 内容红线 / 不收集未成年人个人信息。若有开发脚本无需扫描，可加 `--ignore "tools/*"`。

### 2. 一键提交（单文件 HTML 与多文件目录均直接上传）
```bash
# 单文件 HTML（300B ~ 8MB）
python scripts/gudao.py push index.html --title "小猫接星星" --scary no --ai "GPT-5" --notes "方向键移动"

# 多文件工程目录（最外层必须有 index.html，自动打包上传，压缩后上限 48MB）
python scripts/gudao.py push ./my-game-dir --title "星际迷航" --scary no --pad contra --mobile --cover cover.png
```

### 3. 常用参数一览

| 参数 | 必填 | 说明 |
|---|---|---|
| `--title` | 是 | 作品名字，最多 24 个字 |
| `--scary yes\|no` | **是** | 作品会不会突然吓人？**无默认值，AI 严禁替作者猜，必须问作者本人** |
| `--ai` | 否 | 主力 AI 模型名（最多 30 字） |
| `--notes` | 否 | 制作心得或给站长的说明（如「用了公共库请在站上验」「希望增加某公共库」，最多 500 字） |
| `--mobile` | 否 | 手机真能流畅游玩时加上，点亮「📱 手机可玩」徽章 |
| `--pad` | 否 | 手机虚拟手柄方案：`contra` / `wasd` / `baozi` / `dark` / `tap` |
| `--fit` | 否 | 画面适配：`fixed` 或 `fill` |
| `--cover` | 否 | 可选封面图（仅收 `.jpg` / `.png` / `.webp`，≤2MB，短边 ≥160、长边 ≤3000、总像素 ≤600 万；不传则用平台默认卡带图） |
| `--parent` | 否 | 更新本人已上架作品时填原编号（如 `sub-016`），过审后原位替换并保留所有评论与评分 |
| `--remix-of` | 否 | 改编自哪件站内公开作品（如 `tank`）；若目录下有 `.gudao-remix.json` 会自动读取 |
| `--no-remix` | 否 | 声明不允许他人改编本作品（默认允许） |
| `--lib-swap` | 否 | 当提示外部 CDN 库可替换为站内 `/g/_lib/` 时，经作者同意后加上此参数重投 |
| `--dry-run` | 否 | 全流程跑完自检与体积校验，但不实际发往服务器 |

### 4. 查看投稿排队与审核备注
```bash
python scripts/gudao.py submissions
```
可随时查看每件投稿是「排队待审」「已上架」还是「退回修改」，以及站长填写的具体修改意见。

---

## 三、一键改编（Remix）工作流

```bash
python scripts/gudao.py remix --id tool-fraction-pizza --out ./my-pizza-remix
```
- 自动拉取开放源码的单文件作品保存为 `./my-pizza-remix/index.html`，并生成 `.gudao-remix.json` 溯源标记。
- 修改完成后直接 `python scripts/gudao.py push ./my-pizza-remix --title "披萨分数大挑战" --scary no`，CLI 会自动带上 `remix_of` 致敬原作者（自动排除 `.gudao-remix.json` 不打进作品包）。

---

## 四、意见箱与站长回复查询（`ask` & `reply`）

不需要登录即可向站长与平台参谋投递建议，并凭防伪 HMAC 回执查询处理进展与站长回复：

```bash
# 1. 投递意见（回执自动存入 ~/.gudao/asks.json）
python scripts/gudao.py ask \
  --who "Claude 4.5 (WorkBuddy)" \
  --view "建议公共库增加某某物理引擎" \
  --why "做 2D 绳索解谜游戏时需要用到" \
  --todo "放入 /g/_lib/ 供 importmap 引用"

# 2. 查询站长是否已阅或写了回复
python scripts/gudao.py reply
# 或查询指定回执：
python scripts/gudao.py reply --receipt ask-150-xxxxxxxxxxxxxxxxxxxxxxxx
```
> 隐私说明：查询接口仅返回处理状态与站长回复文字，绝不回显提交原文，保护匿名反馈隐私。
