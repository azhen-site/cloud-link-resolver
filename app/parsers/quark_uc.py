"""夸克 / UC 网盘适配器（同系双网关）。"""

from __future__ import annotations

import random
import time

from .common import Client, ParseError, UA_QUARK_DL, UA_UC_DL, fmt_err

QUARK_CODES = {
    "41006": "分享不存在",
    "41004": "文件不存在",
    "41007": "提取码不正确",
    "41008": "需要提取码",
    "41010": "文件涉及违规内容",
    "41011": "分享地址已失效",
    "41012": "好友已取消了分享",
    "41031": "分享者用户封禁链接查看受限",
    "23018": "文件超出游客/账号下载大小限制",
}


class QuarkFamily:
    def __init__(self, host: str, pr: str, label: str, dl_ua: str, base: str = ""):
        self.host = host
        self.pr = pr
        self.label = label
        self.dl_ua = dl_ua
        self.base = (base or f"https://{host}/1/clouddrive").rstrip("/")
        self.referer = f"https://{'pan.quark.cn' if 'quark' in host else 'drive.uc.cn'}/"

    def qnow(self) -> str:
        dt = 600 + random.randint(0, 8999)
        return f"pr={self.pr}&fr=pc&uc_param_str=&__dt={dt}&__t={int(time.time() * 1000)}"

    def _client(self, cookie: str = "", ua: str | None = None) -> Client:
        return Client(cookie=cookie, ua=ua or "Mozilla/5.0")

    def _check(self, data, prefix: str):
        if not isinstance(data, dict) or data.get("status") != 200 or not data.get("data"):
            raise ParseError(fmt_err(prefix, data, QUARK_CODES), code=(data or {}).get("code"), raw=data)
        return data["data"]

    def share_token(self, pwd_id: str, pwd: str, cookie: str = "") -> str:
        c = self._client(cookie)
        d = c.json(
            "POST",
            f"{self.base}/share/sharepage/token?{self.qnow()}",
            json_body={"pwd_id": pwd_id, "passcode": pwd or ""},
            headers={"Content-Type": "application/json", "Referer": self.referer},
        )
        data = self._check(d, f"{self.label}获取分享令牌失败")
        stoken = data.get("stoken")
        if not stoken:
            raise ParseError(f"{self.label}分享令牌为空", raw=data)
        return stoken

    def list(self, share_id: str, pwd: str, cred: dict, ctx: dict | None = None) -> dict:
        ctx = ctx or {}
        pwd_id = ctx.get("pwd_id") or share_id
        stoken = ctx.get("stoken") or self.share_token(pwd_id, pwd, cred.get("cookie", ""))
        pdir = str(ctx.get("dir") or "0")
        cookie = ctx.get("cookie") or cred.get("cookie", "")
        c = self._client(cookie)
        url = (
            f"{self.base}/share/sharepage/detail?{self.qnow()}"
            f"&pwd_id={pwd_id}&stoken={stoken}&pdir_fid={pdir}"
            "&force=0&_page=1&_size=100&_sort=file_type:asc,file_name:asc"
        )
        data = self._check(c.json("GET", url, headers={"Referer": self.referer}), f"{self.label}列目录失败")
        files = [
            {
                "id": str(f.get("fid", "")),
                "name": f.get("file_name", ""),
                "size": int(f.get("size") or 0),
                "dir": bool(f.get("dir")),
                "token": f.get("share_fid_token") or "",
            }
            for f in (data.get("list") or [])
        ]
        return {
            "ctx": {
                "pwd_id": pwd_id,
                "stoken": stoken,
                "dir": pdir,
                "cookie": str(c.jar),
            },
            "files": files,
            "cred_update": {"cookie": str(c.jar)} if str(c.jar) != (cred.get("cookie") or "") else None,
        }

    def _download_call(self, cookie: str, body: dict) -> str:
        c = self._client(cookie, ua=self.dl_ua)
        d = c.json(
            "POST",
            f"{self.base}/file/download?{self.qnow()}",
            json_body=body,
            headers={"Content-Type": "application/json", "Referer": self.referer, "User-Agent": self.dl_ua},
        )
        data = self._check(d, f"{self.label}取直链失败")
        first = data[0] if isinstance(data, list) and data else (data.get("entities") or [{}])[0] if isinstance(data, dict) else {}
        link = first.get("download_url") if isinstance(first, dict) else None
        if not link and isinstance(data, dict):
            link = data.get("download_url")
        if not link:
            raise ParseError(fmt_err(f"{self.label}取直链失败", d, QUARK_CODES), raw=d)
        return link

    def direct(self, ctx: dict, file: dict, cred: dict) -> dict:
        if not ctx.get("stoken"):
            raise ParseError("会话已过期，请重新解析一次")
        fid = file["id"]
        ftoken = file.get("token") or ""
        pwd_id, stoken = ctx["pwd_id"], ctx["stoken"]
        headers = {"User-Agent": self.dl_ua}
        note = f"{self.label}直链有时效，过期重新解析即可。"

        # 路线 A：游客免转存（小文件通常直接出链，不占网盘空间）
        try:
            url = self._download_call(
                "",
                {"fids": [fid], "fids_token": [ftoken] if ftoken else [], "pwd_id": pwd_id, "stoken": stoken},
            )
            return {"url": url, "name": file["name"], "size": file.get("size", 0), "headers": headers, "note": f"{self.label}游客直链（免转存）。" + note}
        except ParseError as guest_err:
            last_err = guest_err

        # 路线 B：带登录 Cookie 直取；失败（大文件 23018）则转存到自己盘再取链
        cookie = ctx.get("cookie") or cred.get("cookie", "")
        if not cookie:
            raise ParseError(
                f"{last_err.message}。该文件需要登录{self.label}才能取直链：请在「凭证」里粘贴你的{self.label} Cookie 后重试"
            )
        try:
            url = self._download_call(cookie, {"fids": [fid], "fids_token": [ftoken] if ftoken else [], "pwd_id": pwd_id, "stoken": stoken})
            return {
                "url": url,
                "name": file["name"],
                "size": file.get("size", 0),
                "headers": {**headers, "Cookie": cookie},
                "note": note + " 下载需带上 Cookie 与客户端 UA（页面「下载」按钮已自动配好）。",
                "cred_update": {"cookie": str(Client(cookie).jar)},
            }
        except ParseError as e:
            last_err = e

        c = self._client(cookie)
        save = c.json(
            "POST",
            f"{self.base}/share/sharepage/save?{self.qnow()}",
            json_body={
                "fid_list": [fid],
                "fid_token_list": [ftoken] if ftoken else [],
                "to_pdir_fid": "0",
                "pwd_id": pwd_id,
                "stoken": stoken,
                "pdir_fid": "0",
                "scene": "link",
            },
            headers={"Content-Type": "application/json", "Referer": self.referer},
        )
        save_data = self._check(save, f"{self.label}转存失败")
        task_id = save_data.get("task_id")
        if not task_id:
            raise ParseError(f"{last_err.message}；自动转存也未返回任务")
        saved_fid = ""
        for i in range(15):
            time.sleep(1)
            t = c.json("GET", f"{self.base}/task?{self.qnow()}&task_id={task_id}&retry_index={i}", headers={"Referer": self.referer})
            td = (t or {}).get("data") or {}
            if td.get("status") == 3:
                raise ParseError(f"{self.label}转存失败（多为空间不足或文件违规）")
            if td.get("status") == 2:
                fids = ((td.get("save_as") or {}).get("save_as_top_fids") or [])
                if fids:
                    saved_fid = str(fids[0])
                    break
        if not saved_fid:
            raise ParseError(f"{self.label}转存超时，请稍后重试")
        url = self._download_call(str(c.jar), {"fids": [saved_fid]})
        return {
            "url": url,
            "name": file["name"],
            "size": file.get("size", 0),
            "headers": {**headers, "Cookie": str(c.jar)},
            "note": note + " 大文件已自动转存到你自己网盘根目录；下载需带上 Cookie 与客户端 UA。",
            "cred_update": {"cookie": str(c.jar)},
        }


quark = QuarkFamily("drive-pc.quark.cn", "ucpro", "夸克", UA_QUARK_DL)
uc = QuarkFamily("pc-api.uc.cn", "UCBrowser", "UC", UA_UC_DL)
