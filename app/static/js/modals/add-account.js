import { api } from '../api.js';
import { helpContentHtml } from '../help-content.js';
import { state, ui } from '../state.js';
import {
  $,
  $$,
  esc,
  icon,
  providerBadge,
  providerByKey,
  providerOrdered,
  safeColor,
  sleep,
  toast,
} from '../utils.js';
import { applyBootstrapData, showApp } from '../views/onboarding.js';
import { selectAccount, startBackgroundSync } from '../views/sync.js';
import { closeModal, createModal } from './modal.js';

export const ADD_DRAFT_DEFAULTS = {
  email: '', display_name: '', password: '', username: '',
  imap_host: '', imap_port: '993', imap_ssl: true, imap_security: 'ssl',
  smtp_host: '', smtp_port: '465', smtp_security: 'ssl',
  save_sent: false, client_id: '', client_secret: '', tenant: 'common',
};

export function openAddAccount(options = {}) {
  const providerKey = options.provider || 'qq';
  const provider = providerByKey(providerKey);
  const authMode = options.authMode || provider.default_auth || 'password';
  const savedConfig = state.oauth[provider.oauth_provider] || {};
  const modal = createModal({
    kicker: 'CONNECT A MAILBOX',
    title: '连接邮箱',
    sub: '凭据只保存在这台电脑上，不会上传到任何中转服务器。',
    className: 'wide',
    bodyHtml: '<div id="addAccountBody"></div>',
    footerHtml: '',
    onClose: () => { if (ui.addState) ui.addState.pollEpoch += 1; ui.addState = null; },
  });
  ui.addState = {
    provider: provider.key,
    authMode,
    draft: {
      ...ADD_DRAFT_DEFAULTS,
      ...(savedConfig.client_id ? { client_id: savedConfig.client_id } : {}),
      ...(savedConfig.tenant ? { tenant: savedConfig.tenant } : {}),
      ...(options.prefill || {}),
    },
    error: null,
    loading: false,
    oauthWaiting: null,
    showHelp: false,
    pollEpoch: 0,
    modal,
  };
  renderAddAccount();
}

export function onAddFieldInput(event) {
  if (!ui.addState) return;
  const target = event.target;
  if (!(target instanceof HTMLElement) || !target.dataset.draft) return;
  const key = target.dataset.draft;
  if (target.type === 'checkbox') ui.addState.draft[key] = target.checked;
  else ui.addState.draft[key] = target.value;
  if (key === 'imap_security') {
    const sec = String(target.value || 'ssl').toLowerCase();
    ui.addState.draft.imap_ssl = sec === 'ssl';
    const portInput = $('#addImapPort');
    if (portInput) {
      const currentPort = String(portInput.value || '').trim();
      if (sec === 'starttls' && currentPort === '993') {
        portInput.value = '143';
        ui.addState.draft.imap_port = '143';
      } else if (sec === 'ssl' && currentPort === '143') {
        portInput.value = '993';
        ui.addState.draft.imap_port = '993';
      }
    }
  }
}

export function captureAddDraft() {
  if (!ui.addState || !ui.activeModal) return;
  $$('[data-draft]', ui.activeModal.body).forEach((el) => {
    const key = el.dataset.draft;
    if (!key) return;
    ui.addState.draft[key] = el.type === 'checkbox' ? el.checked : el.value;
  });
}

export function renderAddAccount() {
  if (!ui.addState || !ui.activeModal) return;
  const modal = ui.activeModal;
  const title = modal.modal.querySelector('.modal-title');
  if (title) title.textContent = '连接邮箱';
  const sub = modal.modal.querySelector('.modal-sub');
  if (sub) sub.textContent = '凭据只保存在这台电脑上，不会上传到任何中转服务器。';
  const body = modal.body;
  body.innerHTML = `<div id="addAccountBody">${addAccountBody()}</div>`;
  updateAddFooter();
  const firstInput = $('input[data-draft], select[data-draft]', body);
  if (firstInput) setTimeout(() => firstInput.focus(), 40);
}

