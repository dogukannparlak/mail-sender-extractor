"""macOS menü çubuğu simgesi, arka planda çalışma ve oturum açılışında başlatma (yalnız masaüstü uygulamasında).

Saf mantık (metinler, kontrol özeti, giriş öğesi durumu) en üstte ve testlidir; AppKit kodu `install()` içinde
yüklenir, böylece bu modül pyobjc olmadan da içe aktarılabilir.
"""
import threading
import time

TEXTS = {
    'tr': {'open': 'Uygulamayı aç', 'out': 'Çıkış yapıldı', 'reauth': 'Yeniden giriş gerekli',
           'unknown': 'Kontrol edilmedi', 'running': 'Taranıyor', 'count': '{count} yeni mail', 'check': 'Yeni bir şey var mı?', 'checking': 'Kontrol ediliyor…',
           'nothing_new': 'Yeni bir şey yok', 'new_mail': '{count} yeni mail · tara', 'never_scanned': 'Taranmamış hesap var · tara',
           'check_failed': 'Kontrol başarısız: {error}', 'last_check': 'Son kontrol: {time}',
           'background': 'Pencere kapanınca arka planda çalış', 'login': 'Oturum açılışında başlat', 'quit': 'Çık',
           'login_needs_approval': 'Sistem Ayarları › Genel › Giriş Öğeleri\'nde onay bekliyor',
           'login_unavailable': 'Yalnız /Applications\'taki uygulamadan açılabilir',
           'login_failed': 'Oturum açılışı ayarlanamadı: {error}'},
    'en': {'open': 'Open app', 'out': 'Signed out', 'reauth': 'Sign in again',
           'unknown': 'Not checked', 'running': 'Scanning', 'count': '{count} new', 'check': 'Anything new?', 'checking': 'Checking…',
           'nothing_new': 'Nothing new', 'new_mail': '{count} new mails · scan', 'never_scanned': 'An account is not scanned yet · scan',
           'check_failed': 'Check failed: {error}', 'last_check': 'Last check: {time}',
           'background': 'Keep running when the window closes', 'login': 'Open at login', 'quit': 'Quit',
           'login_needs_approval': 'Waiting for approval in System Settings › General › Login Items',
           'login_unavailable': 'Only works for the app in /Applications',
           'login_failed': 'Could not change open at login: {error}'},
}

# SMAppService.status değerleri
LOGIN_NOT_REGISTERED, LOGIN_ENABLED, LOGIN_REQUIRES_APPROVAL, LOGIN_NOT_FOUND = 0, 1, 2, 3


def summarize(results):
    """`_check_account` sonuçlarından menü özeti: (yeni mail toplamı, taranmamış hesap var mı, ilk hata ya da None)."""
    new = sum(r['new'] for r in results if r['scanned'] and not r['error'] and not r['running'])
    never = any(not r['scanned'] and not r['error'] for r in results)
    error = next((f"{r['account']}: {r['error']}" for r in results if r['error']), None)
    return new, never, error


def status_line(results, language):
    """Menüdeki durum satırı ve simge yanındaki kısa metin (yeni mail sayısı, yoksa boş)."""
    text = TEXTS[language]
    new, never, error = summarize(results)
    if new:
        return text['new_mail'].format(count=new), str(new)
    if never:
        return text['never_scanned'], '•'
    if error:
        return text['check_failed'].format(error=error), '!'
    return text['nothing_new'], ''


def account_line(row, language):
    text = TEXTS[language]
    for field, label in [('signed_out', 'out'), ('reauth', 'reauth'), ('running', 'running'), ('unknown', 'unknown')]:
        if row.get(field):
            return text[label]
    if row.get('error'):
        return text['check_failed'].format(error=row['error'])
    if not row['scanned']:
        return text['never_scanned'].split(' · ')[0]
    return text['count'].format(count=row['new'])


def counted(rows):
    return [r for r in rows if not (r.get('unknown') or r.get('signed_out') or r.get('reauth') or r.get('running'))]


def login_item_available():
    """Oturum açılışı yalnız paketlenmiş .app'te anlamlı. Kayıtsız uygulamada SMAppService durumu "notFound" da
    olabildiği için durum koda bakılmaz; kayıt denenir, hata varsa gösterilir."""
    import sys
    if not getattr(sys, 'frozen', False):
        return False
    try:
        import ServiceManagement  # noqa: F401
    except ImportError:
        return False
    return True


def login_item_note(status, language, available=True):
    """Giriş öğesi durumu için açıklama (sorun yoksa None)."""
    text = TEXTS[language]
    if not available:
        return text['login_unavailable']
    if status == LOGIN_REQUIRES_APPROVAL:
        return text['login_needs_approval']
    return None


