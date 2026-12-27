"""Hesaplar: her Gmail hesabının token'ı ve verileri ayrı klasörde (ACCOUNTS_DIR/<adres>/)."""
import os
import shutil
import threading

from . import auth, gmail, keychain
from .i18n import t
from .config import BASE_DIR, settings
from .gmail import EMAIL_RE
from .scanner import load_csv, save_to_csv, summarize_cache
from .storage import read_json, write_json

ACCOUNTS_DIR = settings.accounts_dir
# .env'deki ACCOUNT_n / EXTRA_ACCOUNTS: token dosyası başka bir yerde duran hesaplar (adres → token yolu).
# Verileri (liste, geri alma) yine ACCOUNTS_DIR/<adres>/ altında tutulur.
EXTRA_ACCOUNT_TOKENS = settings.extra_accounts
# Çoklu hesaptan önceki tek hesaplı düzen; ilk açılışta hesabın klasörüne taşınır.
LEGACY_TOKEN_PATH = os.path.join(BASE_DIR, 'token.json')
# Tek hesaplı sürümün kökteki dosyaları → hesap klasöründeki yeni adları.
LEGACY_DATA_FILES = {'gonderenler.csv': 'senders.csv', 'taranan_idler.json': 'scan_ids.json',
                     'son_islem.json': 'last_action.json'}


class AccountPaths:
    """Bir hesabın dosyaları. Klasör adı hesabın adresidir (EMAIL_RE'den geçmiş, küçük harf)."""

    def __init__(self, account):
        self.account = account
        self.root = os.path.join(ACCOUNTS_DIR, account)
        self.external_token = account in EXTRA_ACCOUNT_TOKENS
        self.token = EXTRA_ACCOUNT_TOKENS.get(account) or os.path.join(self.root, 'token.json')
        self.readonly_token = os.path.join(self.root, 'readonly_token.json')
        self.filter_token = os.path.join(self.root, 'filter_token.json')
        # Bu hesabın kendi Google Cloud istemcisi (client_secret_….json); her hesap bağımsız bağlanır.
        self.client = os.path.join(self.root, 'credentials.json')
        self.csv = os.path.join(self.root, 'senders.csv')
        self.undo = os.path.join(self.root, 'last_action.json')
        # Taramada görülen mail id'leri (gönderen başına); silmede bu maillerin From'unu yeniden okumayız.
        self.scan_ids = os.path.join(self.root, 'scan_ids.json')
        # Mail başına okunmuş başlıklar; sonraki taramalar yalnız yeni mailleri okur.
        self.scan_cache = os.path.join(self.root, 'scan_cache.json')
        # Yapılan işlemlerin günlüğü (tarama, silme, geri alma, abonelik, hesap).
        self.log = os.path.join(self.root, 'activity_log.jsonl')
        # Abonelik çıkış durumu (subscriptions.json) ve bildirimler (notifications.json).
        self.subscriptions = os.path.join(self.root, 'subscriptions.json')
        self.notifications = os.path.join(self.root, 'notifications.json')
        # Korunan gönderenler: her hesapta ayrı.
        self.protected = os.path.join(self.root, 'protected.json')


def _folder_names():
    if not os.path.isdir(ACCOUNTS_DIR):
        return set()
    return {name for name in os.listdir(ACCOUNTS_DIR) if EMAIL_RE.match(name)}


def list_accounts():
    """Bağlı hesaplar: token'ı olanlar."""
    names = _folder_names() | set(EXTRA_ACCOUNT_TOKENS)
    return sorted(name for name in names if auth.token_exists(AccountPaths(name).token))


def signed_out():
    return sorted((_folder_names() | set(EXTRA_ACCOUNT_TOKENS)) - set(list_accounts()))


def list_pending():
    """Girişi bekleyen hesaplar: klasörüne istemci dosyası konmuş ama henüz token'ı olmayanlar."""
    return sorted(name for name in _folder_names()
                  if os.path.exists(AccountPaths(name).client) and not auth.token_exists(AccountPaths(name).token))


def has_shared_client():
    """Proje klasöründe ortak bir credentials.json var mı (isteğe bağlı; her hesap kendi istemcisini de kullanabilir)."""
    return os.path.exists(auth.CREDENTIALS_PATH)


