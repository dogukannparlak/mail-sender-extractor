"""Gönderen başına Gmail işlemleri: sayma, Çöp Kutusu'na taşıma, geri alma, önizleme."""
import os
import threading
import time
import uuid
from email.utils import parseaddr

from . import accounts
from .gmail import EMAIL_RE, fetch_metadata, from_address, gmail_execute, message_headers, run_batched
from .protected import is_protected, load_protected, reject_protected
from .storage import read_json, write_json
from .i18n import t

# "inbox" yalnız gelen kutusu; "all" arşiv ve spam dahil, çöp hariç (tarama kapsamıyla aynı).
# Gmail araması spam'i varsayılan olarak dışarıda bırakır; "all" için includeSpamTrash gerekir.
SCOPE_QUERIES = {'inbox': ' in:inbox', 'all': ' -in:trash'}


def _list_kwargs(scope):
    return {'includeSpamTrash': True} if scope == 'all' else {}
PREVIEW_LIMIT = 5
UNDO_LIMIT = 5


def extract_email(sender):
    # From başlığını gönderen yazar; adres doğrulanmadan Gmail sorgusuna girerse
    # "x@y.com OR label:inbox" gibi bir değer bütün gelen kutusunu eşleştirir.
    if not isinstance(sender, str):
        raise ValueError(t('err.sender_text_required'))
    _, email = parseaddr(sender)
    if not EMAIL_RE.match(email):
        raise ValueError(t('err.invalid_sender', sender=repr(sender)))
    return email


def from_query(email, scope='all', unread_only=False, spam_only=False):
    return (f'from:"{email}"' + SCOPE_QUERIES[scope] + (' is:unread' if unread_only else '')
            + (' in:spam' if spam_only else ''))


def find_message_ids(service, email, scope='all', unread_only=False, spam_only=False):
    ids = []
    next_page_token = None
    while True:
        resp = gmail_execute(service.users().messages().list(
            userId='me', q=from_query(email, scope, unread_only, spam_only), maxResults=500,
            pageToken=next_page_token, **_list_kwargs(scope)
        ), 'list', service)
        ids.extend(m['id'] for m in resp.get('messages', []))
        next_page_token = resp.get('nextPageToken')
        if not next_page_token:
            break
    return ids


def load_scan_ids(paths):
    return read_json(paths.scan_ids, {})


# /api/count'un doğruladığı id'ler kısa süre saklanır; hemen ardından gelen silme
# aynı doğrulamayı (mail başına 20 kota birimi) ikinci kez yapmasın.
VERIFY_CACHE_SECONDS = 600
_verify_cache = {}
_verify_lock = threading.Lock()


def clear_verify_cache(account=None):
    with _verify_lock:
        for key in [k for k in _verify_cache if account is None or k[0] == account]:
            del _verify_cache[key]


def verified_message_ids(service, paths, email, scope, scan_ids=None, protected_skipped=None):
    """from: araması kelime bazlıdır; adı ya da benzer bir adresi eşleşen başka gönderenlerin
    mailleri de dönebilir (ör. korunan x@alan.com.tr). Yalnız From adresi birebir aynı olanları,
    korunan bir göndereni de kapsamıyorsa döndürür. İkinci değer: elenen mail sayısı.

    Taramada bu adresten geldiği görülen mailler yeniden okunmaz; yalnız yeni ya da
    arşivdeki mailler için From okunur.
    """
    wanted = email.lower()
    protected = load_protected(paths)
    if is_protected(wanted, protected):
        if protected_skipped is not None:
            protected_skipped.add(wanted)
        return [], 0
    candidates = list(dict.fromkeys(find_message_ids(service, email, scope)))
    if not candidates:
        return [], 0
    cache_key = (paths.account, wanted, scope)
    with _verify_lock:
        cached = _verify_cache.get(cache_key)
    if cached and time.time() - cached['zaman'] < VERIFY_CACHE_SECONDS:
        known_good, known_bad = set(cached['kept']), set(cached['dropped'])
        bad_addresses = dict(cached.get('bad_addresses', {}))
    else:
        known_good = set((scan_ids if scan_ids is not None else load_scan_ids(paths)).get(wanted, []))
        known_bad = set()
        bad_addresses = {}

    unknown = [i for i in candidates if i not in known_good and i not in known_bad]
    for msg_id, msg in fetch_metadata(service, unknown, ['From']):
        address = from_address(msg)
        if address == wanted and not is_protected(address, protected):
            known_good.add(msg_id)
        else:
            known_bad.add(msg_id)
            if address:
                bad_addresses[msg_id] = address
    with _verify_lock:
        _verify_cache[cache_key] = {'zaman': time.time(), 'kept': known_good, 'dropped': known_bad,
                                    'bad_addresses': bad_addresses}

    if protected_skipped is not None:
        protected_skipped.update(bad_addresses[i] for i in candidates if i in bad_addresses
                                 and is_protected(bad_addresses[i], protected))

    ids = [i for i in candidates if i in known_good]
    return ids, len(candidates) - len(ids)


