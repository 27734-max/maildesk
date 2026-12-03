export const TOKEN = (document.querySelector('meta[name="maildesk-token"]') || {}).content || '';
export const APP_VERSION = (document.querySelector('meta[name="maildesk-version"]') || {}).content || '1.0.0';

export const PROVIDER_ORDER = ['gmail', 'outlook', 'qq', '163', '126', 'icloud', 'custom'];
export const FOLDER_ORDER = ['inbox', 'flagged', 'drafts', 'sent', 'archive', 'all', 'junk', 'trash'];
export const UNIFIED_ID = '__unified__';
export const AVATAR_PALETTES = [
  ['#e2f1ea', '#2f6b58'],
  ['#faeae5', '#9a5441'],
  ['#e8eef8', '#46648e'],
  ['#efeaf8', '#6b5797'],
  ['#eaf0f2', '#506c76'],
  ['#e4f0f2', '#346975'],
  ['#f5e9ee', '#92536a'],
  ['#e8f0e3', '#597243'],
];

export const state = {
  accounts: [],
  providers: [],
  oauth: {},
  version: APP_VERSION,
  dataDir: '',
  desktop: false,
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
  modalOpen: false,
};

export const ui = {
  activeModal: null,
  activeCompose: null,
  activeSettings: null,
  addState: null,
  helpState: null,
  searchTimer: null,
  draftTimer: null,
  autoSyncTimer: null,
  desktopActionTimer: null,
  previousFocus: null,
  eventsBound: false,
  starInFlight: new Set(),
};