function addAccountBody() {
  const provider = providerByKey(ui.addState.provider);
  const isOAuth = ui.addState.authMode === 'oauth' && provider.auth_modes.includes('oauth');
  const showTabs = provider.auth_modes.includes('oauth') && provider.auth_modes.includes('password');
  const tabs = showTabs ? `
    <div class="auth-tabs" role="tablist" aria-label="登录方式">
      <button class="auth-tab ${!isOAuth ? 'active' : ''}" type="button" data-action="switch-auth" data-auth="password" role="tab" aria-selected="${!isOAuth}">授权码 / 应用密码</button>
      <button class="auth-tab ${isOAuth ? 'active' : ''}" type="button" data-action="switch-auth" data-auth="oauth" role="tab" aria-selected="${isOAuth}">OAuth 授权<span class="tab-rec">ADVANCED</span></button>
    </div>` : '';
  const providerTiles = providerOrdered().map((item) => `
    <button class="provider-tile ${item.key === ui.addState.provider ? 'selected' : ''}" type="button"
      data-action="choose-provider" data-provider="${esc(item.key)}" aria-pressed="${item.key === ui.addState.provider}">
      <span class="provider-badge" style="--provider-color:${safeColor(item.color)}">${esc(item.short)}</span>
      <span class="provider-label">${esc(item.label)}</span>
    </button>`).join('');

  if (ui.addState.oauthWaiting) {
    const waiting = ui.addState.oauthWaiting;
    return `
      <div class="provider-grid">${providerTiles}</div>
      <div class="provider-heading">
        ${providerBadge(provider.key)}
        <div class="provider-heading-text"><h3>${esc(provider.label)}</h3><p>正在等待浏览器完成授权。</p></div>
      </div>
      <div class="oauth-waiting">
        <span class="spinner"></span>
        <div>
          ${state.desktop ? '已在系统浏览器打开' : '已打开'} ${provider.oauth_provider === 'google' ? 'Google' : 'Microsoft'} 授权页面。请在浏览器中登录并同意邮件权限，完成后这里会自动进入下一步。
          <div style="margin-top:6px"><a href="${esc(waiting.authUrl)}" target="_blank" rel="noopener">没有看到授权页面？点此重新打开</a></div>
        </div>
      </div>`;
  }

  return `
    <div class="provider-grid">${providerTiles}</div>
    <div class="provider-heading">
      ${providerBadge(provider.key)}
      <div class="provider-heading-text">
        <h3>${esc(provider.label)}</h3>
        <p>${esc(providerSubtitle(provider, isOAuth))}</p>
      </div>
      <span class="auth-badge">${isOAuth ? 'OAUTH' : (provider.key === 'gmail' ? 'APP PASSWORD' : 'AUTH CODE')}</span>
    </div>
    ${tabs}
    <div id="addFormError">${ui.addState.error ? renderAddError(ui.addState.error) : ''}</div>
    ${isOAuth ? addOAuthForm(provider) : addPasswordForm(provider)}
    <div class="form-section">
      <div class="setup-guide">
        <div class="setup-guide-head">
          <span class="setup-guide-title">快速配置</span>
          <a href="#" data-action="toggle-add-help">${ui.addState.showHelp ? '收起详细说明' : '查看完整说明'} →</a>
        </div>
        <ol class="setup-steps">${quickSetupSteps(provider, isOAuth).map((step) => `<li>${step}</li>`).join('')}</ol>
      </div>
      ${ui.addState.showHelp ? `<div class="add-inline-help help-content">${helpContentHtml(helpTabForProvider(provider))}</div>` : ''}
    </div>`;
}

function helpTabForProvider(provider) {
  if (provider.help === 'gmail') return 'gmail';
  if (provider.help === 'outlook') return 'outlook';
  if (provider.help === 'icloud' || provider.help === 'custom') return 'apple';
  if (provider.help === 'security') return 'security';
  return 'qq';
}

