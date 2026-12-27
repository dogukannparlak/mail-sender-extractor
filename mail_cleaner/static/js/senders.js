// --- Veri ve liste -----------------------------------------------------------

const DAY_MS = 24 * 60 * 60 * 1000;
const MONTH_MS = 30.44 * DAY_MS;

// Haftalık sıklık: mail sayısı / ilk ile son mail arası hafta (en az 1 hafta; tek günlük seri haftada N sayılır).
// Tarihi bilinmeyen (eski önbellek) gönderende null döner; tarih filtreleri onu dışarıda bırakır.
function mailsPerWeek(g) {
  if (!g.son_mail || !g.ilk_mail) return null;
  return g.mail_sayisi / Math.max(1, (g.son_mail - g.ilk_mail) / (7 * DAY_MS));
}

function passesFilters(g) {
  if (state.smart === 'large' && !g.buyuk_mail) return false;
  if (state.smart === 'old' && !g.eski_okunmamis) return false;
  if (state.categoryFilters.length && !state.categoryFilters.includes(g.kategori)) return false;
  if (state.quietMonths && (!g.son_mail || Date.now() - g.son_mail < state.quietMonths * MONTH_MS)) return false;
  if (state.minPerWeek && !(mailsPerWeek(g) >= state.minPerWeek)) return false;
  if (state.linkFilter === 'with' && !g.baglanti) return false;
  if (state.linkFilter === 'without' && g.baglanti) return false;
  if (state.searchText) {
    const haystack = `${g.ad} ${g.gonderen}`.toLocaleLowerCase(window.LANG);
    if (!haystack.includes(state.searchText)) return false;
  }
  return true;
}

// Ekrandaki satırlar: adres görünümünde gönderen başına, alan adı görünümünde alan adı başına bir satır.
function buildRows() {
  const visible = state.data.gonderenler.filter(passesFilters);
  if (state.viewMode === 'address') {
    return visible.map(g => ({
      key: g.gonderen, label: g.ad || g.gonderen, sub: withDate(g.ad ? g.gonderen : '', g.son_mail),
      count: g.mail_sayisi, last: g.son_mail || 0, members: [g], single: true,
    }));
  }
  const groups = new Map();
  visible.forEach(g => {
    const domain = domainOf(g.gonderen);
    if (!groups.has(domain)) groups.set(domain, []);
    groups.get(domain).push(g);
  });
  return [...groups].map(([domain, members]) => {
    const last = Math.max(0, ...members.map(g => g.son_mail || 0));
    return {
      key: '@' + domain, label: domain, sub: withDate(tn('unit.address', members.length), last),
      count: members.reduce((sum, g) => sum + g.mail_sayisi, 0), last, members, single: false,
    };
  });
}

// Alt satıra son mailin tarihi eklenir (eski kayıtlarda tarih yoktur).
function withDate(text, ms) {
  return ms ? [text, t('row.last_mail', { date: formatDate(ms) })].filter(Boolean).join(' · ') : text;
}

function sortedRows() {
  const rows = buildRows();
  for (const row of rows) {
    const known = row.members.filter(g => Number.isFinite(g.boyut_bayt) && g.boyutu_bilinen);
    row.bytes = known.length ? known.reduce((n, g) => n + g.boyut_bayt, 0) : null;
    row.partial = known.reduce((n, g) => n + g.boyutu_bilinen, 0) !== row.count;
  }
  rows.sort((a, b) => {
    if (state.sortMode.startsWith('size_')) {
      if (a.bytes == null || b.bytes == null) return Number(a.bytes == null) - Number(b.bytes == null);
      return (a.bytes - b.bytes) * (state.sortMode === 'size_asc' ? 1 : -1);
    }
    if (state.sortMode === 'name_asc') return a.label.localeCompare(b.label, window.LANG);
    if (state.sortMode === 'name_desc') return b.label.localeCompare(a.label, window.LANG);
    if (state.sortMode === 'last_desc') return b.last - a.last;
    if (state.sortMode === 'last_asc') return a.last - b.last;
    if (state.sortMode === 'members_desc' || state.sortMode === 'members_asc') {
      const byMembers = a.members.length - b.members.length || a.count - b.count;
      return state.sortMode === 'members_asc' ? byMembers : -byMembers;
    }
    const diff = a.count - b.count;
    return state.sortMode === 'count_asc' ? diff : -diff;
  });
  return rows;
}

