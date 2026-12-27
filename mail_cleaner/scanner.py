"""Gelen kutusu, spam ve arşiv taraması: gönderen başına sayım, ad, modelsiz kategori; CSV okuma/yazma."""
from collections import Counter
import csv
import os
import time

from .gmail import fetch_metadata, gmail_execute, message_headers, sender_key
from .i18n import t
from .storage import read_json, write_json

CSV_HEADER = ['Address', 'Name', 'Mail Count', 'Category', 'Unsubscribe']
# Eski sürümlerin Türkçe başlığı hâlâ okunur; ham From başlığı + sayı biçimi (legacy) de.
TURKISH_CSV_HEADER_FIRST = 'Adres'
CSV_OPTIONAL_FIELDS = {
    'attachments': 'ekli', 'size_bytes': 'boyut_bayt', 'known_sizes': 'boyutu_bilinen',
    'large_messages': 'buyuk_mail', 'old_unread': 'eski_okunmamis', 'known_read_state': 'okunma_bilinen',
}
LARGE_MESSAGE_BYTES = 10_000_000
OLD_MESSAGE_DAYS = 90


class ScanCheckpoint:
    """Arka plandaki taramayı, son başarılı CSV ve önbellekten bağımsız saklar."""

    def __init__(self, cache_path, full=False):
        self.path = cache_path + ('.full.checkpoint.json' if full else '.quick.checkpoint.json')
        self.cache = {} if full else read_json(cache_path, {})
        saved = read_json(self.path, {})
        if full or not os.path.exists(cache_path) or (os.path.exists(self.path)
                and os.path.getmtime(self.path) > os.path.getmtime(cache_path)):
            self.cache.update(saved)
        self._saved_at = time.monotonic()
        self._saved_count = len(self.cache)
        self._created = False

    def save(self, force=False):
        now = time.monotonic()
        count = len(self.cache)
        if (force or now - self._saved_at >= 10 or abs(count - self._saved_count) >= 50
                or (not self._created and count != self._saved_count)):
            write_json(self.path, self.cache, compact=True)
            self._saved_at = now
            self._saved_count = count
            self._created = True

    def finish(self):
        # Son başarılı tarama kaydedildikten sonra çağrılır.
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass



# Modelsiz kategori: Gmail'in kendi sekme etiketleri + List-Unsubscribe başlığı.
# Sıra önemli: sosyal ağ bildirimleri de çoğu zaman List-Unsubscribe taşır.
CATEGORIES = ('bulten', 'promosyon', 'bildirim', 'kisisel', 'spam')


def message_category(label_ids, has_unsubscribe):
    labels = set(label_ids or [])
    if 'SPAM' in labels:
        return 'spam'
    if 'CATEGORY_PROMOTIONS' in labels:
        return 'promosyon'
    if labels & {'CATEGORY_SOCIAL', 'CATEGORY_FORUMS'}:
        return 'bildirim'
    if has_unsubscribe:
        return 'bulten'
    if 'CATEGORY_UPDATES' in labels:
        return 'bildirim'
    return 'kisisel'


class SenderTally:
    """Gönderen başına mail sayısını, en sık görülen adı ve kategoriyi toplar."""

    def __init__(self):
        self._counts = Counter()
        self._names = {}
        self._categories = {}
        self._unsubscribe = {}

    def add_counted(self, key, name, count, category=None, has_unsubscribe=None):
        self._counts[key] += count
        if name:
            self._names.setdefault(key, Counter())[name] += count
        if category:
            self._categories.setdefault(key, Counter())[category] += count
        if has_unsubscribe is not None:
            self._unsubscribe[key] = self._unsubscribe.get(key, False) or has_unsubscribe

    def result(self):
        senders = {}
        for key, count in self._counts.most_common():
            info = {
                'ad': self._names[key].most_common(1)[0][0] if key in self._names else '',
                'mail_sayisi': count,
            }
            if key in self._categories:
                info['kategori'] = self._categories[key].most_common(1)[0][0]
            if key in self._unsubscribe:
                info['abonelik'] = self._unsubscribe[key]
            senders[key] = info
        return senders


# Taranan yerler: gelen kutusu, spam ve arşiv. Çöp, gönderilenler ve taslaklar hariç
# (gönderilenlerde From kullanıcının kendisi olurdu).
SCAN_QUERY = '-in:trash -in:sent -in:drafts'


