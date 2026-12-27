"""Localized macOS commands. Native text editing stays with the first responder."""
from urllib.parse import urlencode


class DetailWindow:
    def __init__(self, url):
        self._url = url

    def detail(self, account, sender, scope):
        import webview
        if not all(isinstance(s, str) and 0 < len(s) < 512 for s in (account, sender, scope)):
            return
        query = urlencode(dict(account=account, sender=sender, scope=scope))
        webview.create_window(sender, self._url + 'detail?' + query, width=640, height=650)


def build_menu(window, language):
    from webview.menu import Menu, MenuAction
    from . import updater
    labels = {}

    def tr(turkish, english):
        return turkish if language == 'tr' else english

    def dispatch(key):
        import webview
        target = webview.active_window() or window
        target.evaluate_js(f"desktopDispatch({key!r}); void 0")

    def action(key, turkish, english):
        name = tr(turkish, english)
        labels[name] = key
        return MenuAction(name, lambda: dispatch(key))

    def update(mode, turkish, english):
        return MenuAction(tr(turkish, english), lambda: updater.start(mode, language))

    menus = [
        Menu('__app__', [
            update('check', 'Güncellemeleri kontrol et…', 'Check for Updates…'),
            update('install', 'İmzalı güncellemeyi kur…', 'Install Signed Update…'),
            update('rollback', 'Önceki sürüme dön…', 'Restore Previous Version…')]),
        Menu(tr('Dosya', 'File'), [
            action('/api/export/csv', 'Gönderenleri CSV olarak dışa aktar…', 'Export Senders as CSV…'),
            action('/api/data/backup', 'Uygulama verilerini yedekle…', 'Back Up App Data…'),
            action('/api/data/open', 'Veri klasörünü aç', 'Open Data Folder')]),
        Menu(tr('Düzen', 'Edit'), [
            action('undo:', 'Geri al', 'Undo'), action('redo:', 'Yinele', 'Redo'),
            action('cut:', 'Kes', 'Cut'), action('copy:', 'Kopyala', 'Copy'),
            action('paste:', 'Yapıştır', 'Paste'), action('selectAll:', 'Tümünü seç', 'Select All'),
            action('find', 'Bul', 'Find')]),
        Menu(tr('Görünüm', 'View'), [
            action('address', 'Gönderene göre grupla', 'Group by Sender'),
            action('domain', 'Alan adına göre grupla', 'Group by Domain'),
            action('rail', 'Kenar çubuğunu gizle', 'Hide Sidebar'),
            action('preview', 'Önizlemeyi göster', 'Show Preview'),
            action('compact', 'Kompakt liste', 'Compact List'),
            action('zoomIn', 'Yakınlaştır', 'Zoom In'), action('zoomOut', 'Uzaklaştır', 'Zoom Out'),
            action('toggleFullScreen:', 'Tam ekrana geç', 'Enter Full Screen')]),
        Menu(tr('Posta', 'Mail'), [
            action('checkNewBtn', 'Okunmamış sayısını yenile', 'Refresh Unread Count'),
            Menu(tr('Hesapları tara', 'Scan Accounts'), [
                action('scanBtn', 'Seçili hesabı tara', 'Scan Selected Account'),
                action('scanAllBtn', 'Tüm hesapları tara', 'Scan All Accounts'),
                action('full', 'Tam tarama…', 'Full Scan…')]),
            action('cancelScanBtn', 'Taramayı iptal et', 'Cancel Scan'),
            Menu(tr('Seçili iletiler', 'Selected Messages'), [
                action('archive', 'Arşivle', 'Archive'), action('label', 'Etiketle…', 'Label…'),
                action('read', 'Okundu olarak işaretle', 'Mark as Read'),
                action('deleteBtn', 'Çöpe taşı…', 'Move to Trash…')]),
            action('historyBtn', 'Son posta işlemini geri al…', 'Undo Last Mail Action…')]),
        Menu(tr('Sayfalar', 'Pages'), [
            action('/', 'Gönderenler', 'Senders'), action('/combined', 'Tüm hesaplar', 'All Accounts'),
            action('/subscriptions', 'Abonelikler', 'Subscriptions'),
            action('/notifications', 'Bildirimler', 'Notifications'),
            action('/activity-log', 'Etkinlik günlüğü', 'Activity Log'),
            action('/insights', 'İstatistikler', 'Insights'),
            action('detach', 'Göndereni yeni pencerede aç', 'Open Sender in New Window'),
            action('browser', 'Bu sayfayı tarayıcıda aç', 'Open This Page in Browser')]),
        Menu(tr('Ayarlar', 'Settings'), [
            action('/settings', 'Tüm ayarlar…', 'All Settings…'),
            action('/settings#accounts', 'Hesapları yönet…', 'Manage Accounts…'),
            action('add', 'Hesap ekle…', 'Add Account…'),
            action('/settings#scanning', 'Tarama ayarları…', 'Scan Settings…'),
            action('/settings#background', 'Menü çubuğu ve arka plan…', 'Menu Bar and Background…')]),
        Menu(tr('Yardım', 'Help'), [
            action('/help/setup', 'Kurulum rehberi', 'Setup Guide'), action('/help/features', 'Özellikler', 'Features'),
            action('/help/configuration', 'Yapılandırma rehberi', 'Configuration Guide'),
            action('short', 'Klavye kısayolları', 'Keyboard Shortcuts')]),
    ]
    toggles = {'rail': ('hidden', tr('Kenar çubuğunu göster', 'Show Sidebar')),
               'preview': ('reading', tr('Önizlemeyi gizle', 'Hide Preview'))}
    return menus, labels, toggles


