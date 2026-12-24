"""HTTP 客户端、Cookie 罐、错误与工具函数。"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import time
import uuid
from typing import Any

import requests

UA_PC = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UA_QUARK_DL = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) quark-cloud-drive/3.20.0 Chrome/112.0.5615.165 "
    "Electron/24.1.3.8 Safari/537.36 Channel/pckk_other_ch"
)
UA_UC_DL = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) uc-cloud-drive/2.5.20 Chrome/100.0.4896.160 "
    "Electron/18.3.5.4-b478491100 Safari/537.36 Channel/pckk_other_ch"
)
UA_BAIDU_DL = "netdisk;P2SP;2.2.60.26"
UA_XL_ANDROID = (
    "ANDROID-com.xunlei.downloadprovider/8.31.0.9726 netWorkType/5G "
    "appid/40 deviceName/Xiaomi_M2004j7ac deviceModel/M2004J7AC OSVersion/12 "
    "protocolVersion/301 platformVersion/10 sdkVersion/512000 Oauth2Client/0.9 "
    "(Linux 4_14_186-perf-gddfs8vbb238b) (JAVA 0)"
)

DEFAULT_TIMEOUT = 20


class ParseError(Exception):
    """面向用户的解析错误。"""

    def __init__(self, message: str, code: Any = None, raw: Any = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.raw = raw


def fmt_err(prefix: str, data: Any, code_map: dict | None = None) -> str:
    code_map = code_map or {}
    code = None
    if isinstance(data, dict):
        for k in ("errno", "code", "error_code", "status"):
            if k in data and data[k] not in (None, 200):
                code = data[k]
                break
        msg = (
            data.get("errmsg")
            or data.get("message")
            or data.get("msg")
            or data.get("error_description")
            or data.get("show_msg")
            or data.get("error")
        )
    else:
        msg = None
    if code is not None and str(code) in code_map:
        return f"{prefix}：{code_map[str(code)]}"
    return f"{prefix}{f'（错误 {code}）' if code is not None else ''}{f'：{msg}' if msg else ''}"


class Jar:
    """简单的 Cookie 字符串容器，吸收 Set-Cookie 并保持原始键值。"""

    def __init__(self, raw: str = ""):
        self.map: dict[str, str] = {}
        if raw:
            for part in raw.split(";"):
                part = part.strip()
                if "=" in part:
                    k, v = part.split("=", 1)
                    self.map[k.strip()] = v.strip()

    def absorb(self, resp: requests.Response) -> None:
        raw_headers = getattr(getattr(resp, "raw", None), "headers", None)
        if raw_headers is not None and hasattr(raw_headers, "getlist"):
            for m in raw_headers.getlist("Set-Cookie"):
                main = m.split(";", 1)[0]
                if "=" in main:
                    k, v = main.split("=", 1)
                    self.map[k.strip()] = v.strip()
        sc = resp.headers.get("Set-Cookie")
        if sc:
            for part in re.split(r",(?=[^;,= ]+=)", sc):
                main = part.split(";", 1)[0].strip()
                if "=" in main:
                    k, v = main.split("=", 1)
                    self.map[k.strip()] = v.strip()

    def get(self, key: str, default: str = "") -> str:
        return self.map.get(key, default)

    def set(self, key: str, value: str) -> None:
        self.map[key] = value

    def pop(self, key: str) -> None:
        self.map.pop(key, None)

    def __str__(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.map.items())


class Client:
    """带重试与 Cookie 罐的请求封装。"""

    def __init__(self, cookie: str = "", ua: str = UA_PC, timeout: int = DEFAULT_TIMEOUT):
        self.jar = Jar(cookie)
        self.ua = ua
        self.timeout = timeout
        self.session = requests.Session()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict | None = None,
        params: dict | None = None,
        data: Any = None,
        json_body: Any = None,
        cookie: str | None = None,
        ua: str | None = None,
        allow_redirects: bool = True,
        retries: int = 2,
    ) -> requests.Response:
        h = {"User-Agent": ua or self.ua, "Accept-Encoding": "identity"}
        if headers:
            h.update(headers)
        ck = cookie if cookie is not None else str(self.jar)
        if ck:
            h["Cookie"] = ck
        last = None
        for i in range(retries + 1):
            try:
                resp = self.session.request(
                    method,
                    url,
                    headers=h,
                    params=params,
                    data=data,
                    json=json_body,
                    timeout=self.timeout,
                    allow_redirects=allow_redirects,
                )
                self.jar.absorb(resp)
                if resp.status_code in (429, 503) and i < retries:
                    ra = resp.headers.get("Retry-After", "")
                    delay = min(5.0, float(ra)) if ra.isdigit() else 0.7 * (2 ** i)
                    time.sleep(delay + random.random() * 0.25)
                    continue
                return resp
            except requests.RequestException as exc:
                last = exc
                if i >= retries:
                    raise ParseError(f"网络请求失败：{exc}") from exc
                time.sleep(0.5 * (2 ** i))
        raise ParseError(f"网络请求失败：{last}")

    def get(self, url: str, **kw) -> requests.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> requests.Response:
        return self.request("POST", url, **kw)

    def patch(self, url: str, **kw) -> requests.Response:
        return self.request("PATCH", url, **kw)

    def json(self, method: str, url: str, **kw) -> Any:
        resp = self.request(method, url, **kw)
        text = resp.text.strip()
        if not text:
            return None
        try:
            return resp.json()
        except ValueError:
            return None


def form(obj: dict) -> dict:
    return {k: "" if v is None else str(v) for k, v in obj.items()}


def md5_hex(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def random_hex(n: int = 16) -> str:
    return uuid.uuid4().hex[: max(1, min(32, n))]


def human_size(size: Any) -> str:
    try:
        n = float(size or 0)
    except (TypeError, ValueError):
        return "-"
    if n <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    return f"{n:.1f} {units[i]}" if i else f"{int(n)} B"


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def env_or(name: str, default: str = "") -> str:
    return os.environ.get(name, default) or default
