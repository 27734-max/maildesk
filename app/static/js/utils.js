import { api } from './api.js';
import {
  FOLDER_ORDER,
  PROVIDER_ORDER,
  UNIFIED_ID,
  state,
} from './state.js';

const THEME_STORAGE_KEY = 'maildesk.theme';

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[char]));
}

export function safeColor(value, fallback = '#185C4B') {
  return /^#[0-9a-f]{6}$/i.test(String(value || '')) ? value : fallback;
}

export function icon(name, extra = '') {
  return `<svg class="icon ${extra}" aria-hidden="true"><use href="#i-${esc(name)}"></use></svg>`;
}

export function hashString(value) {
  let hash = 0;
  const text = String(value || '');
  for (let i = 0; i < text.length; i += 1) {
    hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
  }
  return Math.abs(hash);
}

export function initials(value) {
  const text = String(value || '').trim();
  if (!text) return '?';
  if (/[\u3400-\u9fff]/.test(text)) return text.slice(0, 1);
  const parts = text.replace(/@.*$/, '').split(/[\s._-]+/).filter(Boolean);
  if (!parts.length) return '?';
  return (parts[0][0] + (parts[1] ? parts[1][0] : '')).toUpperCase().slice(0, 2);
}

export function avatarStyle(seed) {
  const tone = ['surface-well', 'chip-sage', 'chip-mist'][hashString(seed) % 3];
  return `--avatar-bg:color-mix(in srgb, var(--${tone}) 45%, var(--surface-soft));--avatar-ink:var(--ink-soft)`;
}

export function firstAddress(addresses) {
  return Array.isArray(addresses) && addresses.length ? addresses[0] : null;
}

export function senderName(message) {
  const first = firstAddress(message && message.from);
  if (!first) return '未知发件人';
  return first.name || (first.email ? first.email.split('@')[0] : '未知发件人');
}

export function addressDisplay(address) {
  if (!address) return '';
  return address.name ? `${address.name} <${address.email}>` : (address.email || '');
}

export function addressList(addresses) {
  if (!Array.isArray(addresses) || !addresses.length) return '';
  return addresses.map(addressDisplay).join('，');
}

export function accountById(id) {
  return state.accounts.find((account) => account.id === id) || null;
}

export function isUnified() {
  return state.selectedAccountId === UNIFIED_ID;
}

export function unifiedUnread() {
  return state.accounts.reduce((sum, account) => sum + Number(account.inbox_unread || 0), 0);
}