def login_item_status():
    """SMAppService.mainAppService durumu; ServiceManagement yoksa LOGIN_NOT_FOUND."""
    try:
        from ServiceManagement import SMAppService
    except ImportError:
        return LOGIN_NOT_FOUND
    return int(SMAppService.mainAppService().status())


def set_login_item(enabled):
    """Oturum açılışında başlatmayı açar/kapatır. Hata mesajını döner (başarıda None); hata yutulmaz."""
    try:
        from ServiceManagement import SMAppService
    except ImportError:
        return 'ServiceManagement'
    service = SMAppService.mainAppService()
    if enabled:
        ok, error = service.registerAndReturnError_(None)
    else:
        ok, error = service.unregisterAndReturnError_(None)
    if ok:
        if enabled and int(service.status()) == LOGIN_REQUIRES_APPROVAL:
            SMAppService.openSystemSettingsLoginItems()
        return None
    return str(error.localizedDescription()) if error is not None else 'unknown error'


def should_refuse_quit(hidden, background, from_other_app, has_reason):
    """Gizli pencereyle arka planda çalışırken başka bir uygulamanın gönderdiği nedensiz "kapan" Apple olayı reddedilir.

    Penceresiz uygulamaları kapatan yardımcılar (ör. Vorssaint) bu olayı gönderir. Oturum kapatma/yeniden başlatma
    olayı bir neden taşır ('why?'), ⌘Q ve menüdeki "Çık" ise Apple olayı değildir: bunlar her zaman kapatır.
    """
    return hidden and background and from_other_app and not has_reason


def quit_request_info():
    """O anki çıkış isteği başka bir süreçten mi geldi, bir nedeni (oturum kapatma vb.) var mı?"""
    import os
    import AppKit
    event = AppKit.NSAppleEventManager.sharedAppleEventManager().currentAppleEvent()
    if event is None:
        return {'from_other_app': False, 'has_reason': False}
    sender = event.attributeDescriptorForKeyword_(int.from_bytes(b'spid', 'big'))
    sender_pid = sender.int32Value() if sender is not None else 0
    reason = event.attributeDescriptorForKeyword_(int.from_bytes(b'why?', 'big')) or \
        event.paramDescriptorForKeyword_(int.from_bytes(b'why?', 'big'))
    return {'from_other_app': sender_pid not in (0, os.getpid()), 'has_reason': reason is not None}


def launched_at_login():
    """Uygulama oturum açılışında mı başlatıldı? (Apple olayındaki keyAELaunchedAsLogInItem; bulunamazsa False.)"""
    try:
        import AppKit
        event = AppKit.NSAppleEventManager.sharedAppleEventManager().currentAppleEvent()
        if event is None:
            return False
        prop = event.paramDescriptorForKeyword_(int.from_bytes(b'prdt', 'big'))
        return prop is not None and prop.enumCodeValue() == int.from_bytes(b'lgit', 'big')
    except Exception:  # noqa: BLE001 — sezgisel; yoksa pencere normal açılır
        return False