function providerSubtitle(provider, isOAuth) {
  if (isOAuth) {
    return provider.oauth_provider === 'google'
      ? '使用 Google OAuth 授权，无需保存应用专用密码。'
      : 'Microsoft 已停用 IMAP 基本身份验证，需通过 OAuth 连接。';
  }
  if (provider.key === 'gmail') return '使用 Google 应用专用密码直接登录 IMAP / SMTP。';
  if (provider.key === 'qq') return '使用 QQ 邮箱授权码，不填写 QQ 登录密码。';
  if (provider.key === '163' || provider.key === '126') return '使用网易客户端授权密码，需在网页版开启 IMAP/SMTP。';
  if (provider.key === 'icloud') return '使用 Apple App 专用密码连接 iCloud 邮件。';
  if (provider.key === 'outlook') return 'Outlook 需要 Microsoft OAuth 授权。';
  return '连接任意支持 IMAP / SMTP 的邮箱或企业邮局。';
}

function addPasswordForm(provider) {
  const draft = ui.addState.draft;
  const isCustom = provider.key === 'custom';
  const passwordLabel = provider.password_label || '密码 / 授权码';
  const passwordPlaceholder = provider.password_placeholder || '邮箱密码或授权码';
  const hint = passwordHint(provider);
  return `
    <div id="addPasswordForm">
      <div class="form-grid">
        <div class="field span-2">
          <label for="addEmail">邮箱地址 <span class="required">*</span></label>
          <input id="addEmail" type="email" data-draft="email" autocomplete="username"
            placeholder="name@example.com" value="${esc(draft.email)}" required>
        </div>
        <div class="field">
          <label for="addDisplayName">显示名称 <span class="optional">选填</span></label>
          <input id="addDisplayName" type="text" data-draft="display_name" autocomplete="name"
            placeholder="收件人看到的名字" value="${esc(draft.display_name)}">
        </div>
        <div class="field">
          <label for="addPassword">${esc(passwordLabel)} <span class="required">*</span></label>
          <input id="addPassword" type="password" data-draft="password" autocomplete="new-password"
            placeholder="${esc(passwordPlaceholder)}" value="${esc(draft.password)}">
          <div class="field-hint">${hint}</div>
        </div>
      </div>
      ${isCustom ? customServerFields() : `
        <div class="field-hint" style="margin-top:10px">
          ${esc(provider.imap_host)} · IMAP ${provider.imap_port}（SSL）　→　${esc(provider.smtp_host)} · SMTP ${provider.smtp_port}（${provider.smtp_security === 'ssl' ? 'SSL' : 'STARTTLS'}）
        </div>`}
      <div style="margin-top:15px">
        <div class="toggle-row">
          <input id="addSaveSent" type="checkbox" data-draft="save_sent" ${draft.save_sent ? 'checked' : ''}>
          <label for="addSaveSent"><strong>发送后保存副本到「已发送」</strong>
            Gmail / Outlook / QQ 等通常会自动保存，开启后可能产生重复副本。不确定时保持关闭。
          </label>
        </div>
      </div>
    </div>`;
}

