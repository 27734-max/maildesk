# MailDesk · 邮枢

[English](README.en.md)

一个 **Windows 桌面邮件应用**。把 Gmail、Outlook、QQ、163、126、iCloud 或任意 IMAP 邮箱放进同一个窗口，直接阅读、搜索、回复和发送附件。

邮件通过 IMAP / SMTP 由这台电脑直接连接邮箱服务商，**不经过任何中转服务器**。账户凭据、邮件缓存和 OAuth 令牌只保存在本机。

- GitHub 仓库：<https://github.com/RuiiMos/maildesk>
- 下载构建：<https://github.com/RuiiMos/maildesk/releases>
- 开源许可证：MIT，详见 [`LICENSE`](LICENSE)。

![统一收件箱与阅读界面](docs/screenshot-unified.png)

*界面预览使用演示数据；真实运行时邮件全部来自你自己的邮箱。*

## 功能

- **原生桌面窗口**：独立应用窗口，不使用批处理文件，也不需要手动打开浏览器。
- **系统托盘与新邮件通知**：关闭窗口最小化到托盘继续收信；托盘悬停展示当前未读数，发现新未读邮件时合并防刷屏通知；右键菜单支持「打开 MailDesk / 立即同步 / 写邮件 / 退出」。
- **统一收件箱**：汇总所有邮箱的 INBOX，也可以随时切回单个账户。
- **连接状态提示**：每个邮箱旁有绿/红状态点；点击账户状态卡片可立即重新检测 IMAP / SMTP 连接。
- **多账户**：Gmail、QQ、163、126、Outlook、iCloud、自定义 IMAP/SMTP（支持 IMAP SSL/TLS 993 与 STARTTLS 143），无账户数量上限。
- **收信、读信与整理闭环**：文件夹同步、邮件正文、内嵌图片、附件、已读/未读、星标、「含附件」筛选、归档、移入垃圾箱、彻底删除（二次确认）、移动到其他文件夹与本机全文搜索。
- **一键已读**：把当前文件夹或统一收件箱里的未读邮件一次标记为已读，并同步到邮件服务器。
- **写信与回复体验**：回复、全部回复（自动合并收件人/抄送并排除自身邮箱）、转发勾选携带原邮件附件、本地草稿防抖自动保存与恢复、多附件（总大小 20 MB）。
- **深浅主题与键盘无障碍**：支持浅色 / 深色 / 跟随系统主题并同步到阅读正文，支持 `J`/`K` 与 `↑`/`↓` 焦点切换。
- **隐私保护**：远程图片默认不加载；HTML 邮件经重新消毒后，在禁用脚本、带独立 CSP 的沙箱 iframe 中展示。
- **本地加密**：凭据经 Fernet 加密，Windows 上密钥再由 DPAPI 绑定当前用户。
- **单机服务**：内置 HTTP 服务只监听 `127.0.0.1`，并校验随机会话令牌与 Host。

## 快速开始

### 直接运行应用

双击 **`MailDesk.exe`**。这是一个原生窗口应用，不需要安装 Python，也不会弹出批处理控制台。