def _active_file():
    return os.path.join(ACCOUNTS_DIR, '.active_account')


def get_active():
    """Uygulamanın her yerinde (ana sayfa, alt sayfalar, sekmeler) kullanılan tek etkin hesap; yeniden açılınca da hatırlanır.
    Kayıtlı hesap artık yoksa (silinmişse) ilk hesaba düşer; hiç hesap yoksa None."""
    names = list_accounts()
    try:
        with open(_active_file(), encoding='utf-8') as f:
            saved = f.read().strip().lower()
    except OSError:
        saved = ''
    return saved if saved in names else (names[0] if names else None)


def set_active(account):
    """Etkin hesabı değiştirir. Bilinmeyen hesap ValueError fırlatır."""
    account = resolve(account).account
    try:
        os.makedirs(ACCOUNTS_DIR, mode=0o700, exist_ok=True)
        with open(_active_file(), 'w', encoding='utf-8') as f:
            f.write(account)
    except OSError:
        pass  # kaydedilemese de bu oturumda sayfalar yine aynı kalır (dosya okunamazsa ilk hesap)
    return account


def resolve(account):
    """İstekteki hesabı doğrular. Tek hesap varsa account verilmese de o hesap kullanılır."""
    accounts = list_accounts()
    if not account:
        if len(accounts) == 1:
            return AccountPaths(accounts[0])
        raise ValueError(t('err.account_required') if not accounts else t('err.account_unspecified'))
    account = str(account).strip().lower()
    if account not in accounts:  # listede olmayan ad (ör. "../x") hiçbir klasöre ulaşamaz
        raise ValueError(t('err.unknown_account', account=repr(account)))
    return AccountPaths(account)


def get_service(account):
    paths = AccountPaths(account)
    os.makedirs(paths.root, mode=0o700, exist_ok=True)  # .env'deki hesabın veri klasörü henüz olmayabilir
    service = auth.get_service(paths.token)
    service.quota_limiter = gmail.account_limiter(account)  # kota hesap başınadır
    return service


def _client_for_account(paths, token_path=None):
    # External accounts may use a shared client or have only the existing
    # token's desktop client ID and secret. The token is never used for Gmail API calls here.
    if os.path.exists(paths.client):
        return auth.load_client_config(paths.client)
    token_path = token_path or paths.token
    if has_shared_client() and not auth.token_exists(token_path):
        return auth.load_client_config(auth.CREDENTIALS_PATH)
    if has_shared_client() and _client_id(auth.CREDENTIALS_PATH, 'client') == _client_id(token_path, 'token'):
        return auth.load_client_config(auth.CREDENTIALS_PATH)
    try:
        token = auth.token_info(token_path)
        return auth.validate_client_config({'installed': {
            'client_id': token['client_id'], 'client_secret': token['client_secret'],
            'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
            'token_uri': 'https://oauth2.googleapis.com/token',
            'redirect_uris': ['http://localhost'],
        }})
    except (OSError, KeyError, ValueError):
        raise ValueError(t('err.client_file_needed')) from None


def filter_authorized(account):
    try:
        return auth.token_exists(resolve(account).filter_token)
    except ValueError:
        return False


def authorize_filters(account, on_url=None):
    paths = resolve(account)
    os.makedirs(paths.root, mode=0o700, exist_ok=True)
    return auth.authorize_separate(paths.filter_token, _client_for_account(paths), paths.account,
                                   auth.FILTER_SCOPES, on_url)


def get_filter_service(account):
    paths = resolve(account)
    service = auth.get_separate_service(paths.filter_token, auth.FILTER_SCOPES)
    service.quota_limiter = gmail.account_limiter(paths.account)
    return service


def get_readonly_service(account):
    paths = readonly_account(account)
    os.makedirs(paths.root, mode=0o700, exist_ok=True)
    # The CLI is interactive. It never reads/refreshes the modify grant as a
    # Gmail service and can reauthorize only its separate readonly grant.
    try:
        service = auth.get_separate_service(paths.readonly_token, auth.READONLY_SCOPES)
    except auth.RefreshError:
        source = paths.readonly_token if auth.token_exists(paths.readonly_token) else paths.token
        auth.authorize_separate(paths.readonly_token, _client_for_account(paths, source), paths.account,
                                auth.READONLY_SCOPES)
        service = auth.get_separate_service(paths.readonly_token, auth.READONLY_SCOPES)
    service.quota_limiter = gmail.account_limiter(paths.account)
    return service


