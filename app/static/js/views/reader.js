import { api, downloadBlob } from '../api.js';
import { closeModal, createModal } from '../modals/modal.js';
import { state, ui } from '../state.js';
import {
  $,
  $$,
  accountById,
  addToSet,
  addressList,
  avatarStyle,
  esc,
  fileTypeLabel,
  firstAddress,
  folderDisplayName,
  folderIcon,
  folderSort,
  formatBytes,
  formatFullDate,
  icon,
  initials,
  isUnified,
  resolveTheme,
  safeColor,
  setButtonLoading,
  toast,
  updateAccountConnection,
} from '../utils.js';
import { renderMessageList, updateListCount } from './list.js';
import { updateDocumentTitle } from './onboarding.js';
import { renderRail, renderSidebar } from './sidebar.js';

export function clearReaderSelectionInList() {
  $$('.message-item.selected').forEach((item) => {
    item.classList.remove('selected');
    item.setAttribute('aria-selected', 'false');
  });
}

export function renderReaderEmpty() {
  const reader = $('#reader');
  if (!reader) return;
  const account = accountById(state.selectedAccountId);
  const unified = isUnified();
  const folder = state.folders.find((item) => item.name === state.folder);
  const title = folder ? folderDisplayName(folder) : '邮箱';
  const hasMailbox = Boolean(account) || unified;
  reader.innerHTML = `
    <div class="reader-empty">
      <div class="mail-art">
        <div class="paper"></div>
        <div class="seal">${icon('mail')}</div>
      </div>
      <h2>${hasMailbox ? '静候一封好信' : '欢迎使用邮件桌面'}</h2>
      <p>${unified
        ? '从统一收件箱选择一封邮件，在这里阅读并直接回复。'
        : (account ? `从左侧选择一封${esc(title)}中的邮件，在这里阅读并直接回复。` : '连接你的第一个邮箱，开始在一个安静的地方处理所有来信。')}</p>
      ${hasMailbox ? '<div class="shortcuts"><span><kbd>J</kbd><kbd>K</kbd><kbd>↑</kbd><kbd>↓</kbd>切换</span><span><kbd>R</kbd>回复</span><span><kbd>A</kbd>全回复</span><span><kbd>E</kbd>归档</span><span><kbd>N</kbd>写邮件</span></div>' : ''}
    </div>`;
}

export function renderReaderLoading() {
  const reader = $('#reader');
  if (!reader) return;
  reader.innerHTML = `
    <div class="reader-loading">
      <div class="skeleton-line title"></div>
      <div class="meta-row">
        <div class="skeleton-line avatar"></div>
        <div class="meta-lines">
          <div class="skeleton-line short"></div>
          <div class="skeleton-line medium"></div>
        </div>
      </div>
      <div class="skeleton-line"></div>
      <div class="skeleton-line"></div>
      <div class="skeleton-line medium"></div>
      <div class="skeleton-line short"></div>
      <div style="height:24px"></div>
      <div class="skeleton-line"></div>
      <div class="skeleton-line"></div>
      <div class="skeleton-line medium"></div>
    </div>`;
}

export function renderReaderError(error, messageId) {
  const reader = $('#reader');
  if (!reader) return;
  reader.innerHTML = `
    <div class="reader-error">
      <div class="error-icon">${icon('alert')}</div>
      <h3>无法打开这封邮件</h3>
      <p>${esc(error.message || '读取邮件时发生错误。')}${error.hint ? `<br>${esc(error.hint)}` : ''}</p>
      <button class="button" type="button" data-action="retry-open" data-id="${esc(messageId)}">${icon('refresh')}重试</button>
    </div>`;
}