function addOAuthForm(provider) {
  const oauthProvider = provider.oauth_provider;
  const config = state.oauth[oauthProvider] || {};
  const draft = ui.addState.draft;
  const savedSecret = Boolean(config.has_secret);
  const isGoogle = oauthProvider === 'google';
  return `
    <div id="addOAuthForm">
      <div class="oauth-config-box">
        <div class="oauth-config-head">
          <h4>${isGoogle ? 'Google OAuth 客户端' : 'Microsoft Entra 应用'}</h4>
          <span>${config.configured ? '已保存配置' : '首次配置'}</span>
        </div>
        <div class="copy-row">
          <span class="copy-label">回调地址</span>
          <code>${esc(config.redirect_uri || '')}</code>
          <button type="button" data-action="copy-text" data-copy="${esc(config.redirect_uri || '')}" title="复制回调地址">${icon('copy')}</button>
        </div>
        <div class="form-grid">
          <div class="field span-2">
            <label for="addClientId">${isGoogle ? 'Client ID' : '应用程序（客户端）ID'} <span class="required">*</span></label>
            <input id="addClientId" type="text" data-draft="client_id" autocomplete="off"
              placeholder="${isGoogle ? 'xxxxxxxx.apps.googleusercontent.com' : 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx'}"
              value="${esc(draft.client_id || config.client_id || '')}">
          </div>
          ${isGoogle ? `
          <div class="field span-2">
            <label for="addClientSecret">Client secret ${savedSecret ? '<span class="optional">已保存，可留空沿用</span>' : '<span class="required">*</span>'}</label>
            <input id="addClientSecret" type="password" data-draft="client_secret" autocomplete="new-password"
              placeholder="${savedSecret ? '已保存，留空沿用' : 'GOCSPX-…'}" value="${esc(draft.client_secret)}">
          </div>` : `
          <div class="field span-2">
            <label for="addTenant">租户 <span class="optional">个人邮箱填 common</span></label>
            <input id="addTenant" type="text" data-draft="tenant" autocomplete="off"
              placeholder="common / consumers / 租户 ID" value="${esc(draft.tenant || config.tenant || 'common')}">
          </div>`}
        </div>
        <div class="field-hint" style="margin-top:8px">
          ${isGoogle
            ? '需要先在 Google Cloud 创建「桌面应用」OAuth 客户端。测试模式下的刷新令牌可能 7 天后失效。'
            : '需要先在 Microsoft Entra 注册应用，添加此回调地址，并授予 IMAP/SMTP 委托权限。'}
          <a href="#" data-action="toggle-add-help">查看步骤</a>
        </div>
      </div>
      <div class="toggle-row">
        <input id="addOAuthSaveSent" type="checkbox" data-draft="save_sent" ${draft.save_sent ? 'checked' : ''}>
        <label for="addOAuthSaveSent"><strong>发送后保存副本到「已发送」</strong>
          Outlook / Gmail 通常会自动保存，开启后可能重复。
        </label>
      </div>
      <div class="alert-box info" style="margin-top:14px;margin-bottom:0">
        ${icon('shield')}
        <div>授权在浏览器中直接与 ${isGoogle ? 'Google' : 'Microsoft'} 完成，MailDesk 只接收访问令牌并加密保存在本机。</div>
      </div>
    </div>`;
}

function customServerFields() {
  const draft = ui.addState.draft;
  const imapSecurity = String(draft.imap_security || (draft.imap_ssl === false ? 'none' : 'ssl')).toLowerCase();
  return `
    <div class="form-section">
      <div class="form-section-title">${icon('server')}服务器设置</div>
      <div class="form-grid">
        <div class="field">
          <label for="addImapHost">IMAP 服务器 <span class="required">*</span></label>
          <input id="addImapHost" type="text" data-draft="imap_host" placeholder="imap.example.com" value="${esc(draft.imap_host)}">
        </div>
        <div class="field">
          <label for="addImapPort">IMAP 端口 <span class="required">*</span></label>
          <input id="addImapPort" type="number" data-draft="imap_port" min="1" max="65535" value="${esc(draft.imap_port || '993')}">
        </div>
        <div class="field span-2">
          <label for="addImapSecurity">IMAP 加密方式</label>
          <select id="addImapSecurity" data-draft="imap_security">
            <option value="ssl" ${imapSecurity === 'ssl' ? 'selected' : ''}>SSL / TLS（通常 993）</option>
            <option value="starttls" ${imapSecurity === 'starttls' ? 'selected' : ''}>STARTTLS（通常 143）</option>
            <option value="none" ${imapSecurity === 'none' ? 'selected' : ''}>不加密（不推荐）</option>
          </select>
        </div>
        <div class="field">
          <label for="addSmtpHost">SMTP 服务器 <span class="required">*</span></label>
          <input id="addSmtpHost" type="text" data-draft="smtp_host" placeholder="smtp.example.com" value="${esc(draft.smtp_host)}">
        </div>
        <div class="field">
          <label for="addSmtpPort">SMTP 端口 <span class="required">*</span></label>
          <input id="addSmtpPort" type="number" data-draft="smtp_port" min="1" max="65535" value="${esc(draft.smtp_port || '465')}">
        </div>
        <div class="field">
          <label for="addSmtpSecurity">SMTP 加密方式</label>
          <select id="addSmtpSecurity" data-draft="smtp_security">
            <option value="ssl" ${draft.smtp_security === 'ssl' ? 'selected' : ''}>SSL / TLS（通常 465）</option>
            <option value="starttls" ${draft.smtp_security === 'starttls' ? 'selected' : ''}>STARTTLS（通常 587）</option>
            <option value="none" ${draft.smtp_security === 'none' ? 'selected' : ''}>不加密（不推荐）</option>
          </select>
        </div>
        <div class="field">
          <label for="addUsername">登录用户名 <span class="optional">默认同邮箱</span></label>
          <input id="addUsername" type="text" data-draft="username" placeholder="通常与邮箱地址相同" value="${esc(draft.username)}">
        </div>
      </div>
    </div>`;
}