function setData(body) {
  state.data = body;
  const known = new Set(state.data.gonderenler.map(g => g.gonderen));
  [...state.selected].forEach(key => {
    if (!known.has(key) || isProtected(key)) state.selected.delete(key);
  });
  render();
}

async function load() {
  const current = accountGuard();
  try {
    const [senders, protectedList] = await Promise.all([api('/api/senders'), api('/api/protected')]);
    if (!current()) return;
    state.protectedList = protectedList;
    setData(senders);
  } catch (err) {
    if (!current()) return;
    $('senders').replaceChildren(el('div', { class: 'empty-state' },
      el('p', {}, t('list.load_failed', { message: err.message })),
      el('button', { type: 'button', class: 'secondary-btn', onclick: load }, t('common.retry')),
    ));
  }
}

// Liste yeniden çizilince odak kaybolmasın: aynı satırın aynı butonuna geri ver.
function rememberFocus() {
  const active = document.activeElement;
  const row = active?.closest?.('.sender-row');
  return row ? { key: row.dataset.key, role: active.dataset.role } : null;
}

function restoreFocus(focus) {
  if (!focus) return;
  const row = [...document.querySelectorAll('.sender-row')].find(r => r.dataset.key === focus.key);
  row?.querySelector(`[data-role="${focus.role}"]`)?.focus();
}

function render() {
  const focus = rememberFocus();
  state.virtualFocus = focus;
  stopVirtual();
  const data = state.data;
  $('grandTotal').textContent = t('list.total', { mails: tn('unit.mail', data.toplam_mail_sayisi), senders: tn('unit.sender', data.gonderenler.length) });
  // Kategori ve abonelik bilgisi yalnız yeni taramada toplanır; eski kayıtta filtreleri gösterme.
  $('categoryFilterWrap').hidden = !data.gonderenler.some(g => g.kategori);
  $('unsubFilterWrap').hidden = !data.gonderenler.some(g => 'baglanti' in g);
  const dated = data.gonderenler.some(g => g.son_mail);
  $('quietFilterWrap').hidden = !dated;
  $('freqFilterWrap').hidden = !dated;

  const container = $('senders');
  if (!data.gonderenler.length) {
    container.replaceChildren(el('p', { class: 'empty-state' },
      t('list.empty')));
    updateSelection();
    return;
  }

  const rows = sortedRows();
  if (!rows.length) {
    container.replaceChildren(el('div', { class: 'empty-state' },
      el('p', {}, t('list.no_match')),
      el('button', { type: 'button', class: 'secondary-btn', onclick: clearFilters }, t('list.clear_filters')),
    ));
    updateSelection();
    return;
  }

  if (rows.length > 400) virtualList(container, rows);
  else container.replaceChildren(el('div', { class: 'sender-list' }, rows.map(createRow)));
  updateSelection();
  restoreFocus(focus);
}

