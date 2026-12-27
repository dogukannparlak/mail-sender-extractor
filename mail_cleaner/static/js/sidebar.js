const narrowRail = matchMedia('(max-width:899px)');
function renderSidebar(accounts, current, onSelect) {
  const list = document.getElementById('accountRows');
  const stamp = JSON.stringify([current, accounts]);
  if (stamp === list.stamp) return;
  const focused = list.contains(document.activeElement) && document.activeElement.title;
  list.stamp = stamp;
  list.replaceChildren(...accounts.map(a => {
    const last = a.last_success ? new Date(a.last_success * 1000).toLocaleString(window.LANG, {
      day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    }) : '—';
    const label = a.signed_out ? t('summary.out') : a.reauth ? t('summary.reauth') : a.unread ?? '—';
    return el('div', {},
      el('button', { type:'button', title:a.account, disabled:a.signed_out,
        'aria-current': String(a.account === current),
        onclick: () => onSelect(a)}, el('span', {class:'email'}, a.account), el('small', {class: a.reauth ? 'expired' : ''}, label)),
      el('span',{class:'health'}, t('desk.last') + ' · ' + last));
  }));
  if (focused) {
    const next = [...list.querySelectorAll('button:enabled')].find(b => b.title === focused);
    (next || document.querySelector('#sidebar a')).focus({preventScroll:true});
  }
}
const sideToggle = document.getElementById('sideToggle');
const rail = document.getElementById('sidebar');
function railHidden() {
  return narrowRail.matches ? !document.body.classList.contains('show-rail') : document.body.classList.contains('hide-rail');
}
function syncRail() {
  sideToggle.setAttribute('aria-expanded', String(!railHidden()));
}
function closeMobileRail() {
  const open = document.body.classList.contains('show-rail');
  document.body.classList.remove('show-rail');
  syncRail();
  if (open) sideToggle.focus({preventScroll:true});
}
function toggleRail() {
  if (!narrowRail.matches) {
    const hidden = document.body.classList.toggle('hide-rail');
    sessionStorage.setItem('hideRail', String(hidden));
    syncRail();
    if (hidden) sideToggle.focus({preventScroll:true});
    return;
  }
  if (!railHidden()) return closeMobileRail();
  document.body.classList.add('show-rail');
  syncRail();
  (rail.querySelector('a[aria-current=page]:not([hidden])') || rail.querySelector('a')).focus();
}
sideToggle.onclick = toggleRail;
document.body.classList.toggle('hide-rail', sessionStorage.getItem('hideRail') === 'true');
narrowRail.addEventListener('change', closeMobileRail);
syncRail();
document.addEventListener('click', e => {
  if (!narrowRail.matches || railHidden() || e.target.closest('#sidebar, #sideToggle')) return;
  e.preventDefault();
  e.stopPropagation();
  closeMobileRail();
}, true);
document.addEventListener('keydown', e => {
  if (!narrowRail.matches || railHidden()) return;
  if (e.key === 'Escape') {
    e.preventDefault();
    e.stopImmediatePropagation();
    closeMobileRail();
  } else if (e.key === 'Tab') {
    const items = [...rail.querySelectorAll('a[href], button:enabled')].filter(node => node.getClientRects().length);
    const index = items.indexOf(document.activeElement);
    e.preventDefault();
    items[(index + (e.shiftKey ? -1 : 1) + items.length) % items.length].focus();
  }
}, true);
document.addEventListener('focusin', e => {
  if (narrowRail.matches && !railHidden() && !rail.contains(e.target) && !document.querySelector('dialog[open]')) {
    (rail.querySelector('a[aria-current=page]:not([hidden])') || rail.querySelector('a')).focus();
  }
});
rail.addEventListener('click', e => {
  if (e.target.closest('button, a')) closeMobileRail();
}, true);

function startSummaryPolling(refresh) {
  let pending = false;
  async function poll() {
    if (document.hidden || pending) return;
    pending = true;
    try { await refresh(); }
    finally { pending = false; }
  }
  setInterval(poll, 5000);
  window.addEventListener('focus', poll);
  document.addEventListener('visibilitychange', poll);
}

function initPageSidebar(accounts) {
  function renderPageAccounts() {
    const current = document.documentElement.dataset.account;
    document.getElementById('combinedLink').hidden = location.pathname !== '/combined' &&
      accounts.filter(a => !a.signed_out).length < 2;
    renderSidebar(accounts, current, a => {
      if (!current || a.reauth) setActiveAccount(a.account, '/');
      else if (current !== a.account) setActiveAccount(a.account);
    });
  }
  renderPageAccounts();
  document.addEventListener('accountchange', renderPageAccounts);
  startSummaryPolling(async () => {
    try {
      const response = await localRequest('/api/mail-summary');
      if (!response.ok) return;
      accounts = (await response.json()).accounts;
      renderPageAccounts();
    } catch { /* Keep the last local snapshot until the next poll. */ }
  });
  document.getElementById('filtersBtn').onclick = () => appGo('/#filters');
  document.getElementById('historyBtn').onclick = () => appGo('/#history');
}