function passwordHint(provider) {
  if (provider.key === 'gmail') return '请使用 Google「应用专用密码」，不是账号主密码。<a href="#" data-action="toggle-add-help">查看获取步骤</a>';
  if (provider.key === 'qq') return '请使用 QQ 邮箱生成的 16 位授权码，不是 QQ 登录密码。<a href="#" data-action="toggle-add-help">如何获取</a>';
  if (provider.key === '163' || provider.key === '126') return '请使用网易邮箱的客户端授权密码。<a href="#" data-action="toggle-add-help">如何获取</a>';
  if (provider.key === 'icloud') return '请使用 Apple ID 的 App 专用密码，并确保 iCloud 邮件已启用。<a href="#" data-action="toggle-add-help">如何获取</a>';
  return '根据邮箱服务商要求填写密码、授权码或应用专用密码。';
}

function quickSetupSteps(provider, isOAuth) {
  if (isOAuth) {
    if (provider.oauth_provider === 'google') {
      return [
        '在 Google Cloud Console 创建项目并启用 Gmail 相关 OAuth 同意屏幕。',
        '创建「桌面应用」类型的 OAuth 客户端，复制 Client ID 与 secret。',
        '将本页回调地址添加到客户端允许的重定向 URI（桌面客户端通常自动允许 loopback）。',
        '点击下方「开始 Google 授权」，在弹窗中登录并同意 Gmail 权限。',
      ];
    }
    return [
      '在 Microsoft Entra 注册应用，账户类型包含个人 Microsoft 账户。',
      '添加「移动和桌面应用程序」平台与下方回调地址。',
      '为 Office 365 Exchange Online 添加 IMAP.AccessAsUser.All、SMTP.Send 委托权限。',
      '复制应用程序（客户端）ID，使用 common 租户并完成授权。',
    ];
  }
  if (provider.key === 'gmail') {
    return [
      '为 Google 账号开启两步验证，然后访问 myaccount.google.com/apppasswords。',
      '创建一个应用专用密码（16 位），复制到上方密码框。',
      '确保 Gmail 设置中已启用 IMAP，然后点击「连接并验证」。',
    ];
  }
  if (provider.key === 'qq') {
    return [
      '登录 mail.qq.com，进入设置 → 账号与安全 → 安全设置。',
      '开启 IMAP/SMTP 服务，按提示验证并生成 16 位授权码。',
      '把授权码填入上方密码框（不是 QQ 登录密码），然后连接。',
    ];
  }
  if (provider.key === '163' || provider.key === '126') {
    return [
      '登录邮箱网页版，进入设置 → POP3/SMTP/IMAP。',
      '开启 IMAP/SMTP 服务，并新增一个客户端授权密码。',
      '把授权密码填入上方密码框。MailDesk 会自动发送 IMAP ID 以避免 Unsafe Login。',
    ];
  }
  if (provider.key === 'icloud') {
    return [
      '登录 Apple ID 账户页面，在「登录与安全」中创建 App 专用密码。',
      '把它填入上方密码框，并使用完整的 iCloud 邮箱地址。',
    ];
  }
  return [
    '确认邮箱服务商已开启 IMAP 和 SMTP，并获取授权码或应用密码。',
    '填写 IMAP / SMTP 服务器、端口和加密方式。',
    '点击「连接并验证」，MailDesk 会同时测试收信和发信。',
  ];
}

