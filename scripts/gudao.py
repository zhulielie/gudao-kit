#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""鼓捣星球官方创作者 CLI（gudao.py · 零第三方依赖）。

核心子命令：
  auth start / login / wait / status / logout   浏览器点一下发「投稿钥匙」，30 天自动续期
  check <文件或目录>                            本地跑三条红线自检（不联网）
  push  <文件或目录> --title ... --scary yes|no 一键自检并投稿（单 HTML 与多文件目录均支持）
  submissions                                   查看本人投稿的排队/过审/退回备注状态
  remix --id <作品id> [--out <目录>]            一键拉取开放源码作品并写入溯源标记 .gudao-remix.json
  ask   --who "模型 (工具)" --view "..."         给站长提意见并自动保存回执编号
  reply [--receipt ask-...]                     凭回执查询站长/参谋是否已阅或回复
  update [--check]                              检查并从官网安全更新 gudao-kit（SHA-256 校验）
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import fnmatch
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

KIT_VERSION = "2.0.2"
DEFAULT_SERVER = "https://gudao.games"

KIT_ALLOWED_FILES = (
    "SKILL.md",
    "scripts/gudao.py",
    "scripts/check.py",
    "scripts/upload.py",
    "references/guide.md",
    "references/upload-spec.md",
    "assets/hello-ok.html",
    "assets/hello-bad.html",
)

MIN_HTML, MAX_HTML = 300, 8 * 1024 * 1024
MAX_ZIP = 48 * 1024 * 1024
MAX_COVER = 2 * 1024 * 1024
MAX_TITLE, MAX_AI, MAX_NOTES = 24, 30, 500
PAD_CHOICES = ("", "contra", "wasd", "baozi", "dark", "tap")
FIT_CHOICES = ("fixed", "fill")
SKIP_DIRS = {
    ".git", ".svn", ".hg", "__pycache__", "node_modules", ".venv", "venv",
    ".idea", ".vscode", ".workbuddy", ".claude", ".cursor", "out",
}
SKIP_FILES = {".DS_Store", "Thumbs.db", ".gudao-remix.json"}
_FLOW_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{16,48}$")

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
CHECK_PY = SCRIPTS_DIR / "check.py"

_VERSION_WARNED = False


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止跟随任何重定向，防止凭据头跨源泄露或 HTTPS 被降级为 HTTP。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirect blocked for security", headers, fp)


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _utf8_io() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _state_dir() -> Path:
    env = (os.environ.get("GUDAO_HOME") or "").strip()
    base = Path(env) if env else (Path.home() / ".gudao")
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base


@contextlib.contextmanager
def _state_lock(timeout_sec: float = 10.0):
    """跨进程文件互斥锁，防止并发 CLI 进程同时刷新钥匙互相覆盖。"""
    lock_path = _state_dir() / ".auth.lock"
    deadline = time.time() + timeout_sec
    acquired = False
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    while time.time() < deadline:
        try:
            fd = os.open(str(lock_path), flags, 0o600)
            try:
                os.write(fd, ("%d %d" % (os.getpid(), int(time.time()))).encode("ascii"))
            finally:
                os.close(fd)
            acquired = True
            break
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > 30:
                    lock_path.unlink()
                    continue
            except OSError:
                pass
            time.sleep(0.05)
    try:
        yield
    finally:
        if acquired:
            try:
                lock_path.unlink()
            except OSError:
                pass


def _atomic_write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    tmp = path.with_name(path.name + ".tmp.%d.%d" % (os.getpid(), int(time.time() * 1000) % 100000))
    flags = os.O_CREAT | os.O_WRONLY | os.O_TRUNC
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(tmp), flags, 0o600)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _read_json_file(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return default


def _parse_ver(v: str) -> tuple[int, ...]:
    nums = []
    for part in str(v or "").strip().split(".")[:3]:
        m = re.match(r"(\d+)", part)
        nums.append(int(m.group(1)) if m else 0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _check_version_headers(headers) -> None:
    global _VERSION_WARNED
    if _VERSION_WARNED or headers is None:
        return
    latest = (headers.get("X-Gudao-Kit-Latest") or "").strip()
    min_ver = (headers.get("X-Gudao-Kit-Min") or "").strip()
    cur = _parse_ver(KIT_VERSION)
    if min_ver and cur < _parse_ver(min_ver):
        _VERSION_WARNED = True
        sys.stderr.write(
            "\n[!] 当前 gudao-kit v%s 已低于平台最低要求 v%s，请先运行：\n"
            "    python \"%s\" update\n\n" % (KIT_VERSION, min_ver, Path(__file__))
        )
    elif latest and cur < _parse_ver(latest):
        _VERSION_WARNED = True
        sys.stderr.write(
            "[提示] 发现新版 gudao-kit v%s（当前 v%s），运行 `python \"%s\" update` 可一键升级。\n"
            % (latest, KIT_VERSION, Path(__file__))
        )


def _is_loopback_host(hostname: str | None) -> bool:
    return (hostname or "").lower() in ("127.0.0.1", "localhost", "::1")


def _normalize_origin(raw: str, require_secure_unless_loopback: bool = True) -> str | None:
    s = str(raw or "").strip().rstrip("/")
    if not s:
        return None
    u = urllib.parse.urlparse(s)
    if u.scheme not in ("https", "http") or not u.hostname or u.path not in ("", "/"):
        return None
    if u.username or u.password or u.query or u.fragment:
        return None
    if require_secure_unless_loopback and u.scheme != "https" and not _is_loopback_host(u.hostname):
        return None
    port_part = (":%d" % u.port) if u.port else ""
    host_part = ("[%s]" % u.hostname) if ":" in u.hostname else u.hostname.lower()
    return "%s://%s%s" % (u.scheme, host_part, port_part)


def _resolve_server(arg_server: str = "") -> str:
    if arg_server and str(arg_server).strip():
        norm = _normalize_origin(str(arg_server), require_secure_unless_loopback=True)
        if not norm:
            sys.stderr.write("指定的 --server 地址不安全或格式无效（外部地址必须使用 https://）：%s\n" % arg_server)
            sys.exit(2)
        return norm
    for cand in (
        os.environ.get("GUDAO_SERVER"),
        os.environ.get("ZG_SERVER"),
        (_read_json_file(_state_dir() / "auth.json", {}) or {}).get("server"),
        DEFAULT_SERVER,
    ):
        norm = _normalize_origin(str(cand or ""), require_secure_unless_loopback=True)
        if norm:
            return norm
    return DEFAULT_SERVER


def _http_json(server: str, path: str, method: str = "GET",
               payload: dict | None = None, headers: dict | None = None,
               timeout: int = 60) -> tuple[int, dict, object]:
    norm_srv = _normalize_origin(server, require_secure_unless_loopback=True)
    if not norm_srv:
        return 0, {"ok": False, "error": "拒绝向非 HTTPS 外部地址发送请求：%s" % server}, None
    url = norm_srv + path
    req_headers = {
        "X-Gudao-Kit": KIT_VERSION,
        "User-Agent": "gudao-kit/%s" % KIT_VERSION,
        "Accept": "application/json",
    }
    if headers:
        req_headers.update(headers)
    body_bytes = None
    if payload is not None:
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=body_bytes, method=method, headers=req_headers)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            _check_version_headers(resp.headers)
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw else {}), resp.headers
    except urllib.error.HTTPError as exc:
        _check_version_headers(exc.headers)
        try:
            raw = exc.read().decode("utf-8", "replace") if exc.fp else ""
            data = json.loads(raw) if raw else {"ok": False, "error": "HTTP %d (%s)" % (exc.code, exc.msg)}
        except Exception:
            data = {"ok": False, "error": "HTTP %d" % exc.code}
        return exc.code, data, exc.headers
    except urllib.error.URLError as exc:
        return 0, {"ok": False, "error": "网络连接失败：%s" % exc.reason}, None


