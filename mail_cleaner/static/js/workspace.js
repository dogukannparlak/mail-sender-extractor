// Account navigation and read-only sender details
const wideReader = matchMedia('(min-width:1100px)');
const narrowRail = matchMedia('(max-width:899px)');
function renderSidebar(accounts) {
  const list = $('accountRows');
  const stamp = JSON.stringify([state.account, accounts]);
  if (stamp === list.stamp) return;
  list.stamp = stamp;
  list.replaceChildren(...accounts.map(a => {
    const last = a.last_success ? new Date(a.last_success * 1000).toLocaleString(window.LANG, {
      day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    }) : '—';
    const label = a.signed_out ? t('summary.out') : a.reauth ? t('summary.reauth') : a.unread ?? '—';
    return el('div', {},
      el('button', { type:'button', title:a.account, disabled:a.signed_out,
        'aria-current': String(a.account === state.account),
        onclick: () => {
          if (state.busy) return;
          document.body.classList.remove('show-rail');
          if (a.reauth) signIn({pending:a.account, reauth:true}, a.account);
          else if (state.account !== a.account) switchAccount(a.account);
        }}, el('span', {class:'email'}, a.account), el('small', {class: a.reauth ? 'expired' : ''}, label)),
      el('span',{class:'health'}, t('desk.last') + ' · ' + last));
  }));
}
function toggleRail() {
  document.body.classList.toggle(narrowRail.matches ? 'show-rail' : 'hide-rail');
}
$('sideToggle').onclick = toggleRail;
document.addEventListener('click', e => {
  if (!e.target.closest('#sidebar, #sideToggle')) document.body.classList.remove('show-rail');
});
function closePreview(clear = false) {
  document.body.classList.remove('reading');
  $('reader').hidden = true;
  $('previewToggle').setAttribute('aria-expanded','false');
  if (clear) {
    state.reader = null;
    $('readerBody').textContent = t('desk.choose');
    $('detach').disabled = true;
  }
  document.querySelectorAll('.sender-row.reading').forEach(r => r.classList.remove('reading'));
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
  document.querySelectorAll('.sender-row').forEach(r => r.classList.toggle('reading',r.dataset.key === g.gonderen));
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
wideReader.addEventListener('change', () => closePreview(true));
$('detach').onclick = () => detachSender(state.reader);
function detachSender(g) {
  if (!g) return;
  const args = new URLSearchParams({account:state.account, sender:g.gonderen, scope:state.scope});
  if (window.pywebview?.api?.detail) window.pywebview.api.detail(state.account, g.gonderen, state.scope);
  else window.open('/detail?' + args,'_blank','noopener');
};
new ResizeObserver(([entry]) => document.documentElement.style.setProperty('--bar-height',
  (entry.target.offsetHeight+8)+'px')).observe(document.querySelector('.action-bar'));

// Saved views live in the account folder because the desktop port changes on launch.
let views = {};
const controls = ['searchInput','viewSelect','sortSelect','scopeSelect','quietFilter','freqFilter','linkFilter','smart'];
async function loadViews(payload) {
  const owner = state.account;
  if (!payload) {
    views = {};
    $('saved').replaceChildren(el('option',{value:''},t('desk.saved')));
    $('dropView').hidden = true;
  }
  try {
    const response = owner ? await api('/api/views',payload) : { views:{} };
    if (owner !== state.account) return;
    views = response.views;
    $('saved').replaceChildren(el('option',{value:''},t('desk.saved')),
      ...Object.keys(views).map(name => el('option',{value:name},name)));
    $('dropView').hidden = true;
  } catch (e) { notifyError(t('desk.saved'),e); }
}
$('saveView').onclick = async () => {
  if (!state.account || state.busy) return;
  const name = el('input',{required:true,maxlength:80,placeholder:t('desk.name')});
  const owner = state.account;
  if (!await choose(t('desk.save'),[name]) || owner !== state.account || !name.value.trim()) return;
  const values = Object.fromEntries(controls.map(k => [k,$(k).value]));
  values.categories = $('categorySelect').values();
  if (Object.hasOwn(views,name.value.trim()) && !await confirmDialog({title:t('desk.save'),lines:[name.value],confirmLabel:t('settings.save')})) return;
  if (owner === state.account) await loadViews({name:name.value.trim(),values});
};
$('dropView').onclick = async () => {
  const name = $('saved').value, owner = state.account;
  if (name && await confirmDialog({title:t('desk.remove'),lines:[name],confirmLabel:t('desk.remove')}) && owner === state.account)
    await loadViews({name,remove:true});
};
$('smart').onchange = () => { state.smart = $('smart').value; if (state.data) render(); };
$('resetView').onclick = () => { if (state.data) clearFilters(); };
$('saved').onchange = () => {
  const values = views[$('saved').value];
  $('dropView').hidden = !values;
  if (!values || state.busy) return;
  for (const id of controls) {
    const input = $(id);
    if (typeof values[id] !== 'string') continue;
    input.value = values[id];
    input.dispatchEvent(new Event(id === 'searchInput' ? 'input' : 'change'));
  }
  $('categorySelect').restore(values.categories || []);
  $('categorySelect').dispatchEvent(new Event('change'));
};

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
  if (e.isComposing || document.querySelector('dialog[open]')) return;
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
    find:true, address:!!state.data, domain:!!state.data, compact:true, rail:true,
    hidden:narrowRail.matches ? !document.body.classList.contains('show-rail') : document.body.classList.contains('hide-rail'),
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
    case 'rail': return toggleRail();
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
