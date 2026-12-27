// Account navigation and read-only sender details
const wideReader = matchMedia('(min-width:1100px)');
function syncPreviewButtons(root = document) {
  for (const btn of root.querySelectorAll('button[data-inline-panel]')) {
    const row = btn.closest('.sender-row');
    const reading = wideReader.matches && !$('reader').hidden && state.reader?.gonderen === row.dataset.key;
    const inlineOpen = !wideReader.matches && state.openPanels.has(row.dataset.key);
    btn.setAttribute('aria-controls', wideReader.matches ? 'reader' : btn.dataset.inlinePanel);
    btn.setAttribute('aria-expanded', String(reading || inlineOpen));
    row.classList.toggle('reading', reading);
  }
}
function closePreview(clear = false) {
  document.body.classList.remove('reading');
  $('reader').hidden = true;
  $('previewToggle').setAttribute('aria-expanded','false');
  if (clear) {
    state.reader = null;
    $('readerBody').textContent = t('desk.choose');
    $('detach').disabled = true;
  }
  syncPreviewButtons();
}
function previewSender(g) {
  if (!wideReader.matches) return;
  closePreview();
  state.reader = g;
  document.body.classList.add('reading');
  $('reader').hidden = false;
  $('previewToggle').setAttribute('aria-expanded','true');
  $('detach').disabled = !g;
  if (!g) return;
  const slot = el('div');
  $('readerBody').replaceChildren(el('strong',{},g.ad || g.gonderen),
    g.ad ? el('p',{class:'muted'},g.gonderen) : '',
    el('p',{},tn('unit.mail',g.mail_sayisi), Number.isInteger(g.ekli) ? ' · '+t('row.attached',{count:g.ekli}) : ''),slot);
  syncPreviewButtons();
  loadPreviewInto(slot,g.gonderen);
}
function toggleReader() {
  if (!wideReader.matches) {
    const row = document.activeElement.closest('.sender-row') || document.querySelector('.sender-row:has(:checked)') || document.querySelector('.sender-row');
    row?.querySelector('[data-role="preview"]').click();
  } else if (!$('reader').hidden) closePreview();
  else previewSender(state.reader || getSelected()[0] || state.data?.gonderenler.find(passesFilters));
}
$('closeReader').onclick = () => closePreview();
$('previewToggle').onclick = toggleReader;
wideReader.addEventListener('change', () => {
  if (wideReader.matches && state.viewMode === 'address') {
    state.openPanels.clear();
    for (const panel of document.querySelectorAll('.sender-preview.open')) {
      panel.classList.remove('open');
      panel.closest('.sender-item').querySelector('[data-role="preview"]').textContent = t('row.preview');
    }
  }
  closePreview(true);
});
$('detach').onclick = () => detachSender(state.reader);
function detachSender(g) {
  if (!g) return;
  const args = new URLSearchParams({account:state.account, sender:g.gonderen, scope:state.scope});
  if (window.pywebview?.api?.detail) window.pywebview.api.detail(state.account, g.gonderen, state.scope);
  else window.open('/detail?' + args,'_blank','noopener');
};
// Saved views live in the account folder because the desktop port changes on launch.
let views = {};
const controls = ['searchInput','viewSelect','sortSelect','scopeSelect','quietFilter','freqFilter','linkFilter','smart'];
async function loadViews(payload) {
  const current = accountGuard();
  if (!payload) {
    views = {};
    $('saved').replaceChildren(el('option',{value:''},t('desk.saved')));
    $('dropView').hidden = true;
  }
  try {
    const response = state.account ? await api('/api/views',payload) : { views:{} };
    if (!current()) return;
    views = response.views;
    $('saved').replaceChildren(el('option',{value:''},t('desk.saved')),
      ...Object.keys(views).map(name => el('option',{value:name},name)));
    $('dropView').hidden = true;
  } catch (e) { if (current()) notifyError(t('desk.saved'),e); }
}
$('saveView').onclick = async () => {
  if (!state.account || state.busy) return;
  const name = el('input',{required:true,maxlength:80,placeholder:t('desk.name')});
  const current = accountGuard();
  if (!await choose(t('desk.save'),[name]) || !current() || !name.value.trim()) return;
  const values = captureView();
  if (Object.hasOwn(views,name.value.trim()) && !await confirmDialog({title:t('desk.save'),lines:[name.value],confirmLabel:t('settings.save')})) return;
  if (current()) await loadViews({name:name.value.trim(),values});
};
$('dropView').onclick = async () => {
  const name = $('saved').value, current = accountGuard();
  if (name && await confirmDialog({title:t('desk.remove'),lines:[name],confirmLabel:t('desk.remove')}) && current())
    await loadViews({name,remove:true});
};
$('smart').onchange = () => { state.smart = $('smart').value; if (state.data) render(); };
$('resetView').onclick = () => { if (state.data) clearFilters(); };
$('saved').onchange = () => {
  const values = views[$('saved').value];
  $('dropView').hidden = !values;
  if (!values || state.busy) return;
  applyView(values);
};
function captureView() {
  return {...Object.fromEntries(controls.map(k => [k, $(k).value])), categories: $('categorySelect').values()};
}
function applyView(values) {
  for (const id of controls) {
    const input = $(id);
    if (typeof values[id] !== 'string') continue;
    input.value = values[id];
    input.dispatchEvent(new Event(id === 'searchInput' ? 'input' : 'change'));
  }
  $('categorySelect').restore(values.categories || []);
  $('categorySelect').dispatchEvent(new Event('change'));
}

