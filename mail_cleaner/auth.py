"""Google OAuth girişi ve hesap başına token dosyaları."""
import json
import os
import tempfile
import threading

from google.auth.exceptions import RefreshError
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from .config import BASE_DIR
from .i18n import t
from . import keychain

SCOPES = ['https://www.googleapis.com/auth/gmail.modify']
READONLY_SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']
FILTER_SCOPES = ['https://www.googleapis.com/auth/gmail.settings.basic', 'openid',
                 'https://www.googleapis.com/auth/userinfo.email']

TOKEN_PATH = os.path.join(BASE_DIR, 'token.json')
CREDENTIALS_PATH = os.path.join(BASE_DIR, 'credentials.json')


# Aynı anda gelen iki istek iki ayrı giriş penceresi açmasın, token.json'a yarışarak yazmasın.
_auth_lock = threading.RLock()


def get_service(token_path=None):
    """token_path'teki hesap için Gmail servisi; yalnız ilk bağlantıda giriş penceresi açar."""
    with _auth_lock:
        return build('gmail', 'v1', credentials=_load_credentials(token_path or TOKEN_PATH))


def account_email(service):
    return service.users().getProfile(userId='me').execute()['emailAddress'].lower()


def _verified_identity(creds):
    # gmail.settings.basic cannot call users.getProfile. Verify the Google ID
    # token, including its signature, issuer, expiry and audience, instead.
    claims = id_token.verify_oauth2_token(creds.id_token, Request(), creds.client_id)
    if claims.get('email_verified') is not True or not claims.get('email'):
        raise ValueError('Google did not verify the account email.')
    return claims['email'].lower()


class WrongAccount(ValueError):
    pass


# Giriş sayfası tarayıcıda kendiliğinden açılmayabilir (varsayılan tarayıcı yok, sunucu arka planda);
# adres arayüzde tıklanabilir link olarak da gösterilsin diye yakalanır.
SIGN_IN_TIMEOUT_SECONDS = 300


class _ReportingFlow(InstalledAppFlow):
    on_url = None

    def authorization_url(self, **kwargs):
        url, state = super().authorization_url(**kwargs)
        if self.on_url:
            self.on_url(url)
        return url, state


def validate_client_config(config):
    """Google Cloud'dan indirilen istemci dosyası (client_secret_….json) Masaüstü uygulaması türünde olmalı."""
    if not isinstance(config, dict):
        raise ValueError(t('err.client_not_object'))
    if 'web' in config and 'installed' not in config:
        raise ValueError(t('err.client_is_web'))
    installed = config.get('installed')
    if not isinstance(installed, dict) or not installed.get('client_id') or not installed.get('client_secret'):
        raise ValueError(t('err.client_not_oauth'))
    return {'installed': installed}


def _account_flow(client_config, scopes, on_url=None, separate=False):
    flow = _ReportingFlow.from_client_config(client_config, scopes)
    flow.on_url = on_url
    kwargs = {'port': 0, 'prompt': 'select_account', 'timeout_seconds': SIGN_IN_TIMEOUT_SECONDS}
    if separate:
        kwargs.update(prompt='select_account consent', include_granted_scopes='false')
    try:
        return flow.run_local_server(**kwargs)
    except AttributeError:
        raise ValueError(t('err.signin_timeout')) from None


def add_account(accounts_dir, client_config, expected_email=None, on_url=None, token_path=None):
    """Verilen istemciyle Google'a giriş yapar; istemciyi ve token'ı <accounts_dir>/<adres>/ altına yazar, adresi döner.

    Her hesap kendi Google Cloud istemcisiyle bağlanır; ortak bir "ana" hesap yoktur.
    prompt=select_account: tarayıcıda açık olan hesap sessizce seçilmesin, kullanıcı hangisi olduğunu seçsin.
    expected_email verilirse (klasörü önceden hazırlanmış hesap) başka bir hesapla giriş reddedilir.
    """
    client_config = validate_client_config(client_config)
    with _auth_lock:
        creds = _account_flow(client_config, SCOPES, on_url)
        email = account_email(build('gmail', 'v1', credentials=creds))
        if expected_email and email != expected_email.lower():
            raise WrongAccount(t('err.wrong_account', email=email, expected=expected_email))
        folder = os.path.join(accounts_dir, email)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        _write_private(os.path.join(folder, 'credentials.json'), json.dumps(client_config, indent=2) + '\n')
        _save_token(creds, token_path or os.path.join(folder, 'token.json'))
    return email


def load_client_config(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _write_private(path, text):
    """İstemci sırrı ve token yalnız dosya sahibince okunabilsin (0600)."""
    path = os.fspath(path)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=os.path.dirname(path) or '.',
                                         delete=False) as stream:
            tmp = stream.name
            stream.write(text)
        os.replace(tmp, path)
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def _sign_in(**kwargs):
    """Tek hesaplı eski düzen için: kökteki credentials.json ile giriş."""
    if not os.path.exists(CREDENTIALS_PATH):
        raise FileNotFoundError(t('err.credentials_missing', path=CREDENTIALS_PATH))
    flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, SCOPES)
    return flow.run_local_server(port=0, **kwargs)