def install(window, language, settings, check_all, on_scan_request, summary):
    """Menü çubuğu simgesini kurar; pencere kapatılınca (ayar açıksa) uygulamayı arka planda tutar.

    check_all(): bütün hesapların `_check_account` sonuçları. on_scan_request(): pencereyi açıp taramayı başlatır.
    Ana iş parçacığında, NSApplication çalışırken çağrılmalı.
    """
    import AppKit
    import objc
    from PyObjCTools import AppHelper
    from webview.platforms import cocoa

    text = TEXTS[language]
    app = AppKit.NSApplication.sharedApplication()
    state = {'quitting': False, 'hidden': False, 'results': None, 'checked_at': None}

    def show_window():
        state['hidden'] = False
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
        window.show()
        app.activateIgnoringOtherApps_(True)

    def hide_window():
        state['hidden'] = True
        window.hide()
        # Pencere yokken Dock simgesi de gizlenir; uygulamaya menü çubuğundan ulaşılır.
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)

    def on_closing():
        if state['quitting'] or not settings.run_in_background:
            return True
        AppHelper.callAfter(hide_window)
        return False  # kapanmayı iptal et: pencere gizlenir, sunucu çalışmaya devam eder

    window.events.closing += on_closing

    # ⌘Q ve "Çık" pencere kapatmadan ayrılsın: çıkış isteği gelince bayrak kalkar, closing iptal etmez.
    original_terminate = cocoa.BrowserView.AppDelegate.applicationShouldTerminate_

    def applicationShouldTerminate_(self, sender):
        if not state['quitting'] and should_refuse_quit(
                hidden=state['hidden'], background=settings.run_in_background, **quit_request_info()):
            return 0  # NSTerminateCancel: arka planda çalışırken başka bir uygulamanın "kapan" isteği
        state['quitting'] = True
        reply = original_terminate(self, sender)
        if not reply:
            state['quitting'] = False
        return reply

    objc.classAddMethods(cocoa.BrowserView.AppDelegate, [
        objc.selector(applicationShouldTerminate_, selector=b'applicationShouldTerminate:', signature=b'I@:@')])

    def reopen(self, sender, has_visible_windows):  # Dock simgesine tıklama
        show_window()
        return True

    objc.classAddMethods(cocoa.BrowserView.AppDelegate, [
        objc.selector(reopen, selector=b'applicationShouldHandleReopen:hasVisibleWindows:')])

    item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(AppKit.NSVariableStatusItemLength)
    image = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_('envelope', 'Mail Sender Extractor')
    image.setTemplate_(True)
    item.button().setImage_(image)
    item.button().setImagePosition_(AppKit.NSImageLeft)

    class StatusController(AppKit.NSObject):
        def openWindow_(self, sender):
            show_window()

        def check_(self, sender):
            run_check()

        def scan_(self, sender):
            show_window()
            on_scan_request()

        def toggleBackground_(self, sender):
            settings.run_in_background = not settings.run_in_background
            save_setting('RUN_IN_BACKGROUND', '1' if settings.run_in_background else '0')
            refresh_menu()

        def toggleLogin_(self, sender):
            error = set_login_item(login_item_status() != LOGIN_ENABLED)
            if error:
                alert = AppKit.NSAlert.alloc().init()
                alert.setMessageText_(text['login_failed'].format(error=error))
                alert.runModal()
            refresh_menu()

        def quit_(self, sender):
            state['quitting'] = True
            app.terminate_(sender)

        def menuNeedsUpdate_(self, menu):
            refresh_menu()

    controller = StatusController.alloc().init()
    menu = AppKit.NSMenu.alloc().init()
    menu.setDelegate_(controller)
    item.setMenu_(menu)

    def add(title, action=None, checked=None, enabled=True):
        entry = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, '')
        if action:
            entry.setTarget_(controller)
        entry.setEnabled_(enabled and action is not None)
        if checked is not None:
            entry.setState_(AppKit.NSControlStateValueOn if checked else AppKit.NSControlStateValueOff)
        menu.addItem_(entry)
        return entry

    def sync_summary():
        rows = summary()
        if rows == state['results']:
            return
        state['results'] = rows
        valid = counted(rows)
        badge = status_line(valid, language)[1]
        if any(r['scanned'] and not r['error'] for r in valid):
            badge = str(summarize(valid)[0])
        elif any(r.get('reauth') for r in rows):
            badge = '!'
        item.button().setTitle_(badge)

    def refresh_menu():
        sync_summary()
        menu.removeAllItems()
        menu.setAutoenablesItems_(False)
        add(text['open'], 'openWindow:')
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        rows = state['results']
        valid = counted(rows)
        if valid:
            line, _ = status_line(valid, language)
            new, never, _ = summarize(valid)
            add(line, 'scan:' if (new or never) else None)
        for row in rows:
            add(f"{row['account']}  ·  {account_line(row, language)}")
        checked = max((r.get('checked_at', 0) for r in rows), default=0)
        if checked:
            add(text['last_check'].format(time=time.strftime('%H:%M', time.localtime(checked))))
        busy = state['checked_at'] == 'running'
        add(text['checking'] if busy else text['check'], 'check:', enabled=not busy)
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        add(text['background'], 'toggleBackground:', checked=settings.run_in_background)
        login, available = login_item_status(), login_item_available()
        add(text['login'], 'toggleLogin:', checked=login == LOGIN_ENABLED, enabled=available)
        note = login_item_note(login, language, available)
        if note:
            add(note)
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        add(text['quit'], 'quit:')

    def show_result():
        state['checked_at'] = time.time()
        refresh_menu()

    def run_check():
        if state['checked_at'] == 'running':
            return
        state['checked_at'] = 'running'
        refresh_menu()

        def work():
            try:
                check_all()
            finally:
                AppHelper.callAfter(show_result)

        threading.Thread(target=work, daemon=True).start()

    def periodic():
        last = time.monotonic()
        while True:
            time.sleep(3)
            AppHelper.callAfter(sync_summary)
            minutes = settings.background_check_minutes
            if minutes and time.monotonic() - last >= minutes * 60:
                last = time.monotonic()
                AppHelper.callAfter(run_check)

    threading.Thread(target=periodic, daemon=True).start()
    refresh_menu()
    if launched_at_login():
        hide_window()
    return {'show': show_window, 'hide': hide_window, 'check': run_check, 'state': state, 'item': item}


def save_setting(name, value):
    """Menüden değişen ayarı .env'e yazar (Ayarlar sayfasıyla aynı dosya)."""
    from . import config
    from .tools import update_env_file
    try:
        update_env_file(config.ENV_PATH, {name: value})
    except OSError:
        pass  # menüdeki seçim bu oturumda geçerli kalır
