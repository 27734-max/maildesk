import { TOKEN } from './state.js';

export class ApiError extends Error {
  constructor(message, { code = 'error', hint = '', status = 0 } = {}) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.hint = hint;
    this.status = status;
  }
}

export async function api(path, options = {}) {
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
  } catch {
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

export async function downloadBlob(path, fallbackName = 'download') {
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
