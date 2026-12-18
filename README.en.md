# MailDesk

[简体中文](README.md)

A **native Windows desktop email client** that brings Gmail, Outlook, QQ Mail, NetEase Mail, iCloud, and other IMAP accounts into one window for reading, searching, replying, and sending attachments.

MailDesk connects directly to your configured mail providers over IMAP, SMTP, and OAuth. **It has no MailDesk relay or cloud service.** Account credentials and mail data stay on this computer.

- GitHub repository: <https://github.com/RuiiMos/maildesk>
- Windows downloads: <https://github.com/RuiiMos/maildesk/releases>
- License: MIT. See [`LICENSE`](LICENSE).

![Unified inbox and message reader](docs/screenshot-unified.png)

*Screenshots use fictional demo data. When connected, your messages come from your own accounts.*

## Features

- **Native desktop window** built with WebView2. No command window or manual browser launch is required.
- **System tray and new-mail notifications.** Closing the window hides it in the tray while mail sync continues. The tray offers Open, Sync, Compose, and Quit actions.
- **Unified inbox** for the INBOX folder of every configured account, with one-click switching to individual accounts.
- **Connection status** and on-demand IMAP/SMTP connection tests.
- **Multiple accounts**, including Gmail, QQ, NetEase 163/126, Outlook, iCloud, and custom IMAP/SMTP servers.
- **Mail organization** with folder sync, attachments, read/unread and star status, archive, trash, permanent deletion with confirmation, move, and local full-text search.
- **One-click mark as read** for a folder or the unified inbox, synchronized to the provider.
- **Compose and reply** with reply-all, forwarding selected original attachments, locally saved drafts, and up to 20 MB of attachments per message.
- **Light, dark, and system themes**, plus keyboard navigation in the message list.
- **Privacy protections.** Remote images are blocked by default. HTML messages are sanitized again and displayed in a sandboxed frame with a separate Content Security Policy.
- **Locally encrypted credentials.** Credentials are encrypted with Fernet. On Windows, DPAPI protects the encryption key for the current Windows user.
- **Loopback-only local service** bound to `127.0.0.1`, with a random session token and Host validation.
- **Bounded inputs.** API request bodies and parsed MIME message size, depth, and part count are limited.

## Quick start

### Run the Windows application

