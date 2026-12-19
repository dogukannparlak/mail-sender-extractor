"""Hesap başına tarama ve taşıma durumu.

Tarama binlerce mailde dakikalar sürer; arka planda çalışır, arayüz durumu sorar.
Tarama ile taşıma/geri alma aynı hesapta aynı anda çalışmaz (tarama sonucu silineni geri yazardı).
"""
import threading
import time
from contextlib import contextmanager
from .i18n import t

lock = threading.Lock()
scans = {}
mutations = {}


class Busy(Exception):
    pass


def scan_state(account):
    """Kilit altında çağrılmalı."""
    return scans.setdefault(account, {'running': False, 'processed': 0, 'total': 0, 'error': None,
                                      'started_at': None, 'finished_at': None,
                                      'cancel': False, 'cancelled': False})


def snapshot(account):
    with lock:
        return dict(scan_state(account))


def update_scan(account, **changes):
    with lock:
        scan_state(account).update(changes)


def start_scan(account, now):
    """Taramayı başlatır; olmuyorsa (zaten sürüyor / taşıma var) hata metni ve durumu döner."""
    with lock:
        state = scan_state(account)
        if state['running']:
            return t('err.scan_running'), dict(state)
        if mutations.get(account):
            return t('err.mutation_running_start'), dict(state)
        state.update(running=True, processed=0, total=0, error=None, started_at=now, finished_at=None,
                     cancel=False, cancelled=False)
        return None, dict(state)


def request_cancel(account):
    """Süren taramayı iptal ister (tarama bir sonraki ilerleme adımında durur). Çalışan tarama yoksa False."""
    with lock:
        state = scan_state(account)
        if not state['running']:
            return False
        state['cancel'] = True
        return True


def cancel_requested(account):
    with lock:
        return scan_state(account)['cancel']


def reserve_mutation(account):
    with lock:
        if scan_state(account)['running']:
            raise Busy(t('err.scan_blocks_mutation'))
        if mutations.get(account):  # iki sekme ya da çift tıklama: ikinci işlem birincinin geri alma kaydını ezerdi
            raise Busy(t('err.mutation_running'))
        mutations[account] = 1


@contextmanager
def mutation(account):
    reserve_mutation(account)
    try:
        yield
    finally:
        with lock:
            mutations[account] = 0


jobs = {}


def job_snapshot(account):
    with lock:
        return dict(jobs.get(account, {'running': False}))


def update_job(account, **changes):
    with lock:
        jobs[account].update(changes)
        if changes.get('running') is False:
            mutations[account] = 0


checks = {}


def record_check(account, started=None, **values):
    with lock:
        if started and checks.get(account, {}).get('checked_at', 0) > started:
            return
        now = time.time()
        success = checks.get(account, {}).get('last_success')
        if 'unread' in values and not values.get('error'):
            success = now
        checks[account] = {'account': account, 'error': None, 'last_success': success,
                           'checked_at': now, **values}


def forget_check(account):
    with lock:
        checks.pop(account, None)


def check_snapshot(account):
    with lock:
        return dict(checks.get(account, {'account': account, 'unknown': True}))