// Özel kategori kontrolü main.js içinde hazır olduğunda ilk görünümü al.
let defaultView;
history.scrollRestoration = 'manual';
function rememberView() {
  if (!state.account || !state.data) return;
  const view = {...captureView(), scrollY: window.scrollY};
  sessionStorage.setItem('view:' + state.account, JSON.stringify(view));
}
function restoreView(account) {
  defaultView ??= captureView();
  let view;
  try { view = JSON.parse(sessionStorage.getItem('view:' + account)); }
  catch { /* Ignore an unreadable snapshot. */ }
  applyView({...defaultView, ...view});
  return view?.scrollY || 0;
}
window.addEventListener('pagehide', () => {
  rememberView();
  state.selected.clear();
});
window.addEventListener('pageshow', e => {
  if (e.persisted && state.data) render();
});
window.canLeavePage = () => !state.selected.size || confirm(t('select.leave'));

function choose(title, nodes, label = t('desk.continue')) {
  const dialog = $('choices');
  $('choiceTitle').textContent = title;
  $('choiceContent').replaceChildren(...nodes);
  $('choiceOk').hidden = !label;
  $('choiceOk').textContent = label;
  dialog.returnValue = '';
  return new Promise(resolve => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'ok'),{once:true});
    dialog.showModal();
    dialog.querySelector('input, select, button:not([hidden])')?.focus();
  });
}
function commandButton(label, action, disabled=false) {
  return el('button',{type:'button',class:'small-btn',disabled,onclick:() => {
    $('choices').close('cancel');
    setTimeout(action,0);
  }},label);
}
function commandPalette() {
  const input = el('input',{type:'search',placeholder:t('desk.commands')});
  const list = el('div',{class:'menu-list'});
  const commands = ['scanBtn','scanAllBtn','checkNewBtn','previewToggle','actionsBtn','historyBtn','filtersBtn','addAccountBtn','saveView'];
  for (const id of commands) {
    const node = $(id);
    if (!node.hidden && !node.disabled) list.append(commandButton(node.textContent.trim() || node.title,()=>node.click()));
  }
  for (const a of document.querySelectorAll('#sidebar a:not([hidden])')) {
    list.append(commandButton(a.textContent.trim(),()=>appGo(a.pathname)));
  }
  input.oninput = () => {
    for (const button of list.children) button.hidden = !button.textContent.toLocaleLowerCase(window.LANG).includes(input.value.toLocaleLowerCase(window.LANG));
  };
  input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); list.querySelector('button:not([hidden])')?.click(); } };
  choose(t('desk.commands'),[input,list],'');
}
$('paletteBtn').onclick = commandPalette;
function findSender() { $('searchInput').focus(); $('searchInput').select(); }
document.addEventListener('keydown', e => {
  if ((narrowRail.matches && !railHidden()) || e.isComposing || document.querySelector('dialog[open]')) return;
  const key = e.key.toLowerCase();
  if (e.metaKey || e.ctrlKey) {
    if (key === 'k' || key === 'f') { e.preventDefault(); key === 'k' ? commandPalette() : findSender(); }
    return;
  }
  if (e.altKey || e.repeat || e.target.isContentEditable || e.target.matches('textarea,select,input:not([type=checkbox])')) return;
  if (key === '/') { e.preventDefault(); findSender(); }
  if (key === 'escape') closePreview();
  if (state.busy) return;
  if (key === 'x') {
    const row = e.target.closest('.sender-row') || document.querySelector('.sender-row.reading') ||
      [...document.querySelectorAll('.sender-row')].find(r => r.getBoundingClientRect().top >= header.offsetHeight);
    const box = row?.querySelector('.sender-checkbox:not(:disabled)');
    if (box) { e.preventDefault(); box.focus(); box.click(); }
  }
  if (key === 'delete' || key === 'backspace') {
    if (key === 'backspace' && !e.target.closest('.sender-row')) return;
    e.preventDefault(); $('deleteBtn').click();
  }
});

function desktopState() {
  const allowed = id => !$(id).disabled && !$(id).hidden;
  const ready = !state.busy && !!state.account;
  return {
    find:true, address:!!state.data, domain:!!state.data, compact:true,
    preview:!!state.data, reading:!$('reader').hidden, detach:!!(state.reader || state.selected.size),
    scanBtn:allowed('scanBtn'), scanAllBtn:allowed('scanAllBtn'), checkNewBtn:allowed('checkNewBtn'),
    full:allowed('fullScanBtn') || allowed('fullScanAllBtn'), cancelScanBtn:allowed('cancelScanBtn'),
    archive:allowed('actionsBtn'), label:allowed('actionsBtn'), read:allowed('actionsBtn'),
    deleteBtn:allowed('deleteBtn'), historyBtn:ready, csv:ready && !!state.data, add:!state.busy,
  };
}
function desktopCommand(id) {
  if (document.querySelector('dialog[open]') || !desktopState()[id]) return;
  switch (id) {
    case 'find': return findSender();
    case 'preview': return toggleReader();
    case 'compact': return document.body.classList.toggle('dense');
    case 'address': case 'domain':
      $('viewSelect').value = id;
      return $('viewSelect').dispatchEvent(new Event('change'));
    case 'full':
      return choose(t('desk.all_scan'),['fullScanBtn','fullScanAllBtn'].filter(k => !$(k).hidden)
        .map(k => commandButton($(k).textContent,()=>$(k).click(),$(k).disabled)),'');
    case 'archive': case 'label': case 'read': return applyAction(id);
    case 'detach': return detachSender(state.reader || getSelected()[0]);
    case 'add': return $('addAccountBtn').click();
    default: $(id).click();
  }
}
