"""手机验证码登录：百度直连短信 + 夸克/UC service_ticket 换取 Cookie。

夸克/UC 的短信发送受阿里云滑块保护，故由官方登录页（内嵌在应用内）完成，
这里负责把登录成功后的 service_ticket 换成 pan.quark.cn / drive.uc.cn 的 Cookie。
"""

from __future__ import annotations

import json
import re
import time
import uuid

from .common import Client, ParseError, UA_PC, form
from .xl_sms import cookie_dict, cookie_str, norm_phone

BAIDU_AK = "1e3f2dd1c81f2075171a547893391274"
BAIDU_SMS_SESSIONS: dict[str, dict] = {}


def _err(j: dict, fallback: str) -> str:
    info = (j or {}).get("errInfo") or {}
    return str(info.get("msg") or info.get("message") or j or fallback)[:160]


def baidu_sms_send(phone_raw: str) -> dict:
    """获取百度 wappass 的 tk/ds 并请求发送短信验证码。"""
    phone = norm_phone(phone_raw)
    c = Client()
    r = c.get(f"https://wappass.baidu.com/viewlog?ak={BAIDU_AK}", headers={"User-Agent": UA_PC})
    try:
        data = (json.loads(r.text) or {}).get("data") or {}
    except ValueError:
        raise ParseError("百度登录态初始化失败，请稍后重试")
    tk, ds = data.get("tk", ""), data.get("ds", "")
    if not tk or not ds:
        raise ParseError("百度风控参数获取失败，请稍后重试")
    gid = uuid.uuid4().hex.upper()
    traceid = uuid.uuid4().hex.upper()
    body = {
        "username": phone,
        "tpl": "netdisk",
        "clientfrom": "native",
        "client": "android",
        "adapter": "3",
        "gid": gid,
        "ds": ds,
        "tk": tk,
        "traceid": traceid,
        "vcodestr": "",
        "vcodesign": "",
        "verifycode": "",
    }
    r2 = c.post(
        "https://wappass.baidu.com/wp/api/login/sms",
        data=form(body),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": UA_PC,
            "Referer": "https://passport.baidu.com/v2/?login&tpl=netdisk",
            "Origin": "https://wappass.baidu.com",
        },
    )
    try:
        j = json.loads(r2.text)
    except ValueError:
        raise ParseError("百度短信接口返回异常：" + r2.text[:120])
    info = j.get("errInfo") or {}
    if info.get("no") != 0:
        raise ParseError("百度发送验证码失败：" + _err(j, "未知错误"))
    d = j.get("data") or {}
    BAIDU_SMS_SESSIONS[phone] = {
        "tk": tk,
        "ds": ds,
        "gid": gid,
        "traceid": d.get("traceid") or traceid,
        "cookies": cookie_dict(r2),
        "at": time.time(),
    }
    for k, v in list(BAIDU_SMS_SESSIONS.items()):
        if time.time() - v["at"] > 600:
            BAIDU_SMS_SESSIONS.pop(k, None)
    return {"sent": True, "sms_code_length": int(d.get("smsCodeLength") or 6), "need_captcha": bool(d.get("vcodestr"))}


def baidu_sms_login(phone_raw: str, code: str) -> dict:
    phone = norm_phone(phone_raw)
    sess = BAIDU_SMS_SESSIONS.get(phone)
    if not sess or time.time() - sess["at"] > 600:
        raise ParseError("验证码会话已过期，请重新获取验证码")
    smsvc = re.sub(r"\D", "", code or "")
    if len(smsvc) < 4 or len(smsvc) > 8:
        raise ParseError("请输入收到的短信验证码")
    c = Client()
    body = {
        "username": phone,
        "mobilenum": phone,
        "smsverify": "1",
        "smsvc": smsvc,
        "sms": "1",
        "tpl": "netdisk",
        "clientfrom": "native",
        "client": "android",
        "adapter": "3",
        "gid": sess["gid"],
        "ds": sess["ds"],
        "tk": sess["tk"],
        "traceid": sess["traceid"],
    }
    r = c.post(
        f"https://wappass.baidu.com/wp/api/login?v={int(time.time() * 1000)}",
        data=form(body),
        cookie=cookie_str(sess["cookies"]),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": UA_PC,
            "Referer": "https://passport.baidu.com/v2/?login&tpl=netdisk",
            "Origin": "https://wappass.baidu.com",
        },
    )
    try:
        j = json.loads(r.text)
    except ValueError:
        raise ParseError("百度验证码登录返回异常：" + r.text[:120])
    info = j.get("errInfo") or {}
    jar = dict(sess["cookies"])
    jar.update(cookie_dict(r))
    bduss = jar.get("BDUSS") or (j.get("data") or {}).get("BDUSS") or ""
    stoken = jar.get("STOKEN") or (j.get("data") or {}).get("STOKEN") or ""
    if info.get("no") != 0 or not bduss:
        raise ParseError("百度验证码登录失败：" + _err(j, "未拿到 BDUSS，请稍后重试"))
    BAIDU_SMS_SESSIONS.pop(phone, None)
    return {"bduss": bduss, "stoken": stoken}


def ticket_to_creds(platform: str, ticket: str) -> dict:
    """夸克 / UC 官方登录页回传 service_ticket → 换取网盘 Cookie。"""
    ticket = str(ticket or "").strip()
    if not ticket or not re.fullmatch(r"[A-Za-z0-9._%+\-/=]+", ticket):
        raise ParseError("登录票据无效，请重新登录")
    c = Client()
    jar: dict[str, str] = {}
    if platform == "quark":
        steps = [
            (f"https://pan.quark.cn/account/info?st={ticket}", UA_PC, "https://pan.quark.cn/"),
            ("https://pan.quark.cn/", UA_PC, "https://pan.quark.cn/"),
            ("https://drive-pc.quark.cn/1/clouddrive/config?pr=ucpro&fr=pc", UA_PC, "https://pan.quark.cn/"),
        ]
        need = ("__puus=", "__pus=")
    elif platform == "uc":
        steps = [
            (f"https://drive.uc.cn/account/info?st={ticket}", UA_PC, "https://drive.uc.cn/"),
            ("https://drive.uc.cn/", UA_PC, "https://drive.uc.cn/"),
            ("https://pc-api.uc.cn/1/clouddrive/file/sort?pr=UCBrowser&fr=pc&_size=50&_page=1&_fetch_total=1&_sort=file_type:asc,updated_at:desc",
             "Mozilla/5.0 (Linux; U; Android 13; zh-CN; M2012K11AC Build/TKQ1.220829.002) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/100.0.4896.58 UCBrowser/17.4.2.2112 Mobile Safari/537.36",
             "https://drive.uc.cn/"),
        ]
        need = ("__pus=", "__puus=")
    else:
        raise ParseError("该平台不支持票据登录")
    for u, ua, ref in steps:
        r = c.get(u, ua=ua, cookie=cookie_str(jar), headers={"Referer": ref})
        jar.update(cookie_dict(r))
    cookie = cookie_str(jar)
    if not any(k in cookie for k in need):
        raise ParseError("登录成功但未换到有效 Cookie，请重试")
    return {"cookie": cookie}