def readonly_account(account=None):
    """Resolve CSV accounts independently of the web application's modify grant."""
    names = set(list_accounts()) | set(list_pending())
    names.update(name for name in _folder_names() if auth.token_exists(AccountPaths(name).readonly_token))
    if account:
        account = str(account).strip().lower()
        if account not in names and (not EMAIL_RE.fullmatch(account) or not has_shared_client()):
            raise ValueError(t('err.unknown_account', account=repr(account)))
        return AccountPaths(account)
    if len(names) == 1:
        return AccountPaths(names.pop())
    if not names and has_shared_client():
        client = auth.load_client_config(auth.CREDENTIALS_PATH)
        return AccountPaths(auth.authorize_readonly_account(ACCOUNTS_DIR, client))
    raise ValueError(t('err.account_required') if not names else t('err.account_unspecified'))


def sign_in_plan(client_config=None, pending=None, reauth=False):
    """Hangi istemciyle, hangi hesap için giriş yapılacağı. Öncelik: girişi bekleyen klasör >
    yüklenen istemci dosyası > (varsa) ortak credentials.json. (istemci, beklenen adres) döner."""
    if pending:
        pending = str(pending).strip().lower()
        # reauth: token'ı geçersizleşmiş (süresi dolmuş / izni geri alınmış) mevcut hesap, kendi klasöründeki istemciyle yeniden girer
        renewable = reauth and pending in list_accounts() and os.path.exists(AccountPaths(pending).client)
        if reauth and pending in list_accounts() and not renewable and has_shared_client():
            return auth.validate_client_config(auth.load_client_config(auth.CREDENTIALS_PATH)), pending
        if pending not in list_pending() and not renewable:
            raise ValueError(t('err.no_pending_account', account=repr(pending)))
        return auth.validate_client_config(auth.load_client_config(AccountPaths(pending).client)), pending
    if client_config is not None:
        return auth.validate_client_config(client_config), None
    if has_shared_client():
        return auth.validate_client_config(auth.load_client_config(auth.CREDENTIALS_PATH)), None
    raise ValueError(t('err.client_file_needed'))


def add_account(client_config, expected_email=None, on_url=None):
    if expected_email in EXTRA_ACCOUNT_TOKENS:
        return auth.add_account(ACCOUNTS_DIR, client_config, expected_email, on_url,
                                token_path=EXTRA_ACCOUNT_TOKENS[expected_email])
    return auth.add_account(ACCOUNTS_DIR, client_config, expected_email, on_url)


def remove_token(paths):
    if paths.external_token:
        raise ValueError(t('err.env_account_remove', account=paths.account))
    # Disconnect all grants for this account. Its non-secret data stays intact.
    for token_path in (paths.filter_token, paths.readonly_token, paths.token):
        auth.remove_token(token_path)


def migrate_legacy_account():
    """Tek hesaplı sürümden kalan token.json ve veri dosyalarını hesabın klasörüne taşır.

    Hesabın adresi Gmail'den (getProfile) öğrenilir; ağ yoksa taşıma yapılmaz, sonra tekrar denenir.
    """
    if not auth.token_exists(LEGACY_TOKEN_PATH):
        return None
    account = auth.account_email(auth.get_service(LEGACY_TOKEN_PATH))
    paths = AccountPaths(account)
    os.makedirs(paths.root, mode=0o700, exist_ok=True)
    for old_name, new_name in LEGACY_DATA_FILES.items():
        source = os.path.join(BASE_DIR, old_name)
        if os.path.exists(source) and not os.path.exists(os.path.join(paths.root, new_name)):
            shutil.move(source, os.path.join(paths.root, new_name))
    if not auth.token_exists(paths.token):
        if keychain.has_reference(LEGACY_TOKEN_PATH):
            shutil.move(keychain.reference_path(LEGACY_TOKEN_PATH), keychain.reference_path(paths.token))
        if os.path.isfile(LEGACY_TOKEN_PATH):
            shutil.move(LEGACY_TOKEN_PATH, paths.token)
    adopt_shared_client(paths)
    return account