export async function openMessage(messageId, options = {}) {
  if (!messageId) return;
  const message = state.messages.find((item) => item.id === messageId);
  if (!message) return;
  const requestId = ++state.openRequest;
  state.selectedMessageId = messageId;
  $('#app').classList.add('reader-open');
  clearReaderSelectionInList();
  const item = $(`.message-item[data-id="${CSS.escape(messageId)}"]`);
  if (item) {
    item.classList.add('selected');
    item.setAttribute('aria-selected', 'true');
  }
  renderReaderLoading();
  try {
    const result = await api(`/api/messages/${encodeURIComponent(messageId)}/open`, {
      method: 'POST',
      body: { mark_read: true },
    });
    if (requestId !== state.openRequest || state.selectedMessageId !== messageId) return;
    const detail = result.message;
    state.detail = detail;
    const wasUnread = !message.is_seen;
    if (wasUnread) markLocalRead(messageId);
    else {
      renderRail();
      renderSidebar({ preserveScroll: true });
    }
    // Keep the list row in sync in place instead of rebuilding every row.
    Object.assign(message, {
      is_flagged: Boolean(detail.is_flagged),
      flags: detail.flags || message.flags,
      has_attachments: Boolean(detail.has_attachments),
      snippet: detail.snippet || message.snippet,
    });
    syncMessageRow(messageId);
    renderReader(detail);
    if (detail.flag_warning) toast(detail.flag_warning, 'warn');
    if (!options.keepScroll) {
      const scroller = $('#reader .reader-scroll');
      if (scroller) scroller.scrollTop = 0;
    }
  } catch (error) {
    if (requestId !== state.openRequest) return;
    state.detail = null;
    if (error.code === 'message_not_found' || error.code === 'message_gone') {
      state.messages = state.messages.filter((msg) => msg.id !== messageId);
      renderMessageList({ preserveScroll: true });
    }
    renderReaderError(error, messageId);
  }
}

export function markLocalRead(messageId) {
  const message = state.messages.find((item) => item.id === messageId);
  if (!message || message.is_seen) return;
  message.is_seen = true;
  message.flags = Array.from(new Set([...(message.flags || []), '\\Seen']));
  const account = accountById(message.account_id);
  if (account) {
    account.total_unread = Math.max(0, Number(account.total_unread || 0) - 1);
    if (message.folder === 'INBOX') account.inbox_unread = Math.max(0, Number(account.inbox_unread || 0) - 1);
  }
  const folder = state.folders.find((item) => item.name === message.folder);
  if (folder) folder.unread = Math.max(0, Number(folder.unread || 0) - 1);
  renderRail();
  renderSidebar({ preserveScroll: true });
  updateDocumentTitle();
}

export function markLocalUnread(messageId) {
  const message = state.messages.find((item) => item.id === messageId);
  if (!message || !message.is_seen) return;
  message.is_seen = false;
  message.flags = (message.flags || []).filter((flag) => String(flag).toLowerCase() !== '\\seen');
  const account = accountById(message.account_id);
  if (account) {
    account.total_unread = Number(account.total_unread || 0) + 1;
    if (message.folder === 'INBOX') account.inbox_unread = Number(account.inbox_unread || 0) + 1;
  }
  const folder = state.folders.find((item) => item.name === message.folder);
  if (folder) folder.unread = Number(folder.unread || 0) + 1;
  renderRail();
  renderSidebar({ preserveScroll: true });
  updateDocumentTitle();
}

export function syncStarButtons(messageId) {
  const message = state.messages.find((item) => item.id === messageId)
    || (state.detail && state.detail.id === messageId ? state.detail : null);
  if (!message) return;
  const flagged = Boolean(message.is_flagged);
  const buttons = $$(`.item-star[data-id="${CSS.escape(messageId)}"], .toolbar-button[data-action="toggle-star"][data-id="${CSS.escape(messageId)}"]`);
  const label = flagged ? '取消星标' : '添加星标';
  buttons.forEach((button) => {
    button.classList.toggle('is-starred', flagged);
    button.title = label;
    button.setAttribute('aria-label', label);
    button.innerHTML = icon(flagged ? 'star-filled' : 'star');
  });
}

export function syncMessageRow(messageId) {
  const message = state.messages.find((item) => item.id === messageId);
  const row = $(`.message-item[data-id="${CSS.escape(messageId)}"]`);
  if (!message || !row) return;
  row.classList.toggle('unread', !message.is_seen);
  const dot = $('.unread-dot', row);
  if (message.is_seen) {
    if (dot) dot.remove();
  } else if (!dot) {
    const subjectRow = $('.message-subject-row', row);
    if (subjectRow) subjectRow.insertAdjacentHTML('afterbegin', '<span class="unread-dot" aria-label="未读"></span>');
  }
  syncStarButtons(messageId);
}

