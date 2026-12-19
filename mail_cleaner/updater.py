"""User-initiated local macOS updates. Never execute a download or trust a release URL from JSON."""
import os
import plistlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

from . import __version__

REPO = 'dogukannparlak/mail-sender-extractor'
IDENTIFIER = 'io.github.dogukannparlak.mail-sender-extractor'
APP = Path('/Applications/Mail Sender Extractor.app')


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,7}\.[0-9]{1,7}\.[0-9]{1,7}', value):
        raise ValueError('Invalid version')
    return tuple(map(int, value.split('.')))


def latest():
    response = requests.get(f'https://api.github.com/repos/{REPO}/releases/latest', timeout=(4, 10))
    response.raise_for_status()
    tag = response.json()['tag_name'].removeprefix('v')
    version(tag)
    return tag


def verify(path, team):
    if not re.fullmatch('[A-Z0-9]{10}', team) or path.is_symlink():
        raise ValueError('Invalid signing identity')
    requirement = f'=anchor apple generic and identifier "{IDENTIFIER}" and certificate leaf[subject.OU] = "{team}"'
    subprocess.run(['/usr/bin/codesign', '--verify', '--strict', '--deep', '-R', requirement, str(path)],
                   check=True, capture_output=True, timeout=90)
    with (path / 'Contents/Info.plist').open('rb') as stream:
        info = plistlib.load(stream)
    if info['CFBundleIdentifier'] != IDENTIFIER:
        raise ValueError('Unexpected bundle ID')
    value = info['CFBundleShortVersionString']
    version(value)
    return value


def identity(app):
    result = subprocess.run(['/usr/bin/codesign', '-dv', str(app)], check=True, capture_output=True,
                            text=True, timeout=10)
    match = re.search(r'^TeamIdentifier=([A-Z0-9]{10})$', result.stderr, re.M)
    if not match:
        raise ValueError('Unsigned installation')
    return match[1]


def swap(app, source, rollback, confirm):
    team = identity(app)
    current = verify(app, team)
    target = verify(source, team)
    if (version(target) >= version(current) if rollback else version(target) <= version(current)):
        raise ValueError('Unexpected version')
    if not confirm(current, target):
        return False
    folder = Path(tempfile.mkdtemp(prefix='.mse-version-', dir=app.parent))
    staged = folder / app.name
    subprocess.run(['/usr/bin/ditto', str(source), str(staged)], check=True, timeout=120)
    if verify(staged, team) != target or verify(app, team) != current:
        raise ValueError('Package changed during copy')
    previous = folder / 'previous.app'
    os.rename(app, previous)
    try:
        os.rename(staged, app)
    except OSError:
        os.rename(previous, app)
        raise
    return True


def previous(app):
    return max(app.parent.glob('.mse-version-*/previous.app'), key=lambda p: p.parent.stat().st_mtime_ns)


def busy():
    from . import state, web
    with state.lock:
        active = any(state.mutations.values()) or any(s.get('running') for s in state.scans.values())
    return active or web._signin_snapshot()['state'] == 'waiting'


def start(mode, language):
    import webbrowser
    import AppKit
    from PyObjCTools import AppHelper

    def tr(turkish, english):
        return turkish if language == 'tr' else english

    def alert(text, button=None):
        dialog = AppKit.NSAlert.alloc().init()
        dialog.setMessageText_(text)
        if button:
            dialog.addButtonWithTitle_(tr('İptal', 'Cancel'))
            dialog.addButtonWithTitle_(button)
        return dialog.runModal() == AppKit.NSAlertSecondButtonReturn

    def report(tag):
        if version(tag) <= version(__version__):
            alert(tr('Güncel sürüm', 'Up to date') + ' · ' + __version__)
        elif alert(f'{__version__} → {tag}', tr('GitHub’da aç', 'View on GitHub')):
            webbrowser.open(f'https://github.com/{REPO}/releases/latest')

    def confirm(current, target):
        if not alert(f'{current} → {target}', tr('Kur ve çık', 'Install and Quit')):
            return False
        if busy():
            alert(tr('Önce açık işlemlerin bitmesini bekleyin.', 'Wait for ongoing tasks to finish.'))
            return False
        return True

    def install():
        try:
            if not getattr(sys, 'frozen', False) or Path(sys.executable).resolve().parents[2] != APP:
                return alert(tr('Kurulum için Uygulamalar klasöründen başlatın.', 'Start from Applications to install.'))
            if mode == 'rollback':
                source = previous(APP)
            else:
                panel = AppKit.NSOpenPanel.openPanel()
                panel.setAllowedFileTypes_(['app'])
                panel.setCanChooseDirectories_(False)
                if panel.runModal() != AppKit.NSModalResponseOK:
                    return
                source = Path(panel.URL().path())
            if swap(APP, source, mode == 'rollback', confirm):
                alert(tr('Kurulum tamamlandı. Uygulamayı tekrar açın.', 'Installation complete. Reopen the app.'))
                AppKit.NSApplication.sharedApplication().terminate_(None)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            alert(tr('Kurulum yapılamadı. Paket, imza, sürüm veya klasör iznini kontrol edin.',
                     'Installation failed. Check the package, signature, version and folder permissions.'))

    if mode == 'check':
        try:
            tag = latest()
        except (requests.RequestException, ValueError, AttributeError, KeyError, TypeError):
            AppHelper.callAfter(alert, tr('Sürüm kontrol edilemedi.', 'Could not check for updates.'))
        else:
            AppHelper.callAfter(report, tag)
    else:
        AppHelper.callAfter(install)