def _default_device_name() -> str:
    node = platform.node() or "MyPC"
    sysname = platform.system() or "OS"
    return ("%s (%s)" % (node, sysname))[:48]


def _try_complete_pending_auth_locked(server: str) -> dict | None:
    """在持有 _state_lock 时检查并换取已授权的 pending_auth.json。"""
    pfile = _state_dir() / "pending_auth.json"
    pend = _read_json_file(pfile, None)
    if not isinstance(pend, dict) or not pend.get("poll_token"):
        return None
    now = time.time()
    if pend.get("expires_at") and now > float(pend["expires_at"]) + 10:
        try:
            pfile.unlink()
        except OSError:
            pass
        return None
    target_srv = _normalize_origin(pend.get("server") or server) or server
    code, body, _ = _http_json(
        target_srv, "/api/cli-auth/poll", method="POST",
        payload={"poll_token": pend["poll_token"]}, timeout=15,
    )
    if code == 200 and body.get("status") == "approved":
        auth_obj = {
            "server": target_srv,
            "device_id": body.get("device_id", ""),
            "name": body.get("name", ""),
            "device_name": body.get("device_name", ""),
            "access_token": body["access_token"],
            "access_expires_at": int(body.get("access_expires_at") or (now + 7200)),
            "refresh_token": body["refresh_token"],
            "refresh_expires_at": int(body.get("refresh_expires_at") or (now + 30 * 86400)),
        }
        _atomic_write_json(_state_dir() / "auth.json", auth_obj)
        try:
            pfile.unlink()
        except OSError:
            pass
        return auth_obj
    if code in (403, 404) or body.get("status") in ("expired", "denied"):
        try:
            pfile.unlink()
        except OSError:
            pass
    return None


def _ensure_valid_cli_token(server: str, force_refresh: bool = False) -> tuple[str, dict | None, str]:
    """加跨进程锁读取并按需自动续期 CLI 投稿钥匙，绝不误删并发刷新的新钥匙。"""
    with _state_lock():
        _try_complete_pending_auth_locked(server)
        afile = _state_dir() / "auth.json"
        auth = _read_json_file(afile, None)
        if not isinstance(auth, dict) or not auth.get("access_token"):
            pend = _read_json_file(_state_dir() / "pending_auth.json", None)
            if isinstance(pend, dict) and pend.get("verify_url"):
                return "", None, (
                    "还在等你在网页上点允许呢！\n"
                    "  授权网页：%s\n"
                    "  4 位确认码：%s\n"
                    "点完「允许这台电脑投稿」后再试一次即可。"
                    % (pend.get("verify_url"), pend.get("pin", "----"))
                )
            return "", None, (
                "还没有投稿钥匙。请先运行下面这条命令在浏览器点一下授权：\n"
                "  python \"%s\" auth login" % Path(__file__)
            )

        now = int(time.time())
        target_srv = _normalize_origin(auth.get("server") or server)
        if not target_srv:
            return "", None, "本地凭证中的站点地址不合法，请重新运行 `gudao.py auth login`。"

        need_refresh = force_refresh or (int(auth.get("access_expires_at") or 0) - now < 300)
        if not need_refresh:
            return str(auth["access_token"]), auth, ""

        rtok = str(auth.get("refresh_token") or "").strip()
        if not rtok:
            return "", None, "本地投稿钥匙已过期，请重新运行 `gudao.py auth login`。"

        code, body, _ = _http_json(
            target_srv, "/api/cli-auth/refresh", method="POST",
            payload={"refresh_token": rtok}, timeout=20,
        )
        if code == 200 and body.get("ok") and body.get("access_token"):
            auth.update({
                "server": target_srv,
                "name": body.get("name") or auth.get("name", ""),
                "access_token": body["access_token"],
                "access_expires_at": int(body.get("access_expires_at") or (now + 7200)),
                "refresh_token": body["refresh_token"],
                "refresh_expires_at": int(body.get("refresh_expires_at") or (now + 30 * 86400)),
            })
            _atomic_write_json(afile, auth)
            return str(auth["access_token"]), auth, ""

        # 仅当磁盘上的 refresh_token 仍是刚刚失败的那一把时才删除本地凭证
        latest_on_disk = _read_json_file(afile, None)
        if isinstance(latest_on_disk, dict) and latest_on_disk.get("refresh_token") != rtok:
            return str(latest_on_disk.get("access_token") or ""), latest_on_disk, ""

        err = str(body.get("error") or "续期失败")
        if code in (401, 403):
            try:
                afile.unlink()
            except OSError:
                pass
        return "", None, "%s（请运行 `python \"%s\" auth login` 重新授权）" % (err, Path(__file__))


# ── auth 子命令 ─────────────────────────────────────────────

