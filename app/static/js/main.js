import { api } from './api.js';
import {
  captureAddDraft,
  onAddFieldInput,
  openAddAccount,
  renderAddAccount,
  submitAdd,
} from './modals/add-account.js';
import {
  discardComposeDraft,
  openCompose,
  renderComposeFiles,
  restoreComposeDraft,
  scheduleSaveComposeDraft,
  sendCompose,
} from './modals/compose.js';
import { openHelp, renderHelp } from './modals/help.js';
import { closeModal, trapModalFocus } from './modals/modal.js';
import {
  clearBodyCacheAction,
  deleteAccount,
  openAccountSettings,
  saveAccountSettings,
  testSettings,
} from './modals/settings.js';
import { state, ui } from './state.js';
import {
  $,
  $$,
  accountById,
  applyTheme,
  cycleTheme,
  getThemePreference,
  isUnified,
  providerByKey,
  toast,
} from './utils.js';
import {
  loadMessages,
  loadMoreMessages,
  openMarkAllReadConfirm,
  performMarkAllRead,
} from './views/list.js';
import {
  applyBootstrapData,
  renderBootSplash,
  renderFatal,
  showApp,
  showOnboarding,
} from './views/onboarding.js';
import {
  applyFrameHeight,
  archiveMessage,
  deleteMessage,
  downloadAttachment,
  downloadRaw,
  markUnread,
  moveMessageToFolder,
  navigateMessages,
  openMessage,
  openMoveMessageModal,
  toggleRemote,
  toggleStar,
} from './views/reader.js';
import {
  checkAccountStatus,
  checkAllStatuses,
  refreshFolders,
  renderSidebar,
} from './views/sidebar.js';
import {
  selectAccount,
  selectFolder,
  selectUnified,
  startBackgroundSync,
  syncCurrentFolder,
  syncOlder,
} from './views/sync.js';

async function handleDesktopAction(action) {
  if (action === 'sync') {
    await syncCurrentFolder();
  } else if (action === 'compose') {
    openCompose('new');
  }
}

async function drainDesktopActions() {
  if (!state.desktop) return;
  try {
    const res = await api('/api/desktop/actions');
    const actions = Array.isArray(res && res.actions) ? res.actions : [];
    for (const action of actions) {
      await handleDesktopAction(action);
    }
  } catch {
    // Best-effort drain for queued tray actions.
  }
}

export async function init() {
  applyTheme();
  renderBootSplash();
  bindGlobalEvents();
  try {
    const data = await api('/api/bootstrap');
    applyBootstrapData(data);
    if (state.desktop) {
      await drainDesktopActions();
      if (ui.desktopActionTimer) clearInterval(ui.desktopActionTimer);
      ui.desktopActionTimer = setInterval(drainDesktopActions, 5000);
    }
    if (!state.accounts.length) {
      showOnboarding();
      return;
    }
    showApp();
    const savedView = localStorage.getItem('maildesk.lastView');
    if ((savedView === 'unified' || (!savedView && state.accounts.length > 1)) && state.accounts.length > 1) {
      await selectUnified({ initial: true });
    } else {
      const saved = localStorage.getItem('maildesk.lastAccount');
      const account = state.accounts.find((item) => item.id === saved) || state.accounts[0];
      await selectAccount(account.id, { initial: true });
    }
    setTimeout(() => {
      if (!ui.activeModal && !state.syncing) syncCurrentFolder({ silent: true });
    }, 1400);
  } catch (error) {
    renderFatal(error);
  }
}

