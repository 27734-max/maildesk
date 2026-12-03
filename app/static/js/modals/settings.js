import { api } from '../api.js';
import { state, ui } from '../state.js';
import {
  $,
  accountById,
  avatarStyle,
  esc,
  formatBytes,
  getThemePreference,
  icon,
  initials,
  providerBadge,
  providerByKey,
  setButtonLoading,
  toast,
  updateAccountConnection,
} from '../utils.js';
import { applyBootstrapData, showApp, showOnboarding } from '../views/onboarding.js';
import { loadFolders, renderRail, renderSidebar } from '../views/sidebar.js';
import { selectAccount } from '../views/sync.js';
import { renderAddError } from './add-account.js';
import { closeModal, createModal } from './modal.js';

export function openAccountSettings(accountId) {
  const account = accountById(accountId);
  if (!account) return;
  const provider = providerByKey(account.provider);
  const isCustom = provider.key === 'custom';
  const isPassword = account.auth_type === 'password';
  const themePref = getThemePreference();
  const modal = createModal({
    kicker: 'ACCOUNT SETTINGS',
    title: '账户设置',
    sub: '这些设置只影响这台电脑上的 MailDesk。',
    className: 'wide',
    bodyHtml: `
      <div id="settingsError"></div>
      <div class="settings-account-head">
        <span class="sender-avatar" style="${avatarStyle(account.email)}">${esc(initials(account.display_name || account.email))}</span>
        <div class="info">
          <strong>${esc(account.display_name)}</strong>
          <span>${esc(account.email)}</span>
        </div>
        ${providerBadge(provider.key)}
      </div>
      <div class="form-grid">
        <div class="field">
          <label for="settingsName">显示名称</label>
          <input id="settingsName" type="text" value="${esc(account.display_name)}" maxlength="80">
        </div>
        <div class="field">
          <label>连接方式</label>
          <input type="text" value="${esc(isPassword ? '授权码 / 应用密码' : 'OAuth 授权')}" disabled>
        </div>
        <div class="field span-2">
          <label for="settingsSignature">邮件签名 <span class="optional">会预填到新邮件中</span></label>
          <textarea id="settingsSignature" placeholder="例如：&#10;林默&#10;产品设计 · 上海">${esc(account.signature || '')}</textarea>
        </div>
      </div>
      <div style="margin-top:15px">
        <div class="toggle-row">
          <input id="settingsSaveSent" type="checkbox" ${account.save_sent ? 'checked' : ''}>
          <label for="settingsSaveSent"><strong>发送后保存副本到「已发送」</strong>
            大多数服务商会自动保存，开启后可能出现重复副本。仅在你的服务商不自动保存时开启。
          </label>
        </div>
      </div>
      ${isPassword ? `
      <div class="form-section">
        <div class="form-section-title">${icon('lock')}更新授权码 <span class="section-note">留空表示不修改</span></div>
        <div class="field">
          <label for="settingsPassword">${esc(provider.password_label || '新密码 / 授权码')}</label>
          <input id="settingsPassword" type="password" autocomplete="new-password" placeholder="仅在需要更换授权码时填写">
          <div class="field-hint">保存时会重新验证 IMAP 与 SMTP，验证通过后才会替换旧凭据。</div>
        </div>
      </div>` : `
      <div class="form-section">
        <div class="form-section-title">${icon('shield')}OAuth 授权</div>
        <p style="margin:0 0 10px;color:var(--muted);font-size:10.5px;line-height:1.7">如果授权过期、换设备或修改了 Microsoft 应用权限，可以重新授权。新令牌会覆盖旧令牌，不会创建重复账户。</p>
        <button class="button small" type="button" data-action="reauth-account" data-id="${esc(account.id)}">${icon('refresh')}重新授权</button>
      </div>`}
      ${isCustom ? customSettingsFields(account) : ''}
      <div class="form-section">
        <div class="form-section-title">${icon('contrast')}外观主题 <span class="section-note">立即生效</span></div>
        <div class="field">
          <label for="settingsTheme">界面配色</label>
          <select id="settingsTheme">
            <option value="system" ${themePref === 'system' ? 'selected' : ''}>跟随系统</option>
            <option value="light" ${themePref === 'light' ? 'selected' : ''}>浅色主题</option>
            <option value="dark" ${themePref === 'dark' ? 'selected' : ''}>深色主题</option>
          </select>
        </div>
      </div>
      <div class="form-section">
        <div class="form-section-title">${icon('server')}本地正文缓存 <span class="section-note" id="settingsCacheStats">统计中…</span></div>
        <p style="margin:0 0 10px;color:var(--muted);font-size:10.5px;line-height:1.7">清理本地下载的原始邮件与内嵌图片缓存可释放磁盘空间；不会删除账户、凭据或邮件列表索引，重新打开邮件时会再次拉取。</p>
        <button class="button small" type="button" data-action="clear-body-cache" id="clearBodyCacheButton">${icon('trash')}清理正文缓存</button>
      </div>
      <div class="settings-danger">
        <h4>删除这个账户</h4>
        <p>从 MailDesk 移除账户及其本地邮件缓存和凭据。邮箱服务器上的邮件不会被删除。</p>
        <button class="button small danger" type="button" data-action="delete-account" data-id="${esc(account.id)}">${icon('trash')}删除账户</button>
      </div>`,
    footerHtml: `
      <div class="footer-left" id="settingsTestResult">${icon('lock')}凭据在本机加密保存</div>
      <button class="button" type="button" data-action="test-settings" data-id="${esc(account.id)}">${icon('shield')}测试连接</button>
      <button class="button primary" type="button" data-action="save-settings" data-id="${esc(account.id)}">保存设置</button>`,
  });
  ui.activeSettings = { accountId, error: null, testing: false, modal };
  refreshSettingsCacheStats();
}

