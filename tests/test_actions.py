from copy import deepcopy
from pathlib import Path
from time import perf_counter

from mail_cleaner import accounts, activity, mailbox, web
from mail_cleaner.demo import DemoMailbox
from mail_cleaner.storage import write_json

from conftest import TEST_ACCOUNT, acct_paths


ADDRESS = 'sender@example.org'


def make_box(monkeypatch):
    box = DemoMailbox([('Sender', ADDRESS, 3, 'CATEGORY_PROMOTIONS', False, False)])
    ids = sorted(box.store)
    box.store[ids[0]]['labels'] = {'INBOX', 'UNREAD'}
    box.store[ids[1]]['labels'] = {'UNREAD', 'SPAM'}
    box.store[ids[2]]['labels'] = {'STARRED'}
    monkeypatch.setattr(accounts, 'get_service', lambda account: box)
    monkeypatch.setattr(accounts, 'get_filter_service', lambda account: box)
    monkeypatch.setattr(accounts, 'filter_authorized', lambda account: True)
    return box, ids


def request_body(action, **extra):
    return {'account': TEST_ACCOUNT, 'scope': 'all', 'senders': [ADDRESS], 'action': action, **extra}


def test_archive_read_label_undo_history_and_later_edits(monkeypatch):
    box, ids = make_box(monkeypatch)
    client = web.app.test_client()
    label = client.post('/api/labels', json={'account': TEST_ACCOUNT, 'name': 'Work'}).json['label']
    label_id = label['id']
    assert client.get(f'/api/labels?account={TEST_ACCOUNT}').json['labels'] == [label]

    for action, expected, extra in [('archive', 1, {}), ('read', 2, {}), ('label', 3, {'label_id': label_id})]:
        body = request_body(action, **extra)
        assert client.post('/api/count', json=body).json['total'] == expected
        assert client.post('/api/action', json=body).json['total_changed'] == expected
        assert client.post('/api/count', json=body).json['total'] == 0

    history = client.get(f'/api/undo/history?account={TEST_ACCOUNT}').json['actions']
    assert [item['action'] for item in history] == ['label', 'read', 'archive']
    box.store[ids[0]]['labels'].add('IMPORTANT')
    box.store[ids[1]]['labels'].discard(label_id)  # Kullanıcı etiket değişikliğini zaten geri aldı.
    result = client.post('/api/undo', json={'account': TEST_ACCOUNT}).json
    assert (result['restored'], result['unchanged'], result['action']) == (2, 1, 'label')
    assert client.post('/api/undo', json={'account': TEST_ACCOUNT}).json['restored'] == 2

    box.store[ids[0]]['labels'].update({'SPAM'})  # Kullanıcının sonradan spam'e taşıması korunmalı.
    restored = client.post('/api/undo', json={'account': TEST_ACCOUNT}).json
    assert restored['unchanged'] == 1 and restored['restored'] == 0
    assert box.store[ids[0]]['labels'] == {'UNREAD', 'IMPORTANT', 'SPAM'}
    assert client.get(f'/api/undo/history?account={TEST_ACCOUNT}').json['actions'] == []
    assert [entry['islem'] for entry in activity.recent(acct_paths())][:3] == ['geri_alma'] * 3


def test_history_is_limited_to_five_and_account_scoped(monkeypatch):
    box, ids = make_box(monkeypatch)
    client = web.app.test_client()
    for _ in range(6):
        box.store[ids[0]]['labels'].add('UNREAD')
        assert client.post('/api/action', json=request_body('read')).status_code == 200
    assert len(mailbox.undo_history(acct_paths())) == 5
    other = accounts.AccountPaths('other@example.org')
    Path(other.root).mkdir()
    assert mailbox.undo_history(other) == []


def test_delete_in_history_with_legacy_record_and_manual_restore(monkeypatch):
    box, ids = make_box(monkeypatch)
    client = web.app.test_client()
    legacy = dict(zaman=1, ids=['legacy'], inbox=['legacy'], unread=[], spam=[], gonderenler={}, scope='all')
    write_json(acct_paths().undo, legacy)
    assert client.post('/api/action', json=request_body('read')).status_code == 200
    assert client.post('/api/delete', json=request_body('delete')).status_code == 200
    box.store[ids[0]]['labels'] = {'IMPORTANT'}  # Kullanıcı Gmail'de elle geri aldı.
    result = client.post('/api/undo', json={'account': TEST_ACCOUNT}).json
    assert result['unchanged'] == 1 and result['restored'] == 2
    assert box.store[ids[0]]['labels'] == {'IMPORTANT'}
    assert client.post('/api/undo', json={'account': TEST_ACCOUNT}).status_code == 200
    assert mailbox.load_undo(acct_paths()) == legacy


