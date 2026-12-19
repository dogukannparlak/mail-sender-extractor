"""Taramada gözlemlenen gelişlerin dönemsel istatistikleri ve abonelik sıklığı."""
from collections import Counter
import os
import time

from flask import Blueprint, render_template, request

from . import activity
from .storage import read_json, write_json

bp = Blueprint('insights', __name__)
DAYS = (7, 30, 90)
WEEKS = 12
DAY_SECONDS = 86400


def _history_path(paths):
    return os.path.join(os.path.dirname(paths.scan_cache), 'insights_history.json')


def _observations(paths, cache, now):
    """Son 90 günde görülen her iletiyi Gmail id'sine göre tekilleştirir."""
    since = (now - max(DAYS) * DAY_SECONDS) * 1000
    until = now * 1000
    history = read_json(_history_path(paths), {})
    history = {mid: entry for mid, entry in history.items() if since <= entry[0] <= until}
    for mid, entry in cache.items():
        if entry and len(entry) > 4 and since <= entry[4] <= until:
            date_ms, address, name, subscribed = entry[4], entry[0], entry[1], entry[3]
            history[mid] = [date_ms, address, name, subscribed]
    return history


def observe(paths, cache, now=None):
    """Başarılı taramadan sonra, daha sonra çöpe taşınabilecek iletilerin gelişini de saklar."""
    now = time.time() if now is None else now
    write_json(_history_path(paths), _observations(paths, cache, now), compact=True)


def subscription_frequency(history, days=30, now=None):
    now = time.time() if now is None else now
    since = (now - days * DAY_SECONDS) * 1000
    until = now * 1000
    # Aynı abonelik adresinin List-Unsubscribe başlığı bulunmayan mailleri de sayılır.
    subscribers = {address for _, address, _, subscribed in history.values() if subscribed}
    counts = Counter()
    names = {}
    for date_ms, address, name, _ in history.values():
        if address in subscribers and since <= date_ms <= until:
            counts[address] += 1
            if name:
                names.setdefault(address, Counter())[name] += 1
    return [
        {'adres': address, 'ad': names[address].most_common(1)[0][0] if address in names else '',
         'mail_sayisi': count}
        for address, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


@bp.route('/insights')
def page():
    from .web import _page_paths

    paths = _page_paths()
    days = request.args.get('days', 30, type=int)
    if days not in DAYS:
        days = 30
    now = time.time()
    cache = read_json(paths.scan_cache, {}) if paths else {}
    history = _observations(paths, cache, now) if paths else {}
    arrivals = (entry[0] / 1000 for entry in history.values())
    weeks = activity.weekly_summary(paths, arrivals, limit=WEEKS, now=now) if paths else []
    observed = bool(paths and (os.path.exists(_history_path(paths))
                              or any(entry and len(entry) > 4 and entry[4] for entry in cache.values())))
    return render_template('insights.html', weeks=weeks, days=days, periods=DAYS,
                           ranked=subscription_frequency(history, days, now), observed=observed)
