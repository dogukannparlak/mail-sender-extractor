"""Abonelikler: bülten gönderenleri, çıkış durumu ve tarama sonrası bildirimler.

Veri, taramanın mail önbelleğinden (paths.scan_cache) okunur; önbellek girdisi
[adres, ad, kategori, abonelik_var_mı, tarih_ms, list_unsubscribe_başlığı]. Eski girdilerde son iki alan yoktur.
"""
import threading
import time
import uuid
from collections import Counter

from .storage import read_json, write_json
from .unsubscribe import unsubscribe_links

NOTIFICATION_LIMIT = 200
LINK_SCHEMES = ('http://', 'https://', 'mailto:')  # javascript: gibi şemalar sayfada link olmasın
_lock = threading.Lock()


def _unpack(entry):
    key, name, category, has_unsubscribe = entry[:4]
    date = entry[4] if len(entry) > 4 else 0
    header = entry[5] if len(entry) > 5 else ''
    return key, name, category, has_unsubscribe, date, header


def _group_senders(cache, exits):
    # Çıkış sonrası List-Unsubscribe başlığı kaybolsa da yeni ileti bildirimi gerekir.
    exit_times_ms = {address: info['zaman'] * 1000 for address, info in exits.items()}
    senders = {}
    for msg_id, entry in cache.items():
        if not entry:
            continue
        key, name, category, has_unsubscribe, date, header = _unpack(entry)
        if key not in senders:
            senders[key] = {'adres': key, 'sayi': 0, 'son_mail': 0, 'son_id': '', 'abone': False,
                            'adlar': Counter(), 'kategori': '', 'baglanti_tarihi': -1, 'baglantilar': [],
                            'yeni_mail': 0, 'yeni_en_son_tarih': 0, 'yeni_en_son_idler': set()}
        info = senders[key]
        if key in exit_times_ms and date > exit_times_ms[key]:
            info['yeni_mail'] += 1
            if date > info['yeni_en_son_tarih']:
                info['yeni_en_son_tarih'] = date
                info['yeni_en_son_idler'].clear()
            if date == info['yeni_en_son_tarih']:
                info['yeni_en_son_idler'].add(msg_id)
        info['sayi'] += 1
        if name:
            info['adlar'][name] += 1
        if date >= info['son_mail']:
            info['son_mail'] = date
            info['son_id'] = msg_id  # "Gmail'de aç" bağlantısı için en yeni mail
            info['kategori'] = category
        if has_unsubscribe:
            info['abone'] = True
            if header and date >= info['baglanti_tarihi']:  # en yeni başlık en güncel linktir
                info['baglanti_tarihi'] = date
                info['baglantilar'] = [u for u in unsubscribe_links(header) if u.lower().startswith(LINK_SCHEMES)]
    for info in senders.values():
        names = info.pop('adlar')
        info['ad'] = names.most_common(1)[0][0] if names else ''
        del info['baglanti_tarihi']
    return senders


def rows(paths, cache, only_links=False, include_exited=False):
    """Abonelik başlığı görülen göndericiler, en çok mail atandan başlayarak.

    only_links=True: çıkış bağlantısı okunabilmiş olanlar (eski önbellek girdilerinde bağlantı yoktur).
    include_exited=True: mailleri silinip taramadan düşmüş olsa da çıkılmış göndericiler de listelenir (kayıtlı bilgiyle)."""
    state = read_json(paths.subscriptions, {}).get('cikilanlar', {})
    senders = _group_senders(cache, state)
    result = []
    for info in senders.values():
        if not info['abone'] and not (include_exited and info['adres'] in state):
            continue
        if only_links and not info['baglantilar']:
            continue
        info['cikis'] = state.get(info['adres'])
        del info['yeni_en_son_tarih'], info['yeni_en_son_idler']
        result.append(info)
    if include_exited:
        listed = {r['adres'] for r in result}
        for address, exit_info in state.items():
            if address in listed:
                continue
            saved = exit_info.get('bilgi', {})  # çıkış anında/taramada saklanan son bilgi; eski kayıtlarda yoktur
            result.append({'adres': address, 'ad': saved.get('ad', ''), 'kategori': saved.get('kategori', ''),
                           'sayi': 0, 'son_mail': saved.get('son_mail', 0), 'son_id': '', 'abone': True,
                           'baglantilar': saved.get('baglantilar', []), 'cikis': exit_info,
                           'yeni_mail': 0, 'silindi': True, 'silinen': saved.get('silinen', 0)})
    return sorted(result, key=lambda i: -i['sayi'])


def exit_times(paths):
    """Çıkıldı işaretlerinin zamanları (aylık özet için)."""
    return [e.get('zaman') for e in read_json(paths.subscriptions, {}).get('cikilanlar', {}).values()]


def exited_addresses(paths):
    """Çıkıldı olarak işaretli (otomatik ya da elle) gönderen adresleri."""
    return set(read_json(paths.subscriptions, {}).get('cikilanlar', {}))


