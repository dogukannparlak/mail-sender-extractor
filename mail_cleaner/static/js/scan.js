// --- Tarama ------------------------------------------------------------------

function showScanProgress(scan) {
  const pct = scan.total ? Math.floor(scan.processed / scan.total * 100) : 0;
  $('scanBtn').textContent = scan.total ? t('scan.running_pct', { pct }) : t('scan.running');
  const box = $('notice');
  let progress = box.querySelector('progress');
  // İlerleme çubuğu bir kez kurulur; her yoklamada yalnız değeri değişir (ekran okuyucu her seferinde baştan okumasın).
  if (!progress) {
    box.classList.remove('error');
    box.replaceChildren(el('span', { class: 'notice-text', id: 'scanText' }),
      el('progress', { max: '1', value: '0', 'aria-label': t('scan.progress_label') }));
    progress = box.querySelector('progress');
  }
  progress.max = scan.total || 1;
  progress.value = scan.processed;
  let text = t('scan.listing');
  if (scan.total) {
    text = t('scan.progress', { processed: scan.processed, total: scan.total, pct });
    const elapsed = scan.started_at ? Date.now() / 1000 - scan.started_at : 0;
    if (scan.processed > 0 && elapsed > 5) {
      text += ' ' + t('scan.remaining', { time: formatDuration((scan.total - scan.processed) * elapsed / scan.processed) });
    }
    text += ' ' + t('scan.quota_note');
  }
  $('scanText').textContent = text;
}

// Tarama sunucuda arka planda sürer; bitene kadar durumu yokla.
// Yeniden denemede yalnız izlenen hesapları iptal et.
let cancelTargets = null;

function showCancel(targets = null) {
  cancelTargets = targets;
  $('cancelScanBtn').textContent = t('scan.cancel');
  $('cancelScanBtn').disabled = false;
  $('cancelScanBtn').hidden = false;
}

function hideCancel() {
  $('cancelScanBtn').hidden = true;
}

async function cancelScan() {
  $('cancelScanBtn').disabled = true;
  $('cancelScanBtn').textContent = t('scan.cancelling');
  try {
    if (cancelTargets) await api('/api/scan/cancel/all', {accounts: [...cancelTargets]});
    else await api('/api/scan/cancel', {});
  } catch (err) {
    notifyError(t('scan.failed'), err);
    $('cancelScanBtn').disabled = false;
    $('cancelScanBtn').textContent = t('scan.cancel');
  }
}

async function pollScan() {
  const account = state.account;
  setBusy(true);
  showCancel();
  try {
    while (state.account === account) {
      const scan = await api('/api/scan/status');
      if (!scan.running) {
        if (scan.error) throw new Error(scan.error);
        if (scan.cancelled) { notify(t('scan.cancelled')); return; }
        await load();
        refreshNotificationBadge();
        notify(t('scan.done', { mails: tn('unit.mail', state.data.toplam_mail_sayisi), senders: tn('unit.sender', state.data.gonderenler.length) }));
        return;
      }
      showScanProgress(scan);
      await new Promise(r => setTimeout(r, 1000));
    }
  } catch (err) {
    notifyError(t('scan.failed'), err);
  } finally {
    refreshSummary();
    hideCancel();
    $('scanBtn').textContent = t('scan.start');
    setBusy(false);
  }
}

async function refreshNotificationBadge() {
  const current = accountGuard();
  try {
    const { unread } = await api('/api/notifications/unread');
    if (!current()) return;
    $('notifCount').textContent = unread;
    $('notifCount').hidden = !unread;
  } catch (err) { /* rozet yenilenemezse sayfa yenilenince güncellenir */ }
}

// Bildirimler başka sekmede okunmuş olabilir; ana sayfaya dönünce rozet tazelensin.
document.addEventListener('visibilitychange', () => { if (!document.hidden && state.account) refreshNotificationBadge(); });

async function scanInbox(full = false) {
  try {
    showScanProgress(await api('/api/scan', { full }));
  } catch (err) {
    // 409: başka bir sekmede başlamış tarama; onu izlemeye devam et.
    if (!(err.status === 409 && err.body?.running)) {
      notifyError(t('scan.start_failed'), err);
      return;
    }
  }
  await pollScan();
}

// Bütün hesapların taramasını izler; hesap başına bir ilerleme çubuğu. seen: izlenecek hesaplar.
function showAllScanProgress(list) {
  const box = $('notice');
  box.classList.remove('error');
  let wrap = box.querySelector('.all-scan');
  if (!wrap) {
    wrap = el('div', { class: 'all-scan' });
    box.replaceChildren(wrap);
  }
  for (const s of list) {
    let row = [...wrap.children].find(r => r.dataset.account === s.account);
    if (!row) {
      row = el('div', { class: 'all-scan-row', 'data-account': s.account },
        el('span', { class: 'all-scan-text' }),
        el('progress', { max: '1', value: '0', 'aria-label': t('scan.account_progress_label', { account: s.account }) }));
      wrap.append(row);
    }
    const pct = s.total ? Math.floor(s.processed / s.total * 100) : 0;
    const progress = row.querySelector('progress');
    progress.max = s.total || 1;
    progress.value = s.processed ?? 0;
    row.querySelector('.all-scan-text').textContent = s.error ? t('scan.account_error', { account: s.account }) :
      s.cancelled ? s.account + ' · ' + t('log.scan_cancelled') :
      s.running ? t('scan.account_progress', { account: s.account, processed: s.processed, total: s.total || '…', pct }) :
      t('scan.account_done', { account: s.account });
  }
}