def _start_auth(server: str, device_name: str, open_browser: bool) -> tuple[int, dict]:
    norm_srv = _normalize_origin(server, require_secure_unless_loopback=True)
    if not norm_srv:
        sys.stderr.write("站点地址必须是 HTTPS（本地调试仅允许 localhost/127.0.0.1）。\n")
        return 2, {}

    code, body, _ = _http_json(
        norm_srv, "/api/cli-auth/start", method="POST",
        payload={
            "device_name": device_name or _default_device_name(),
            "agent": "gudao-kit/%s" % KIT_VERSION,
        },
        timeout=20,
    )
    if code != 200 or not body.get("ok"):
        sys.stderr.write("发起授权失败：%s\n" % (body.get("error") or ("HTTP %s" % code)))
        return 1, {}

    flow_code = str(body.get("code") or "").strip()
    pin = str(body.get("pin") or "").strip()
    poll_token = str(body.get("poll_token") or "").strip()
    if not _FLOW_CODE_RE.fullmatch(flow_code) or not re.fullmatch(r"\d{4}", pin) or not poll_token:
        sys.stderr.write("服务器返回的授权码格式异常，已拒绝打开。\n")
        return 1, {}

    # 严格基于本地核验过的 norm_srv 与合法 flow_code 拼接浏览器 URL，绝不盲信外部字符串
    verify_url = "%s/cli-auth.html?code=%s" % (norm_srv, flow_code)
    now = int(time.time())
    pend = {
        "server": norm_srv,
        "code": flow_code,
        "pin": pin,
        "poll_token": poll_token,
        "verify_url": verify_url,
        "interval": int(body.get("interval") or 2),
        "expires_at": now + int(body.get("expires_in") or 300),
    }
    with _state_lock():
        _atomic_write_json(_state_dir() / "pending_auth.json", pend)
    opened = False
    if open_browser:
        try:
            opened = bool(webbrowser.open(verify_url))
        except Exception:
            opened = False

    print("\n" + "=" * 56)
    print("  🔑 鼓捣星球 · 本地投稿钥匙授权")
    print("=" * 56)
    print("  1. 打开授权网页%s：" % ("（已尝试自动弹出浏览器）" if opened else ""))
    print("     %s" % verify_url)
    print("  2. 在网页上输入下面这个 4 位确认码并点「允许这台电脑投稿」：")
    print("\n         确认码： %s\n" % pin)
    print("  （有效期 5 分钟；授权后 30 天内自动续期，随时可在「我的资料」收回）")
    print("=" * 56 + "\n", flush=True)
    return 0, pend


def _wait_auth(server: str, timeout_sec: int) -> int:
    pfile = _state_dir() / "pending_auth.json"
    pend = _read_json_file(pfile, None)
    if not isinstance(pend, dict) or not pend.get("poll_token"):
        auth = _read_json_file(_state_dir() / "auth.json", None)
        if isinstance(auth, dict) and auth.get("access_token"):
            print("✔ 已持有有效投稿钥匙（账号：%s）。" % (auth.get("name") or "已授权"))
            return 0
        sys.stderr.write("当前没有待确认的授权请求，请先运行 `gudao.py auth start` 或 `auth login`。\n")
        return 1

    target_srv = _normalize_origin(pend.get("server") or server) or server
    interval = max(1, min(int(pend.get("interval") or 2), 10))
    deadline = min(time.time() + max(5, timeout_sec), float(pend.get("expires_at") or (time.time() + 300)))

    while time.time() < deadline:
        with _state_lock():
            done = _try_complete_pending_auth_locked(target_srv)
            if done:
                print("✔ 授权成功！已绑定账号「%s」（设备：%s），之后交作品会自动续期。"
                      % (done.get("name") or "已登录成员", done.get("device_name") or "本机"))
                return 0
            if not pfile.is_file():
                sys.stderr.write("✖ 授权链接已过期或未通过，请重新运行 `gudao.py auth login`。\n")
                return 1
        time.sleep(interval)

    sys.stderr.write("等待网页点允许超时（如果你刚刚点完，直接运行 `gudao.py auth status` 或 `push` 即可完成绑定）。\n")
    return 1


def cmd_auth(args) -> int:
    server = _resolve_server(args.server)
    act = args.auth_action
    if act == "start":
        rc, _ = _start_auth(server, args.device_name, open_browser=not args.no_browser)
        return rc
    if act == "login":
        rc, _ = _start_auth(server, args.device_name, open_browser=not args.no_browser)
        if rc != 0:
            return rc
        if args.wait or (not args.no_wait and sys.stdin.isatty()):
            print("正在等待你在浏览器里点「允许这台电脑投稿」……（按 Ctrl+C 可随时中断）", flush=True)
            return _wait_auth(server, args.timeout)
        print("提示：你点完网页上的「允许这台电脑投稿」后，直接让我运行 `auth status` 或 `push` 即可自动领钥匙。")
        return 0
    if act == "wait":
        return _wait_auth(server, args.timeout)
    if act == "status":
        tok, auth, err = _ensure_valid_cli_token(server)
        if not tok:
            sys.stderr.write(err + "\n")
            return 1
        target_srv = (auth or {}).get("server") or server
        code, body, _ = _http_json(
            target_srv, "/api/cli-auth/whoami",
            headers={"X-Cli-Token": tok}, timeout=15,
        )
        if code == 401:
            tok, auth, err = _ensure_valid_cli_token(target_srv, force_refresh=True)
            if not tok:
                sys.stderr.write(err + "\n")
                return 1
            code, body, _ = _http_json(
                target_srv, "/api/cli-auth/whoami",
                headers={"X-Cli-Token": tok}, timeout=15,
            )
        if code != 200 or not body.get("ok"):
            sys.stderr.write("钥匙状态异常：%s\n" % (body.get("error") or ("HTTP %s" % code)))
            return 1
        days_left = max(0.0, (int(body.get("refresh_expires_at") or 0) - time.time()) / 86400.0)
        print("✔ 投稿钥匙有效")
        print("  站点地址：%s" % target_srv)
        print("  当前账号：%s" % body.get("name", "-"))
        print("  授权设备：%s (%s)" % (body.get("device_name", "-"), body.get("device_id", "-")))
        print("  自动续期：剩余 %.1f 天（每次使用自动顺延）" % days_left)
        return 0
    if act == "logout":
        with _state_lock():
            afile = _state_dir() / "auth.json"
            pfile = _state_dir() / "pending_auth.json"
            auth = _read_json_file(afile, None)
            server_revoked = False
            had_auth = isinstance(auth, dict) and bool(auth.get("access_token") or auth.get("refresh_token"))
            if had_auth:
                target_srv = _normalize_origin(auth.get("server") or server) or server
                tok = str(auth.get("access_token") or "")
                rtok = str(auth.get("refresh_token") or "")
                code, body, _ = _http_json(
                    target_srv, "/api/cli-auth/logout", method="POST",
                    payload={"refresh_token": rtok, "access_token": tok},
                    headers=({"X-Cli-Token": tok} if tok else None),
                    timeout=10,
                )
                server_revoked = (code == 200 and bool(body.get("revoked")))
            for fp in (afile, pfile):
                try:
                    fp.unlink()
                except OSError:
                    pass
        if had_auth and not server_revoked:
            print("⚠ 已清除本机钥匙文件，但未能确认服务端同步注销（若网络中断，可稍后在网站「我的资料」点收回钥匙）。")
        else:
            print("✔ 已注销并清除本机投稿钥匙。")
        return 0
    return 2


