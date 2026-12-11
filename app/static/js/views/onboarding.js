import { state } from '../state.js';
import {
  $,
  esc,
  icon,
  providerOrdered,
  providerStripName,
  reportDesktopTheme,
  reportDesktopTrayState,
  resolveTheme,
  safeColor,
} from '../utils.js';
import { renderRail } from './sidebar.js';

export function applyBootstrapData(data) {
  state.accounts = Array.isArray(data.accounts) ? data.accounts : [];
  state.providers = Array.isArray(data.providers) && data.providers.length ? data.providers : state.providers;
  state.oauth = data.oauth || {};
  state.version = data.version || state.version;
  state.dataDir = data.data_dir || '';
  state.desktop = Boolean(data.desktop);
  if (state.desktop) reportDesktopTheme(resolveTheme());
  renderRail();
  updateDocumentTitle();
}

export function renderBootSplash() {
  const onboarding = $('#onboarding');
  onboarding.hidden = false;
  onboarding.innerHTML = `
    <div class="boot-splash">
      <div class="brand-glyph">M</div>
      <div class="boot-wordmark">MailDesk <span>邮枢</span></div>
      <div class="loading-label"><span class="spinner"></span>正在打开你的邮箱…</div>
    </div>`;
}

export function renderFatal(error) {
  const onboarding = $('#onboarding');
  onboarding.hidden = false;
  onboarding.innerHTML = `
    <div class="boot-splash">
      <div class="fatal-mark">${icon('alert')}</div>
      <h1>暂时无法打开 MailDesk</h1>
      <p>${esc(error.message || '未知错误')}${error.hint ? `<br>${esc(error.hint)}` : ''}</p>
      <button class="primary-button" type="button" data-action="retry-bootstrap">${icon('refresh')}重新加载</button>
    </div>`;
}

export function showApp() {
  $('#onboarding').hidden = true;
  $('#app').hidden = false;
  renderRail();
}

export function showOnboarding() {
  $('#app').hidden = true;
  renderRail();
  renderOnboarding();
  updateDocumentTitle();
}

export function updateDocumentTitle() {
  const unread = state.accounts.reduce((sum, account) => sum + Number(account.total_unread || 0), 0);
  document.title = unread ? `(${unread}) MailDesk · 邮枢` : 'MailDesk · 邮枢';
  reportDesktopTrayState({ unread });
}

export function renderOnboarding() {
  const onboarding = $('#onboarding');
  onboarding.hidden = false;
  const providers = providerOrdered();
  const strip = providers.map((provider) => `
    <span class="provider-dot"><i style="--dot:${safeColor(provider.color)}"></i>${esc(providerStripName(provider))}</span>
  `).join('<span class="provider-sep"></span>');
  onboarding.innerHTML = `
    <header class="onboarding-header">
      <div class="onboarding-brand">
        <span class="brand-glyph">M</span>
        <span class="wordmark">MailDesk <span class="cn">邮枢</span></span>
      </div>
      <div class="onboarding-header-actions">
        <button class="header-link" type="button" data-action="open-help">${icon('help')}配置指南</button>
        <span class="local-pill">${icon('lock')}本地运行 · 无云端中转</span>
      </div>
    </header>
    <main class="onboarding-main">
      <section class="hero">
        <h1>把 Gmail、QQ、<br>网易和 Outlook，<br>收进<span class="accent-word">一个窗口</span>。</h1>
        <p class="hero-lede">
          在一处查看、搜索和回复所有邮箱。邮件从你的电脑直接连接邮箱服务商，
          <strong>不经过任何第三方中转服务器</strong>，凭据由 Windows 加密保存。
        </p>
        <div class="hero-actions">
          <button class="primary-button" type="button" data-action="open-add-account">
            ${icon('plus')}连接我的邮箱
          </button>
          <button class="secondary-button" type="button" data-action="open-help">
            ${icon('help')}查看配置步骤
          </button>
        </div>
        <div class="hero-features">
          <span class="hero-feature"><span class="feature-check">${icon('check')}</span>IMAP 实时同步</span>
          <span class="hero-feature"><span class="feature-check">${icon('check')}</span>直接回复与发送附件</span>
          <span class="hero-feature"><span class="feature-check">${icon('check')}</span>多账户本地缓存</span>
        </div>
        <div class="provider-strip">
          <span class="strip-label">支持</span>
          <div class="provider-dots">${strip}</div>
        </div>
      </section>
      <section class="hero-visual" aria-hidden="true">
        <div class="preview-deck">
        <div class="preview-window">
          <div class="preview-chrome"><strong>MailDesk</strong><span>统一邮箱 · 预览</span></div>
          <div class="preview-body">
            <div class="preview-nav">
              <span class="preview-account">M</span>
              <div class="preview-nav-item active"><i></i>收件箱</div>
              <div class="preview-nav-item"><i></i>已发送</div>
              <div class="preview-nav-item"><i></i>草稿</div>
              <div class="preview-nav-item"><i></i>归档</div>
            </div>
            <div class="preview-list">
              <div class="preview-list-header">
                <span class="preview-list-title">收件箱</span>
                <span class="preview-list-sub">今天</span>
              </div>
              <div class="preview-mail active"><span class="preview-avatar">L</span><div><strong>林禾</strong><span>周五的设计校样</span></div></div>
              <div class="preview-mail"><span class="preview-avatar">A</span><div><strong>Alex</strong><span>会议纪要与下一步</span></div></div>
              <div class="preview-mail"><span class="preview-avatar">J</span><div><strong>江宜</strong><span>已收到你的附件</span></div></div>
              <div class="preview-mail"><span class="preview-avatar">K</span><div><strong>工作室</strong><span>下周日程确认</span></div></div>
            </div>
          </div>
        </div>
        </div>
        <span class="deck-caption">${icon('lock')}凭据由 Windows 本地加密</span>
      </section>
    </main>`;
}
