import { api } from '../api.js';
import { UNIFIED_ID, state, ui } from '../state.js';
import {
  $,
  $$,
  accountById,
  addToSet,
  esc,
  isUnified,
  providerByKey,
  reportDesktopTrayState,
  runWithConcurrency,
  senderName,
  setButtonLoading,
  toast,
} from '../utils.js';
import {
  loadMessages,
  renderListEmpty,
  renderListError,
  renderListLoading,
  renderListToolbar,
  renderMessageList,
  updateListCount,
} from './list.js';
import { applyBootstrapData, updateDocumentTitle } from './onboarding.js';
import { renderReaderEmpty } from './reader.js';
import { getSavedFolder, loadFolders, renderRail, renderSidebar, saveFolder } from './sidebar.js';

export async function selectUnified(options = {}) {
  if (!state.accounts.length) return;
  if (state.selectedAccountId === UNIFIED_ID && !options.initial) return;
  state.accountEpoch += 1;
  state.selectedAccountId = UNIFIED_ID;
  state.selectedMessageId = null;
  state.detail = null;
  state.folder = 'INBOX';
  state.folders = [];
  state.messages = [];
  state.total = 0;
  state.query = '';
  state.filter = 'all';
  state.listError = null;
  state.openRequest += 1;
  localStorage.setItem('maildesk.lastView', 'unified');
  $('#app').classList.remove('reader-open', 'sidebar-open');
  const scrim = $('#mobileScrim');
  if (scrim) scrim.hidden = true;
  renderRail();
  renderSidebar();
  renderListToolbar();
  renderReaderEmpty();
  renderListLoading();
  await loadMessages({ reset: true, autoSync: true });
}

export async function selectAccount(accountId, options = {}) {
  const account = accountById(accountId);
  if (!account) return;
  if (state.selectedAccountId === UNIFIED_ID) {
    // Always leave the unified view when an individual account is chosen.
  } else if (state.selectedAccountId === accountId && !options.initial) {
    return;
  }
  state.accountEpoch += 1;
  state.selectedAccountId = accountId;
  localStorage.setItem('maildesk.lastView', 'account');
  state.selectedMessageId = null;
  state.detail = null;
  state.folders = [];
  state.messages = [];
  state.total = 0;
  state.query = '';
  state.filter = 'all';
  state.listError = null;
  state.openRequest += 1;
  localStorage.setItem('maildesk.lastAccount', accountId);
  $('#app').classList.remove('reader-open', 'sidebar-open');
  const scrim = $('#mobileScrim');
  if (scrim) scrim.hidden = true;
  renderRail();
  renderReaderEmpty();
  renderListToolbar();
  renderListLoading();
  const container = $('#sidebarInner');
  if (container) {
    container.innerHTML = `
      <div class="account-head">
        <div class="account-kicker"><span class="dot"></span>${esc(providerByKey(account.provider).label)}</div>
        <div class="account-name">${esc(account.display_name)}</div>
        <div class="account-email">${esc(account.email)}</div>
      </div>
      <div class="side-loading"><span class="spinner"></span>正在读取文件夹…</div>`;
  }
  try {
    const result = await api(`/api/accounts/${encodeURIComponent(account.id)}/folders`);
    if (state.accountEpoch <= 0 || state.selectedAccountId !== accountId) return;
    state.folders = result.folders || [];
    renderSidebar();
    if (!state.folders.length) {
      renderListEmpty('没有可用的文件夹', '请在邮箱网页版确认已启用 IMAP，或点击右上角刷新。');
      return;
    }
    const savedFolder = getSavedFolder(accountId);
    const inbox = state.folders.find((folder) => folder.name === 'INBOX' && folder.selectable)
      || state.folders.find((folder) => folder.special_use === 'inbox' && folder.selectable);
    const candidate = [savedFolder, inbox && inbox.name, state.folders.find((folder) => folder.selectable)?.name].find(Boolean);
    if (candidate) await selectFolder(candidate, { skipFolderRefresh: true });
  } catch (error) {
    if (state.selectedAccountId !== accountId) return;
    toast(error.message, 'error', error.hint);
    renderListError(error);
  }
}

