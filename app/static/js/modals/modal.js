import { state, ui } from '../state.js';
import { $, $$, esc, icon } from '../utils.js';

export function isComposeDirty() {
  const compose = ui.activeCompose;
  if (!compose) return false;
  const to = $('#composeTo') ? $('#composeTo').value : (compose.initialTo || '');
  const cc = $('#composeCc') ? $('#composeCc').value : (compose.initialCc || '');
  const bcc = $('#composeBcc') ? $('#composeBcc').value : '';
  const subject = $('#composeSubject') ? $('#composeSubject').value : (compose.initialSubject || '');
  const body = $('#composeBody') ? $('#composeBody').value : (compose.initialBody || '');
  return (
    to !== (compose.initialTo || '')
    || cc !== (compose.initialCc || '')
    || bcc !== ''
    || subject !== (compose.initialSubject || '')
    || body !== (compose.initialBody || '')
    || (Array.isArray(compose.files) && compose.files.length > 0)
  );
}

export function createModal({ kicker = '', title = '', sub = '', bodyHtml = '', footerHtml = '', className = '', onClose = null, focus = true }) {
  closeModal({ force: true });
  ui.previousFocus = document.activeElement;
  const root = $('#modalRoot');
  root.innerHTML = `
    <div class="modal-backdrop" data-action="close-modal"></div>
    <div class="modal ${esc(className)}" role="dialog" aria-modal="true" aria-labelledby="modalTitle" aria-describedby="${sub ? 'modalSub' : 'modalTitle'}">
      <header class="modal-header">
        <div class="modal-header-text">
          ${kicker ? `<div class="modal-kicker">${esc(kicker)}</div>` : ''}
          <h2 class="modal-title" id="modalTitle">${esc(title)}</h2>
          ${sub ? `<div class="modal-sub" id="modalSub">${esc(sub)}</div>` : ''}
        </div>
        <button class="modal-close" type="button" data-action="close-modal" aria-label="关闭">${icon('close')}</button>
      </header>
      <div class="modal-body" id="modalBody">${bodyHtml}</div>
      <footer class="modal-footer" id="modalFooter" ${footerHtml ? '' : 'hidden'}>${footerHtml}</footer>
    </div>`;
  root.classList.add('active');
  state.modalOpen = true;
  ui.activeModal = {
    root,
    modal: $('.modal', root),
    body: $('#modalBody', root),
    footer: $('#modalFooter', root),
    onClose,
    close: closeModal,
  };
  if (focus) {
    setTimeout(() => {
      const target = root.querySelector('input:not([type="hidden"]), textarea, select, button.primary');
      if (target) target.focus();
    }, 60);
  }
  return ui.activeModal;
}

export function closeModal(options = {}) {
  const force = Boolean(options && options.force);
  if (!force && ui.activeCompose) {
    if (ui.activeCompose.sending) return false;
    if (isComposeDirty()) {
      const confirmed = window.confirm('当前邮件草稿尚未发送（内容已自动保存在本地，下次打开可恢复），确定关闭吗？');
      if (!confirmed) return false;
      if (typeof ui.activeCompose.flushDraft === 'function') {
        ui.activeCompose.flushDraft();
      }
    }
  }
  clearTimeout(ui.draftTimer);
  if (ui.addState) ui.addState.pollEpoch += 1;
  const modal = ui.activeModal;
  if (modal && typeof modal.onClose === 'function') {
    try { modal.onClose(); } catch { /* ignore */ }
  }
  const root = $('#modalRoot');
  if (root) {
    root.innerHTML = '';
    root.classList.remove('active');
  }
  state.modalOpen = false;
  ui.activeModal = null;
  ui.activeCompose = null;
  ui.activeSettings = null;
  ui.helpState = null;
  ui.addState = null;
  if (ui.previousFocus && typeof ui.previousFocus.focus === 'function') {
    try { ui.previousFocus.focus(); } catch { /* ignore */ }
  }
  ui.previousFocus = null;
  return true;
}

export function trapModalFocus(event) {
  if (!ui.activeModal) return;
  const focusables = $$('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])', ui.activeModal.modal)
    .filter((element) => !element.disabled && !element.hidden && element.offsetParent !== null);
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
