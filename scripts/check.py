#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""鼓捣星球 · 开工前自检。

只检三条真不许:
  不许一 · 不连外部网站
  不许二 · 内容红线
  不许三 · 不许问真实姓名、学校、班级、手机号

**不检"是不是单文件"** —— 平台不限体量,多文件随便用。

用法:
    python check.py 我的游戏.html
    python check.py 我的作品目录\
    python check.py 目录 --json          # 机器读的输出

退出码: 0=可以传  1=有东西被拦住  2=用法不对
"""
import argparse
import bisect
import fnmatch
import json
import os
import re
import sys

# 1.1(2026-10-19,意见箱 seq 141):个人信息闸加「代码形状」误报出口,
#     拦住/提醒的输出里回显正则实际命中的那一小段。
VERSION = "1.1"


def _utf8_console():
    """Windows 上控制台默认是 GBK,中文会花屏。两边都掰成 UTF-8。"""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        except Exception:
            pass
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_utf8_console()

# 三条规矩的正式名字。findings 里的 rule 只能是这三个之一(外加"提醒")。
R_NET = "不许一 · 不连外部网站"
R_RED = "不许二 · 内容红线"
R_PRIV = "不许三 · 不问个人信息"
R_TIP = "顺手提醒"

TEXT_EXT = {".html", ".htm", ".xhtml", ".js", ".mjs", ".cjs", ".jsx", ".ts",
            ".css", ".svg", ".json", ".importmap"}
SKIP_DIRS = {".git", ".svn", "__pycache__", ".idea", ".vscode", ".DS_Store",
             "node_modules"}
# 开发用的清单文件:它们不会跟作品一起在浏览器里跑,里面全是 npm 源地址,
# 按外链报出来只会淹没真问题。
SKIP_FILES = {"package.json", "package-lock.json", "npm-shrinkwrap.json",
              "yarn.lock", "pnpm-lock.yaml", "bun.lockb",
              "tsconfig.json", "jsconfig.json", "composer.json", "composer.lock",
              ".eslintrc.json", ".prettierrc.json", "deno.json", "deno.lock"}

# Node 服务端脚本的特征。命中的文件**根本不在浏览器里跑**,
# 按「不连外部网站」去报它,报的是一个永远不会发生的问题。
#
# 2026-08-23 实测:扫「真理」报了 19 处违规,其中 9 处在 server_mp.js、
# server/index.js、_split.js 里 —— 那几个文件连线上都没传,
# 站上跑的只有一个 truth_survival.html。**一个 AI 照着这份报告去改,
# 会花大力气改一堆根本不影响作品的代码,而真正该改的那几处被淹在里面。**
#
# 为什么用内容特征而不是文件名:`server.js` 这种名字靠不住 ——
# 有人把服务端叫 app.js,也有人把游戏主循环叫 server.js。
# 而 require('fs') 和 module.exports 在浏览器里没有任何意义。
NODE_HINT = re.compile(
    r"""require\s*\(\s*['\"](?:fs|http|https|path|net|os|crypto|url|zlib|"""
    r"""child_process|worker_threads|express|ws|socket\.io)['\"]"""
    r"""|module\.exports\b"""
    r"""|\bprocess\.(?:exit|argv|cwd)\b"""
    r"""|\b__dirname\b|\b__filename\b""")
NODE_HINT_MIN = 2       # 两处以上才判;一处可能只是字符串里提了一嘴

# 这些开头的值本来就没在连网。
INLINE_OK = ("data:", "blob:", "#", "about:", "javascript:", "mailto:")
MAX_FILE = 8 * 1024 * 1024          # 单个文件读这么多就够了

# XML 命名空间不是网络请求,别误伤 SVG。
NS_OK = re.compile(r"^https?://(www\.)?w3\.org/", re.I)
# 本机地址不是"外部网站"。多半是说明文字里写的"怎么起本地服务器",
# 不该按外链拦 —— 但线上也连不上,所以还是提一句。
LOCALISH = re.compile(
    r"(?i)^(?:https?|wss?)://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d+)?")

EXTERNAL = re.compile(r"(?i)\b(?:https?|wss?|ftp):\s*//|^\s*//[a-z0-9]")

# ── 会去取东西的 HTML 属性 ──────────────────────────────────
LOAD_ATTRS = {"src", "href", "srcset", "imagesrcset", "poster", "data",
              "action", "formaction", "xlink:href", "manifest"}
ATTR_RE = re.compile(
    r"""(?is)\b(src|href|srcset|imagesrcset|poster|data|action|formaction|xlink:href|manifest)"""
    r"""\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>`]+))""")
TAG_BEFORE = re.compile(r"(?is)<\s*([a-z0-9-]+)[^<>]*$")
META_REFRESH = re.compile(
    r"""(?is)<\s*meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*>""")

HTML_COMMENT = re.compile(r"(?s)<!--.*?-->")
SCRIPT_BLOCK = re.compile(r"(?is)<script\b([^>]*)>(.*?)</script\s*>")
STYLE_BLOCK = re.compile(r"(?is)<style\b[^>]*>(.*?)</style\s*>")

CSS_URL = re.compile(r"""(?i)\burl\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))""")
CSS_IMPORT = re.compile(r"""(?i)@import\s+(?:url\(\s*)?(?:"([^"]*)"|'([^']*)')""")

# ── 运行时发请求的 JS ────────────────────────────────────────
JS_NET = [
    (re.compile(r"(?<![\w.$])fetch\s*\("), "fetch()"),
    (re.compile(r"(?<![\w.$])XMLHttpRequest\b"), "XMLHttpRequest"),
    (re.compile(r"(?<![\w.$])new\s+WebSocket\b"), "WebSocket"),
    (re.compile(r"(?<![\w.$])new\s+EventSource\b"), "EventSource"),
    (re.compile(r"(?<![\w.$])navigator\s*\.\s*sendBeacon\b"), "navigator.sendBeacon()"),
    (re.compile(r"(?<![\w.$])new\s+RTCPeerConnection\b"), "RTCPeerConnection"),
    (re.compile(r"(?<![\w.$])importScripts\s*\("), "importScripts()"),
]
JS_URL = re.compile(r"(?i)\b(?:https?|wss?):\s*//[^\s'\"`<>)]+")

# 允许连的联机中转地址。**默认 None —— 一个字都不松。**
#
# 这份 `check.py` 同时是发给孩子的开工包里那一份,
# **它对孩子的行为必须一个字不变**,所以这条只能由 `--allow-relay` 显式打开,
# 而那个旗子只有 `work_edit.py` 在推平台自己放行过的作品时才会带。
#
# 开着的时候**只松一个口**:`new WebSocket` 连**正好这个地址**。
# fetch / XMLHttpRequest / EventSource / sendBeacon / RTCPeerConnection /
# importScripts **一个都不松** —— 那些没有一个是联机需要的。
ALLOW_RELAY = None


def relay_allowed(clean, m):
    """这一处 `new WebSocket(` 是不是连那个放行的中转。

    看两样,都要对:

        文件里出现了**正好那个地址**的字面量
        这次调用的参数,要么就是那个字面量,要么是个标识符,
        而那个标识符在文件里是从那个字面量来的

    参数是别的东西(拼出来的、从外面传进来的)一律不放行 ——
    **看不出它连哪儿,就当它连的是别处。**
    """
    if not ALLOW_RELAY or ALLOW_RELAY not in clean:
        return False
    tail = clean[m.end():m.end() + 200]
    arg = tail.split("(", 1)[-1].strip() if "(" in tail else ""
    if arg[:1] in ("'", '"'):
        return arg[1:1 + len(ALLOW_RELAY)] == ALLOW_RELAY
    name = re.match(r"[A-Za-z_$][\w$]*", arg)
    if not name:
        return False
    # 那个名字得是从这个字面量来的:`NAME = ... 'URL'`(中间允许 `x ||` 之类)
    assign = re.search(r"(?<![\w$])" + re.escape(name.group(0)) + r"\s*=[^;\n]*"
                       + re.escape(ALLOW_RELAY), clean)
    return bool(assign)

# ── 个人信息 ────────────────────────────────────────────────
# 这几个词单独出现可能只是剧情("学校在山那边"),所以旁边有输入框才算拦。
PRIV_SOFT = ["真实姓名", "真名", "身份证", "学校", "班级", "家庭住址", "家庭地址",
             "手机号", "电话号码", "联系电话", "家长电话", "监护人", "户口"]
PRIV_HARD = [
    # 每行第三样是 exit_ok:这次命中允不允许走「代码形状」误报出口(见下面
    # DATA_ATTR_RE 那段)。自带意图词的两条(加我vx / 加我微信)命中即有
    # 留言意图,不走出口 —— 那正是它们存在的意义。
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "看着像一个手机号", True),
    (re.compile(r"[qQ][qQ]\s*[:：]?\s*\d{5,12}"), "看着像一个 QQ 号", True),
    # 微信号。2026-09-11 收窄(《矛与盾:战圣 β0.1》被「vx: velocity」误退回):
    #   · 微信 / weixin / wechat / 威信 是强信号,**原样保留,一个字没动**;
    #   · vx 从强信号里拿出来单独一条:必须 (a) 前面不是字母/数字/下划线
    #     (堵住 <g id="node-vx8Kd92mQ">、data-key="avx7Hs2Ke" 这类),
    #     (b) 同一行前面 16 个字里有留联系方式的意图词(加我/私我/联系我/找我/我的)。
    #     「vx: velocity」「this.vx: velocity.x」「enemy.vx *= 0.98」这类
    #     游戏代码从此不中 —— vx 是横向速度的通用写法,不是联系方式。
    #   ⛔ 只往窄里收:强信号那四个词的行为一个字没变。
    (re.compile(r"(?:微信|weixin|wechat|威信)\s*[:：]?\s*[A-Za-z0-9_-]{5,}"), "看着像一个微信号", True),
    (re.compile(r"(?i)(?:加我|私我|联系我|找我|我的)[^\n]{0,16}(?<![A-Za-z0-9_])vx\s*[:：]?\s*[A-Za-z0-9_-]{5,}"), "看着像一个微信号", False),
    # 2026-10-19(seq 141 复核时补的一条窄口,**只加拦不加放**):
    # 意图词在**后面**的广告没被上一条够到 ——「vx: abc_12345 加我」。
    # 收得很紧:必须带冒号(裸 vx xxx 加我证据不足),意图词只认
    # 加我/私我/联系我/找我 这四个动作词(不认「我的」——「vx: speedX 我的
    # 横向速度」这种正常代码注释会撞)。上不封顶的红线一个没松。
    (re.compile(r"(?i)(?<![A-Za-z0-9_])vx\s*[:：]\s*[A-Za-z0-9_-]{5,}[^\n]{0,16}(?:加我|私我|联系我|找我)"), "看着像一个微信号", False),
    (re.compile(r"(?:加|私|联系)\s*我\s*(?:的)?\s*(?:微信|扣扣|qq|QQ)"), "在留联系方式", False),
    # 身份证:18 位里第 7~14 位是出生日期。**必须连日期一起对**,不能只数长度。
    #
    # 2026-08-29 撞出来的:五子棋的 AI 开局库里有一串 `775557676587863673a29454`,
    # 前 18 位刚好全是数字 —— 那是棋盘坐标,不是证件号。
    # **一件验收全过、线上也早就传上去的作品,卡在这个闸门上推不动。**
    #
    # 加上日期约束后 `775557676587863673` 的「月份」是 86,直接不成立;
    # 真证件号 `110101199003076515`(1990-03-07)照样拦。
    # ⛔ 只往窄里收,不往宽里放:年份仍然从 1800 认到 2099,月日仍然认满范围。
    #    再往外扩就是拿儿童站的红线换方便 —— 和上面「开房」那条一个道理。
    (re.compile(r"(?<!\d)\d{6}(?:18|19|20)\d\d(?:0[1-9]|1[0-2])"
                r"(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"), "看着像一个身份证号", True),
]

