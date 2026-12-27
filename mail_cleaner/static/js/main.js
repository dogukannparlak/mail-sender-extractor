// --- Olaylar -----------------------------------------------------------------

$('scanBtn').addEventListener('click', () => scanInbox());
$('fullScanBtn').addEventListener('click', () => scanInbox(true));
$('scanAllBtn').addEventListener('click', () => scanAllAccounts());
$('fullScanAllBtn').addEventListener('click', () => scanAllAccounts(true));
$('checkNewBtn').addEventListener('click', checkUnread);
$('cancelScanBtn').addEventListener('click', cancelScan);
$('deleteBtn').addEventListener('click', deleteSelected);
$('unsubBtn').addEventListener('click', unsubscribeSelected);
$('trashUnsubBtn').addEventListener('click', () => deleteSenders(exitedSenders()));
$('undoBtn').addEventListener('click', showHistory);

$('searchInput').addEventListener('input', e => {
  state.searchText = e.target.value.trim().toLocaleLowerCase(window.LANG);
  if (state.data) render();
});
$('linkFilter').addEventListener('change', e => {
  state.linkFilter = e.target.value;
  if (state.data) render();
});
$('quietFilter').addEventListener('change', e => {
  state.quietMonths = Number(e.target.value) || 0;
  if (state.data) render();
});
$('freqFilter').addEventListener('change', e => {
  state.minPerWeek = Number(e.target.value) || 0;
  if (state.data) render();
});
setupMultiSelect($('categorySelect'));
$('categorySelect').addEventListener('change', () => {
  state.categoryFilters = $('categorySelect').values();
  if (state.data) render();
});
$('viewSelect').addEventListener('change', e => {
  state.viewMode = e.target.value;
  // "Adres sayısı" sıralaması yalnız alan adı görünümünde anlamlı: alan adı başına kaç adres var.
  const domainView = state.viewMode === 'domain';
  document.querySelectorAll('#sortSelect [data-domain-only]').forEach(o => { o.hidden = !domainView; o.disabled = !domainView; });
  if (!domainView && state.sortMode.startsWith('members_')) {
    state.sortMode = 'count_desc';
    $('sortSelect').value = 'count_desc';
  }
  state.openPanels.clear();
  if (state.data) render();
});
$('sortSelect').addEventListener('change', e => {
  state.sortMode = e.target.value;
  if (state.data) render();
});
// Kapsam değişince önizlemeler yeni kapsamla yeniden yüklensin; açık paneller açık kalır.
$('scopeSelect').addEventListener('change', e => {
  state.scope = e.target.value;
  closePreview(true);
  state.previewCache.clear();
  if (state.data) render();
});

// Yalnız ekranda görünen (ve korunmayan) satırları seçer ya da bırakır.
$('selectAll').addEventListener('change', e => {
  const checked = e.target.checked;
  for (const m of eligibleRows()) {
    if (checked) state.selected.add(m.gonderen);
    else state.selected.delete(m.gonderen);
  }
  visibleCheckboxes().forEach(syncRowCheckbox);
  updateSelection();
});

$('accountSelect').addEventListener('change', e => switchAccount(e.target.value));
$('addAccountBtn').addEventListener('click', addAccount);
$('clientFileInput').addEventListener('change', async e => {
  const file = e.target.files[0];
  if (!file) return;
  $('addAccountDialog').close();
  try {
    await signIn({ client: await readClientFile(file) });
  } catch (err) {
    notifyError(t('account.add_failed'), err);
  }
});
$('useSharedClientBtn').addEventListener('click', () => {
  $('addAccountDialog').close();
  signIn({});
});
$('removeAccountBtn').addEventListener('click', removeAccount);
$('reauthBtn').addEventListener('click', () => signIn({ pending: state.account, reauth: true }, state.account));

