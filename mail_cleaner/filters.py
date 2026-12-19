"""Gmail'de gelen yeni iletiler için uygulamanın yönettiği filtreler."""
import os

from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

from . import accounts
from .gmail import gmail_execute, limiter_for, QUOTA_UNITS
from .i18n import t
from .mailbox import extract_email, user_labels
from .protected import load_protected, is_protected, reject_protected
from .storage import read_json, write_json


def _path(paths):
    return os.path.join(paths.root, 'managed_filters.json')


def _managed(paths):
    return read_json(_path(paths), {})


def _resource(service):
    return service.users().settings().filters()


def _list(service):
    response = gmail_execute(_resource(service).list(userId='me'), 'filters.list', service)
    return {entry['id']: entry for entry in response.get('filter', [])}


def _delete(service, filter_id):
    try:
        gmail_execute(_resource(service).delete(userId='me', id=filter_id), 'filters.delete', service)
    except HttpError as exc:
        if exc.status_code != 404:
            raise


def list_managed(paths):
    if not accounts.filter_authorized(paths.account):
        return {'permission': False, 'filters': []}
    try:
        service = accounts.get_filter_service(paths.account)
        remote = _list(service)
    except RefreshError:
        return {'permission': False, 'filters': []}
    except HttpError as exc:
        if exc.status_code in (401, 403):
            return {'permission': False, 'filters': []}
        raise
    return {'permission': True,
            'filters': [entry for filter_id, entry in _managed(paths).items() if filter_id in remote]}


def create_filter(paths, sender, action, label_id=None, confirm_trash=False):
    email = extract_email(sender).lower()
    reject_protected(paths, [email])
    if action == 'trash':
        if confirm_trash is not True:
            raise ValueError(t('err.filter_confirm_trash'))
        change = {'addLabelIds': ['TRASH']}
    elif action == 'archive':
        change = {'removeLabelIds': ['INBOX']}
    elif action == 'label':
        mailbox = accounts.get_service(paths.account)
        if not isinstance(label_id, str) or label_id not in {label['id'] for label in user_labels(mailbox)}:
            raise ValueError(t('err.label_invalid'))
        change = {'addLabelIds': [label_id]}
    else:
        raise ValueError(t('err.action_invalid'))

    service = accounts.get_filter_service(paths.account)
    rules = load_protected(paths)
    criteria = {'from': email}
    exclusions = rules['adresler'] + [domain[1:] for domain in rules['alanlar']]
    if exclusions:
        # Gmail sorguları From adresini kelime bazında eşleştirebilir. Koruma için dışlama geniş tutulur.
        criteria['negatedQuery'] = ' OR '.join(f'from:"{value}"' for value in exclusions)
    managed = _managed(paths)
    remote = _list(service)
    for filter_id, entry in managed.items():
        if (filter_id in remote and entry.get('sender') == email and entry.get('action') == action
                and entry.get('label_id') == (label_id if action == 'label' else None)):
            return entry

    # POST tekrarlanırsa birden fazla kural oluşturabilir; istemcinin otomatik HTTP tekrarını kullanma.
    limiter_for(service).spend(QUOTA_UNITS['filters.create'])
    created = _resource(service).create(userId='me', body={'criteria': criteria, 'action': change}).execute(num_retries=0)
    filter_id = created['id']
    entry = {'id': filter_id, 'sender': email, 'action': action, 'label_id': label_id if action == 'label' else None}
    try:
        managed[filter_id] = entry
        os.makedirs(paths.root, mode=0o700, exist_ok=True)
        write_json(_path(paths), managed)
    except OSError:
        _delete(service, filter_id)
        raise
    return entry


def remove_filter(paths, filter_id):
    managed = _managed(paths)
    if not isinstance(filter_id, str) or filter_id not in managed:
        raise ValueError(t('err.filter_unknown'))
    service = accounts.get_filter_service(paths.account)
    _delete(service, filter_id)
    del managed[filter_id]
    write_json(_path(paths), managed)
    return {'removed': filter_id}


def check_protection_change(paths, value):
    """Gmail filtrelerinin mevcut koruma istisnaları sonradan değiştirilemez.

    Yeni bir koruma eklenirken önce eski yönetilen filtreler kaldırılmalı; koruma
    açıldıktan sonra oluşturulan filtreler yeni istisnayı içerecektir.
    """
    if not isinstance(value, str):
        return  # mevcut koruma doğrulaması hata verecek
    value = value.strip().lower()
    rules = load_protected(paths)
    if value in rules['alanlar'] or is_protected(value, rules):
        return
    managed = _managed(paths)
    if managed:
        # Uzaktaki filtrelerin tümü Gmail'den manuel kaldırılmış olsa da izin olmadığında durum bilinemez.
        if not accounts.filter_authorized(paths.account):
            raise ValueError(t('err.filter_protection'))
        try:
            service = accounts.get_filter_service(paths.account)
            remote = _list(service)
        except (RefreshError, HttpError) as exc:
            raise ValueError(t('err.filter_protection')) from exc
        if managed.keys() & remote.keys():
            raise ValueError(t('err.filter_protection'))
