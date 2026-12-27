from copy import deepcopy

import pytest

from conftest import TEST_ACCOUNT, acct_paths
from mail_cleaner import accounts, mailbox, scanner, web
from mail_cleaner.demo import DemoMailbox
from mail_cleaner.storage import read_json, write_json

ADDRESS = 'sender@example.org'


@pytest.fixture
def inbox(monkeypatch):
    box = DemoMailbox([('Sender', ADDRESS, 64, 'CATEGORY_PROMOTIONS', False, False)])
    for n, message in enumerate(box.store.values()):
        message['labels'] = {'INBOX', 'UNREAD'} if n < 58 else set()
    monkeypatch.setattr(accounts, 'get_service', lambda account: box)
    return web.app.test_client(), box, dict(account=TEST_ACCOUNT, senders=[ADDRESS], scope='inbox')


@pytest.mark.parametrize('action', ['delete', 'archive', 'read', 'label'])
def test_confirmation_excludes_late_mail(inbox, action):
    client, box, body = inbox
    body['action'] = action
    if action == 'label':
        body['label_id'] = client.post('/api/labels', json=dict(account=TEST_ACCOUNT, name='Work')).json['label']['id']
    count = client.post('/api/count', json=body).json
    assert count['total'] == 58
    body['confirm_token'] = count['confirm_token']
    box.store['late'] = deepcopy(next(iter(box.store.values())))
    endpoint = '/api/delete' if action == 'delete' else '/api/action'
    result = client.post(endpoint, json=body).json
    assert result['total_deleted' if action == 'delete' else 'total_changed'] == 58
    assert box.store['late']['labels'] == {'INBOX', 'UNREAD'}
    assert sum(m['labels'] == {'INBOX', 'UNREAD'} for m in box.store.values()) == 1
    assert client.post(endpoint, json=body).status_code == 400


def test_confirmation_checks_scope_action_account_expiry_and_protection(inbox, monkeypatch):
    client, box, body = inbox
    token = client.post('/api/count', json=body).json['confirm_token']
    body['confirm_token'] = token
    assert client.post('/api/delete', json={**body, 'scope': 'all'}).status_code == 400
    assert client.post('/api/action', json={**body, 'action': 'read'}).status_code == 400
    with pytest.raises(ValueError):
        mailbox.delete_senders(accounts.AccountPaths('other@example.org'), [ADDRESS], [ADDRESS], 'inbox',
                               confirm_token=token)
    client.post('/api/protected', json=dict(account=TEST_ACCOUNT, value=ADDRESS))
    assert client.post('/api/delete', json=body).status_code == 400
    client.post('/api/protected', json=dict(account=TEST_ACCOUNT, value=ADDRESS, protected=False))
    monkeypatch.setattr(mailbox, 'CONFIRM_SECONDS', 0)
    assert client.post('/api/delete', json=body).status_code == 400
    assert not any('TRASH' in m['labels'] for m in box.store.values())


def test_partial_delete_zero_and_undo(inbox):
    client, box, body = inbox
    paths = acct_paths()
    cache, index = {}, {}
    rows = scanner.extract_senders(box, cache=cache, id_index=index, attachments=True)
    accounts.save_senders(paths, rows)
    write_json(paths.scan_cache, cache)
    write_json(paths.scan_ids, index)
    for deleted in [58, 0]:
        body['confirm_token'] = client.post('/api/count', json=body).json['confirm_token']
        assert client.post('/api/delete', json=body).json['total_deleted'] == deleted
        assert accounts.load_saved_senders(paths)[ADDRESS]['mail_sayisi'] == 6
        assert len(read_json(paths.scan_cache, {})) == len(mailbox.load_scan_ids(paths)[ADDRESS]) == 6
    assert client.post('/api/undo', json=dict(account=TEST_ACCOUNT)).json['restored'] == 58
    assert accounts.load_saved_senders(paths) == rows
    assert read_json(paths.scan_cache, {}) == cache
    assert set(mailbox.load_scan_ids(paths)[ADDRESS]) == set(index[ADDRESS])