export async function refreshSettingsCacheStats() {
  const label = $('#settingsCacheStats');
  if (!label) return;
  try {
    const stats = await api('/api/cache/stats');
    if (!label.isConnected) return;
    label.textContent = `${stats.files || 0} 个文件 · ${formatBytes(stats.bytes || 0)}`;
  } catch {
    if (label.isConnected) label.textContent = '无法读取';
  }
}

export async function clearBodyCacheAction(button) {
  const confirmed = window.confirm('确定清理本地邮件正文缓存吗？\n\n仅清理本地 .eml 与内嵌图片缓存，不会删除账户、凭据或邮件列表索引。');
  if (!confirmed) return;
  setButtonLoading(button, true, '清理中…');
  try {
    const result = await api('/api/cache/clear', { method: 'POST' });
    toast(`已清理 ${result.removed_files || 0} 个缓存文件（释放 ${formatBytes(result.freed_bytes || 0)}）`, 'success');
    await refreshSettingsCacheStats();
  } catch (error) {
    toast(error.message, 'error', error.hint);
  } finally {
    setButtonLoading(button, false);
  }
}

export function customSettingsFields(account) {
  const imapSecurity = String(
    account.imap_security || (account.imap_ssl === false ? 'none' : 'ssl'),
  ).toLowerCase();
  const smtpSecurity = String(account.smtp_security || 'ssl').toLowerCase();
  const username = account.username || account.email || '';
  return `
    <div class="form-section">
      <div class="form-section-title">${icon('server')}服务器设置 <span class="section-note">仅修改服务器参数或用户名时会重新验证</span></div>
      <div class="form-grid">
        <div class="field">
          <label for="settingsImapHost">IMAP 服务器</label>
          <input id="settingsImapHost" type="text" value="${esc(account.imap_host || '')}">
        </div>
        <div class="field">
          <label for="settingsImapPort">IMAP 端口</label>
          <input id="settingsImapPort" type="number" min="1" max="65535" value="${esc(account.imap_port ?? 993)}">
        </div>
        <div class="field span-2">
          <label for="settingsImapSecurity">IMAP 加密方式</label>
          <select id="settingsImapSecurity">
            <option value="ssl" ${imapSecurity === 'ssl' ? 'selected' : ''}>SSL / TLS（通常 993）</option>
            <option value="starttls" ${imapSecurity === 'starttls' ? 'selected' : ''}>STARTTLS（通常 143）</option>
            <option value="none" ${imapSecurity === 'none' ? 'selected' : ''}>不加密（不推荐）</option>
          </select>
        </div>
        <div class="field">
          <label for="settingsSmtpHost">SMTP 服务器</label>
          <input id="settingsSmtpHost" type="text" value="${esc(account.smtp_host || '')}">
        </div>
        <div class="field">
          <label for="settingsSmtpPort">SMTP 端口</label>
          <input id="settingsSmtpPort" type="number" min="1" max="65535" value="${esc(account.smtp_port ?? 465)}">
        </div>
        <div class="field">
          <label for="settingsSmtpSecurity">SMTP 加密方式</label>
          <select id="settingsSmtpSecurity">
            <option value="ssl" ${smtpSecurity === 'ssl' ? 'selected' : ''}>SSL / TLS（通常 465）</option>
            <option value="starttls" ${smtpSecurity === 'starttls' ? 'selected' : ''}>STARTTLS（通常 587）</option>
            <option value="none" ${smtpSecurity === 'none' ? 'selected' : ''}>不加密（不推荐）</option>
          </select>
        </div>
        <div class="field">
          <label for="settingsUsername">登录用户名</label>
          <input id="settingsUsername" type="text" autocomplete="username" value="${esc(username)}">
        </div>
      </div>
    </div>`;
}