async function handleAction(element, event) {
  const action = element.dataset.action;
  if (!action) return;
  if (element.tagName === 'A') event.preventDefault();
  switch (action) {
    case 'retry-bootstrap':
      await init();
      break;
    case 'open-add-account':
      openAddAccount();
      break;
    case 'open-help':
      openHelp('qq');
      break;
    case 'help-tab':
      if (ui.helpState) {
        ui.helpState.tab = element.dataset.tab || 'qq';
        renderHelp(ui.activeModal);
      }
      break;
    case 'close-modal':
      closeModal();
      break;
    case 'retry-list':
      await loadMessages({ reset: true, autoSync: true });
      break;
    case 'select-account':
      await selectAccount(element.dataset.id);
      break;
    case 'select-unified':
      await selectUnified();
      break;
    case 'select-folder':
      await selectFolder(element.dataset.folder);
      break;
    case 'sync-current':
      await syncCurrentFolder();
      break;
    case 'mark-all-read':
      openMarkAllReadConfirm();
      break;
    case 'confirm-mark-all-read':
      await performMarkAllRead(element);
      break;
    case 'check-account-status':
      await checkAccountStatus(element.dataset.id, element);
      break;
    case 'check-all-statuses':
      await checkAllStatuses(element);
      break;
    case 'refresh-folders':
      await refreshFolders(element);
      break;
    case 'compose-new':
      openCompose('new');
      break;
    case 'open-settings':
      openAccountSettings(element.dataset.id);
      break;
    case 'select-message':
      await openMessage(element.dataset.id);
      break;
    case 'toggle-star':
      event.stopPropagation();
      await toggleStar(element.dataset.id);
      break;
    case 'reply':
      if (state.detail) openCompose('reply', state.detail);
      break;
    case 'reply-all':
      if (state.detail) openCompose('reply-all', state.detail);
      break;
    case 'forward':
      if (state.detail) openCompose('forward', state.detail);
      break;
    case 'archive-message':
      await archiveMessage(element.dataset.id, element);
      break;
    case 'delete-message':
      await deleteMessage(element.dataset.id, element);
      break;
    case 'open-move-modal':
      await openMoveMessageModal(element.dataset.id);
      break;
    case 'confirm-move-message':
      await moveMessageToFolder(element.dataset.id, element.dataset.folder, element);
      break;
    case 'restore-draft':
      restoreComposeDraft();
      break;
    case 'discard-draft':
      discardComposeDraft();
      break;
    case 'toggle-theme':
      cycleTheme();
      break;
    case 'mark-unread':
      await markUnread(element.dataset.id);
      break;
    case 'download-raw':
      await downloadRaw(element, element.dataset.id);
      break;
    case 'download-attachment':
      await downloadAttachment(element);
      break;
    case 'load-remote':
      toggleRemote(element.dataset.id, true);
      break;
    case 'hide-remote':
      toggleRemote(element.dataset.id, false);
      break;
    case 'retry-open':
      await openMessage(element.dataset.id);
      break;
    case 'load-more':
      await loadMoreMessages(element);
      break;
    case 'sync-older':
      await syncOlder(element);
      break;
    case 'clear-search': {
      state.query = '';
      const input = $('#mailSearch');
      if (input) {
        input.value = '';
        const clear = $('.search-clear');
        if (clear) clear.hidden = true;
        input.focus();
      }
      await loadMessages({ reset: true });
      break;
    }
    case 'set-filter': {
      const filter = element.dataset.filter || 'all';
      if (state.filter === filter) break;
      state.filter = filter;
      $$('.filter-tab').forEach((tab) => {
        const active = tab.dataset.filter === filter;
        tab.classList.toggle('active', active);
        tab.setAttribute('aria-selected', String(active));
      });
      if (isUnified()) renderSidebar({ preserveScroll: true });
      await loadMessages({ reset: true, autoSync: false });
      break;
    }
    case 'open-sidebar': {
      $('#app').classList.add('sidebar-open');
      const scrim = $('#mobileScrim');
      if (scrim) scrim.hidden = false;
      break;
    }
    case 'close-reader':
      $('#app').classList.remove('reader-open');
      break;
    case 'choose-provider': {
      if (!ui.addState || ui.addState.loading || ui.addState.oauthWaiting) break;
      captureAddDraft();
      ui.addState.provider = element.dataset.provider;
      const provider = providerByKey(ui.addState.provider);
      ui.addState.authMode = provider.default_auth || 'password';
      ui.addState.error = null;
      ui.addState.showHelp = false;
      ui.addState.oauthWaiting = null;
      ui.addState.pollEpoch += 1;
      renderAddAccount();
      break;
    }
    case 'switch-auth': {
      if (!ui.addState || ui.addState.loading || ui.addState.oauthWaiting) break;
      captureAddDraft();
      ui.addState.authMode = element.dataset.auth || 'password';
      ui.addState.error = null;
      ui.addState.oauthWaiting = null;
      ui.addState.pollEpoch += 1;
      renderAddAccount();
      break;
    }
    case 'toggle-add-help':
      if (!ui.addState) break;
      captureAddDraft();
      ui.addState.showHelp = !ui.addState.showHelp;
      renderAddAccount();
      break;
    case 'add-submit':
      await submitAdd();
      break;
    case 'copy-text': {
      const text = element.dataset.copy || '';
      try {
        await navigator.clipboard.writeText(text);
        toast('已复制到剪贴板', 'success');
      } catch {
        const temp = document.createElement('textarea');
        temp.value = text;
        document.body.appendChild(temp);
        temp.select();
        try { document.execCommand('copy'); toast('已复制到剪贴板', 'success'); }
        catch { toast('复制失败，请手动选择文本', 'warn'); }
        temp.remove();
      }
      break;
    }
    case 'toggle-cc': {
      const cc = $('#composeCcRow');
      const bcc = $('#composeBccRow');
      if (cc) cc.classList.toggle('hidden-field');
      if (bcc) bcc.classList.toggle('hidden-field');
      const input = cc && !cc.classList.contains('hidden-field') ? $('#composeCc') : null;
      if (input) input.focus();
      break;
    }
    case 'attach-file': {
      const input = $('#composeFiles');
      if (input) input.click();
      break;
    }
    case 'remove-compose-file': {
      if (!ui.activeCompose) break;
      ui.activeCompose.files.splice(Number(element.dataset.index), 1);
      renderComposeFiles();
      break;
    }
    case 'send-compose':
      await sendCompose();
      break;
    case 'save-settings':
      await saveAccountSettings(element);
      break;
    case 'clear-body-cache':
      await clearBodyCacheAction(element);
      break;
    case 'test-settings':
      await testSettings(element);
      break;
    case 'delete-account':
      await deleteAccount(element.dataset.id);
      break;
    case 'reauth-account': {
      if (!ui.activeSettings) break;
      const account = accountById(ui.activeSettings.accountId);
      if (!account) break;
      const provider = providerByKey(account.provider);
      closeModal({ force: true });
      openAddAccount({ provider: provider.key, authMode: 'oauth' });
      break;
    }
    default:
      break;
  }
}