// Menü çubuğundaki "Tüm hesapları tara" pencereyi /?scan=all ile açar: bütün hesaplar taranır.
async function scanFromMenuBar() {
  const params = new URLSearchParams(location.search);
  if (params.get('scan') !== 'all') return false;
  history.replaceState(null, '', location.pathname);
  if (state.accounts.length && !state.busy) await scanAllAccounts();
  return true;
}

loadAccounts().then(async () => {
  if (location.hash === '#add') { history.replaceState(null, '', '/'); addAccount(); }
  else if (location.hash === '#filters' || location.hash === '#history') {
    const action = location.hash === '#filters' ? showRules : showHistory;
    history.replaceState(null, '', '/');
    await action();
  } else if (!await scanFromMenuBar()) await checkOnOpen();
})
  .catch(err => notifyError(t('account.load_failed'), err));

const header = document.querySelector('header');
new ResizeObserver(() => {
  document.documentElement.style.setProperty('--notice-top', (header.offsetHeight + 8) + 'px');
}).observe(header);

const scanMenu = $('scanMenu');
const scanMenuButton = $('scanMenuBtn');
const moreTools = $('moreTools');
function scanOptions() {
  return [...scanMenu.querySelectorAll('button:enabled:not([hidden])')];
}
function setScanMenu(open, last = false) {
  scanMenu.hidden = !open;
  scanMenuButton.setAttribute('aria-expanded', String(open));
  if (open) {
    moreTools.open = false;
    scanOptions().at(last ? -1 : 0)?.focus();
  }
}
scanMenuButton.onclick = () => setScanMenu(scanMenu.hidden);
scanMenuButton.onkeydown = e => {
  if (['ArrowDown','ArrowUp'].includes(e.key)) {
    e.preventDefault();
    setScanMenu(true, e.key === 'ArrowUp');
  }
};
scanMenu.onkeydown = e => {
  const options = scanOptions();
  const index = options.indexOf(document.activeElement);
  if (e.key === 'Tab') { setScanMenu(false); scanMenuButton.focus(); return; }
  if (!['ArrowDown','ArrowUp','Home','End'].includes(e.key)) return;
  e.preventDefault();
  const next = e.key === 'Home' ? 0 : e.key === 'End' ? -1 : (index + (e.key === 'ArrowUp' ? -1 : 1)) % options.length;
  options.at(next)?.focus();
};
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || (scanMenu.hidden && !moreTools.open)) return;
  e.stopImmediatePropagation();
  if (moreTools.open) {
    moreTools.open = false;
    moreTools.querySelector('summary').focus();
  } else {
    setScanMenu(false);
    scanMenuButton.focus();
  }
}, true);
document.addEventListener('click', e => {
  if (!e.target.closest('#scanMenuBtn')) setScanMenu(false);
  if (!moreTools.contains(e.target) || e.target.closest('button')) moreTools.open = false;
});
$('filterToggle').onclick = () => {
  const filters = $('extraFilters');
  filters.hidden = !filters.hidden;
  $('filterToggle').setAttribute('aria-expanded', String(!filters.hidden));
};

// Selecting a sender can enlarge the fixed action bar after the browser focused the row.
function revealFocusedRow(resized = false) {
  const row = document.activeElement.closest('.sender-row');
  if (!row) return;
  const bounds = row.getBoundingClientRect();
  // A previously focused virtual row can be far away after a deliberate scroll.
  if (resized && (bounds.bottom <= 0 || bounds.top >= innerHeight)) return;
  const top = getComputedStyle(header).position === 'sticky' ? header.getBoundingClientRect().bottom : 0;
  const bottom = document.querySelector('.action-bar').getBoundingClientRect().top;
  if (bounds.bottom > bottom) window.scrollBy(0, bounds.bottom - bottom + 5);
  else if (bounds.top < top) window.scrollBy(0, bounds.top - top - 5);
}
document.addEventListener('focusin', () => revealFocusedRow());
new ResizeObserver(([entry]) => {
  document.documentElement.style.setProperty('--bar-height', (entry.target.offsetHeight + 8) + 'px');
  revealFocusedRow(true);
}).observe(document.querySelector('.action-bar'));
