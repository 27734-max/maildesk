import { api } from '../api.js';
import { state, ui } from '../state.js';
import {
  $,
  $$,
  accountById,
  addressDisplay,
  addressList,
  esc,
  fileTypeLabel,
  firstAddress,
  formatBytes,
  formatFullDate,
  icon,
  safeColor,
  setButtonLoading,
  toast,
} from '../utils.js';
import { syncCurrentFolder } from '../views/sync.js';
import { openAddAccount } from './add-account.js';
import { closeModal, createModal, isComposeDirty } from './modal.js';

export function joinAddressValue(addresses) {
  return (addresses || []).map((address) => address.email).filter(Boolean).join(', ');
}

export function replyRecipient(detail, account) {
  if (!detail) return [];
  const mine = (detail.from || []).some((address) => String(address.email).toLowerCase() === String(account.email).toLowerCase());
  if (mine) return detail.to || [];
  if (detail.reply_to && detail.reply_to.length) return detail.reply_to;
  return detail.from || [];
}

export function replyAllRecipients(detail, account) {
  if (!detail) return { to: [], cc: [] };
  const own = String((account && account.email) || '').trim().toLowerCase();
  const seen = new Set();
  const to = [];
  const primary = replyRecipient(detail, account);
  for (const addr of primary) {
    const email = String((addr && addr.email) || '').trim();
    const key = email.toLowerCase();
    if (!email || key === own || seen.has(key)) continue;
    seen.add(key);
    to.push(addr);
  }
  if (!to.length && primary.length) {
    for (const addr of primary) {
      const email = String((addr && addr.email) || '').trim();
      const key = email.toLowerCase();
      if (!email || seen.has(key)) continue;
      seen.add(key);
      to.push(addr);
    }
  }
  const cc = [];
  for (const list of [detail.to || [], detail.cc || []]) {
    for (const addr of list) {
      const email = String((addr && addr.email) || '').trim();
      const key = email.toLowerCase();
      if (!email || key === own || seen.has(key)) continue;
      seen.add(key);
      cc.push(addr);
    }
  }
  return { to, cc };
}

export function composeDraftKey(accountId, mode, refId = '') {
  return `maildesk.draft:${accountId || 'default'}:${mode || 'new'}${refId ? `:${refId}` : ''}`;
}

export function loadComposeDraft(key) {
  if (!key) return null;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return null;
    return parsed;
  } catch {
    return null;
  }
}

export function saveComposeDraftNow() {
  const compose = ui.activeCompose;
  if (!compose || !compose.draftKey || compose.sending) return;
  if (!isComposeDirty()) {
    return;
  }
  const payload = {
    to: $('#composeTo') ? $('#composeTo').value : '',
    cc: $('#composeCc') ? $('#composeCc').value : '',
    bcc: $('#composeBcc') ? $('#composeBcc').value : '',
    subject: $('#composeSubject') ? $('#composeSubject').value : '',
    body: $('#composeBody') ? $('#composeBody').value : '',
    updatedAt: Date.now(),
  };
  try {
    localStorage.setItem(compose.draftKey, JSON.stringify(payload));
  } catch {
    // Ignore storage quota errors.
  }
}

export function scheduleSaveComposeDraft() {
  if (!ui.activeCompose || !ui.activeCompose.draftKey) return;
  clearTimeout(ui.draftTimer);
  ui.draftTimer = setTimeout(() => {
    saveComposeDraftNow();
  }, 600);
}

export function clearComposeDraft(compose = ui.activeCompose) {
  clearTimeout(ui.draftTimer);
  if (compose && compose.draftKey) {
    try { localStorage.removeItem(compose.draftKey); } catch { /* ignore */ }
  }
}

export function restoreComposeDraft() {
  const compose = ui.activeCompose;
  if (!compose || !compose.savedDraft) return;
  const draft = compose.savedDraft;
  if ($('#composeTo')) $('#composeTo').value = draft.to || '';
  if ($('#composeCc')) $('#composeCc').value = draft.cc || '';
  if ($('#composeBcc')) $('#composeBcc').value = draft.bcc || '';
  if ($('#composeSubject')) $('#composeSubject').value = draft.subject || '';
  if ($('#composeBody')) $('#composeBody').value = draft.body || '';
  if (draft.cc || draft.bcc) {
    const ccRow = $('#composeCcRow');
    const bccRow = $('#composeBccRow');
    if (ccRow) ccRow.classList.remove('hidden-field');
    if (bccRow) bccRow.classList.remove('hidden-field');
  }
  compose.savedDraft = null;
  const banner = $('#composeDraftBanner');
  if (banner) banner.remove();
  toast('已恢复本地草稿', 'success');
}