export function renderReader(detail, options = {}) {
  const reader = $('#reader');
  if (!reader) return;
  const scroller = $('.reader-scroll', reader);
  const previousScroll = options.preserveScroll && scroller ? scroller.scrollTop : 0;
  const account = accountById(detail.account_id);
  const sender = firstAddress(detail.from);
  const senderPerson = sender || { name: '未知发件人', email: '' };
  const displayName = senderPerson.name || (senderPerson.email ? senderPerson.email.split('@')[0] : '未知发件人');
  const allowRemote = state.remoteAllowed.has(detail.id);
  const recipients = addressList(detail.to);
  const cc = addressList(detail.cc);
  const accountColor = safeColor(account && account.color);

  const remoteBanner = detail.remote_images && !allowRemote
    ? `<div class="remote-banner">
         ${icon('image')}
         <span class="banner-text">这封邮件包含外部图片。为保护隐私，已默认阻止加载。</span>
         <button type="button" data-action="load-remote" data-id="${esc(detail.id)}">显示图片</button>
       </div>`
    : (detail.remote_images && allowRemote
      ? `<div class="remote-banner remote-banner-ok">
           ${icon('image')}<span class="banner-text">外部图片已加载。</span>
           <button type="button" data-action="hide-remote" data-id="${esc(detail.id)}">再次阻止</button>
         </div>` : '');

  const attachments = (detail.attachments || []).map((attachment) => `
    <button class="attachment-card" type="button" data-action="download-attachment"
      data-id="${esc(detail.id)}" data-index="${Number(attachment.index)}"
      data-filename="${esc(attachment.filename)}" title="下载 ${esc(attachment.filename)}">
      <span class="attachment-icon">${esc(fileTypeLabel(attachment.filename, attachment.content_type))}</span>
      <span class="attachment-meta">
        <span class="attachment-name">${esc(attachment.filename)}</span>
        <span class="attachment-size">${esc(formatBytes(attachment.size))}</span>
      </span>
      <span class="download-icon">${icon('download')}</span>
    </button>`).join('');

  const replyPrompt = `
    <button class="reader-reply-prompt" type="button" data-action="reply" data-id="${esc(detail.id)}">
      <span class="reply-avatar">${esc(initials(account ? account.display_name : ''))}</span>
      <span>回复 ${esc(displayName)}…</span>
      <span class="prompt-cta">写回复</span>
    </button>`;

  const currentFolderObj = !isUnified() ? state.folders.find((item) => item.name === detail.folder) : null;
  const inTrash = Boolean(currentFolderObj && currentFolderObj.special_use === 'trash');
  const deleteLabel = inTrash ? '彻底删除' : '移入垃圾箱';

  reader.innerHTML = `
    <div class="reader-toolbar">
      <button class="icon-button mobile-only" type="button" data-action="close-reader" aria-label="返回邮件列表">${icon('chevron-left')}</button>
      <button class="toolbar-button primary" type="button" data-action="reply" data-id="${esc(detail.id)}" title="回复 (R)">
        ${icon('reply')}<span class="btn-label">回复</span>
      </button>
      <button class="toolbar-button" type="button" data-action="reply-all" data-id="${esc(detail.id)}" title="全部回复 (A)">
        ${icon('reply-all')}<span class="btn-label">全部回复</span>
      </button>
      <button class="toolbar-button" type="button" data-action="forward" data-id="${esc(detail.id)}" title="转发">
        ${icon('forward')}<span class="btn-label">转发</span>
      </button>
      <span class="toolbar-divider"></span>
      <button class="toolbar-button ${detail.is_flagged ? 'is-starred' : ''}" type="button"
        data-action="toggle-star" data-id="${esc(detail.id)}"
        title="${detail.is_flagged ? '取消星标' : '添加星标'}" aria-label="${detail.is_flagged ? '取消星标' : '添加星标'}">
        ${icon(detail.is_flagged ? 'star-filled' : 'star')}
      </button>
      <button class="toolbar-button" type="button" data-action="mark-unread" data-id="${esc(detail.id)}" title="标为未读 (U)" aria-label="标为未读">
        ${icon('unread')}
      </button>
      <span class="toolbar-divider"></span>
      <button class="toolbar-button" type="button" data-action="archive-message" data-id="${esc(detail.id)}" title="归档 (E)" aria-label="归档">
        ${icon('archive')}
      </button>
      <button class="toolbar-button" type="button" data-action="open-move-modal" data-id="${esc(detail.id)}" title="移动到其他文件夹 (V)" aria-label="移动到">
        ${icon('folder-move')}
      </button>
      <button class="toolbar-button danger" type="button" data-action="delete-message" data-id="${esc(detail.id)}" title="${esc(deleteLabel)} (Delete)" aria-label="${esc(deleteLabel)}">
        ${icon('trash')}
      </button>
      <span class="toolbar-spacer"></span>
      <button class="toolbar-button" type="button" data-action="download-raw" data-id="${esc(detail.id)}" title="下载原始 .eml 文件" aria-label="下载原始 .eml 文件">
        ${icon('download')}<span class="btn-label">原始邮件</span>
      </button>
    </div>
    <div class="reader-scroll">
      <div class="reader-content">
        <h1 class="reader-subject">${esc(detail.subject || '(无主题)')}</h1>
        <div class="reader-meta">
          <span class="sender-avatar large" style="${avatarStyle(senderPerson.email || displayName)}">${esc(initials(displayName))}</span>
          <div class="reader-who">
            <div class="reader-from">
              <span class="who-name">${esc(displayName)}</span>
              ${senderPerson.email ? `<span class="who-email">&lt;${esc(senderPerson.email)}&gt;</span>` : ''}
            </div>
            <div class="reader-recipients" title="${esc(`收件人：${recipients}${cc ? '  抄送：' + cc : ''}`)}">
              收件人：${esc(recipients || '未指定')}${cc ? `　抄送：${esc(cc)}` : ''}
            </div>
          </div>
          <div class="reader-date">
            ${esc(formatFullDate(detail.date_ts))}
            <div class="account-tag" style="--account-color:${accountColor}"><i></i>${esc(account ? account.email : '')}</div>
          </div>
        </div>
        ${remoteBanner}
        <div class="email-frame-wrap">
          <iframe class="email-frame" id="emailFrame" title="邮件正文" sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" referrerpolicy="no-referrer"></iframe>
        </div>
        ${attachments ? `<div class="attachments-block">
          <div class="attachments-heading">${icon('paperclip')}${detail.attachments.length} 个附件</div>
          <div class="attachment-grid">${attachments}</div>
        </div>` : ''}
        ${replyPrompt}
      </div>
    </div>`;

  const frame = $('#emailFrame');
  if (frame) {
    frame.src = emailFrameUrl(detail, allowRemote);
  }
  if (previousScroll) {
    const nextScroller = $('.reader-scroll', reader);
    if (nextScroller) nextScroller.scrollTop = previousScroll;
  }
}

