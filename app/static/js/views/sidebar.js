import { api } from '../api.js';
import { FOLDER_ORDER, state } from '../state.js';
import {
  $,
  accountById,
  connectionState,
  esc,
  folderDisplayName,
  folderIcon,
  folderSort,
  icon,
  initials,
  isUnified,
  providerByKey,
  relativeSync,
  runWithConcurrency,
  safeColor,
  setButtonLoading,
  toast,
  unifiedUnread,
  updateAccountConnection,
} from '../utils.js';
import { selectFolder, syncAllInboxes } from './sync.js';

export function renderRail() {
  const rail = $('#railAccounts');
  if (!rail) return;
  const unifiedActive = isUnified();
  const unifiedBadge = unifiedUnread();
  rail.innerHTML = `
    <button class="rail-account rail-unified ${unifiedActive ? 'active' : ''}" type="button"
      data-action="select-unified" title="统一收件箱" aria-label="统一收件箱"
      aria-current="${unifiedActive ? 'true' : 'false'}">
      <span class="rail-avatar rail-avatar-icon">${icon('inbox-all')}</span>
      ${unifiedBadge ? `<span class="rail-unread">${unifiedBadge > 99 ? '99+' : unifiedBadge}</span>` : ''}
    </button>
    <div class="rail-divider"></div>
  ` + state.accounts.map((account) => {
    const active = account.id === state.selectedAccountId;
    const unread = Number(account.inbox_unread || 0);
    const connection = connectionState(account);
    return `
      <button class="rail-account ${active ? 'active' : ''}" type="button"
        data-action="select-account" data-id="${esc(account.id)}"
        title="${esc(account.display_name)} · ${esc(connection.label)}\n${esc(account.email)}"
        aria-label="${esc(account.email)}，${esc(connection.label)}" aria-current="${active ? 'true' : 'false'}">
        <span class="rail-avatar" style="--avatar:${safeColor(account.color)}">${esc(initials(account.display_name || account.email))}</span>
        ${unread ? `<span class="rail-unread">${unread > 99 ? '99+' : unread}</span>` : ''}
        <span class="rail-status-dot status-${connection.key}" title="${esc(connection.label)}" aria-hidden="true"></span>
      </button>`;
  }).join('');
  const add = $('#railAdd');
  if (add) add.hidden = false;
}

