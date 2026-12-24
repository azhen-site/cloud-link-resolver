#!/usr/bin/env python3
"""云链解析：多平台网盘分享链接 → 直链解析服务（本地 Web / PWA）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from flask import Flask, Response, g, jsonify, make_response, request, send_from_directory

from parsers.baidu import baidu
from parsers.common import ParseError, UA_PC, human_size
from parsers.detect import PLATFORM_NAMES, detect
from parsers.xl_sms import xunlei_sms_login, xunlei_sms_send
from parsers.quark_uc import quark, uc
from parsers.smslogin import baidu_sms_login, baidu_sms_send, ticket_to_creds
from parsers.xunlei import xunlei

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR") or (ROOT / "data"))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / "app.db"

ADAPTERS = {"quark": quark, "uc": uc, "xunlei": xunlei, "baidu": baidu}

CRED_FIELDS = {
    "quark": [("cookie", "Cookie（整段）", "优先用上方手机验证码登录；手动方式：浏览器 F12 → Application → Cookies 复制整段")],
    "uc": [("cookie", "Cookie（整段）", "优先用上方手机验证码登录；手动方式：浏览器 F12 → Application → Cookies 复制整段")],
    "baidu": [
        ("bduss", "BDUSS", "优先用上方手机验证码登录；手动方式：pan.baidu.com 的 Cookies → BDUSS（取直链必需）"),
        ("stoken", "STOKEN（可选）", "同 Cookies 里的 STOKEN，短信登录一般会自动获取"),
    ],
    "xunlei": [
        ("auth", "Authorization", "优先用上方手机验证码登录；手动方式：pan.xunlei.com 请求头 Authorization"),
        ("refresh", "refresh_token（可选）", "短信登录会自动保存，用于续期"),
        ("captcha_sign", "captcha_sign（可选）", "手动方式：抓包 captcha/init 的 meta.captcha_sign；不填则尝试游客签名"),
        ("captcha_ts", "captcha_ts（可选）", "同上 meta.timestamp"),
        ("device_id", "device_id（可选）", "32 位十六进制设备号，自动生成并记住"),
        ("user_id", "user_id（可选）", "迅雷账号 user_id，用于判断是否同号免转存"),
    ],
}

ENV_MAP = {
    ("quark", "cookie"): "QUARK_COOKIE",
    ("uc", "cookie"): "UC_COOKIE",
    ("baidu", "bduss"): "BDUSS",
    ("baidu", "stoken"): "BDUSS_STOKEN",
    ("xunlei", "auth"): "XUNLEI_AUTH",
    ("xunlei", "captcha_sign"): "XUNLEI_CAPTCHA_SIGN",
    ("xunlei", "captcha_ts"): "XUNLEI_CAPTCHA_TS",
    ("xunlei", "device_id"): "XUNLEI_DEVICE_ID",
    ("xunlei", "user_id"): "XUNLEI_USER_ID",
}

WEBLOGIN_BASES = {
    "quark": "https://uop.quark.cn/cas/",
    "uc": "https://api.open.uc.cn/cas/",
}
WEBLOGIN_SESSIONS: dict[str, requests.Session] = {}

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["JSON_AS_ASCII"] = False
ACCESS_PASSWORD = os.environ.get("ACCESS_PASSWORD", "").strip()
AUTH_SALT = hashlib.sha256(("cloudlink:" + ACCESS_PASSWORD).encode()).hexdigest()[:16]


def db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(DB, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE IF NOT EXISTS credentials (platform TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, share_url TEXT, "
            "pwd TEXT, title TEXT, result TEXT, created_at TEXT)"
        )
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def get_cred(platform: str) -> dict:
    row = db().execute("SELECT data FROM credentials WHERE platform=?", (platform,)).fetchone()
    saved = json.loads(row["data"]) if row else {}
    cred = {}
    for key, _label, _hint in CRED_FIELDS.get(platform, []):
        val = saved.get(key) or ""
        if not val:
            env_key = ENV_MAP.get((platform, key))
            if env_key:
                val = os.environ.get(env_key, "")
        if val:
            cred[key] = val
    return cred


def save_cred_updates(platform: str, updates: dict | None) -> None:
    if not updates:
        return
    row = db().execute("SELECT data FROM credentials WHERE platform=?", (platform,)).fetchone()
    saved = json.loads(row["data"]) if row else {}
    # 只回写用户自己存过的字段；环境变量兜底凭证的轮换值不落库、不外发
    for key, val in updates.items():
        if val and saved.get(key):
            saved[key] = val
    if saved:
        db().execute(
            "INSERT INTO credentials(platform,data,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(platform) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
            (platform, json.dumps(saved, ensure_ascii=False), now_iso()),
        )
        db().commit()


def save_cred(platform: str, updates: dict | None) -> None:
    """短信/官方登录页登录成功后写入完整凭证（可覆盖已有字段）。"""
    if not updates or platform not in CRED_FIELDS:
        return
    allowed = {k for k, _l, _h in CRED_FIELDS[platform]}
    clean = {k: str(v).strip() for k, v in updates.items() if k in allowed and v}
    if not clean:
        return
    row = db().execute("SELECT data FROM credentials WHERE platform=?", (platform,)).fetchone()
    saved = json.loads(row["data"]) if row else {}
    saved.update(clean)
    db().execute(
        "INSERT INTO credentials(platform,data,updated_at) VALUES(?,?,?) "
        "ON CONFLICT(platform) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
        (platform, json.dumps(saved, ensure_ascii=False), now_iso()),
    )
    db().commit()


def mask(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return val[:2] + "***"
    return val[:4] + "***" + val[-4:]


def auth_ok() -> bool:
    if not ACCESS_PASSWORD:
        return True
    token = request.cookies.get("lr_auth", "")
    expect = hmac.new(AUTH_SALT.encode(), ACCESS_PASSWORD.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(token, expect)


@app.before_request
def guard():
    if (request.path.startswith("/api/") or request.path.startswith("/dl/")
            or request.path.startswith("/wl/") or request.path.startswith("/app")):
        if not auth_ok():
            return jsonify({"ok": False, "error": "需要访问口令"}), 401


@app.errorhandler(ParseError)
def on_parse_error(exc: ParseError):
    return jsonify({"ok": False, "error": exc.message, "code": exc.code}), 400


@app.get("/")
def index():
    return send_from_directory(ROOT / "static", "index.html")


@app.get("/app.js")
def app_js():
    return send_from_directory(ROOT / "static", "app.js")


@app.get("/app.css")
def app_css():
    return send_from_directory(ROOT / "static", "app.css")


@app.get("/manifest.json")
def manifest():
    return send_from_directory(ROOT / "static", "manifest.json")


@app.get("/sw.js")
def service_worker():
    return send_from_directory(ROOT / "static", "sw.js")


@app.post("/api/login")
def login():
    pwd = (request.get_json(silent=True) or {}).get("password", "")
    if not ACCESS_PASSWORD:
        return jsonify({"ok": True})
    if not hmac.compare_digest(str(pwd), ACCESS_PASSWORD):
        return jsonify({"ok": False, "error": "口令不正确"}), 401
    token = hmac.new(AUTH_SALT.encode(), ACCESS_PASSWORD.encode(), hashlib.sha256).hexdigest()
    resp = make_response(jsonify({"ok": True}))
    resp.set_cookie("lr_auth", token, httponly=True, samesite="Lax", max_age=30 * 86400)
    return resp


@app.get("/api/status")
def status():
    rows = db().execute("SELECT platform, data FROM credentials").fetchall()
    saved = {r["platform"]: json.loads(r["data"]) for r in rows}
    platforms = {}
    for p, fields in CRED_FIELDS.items():
        vals = {}
        for key, label, hint in fields:
            raw = saved.get(p, {}).get(key) or os.environ.get(ENV_MAP.get((p, key), "_NONE_"), "")
            vals[key] = {"label": label, "hint": hint, "saved": bool(raw), "masked": mask(raw)}
        platforms[p] = {
            "name": PLATFORM_NAMES[p],
            "online": bool(get_cred(p).get(fields[0][0])),
            "fields": vals,
        }
    return jsonify({"ok": True, "auth_required": bool(ACCESS_PASSWORD), "platforms": platforms})


@app.post("/api/credentials/<platform>")
def save_credentials(platform: str):
    if platform not in CRED_FIELDS:
        return jsonify({"ok": False, "error": "未知平台"}), 404
    body = request.get_json(silent=True) or {}
    row = db().execute("SELECT data FROM credentials WHERE platform=?", (platform,)).fetchone()
    saved = json.loads(row["data"]) if row else {}
    for key, _label, _hint in CRED_FIELDS[platform]:
        if key in body and body[key] is not None:
            val = str(body[key]).strip()
            # 空字符串表示清空；"__keep__" 表示保留原值（前端掩码展示用）
            if val == "__keep__":
                continue
            if val:
                saved[key] = val
            else:
                saved.pop(key, None)
    db().execute(
        "INSERT INTO credentials(platform,data,updated_at) VALUES(?,?,?) "
        "ON CONFLICT(platform) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
        (platform, json.dumps(saved, ensure_ascii=False), now_iso()),
    )
    db().commit()
    return jsonify({"ok": True, "platform": platform})


@app.delete("/api/credentials/<platform>")
def delete_credentials(platform: str):
    db().execute("DELETE FROM credentials WHERE platform=?", (platform,))
    db().commit()
    return jsonify({"ok": True})


@app.post("/api/sms/send")
def api_sms_send():
    body = request.get_json(silent=True) or {}
    platform = body.get("platform") or "xunlei"
    phone = body.get("phone", "")
    try:
        if platform == "xunlei":
            out = xunlei_sms_send(phone)
        elif platform == "baidu":
            out = baidu_sms_send(phone)
        else:
            return jsonify({"ok": False, "error": "该平台请用内嵌官方登录页完成短信登录"}), 400
    except ParseError as exc:
        return jsonify({"ok": False, "error": exc.message}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": f"发送验证码失败：{exc}"}), 502
    return jsonify({"ok": True, "platform": platform, **out})


@app.post("/api/sms/login")
def api_sms_login():
    body = request.get_json(silent=True) or {}
    platform = body.get("platform") or "xunlei"
    phone = body.get("phone", "")
    code = body.get("code", "")
    try:
        if platform == "xunlei":
            creds = xunlei_sms_login(phone, code)
        elif platform == "baidu":
            creds = baidu_sms_login(phone, code)
        else:
            return jsonify({"ok": False, "error": "该平台请用内嵌官方登录页完成短信登录"}), 400
    except ParseError as exc:
        return jsonify({"ok": False, "error": exc.message}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": f"验证码登录失败：{exc}"}), 502
    save_cred(platform, creds)
    return jsonify({"ok": True, "platform": platform, "name": PLATFORM_NAMES[platform], "online": True})


WEBLOGIN_CAPTURE_JS = (
    "<script>(function(){window.addEventListener('message',function(e){"
    "var d=e&&e.data;if(!d)return;var t=d.service_ticket||(typeof d==='string'&&d.indexOf('service_ticket')>=0?null:null);"
    "if(!t&&typeof d==='string'){try{d=JSON.parse(d)}catch(_){}}"
    "t=t||(d&&d.service_ticket)||(d&&d.data&&d.data.service_ticket);"
    "if(!t)return;"
    "fetch('/api/weblogin/ticket',{method:'POST',headers:{'Content-Type':'application/json'},"
    "body:JSON.stringify({platform:location.pathname.split('/')[2],ticket:t})})"
    ".then(function(r){return r.json()}).then(function(j){"
    "window.parent.postMessage({type:'lr_login_done',ok:!!j.ok,error:j.error||'',platform:j.platform||''},'*');"
    "});},false)})();</script>"
)


def _wl_session() -> requests.Session:
    sid = request.cookies.get("wl_sid", "")
    if not re.fullmatch(r"[0-9a-f]{32}", sid or ""):
        return requests.Session()
    return WEBLOGIN_SESSIONS.setdefault(sid, requests.Session())


@app.route("/wl/<platform>/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/wl/<platform>/<path:path>", methods=["GET", "POST"])
def weblogin_proxy(platform: str, path: str):
    """内嵌官方登录页（夸克/UC 短信 + 滑块）：同源代理，自动捕获登录票据。"""
    base = WEBLOGIN_BASES.get(platform)
    if not base:
        return jsonify({"ok": False, "error": "该平台不支持内嵌登录"}), 404
    if platform == "quark":
        init = "/wl/quark/custom/login?custom_login_type=mobile&client_id=532&display=pc"
    else:
        init = "/wl/uc/custom/login?custom_login_type=mobile&client_id=381&display=pc"
    if not path:
        return Response("", status=302, headers={"Location": init})
    sess = _wl_session()
    if request.method not in ("GET", "POST", "HEAD"):
        return jsonify({"ok": False, "error": "不支持的方法"}), 405
    headers = {
        "User-Agent": request.headers.get("User-Agent", UA_PC),
        "Accept": request.headers.get("Accept", "*/*"),
    }
    if request.method == "POST":
        headers["Content-Type"] = request.headers.get("Content-Type", "application/x-www-form-urlencoded")
        headers["Origin"] = base.split("/")[0] + "//" + base.split("/")[2]
    ref = request.headers.get("Referer", "")
    if ref and request.host_url.rstrip("/") in ref:
        headers["Referer"] = base
    if request.headers.get("X-Requested-With"):
        headers["X-Requested-With"] = request.headers["X-Requested-With"]
    try:
        up = sess.request(
            request.method, base + path, data=request.get_data(), headers=headers,
            params=request.query_string.decode("utf-8", "ignore") or None,
            timeout=(10, 20), allow_redirects=False,
        )
    except requests.RequestException as exc:
        return jsonify({"ok": False, "error": f"官方登录页连接失败：{exc}"}), 502
    ctype = up.headers.get("Content-Type", "")
    body = up.content
    prefix = f"/wl/{platform}/"
    if any(k in ctype.lower() for k in ("text/", "javascript", "json", "xml")):
        try:
            text = body.decode(up.encoding or "utf-8", "replace")
        except LookupError:
            text = body.decode("utf-8", "replace")
        text = text.replace(base, prefix)
        if "html" in ctype.lower() and "</body>" in text.lower():
            text = re.sub(r"</body>", WEBLOGIN_CAPTURE_JS + "</body>", text, flags=re.I)
        body = text.encode("utf-8")
    resp_headers = {}
    for key in ("Content-Type", "Cache-Control", "Pragma", "Expires"):
        if up.headers.get(key):
            resp_headers[key] = up.headers[key]
    loc = up.headers.get("Location", "")
    if loc.startswith(base):
        resp_headers["Location"] = prefix + loc[len(base):]
    elif loc.startswith("https://passport.baidu.com") or loc.startswith("https://uop.quark.cn") or loc.startswith("https://api.open.uc.cn"):
        resp_headers["Location"] = loc
    resp = Response(body, status=up.status_code, headers=resp_headers)
    resp.set_cookie("wl_sid", request.cookies.get("wl_sid") or uuid.uuid4().hex,
                    httponly=True, samesite="Lax", max_age=1800, path="/")
    return resp


@app.post("/api/weblogin/ticket")
def api_weblogin_ticket():
    body = request.get_json(silent=True) or {}
    platform = body.get("platform", "")
    if platform not in WEBLOGIN_BASES:
        return jsonify({"ok": False, "error": "未知平台"}), 400
    try:
        creds = ticket_to_creds(platform, body.get("ticket", ""))
    except ParseError as exc:
        return jsonify({"ok": False, "error": exc.message}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": f"换取登录态失败：{exc}"}), 502
    save_cred(platform, creds)
    return jsonify({"ok": True, "platform": platform, "name": PLATFORM_NAMES[platform], "online": True})


@app.post("/api/detect")
def api_detect():
    body = request.get_json(silent=True) or {}
    return jsonify({"ok": True, **detect(body.get("url", ""), body.get("platform", "auto"))})


def remember(platform: str, share_url: str, pwd: str, result: dict) -> int:
    title = ""
    files = result.get("files") or []
    if files:
        title = files[0].get("name", "")
        if len(files) > 1:
            title = f"{title} 等 {len(files)} 个文件"
    cur = db().execute(
        "INSERT INTO history(platform,share_url,pwd,title,result,created_at) VALUES(?,?,?,?,?,?)",
        (platform, share_url, pwd, title or result.get("platform_name", PLATFORM_NAMES[platform]),
         json.dumps(result, ensure_ascii=False), now_iso()),
    )
    db().commit()
    return cur.lastrowid


@app.post("/api/list")
def api_list():
    body = request.get_json(silent=True) or {}
    info = detect(body.get("url", ""), body.get("platform", "auto"))
    platform = info["platform"]
    pwd = body.get("pwd") or info["pwd"]
    ctx = body.get("ctx") or None
    if ctx and ctx.get("platform") != platform:
        ctx = None
    cred = get_cred(platform)
    adapter = ADAPTERS[platform]
    out = adapter.list(info["share_id"], pwd, cred, ctx)
    save_cred_updates(platform, out.get("cred_update"))
    result = {
        "ok": True,
        "platform": platform,
        "platform_name": PLATFORM_NAMES[platform],
        "share_url": info["url"],
        "pwd": pwd,
        "ctx": {**out["ctx"], "platform": platform},
        "files": [
            {**f, "size_text": human_size(f.get("size"))}
            for f in out["files"]
        ],
        "route": out.get("route", ""),
    }
    if not ctx:
        hid = remember(platform, info["url"], pwd, result)
        result["history_id"] = hid
    return jsonify(result)


@app.post("/api/direct")
def api_direct():
    body = request.get_json(silent=True) or {}
    platform = body.get("platform", "")
    if platform not in ADAPTERS:
        return jsonify({"ok": False, "error": "未知平台"}), 400
    ctx = body.get("ctx") or {}
    file = body.get("file") or {}
    if not ctx or not file.get("id"):
        return jsonify({"ok": False, "error": "缺少会话或文件 id，请重新解析"}), 400
    cred = get_cred(platform)
    out = ADAPTERS[platform].direct(ctx, file, cred)
    save_cred_updates(platform, out.get("cred_update"))
    return jsonify({"ok": True, **out, "size_text": human_size(out.get("size"))})


@app.post("/api/parse")
def api_parse():
    """一步解析：列目录 + 逐个取直链。"""
    body = request.get_json(silent=True) or {}
    info = detect(body.get("url", ""), body.get("platform", "auto"))
    platform = info["platform"]
    pwd = body.get("pwd") or info["pwd"]
    limit = max(1, min(100, int(body.get("limit") or 30)))
    cred = get_cred(platform)
    adapter = ADAPTERS[platform]
    listed = adapter.list(info["share_id"], pwd, cred, None)
    save_cred_updates(platform, listed.get("cred_update"))
    ctx = {**listed["ctx"], "platform": platform}
    files, dirs, errors = [], [], []
    for f in listed["files"]:
        if f.get("dir"):
            dirs.append(f["name"])
            continue
        if len(files) >= limit:
            break
        try:
            out = adapter.direct(ctx, f, cred)
            save_cred_updates(platform, out.get("cred_update"))
            files.append({
                "name": out.get("name") or f["name"],
                "size": out.get("size") or f.get("size") or 0,
                "size_text": human_size(out.get("size") or f.get("size")),
                "url": out["url"],
                "headers": out.get("headers") or {},
                "note": out.get("note") or "",
            })
        except ParseError as exc:
            errors.append({"name": f["name"], "error": exc.message})
    result = {
        "ok": True,
        "platform": platform,
        "platform_name": PLATFORM_NAMES[platform],
        "share_url": info["url"],
        "pwd": pwd,
        "ctx": ctx,
        "files": files,
        "dirs": dirs,
        "errors": errors,
    }
    result["history_id"] = remember(platform, info["url"], pwd, result)
    return jsonify(result)


@app.get("/api/history")
def api_history():
    rows = db().execute("SELECT id,platform,share_url,pwd,title,result,created_at FROM history ORDER BY id DESC LIMIT 100").fetchall()
    items = []
    for r in rows:
        try:
            res = json.loads(r["result"])
        except Exception:
            res = {}
        files = res.get("files") or []
        items.append({
            "id": r["id"],
            "platform": r["platform"],
            "platform_name": PLATFORM_NAMES.get(r["platform"], r["platform"]),
            "share_url": r["share_url"],
            "pwd": r["pwd"],
            "title": r["title"],
            "count": len(files),
            "size_text": human_size(sum(int(f.get("size") or 0) for f in files)),
            "created_at": r["created_at"],
        })
    return jsonify({"ok": True, "items": items})


@app.get("/api/history/<int:hid>")
def api_history_one(hid: int):
    row = db().execute("SELECT * FROM history WHERE id=?", (hid,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "记录不存在"}), 404
    return jsonify({"ok": True, **json.loads(row["result"]), "history_id": hid, "created_at": row["created_at"]})


@app.delete("/api/history/<int:hid>")
def api_history_delete(hid: int):
    db().execute("DELETE FROM history WHERE id=?", (hid,))
    db().commit()
    return jsonify({"ok": True})


@app.delete("/api/history")
def api_history_clear():
    db().execute("DELETE FROM history")
    db().commit()
    return jsonify({"ok": True})


@app.get("/dl/<int:hid>/<int:idx>")
def download_proxy(hid: int, idx: int):
    """带必要请求头转发下载，解决浏览器/下载器无法附带 Cookie/UA 的问题。"""
    row = db().execute("SELECT result FROM history WHERE id=?", (hid,)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "记录不存在"}), 404
    files = (json.loads(row["result"]) or {}).get("files") or []
    if idx < 0 or idx >= len(files):
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    f = files[idx]
    url = f.get("url")
    if not url:
        return jsonify({"ok": False, "error": "直链为空，请重新解析"}), 404
    if request.args.get("mode") == "redirect" and not (f.get("headers") or {}).get("Cookie"):
        return Response("", status=302, headers={"Location": url})

    need = f.get("headers") or {}
    headers = {"User-Agent": need.get("User-Agent", "Mozilla/5.0")}
    if need.get("Cookie"):
        headers["Cookie"] = need["Cookie"]
    if need.get("Referer"):
        headers["Referer"] = need["Referer"]
    rng = request.headers.get("Range")
    if rng:
        headers["Range"] = rng
    try:
        upstream = requests.get(url, headers=headers, stream=True, timeout=(15, 60), allow_redirects=True)
    except requests.RequestException as exc:
        return jsonify({"ok": False, "error": f"上游连接失败：{exc}"}), 502
    if upstream.status_code >= 400:
        upstream.close()
        return jsonify({"ok": False, "error": f"上游返回 HTTP {upstream.status_code}，直链可能已过期，请重新解析"}), 502
    resp_headers = {}
    for key in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified"):
        if upstream.headers.get(key):
            resp_headers[key] = upstream.headers[key]
    name = f.get("name") or "download"
    resp_headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name)}"
    return Response(
        upstream.iter_content(chunk_size=65536),
        status=upstream.status_code,
        headers=resp_headers,
    )


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8899"))
    if host != "127.0.0.1" and not ACCESS_PASSWORD:
        print("警告：监听非回环地址但未设置 ACCESS_PASSWORD，任何人都能访问本机凭证配置的解析服务")
    app.run(host=host, port=port, threaded=True, debug=False)