export function renderAddError(error) {
  return `<div class="alert-box error">${icon('alert')}<div><strong>${esc(error.message || '连接失败')}</strong>${error.hint ? `<div class="alert-hint">${esc(error.hint)}</div>` : ''}</div></div>`;
}

function updateAddFooter() {
  if (!ui.addState || !ui.activeModal || !ui.activeModal.footer) return;
  ui.activeModal.footer.hidden = false;
  if (ui.addState.oauthWaiting) {
    ui.activeModal.footer.innerHTML = `
      <div class="footer-left">${icon('lock')}请在弹出的授权窗口中完成登录</div>
      <button class="button" type="button" data-action="close-modal">关闭</button>`;
    return;
  }
  const isOAuth = ui.addState.authMode === 'oauth';
  const label = ui.addState.loading
    ? (isOAuth ? '正在发起授权…' : '正在验证 IMAP 与 SMTP…')
    : (isOAuth ? '开始授权' : '连接并验证');
  ui.activeModal.footer.innerHTML = `
    <div class="footer-left">${icon('lock')}凭据经 Windows 加密存储</div>
    <button class="button" type="button" data-action="close-modal">取消</button>
    <button class="button primary" type="button" data-action="add-submit" id="addSubmit" ${ui.addState.loading ? 'disabled' : ''}>
      ${ui.addState.loading ? '<span class="spinner"></span>' : ''}${esc(label)}
    </button>`;
}

function setAddLoading(loading) {
  if (!ui.addState) return;
  ui.addState.loading = loading;
  updateAddFooter();
}

