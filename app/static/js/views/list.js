import { api } from '../api.js';
import { closeModal, createModal } from '../modals/modal.js';
import { UNIFIED_ID, state } from '../state.js';
import {
  $,
  accountById,
  addToSet,
  avatarStyle,
  dayGroup,
  esc,
  firstAddress,
  folderDisplayName,
  formatListDate,
  icon,
  initials,
  isUnified,
  safeColor,
  senderName,
  setButtonLoading,
  toast,
  unifiedUnread,
} from '../utils.js';
import { applyBootstrapData } from './onboarding.js';
import { loadFolders, renderSidebar } from './sidebar.js';
import { syncAllInboxes, syncCurrentFolder } from './sync.js';

export function openMarkAllReadConfirm() {
  const unified = isUnified();
  const folder = state.folders.find((item) => item.name === state.folder);
  const scopeLabel = unified ? '所有邮箱的收件箱' : (folder ? folderDisplayName(folder) : '当前文件夹');
  const unreadCount = unified ? unifiedUnread() : (folder ? Number(folder.unread || 0) : 0);
  if (unreadCount === 0 && !state.messages.some((item) => !item.is_seen)) {
    toast(`${scopeLabel}里没有未读邮件`, 'info');
    return;
  }
  const countText = unreadCount > 0 ? ` ${unreadCount} 封未读邮件` : '所有未读邮件';
  createModal({
    kicker: 'MARK ALL READ',
    title: '全部标记为已读',
    sub: `将把${scopeLabel}中的${countText}标记为已读。`,
    bodyHtml: '<p class="modal-note">已读状态会同步到邮件服务器，其他设备也会显示为已读；这个操作不能一键撤销。</p>',
    footerHtml: `
      <div class="footer-left">${icon('shield')}仅影响已同步的邮件</div>
      <button class="button" type="button" data-action="close-modal">取消</button>
      <button class="button primary" type="button" data-action="confirm-mark-all-read" id="confirmMarkAllRead">${icon('check')}全部已读</button>`,
  });
}

export async function performMarkAllRead(button) {
  const unified = isUnified();
  const folder = unified ? 'INBOX' : state.folder;
  const accountId = state.selectedAccountId;
  const accountEpoch = state.accountEpoch;
  const folderEpoch = state.folderEpoch;
  const isStale = () => accountEpoch !== state.accountEpoch || (!unified && folderEpoch !== state.folderEpoch);
  if (!unified && !accountId) return;
  setButtonLoading(button, true, '标记中…');
  try {
    const result = unified
      ? await api('/api/inbox/read-all', { method: 'POST', body: {} })
      : await api(`/api/accounts/${encodeURIComponent(accountId)}/read-all`, {
        method: 'POST',
        body: { folder },
      });
    closeModal({ force: true });
    if (isStale()) return;
    state.messages.forEach((message) => {
      const inScope = unified ? message.folder === 'INBOX' : message.folder === folder;
      if (!inScope || message.is_seen) return;
      message.is_seen = true;
      message.flags = Array.from(new Set([...(message.flags || []), '\\Seen']));
    });
    const bootstrapData = await api('/api/bootstrap');
    applyBootstrapData(bootstrapData);
    if (isStale()) return;
    if (!unified) {
      await loadFolders();
      if (isStale()) return;
    } else {
      renderSidebar({ preserveScroll: true });
    }
    if (state.filter === 'unread' && !state.query) {
      await loadMessages({ preserveScroll: true });
      if (isStale()) return;
    } else {
      renderMessageList({ preserveScroll: true });
      updateListCount();
    }
    const marked = Number(result.marked || 0);
    if (marked > 0) toast(`已把 ${marked} 封邮件标记为已读`, 'success');
    else toast('这里没有未读邮件', 'info');
    if (Array.isArray(result.warnings) && result.warnings.length) {
      toast('部分邮箱未能同步已读状态', 'warn', result.warnings.join('；'));
    }
  } catch (error) {
    setButtonLoading(button, false);
    throw error;
  }
}

