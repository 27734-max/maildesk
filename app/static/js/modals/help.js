import { helpContentHtml } from '../help-content.js';
import { ui } from '../state.js';
import { $, esc, icon } from '../utils.js';
import { createModal } from './modal.js';

export function openHelp(tab = 'qq') {
  const modal = createModal({
    kicker: 'GUIDE & PRIVACY',
    title: '配置指南与安全说明',
    sub: '一次性配置完成后，日常收信和回复都在本机完成。',
    className: 'wide',
    bodyHtml: '<div class="help-layout"><nav class="help-nav" id="helpNav"></nav><div class="help-content" id="helpContent"></div></div>',
    footerHtml: `<div class="footer-left">${icon('lock')}所有配置与邮件缓存只保存在本机</div><button class="button" type="button" data-action="close-modal">知道了</button>`,
  });
  ui.helpState = { tab };
  renderHelp(modal);
}

export function renderHelp(modal) {
  if (!ui.helpState || !modal) return;
  const tabs = [
    { id: 'qq', label: 'QQ / 网易', icon: 'inbox' },
    { id: 'gmail', label: 'Gmail', icon: 'mail' },
    { id: 'outlook', label: 'Outlook', icon: 'cloud' },
    { id: 'apple', label: 'iCloud / 自定义', icon: 'server' },
    { id: 'security', label: '安全与隐私', icon: 'shield' },
  ];
  const nav = $('#helpNav', modal.body);
  if (nav) {
    nav.innerHTML = tabs.map((item) => `
      <button class="${ui.helpState.tab === item.id ? 'active' : ''}" type="button" data-action="help-tab" data-tab="${item.id}">
        ${icon(item.icon)}${esc(item.label)}
      </button>`).join('');
  }
  const content = $('#helpContent', modal.body);
  if (content) content.innerHTML = helpContentHtml(ui.helpState.tab);
}
