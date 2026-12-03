import { APP_VERSION, state } from './state.js';
import { esc, icon } from './utils.js';

export function helpContentHtml(tab) {
  const googleRedirect = state.oauth.google ? state.oauth.google.redirect_uri : 'http://127.0.0.1:8765/api/oauth/google/callback';
  const microsoftRedirect = state.oauth.microsoft ? state.oauth.microsoft.redirect_uri : 'http://localhost:8765/api/oauth/microsoft/callback';
  if (tab === 'gmail') {
    return `
      <h2>Gmail：两种连接方式</h2>
      <p class="help-lede">推荐先尝试应用专用密码，配置最少；如果不想开启两步验证，可以使用 OAuth，但需要一次性创建 Google Cloud 客户端。</p>
      <h3><span class="step-number">A</span>应用专用密码（推荐）</h3>
      <ol>
        <li>打开 <a href="https://myaccount.google.com/security" target="_blank" rel="noopener">Google 账号安全设置</a>，为账号开启两步验证。</li>
        <li>访问 <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">应用专用密码</a>，创建一个“邮件 / 其他设备”的密码。</li>
        <li>复制生成的 16 位密码，在 MailDesk 选择 Gmail，使用「授权码 / 应用密码」登录。</li>
        <li>确认 Gmail 网页版「设置 → 转发和 POP/IMAP」中已启用 IMAP。</li>
      </ol>
      <div class="help-callout green"><strong>提示：</strong>应用专用密码只在你开启两步验证后可用，且可以随时在 Google 账号中单独撤销。</div>
      <h3><span class="step-number">B</span>OAuth 授权（进阶）</h3>
      <ol>
        <li>进入 <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener">Google Cloud Console → 凭据</a> 创建一个项目。</li>
        <li>配置 OAuth 同意屏幕，选择 External / Testing，把你的 Gmail 地址加入测试用户，并添加 scope <code>https://mail.google.com/</code>。</li>
        <li>创建凭据 → OAuth 客户端 ID → 应用类型选择「桌面应用」，复制 Client ID 和 Client secret。</li>
        <li>回到 MailDesk 的 Gmail OAuth 表单填入这两个值，点击开始授权。</li>
      </ol>
      <p>回调地址（桌面应用一般不需要手动登记，但请保持完整一致）：</p>
      <div class="help-uri"><code>${esc(googleRedirect)}</code><button type="button" data-action="copy-text" data-copy="${esc(googleRedirect)}" title="复制">${icon('copy')}</button></div>
      <div class="help-callout warning"><strong>注意：</strong>Google OAuth 处于 Testing 状态时，刷新令牌可能在 7 天后失效。长期使用建议使用应用专用密码；若要发布 OAuth 应用，Google 可能要求验证受限的邮件权限。</div>
      <div class="help-footer-note">Gmail IMAP：imap.gmail.com:993 · SMTP：smtp.gmail.com:465</div>`;
  }
  if (tab === 'outlook') {
    return `
      <h2>Outlook / Microsoft 365</h2>
      <p class="help-lede">Microsoft 已经停用 IMAP / SMTP 的密码登录。你必须注册一个 Entra 应用，通过 OAuth 授权后才能读写邮件。</p>
      <h3><span class="step-number">1</span>注册应用</h3>
      <ol>
        <li>打开 <a href="https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade" target="_blank" rel="noopener">Microsoft Entra 应用注册</a>，选择「新注册」。</li>
        <li>账户类型选择「任何组织目录中的账户和个人 Microsoft 账户」，名称可填写 MailDesk。</li>
        <li>重定向 URI 选择平台「移动和桌面应用程序」，填入下方回调地址。</li>
      </ol>
      <div class="help-uri"><code>${esc(microsoftRedirect)}</code><button type="button" data-action="copy-text" data-copy="${esc(microsoftRedirect)}" title="复制">${icon('copy')}</button></div>
      <h3><span class="step-number">2</span>允许公共客户端并添加权限</h3>
      <ol>
        <li>在「身份验证 → 高级设置」中，将「允许公共客户端流」设为「是」。</li>
        <li>进入「API 权限 → 添加权限」，找到 Office 365 Exchange Online，添加委托权限 <code>IMAP.AccessAsUser.All</code> 和 <code>SMTP.Send</code>。</li>
        <li>如为公司账户，点击「代表组织授予管理员同意」；管理员可能需要批准。</li>
      </ol>
      <h3><span class="step-number">3</span>在 MailDesk 连接</h3>
      <ol>
        <li>复制应用注册页面「应用程序（客户端）ID」，粘贴到 MailDesk 的 Client ID 字段。</li>
        <li>租户填 <code>common</code>（个人 + 工作账户）或 <code>consumers</code>（仅个人 Outlook.com）。</li>
        <li>点击「开始授权」，在弹出的 Microsoft 窗口中登录并同意权限。</li>
      </ol>
      <div class="help-callout warning"><strong>常见问题：</strong>若发信时报 SMTP 拒绝，请管理员为邮箱启用 SMTP AUTH。IMAP 服务器为 outlook.office365.com:993，SMTP 为 smtp.office365.com:587（STARTTLS）。</div>`;
  }
  if (tab === 'apple') {
    return `
      <h2>iCloud 与自定义邮箱</h2>
      <p class="help-lede">任何支持 IMAP / SMTP 的邮箱都可以接入。授权码、应用密码或专用密码通常比主密码更安全。</p>
      <h3><span class="step-number">iC</span>iCloud 邮件</h3>
      <ol>
        <li>打开 <a href="https://account.apple.com/account/manage" target="_blank" rel="noopener">Apple ID 账户管理</a>，登录后进入「登录与安全」。</li>
        <li>创建 App 专用密码，复制生成的密码。</li>
        <li>在 MailDesk 选择 iCloud，填写完整 iCloud 邮箱地址与该专用密码。</li>
        <li>确认 iCloud 设置中的「邮件」已开启。</li>
      </ol>
      <div class="help-footer-note">iCloud IMAP：imap.mail.me.com:993 · SMTP：smtp.mail.me.com:587（STARTTLS）</div>
      <h3><span class="step-number">IM</span>自定义 IMAP / SMTP</h3>
      <p>在添加账户窗口选择「自定义 IMAP / SMTP」，填写服务商提供的服务器地址、端口、加密方式和授权码。常见组合：</p>
      <ul>
        <li>IMAP SSL/TLS：通常使用 993 端口；IMAP STARTTLS：通常使用 143 端口；非加密 IMAP 不建议在公网使用。</li>
        <li>SMTP SSL：465 端口；SMTP STARTTLS：587 端口。</li>
        <li>登录用户名通常就是完整邮箱地址，少数企业邮箱可能不同。</li>
      </ul>
      <div class="help-callout"><strong>无法登录时：</strong>先确认网页版可以正常收信，再检查服务商是否要求应用专用密码或开启 IMAP/SMTP 服务。企业邮箱可能还需要管理员允许 IMAP 客户端访问。</div>`;
  }
  if (tab === 'security') {
    return `
      <h2>安全与隐私</h2>
      <p class="help-lede">MailDesk 是一个本地优先的邮件客户端。它没有账号系统，没有云同步，也不会把你的邮件上传到自有服务器。</p>
      <h3><span class="step-number">1</span>数据存在哪里</h3>
      <p>邮件缓存、账户信息和设置保存在本机的 <code>${esc(state.dataDir || 'data/')}</code> 目录。原始邮件可能包含附件，存放在其中的 <code>raw/</code> 子目录。</p>
      <h3><span class="step-number">2</span>凭据如何保护</h3>
      <ul>
        <li>邮箱授权码和 OAuth 令牌使用 Fernet 加密后写入 SQLite。</li>
        <li>在 Windows 上，加密密钥再由 DPAPI 保护，只能由创建它的 Windows 用户在此电脑上解密。</li>
        <li>应用服务只监听 <code>127.0.0.1</code>，并校验本机会话令牌，局域网内其他设备无法访问。</li>
        <li>HTML 邮件在沙箱 iframe 中显示，脚本被禁用；远程图片默认被阻止，避免跟踪像素泄露阅读行为。</li>
      </ul>
      <h3><span class="step-number">3</span>哪些数据会离开电脑</h3>
      <p>只有直接发往邮箱服务商的协议流量：IMAP 收信、SMTP 发信、OAuth 授权/刷新。邮件内容不会经过 MailDesk 的任何中转服务器。打开外部链接时浏览器会正常请求目标网站。</p>
      <h3><span class="step-number">4</span>建议</h3>
      <ul>
        <li>优先使用应用专用密码或授权码，不要使用邮箱主密码。</li>
        <li>为邮箱账号开启两步验证，并定期撤销不再使用的授权码。</li>
        <li>删除账户时，MailDesk 会同时删除本机缓存；服务商端的邮件不受影响。</li>
      </ul>
      <div class="help-callout green"><strong>没有遥测：</strong>MailDesk 不包含统计、崩溃上报或广告 SDK。</div>
      <div class="help-footer-note">MailDesk ${esc(APP_VERSION)} · 数据目录 ${esc(state.dataDir || '本机 data/')}</div>`;
  }
  return `
    <h2>QQ 邮箱与网易邮箱</h2>
    <p class="help-lede">QQ 和网易都不能使用登录密码连接 IMAP，需要先在网页版开启服务并生成授权码。整个过程只需一次。</p>
    <h3><span class="step-number">QQ</span>QQ 邮箱授权码</h3>
    <ol>
      <li>登录 <a href="https://mail.qq.com" target="_blank" rel="noopener">mail.qq.com</a>，进入「设置 → 账号与安全 → 安全设置」。</li>
      <li>找到「IMAP/SMTP 服务」并开启，按提示用密保手机或微信验证。</li>
      <li>生成 16 位授权码并立即保存。授权码只显示一次。</li>
      <li>在 MailDesk 添加 QQ 邮箱，使用完整邮箱地址 + 授权码，而不是 QQ 密码。</li>
    </ol>
    <div class="help-callout"><strong>提示：</strong>如果你开启了独立密码或邮箱别名，登录用户名仍应填写完整邮箱地址。QQ 的授权码对所有客户端通用，可随时在网页版撤销。</div>
    <h3><span class="step-number">163</span>网易 163 / 126 授权码</h3>
    <ol>
      <li>登录 <a href="https://mail.163.com" target="_blank" rel="noopener">mail.163.com</a> 或 <a href="https://mail.126.com" target="_blank" rel="noopener">mail.126.com</a>。</li>
      <li>进入「设置 → POP3/SMTP/IMAP」，开启 IMAP/SMTP 服务。</li>
      <li>选择「新增授权码」，设置客户端授权密码并保存。</li>
      <li>在 MailDesk 输入邮箱地址和该授权密码。</li>
    </ol>
    <div class="help-callout warning"><strong>网易 Unsafe Login：</strong>网易要求客户端在登录后发送 IMAP ID。MailDesk 已自动处理；如果仍被拒绝，请重新生成授权码，并检查是否开启了 IMAP 服务，而不是只开启 POP3。</div>
    <div class="help-footer-note">QQ IMAP：imap.qq.com:993 · SMTP：smtp.qq.com:465　|　163/126 IMAP：imap.163.com / imap.126.com · SMTP：smtp.163.com / smtp.126.com</div>`;
}