export function renderListToolbar() {
  const account = accountById(state.selectedAccountId);
  const toolbar = $('#listToolbar');
  if (!toolbar) return;
  if (!account && !isUnified()) {
    toolbar.innerHTML = '';
    return;
  }
  const folder = state.folders.find((item) => item.name === state.folder);
  const title = isUnified() ? '统一收件箱' : (folder ? folderDisplayName(folder) : '邮件');
  toolbar.innerHTML = `
    <div class="list-heading-row">
      <div class="list-heading">
        <button class="icon-button mobile-only" type="button" data-action="open-sidebar" aria-label="打开文件夹">${icon('menu')}</button>
        <h1>${esc(title)}</h1>
        <span class="count" id="listCount"></span>
      </div>
      <div class="list-actions">
        <button class="icon-button" type="button" data-action="mark-all-read" title="全部标记为已读" aria-label="全部标记为已读" id="markAllReadButton">
          ${icon('check')}
        </button>
        <button class="icon-button" type="button" data-action="sync-current" title="同步新邮件" aria-label="同步新邮件" id="listRefreshButton">
          ${icon('refresh')}
        </button>
      </div>
    </div>
    <div class="search-row">
      <label class="search-box">
        ${icon('search')}
        <input id="mailSearch" type="search" autocomplete="off" spellcheck="false"
          placeholder="搜索本机已同步邮件" value="${esc(state.query)}" aria-label="搜索邮件">
        <button class="search-clear" type="button" data-action="clear-search" aria-label="清除搜索" ${state.query ? '' : 'hidden'}>
          ${icon('close')}
        </button>
      </label>
    </div>
    <div class="filter-tabs" role="tablist" aria-label="筛选邮件">
      <button class="filter-tab ${state.filter === 'all' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="all" role="tab" aria-selected="${state.filter === 'all'}">全部</button>
      <button class="filter-tab ${state.filter === 'unread' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="unread" role="tab" aria-selected="${state.filter === 'unread'}"><span class="filter-dot"></span>未读</button>
      <button class="filter-tab ${state.filter === 'flagged' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="flagged" role="tab" aria-selected="${state.filter === 'flagged'}">星标</button>
      <button class="filter-tab ${state.filter === 'attachments' ? 'active' : ''}" type="button" data-action="set-filter" data-filter="attachments" role="tab" aria-selected="${state.filter === 'attachments'}">含附件</button>
    </div>`;
  updateListCount();
}

export function updateListCount() {
  const count = $('#listCount');
  if (!count) return;
  if (state.listLoading && !state.messages.length) {
    count.textContent = '载入中';
    return;
  }
  if (state.query) {
    count.textContent = `${state.total} 个结果`;
  } else if (state.filter === 'unread') {
    count.textContent = `${state.total} 封未读`;
  } else if (state.filter === 'flagged') {
    count.textContent = `${state.total} 封星标`;
  } else if (state.filter === 'attachments') {
    count.textContent = `${state.total} 封含附件`;
  } else {
    count.textContent = state.total ? `共 ${state.total} 封` : '';
  }
}

export function renderListLoading() {
  const container = $('#messageList');
  if (!container) return;
  state.listLoading = true;
  updateListCount();
  container.innerHTML = `<div class="list-loading">${Array.from({ length: 6 }).map(() => `
    <div class="skeleton-item">
      <div class="skeleton-avatar"></div>
      <div class="skeleton-lines">
        <div class="skeleton-line short"></div>
        <div class="skeleton-line medium"></div>
        <div class="skeleton-line"></div>
      </div>
    </div>`).join('')}</div>`;
}