def exit_links(paths):
    """Elle açılacak çıkış sayfası/mailto bağlantıları: {adres: {'status', 'url'}}."""
    return read_json(paths.subscriptions, {}).get('cikis_baglantilari', {})


def remember_exit_links(paths, links):
    """Satırda gösterilen çıkış bağlantısı sayfa yenilenince kaybolmasın diye saklanır."""
    if not links:
        return
    with _lock:
        state = read_json(paths.subscriptions, {})
        state.setdefault('cikis_baglantilari', {}).update(links)
        write_json(paths.subscriptions, state)


def _snapshot(info):
    return {'ad': info['ad'], 'kategori': info['kategori'], 'son_mail': info['son_mail'],
            'baglantilar': info['baglantilar']}


def gmail_url(account, message_id):
    """Mailin Gmail web arayüzündeki adresi; u/<adres> doğru Google hesabını seçer."""
    from urllib.parse import quote
    return f'https://mail.google.com/mail/u/{quote(account, safe="@.")}/#all/{quote(message_id, safe="")}'


def mark(paths, address, unsubscribed, how='manual'):
    """Göndericiyi "çıkıldı" olarak işaretler (ya da işareti kaldırır)."""
    with _lock:
        state = read_json(paths.subscriptions, {})
        exits = state.setdefault('cikilanlar', {})
        if unsubscribed:
            exits[address] = {'zaman': time.time(), 'yontem': how, 'uyarilan': 0}
            # Mailler sonradan silinirse gönderen taramadan düşer; sayfada görünmesi için bilgisi saklanır.
            current = next((r for r in rows(paths, read_json(paths.scan_cache, {})) if r['adres'] == address), None)
            if current:
                exits[address]['bilgi'] = _snapshot(current)
            state.get('cikis_baglantilari', {}).pop(address, None)  # çıkıldı: bağlantıya gerek kalmadı
        else:
            exits.pop(address, None)
        write_json(paths.subscriptions, state)


def backfill_from_history(paths):
    """Çıkılmış ama bilgisi saklanmamış göndericileri eldeki geçmişten doldurur (tek seferlik, tekrar çalışması zararsız).

    Kaynaklar: etkinlik günlüğü (silinen mail sayısı), son silmenin geri alma kaydı ve kayıtlı gönderen listesi (ad, kategori).
    """
    from . import activity  # döngüsel içe aktarmayı önlemek için burada
    with _lock:
        state = read_json(paths.subscriptions, {})
        exits = state.get('cikilanlar', {})
        if not exits:
            return 0
        deleted = Counter()
        for event in activity._read(paths):
            senders = event.get('gonderenler')
            if event.get('islem') == 'silme' and isinstance(senders, dict):
                deleted.update({k: v for k, v in senders.items() if isinstance(v, int)})
        known = {}
        for address, info in read_json(paths.undo, {}).get('gonderenler', {}).items():
            known[address] = info
        try:
            import csv
            with open(paths.csv, encoding='utf-8', newline='') as f:
                for row in csv.DictReader(f):
                    known.setdefault(row['Address'], {'ad': row.get('Name', ''), 'kategori': row.get('Category', '')})
        except (OSError, KeyError):
            pass
        changed = 0
        for address, exit_info in exits.items():
            saved = exit_info.setdefault('bilgi', {}) if (address in known or address in deleted) else exit_info.get('bilgi')
            if saved is None:
                continue
            before = dict(saved)
            if address in known:
                saved.setdefault('ad', known[address].get('ad', ''))
                saved.setdefault('kategori', known[address].get('kategori', ''))
            if address in deleted:
                saved.setdefault('silinen', deleted[address])
            if saved != before:
                changed += 1
        if changed:
            write_json(paths.subscriptions, state)
        return changed


