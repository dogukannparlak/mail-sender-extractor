// All mutations use the same account lock and confirmation flow as the buttons.
function actionTitle(kind) {
  return ({archive:t('desk.archive'),label:t('desk.label'),read:t('desk.read'),
    delete:t('desk.delete'),trash:t('desk.delete'),undo:t('desk.undo')})[kind];
}
async function withAccount(action) {
  if (!state.account || state.busy) return;
  setBusy(true);
  try { await action(); }
  catch (error) { notifyError(t('desk.actions'),error); }
  finally { setBusy(false); }
}
async function pickLabel() {
  const {labels} = await api('/api/labels');
  const select = el('select',{'aria-label':t('desk.label')},
    el('option',{value:''},t('desk.new_label')),labels.map(l => el('option',{value:l.id},l.name)));
  const input = el('input',{placeholder:t('desk.new_label'),required:true});
  select.onchange = () => { input.hidden = input.disabled = !!select.value; };
  if (!await choose(t('desk.label'),[select,input])) return;
  if (select.value) return labels.find(l => l.id === select.value);
  if (!await confirmDialog({title:t('desk.new_label'),lines:[state.account,input.value],confirmLabel:t('settings.save')})) return;
  return (await api('/api/labels',{name:input.value})).label;
}
function showActions() {
  if (!getSelected().length || state.busy) return;
  const buttons = ['archive','read','label'].map(kind => commandButton(actionTitle(kind),()=>applyAction(kind)));
  buttons.push(commandButton(t('desk.filters'),showRules));
  choose(t('desk.actions'),buttons,'');
}
function applyAction(action) {
  return withAccount(async () => {
    const selected = getSelected();
    if (!selected.length) return;
    const label = action === 'label' ? await pickLabel() : null;
    if (action === 'label' && !label) return;
    const request = {action,scope:state.scope,senders:selected.map(g => g.gonderen),label_id:label?.id};
    notify(t('delete.counting'));
    const count = await api('/api/count',request);
    clearNotice();
    if (!count.total) return notify(t('desk.empty'),{details:count.protected});
    const hidden = selected.filter(g => !passesFilters(g)).length;
    const ok = await confirmDialog({
      title:actionTitle(action),
      lines:[state.account, $('scopeSelect').selectedOptions[0].textContent,label?.name,
        t('desk.count',{count:count.total}), protectedLine(count)].filter(Boolean),
      items:count.details.map(d => d.email + ' · ' + d.count),
      warning:hidden ? tn('delete.hidden_warning',hidden) : '', confirmLabel:actionTitle(action)
    });
    if (!ok) return;
    try {
      const result = await pollMutation(await api('/api/action',{...request,confirm_token:count.confirm_token ?? '',background:true}));
      state.selected.clear();
      notify(t('desk.changed',{count:result.total_changed}),{action:{label:t('desk.undo'),onclick:showHistory}});
    } finally {
      state.previewCache.clear();
      closePreview(true);
      await load();
      await refreshUndo();
    }
  });
}
function protectedLine(count) {
  return count.protected?.length ? t('desk.protected') + ' · ' + count.protected.join(', ') : '';
}
async function showHistory() {
  return withAccount(async () => {
    const {actions} = await api('/api/undo/history');
    if (!actions.length) return notify(t('desk.no_history'));
    const rows = actions.map(a => el('div',{},el('strong',{}, actionTitle(a.action)+' · '+tn('unit.mail',a.count)),
      el('div',{class:'muted'},new Date(a.zaman*1000).toLocaleString(window.LANG)),
      el('div',{},a.senders.join(', '))));
    if (await choose(t('desk.history'),[el('strong',{},state.account),el('p',{},t('desk.history_note')),...rows],t('desk.undo'))) {
      await undoLastDelete(actions[0].id);
    }
  });
}
function showRules() {
  return withAccount(async () => {
    const picked = getSelected();
    let response;
    try { response = await api('/api/filters'); }
    catch (error) { if (error.body?.permission !== false) throw error; response = error.body; }
    if (!response.permission) {
      if (await choose(t('desk.auth'),[el('strong',{},state.account),el('p',{},t('desk.future'))],t('desk.auth'))) {
        await signIn({authorize_filters:true, account:state.account},state.account);
      }
      return;
    }
    const nodes = [el('strong',{},state.account),el('p',{class:'muted'},t('desk.filter_note'))];
    for (const rule of response.filters) {
      const remove = el('button',{type:'button',class:'small-btn danger'},t('desk.remove'));
      const item = el('div',{class:'rule'},el('span',{},rule.sender+' · '+actionTitle(rule.action)),remove);
      remove.onclick = async () => {
        $('choices').close('cancel');
        if (await confirmDialog({title:t('desk.remove'),lines:[responseOwner,rule.sender,actionTitle(rule.action)],confirmLabel:t('desk.remove')})
            && state.account === responseOwner) {
          await withAccount(async () => { await api('/api/filters/remove',{id:rule.id}); });
        }
      };
      nodes.push(item);
    }
    const responseOwner = state.account;
    if (picked.length !== 1) {
      await choose(t('desk.filters'),nodes.concat(el('p',{},t('desk.filter_one'))),'');
      return;
    }
    const sender = picked[0].gonderen;
    const select = el('select',{'aria-label':t('desk.actions')},['archive','label','trash'].map(kind =>
      el('option',{value:kind},actionTitle(kind))));
    if (!await choose(t('desk.filters'),nodes.concat(el('strong',{},sender),select,el('p',{},t('desk.future'))))) return;
    const label = select.value === 'label' ? await pickLabel() : null;
    if (select.value === 'label' && !label) return;
    await createRule(sender,select.value,label);
  });
}
async function createRule(sender,action,label) {
  const confirmLabel = action === 'trash' ? t('desk.filter_trash') : t('desk.filter_add');
  if (!await confirmDialog({title:t('desk.filter_add'),lines:[state.account,sender,actionTitle(action),label?.name].filter(Boolean),
    warning:t('desk.future'),confirmLabel})) return;
  await api('/api/filters',{sender,action,label_id:label?.id,confirm_trash:action === 'trash'});
  notify(t('desk.filters')+' · '+sender+' ✓');
}
$('filtersBtn').onclick = showRules;
$('historyBtn').onclick = showHistory;
$('actionsBtn').onclick = showActions;