export function discardComposeDraft() {
  const compose = ui.activeCompose;
  if (!compose) return;
  clearComposeDraft(compose);
  compose.savedDraft = null;
  const banner = $('#composeDraftBanner');
  if (banner) banner.remove();
  toast('已丢弃旧草稿', 'info');
}

export function quotedText(detail) {
  const body = String(detail.body_text || '').trim();
  const truncated = body.length > 18000 ? `${body.slice(0, 18000)}\n…（引用内容过长，已截断）` : body;
  return truncated.split('\n').map((line) => `> ${line}`).join('\n');
}

export function signatureBlock(account) {
  if (!account || !account.signature) return '';
  return `\n\n-- \n${account.signature}`;
}

function replaceComposeSignature(bodyEl, prevAccount, nextAccount) {
  if (!bodyEl || !ui.activeCompose) return;
  const oldSig = signatureBlock(prevAccount);
  const newSig = signatureBlock(nextAccount);
  if (oldSig === newSig) return;
  const current = bodyEl.value;
  const wasUntouched = current === (ui.activeCompose.initialBody || '');
  let updated = current;
  if (oldSig && current.endsWith(oldSig)) {
    updated = current.slice(0, current.length - oldSig.length) + newSig;
  } else if (!oldSig && newSig && !current.includes(newSig)) {
    updated = `${current}${newSig}`;
  }
  if (updated !== current) {
    bodyEl.value = updated;
    if (wasUntouched) {
      ui.activeCompose.initialBody = updated;
    }
  }
}