export function renderSidebar(options = {}) {
  const container = $('#sidebarInner');
  if (!container) return;
  const scroll = $('.sidebar-scroll', container);
  const previousScroll = options.preserveScroll && scroll ? scroll.scrollTop : 0;
  if (isUnified()) {
    renderUnifiedSidebar(container);
    if (previousScroll) {
      const nextScroll = $('.sidebar-scroll', container);
      if (nextScroll) nextScroll.scrollTop = previousScroll;
    }
    return;
  }
  const account = accountById(state.selectedAccountId);
  if (!account) {
    container.innerHTML = '';
    return;
  }
  const provider = providerByKey(account.provider);
  const connection = connectionState(account);
  const visible = state.folders.filter((folder) => folder.selectable !== false);
  const primary = visible.filter((folder) => ['inbox', 'flagged', 'drafts', 'sent', 'archive'].includes(folder.special_use)).sort(folderSort);
  const more = visible.filter((folder) => ['junk', 'trash', 'all'].includes(folder.special_use)).sort(folderSort);
  const custom = visible.filter((folder) => !FOLDER_ORDER.includes(folder.special_use)).sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'));
  const folderHtml = (folders) => folders.map((folder) => {
    const active = folder.name === state.folder;
    const unread = Number(folder.unread || 0);
    return `
      <button class="folder-item ${active ? 'active' : ''}" type="button"
        data-action="select-folder" data-folder="${esc(folder.name)}"
        title="${esc(folder.name)}" aria-current="${active ? 'true' : 'false'}">
        ${icon(folderIcon(folder))}
        <span class="folder-name">${esc(folderDisplayName(folder))}</span>
        ${unread ? `<span class="folder-count is-unread">${unread > 999 ? '999+' : unread}</span>` : ''}
      </button>`;
  }).join('');

  const syncError = account.sync_error;
  const syncCard = syncError
    ? `<button class="sync-card status-card error" type="button" data-action="check-account-status" data-id="${esc(account.id)}" title="${esc(syncError)} · 点击重新检测">
         <span class="connection-dot status-error"></span>
         <div><strong>连接异常</strong>${esc(syncError.length > 62 ? syncError.slice(0, 62) + '…' : syncError)}</div>
         <span class="check-action">检测</span>
       </button>`
    : `<button class="sync-card status-card status-${connection.key}" type="button" data-action="check-account-status" data-id="${esc(account.id)}" title="${esc(connection.detail)} · 点击检测连接">
         ${icon('shield')}
         <div><strong>本地缓存已加密</strong>${esc(relativeSync(account.last_sync_at))}${provider.key === 'outlook' ? ' · OAuth' : ''}</div>
         <span class="check-action">检测</span>
       </button>`;

  container.innerHTML = `
    <div class="account-head">
      <div class="account-kicker"><span class="dot"></span>${esc(provider.label)}</div>
      <div class="account-head-row">
        <div class="account-title">
          <div class="account-name" title="${esc(account.display_name)}">${esc(account.display_name)}</div>
          <div class="account-email" title="${esc(account.email)}">${esc(account.email)}</div>
          <button class="connection-pill status-${connection.key}" type="button"
            data-action="check-account-status" data-id="${esc(account.id)}"
            title="${esc(connection.detail)}">
            <span class="connection-dot"></span>${esc(connection.label)}
            <span class="connection-refresh">${icon('refresh')}</span>
          </button>
        </div>
        <div class="account-head-actions">
          <button class="icon-button" type="button" data-action="refresh-folders" title="重新读取文件夹" aria-label="重新读取文件夹">
            ${icon('refresh')}
          </button>
          <button class="icon-button" type="button" data-action="open-settings" data-id="${esc(account.id)}" title="账户设置" aria-label="账户设置">
            ${icon('settings')}
          </button>
        </div>
      </div>
    </div>
    <button class="compose-button" type="button" data-action="compose-new">
      ${icon('pen')}<span>写邮件</span><span class="shortcut">N</span>
    </button>
    <div class="sidebar-scroll">
      <div class="folder-section">
        <div class="folder-heading">邮箱</div>
        ${folderHtml(primary)}
      </div>
      ${more.length ? `<div class="folder-section"><div class="folder-heading">整理</div>${folderHtml(more)}</div>` : ''}
      ${custom.length ? `<div class="folder-section"><div class="folder-heading">文件夹</div>${folderHtml(custom)}</div>` : ''}
      ${!visible.length ? `<div class="sidebar-empty-folders">尚未读取到文件夹<br><button type="button" class="ghost-button" data-action="refresh-folders">重新读取</button></div>` : ''}
    </div>
    <div class="sidebar-footer">
      ${syncCard}
      <button class="add-account-link" type="button" data-action="open-add-account">${icon('plus')}添加另一个邮箱</button>
    </div>`;

  if (previousScroll) {
    const nextScroll = $('.sidebar-scroll', container);
    if (nextScroll) nextScroll.scrollTop = previousScroll;
  }
}