def _save_token(creds, token_path):
    text = json.dumps(json.loads(creds.to_json()), indent=2) + '\n'
    if keychain.has_reference(token_path) or (keychain.available() and not os.path.exists(token_path)):
        keychain.write(token_path, text)
    else:
        _write_private(token_path, text)


def token_exists(token_path):
    return keychain.has_reference(token_path) or os.path.isfile(token_path)


def token_info(token_path):
    if keychain.has_reference(token_path):
        return json.loads(keychain.read(token_path))
    return load_client_config(token_path)


def migrate_token(token_path, keep_legacy=True):
    """Explicit opt-in. Never overwrite or delete the source before Keychain success."""
    with _auth_lock:
        if not keychain.available():
            raise keychain.KeychainError('macOS Keychain is unavailable.')
        if not keychain.has_reference(token_path):
            with open(token_path, encoding='utf-8') as stream:
                text = stream.read()
            Credentials.from_authorized_user_info(json.loads(text))
            keychain.write(token_path, text)
        # Read back the authoritative item before optionally removing the legacy file.
        Credentials.from_authorized_user_info(token_info(token_path))
        if not keep_legacy and os.path.isfile(token_path):
            os.unlink(token_path)
        return os.path.isfile(token_path)


def remove_token(token_path):
    with _auth_lock:
        keychain.remove(token_path)
        if os.path.isfile(token_path):
            os.unlink(token_path)


def _scope_set(scopes):
    if isinstance(scopes, str):
        scopes = scopes.split()
    return {'https://www.googleapis.com/auth/userinfo.email' if s == 'email' else s for s in (scopes or [])}


def _require_exact_scopes(actual, requested):
    if _scope_set(actual) != _scope_set(requested):
        raise RefreshError('Unexpected Google OAuth permissions. Sign in again.')


def authorize_separate(token_path, client_config, expected_email, scopes, on_url=None):
    """Explicit, distinct grant. Refuse a different account or broader permissions."""
    with _auth_lock:
        creds, email = _separate_credentials(client_config, scopes, on_url)
        if email != expected_email.lower():
            raise WrongAccount(t('err.wrong_account', email=email, expected=expected_email))
        _save_token(creds, token_path)
        return email


def _separate_credentials(client_config, scopes, on_url):
    creds = _account_flow(validate_client_config(client_config), scopes, on_url, separate=True)
    _require_exact_scopes(creds.granted_scopes, scopes)
    if not creds.refresh_token:
        raise RefreshError('Google did not issue an offline token. Sign in again.')
    email = (_verified_identity(creds) if scopes == FILTER_SCOPES else
             account_email(build('gmail', 'v1', credentials=creds)))
    return creds, email


def authorize_readonly_account(accounts_dir, client_config):
    """First CSV-only sign-in with a shared desktop client, without a modify grant."""
    with _auth_lock:
        creds, email = _separate_credentials(client_config, READONLY_SCOPES, None)
        from .gmail import EMAIL_RE
        if not EMAIL_RE.fullmatch(email):
            raise ValueError('Google returned an invalid account email.')
        folder = os.path.join(accounts_dir, email)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        _save_token(creds, os.path.join(folder, 'readonly_token.json'))
        return email


def get_separate_service(token_path, scopes):
    with _auth_lock:
        return build('gmail', 'v1', credentials=_load_credentials(token_path, scopes, separate=True))


def _load_credentials(token_path, scopes=SCOPES, separate=False):
    creds = None
    had_token = token_exists(token_path)
    if had_token:
        if separate or keychain.has_reference(token_path):
            try:
                info = token_info(token_path)
            except (OSError, ValueError) as e:
                raise RefreshError('login required') from e
            if separate:
                _require_exact_scopes(info.get('scopes'), scopes)
            try:
                creds = Credentials.from_authorized_user_info(info, scopes)
            except (TypeError, ValueError) as e:
                raise RefreshError('login required') from e
        else:
            creds = Credentials.from_authorized_user_file(token_path, scopes)
    if not creds or not creds.valid:
        refreshed = False
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                if separate and creds.granted_scopes is not None:
                    _require_exact_scopes(creds.granted_scopes, scopes)
                refreshed = True
            except RefreshError:
                # Yenileme anahtarı geçersiz (süresi doldu ya da izin geri alındı): yeniden giriş gerekir.
                creds = None
        if not refreshed:
            if had_token or separate:
                # Arka plan işlemi giriş penceresi açamaz; arayüz "Yeniden giriş yap" önerir.
                raise RefreshError('login required')
            creds = _sign_in()
        _save_token(creds, token_path)
    return creds