function createRow(rowData) {
  const { single, members } = rowData;
  const g = members[0];
  // Alan adı satırında korunan adresler seçime girmez; satır yalnız hepsi korunuyorsa kapanır.
  const selectable = members.filter(m => !isProtected(m.gonderen));
  const allLocked = selectable.length === 0;
  // Alan adı satırının kilidi alan adını, adres satırınınki yalnız adresi korur.
  const lockValue = single ? g.gonderen : rowData.key;
  const locked = single ? isProtected(g.gonderen) : state.protectedList.alanlar.includes(rowData.key);

  const checkbox = el('input', {
    type: 'checkbox', class: 'sender-checkbox', 'data-role': 'select',
    'aria-label': t('row.select_aria', { name: rowData.label }), disabled: allLocked,
    title: allLocked ? t('row.locked_title') : null,
    onchange: () => {
      selectable.forEach(m => checkbox.checked ? state.selected.add(m.gonderen) : state.selected.delete(m.gonderen));
      updateSelection();  // açık adres listesindeki kutuları da eşitler
    },
  });
  checkbox.rowMembers = selectable;

  const panel = el('div', { class: 'sender-preview', id: `panel-${encodeURIComponent(rowData.key)}` });
  const previewBtn = el('button', {
    type: 'button', class: 'small-btn', 'data-role': 'preview',
    'aria-expanded': 'false', 'aria-controls': panel.id, 'data-inline-panel': single ? panel.id : null,
    'aria-label': t(single ? 'row.preview_aria' : 'row.show_addresses_aria', { name: rowData.label }),
    onclick: () => single && wideReader.matches ? previewSender(g) : togglePanel(rowData, panel, previewBtn),
  }, single ? t('row.preview') : t('row.addresses'));

  const copyText = single ? g.gonderen : domainOf(g.gonderen);
  const copyBtn = el('button', {
    type: 'button', class: 'small-btn copy-btn', 'data-role': 'copy',
    'aria-label': t('row.copy_aria', { text: copyText }), onclick: () => copyToClipboard(copyText, copyBtn),
  }, t('row.copy'));

  const lockBtn = el('button', {
    type: 'button', class: 'small-btn lock-btn', 'data-role': 'lock', 'aria-pressed': String(locked),
    title: locked ? t('row.protect_remove_title') : t('row.protect_title'),
    onclick: () => toggleProtected(lockValue, !locked, lockBtn),
  }, el('span', { 'aria-hidden': 'true' }, locked ? '🔒 ' : '🔓 '), locked ? t('row.protected') : t('row.protect'));

  const unsubResult = el('span', { class: 'unsub-result', 'data-result-for': single ? g.gonderen : null },
    single && g.cikildi ? t('unsub.already_done') : '');
  if (single && !g.cikildi && g.cikis_sonucu) showUnsubResult(unsubResult, g.cikis_sonucu);  // önceki denemenin bağlantısı
  const unsubBtn = single && canUnsubscribe(g) && el('button', {
    type: 'button', class: 'small-btn danger unsub-btn', 'data-role': 'unsub', 'data-sender': g.gonderen, disabled: allLocked,
    'aria-label': t('row.unsubscribe_aria', { name: rowData.label }),
    onclick: () => unsubscribeRow(g.gonderen, unsubResult, unsubBtn),
  }, t('row.unsubscribe'));

  const badge = single && CATEGORY_LABELS[g.kategori]
    ? el('span', { class: `badge badge-${g.kategori}` }, CATEGORY_LABELS[g.kategori]) : null;
  const protectedCount = members.length - selectable.length;
  const protectedBadge = protectedCount
    ? el('span', { class: 'badge badge-protected' }, single ? t('row.protected') : t('row.protected_count', { count: protectedCount })) : null;

  const row = el('div', { class: 'sender-row' + (allLocked ? ' protected' : ''), 'data-key': rowData.key },
    checkbox,
    el('div', { class: 'sender-info', title: single && g.ad ? `${g.ad} <${g.gonderen}>` : rowData.key },
      el('span', { class: 'sender-name' }, rowData.label, badge, protectedBadge,
        single && Number.isInteger(g.ekli) && el('span', { class: 'badge' }, t('row.attached', { count: g.ekli }))),
      rowData.sub ? el('span', { class: 'sender-email' }, rowData.sub) : null,
    ),
    el('span', { class: 'sender-count', 'aria-label': tn('unit.mail', rowData.count) }, rowData.count),
    el('div', { class: 'row-actions' }, previewBtn, copyBtn, lockBtn, unsubBtn, unsubResult),
  );
  const info = row.querySelector('.sender-info');
  const size = rowData.bytes == null ? '—' : (rowData.partial ? '≥ ' : '') + (rowData.bytes / 1e6).toFixed(2) + ' MB';
  row.querySelector('.sender-count').append(el('small', { title: t('desk.size') }, size));
  if (single) {
    info.addEventListener('click', () => previewBtn.click());
    syncPreviewButtons(row);
  }
  syncRowCheckbox(checkbox);

  if ((!single || !wideReader.matches) && state.openPanels.has(rowData.key)) togglePanel(rowData, panel, previewBtn, true);
  return el('div', { class: 'sender-item' }, row, panel);
}

function syncRowCheckbox(checkbox) {
  const picked = checkbox.rowMembers.filter(m => state.selected.has(m.gonderen)).length;
  checkbox.checked = picked > 0 && picked === checkbox.rowMembers.length;
  checkbox.indeterminate = picked > 0 && !checkbox.checked;
}

function clearFilters() {
  state.smart = $('smart').value = '';
  $('saved').value = '';
  $('dropView').hidden = true;
  state.searchText = '';
  state.categoryFilters = [];
  state.linkFilter = '';
  state.quietMonths = 0;
  state.minPerWeek = 0;
  $('searchInput').value = '';
  $('quietFilter').value = '';
  $('freqFilter').value = '';
  $('categorySelect').clear();
  $('linkFilter').value = '';
  render();
}