也可以从 [Releases](https://github.com/RuiiMos/maildesk/releases) 下载最新构建。

系统要求：

- Windows 10 / 11（64 位）
- Microsoft Edge WebView2 Runtime（Windows 11 和较新的 Windows 10 通常已自带）

![欢迎页](docs/screenshot-onboarding.png)

第一次打开会显示欢迎页，点击「连接我的邮箱」即可添加账户。点击窗口右上角的关闭按钮会**最小化到系统托盘**，邮件服务继续在后台运行；右键托盘图标可以选择「打开 MailDesk」或「退出」。

### 账户会保留

- 账户、OAuth 令牌、文件夹、邮件缓存都保存在 `%LOCALAPPDATA%\MailDesk`。
- **更新或重新构建 `MailDesk.exe` 不会清空账户数据。**
- 如果你之前在源码目录的 `data/` 中使用过旧版本，1.1 首次启动会自动把它复制到新的数据目录；旧目录保持不变。
- 从旧版本升级后如果发现账户不在，请不要重复添加，先确认数据目录或联系我们。

添加邮箱时的界面：

![添加账户](docs/screenshot-add-account.png)

窄窗口下同样可以阅读和回复：

<img src="docs/screenshot-mobile.png" alt="窄窗口界面" width="330">

### 从源码运行

```powershell
# 在克隆后的仓库根目录运行
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py
```

`desktop.py` 会启动本机后端并创建 WebView2 原生窗口。点击关闭按钮会隐藏到系统托盘；从托盘菜单退出时才会结束进程。

浏览器调试模式仍然保留：

```powershell
.\.venv\Scripts\python.exe run.py --no-window
```

### 构建 Windows 应用

```powershell
# 需要 Python 3.11+，会自动创建 .buildvenv
.\build.ps1
```

构建产物：

- `dist\MailDesk.exe`
- 根目录下的 `MailDesk.exe`（便于直接双击）

构建使用 PyInstaller，界面由 pywebview + WebView2 渲染。构建脚本不会修改 `%LOCALAPPDATA%\MailDesk` 中的账户数据。

## 接入邮箱

所有账户都在左侧「+」或「添加账户」中添加。QQ / 网易使用网页版生成的授权码；Gmail 推荐应用专用密码；Outlook 必须使用 OAuth。

### QQ 邮箱

1. 登录 [mail.qq.com](https://mail.qq.com)，进入「设置 → 账号与安全 → 安全设置」（入口名称可能随版本略有不同）。
2. 找到「IMAP/SMTP 服务」，开启并按提示验证。
3. 生成 16 位授权码并保存。授权码只显示一次。
4. 在 MailDesk 选择「QQ 邮箱」，填写**完整邮箱地址**与**授权码**，不是 QQ 登录密码。

服务器：`imap.qq.com:993`（SSL）、`smtp.qq.com:465`（SSL）。

### 网易 163 / 126

1. 登录 [mail.163.com](https://mail.163.com) 或 [mail.126.com](https://mail.126.com)。
2. 进入「设置 → POP3/SMTP/IMAP」，开启 IMAP/SMTP 服务。
3. 新增「客户端授权密码」并保存。
4. 在 MailDesk 填写邮箱地址和授权密码。

MailDesk 会在登录后发送 IMAP `ID` 命令，避免网易的 `Unsafe Login` 拒绝。

### Gmail

推荐使用 **Google 应用专用密码**：

1. 为 Google 账号开启两步验证。
2. 打开 [Google 应用专用密码](https://myaccount.google.com/apppasswords) 创建一个密码。
3. 在 Gmail 网页版「设置 → 转发和 POP/IMAP」中启用 IMAP。
4. 在 MailDesk 选择 Gmail，使用「授权码 / 应用密码」登录，填写完整 Gmail 地址和 16 位应用专用密码。

**不推荐把 Google 账号主密码填入本程序**，Google 也不会允许它用于 IMAP。

#### Gmail OAuth（进阶）

Gmail 的 OAuth 需要自己创建一个 Google Cloud OAuth 客户端：

1. 在 [Google Cloud Console](https://console.cloud.google.com/apis/credentials) 创建项目。
2. 配置 OAuth 同意屏幕，选择 External / Testing，把 Gmail 地址加入测试用户，并添加 scope `https://mail.google.com/`。
3. 创建凭据 → OAuth 客户端 ID → 应用类型「桌面应用」，复制 Client ID 与 Client secret。
4. 回到 MailDesk 的 Gmail OAuth 表单填入这两个值，点击「开始授权」。
5. 回调地址：`http://127.0.0.1:8765/api/oauth/google/callback`（桌面客户端通常不需要手动登记 loopback 地址）。

> **注意**：Google OAuth 应用处于 Testing 状态时，刷新令牌可能在 7 天后失效；这是 Google 的限制。长期使用请优先用应用专用密码。发布 OAuth 应用通常需要通过 Google 对邮件权限的验证。

### Outlook / Microsoft 365

Microsoft 已经停用 IMAP/SMTP 的基本身份验证，**必须通过 OAuth 连接**。需要一次性注册 Entra 应用：

1. 打开 [Microsoft Entra 应用注册](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)，选择「新注册」。
2. 受支持的账户类型选择「任何组织目录中的账户和个人 Microsoft 账户」（Outlook.com 个人邮箱需要）。
3. 在「身份验证 → 添加平台 → 移动和桌面应用程序」中，添加回调地址：
   `http://localhost:8765/api/oauth/microsoft/callback`
4. 在「身份验证 → 高级设置」中，把「允许公共客户端流」设为「是」。
5. 进入「API 权限 → 添加权限」，选择 **Office 365 Exchange Online**，添加委托权限：
   - `IMAP.AccessAsUser.All`
   - `SMTP.Send`
6. 如为公司租户，点击「代表组织授予管理员同意」，或让管理员批准。
7. 复制「应用程序（客户端）ID」，在 MailDesk 中选择 Outlook，填入 Client ID。
8. 租户填写：
   - `common`：个人 + 工作账户
   - `consumers`：仅个人 Outlook.com
   - 或你的租户 ID / 域名
9. 点击「开始授权」，在 Microsoft 弹窗中登录并同意权限。

> 如果发信时报 SMTP 被拒绝，请确认管理员允许该邮箱使用 SMTP AUTH。IMAP 为 `outlook.office365.com:993`，SMTP 为 `smtp.office365.com:587`（STARTTLS）。
>
> 若更换了 MailDesk 端口，Microsoft 的重定向 URI 也要同步修改，否则会报 `redirect_uri` 不匹配。

### iCloud

1. 打开 [Apple ID 账户管理](https://account.apple.com/account/manage)，在「登录与安全」中创建 App 专用密码。
2. 确认 iCloud 设置中已启用「邮件」。
3. 在 MailDesk 选择 iCloud，填写完整地址和 App 专用密码。

服务器：`imap.mail.me.com:993`、`smtp.mail.me.com:587`（STARTTLS）。

### 自定义 IMAP / SMTP

选择「自定义 IMAP / SMTP」，填写：

- IMAP 服务器、端口与加密方式：支持 SSL/TLS（常见 `993`）、STARTTLS（常见 `143`）与不加密；
- SMTP 服务器、端口与加密方式：常见 SSL 为 `465`，STARTTLS 为 `587`；
- 邮箱地址、登录用户名（通常同邮箱地址）和密码 / 授权码。

## 使用说明

- 左侧最上方的「统一收件箱」汇总所有账户的 INBOX；下面每个彩色图标是一个账户。
- 单个账户内可以访问收件箱、已发送、草稿、归档、垃圾邮件、垃圾箱及自定义文件夹。
- 点击「写邮件」新建邮件；阅读邮件后点击「回复」或「转发」。
- 列表右上角的 ✓ 按钮可以一键把当前文件夹（统一收件箱则是所有账户的 INBOX）里的未读邮件标为已读；已读状态会写回邮件服务器。
- 发送后默认不额外向 IMAP 写入副本，因为 Gmail、Outlook、QQ 等通常会自动保存已发送邮件。只有确认你的服务商不会自动保存时，才在账户设置中开启「发送后保存副本」，否则可能出现重复。
- 搜索使用本机 SQLite 全文索引（FTS5），范围是本机已同步的邮件，不会对服务器全量检索；三个汉字以上的关键词走索引，更短的关键词自动退回逐字段匹配。切换到某个文件夹首次打开时会自动同步最近邮件；列表底部的「同步更多历史邮件」可以继续拉取更早的内容。
- 附件下载和不含外部资源的 HTML 正文可以离线查看；远程图片默认被拦截。

### 系统托盘

- 点击窗口关闭按钮：窗口隐藏到系统托盘，邮件服务继续在后台运行，并定时同步各账户收件箱。
- 托盘悬停提示会显示当前总未读数；后台同步发现新未读邮件时会弹出合并防刷屏的系统通知。
- 双击托盘图标或右键选择「打开 MailDesk」恢复窗口；也可通过右键菜单直接「立即同步」「写邮件」或「退出」。
- 如果托盘组件不可用（例如缺少 pystray/Pillow），关闭按钮会退化为直接退出，不会把窗口藏起来。

### 连接状态

每个账户旁的小圆点反映最后一次连接结果：

| 指示 | 状态 | 含义 |
| --- | --- | --- |
| 绿点 | 连接正常 | 最近一次同步或连接测试成功 |
| 红点 | 连接异常 | 授权失效、网络失败或 IMAP / SMTP 拒绝连接 |
| 灰点 | 尚未验证 | 还没有完成首次同步或检测 |

- 鼠标悬停圆点可以查看具体状态。
- 单个账户左侧栏的「连接正常 / 连接异常」胶囊按钮可以点击，立即重新测试 IMAP 与 SMTP。
- 统一收件箱底部的状态卡片会汇总所有账户，点击「检测」可逐个测试全部邮箱。
- 每次同步成功后状态会变绿，同步失败会变红并显示错误原因。

### 键盘快捷键

| 快捷键 | 动作 |
| --- | --- |
| `N` | 写邮件 |
| `R` | 回复当前邮件 |
| `A` | 全部回复当前邮件 |
| `E` | 归档当前邮件 |
| `V` | 移动当前邮件到其他文件夹 |
| `Delete` / `#` | 移入垃圾箱（垃圾箱内二次确认彻底删除） |
| `U` | 标记当前邮件为未读 |
| `J` / `K` 或 `↓` / `↑` | 下一封 / 上一封（方向键同步移动列表焦点） |
| `/` | 聚焦搜索 |
| `Esc` | 关闭弹窗或返回列表 |
| `Ctrl` + `Enter` | 在写信窗口中发送 |

## 隐私与数据

- **没有 MailDesk 云端服务**：程序只访问你配置的 IMAP / SMTP / OAuth 地址。
- **本机回环**：内置 HTTP 服务绑定 `127.0.0.1`，拒绝非本机 Host，并校验页面注入的随机会话令牌。
- **加密存储**：凭据通过 Fernet 加密；Windows 下密钥文件由 DPAPI 封装，绑定当前 Windows 用户。复制数据目录到另一台电脑或另一 Windows 用户下，保存的密码将无法解密（需要重新添加账户）。
- **沙箱阅读**：HTML 邮件在 `sandbox` iframe 中展示，禁用脚本；正文由独立端点渲染并附带单独的 CSP 头，远程图片默认拦截，防止跟踪像素。
- **删除账户**：会删除该账户在本机的缓存与凭据，但不会删除服务商服务器上的邮件。
- **无遥测**：没有统计、广告或崩溃上报 SDK。
- **本地请求限制**：API 请求体按实际接收字节数限流；邮件解析限制原始大小、MIME 深度和部件数量。

数据目录默认为 `%LOCALAPPDATA%\MailDesk`：

| 路径 | 内容 |
| --- | --- |
| `maildesk.db` | 账户、文件夹、邮件索引、正文缓存与全文索引 |
| `key.bin` | DPAPI 保护的本地加密密钥 |
| `raw/<account>/` | 已打开的原始 `.eml` 缓存，以及正文里的内嵌图片文件，可能包含附件 |
| `maildesk.log` | 桌面端启动与错误日志 |
| `webview/` | WebView2 本地存储 |

可以通过环境变量 `MAILDESK_DATA_DIR` 指定其他目录（适合便携使用）。备份时复制整个数据目录即可；恢复时必须在同一个 Windows 用户下运行。

MailDesk 在首次使用新版数据目录时，会检查源码目录或 exe 同级的旧 `data/`，并把已有账户数据库、加密密钥和邮件缓存**复制**过去，不会移动或删除旧数据。

> 邮箱密码和 OAuth 令牌经过本地加密。邮件正文、附件和原始邮件缓存存放在当前 Windows 用户的数据目录中，但这些邮件内容本身没有额外加密。请保护 Windows 账户，并为设备启用 BitLocker 或其他全盘加密。

> 本地客户端不能防御已经控制你 Windows 账户或设备的攻击者。建议为邮箱开启两步验证，优先使用可单独撤销的应用专用密码 / 授权码。

## 常见问题

**QQ / 网易提示登录失败**
：确认使用的是网页版生成的授权码，不是登录密码；确认已开启 IMAP/SMTP，而不是只开启 POP3。网易若提示 Unsafe Login，请重新生成授权码；MailDesk 已自动发送 IMAP ID。

**Gmail 提示应用专用密码错误**
：应用专用密码必须先在 Google 账号开启两步验证后创建。不要填写 Google 账号主密码。

**Outlook 一直提示授权失败**
：检查回调地址是否与 Entra 中完全一致（包括端口）、账户类型是否包含个人账户、API 权限是否包含 `IMAP.AccessAsUser.All` 和 `SMTP.Send`，以及是否允许公共客户端流。

**Outlook 能收不能发**
：Microsoft 租户可能禁用了 SMTP AUTH。需要管理员为邮箱启用 SMTP AUTH；这是服务商策略，客户端无法绕过。

**发件后「已发送」里没有 / 有两封**
：默认依赖服务商自动保存。如果服务商不自动保存，请在账户设置中开启「发送后保存副本」；如果已经自动保存又开启，会出现重复副本。

**OAuth 授权完成后浏览器页面仍停留**
：桌面端会在系统浏览器中打开授权页。授权成功后浏览器可能停留在提示页，可以关闭它；MailDesk 的添加账户窗口会自动轮询并继续。若添加窗口已关闭，重新打开应用，账户通常已经创建成功。

**提示「会话令牌无效」**
：应用重启后，旧窗口中的令牌会失效。关闭并重新打开 MailDesk 即可。

**修改端口后 OAuth 失败**
：Google / Microsoft 的回调地址会跟着端口变化。必须同步更新 OAuth 客户端中登记的重定向 URI，并保持添加账户窗口显示的地址完全一致。

## 技术栈与开发

- 桌面外壳：pywebview 6 + Microsoft Edge WebView2，系统托盘使用 pystray + Pillow，PyInstaller 打包为 `MailDesk.exe`。
- 后端：Python 3.11+、FastAPI、Uvicorn、imapclient、smtplib、nh3、cryptography、SQLite（含 FTS5 全文索引）。
- 前端：原生 HTML / CSS / JavaScript，无前端构建步骤。
- 测试：pytest（协议解析、API、安全、OAuth 状态流）。

```powershell
# 运行测试
.\.venv\Scripts\python.exe -m pytest

# 桌面端开发运行
.\.venv\Scripts\python.exe desktop.py

# 使用演示数据做界面预览（独立 data-demo 目录）
$env:MAILDESK_DATA_DIR = (Join-Path $PWD "data-demo")
.\.venv\Scripts\python.exe scripts\seed_demo.py
.\.venv\Scripts\python.exe desktop.py
```

项目结构：

```
desktop.py           原生桌面窗口入口（WebView2 + 系统托盘）
MailDesk.spec        PyInstaller 打包配置
build.ps1            一键构建 MailDesk.exe
assets/              应用图标与 Windows 版本信息
app/
  main.py            FastAPI 路由、会话令牌与安全中间件
  db.py              SQLite schema 与数据访问
  security.py        Fernet + Windows DPAPI 凭据加密
  oauth_state.py     一次性 OAuth state / PKCE
  mail/
    providers.py     邮箱服务商预设
    imap.py          IMAP 登录、文件夹、同步、标记、保存副本
    smtp.py          MIME 构建、回复线程头、SMTP 发送
    parser.py        MIME / HTML 解析、附件、HTML 消毒
    oauth.py         Google / Microsoft OAuth
    service.py       账户、同步、阅读、发送的业务层
  static/            单页界面（深绿 + 冷灰 + 珊瑚/蓝色辅助色）
run.py               浏览器调试启动器（开发用）
scripts/seed_demo.py 界面演示数据（开发用）
tests/               pytest
```

## 已知限制

- 这是本机桌面应用，不是托管服务；关闭窗口后会最小化到系统托盘，在托盘菜单选择「退出」才会停止服务。
- 应用未做代码签名，Windows SmartScreen 可能首次提示「未知发布者」。
- 未做日历、联系人和自动化邮件规则。
- 统一收件箱只汇总各账户的 INBOX，不合并已发送、归档等文件夹。
- 搜索仅覆盖本机缓存，不做服务端全量搜索；FTS 索引对三个字以上的关键词生效，更短的查询会逐字段匹配。
- Outlook 需要用户自行注册 Entra 应用；这是 Microsoft 取消基本身份验证后的必然步骤。
- Google OAuth 在测试模式下可能存在 7 天刷新令牌限制；应用专用密码更稳定。