def list_scan_ids(service, label=None, query=SCAN_QUERY, checkpoint=None):
    filters = {'labelIds': [label]} if label else {}
    ids = []
    next_page_token = None
    while True:
        results = gmail_execute(service.users().messages().list(
            userId='me', q=query, **filters, includeSpamTrash=True, maxResults=500,
            pageToken=next_page_token
        ), 'list', service)
        if checkpoint:
            checkpoint()
        ids.extend(m['id'] for m in results.get('messages', []))
        next_page_token = results.get('nextPageToken')
        if not next_page_token:
            # Sayfalama sırasında yeni mail gelirse aynı id iki sayfada görünebilir.
            return list(dict.fromkeys(ids))



def extract_senders(service, progress=lambda processed, total: None, sleep=time.sleep, id_index=None, cache=None, attachments=False):
    """Gelen kutusu, spam ve arşivi tarar; {adres: {'ad', 'mail_sayisi', 'kategori', 'abonelik'}} döner.

    id_index verilirse {adres: [mail id]} ile doldurulur; silme sırasında bu mailler için
    From adresini yeniden okumak (her biri 20 kota birimi) gerekmez.

    cache verilirse {mail id: [adres, ad, kategori, abonelik, tarih_ms, List-Unsubscribe,
    boyut_bayt, okunmamis] ya da None (From yok)} tutar: bir mailin
    başlıkları değişmez, o yüzden önceki taramalarda okunanlar yeniden çekilmez, yalnız yeni mailler
    okunur. Taranan yerlerden çıkanlar (ör. çöpe gidenler) cache'ten silinir. Değişebilen kategoriler yalnız etiketlerin id listelerinden güncellenir.
    """
    # Listeleme sırasında toplam henüz bilinmiyor. Her sayfada iptali denetle.
    ids = list_scan_ids(service, checkpoint=lambda: progress(0, 0))
    total = len(ids)
    progress(0, total)

    cache = {} if cache is None else cache
    for stale in set(cache) - set(ids):
        del cache[stale]
    # Eski kayıtların boyutu tam taramaya kadar bilinmiyor.
    new_ids = [i for i in ids if i not in cache]
    processed = total - len(new_ids)
    def checkpoint():
        progress(processed, total)

    checkpoint()
    if processed:
        labels = {}
        for label in ('CATEGORY_PROMOTIONS', 'CATEGORY_SOCIAL', 'CATEGORY_FORUMS', 'CATEGORY_UPDATES', 'SPAM', 'UNREAD'):
            for mid in list_scan_ids(service, label=label, checkpoint=checkpoint):
                if mid in cache:
                    labels.setdefault(mid, []).append(label)
        for mid, entry in cache.items():
            if entry:
                entry[2] = message_category(labels.get(mid), entry[3])
                entry.extend([None] * (8 - len(entry)))
                entry[7] = 'UNREAD' in labels.get(mid, [])

    if attachments:
        attached = set(list_scan_ids(service, query=SCAN_QUERY + ' has:attachment', checkpoint=checkpoint))

    for msg_id, msg_data in fetch_metadata(service, new_ids, ['From', 'List-Unsubscribe'], sleep):
        processed += 1
        if msg_data is None:  # tarama sırasında silinmiş
            cache.pop(msg_id, None)
            progress(processed, total)
            continue
        headers = message_headers(msg_data)
        if 'from' in headers:
            key, name = sender_key(headers['from'])
            has_unsubscribe = bool(headers.get('list-unsubscribe'))
            size = msg_data.get('sizeEstimate')
            if type(size) is not int or size < 0:
                size = None
            labels = msg_data.get('labelIds')
            cache[msg_id] = [key, name, message_category(msg_data.get('labelIds'), has_unsubscribe),
                             has_unsubscribe, int(msg_data.get('internalDate') or 0),
                             headers.get('list-unsubscribe', ''), size,
                             'UNREAD' in labels if labels is not None else None]
        else:
            cache[msg_id] = None
        progress(processed, total)

    # Kısmi silmeden sonra ek sayılarını kalan ileti kimliklerinden hesaplayabilmek için.
    for mid in ids:
        entry = cache.get(mid)
        if entry:
            entry[8:] = [mid in attached] if attachments else []
    return summarize_cache(ids, cache, id_index)


