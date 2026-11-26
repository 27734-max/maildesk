# MailDesk · 邮枢

一个运行在本机的多账户邮件客户端。把 Gmail、Outlook、QQ、163、126、iCloud 或任意 IMAP 邮箱放进同一个窗口，直接阅读、搜索、回复和发送附件。

邮件通过 IMAP / SMTP 由这台电脑直接连接邮箱服务商，**不经过任何中转服务器**。账户凭据、邮件缓存和 OAuth 令牌只保存在本机。

![统一收件箱与阅读界面](docs/screenshot-unified.png)

*界面预览使用演示数据；真实运行时邮件全部来自你自己的邮箱。*

## 功能

- **统一收件箱**：汇总所有邮箱的 INBOX，也可以随时切回单个账户。
- **多账户**：Gmail、QQ、163、126、Outlook、iCloud、自定义 IMAP/SMTP，无账户数量上限。
- **收信与读信**：文件夹同步、邮件正文、内嵌图片、附件、已读/未读、星标、本机搜索。
- **回复与发信**：正确的 `In-Reply-To` / `References` 线程头、抄送/密送、多附件、附件总数限制 20 MB。
- **隐私保护**：远程图片默认不加载；HTML 邮件在禁用脚本的沙箱 iframe 中展示。
- **本地加密**：凭据经 Fernet 加密，Windows 上密钥再由 DPAPI 绑定当前用户。
- **单机服务**：HTTP 服务只监听 `127.0.0.1`，并校验随机会话令牌与 Host。

## 快速开始

### 双击启动

双击 **`启动MailDesk.bat`**。

首次运行会自动创建 `.venv` 并安装依赖，之后双击即可启动。程序会在本机 `127.0.0.1:8765` 启动服务，并尝试用 Microsoft Edge 的「应用窗口」模式打开界面；没有 Edge 时会回退到 Chrome 或默认浏览器。

也可以使用 `start.bat`（同一入口）。

添加邮箱时的界面：

![添加账户](docs/screenshot-add-account.png)

手机窄屏也可以阅读和回复：

<img src="docs/screenshot-mobile.png" alt="手机界面" width="330">

### 命令行启动