export function connectionState(account) {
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

export function updateAccountConnection(accountId, { error = null, account = null } = {}) {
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

export function providerByKey(key) {
  return state.providers.find((provider) => provider.key === key) || {
    key: key || 'custom', label: key || '邮箱', short: 'MAIL', color: '#185C4B',
    auth_modes: ['password'], default_auth: 'password', help: 'custom',
  };
}

export function providerOrdered() {
  return PROVIDER_ORDER.map(providerByKey).filter(Boolean);
}

export function providerBadge(providerKey, size = '') {
  const provider = providerByKey(providerKey);
  return `<span class="provider-badge ${size}" style="--provider-color:${safeColor(provider.color)}">${esc(provider.short)}</span>`;
}

export function providerStripName(provider) {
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

export function formatListDate(timestamp) {
  const ts = Number(timestamp);
  if (!Number.isFinite(ts) || ts <= 0) return '日期未知';
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return '日期未知';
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

export function formatFullDate(timestamp) {
  const ts = Number(timestamp);
  if (!Number.isFinite(ts) || ts <= 0) return '日期未知';
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return '日期未知';
  try {
    return new Intl.DateTimeFormat('zh-CN', {
      year: 'numeric', month: 'long', day: 'numeric', weekday: 'short',
      hour: '2-digit', minute: '2-digit', hour12: false,
    }).format(date).replace(/(日)(周)/, '$1 $2');
  } catch {
    return date.toLocaleString('zh-CN');
  }
}

export function dayGroup(timestamp) {
  const ts = Number(timestamp);
  if (!Number.isFinite(ts) || ts <= 0) return '日期未知';
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return '日期未知';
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

export function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(value < 10 * 1024 ? 1 : 0)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

export function relativeSync(iso) {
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

export function folderDisplayName(folder) {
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

export function folderIcon(folder) {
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

export function folderSort(a, b) {
  const ai = FOLDER_ORDER.indexOf(a.special_use);
  const bi = FOLDER_ORDER.indexOf(b.special_use);
  if (ai >= 0 && bi >= 0) return ai - bi;
  if (ai >= 0) return -1;
  if (bi >= 0) return 1;
  return a.name.localeCompare(b.name, 'zh-CN');
}

export function addToSet(set, value) {
  if (set.size > 4000) set.clear();
  set.add(value);
}

export function setButtonLoading(button, loading, label = '处理中…') {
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

export function fileTypeLabel(filename, contentType) {
  const ext = String(filename || '').split('.').pop();
  if (ext && ext !== filename && ext.length <= 5 && /^[a-z0-9]+$/i.test(ext)) return ext.toUpperCase();
  const type = String(contentType || '').split('/').pop();
  return (type || 'FILE').slice(0, 5).toUpperCase();
}

export async function runWithConcurrency(items, concurrency, worker) {
  const list = Array.from(items);
  if (!list.length) return;
  let index = 0;
  const workers = Array.from({ length: Math.min(concurrency, list.length) }, async () => {
    while (index < list.length) {
      const current = list[index];
      index += 1;
      await worker(current);
    }
  });
  await Promise.all(workers);
}

export function toast(message, type = 'info', hint = '') {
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

export function getThemePreference() {
  try {
    const value = localStorage.getItem(THEME_STORAGE_KEY);
    if (value === 'light' || value === 'dark' || value === 'system') return value;
  } catch { /* ignore */ }
  return 'system';
}

export function resolveTheme(pref = getThemePreference()) {
  if (pref === 'dark' || pref === 'light') return pref;
  const prefersDark = Boolean(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
  return prefersDark ? 'dark' : 'light';
}

export function applyTheme(pref = getThemePreference(), { persist = false } = {}) {
  const normalized = (pref === 'light' || pref === 'dark' || pref === 'system') ? pref : 'system';
  if (persist) {
    try { localStorage.setItem(THEME_STORAGE_KEY, normalized); } catch { /* ignore */ }
  }
  const resolved = resolveTheme(normalized);
  document.documentElement.dataset.theme = resolved;
  const themeMeta = document.querySelector('meta[name="theme-color"]');
  if (themeMeta) {
    themeMeta.setAttribute('content', getComputedStyle(document.documentElement).getPropertyValue(resolved === 'dark' ? '--paper' : '--accent').trim());
  }
  const button = $('#railTheme');
  if (button) {
    const labelMap = { system: '跟随系统', light: '浅色主题', dark: '深色主题' };
    const iconMap = { system: 'contrast', light: 'sun', dark: 'moon' };
    button.title = `外观主题：${labelMap[normalized]}（点击切换）`;
    button.setAttribute('aria-label', `外观主题：${labelMap[normalized]}，点击切换`);
    button.innerHTML = icon(iconMap[normalized]);
  }
  const frame = $('#emailFrame');
  if (frame && frame.src) {
    try {
      const url = new URL(frame.src, window.location.origin);
      if (url.searchParams.get('theme') !== resolved) {
        url.searchParams.set('theme', resolved);
        frame.src = url.toString();
      }
    } catch { /* ignore */ }
  }
  if (state.desktop) {
    reportDesktopTheme(resolved);
  }
  return resolved;
}

export async function reportDesktopTheme(theme = resolveTheme()) {
  if (!state.desktop) return;
  try {
    await api('/api/desktop/theme', {
      method: 'POST',
      body: { theme: theme === 'dark' ? 'dark' : 'light' },
    });
  } catch {
    // Best-effort native title bar sync; never disrupt UI flows.
  }
}

export function cycleTheme() {
  const current = getThemePreference();
  const next = current === 'system' ? 'light' : (current === 'light' ? 'dark' : 'system');
  applyTheme(next, { persist: true });
  const labelMap = { system: '跟随系统', light: '浅色主题', dark: '深色主题' };
  toast(`外观已切换为「${labelMap[next]}」`, 'info');
  return next;
}

export async function reportDesktopTrayState({
  unread = null,
  newMessages = 0,
  latestSubject = '',
  latestSender = '',
} = {}) {
  if (!state.desktop) return;
  const totalUnread = unread == null
    ? state.accounts.reduce((sum, account) => sum + Number(account.total_unread || 0), 0)
    : Math.max(0, Number(unread) || 0);
  try {
    await api('/api/desktop/tray-state', {
      method: 'POST',
      body: {
        unread: totalUnread,
        new_messages: Math.max(0, Number(newMessages) || 0),
        latest_subject: latestSubject || '',
        latest_sender: latestSender || '',
      },
    });
  } catch {
    // Best-effort tray update; never disrupt UI flows.
  }
}
