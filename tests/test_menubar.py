"""Menü çubuğu, arka planda çalışma ve oturum açılışı: AppKit gerektirmeyen mantık."""
import pytest

from mail_cleaner import config, menubar, web


@pytest.fixture
def client():
    web.app.config['TESTING'] = True
    return web.app.test_client()


def result(account='a@x.com', new=0, scanned=True, running=False, error=None):
    return {'account': account, 'new': new, 'gone': 0, 'scanned': scanned, 'running': running, 'error': error}


def test_summary_counts_new_mail_and_ignores_running_and_failed_accounts():
    results = [result(new=3), result(new=4, running=True), result(new=9, error='boom'), result(new=2)]
    assert menubar.summarize(results) == (5, False, 'a@x.com: boom')


def test_status_line_prefers_new_mail_then_unscanned_then_error():
    assert menubar.status_line([result(new=2)], 'tr') == ('2 yeni mail · tara', '2')
    assert menubar.status_line([result(scanned=False, new=50)], 'tr') == ('Taranmamış hesap var · tara', '•')
    assert menubar.status_line([result(error='boom')], 'en') == ('Check failed: a@x.com: boom', '!')
    assert menubar.status_line([result()], 'en') == ('Nothing new', '')


def test_texts_have_the_same_keys_in_both_languages():
    assert set(menubar.TEXTS['tr']) == set(menubar.TEXTS['en'])


def test_login_item_note_explains_approval_and_dev_builds():
    assert menubar.login_item_note(menubar.LOGIN_ENABLED, 'tr') is None
    assert 'Giriş Öğeleri' in menubar.login_item_note(menubar.LOGIN_REQUIRES_APPROVAL, 'tr')
    assert menubar.login_item_note(menubar.LOGIN_NOT_FOUND, 'en') is None  # kayıtsız .app: denenebilir
    assert '/Applications' in menubar.login_item_note(menubar.LOGIN_NOT_FOUND, 'en', available=False)
    assert menubar.login_item_available() is False  # testler paketlenmemiş Python'da çalışır


def test_background_settings_defaults_and_validation(tmp_path):
    settings = config.load_settings(str(tmp_path / 'yok.env'), environ={})
    assert (settings.run_in_background, settings.background_check_minutes) == (True, 60)
    env = tmp_path / '.env'
    env.write_text('RUN_IN_BACKGROUND=0\nBACKGROUND_CHECK_MINUTES=0\n', encoding='utf-8')
    settings = config.load_settings(str(env), environ={})
    assert (settings.run_in_background, settings.background_check_minutes) == (False, 0)


def test_login_item_api_reports_state_and_surfaces_errors(client, monkeypatch):
    calls = []
    monkeypatch.setattr(menubar, 'login_item_status', lambda: menubar.LOGIN_REQUIRES_APPROVAL)
    monkeypatch.setattr(menubar, 'login_item_available', lambda: True)
    monkeypatch.setattr(menubar, 'set_login_item', lambda enabled: calls.append(enabled) or None)

    body = client.get('/api/login-item').get_json()
    assert body['available'] is True and body['enabled'] is False and 'Giriş Öğeleri' in body['note']

    assert client.post('/api/login-item', json={'enabled': True}).status_code == 200 and calls == [True]
    assert client.post('/api/login-item', json={'enabled': 'evet'}).status_code == 400

    monkeypatch.setattr(menubar, 'set_login_item', lambda enabled: 'Operation not permitted')
    resp = client.post('/api/login-item', json={'enabled': True})
    assert resp.status_code == 400 and 'Operation not permitted' in resp.get_json()['error']


def test_settings_page_shows_desktop_section_only_in_the_app(client, monkeypatch):
    assert 'loginItem' not in client.get('/settings').get_data(as_text=True)
    monkeypatch.setenv('MAIL_CLEANER_APP', '1')
    page = client.get('/settings').get_data(as_text=True)
    assert 'id="loginItem"' in page and 'name="RUN_IN_BACKGROUND"' in page and '60 dakikada bir' in page


def test_settings_page_keeps_a_custom_background_interval_selected(client, monkeypatch):
    monkeypatch.setenv('MAIL_CLEANER_APP', '1')
    monkeypatch.setattr(config.settings, 'background_check_minutes', 7)
    page = client.get('/settings').get_data(as_text=True)
    assert '<option value="7" selected>' in page


def test_background_app_refuses_quit_requests_from_other_apps_only_when_hidden():
    refuse = menubar.should_refuse_quit
    assert refuse(hidden=True, background=True, from_other_app=True, has_reason=False)
    assert not refuse(hidden=True, background=True, from_other_app=True, has_reason=True)   # oturum kapatma
    assert not refuse(hidden=True, background=True, from_other_app=False, has_reason=False)  # ⌘Q / Çık
    assert not refuse(hidden=False, background=True, from_other_app=True, has_reason=False)  # pencere açık
    assert not refuse(hidden=True, background=False, from_other_app=True, has_reason=False)
