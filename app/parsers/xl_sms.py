"""手机验证码登录：迅雷直连短信与设备签名（百度见 smslogin.py）。"""

from __future__ import annotations

import base64
import json
import re
import time

from .common import Client, ParseError, md5_hex, random_hex
from .xunlei import XL_ANDROID

XL_HOST = "https://xluser-ssl.xunlei.com"
XL_QR_CLIENT = "XW5SkOhLDjnOZP7J"  # 迅雷账号中心短信专用公开 client_id


def now() -> int:
    return int(time.time() * 1000)


def cookie_dict(resp) -> dict:
    out = {}
    raw = getattr(getattr(resp, "raw", None), "headers", None)
    if raw is not None and hasattr(raw, "getlist"):
        for line in raw.getlist("Set-Cookie"):
            seg = line.split(";", 1)[0]
            if "=" in seg:
                k, v = seg.split("=", 1)
                out[k.strip()] = v.strip()
    sc = resp.headers.get("Set-Cookie")
    if sc:
        for line in re.split(r",(?=[^;,= ]+=)", sc):
            seg = line.split(";", 1)[0].strip()
            if "=" in seg:
                k, v = seg.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def cookie_str(d: dict) -> str:
    return "; ".join(f"{k}={v}" for k, v in d.items())


def _xl_captcha(action: str, phone: str, did: str) -> tuple[str, str]:
    ts = str(now())
    sign = XL_ANDROID["client_id"] + XL_ANDROID["version"] + XL_ANDROID["pkg"] + did + ts
    for salt in XL_ANDROID["salts"]:
        sign = md5_hex(sign + salt)
    token = Client().json(
        "POST",
        f"{XL_HOST}/v1/shield/captcha/init",
        json_body={
            "client_id": XL_ANDROID["client_id"],
            "device_id": did,
            "action": action,
            "meta": {
                "phone_number": phone,
                "username": "",
                "email": "",
                "package_name": XL_ANDROID["pkg"],
                "client_version": XL_ANDROID["version"],
                "captcha_sign": "1." + sign,
                "timestamp": ts,
                "user_id": "0",
            },
            "redirect_uri": "xlaccsdk01://xunlei.com/callback?state=harbor",
        },
        headers={"Content-Type": "application/json", "Referer": "https://pan.xunlei.com/"},
    )
    tok = (token or {}).get("captcha_token") or ((token or {}).get("data") or {}).get("captcha_token")
    if not tok:
        raise ParseError("迅雷短信验证前置校验失败：" + json.dumps(token or {}, ensure_ascii=False)[:140])
    return tok, did


def norm_phone(raw: str) -> str:
    p = re.sub(r"\D", "", raw or "")
    if p.startswith("0086"):
        p = p[4:]
    elif p.startswith("86") and len(p) == 13:
        p = p[2:]
    if len(p) != 11 or not p.startswith("1"):
        raise ParseError("请填写 11 位中国大陆手机号")
    return "+86" + p


SMS_SESSIONS: dict[str, dict] = {}


def xunlei_sms_send(phone_raw: str, device_id: str = "") -> dict:
    """发送迅雷短信验证码（不保存手机号，仅内存暂存 verification_id 5 分钟）。"""
    phone = norm_phone(phone_raw)
    did = device_id if re.fullmatch(r"[0-9a-f]{32}", device_id or "") else random_hex(32)
    cap, did = _xl_captcha("post:/v1/auth/verification", phone, did)
    r = Client().json(
        "POST",
        f"{XL_HOST}/v1/auth/verification",
        json_body={"phone_number": phone, "client_id": XL_QR_CLIENT},
        headers={
            "Content-Type": "application/json",
            "x-client-id": XL_QR_CLIENT,
            "x-device-id": did,
            "x-captcha-token": cap,
            "Origin": "https://i.xunlei.com",
            "Referer": "https://i.xunlei.com/xluser/auth/",
        },
    )
    r = r or {}
    if not r.get("verification_id"):
        raise ParseError("迅雷发送验证码失败：" + str(r.get("error_description") or r.get("error") or r)[:160])
    SMS_SESSIONS[phone] = {
        "verification_id": r["verification_id"],
        "captcha_token": cap,
        "device_id": did,
        "is_user": bool(r.get("is_user")),
        "at": time.time(),
    }
    if len(SMS_SESSIONS) > 100:
        for k, v in list(SMS_SESSIONS.items()):
            if time.time() - v["at"] > 600:
                SMS_SESSIONS.pop(k, None)
    return {"sent": True, "is_user": bool(r.get("is_user")), "device_id": did, "expires_in": int(r.get("expires_in") or 300)}


def xunlei_sms_login(phone_raw: str, code: str) -> dict:
    phone = norm_phone(phone_raw)
    sess = SMS_SESSIONS.get(phone)
    if not sess or time.time() - sess["at"] > 600:
        raise ParseError("验证码会话已过期，请重新获取验证码")
    code = re.sub(r"\D", "", code or "")
    if len(code) != 6:
        raise ParseError("请输入 6 位短信验证码")
    h = {
        "Content-Type": "application/json",
        "x-client-id": XL_QR_CLIENT,
        "x-device-id": sess["device_id"],
        "x-captcha-token": sess["captcha_token"],
        "Origin": "https://i.xunlei.com",
        "Referer": "https://i.xunlei.com/xluser/auth/",
    }
    v = Client().json(
        "POST",
        f"{XL_HOST}/v1/auth/verification/verify",
        json_body={"verification_id": sess["verification_id"], "verification_code": code, "client_id": XL_QR_CLIENT},
        headers=h,
    )
    v = v or {}
    vt = v.get("verification_token")
    if not vt:
        raise ParseError("短信验证码不正确或已过期：" + str(v.get("error_description") or v.get("error") or v)[:160])
    if not sess["is_user"]:
        raise ParseError("该手机号尚未注册迅雷，先用迅雷 App 注册后再来")
    cap, did = _xl_captcha("post:/v1/auth/signin", phone, sess["device_id"])
    h["x-captcha-token"] = cap
    s = Client().json(
        "POST",
        f"{XL_HOST}/v1/auth/signin",
        json_body={
            "username": phone,
            "verification_code": code,
            "verification_token": vt,
            "client_id": XL_QR_CLIENT,
        },
        headers=h,
    )
    s = s or {}
    token = s.get("access_token")
    if not token:
        raise ParseError("迅雷短信登录失败：" + str(s.get("error_description") or s.get("error") or s)[:160])
    uid = str(s.get("user_id") or "")
    if not uid:
        try:
            seg = token.split(".")[1] + "=" * (-len(token.split(".")[1]) % 4)
            uid = str((json.loads(base64.urlsafe_b64decode(seg))).get("user_id") or "")
        except Exception:
            pass
    SMS_SESSIONS.pop(phone, None)
    return {
        "auth": "Bearer " + token,
        "refresh": s.get("refresh_token", ""),
        "device_id": did,
        "user_id": uid,
    }
