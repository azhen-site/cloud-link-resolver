"""无需真实账号的本地契约测试：URL 识别 + 四家适配器 mock 接口。"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from parsers.baidu import BaiduAdapter
from parsers.common import ParseError
from parsers.detect import detect
from parsers.quark_uc import QuarkFamily
from parsers.xunlei import XunleiAdapter


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _send(self, data, status=200, ctype="application/json", headers=None):
        body = data.encode() if isinstance(data, str) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path
        if p == "/s/1abc123":
            return self._send('<html>"share_uk":12345,"shareid":9876,"bdstoken":"deadbeef","sign":"S","timestamp":111</html>', ctype="text/html")
        if p == "/share/list":
            return self._send({"errno": 0, "list": [{"fs_id": 555, "server_filename": "bd.mp4", "size": 2048, "isdir": 0}]})
        if p == "/drive/v1/share":
            return self._send({"files": [{"id": "xl1", "name": "xl.zip", "size": 4096, "kind": "drive#file"}], "user_info": {"user_id": "77"}, "pass_code_token": "pt"})
        if p.startswith("/drive/v1/files/"):
            return self._send({"links": {"mime": {"url": "https://cdn.example/xl.zip"}}})
        if "/share/sharepage/detail" in p:
            return self._send({"status": 200, "data": {"list": [{"fid": "f1", "file_name": "q.mp4", "size": 1024, "dir": 0, "share_fid_token": "ft"}]}})
        if "/task" in p:
            return self._send({"status": 200, "data": {"status": 2, "save_as": {"save_as_top_fids": ["saved1"]}}})
        return self._send({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        p = u.path
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode() if length else ""
        if p == "/share/verify":
            return self._send({"errno": 0}, headers={"Set-Cookie": "BDCLND=abc%3D%3D; Path=/"})
        if p == "/api/sharedownload":
            return self._send({"errno": 0, "list": [{"dlink": "https://d.pcs.baidu.com/file/bd.mp4"}]})
        if p.endswith("/share/sharepage/token"):
            return self._send({"status": 200, "code": 0, "data": {"stoken": "ST"}})
        if p.endswith("/file/download"):
            body = json.loads(raw or "{}")
            if "fids" in body and body["fids"] == ["f1"] and body.get("stoken"):
                return self._send({"status": 200, "data": [{"download_url": "https://cdn.example/q.mp4"}]})
            return self._send({"status": 200, "data": [{"download_url": "https://cdn.example/q.mp4"}]})
        if p.endswith("/shield/captcha/init"):
            return self._send({"captcha_token": "CAP"})
        if p.endswith("/drive/v1/share/restore"):
            return self._send({"params": {"trace_file_ids": '{"xl1":"own1"}'}})
        return self._send({"error": "not found"}, 404)


def test_detect():
    cases = [
        ("https://pan.quark.cn/s/ab12cd34?pwd=xy9z", "quark", "ab12cd34", "xy9z"),
        ("链接：https://drive.uc.cn/s/ABC123 提取码：8888 复制这段内容", "uc", "ABC123", "8888"),
        ("https://pan.xunlei.com/s/FOO_bar?pwd=12ab", "xunlei", "FOO_bar", "12ab"),
        ("https://pan.baidu.com/s/1aBcDeFg?pwd=4k5m", "baidu", "aBcDeFg", "4k5m"),
    ]
    for text, plat, sid, pwd in cases:
        d = detect(text)
        assert d["platform"] == plat and d["share_id"] == sid and d["pwd"] == pwd, (text, d)


def main():
    test_detect()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        # 夸克 / UC
        for label, host, pr, ua in [
            ("quark", "drive-pc.quark.cn", "ucpro", "UA-Q"),
            ("uc", "pc-api.uc.cn", "UCBrowser", "UA-U"),
        ]:
            ad = QuarkFamily(host, pr, label, ua, base=base)
            listed = ad.list("abc123", "", {})
            assert len(listed["files"]) == 1 and listed["files"][0]["name"] == "q.mp4"
            d = ad.direct(listed["ctx"], listed["files"][0], {})
            assert d["url"] == "https://cdn.example/q.mp4" and d["headers"]["User-Agent"] == ua

        # 百度
        bd = BaiduAdapter(base=base)
        listed = bd.list("abc123", "8888", {})
        assert listed["files"][0]["name"] == "bd.mp4"
        d = bd.direct(listed["ctx"], listed["files"][0], {"bduss": "TESTBDUSS"})
        assert d["url"] == "https://d.pcs.baidu.com/file/bd.mp4"
        assert "BDUSS=TESTBDUSS" in d["headers"]["Cookie"]

        # 迅雷
        xl = XunleiAdapter(base=base + "/drive/v1", shield=base + "/v1")
        listed = xl.list("FOO_bar", "12ab", {"device_id": "0" * 32})
        assert listed["files"][0]["name"] == "xl.zip"
        d = xl.direct(listed["ctx"], listed["files"][0], {"auth": "Bearer TOKEN", "captcha_sign": "1.abc", "captcha_ts": "123", "device_id": "0" * 32})
        assert d["url"] == "https://cdn.example/xl.zip"
    finally:
        srv.shutdown()
    print("ALL_LOCAL_TESTS_PASSED")


if __name__ == "__main__":
    main()
