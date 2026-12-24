# 云链解析 · 多平台网盘直链解析

把夸克、UC、迅雷、百度网盘的分享链接（或整段分享文案）粘进来，自动调用各平台官方/网页接口解析出真实下载直链。提供 **手机 Web App（PWA）**、**本地网站** 和 **命令行** 三种用法。

## 启动

```bash
cd /sdcard/Download/DSH-Go/link-resolver
sh start.sh
# 手机浏览器打开 http://127.0.0.1:8899
```

允许局域网其它设备访问（建议加口令）：

```bash
ACCESS_PASSWORD=你的口令 HOST=0.0.0.0 PORT=8899 python3 server.py
```

环境变量可兜底凭证：`QUARK_COOKIE`、`UC_COOKIE`、`BDUSS`、`BDUSS_STOKEN`、`XUNLEI_AUTH`、`XUNLEI_CAPTCHA_SIGN`、`XUNLEI_CAPTCHA_TS`、`XUNLEI_DEVICE_ID`。

## 装成手机 App

1. 浏览器打开本站 → 菜单 → **添加到主屏幕**，出现图标后可全屏使用。
2. 在夸克/UC/迅雷/百度 App 里「分享 → 复制链接」→ 打开本 App → 点「从剪贴板粘贴」或长按输入框粘贴 → 「解析直链」。
3. 安装为 PWA 后，系统分享面板里也会出现「云链解析」，可直接把分享文案送进来（`share_target` 已配置）。

## 登录（「凭证」页）：手机验证码，不用 F12

**手机验证码登录（四家全支持）**：「凭证」页选平台：
百度 / 迅雷直接填手机号收码登录；夸克 / UC 点「打开官方登录页」，在弹窗里选「短信验证码」、完成滑块并登录，浏览器会自动把 `service_ticket` 换成网盘 Cookie 并保存（同小罐的 WebView 官方登录页思路）。凭证自动写入本机数据库，页面顶栏圆点变绿即登录成功。

| 平台 | 免登录范围 | 登录后解锁 | 手动备用 |
|---|---|---|---|
| 夸克 | 列目录 + 小文件游客直链 | 大文件直链 | `Cookie` |
| UC | 列目录 + 小文件游客直链 | 大文件直链 | `Cookie` |
| 百度 | 列目录（匿名 + 提取码） | 取直链 | `BDUSS` / `STOKEN` |
| 迅雷 | 列目录（安卓游客签名） | 取直链 | `Authorization` / `refresh` / `captcha_sign` |

手工粘贴入口收在「手动填写（备用）」，短信登录失败时才需要；凭证只存本机的 `data/app.db`，不经过任何第三方。

## 下载方式

- **下载**：走本机 `/dl/<记录>/<序号>` 转发，自动补上 Cookie / UA / Referer 与 Range 断点续传，浏览器和下载器都能直接用。
- **复制直链 / cURL / aria2**：粘贴到 ADM、1DM、IDM、aria2、Motrix 等；带请求头的命令已自动生成。
- **我的资源**：解析记录自动保存，直链过期后重新点「解析直链」即可刷新。

## 命令行

```bash
python3 cli.py 'https://pan.quark.cn/s/xxxx?pwd=abcd'
python3 cli.py '链接：https://pan.baidu.com/s/1xxxx 提取码：abcd' --json
python3 cli.py 'https://pan.xunlei.com/s/xxxx?pwd=abcd' --download ./downloads
```

## HTTP API

| 接口 | 说明 |
|---|---|
| `POST /api/parse` `{url, pwd?, platform?, limit?}` | 一步解析，返回全部文件直链及所需请求头 |
| `POST /api/list` `{url, pwd?, ctx?}` | 列目录（支持文件夹 `ctx.dir`） |
| `POST /api/direct` `{platform, ctx, file}` | 单个文件取直链 |
| `GET /api/status` / `POST /api/credentials/<platform>` | 平台状态与凭证管理 |
| `POST /api/sms/send` `{platform, phone}` + `POST /api/sms/login` `{platform, phone, code}` | 百度 / 迅雷手机验证码登录（platform 默认 xunlei） |
| `/wl/<platform>/...` + `POST /api/weblogin/ticket` `{platform, ticket}` | 夸克 / UC 内嵌官方登录页代理与票据换 Cookie |
| `GET /api/history` / `DELETE /api/history/<id>` | 解析历史 |
| `GET /dl/<id>/<idx>` | 带鉴权头转发下载（支持 Range） |

## 已知边界

- 直链由各平台接口临时签发，均有时效（夸克/UC/迅雷约数小时，百度约 8 小时），过期重新解析。
- 不绕过会员限速与验证码：下载速度取决于账号权益；迅雷风控时手动补 captcha 签名。
- 夸克/UC 大文件、百度加密链、迅雷异号文件可能自动转存到你自己的网盘再取链（会在结果里注明）。
