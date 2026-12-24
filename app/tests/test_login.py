"""手机验证码登录 / 官方登录页票据契约测试（全 mock，不连真实登录接口）。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import parsers.xl_sms as ql
import parsers.smslogin as sl
import server


class FakeResp:
    def __init__(self, data, headers=None):
        self._data = data
        self.headers = headers or {}
        self.raw = None

    @property
    def text(self):
        return self._data if isinstance(self._data, str) else json.dumps(self._data)


class FakeClient:
    def __init__(self, timeout=15, **kw):
        pass

    def get(self, url, **kw):
        return self._route("GET", url)

    def post(self, url, **kw):
        return self._route("POST", url)

    def json(self, method, url, **kw):
        r = self._route(method, url)
        return r._data if isinstance(r._data, dict) else None

    def _route(self, method, url):
        if "wappass.baidu.com/viewlog" in url:
            return FakeResp({"code": 0, "data": {"tk": "TK1", "ds": "DS1"}})
        if "wappass.baidu.com/wp/api/login/sms" in url:
            return FakeResp({"errInfo": {"no": 0}, "data": {"traceid": "TR1", "smsCodeLength": 6}})
        if "wappass.baidu.com/wp/api/login?v=" in url:
            return FakeResp({"errInfo": {"no": 0}, "data": {}},
                            {"Set-Cookie": "BDUSS=BDUSS1; Path=/,STOKEN=ST1; Path=/"})
        if "pan.quark.cn/account/info" in url or "pan.quark.cn/" in url:
            return FakeResp("", {"Set-Cookie": "__puus=PU1; Path=/,__pus=PS1; Path=/"})
        if "drive-pc.quark.cn/1/clouddrive/config" in url:
            return FakeResp({"status": 200})
        if "drive.uc.cn" in url or "pc-api.uc.cn" in url:
            return FakeResp("", {"Set-Cookie": "__pus=UCPS; Path=/,__puus=UCPU; Path=/"})
        if "/v1/shield/captcha/init" in url:
            return FakeResp({"captcha_token": "CAP1"})
        if "/v1/auth/verification/verify" in url:
            return FakeResp({"verification_token": "VT1"})
        if "/v1/auth/verification" in url:
            return FakeResp({"verification_id": "VID1", "is_user": True, "expires_in": 300})
        if "/v1/auth/signin" in url:
            return FakeResp({"access_token": "a.b.c", "refresh_token": "RT1", "user_id": "77"})
        raise AssertionError("unexpected mock request: " + method + " " + url)


def main():
    old_client = ql.Client
    old_sms_client = sl.Client
    ql.Client = FakeClient
    sl.Client = FakeClient
    try:
        s = ql.xunlei_sms_send("13800138000")
        assert s["sent"] and s["is_user"]
        creds = ql.xunlei_sms_login("13800138000", "123456")
        assert creds["auth"] == "Bearer a.b.c" and creds["refresh"] == "RT1" and creds["user_id"] == "77"
        bs = sl.baidu_sms_send("13800138000")
        assert bs["sent"] and bs["sms_code_length"] == 6
        bc = sl.baidu_sms_login("13800138000", "123456")
        assert bc == {"bduss": "BDUSS1", "stoken": "ST1"}
        assert sl.ticket_to_creds("quark", "ST1") == {"cookie": "__puus=PU1; __pus=PS1"}
        assert sl.ticket_to_creds("uc", "ST1") == {"cookie": "__pus=UCPS; __puus=UCPU"}

        # Flask 接口层：短信会话 / 凭证落库
        with tempfile.TemporaryDirectory() as td:
            server.DB = Path(td) / "app.db"
            c = server.app.test_client()
            r = c.post("/api/sms/send", json={"phone": "13800138000"})
            assert r.json["ok"] and r.json["sent"]
            r = c.post("/api/sms/login", json={"phone": "13800138000", "code": "123456"})
            assert r.json["ok"] and r.json["online"]
            r = c.post("/api/sms/send", json={"platform": "baidu", "phone": "13800138000"})
            assert r.json["ok"] and r.json["sent"]
            r = c.post("/api/sms/login", json={"platform": "baidu", "phone": "13800138000", "code": "123456"})
            assert r.json["ok"] and r.json["online"]
            for p in ("quark", "uc"):
                r = c.post("/api/weblogin/ticket", json={"platform": p, "ticket": "ST1"})
                assert r.json["ok"] and r.json["online"], (p, r.json)
                with server.app.app_context():
                    assert server.get_cred(p).get("cookie")
    finally:
        ql.Client = old_client
        sl.Client = old_sms_client
    print("ALL_LOGIN_TESTS_PASSED")


if __name__ == "__main__":
    main()
