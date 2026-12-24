"""迅雷云盘分享适配器（captcha/init + 安卓游客列目录 + 登录转存取链）。"""

from __future__ import annotations

import base64
import json
import re
import time

from .common import Client, ParseError, UA_XL_ANDROID, fmt_err, md5_hex, random_hex

XL_CLIENT_ID = "XQPcCPdgZmIQB9Vw"
XL_ANDROID = {
    "client_id": "Xp6vsxz_7IYVw2BB",
    "version": "8.31.0.9726",
    "pkg": "com.xunlei.downloadprovider",
    "salts": [
        "9uJNVj/wLmdwKrJaVj/omlQ",
        "Oz64Lp0GigmChHMf/6TNfxx7O9PyopcczMsnf",
        "Eb+L7Ce+Ej48u",
        "jKY0",
        "ASr0zCl6v8W4aidjPK5KHd1Lq3t+vBFf41dqv5+fnOd",
        "wQlozdg6r1qxh0eRmt3QgNXOvSZO6q/GXK",
        "gmirk+ciAvIgA/cxUUCema47jr/YToixTT+Q6O",
        "5IiCoM9B1/788ntB",
        "P07JH0h6qoM6TSUAK2aL9T5s2QBVeY9JWvalf",
        "+oK0AN",
    ],
    "ua": UA_XL_ANDROID,
}


