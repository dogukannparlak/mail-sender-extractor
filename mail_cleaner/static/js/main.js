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