```powershell
# 在克隆后的仓库根目录运行
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

常用选项：

```powershell
.\.venv\Scripts\python.exe run.py --no-browser     # 只启动服务
.\.venv\Scripts\python.exe run.py --no-window      # 用默认浏览器而不是应用窗口
.\.venv\Scripts\python.exe run.py --port 8877      # 更换端口（需同步修改 OAuth 回调地址）
```

关闭启动窗口即停止服务。任务栏中已打开的页面在服务停止后会显示连接失败，重新启动即可。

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

- IMAP 服务器与端口，常见 SSL 为 `993`；
- SMTP 服务器与端口，常见 SSL 为 `465`，STARTTLS 为 `587`；
- 加密方式；
- 邮箱地址、登录用户名（通常同邮箱地址）和密码 / 授权码。

当前自定义账户的 IMAP 支持 SSL 或明文连接，不提供单独的 IMAP STARTTLS 开关；绝大多数服务商可使用 993 SSL。

## 使用说明

- 左侧最上方的「统一收件箱」汇总所有账户的 INBOX；下面每个彩色图标是一个账户。
- 单个账户内可以访问收件箱、已发送、草稿、归档、垃圾邮件、垃圾箱及自定义文件夹。
- 点击「写邮件」新建邮件；阅读邮件后点击「回复」或「转发」。
- 发送后默认不额外向 IMAP 写入副本，因为 Gmail、Outlook、QQ 等通常会自动保存已发送邮件。只有确认你的服务商不会自动保存时，才在账户设置中开启「发送后保存副本」，否则可能出现重复。
- 搜索范围是本机已同步的邮件，不会对服务器全量检索。切换到某个文件夹首次打开时会自动同步最近邮件；列表底部的「同步更多历史邮件」可以继续拉取更早的内容。
- 附件下载和不含外部资源的 HTML 正文可以离线查看；远程图片默认被拦截。

### 键盘快捷键

| 快捷键 | 动作 |
| --- | --- |
| `N` | 写邮件 |
| `R` | 回复当前邮件 |
| `U` | 标记当前邮件为未读 |
| `J` / `K` | 下一封 / 上一封 |
| `/` | 聚焦搜索 |
| `Esc` | 关闭弹窗或返回列表 |
| `Ctrl` + `Enter` | 在写信窗口中发送 |

## 隐私与数据

- **没有 MailDesk 云端服务**：程序只访问你配置的 IMAP / SMTP / OAuth 地址。
- **本机回环**：HTTP 服务绑定 `127.0.0.1`，拒绝非本机 Host，并校验页面注入的随机会话令牌。
- **加密存储**：凭据通过 Fernet 加密；Windows 下密钥文件由 DPAPI 封装，绑定当前 Windows 用户。复制 `data` 文件夹到另一台电脑或另一 Windows 用户下，保存的密码将无法解密（需要重新添加账户）。
- **沙箱阅读**：HTML 邮件在 `sandbox` iframe 中展示，禁用脚本；远程图片默认拦截，防止跟踪像素。
- **删除账户**：会删除该账户在 `data/` 下的本地缓存与凭据，但不会删除服务商服务器上的邮件。
- **无遥测**：没有统计、广告或崩溃上报 SDK。

数据目录默认为项目下的 `data/`：

| 路径 | 内容 |
| --- | --- |
| `data/maildesk.db` | 账户、文件夹、邮件索引和正文缓存 |
| `data/key.bin` | DPAPI 保护的本地加密密钥 |
| `data/raw/<account>/` | 已打开的原始 `.eml` 缓存，可能包含附件 |

备份时复制整个 `data/` 目录即可；恢复时必须在同一个 Windows 用户下运行。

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

**OAuth 授权完成后窗口仍停留**
：回到 MailDesk 的添加账户窗口，界面会自动轮询并继续；若已关闭添加窗口，刷新主页面，账户通常已经创建成功。

**页面显示「会话令牌无效」**
：服务重启后旧页面里的令牌失效，刷新页面即可。

**修改端口后 OAuth 失败**
：Google / Microsoft 的回调地址会跟着端口变化。必须同步更新 OAuth 客户端中登记的重定向 URI，并保持添加账户窗口显示的地址完全一致。

## 技术栈与开发

- 后端：Python 3.11+、FastAPI、Uvicorn、imapclient、smtplib、nh3、cryptography、SQLite。
- 前端：原生 HTML / CSS / JavaScript，无前端构建步骤。
- 测试：pytest（协议解析、API、安全、OAuth 状态流）。

```powershell
# 运行测试
.\.venv\Scripts\python.exe -m pytest

# 使用演示数据做界面预览（独立 data-demo 目录）
$env:MAILDESK_DATA_DIR = (Join-Path $PWD "data-demo")
.\.venv\Scripts\python.exe scripts\seed_demo.py
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --no-access-log
```

项目结构：

```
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
  static/            单页界面
run.py               本地服务 + 应用窗口启动器
scripts/seed_demo.py 界面演示数据（开发用）
tests/               pytest
```

## 已知限制

- 这是本机桌面风格应用，不是托管服务；关闭启动窗口后服务停止。
- 未做系统托盘、未读桌面通知、日历、联系人和邮件规则。
- 统一收件箱只汇总各账户的 INBOX，不合并已发送、归档等文件夹。
- 搜索仅覆盖本机缓存，不做服务端全量搜索。
- 自定义 IMAP 没有独立的 STARTTLS 开关。
- Outlook 需要用户自行注册 Entra 应用；这是 Microsoft 取消基本身份验证后的必然步骤。
- Google OAuth 在测试模式下可能存在 7 天刷新令牌限制；应用专用密码更稳定。