export function renderListError(error) {
  const container = $('#messageList');
  if (!container) return;
  state.listLoading = false;
  state.listError = error;
  updateListCount();
  container.innerHTML = `
    <div class="empty-list">
      <div class="empty-art">${icon('alert')}</div>
      <h3>无法读取邮件</h3>
      <p>${esc(error.message || '读取邮件时失败。')}${error.hint ? `<br>${esc(error.hint)}` : ''}</p>
      <button class="ghost-button" type="button" data-action="retry-list">${icon('refresh')}重试</button>
    </div>`;
}

export function renderListEmpty(title, message, action = '') {
  const container = $('#messageList');
  if (!container) return;
  state.listLoading = false;
  updateListCount();
  container.innerHTML = `
    <div class="empty-list">
      <div class="empty-art">${icon(state.query ? 'search' : 'mail')}</div>
      <h3>${esc(title)}</h3>
      <p>${esc(message)}</p>
      ${action}
    </div>`;
}

export async function loadMessages(options = {}) {
  const unified = isUnified();
  const account = unified ? null : accountById(state.selectedAccountId);
  if (!unified && (!account || !state.folder)) {
    renderListEmpty('选择一个邮箱', '连接邮箱后，你的邮件会出现在这里。');
    return;
  }
  const epoch = ++state.listEpoch;
  const folder = unified ? 'INBOX' : state.folder;
  const accountId = unified ? UNIFIED_ID : account.id;
  const append = Boolean(options.append);
  const limit = options.limit || 60;
  const offset = append ? state.messages.length : 0;
  state.listLoading = true;
  state.listError = null;
  if (!append && !options.preserveScroll) {
    renderListLoading();
  }
  updateListCount();
  try {
    const params = new URLSearchParams({
      query: state.query,
      filter: state.filter,
      limit: String(limit),
      offset: String(offset),
    });
    if (!unified) params.set('folder', folder);
    const endpoint = unified
      ? `/api/inbox?${params.toString()}`
      : `/api/accounts/${encodeURIComponent(accountId)}/messages?${params.toString()}`;
    const result = await api(endpoint);
    if (epoch !== state.listEpoch || state.selectedAccountId !== (unified ? UNIFIED_ID : accountId)) return;
    if (!unified && state.folder !== folder) return;
    state.listLoading = false;
    state.total = Number(result.total || 0);
    if (append) {
      const known = new Set(state.messages.map((message) => message.id));
      const extra = (result.messages || []).filter((message) => !known.has(message.id));
      state.messages = state.messages.concat(extra);
    } else {
      state.messages = result.messages || [];
    }
    renderMessageList({ preserveScroll: append || Boolean(options.preserveScroll) });
    updateListCount();
    if (!append && !state.messages.length && !state.query && state.filter === 'all' && options.autoSync) {
      const key = `${accountId}:${folder}`;
      if (!state.autoSynced.has(key)) {
        addToSet(state.autoSynced, key);
        if (unified) await syncAllInboxes({ silent: true, afterEmpty: true });
        else await syncCurrentFolder({ silent: true, afterEmpty: true });
      } else if (!options.afterEmptySync) {
        renderMessageList();
      }
    }
  } catch (error) {
    if (epoch !== state.listEpoch) return;
    state.listLoading = false;
    renderListError(error);
  }
}

