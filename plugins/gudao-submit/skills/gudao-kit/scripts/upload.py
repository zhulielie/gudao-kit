#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容层：将旧版 `upload.py --file/--pack` 命令转发给统一 CLI `gudao.py push`。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gudao  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="鼓捣星球投稿工具（兼容入口，推荐使用 gudao.py）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--file", help="单个 HTML 文件路径")
    g.add_argument("--pack", help="多文件作品目录路径")
    ap.add_argument("--title", required=True, help="作品名称（最多 24 字）")
    ap.add_argument("--ai", default="", help="使用的 AI 名称")
    ap.add_argument("--notes", default="", help="制作心得或留言")
    ap.add_argument("--mobile", action="store_true", help="手机真能玩时勾选")
    ap.add_argument("--scary", choices=("yes", "no"), help="会不会突然吓人（必填 yes/no）")
    ap.add_argument("--horror", action="store_true", help="兼容旧参数，等价于 --scary yes")
    ap.add_argument("--server", default="", help="站点地址（默认 https://gudao.games）")
    ap.add_argument("--cover", default="", help="可选封面图路径")
    ap.add_argument("--parent", default="", help="更新旧作编号")
    ap.add_argument("--remix-of", default="", help="改编来源编号")
    ap.add_argument("--pad", default="", choices=("", "contra", "wasd", "baozi", "dark", "tap"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ignore", action="append")
    ap.add_argument("--allow", action="append")
    a = ap.parse_args(argv)

    scary = a.scary or ("yes" if a.horror else "")
    if scary not in ("yes", "no"):
        sys.stderr.write("请明确加上 `--scary no`（不会吓人）或 `--scary yes`（会吓人）。\n")
        return 2

    fwd = ["push", a.file or a.pack, "--title", a.title, "--scary", scary]
    if a.ai:
        fwd += ["--ai", a.ai]
    if a.notes:
        fwd += ["--notes", a.notes]
    if a.mobile:
        fwd.append("--mobile")
    if a.cover:
        fwd += ["--cover", a.cover]
    if a.parent:
        fwd += ["--parent", a.parent]
    if a.remix_of:
        fwd += ["--remix-of", a.remix_of]
    if a.pad:
        fwd += ["--pad", a.pad]
    if a.server:
        fwd += ["--server", a.server]
    if a.dry_run:
        fwd.append("--dry-run")
    for pat in (a.ignore or []):
        fwd += ["--ignore", pat]
    for rule in (a.allow or []):
        fwd += ["--allow", rule]
    return gudao.main(fwd)


if __name__ == "__main__":
    sys.exit(main())
