"""macOS penceresi: aynı yerel Flask sunucusunu kendi penceresinde açar (tarayıcı gerekmez).

Sunucu yalnız 127.0.0.1'de, boş bir portta başlar. Menü çubuğunda bir simge durur (menubar.py); "arka planda çalış"
açıksa pencere kapatılınca uygulama kapanmaz, gizlenir. Çıkış: ⌘Q ya da menü çubuğundaki "Çık"; sunucu o zaman durur.
Gerekli ek paketler: pywebview ve pyobjc-framework-ServiceManagement (requirements-desktop.txt).
"""
import os
import sys
import threading

TITLE = 'Mail Sender Extractor'

LOCALIZATION = {'cocoa.menu.about': 'Hakkında', 'cocoa.menu.services': 'Servisler',
                'cocoa.menu.hide': 'Gizle', 'cocoa.menu.hideOthers': 'Diğerlerini gizle',
                'cocoa.menu.showAll': 'Tümünü göster', 'cocoa.menu.quit': 'Çık'}


def menu_language(configured):
    if configured in ('tr', 'en'):
        return configured
    system = (os.environ.get('LANG') or '').lower()
    try:
        from Foundation import NSLocale
        system = str((NSLocale.preferredLanguages() or [system])[0]).lower()
    except ImportError:
        pass
    return 'tr' if system.startswith('tr') else 'en'


def main():
    try:
        import webview
    except ImportError:
        sys.exit('Pencere için pywebview gerekli: pip install -r requirements-desktop.txt')
    from werkzeug.serving import make_server
    os.environ['MAIL_CLEANER_APP'] = '1'  # şablonlar uygulama kipini bilsin (data-app)
    try:
        from .config import BASE_DIR, settings
        from .web import app
    except ValueError as e:  # config.ConfigError: .env'de hatalı değer
        sys.exit(f'Config error: {e}')
    from . import demo, migrate

    os.makedirs(BASE_DIR, mode=0o700, exist_ok=True)
    if settings.demo:
        demo.enable()
    else:
        migrate.run()

    server = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{server.server_port}/'
    language = menu_language(settings.language)
    try:
        from . import commands
        webview.settings['SHOW_DEFAULT_MENUS'] = False
        window = webview.create_window(TITLE, url, width=1280, height=840, min_size=(900, 600),
                                       js_api=commands.DetailWindow(url))
        menus, labels, toggles = commands.build_menu(window, language)

        def ready():
            _start_menubar(window, url, language, settings)
            commands.watch(window, labels, toggles)

        webview.start(ready, menu=menus, localization=LOCALIZATION if language == 'tr' else {})
    finally:
        server.shutdown()


def _start_menubar(window, url, language, settings):
    """webview.start'ın arka plan iş parçacığında çağrılır; menü çubuğu ana iş parçacığında kurulur."""
    from PyObjCTools import AppHelper
    from . import menubar, web

    def check_all():
        return web.check_all(language)

    def scan_all():
        window.load_url(url + '?scan=all')  # ana sayfa açılınca bütün hesapları tarar (main.js)

    AppHelper.callAfter(menubar.install, window, language, settings, check_all, scan_all, web.mail_summary)


if __name__ == '__main__':
    main()