export function renderMessageList(options = {}) {
  const container = $('#messageList');
  if (!container) return;
  const previousScroll = options.preserveScroll ? container.scrollTop : 0;
  if (state.listLoading && !state.messages.length) {
    renderListLoading();
    return;
  }
  if (!state.messages.length) {
    if (state.query) {
      renderListEmpty('没有找到匹配的邮件', `本机缓存中没有包含「${state.query}」的邮件。试试更短的关键词。`);
    } else if (state.filter === 'unread') {
      renderListEmpty('没有未读邮件', '这个文件夹里的邮件都已读过。');
    } else if (state.filter === 'flagged') {
      renderListEmpty('没有星标邮件', '点击邮件右上角的星标，把它标记为重要邮件。');
    } else if (state.filter === 'attachments') {
      renderListEmpty('没有含附件的邮件', '这个文件夹里暂时没有携带附件的邮件。');
    } else {
      renderListEmpty('这个文件夹是空的', '有新邮件时会出现在这里。你也可以点击刷新立即检查。',
        `<button class="ghost-button" type="button" data-action="sync-current">${icon('refresh')}检查新邮件</button>`);
    }
    return;
  }

  let currentGroup = '';
  const rows = [];
  state.messages.forEach((message) => {
    const group = dayGroup(message.date_ts);
    if (group !== currentGroup) {
      currentGroup = group;
      rows.push(`<div class="date-divider">${esc(group)}</div>`);
    }
    const selected = message.id === state.selectedMessageId;
    const sender = senderName(message);
    const first = firstAddress(message.from);
    const senderSeed = first ? first.email : sender;
    const validTs = Number(message.date_ts) > 0 && !Number.isNaN(new Date(message.date_ts * 1000).getTime());
    const dateIso = validTs ? new Date(message.date_ts * 1000).toISOString() : '';
    rows.push(`
      <article class="message-item ${message.is_seen ? '' : 'unread'} ${selected ? 'selected' : ''}"
        role="option" tabindex="0" aria-selected="${selected}"
        data-action="select-message" data-id="${esc(message.id)}"
        aria-label="${esc(sender)}：${esc(message.subject)}">
        <span class="sender-avatar" style="${avatarStyle(senderSeed)}">${esc(initials(sender))}</span>
        <div class="message-body">
          <div class="message-meta-row">
            <span class="sender">${esc(sender)}</span>
            ${isUnified() ? `<span class="message-account-dot" style="--account-color:${safeColor(message.account_color)}" title="${esc(message.account_email || '')}"></span>` : ''}
            <time class="message-date" datetime="${esc(dateIso)}">${esc(formatListDate(message.date_ts))}</time>
          </div>
          <div class="message-subject-row">
            ${message.is_seen ? '' : '<span class="unread-dot" aria-label="未读"></span>'}
            <span class="subject" title="${esc(message.subject)}">${esc(message.subject)}</span>
            <span class="message-indicators">
              ${message.has_attachments ? icon('paperclip') : ''}
            </span>
          </div>
          <div class="snippet">${esc(message.snippet || '（无文本预览）')}</div>
        </div>
        <button class="item-star ${message.is_flagged ? 'is-starred' : ''}" type="button"
          data-action="toggle-star" data-id="${esc(message.id)}"
          title="${message.is_flagged ? '取消星标' : '添加星标'}" aria-label="${message.is_flagged ? '取消星标' : '添加星标'}">
          ${icon(message.is_flagged ? 'star-filled' : 'star')}
        </button>
      </article>`);
  });

  const footer = [];
  if (state.messages.length < state.total) {
    footer.push(`<button class="ghost-button" type="button" data-action="load-more">${icon('chevron-down')}加载更多已同步邮件</button>`);
  } else if (isUnified()) {
    footer.push('<div class="list-footer-message">统一收件箱汇总各账户 INBOX 的已同步邮件</div>');
  } else {
    const key = `${state.selectedAccountId}:${state.folder}`;
    if (!state.historyExhausted.has(key)) {
      footer.push(`<button class="ghost-button" type="button" data-action="sync-older">${icon('refresh')}同步更多历史邮件</button>`);
    } else {
      footer.push('<div class="list-footer-message">已同步全部历史邮件</div>');
    }
  }
  rows.push(`<div class="list-footer">${footer.join('')}</div>`);
  container.innerHTML = rows.join('');
  if (previousScroll) container.scrollTop = previousScroll;
}

export async function loadMoreMessages(button) {
  if (state.listLoading) return;
  setButtonLoading(button, true, '加载中…');
  try {
    await loadMessages({ append: true, limit: 60 });
  } finally {
    setButtonLoading(button, false);
  }
}
