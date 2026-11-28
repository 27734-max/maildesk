(() => {
  'use strict';

  const TOKEN = (document.querySelector('meta[name="maildesk-token"]') || {}).content || '';
  const APP_VERSION = (document.querySelector('meta[name="maildesk-version"]') || {}).content || '1.0.0';
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const state = {
    accounts: [],
    providers: [],
    oauth: {},
    version: APP_VERSION,
    dataDir: '',
    desktop: false,
    unreadTotal: 0,
    statusChecking: false,
    selectedAccountId: null,
    folders: [],
    folder: 'INBOX',
    messages: [],
    total: 0,
    selectedMessageId: null,
    detail: null,
    query: '',
    filter: 'all',
    listLoading: false,
    listError: null,
    syncing: false,
    openRequest: 0,
    accountEpoch: 0,
    folderEpoch: 0,
    listEpoch: 0,
    autoSynced: new Set(),
    historyExhausted: new Set(),
    remoteAllowed: new Set(),
    allowRemote: false,
    modalOpen: false,
  };

  let activeModal = null;
  let activeCompose = null;
  let activeSettings = null;
  let addState = null;
  let helpState = null;
  let oauthPollEpoch = 0;
  let searchTimer = null;
  let autoSyncTimer = null;
  let previousFocus = null;
  let eventsBound = false;

  const PROVIDER_ORDER = ['gmail', 'outlook', 'qq', '163', '126', 'icloud', 'custom'];
  const FOLDER_ORDER = ['inbox', 'flagged', 'drafts', 'sent', 'archive', 'all', 'junk', 'trash'];
  const UNIFIED_ID = '__unified__';
  const AVATAR_PALETTES = [
    ['#e2f1ea', '#2f6b58'],
    ['#faeae5', '#9a5441'],
    ['#e8eef8', '#46648e'],
    ['#efeaf8', '#6b5797'],
    ['#eaf0f2', '#506c76'],
    ['#e4f0f2', '#346975'],
    ['#f5e9ee', '#92536a'],
    ['#e8f0e3', '#597243'],
  ];

  class ApiError extends Error {
    constructor(message, { code = 'error', hint = '', status = 0 } = {}) {
      super(message);
      this.name = 'ApiError';
      this.code = code;
      this.hint = hint;
      this.status = status;
    }
  }

  // ------------------------------------------------------------------
  // Utilities
  // ------------------------------------------------------------------

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (char) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[char]));
  }

  function safeColor(value, fallback = '#0e6b5b') {
    return /^#[0-9a-f]{6}$/i.test(String(value || '')) ? value : fallback;
  }

  function icon(name, extra = '') {
    return `<svg class="icon ${extra}" aria-hidden="true"><use href="#i-${esc(name)}"></use></svg>`;
  }

  function hashString(value) {
    let hash = 0;
    const text = String(value || '');
    for (let i = 0; i < text.length; i += 1) {
      hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
    }
    return Math.abs(hash);
  }

  function initials(value) {
    const text = String(value || '').trim();
    if (!text) return '?';
    if (/[\u3400-\u9fff]/.test(text)) return text.slice(0, 1);
    const parts = text.replace(/@.*$/, '').split(/[\s._-]+/).filter(Boolean);
    if (!parts.length) return '?';
    return (parts[0][0] + (parts[1] ? parts[1][0] : '')).toUpperCase().slice(0, 2);
  }

  function avatarStyle(seed) {
    const palette = AVATAR_PALETTES[hashString(seed) % AVATAR_PALETTES.length];
    return `--avatar-bg:${palette[0]};--avatar-ink:${palette[1]}`;
  }

  function firstAddress(addresses) {
    return Array.isArray(addresses) && addresses.length ? addresses[0] : null;
  }

  function senderName(message) {
    const first = firstAddress(message && message.from);
    if (!first) return '未知发件人';
    return first.name || (first.email ? first.email.split('@')[0] : '未知发件人');
  }

  function addressDisplay(address) {
    if (!address) return '';
    return address.name ? `${address.name} <${address.email}>` : (address.email || '');
  }

  function addressList(addresses) {
    if (!Array.isArray(addresses) || !addresses.length) return '';
    return addresses.map(addressDisplay).join('，');
  }

  function accountById(id) {
    return state.accounts.find((account) => account.id === id) || null;
  }

  function isUnified() {
    return state.selectedAccountId === UNIFIED_ID;
  }

  function unifiedUnread() {
    return state.accounts.reduce((sum, account) => sum + Number(account.inbox_unread || 0), 0);
  }

  function connectionState(account) {
    if (!account) {
      return { key: 'unknown', label: '尚未验证', detail: '邮箱连接状态未知。' };
    }
    if (account.connection_status) {
      return {
        key: account.connection_status,
        label: account.connection_label || (account.connection_status === 'online' ? '连接正常' : account.connection_status === 'error' ? '连接异常' : '尚未验证'),
        detail: account.connection_detail || account.sync_error || '',
      };
    }
    if (account.sync_error) {
      return { key: 'error', label: '连接异常', detail: account.sync_error };
    }
    if (account.last_sync_at) {
      return { key: 'online', label: '连接正常', detail: '凭据有效，可正常收发邮件。' };
    }
    return { key: 'unknown', label: '尚未验证', detail: '添加后还没有完成首次同步，点击可检测连接。' };
  }

  function updateAccountConnection(accountId, { error = null, account = null } = {}) {
    const index = state.accounts.findIndex((item) => item.id === accountId);
    if (index < 0) return;
    if (account) {
      state.accounts[index] = { ...state.accounts[index], ...account };
      return;
    }
    const current = state.accounts[index];
    if (error) {
      state.accounts[index] = {
        ...current,
        sync_error: error.message || String(error),
        connection_status: 'error',
        connection_label: '连接异常',
        connection_detail: error.message || String(error),
      };
    } else {
      state.accounts[index] = {
        ...current,
        sync_error: null,
        last_sync_at: new Date().toISOString(),
        connection_status: 'online',
        connection_label: '连接正常',
        connection_detail: '凭据有效，可正常收发邮件。',
      };
    }
  }

  function providerByKey(key) {
    return state.providers.find((provider) => provider.key === key) || {
      key: key || 'custom', label: key || '邮箱', short: 'MAIL', color: '#0e6b5b',
      auth_modes: ['password'], default_auth: 'password', help: 'custom',
    };
  }

  function providerOrdered() {
    return PROVIDER_ORDER.map(providerByKey).filter(Boolean);
  }

  function providerBadge(providerKey, size = '') {
    const provider = providerByKey(providerKey);
    return `<span class="provider-badge ${size}" style="--provider-color:${safeColor(provider.color)}">${esc(provider.short)}</span>`;
  }

  function providerStripName(provider) {
    return {
      gmail: 'Gmail',
      outlook: 'Outlook',
      qq: 'QQ',
      163: '163',
      126: '126',
      icloud: 'iCloud',
      custom: '自定义 IMAP',
    }[provider.key] || provider.short;
  }

  function formatListDate(timestamp) {
    if (!timestamp) return '';
    const date = new Date(timestamp * 1000);
    const now = new Date();
    const sameDay = date.toDateString() === now.toDateString();
    if (sameDay) {
      return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
    }
    if (date.getFullYear() === now.getFullYear()) {
      return date.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' });
    }
    return date.toLocaleDateString('zh-CN', { year: '2-digit', month: 'numeric', day: 'numeric' });
  }

  function formatFullDate(timestamp) {
    if (!timestamp) return '';
    const date = new Date(timestamp * 1000);
    try {
      return new Intl.DateTimeFormat('zh-CN', {
        year: 'numeric', month: 'long', day: 'numeric', weekday: 'short',
        hour: '2-digit', minute: '2-digit', hour12: false,
      }).format(date).replace(/(日)(周)/, '$1 $2');
    } catch {
      return date.toLocaleString('zh-CN');
    }
  }

  function dayGroup(timestamp) {
    const date = new Date(timestamp * 1000);
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const target = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const diff = Math.round((today - target) / 86400000);
    if (diff === 0) return '今天';
    if (diff === 1) return '昨天';
    if (diff > 1 && diff < 7) return `${diff} 天前`;
    if (date.getFullYear() === now.getFullYear()) {
      return `${date.getMonth() + 1} 月 ${date.getDate()} 日`;
    }
    return `${date.getFullYear()} 年 ${date.getMonth() + 1} 月 ${date.getDate()} 日`;
  }

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(value < 10 * 1024 ? 1 : 0)} KB`;
    return `${(value / 1024 / 1024).toFixed(1)} MB`;
  }

  function relativeSync(iso) {
    if (!iso) return '尚未同步';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '尚未同步';
    const diff = Date.now() - date.getTime();
    if (diff < 60 * 1000) return '刚刚同步';
    if (diff < 60 * 60 * 1000) return `${Math.floor(diff / 60000)} 分钟前同步`;
    const now = new Date();
    if (date.toDateString() === now.toDateString()) {
      return `今天 ${date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })} 同步`;
    }
    if (diff < 7 * 86400000) return `${Math.floor(diff / 86400000)} 天前同步`;
    return date.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) + ' 同步';
  }

  function folderDisplayName(folder) {
    const special = folder && folder.special_use;
    const map = {
      inbox: '收件箱', flagged: '星标邮件', drafts: '草稿箱', sent: '已发送',
      archive: '归档', all: '所有邮件', junk: '垃圾邮件', trash: '垃圾箱',
    };
    if (special && map[special]) return map[special];
    if (String(folder.name).toUpperCase() === 'INBOX') return '收件箱';
    const name = String(folder.name || '');
    if (name.includes('/')) return name.split('/').filter(Boolean).pop() || name;
    return name || '文件夹';
  }

  function folderIcon(folder) {
    const special = folder && folder.special_use;
    if (special === 'inbox') return 'inbox';
    if (special === 'sent') return 'send';
    if (special === 'drafts') return 'file';
    if (special === 'trash') return 'trash';
    if (special === 'junk') return 'spam';
    if (special === 'archive') return 'archive';
    if (special === 'flagged') return 'star';
    if (special === 'all') return 'inbox-all';
    return 'folder';
  }

  function folderSort(a, b) {
    const ai = FOLDER_ORDER.indexOf(a.special_use);
    const bi = FOLDER_ORDER.indexOf(b.special_use);
    if (ai >= 0 && bi >= 0) return ai - bi;
    if (ai >= 0) return -1;
    if (bi >= 0) return 1;
    return a.name.localeCompare(b.name, 'zh-CN');
  }

  function addToSet(set, value) {
    if (set.size > 4000) set.clear();
    set.add(value);
  }

  function setButtonLoading(button, loading, label = '处理中…') {
    if (!button) return;
    if (loading) {
      button.disabled = true;
      button.dataset.originalHtml = button.innerHTML;
      button.innerHTML = `<span class="spinner"></span>${esc(label)}`;
    } else {
      button.disabled = false;
      if (button.dataset.originalHtml) button.innerHTML = button.dataset.originalHtml;
    }
  }

  function fileTypeLabel(filename, contentType) {
    const ext = String(filename || '').split('.').pop();
    if (ext && ext !== filename && ext.length <= 5 && /^[a-z0-9]+$/i.test(ext)) return ext.toUpperCase();
    const type = String(contentType || '').split('/').pop();
    return (type || 'FILE').slice(0, 5).toUpperCase();
  }

  // ------------------------------------------------------------------
  // API
  // ------------------------------------------------------------------

  async function api(path, options = {}) {
    const headers = { 'X-MailDesk-Token': TOKEN, ...(options.headers || {}) };
    let body = options.body;
    if (body !== undefined && !(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, {
        ...options,
        headers,
        body,
      });
    } catch (error) {
      throw new ApiError('无法连接本地 MailDesk 服务。', {
        code: 'network_error',
        hint: '请确认启动窗口仍在运行，然后刷新页面。',
      });
    }
    if (!response.ok) {
      let payload = null;
      try { payload = await response.json(); } catch { /* ignore */ }
      throw new ApiError(
        (payload && payload.detail) || `请求失败（${response.status}）`,
        {
          code: (payload && payload.code) || 'http_error',
          hint: (payload && payload.hint) || '',
          status: response.status,
        },
      );
    }
    if (response.status === 204) return null;
    return response.json();
  }

  async function downloadBlob(path, fallbackName = 'download') {
    let response;
    try {
      response = await fetch(path, { headers: { 'X-MailDesk-Token': TOKEN } });
    } catch {
      throw new ApiError('下载失败：无法连接本地服务。', { code: 'download_failed' });
    }
    if (!response.ok) {
      let payload = null;
      try { payload = await response.json(); } catch { /* ignore */ }
      throw new ApiError(
        (payload && payload.detail) || '下载失败。',
        { code: 'download_failed', hint: payload && payload.hint },
      );
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = fallbackName;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }

  // ------------------------------------------------------------------
  // Toasts
  // ------------------------------------------------------------------

  function toast(message, type = 'info', hint = '') {
    const root = $('#toastRoot');
    const node = document.createElement('div');
    node.className = `toast ${type}`;
    const iconName = type === 'error' ? 'alert' : type === 'warn' ? 'alert' : type === 'success' ? 'check' : 'mail';
    node.innerHTML = `${icon(iconName)}<div class="toast-message">${esc(message)}${hint ? `<span class="toast-hint">${esc(hint)}</span>` : ''}</div>`;
    root.appendChild(node);
    const lifetime = type === 'error' ? 7000 : type === 'warn' ? 6200 : 4200;
    const timer = setTimeout(() => {
      node.style.opacity = '0';
      node.style.transition = 'opacity .2s ease';
      setTimeout(() => node.remove(), 220);
    }, lifetime);
    node.addEventListener('click', () => {
      clearTimeout(timer);
      node.remove();
    });
    while (root.children.length > 4) root.firstElementChild.remove();
  }

  // ------------------------------------------------------------------
  // Bootstrap and shell
  // ------------------------------------------------------------------

  async function init() {
    renderBootSplash();
    bindGlobalEvents();
    try {
      const data = await api('/api/bootstrap');
      applyBootstrapData(data);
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
      // Refresh whatever was opened from local cache once the UI is ready.
      setTimeout(() => {
        if (!activeModal && !state.syncing) syncCurrentFolder({ silent: true });
      }, 1400);
    } catch (error) {
      renderFatal(error);
    }
  }

  function applyBootstrapData(data) {
    state.accounts = Array.isArray(data.accounts) ? data.accounts : [];
    state.providers = Array.isArray(data.providers) && data.providers.length ? data.providers : state.providers;
    state.oauth = data.oauth || {};
    state.version = data.version || state.version;
    state.dataDir = data.data_dir || '';
    state.desktop = Boolean(data.desktop);
    state.unreadTotal = Number(data.unread_total || 0);
    renderRail();
    updateDocumentTitle();
  }

  function renderBootSplash() {
    const onboarding = $('#onboarding');
    onboarding.hidden = false;
    onboarding.innerHTML = `
      <div class="boot-splash">
        <div class="brand-glyph">M</div>
        <div class="boot-wordmark">MailDesk <span>邮枢</span></div>
        <div class="loading-label"><span class="spinner"></span>正在打开你的邮箱…</div>
      </div>`;
  }

  function renderFatal(error) {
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

  function showApp() {
    $('#onboarding').hidden = true;
    $('#app').hidden = false;
    renderRail();
  }

  function showOnboarding() {
    $('#app').hidden = true;
    renderRail();
    renderOnboarding();
    updateDocumentTitle();
  }

  function updateDocumentTitle() {
    const unread = state.accounts.reduce((sum, account) => sum + Number(account.total_unread || 0), 0);
    document.title = unread ? `(${unread}) MailDesk · 邮枢` : 'MailDesk · 邮枢';
  }

  function renderOnboarding() {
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

  // ------------------------------------------------------------------
  // Account rail, sidebar, folders
  // ------------------------------------------------------------------

  function renderRail() {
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

  function renderSidebar(options = {}) {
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

  function renderUnifiedSidebar(container) {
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

  async function loadFolders(options = {}) {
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

  async function checkAccountStatus(accountId, button) {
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

  async function checkAllStatuses(button) {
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
      for (const account of [...state.accounts]) {
        try {
          const result = await api(`/api/accounts/${encodeURIComponent(account.id)}/test`, { method: 'POST' });
          if (result.account) updateAccountConnection(account.id, { account: result.account });
          else updateAccountConnection(account.id);
        } catch (error) {
          failures += 1;
          latestError = latestError || error;
          updateAccountConnection(account.id, { error });
        }
      }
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

  async function refreshFolders(button) {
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

  async function selectUnified(options = {}) {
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

  async function selectAccount(accountId, options = {}) {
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

  function getSavedFolder(accountId) {
    try {
      const map = JSON.parse(localStorage.getItem('maildesk.folders') || '{}');
      return map[accountId] || '';
    } catch {
      return '';
    }
  }

  function saveFolder(accountId, folder) {
    try {
      const map = JSON.parse(localStorage.getItem('maildesk.folders') || '{}');
      map[accountId] = folder;
      localStorage.setItem('maildesk.folders', JSON.stringify(map));
    } catch { /* ignore */ }
  }

  async function selectFolder(folderName, options = {}) {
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

  async function loadMoreMessages(button) {
    if (state.listLoading) return;
    setButtonLoading(button, true, '加载中…');
    try {
      await loadMessages({ append: true, limit: 60 });
    } finally {
      setButtonLoading(button, false);
    }
  }

  // ------------------------------------------------------------------
  // List toolbar and messages
  // ------------------------------------------------------------------

  function openMarkAllReadConfirm() {
    const folder = state.folders.find((item) => item.name === state.folder);
    const scope = isUnified()
      ? '所有邮箱的收件箱'
      : `「${folderDisplayName(folder || { name: state.folder })}」`;
    createModal({
      kicker: '批量操作',
      title: '全部标记为已读',
      sub: `把${scope}中的所有未读邮件标记为已读。`,
      bodyHtml: `<p class="modal-note">已读状态会同步到邮件服务器，其他设备也会显示为已读；这个操作不能一键撤销。</p>`,
      footerHtml: `
        <div class="footer-left">${icon('shield')}仅影响已同步的邮件</div>
        <button class="button" type="button" data-action="close-modal">取消</button>
        <button class="button primary" type="button" data-action="confirm-mark-all-read" id="confirmMarkAllRead">${icon('check')}全部已读</button>`,
    });
  }

  async function performMarkAllRead(button) {
    const unified = isUnified();
    const folder = unified ? 'INBOX' : state.folder;
    const accountId = state.selectedAccountId;
    const accountEpoch = state.accountEpoch;
    const folderEpoch = state.folderEpoch;
    if (!unified && !accountId) return;
    setButtonLoading(button, true, '标记中…');
    try {
      const result = unified
        ? await api('/api/inbox/read-all', { method: 'POST', body: {} })
        : await api(`/api/accounts/${encodeURIComponent(accountId)}/read-all`, {
          method: 'POST',
          body: { folder },
        });
      closeModal();
      if (accountEpoch !== state.accountEpoch) return;
      if (!unified && folderEpoch !== state.folderEpoch) return;
      state.messages.forEach((message) => {
        const inScope = unified ? message.folder === 'INBOX' : message.folder === folder;
        if (!inScope || message.is_seen) return;
        message.is_seen = true;
        message.flags = Array.from(new Set([...(message.flags || []), '\\Seen']));
      });
      applyBootstrapData(await api('/api/bootstrap'));
      if (!unified) await loadFolders();
      else renderSidebar({ preserveScroll: true });
      if (state.filter === 'unread' && !state.query) {
        await loadMessages({ preserveScroll: true });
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

  function renderListToolbar() {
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
      </div>`;
    updateListCount();
  }

  function updateListCount() {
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
    } else {
      count.textContent = state.total ? `共 ${state.total} 封` : '';
    }
  }

  function renderListLoading() {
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

  function renderListError(error) {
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

  function renderListEmpty(title, message, action = '') {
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

  async function loadMessages(options = {}) {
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

  function renderMessageList(options = {}) {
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
      rows.push(`
        <article class="message-item ${message.is_seen ? '' : 'unread'} ${selected ? 'selected' : ''}"
          role="option" tabindex="0" aria-selected="${selected}"
          data-action="select-message" data-id="${esc(message.id)}"
          aria-label="${esc(sender)}：${esc(message.subject)}">
          <span class="sender-avatar" style="${avatarStyle(senderSeed)}">${esc(initials(sender))}</span>
          <div class="message-body">
            <div class="message-meta-row">
              ${isUnified() ? `<span class="message-account-dot" style="--account-color:${safeColor(message.account_color)}" title="${esc(message.account_email || '')}"></span>` : ''}
              <span class="sender">${esc(sender)}</span>
              <time class="message-date" datetime="${new Date(message.date_ts * 1000).toISOString()}">${esc(formatListDate(message.date_ts))}</time>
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

  // ------------------------------------------------------------------
  // Reader
  // ------------------------------------------------------------------

  function clearReaderSelectionInList() {
    $$('.message-item.selected').forEach((item) => {
      item.classList.remove('selected');
      item.setAttribute('aria-selected', 'false');
    });
  }

  function renderReaderEmpty() {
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
        ${hasMailbox ? `<div class="shortcuts"><span><kbd>J</kbd><kbd>K</kbd>切换邮件</span><span><kbd>R</kbd>回复</span><span><kbd>N</kbd>写邮件</span></div>` : ''}
      </div>`;
  }

  function renderReaderLoading() {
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

  function renderReaderError(error, messageId) {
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

  async function openMessage(messageId, options = {}) {
    if (!messageId) return;
    const message = state.messages.find((item) => item.id === messageId);
    if (!message) return;
    const requestId = ++state.openRequest;
    state.selectedMessageId = messageId;
    state.allowRemote = false;
    $('#app').classList.add('reader-open');
    clearReaderSelectionInList();
    const item = $(`.message-item[data-id="${CSS.escape(messageId)}"]`);
    if (item) {
      item.classList.add('selected');
      item.setAttribute('aria-selected', 'true');
    }
    renderReaderLoading();
    const readerScroll = $('#reader .reader-scroll');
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
      // Do not leave the previously opened message as the active detail, or
      // shortcuts like r/u would act on the wrong mail.
      state.detail = null;
      if (error.code === 'message_not_found' || error.code === 'message_gone') {
        state.messages = state.messages.filter((msg) => msg.id !== messageId);
        renderMessageList({ preserveScroll: true });
      }
      renderReaderError(error, messageId);
    }
  }

  function markLocalRead(messageId) {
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

  function markLocalUnread(messageId) {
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

  function syncStarButtons(messageId) {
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

  function syncMessageRow(messageId) {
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

  function renderReader(detail, options = {}) {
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

    reader.innerHTML = `
      <div class="reader-toolbar">
        <button class="icon-button mobile-only" type="button" data-action="close-reader" aria-label="返回邮件列表">${icon('chevron-left')}</button>
        <button class="toolbar-button primary" type="button" data-action="reply" data-id="${esc(detail.id)}">
          ${icon('reply')}<span class="btn-label">回复</span>
        </button>
        <button class="toolbar-button" type="button" data-action="forward" data-id="${esc(detail.id)}">
          ${icon('forward')}<span class="btn-label">转发</span>
        </button>
        <span class="toolbar-divider"></span>
        <button class="toolbar-button ${detail.is_flagged ? 'is-starred' : ''}" type="button"
          data-action="toggle-star" data-id="${esc(detail.id)}"
          title="${detail.is_flagged ? '取消星标' : '添加星标'}" aria-label="${detail.is_flagged ? '取消星标' : '添加星标'}">
          ${icon(detail.is_flagged ? 'star-filled' : 'star')}
        </button>
        <button class="toolbar-button" type="button" data-action="mark-unread" data-id="${esc(detail.id)}" title="标为未读" aria-label="标为未读">
          ${icon('unread')}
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
      // The body is served by its own endpoint so it carries a dedicated CSP
      // header; the sandboxed frame reports its height via postMessage.
      frame.src = emailFrameUrl(detail, allowRemote);
    }
    if (previousScroll) {
      const nextScroller = $('.reader-scroll', reader);
      if (nextScroller) nextScroller.scrollTop = previousScroll;
    }
  }

  function emailFrameUrl(detail, allowRemote) {
    const base = detail.body_url
      || `/api/messages/${encodeURIComponent(detail.id)}/body`;
    if (!allowRemote) return base;
    return `${base}${base.includes('?') ? '&' : '?'}remote=1`;
  }

  function applyFrameHeight(frame, height) {
    if (!frame) return;
    const value = Math.max(160, Math.min(30000, Number(height) || 0));
    frame.style.height = `${value}px`;
  }

  async function toggleStar(messageId) {
    const message = state.messages.find((item) => item.id === messageId)
      || (state.detail && state.detail.id === messageId ? state.detail : null);
    if (!message) return;
    const next = !message.is_flagged;
    message.is_flagged = next;
    if (state.detail && state.detail.id === messageId) state.detail.is_flagged = next;
    // Update just the two star buttons; re-rendering the reader would reload
    // the message iframe (and any remote images) on every toggle.
    syncStarButtons(messageId);
    try {
      const result = await api(`/api/messages/${encodeURIComponent(messageId)}/flags`, {
        method: 'POST',
        body: { flagged: next },
      });
      const updated = result.message;
      message.is_flagged = Boolean(updated.is_flagged);
      message.flags = updated.flags || message.flags;
      if (state.detail && state.detail.id === messageId) {
        state.detail.is_flagged = Boolean(updated.is_flagged);
        state.detail.flags = updated.flags || state.detail.flags;
      }
      syncStarButtons(messageId);
    } catch (error) {
      message.is_flagged = !next;
      if (state.detail && state.detail.id === messageId) {
        state.detail.is_flagged = !next;
      }
      syncStarButtons(messageId);
      toast(error.message, 'error', error.hint);
    }
  }

  async function markUnread(messageId) {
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

  async function downloadAttachment(button) {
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

  async function downloadRaw(button, messageId) {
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

  function toggleRemote(messageId, show) {
    if (show) addToSet(state.remoteAllowed, messageId);
    else state.remoteAllowed.delete(messageId);
    if (state.detail && state.detail.id === messageId) {
      renderReader(state.detail, { preserveScroll: true });
    }
  }

  // ------------------------------------------------------------------
  // Sync
  // ------------------------------------------------------------------

  async function syncAllInboxes(options = {}) {
    if (state.syncing || !state.accounts.length) return;
    state.syncing = true;
    const refreshButtons = $$('[data-action="sync-current"]');
    refreshButtons.forEach((button) => button.classList.add('is-spinning'));
    let added = 0;
    let firstError = null;
    try {
      for (const account of state.accounts) {
        try {
          const result = await api(`/api/accounts/${encodeURIComponent(account.id)}/sync`, {
            method: 'POST',
            body: { folder: 'INBOX', mode: 'auto' },
          });
          added += Number(result.added || 0);
        } catch (error) {
          if (error.code !== 'sync_in_progress' && !firstError) firstError = error;
        }
      }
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

  async function syncCurrentFolder(options = {}) {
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
    const refreshButton = $('#listRefreshButton');
    if (refreshButton) refreshButton.classList.add('is-spinning');
    try {
      const result = await api(`/api/accounts/${encodeURIComponent(accountId)}/sync`, {
        method: 'POST',
        body: { folder, mode: 'auto' },
      });
      if (state.selectedAccountId !== accountId) return;
      account.last_sync_at = new Date().toISOString();
      account.sync_error = null;
      account.connection_status = 'online';
      account.connection_label = '连接正常';
      account.connection_detail = '凭据有效，可正常收发邮件。';
      if (!options.silent) {
        if (result.added > 0) toast(`同步完成，收到 ${result.added} 封新邮件`, 'success');
        else toast('已经是最新邮件', 'success');
      }
      await loadFolders();
      await loadMessages({
        reset: true,
        autoSync: false,
        afterEmptySync: true,
        preserveScroll: Boolean(options.silent),
      });
      if (result.has_more) {
        state.historyExhausted.delete(`${accountId}:${folder}`);
      }
    } catch (error) {
      if (error.code === 'sync_in_progress') return;
      if (!options.silent) toast(error.message, 'error', error.hint);
      account.sync_error = error.message;
      account.connection_status = 'error';
      account.connection_label = '连接异常';
      account.connection_detail = error.message;
      state.autoSynced.delete(`${accountId}:${folder}`);
      if (options.afterEmpty) {
        state.listLoading = false;
        renderListError(error);
      }
      renderSidebar({ preserveScroll: true });
    } finally {
      state.syncing = false;
      if (refreshButton) refreshButton.classList.remove('is-spinning');
      updateListCount();
    }
  }

  async function syncOlder(button) {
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

  function startBackgroundSync() {
    if (autoSyncTimer) clearInterval(autoSyncTimer);
    autoSyncTimer = setInterval(async () => {
      // Keep syncing while the window is hidden in the system tray.
      if (!state.selectedAccountId || !state.folder) return;
      if (activeModal || state.syncing) return;
      if (state.accounts.length) await syncCurrentFolder({ silent: true });
    }, 4 * 60 * 1000);
  }

  // ------------------------------------------------------------------
  // Compose
  // ------------------------------------------------------------------

  function joinAddressValue(addresses) {
    return (addresses || []).map((address) => address.email).filter(Boolean).join(', ');
  }

  function replyRecipient(detail, account) {
    if (!detail) return [];
    const mine = (detail.from || []).some((address) => String(address.email).toLowerCase() === String(account.email).toLowerCase());
    if (mine) return detail.to || [];
    if (detail.reply_to && detail.reply_to.length) return detail.reply_to;
    return detail.from || [];
  }

  function quotedText(detail) {
    const body = String(detail.body_text || '').trim();
    const truncated = body.length > 18000 ? `${body.slice(0, 18000)}\n…（引用内容过长，已截断）` : body;
    return truncated.split('\n').map((line) => `> ${line}`).join('\n');
  }

  function signatureBlock(account) {
    if (!account || !account.signature) return '';
    return `\n\n-- \n${account.signature}`;
  }

  function openCompose(mode, detail = null) {
    if (!state.accounts.length) {
      toast('请先连接一个邮箱', 'warn');
      openAddAccount();
      return;
    }
    let account = null;
    if (mode === 'reply' && detail) {
      account = accountById(detail.account_id);
    }
    if (!account) account = accountById(state.selectedAccountId) || state.accounts[0];
    if (!account) return;

    let toValue = '';
    let subjectValue = '';
    let bodyValue = '';
    let showCc = false;
    let ccValue = '';
    let replyToId = '';
    let lockedAccount = false;

    if (detail && (mode === 'reply' || mode === 'forward')) {
      const sender = firstAddress(detail.from) || { name: '', email: '' };
      if (mode === 'reply') {
        toValue = joinAddressValue(replyRecipient(detail, account));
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
      }
    } else {
      bodyValue = signatureBlock(account);
    }

    const accountOptions = state.accounts.map((item) => `
      <option value="${esc(item.id)}" ${item.id === account.id ? 'selected' : ''}>${esc(item.display_name)} · ${esc(item.email)}</option>`).join('');
    const modal = createModal({
      kicker: mode === 'reply' ? 'REPLY' : mode === 'forward' ? 'FORWARD' : 'NEW MESSAGE',
      title: mode === 'reply' ? '回复邮件' : mode === 'forward' ? '转发邮件' : '写邮件',
      className: 'compose',
      bodyHtml: `
        <div class="compose-body">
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
            <div class="compose-field hidden-field" id="composeCcRow">
              <label>抄送</label>
              <input id="composeCc" type="text" autocomplete="off" placeholder="可选" value="${esc(ccValue)}">
            </div>
            <div class="compose-field hidden-field" id="composeBccRow">
              <label>密送</label>
              <input id="composeBcc" type="text" autocomplete="off" placeholder="可选">
            </div>
            <div class="compose-field">
              <label>主题</label>
              <input id="composeSubject" class="compose-subject" type="text" autocomplete="off" placeholder="邮件主题" value="${esc(subjectValue)}">
            </div>
          </div>
          <div class="compose-editor-wrap">
            <textarea id="composeBody" class="compose-editor" spellcheck="true" placeholder="在这里写下你的回复…"></textarea>
          </div>
          <div class="compose-attachments" id="composeAttachments"></div>
          <div id="composeError"></div>
        </div>`,
      footerHtml: `
        <button class="attach-button" type="button" data-action="attach-file" title="添加附件" aria-label="添加附件">${icon('paperclip')}</button>
        <input type="file" id="composeFiles" multiple hidden>
        <span class="compose-note">${icon('shield')}Ctrl + Enter 发送</span>
        <button class="button" type="button" data-action="close-modal">取消</button>
        <button class="button primary" type="button" data-action="send-compose" id="composeSend">发送</button>`,
    });
    activeCompose = {
      modal,
      mode,
      accountId: account.id,
      replyToId,
      files: [],
      lockedAccount,
      initialBody: bodyValue,
      initialTo: toValue,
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
        if (!activeCompose) return;
        activeCompose.accountId = accountSelect.value;
        updateComposeAccountDot();
      });
    }
  }

  function updateComposeAccountDot() {
    if (!activeCompose) return;
    const account = accountById(activeCompose.accountId);
    const chip = $('.compose-account-chip');
    if (chip && account) {
      chip.style.setProperty('--chip-color', safeColor(account.color));
      chip.innerHTML = `<i></i>${esc(account.email)}`;
    }
  }

  function addComposeFiles(files) {
    if (!activeCompose) return;
    if (!files.length) return;
    const existing = activeCompose.files;
    if (existing.length + files.length > 10) {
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

  function renderComposeFiles() {
    if (!activeCompose) return;
    const container = $('#composeAttachments');
    if (!container) return;
    container.innerHTML = activeCompose.files.map((file, index) => `
      <span class="compose-attachment">
        <span class="file-type">${esc(fileTypeLabel(file.name, file.type))}</span>
        <span class="file-name" title="${esc(file.name)}">${esc(file.name)}</span>
        <button class="remove-file" type="button" data-action="remove-compose-file" data-index="${index}" aria-label="移除附件">${icon('close')}</button>
      </span>`).join('');
  }

  async function sendCompose() {
    if (!activeCompose || activeCompose.sending) return;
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
    clearComposeError();
    activeCompose.sending = true;
    const button = $('#composeSend');
    setButtonLoading(button, true, '正在发送…');
    try {
      const form = new FormData();
      form.append('account_id', activeCompose.accountId);
      form.append('to', to);
      form.append('cc', cc);
      form.append('bcc', bcc);
      form.append('subject', subject);
      form.append('text', text);
      form.append('reply_to_message_id', activeCompose.replyToId || '');
      for (const file of activeCompose.files) form.append('attachments', file, file.name);
      const result = await api('/api/send', { method: 'POST', body: form });
      closeModal();
      if (result.warning) toast(result.warning, 'warn');
      else toast('邮件已发送', 'success');
      if (state.folder && /sent/i.test(state.folder)) {
        await syncCurrentFolder({ silent: true });
      }
    } catch (error) {
      showComposeError(`${error.message}${error.hint ? `\n${error.hint}` : ''}`);
      setButtonLoading(button, false);
    } finally {
      if (activeCompose) activeCompose.sending = false;
    }
  }

  function showComposeError(message) {
    const container = $('#composeError');
    if (!container) return;
    container.innerHTML = `<div class="alert-box error compose-error">${icon('alert')}<div>${esc(message)}</div></div>`;
  }

  function clearComposeError() {
    const container = $('#composeError');
    if (container) container.innerHTML = '';
  }

  // ------------------------------------------------------------------
  // Add account / OAuth
  // ------------------------------------------------------------------

  const ADD_DRAFT_DEFAULTS = {
    email: '', display_name: '', password: '', username: '',
    imap_host: '', imap_port: '993', imap_ssl: true,
    smtp_host: '', smtp_port: '465', smtp_security: 'ssl',
    save_sent: false, client_id: '', client_secret: '', tenant: 'common',
  };

  function openAddAccount(options = {}) {
    const providerKey = options.provider || 'qq';
    const provider = providerByKey(providerKey);
    const authMode = options.authMode || provider.default_auth || 'password';
    const savedConfig = state.oauth[provider.oauth_provider] || {};
    const modal = createModal({
      kicker: 'CONNECT A MAILBOX',
      title: '连接邮箱',
      sub: '凭据只保存在这台电脑上，不会上传到任何中转服务器。',
      className: 'wide',
      bodyHtml: '<div id="addAccountBody"></div>',
      footerHtml: '',
      onClose: () => { if (addState) addState.pollEpoch += 1; addState = null; },
    });
    addState = {
      provider: provider.key,
      authMode,
      draft: {
        ...ADD_DRAFT_DEFAULTS,
        ...(savedConfig.client_id ? { client_id: savedConfig.client_id } : {}),
        ...(savedConfig.tenant ? { tenant: savedConfig.tenant } : {}),
        ...(options.prefill || {}),
      },
      error: null,
      loading: false,
      oauthWaiting: null,
      showHelp: false,
      pollEpoch: 0,
      modal,
    };
    modal.body.addEventListener('input', onAddFieldInput);
    modal.body.addEventListener('change', onAddFieldInput);
    renderAddAccount();
  }

  function onAddFieldInput(event) {
    if (!addState) return;
    const target = event.target;
    if (!(target instanceof HTMLElement) || !target.dataset.draft) return;
    if (target.type === 'checkbox') addState.draft[target.dataset.draft] = target.checked;
    else addState.draft[target.dataset.draft] = target.value;
    if (target.dataset.draft === 'save_sent') {
      addState.draft.save_sent = target.checked;
    }
  }

  function captureAddDraft() {
    if (!addState || !activeModal) return;
    $$('[data-draft]', activeModal.body).forEach((el) => {
      const key = el.dataset.draft;
      if (!key) return;
      addState.draft[key] = el.type === 'checkbox' ? el.checked : el.value;
    });
  }

  function renderAddAccount() {
    if (!addState || !activeModal) return;
    const modal = activeModal;
    const provider = providerByKey(addState.provider);
    const title = modal.modal.querySelector('.modal-title');
    if (title) title.textContent = '连接邮箱';
    const sub = modal.modal.querySelector('.modal-sub');
    if (sub) sub.textContent = '凭据只保存在这台电脑上，不会上传到任何中转服务器。';
    const body = modal.body;
    body.innerHTML = `<div id="addAccountBody">${addAccountBody()}</div>`;
    updateAddFooter();
    const firstInput = $('input[data-draft], select[data-draft]', body);
    if (firstInput) setTimeout(() => firstInput.focus(), 40);
  }

  function addAccountBody() {
    const provider = providerByKey(addState.provider);
    const isOAuth = addState.authMode === 'oauth' && provider.auth_modes.includes('oauth');
    const showTabs = provider.auth_modes.includes('oauth') && provider.auth_modes.includes('password');
    const tabs = showTabs ? `
      <div class="auth-tabs" role="tablist" aria-label="登录方式">
        <button class="auth-tab ${!isOAuth ? 'active' : ''}" type="button" data-action="switch-auth" data-auth="password" role="tab" aria-selected="${!isOAuth}">授权码 / 应用密码</button>
        <button class="auth-tab ${isOAuth ? 'active' : ''}" type="button" data-action="switch-auth" data-auth="oauth" role="tab" aria-selected="${isOAuth}">OAuth 授权<span class="tab-rec">ADVANCED</span></button>
      </div>` : '';
    const providerTiles = providerOrdered().map((item) => `
      <button class="provider-tile ${item.key === addState.provider ? 'selected' : ''}" type="button"
        data-action="choose-provider" data-provider="${esc(item.key)}" aria-pressed="${item.key === addState.provider}">
        <span class="provider-badge" style="--provider-color:${safeColor(item.color)}">${esc(item.short)}</span>
        <span class="provider-label">${esc(item.label)}</span>
      </button>`).join('');

    if (addState.oauthWaiting) {
      const waiting = addState.oauthWaiting;
      return `
        <div class="provider-grid">${providerTiles}</div>
        <div class="provider-heading">
          ${providerBadge(provider.key)}
          <div class="provider-heading-text"><h3>${esc(provider.label)}</h3><p>正在等待浏览器完成授权。</p></div>
        </div>
        <div class="oauth-waiting">
          <span class="spinner"></span>
          <div>
            ${state.desktop ? '已在系统浏览器打开' : '已打开'} ${provider.oauth_provider === 'google' ? 'Google' : 'Microsoft'} 授权页面。请在浏览器中登录并同意邮件权限，完成后这里会自动进入下一步。
            <div style="margin-top:6px"><a href="${esc(waiting.authUrl)}" target="_blank" rel="noopener">没有看到授权页面？点此重新打开</a></div>
          </div>
        </div>`;
    }

    return `
      <div class="provider-grid">${providerTiles}</div>
      <div class="provider-heading">
        ${providerBadge(provider.key)}
        <div class="provider-heading-text">
          <h3>${esc(provider.label)}</h3>
          <p>${esc(providerSubtitle(provider, isOAuth))}</p>
        </div>
        <span class="auth-badge">${isOAuth ? 'OAUTH' : (provider.key === 'gmail' ? 'APP PASSWORD' : 'AUTH CODE')}</span>
      </div>
      ${tabs}
      <div id="addFormError">${addState.error ? renderAddError(addState.error) : ''}</div>
      ${isOAuth ? addOAuthForm(provider) : addPasswordForm(provider)}
      <div class="form-section">
        <div class="setup-guide">
          <div class="setup-guide-head">
            <span class="setup-guide-title">快速配置</span>
            <a href="#" data-action="toggle-add-help">${addState.showHelp ? '收起详细说明' : '查看完整说明'} →</a>
          </div>
          <ol class="setup-steps">${quickSetupSteps(provider, isOAuth).map((step) => `<li>${step}</li>`).join('')}</ol>
        </div>
        ${addState.showHelp ? `<div class="add-inline-help help-content">${helpContentHtml(helpTabForProvider(provider))}</div>` : ''}
      </div>`;
  }

  function helpTabForProvider(provider) {
    if (provider.help === 'gmail') return 'gmail';
    if (provider.help === 'outlook') return 'outlook';
    if (provider.help === 'icloud' || provider.help === 'custom') return 'apple';
    if (provider.help === 'security') return 'security';
    return 'qq';
  }

  function providerSubtitle(provider, isOAuth) {
    if (isOAuth) return provider.oauth_provider === 'google'
      ? '使用 Google OAuth 授权，无需保存应用专用密码。'
      : 'Microsoft 已停用 IMAP 基本身份验证，需通过 OAuth 连接。';
    if (provider.key === 'gmail') return '使用 Google 应用专用密码直接登录 IMAP / SMTP。';
    if (provider.key === 'qq') return '使用 QQ 邮箱授权码，不填写 QQ 登录密码。';
    if (provider.key === '163' || provider.key === '126') return '使用网易客户端授权密码，需在网页版开启 IMAP/SMTP。';
    if (provider.key === 'icloud') return '使用 Apple App 专用密码连接 iCloud 邮件。';
    if (provider.key === 'outlook') return 'Outlook 需要 Microsoft OAuth 授权。';
    return '连接任意支持 IMAP / SMTP 的邮箱或企业邮局。';
  }

  function addPasswordForm(provider) {
    const draft = addState.draft;
    const isCustom = provider.key === 'custom';
    const passwordLabel = provider.password_label || '密码 / 授权码';
    const passwordPlaceholder = provider.password_placeholder || '邮箱密码或授权码';
    const hint = passwordHint(provider);
    return `
      <div id="addPasswordForm">
        <div class="form-grid">
          <div class="field span-2">
            <label for="addEmail">邮箱地址 <span class="required">*</span></label>
            <input id="addEmail" type="email" data-draft="email" autocomplete="username"
              placeholder="name@example.com" value="${esc(draft.email)}" required>
          </div>
          <div class="field">
            <label for="addDisplayName">显示名称 <span class="optional">选填</span></label>
            <input id="addDisplayName" type="text" data-draft="display_name" autocomplete="name"
              placeholder="收件人看到的名字" value="${esc(draft.display_name)}">
          </div>
          <div class="field">
            <label for="addPassword">${esc(passwordLabel)} <span class="required">*</span></label>
            <input id="addPassword" type="password" data-draft="password" autocomplete="new-password"
              placeholder="${esc(passwordPlaceholder)}" value="${esc(draft.password)}">
            <div class="field-hint">${hint}</div>
          </div>
        </div>
        ${isCustom ? customServerFields(provider) : `
          <div class="field-hint" style="margin-top:10px">
            ${esc(provider.imap_host)} · IMAP ${provider.imap_port}（SSL）　→　${esc(provider.smtp_host)} · SMTP ${provider.smtp_port}（${provider.smtp_security === 'ssl' ? 'SSL' : 'STARTTLS'}）
          </div>`}
        <div style="margin-top:15px">
          <div class="toggle-row">
            <input id="addSaveSent" type="checkbox" data-draft="save_sent" ${draft.save_sent ? 'checked' : ''}>
            <label for="addSaveSent"><strong>发送后保存副本到「已发送」</strong>
              Gmail / Outlook / QQ 等通常会自动保存，开启后可能产生重复副本。不确定时保持关闭。
            </label>
          </div>
        </div>
      </div>`;
  }

  function addOAuthForm(provider) {
    const oauthProvider = provider.oauth_provider;
    const config = state.oauth[oauthProvider] || {};
    const draft = addState.draft;
    const savedSecret = Boolean(config.has_secret);
    const isGoogle = oauthProvider === 'google';
    return `
      <div id="addOAuthForm">
        <div class="oauth-config-box">
          <div class="oauth-config-head">
            <h4>${isGoogle ? 'Google OAuth 客户端' : 'Microsoft Entra 应用'}</h4>
            <span>${config.configured ? '已保存配置' : '首次配置'}</span>
          </div>
          <div class="copy-row">
            <span class="copy-label">回调地址</span>
            <code>${esc(config.redirect_uri || '')}</code>
            <button type="button" data-action="copy-text" data-copy="${esc(config.redirect_uri || '')}" title="复制回调地址">${icon('copy')}</button>
          </div>
          <div class="form-grid">
            <div class="field span-2">
              <label for="addClientId">${isGoogle ? 'Client ID' : '应用程序（客户端）ID'} <span class="required">*</span></label>
              <input id="addClientId" type="text" data-draft="client_id" autocomplete="off"
                placeholder="${isGoogle ? 'xxxxxxxx.apps.googleusercontent.com' : 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx'}"
                value="${esc(draft.client_id || config.client_id || '')}">
            </div>
            ${isGoogle ? `
            <div class="field span-2">
              <label for="addClientSecret">Client secret ${savedSecret ? '<span class="optional">已保存，可留空沿用</span>' : '<span class="required">*</span>'}</label>
              <input id="addClientSecret" type="password" data-draft="client_secret" autocomplete="new-password"
                placeholder="${savedSecret ? '已保存，留空沿用' : 'GOCSPX-…'}" value="${esc(draft.client_secret)}">
            </div>` : `
            <div class="field span-2">
              <label for="addTenant">租户 <span class="optional">个人邮箱填 common</span></label>
              <input id="addTenant" type="text" data-draft="tenant" autocomplete="off"
                placeholder="common / consumers / 租户 ID" value="${esc(draft.tenant || config.tenant || 'common')}">
            </div>`}
          </div>
          <div class="field-hint" style="margin-top:8px">
            ${isGoogle
              ? '需要先在 Google Cloud 创建「桌面应用」OAuth 客户端。测试模式下的刷新令牌可能 7 天后失效。'
              : '需要先在 Microsoft Entra 注册应用，添加此回调地址，并授予 IMAP/SMTP 委托权限。'}
            <a href="#" data-action="toggle-add-help">查看步骤</a>
          </div>
        </div>
        <div class="toggle-row">
          <input id="addOAuthSaveSent" type="checkbox" data-draft="save_sent" ${draft.save_sent ? 'checked' : ''}>
          <label for="addOAuthSaveSent"><strong>发送后保存副本到「已发送」</strong>
            Outlook / Gmail 通常会自动保存，开启后可能重复。
          </label>
        </div>
        <div class="alert-box info" style="margin-top:14px;margin-bottom:0">
          ${icon('shield')}
          <div>授权在浏览器中直接与 ${isGoogle ? 'Google' : 'Microsoft'} 完成，MailDesk 只接收访问令牌并加密保存在本机。</div>
        </div>
      </div>`;
  }

  function customServerFields(provider) {
    const draft = addState.draft;
    return `
      <div class="form-section">
        <div class="form-section-title">${icon('server')}服务器设置</div>
        <div class="form-grid">
          <div class="field">
            <label for="addImapHost">IMAP 服务器 <span class="required">*</span></label>
            <input id="addImapHost" type="text" data-draft="imap_host" placeholder="imap.example.com" value="${esc(draft.imap_host)}">
          </div>
          <div class="field">
            <label for="addImapPort">IMAP 端口 <span class="required">*</span></label>
            <input id="addImapPort" type="number" data-draft="imap_port" min="1" max="65535" value="${esc(draft.imap_port || '993')}">
          </div>
          <div class="field span-2">
            <label class="toggle-row" style="border:0;background:transparent;padding:0">
              <input id="addImapSsl" type="checkbox" data-draft="imap_ssl" ${draft.imap_ssl ? 'checked' : ''}>
              <span style="font-size:10.5px;color:var(--muted)">使用 SSL/TLS 连接 IMAP（993 端口通常开启）</span>
            </label>
          </div>
          <div class="field">
            <label for="addSmtpHost">SMTP 服务器 <span class="required">*</span></label>
            <input id="addSmtpHost" type="text" data-draft="smtp_host" placeholder="smtp.example.com" value="${esc(draft.smtp_host)}">
          </div>
          <div class="field">
            <label for="addSmtpPort">SMTP 端口 <span class="required">*</span></label>
            <input id="addSmtpPort" type="number" data-draft="smtp_port" min="1" max="65535" value="${esc(draft.smtp_port || '465')}">
          </div>
          <div class="field">
            <label for="addSmtpSecurity">SMTP 加密方式</label>
            <select id="addSmtpSecurity" data-draft="smtp_security">
              <option value="ssl" ${draft.smtp_security === 'ssl' ? 'selected' : ''}>SSL / TLS（通常 465）</option>
              <option value="starttls" ${draft.smtp_security === 'starttls' ? 'selected' : ''}>STARTTLS（通常 587）</option>
              <option value="none" ${draft.smtp_security === 'none' ? 'selected' : ''}>不加密（不推荐）</option>
            </select>
          </div>
          <div class="field">
            <label for="addUsername">登录用户名 <span class="optional">默认同邮箱</span></label>
            <input id="addUsername" type="text" data-draft="username" placeholder="通常与邮箱地址相同" value="${esc(draft.username)}">
          </div>
        </div>
      </div>`;
  }

  function passwordHint(provider) {
    if (provider.key === 'gmail') return '请使用 Google「应用专用密码」，不是账号主密码。<a href="#" data-action="toggle-add-help">查看获取步骤</a>';
    if (provider.key === 'qq') return '请使用 QQ 邮箱生成的 16 位授权码，不是 QQ 登录密码。<a href="#" data-action="toggle-add-help">如何获取</a>';
    if (provider.key === '163' || provider.key === '126') return '请使用网易邮箱的客户端授权密码。<a href="#" data-action="toggle-add-help">如何获取</a>';
    if (provider.key === 'icloud') return '请使用 Apple ID 的 App 专用密码，并确保 iCloud 邮件已启用。<a href="#" data-action="toggle-add-help">如何获取</a>';
    return '根据邮箱服务商要求填写密码、授权码或应用专用密码。';
  }

  function quickSetupSteps(provider, isOAuth) {
    if (isOAuth) {
      if (provider.oauth_provider === 'google') {
        return [
          '在 Google Cloud Console 创建项目并启用 Gmail 相关 OAuth 同意屏幕。',
          '创建「桌面应用」类型的 OAuth 客户端，复制 Client ID 与 secret。',
          '将本页回调地址添加到客户端允许的重定向 URI（桌面客户端通常自动允许 loopback）。',
          '点击下方「开始 Google 授权」，在弹窗中登录并同意 Gmail 权限。',
        ];
      }
      return [
        '在 Microsoft Entra 注册应用，账户类型包含个人 Microsoft 账户。',
        '添加「移动和桌面应用程序」平台与下方回调地址。',
        '为 Office 365 Exchange Online 添加 IMAP.AccessAsUser.All、SMTP.Send 委托权限。',
        '复制应用程序（客户端）ID，使用 common 租户并完成授权。',
      ];
    }
    if (provider.key === 'gmail') {
      return [
        '为 Google 账号开启两步验证，然后访问 myaccount.google.com/apppasswords。',
        '创建一个应用专用密码（16 位），复制到上方密码框。',
        '确保 Gmail 设置中已启用 IMAP，然后点击「连接并验证」。',
      ];
    }
    if (provider.key === 'qq') {
      return [
        '登录 mail.qq.com，进入设置 → 账号与安全 → 安全设置。',
        '开启 IMAP/SMTP 服务，按提示验证并生成 16 位授权码。',
        '把授权码填入上方密码框（不是 QQ 登录密码），然后连接。',
      ];
    }
    if (provider.key === '163' || provider.key === '126') {
      return [
        '登录邮箱网页版，进入设置 → POP3/SMTP/IMAP。',
        '开启 IMAP/SMTP 服务，并新增一个客户端授权密码。',
        '把授权密码填入上方密码框。MailDesk 会自动发送 IMAP ID 以避免 Unsafe Login。',
      ];
    }
    if (provider.key === 'icloud') {
      return [
        '登录 Apple ID 账户页面，在「登录与安全」中创建 App 专用密码。',
        '把它填入上方密码框，并使用完整的 iCloud 邮箱地址。',
      ];
    }
    return [
      '确认邮箱服务商已开启 IMAP 和 SMTP，并获取授权码或应用密码。',
      '填写 IMAP / SMTP 服务器、端口和加密方式。',
      '点击「连接并验证」，MailDesk 会同时测试收信和发信。',
    ];
  }

  function renderAddError(error) {
    return `<div class="alert-box error">${icon('alert')}<div><strong>${esc(error.message || '连接失败')}</strong>${error.hint ? `<div class="alert-hint">${esc(error.hint)}</div>` : ''}</div></div>`;
  }

  function updateAddFooter() {
    if (!addState || !activeModal || !activeModal.footer) return;
    activeModal.footer.hidden = false;
    if (addState.oauthWaiting) {
      activeModal.footer.innerHTML = `
        <div class="footer-left">${icon('lock')}请在弹出的授权窗口中完成登录</div>
        <button class="button" type="button" data-action="close-modal">关闭</button>`;
      return;
    }
    const isOAuth = addState.authMode === 'oauth';
    const label = addState.loading
      ? (isOAuth ? '正在发起授权…' : '正在验证 IMAP 与 SMTP…')
      : (isOAuth ? '开始授权' : '连接并验证');
    activeModal.footer.innerHTML = `
      <div class="footer-left">${icon('lock')}凭据经 Windows 加密存储</div>
      <button class="button" type="button" data-action="close-modal">取消</button>
      <button class="button primary" type="button" data-action="add-submit" id="addSubmit" ${addState.loading ? 'disabled' : ''}>
        ${addState.loading ? '<span class="spinner"></span>' : ''}${esc(label)}
      </button>`;
  }

  function setAddLoading(loading) {
    if (!addState) return;
    addState.loading = loading;
    updateAddFooter();
  }

  function setAddError(error) {
    if (!addState) return;
    addState.error = error;
    const container = $('#addFormError');
    if (container) {
      container.innerHTML = renderAddError(error);
      container.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }

  async function submitAdd() {
    if (!addState || addState.loading || addState.oauthWaiting) return;
    captureAddDraft();
    const provider = providerByKey(addState.provider);
    const draft = addState.draft;
    if (addState.authMode === 'oauth') {
      if (!draft.client_id || !draft.client_id.trim()) {
        setAddError({ message: '请填写 OAuth 客户端 ID。', hint: '展开快速配置或点击「查看完整说明」了解申请步骤。' });
        return;
      }
      if (provider.oauth_provider === 'google' && !draft.client_secret && !(state.oauth.google && state.oauth.google.has_secret)) {
        setAddError({ message: '请填写 Google Client secret。', hint: 'Google 桌面应用 OAuth 客户端会同时提供客户端 ID 和密钥。' });
        return;
      }
      await startAddOAuth(provider);
      return;
    }
    if (!draft.email || !draft.email.trim()) {
      setAddError({ message: '请填写邮箱地址。' });
      return;
    }
    if (!draft.password) {
      setAddError({ message: `请填写${provider.password_label || '密码或授权码'}。` });
      return;
    }
    if (provider.key === 'custom' && (!draft.imap_host || !draft.smtp_host)) {
      setAddError({ message: '请填写自定义 IMAP 与 SMTP 服务器地址。' });
      return;
    }
    addState.error = null;
    setAddLoading(true);
    const payload = {
      provider: provider.key,
      email: draft.email.trim(),
      display_name: draft.display_name.trim(),
      password: draft.password,
      auth_type: 'password',
      save_sent: Boolean(draft.save_sent),
    };
    if (provider.key === 'custom') {
      Object.assign(payload, {
        imap_host: draft.imap_host.trim(),
        imap_port: Number(draft.imap_port),
        imap_ssl: Boolean(draft.imap_ssl),
        smtp_host: draft.smtp_host.trim(),
        smtp_port: Number(draft.smtp_port),
        smtp_security: draft.smtp_security,
        username: draft.username.trim(),
      });
    }
    try {
      const result = await api('/api/accounts', { method: 'POST', body: payload });
      await finishAccountConnected(result.account);
    } catch (error) {
      setAddLoading(false);
      setAddError(error);
    }
  }

  async function startAddOAuth(provider) {
    if (!addState) return;
    const draft = addState.draft;
    addState.error = null;
    let popup = null;
    if (!state.desktop) {
      try {
        popup = window.open('', 'maildesk-oauth', 'popup=yes,width=590,height=760');
      } catch {
        popup = null;
      }
      if (popup && popup.document) {
        try {
          popup.document.title = '正在打开授权…';
          popup.document.body.innerHTML = '<div style="font-family:Segoe UI,Microsoft YaHei UI,sans-serif;display:grid;place-items:center;height:80vh;color:#55665c;font-size:14px">正在打开授权窗口…</div>';
        } catch { /* ignore */ }
      }
    }
    setAddLoading(true);
    try {
      const result = await api(`/api/oauth/${provider.oauth_provider}/start`, {
        method: 'POST',
        body: {
          client_id: draft.client_id,
          client_secret: draft.client_secret,
          tenant: draft.tenant || 'common',
          save_sent: Boolean(draft.save_sent),
        },
      });
      if (state.desktop) {
        // The desktop shell opens new windows in the system browser.
        window.open(result.auth_url, '_blank', 'noopener');
      } else if (!popup || popup.closed) {
        toast('浏览器阻止了授权弹窗，请点击页面中的链接继续。', 'warn');
      } else {
        popup.location.replace(result.auth_url);
      }
      addState.loading = false;
      addState.oauthWaiting = {
        stateId: result.state,
        authUrl: result.auth_url,
        popup,
      };
      addState.pollEpoch += 1;
      renderAddAccount();
      pollOAuthAdd(addState.pollEpoch, result.state, result.auth_url, popup);
    } catch (error) {
      if (popup && !popup.closed) {
        try { popup.close(); } catch { /* ignore */ }
      }
      setAddLoading(false);
      setAddError(error);
    }
  }

  async function pollOAuthAdd(epoch, oauthState, authUrl, popup) {
    const deadline = Date.now() + 12 * 60 * 1000;
    while (Date.now() < deadline) {
      await sleep(1500);
      if (!addState || addState.pollEpoch !== epoch || !activeModal || !addState.oauthWaiting) return;
      try {
        const result = await api(`/api/oauth/pending/${encodeURIComponent(oauthState)}`);
        if (result.status === 'success' && result.account) {
          if (popup && !popup.closed) {
            try { popup.close(); } catch { /* ignore */ }
          }
          addState.oauthWaiting = null;
          await finishAccountConnected(result.account);
          return;
        }
        if (result.status === 'error') {
          if (popup && !popup.closed) {
            try { popup.close(); } catch { /* ignore */ }
          }
          addState.oauthWaiting = null;
          addState.loading = false;
          setAddError({ message: result.error || '授权未完成。', hint: result.hint || '' });
          renderAddAccount();
          return;
        }
        if (result.status === 'unknown') {
          addState.oauthWaiting = null;
          addState.loading = false;
          setAddError({ message: result.error || '授权请求已失效。', hint: '请关闭窗口后重新开始授权。' });
          renderAddAccount();
          return;
        }
      } catch (error) {
        if (error.status === 401) {
          setAddError(error);
          return;
        }
        // Transient errors while the browser completes the flow are ignored.
      }
    }
    if (addState && addState.pollEpoch === epoch && addState.oauthWaiting) {
      addState.oauthWaiting = null;
      addState.loading = false;
      setAddError({ message: '授权等待超时。', hint: `如果浏览器中已完成授权，请刷新应用；否则关闭后重新开始。` });
      renderAddAccount();
    }
  }

  async function finishAccountConnected(account) {
    closeModal();
    try {
      const data = await api('/api/bootstrap');
      applyBootstrapData(data);
      showApp();
      await selectAccount(account.id, { initial: true });
      startBackgroundSync();
      toast(`${account.email} 已连接`, 'success');
    } catch (error) {
      toast(error.message, 'error', error.hint);
    }
  }

  // ------------------------------------------------------------------
  // Help
  // ------------------------------------------------------------------

  function openHelp(tab = 'qq') {
    const modal = createModal({
      kicker: 'GUIDE & PRIVACY',
      title: '配置指南与安全说明',
      sub: '一次性配置完成后，日常收信和回复都在本机完成。',
      className: 'wide',
      bodyHtml: `<div class="help-layout"><nav class="help-nav" id="helpNav"></nav><div class="help-content" id="helpContent"></div></div>`,
      footerHtml: `<div class="footer-left">${icon('lock')}所有配置与邮件缓存只保存在本机</div><button class="button" type="button" data-action="close-modal">知道了</button>`,
    });
    helpState = { tab };
    renderHelp(modal);
  }

  function renderHelp(modal) {
    if (!helpState) return;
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
        <button class="${helpState.tab === item.id ? 'active' : ''}" type="button" data-action="help-tab" data-tab="${item.id}">
          ${icon(item.icon)}${esc(item.label)}
        </button>`).join('');
    }
    const content = $('#helpContent', modal.body);
    if (content) content.innerHTML = helpContentHtml(helpState.tab);
  }

  function helpContentHtml(tab) {
    const googleRedirect = state.oauth.google ? state.oauth.google.redirect_uri : 'http://127.0.0.1:8765/api/oauth/google/callback';
    const microsoftRedirect = state.oauth.microsoft ? state.oauth.microsoft.redirect_uri : 'http://localhost:8765/api/oauth/microsoft/callback';
    if (tab === 'gmail') {
      return `
        <h2>Gmail：两种连接方式</h2>
        <p class="help-lede">推荐先尝试应用专用密码，配置最少；如果不想开启两步验证，可以使用 OAuth，但需要一次性创建 Google Cloud 客户端。</p>
        <h3><span class="step-number">A</span>应用专用密码（推荐）</h3>
        <ol>
          <li>打开 <a href="https://myaccount.google.com/security" target="_blank" rel="noopener">Google 账号安全设置</a>，为账号开启两步验证。</li>
          <li>访问 <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">应用专用密码</a>，创建一个“邮件 / 其他设备”的密码。</li>
          <li>复制生成的 16 位密码，在 MailDesk 选择 Gmail，使用「授权码 / 应用密码」登录。</li>
          <li>确认 Gmail 网页版「设置 → 转发和 POP/IMAP」中已启用 IMAP。</li>
        </ol>
        <div class="help-callout green"><strong>提示：</strong>应用专用密码只在你开启两步验证后可用，且可以随时在 Google 账号中单独撤销。</div>
        <h3><span class="step-number">B</span>OAuth 授权（进阶）</h3>
        <ol>
          <li>进入 <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener">Google Cloud Console → 凭据</a> 创建一个项目。</li>
          <li>配置 OAuth 同意屏幕，选择 External / Testing，把你的 Gmail 地址加入测试用户，并添加 scope <code>https://mail.google.com/</code>。</li>
          <li>创建凭据 → OAuth 客户端 ID → 应用类型选择「桌面应用」，复制 Client ID 和 Client secret。</li>
          <li>回到 MailDesk 的 Gmail OAuth 表单填入这两个值，点击开始授权。</li>
        </ol>
        <p>回调地址（桌面应用一般不需要手动登记，但请保持完整一致）：</p>
        <div class="help-uri"><code>${esc(googleRedirect)}</code><button type="button" data-action="copy-text" data-copy="${esc(googleRedirect)}" title="复制">${icon('copy')}</button></div>
        <div class="help-callout warning"><strong>注意：</strong>Google OAuth 处于 Testing 状态时，刷新令牌可能在 7 天后失效。长期使用建议使用应用专用密码；若要发布 OAuth 应用，Google 可能要求验证受限的邮件权限。</div>
        <div class="help-footer-note">Gmail IMAP：imap.gmail.com:993 · SMTP：smtp.gmail.com:465</div>`;
    }
    if (tab === 'outlook') {
      return `
        <h2>Outlook / Microsoft 365</h2>
        <p class="help-lede">Microsoft 已经停用 IMAP / SMTP 的密码登录。你必须注册一个 Entra 应用，通过 OAuth 授权后才能读写邮件。</p>
        <h3><span class="step-number">1</span>注册应用</h3>
        <ol>
          <li>打开 <a href="https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade" target="_blank" rel="noopener">Microsoft Entra 应用注册</a>，选择「新注册」。</li>
          <li>账户类型选择「任何组织目录中的账户和个人 Microsoft 账户」，名称可填写 MailDesk。</li>
          <li>重定向 URI 选择平台「移动和桌面应用程序」，填入下方回调地址。</li>
        </ol>
        <div class="help-uri"><code>${esc(microsoftRedirect)}</code><button type="button" data-action="copy-text" data-copy="${esc(microsoftRedirect)}" title="复制">${icon('copy')}</button></div>
        <h3><span class="step-number">2</span>允许公共客户端并添加权限</h3>
        <ol>
          <li>在「身份验证 → 高级设置」中，将「允许公共客户端流」设为「是」。</li>
          <li>进入「API 权限 → 添加权限」，找到 Office 365 Exchange Online，添加委托权限 <code>IMAP.AccessAsUser.All</code> 和 <code>SMTP.Send</code>。</li>
          <li>如为公司账户，点击「代表组织授予管理员同意」；管理员可能需要批准。</li>
        </ol>
        <h3><span class="step-number">3</span>在 MailDesk 连接</h3>
        <ol>
          <li>复制应用注册页面「应用程序（客户端）ID」，粘贴到 MailDesk 的 Client ID 字段。</li>
          <li>租户填 <code>common</code>（个人 + 工作账户）或 <code>consumers</code>（仅个人 Outlook.com）。</li>
          <li>点击「开始授权」，在弹出的 Microsoft 窗口中登录并同意权限。</li>
        </ol>
        <div class="help-callout warning"><strong>常见问题：</strong>若发信时报 SMTP 拒绝，请管理员为邮箱启用 SMTP AUTH。IMAP 服务器为 outlook.office365.com:993，SMTP 为 smtp.office365.com:587（STARTTLS）。</div>`;
    }
    if (tab === 'apple') {
      return `
        <h2>iCloud 与自定义邮箱</h2>
        <p class="help-lede">任何支持 IMAP / SMTP 的邮箱都可以接入。授权码、应用密码或专用密码通常比主密码更安全。</p>
        <h3><span class="step-number">iC</span>iCloud 邮件</h3>
        <ol>
          <li>打开 <a href="https://account.apple.com/account/manage" target="_blank" rel="noopener">Apple ID 账户管理</a>，登录后进入「登录与安全」。</li>
          <li>创建 App 专用密码，复制生成的密码。</li>
          <li>在 MailDesk 选择 iCloud，填写完整 iCloud 邮箱地址与该专用密码。</li>
          <li>确认 iCloud 设置中的「邮件」已开启。</li>
        </ol>
        <div class="help-footer-note">iCloud IMAP：imap.mail.me.com:993 · SMTP：smtp.mail.me.com:587（STARTTLS）</div>
        <h3><span class="step-number">IM</span>自定义 IMAP / SMTP</h3>
        <p>在添加账户窗口选择「自定义 IMAP / SMTP」，填写服务商提供的服务器地址、端口、加密方式和授权码。常见组合：</p>
        <ul>
          <li>IMAP SSL：993 端口；IMAP STARTTLS：143 端口。</li>
          <li>SMTP SSL：465 端口；SMTP STARTTLS：587 端口。</li>
          <li>登录用户名通常就是完整邮箱地址，少数企业邮箱可能不同。</li>
        </ul>
        <div class="help-callout"><strong>无法登录时：</strong>先确认网页版可以正常收信，再检查服务商是否要求应用专用密码或开启 IMAP/SMTP 服务。企业邮箱可能还需要管理员允许 IMAP 客户端访问。</div>`;
    }
    if (tab === 'security') {
      return `
        <h2>安全与隐私</h2>
        <p class="help-lede">MailDesk 是一个本地优先的邮件客户端。它没有账号系统，没有云同步，也不会把你的邮件上传到自有服务器。</p>
        <h3><span class="step-number">1</span>数据存在哪里</h3>
        <p>邮件缓存、账户信息和设置保存在本机的 <code>${esc(state.dataDir || 'data/')}</code> 目录。原始邮件可能包含附件，存放在其中的 <code>raw/</code> 子目录。</p>
        <h3><span class="step-number">2</span>凭据如何保护</h3>
        <ul>
          <li>邮箱授权码和 OAuth 令牌使用 Fernet 加密后写入 SQLite。</li>
          <li>在 Windows 上，加密密钥再由 DPAPI 保护，只能由创建它的 Windows 用户在此电脑上解密。</li>
          <li>应用服务只监听 <code>127.0.0.1</code>，并校验本机会话令牌，局域网内其他设备无法访问。</li>
          <li>HTML 邮件在沙箱 iframe 中显示，脚本被禁用；远程图片默认被阻止，避免跟踪像素泄露阅读行为。</li>
        </ul>
        <h3><span class="step-number">3</span>哪些数据会离开电脑</h3>
        <p>只有直接发往邮箱服务商的协议流量：IMAP 收信、SMTP 发信、OAuth 授权/刷新。邮件内容不会经过 MailDesk 的任何中转服务器。打开外部链接时浏览器会正常请求目标网站。</p>
        <h3><span class="step-number">4</span>建议</h3>
        <ul>
          <li>优先使用应用专用密码或授权码，不要使用邮箱主密码。</li>
          <li>为邮箱账号开启两步验证，并定期撤销不再使用的授权码。</li>
          <li>删除账户时，MailDesk 会同时删除本机缓存；服务商端的邮件不受影响。</li>
        </ul>
        <div class="help-callout green"><strong>没有遥测：</strong>MailDesk 不包含统计、崩溃上报或广告 SDK。</div>
        <div class="help-footer-note">MailDesk ${esc(APP_VERSION)} · 数据目录 ${esc(state.dataDir || '本机 data/')}</div>`;
    }
    return `
      <h2>QQ 邮箱与网易邮箱</h2>
      <p class="help-lede">QQ 和网易都不能使用登录密码连接 IMAP，需要先在网页版开启服务并生成授权码。整个过程只需一次。</p>
      <h3><span class="step-number">QQ</span>QQ 邮箱授权码</h3>
      <ol>
        <li>登录 <a href="https://mail.qq.com" target="_blank" rel="noopener">mail.qq.com</a>，进入「设置 → 账号与安全 → 安全设置」。</li>
        <li>找到「IMAP/SMTP 服务」并开启，按提示用密保手机或微信验证。</li>
        <li>生成 16 位授权码并立即保存。授权码只显示一次。</li>
        <li>在 MailDesk 添加 QQ 邮箱，使用完整邮箱地址 + 授权码，而不是 QQ 密码。</li>
      </ol>
      <div class="help-callout"><strong>提示：</strong>如果你开启了独立密码或邮箱别名，登录用户名仍应填写完整邮箱地址。QQ 的授权码对所有客户端通用，可随时在网页版撤销。</div>
      <h3><span class="step-number">163</span>网易 163 / 126 授权码</h3>
      <ol>
        <li>登录 <a href="https://mail.163.com" target="_blank" rel="noopener">mail.163.com</a> 或 <a href="https://mail.126.com" target="_blank" rel="noopener">mail.126.com</a>。</li>
        <li>进入「设置 → POP3/SMTP/IMAP」，开启 IMAP/SMTP 服务。</li>
        <li>选择「新增授权码」，设置客户端授权密码并保存。</li>
        <li>在 MailDesk 输入邮箱地址和该授权密码。</li>
      </ol>
      <div class="help-callout warning"><strong>网易 Unsafe Login：</strong>网易要求客户端在登录后发送 IMAP ID。MailDesk 已自动处理；如果仍被拒绝，请重新生成授权码，并检查是否开启了 IMAP 服务，而不是只开启 POP3。</div>
      <div class="help-footer-note">QQ IMAP：imap.qq.com:993 · SMTP：smtp.qq.com:465　|　163/126 IMAP：imap.163.com / imap.126.com · SMTP：smtp.163.com / smtp.126.com</div>`;
  }

  // ------------------------------------------------------------------
  // Account settings
  // ------------------------------------------------------------------

  function openAccountSettings(accountId) {
    const account = accountById(accountId);
    if (!account) return;
    const provider = providerByKey(account.provider);
    const isCustom = provider.key === 'custom';
    const isPassword = account.auth_type === 'password';
    const modal = createModal({
      kicker: 'ACCOUNT SETTINGS',
      title: '账户设置',
      sub: '这些设置只影响这台电脑上的 MailDesk。',
      className: 'wide',
      bodyHtml: `
        <div id="settingsError"></div>
        <div class="settings-account-head">
          <span class="sender-avatar" style="${avatarStyle(account.email)}">${esc(initials(account.display_name || account.email))}</span>
          <div class="info">
            <strong>${esc(account.display_name)}</strong>
            <span>${esc(account.email)}</span>
          </div>
          ${providerBadge(provider.key)}
        </div>
        <div class="form-grid">
          <div class="field">
            <label for="settingsName">显示名称</label>
            <input id="settingsName" type="text" value="${esc(account.display_name)}" maxlength="80">
          </div>
          <div class="field">
            <label>连接方式</label>
            <input type="text" value="${esc(isPassword ? '授权码 / 应用密码' : 'OAuth 授权')}" disabled>
          </div>
          <div class="field span-2">
            <label for="settingsSignature">邮件签名 <span class="optional">会预填到新邮件中</span></label>
            <textarea id="settingsSignature" placeholder="例如：&#10;林默&#10;产品设计 · 上海">${esc(account.signature || '')}</textarea>
          </div>
        </div>
        <div style="margin-top:15px">
          <div class="toggle-row">
            <input id="settingsSaveSent" type="checkbox" ${account.save_sent ? 'checked' : ''}>
            <label for="settingsSaveSent"><strong>发送后保存副本到「已发送」</strong>
              大多数服务商会自动保存，开启后可能出现重复副本。仅在你的服务商不自动保存时开启。
            </label>
          </div>
        </div>
        ${isPassword ? `
        <div class="form-section">
          <div class="form-section-title">${icon('lock')}更新授权码 <span class="section-note">留空表示不修改</span></div>
          <div class="field">
            <label for="settingsPassword">${esc(provider.password_label || '新密码 / 授权码')}</label>
            <input id="settingsPassword" type="password" autocomplete="new-password" placeholder="仅在需要更换授权码时填写">
            <div class="field-hint">保存时会重新验证 IMAP 与 SMTP，验证通过后才会替换旧凭据。</div>
          </div>
        </div>` : `
        <div class="form-section">
          <div class="form-section-title">${icon('shield')}OAuth 授权</div>
          <p style="margin:0 0 10px;color:var(--muted);font-size:10.5px;line-height:1.7">如果授权过期、换设备或修改了 Microsoft 应用权限，可以重新授权。新令牌会覆盖旧令牌，不会创建重复账户。</p>
          <button class="button small" type="button" data-action="reauth-account" data-id="${esc(account.id)}">${icon('refresh')}重新授权</button>
        </div>`}
        ${isCustom ? customSettingsFields(account) : ''}
        <div class="settings-danger">
          <h4>删除这个账户</h4>
          <p>从 MailDesk 移除账户及其本地邮件缓存和凭据。邮箱服务器上的邮件不会被删除。</p>
          <button class="button small danger" type="button" data-action="delete-account" data-id="${esc(account.id)}">${icon('trash')}删除账户</button>
        </div>`,
      footerHtml: `
        <div class="footer-left" id="settingsTestResult">${icon('lock')}凭据在本机加密保存</div>
        <button class="button" type="button" data-action="test-settings" data-id="${esc(account.id)}">${icon('shield')}测试连接</button>
        <button class="button primary" type="button" data-action="save-settings" data-id="${esc(account.id)}">保存设置</button>`,
    });
    activeSettings = { accountId, error: null, testing: false, modal };
  }

  function customSettingsFields(account) {
    return `
      <div class="form-section">
        <div class="form-section-title">${icon('server')}服务器设置 <span class="section-note">修改后会重新验证</span></div>
        <div class="form-grid">
          <div class="field">
            <label for="settingsImapHost">IMAP 服务器</label>
            <input id="settingsImapHost" type="text" value="${esc(account.imap_host || '')}">
          </div>
          <div class="field">
            <label for="settingsImapPort">IMAP 端口</label>
            <input id="settingsImapPort" type="number" min="1" max="65535" value="${esc(account.imap_port || 993)}">
          </div>
          <div class="field">
            <label for="settingsSmtpHost">SMTP 服务器</label>
            <input id="settingsSmtpHost" type="text" value="${esc(account.smtp_host || '')}">
          </div>
          <div class="field">
            <label for="settingsSmtpPort">SMTP 端口</label>
            <input id="settingsSmtpPort" type="number" min="1" max="65535" value="${esc(account.smtp_port || 465)}">
          </div>
        </div>
      </div>`;
  }

  function showSettingsError(error) {
    if (!activeSettings || !activeSettings.modal) return;
    const container = $('#settingsError', activeSettings.modal.body);
    if (container) {
      container.innerHTML = renderAddError(error);
      container.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }

  async function saveAccountSettings(button) {
    if (!activeSettings) return;
    const account = accountById(activeSettings.accountId);
    if (!account) return;
    const payload = {
      display_name: ($('#settingsName') || {}).value || '',
      signature: ($('#settingsSignature') || {}).value || '',
      save_sent: Boolean($('#settingsSaveSent') && $('#settingsSaveSent').checked),
    };
    const password = $('#settingsPassword');
    if (password && password.value.trim()) payload.password = password.value.trim();
    if (account.provider === 'custom') {
      payload.imap_host = ($('#settingsImapHost') || {}).value || '';
      payload.imap_port = Number(($('#settingsImapPort') || {}).value || 993);
      payload.smtp_host = ($('#settingsSmtpHost') || {}).value || '';
      payload.smtp_port = Number(($('#settingsSmtpPort') || {}).value || 465);
    }
    setButtonLoading(button, true, '保存并验证…');
    try {
      const result = await api(`/api/accounts/${encodeURIComponent(account.id)}`, { method: 'PATCH', body: payload });
      const updated = result.account;
      state.accounts = state.accounts.map((item) => (item.id === updated.id ? { ...item, ...updated } : item));
      renderRail();
      renderSidebar({ preserveScroll: true });
      closeModal();
      toast('账户设置已保存', 'success');
    } catch (error) {
      showSettingsError(error);
      setButtonLoading(button, false);
    }
  }

  async function testSettings(button) {
    if (!activeSettings) return;
    const accountId = activeSettings.accountId;
    const resultEl = $('#settingsTestResult');
    if (resultEl) resultEl.innerHTML = `<span class="spinner"></span>正在验证 IMAP 与 SMTP…`;
    setButtonLoading(button, true, '验证中…');
    try {
      const result = await api(`/api/accounts/${encodeURIComponent(accountId)}/test`, { method: 'POST' });
      updateAccountConnection(accountId, result.account ? { account: result.account } : {});
      renderRail();
      renderSidebar({ preserveScroll: true });
      if (resultEl && resultEl.isConnected) resultEl.innerHTML = `<span class="dot-ok"></span>连接正常，文件夹列表已更新`;
      toast('IMAP 与 SMTP 连接测试通过', 'success');
      await loadFolders({ refresh: true });
    } catch (error) {
      updateAccountConnection(accountId, { error });
      renderRail();
      renderSidebar({ preserveScroll: true });
      if (resultEl && resultEl.isConnected) resultEl.innerHTML = `<span class="dot-err"></span>${esc(error.message)}`;
      toast(error.message, 'error', error.hint);
    } finally {
      setButtonLoading(button, false);
    }
  }

  async function deleteAccount(accountId) {
    const account = accountById(accountId);
    if (!account) return;
    const confirmed = window.confirm(`确定从 MailDesk 删除 ${account.email} 吗？\n\n本地缓存和凭据会被清除，邮箱服务器上的邮件不会受影响。`);
    if (!confirmed) return;
    try {
      await api(`/api/accounts/${encodeURIComponent(accountId)}`, { method: 'DELETE' });
      closeModal();
      const data = await api('/api/bootstrap');
      applyBootstrapData(data);
      if (!state.accounts.length) {
        state.selectedAccountId = null;
        state.detail = null;
        state.selectedMessageId = null;
        showOnboarding();
        return;
      }
      showApp();
      const next = state.accounts[0];
      await selectAccount(next.id, { initial: true });
      toast('账户已删除', 'success');
    } catch (error) {
      toast(error.message, 'error', error.hint);
    }
  }

  // ------------------------------------------------------------------
  // Modal plumbing
  // ------------------------------------------------------------------

  function createModal({ kicker = '', title = '', sub = '', bodyHtml = '', footerHtml = '', className = '', onClose = null, focus = true }) {
    closeModal();
    previousFocus = document.activeElement;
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
    activeModal = {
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
    return activeModal;
  }

  function closeModal() {
    oauthPollEpoch += 1;
    if (addState) addState.pollEpoch += 1;
    const modal = activeModal;
    if (modal && typeof modal.onClose === 'function') {
      try { modal.onClose(); } catch { /* ignore */ }
    }
    const root = $('#modalRoot');
    if (root) {
      root.innerHTML = '';
      root.classList.remove('active');
    }
    state.modalOpen = false;
    activeModal = null;
    activeCompose = null;
    activeSettings = null;
    helpState = null;
    addState = null;
    if (previousFocus && typeof previousFocus.focus === 'function') {
      try { previousFocus.focus(); } catch { /* ignore */ }
    }
    previousFocus = null;
  }

  // ------------------------------------------------------------------
  // Action handling
  // ------------------------------------------------------------------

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
        if (helpState) {
          helpState.tab = element.dataset.tab || 'qq';
          renderHelp(activeModal);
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
      case 'forward':
        if (state.detail) openCompose('forward', state.detail);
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
      case 'close-sidebar':
        $('#app').classList.remove('sidebar-open');
        $('#mobileScrim').hidden = true;
        break;
      case 'choose-provider': {
        if (!addState || addState.loading || addState.oauthWaiting) break;
        captureAddDraft();
        addState.provider = element.dataset.provider;
        const provider = providerByKey(addState.provider);
        addState.authMode = provider.default_auth || 'password';
        addState.error = null;
        addState.showHelp = false;
        addState.oauthWaiting = null;
        addState.pollEpoch += 1;
        renderAddAccount();
        break;
      }
      case 'switch-auth': {
        if (!addState || addState.loading || addState.oauthWaiting) break;
        captureAddDraft();
        addState.authMode = element.dataset.auth || 'password';
        addState.error = null;
        addState.oauthWaiting = null;
        addState.pollEpoch += 1;
        renderAddAccount();
        break;
      }
      case 'toggle-add-help':
        if (!addState) break;
        captureAddDraft();
        addState.showHelp = !addState.showHelp;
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
        if (!activeCompose) break;
        activeCompose.files.splice(Number(element.dataset.index), 1);
        renderComposeFiles();
        break;
      }
      case 'send-compose':
        await sendCompose();
        break;
      case 'save-settings':
        await saveAccountSettings(element);
        break;
      case 'test-settings':
        await testSettings(element);
        break;
      case 'delete-account':
        await deleteAccount(element.dataset.id);
        break;
      case 'reauth-account': {
        if (!activeSettings) break;
        const account = accountById(activeSettings.accountId);
        if (!account) break;
        const provider = providerByKey(account.provider);
        closeModal();
        openAddAccount({ provider: provider.key, authMode: 'oauth' });
        break;
      }
      default:
        break;
    }
  }

  // ------------------------------------------------------------------
  // Events
  // ------------------------------------------------------------------

  function bindGlobalEvents() {
    if (eventsBound) return;
    eventsBound = true;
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
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => {
          loadMessages({ reset: true, autoSync: false });
        }, 320);
      }
      if (target.closest('#addAccountBody') && target.dataset.draft) {
        onAddFieldInput(event);
      }
    });

    document.addEventListener('change', (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      if (target.closest('#addAccountBody') && target.dataset.draft) {
        onAddFieldInput(event);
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
        if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && activeCompose) {
          event.preventDefault();
          await sendCompose();
        }
        if (event.key === 'Tab') trapModalFocus(event);
        return;
      }
      if (typing) return;
      // Single-key shortcuts must not swallow browser/OS chords such as
      // Ctrl+R (reload), Ctrl+N or Ctrl+U.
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
      } else if (event.key.toLowerCase() === 'u' && state.detail) {
        event.preventDefault();
        await markUnread(state.detail.id);
      } else if (event.key.toLowerCase() === 'j' || event.key.toLowerCase() === 'k') {
        event.preventDefault();
        await navigateMessages(event.key.toLowerCase() === 'j' ? 1 : -1);
      }
    });

    document.addEventListener('keydown', async (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const target = event.target;
      if (!(target instanceof Element)) return;
      // Nested controls (star button, links) keep their own keyboard handling.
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
      if (autoSyncTimer) clearInterval(autoSyncTimer);
    });

    startBackgroundSync();
  }

  function trapModalFocus(event) {
    if (!activeModal) return;
    const focusables = $$('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])', activeModal.modal)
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

  async function navigateMessages(direction) {
    if (!state.messages.length) return;
    const index = state.messages.findIndex((message) => message.id === state.selectedMessageId);
    let nextIndex;
    if (index < 0) nextIndex = direction > 0 ? 0 : state.messages.length - 1;
    else nextIndex = Math.min(state.messages.length - 1, Math.max(0, index + direction));
    const next = state.messages[nextIndex];
    if (!next || next.id === state.selectedMessageId) return;
    await openMessage(next.id);
    const element = $(`.message-item[data-id="${CSS.escape(next.id)}"]`);
    if (element) element.scrollIntoView({ block: 'nearest' });
  }

  // ------------------------------------------------------------------
  // Start
  // ------------------------------------------------------------------

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
