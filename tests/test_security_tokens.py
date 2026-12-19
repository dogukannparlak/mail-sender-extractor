"""Exercise token isolation and Keychain lifecycle using no Google or macOS secrets."""
import io
import json
import os
import stat
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials

from conftest import TEST_ACCOUNT
from mail_cleaner import accounts, auth, config, keychain, tools, unsubscribe, web


class MemorySecurity:
    kSecClass = 'class'
    kSecClassGenericPassword = 'generic'
    kSecAttrService = 'service'
    kSecAttrAccount = 'account'
    kSecReturnData = 'return-data'
    kSecValueData = 'data'
    errSecSuccess = 0
    errSecItemNotFound = -25300
    errSecDuplicateItem = -25299

    def __init__(self):
        self.items = {}

    def SecItemCopyMatching(self, query, _):
        item = self.items.get(query['account'])
        return (self.errSecItemNotFound, None) if item is None else (self.errSecSuccess, item)

    def SecItemAdd(self, query, _):
        if query['account'] in self.items:
            return self.errSecDuplicateItem, None
        self.items[query['account']] = query['data']
        return self.errSecSuccess, None

    def SecItemUpdate(self, query, payload):
        if query['account'] not in self.items:
            return self.errSecItemNotFound
        self.items[query['account']] = payload['data']
        return self.errSecSuccess

    def SecItemDelete(self, query):
        return self.errSecSuccess if self.items.pop(query['account'], None) is not None else self.errSecItemNotFound


@pytest.fixture
def memory_keychain(monkeypatch):
    backend = MemorySecurity()
    monkeypatch.setattr(keychain, 'Security', backend)
    monkeypatch.setattr(keychain, 'available', lambda: True)
    return backend


def credentials(scopes, token='fake-token'):
    return Credentials(token, refresh_token='fake-refresh', client_id='fake-client',
                       client_secret='fake-secret', token_uri='https://oauth2.googleapis.com/token',
                       scopes=scopes, granted_scopes=scopes)


CLIENT = {'installed': {'client_id': 'fake-client', 'client_secret': 'fake-secret'}}


def test_existing_token_does_not_migrate_during_regular_save(memory_keychain):
    paths = accounts.AccountPaths(TEST_ACCOUNT)
    auth._save_token(credentials(auth.SCOPES), paths.token)
    assert Path(paths.token).is_file()
    assert not keychain.has_reference(paths.token)
    assert memory_keychain.items == {}


def test_opt_in_keychain_preserves_source_until_explicit_removal(memory_keychain):
    paths = accounts.AccountPaths(TEST_ACCOUNT)
    original = credentials(auth.SCOPES).to_json()
    Path(paths.token).write_text(original)
    assert auth.migrate_token(paths.token) is True
    assert Path(paths.token).read_text() == original
    assert 'fake-token' not in Path(keychain.reference_path(paths.token)).read_text()
    assert auth.token_info(paths.token)['token'] == 'fake-token'
    # Only Keychain changes on refresh or reauth; retained plaintext stays byte-for-byte.
    auth._save_token(credentials(auth.SCOPES, 'new-token'), paths.token)
    assert auth.token_info(paths.token)['token'] == 'new-token'
    assert Path(paths.token).read_text() == original
    assert auth.migrate_token(paths.token, keep_legacy=False) is False
    assert accounts.list_accounts() == [TEST_ACCOUNT]
    assert not Path(paths.token).exists()
    auth.remove_token(paths.token)
    assert accounts.list_accounts() == []
    assert memory_keychain.items == {}


def test_removed_keychain_item_cannot_fall_back_to_retained_file(memory_keychain):
    paths = accounts.AccountPaths(TEST_ACCOUNT)
    Path(paths.token).write_text(credentials(auth.SCOPES).to_json())
    auth.migrate_token(paths.token)
    memory_keychain.items.clear()
    with pytest.raises(RefreshError):
        auth._load_credentials(paths.token)
    assert Path(paths.token).exists()
    auth._save_token(credentials(auth.SCOPES, 'reauth-token'), paths.token)
    assert auth.token_info(paths.token)['token'] == 'reauth-token'


def test_filter_grant_has_separate_scope_and_verified_email(memory_keychain, monkeypatch):
    paths = accounts.AccountPaths(TEST_ACCOUNT)
    Path(paths.client).write_text(json.dumps(CLIENT))
    original = Path(paths.token).read_text()
    flow = MagicMock(return_value=credentials(auth.FILTER_SCOPES))
    monkeypatch.setattr(auth, '_account_flow', flow)
    monkeypatch.setattr(auth, '_verified_identity', lambda _: 'different@example.com')
    with pytest.raises(auth.WrongAccount):
        accounts.authorize_filters(TEST_ACCOUNT)
    assert not accounts.filter_authorized(TEST_ACCOUNT)
    monkeypatch.setattr(auth, '_verified_identity', lambda _: TEST_ACCOUNT)
    assert accounts.authorize_filters(TEST_ACCOUNT) == TEST_ACCOUNT
    assert accounts.filter_authorized(TEST_ACCOUNT)
    assert auth.token_info(paths.filter_token)['scopes'] == auth.FILTER_SCOPES
    flow.assert_called_with(CLIENT, auth.FILTER_SCOPES, None, separate=True)
    assert Path(paths.token).read_text() == original


