"""识别各平台分享链接、提取 ID 与提取码（支持整段分享文案）。"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from .common import ParseError

PATTERNS = {
    "quark": re.compile(r"(?:https?://)?(?:[\w-]+\.)?quark\.cn/s/([A-Za-z0-9]+)", re.I),
    "uc": re.compile(r"(?:https?://)?(?:[\w-]+\.)?uc\.cn/s/([A-Za-z0-9]+)", re.I),
    "xunlei": re.compile(r"(?:https?://)?pan\.xunlei\.com/s/([A-Za-z0-9_-]+)", re.I),
    "baidu": re.compile(r"(?:https?://)?pan\.baidu\.com/s/(1?[A-Za-z0-9_-]+)", re.I),
}

PASSWORD_RE = re.compile(
    r"(?:提取码|密码|passcode|pwd|password)\s*[:：=是为]?\s*[「『\[【(]?([A-Za-z0-9]{4,8})[」』\]】)]?",
    re.I,
)

PLATFORM_NAMES = {
    "quark": "夸克网盘",
    "uc": "UC 网盘",
    "xunlei": "迅雷云盘",
    "baidu": "百度网盘",
}


def detect(text: str, platform: str = "auto") -> dict:
    """从粘贴内容中识别平台、share_id、提取码，返回规范化结果。"""
    raw = (text or "").strip()
    if not raw:
        raise ParseError("请先粘贴分享链接")

    found: dict[str, re.Match] = {}
    for name, pat in PATTERNS.items():
        m = pat.search(raw)
        if m:
            found[name] = m

    if platform != "auto" and platform in PATTERNS:
        if platform not in found:
            raise ParseError(f"这段内容里没有识别到{PLATFORM_NAMES[platform]}分享链接")
        chosen = platform
    else:
        if not found:
            raise ParseError("未识别到夸克 / UC / 迅雷 / 百度网盘分享链接，请检查是否复制完整")
        chosen = next(iter(found))

    m = found[chosen]
    share_id = m.group(1)
    url = m.group(0)
    if not url.startswith("http"):
        url = "https://" + url

    parsed = urlparse(raw if "://" in raw else url)
    qs = parse_qs(parsed.query)
    pwd = ""
    for key in ("pwd", "passcode", "password", "code"):
        if qs.get(key):
            pwd = qs[key][0]
            break

    # 提码文案优先补足（链接 query 里没有时）
    if not pwd:
        pm = PASSWORD_RE.search(raw)
        if pm:
            pwd = pm.group(1)
    # 去掉常见误识别的 "pwd1234" 之类占位
    if pwd.lower() in ("pwd1234", "xxxx", "none"):
        pwd = ""

    if chosen == "baidu":
        # 百度规范 surl 不带开头的 1，页面 URL 一律 /s/1<surl>
        surl = share_id[1:] if share_id.startswith("1") else share_id
        return {
            "platform": chosen,
            "platform_name": PLATFORM_NAMES[chosen],
            "share_id": surl,
            "pwd": pwd,
            "url": f"https://pan.baidu.com/s/1{surl}",
        }

    return {
        "platform": chosen,
        "platform_name": PLATFORM_NAMES[chosen],
        "share_id": share_id,
        "pwd": pwd,
        "url": url,
    }
