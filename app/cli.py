#!/usr/bin/env python3
"""命令行入口：python3 cli.py '<分享链接>' [--json] [--download DIR]"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parsers.baidu import baidu
from parsers.common import ParseError
from parsers.detect import detect
from parsers.quark_uc import quark, uc
from parsers.xunlei import xunlei
from server import get_cred

ADAPTERS = {"quark": quark, "uc": uc, "xunlei": xunlei, "baidu": baidu}


def main():
    ap = argparse.ArgumentParser(description="夸克 / UC / 迅雷 / 百度网盘 分享链接直链解析")
    ap.add_argument("url", help="分享链接或整段分享文案")
    ap.add_argument("--pwd", default="", help="提取码（链接里没有时）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--download", metavar="DIR", help="直接下载到指定目录")
    ap.add_argument("--limit", type=int, default=30)
    args = ap.parse_args()

    try:
        info = detect(args.url)
        platform, pwd = info["platform"], args.pwd or info["pwd"]
        cred = get_cred(platform)
        adapter = ADAPTERS[platform]
        listed = adapter.list(info["share_id"], pwd, cred)
        ctx = listed["ctx"]
        out = []
        for f in listed["files"]:
            if f.get("dir"):
                continue
            if len(out) >= args.limit:
                break
            try:
                d = adapter.direct(ctx, f, cred)
            except ParseError as exc:
                d = {"name": f["name"], "error": exc.message}
            out.append({"name": d.get("name") or f["name"], "size": f["size"], "url": d.get("url"),
                        "headers": d.get("headers", {}), "note": d.get("note", ""), "error": d.get("error")})
        result = {"ok": True, "platform": platform, "platform_name": info["platform_name"],
                  "share_url": info["url"], "files": out}
    except ParseError as exc:
        result = {"ok": False, "error": exc.message}

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1
    if not result["ok"]:
        print("解析失败:", result["error"], file=sys.stderr)
        return 1
    print(f"{result['platform_name']} · {len(result['files'])} 个文件")
    for i, f in enumerate(result["files"]):
        if f.get("error"):
            print(f"  [{i}] {f['name']} -> 失败: {f['error']}")
        else:
            print(f"  [{i}] {f['name']} ({f['size']} B)\n      {f['url']}")
        if args.download and f.get("url"):
            target = Path(args.download)
            target.mkdir(parents=True, exist_ok=True)
            dest = target / f["name"]
            with requests.get(f["url"], headers=f.get("headers") or {}, stream=True, timeout=60) as r:
                r.raise_for_status()
                with dest.open("wb") as fp:
                    for chunk in r.iter_content(65536):
                        fp.write(chunk)
            print("      已保存到", dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