_confirmations = {}
_confirm_lock = threading.Lock()
CONFIRM_SECONDS = 600


def _expire_confirmations():
    cutoff = time.monotonic() - CONFIRM_SECONDS
    for token in [k for k, record in _confirmations.items() if record[0] <= cutoff]:
        del _confirmations[token]


def _consume_confirmation(token, paths, emails, scope, action, label_id):
    if token is None:  # Legacy callers without a count step
        return None
    with _confirm_lock:
        _expire_confirmations()
        record = _confirmations.get(token) if isinstance(token, str) else None
        if not record or record[1] != (paths.account, tuple(emails), scope, action, label_id):
            raise ValueError(t('err.confirm_invalid'))
        del _confirmations[token]
        return record[2]


def count(paths, senders, emails, scope, action='delete', label_id=None):
    """Onayda gösterilen ileti kümesini işlem için sabitle."""
    service = accounts.get_service(paths.account)
    if action != 'delete':
        add, remove = action_labels(service, action, label_id)
    snapshot = []
    details = []
    protected_skipped = set()
    seen = set()
    for sender, email in zip(senders, emails):
        if action == 'delete':
            ids, skipped = verified_message_ids(service, paths, email, scope, protected_skipped=protected_skipped)
        else:
            candidates, skipped = action_candidates(service, paths, email, scope, add, remove, protected_skipped)
            ids = list(candidates)
        ids = [i for i in ids if i not in seen]
        seen.update(ids)
        snapshot.append(({i: candidates[i] for i in ids} if action != 'delete' else ids, skipped))
        details.append({'sender': sender, 'email': email, 'count': len(ids), 'skipped': skipped})
    token = uuid.uuid4().hex
    with _confirm_lock:
        _expire_confirmations()
        key = (paths.account, tuple(emails), scope, action, label_id)
        _confirmations[token] = (time.monotonic(), key, snapshot)
    return {'account': paths.account, 'scope': scope, 'confirm_token': token,
            'total': sum(d['count'] for d in details), 'details': details, 'protected': sorted(protected_skipped)}


def batch_modify(service, ids, add=(), remove=()):
    for i in range(0, len(ids), 1000):
        gmail_execute(service.users().messages().batchModify(
            userId='me',
            body={'ids': ids[i:i + 1000], 'addLabelIds': list(add), 'removeLabelIds': list(remove)}
        ), 'batchModify', service)


def user_labels(service):
    response = gmail_execute(service.users().labels().list(userId='me'), 'labels.list', service)
    return sorted((label for label in response.get('labels', []) if label.get('type') == 'user'),
                  key=lambda label: label['name'].casefold())


def action_labels(service, action, label_id=None):
    if action == 'archive':
        return [], ['INBOX']
    if action == 'read':
        return [], ['UNREAD']
    if action == 'label':
        if not isinstance(label_id, str) or label_id not in {label['id'] for label in user_labels(service)}:
            raise ValueError(t('err.label_invalid'))
        return [label_id], []
    raise ValueError(t('err.action_invalid'))


def action_candidates(service, paths, email, scope, add, remove, protected_skipped=None):
    """Mevcut etiketleri okuyarak yalnız gerçekten değişecek, doğrulanmış iletileri belirle."""
    rules = load_protected(paths)
    email = email.lower()
    if is_protected(email, rules):
        if protected_skipped is not None:
            protected_skipped.add(email)
        return {}, 0
    ids = find_message_ids(service, email, scope)
    candidates, skipped = {}, 0
    for msg_id, message in fetch_metadata(service, ids, ['From']):
        address = from_address(message)
        if address and is_protected(address, rules):
            if protected_skipped is not None:
                protected_skipped.add(address)
            skipped += 1
            continue
        if address != email or not message or 'labelIds' not in message:
            skipped += 1
            continue
        labels = set(message['labelIds'])
        if 'TRASH' in labels or (scope == 'inbox' and 'INBOX' not in labels):
            continue
        if set(add) - labels or set(remove) & labels:
            candidates[msg_id] = sorted(labels)
    return candidates, skipped