export async function selectFolder(folderName, options = {}) {
  const folder = state.folders.find((item) => item.name === folderName);
  if (!folder) return;
  state.folderEpoch += 1;
  state.folder = folderName;
  state.query = '';
  state.filter = 'all';
  state.messages = [];
  state.total = 0;
  state.selectedMessageId = null;
  state.detail = null;
  state.listError = null;
  state.historyExhausted.delete(`${state.selectedAccountId}:${folderName}`);
  state.openRequest += 1;
  if (state.selectedAccountId) saveFolder(state.selectedAccountId, folderName);
  $('#app').classList.remove('reader-open', 'sidebar-open');
  const scrim = $('#mobileScrim');
  if (scrim) scrim.hidden = true;
  renderSidebar({ preserveScroll: true });
  renderListToolbar();
  renderReaderEmpty();
  renderListLoading();
  await loadMessages({ reset: true, autoSync: !options.skipFolderRefresh });
}

export async function syncAllInboxes(options = {}) {
  if (state.syncing || !state.accounts.length) return;
  state.syncing = true;
  const refreshButtons = $$('[data-action="sync-current"]');
  refreshButtons.forEach((button) => button.classList.add('is-spinning'));
  let added = 0;
  let firstError = null;
  try {
    await runWithConcurrency([...state.accounts], 3, async (account) => {
      try {
        const result = await api(`/api/accounts/${encodeURIComponent(account.id)}/sync`, {
          method: 'POST',
          body: { folder: 'INBOX', mode: 'auto' },
        });
        added += Number(result.added || 0);
      } catch (error) {
        if (error.code !== 'sync_in_progress' && !firstError) firstError = error;
      }
    });
    const data = await api('/api/bootstrap');
    applyBootstrapData(data);
    if (isUnified()) {
      renderSidebar({ preserveScroll: true });
      await loadMessages({
        reset: true,
        autoSync: false,
        afterEmptySync: true,
        preserveScroll: Boolean(options.silent),
      });
    }
    if (added > 0) {
      const latest = state.messages.find((item) => !item.is_seen) || state.messages[0];
      reportDesktopTrayState({
        newMessages: added,
        latestSubject: latest ? latest.subject : '',
        latestSender: latest ? senderName(latest) : '',
      });
    }
    if (!options.silent) {
      if (firstError) {
        toast(`部分邮箱同步失败：${firstError.message}`, 'warn', firstError.hint || '');
      } else if (added > 0) {
        toast(`所有收件箱已同步，收到 ${added} 封新邮件`, 'success');
      } else {
        toast('所有收件箱都已是最新', 'success');
      }
    } else if (firstError) {
      state.autoSynced.delete(`${UNIFIED_ID}:INBOX`);
    }
  } catch (error) {
    if (!options.silent) toast(error.message, 'error', error.hint);
    if (options.afterEmpty) {
      state.listLoading = false;
      renderListError(error);
    }
    state.autoSynced.delete(`${UNIFIED_ID}:INBOX`);
  } finally {
    state.syncing = false;
    refreshButtons.forEach((button) => button.classList.remove('is-spinning'));
    updateListCount();
  }
}

export async function syncCurrentFolder(options = {}) {
  if (isUnified()) {
    await syncAllInboxes(options);
    return;
  }
  const account = accountById(state.selectedAccountId);
  if (!account || !state.folder) return;
  if (state.syncing) return;
  state.syncing = true;
  const accountId = account.id;
  const folder = state.folder;
  const accountEpoch = state.accountEpoch;
  const folderEpoch = state.folderEpoch;
  const isStillCurrent = () => (
    state.selectedAccountId === accountId
    && state.folder === folder
    && state.accountEpoch === accountEpoch
    && state.folderEpoch === folderEpoch
  );
  const refreshButton = $('#listRefreshButton');
  if (refreshButton) refreshButton.classList.add('is-spinning');
  try {
    const result = await api(`/api/accounts/${encodeURIComponent(accountId)}/sync`, {
      method: 'POST',
      body: { folder, mode: 'auto' },
    });
    account.last_sync_at = new Date().toISOString();
    account.sync_error = null;
    account.connection_status = 'online';
    account.connection_label = '连接正常';
    account.connection_detail = '凭据有效，可正常收发邮件。';
    try {
      applyBootstrapData(await api('/api/bootstrap'));
    } catch {
      renderRail();
      updateDocumentTitle();
    }
    if (!isStillCurrent()) return;
    if (!options.silent) {
      if (result.added > 0) toast(`同步完成，收到 ${result.added} 封新邮件`, 'success');
      else toast('已经是最新邮件', 'success');
    }
    await loadFolders();
    if (!isStillCurrent()) return;
    await loadMessages({
      reset: true,
      autoSync: false,
      afterEmptySync: true,
      preserveScroll: Boolean(options.silent),
    });
    if (!isStillCurrent()) return;
    if (Number(result.added || 0) > 0 && folder.toUpperCase() === 'INBOX') {
      const latest = state.messages.find((item) => !item.is_seen) || state.messages[0];
      reportDesktopTrayState({
        newMessages: Number(result.added || 0),
        latestSubject: latest ? latest.subject : '',
        latestSender: latest ? senderName(latest) : '',
      });
    }
    if (result.has_more) {
      state.historyExhausted.delete(`${accountId}:${folder}`);
    }
  } catch (error) {
    if (error.code === 'sync_in_progress') return;
    if (!options.silent) toast(error.message, 'error', error.hint);
    const currentAccount = accountById(accountId) || account;
    currentAccount.sync_error = error.message;
    currentAccount.connection_status = 'error';
    currentAccount.connection_label = '连接异常';
    currentAccount.connection_detail = error.message;
    state.autoSynced.delete(`${accountId}:${folder}`);
    renderRail();
    updateDocumentTitle();
    if (isStillCurrent()) {
      if (options.afterEmpty) {
        state.listLoading = false;
        renderListError(error);
      }
      renderSidebar({ preserveScroll: true });
    }
  } finally {
    state.syncing = false;
    if (refreshButton) refreshButton.classList.remove('is-spinning');
    updateListCount();
  }
}