export function renderUnifiedSidebar(container) {
  const unread = unifiedUnread();
  const failedAccounts = state.accounts.filter((account) => connectionState(account).key === 'error');
  const onlineAccounts = state.accounts.filter((account) => connectionState(account).key === 'online');
  const unknownAccounts = state.accounts.filter((account) => connectionState(account).key === 'unknown');
  const overallStatus = failedAccounts.length ? 'error' : unknownAccounts.length ? 'unknown' : 'online';
  const statusSummary = failedAccounts.length
    ? `${failedAccounts.length} 个邮箱连接异常`
    : unknownAccounts.length
      ? `${unknownAccounts.length} 个邮箱尚未验证`
      : `${onlineAccounts.length} 个邮箱连接正常`;
  const statusDetail = failedAccounts.length
    ? failedAccounts[0].sync_error || connectionState(failedAccounts[0]).detail
    : '点击检测所有邮箱的 IMAP / SMTP 连接';
  const syncCard = `
    <button class="sync-card status-card status-summary status-${overallStatus}" type="button"
      data-action="check-all-statuses" title="${esc(statusDetail)}">
      <span class="connection-dot status-${overallStatus}"></span>
      <div><strong>${esc(statusSummary)}</strong>${esc(statusDetail.length > 58 ? statusDetail.slice(0, 58) + '…' : statusDetail)}</div>
      <span class="check-action">检测</span>
    </button>`;
  const accountRows = state.accounts.map((account) => {
    const connection = connectionState(account);
    return `
    <button class="unified-account-row" type="button" data-action="select-account" data-id="${esc(account.id)}"
      title="${esc(account.email)} · ${esc(connection.label)}">
      <span class="unified-account-avatar" style="background:${safeColor(account.color)}">${esc(initials(account.display_name || account.email))}</span>
      <span class="unified-account-info">
        <strong>${esc(account.display_name)}</strong>
        <span>${esc(account.email)}</span>
      </span>
      <span class="connection-dot status-${connection.key}" title="${esc(connection.label)}"></span>
      ${Number(account.inbox_unread || 0) ? `<span class="unified-account-count">${Number(account.inbox_unread) > 99 ? '99+' : Number(account.inbox_unread)}</span>` : icon('chevron-right', 'unified-row-arrow')}
    </button>`;
  }).join('');
  container.innerHTML = `
    <div class="account-head">
      <div class="account-kicker"><span class="dot"></span>ALL MAILBOXES</div>
      <div class="account-head-row">
        <div class="account-title">
          <div class="account-name">统一收件箱</div>
          <div class="account-email">${state.accounts.length} 个邮箱 · ${unread} 封未读</div>
        </div>
        <div class="account-head-actions">
          <button class="icon-button" type="button" data-action="sync-current" title="同步所有收件箱" aria-label="同步所有收件箱">
            ${icon('refresh')}
          </button>
        </div>
      </div>
    </div>
    <button class="compose-button" type="button" data-action="compose-new">
      ${icon('pen')}<span>写邮件</span><span class="shortcut">N</span>
    </button>
    <div class="sidebar-scroll">
      <div class="folder-section">
        <div class="folder-heading">视图</div>
        <button class="folder-item ${state.filter === 'all' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="all">
          ${icon('inbox-all')}<span class="folder-name">全部邮件</span>
        </button>
        <button class="folder-item ${state.filter === 'unread' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="unread">
          ${icon('unread')}<span class="folder-name">未读</span>${unread ? `<span class="folder-count is-unread">${unread}</span>` : ''}
        </button>
        <button class="folder-item ${state.filter === 'flagged' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="flagged">
          ${icon('star')}<span class="folder-name">星标</span>
        </button>
        <button class="folder-item ${state.filter === 'attachments' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="attachments">
          ${icon('paperclip')}<span class="folder-name">含附件</span>
        </button>
      </div>
      <div class="folder-section">
        <div class="folder-heading">邮箱账户</div>
        ${accountRows}
      </div>
    </div>
    <div class="sidebar-footer">
      ${syncCard}
      <button class="add-account-link" type="button" data-action="open-add-account">${icon('plus')}添加另一个邮箱</button>
    </div>`;
}

