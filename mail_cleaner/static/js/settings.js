// Ayarlar sayfası: formu kaydeder; veri klasörü, yedek ve CSV düğmeleri.
const noticeBox = document.getElementById('notice');

function show(text, error = false) {
  noticeBox.textContent = text;
  noticeBox.style.color = error ? 'var(--err)' : 'var(--ok)';
}

async function post(url, payload = {}) {
  let res;
  try {
    res = await localRequest(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  } catch (err) {
    throw new Error(t('api.unreachable'));
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || t('err.unexpected'));
  return data;
}

async function run(action) {
  try { await action(); } catch (err) { show(err.message, true); }
}

const settingsForm = document.getElementById('settingsForm');
const settingsSnapshot = () => JSON.stringify([...new FormData(settingsForm)]);
let savedSettings = settingsSnapshot();
let leaving = false;
function isSettingsDirty() {
  return settingsSnapshot() !== savedSettings;
}
window.canLeavePage = destination => {
  if (destination?.startsWith('/settings#') || !isSettingsDirty()) return true;
  leaving = confirm(t('settings.leave'));
  return leaving;
};
window.addEventListener('beforeunload', event => {
  if (!leaving && isSettingsDirty()) {
    event.preventDefault();
    event.returnValue = true;
  }
});
window.addEventListener('pageshow', () => { leaving = false; });
window.onActiveAccountChanged = async account => {
  document.documentElement.dataset.account = account;
  for (const id of ['accountPick', 'csvAccount']) {
    const select = document.getElementById(id);
    if (!select) continue;
    if (![...select.options].some(option => option.value === account)) select.add(new Option(account, account));
    select.value = account;
  }
  document.dispatchEvent(new Event('accountchange'));
  const badge = document.getElementById('notifCount');
  badge.hidden = true;
  try {
    const response = await localRequest('/api/notifications/unread?account=' + encodeURIComponent(account));
    if (!response.ok) return;
    const {unread} = await response.json();
    if (document.documentElement.dataset.account !== account) return;
    badge.textContent = unread;
    badge.hidden = !unread;
  } catch { /* Keep another account's count hidden while offline. */ }
};
settingsForm.addEventListener('submit', e => {
  e.preventDefault();
  const form = e.target;
  const language = form.LANGUAGE.value;
  const submitted = settingsSnapshot();
  run(async () => {
    await post('/api/settings', {
      LANGUAGE: language, DEFAULT_SCOPE: form.DEFAULT_SCOPE.value,
      GMAIL_QUOTA_PER_MINUTE: form.GMAIL_QUOTA_PER_MINUTE.value, COMPACT_FILES: form.COMPACT_FILES.checked ? '1' : '0',
      COUNT_ATTACHMENTS: form.COUNT_ATTACHMENTS.checked ? '1' : '0',
      CHECK_ON_OPEN: form.CHECK_ON_OPEN.checked ? '1' : '0',
      RUN_IN_BACKGROUND: form.RUN_IN_BACKGROUND.type === 'checkbox' ? (form.RUN_IN_BACKGROUND.checked ? '1' : '0') : form.RUN_IN_BACKGROUND.value,
      BACKGROUND_CHECK_MINUTES: form.BACKGROUND_CHECK_MINUTES.value,
    });
    savedSettings = submitted;
    if (isSettingsDirty()) return;
    for (const field of form.elements) {
      if (field.type === 'checkbox') field.defaultChecked = field.checked;
      else if (field.options) for (const option of field.options) option.defaultSelected = option.selected;
      else if (field.tagName === 'INPUT') field.defaultValue = field.value;
    }
    if (language) { document.cookie = `lang=${language}; path=/; max-age=${365 * 24 * 3600}; SameSite=Lax`; location.reload(); return; }
    show(t('settings.saved'));
  });
});

document.getElementById('openData').addEventListener('click', () => run(async () => { await post('/api/data/open'); }));
document.getElementById('backupData').addEventListener('click', () => run(async () => {
  const r = await post('/api/data/backup');
  show(t('settings.backup_done', { path: r.path }));
}));
document.getElementById('exportCsv')?.addEventListener('click', () => run(async () => {
  const r = await post('/api/export/csv', { account: document.getElementById('csvAccount').value });
  show(t('settings.csv_done', { path: r.path }));
}));

// Oturum açılışında başlatma: kutu sistemin gerçek durumunu gösterir; değişiklik hemen uygulanır (Kaydet gerekmez).
const loginItem = document.getElementById('loginItem');
if (loginItem) {
  const note = document.getElementById('loginItemNote');
  const showState = r => {
    loginItem.checked = r.enabled;
    loginItem.disabled = !r.available;
    note.hidden = !r.note;
    note.textContent = r.note || '';
  };
  localRequest('/api/login-item').then(r => r.json()).then(showState).catch(() => {});
  loginItem.addEventListener('change', () => run(async () => {
    const enabled = loginItem.checked;
    try {
      showState(await post('/api/login-item', { enabled }));
    } catch (err) {
      loginItem.checked = !enabled;
      throw err;
    }
  }));
}

async function credentials() {
  const response = await localRequest('/api/data/keychain');
  if (!response.ok) throw new Error(t('err.unexpected'));
  const data = await response.json();
  document.getElementById('credentials').replaceChildren(...data.accounts.map(item => {
    const row = document.createElement('p');
    const label = item.status === 'keychain' ? t('data.chain') : item.status === 'file' ? t('data.file') : t('summary.out');
    row.textContent = item.account + ' · ' + label + ' ';
    if (data.available && !item.external && (item.status === 'file' || item.legacy_kept)) {
      const button = document.createElement('button');
      button.textContent = item.legacy_kept ? t('data.clean') : t('data.move');
      button.onclick = () => run(async () => {
        if (!confirm(item.account + ' · ' + button.textContent + '?')) return;
        button.disabled = true;
        try {
          await post('/api/data/keychain',{account:item.account,confirmed:true,keep_legacy:!item.legacy_kept});
          await credentials();
        } finally { button.disabled = false; }
      });
      row.append(button);
    }
    return row;
  }));
}
run(credentials);
document.getElementById('restoreForm').onsubmit = e => {
  e.preventDefault();
  if (!confirm(t('data.confirm'))) return;
  run(async () => {
    const res = await localRequest('/api/data/restore',{method:'POST',body:new FormData(e.target)});
    const result = await res.json();
    if (!res.ok) throw new Error(result.error || t('err.unexpected'));
    show(t('data.result',result));
    noticeBox.scrollIntoView();
    await credentials();
  });
};
