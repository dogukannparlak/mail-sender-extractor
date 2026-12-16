"""Yapılan işlemlerin basit günlüğü: hesap klasöründe satır başına bir JSON (activity_log.jsonl).

Günlük yazılamazsa asıl işlem bozulmasın diye hatalar yutulur. Her hesabın günlüğü ayrıdır.
"""
import json
import threading
import time

_lock = threading.Lock()


def record(paths, action, **details):
    line = json.dumps({'zaman': time.time(), 'hesap': paths.account, 'islem': action, **details},
                      ensure_ascii=False)
    try:
        with _lock, open(paths.log, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass


def _read(paths):
    try:
        with open(paths.log, encoding='utf-8') as f:
            lines = f.readlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except ValueError:  # yarım yazılmış satır
            continue
    return events


def recent(paths, limit=500):
    """Bu hesabın son olayları, en yenisi önce."""
    events = _read(paths)
    events.sort(key=lambda e: e.get('zaman', 0), reverse=True)
    return events[:limit]


def _month(timestamp):
    """Yerel saate göre (yıl, ay)."""
    local = time.localtime(timestamp)
    return local.tm_year, local.tm_mon


def monthly_summary(paths, exit_times=(), limit=12):
    """Ay ay özet, en yeni ay önce: Çöp'e taşınan, geri alınan, net temizlenen mail ve çıkılan abonelik sayısı.

    Taşıma ve geri alma günlükten; çıkışlar (elle işaretlenenler dahil) abonelik kaydındaki zamanlardan (exit_times) sayılır.
    Bu ay her zaman listededir (hiç işlem yoksa sıfırlarla).
    """
    months = {}

    def bucket(timestamp):
        return months.setdefault(_month(timestamp), {'tasinan': 0, 'geri_alinan': 0, 'cikis': 0})

    for event in _read(paths):
        when = event.get('zaman')
        if not isinstance(when, (int, float)) or event.get('hata'):
            continue
        if event.get('islem') == 'silme' and isinstance(event.get('toplam'), int):
            bucket(when)['tasinan'] += event['toplam']
        elif event.get('islem') == 'geri_alma' and isinstance(event.get('geri_alinan'), int):
            bucket(when)['geri_alinan'] += event['geri_alinan']
    for when in exit_times:
        if isinstance(when, (int, float)):
            bucket(when)['cikis'] += 1
    bucket(time.time())
    result = []
    for (year, month), counts in sorted(months.items(), reverse=True)[:limit]:
        net = max(0, counts['tasinan'] - counts['geri_alinan'])
        result.append({'yil': year, 'ay': month, 'temizlenen': net, **counts})
    return result