def summarize_cache(ids, cache, id_index=None):
    tally = SenderTally()
    attachment_counts = Counter()
    storage_stats = {}
    age_stats = {}
    old_cutoff = (time.time() - OLD_MESSAGE_DAYS * 86400) * 1000
    for msg_id in ids:
        entry = cache.get(msg_id)
        if entry:
            key, name, category, has_unsubscribe = entry[:4]
            tally.add_counted(key, name, 1, category=category, has_unsubscribe=has_unsubscribe)
            if len(entry) > 6 and type(entry[6]) is int and entry[6] >= 0:
                stats = storage_stats.setdefault(key, Counter())
                stats['boyut_bayt'] += entry[6]
                stats['boyutu_bilinen'] += 1
                stats['buyuk_mail'] += entry[6] >= LARGE_MESSAGE_BYTES
            if len(entry) > 7 and type(entry[7]) is bool and entry[4]:
                stats = age_stats.setdefault(key, Counter())
                stats['okunma_bilinen'] += 1
                stats['eski_okunmamis'] += entry[7] and entry[4] <= old_cutoff
            if len(entry) > 8:
                attachment_counts[key] += int(entry[8])
            if id_index is not None:
                id_index.setdefault(key, []).append(msg_id)
    result = tally.result()
    for address, info in result.items():
        info.update(storage_stats.get(address, {}))
        info.update(age_stats.get(address, {}))
        if address in attachment_counts:
            info['ekli'] = attachment_counts[address]
    return result


def print_progress(processed, total, bar_length=30):
    if total:
        ratio = min(processed / total, 1.0)
        filled = int(bar_length * ratio)
        bar = '#' * filled + '-' * (bar_length - filled)
        print(f'\r[{bar}] {processed}/{total} (%{ratio * 100:.1f})', end='', flush=True)
    else:
        print('\r' + t('cli.scanned_count', count=processed), end='', flush=True)


# Görünen adı gönderen yazar; "=HYPERLINK(...)" gibi bir ad CSV Excel'de açılınca formül olur.
FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def _csv_safe(value):
    return "'" + value if value.startswith(FORMULA_PREFIXES) else value


def _csv_unsafe(value):
    return value[1:] if value.startswith("'") and value[1:].startswith(FORMULA_PREFIXES) else value


def save_to_csv(senders, filename='senders.csv'):
    # Önce geçici dosyaya yaz: okuyan biri yarım dosya görmesin.
    tmp = filename + '.tmp'
    with open(tmp, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        columns = {column: field for column, field in CSV_OPTIONAL_FIELDS.items()
                   if any(field in info for info in senders.values())}
        writer.writerow(CSV_HEADER + list(columns))
        for address, info in sorted(senders.items(), key=lambda kv: -kv[1]['mail_sayisi']):
            abonelik = {True: '1', False: '0'}.get(info.get('abonelik'), '')
            writer.writerow([_csv_safe(address), _csv_safe(info['ad']), info['mail_sayisi'],
                             info.get('kategori', ''), abonelik] + [info.get(field, '') for field in columns.values()])
    os.replace(tmp, filename)
    print(t('cli.csv_written', count=len(senders), file=filename))


def load_csv(filename):
    """save_to_csv'nin yazdığı dosyayı okur; eski (ham From başlığı, sayı) biçimini adrese göre birleştirir."""
    tally = SenderTally()
    optional_values = {}
    with open(filename, encoding='utf-8') as f:
        reader = csv.reader(f)
        header = next(reader, None)
        legacy = header is not None and header[:1] not in (CSV_HEADER[:1], [TURKISH_CSV_HEADER_FIRST])
        columns = {index: CSV_OPTIONAL_FIELDS[name] for index, name in enumerate(header or [])
                   if name in CSV_OPTIONAL_FIELDS}
        for row in reader:
            if legacy:
                if len(row) >= 2 and row[1].strip().isdigit():
                    key, name = sender_key(row[0])
                    tally.add_counted(key, name, int(row[1]))
            elif len(row) >= 3 and row[2].strip().isdigit():
                category = row[3] if len(row) > 3 and row[3] in CATEGORIES else None
                has_unsubscribe = {'1': True, '0': False}.get(row[4]) if len(row) > 4 else None
                tally.add_counted(_csv_unsafe(row[0]), _csv_unsafe(row[1]), int(row[2]), category, has_unsubscribe)
                for index, field in columns.items():
                    if len(row) > index and row[index].isdigit():
                        optional_values.setdefault(_csv_unsafe(row[0]), Counter())[field] += int(row[index])
    result = tally.result()
    for address, values in optional_values.items():
        result[address].update(values)
    return result
