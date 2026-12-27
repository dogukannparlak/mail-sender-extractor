const narrowRail = matchMedia('(max-width:899px)');
function renderSidebar(accounts, current, onSelect) {
  const list = document.getElementById('accountRows');
  const stamp = JSON.stringify([current, accounts]);
  if (stamp === list.stamp) return;
  list.stamp = stamp;
  list.replaceChildren(...accounts.map(a => {
    const last = a.last_success ? new Date(a.last_success * 1000).toLocaleString(window.LANG, {
      day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    }) : '—';
    const label = a.signed_out ? t('summary.out') : a.reauth ? t('summary.reauth') : a.unread ?? '—';
    return el('div', {},
      el('button', { type:'button', title:a.account, disabled:a.signed_out,
        'aria-current': String(a.account === current),
        onclick: () => {
          closeMobileRail();
          onSelect(a);
        }}, el('span', {class:'email'}, a.account), el('small', {class: a.reauth ? 'expired' : ''}, label)),
      el('span',{class:'health'}, t('desk.last') + ' · ' + last));
  }));
}
const sideToggle = document.getElementById('sideToggle');
function railHidden() {
  return narrowRail.matches ? !document.body.classList.contains('show-rail') : document.body.classList.contains('hide-rail');
}
function syncRail() {
  sideToggle.setAttribute('aria-expanded', String(!railHidden()));
}
function closeMobileRail() {
  document.body.classList.remove('show-rail');
  syncRail();
}
function toggleRail() {
  document.body.classList.toggle(narrowRail.matches ? 'show-rail' : 'hide-rail');
  syncRail();
}
sideToggle.onclick = toggleRail;
narrowRail.addEventListener('change', closeMobileRail);
syncRail();
document.addEventListener('click', e => {
  if (narrowRail.matches && !e.target.closest('#sidebar, #sideToggle')) closeMobileRail();
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && narrowRail.matches && !railHidden()) {
    closeMobileRail();
    sideToggle.focus();
  }
});

function initPageSidebar(accounts) {
  const current = document.documentElement.dataset.account;
  document.getElementById('combinedLink').hidden = location.pathname !== '/combined' &&
    accounts.filter(a => !a.signed_out).length < 2;
  renderSidebar(accounts, current, a => {
    if (!current || a.reauth) setActiveAccount(a.account, '/');
    else if (current !== a.account) setActiveAccount(a.account);
  });
  document.getElementById('filtersBtn').onclick = () => appGo('/#filters');
  document.getElementById('historyBtn').onclick = () => appGo('/#history');
}