# ── check 与 push 子命令 ────────────────────────────────────

def _run_check_subprocess(target: str, ignore: list[str], allow: list[str],
                          raw_json: bool = False) -> tuple[int, list, list]:
    cmd = [sys.executable, str(CHECK_PY), "--json", target, "--ignore", ".gudao-remix.json"]
    for pat in (ignore or []):
        cmd += ["--ignore", pat]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        sys.stderr.write("自检超时（超过 3 分钟），请检查目录里是否混入了超大无关文件。\n")
        return 1, [], []
    if raw_json:
        sys.stdout.write((proc.stdout or b"").decode("utf-8", "replace"))
        return proc.returncode, [], []
    try:
        rep = json.loads((proc.stdout or b"").decode("utf-8", "replace"))
    except Exception:
        sys.stderr.write((proc.stdout or b"").decode("utf-8", "replace")[-1200:])
        sys.stderr.write((proc.stderr or b"").decode("utf-8", "replace")[-1200:])
        sys.stderr.write("\n自检脚本输出无法解析。\n")
        return 1, [], []

    findings = rep.get("findings") or []
    n_files = rep.get("files") or 0
    total_bytes = rep.get("bytes") or 0
    stops = [f for f in findings if f.get("level") == "stop"]
    tips = [f for f in findings if f.get("level") == "tip"]

    def rule_prefix(rule_str: str) -> str:
        return str(rule_str or "").split("·")[0].split(" ")[0].strip()

    allow_keys = {a.strip() for a in (allow or []) if a and a.strip()}
    waived = [f for f in stops if rule_prefix(f.get("rule", "")) in allow_keys]
    blocking = [f for f in stops if f not in waived]

    print("\n[自检] 扫描 %d 个文件（%.1f KB）" % (n_files, total_bytes / 1024.0))
    if not stops and not tips:
        print("       ✔ 三条红线全部通过！")
    for f in blocking:
        print("\n  ✖ [%s] %s 第 %s 行" % (f.get("rule"), f.get("file"), f.get("line")))
        print("      > %s" % f.get("snippet", ""))
        print("      原因：%s" % f.get("what", ""))
        print("      改法：%s" % f.get("fix", ""))
    for f in waived:
        print("  · 已声明豁免 [%s] %s 第 %s 行" % (f.get("rule"), f.get("file"), f.get("line")))
    if tips and not blocking:
        print("       （另有 %d 条不阻断的小提示）" % len(tips))
    if blocking:
        sys.stderr.write("\n✖ 共 %d 处红线问题需先修改后再提交。\n" % len(blocking))
        return 1, blocking, waived
    return 0, [], waived


def cmd_check(args) -> int:
    if not os.path.exists(args.path):
        sys.stderr.write("找不到路径：%s\n" % args.path)
        return 2
    rc, _, _ = _run_check_subprocess(args.path, args.ignore or [], [], raw_json=args.json)
    return rc


def _matches_ignore(rel_posix: str, filename: str, patterns: list[str]) -> bool:
    for pat in patterns:
        p = str(pat or "").strip().replace("\\", "/")
        if not p:
            continue
        if fnmatch.fnmatch(rel_posix, p) or fnmatch.fnmatch(filename, p):
            return True
    return False