# ── 代码形状误报出口(2026-10-19,意见箱 seq 141)─────────────────
# 一次正常投稿被「看着像一个微信号」拦下,命中的是编辑器生成的随机
# 节点 id(data-page-node-id="HvDvxFjgxcsiziDVhhRaCp")和速度分量
# `vx: -Math.cos(ang) * …`。这两处已由 2026-09-11 的 vx 收窄堵住
# (前者撞 lookbehind,后者没有意图词),但同形状的误报还会从
# 强信号词里长出来:随机 id 的值里含 wechat、对象字面量拿 wechat 当键名……
#
# 这两条出口把**代码形状**的命中降成提醒:
#   ① 命中落在 data-* 属性值里 —— 节点 id、埋点键是随机串,天然长得
#     像账号,却几乎从来不是留言;
#   ② 命中那一行是代码(有 const/let/var/function),或命中正好是
#     对象字面量的键位置(`标识符:` 前面紧挨 { , ( [)。
#
# 原则:**宁漏判,不误拦。** 拦错的代价是作者对着一条看不见的规则乱删
# 真功能;放错的代价有限 —— 投稿是先审后发,降级成提醒后仍然摆在
# 作者和审核的人眼前,不是无声放行。
#
# 范围:只对没有意图词锚着的形状命中生效(exit_ok 那一位)。vx 两条
# 自己带「加我/私我」意图词,命中即有留言意图,不走这个出口。
DATA_ATTR_RE = re.compile(
    r"""(?is)\bdata-[a-z][\w.-]*\s*=\s*(?:"([^"]*)"|'([^']*)')""")