export function openCompose(mode, detail = null) {
  if (!state.accounts.length) {
    toast('请先连接一个邮箱', 'warn');
    openAddAccount();
    return;
  }
  const isReply = mode === 'reply' || mode === 'reply-all';
  let account = null;
  if (isReply && detail) {
    account = accountById(detail.account_id);
  }
  if (!account) account = accountById(state.selectedAccountId) || state.accounts[0];
  if (!account) return;

  let toValue = '';
  let ccValue = '';
  let subjectValue = '';
  let bodyValue = '';
  let replyToId = '';
  let forwardFromId = '';
  let forwardAttachments = [];
  let lockedAccount = false;

  if (detail && (isReply || mode === 'forward')) {
    const sender = firstAddress(detail.from) || { name: '', email: '' };
    if (isReply) {
      if (mode === 'reply-all') {
        const recipients = replyAllRecipients(detail, account);
        toValue = joinAddressValue(recipients.to);
        ccValue = joinAddressValue(recipients.cc);
      } else {
        toValue = joinAddressValue(replyRecipient(detail, account));
      }
      subjectValue = /^\s*(re|回复)\s*:/i.test(detail.subject || '') ? detail.subject : `Re: ${detail.subject || ''}`;
      bodyValue = `\n\n${signatureBlock(account)}\n\n在 ${formatFullDate(detail.date_ts)}，${sender.name ? `${sender.name} ` : ''}<${sender.email || ''}> 写道：\n${quotedText(detail)}`;
      replyToId = detail.id;
      lockedAccount = true;
    } else {
      subjectValue = /^\s*(fwd|转发)\s*:/i.test(detail.subject || '') ? detail.subject : `Fwd: ${detail.subject || ''}`;
      const header = [
        '---------- 转发邮件 ----------',
        `发件人: ${addressDisplay(sender)}`,
        `日期: ${formatFullDate(detail.date_ts)}`,
        `收件人: ${addressList(detail.to) || '（无）'}`,
        detail.cc && detail.cc.length ? `抄送: ${addressList(detail.cc)}` : '',
        `主题: ${detail.subject || ''}`,
        '',
        String(detail.body_text || '').slice(0, 30000),
      ].filter((line) => line !== '').join('\n');
      bodyValue = `\n\n${header}`;
      forwardFromId = detail.id;
      forwardAttachments = Array.isArray(detail.attachments) ? detail.attachments : [];
    }
  } else {
    bodyValue = signatureBlock(account);
  }

  const refId = detail ? detail.id : '';
  const draftKey = composeDraftKey(account.id, mode, refId);
  const savedDraft = loadComposeDraft(draftKey);
  const hasSavedDraft = Boolean(
    savedDraft
    && (
      (savedDraft.to || '') !== toValue
      || (savedDraft.cc || '') !== ccValue
      || (savedDraft.bcc || '') !== ''
      || (savedDraft.subject || '') !== subjectValue
      || (savedDraft.body || '') !== bodyValue
    ),
  );
  const draftTime = savedDraft && savedDraft.updatedAt
    ? new Date(savedDraft.updatedAt).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
    : '';
  const draftBannerHtml = hasSavedDraft
    ? `<div class="compose-draft-banner" id="composeDraftBanner">
         <span class="draft-banner-text">发现本地自动保存的草稿${draftTime ? `（${esc(draftTime)}）` : ''}</span>
         <button class="button small primary" type="button" data-action="restore-draft">恢复草稿</button>
         <button class="button small ghost" type="button" data-action="discard-draft">丢弃</button>
       </div>`
    : '';

  const forwardAttachmentsHtml = forwardAttachments.length
    ? `<div class="compose-forward-attachments" id="composeForwardAttachments">
         <div class="compose-forward-title">${icon('paperclip')}携带原邮件附件（勾选要一起转发的文件）</div>
         <div class="compose-forward-list">
           ${forwardAttachments.map((att) => `
             <label class="forward-att-item">
               <input type="checkbox" class="forward-att-checkbox" value="${Number(att.index)}" checked>
               <span>${esc(att.filename || `附件 ${Number(att.index) + 1}`)}</span>
               <span class="forward-att-size">${esc(formatBytes(att.size))}</span>
             </label>`).join('')}
         </div>
       </div>`
    : '';

  const placeholder = mode === 'reply-all'
    ? '在这里写下回复给所有人的内容…'
    : (mode === 'reply'
      ? '在这里写下你的回复…'
      : (mode === 'forward' ? '添加转发附言（可选）…' : '在这里写下邮件正文…'));

  const showCcInit = Boolean(ccValue);
  const accountOptions = state.accounts.map((item) => `
    <option value="${esc(item.id)}" ${item.id === account.id ? 'selected' : ''}>${esc(item.display_name)} · ${esc(item.email)}</option>`).join('');
  const kickerMap = { reply: 'REPLY', 'reply-all': 'REPLY ALL', forward: 'FORWARD', new: 'NEW MESSAGE' };
  const titleMap = { reply: '回复邮件', 'reply-all': '全部回复', forward: '转发邮件', new: '写邮件' };
  const modal = createModal({
    kicker: kickerMap[mode] || 'NEW MESSAGE',
    title: titleMap[mode] || '写邮件',
    className: 'compose',
    bodyHtml: `
      <div class="compose-body">
        ${draftBannerHtml}
        <div class="compose-meta">
          <div class="compose-field">
            <label>发件人</label>
            ${lockedAccount
              ? `<span class="compose-account-chip" style="--chip-color:${safeColor(account.color)}"><i></i>${esc(account.email)}</span>`
              : `<select id="composeAccount">${accountOptions}</select>`}
          </div>
          <div class="compose-field">
            <label>收件人</label>
            <input id="composeTo" type="text" autocomplete="off" placeholder="name@example.com" value="${esc(toValue)}">
            <button class="compose-cc-toggle" type="button" data-action="toggle-cc">抄送 / 密送</button>
          </div>
          <div class="compose-field ${showCcInit ? '' : 'hidden-field'}" id="composeCcRow">
            <label>抄送</label>
            <input id="composeCc" type="text" autocomplete="off" placeholder="可选" value="${esc(ccValue)}">
          </div>
          <div class="compose-field ${showCcInit ? '' : 'hidden-field'}" id="composeBccRow">
            <label>密送</label>
            <input id="composeBcc" type="text" autocomplete="off" placeholder="可选">
          </div>
          <div class="compose-field">
            <label>主题</label>
            <input id="composeSubject" class="compose-subject" type="text" autocomplete="off" placeholder="邮件主题" value="${esc(subjectValue)}">
          </div>
        </div>
        <div class="compose-editor-wrap">
          <textarea id="composeBody" class="compose-editor" spellcheck="true" placeholder="${esc(placeholder)}"></textarea>
        </div>
        ${forwardAttachmentsHtml}
        <div class="compose-attachments" id="composeAttachments"></div>
        <div id="composeError"></div>
      </div>`,
    footerHtml: `
      <button class="attach-button" type="button" data-action="attach-file" title="添加附件" aria-label="添加附件">${icon('paperclip')}</button>
      <input type="file" id="composeFiles" multiple hidden>
      <span class="compose-note">${icon('shield')}自动保存草稿 · Ctrl + Enter 发送</span>
      <button class="button" type="button" data-action="close-modal">取消</button>
      <button class="button primary" type="button" data-action="send-compose" id="composeSend">发送</button>`,
  });
  ui.activeCompose = {
    modal,
    mode,
    accountId: account.id,
    replyToId,
    forwardFromId,
    forwardAttachments,
    draftKey,
    savedDraft: hasSavedDraft ? savedDraft : null,
    flushDraft: saveComposeDraftNow,
    files: [],
    lockedAccount,
    initialBody: bodyValue,
    initialTo: toValue,
    initialCc: ccValue,
    initialSubject: subjectValue,
  };
  const body = $('#composeBody');
  if (body) {
    body.value = bodyValue;
    setTimeout(() => {
      body.focus();
      body.setSelectionRange(0, 0);
    }, 60);
  }
  const fileInput = $('#composeFiles');
  if (fileInput) {
    fileInput.addEventListener('change', () => {
      addComposeFiles(Array.from(fileInput.files || []));
      fileInput.value = '';
    });
  }
  const accountSelect = $('#composeAccount');
  if (accountSelect) {
    accountSelect.addEventListener('change', () => {
      if (!ui.activeCompose) return;
      const prevAccount = accountById(ui.activeCompose.accountId);
      ui.activeCompose.accountId = accountSelect.value;
      ui.activeCompose.draftKey = composeDraftKey(ui.activeCompose.accountId, ui.activeCompose.mode, refId);
      const nextAccount = accountById(ui.activeCompose.accountId);
      if (ui.activeCompose.mode === 'new') {
        replaceComposeSignature($('#composeBody'), prevAccount, nextAccount);
      }
      scheduleSaveComposeDraft();
    });
  }
}

