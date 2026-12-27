// --- Seçim -------------------------------------------------------------------

function getSelected() {
  return state.data ? state.data.gonderenler.filter(g => state.selected.has(g.gonderen)) : [];
}

function visibleCheckboxes() {
  return [...document.querySelectorAll('.sender-checkbox:not(:disabled)')];
}

function eligibleRows() {
  return (state.data?.gonderenler || []).filter(g => passesFilters(g) && !isProtected(g.gonderen));
}

function updateSelection() {
  const picked = getSelected();
  document.querySelector('.action-bar').classList.toggle('has-selection', picked.length > 0);
  const count = state.categoryFilters.length +
    [state.linkFilter, state.quietMonths, state.minPerWeek, state.smart].filter(Boolean).length;
  $('filterCount').hidden = !count;
  $('filterCount').textContent = count;
  const totalMail = picked.reduce((sum, g) => sum + g.mail_sayisi, 0);
  // Filtre değişince önceki seçimler gizli kalabilir; işleme girdiklerini açıkça göster.
  const hidden = picked.filter(g => !passesFilters(g)).length;
  // Birden fazla hesap varsa işlem çubuğu hangi hesapta olduğunu da söyler (başlık telefonda yukarıda kalır).
  $('selectedInfo').textContent =
    (state.account ? `${state.account} · ` : '') +
    (picked.length ? t('select.picked', { senders: tn('unit.sender', picked.length), mails: tn('unit.mail', totalMail) }) : t('select.none')) +
    (hidden ? ' · ' + t('select.hidden_by_filter', { count: hidden }) : '');
  $('deleteBtn').disabled = state.busy || picked.length === 0;
  const unsubscribable = picked.filter(canUnsubscribe);
  $('unsubBtn').disabled = state.busy || unsubscribable.length === 0;
  $('unsubBtn').title = picked.length && !unsubscribable.length ? t('select.no_links') : '';

  // Çıkılmış (otomatik ya da elle işaretli) gönderenler her zaman tek tuşla çöpe taşınabilir; yoksa pasif.
  const exited = exitedSenders();
  $('trashUnsubBtn').disabled = state.busy || exited.length === 0;
  $('trashUnsubBtn').textContent = t('unsub.trash_button', { count: exited.length });

  $('actionsBtn').disabled = state.busy || !picked.length;
  const boxes = eligibleRows();
  const filtered = state.smart || state.searchText || state.categoryFilters.length || state.linkFilter || state.quietMonths || state.minPerWeek;
  $('selectAllLabel').textContent = `${filtered ? t('select.visible') : t('select.all')} (${boxes.length})`;
  $('selectAll').checked = boxes.length > 0 && boxes.every(b => state.selected.has(b.gonderen));
  $('selectAll').indeterminate = boxes.some(b => state.selected.has(b.gonderen)) && !$('selectAll').checked;
  // Açık alan adı listelerindeki adres kutuları gruptaki/üstteki seçimle eşit kalsın.
  document.querySelectorAll('.member-checkbox').forEach(c => { c.checked = state.selected.has(c.dataset.address); });
}

function setBusy(busy) {
  state.busy = busy;
  $('undoBtn').disabled = busy;
  $('scanMenuBtn').disabled = busy || !state.account;
  $('scanBtn').disabled = busy || !state.account;
  $('fullScanBtn').disabled = busy || !state.account;
  $('scanAllBtn').disabled = busy;
  $('fullScanAllBtn').disabled = busy;
  $('checkNewBtn').disabled = busy || !state.account;
  // İşlem sürerken hesap değiştirilemez: sonuç yanlış hesabın ekranına yazılmasın.
  $('accountSelect').disabled = busy;
  $('scopeSelect').disabled = busy;
  $('accountRows').inert = busy;
  $('historyBtn').disabled = busy;
  $('filtersBtn').disabled = busy;
  $('addAccountBtn').disabled = busy;
  $('removeAccountBtn').disabled = busy;
  $('reauthBtn').disabled = busy;
  updateSelection();
}