CODE_LINE_RE = re.compile(r"\b(?:const|let|var|function)\s")


def _code_shaped(text, m, attr_spans):
    """这次命中是不是代码形状。是,就降成提醒,不拦。"""
    a, b = m.span()
    for s, e in attr_spans:
        if s <= a and b <= e:
            return True                      # ① data-* 属性值里
    line_start = text.rfind("\n", 0, a) + 1
    line_end = text.find("\n", a)
    if line_end < 0:
        line_end = len(text)
    if CODE_LINE_RE.search(text[line_start:line_end]):
        return True                          # ② 这一行是代码
    # ② 对象字面量的键位置:命中以 `标识符:` 开头,往前跳过本标识符和
    #   空白,紧挨着的是 { , ( [ —— 键名撞词是巧合,值多半是坐标/配置。
    #   往回走只认 ASCII 标识符字符:str.isalnum() 对汉字也返回 True,
    #   「(加我微信：…」这种散文会被它一路穿过去,正好放走广告。
    if re.match(r"[A-Za-z_$][\w$]*\s*:", m.group(0)):
        ident = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_$"
        i = a - 1
        while i >= 0 and text[i] in ident:
            i -= 1
        while i >= 0 and text[i] in " \t\r\n":
            i -= 1
        if i >= 0 and text[i] in "{,([":
            return True
    return False


INPUTISH = re.compile(
    r"(?i)(<\s*input\b|<\s*textarea\b|placeholder\s*=|contenteditable|"
    r"(?<![\w.$])prompt\s*\(|请输入|请填写|请填|输入你的|告诉我你的)")

# ── 内容红线的关键词提示 ────────────────────────────────────
# 关键词判不了内容,所以这一组一律只提醒,不拦(除了 BAD 那几个)。
RED_HINTS = [
    ("血腥暴力", ["血浆", "断肢", "虐杀", "自残", "肢解", "割喉", "爆头特写"]),
    ("色情低俗", ["色情", "裸露", "脱衣", "擦边", "性暗示"]),
    ("赌博与诱导消费", ["赌场", "老虎机", "轮盘赌", "抽卡", "氪金", "充值",
                        "支付宝", "微信支付", "付款码", "扫码支付", "收款"]),
    ("广告与导流", ["二维码", "加我领", "私聊我", "关注公众号"]),
    ("违法与政治敏感", ["自己画的中国地图", "手绘中国地图"]),
]
# 这几个词照搬 server.py 的 BAD_WORDS —— 站上别处已经在挡了,这里也挡。
BAD_WORDS = ("操你", "傻逼", "煞笔", "沙比", "去死", "杀了你", "约炮", "裸聊",
             "开房", "援交", "毒品", "赌博网", "菠菜网", "代开发票")
