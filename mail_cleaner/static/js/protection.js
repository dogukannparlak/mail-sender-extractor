// --- Koruma ------------------------------------------------------------------

async function toggleProtected(value, makeProtected, btn) {
  // disabled yerine aria-disabled: disabled buton odağı kaybeder, liste yeniden çizilince odak geri verilemez.
  if (btn.getAttribute('aria-disabled') === 'true') return;
  btn.setAttribute('aria-disabled', 'true');
  const current = accountGuard();
  try {
    const rules = await api('/api/protected', { account: state.account, value, protected: makeProtected });
    if (!current()) return;
    state.protectedList = rules;
    setData(state.data);
    notify(t(makeProtected ? 'protect.on' : 'protect.off', { value }));
  } catch (err) {
    if (!current()) return;
    btn.removeAttribute('aria-disabled');
    notifyError(t('protect.failed'), err);
  }
}