export function emailFrameUrl(detail, allowRemote) {
  const base = detail.body_url || `/api/messages/${encodeURIComponent(detail.id)}/body`;
  const params = [`theme=${encodeURIComponent(resolveTheme())}`];
  if (allowRemote) params.push('remote=1');
  return `${base}${base.includes('?') ? '&' : '?'}${params.join('&')}`;
}

export function applyFrameHeight(frame, height) {
  if (!frame) return;
  const value = Math.max(160, Math.min(30000, Number(height) || 0));
  frame.style.height = `${value}px`;
}

export async function toggleStar(messageId) {
  if (ui.starInFlight.has(messageId)) return;
  const message = state.messages.find((item) => item.id === messageId)
    || (state.detail && state.detail.id === messageId ? state.detail : null);
  if (!message) return;
  const previous = Boolean(message.is_flagged);
  const next = !previous;
  ui.starInFlight.add(messageId);
  message.is_flagged = next;
  if (state.detail && state.detail.id === messageId) state.detail.is_flagged = next;
  syncStarButtons(messageId);
  try {
    const result = await api(`/api/messages/${encodeURIComponent(messageId)}/flags`, {
      method: 'POST',
      body: { flagged: next },
    });
    const updated = result.message;
    const liveMessage = state.messages.find((item) => item.id === messageId) || message;
    liveMessage.is_flagged = Boolean(updated.is_flagged);
    liveMessage.flags = updated.flags || liveMessage.flags;
    if (state.detail && state.detail.id === messageId) {
      state.detail.is_flagged = Boolean(updated.is_flagged);
      state.detail.flags = updated.flags || state.detail.flags;
    }
    syncStarButtons(messageId);
  } catch (error) {
    const liveMessage = state.messages.find((item) => item.id === messageId) || message;
    liveMessage.is_flagged = previous;
    if (state.detail && state.detail.id === messageId) {
      state.detail.is_flagged = previous;
    }
    syncStarButtons(messageId);
    toast(error.message, 'error', error.hint);
  } finally {
    ui.starInFlight.delete(messageId);
  }
}

