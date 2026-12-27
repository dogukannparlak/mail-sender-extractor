// --- Çöp Kutusu'na taşıma ve geri alma ---------------------------------------

async function deleteSelected() {
  await deleteSenders(getSelected());
}

function exitedSenders() {
  return state.data ? state.data.gonderenler.filter(g => g.cikildi && !isProtected(g.gonderen)) : [];
}

async function deleteSenders(picked) {
  const senders = picked.map(g => g.gonderen);
  const scope = state.scope;
  const hidden = picked.filter(g => !passesFilters(g)).length;
  setBusy(true);
  try {
    // Taramadaki sayı gelen kutusu, arşiv ve spam'i sayar; onayda seçilen kapsamın gerçek sayısı görünsün.
    $('deleteBtn').textContent = t('delete.counting');
    const count = await api('/api/count', { senders, scope });
    const scanned = picked.reduce((sum, sender) => sum + sender.mail_sayisi, 0);
    const skipped = count.details.reduce((sum, d) => sum + (d.skipped || 0), 0);
    const scopeKey = scope === 'all' ? 'delete.scope_all' : 'delete.scope_inbox';

    const future = el('input',{type:'checkbox'});
    const ok = await confirmDialog({
      title: t('delete.confirm_title', { mails: tn('unit.mail', count.total) }),
      lines: [
        t('dialog.account', { account: state.account }),
        t('delete.confirm_body', { senders: tn('unit.sender', picked.length), scope: t(scopeKey), mails: tn('unit.mail', count.total) }),
        scanned !== count.total && t(scope === 'inbox' ? 'delete.inbox_total' : 'delete.scope_total',
          {total: scanned, count: count.total}),
        t('note.trash'),
        protectedLine(count),
        senders.length === 1 && el('label',{},future,' ', t('desk.filter_trash')),
        skipped ? t('delete.skipped', { mails: tn('unit.mail', skipped) }) : null,
      ].filter(Boolean),
      items: count.details.map(d => `${d.email} · ${tn('unit.mail', d.count)}`),
      warning: hidden ? tn('delete.hidden_warning', hidden) : '',
      confirmLabel: t('delete.confirm_label'),
    });
    if (!ok) return;

    if (future.checked) {
      const permissions = await api('/api/filters');
      if (!permissions.permission) { notify(t('desk.auth')+' · '+t('desk.filters'),{error:true}); return; }
    }
    $('deleteBtn').textContent = t('delete.moving');
    notify(t('delete.moving_notice'));
    const result = await pollMutation(await api('/api/delete', { senders, scope, confirm_token: count.confirm_token ?? '', background: true }));

    state.previewCache.clear();
    closePreview(true);
    state.selected.clear();
    await load();
    await refreshUndo();
    notify(t('delete.done', { mails: tn('unit.mail', result.total_deleted), account: result.account }), {
      details: result.details.map(d => `${d.email}: ${tn('unit.mail', d.deleted)}`),
      action: result.total_deleted ? { label: t('undo.label'), onclick: () => undoLastDelete() } : null,
    });
    if (future.checked) {
      try { await createRule(senders[0],'trash'); }
      catch (e) { notifyError(t('desk.filters'),e); }
    }
  } catch (err) {
    notifyError(t('delete.failed'), err);
    // İşlem yarıda kesildiyse bir kısmı taşınmış olabilir: listeyi ve geri alma durumunu tazele.
    load();
    refreshUndo();
  } finally {
    $('deleteBtn').textContent = DELETE_LABEL;
    setBusy(false);
  }
}

async function refreshUndo() {
  const current = accountGuard();
  const btn = $('undoBtn');
  try {
    const info = await api('/api/undo');
    if (!current()) return;
    btn.hidden = !info.available;
    if (info.available) {
      btn.textContent = t('undo.button_count', { mails: tn('unit.mail', info.count) });
      btn.title = t('undo.senders', { senders: info.senders.join(', ') });
    }
  } catch (err) {
    if (current()) btn.hidden = true;  // geri alma bilgisi alınamazsa butonu göstermemek yeterli
  }
}

async function undoLastDelete(id) {
  setBusy(true);
  notify(t('undo.running'));
  try {
    const result = await pollMutation(await api('/api/undo', { background: true, id }));
    state.previewCache.clear();
    closePreview(true);
    await load();
    if (result.action && result.action !== 'delete') return notify(t('desk.restored',{count:result.restored}));
    notify(t('undo.done', { mails: tn('unit.mail', result.restored) }) +
      (result.missing ? ' ' + t('undo.missing', { mails: tn('unit.mail', result.missing) }) : ''),
      { details: result.senders });
  } catch (err) {
    notifyError(t('undo.failed'), err);
  } finally {
    setBusy(false);
    refreshUndo();
  }
}


async function pollMutation(job) {
  const label = job.kind === 'undo' ? t('undo.running') : job.kind === 'delete' ? t('delete.moving_notice') : actionTitle(job.kind);
  const bar = el('progress', { 'aria-label': label });
  const text = el('span', { class: 'notice-text' }, label);
  $('notice').replaceChildren(text, bar);
  $('notice').scrollIntoView({ block: 'nearest' });
  const id = job.id;
  while (job.running) {
    if (job.total) {
      bar.max = job.total;
      bar.value = job.processed;
      text.textContent = label + ' ' + job.processed + ' / ' + job.total;
    }
    await new Promise(resolve => setTimeout(resolve, 350));
    job = await api('/api/mutation/status');
    if (job.id !== id) throw new Error(t('job.lost'));
  }
  // Taşıma ve geri alma gelen kutusundaki okunmamış ileti sayısını değiştirebilir.
  api('/api/scan/check', {}).then(refreshSummary).catch(() => {});
  if (job.error) throw new Error(job.error);
  return job.result;
}

async function resumeMutation() {
  const account = state.account;
  const current = accountGuard();
  const job = await api('/api/mutation/status');
  if (!job.running || !current() || state.busy) return false;
  setBusy(true);
  try {
    const result = await pollMutation(job);
    if (result.total_changed != null) notify(t('desk.changed',{count:result.total_changed}));
    else notify(job.kind === 'undo' ? t('undo.done', { mails: tn('unit.mail', result.restored) }) :
      t('delete.done', { account, mails: tn('unit.mail', result.total_deleted) }));
  } catch (err) {
    notifyError(job.kind === 'undo' ? t('undo.failed') : t('delete.failed'), err);
  } finally {
    setBusy(false);
    await load();
    await refreshUndo();
  }
  return true;
}