class XunleiAdapter:
    def __init__(self, base: str = "https://api-pan.xunlei.com/drive/v1", shield: str = "https://xluser-ssl.xunlei.com/v1"):
        self.base = base.rstrip("/")
        self.shield = shield.rstrip("/")

    def _captcha_init(self, body: dict) -> str:
        c = Client()
        d = c.json(
            "POST",
            f"{self.shield}/shield/captcha/init",
            json_body=body,
            headers={"Content-Type": "application/json", "Referer": "https://pan.xunlei.com/"},
        )
        d = d or {}
        token = d.get("captcha_token") or (d.get("data") or {}).get("captcha_token")
        if token:
            return token
        verify_url = d.get("url") or (d.get("data") or {}).get("url")
        if verify_url:
            raise ParseError(f"迅雷要求先完成一次人工验证，请在浏览器打开后重试：{verify_url}")
        raise ParseError(fmt_err("迅雷验证码令牌获取失败", d))

    def _captcha_android(self, action: str, cred: dict) -> tuple[dict, bool]:
        did = (cred.get("device_id") or "").strip()
        if not re.fullmatch(r"[0-9a-f]{32}", did):
            did = random_hex(32)
            updated = True
        else:
            updated = False
        ts = str(int(time.time() * 1000))
        sign_str = XL_ANDROID["client_id"] + XL_ANDROID["version"] + XL_ANDROID["pkg"] + did + ts
        for salt in XL_ANDROID["salts"]:
            sign_str = md5_hex(sign_str + salt)
        token = self._captcha_init({
            "client_id": XL_ANDROID["client_id"],
            "device_id": did,
            "action": action,
            "meta": {
                "username": "", "phone_number": "", "email": "",
                "package_name": XL_ANDROID["pkg"],
                "client_version": XL_ANDROID["version"],
                "captcha_sign": "1." + sign_str,
                "timestamp": ts,
                "user_id": "0",
            },
            "redirect_uri": "xlaccsdk01://xunlei.com/callback?state=harbor",
        })
        return {"token": token, "did": did, "client_id": XL_ANDROID["client_id"], "ua": XL_ANDROID["ua"]}, updated

    def _captcha_stored(self, action: str, cred: dict) -> dict:
        did = (cred.get("device_id") or "").strip()
        if not re.fullmatch(r"[0-9a-f]{32}", did):
            did = random_hex(32)
        token = self._captcha_init({
            "client_id": (cred.get("client_id") or "").strip() or XL_CLIENT_ID,
            "device_id": did,
            "action": action,
            "meta": {
                "username": "", "phone_number": "", "email": "",
                "package_name": "pan.xunlei.com",
                "client_version": (cred.get("client_version") or "").strip() or "1.92.89",
                "captcha_sign": cred.get("captcha_sign", "").strip(),
                "timestamp": str(cred.get("captcha_ts") or "").strip(),
                "user_id": (cred.get("user_id") or "").strip(),
            },
            "captcha_token": "",
            "redirect_uri": "xlaccsdk01://xunlei.com/callback?state=harbor",
        })
        return {"token": token, "did": did, "client_id": (cred.get("client_id") or "").strip() or XL_CLIENT_ID}

    def captcha(self, action: str, cred: dict, allow_android: bool = True) -> dict:
        if cred.get("captcha_sign") and cred.get("captcha_ts"):
            return self._captcha_stored(action, cred)
        if not allow_android:
            raise ParseError("迅雷取链需要有效的抓包验证码签名，请填写 captcha_sign / captcha_ts 或使用登录令牌")
        cap, _ = self._captcha_android(action, cred)
        return cap

    def _headers(self, cap: dict, cred: dict) -> dict:
        h = {
            "x-client-id": cap.get("client_id") or XL_CLIENT_ID,
            "x-device-id": cap["did"],
            "x-captcha-token": cap["token"],
            "Referer": "https://pan.xunlei.com/",
            "Origin": "https://pan.xunlei.com",
        }
        if cap.get("ua"):
            h["User-Agent"] = cap["ua"]
        if cred.get("auth"):
            h["Authorization"] = cred["auth"].strip()
        return h

    def _map_files(self, data: dict) -> list[dict]:
        return [
            {
                "id": str(f.get("id", "")),
                "name": f.get("name", ""),
                "size": int(f.get("size") or 0),
                "dir": f.get("kind") == "drive#folder",
            }
            for f in (data.get("files") or [])
        ]

    def _call_list(self, share_id: str, pwd: str, parent_id: str, pass_token: str, cap: dict, cred: dict) -> dict:
        c = Client()
        h = self._headers(cap, cred)
        if not parent_id:
            url = (
                f"{self.base}/share?share_id={share_id}&pass_code={pwd or ''}"
                f"&pass_code_token={pass_token}&limit=100&page_token=&scene=NORMAL&order=DEFAULT_ORDER"
            )
            data = c.json("GET", url, headers=h)
            if not isinstance(data, dict) or data.get("error"):
                raise ParseError(fmt_err("迅雷列目录失败", data), raw=data)
            return data
        files, token = [], pass_token
        page_token = ""
        for _ in range(20):
            url = (
                f"{self.base}/share/detail?share_id={share_id}&parent_id={parent_id}"
                f"&pass_code_token={token}&limit=100&keyword=&page_token={page_token}"
            )
            data = c.json("GET", url, headers=h)
            if not isinstance(data, dict) or data.get("error"):
                raise ParseError(fmt_err("迅雷列目录失败", data), raw=data)
            files.extend(data.get("files") or [])
            if data.get("pass_code_token"):
                token = data["pass_code_token"]
            page_token = data.get("next_page_token") or ""
            if not page_token:
                break
        return {"files": files, "pass_code_token": token}

    def list(self, share_id: str, pwd: str, cred: dict, ctx: dict | None = None) -> dict:
        ctx = ctx or {}
        parent_id = str(ctx.get("dir") or "")
        action = "get:/drive/v1/share/detail" if parent_id else "get:/drive/v1/share"
        pass_token = ctx.get("pass_token") or ""
        cred_update = None
        try:
            cap, new_did = self._captcha_android(action, cred)
            if new_did:
                cred_update = {"device_id": cap["did"]}
            data = self._call_list(share_id, pwd, parent_id, pass_token, cap, {})
            route = "安卓游客"
        except ParseError as guest_err:
            if not cred.get("auth"):
                raise guest_err
            cap = self.captcha(action, cred, allow_android=True)
            data = self._call_list(share_id, pwd, parent_id, pass_token, cap, cred)
            route = "登录态"
            if cap["did"] != (cred.get("device_id") or ""):
                cred_update = {"device_id": cap["did"]}
        return {
            "ctx": {
                "share_id": share_id,
                "dir": parent_id,
                "sharer_id": str((data.get("user_info") or {}).get("user_id") or ctx.get("sharer_id") or ""),
                "pass_token": data.get("pass_code_token") or pass_token,
                "cap_token": cap["token"],
                "cap_did": cap["did"],
            },
            "files": self._map_files(data),
            "route": route,
            "cred_update": cred_update,
        }

    @staticmethod
    def my_user_id(auth: str) -> str:
        part = (auth or "").replace("Bearer ", "").strip().split(".")[1] if "." in (auth or "") else ""
        if not part:
            return ""
        try:
            payload = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            return str(payload.get("user_id") or payload.get("sub") or payload.get("uid") or "")
        except Exception:
            return ""

    def _get_link(self, file_id: str, cred: dict) -> str:
        action = f"get:/drive/v1/files/{file_id}"
        cap = self.captcha(action, cred, allow_android=False)
        c = Client()
        data = c.json("GET", f"{self.base}/files/{file_id}?space=&usage=CONSUME", headers=self._headers(cap, cred))
        if not isinstance(data, dict) or data.get("error"):
            raise ParseError(fmt_err("迅雷取链失败", data), raw=data)
        for v in (data.get("links") or {}).values():
            if isinstance(v, dict) and v.get("url"):
                return v["url"]
        if data.get("web_content_link"):
            return data["web_content_link"]
        for m in (data.get("medias") or []):
            link = (m.get("link") or {}).get("url")
            if link:
                return link
        return ""

    def direct(self, ctx: dict, file: dict, cred: dict) -> dict:
        auth = (cred.get("auth") or "").strip()
        if not auth:
            raise ParseError("迅雷取链需要登录：请在「凭证」里填入 pan.xunlei.com 抓包得到的 Authorization（Bearer ...）")
        cred = {**cred, "auth": auth if auth.lower().startswith("bearer ") else f"Bearer {auth}"}
        c = Client()
        my_id = (cred.get("user_id") or "").strip() or self.my_user_id(auth)
        sharer_id = str(ctx.get("sharer_id") or "")
        if my_id and sharer_id and my_id == sharer_id:
            own_id = file["id"]
        else:
            cap_r = self.captcha("post:/drive/v1/share/restore", cred, allow_android=False)
            h_r = self._headers(cap_r, cred)
            c.post(
                f"{self.base}/settings",
                json_body={"item": "restore_path", "value": ""},
                headers={**h_r, "Content-Type": "application/json"},
            )
            time.sleep(0.8)
            rr = c.json(
                "POST",
                f"{self.base}/share/restore",
                json_body={
                    "parent_id": "",
                    "share_id": ctx["share_id"],
                    "pass_code_token": ctx.get("pass_token") or "",
                    "ancestor_ids": [ctx["dir"]] if ctx.get("dir") else [],
                    "file_ids": [file["id"]],
                    "specify_parent_id": True,
                },
                headers={**h_r, "Content-Type": "application/json"},
            )
            rr = rr or {}
            if rr.get("error"):
                raise ParseError(fmt_err("迅雷转存失败", rr))
            trace = {}
            try:
                trace = json.loads((rr.get("params") or {}).get("trace_file_ids") or "{}")
            except Exception:
                pass
            own_id = trace.get(file["id"]) or rr.get("file_id") or ""
            if not own_id:
                raise ParseError("迅雷转存没返回新文件 id，请稍后重试")

        link = self._get_link(own_id, cred)
        if not link and re.search(r"\.(zip|7z|rar)$", file["name"], re.I):
            cap_p = self.captcha(f"patch:/drive/v1/files/{own_id}", cred, allow_android=False)
            c.patch(
                f"{self.base}/files/{own_id}",
                json_body={"name": f"{file['name']}.{random.randint(100, 999)}", "space": ""},
                headers={**self._headers(cap_p, cred), "Content-Type": "application/json"},
            )
            time.sleep(0.8)
            link = self._get_link(own_id, cred)
        if not link:
            raise ParseError("迅雷取链失败：文件已转存但详情未给直链，可能需在迅雷 App 内确认")
        return {
            "url": link,
            "name": file["name"],
            "size": file.get("size", 0),
            "headers": {},
            "note": "迅雷直链约 6 小时有效、无需额外请求头；若发生转存，文件会留在你自己迅雷云盘根目录。",
        }


xunlei = XunleiAdapter()