function setAddError(error) {
  if (!ui.addState) return;
  ui.addState.error = error;
  const container = $('#addFormError');
  if (container) {
    container.innerHTML = renderAddError(error);
    container.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

export async function submitAdd() {
  if (!ui.addState || ui.addState.loading || ui.addState.oauthWaiting) return;
  captureAddDraft();
  const provider = providerByKey(ui.addState.provider);
  const draft = ui.addState.draft;
  if (ui.addState.authMode === 'oauth') {
    if (!draft.client_id || !draft.client_id.trim()) {
      setAddError({ message: '请填写 OAuth 客户端 ID。', hint: '展开快速配置或点击「查看完整说明」了解申请步骤。' });
      return;
    }
    if (provider.oauth_provider === 'google' && !draft.client_secret && !(state.oauth.google && state.oauth.google.has_secret)) {
      setAddError({ message: '请填写 Google Client secret。', hint: 'Google 桌面应用 OAuth 客户端会同时提供客户端 ID 和密钥。' });
      return;
    }
    await startAddOAuth(provider);
    return;
  }
  if (!draft.email || !draft.email.trim()) {
    setAddError({ message: '请填写邮箱地址。' });
    return;
  }
  if (!draft.password) {
    setAddError({ message: `请填写${provider.password_label || '密码或授权码'}。` });
    return;
  }
  if (provider.key === 'custom' && (!draft.imap_host || !draft.smtp_host)) {
    setAddError({ message: '请填写自定义 IMAP 与 SMTP 服务器地址。' });
    return;
  }
  ui.addState.error = null;
  setAddLoading(true);
  const payload = {
    provider: provider.key,
    email: draft.email.trim(),
    display_name: draft.display_name.trim(),
    password: draft.password,
    auth_type: 'password',
    save_sent: Boolean(draft.save_sent),
  };
  if (provider.key === 'custom') {
    const imapSecurity = String(draft.imap_security || (draft.imap_ssl === false ? 'none' : 'ssl')).toLowerCase();
    Object.assign(payload, {
      imap_host: draft.imap_host.trim(),
      imap_port: Number(draft.imap_port),
      imap_ssl: imapSecurity === 'ssl',
      imap_security: imapSecurity,
      smtp_host: draft.smtp_host.trim(),
      smtp_port: Number(draft.smtp_port),
      smtp_security: draft.smtp_security,
      username: draft.username.trim(),
    });
  }
  try {
    const result = await api('/api/accounts', { method: 'POST', body: payload });
    await finishAccountConnected(result.account);
  } catch (error) {
    setAddLoading(false);
    setAddError(error);
  }
}

export async function startAddOAuth(provider) {
  if (!ui.addState) return;
  const draft = ui.addState.draft;
  ui.addState.error = null;
  let popup = null;
  if (!state.desktop) {
    try {
      popup = window.open('', 'maildesk-oauth', 'popup=yes,width=590,height=760');
    } catch {
      popup = null;
    }
    if (popup && popup.document) {
      try {
        popup.document.title = '正在打开授权…';
        popup.document.body.innerHTML = '<div style="font-family:Segoe UI,Microsoft YaHei UI,sans-serif;display:grid;place-items:center;height:80vh;color:#55665c;font-size:14px">正在打开授权窗口…</div>';
      } catch { /* ignore */ }
    }
  }
  setAddLoading(true);
  try {
    const result = await api(`/api/oauth/${provider.oauth_provider}/start`, {
      method: 'POST',
      body: {
        client_id: draft.client_id,
        client_secret: draft.client_secret,
        tenant: draft.tenant || 'common',
        save_sent: Boolean(draft.save_sent),
      },
    });
    if (state.desktop) {
      window.open(result.auth_url, '_blank', 'noopener');
    } else if (!popup || popup.closed) {
      toast('浏览器阻止了授权弹窗，请点击页面中的链接继续。', 'warn');
    } else {
      popup.location.replace(result.auth_url);
    }
    ui.addState.loading = false;
    ui.addState.oauthWaiting = {
      stateId: result.state,
      authUrl: result.auth_url,
      popup,
    };
    ui.addState.pollEpoch += 1;
    renderAddAccount();
    pollOAuthAdd(ui.addState.pollEpoch, result.state, popup);
  } catch (error) {
    if (popup && !popup.closed) {
      try { popup.close(); } catch { /* ignore */ }
    }
    setAddLoading(false);
    setAddError(error);
  }
}

async function pollOAuthAdd(epoch, oauthState, popup) {
  const deadline = Date.now() + 12 * 60 * 1000;
  while (Date.now() < deadline) {
    await sleep(1500);
    if (!ui.addState || ui.addState.pollEpoch !== epoch || !ui.activeModal || !ui.addState.oauthWaiting) return;
    try {
      const result = await api(`/api/oauth/pending/${encodeURIComponent(oauthState)}`);
      if (result.status === 'success' && result.account) {
        if (popup && !popup.closed) {
          try { popup.close(); } catch { /* ignore */ }
        }
        ui.addState.oauthWaiting = null;
        await finishAccountConnected(result.account);
        return;
      }
      if (result.status === 'error') {
        if (popup && !popup.closed) {
          try { popup.close(); } catch { /* ignore */ }
        }
        ui.addState.oauthWaiting = null;
        ui.addState.loading = false;
        setAddError({ message: result.error || '授权未完成。', hint: result.hint || '' });
        renderAddAccount();
        return;
      }
      if (result.status === 'unknown') {
        ui.addState.oauthWaiting = null;
        ui.addState.loading = false;
        setAddError({ message: result.error || '授权请求已失效。', hint: '请关闭窗口后重新开始授权。' });
        renderAddAccount();
        return;
      }
    } catch (error) {
      if (error.status === 401) {
        setAddError(error);
        return;
      }
    }
  }
  if (ui.addState && ui.addState.pollEpoch === epoch && ui.addState.oauthWaiting) {
    ui.addState.oauthWaiting = null;
    ui.addState.loading = false;
    setAddError({ message: '授权等待超时。', hint: '如果浏览器中已完成授权，请刷新应用；否则关闭后重新开始。' });
    renderAddAccount();
  }
}

async function finishAccountConnected(account) {
  closeModal({ force: true });
  try {
    const data = await api('/api/bootstrap');
    applyBootstrapData(data);
    showApp();
    await selectAccount(account.id, { initial: true });
    startBackgroundSync();
    toast(`${account.email} 已连接`, 'success');
  } catch (error) {
    toast(error.message, 'error', error.hint);
  }
}