def _history_records(paths):
    stored = read_json(paths.undo, {}) or {}
    if not stored:
        return []
    return [{k: v for k, v in stored.items() if k != 'history'}, *stored.get('history', [])]


def _write_history(paths, records):
    if records:
        write_json(paths.undo, {**records[0], 'history': records[1:UNDO_LIMIT]})
    elif os.path.exists(paths.undo):
        os.remove(paths.undo)


def _save_undo(paths, undo):
    records = _history_records(paths)
    past = records[1:] if records and records[0].get('id') == undo['id'] else records
    _write_history(paths, [undo, *past])


def _checkpoint_undo(paths, undo):
    _write_history(paths, [undo, *_history_records(paths)[1:]])


def undo_history(paths):
    return [dict(id=record.get('id', f"legacy-{record.get('zaman', 0)}"),
                 action=record.get('action', 'delete'), zaman=record.get('zaman'),
                 count=len(record.get('ids', [])), senders=sorted(record.get('gonderenler', {})))
            for record in _history_records(paths)]


def modify_senders(paths, senders, emails, scope, action, label_id=None, progress=None, confirm_token=None):
    snapshot = _consume_confirmation(confirm_token, paths, emails, scope, action, label_id)
    reject_protected(paths, emails)
    service = accounts.get_service(paths.account)
    add, remove = action_labels(service, action, label_id)
    saved = accounts.load_saved_senders(paths)
    undo = dict(id=uuid.uuid4().hex, action=action, zaman=time.time(), scope=scope,
                ids=[], before={}, add=add, remove=remove, gonderenler={}, sender_ids={})
    results = []
    seen = set()
    if progress:
        progress(0, len(senders))
    try:
        for index, (sender, email) in enumerate(zip(senders, emails), 1):
            candidates, skipped = (snapshot[index - 1] if snapshot is not None else
                                   action_candidates(service, paths, email, scope, add, remove))
            candidates = {i: labels for i, labels in candidates.items() if i not in seen}
            ids = list(candidates)
            seen.update(ids)
            if ids:
                undo['gonderenler'][email.lower()] = saved.get(email.lower())
                # Her başarılı ya da yarıda kalan parça geri alınabilir olmalı.
                for start in range(0, len(ids), 1000):
                    chunk = ids[start:start + 1000]
                    undo['ids'].extend(chunk)
                    undo['before'].update({i: candidates[i] for i in chunk})
                    undo['sender_ids'].setdefault(email.lower(), []).extend(chunk)
                    _save_undo(paths, undo)
                    batch_modify(service, chunk, add=add, remove=remove)
                # Arşiv de tarama kapsamında. Gönderen yalnız çöpe taşındığında listeden düşer.
            if progress:
                progress(index, len(senders))
            results.append({'sender': sender, 'email': email, 'changed': len(ids), 'skipped': skipped})
    finally:
        clear_verify_cache(paths.account)
    return {'account': paths.account, 'scope': scope, 'action': action,
            'total_changed': sum(r['changed'] for r in results), 'details': results}


def _trash_sender(service, paths, email, scope, undo, matched, cache, deleted):
    """Bir göndericinin maillerini çöpe taşır; önce geri alma kaydına ekler. (taşınan, elenen) döner."""
    message_ids, skipped = matched
    if not message_ids:
        return 0, skipped
    # Geri alma için her mailin çöpe gitmeden önceki INBOX/UNREAD durumu saklanır;
    # "tüm mailler"de arşivdeki mailler geri alınınca gelen kutusuna düşmemeli.
    in_scope = set(message_ids)
    inbox_ids = message_ids if scope == 'inbox' else [
        i for i in find_message_ids(service, email, 'inbox') if i in in_scope]
    unread_ids = [i for i in find_message_ids(service, email, scope, unread_only=True) if i in in_scope]
    # Spam'dekiler çöpe giderken SPAM etiketini kaybeder; geri alınca yeniden konur.
    spam_ids = [] if scope == 'inbox' else [
        i for i in find_message_ids(service, email, 'all', spam_only=True) if i in in_scope]
    undo['cache'].update({i: cache[i] for i in message_ids if i in cache})
    undo['ids'] += message_ids
    undo['sender_ids'].setdefault(email.lower(), []).extend(message_ids)
    undo['spam'] += spam_ids
    undo['inbox'] += inbox_ids
    undo['unread'] += unread_ids
    # Çöpe taşımadan önce yaz: işlem yarıda kesilirse taşınanlar yine geri alınabilsin.
    _save_undo(paths, undo)
    for start in range(0, len(message_ids), 1000):
        chunk = message_ids[start:start + 1000]
        batch_modify(service, chunk, add=['TRASH'], remove=['INBOX', 'UNREAD', 'SPAM'])
        deleted.setdefault(email.lower(), []).extend(chunk)
    return len(message_ids), skipped


