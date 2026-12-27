from pathlib import Path

import pytest

from conftest import TEST_ACCOUNT, acct_paths
from mail_cleaner import accounts, state, subscriptions, web
from mail_cleaner.storage import read_json, write_json


@pytest.mark.parametrize('full', [False, True])
def test_cancel_during_first_page_preserves_saved_scan(fake_service_factory, full):
    paths = acct_paths()
    accounts.save_senders(paths, {'a@example.org': {'ad': 'A', 'mail_sayisi': 1}})
    write_json(paths.scan_ids, {'a@example.org': ['saved']})
    write_json(paths.scan_cache, {'saved': ['a@example.org', 'A', 'kisisel', False]})
    saved = {p: Path(p).read_bytes() for p in [paths.csv, paths.scan_ids, paths.scan_cache]}

    def page(request):
        n = int(request['pageToken'] or 1)
        if n == 1:
            assert state.request_cancel(TEST_ACCOUNT)
        result = {'messages': [{'id': str(n)}]}
        if n < 3:
            result['nextPageToken'] = str(n + 1)
        return result

    service = fake_service_factory(list_handler=page)
    state.start_scan(TEST_ACCOUNT, 1)
    web._scan(service, paths, full)
    assert len(service.messages_resource.list_calls) == 1
    assert state.snapshot(TEST_ACCOUNT)['cancelled']
    assert all(Path(p).read_bytes() == data for p, data in saved.items())


def test_subset_is_validated_before_start_or_cancel(monkeypatch):
    client = web.app.test_client()
    called = []
    monkeypatch.setattr(web, '_start_scan', lambda paths, full: (called.append((paths.account, full)), {}))
    state.start_scan(TEST_ACCOUNT, 1)
    for subset in [[], None, TEST_ACCOUNT, [{}], [TEST_ACCOUNT, 'missing@example.org']]:
        for url in ['/api/scan/all', '/api/scan/cancel/all']:
            assert client.post(url, json={'accounts': subset}).status_code == 400
    assert not called and not state.cancel_requested(TEST_ACCOUNT)
    body = {'accounts': [TEST_ACCOUNT, TEST_ACCOUNT], 'full': True}
    assert client.post('/api/scan/all', json=body).status_code == 202
    assert called == [(TEST_ACCOUNT, True)]


ADDRESS = 'list@example.org'


def entry(date, subscribed=True):
    return [ADDRESS, 'Example', 'bulten', subscribed, date, '']


@pytest.mark.parametrize('next_date', [2000, 3000])
def test_new_mail_after_removal_even_without_unsubscribe_header(next_date):
    paths = acct_paths()
    write_json(paths.subscriptions, {'cikilanlar': {ADDRESS: {'zaman': 1, 'uyarilan': 0}}})
    first = {'a': entry(2000)}
    second = {'b': entry(next_date, False)}
    for cache, expected in [(first, 1), ({}, 0), (second, 1), (second, 0), (first, 0)]:
        assert [note['tur'] for note in subscriptions.after_scan(paths, cache)] == ['mail_geliyor'] * expected
    assert subscriptions.rows(paths, second, include_exited=True)[0]['yeni_mail'] == 1
    assert len(subscriptions.all_notifications(paths)) == 2


def test_legacy_warning_count_migrates_only_once():
    paths = acct_paths()
    write_json(paths.subscriptions, {'cikilanlar': {ADDRESS: {'zaman': 1, 'uyarilan': 1}}})
    cache = {'old': entry(2000)}
    assert subscriptions.after_scan(paths, cache) == []
    info = read_json(paths.subscriptions)['cikilanlar'][ADDRESS]
    assert info['uyarilan_son_tarih'] == 2000 and info['uyarilan_idler'] == ['old']
    assert len(subscriptions.after_scan(paths, {'new': entry(2000)})) == 1


@pytest.mark.parametrize('exit_count', [0, 500])
def test_large_subscription_cache_single_pass(exit_count):
    class TrackedCache(dict):
        passes = 0

        def items(self):
            self.passes += 1
            return super().items()

        def values(self):
            self.passes += 1
            return super().values()

    paths = acct_paths()
    cache = TrackedCache({str(i): [f'{i % 500}@example.org', '', 'bulten', True, 2000 + i]
                          for i in range(50_000)})
    exits = {f'{i}@example.org': {'zaman': 1} for i in range(exit_count)}
    write_json(paths.subscriptions, {'cikilanlar': exits})
    rows = subscriptions.rows(paths, cache)
    assert cache.passes == 1
    assert len(rows) == 500 and sum(r['yeni_mail'] for r in rows) == exit_count * 100
    cache.passes = 0
    assert len(subscriptions.after_scan(paths, cache)) == exit_count
    assert cache.passes == 1