function reportScans(results, full) {
  if (!results.length) return notify(t('scan.none_started'), {error: true});
  const failed = results.filter(a => a.error);
  const cancelled = results.filter(a => !a.error && a.cancelled);
  const done = results.length - failed.length - cancelled.length;
  if (done === results.length) return notify(tn('scan.all_done', done));
  if (cancelled.length === results.length)
    return notify(t('scan.all_cancelled'), {details: cancelled.map(a => a.account)});
  notify(t('scan.partial', {done, total: results.length, failed: failed.length, cancelled: cancelled.length}), {
    error: failed.length > 0,
    details: [
      ...failed.map(a => `${a.account}: ${a.error}`),
      ...cancelled.map(a => a.account + ' · ' + t('log.scan_cancelled')),
    ],
    action: failed.length ? {
      label: t('scan.retry_failed'),
      onclick: () => scanAllAccounts(full, failed.map(a => a.account)),
    } : null,
  });
  $('notice').querySelector('details').open = true;
}

async function pollAllScans(seen, initialErrors = [], full = false) {
  setBusy(true);
  showCancel(seen);
  $('scanAllBtn').textContent = t('scan.running');
  try {
    for (;;) {
      const { accounts } = await api('/api/scan/status/all');
      const byName = new Map(accounts.map(a => [a.account, a]));
      const mine = [...seen].map(account => byName.get(account) || {account, error: t('scan.missing_status')});
      showAllScanProgress([...mine, ...initialErrors]);
      if (!mine.some(a => a.running)) {
        await load();
        refreshNotificationBadge();
        reportScans([...mine, ...initialErrors], full);
        return;
      }
      await new Promise(r => setTimeout(r, 1000));
    }
  } catch (err) {
    notifyError(t('scan.failed'), err);
  } finally {
    hideCancel();
    refreshSummary();
    $('scanAllBtn').textContent = t('scan.all');
    setBusy(false);
  }
}

async function scanAllAccounts(full = false, targets) {
  if (state.busy) return;
  setBusy(true);
  try {
    const { accounts } = await api('/api/scan/all', { full, accounts: targets });
    const errors = accounts.filter(a => !a.started && !a.already_running);
    const seen = new Set(accounts.filter(a => a.started || a.already_running).map(a => a.account));
    if (seen.size) await pollAllScans(seen, errors, full);
    else reportScans(errors, full);
  } catch (err) {
    notifyError(t('scan.all_start_failed'), err);
  } finally {
    setBusy(false);
  }
}

async function resumeScanIfRunning() {
  try {
    const { accounts } = await api('/api/scan/status/all');
    const running = accounts.filter(a => a.running).map(a => a.account);
    if (running.length) pollAllScans(new Set(running));
  } catch (err) { /* durum alınamazsa sayfa normal açılır */ }
}


// Gmail'in gelen kutusu sayacını yenile. Tarama önbelleğine dokunmaz.
async function checkUnread({ quiet = false } = {}) {
  setBusy(true);
  $('checkNewBtn').textContent = t('scan.checking');
  try {
    const { accounts } = await api('/api/scan/check', {});
    const failed = accounts.filter(a => a.error);
    const found = accounts.filter(a => a.unread > 0);
    const details = [
      ...found.map(a => t('scan.check_account_unread', { account: a.account, count: a.unread })),
      ...failed.map(a => `${a.account}: ${a.error}`),
    ];
    if (found.length && !quiet) {
      notify(tn('scan.check_found', found.length), { error: failed.length > 0, details });
    } else if (failed.length) {
      notify(t('scan.check_failed'), { error: true, details });
    } else if (!quiet) {
      notify(t('scan.check_none'));
    }
  } catch (err) {
    notifyError(t('scan.check_failed'), err);
  } finally {
    refreshSummary();
    $('checkNewBtn').textContent = t('scan.check');
    setBusy(false);
  }
}

// Ayarlarda "açılışta kontrol et" açıksa: oturum başına bir kez (sayfalar arası dönüşte tekrar etmez), tarama sürmüyorsa.
async function checkOnOpen() {
  if (document.querySelector('main').dataset.checkOnOpen !== '1') return;
  if (sessionStorage.getItem('checkedOnOpen') || !state.account || state.busy) return;
  sessionStorage.setItem('checkedOnOpen', '1');
  await checkUnread({ quiet: true });
}
