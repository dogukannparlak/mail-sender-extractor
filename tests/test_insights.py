from datetime import datetime, timedelta
import os

import pytest

from mail_cleaner import accounts, activity, insights
from mail_cleaner.scanner import ScanCheckpoint, extract_senders, load_csv, save_to_csv
from mail_cleaner.storage import read_json, write_json


def _message(address, date_ms, size=None, labels=None):
    message = {
        'payload': {'headers': [{'name': 'From', 'value': address}]},
        'internalDate': str(date_ms), 'labelIds': labels or [],
    }
    if size is not None:
        message['sizeEstimate'] = size
    return message


def test_size_coverage_and_old_unread_are_preserved_in_csv(fake_service_factory, tmp_path):
    now_ms = int(datetime.now().timestamp() * 1000)
    old_ms = now_ms - 91 * 86400 * 1000
    messages = {
        'large': _message('a@example.com', old_ms, 10_000_000, ['UNREAD']),
        'unknown': _message('a@example.com', now_ms, labels=['UNREAD']),
        'small': _message('a@example.com', old_ms, 123),
        'no-size': _message('b@example.com', old_ms),
    }
    service = fake_service_factory(list_pages=[{'messages': [{'id': mid} for mid in messages]}],
                                   get_responses=messages)
    rows = extract_senders(service)
    assert rows['a@example.com']['boyut_bayt'] == 10_000_123
    assert rows['a@example.com']['boyutu_bilinen'] == 2
    assert rows['a@example.com']['buyuk_mail'] == 1
    assert rows['a@example.com']['eski_okunmamis'] == 1
    assert rows['a@example.com']['okunma_bilinen'] == 3
    assert 'boyut_bayt' not in rows['b@example.com']
    filename = str(tmp_path / 'senders.csv')
    save_to_csv(rows, filename)
    assert load_csv(filename) == rows


def test_legacy_cache_size_waits_for_full_scan_and_unread_can_change(fake_service_factory):
    old_ms = int((datetime.now() - timedelta(days=91)).timestamp() * 1000)
    address = 'a@example.com'
    cache = {'m1': [address, '', 'kisisel', False, old_ms, '']}
    old = _message(address, old_ms, 123, ['UNREAD'])
    first = fake_service_factory(list_handler=lambda p: {'messages': [{'id': 'm1'}] if p.get('labelIds', ['UNREAD']) == ['UNREAD'] else []}, get_responses={'m1': old})
    rows = extract_senders(first, cache=cache)
    assert rows[address]['eski_okunmamis'] == 1
    assert 'boyut_bayt' not in rows[address]
    assert not first.messages_resource.get_calls
    cache.clear()
    assert extract_senders(first, cache=cache)[address]['boyut_bayt'] == 123

    def list_handler(params):
        return {'messages': [] if params.get('labelIds') else [{'id': 'm1'}]}

    second = fake_service_factory(list_handler=list_handler)
    rows = extract_senders(second, cache=cache)
    assert second.messages_resource.get_calls == []
    assert rows[address]['eski_okunmamis'] == 0
    assert rows[address]['boyut_bayt'] == 123


def test_full_and_quick_checkpoints_are_independent(tmp_path):
    filename = str(tmp_path / 'cache.json')
    write_json(filename, {'saved': ['data']})
    full = ScanCheckpoint(filename, full=True)
    assert full.cache == {}
    full.cache['m1'] = ['full data']
    full.save()
    assert read_json(filename) == {'saved': ['data']}
    assert ScanCheckpoint(filename, full=True).cache == {'m1': ['full data']}

    quick = ScanCheckpoint(filename)
    assert quick.cache == {'saved': ['data']}
    quick.cache['m2'] = ['quick data']
    quick.save()
    assert ScanCheckpoint(filename).cache == {'saved': ['data'], 'm2': ['quick data']}
    full.finish()
    assert ScanCheckpoint(filename, full=True).cache == {}