def _client_id(path, kind):
    try:
        data = auth.token_info(path) if kind == 'token' else auth.load_client_config(path)
    except (OSError, ValueError):
        return None
    return (data.get('installed') or {}).get('client_id') if kind == 'client' else data.get('client_id')


def adopt_shared_client(paths):
    """Ortak credentials.json bu hesabın token'ını üreten istemciyse onu hesabın klasörüne taşır.

    Böylece "ana" bir hesap kalmaz: istemci, ait olduğu hesabın yanında durur.
    """
    shared = auth.CREDENTIALS_PATH
    if not os.path.exists(shared) or os.path.exists(paths.client):
        return False
    if _client_id(shared, 'client') != _client_id(paths.token, 'token'):
        return False
    shutil.move(shared, paths.client)
    os.chmod(paths.client, 0o600)
    return True


# --- Hesabın gönderen listesi (CSV) ------------------------------------------

def load_saved_senders(paths):
    return load_csv(paths.csv) if os.path.exists(paths.csv) else {}


# CSV'yi oku-değiştir-yaz yapan işlemler (iki sekmeden silme, geri alma) birbirini ezmesin.
csv_lock = threading.Lock()


def save_senders(paths, senders):
    with csv_lock:
        save_to_csv(senders, filename=paths.csv)


def _save_scan_changes(paths, index, cache, affected):
    rows = load_saved_senders(paths)
    for address in affected:
        ids = index.get(address, [])
        if not ids:
            index.pop(address, None)
            rows.pop(address, None)
        elif all(cache.get(mid) for mid in ids):
            rows.update(summarize_cache(ids, cache))
        elif address in rows:
            rows[address]['mail_sayisi'] = len(ids)
    write_json(paths.scan_ids, index)
    write_json(paths.scan_cache, cache, compact=True)
    if os.path.exists(paths.csv):
        save_to_csv(rows, filename=paths.csv)


def apply_deleted_ids(paths, moved):
    if not moved:
        return
    if not os.path.exists(paths.scan_ids) and not os.path.exists(paths.scan_cache):
        return _subtract_legacy_counts(paths, moved)  # Legacy CSV without a message index
    with csv_lock:
        index = read_json(paths.scan_ids, {})
        cache = read_json(paths.scan_cache, {})
        missing = moved.keys() - index.keys()
        if missing:
            for mid, entry in cache.items():
                if entry and entry[0] in missing:
                    index.setdefault(entry[0], []).append(mid)
        for address, ids in moved.items():
            removed = set(ids)
            index[address] = [i for i in index.get(address, []) if i not in removed]
            for mid in removed:
                cache.pop(mid, None)
        _save_scan_changes(paths, index, cache, moved)


def restore_cached_ids(paths, entries, restored):
    with csv_lock:
        index = read_json(paths.scan_ids, {})
        cache = read_json(paths.scan_cache, {})
        affected = set()
        for mid, entry in entries.items():
            if mid in restored and entry:
                cache.setdefault(mid, entry)
                address = entry[0]
                affected.add(address)
                index.setdefault(address, []).append(mid)
        for address in affected:
            index[address] = list(dict.fromkeys(index[address]))
        _save_scan_changes(paths, index, cache, affected)


def _subtract_legacy_counts(paths, moved):
    with csv_lock:
        if not os.path.exists(paths.csv):
            return
        rows = load_saved_senders(paths)
        for address, ids in moved.items():
            if address in rows:
                rows[address]['mail_sayisi'] -= len(set(ids))
                if rows[address]['mail_sayisi'] <= 0:
                    del rows[address]
        save_to_csv(rows, filename=paths.csv)


def restore_senders(paths, rows, *, legacy_counts=False):
    """Eski CSV kayıtlarında geri alma öncesindeki toplamı geri yükler."""
    with csv_lock:
        if not os.path.exists(paths.csv):
            return
        senders = load_saved_senders(paths)
        for address, info in rows.items():
            if info and (address not in senders or legacy_counts):
                senders[address] = info
        save_to_csv(senders, filename=paths.csv)