export function addComposeFiles(files) {
  if (!ui.activeCompose) return;
  if (!files.length) return;
  const existing = ui.activeCompose.files;
  const checkedForward = $$('.forward-att-checkbox:checked').length;
  if (existing.length + files.length + checkedForward > 10) {
    toast('附件最多 10 个', 'warn');
    return;
  }
  let total = existing.reduce((sum, file) => sum + file.size, 0);
  for (const file of files) {
    if (total + file.size > 20 * 1024 * 1024) {
      toast('附件总大小不能超过 20 MB', 'warn');
      break;
    }
    existing.push(file);
    total += file.size;
  }
  renderComposeFiles();
}

export function renderComposeFiles() {
  if (!ui.activeCompose) return;
  const container = $('#composeAttachments');
  if (!container) return;
  container.innerHTML = ui.activeCompose.files.map((file, index) => `
    <span class="compose-attachment">
      <span class="file-type">${esc(fileTypeLabel(file.name, file.type))}</span>
      <span class="file-name" title="${esc(file.name)}">${esc(file.name)}</span>
      <button class="remove-file" type="button" data-action="remove-compose-file" data-index="${index}" aria-label="移除附件">${icon('close')}</button>
    </span>`).join('');
}

export async function sendCompose() {
  if (!ui.activeCompose || ui.activeCompose.sending) return;
  const to = $('#composeTo') ? $('#composeTo').value.trim() : '';
  const cc = $('#composeCc') ? $('#composeCc').value.trim() : '';
  const bcc = $('#composeBcc') ? $('#composeBcc').value.trim() : '';
  const subject = $('#composeSubject') ? $('#composeSubject').value.trim() : '';
  const text = $('#composeBody') ? $('#composeBody').value : '';
  if (!to && !cc && !bcc) {
    showComposeError('请填写至少一个收件人。');
    return;
  }
  if (!text.trim()) {
    showComposeError('邮件正文不能为空。');
    return;
  }
  const forwardIndices = $$('.forward-att-checkbox:checked').map((box) => box.value).filter((val) => val !== '');
  if (forwardIndices.length + ui.activeCompose.files.length > 10) {
    showComposeError('附件总数不能超过 10 个。');
    return;
  }
  clearComposeError();
  ui.activeCompose.sending = true;
  const button = $('#composeSend');
  setButtonLoading(button, true, '正在发送…');
  try {
    const form = new FormData();
    form.append('account_id', ui.activeCompose.accountId);
    form.append('to', to);
    form.append('cc', cc);
    form.append('bcc', bcc);
    form.append('subject', subject);
    form.append('text', text);
    form.append('reply_to_message_id', ui.activeCompose.replyToId || '');
    if (ui.activeCompose.forwardFromId && forwardIndices.length) {
      form.append('forward_from_message_id', ui.activeCompose.forwardFromId);
      form.append('forward_attachment_indices', forwardIndices.join(','));
    }
    for (const file of ui.activeCompose.files) form.append('attachments', file, file.name);
    const result = await api('/api/send', { method: 'POST', body: form });
    clearComposeDraft(ui.activeCompose);
    closeModal({ force: true });
    if (result.warning) toast(result.warning, 'warn');
    else toast('邮件已发送', 'success');
    if (state.folder && /sent/i.test(state.folder)) {
      await syncCurrentFolder({ silent: true });
    }
  } catch (error) {
    showComposeError(`${error.message}${error.hint ? `\n${error.hint}` : ''}`);
    setButtonLoading(button, false);
  } finally {
    if (ui.activeCompose) ui.activeCompose.sending = false;
  }
}

export function showComposeError(message) {
  const container = $('#composeError');
  if (!container) return;
  container.innerHTML = `<div class="alert-box error compose-error">${icon('alert')}<div>${esc(message)}</div></div>`;
}

export function clearComposeError() {
  const container = $('#composeError');
  if (container) container.innerHTML = '';
}