export async function loadFolders(options = {}) {
  const account = accountById(state.selectedAccountId);
  if (!account) return false;
  const epoch = state.accountEpoch;
  try {
    const result = await api(`/api/accounts/${encodeURIComponent(account.id)}/folders${options.refresh ? '?refresh=true' : ''}`);
    if (epoch !== state.accountEpoch) return false;
    state.folders = result.folders || [];
    renderSidebar({ preserveScroll: true });
    return true;
  } catch (error) {
    if (epoch !== state.accountEpoch) return false;
    toast(error.message, 'error', error.hint);
    return false;
  }
}

export async function checkAccountStatus(accountId, button) {
  if (state.statusChecking) return;
  state.statusChecking = true;
  if (button) {
    button.disabled = true;
    button.classList.add('is-checking');
  }
  try {
    const result = await api(`/api/accounts/${encodeURIComponent(accountId)}/test`, { method: 'POST' });
    if (result.account) updateAccountConnection(accountId, { account: result.account });
    else updateAccountConnection(accountId);
    renderRail();
    renderSidebar({ preserveScroll: true });
    const account = accountById(accountId);
    toast(`${account ? account.email : '邮箱'} 连接正常`, 'success');
  } catch (error) {
    updateAccountConnection(accountId, { error });
    renderRail();
    renderSidebar({ preserveScroll: true });
    toast(error.message || '连接检测失败', 'error', error.hint || '');
  } finally {
    state.statusChecking = false;
    if (button) {
      button.disabled = false;
      button.classList.remove('is-checking');
    }
  }
}

export async function checkAllStatuses(button) {
  if (state.statusChecking || !state.accounts.length) return;
  state.statusChecking = true;
  if (button) {
    button.disabled = true;
    button.classList.add('is-checking');
    const action = button.querySelector('.check-action');
    if (action) action.textContent = '检测中…';
  }
  let failures = 0;
  let latestError = null;
  try {
    await runWithConcurrency([...state.accounts], 3, async (account) => {
      try {
        const result = await api(`/api/accounts/${encodeURIComponent(account.id)}/test`, { method: 'POST' });
        if (result.account) updateAccountConnection(account.id, { account: result.account });
        else updateAccountConnection(account.id);
      } catch (error) {
        failures += 1;
        latestError = latestError || error;
        updateAccountConnection(account.id, { error });
      }
    });
    renderRail();
    renderSidebar({ preserveScroll: true });
    if (failures) {
      toast(
        `${state.accounts.length - failures}/${state.accounts.length} 个邮箱连接正常`,
        'warn',
        latestError ? `${latestError.message}${latestError.hint ? ' · ' + latestError.hint : ''}` : '',
      );
    } else {
      toast('所有邮箱连接正常', 'success');
    }
  } finally {
    state.statusChecking = false;
    if (button && button.isConnected) {
      button.disabled = false;
      button.classList.remove('is-checking');
      const action = button.querySelector('.check-action');
      if (action) action.textContent = '检测';
    }
  }
}

export async function refreshFolders(button) {
  if (isUnified()) {
    await syncAllInboxes();
    return;
  }
  if (state.syncing) return;
  setButtonLoading(button, true, '读取中…');
  try {
    const refreshed = await loadFolders({ refresh: true });
    if (!refreshed) return;
    const exists = state.folders.some((folder) => folder.name === state.folder && folder.selectable);
    if (!exists) {
      const fallback = state.folders.find((folder) => folder.special_use === 'inbox') || state.folders.find((folder) => folder.selectable);
      if (fallback) await selectFolder(fallback.name);
    }
    toast('文件夹列表已更新', 'success');
  } finally {
    setButtonLoading(button, false);
  }
}

export function getSavedFolder(accountId) {
  try {
    const map = JSON.parse(localStorage.getItem('maildesk.folders') || '{}');
    return map[accountId] || '';
  } catch {
    return '';
  }
}

export function saveFolder(accountId, folder) {
  try {
    const map = JSON.parse(localStorage.getItem('maildesk.folders') || '{}');
    map[accountId] = folder;
    localStorage.setItem('maildesk.folders', JSON.stringify(map));
  } catch { /* ignore */ }
}