Download `MailDesk.exe` from [Releases](https://github.com/RuiiMos/maildesk/releases) and double-click it. Python is not required.

Requirements

- 64-bit Windows 10 or 11
- Microsoft Edge WebView2 Runtime, usually included with Windows 11 and recent Windows 10 installations

![Welcome screen](docs/screenshot-onboarding.png)

On first launch, select **Connect my email**. Closing the window hides MailDesk in the system tray. Select **Quit** from the tray menu to stop the application.

### Your account data is retained

- Accounts, OAuth tokens, folders, and mail cache are stored under `%LOCALAPPDATA%\MailDesk`.
- Updating or rebuilding `MailDesk.exe` does not clear this data.
- When a newer data directory is first used, MailDesk copies an existing legacy `data/` directory into it. The old directory is left in place.
- If an account appears to be missing after an upgrade, check the data directory before adding it again.

### Run from source

From the repository root in PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py
```

`desktop.py` starts the local backend and opens the native WebView2 window. The close button hides it in the tray. A browser-based debug mode is also available

```powershell
.\.venv\Scripts\python.exe run.py --no-window
```

### Build the Windows application

Run `build.ps1` from the repository root. It creates a build environment, runs the checks, and packages `MailDesk.exe`.

## Connect an email account

Add accounts with the **+** button in the sidebar.

### QQ Mail

Enable IMAP/SMTP in QQ Mail settings and create a 16-character authorization code. Enter your full email address and that code in MailDesk. Do not use your QQ login password.

Servers are `imap.qq.com:993` with SSL and `smtp.qq.com:465` with SSL.

### NetEase Mail, 163 or 126

Enable IMAP/SMTP in the provider settings and create a client authorization password. MailDesk sends the IMAP `ID` command to avoid NetEase `Unsafe Login` rejections.

### Gmail

The simplest option is a Google app password

1. Enable 2-Step Verification on your Google account.
2. Create an [app password](https://myaccount.google.com/apppasswords).
3. Enable IMAP in Gmail settings.
4. In MailDesk, choose Gmail and enter the full email address and app password.

Do not enter your Google account password.

#### Gmail OAuth

Create a desktop OAuth client in [Google Cloud Console](https://console.cloud.google.com/apis/credentials), configure the consent screen with the `https://mail.google.com/` scope, and enter the client ID and secret in MailDesk. The default callback is `http://127.0.0.1:8765/api/oauth/google/callback`.

Google may expire refresh tokens after seven days while an OAuth app is in Testing mode. This is a Google policy.

### Outlook and Microsoft 365

Microsoft requires OAuth for IMAP and SMTP. Register an application in [Microsoft Entra](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)

1. Allow the account types you need. Include personal Microsoft accounts for Outlook.com.
2. Add the mobile and desktop platform callback `http://localhost:8765/api/oauth/microsoft/callback`.
3. Enable **Allow public client flows**.
4. Add delegated Office 365 Exchange Online permissions `IMAP.AccessAsUser.All` and `SMTP.Send`.
5. Obtain administrator consent if your organization requires it.
6. Enter the client ID and tenant in MailDesk, then complete OAuth sign-in.

If sending fails, your Microsoft tenant may have SMTP AUTH disabled. An administrator must enable it. The client cannot bypass provider policy.

### iCloud

Create an app-specific password in your [Apple Account](https://account.apple.com/account/manage), enable iCloud Mail, then enter your full address and app-specific password in MailDesk.

### Custom IMAP/SMTP

Enter the server names, ports, and security modes. IMAP supports SSL/TLS, STARTTLS, or no encryption. SMTP commonly uses SSL on port 465 or STARTTLS on port 587. Unencrypted connections expose credentials and mail to network observers, so use them only when you understand the risk.

## Usage

- The unified inbox combines the INBOX of all accounts.
- Select refresh to sync the current folder. Use **Sync older messages** to fetch more history.
- The reader supports attachments, inline images, archive, trash, permanent deletion, and moving messages.
- Remote images remain blocked until you choose **Show images** for a message.
- Drafts are saved locally while composing.
- The system tray can open the app, sync, start a message, or quit.

### Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `J` / `K` or `?` / `?` | Move message focus |
| `Enter` | Open the selected message |
| `R` | Reply |
| `A` | Reply all |
| `E` | Archive |
| `N` | Compose |
| `/` | Focus search |
| `Esc` | Close a dialog or return to the list |
| `Ctrl` + `Enter` | Send the current message |

## Privacy and local data

- **No MailDesk cloud service.** The app connects to the IMAP, SMTP, and OAuth endpoints you configure.
- **Loopback-only service.** The local HTTP server binds to `127.0.0.1`, validates the Host header, and requires a random session token for API requests.
- **Credential encryption.** Account passwords and OAuth tokens are encrypted with Fernet. On Windows, DPAPI protects the encryption key for the current user. Moving the data directory to another Windows user or computer will make the credentials unavailable.
- **Sandboxed mail.** HTML is sanitized again when rendered, shown in an iframe sandbox with a separate CSP sandbox policy, and cannot run script. Remote images are blocked by default.
- **Local cleanup.** Removing an account deletes its local cache and credentials. It does not delete messages from the provider.
- **No telemetry.** MailDesk does not include analytics, advertising, or crash-reporting SDKs.

The default data directory is `%LOCALAPPDATA%\MailDesk`

| Path | Contents |
| --- | --- |
| `maildesk.db` | Accounts, folders, message index, body cache, and full-text index |
| `key.bin` | DPAPI-protected local encryption key |
| `raw/<account>/` | Opened raw `.eml` messages and inline images, which may contain attachments |
| `maildesk.log` | Desktop startup and error logs |
| `webview/` | Local WebView2 storage |

You may set `MAILDESK_DATA_DIR` to use another directory. Copy the whole data directory for a backup. Restoring encrypted credentials requires the same Windows user on the same computer.

**Important at-rest limitation.** Account credentials and OAuth tokens are encrypted. Cached message bodies, attachments, and raw email files are stored under your Windows user data directory without additional MailDesk-level encryption. Protect your Windows account and enable BitLocker or other full-disk encryption. MailDesk cannot protect data from malware or an attacker who controls your logged-in Windows account or device.

## Troubleshooting

**QQ or NetEase login fails**

Make sure IMAP/SMTP is enabled and use the provider-generated authorization code instead of your account password. If NetEase reports `Unsafe Login`, generate a new authorization code.

**Gmail app password is rejected**

Enable 2-Step Verification before creating an app password. Do not enter your Google account password.

**Outlook OAuth fails**

Check the registered redirect URI, including the port, supported account types, `IMAP.AccessAsUser.All` and `SMTP.Send` permissions, and public client flow setting.

**Outlook receives but cannot send**

Ask your Microsoft 365 administrator whether SMTP AUTH is enabled for the mailbox.

**Sent messages are missing or duplicated**

Some providers save sent messages automatically. Enable **Save a copy after sending** only if your provider does not do this. Enabling it when the provider already saves copies may create duplicates.

**OAuth browser page remains open**

After authorization succeeds, you can close the provider page. MailDesk polls for the result and continues account setup.

**Session token is invalid**

Restart MailDesk and use the newly opened window. Tokens from a previous process expire on restart.

## Technology and development

- Desktop: pywebview 6, Microsoft Edge WebView2, pystray, Pillow, and PyInstaller.
- Backend: Python 3.11+, FastAPI, Uvicorn, IMAPClient, `smtplib`, nh3, cryptography, and SQLite/FTS5.
- Frontend: plain HTML, CSS, and JavaScript. No frontend build step is required.
- Tests: pytest. Linting uses Ruff. CI audits installed Python dependencies with pip-audit.

Run tests and lint

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
```

Preview fictional demo data in a separate directory

```powershell
$env:MAILDESK_DATA_DIR = (Join-Path $PWD "data-demo")
.\.venv\Scripts\python.exe scripts\seed_demo.py
.\.venv\Scripts\python.exe desktop.py
```

## Known limitations

- MailDesk is a local desktop app, not a hosted service. Closing the window hides it in the tray. Choose **Quit** to stop the service.
- The Windows executable is not code-signed and may trigger a SmartScreen warning.
- Calendar, contacts, and automated mail rules are not implemented.
- The unified inbox combines only account INBOX folders.
- Search covers locally cached messages, not the provider's entire mailbox. Very short queries use field matching instead of the full-text index.
- Outlook requires a user-registered Entra application.
- Google OAuth Testing mode may expire refresh tokens after seven days.
