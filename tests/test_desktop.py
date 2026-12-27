from flask.testing import FlaskClient
from mail_cleaner import web


def test_csrf_requires_token_and_same_origin():
    client = FlaskClient(web.app)
    for headers in ({}, {'X-CSRF-Token': 'bad'}, {'X-CSRF-Token': web.CSRF_TOKEN, 'Origin': 'https://other.test'}):
        assert client.post('/api/views', json={}, headers=headers).status_code == 403


def test_version_order_and_unsigned_rejection(tmp_path, monkeypatch):
    import pytest
    from mail_cleaner import updater
    assert updater.version('0.10.0') > updater.version('0.9.9')
    with pytest.raises(ValueError):
        updater.version('0.10.1beta')
    with pytest.raises(ValueError):
        updater.verify(tmp_path, 'not set')


def test_update_rollback_and_failed_signature(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import pytest
    from mail_cleaner import updater

    app = tmp_path / 'current.app'
    candidate = tmp_path / 'candidate.app'
    app.write_text('1.0.0')
    candidate.write_text('2.0.0')
    monkeypatch.setattr(updater, 'identity', lambda path: '0123456789')
    monkeypatch.setattr(updater, 'verify', lambda path, team: path.read_text())
    monkeypatch.setattr(subprocess, 'run', lambda args, **kw: shutil.copy(args[1], args[2]))
    assert not updater.swap(app, candidate, False, lambda *args: False)
    assert app.read_text() == '1.0.0'
    assert updater.swap(app, candidate, False, lambda *args: True)
    assert app.read_text() == '2.0.0'
    assert updater.swap(app, updater.previous(app), True, lambda *args: True)
    assert app.read_text() == '1.0.0'

    def reject_staged(path, team):
        if path not in (app, candidate):
            raise ValueError('Invalid signature')
        return path.read_text()

    monkeypatch.setattr(updater, 'verify', reject_staged)
    with pytest.raises(ValueError):
        updater.swap(app, candidate, False, lambda *args: True)
    assert app.read_text() == '1.0.0'


def test_localized_go_menu(monkeypatch):
    import sys
    from types import SimpleNamespace
    from mail_cleaner import commands

    menu = SimpleNamespace(Menu=lambda title, items: (title, items), MenuAction=lambda name, callback: name)
    monkeypatch.setitem(sys.modules, 'webview.menu', menu)
    for language, go, home in [('tr', 'Git', 'Ana Sayfa'), ('en', 'Go', 'Home')]:
        menus, labels, _ = commands.build_menu(None, language)
        assert dict(menus)[go][0] == home
        assert labels[home] == '/'