function showSettingsError(error) {
  if (!ui.activeSettings || !ui.activeSettings.modal) return;
  const container = $('#settingsError', ui.activeSettings.modal.body);
  if (container) {
    container.innerHTML = renderAddError(error);
    container.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

export async function saveAccountSettings(button) {
  if (!ui.activeSettings) return;
  const account = accountById(ui.activeSettings.accountId);
  if (!account) return;
  const payload = {
    display_name: ($('#settingsName') || {}).value || '',
    signature: ($('#settingsSignature') || {}).value || '',
    save_sent: Boolean($('#settingsSaveSent') && $('#settingsSaveSent').checked),
  };
  let needsProbe = false;
  const password = $('#settingsPassword');
  if (password && password.value.trim()) {
    payload.password = password.value.trim();
    needsProbe = true;
  }
  if (account.provider === 'custom') {
    const nextImapHost = (($('#settingsImapHost') || {}).value || '').trim();
    const nextImapPort = Number(($('#settingsImapPort') || {}).value);
    const nextImapSecurity = String(($('#settingsImapSecurity') || {}).value || 'ssl').toLowerCase();
    const nextSmtpHost = (($('#settingsSmtpHost') || {}).value || '').trim();
    const nextSmtpPort = Number(($('#settingsSmtpPort') || {}).value);
    const nextSmtpSecurity = String(($('#settingsSmtpSecurity') || {}).value || 'ssl').toLowerCase();
    const nextUsername = (($('#settingsUsername') || {}).value || '').trim();

    const origImapSecurity = String(
      account.imap_security || (account.imap_ssl === false ? 'none' : 'ssl'),
    ).toLowerCase();
    const origSmtpSecurity = String(account.smtp_security || 'ssl').toLowerCase();
    const origUsername = (account.username || account.email || '').trim();

    if (nextImapHost !== (account.imap_host || '')) {
      payload.imap_host = nextImapHost;
      needsProbe = true;
    }
    if (!Number.isNaN(nextImapPort) && nextImapPort !== Number(account.imap_port)) {
      payload.imap_port = nextImapPort;
      needsProbe = true;
    }
    if (nextImapSecurity !== origImapSecurity) {
      payload.imap_security = nextImapSecurity;
      payload.imap_ssl = nextImapSecurity === 'ssl';
      needsProbe = true;
    }
    if (nextSmtpHost !== (account.smtp_host || '')) {
      payload.smtp_host = nextSmtpHost;
      needsProbe = true;
    }
    if (!Number.isNaN(nextSmtpPort) && nextSmtpPort !== Number(account.smtp_port)) {
      payload.smtp_port = nextSmtpPort;
      needsProbe = true;
    }
    if (nextSmtpSecurity !== origSmtpSecurity) {
      payload.smtp_security = nextSmtpSecurity;
      needsProbe = true;
    }
    if (nextUsername !== origUsername) {
      payload.username = nextUsername;
      needsProbe = true;
    }
  }
  setButtonLoading(button, true, needsProbe ? '保存并验证…' : '保存中…');
  try {
    const result = await api(`/api/accounts/${encodeURIComponent(account.id)}`, { method: 'PATCH', body: payload });
    const updated = result.account;
    state.accounts = state.accounts.map((item) => (item.id === updated.id ? { ...item, ...updated } : item));
    renderRail();
    renderSidebar({ preserveScroll: true });
    closeModal({ force: true });
    toast('账户设置已保存', 'success');
  } catch (error) {
    showSettingsError(error);
    setButtonLoading(button, false);
  }
}

export async function testSettings(button) {
  if (!ui.activeSettings) return;
  const accountId = ui.activeSettings.accountId;
  const resultEl = $('#settingsTestResult');
  if (resultEl) resultEl.innerHTML = '<span class="spinner"></span>正在验证 IMAP 与 SMTP…';
  setButtonLoading(button, true, '验证中…');
  try {
    const result = await api(`/api/accounts/${encodeURIComponent(accountId)}/test`, { method: 'POST' });
    updateAccountConnection(accountId, result.account ? { account: result.account } : {});
    renderRail();
    renderSidebar({ preserveScroll: true });
    if (resultEl && resultEl.isConnected) resultEl.innerHTML = '<span class="dot-ok"></span>连接正常，文件夹列表已更新';
    toast('IMAP 与 SMTP 连接测试通过', 'success');
    await loadFolders({ refresh: true });
  } catch (error) {
    updateAccountConnection(accountId, { error });
    renderRail();
    renderSidebar({ preserveScroll: true });
    if (resultEl && resultEl.isConnected) resultEl.innerHTML = `<span class="dot-err"></span>${esc(error.message)}`;
    toast(error.message, 'error', error.hint);
  } finally {
    setButtonLoading(button, false);
  }
}

export async function deleteAccount(accountId) {
  const account = accountById(accountId);
  if (!account) return;
  const confirmed = window.confirm(`确定从 MailDesk 删除 ${account.email} 吗？\n\n本地缓存和凭据会被清除，邮箱服务器上的邮件不会受影响。`);
  if (!confirmed) return;
  try {
    await api(`/api/accounts/${encodeURIComponent(accountId)}`, { method: 'DELETE' });
    closeModal({ force: true });
    const data = await api('/api/bootstrap');
    applyBootstrapData(data);
    if (!state.accounts.length) {
      state.selectedAccountId = null;
      state.detail = null;
      state.selectedMessageId = null;
      showOnboarding();
      return;
    }
    showApp();
    const next = state.accounts[0];
    await selectAccount(next.id, { initial: true });
    toast('账户已删除', 'success');
  } catch (error) {
    toast(error.message, 'error', error.hint);
  }
}