def test_readonly_flow_refuses_broader_google_scope(monkeypatch):
    paths = accounts.AccountPaths(TEST_ACCOUNT)
    Path(paths.client).write_text(json.dumps(CLIENT))
    monkeypatch.setattr(auth, '_account_flow', lambda *a, **k: credentials(auth.READONLY_SCOPES + auth.SCOPES))
    with pytest.raises(RefreshError, match='Unexpected Google OAuth permissions'):
        accounts.get_readonly_service(TEST_ACCOUNT)
    assert not auth.token_exists(paths.readonly_token)
    assert Path(paths.token).read_text() == '{}'


def test_readonly_uses_own_token_service(monkeypatch):
    paths = accounts.AccountPaths(TEST_ACCOUNT)
    Path(paths.readonly_token).write_text(credentials(auth.READONLY_SCOPES).to_json())
    get = MagicMock(return_value=MagicMock())
    monkeypatch.setattr(auth, 'get_separate_service', get)
    main = MagicMock(side_effect=AssertionError('modify service is forbidden'))
    monkeypatch.setattr(accounts, 'get_service', main)
    accounts.get_readonly_service(TEST_ACCOUNT)
    get.assert_called_once_with(paths.readonly_token, auth.READONLY_SCOPES)
    main.assert_not_called()


def test_scope_validation_reads_token_metadata_before_gmail_calls(monkeypatch):
    paths = accounts.AccountPaths(TEST_ACCOUNT)
    Path(paths.readonly_token).write_text(credentials(auth.SCOPES).to_json())
    build = MagicMock()
    monkeypatch.setattr(auth, 'build', build)
    with pytest.raises(RefreshError):
        auth.get_separate_service(paths.readonly_token, auth.READONLY_SCOPES)
    build.assert_not_called()


def test_one_click_pins_ip_and_tls_hostname(monkeypatch):
    pool = MagicMock()
    response = pool.urlopen.return_value
    response.status = 204
    construct = MagicMock(return_value=pool)
    monkeypatch.setattr(unsubscribe, 'HTTPSConnectionPool', construct)
    assert unsubscribe._post_one_click('https://example.com:444/u?q=abc', '93.184.215.14')
    args, kwargs = construct.call_args
    assert args == ('93.184.215.14',)
    assert kwargs['port'] == 444
    assert kwargs['server_hostname'] == kwargs['assert_hostname'] == 'example.com'
    assert kwargs['cert_reqs'] == 'CERT_REQUIRED'
    args, kwargs = pool.urlopen.call_args
    assert args == ('POST', '/u?q=abc')
    assert kwargs['headers']['Host'] == 'example.com:444'
    assert kwargs['redirect'] is False and kwargs['retries'] is False
    response.status = 302
    assert not unsubscribe._post_one_click('https://example.com/u', '93.184.215.14')


def test_backup_restore_round_trip_requires_reauthentication(memory_keychain, monkeypatch, tmp_path):
    source = accounts.AccountPaths(TEST_ACCOUNT)
    Path(source.token).write_text(credentials(auth.SCOPES).to_json())
    auth.migrate_token(source.token)
    Path(source.client).write_text(json.dumps(CLIENT))
    Path(source.csv).write_text('fake rows')
    Path(source.filter_token).write_text('private-filter-token')
    Path(source.readonly_token).write_text('private-readonly-token')
    downloads = tmp_path / 'downloads'
    monkeypatch.setattr(tools, 'downloads_dir', lambda: str(downloads))
    monkeypatch.setattr(tools, 'reveal', lambda _: None)
    monkeypatch.setattr(config, 'ENV_PATH', '')
    client = web.app.test_client()
    result = client.post('/api/data/backup', json={}).get_json()
    assert result['tokens_included'] is False
    target = Path(result['path'])
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with zipfile.ZipFile(target) as backup:
        assert sorted(backup.namelist()) == [f'accounts/{TEST_ACCOUNT}/credentials.json', f'accounts/{TEST_ACCOUNT}/senders.csv']
    monkeypatch.setattr(accounts, 'ACCOUNTS_DIR', str(tmp_path / 'restored'))
    restore = client.post('/api/data/restore', data={'backup': (io.BytesIO(target.read_bytes()), 'a.zip')})
    assert restore.get_json() == {'restored': 2, 'skipped': 0, 'reauth_required': True}
    restored = accounts.AccountPaths(TEST_ACCOUNT)
    assert Path(restored.csv).read_text() == 'fake rows'
    assert accounts.list_accounts() == []
    assert accounts.list_pending() == [TEST_ACCOUNT]
    assert not auth.token_exists(restored.token)
    # Never clobber files that have changed since backup.
    Path(restored.csv).write_text('new rows')
    result = client.post('/api/data/restore', data={'backup': (io.BytesIO(target.read_bytes()), 'a.zip')}).get_json()
    assert result['restored'] == 0 and result['skipped'] == 2
    assert Path(restored.csv).read_text() == 'new rows'


def test_restore_rejects_traversal_before_writing_anything(monkeypatch, tmp_path):
    monkeypatch.setattr(accounts, 'ACCOUNTS_DIR', str(tmp_path / 'restored'))
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as backup:
        backup.writestr(f'accounts/{TEST_ACCOUNT}/senders.csv', 'rows')
        backup.writestr('../unsafe', 'malicious')
    archive.seek(0)
    with pytest.raises(ValueError, match='Unsafe path'):
        tools._restore_backup(archive)
    assert not Path(accounts.AccountPaths(TEST_ACCOUNT).csv).exists()
