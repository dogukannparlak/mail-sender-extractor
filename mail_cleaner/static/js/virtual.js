// Variable-height rows are mounted in pages. Never detach a focused page.
let stopVirtual = () => {};
function virtualList(container, rows) {
  const list = el('div', { class: 'sender-list' });
  const pageSize = 32;
  const pages = [];
  const shown = new Set();
  const mount = page => {
    if (!page || page.childElementCount) return;
    const start = Number(page.dataset.start);
    page.style.height = '';
    page.replaceChildren(...rows.slice(start, start + pageSize).map(createRow));
    shown.add(page);
  };
  function release(page) {
    if (!shown.has(page) || page.contains(document.activeElement)) return;
    page.style.height = page.getBoundingClientRect().height + 'px';
    page.replaceChildren();
    shown.delete(page);
  }
  const near = new Set();
  const observer = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) {
      if (isIntersecting) { near.add(target); mount(target); }
      else { near.delete(target); release(target); }
    }
  }, { rootMargin: '900px 0px' });
  for (let i = 0; i < rows.length; i += pageSize) {
    const page = el('div', { 'data-start': i });
    page.style.height = Math.min(pageSize, rows.length - i) * 62 + 'px';
    pages.push(page);
    list.append(page);
  }
  container.replaceChildren(list);
  pages.forEach(page => observer.observe(page));
  mount(pages[0]);
  list.addEventListener('focusout', e => {
    const page = e.target.closest('[data-start]');
    setTimeout(() => { if (!near.has(page) && list.isConnected) release(page); }, 0);
  });
  list.addEventListener('keydown', e => {
    if (e.key !== 'Tab') return;
    const page = e.target.closest('[data-start]');
    mount(e.shiftKey ? page.previousElementSibling : page.nextElementSibling);
  });
  const anchor = state.virtualFocus;
  if (anchor) {
    const pos = rows.findIndex(r => r.key === anchor.key);
    if (pos >= 0) mount(pages[Math.floor(pos / pageSize)]);
  }
  stopVirtual = () => { observer.disconnect(); stopVirtual = () => {}; };
}
