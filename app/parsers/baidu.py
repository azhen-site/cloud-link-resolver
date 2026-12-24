"""百度网盘分享链接适配器（2026-11 分享页/verify/tplconfig/sharedownload 口径）。"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote

from .common import Client, Jar, ParseError, UA_BAIDU_DL, dumps, fmt_err, form

VERIFY_CODES = {
    "-9": "提取码不正确",
    "-12": "验证被拒，请稍后重试",
    "-62": "触发百度验证码，稍后再试或换网络",
    "105": "分享不存在或已取消",
}
LIST_CODES = {"-9": "目录不存在或凭证失效", "-7": "分享不存在、已失效或已被取消"}
DL_CODES = {
    "9013": "今日解析量触发百度风控，明天再试",
    "8001": "需要先转存才能下载（文件受限）",
    "31390": "触发百度风控，请稍后再试",
    "-21": "签名过期，请重新解析一次",
    "118": "分享页校验未过",
    "113": "签名校验未过",
}


def _pick(html: str) -> dict:
    def one(pattern: str) -> str:
        m = re.search(pattern, html)
        return m.group(1) if m else ""

    return {
        "uk": one(r'"share_uk":"?(\d+)"?') or one(r'"uk":"?(\d+)"?'),
        "shareid": one(r'"shareid":(\d+)'),
        "sign": one(r'"sign":"([^"]+)"'),
        "timestamp": one(r'"timestamp":(\d+)'),
        "bdstoken": one(r'"bdstoken":"([0-9a-f]+)"'),
    }


class BaiduAdapter:
    def __init__(self, base: str = "https://pan.baidu.com"):
        self.base = base.rstrip("/")

    def open(self, surl: str, pwd: str) -> dict:
        """匿名会话验提取码并读取分享元数据。"""
        c = Client()
        share_url = f"{self.base}/s/1{surl}"
        page = c.get(share_url)
        meta = {"surl": surl, **_pick(page.text)}

        v = c.json(
            "POST",
            f"{self.base}/share/verify?surl={surl}&channel=chunlei&web=1&app_id=250528&clienttype=0",
            data=form({"pwd": pwd or "", "vcode": "", "vcode_str": ""}),
            headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": share_url},
        )
        if not isinstance(v, dict) or v.get("errno") != 0:
            raise ParseError(fmt_err("百度提取码验证失败", v, VERIFY_CODES), raw=v)
        randsk = c.jar.get("BDCLND")
        if not randsk:
            raise ParseError("验证通过但没拿到 BDCLND，百度流程有变")
        meta["randsk"] = randsk  # 保留原始转义，extra.sekey 需要原样
        try:
            page2 = c.get(share_url)
            for k, val in _pick(page2.text).items():
                if val:
                    meta[k] = val
        except Exception:
            pass
        if not meta.get("shareid"):
            raise ParseError("分享页没读到 shareid：链接失效、被取消，或百度改版了页面结构")
        meta["jar"] = str(c.jar)
        return meta

    def list(self, share_id: str, pwd: str, cred: dict, ctx: dict | None = None) -> dict:
        meta = dict(ctx) if ctx and ctx.get("shareid") else self.open(share_id, pwd)
        jar = Jar(meta.get("jar", ""))
        directory = (ctx or {}).get("dir") or "/"
        q = (
            f"shorturl={meta['surl']}&web=5&app_id=250528&desc=1&showempty=0&page=1&num=100&order=time"
            + ("&root=1" if directory == "/" else f"&root=0&dir={quote(directory)}")
            + f"&view_mode=1&channel=chunlei&web=1&bdstoken={meta.get('bdstoken', '')}&logid=&clienttype=0"
        )
        c = Client()
        r = c.json(
            "GET",
            f"{self.base}/share/list?{q}",
            cookie=str(jar),
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": f"{self.base}/s/1{meta['surl']}"},
        )
        if not isinstance(r, dict) or r.get("errno") != 0:
            # 旧口径兜底
            old = (
                f"app_id=250528&channel=chunlei&clienttype=0&web=1&uk={meta.get('uk','')}"
                f"&shareid={meta['shareid']}&order=other&desc=1&showempty=0&page=1&num=100"
                f"&dir={quote(directory)}&sekey={quote(meta['randsk'])}"
            )
            r2 = c.json("GET", f"{self.base}/share/list?{old}", cookie=str(jar), headers={"Referer": f"{self.base}/"})
            if isinstance(r2, dict) and r2.get("errno") == 0:
                r = r2
        if not isinstance(r, dict) or r.get("errno") != 0:
            raise ParseError(fmt_err("百度列目录失败", r, LIST_CODES), raw=r)
        files = [
            {
                "id": str(f.get("fs_id", "")),
                "name": f.get("server_filename", ""),
                "size": int(f.get("size") or 0),
                "dir": str(f.get("isdir")) in ("1", "True"),
                "path": f.get("path", ""),
            }
            for f in (r.get("list") or [])
        ]
        return {"ctx": {**meta, "dir": directory}, "files": files}

    def _tplconfig(self, ctx: dict) -> tuple[str, str]:
        jar = Jar(ctx.get("jar", ""))
        jar.pop("BDUSS")
        jar.pop("STOKEN")
        url = (
            f"{self.base}/share/tplconfig?surl=1{ctx['surl']}&fields=sign,timestamp&view_mode=1"
            f"&channel=chunlei&web=1&app_id=250528&bdstoken={ctx.get('bdstoken','')}&logid=&clienttype=0"
        )
        c = Client()
        r = c.json("GET", url, cookie=str(jar), headers={"X-Requested-With": "XMLHttpRequest", "Referer": f"{self.base}/s/1{ctx['surl']}"})
        d = (r or {}).get("data") or {}
        return str(d.get("sign") or ""), str(d.get("timestamp") or "")

    def direct(self, ctx: dict, file: dict, cred: dict) -> dict:
        bduss = (cred.get("bduss") or "").strip()
        if not bduss:
            raise ParseError("百度取直链需要 BDUSS：请在「凭证」里粘贴你登录 pan.baidu.com 后的 BDUSS Cookie")
        sign = str(ctx.get("sign") or "")
        ts = str(ctx.get("timestamp") or "")
        if not sign or not ts:
            sign, ts = self._tplconfig(ctx)
        if not sign or not ts:
            raise ParseError("取链失败：没拿到 sign/timestamp（百度页面口径有变）")

        jar = Jar(ctx.get("jar", ""))
        jar.set("BDUSS", bduss)
        if cred.get("stoken"):
            jar.set("STOKEN", cred["stoken"].strip())
        dl_headers = {"User-Agent": UA_BAIDU_DL, "Cookie": f"BDUSS={bduss}"}

        def attempt(s: str, t: str):
            url = (
                f"{self.base}/api/sharedownload?app_id=250528&channel=chunlei&clienttype=0&web=1"
                f"&sign={quote(s)}&timestamp={t}"
            )
            return Client().json(
                "POST",
                url,
                cookie=str(jar),
                data=form({
                    "encrypt": "0",
                    "extra": dumps({"sekey": ctx.get("sekey") or ctx.get("randsk") or ""}),
                    "fid_list": f"[{file['id']}]",
                    "primaryid": ctx["shareid"],
                    "uk": ctx.get("uk", ""),
                    "product": "share",
                }),
                headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": f"{self.base}/", "User-Agent": UA_BAIDU_DL},
            )

        r = attempt(sign, ts)
        if isinstance(r, dict) and (r.get("status") == 403 or r.get("errno") == -21):
            new_sign, new_ts = self._tplconfig(ctx)
            if new_sign and new_sign != sign:
                r = attempt(new_sign, new_ts)
        dlink = None
        if isinstance(r, dict) and r.get("errno") == 0 and isinstance(r.get("list"), list):
            first = r["list"][0] if r["list"] else {}
            if isinstance(first, dict):
                dlink = first.get("dlink")
        if dlink:
            return {
                "url": dlink,
                "name": file["name"],
                "size": file.get("size", 0),
                "headers": dl_headers,
                "note": "百度直链需带 UA 与 BDUSS Cookie（页面「下载」按钮已配好）；约 8 小时有效。",
            }

        first_err = fmt_err("百度取直链失败", r, DL_CODES)
        # 主路返回加密串或受限时，自动转存到自己网盘再取 PCS 直链
        try:
            dlink = self._via_transfer(ctx, file, jar)
        except Exception as exc:
            raise ParseError(f"{first_err}；自动转存兜底也失败：{exc}", raw=r) from exc
        return {
            "url": dlink,
            "name": file["name"],
            "size": file.get("size", 0),
            "headers": dl_headers,
            "note": "百度直链接口本次未返回明文链接，已自动转存到你自己网盘的 /link-resolver-transfer 目录再取链；下载需带 UA 与 BDUSS Cookie。",
        }

    def _via_transfer(self, ctx: dict, file: dict, jar: Jar) -> str:
        root = "/link-resolver-transfer"
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        directory = f"{root}/{day}"
        common = f"channel=chunlei&web=1&app_id=250528&clienttype=0" + (f"&bdstoken={ctx['bdstoken']}" if ctx.get("bdstoken") else "")
        c = Client()
        post = lambda url, body: c.json(
            "POST",
            url,
            cookie=str(jar),
            data=form(body),
            headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": f"{self.base}/"},
        )
        for path in (root, directory):
            post(f"{self.base}/api/create?a=commit&{common}", {"path": path, "isdir": "1", "block_list": "[]"})
        tr = post(
            f"{self.base}/share/transfer?shareid={ctx['shareid']}&from={ctx.get('uk','')}&{common}&sekey={quote(ctx.get('randsk',''))}",
            {"fsidlist": f"[{file['id']}]", "path": directory, "ondup": "newcopy", "async": "0"},
        )
        extra = (tr or {}).get("extra") or {}
        items = extra.get("list") or []
        to_id = items[0].get("to_fs_id") if items else None
        if (tr or {}).get("errno") != 0 or not to_id:
            raise ParseError(fmt_err("转存失败", tr, {"8001": "文件受限", "-30": "文件可能已被删除", "111": "有未完成转存任务"}))
        fm = c.json(
            "GET",
            f"{self.base}/rest/2.0/xpan/multimedia?method=filemetas&fsids={quote(f'[{to_id}]')}&dlink=1",
            cookie=str(jar),
            headers={"Referer": f"{self.base}/"},
        )
        lst = (fm or {}).get("list") or []
        dlink = lst[0].get("dlink") if lst else None
        if not dlink:
            raise ParseError(fmt_err("转存成功但取直链失败", fm))
        return dlink


baidu = BaiduAdapter()