export async function syncOlder(button) {
  const account = accountById(state.selectedAccountId);
  if (!account || state.syncing) return;
  state.syncing = true;
  setButtonLoading(button, true, '同步历史邮件…');
  const accountId = account.id;
  const folder = state.folder;
  try {
    const result = await api(`/api/accounts/${encodeURIComponent(accountId)}/sync`, {
      method: 'POST',
      body: { folder, mode: 'older' },
    });
    if (state.selectedAccountId !== accountId || state.folder !== folder) return;
    if (!result.fetched) {
      addToSet(state.historyExhausted, `${accountId}:${folder}`);
      renderMessageList();
      toast('没有更早的邮件了', 'info');
      return;
    }
    await loadFolders();
    await loadMessages({ append: true, limit: Math.max(60, result.fetched + 10) });
    toast(`已同步 ${result.fetched} 封更早邮件`, 'success');
  } catch (error) {
    toast(error.message, 'error', error.hint);
  } finally {
    state.syncing = false;
    setButtonLoading(button, false);
    renderMessageList({ preserveScroll: true });
  }
}

export async function syncBackgroundTick() {
  if (!state.accounts.length || ui.activeModal || state.syncing) return;
  state.syncing = true;
  const accountId = state.selectedAccountId;
  const folder = state.folder;
  const accountEpoch = state.accountEpoch;
  const folderEpoch = state.folderEpoch;
  const isStillCurrent = () => (
    state.selectedAccountId === accountId
    && state.folder === folder
    && state.accountEpoch === accountEpoch
    && state.folderEpoch === folderEpoch
  );
  let totalAdded = 0;
  try {
    await runWithConcurrency([...state.accounts], 3, async (account) => {
      try {
        const res = await api(`/api/accounts/${encodeURIComponent(account.id)}/sync`, {
          method: 'POST',
          body: { folder: 'INBOX', mode: 'auto' },
        });
        totalAdded += Number((res && res.added) || 0);
      } catch {
        // Best-effort background sync; ignore lock contention or transient errors.
      }
    });
    if (!isUnified() && accountId && folder && folder.toUpperCase() !== 'INBOX') {
      try {
        await api(`/api/accounts/${encodeURIComponent(accountId)}/sync`, {
          method: 'POST',
          body: { folder, mode: 'auto' },
        });
      } catch {
        // Ignore transient errors on non-INBOX folder.
      }
    }
    try {
      applyBootstrapData(await api('/api/bootstrap'));
    } catch {
      // Ignore transient bootstrap refresh failures.
    }
    if (isStillCurrent()) {
      if (isUnified()) {
        renderSidebar({ preserveScroll: true });
      } else if (accountId) {
        await loadFolders();
      }
      if (isStillCurrent()) {
        await loadMessages({
          reset: true,
          autoSync: false,
          afterEmptySync: true,
          preserveScroll: true,
        });
      }
    }
    if (totalAdded > 0) {
      const latest = state.messages.find((item) => !item.is_seen) || state.messages[0];
      reportDesktopTrayState({
        newMessages: totalAdded,
        latestSubject: latest ? latest.subject : '',
        latestSender: latest ? senderName(latest) : '',
      });
    }
  } finally {
    state.syncing = false;
    updateListCount();
  }
}

export function startBackgroundSync() {
  if (ui.autoSyncTimer) clearInterval(ui.autoSyncTimer);
  ui.autoSyncTimer = setInterval(async () => {
    await syncBackgroundTick();
  }, 4 * 60 * 1000);
}