def delete_senders(paths, senders, emails, scope, progress=None, confirm_token=None):
    snapshot = _consume_confirmation(confirm_token, paths, emails, scope, 'delete', None)
    reject_protected(paths, emails)
    service = accounts.get_service(paths.account)
    saved = accounts.load_saved_senders(paths)
    scan_ids = load_scan_ids(paths)
    undo = {'id': uuid.uuid4().hex, 'action': 'delete', 'zaman': time.time(), 'scope': scope,
            'ids': [], 'inbox': [], 'unread': [], 'spam': [], 'gonderenler': {}, 'sender_ids': {}}
    results = []
    moved = {}
    cache = read_json(paths.scan_cache, {})
    undo['cache'] = {}
    undo['legacy_counts'] = not os.path.exists(paths.scan_ids) and not os.path.exists(paths.scan_cache)
    if progress:
        progress(0, len(senders))
    try:
        for sender, email in zip(senders, emails):
            matched = (snapshot[len(results)] if snapshot is not None else
                       verified_message_ids(service, paths, email, scope, scan_ids))
            if matched[0]:
                undo['gonderenler'][email.lower()] = saved.get(email.lower())
            deleted, skipped = _trash_sender(service, paths, email, scope, undo, matched, cache, moved)
            if progress:
                progress(len(results) + 1, len(senders))
            results.append({'sender': sender, 'email': email, 'deleted': deleted, 'skipped': skipped})
    finally:
        accounts.apply_deleted_ids(paths, moved)
        clear_verify_cache(paths.account)
    return {'account': paths.account, 'scope': scope,
            'total_deleted': sum(r['deleted'] for r in results), 'details': results}


def load_undo(paths):
    records = _history_records(paths)
    return records[0] if records else None


def undo_info(paths):
    undo = load_undo(paths)
    if not undo:
        return {'available': False}
    return {'available': True, 'zaman': undo['zaman'], 'count': len(undo['ids']),
            'senders': sorted(undo['gonderenler'])}


def _restore_sender_rows(paths, undo, restored):
    if not restored:
        return
    by_sender = undo.get('sender_ids')
    rows = undo['gonderenler']
    if by_sender is not None:
        rows = {email: value for email, value in rows.items() if by_sender.get(email) and
                restored.intersection(by_sender[email])}
    if undo.get('cache'):
        accounts.restore_cached_ids(paths, undo['cache'], restored)
    else:
        accounts.restore_senders(paths, rows, legacy_counts=undo.get('legacy_counts') and
                                 not os.path.exists(paths.scan_ids))


def _undo_modified(paths, service, undo, progress):
    from collections import defaultdict

    groups = defaultdict(list)
    missing, changed = 0, 0
    restored = set(undo.get('restored_ids', []))
    total = len(undo['ids'])
    if progress:
        progress(0, total)
    pending = [i for i in undo['ids'] if i not in restored]
    for done, (msg_id, message) in enumerate(fetch_metadata(service, pending, []), len(restored) + 1):
        if message is None or 'labelIds' not in message:
            missing += 1
        else:
            labels = set(message['labelIds'])
            before = set(undo['before'][msg_id])
            # Yalnız bu işlemin değiştirdiği ve hâlâ işlem sonrasındaki değeri taşıyan etiketleri geri al.
            # Sonradan çöpe taşınmış iletileri arşivden gelen kutusuna diriltme.
            add = tuple(sorted((set(undo['remove']) & before) - labels))
            remove = tuple(sorted((set(undo['add']) - before) & labels))
            if 'TRASH' not in labels and ('INBOX' not in add or 'SPAM' not in labels) and (add or remove):
                groups[(add, remove)].append(msg_id)
            else:
                changed += 1
        if progress:
            progress(done, total)
    for (add, remove), ids in groups.items():
        for start in range(0, len(ids), 1000):
            chunk = ids[start:start + 1000]
            batch_modify(service, chunk, add, remove)
            restored.update(chunk)
            undo['restored_ids'] = sorted(restored)
            _checkpoint_undo(paths, undo)
    return {'restored': len(restored), 'missing': missing, 'unchanged': changed,
            'senders': sorted(undo['gonderenler']), 'action': undo['action']}


