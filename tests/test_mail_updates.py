import threading
import time
from pathlib import Path

from google.auth.exceptions import RefreshError

from mail_cleaner import accounts, mailbox, menubar, scanner, state, web
from mail_cleaner.demo import DemoMailbox


def test_cached_labels_and_attachments_use_only_ids(fake_service_factory, tmp_path):
    cache = {str(i): [f'{i}@example.org', '', 'spam', i in (3, 4), 0, ''] for i in range(6)}
    labels = {'CATEGORY_PROMOTIONS': '01', 'CATEGORY_SOCIAL': '2', 'CATEGORY_FORUMS': '3',
              'CATEGORY_UPDATES': '14', 'SPAM': '0', 'UNREAD': '12'}

    def listing(kwargs):
        ids = '012345'
        if 'labelIds' in kwargs:
            ids = labels[kwargs['labelIds'][0]]
        if 'has:attachment' in kwargs['q']:
            if not kwargs['pageToken']:
                return {'messages': [{'id': '1'}], 'nextPageToken': 'next'}
            ids = '13'
        return {'messages': [{'id': i} for i in ids]}

    service = fake_service_factory(list_handler=listing)
    results = scanner.extract_senders(service, cache=cache, attachments=True)
    assert not service.messages_resource.get_calls
    assert [entry[2] for entry in cache.values()] == [
        'spam', 'promosyon', 'bildirim', 'bildirim', 'bulten', 'kisisel']
    assert [info['ekli'] for info in results.values()] == [0, 1, 0, 1, 0, 0]
    path = str(tmp_path / 'senders.csv')
    scanner.save_to_csv(results, path)
    assert scanner.load_csv(path) == results


def test_summary_excludes_expired_and_signed_out(monkeypatch):
    valid = accounts.list_accounts()[0]
    assert not Path(accounts.AccountPaths(valid).scan_cache).exists()
    expired = 'expired@example.org'
    for name in [expired, 'out@example.org']:
        Path(accounts.AccountPaths(name).root).mkdir()
    Path(accounts.AccountPaths(expired).token).write_text('{}')

    def service(name):
        if name == expired:
            raise RefreshError('expired')
        box = DemoMailbox()
        box.store = {i: {'labels': labels} for i, labels in enumerate([
            {'INBOX', 'UNREAD'}, {'INBOX'}, {'UNREAD'}, {'UNREAD', 'SPAM'}, {'UNREAD', 'TRASH'}])}
        return box

    monkeypatch.setattr(accounts, 'get_service', service)
    client = web.app.test_client()
    assert client.post('/api/scan/check', json={}).status_code == 200
    summary = client.get('/api/mail-summary').json['accounts']
    assert menubar.unread_total(summary) == 1
    assert {menubar.account_line(row, 'tr') for row in summary} == {
        '1 okunmamış mail', 'Yeniden giriş gerekli', 'Çıkış yapıldı'}


def test_combined_is_read_only_and_groups_by_address(demo_mode):
    for name, count in zip(accounts.list_accounts(), (4, 7)):
        accounts.save_senders(accounts.AccountPaths(name), {'same@example.org': {'ad': '', 'mail_sayisi': count}})
    page = web.app.test_client().get('/combined')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert html.count('same@example.org') == 1
    assert '<strong>11</strong>' in html and '<td>4</td><td>7</td>' in html
    assert 'id="deleteBtn"' not in html and 'id="undoBtn"' not in html


def test_background_job_reserves_account_and_releases_on_failure(monkeypatch):
    entered, resume = threading.Event(), threading.Event()

    def delayed(paths, progress):
        progress(3, 10)
        entered.set()
        resume.wait(5)
        raise ValueError('test failure')

    monkeypatch.setattr(mailbox, 'undo_last', delayed)
    client = web.app.test_client()
    job = client.post('/api/undo', json={'background': True})
    assert job.status_code == 202
    try:
        assert entered.wait(2)
        status = client.get('/api/mutation/status').json
        assert status['id'] == job.json['id'] and status['processed'] == 3 and status['total'] == 10
        assert client.post('/api/undo', json={'background': True}).status_code == 409
        assert client.post('/api/scan', json={}).status_code == 409
    finally:
        resume.set()
    for _ in range(100):
        status = client.get('/api/mutation/status').json
        if not status['running']:
            break
        time.sleep(.01)
    assert status['error'] == 'test failure'
    with state.mutation(accounts.list_accounts()[0]):
        pass


def test_unread_is_independent_of_scans_and_tracks_read_status(demo_mode):
    client = web.app.test_client()
    name, mailbox = next(iter(demo_mode.items()))
    message = next(m for m in mailbox.store.values() if {'INBOX', 'UNREAD'} <= m['labels'])
    assert client.post('/api/scan/check', json={}).status_code == 200
    before = client.get('/api/mail-summary').json['unread']
    assert before > 0
    web._run_scan(mailbox, accounts.AccountPaths(name))
    assert not state.snapshot(name)['error']
    assert client.get('/api/mail-summary').json['unread'] == before
    message['labels'].remove('UNREAD')
    client.post('/api/scan/check', json={})
    assert client.get('/api/mail-summary').json['unread'] == before - 1
