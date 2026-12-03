import { state } from '../state.js';
import {
  $,
  esc,
  icon,
  providerByKey,
  providerOrdered,
  providerStripName,
  reportDesktopTrayState,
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
  const gmail = providerByKey('gmail');
  const outlook = providerByKey('outlook');
  const qq = providerByKey('qq');
  const netease = providerByKey('163');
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
        <div class="eyebrow">LOCAL-FIRST MAIL CLIENT</div>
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
        <div class="visual-orbit"></div>
        <div class="floating-accounts">
          <div class="floating-avatar-stack">
            <span class="floating-avatar" style="background:${safeColor(gmail.color)}">G</span>
            <span class="floating-avatar" style="background:${safeColor(outlook.color)}">O</span>
            <span class="floating-avatar" style="background:${safeColor(qq.color)}">Q</span>
            <span class="floating-avatar" style="background:${safeColor(netease.color)}">163</span>
          </div>
          <div class="floating-text"><strong>4 个邮箱</strong><span>已在这台电脑连接</span></div>
          <span class="floating-check">${icon('check')}</span>
        </div>
        <div class="preview-window">
          <div class="preview-chrome">
            <span class="preview-dot"></span><span class="preview-dot"></span><span class="preview-dot"></span>
            <span class="preview-title">MAILDESK · INBOX</span>
          </div>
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
                <span class="preview-list-sub">Today</span>
              </div>
              <div class="preview-mail active">
                <span class="preview-avatar" style="--av:#0e6b5b">L</span>
                <div><div class="preview-line dark"></div><div class="preview-line"></div><div class="preview-line tiny"></div></div>
              </div>
              <div class="preview-mail">
                <span class="preview-avatar" style="--av:#c4633f">A</span>
                <div><div class="preview-line dark"></div><div class="preview-line short"></div><div class="preview-line tiny"></div></div>
              </div>
              <div class="preview-mail">
                <span class="preview-avatar">J</span>
                <div><div class="preview-line dark"></div><div class="preview-line"></div><div class="preview-line tiny"></div></div>
              </div>
              <div class="preview-mail">
                <span class="preview-avatar">K</span>
                <div><div class="preview-line dark"></div><div class="preview-line short"></div><div class="preview-line tiny"></div></div>
              </div>
            </div>
          </div>
        </div>
        <div class="preview-compose">
          <div class="line"></div><div class="line"></div><div class="line short"></div>
          <span class="send-pill"><i></i>直接回复</span>
        </div>
        <div class="floating-note">
          <div class="note-label">PRIVATE BY DEFAULT</div>
          <p>邮件留在这台电脑上。</p>
        </div>
      </section>
    </main>`;
}