def undo_last(paths, progress=None):
    """Son taşımayı geri alır: çöpten çıkarır, INBOX/UNREAD etiketlerini eski haline getirir."""
    undo = load_undo(paths)
    if not undo:
        raise ValueError(t('err.nothing_to_undo'))
    service = accounts.get_service(paths.account)
    if undo.get('action', 'delete') != 'delete':
        result = _undo_modified(paths, service, undo, progress)
        _write_history(paths, _history_records(paths)[1:])
        clear_verify_cache(paths.account)
        return result
    # Resmi yol messages.untrash; çöp boşaltılmışsa ya da 30 gün geçmişse mail 404 döner, atlanır.
    messages = service.users().messages()
    staged = set(undo.get('untrashed', []))
    restored = set()
    total = len(undo['ids'])
    if progress:
        progress(0, total)
    # Undo kaydı yazıldıktan sonra işlem yarıda kalmış veya daha önce elle geri alınmış olabilir.
    # Yalnız hâlâ çöpte olan iletileri geri al. Eski metadata sağlamayan servislerde untrash 404'ü yönetir.
    candidates = []
    unchanged = set()
    for msg_id, message in fetch_metadata(service, undo['ids'], []):
        if message is None:
            continue
        if msg_id in staged:
            if 'TRASH' in message.get('labelIds', []):
                unchanged.add(msg_id)  # önceki denemeden sonra yeniden çöpe taşınmış
            else:
                restored.add(msg_id)
        elif 'labelIds' not in message or 'TRASH' in message['labelIds']:
            candidates.append(msg_id)
        else:
            unchanged.add(msg_id)
    responses = run_batched(service, candidates, lambda msg_id: messages.untrash(userId='me', id=msg_id),
                            method='untrash')
    try:
        for done, (msg_id, resp) in enumerate(responses, total - len(candidates) + 1):
            if resp is not None:
                restored.add(msg_id)
                staged.add(msg_id)
            if progress:
                progress(done, total)
    finally:
        # untrash tamamlanıp sonraki etiket çağrısı başarısız olduğunda yeniden deneme
        # etiketi geri koyabilmeli. Daha önce başarıyla konan etiketlere dokunulmaz.
        if staged:
            undo['untrashed'] = sorted(staged)
            _checkpoint_undo(paths, undo)
    restored_labels = undo.setdefault('restored_labels', {})
    for label, key in [('INBOX', 'inbox'), ('UNREAD', 'unread'), ('SPAM', 'spam')]:
        completed = set(restored_labels.get(label, []))
        pending = [i for i in undo.get(key, []) if i in restored and i not in completed]
        for start in range(0, len(pending), 1000):
            chunk = pending[start:start + 1000]
            batch_modify(service, chunk, add=[label])
            completed.update(chunk)
            restored_labels[label] = sorted(completed)
            _checkpoint_undo(paths, undo)

    _restore_sender_rows(paths, undo, restored)
    _write_history(paths, _history_records(paths)[1:])
    clear_verify_cache(paths.account)
    if progress:
        progress(total, total)
    result = {'restored': len(restored), 'missing': len(set(undo['ids']) - restored - unchanged),
              'senders': sorted(undo['gonderenler'])}
    if unchanged:
        result['unchanged'] = len(unchanged)
    return result


def preview(paths, sender, email, scope):
    from .subscriptions import gmail_url
    service = accounts.get_service(paths.account)
    resp = gmail_execute(service.users().messages().list(
        userId='me', q=from_query(email, scope), maxResults=PREVIEW_LIMIT, **_list_kwargs(scope)
    ), 'list', service)
    ids = [m['id'] for m in resp.get('messages', [])]
    fetched = dict(fetch_metadata(service, ids, ['From', 'Subject']))

    previews = []
    for msg_id in ids:
        msg = fetched.get(msg_id)
        # Silmeyle aynı kural: yalnız From adresi birebir bu gönderen olan mailler.
        if from_address(msg) != email.lower():
            continue
        headers = message_headers(msg)
        internal = msg.get('internalDate')
        previews.append({
            'subject': headers.get('subject', t('preview.no_subject')),
            'date': int(internal) if internal else None,
            'snippet': msg.get('snippet', ''),
            'gmail_url': gmail_url(paths.account, msg_id),
        })
    return {'sender': sender, 'email': email, 'previews': previews}