def test_retry_undo_after_label_restoration_failure(monkeypatch):
    box, ids = make_box(monkeypatch)
    client = web.app.test_client()
    client.post('/api/delete', json=request_body('delete'))
    original = box.batchModify

    def fail_unread(userId, body):
        if body.get('addLabelIds') == ['UNREAD']:
            raise ValueError('simulated failure')
        return original(userId, body)

    monkeypatch.setattr(box, 'batchModify', fail_unread)
    assert client.post('/api/undo', json={'account': TEST_ACCOUNT}).status_code == 400
    assert box.store[ids[0]]['labels'] == {'INBOX'}
    # Önceki denemede tamamlanan gelen kutusu etiketini Gmail'de kullanıcı kaldırdı.
    box.store[ids[0]]['labels'].discard('INBOX')
    monkeypatch.setattr(box, 'batchModify', original)
    result = client.post('/api/undo', json={'account': TEST_ACCOUNT}).json
    assert result['restored'] == 3
    assert box.store[ids[0]]['labels'] == {'UNREAD'}
    assert box.store[ids[1]]['labels'] == {'UNREAD', 'SPAM'}
    assert box.store[ids[2]]['labels'] == {'STARRED'}


def test_cleaning_preview_protected_addresses_and_no_mutation(monkeypatch):
    box, ids = make_box(monkeypatch)
    client = web.app.test_client()
    body = request_body('delete')
    client.post('/api/protected', json={'account': TEST_ACCOUNT, 'value': ADDRESS})
    preview = client.post('/api/count', json=body).json
    assert preview['total'] == 0 and preview['protected'] == [ADDRESS]
    assert client.post('/api/delete', json=body).status_code == 400
    assert client.post('/api/action', json=request_body('archive')).status_code == 400
    assert box.store[ids[0]]['labels'] == {'INBOX', 'UNREAD'}


def test_managed_filters_and_protected_exclusions(monkeypatch):
    box, _ = make_box(monkeypatch)
    client = web.app.test_client()
    client.post('/api/protected', json={'account': TEST_ACCOUNT, 'value': '@bank.example'})
    body = {'account': TEST_ACCOUNT, 'sender': ADDRESS, 'action': 'trash'}
    assert client.post('/api/filters', json=body).status_code == 400
    body['confirm_trash'] = True
    created = client.post('/api/filters', json=body)
    assert created.status_code == 200
    filter_id = created.json['filter']['id']
    assert box.mail_filters[filter_id]['criteria']['negatedQuery'] == 'from:"bank.example"'
    assert box.mail_filters[filter_id]['action'] == {'addLabelIds': ['TRASH']}
    assert client.post('/api/filters', json=body).json['filter']['id'] == filter_id
    box.mail_filters['external'] = {'id': 'external'}
    assert len(client.get(f'/api/filters?account={TEST_ACCOUNT}').json['filters']) == 1
    assert client.post('/api/filters/remove', json={'account': TEST_ACCOUNT, 'id': 'external'}).status_code == 400
    assert client.post('/api/filters', json={**body, 'sender': 'sales@mail.bank.example'}).status_code == 400
    assert client.post('/api/protected', json={'account': TEST_ACCOUNT, 'value': ADDRESS}).status_code == 400
    assert client.post('/api/filters/remove', json={'account': TEST_ACCOUNT, 'id': filter_id}).status_code == 200
    assert list(box.mail_filters) == ['external']
    assert client.post('/api/protected', json={'account': TEST_ACCOUNT, 'value': ADDRESS}).status_code == 200


def test_batch_undo_experiment_in_demo_only(monkeypatch):
    """Yalnız sahte kutuda iki yöntemin sonuçlarını karşılaştırır.

    S12c: batchModify'nin eksik iletileri sessizce atlaması demo çıktısında dahi
    tekil untrash'ın kayıp sayımıyla eşdeğer değildir; üretimde untrash korunur.
    """
    box, ids = make_box(monkeypatch)
    paths = acct_paths()
    original = {msg_id: set(message['labels']) for msg_id, message in box.store.items()}
    mailbox.delete_senders(paths, [ADDRESS], [ADDRESS], 'all')
    del box.store[ids[2]]
    experiment = DemoMailbox([])
    experiment.store = deepcopy(box.store)
    undo = mailbox.load_undo(paths)
    start = perf_counter()
    official = mailbox.undo_last(paths)
    original_elapsed = perf_counter() - start
    start = perf_counter()
    mailbox.batch_modify(experiment, undo['ids'], remove=['TRASH'])
    mailbox.batch_modify(experiment, undo['inbox'], add=['INBOX'])
    mailbox.batch_modify(experiment, undo['unread'], add=['UNREAD'])
    mailbox.batch_modify(experiment, undo['spam'], add=['SPAM'])
    batch_elapsed = perf_counter() - start
    for msg_id in ids[:2]:
        assert box.store[msg_id]['labels'] == experiment.store[msg_id]['labels'] == original[msg_id]
    assert official['missing'] == 1 and official['restored'] == 2
    assert len(undo['ids']) == 3  # batchModify boş yanıtında eksik id sayısı yoktur.
    print(f'Demo S12c: untrash={original_elapsed:.6f}s, batchModify={batch_elapsed:.6f}s')