function bindGlobalEvents() {
  if (ui.eventsBound) return;
  ui.eventsBound = true;
  document.addEventListener('click', async (event) => {
    const actionElement = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!actionElement) return;
    try {
      await handleAction(actionElement, event);
    } catch (error) {
      console.error(error);
      toast(error.message || '操作失败，请重试。', 'error', error.hint || '');
    }
  });

  $('#railAdd').addEventListener('click', () => openAddAccount());
  $('#railHelp').addEventListener('click', () => openHelp('qq'));
  $('#mobileScrim').addEventListener('click', () => {
    $('#app').classList.remove('sidebar-open');
    $('#mobileScrim').hidden = true;
  });

  document.addEventListener('input', (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.id === 'mailSearch') {
      state.query = target.value;
      const clear = $('.search-clear');
      if (clear) clear.hidden = !target.value;
      clearTimeout(ui.searchTimer);
      ui.searchTimer = setTimeout(() => {
        loadMessages({ reset: true, autoSync: false });
      }, 320);
    }
    if (target.closest('#addAccountBody') && target.dataset.draft) {
      onAddFieldInput(event);
    }
    if (target.closest('.compose-body')) {
      scheduleSaveComposeDraft();
    }
  });

  document.addEventListener('change', (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.closest('#addAccountBody') && target.dataset.draft) {
      onAddFieldInput(event);
    }
    if (target.id === 'settingsTheme') {
      applyTheme(target.value, { persist: true });
    }
  });

  document.addEventListener('keydown', async (event) => {
    const typing = event.target instanceof HTMLElement
      && (['INPUT', 'TEXTAREA', 'SELECT'].includes(event.target.tagName) || event.target.isContentEditable);
    if (event.key === 'Escape') {
      if (state.modalOpen) {
        event.preventDefault();
        closeModal();
        return;
      }
      if ($('#app').classList.contains('sidebar-open')) {
        event.preventDefault();
        $('#app').classList.remove('sidebar-open');
        $('#mobileScrim').hidden = true;
        return;
      }
      if ($('#app').classList.contains('reader-open') && window.matchMedia('(max-width: 1080px)').matches) {
        event.preventDefault();
        $('#app').classList.remove('reader-open');
      }
      return;
    }
    if (state.modalOpen) {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && ui.activeCompose) {
        event.preventDefault();
        await sendCompose();
      }
      if (event.key === 'Tab') trapModalFocus(event);
      return;
    }
    if (typing) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === '/') {
      event.preventDefault();
      const input = $('#mailSearch');
      if (input) input.focus();
    } else if (event.key.toLowerCase() === 'n') {
      event.preventDefault();
      openCompose('new');
    } else if (event.key.toLowerCase() === 'r' && state.detail) {
      event.preventDefault();
      openCompose('reply', state.detail);
    } else if (event.key.toLowerCase() === 'a' && state.detail) {
      event.preventDefault();
      openCompose('reply-all', state.detail);
    } else if (event.key.toLowerCase() === 'e' && state.detail) {
      event.preventDefault();
      await archiveMessage(state.detail.id);
    } else if (event.key.toLowerCase() === 'v' && state.detail) {
      event.preventDefault();
      await openMoveMessageModal(state.detail.id);
    } else if ((event.key === 'Delete' || event.key === '#') && state.detail) {
      event.preventDefault();
      await deleteMessage(state.detail.id);
    } else if (event.key.toLowerCase() === 'u' && state.detail) {
      event.preventDefault();
      await markUnread(state.detail.id);
    } else if (event.key.toLowerCase() === 'j' || event.key.toLowerCase() === 'k') {
      event.preventDefault();
      await navigateMessages(event.key.toLowerCase() === 'j' ? 1 : -1);
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      await navigateMessages(event.key === 'ArrowDown' ? 1 : -1, { focus: true });
    }
  });

  document.addEventListener('keydown', async (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (target.closest('button, a, input, textarea, select, [contenteditable="true"]')) return;
    const item = target.closest('.message-item');
    if (!item) return;
    event.preventDefault();
    await openMessage(item.dataset.id);
  });

  window.addEventListener('message', (event) => {
    const payload = event.data;
    if (!payload || payload.type !== 'maildesk-height') return;
    const frame = $('#emailFrame');
    if (!frame || event.source !== frame.contentWindow) return;
    applyFrameHeight(frame, payload.height);
  });

  window.addEventListener('beforeunload', () => {
    if (ui.autoSyncTimer) clearInterval(ui.autoSyncTimer);
    if (ui.desktopActionTimer) clearInterval(ui.desktopActionTimer);
    clearTimeout(ui.draftTimer);
  });

  window.addEventListener('focus', () => {
    if (state.desktop) drainDesktopActions();
  });

  if (window.matchMedia) {
    const scheme = window.matchMedia('(prefers-color-scheme: dark)');
    const onSchemeChange = () => {
      if (getThemePreference() === 'system') applyTheme('system');
    };
    if (typeof scheme.addEventListener === 'function') scheme.addEventListener('change', onSchemeChange);
    else if (typeof scheme.addListener === 'function') scheme.addListener(onSchemeChange);
  }

  window.__maildeskDesktopAction = (action) => {
    handleDesktopAction(action);
    return true;
  };

  startBackgroundSync();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