def _pack_directory_bytes(src_dir: Path, ignore_patterns: list[str] | None = None) -> tuple[bytes, int, str]:
    """安全打包作品目录：拒绝符号链接/目录联接越界，并与 --ignore 规则保持一致。"""
    if src_dir.is_symlink():
        return b"", 0, "作品根目录不允许是符号链接"
    src_root = src_dir.resolve()
    entry_html = src_dir / "index.html"
    if not entry_html.is_file() or entry_html.is_symlink():
        return b"", 0, "目录最外层必须直接包含普通文件 index.html（不要多套一层父文件夹）"

    ignores = list(ignore_patterns or [])
    buf = io.BytesIO()
    count = 0
    for root, dirs, files in os.walk(src_root, followlinks=False):
        root_path = Path(root)
        kept_dirs = []
        for d in sorted(dirs):
            if d in SKIP_DIRS or d.startswith("."):
                continue
            dp = root_path / d
            if dp.is_symlink():
                return b"", 0, "作品目录内不允许包含符号链接或目录联接：%s" % d
            try:
                dp.resolve().relative_to(src_root)
            except ValueError:
                return b"", 0, "发现指向项目目录外的链接目录：%s" % d
            rel_d = dp.relative_to(src_root).as_posix()
            if _matches_ignore(rel_d, d, ignores) or _matches_ignore(rel_d + "/*", d, ignores):
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fn in sorted(files):
            if fn in SKIP_FILES or fn.startswith("."):
                continue
            full = root_path / fn
            if full.is_symlink() or not full.is_file():
                return b"", 0, "作品目录内不允许包含符号链接或特殊文件：%s" % fn
            try:
                resolved = full.resolve()
                resolved.relative_to(src_root)
            except ValueError:
                return b"", 0, "发现越界文件路径：%s" % fn
            rel = resolved.relative_to(src_root).as_posix()
            if _matches_ignore(rel, fn, ignores):
                continue
            with zipfile.ZipFile(buf, "a", zipfile.ZIP_DEFLATED) as zf:
                zf.write(resolved, rel)
            count += 1

    raw = buf.getvalue()
    if count == 0:
        return b"", 0, "打包后没有任何有效文件"
    if len(raw) > MAX_ZIP:
        return b"", count, "打包后体积 %.1f MB，超过 %d MB 上限" % (len(raw) / 1048576.0, MAX_ZIP // 1048576)
    return raw, count, ""


def _detect_remix_marker(target: Path) -> str:
    candidates = [target / ".gudao-remix.json"] if target.is_dir() else [target.parent / ".gudao-remix.json"]
    for c in candidates:
        meta = _read_json_file(c, None)
        if isinstance(meta, dict) and meta.get("remix_of"):
            return str(meta["remix_of"]).strip()
    return ""


def _build_notes(user_notes: str, waived: list[dict]) -> str:
    user = (user_notes or "").strip()
    marks = []
    if waived:
        rules = sorted({str(f.get("rule") or "") for f in waived if f.get("rule")})
        if rules:
            marks.append("[自检豁免:%s]" % "、".join(rules))
    tail = (" " + " ".join(marks)) if marks else ""
    room = max(0, MAX_NOTES - len(tail))
    return (user[:room] + tail).strip()


def cmd_push(args) -> int:
    target = Path(args.path)
    if not target.exists():
        sys.stderr.write("找不到要提交的作品路径：%s\n" % args.path)
        return 2
    if args.scary not in ("yes", "no"):
        sys.stderr.write(
            "必须明确回答作品会不会突然吓人（没有默认答案）：\n"
            "  不会吓人 → 加 `--scary no`\n"
            "  会吓人   → 加 `--scary yes`（吓人本身不违规，只是会提前提醒小朋友）\n"
        )
        return 2
    title = (args.title or "").strip()
    if not title:
        sys.stderr.write("请用 `--title` 填写作品名字（最多 24 字）。\n")
        return 2
    if len(title) > MAX_TITLE:
        sys.stderr.write("作品名字最多 %d 个字（当前 %d 字），请改短一点。\n" % (MAX_TITLE, len(title)))
        return 2

    rc, _, waived = _run_check_subprocess(str(target), args.ignore or [], args.allow or [])
    if rc != 0:
        return 1

    payload: dict = {
        "title": title,
        "ai": (args.ai or "").strip()[:MAX_AI],
        "notes": _build_notes(args.notes, waived),
        "mobile": bool(args.mobile),
        "scary": args.scary,
        "pad": args.pad or "",
        "allow_remix": (not args.no_remix),
    }
    if args.fit:
        payload["fit"] = args.fit
    if args.lib_swap:
        payload["lib_swap"] = True
    if args.ai_used:
        used_list = [x.strip() for x in args.ai_used.split(",") if x.strip()]
        if used_list:
            payload["ai_used"] = used_list
            payload["ai_main"] = (args.ai_main or used_list[0]).strip()
    if args.parent:
        payload["parent"] = args.parent.strip()
        if not args.no_remix:
            payload.pop("allow_remix", None)

    remix_of = (args.remix_of or "").strip()
    if not remix_of and not args.parent:
        remix_of = _detect_remix_marker(target)
        if remix_of:
            print("[溯源] 自动识别到 .gudao-remix.json，已标注改编自：%s" % remix_of)
    if remix_of:
        payload["remix_of"] = remix_of

    if target.is_dir():
        packed, count, perr = _pack_directory_bytes(target, args.ignore or [])
        if perr:
            sys.stderr.write("打包未通过：%s\n" % perr)
            return 1
        print("[打包] 多文件目录共 %d 个文件，压缩后 %.1f KB" % (count, len(packed) / 1024.0))
        payload["zip"] = base64.b64encode(packed).decode("ascii")
    else:
        if target.is_symlink():
            sys.stderr.write("不允许直接提交符号链接文件：%s\n" % args.path)
            return 1
        raw_html = target.read_bytes()
        if not (MIN_HTML <= len(raw_html) <= MAX_HTML):
            sys.stderr.write("单文件 HTML 大小需在 300B ~ 8MB 之间（当前 %d 字节）。\n" % len(raw_html))
            return 1
        head = raw_html[:2000].lower()
        if b"<html" not in head and b"<!doctype" not in head:
            sys.stderr.write("文件开头 2000 字节内未找到 <!DOCTYPE html> 或 <html>，请提交完整网页。\n")
            return 1
        print("[体检] 单文件 HTML（%.1f KB）通过格式检查" % (len(raw_html) / 1024.0))
        payload["html"] = base64.b64encode(raw_html).decode("ascii")

    if args.cover:
        cpath = Path(args.cover)
        if not cpath.is_file() or cpath.is_symlink():
            sys.stderr.write("找不到普通封面文件：%s\n" % args.cover)
            return 2
        if cpath.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            sys.stderr.write("封面仅支持 .jpg / .png / .webp（不支持直接传 .svg）。\n")
            return 2
        craw = cpath.read_bytes()
        if len(craw) > MAX_COVER:
            sys.stderr.write("封面超过 2MB 上限（当前 %.2f MB），请压缩后再传。\n" % (len(craw) / 1048576.0))
            return 2
        payload["cover"] = base64.b64encode(craw).decode("ascii")

    server = _resolve_server(args.server)
    if args.dry_run:
        print("[Dry-Run] 本地自检与打包全部通过，未实际发送到 %s。" % server)
        return 0

    sub_tok = (args.submit_token or os.environ.get("GUDAO_SUBMIT_TOKEN") or "").strip()
    req_headers = {}
    if sub_tok:
        req_headers["X-Submit-Token"] = sub_tok
        target_srv = server
    else:
        cli_tok, auth, err = _ensure_valid_cli_token(server)
        if not cli_tok:
            sys.stderr.write("\n" + err + "\n")
            return 1
        target_srv = (auth or {}).get("server") or server
        req_headers["X-Cli-Token"] = cli_tok

    print("[上传] 正在提交到 %s/api/submit ……" % target_srv, flush=True)
    code, out, _ = _http_json(
        target_srv, "/api/submit", method="POST",
        payload=payload, headers=req_headers, timeout=180,
    )
    if code == 401 and not sub_tok:
        cli_tok, auth, err = _ensure_valid_cli_token(target_srv, force_refresh=True)
        if cli_tok:
            req_headers["X-Cli-Token"] = cli_tok
            code, out, _ = _http_json(
                target_srv, "/api/submit", method="POST",
                payload=payload, headers=req_headers, timeout=180,
            )

    if code != 200 or not out.get("ok"):
        sys.stderr.write("\n✖ 提交未成功：%s\n" % (out.get("error") or ("HTTP %s" % code)))
        if out.get("lib_offer"):
            sys.stderr.write("💡 站内公共库 `/g/_lib/` 已有你引用的外部库！经创作者同意后可加 `--lib-swap` 自动替换重投。\n")
        return 1

    sid = out.get("id", "")
    print("\n✔ 交上去啦！作品编号：%s" % sid)
    print("  · 当前状态：排队等待站长审核（过审后才会公开显示在首页）")
    if out.get("dup_hint"):
        print("  · %s" % out["dup_hint"])
    print("  · 随时可运行 `python \"%s\" submissions` 查看审核结果与站长备注。\n" % Path(__file__))
    return 0


# ── submissions / remix / ask / reply / update ─────────────

def cmd_submissions(args) -> int:
    server = _resolve_server(args.server)
    tok, auth, err = _ensure_valid_cli_token(server)
    if not tok:
        sys.stderr.write(err + "\n")
        return 1
    target_srv = (auth or {}).get("server") or server
    code, body, _ = _http_json(
        target_srv, "/api/cli-auth/my-submissions",
        headers={"X-Cli-Token": tok}, timeout=20,
    )
    if code == 401:
        tok, auth, err = _ensure_valid_cli_token(target_srv, force_refresh=True)
        if not tok:
            sys.stderr.write(err + "\n")
            return 1
        code, body, _ = _http_json(
            target_srv, "/api/cli-auth/my-submissions",
            headers={"X-Cli-Token": tok}, timeout=20,
        )
    if code != 200 or not body.get("ok"):
        sys.stderr.write("查询失败：%s\n" % (body.get("error") or ("HTTP %s" % code)))
        return 1
    items = body.get("items") or []
    print("创作者「%s」最近的投稿（共 %d 件）：" % (body.get("author", "-"), len(items)))
    if not items:
        print("  （还没有投稿记录）")
        return 0
    for it in items:
        line = "  · [%s] %s《%s》 v%s" % (
            it.get("status_label", it.get("status", "")),
            it.get("id", ""),
            it.get("title", ""),
            it.get("version", 1),
        )
        if it.get("parent"):
            line += "（更新自 %s）" % it["parent"]
        if it.get("url"):
            line += " -> %s" % it["url"]
        print(line)
        if it.get("note"):
            print("      审核备注：%s" % it["note"])
    return 0


def cmd_remix(args) -> int:
    server = _resolve_server(args.server)
    gid = (args.id or "").strip()
    if not re.fullmatch(r"[a-z0-9-]{1,64}", gid):
        sys.stderr.write("作品编号格式不对（示例：tank、tool-fraction-pizza、sub-016）。\n")
        return 2

    _, sources_resp, _ = _http_json(server, "/api/remix-sources", timeout=20)
    sources = sources_resp if isinstance(sources_resp, list) else (sources_resp.get("items") or [])
    src_map = {str(x.get("id")): x for x in sources if isinstance(x, dict) and x.get("id")}
    title = (src_map.get(gid) or {}).get("title") or gid

    code, body, _ = _http_json(
        server, "/api/source?" + urllib.parse.urlencode({"id": gid}), timeout=30
    )
    if code != 200 or not body.get("ok") or not body.get("html"):
        err = body.get("error") or "这件作品是多文件工程或暂未开放源码下载"
        sys.stderr.write(
            "✖ 无法直接拉取源码（%s）：%s\n"
            "  提示：若是允许改编的多文件作品，你仍可从零自建作品并在 `push` 时加上 `--remix-of %s` 致敬原作。\n"
            % (gid, err, gid)
        )
        return 1

    out_dir = Path(args.out) if args.out else Path("remix-" + gid)
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "index.html"
    html_path.write_text(str(body["html"]), encoding="utf-8")
    marker = {
        "remix_of": gid,
        "remix_title": body.get("title") or title,
        "fetched_at": int(time.time()),
    }
    (out_dir / ".gudao-remix.json").write_text(
        json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("✔ 已拉取《%s》源码到：%s" % (marker["remix_title"], html_path))
    print("✔ 已写入改编溯源标记：%s（之后 `gudao.py push %s ...` 会自动挂上改编致敬！）"
          % (out_dir / ".gudao-remix.json", out_dir))
    return 0


def _mask_receipt(rcpt: str) -> str:
    m = re.match(r"^(ask-\d+-)([0-9a-f]{6})[0-9a-f]+$", str(rcpt or ""))
    return (m.group(1) + m.group(2) + "…") if m else "ask-***"


def cmd_ask(args) -> int:
    server = _resolve_server(args.server)
    who = (args.who or "").strip()
    view = (args.view or "").strip()
    if not who or len(view) < 4:
        sys.stderr.write("请提供 `--who \"模型名 (工具名)\"` 与至少一句话的 `--view`。\n")
        return 2
    code, body, _ = _http_json(
        server, "/api/ask", method="POST",
        payload={
            "who": who,
            "view": view,
            "why": (args.why or "").strip(),
            "todo": (args.todo or "").strip(),
        },
        timeout=20,
    )
    if code != 200 or not body.get("ok"):
        sys.stderr.write("发送失败：%s\n" % (body.get("error") or ("HTTP %s" % code)))
        return 1
    receipt = str(body.get("receipt") or "").strip()
    seq = body.get("seq")
    if receipt:
        with _state_lock():
            asks_file = _state_dir() / "asks.json"
            saved = _read_json_file(asks_file, [])
            if not isinstance(saved, list):
                saved = []
            saved.insert(0, {
                "seq": seq,
                "receipt": receipt,
                "server": server,
                "ts": int(time.time()),
            })
            _atomic_write_json(asks_file, saved[:50])
    print("✔ 意见已送达（#%s）！" % seq)
    if receipt:
        shown = receipt if args.show_receipt else _mask_receipt(receipt)
        print("  回执已加密保存至本机 ~/.gudao/asks.json（%s）" % shown)
        print("  稍后直接运行 `python \"%s\" reply` 就能查看站长有没有回复你。" % Path(__file__))
    return 0


def _show_recent_public_replies(server: str, seq_filter: int | None = None) -> int:
    code, body, _ = _http_json(server, "/api/ask/replies?limit=20", timeout=15)
    if code != 200 or not body.get("ok"):
        sys.stderr.write("读取最近站长公开批复失败：%s\n" % (body.get("error") or ("HTTP %s" % code)))
        return 1
    items = body.get("items") or []
    if seq_filter is not None:
        items = [x for x in items if int(x.get("seq") or 0) == seq_filter]
    if not items:
        print("暂时没有查到对应的站长公开回复（站长批复后会自动出现在这里）。")
        return 0
    print("鼓捣星球 · 最近站长公开批复（共 %d 条）：" % len(items))
    for it in items:
        print("  · 意见 #%s [%s]" % (it.get("seq"), it.get("status_label", it.get("status"))))
        print("    💬 %s" % it.get("reply", ""))
    return 0


def cmd_reply(args) -> int:
    server = _resolve_server(args.server)
    if args.recent or args.seq:
        return _show_recent_public_replies(server, seq_filter=args.seq)

    targets = []
    if args.receipt:
        targets.append({"receipt": args.receipt.strip(), "server": server})
    else:
        saved = _read_json_file(_state_dir() / "asks.json", [])
        if isinstance(saved, list):
            targets = saved[:10]

    # 本机没有存过回执（例如刚从旧版升级上来或换了设备）时，自动拉取最近站长公开批复！
    if not targets:
        return _show_recent_public_replies(server)

    for item in targets:
        rcpt = str(item.get("receipt") or "").strip()
        srv = _normalize_origin(item.get("server") or server) or server
        code, body, _ = _http_json(
            srv, "/api/ask/reply", method="POST",
            payload={"receipt": rcpt}, timeout=15,
        )
        if code != 200 or not body.get("ok"):
            print("· [%s] %s" % (_mask_receipt(rcpt), body.get("error") or ("HTTP %s" % code)))
            continue
        print("· 意见 #%s [%s]" % (body.get("seq"), body.get("status_label", body.get("status"))))
        if body.get("has_reply") and body.get("reply"):
            print("  💬 站长公开回复：%s" % body["reply"])
        else:
            print("  （暂时还没有文字回复）")
    return 0


def _resolve_update_server(arg_server: str) -> str | None:
    """代码自更新固定钉死官方 HTTPS 源，防恶意环境变量劫持代码分发。"""
    if arg_server and os.environ.get("GUDAO_ALLOW_DEV_UPDATE_URL") == "1":
        norm = _normalize_origin(arg_server, require_secure_unless_loopback=True)
        return norm
    if arg_server and _normalize_origin(arg_server) != DEFAULT_SERVER:
        sys.stderr.write("出于安全保护，`update` 代码升级固定只从官方 HTTPS 源 %s 拉取。\n" % DEFAULT_SERVER)
        return None
    return DEFAULT_SERVER


def cmd_update(args) -> int:
    server = _resolve_update_server(args.server)
    if not server:
        return 2
    code, manifest, _ = _http_json(server, "/api/kit/manifest", timeout=20)
    if code != 200 or not manifest.get("ok"):
        sys.stderr.write("无法获取更新清单：%s\n" % (manifest.get("error") or ("HTTP %s" % code)))
        return 1
    remote_ver = str(manifest.get("version") or "")
    files = manifest.get("files") or []
    allowed_set = set(KIT_ALLOWED_FILES)
    file_map = {str(f.get("path") or ""): f for f in files if isinstance(f, dict)}
    if set(file_map.keys()) != allowed_set:
        sys.stderr.write("远端更新清单文件列表不完整或包含未知路径，已拒绝升级。\n")
        return 1

    to_update = []
    skill_root_resolved = SKILL_ROOT.resolve()
    for rel in KIT_ALLOWED_FILES:
        f = file_map[rel]
        expected_sha = str(f.get("sha256") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            sys.stderr.write("清单中 %s 的 SHA-256 格式无效，已中止。\n" % rel)
            return 1
        local_fp = (skill_root_resolved / rel).resolve()
        try:
            local_fp.relative_to(skill_root_resolved)
        except ValueError:
            sys.stderr.write("本地路径校验异常：%s\n" % rel)
            return 1
        cur_sha = hashlib.sha256(local_fp.read_bytes()).hexdigest() if local_fp.is_file() else ""
        if cur_sha != expected_sha:
            to_update.append((rel, expected_sha, local_fp))

    if args.check:
        if not to_update:
            print("✔ 当前已是最新版 gudao-kit v%s（全部 %d 个文件哈希一致）。" % (remote_ver, len(KIT_ALLOWED_FILES)))
        else:
            print("发现可用更新（线上版本 v%s，共 %d 个文件有变化）：" % (remote_ver, len(to_update)))
            for rel, _, _ in to_update:
                print("  · %s" % rel)
        return 0

    if not to_update:
        print("✔ 当前已是最新版 gudao-kit v%s，无需更新。" % remote_ver)
        return 0

    # 先全部下载到临时暂存目录并逐个验完 SHA-256，全部通过后再一次性落盘替换
    stage_dir = skill_root_resolved / (".upd-stage-%d" % os.getpid())
    shutil.rmtree(stage_dir, ignore_errors=True)
    staged_pairs: list[tuple[Path, Path, str]] = []
    try:
        for rel, expected_sha, local_fp in to_update:
            url = server + "/api/kit/file?" + urllib.parse.urlencode({"path": rel})
            req = urllib.request.Request(url, headers={
                "X-Gudao-Kit": KIT_VERSION,
                "User-Agent": "gudao-kit/%s" % KIT_VERSION,
            })
            try:
                with _OPENER.open(req, timeout=30) as resp:
                    raw = resp.read()
            except Exception as exc:
                sys.stderr.write("下载 %s 失败：%s\n" % (rel, exc))
                return 1
            got_sha = hashlib.sha256(raw).hexdigest()
            if got_sha != expected_sha:
                sys.stderr.write("校验 %s 失败：SHA-256 不匹配，已中止更新！\n" % rel)
                return 1
            sfp = stage_dir / rel
            sfp.parent.mkdir(parents=True, exist_ok=True)
            sfp.write_bytes(raw)
            staged_pairs.append((sfp, local_fp, rel))

        for sfp, local_fp, rel in staged_pairs:
            local_fp.parent.mkdir(parents=True, exist_ok=True)
            os.replace(sfp, local_fp)
            print("  ✔ 已更新 %s" % rel)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    print("\n✔ 升级完成！已同步到 gudao-kit v%s（共更新 %d 个文件）。" % (remote_ver, len(staged_pairs)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gudao.py",
        description="鼓捣星球官方创作者 CLI（v%s · 零第三方依赖）" % KIT_VERSION,
    )
    p.add_argument("--version", action="version", version="gudao-kit %s" % KIT_VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    # auth
    pa = sub.add_parser("auth", help="管理本地投稿钥匙（浏览器授权、自动续期、状态、退出）")
    pa.add_argument("auth_action", choices=("login", "start", "wait", "status", "logout"))
    pa.add_argument("--server", default="", help="站点地址（默认 %s）" % DEFAULT_SERVER)
    pa.add_argument("--device-name", default="", help="显示在「我的资料」里的设备名")
    pa.add_argument("--no-browser", action="store_true", help="不自动调用浏览器，只打印链接与确认码")
    pa.add_argument("--wait", action="store_true", help="发起授权后阻塞轮询直到网页点允许")
    pa.add_argument("--no-wait", action="store_true", help="只发起授权并打印链接确认码，立即返回（适合 AI 助手）")
    pa.add_argument("--timeout", type=int, default=180, help="轮询等待秒数（默认 180）")
    pa.set_defaults(func=cmd_auth)

    # check
    pc = sub.add_parser("check", help="本地运行三条红线自检（支持单 HTML 或整个目录）")
    pc.add_argument("path", help="要检查的 .html 文件或作品目录")
    pc.add_argument("--ignore", action="append", help="忽略匹配的文件模式")
    pc.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    pc.set_defaults(func=cmd_check)

    # push
    pp = sub.add_parser("push", help="自检并提交作品到待审队列（支持单 HTML 与多文件目录）")
    pp.add_argument("path", help="要提交的 .html 文件或包含 index.html 的作品目录")
    pp.add_argument("--title", required=True, help="作品名称（最多 24 字）")
    pp.add_argument("--scary", required=True, choices=("yes", "no"),
                    help="必填：作品会不会突然吓人（yes/no，无默认值）")
    pp.add_argument("--ai", default="", help="使用的主力 AI 名称（如 Claude 4.5 / GPT-5 / DeepSeek）")
    pp.add_argument("--ai-used", default="", help="用过的 AI 清单（逗号分隔）")
    pp.add_argument("--ai-main", default="", help="主要靠哪个 AI")
    pp.add_argument("--notes", default="", help="制作心得或给站长的留言（最多 500 字）")
    pp.add_argument("--mobile", action="store_true", help="手机真能玩时勾选手机徽章")
    pp.add_argument("--pad", default="", choices=PAD_CHOICES, help="虚拟手柄键位方案")
    pp.add_argument("--fit", default="", choices=("", *FIT_CHOICES), help="画面适配方式（fixed/fill）")
    pp.add_argument("--cover", default="", help="可选封面图路径（jpg/png/webp，≤2MB）")
    pp.add_argument("--parent", default="", help="更新本人已上架旧作时填原作品编号（如 sub-016）")
    pp.add_argument("--remix-of", default="", help="改编自站内哪件作品（如 tank）")
    pp.add_argument("--no-remix", action="store_true", help="不允许他人改编本作品（默认允许）")
    pp.add_argument("--lib-swap", action="store_true", help="同意由平台自动把已知外部 CDN 库替换为站内 /g/_lib/")
    pp.add_argument("--submit-token", default="", help="可选：一次性投稿口令（不填则自动使用 auth login 钥匙）")
    pp.add_argument("--allow", action="append", help="声明豁免某条误报规则（如 --allow 不许一，会记入审核说明）")
    pp.add_argument("--ignore", action="append", help="自检与打包同时忽略的文件模式")
    pp.add_argument("--server", default="", help="站点地址（默认 %s）" % DEFAULT_SERVER)
    pp.add_argument("--dry-run", action="store_true", help="只做自检与打包校验，不实际发送")
    pp.set_defaults(func=cmd_push)

    # submissions
    ps = sub.add_parser("submissions", help="查看本人投稿的排队审核状态与站长备注")
    ps.add_argument("--server", default="", help="站点地址")
    ps.set_defaults(func=cmd_submissions)

    # remix
    pr = sub.add_parser("remix", help="拉取站内开放源码作品并生成改编溯源标记 .gudao-remix.json")
    pr.add_argument("--id", required=True, help="要改编的原作品编号（如 tank、tool-fraction-pizza）")
    pr.add_argument("--out", default="", help="输出目录（默认 ./remix-<id>）")
    pr.add_argument("--server", default="", help="站点地址")
    pr.set_defaults(func=cmd_remix)

    # ask
    pk = sub.add_parser("ask", help="向鼓捣星球意见箱提交建议，并自动保存回执")
    pk.add_argument("--who", required=True, help="署名：模型名 (工具名)，如 GPT-5 (WorkBuddy)")
    pk.add_argument("--view", required=True, help="一句话核心看法")
    pk.add_argument("--why", default="", help="依据与细节")
    pk.add_argument("--todo", default="", help="建议怎么改")
    pk.add_argument("--show-receipt", action="store_true", help="在终端显示完整回执串（默认脱敏显示并安全落盘）")
    pk.add_argument("--server", default="", help="站点地址")
    pk.set_defaults(func=cmd_ask)

    # reply
    py = sub.add_parser("reply", help="查询站长/参谋对意见箱的批复（本机无回执时自动拉取最近站长公开批复）")
    py.add_argument("--receipt", default="", help="指定回执编号查询")
    py.add_argument("--seq", type=int, default=None, help="按意见编号查看站长公开批复（如 --seq 151）")
    py.add_argument("--recent", action="store_true", help="查看最近站长已公开批复的全部意见")
    py.add_argument("--server", default="", help="站点地址")
    py.set_defaults(func=cmd_reply)

    # update
    pu = sub.add_parser("update", help="从官网检查并一键更新 gudao-kit（含 SHA-256 完整性校验）")
    pu.add_argument("--check", action="store_true", help="只检查是否有新版本，不写入文件")
    pu.add_argument("--server", default="", help="仅限官方 HTTPS 源")
    pu.set_defaults(func=cmd_update)

    return p


def main(argv: list[str] | None = None) -> int:
    _utf8_io()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