export async function markUnread(messageId) {
  try {
    await api(`/api/messages/${encodeURIComponent(messageId)}/flags`, {
      method: 'POST',
      body: { seen: false },
    });
    markLocalUnread(messageId);
    if (state.detail && state.detail.id === messageId) state.detail.is_seen = false;
    syncMessageRow(messageId);
    toast('已标为未读', 'success');
  } catch (error) {
    toast(error.message, 'error', error.hint);
  }
}

export async function downloadAttachment(button) {
  const { id, index, filename } = button.dataset;
  button.classList.add('is-loading');
  try {
    await downloadBlob(`/api/messages/${encodeURIComponent(id)}/attachments/${Number(index)}`, filename || 'attachment');
  } catch (error) {
    toast(error.message, 'error', error.hint);
  } finally {
    button.classList.remove('is-loading');
  }
}

export async function downloadRaw(button, messageId) {
  setButtonLoading(button, true, '准备下载…');
  try {
    await downloadBlob(`/api/messages/${encodeURIComponent(messageId)}/raw`, 'mail.eml');
    toast('原始邮件已下载', 'success');
  } catch (error) {
    toast(error.message, 'error', error.hint);
  } finally {
    setButtonLoading(button, false);
  }
}

export function toggleRemote(messageId, show) {
  if (show) addToSet(state.remoteAllowed, messageId);
  else state.remoteAllowed.delete(messageId);
  if (state.detail && state.detail.id === messageId) {
    renderReader(state.detail, { preserveScroll: true });
  }
}

export async function navigateMessages(direction, options = {}) {
  if (!state.messages.length) return;
  const index = state.messages.findIndex((message) => message.id === state.selectedMessageId);
  let nextIndex;
  if (index < 0) nextIndex = direction > 0 ? 0 : state.messages.length - 1;
  else nextIndex = Math.min(state.messages.length - 1, Math.max(0, index + direction));
  const next = state.messages[nextIndex];
  if (!next) return;
  if (next.id !== state.selectedMessageId) {
    await openMessage(next.id);
  }
  const element = $(`.message-item[data-id="${CSS.escape(next.id)}"]`);
  if (element) {
    element.scrollIntoView({ block: 'nearest' });
    if (options.focus) element.focus({ preventScroll: true });
  }
}

function afterMessageRemoved(result, messageId) {
  const removedIndex = state.messages.findIndex((item) => item.id === messageId);
  if (removedIndex >= 0) {
    state.messages.splice(removedIndex, 1);
    state.total = Math.max(0, Number(state.total || 0) - 1);
  }
  if (result && result.account) {
    updateAccountConnection(result.account.id, { account: result.account });
  }
  if (!isUnified() && result && Array.isArray(result.folders) && result.account && result.account.id === state.selectedAccountId) {
    state.folders = result.folders;
  }
  state.remoteAllowed.delete(messageId);
  if (state.selectedMessageId === messageId) {
    state.selectedMessageId = null;
    state.detail = null;
    $('#app').classList.remove('reader-open');
  }
  renderRail();
  renderSidebar({ preserveScroll: true });
  renderMessageList({ preserveScroll: true });
  updateListCount();
  updateDocumentTitle();
  if (!state.selectedMessageId) {
    const fallback = state.messages[Math.min(removedIndex, state.messages.length - 1)];
    if (fallback) openMessage(fallback.id);
    else renderReaderEmpty();
  }
}

export async function archiveMessage(messageId, button = null) {
  if (!messageId) return;
  if (button) button.disabled = true;
  try {
    const result = await api(`/api/messages/${encodeURIComponent(messageId)}/archive`, {
      method: 'POST',
    });
    afterMessageRemoved(result, messageId);
    toast('邮件已归档', 'success');
  } catch (error) {
    toast(error.message || '归档失败', 'error', error.hint || '');
  } finally {
    if (button && button.isConnected) button.disabled = false;
  }
}