def test_arrivals_are_counted_by_mail_date_and_survive_later_removal(monkeypatch):
    paths = accounts.AccountPaths(accounts.get_active())
    now = datetime.now().timestamp()
    old = (now - 10 * 86400) * 1000
    today = now * 1000
    cache = {
        'old': ['newsletter@example.com', 'Newsletter', 'bulten', True, old, ''],
        'new': ['newsletter@example.com', 'Newsletter', 'bulten', False, today, ''],
        'new2': ['another@example.com', '', 'kisisel', False, today, ''],
    }
    insights.observe(paths, cache, now=now)
    insights.observe(paths, {'new': cache['new'], 'new2': cache['new2']}, now=now)
    history = insights._observations(paths, {}, now)
    assert set(history) == set(cache)
    ranking = insights.subscription_frequency(history, days=30, now=now)
    assert ranking[0]['mail_sayisi'] == 2
    assert insights.subscription_frequency(history, days=7, now=now)[0]['mail_sayisi'] == 1
    monkeypatch.setattr(activity.time, 'time', lambda: now)
    activity.record(paths, 'silme', toplam=5)
    activity.record(paths, 'arsiv', toplam=3)
    activity.record(paths, 'arsiv', toplam=99, hata='failed')
    activity.record(paths, 'geri_alma', geri_alinan=2)
    activity.record(paths, 'geri_alma', action='archive', geri_alinan=1)
    weeks = activity.weekly_summary(paths, (entry[0] / 1000 for entry in history.values()), now=now)
    assert weeks[0]['gelen'] == 2
    assert sum(row['gelen'] for row in weeks[1:]) == 1
    assert weeks[0]['temizlenen'] == 5
    assert weeks[0]['arsivlenen'] == 3
    assert weeks[0]['geri_alinan'] == 2
    assert weeks[0]['arsiv_geri_alinan'] == 1
    assert activity.monthly_summary(paths)[0]['geri_alinan'] == 2


def test_insights_page_shows_the_period_and_language():
    from mail_cleaner import web

    paths = accounts.AccountPaths(accounts.get_active())
    now_ms = int(datetime.now().timestamp() * 1000)
    write_json(paths.scan_cache, {'m1': ['newsletter@example.com', 'Newsletter', 'bulten', True, now_ms, '']})
    client = web.app.test_client()
    tr = client.get('/insights?days=7&lang=tr')
    assert tr.status_code == 200
    assert 'Haftalık istatistikler' in tr.get_data(as_text=True)
    assert 'newsletter@example.com' in tr.get_data(as_text=True)
    en = client.get('/insights?days=30&lang=en')
    assert en.status_code == 200
    assert 'Weekly statistics' in en.get_data(as_text=True)


@pytest.mark.parametrize('cancelled', [True, False])
def test_interrupted_full_scan_resumes_without_replacing_previous_cache(monkeypatch, cancelled):
    from mail_cleaner import state, web

    paths = accounts.AccountPaths(accounts.get_active())
    previous = {'saved': ['saved@example.com', '', 'kisisel', False]}
    partial = {'progress': ['progress@example.com', '', 'kisisel', False, 0, '', 123, False]}
    write_json(paths.scan_cache, previous)

    def interrupt(service, progress, id_index, cache, **kwargs):
        assert cache == {}
        cache.update(partial)
        if cancelled:
            state.request_cancel(paths.account)
            progress(1, 2)
        raise RuntimeError('unexpected interruption')

    monkeypatch.setattr(web, 'extract_senders', interrupt)
    state.start_scan(paths.account, 1)
    web._scan(None, paths, full=True)
    assert state.snapshot(paths.account)['cancelled'] is cancelled
    assert read_json(paths.scan_cache) == previous
    assert ScanCheckpoint(paths.scan_cache, full=True).cache == partial

    def resume(service, progress, id_index, cache, **kwargs):
        assert cache == partial
        progress(1, 1)
        return {}

    monkeypatch.setattr(web, 'extract_senders', resume)
    state.start_scan(paths.account, 2)
    web._scan(None, paths, full=True)
    assert state.snapshot(paths.account)['error'] is None
    assert read_json(paths.scan_cache) == partial
    assert not os.path.exists(ScanCheckpoint(paths.scan_cache, full=True).path)