HORROR = ["恐怖", "惊悚", "jump scare", "jumpscare", "吓死", "鬼屋", "尖叫", "闹鬼"]

# 「开房」是**纯子串**匹配,会吃掉正常中文:「离**开房**间」「打**开房**门」。
#
# 2026-08-25 撞出来的:方块兄弟的原件里有一句「队友已离开房间」——
# **一件在线上跑了很久的作品,拿闸门一检过不了。**
#
# 判法:`开房` 前面紧挨着的那个字如果是下面这一类动词,说明那个「开」归前面的词,
# 不算命中。**「开房」「开房间」单独出现仍然拦,一个字都不放松** ——
# 再往外扩就是拿儿童站的红线换方便。
VERB_BEFORE_KAI = set(
    "离打走放分挪移推拉掀翻揭散摊展避躲让闪错岔甩"
    "抛撇丢拨扒撬砸劈锯撕扯拆掰拧旋断解松张睁绽敞切割剪裂")


def bad_word_hit(text, word, pos):
    """这一处命中算不算数。**只有「开房」需要看上下文**,别的词一律算。"""
    if word != "开房" or pos == 0:
        return True
    return text[pos - 1] not in VERB_BEFORE_KAI

# ── 环境提醒(永远不拦) ──────────────────────────────────────
TIP_MODAL = re.compile(r"(?<![\w.$])(alert|confirm|prompt)\s*\(")
# 2026-09-11:《牙仙子》栽在这上面 —— 站长那台 Windows 装了通用数字化仪驱动,
# navigator.maxTouchPoints=10(实际没有触摸屏,pointer:coarse=false),游戏据此
# 认定是触屏、跳过鼠标锁定,视角完全不能转。只提醒,不拦。
TIP_MAXTOUCH = re.compile(r"navigator\s*\.\s*maxTouchPoints")
TIP_CANVASKEY = re.compile(
    r"(?is)\bcanvas\w*\s*\.\s*addEventListener\s*\(\s*['\"]key(down|up|press)")


class Finding(object):
    def __init__(self, level, rule, path, line, snippet, what, fix, kind="",
                 matched=""):
        self.kind = kind            # 内部标记,用来去掉同一行的重复报告
        self.level = level          # "stop" 拦住 / "tip" 提醒
        self.rule = rule
        self.path = path
        self.line = line
        self.snippet = snippet
        self.what = what
        self.fix = fix
        # 正则实际命中的那一小段(snippet 是整行;压缩过的代码一行几千字符,
        # 让作者盯着整行猜匹配规则等于没说)。不适用此条的留空。
        self.matched = matched

    def as_dict(self):
        return {"level": self.level, "rule": self.rule, "file": self.path,
                "line": self.line, "snippet": self.snippet,
                "matched": self.matched,
                "what": self.what, "fix": self.fix}


def line_index(text):
    return [m.start() for m in re.finditer("\n", text)]


def line_of(idx, pos):
    return bisect.bisect_right(idx, pos) + 1