export async function deleteMessage(messageId, button = null) {
  if (!messageId) return;
  const detail = state.detail && state.detail.id === messageId
    ? state.detail
    : state.messages.find((item) => item.id === messageId);
  const currentFolderObj = (!isUnified() && detail)
    ? state.folders.find((item) => item.name === detail.folder)
    : null;
  const inTrash = Boolean(currentFolderObj && currentFolderObj.special_use === 'trash');

  let permanent = false;
  if (inTrash) {
    const confirmed = window.confirm('这封邮件已经在垃圾箱中，彻底删除后将无法恢复。\n\n确定要彻底删除吗？');
    if (!confirmed) return;
    permanent = true;
  }

  if (button) button.disabled = true;
  try {
    const result = await api(`/api/messages/${encodeURIComponent(messageId)}/delete`, {
      method: 'POST',
      body: { permanent },
    });
    afterMessageRemoved(result, messageId);
    toast(result.action === 'delete_permanent' ? '邮件已彻底删除' : '已移入垃圾箱', 'success');
  } catch (error) {
    if (!permanent && (error.code === 'trash_folder_missing' || error.code === 'confirm_permanent_delete')) {
      const promptMsg = error.code === 'trash_folder_missing'
        ? '该账户未找到可识别的垃圾箱文件夹，是否直接彻底删除这封邮件？（删除后无法恢复）'
        : '这封邮件位于垃圾箱内，彻底删除后无法恢复。确定彻底删除吗？';
      if (window.confirm(promptMsg)) {
        try {
          const forced = await api(`/api/messages/${encodeURIComponent(messageId)}/delete`, {
            method: 'POST',
            body: { permanent: true },
          });
          afterMessageRemoved(forced, messageId);
          toast('邮件已彻底删除', 'success');
          return;
        } catch (innerError) {
          toast(innerError.message || '彻底删除失败', 'error', innerError.hint || '');
          return;
        }
      }
      return;
    }
    toast(error.message || '删除失败', 'error', error.hint || '');
  } finally {
    if (button && button.isConnected) button.disabled = false;
  }
}

export async function openMoveMessageModal(messageId) {
  if (!messageId) return;
  const message = (state.detail && state.detail.id === messageId ? state.detail : null)
    || state.messages.find((item) => item.id === messageId);
  if (!message) return;
  let folders = [];
  if (!isUnified() && message.account_id === state.selectedAccountId && state.folders.length) {
    folders = state.folders;
  } else {
    try {
      const res = await api(`/api/accounts/${encodeURIComponent(message.account_id)}/folders`);
      folders = res.folders || [];
    } catch (error) {
      toast(error.message || '无法加载文件夹列表', 'error', error.hint || '');
      return;
    }
  }
  const candidates = folders
    .filter((folder) => folder.selectable !== false && folder.name !== message.folder)
    .sort(folderSort);
  if (!candidates.length) {
    toast('没有其他可移动的目标文件夹', 'info');
    return;
  }
  const optionsHtml = candidates.map((folder) => `
    <button class="move-folder-option" type="button" data-action="confirm-move-message"
      data-id="${esc(messageId)}" data-folder="${esc(folder.name)}">
      ${icon(folderIcon(folder))}
      <span>${esc(folderDisplayName(folder))}</span>
      <span class="move-folder-raw">${esc(folder.name)}</span>
    </button>`).join('');
  createModal({
    kicker: 'MOVE MESSAGE',
    title: '移动邮件到…',
    sub: message.subject || '(无主题)',
    className: 'compact',
    bodyHtml: `<div class="move-folder-list">${optionsHtml}</div>`,
    footerHtml: '<button class="button" type="button" data-action="close-modal">取消</button>',
  });
}

export async function moveMessageToFolder(messageId, targetFolder, button = null) {
  if (!messageId || !targetFolder) return;
  if (button) setButtonLoading(button, true, '移动中…');
  try {
    const result = await api(`/api/messages/${encodeURIComponent(messageId)}/move`, {
      method: 'POST',
      body: { folder: targetFolder },
    });
    closeModal({ force: true });
    afterMessageRemoved(result, messageId);
    toast(`已移动到「${targetFolder}」`, 'success');
  } catch (error) {
    if (button) setButtonLoading(button, false);
    toast(error.message || '移动失败', 'error', error.hint || '');
  }
}
