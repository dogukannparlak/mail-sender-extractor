// Yalnız bu uygulamanın aynı kökendeki yazma isteklerine anahtarı ekle.
function localRequest(url, options = {}) {
  if (new URL(url, location.href).origin !== location.origin) throw new Error('Invalid origin');
  const headers = new Headers(options.headers);
  if (options.method && options.method !== 'GET') {
    headers.set('X-CSRF-Token', document.querySelector('meta[name="csrf-token"]').content);
  }
  return fetch(url, { ...options, headers, redirect: 'error' });
}