def cut(text, pos, span=110):
    a = text.rfind("\n", 0, pos) + 1
    b = text.find("\n", pos)
    if b < 0:
        b = len(text)
    s = text[a:b].strip()
    if len(s) > span:
        rel = pos - a
        s = "…" + s[max(0, rel - span // 2):rel + span // 2] + "…"
    return s


def clip(s, n=48):
    """命中片段回显给作者看时的截断 —— 片段本身可能很长,别刷屏。"""
    s = str(s)
    return s if len(s) <= n else s[:n] + "…"


def blank_out(text, pattern):
    """把匹配到的内容换成等长空白,行号不动。"""
    def rep(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    return pattern.sub(rep, text)


def strip_js_comments(text):
    out = []
    i, n = 0, len(text)
    mode = None            # None / "//" / "/*" / "'" / '"' / "`"
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if mode is None:
            if c == "/" and nxt == "/":
                mode, i = "//", i + 2
                out.append("  ")
                continue
            if c == "/" and nxt == "*":
                mode, i = "/*", i + 2
                out.append("  ")
                continue
            if c in "'\"`":
                mode = c
            out.append(c)
            i += 1
        elif mode == "//":
            if c == "\n":
                mode = None
                out.append(c)
            else:
                out.append(" ")
            i += 1
        elif mode == "/*":
            if c == "*" and nxt == "/":
                mode, i = None, i + 2
                out.append("  ")
                continue
            out.append(c if c == "\n" else " ")
            i += 1
        else:                                   # 字符串里面
            if c == "\\":
                out.append(text[i:i + 2])
                i += 2
                continue
            if c == mode:
                mode = None
            out.append(c)
            i += 1
    return "".join(out)


# ══════════════════════════════════════════════════════════════
#  不许一 · 不连外部网站
# ══════════════════════════════════════════════════════════════
# **这里绝不再写"现有哪几个库"。**
#
# 2026-08-24 出过事:这句原文是「(现有 Babylon.js 6.49.0)」—— 那是库里只有 Babylon
# 时写的。后来陆续加到 12 个(three.js、pixi、phaser、matter-js、cannon-es、gsap、
# howler、tone、p5、lil-gui、canvas-confetti…),**而这句话没人改过**。
# 于是一个用 three.js 的孩子被它告知"站里只有一个 b 开头的 js",他和我们都信了,
# 白折腾一轮。**文档不会因为过期而变红,只有拿着它真走一遍的人才发现得了。**
#
# 修法不是"把 12 个名字写进来"(那只是把过期时间往后推),
# 而是**不在这儿枚举** —— 指向那份自己会更新的清单。
# 同一个道理见「投稿口令那句文案不写死上限数字」。
LIB_HINT = ("公共库在 /g/_lib/,**清单看 /kit.txt 第 2 节**(或 /g/_lib/README.txt)——\n"
            "     里面有 three.js、Babylon.js、pixi、phaser 等十几个,**先去看一眼再说没有**。\n"
            "     真没有的库**可以让我们加进去** —— 别放弃用库。\n"
            "     也可以把库文件下下来放进作品目录,用相对路径引。")


def scan_external_attr(text, path, idx, out):
    for m in ATTR_RE.finditer(text):
        attr = m.group(1).lower()
        val = (m.group(2) or m.group(3) or m.group(4) or "").strip()
        if not val or val.lower().startswith(INLINE_OK):
            continue
        if not EXTERNAL.search(val) or NS_OK.match(val):
            continue
        lo = max(0, m.start() - 400)
        head = TAG_BEFORE.search(text[lo:m.start()])
        tag = (head.group(1).lower() if head else "?")
        if tag == "a" and attr == "href":
            what = "这是个跳到站外的链接。作品里不许留外部链接(也是「广告与导流」那条红线)。"
            fix = "要给出处就用纯文字写出来,别做成能点的链接。"
        else:
            what = ("这里要去外部网站取东西。作品跑在 CSP `default-src 'none'` 底下,"
                    "浏览器会直接拦掉 —— 线上就是白屏或者没图。")
            fix = LIB_HINT
        level = "stop"
        if LOCALISH.match(val):
            level, what = "tip", ("指向本机地址(localhost)。不算连外部网站,"
                                  "但传上去之后这台机器不存在,线上取不到。")
            fix = "改成相对路径,或者内联进来。"
        out.append(Finding(level, R_NET, path, line_of(idx, m.start()),
                           cut(text, m.start()), what, fix))
    for m in META_REFRESH.finditer(text):
        if EXTERNAL.search(m.group(0)) and not NS_OK.search(m.group(0)):
            out.append(Finding("stop", R_NET, path, line_of(idx, m.start()),
                               cut(text, m.start()),
                               "这行会把页面自动跳到外部网站去。",
                               "把要说的话直接写在页面里。"))


def scan_external_css(text, path, idx, out, base_off=0, whole=None):
    whole = text if whole is None else whole
    for rx in (CSS_URL, CSS_IMPORT):
        for m in rx.finditer(text):
            vals = [g for g in m.groups() if g]
            val = (vals[0] if vals else "").strip()
            if not val or val.lower().startswith(INLINE_OK):
                continue                       # data: URI 里的 xmlns 不是请求
            if not EXTERNAL.search(val) or NS_OK.match(val):
                continue
            pos = base_off + m.start()
            out.append(Finding(
                "stop", R_NET, path, line_of(idx, pos), cut(whole, pos),
                "样式里引了外部网站的东西(字体或图片),CSP 会拦掉。",
                "字体下下来内联成 @font-face + base64,或者直接用系统字体;"
                "图片放进作品目录或内联成 data: URI。"))


def scan_external_js(code, path, idx, out, base_off=0, whole=None):
    whole = code if whole is None else whole
    clean = strip_js_comments(code)
    # 先报"发请求"(信息量大),再报"写了外部网址"。同一行两条会在收尾时去重。
    for rx, name in JS_NET:
        for m in rx.finditer(clean):
            if name == "WebSocket" and relay_allowed(clean, m):
                continue                       # 平台自己放行过的联机中转
            pos = base_off + m.start()
            # **CSP 是按件定的,不是全站一个值** —— 这一句原来写死成
            # 「作品的 CSP 是 connect-src 'none'」,2026-08-25 之后不成立了:
            # `server.py` 的 `WORKS_CONNECT` 里有名字的那几件各有各的值。
            out.append(Finding(
                "stop", R_NET, path, line_of(idx, pos), cut(whole, pos),
                "用了 %s。这件作品的 CSP 里 `connect-src` 没给它开口子 —— "
                "**请求发不出去**,连同源的也不行。" % name,
                "要用的数据直接写进代码里(内联 JSON、js 常量、data: URI),"
                "别在运行时去取。\n"
                "     想做排行榜或联机,跟我们聊 —— 联机现在有平台自己的中转了,"
                "但要一件一件放行。", "js_net"))
    for m in JS_URL.finditer(clean):
        if NS_OK.match(m.group(0)):
            continue
        if ALLOW_RELAY and m.group(0) == ALLOW_RELAY:
            continue                           # 同上:放行过的中转地址
        pos = base_off + m.start()
        if LOCALISH.match(m.group(0)):
            out.append(Finding(
                "tip", R_NET, path, line_of(idx, pos), cut(whole, pos),
                "写了一个本机地址(localhost)。不算连外部网站,"
                "多半是说明文字 —— 只是提醒一句:线上没有这台机器。",
                "确认它只是印出来给人看的,没真去连。", "js_url"))
            continue
        out.append(Finding(
            "stop", R_NET, path, line_of(idx, pos), cut(whole, pos),
            "代码里写了一个外部网址。运行时去连它会被 CSP 拦掉。",
            LIB_HINT, "js_url"))


# ══════════════════════════════════════════════════════════════
#  不许三 · 个人信息
# ══════════════════════════════════════════════════════════════
def scan_privacy(text, path, idx, out):
    # data-* 属性值整体扫一遍(每个文件一次),命中落在值里就走出口。
    attr_spans = [(m.start(1) if m.group(1) is not None else m.start(2),
                   m.end(1) if m.group(1) is not None else m.end(2))
                  for m in DATA_ATTR_RE.finditer(text)]
    for rx, what, exit_ok in PRIV_HARD:
        for m in rx.finditer(text):
            if exit_ok and _code_shaped(text, m, attr_spans):
                # 宁漏判不误拦:代码形状只提醒。作者看得见,审核也看得见。
                out.append(Finding(
                    "tip", R_PRIV, path, line_of(idx, m.start()), cut(text, m.start()),
                    what + " —— 不过它落在代码形状里(data-* 属性值、"
                    "对象字面量键或代码行),多半不是联系方式,不拦。",
                    "真是留给玩家的联系方式就删掉;是代码就别管它。",
                    matched=m.group(0)))
                continue
            out.append(Finding(
                "stop", R_PRIV, path, line_of(idx, m.start()), cut(text, m.start()),
                what + "。站上是小孩,作品里不能出现联系方式或证件号。",
                "删掉。要区分玩家就用昵称,存在 localStorage 里。",
                matched=m.group(0)))
    for w in PRIV_SOFT:
        for m in re.finditer(re.escape(w), text):
            near = text[max(0, m.start() - 200): m.start() + 200]
            if INPUTISH.search(near):
                out.append(Finding(
                    "stop", R_PRIV, path, line_of(idx, m.start()), cut(text, m.start()),
                    "旁边有输入框,看起来是在问「%s」。未成年人的这些信息不能收。" % w,
                    "换成昵称:「随便取个名字就行」,而且只存 localStorage。",
                    matched=m.group(0)))
            else:
                out.append(Finding(
                    "tip", R_PRIV, path, line_of(idx, m.start()), cut(text, m.start()),
                    "出现了「%s」。只是剧情文字就没事,别真去问玩家要就行。" % w,
                    "确认一下这里没有让人填。", matched=m.group(0)))


# ══════════════════════════════════════════════════════════════
#  不许二 · 内容红线
# ══════════════════════════════════════════════════════════════
def scan_redline(text, path, idx, out, horror_seen):
    for w in BAD_WORDS:
        for m in re.finditer(re.escape(w), text, re.I):
            if not bad_word_hit(text, w, m.start()):
                continue
            out.append(Finding(
                "stop", R_RED, path, line_of(idx, m.start()), cut(text, m.start()),
                "出现了「%s」。这个站上很多是小学生。" % w,
                "换个说法。"))
    for cat, words in RED_HINTS:
        for w in words:
            m = re.search(re.escape(w), text, re.I)
            if m:
                out.append(Finding(
                    "tip", R_RED, path, line_of(idx, m.start()), cut(text, m.start()),
                    "出现了「%s」,可能碰到红线里的「%s」。" % (w, cat),
                    "关键词判不了内容,自己看一眼:"
                    "你敢不敢让一个二年级的小孩没人陪着点开它。"))
                break
    if not horror_seen[0]:
        for w in HORROR:
            m = re.search(re.escape(w), text, re.I)
            if m:
                horror_seen[0] = True
                out.append(Finding(
                    "tip", R_RED, path, line_of(idx, m.start()), cut(text, m.start()),
                    "看着像恐怖向。**恐怖不禁**,站上就有三部,但必须提前打招呼。",
                    "上传时在说明里写一句「这是恐怖向」。"
                    "看着无害玩到一半突然吓人 —— 那个会下架。"))
                break


# ══════════════════════════════════════════════════════════════
#  顺手提醒(永远不拦)
# ══════════════════════════════════════════════════════════════
def scan_tips(code, path, idx, out, base_off=0, whole=None, seen=None):
    whole = code if whole is None else whole
    clean = strip_js_comments(code)
    m = TIP_MODAL.search(clean)
    if m and "modal" not in seen:
        seen.add("modal")
        pos = base_off + m.start()
        out.append(Finding(
            "tip", R_TIP, path, line_of(idx, pos), cut(whole, pos),
            "用了 %s()。作品跑在没开 allow-modals 的 iframe 里 —— "
            "这三个会被**静默吞掉**,不报错,就是什么也不发生。" % m.group(1),
            "自己画一个 div 当提示框。"))
    m = TIP_CANVASKEY.search(clean)
    if m and "canvaskey" not in seen:
        seen.add("canvaskey")
        pos = base_off + m.start()
        out.append(Finding(
            "tip", R_TIP, path, line_of(idx, pos), cut(whole, pos),
            "键盘事件挂在 canvas 上了。手机虚拟手柄和 Xbox 手柄的按键是 "
            "dispatch 到 document 上的 —— 电脑上好好的,手机上按了没反应。",
            "改成 document.addEventListener('keydown', …) 或者挂在 window 上。"))
    m = TIP_MAXTOUCH.search(clean)
    if m and "maxtouch" not in seen:
        seen.add("maxtouch")
        pos = base_off + m.start()
        out.append(Finding(
            "tip", R_TIP, path, line_of(idx, pos), cut(whole, pos),
            "拿 navigator.maxTouchPoints 判「是不是触屏」会误判:Windows 装了"
            "通用数字化仪驱动就报 10 个触点,**哪怕根本没有触摸屏**。"
            "2026-09-11 一件作品就栽在这上面 —— 那台机器实测 "
            "maxTouchPoints=10、pointer:coarse=false,游戏据此认定是触屏、"
            "跳过鼠标锁定,结果视角完全不能转。",
            "改用 window.matchMedia('(pointer: coarse)').matches 判触屏。"))


# ══════════════════════════════════════════════════════════════
def scan_text(path, raw, out, horror_seen, tip_seen):
    ext = os.path.splitext(path)[1].lower()
    idx = line_index(raw)
    if ext in (".html", ".htm", ".xhtml", ".svg"):
        body = blank_out(raw, HTML_COMMENT)
        scan_external_attr(body, path, idx, out)
        for m in STYLE_BLOCK.finditer(body):
            scan_external_css(m.group(1), path, idx, out, m.start(1), body)
        for m in SCRIPT_BLOCK.finditer(body):
            scan_external_js(m.group(2), path, idx, out, m.start(2), body)
            scan_tips(m.group(2), path, idx, out, m.start(2), body, tip_seen)
        # 行内 style="" 里的 url():把已经查过的 script/style 块挖空,免得报两遍
        rest = blank_out(blank_out(body, SCRIPT_BLOCK), STYLE_BLOCK)
        scan_external_css(rest, path, idx, out, 0, body)
    elif ext == ".css":
        scan_external_css(raw, path, idx, out, 0, raw)
    elif ext in (".js", ".mjs", ".cjs", ".jsx", ".ts"):
        scan_external_js(raw, path, idx, out, 0, raw)
        scan_tips(raw, path, idx, out, 0, raw, tip_seen)
    elif ext in (".json", ".importmap"):
        for m in JS_URL.finditer(raw):
            if NS_OK.match(m.group(0)):
                continue
            out.append(Finding(
                "stop", R_NET, path, line_of(idx, m.start()), cut(raw, m.start()),
                "这份数据里写了外部网址(importmap 指到站外也算)。",
                LIB_HINT))
    scan_privacy(raw, path, idx, out)
    scan_redline(raw, path, idx, out, horror_seen)


def collect(target, ignore=()):
    files, skipped, devfiles, nodefiles = [], [], [], []
    if os.path.isfile(target):
        return [target], [], [], []
    for root, dirs, names in os.walk(target):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for n in sorted(names):
            p = os.path.join(root, n)
            rel = os.path.relpath(p, target).replace(chr(92), "/")
            if os.path.splitext(n)[1].lower() not in TEXT_EXT:
                continue
            if n.lower() in SKIP_FILES:
                devfiles.append(rel)
                continue
            if any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(n, pat)
                   for pat in ignore):
                devfiles.append(rel)
                continue
            try:
                if os.path.getsize(p) > MAX_FILE:
                    skipped.append(p)
                    continue
            except OSError:
                continue
            # Node 服务端脚本不在浏览器里跑,按外链报它等于报一个永远
            # 不会发生的问题。只看前 40KB —— 服务端特征都挤在开头那一片。
            if os.path.splitext(n)[1].lower() in ('.js', '.mjs', '.cjs', '.ts'):
                try:
                    with open(p, 'rb') as fh:
                        head = fh.read(40 * 1024).decode('utf-8', 'replace')
                    if len(NODE_HINT.findall(head)) >= NODE_HINT_MIN:
                        nodefiles.append(rel)
                        continue
                except OSError:
                    pass
            files.append(p)
    return files, skipped, devfiles, nodefiles


def read_text(p):
    with open(p, "rb") as f:
        raw = f.read(MAX_FILE)
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def run(target, ignore=()):
    files, skipped, devfiles, nodefiles = collect(target, ignore)
    out, horror_seen, tip_seen = [], [False], set()
    total = 0
    for p in files:
        try:
            raw = read_text(p)
        except OSError:
            continue
        total += len(raw.encode("utf-8", "ignore"))
        rel = os.path.relpath(p, target if os.path.isdir(target) else os.path.dirname(target) or ".")
        scan_text(rel if os.path.isdir(target) else os.path.basename(p),
                  raw, out, horror_seen, tip_seen)
    return files, skipped, devfiles, nodefiles, out, total


def tidy(findings):
    """同一处别报两遍。
    - 完全一样的(规矩+文件+行+说法)只留一条
    - 同一行既报了"发请求"又报了"写了外部网址"的,只留前者
    """
    net_lines = set((f.path, f.line) for f in findings if f.kind == "js_net")
    seen, out = set(), []
    for f in findings:
        if f.kind == "js_url" and (f.path, f.line) in net_lines:
            continue
        k = (f.rule, f.path, f.line, f.what)
        if k in seen:
            continue
        seen.add(k)
        out.append(f)
    return out


def dedupe(findings, cap=6):
    """同一条规矩在同一个文件里报太多次没意义,每(规矩,文件)最多留 cap 条。"""
    seen, kept, more = {}, [], {}
    for f in findings:
        k = (f.rule, f.path, f.what[:24])
        seen[k] = seen.get(k, 0) + 1
        if seen[k] <= cap:
            kept.append(f)
        else:
            more[k] = more.get(k, 0) + 1
    return kept, sum(more.values())


def human(target, files, skipped, devfiles, nodefiles, findings, total):
    findings = tidy(findings)
    stops = [f for f in findings if f.level == "stop"]
    tips = [f for f in findings if f.level == "tip"]
    stops, more_s = dedupe(stops)
    tips, more_t = dedupe(tips, 3)
    w = sys.stdout.write
    w("\n鼓捣星球 · 开工前自检 v%s\n" % VERSION)
    w("看的是: %s\n" % target)
    w("检了 %d 个文件,%.1f KB。只检三条:不连外部网站 / 内容红线 / 不问个人信息\n"
      % (len(files), total / 1024.0))
    if skipped:
        w("(跳过 %d 个超过 8MB 的文件,太大了没读)\n" % len(skipped))
    if devfiles:
        w("(跳过 %d 个开发用文件,它们不跟作品一起在浏览器里跑: %s%s)\n"
          % (len(devfiles), "、".join(devfiles[:3]),
             " 等" if len(devfiles) > 3 else ""))
    if nodefiles:
        # 说清跳了哪几个、凭什么跳 —— 万一判错了,人得能一眼看出来推翻它。
        w("(跳过 %d 个 Node 服务端脚本 —— 它们在服务器上跑,不在浏览器里跑,\n"
          "  按「不连外部网站」报它们,等于报一个永远不会发生的问题:%s%s)\n"
          % (len(nodefiles), "、".join(nodefiles[:4]),
             " …" if len(nodefiles) > 4 else ""))
        w("  依据:文件里出现了 require('fs') / module.exports / __dirname\n"
          "  这类只在 Node 里才有意义的写法(至少两处)。\n"
          "  **判错了的话**(那个文件其实在浏览器里跑),单独检它:\n"
          "  python check.py <那个文件>\n")
    w("\n")

    if stops:
        w("━━━ 拦住 %d 处 —— 这些不改传不上去 ━━━\n\n" % (len(stops) + more_s))
        for i, f in enumerate(stops, 1):
            w("%d. [%s]  %s 第 %d 行\n" % (i, f.rule, f.path, f.line))
            w("   > %s\n" % f.snippet)
            # 2026-10-19(seq 141):把正则实际命中的那一小段亮出来,
            # 别让作者盯着整行猜规则 —— 猜错的代价是为过检乱删真功能。
            if f.matched:
                w("   命中: 「%s」\n" % clip(f.matched))
            w("   怎么回事: %s\n" % f.what)
            w("   怎么改:   %s\n\n" % f.fix)
        if more_s:
            w("   (同类的还有 %d 处,先把上面这些改了再跑一遍)\n\n" % more_s)
    if tips:
        w("━━━ 顺手提醒 %d 处 —— 不影响上传 ━━━\n\n" % (len(tips) + more_t))
        for i, f in enumerate(tips, 1):
            w("%d. [%s]  %s 第 %d 行\n" % (i, f.rule, f.path, f.line))
            w("   > %s\n" % f.snippet)
            if f.matched:
                w("   命中: 「%s」\n" % clip(f.matched))
            w("   %s\n" % f.what)
            w("   %s\n\n" % f.fix)
        if more_t:
            w("   (同类的还有 %d 处)\n\n" % more_t)

    if stops:
        w("结论: 先改上面那 %d 处,改完再跑一遍。\n\n" % (len(stops) + more_s))
    else:
        w("结论: 三条都过了,可以传。\n")
        w("      下一步 -> python upload.py --file <入口html> --title \"作品名字\"\n")
        w("      (多文件的用 --pack <目录>,见《上传.md》)\n\n")
    return 1 if stops else 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="鼓捣星球 · 开工前自检(只检三条真不许)")
    ap.add_argument("target", help="一个 html 文件,或者一整个作品目录")
    ap.add_argument("--json", action="store_true", help="输出 JSON,给别的程序读")
    ap.add_argument("--ignore", action="append", metavar="MODE",
                    help="不检这些文件(可以写多遍),例如 --ignore tools/* "
                         "—— 开发脚本、服务端代码用它排掉")
    ap.add_argument("--allow-relay", metavar="URL", default=None,
                    help="放行连这个联机中转的 WebSocket。**默认不开** —— "
                         "只有平台在 server.py 的 WORKS_CONNECT 里放行过的作品才带它。"
                         "开了也只松这一个口,fetch/XHR/RTCPeerConnection 照旧全拦")
    a = ap.parse_args(argv)
    global ALLOW_RELAY
    ALLOW_RELAY = a.allow_relay or None
    if not os.path.exists(a.target):
        sys.stderr.write("找不到: %s\n" % a.target)
        return 2
    files, skipped, devfiles, nodefiles, findings, total = run(a.target, a.ignore or ())
    findings = tidy(findings)
    if a.json:
        stops = [f for f in findings if f.level == "stop"]
        print(json.dumps({
            "version": VERSION, "target": a.target,
            "files": len(files), "bytes": total, "skipped": devfiles,
            "server_scripts": nodefiles,
            "ok": not stops,
            "findings": [f.as_dict() for f in findings],
        }, ensure_ascii=False, indent=2))
        return 1 if stops else 0
    return human(a.target, files, skipped, devfiles, nodefiles, findings, total)


if __name__ == "__main__":
    sys.exit(main())