def sync(labels, toggles, snapshot):
    import AppKit
    shortcuts = {'undo:': 'z', 'redo:': 'Z', 'cut:': 'x', 'copy:': 'c', 'paste:': 'v',
                 'selectAll:': 'a', 'find': 'f', '/settings': ',', 'zoomIn': '+', 'zoomOut': '-'}
    originals = {key: title for title, key in labels.items()}
    lookup = {**labels, **{title: key for key, (_, title) in toggles.items()}}

    def visit(menu):
        menu.setAutoenablesItems_(False)
        for item in menu.itemArray():
            if item.submenu():
                visit(item.submenu())
                item.setEnabled_(any(child.isEnabled() for child in item.submenu().itemArray()))
                continue
            key = lookup.get(item.title())
            if not key:
                continue
            if key in shortcuts:
                item.setKeyEquivalent_(shortcuts[key])
            if key.endswith(':'):
                item.setTarget_(None)
                item.setAction_(key)
                item.setEnabled_(AppKit.NSApplication.sharedApplication().targetForAction_(key) is not None)
                continue
            if key in toggles:
                flag, alternate = toggles[key]
                item.setTitle_(alternate if snapshot.get(flag) else originals[key])
            enabled = key in ('browser', 'short', 'zoomIn', 'zoomOut', 'rail')
            if not snapshot.get('detail'):
                enabled |= key.startswith('/') or bool(snapshot.get(key))
                if key == '/api/export/csv':
                    enabled = bool(snapshot.get('csv'))
            item.setEnabled_(enabled and not snapshot.get('modal'))

    for item in AppKit.NSApplication.sharedApplication().mainMenu().itemArray()[1:]:
        if item.submenu() and any(i.title() in lookup for i in item.submenu().itemArray()):
            visit(item.submenu())


def watch(window, labels, toggles):
    import webview
    from PyObjCTools import AppHelper
    import threading
    stopped = threading.Event()
    window.events.closed += stopped.set
    while not stopped.wait(.45):
        try:
            target = webview.active_window()
            if target is None:
                continue
            snapshot = target.evaluate_js("window.desktopSnapshot ? desktopSnapshot() : {}")
            if isinstance(snapshot, dict):
                AppHelper.callAfter(sync, labels, toggles, snapshot)
        except Exception:
            # A page can disappear while the current command state is being read.
            continue