def recover_from_gmail(paths, service):
    """Adı bilinmeyen çıkılmış göndericilerin ad/kategori/linkini Gmail'deki (Çöp ve Spam dahil) en yeni mailinden okur.

    Gönderen başına tek arama + tek metadata isteği; Çöp'teki mailler 30 gün saklanır, ondan eskisi bulunamaz.
    Döner: (bulunan, bulunamayan) gönderen sayısı. Bulunamayanlar tekrar aranmasın diye işaretlenir.
    """
    from .gmail import fetch_metadata, gmail_execute, message_headers, sender_key
    from .scanner import message_category
    state = read_json(paths.subscriptions, {})
    todo = [a for a, e in state.get('cikilanlar', {}).items() if not e.get('bilgi', {}).get('ad') and not e.get('bilgi', {}).get('arandi')]
    newest = {}
    for address in todo:
        resp = gmail_execute(service.users().messages().list(
            userId='me', q=f'from:"{address}" in:anywhere', maxResults=1, includeSpamTrash=True), 'list', service)
        if resp.get('messages'):
            newest[resp['messages'][0]['id']] = address
    found = {}
    for msg_id, msg in fetch_metadata(service, list(newest), ['From', 'List-Unsubscribe']):
        headers = message_headers(msg)
        if not msg or 'from' not in headers:
            continue
        address = newest[msg_id]
        key, name = sender_key(headers['from'])
        if key != address:  # arama başka bir göndericinin mailini getirmiş olabilir
            continue
        header = headers.get('list-unsubscribe', '')
        found[address] = {'ad': name, 'kategori': message_category(msg.get('labelIds'), bool(header)),
                          'son_mail': int(msg.get('internalDate') or 0),
                          'baglantilar': [u for u in unsubscribe_links(header) if u.lower().startswith(LINK_SCHEMES)]}
    with _lock:
        state = read_json(paths.subscriptions, {})  # arama sürerken değişmiş olabilir; taze okunur
        for address in todo:
            exit_info = state.get('cikilanlar', {}).get(address)
            if exit_info is None:
                continue
            saved = exit_info.setdefault('bilgi', {})
            if address in found:
                saved.update(found[address])
            else:
                saved['arandi'] = True
        write_json(paths.subscriptions, state)
    return len(found), len(todo) - len(found)


def _new_id():
    return uuid.uuid4().hex[:12]


def _add_notifications(paths, items):
    if not items:
        return
    notes = read_json(paths.notifications, [])
    notes.extend({**item, 'id': item.get('id') or _new_id()} for item in items)
    write_json(paths.notifications, notes[-NOTIFICATION_LIMIT:])


def _advance_alert(exit_info, info):
    latest = info['yeni_en_son_tarih'] if info else 0
    ids = info['yeni_en_son_idler'] if info else set()
    count = info['yeni_mail'] if info else 0
    previous = exit_info.get('uyarilan_son_tarih', 0)
    known = set(exit_info.get('uyarilan_idler', []))
    if latest < previous:
        return False
    # Eski sayaçlı kayıtları bir kez mevcut iletilerle eşleştir.
    if 'uyarilan_son_tarih' not in exit_info and exit_info.get('uyarilan', 0):
        alert = count > exit_info['uyarilan']
    else:
        alert = latest > previous or bool(ids - known)
    if latest == previous:
        ids = ids | known
    exit_info.update(uyarilan=count, uyarilan_son_tarih=latest, uyarilan_idler=sorted(ids))
    return alert


def after_scan(paths, cache):
    """Tarama bittikten sonra: yeni abonelikleri ve çıkılan göndericilerden gelen yeni mailleri bildirir.

    İlk taramada (daha önce görülen listesi yokken) yeni abonelik bildirimi üretilmez; hepsi "yeni" olurdu.
    """
    now = time.time()
    notes = []
    with _lock:
        state = read_json(paths.subscriptions, {})
        exits = state.get('cikilanlar', {})
        grouped = _group_senders(cache, exits)
        subscribed = {key: row for key, row in grouped.items() if row['abone']}
        seen = set(state['gorulen']) if 'gorulen' in state else None
        if seen is not None:
            for address, info in subscribed.items():
                if address not in seen and address not in exits:
                    notes.append({'zaman': now, 'tur': 'yeni_abonelik', 'gonderen': address, 'ad': info['ad'],
                                  'sayi': info['sayi'], 'okundu': False})
        for address, exit_info in exits.items():
            info = grouped.get(address)
            if address in subscribed:
                exit_info['bilgi'] = _snapshot(info)
            if _advance_alert(exit_info, info):
                notes.append({'zaman': now, 'tur': 'mail_geliyor', 'gonderen': address, 'ad': info['ad'],
                              'sayi': info['yeni_mail'], 'okundu': False})
        state['gorulen'] = sorted(set(seen or []) | set(subscribed))
        write_json(paths.subscriptions, state)
        _add_notifications(paths, notes)
    return notes


def all_notifications(paths, limit=200):
    with _lock:
        items = read_json(paths.notifications, [])
        if any(not n.get('id') for n in items):  # eski bildirimlere kimlik ver (seçip okundu yapabilmek için)
            items = [n if n.get('id') else {**n, 'id': _new_id()} for n in items]
            write_json(paths.notifications, items)
    items.sort(key=lambda n: n.get('zaman', 0), reverse=True)
    return items[:limit]


def unread_count(paths):
    return sum(1 for n in read_json(paths.notifications, []) if not n.get('okundu'))


def set_read(paths, ids, read=True):
    """Verilen kimliklerdeki bildirimleri okundu (read=True) ya da okunmadı yapar; ids None ise hepsini. Okunmamış sayısını döner."""
    wanted = None if ids is None else set(ids)
    with _lock:
        notes = read_json(paths.notifications, [])
        changed = [{**n, 'okundu': read} if (wanted is None or n.get('id') in wanted) else n for n in notes]
        if changed != notes:
            write_json(paths.notifications, changed)
        return sum(1 for n in changed if not n.get('okundu'))
