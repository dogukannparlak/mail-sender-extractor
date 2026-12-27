"""Flask uygulaması: sayfa ve JSON API. İş mantığı diğer modüllerde; burada istek doğrulama ve hata eşleme var."""
import os
import re
import threading
import time
import uuid
import secrets
from functools import wraps
from urllib.parse import urlparse

from flask import Flask, jsonify, request, render_template
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

from . import accounts, activity, mailbox, migrate, protected, state, subscriptions
from .config import settings
from .i18n import COOKIE_NAME, LANGUAGES, current_language, messages_for, t, tn, use_language
from .gmail import gmail_execute, quota
from .mailbox import extract_email
from .scanner import extract_senders, ScanCheckpoint
from . import insights, filters
from .storage import read_json, write_json
from .unsubscribe import find_unsubscribe_info
from . import auth, storage

auth.CREDENTIALS_PATH = settings.credentials_path
storage.COMPACT = settings.compact_files
quota.units_per_minute = settings.quota_per_minute
DEFAULT_SCOPE = settings.default_scope
DEMO_MODE = False

app = Flask(__name__)
CSRF_TOKEN = secrets.token_urlsafe(32)
app.jinja_env.globals['csrf_token'] = CSRF_TOKEN
from .tools import bp as tools_bp  # noqa: E402  (ayarlar, dışa aktarma, belgeler)
app.register_blueprint(tools_bp)
app.register_blueprint(insights.bp)
# İstekler küçük JSON'lar; en büyüğü yüklenen istemci dosyası (~1 KB).
app.config['MAX_CONTENT_LENGTH'] = 256 * 1024


def _page_paths():
    """Sayfaların hesabı: ?account=; yoksa ya da bilinmiyorsa ilk hesap. Hesap yoksa None."""
    wanted = (request.args.get('account') or '').strip().lower()
    if wanted in accounts.list_accounts():  # bağlantıdaki hesap etkin hesap olur; her sayfa aynı hesabı gösterir
        accounts.set_active(wanted)
    name = accounts.get_active()
    return accounts.AccountPaths(name) if name else None


@app.context_processor
def inject_context():
    """Her şablonda: çeviri işlevi ve dil. Alt sayfalarda ayrıca: menüdeki hesap, hesap listesi, okunmamış bildirim sayısı."""
    language = current_language()
    context = {'in_app': os.environ.get('MAIL_CLEANER_APP') == '1', 't': t, 'tn': tn, 'lang': language, 'languages': LANGUAGES, 'messages': messages_for(language)}
    if request.endpoint in ('subscriptions_page', 'notifications_page', 'log_page', 'tools.settings_page', 'tools.help_page', 'insights.page'):
        paths = _page_paths()
        context.update(page_account=paths.account if paths else None, account_list=accounts.list_accounts(),
                       unread_notifications=subscriptions.unread_count(paths) if paths else 0)
    if request.endpoint in ('combined', 'sender_detail'):
        active = accounts.get_active()
        paths = accounts.AccountPaths(active) if active else None
        context.update(unread_notifications=subscriptions.unread_count(paths) if paths else 0)
    if 'unread_notifications' in context:
        context['sidebar_accounts'] = mail_summary()
    return context


@app.after_request
def remember_language(response):
    """?lang=tr gibi bir istekle seçilen dil çerezde kalır (bağlantı paylaşılınca da, sayfa yenilenince de)."""
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'no-referrer'
    if response.mimetype in ('text/html', 'application/json'):
        response.headers['Cache-Control'] = 'no-store'
    chosen = request.args.get('lang')
    if chosen in LANGUAGES:
        response.set_cookie(COOKIE_NAME, chosen, max_age=365 * 24 * 3600, samesite='Lax')
    return response


@app.template_filter('link_label')
def link_label(url):
    """Uzun çıkış adresi yerine kısa etiket: https için alan adı, mailto için "e-posta · alan adı"."""
    if url.lower().startswith('mailto:'):
        address = url[7:].split('?')[0]
        return t('link.email_unsubscribe') + ' · ' + (address.rsplit('@', 1)[-1] if '@' in address else address)
    return urlparse(url).hostname or url


@app.template_filter('datetimeformat')
def datetimeformat(timestamp):
    return time.strftime(t('date.format'), time.localtime(timestamp))


ALLOWED_HOSTNAMES = {'localhost', '127.0.0.1', '[::1]'}


@app.before_request
def reject_foreign_host():
    """Uygulama yalnız bu bilgisayardaki tarayıcıdan kullanılsın.

    - Host kontrolü: DNS rebinding ile başka bir alan adından gelen istekleri reddeder.
    - POST'ta Sec-Fetch-Site / Origin: başka bir sitenin arka planda attığı istekleri (CSRF) reddeder.
    """
    hostname = re.sub(r':\d+$', '', request.host or '')
    if hostname not in ALLOWED_HOSTNAMES:
        return jsonify({'error': t('err.foreign_host')}), 403
    # Host doğru olsa da başka bir site no-cors POST atabilir (ör. /api/scan).
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        if request.path == '/api/data/restore':
            request.max_content_length = 64 * 1024 * 1024
        supplied = request.headers.get('X-CSRF-Token', '')
        if not secrets.compare_digest(supplied.encode(), CSRF_TOKEN.encode()):
            return jsonify({'error': t('err.foreign_site')}), 403
        if request.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none'):
            return jsonify({'error': t('err.foreign_site')}), 403
        origin = request.headers.get('Origin')
        if origin and origin != request.host_url.rstrip('/'):
            return jsonify({'error': t('err.foreign_site')}), 403


# --- Hata eşleme ve istek doğrulama ------------------------------------------

def _http_error_message(e):
    message = t('err.gmail_http', status=e.status_code, reason=e.reason)
    if e.status_code == 403:
        message += ' ' + t('err.gmail_scope_hint')
    return message


# Google OAuth uygulaması "Testing" durumundaysa yenileme anahtarı birkaç günde sona erebilir.
def login_expired_message():
    return t('err.login_expired')


def handle_errors(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except state.Busy as e:
            return jsonify({'error': str(e)}), 409
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
        except FileNotFoundError as e:
            return jsonify({'error': str(e)}), 500
        except HttpError as e:
            if e.status_code == 401:
                _mark_login_required()
            return jsonify({'error': _http_error_message(e)}), 502
        except RefreshError:
            _mark_login_required()
            return jsonify({'error': login_expired_message()}), 401
        except Exception:
            app.logger.exception('Unexpected error')
            return jsonify({'error': t('err.unexpected')}), 500
    return wrapper


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _current_paths(body=None):
    """İstekteki hesap: GET'te ?account=, POST'ta gövdedeki account alanı."""
    body = body if body is not None else _json_body()
    return accounts.resolve(request.args.get('account') or body.get('account'))


def _mark_login_required():
    try:
        paths = _current_paths()
    except ValueError:
        return
    state.record_check(paths.account, reauth=True)


def _validated_senders(body):
    senders = (body or {}).get('senders')
    if not isinstance(senders, list):
        raise ValueError(t('err.senders_list_required'))
    return senders


def _validated_scope(body):
    scope = body.get('scope', 'inbox')
    if scope not in mailbox.SCOPE_QUERIES:
        raise ValueError(t('err.scope_invalid'))
    return scope


def _senders_payload(senders):
    """{adres: {'ad', 'mail_sayisi', ...}} sözlüğünden frontend'in beklediği düz listeyi üretir.

    `gonderen` alanı adrestir; API'ye geri gönderilen kimlik budur.
    """
    gonderenler = [
        {'gonderen': address, **info}
        for address, info in sorted(senders.items(), key=lambda kv: -kv[1]['mail_sayisi'])
    ]
    return {
        'toplam_mail_sayisi': sum(g['mail_sayisi'] for g in gonderenler),
        'gonderenler': gonderenler,
    }


# --- Sayfa ve hesaplar -------------------------------------------------------

@app.route('/')
def index():
    return render_template('index.html', demo=DEMO_MODE, default_scope=DEFAULT_SCOPE, check_on_open=settings.check_on_open)


@app.route('/api/accounts')
@handle_errors
def api_accounts():
    migrated = accounts.migrate_legacy_account()
    return jsonify({'accounts': accounts.list_accounts(), 'active': accounts.get_active(), 'pending': accounts.list_pending(),
                    'shared_client': accounts.has_shared_client(), 'migrated': migrated, 'demo': DEMO_MODE})


@app.route('/api/active-account')
@handle_errors
def api_active_account():
    return jsonify({'active': accounts.get_active()})


@app.route('/api/active-account', methods=['POST'])
@handle_errors
def api_set_active_account():
    return jsonify({'active': accounts.set_active(_json_body().get('account'))})


# Google girişi tarayıcıda yapılır ve dakikalar sürebilir; arka planda bekler, arayüz durumu sorar.
_signin_lock = threading.Lock()
_signin = {'state': 'idle', 'url': None, 'account': None, 'expected': None, 'error': None}


def _signin_snapshot():
    with _signin_lock:
        return dict(_signin)


def _run_sign_in(client_config, expected, lang=None):
    with use_language(lang or current_language()):
        _sign_in(client_config, expected)


def _sign_in(client_config, expected):
    def on_url(url):
        with _signin_lock:
            _signin['url'] = url
    try:
        if client_config is None and expected:
            accounts.authorize_filters(expected, on_url=on_url)
            account = expected
        else:
            account = accounts.add_account(client_config, expected, on_url)
        state.forget_check(account)
        activity.record(accounts.AccountPaths(account), 'hesap_eklendi')
        with _signin_lock:
            _signin.update(state='done', account=account)
    except ValueError as e:
        with _signin_lock:
            _signin.update(state='error', error=str(e))
    except HttpError as e:
        # Sık görülen: projede Gmail API açılmamış (403 accessNotConfigured).
        message = _http_error_message(e)
        if 'accessNotConfigured' in str(e.content) or 'has not been used' in str(e.content):
            message = t('err.gmail_api_disabled')
        with _signin_lock:
            _signin.update(state='error', error=message)
    except Exception:
        app.logger.exception('Google sign-in error')
        with _signin_lock:
            _signin.update(state='error', error=t('err.signin_failed'))


@app.route('/api/accounts/add', methods=['POST'])
@handle_errors
def api_accounts_add():
    if DEMO_MODE:
        raise ValueError(t('err.demo_no_accounts'))
    body = _json_body()
    client = body.get('client')
    if client is not None and not isinstance(client, dict):
        raise ValueError(t('err.client_must_be_object'))
    if body.get('authorize_filters') is True:
        client_config, expected = None, _current_paths(body).account
    else:
        client_config, expected = accounts.sign_in_plan(client_config=client, pending=body.get('pending'),
                                                       reauth=body.get('reauth') is True)
    with _signin_lock:
        if _signin['state'] == 'waiting':
            raise state.Busy(t('err.signin_waiting'))
        _signin.update(state='waiting', url=None, account=None, expected=expected, error=None)
    threading.Thread(target=_run_sign_in, args=(client_config, expected, current_language()), daemon=True).start()
    return jsonify(_signin_snapshot()), 202


@app.route('/api/accounts/add/status')
@handle_errors
def api_accounts_add_status():
    return jsonify(_signin_snapshot())


@app.route('/api/accounts/remove', methods=['POST'])
@handle_errors
def api_accounts_remove():
    """Hesabın token'ını siler; taranan liste ve geri alma kaydı klasörde kalır (yeniden eklenince döner)."""
    paths = _current_paths()
    with state.mutation(paths.account):
        accounts.remove_token(paths)
        state.forget_check(paths.account)
    activity.record(paths, 'hesap_cikarildi')
    mailbox.clear_verify_cache(paths.account)
    return jsonify({'removed': paths.account, 'accounts': accounts.list_accounts()})


@app.route('/api/senders')
@handle_errors
def api_senders():
    paths = _current_paths()
    payload = _senders_payload(accounts.load_saved_senders(paths))
    # Çıkış bağlantısı okunabilen göndericiler: arayüz "Abonelikten çık"ı yalnız onlarda sunar.
    linked = {r['adres'] for r in subscriptions.rows(paths, read_json(paths.scan_cache, {}), only_links=True)}
    exited = subscriptions.exited_addresses(paths)
    links = subscriptions.exit_links(paths)
    last_mail, first_mail = {}, {}  # gönderen başına en yeni / en eski mailin tarihi (ms); tarama önbelleğinden
    for entry in read_json(paths.scan_cache, {}).values():
        if entry and len(entry) > 4 and entry[4]:
            if entry[4] > last_mail.get(entry[0], 0):
                last_mail[entry[0]] = entry[4]
            if entry[4] < first_mail.get(entry[0], float('inf')):
                first_mail[entry[0]] = entry[4]
    for sender in payload['gonderenler']:
        if sender['gonderen'] in last_mail:
            sender['son_mail'] = last_mail[sender['gonderen']]
            sender['ilk_mail'] = first_mail[sender['gonderen']]
        if sender['gonderen'] in links:
            sender['cikis_sonucu'] = links[sender['gonderen']]
        sender['baglanti'] = sender['gonderen'] in linked
        sender['cikildi'] = sender['gonderen'] in exited
    return jsonify(payload)


# --- Tarama ------------------------------------------------------------------

def _run_scan(service, paths, full=False, lang=None):
    with use_language(lang or current_language()):
        _scan(service, paths, full)


class ScanCancelled(Exception):
    """Kullanıcı taramayı iptal etti."""


def _scan(service, paths, full):
    account = paths.account
    checkpoint = None
    try:
        scan_ids = {}
        checkpoint = ScanCheckpoint(paths.scan_cache, full)
        cache = checkpoint.cache
        known = set(cache)
        started = time.time()
        def progress(done, total):
            state.update_scan(account, processed=done, total=total)
            checkpoint.save()
            if state.cancel_requested(account):
                raise ScanCancelled

        options = {'attachments': True} if settings.count_attachments else {}
        senders = extract_senders(service, progress=progress, id_index=scan_ids, cache=cache, **options)
        accounts.save_senders(paths, senders)
        write_json(paths.scan_ids, scan_ids)
        write_json(paths.scan_cache, cache, compact=True)
        checkpoint.finish()
        checkpoint = None
        try:
            insights.observe(paths, cache)
        except Exception:
            app.logger.exception('Could not update insights')
        mailbox.clear_verify_cache(account)
        state.update_scan(account, error=None)
        try:
            subscriptions.after_scan(paths, cache)
        except Exception:  # bildirim üretilemese de tarama sonucu kaydedilmiş kalsın
            app.logger.exception('Post-scan subscription check failed')
        activity.record(paths, 'tarama', tam=full, mail=sum(len(v) for v in scan_ids.values()),
                        yeni_okunan=len(set(cache) - known), gonderen=len(senders),
                        sure_sn=round(time.time() - started))
    except ScanCancelled:
        # Yarım kalan sonuç kaydedilmez. Artımlı taramada o ana kadar okunan başlıklar önbellekte kalır (sonraki tarama
        # kaldığı yerden sürer); tam taramada önbellek boş başlar, yarım hâli iyi önbelleğin yerine yazılmaz.
        if not full and state.snapshot(account)['processed'] > 0:
            write_json(paths.scan_cache, cache, compact=True)
        state.update_scan(account, cancelled=True)
        activity.record(paths, 'tarama', tam=full, iptal=True)
    except HttpError as e:
        if e.status_code == 401:
            state.record_check(account, reauth=True)
        state.update_scan(account, error=_http_error_message(e))
        activity.record(paths, 'tarama', tam=full, hata=_http_error_message(e))
    except RefreshError:
        state.record_check(account, reauth=True)
        state.update_scan(account, error=login_expired_message())
        activity.record(paths, 'tarama', tam=full, hata=login_expired_message())
    except Exception:
        app.logger.exception('Scan failed')
        state.update_scan(account, error=t('err.scan_unexpected'))
        activity.record(paths, 'tarama', tam=full, hata=t('err.unexpected_short'))
    finally:
        if checkpoint:
            try:
                checkpoint.save(force=True)
            except OSError:
                app.logger.exception('Could not save scan checkpoint')
        state.update_scan(account, running=False, finished_at=time.time())


def _start_scan(paths, full):
    """Hesabın taramasını arka planda başlatır; başlatılamazsa (hata metni, durum) döner, başlarsa (None, durum)."""
    error, scan = state.start_scan(paths.account, time.time())
    if error:
        return error, scan
    try:
        service = accounts.get_service(paths.account)  # giriş/kimlik hataları isteğin kendisinde dönsün
    except RefreshError:
        state.record_check(paths.account, reauth=True)
        state.update_scan(paths.account, running=False)
        raise
    except Exception:
        state.update_scan(paths.account, running=False)
        raise
    threading.Thread(target=_run_scan, args=(service, paths, full, current_language()), daemon=True).start()
    return None, state.snapshot(paths.account)


@app.route('/api/scan', methods=['POST'])
@handle_errors
def api_scan():
    paths = _current_paths()
    full = _json_body().get('full') is True  # true: önbelleği yok say, bütün mailleri yeniden oku
    error, scan = _start_scan(paths, full)
    if error:
        return jsonify({'error': error, **scan}), 409
    return jsonify(scan), 202


def _scan_targets(body):
    available = accounts.list_accounts()
    if 'accounts' not in body:
        return available
    requested = body['accounts']
    if not isinstance(requested, list) or not requested or any(
            not isinstance(name, str) or name not in available for name in requested):
        raise ValueError(t('err.scan_targets'))
    return list(dict.fromkeys(requested))


@app.route('/api/scan/all', methods=['POST'])
@handle_errors
def api_scan_all():
    """Bütün hesapları aynı anda tarar. Gmail kotası hesap başına olduğundan toplam süre en yavaş hesabınki kadardır."""
    body = _json_body()
    full = body.get('full') is True
    names = _scan_targets(body)
    results = []
    for name in names:
        try:
            error, scan = _start_scan(accounts.AccountPaths(name), full)
        except Exception as e:  # bir hesabın girişi bozuksa diğerleri yine taransın
            error, scan = (login_expired_message() if isinstance(e, RefreshError) else str(e) or type(e).__name__), {}
        # already_running: arayüz bu hesabı zaten süren tarama olarak izlesin (metne bakmadan)
        results.append({'account': name, 'started': error is None, 'error': error,
                        'already_running': error is not None and scan.get('running') is True})
    return jsonify({'accounts': results}), 202


def mail_summary():
    rows = []
    for name in accounts.list_accounts():
        rows.append(state.check_snapshot(name))
    for name in accounts.signed_out():
        rows.append({'account': name, 'signed_out': True})
    return rows


@app.get('/api/mail-summary')
def api_mail_summary():
    from .menubar import unread_total
    rows = mail_summary()
    return jsonify(accounts=rows, unread=unread_total(rows),
                   partial=any('unread' not in row and not row.get('signed_out') for row in rows))


@app.get('/combined')
def combined():
    names = accounts.list_accounts()
    rows = {}
    unscanned = []
    for name in names:
        paths = accounts.AccountPaths(name)
        if not os.path.exists(paths.csv):
            unscanned.append(name)
        for address, info in accounts.load_saved_senders(paths).items():
            row = rows.setdefault(address.lower(), {'address': address, 'total': 0, 'counts': {}})
            row['total'] += info['mail_sayisi']
            row['counts'][name] = row['counts'].get(name, 0) + info['mail_sayisi']
    return render_template('combined.html', names=names, unscanned=unscanned,
                           rows=sorted(rows.values(), key=lambda row: -row['total']))


@app.route('/api/scan/cancel', methods=['POST'])
@handle_errors
def api_scan_cancel():
    return jsonify({'cancelling': state.request_cancel(_current_paths().account)})


@app.route('/api/scan/cancel/all', methods=['POST'])
@handle_errors
def api_scan_cancel_all():
    return jsonify({'cancelling': [name for name in _scan_targets(_json_body()) if state.request_cancel(name)]})


def _check_account(name, lang):
    """Gelen kutusunun okunmamış ileti sayısını Gmail etiketinden alır."""
    with use_language(lang):
        result = {'account': name, 'error': None}
        try:
            service = accounts.get_service(name)
            label = gmail_execute(service.users().labels().get(
                userId='me', id='INBOX', fields='messagesUnread'), 'labels.get', service)
            return {**result, 'unread': label['messagesUnread']}
        except HttpError as e:
            return {**result, 'error': _http_error_message(e), 'reauth': e.status_code == 401}
        except RefreshError:
            return {**result, 'error': login_expired_message(), 'reauth': True}
        except Exception as e:
            app.logger.exception('Check failed')
            return {**result, 'error': str(e) or type(e).__name__}


@app.route('/api/scan/check', methods=['POST'])
@handle_errors
def api_scan_check():
    return jsonify({'accounts': check_all(current_language())})


def check_all(lang):
    from concurrent.futures import ThreadPoolExecutor
    names = accounts.list_accounts()
    started = time.time()
    with ThreadPoolExecutor(max_workers=max(1, len(names))) as pool:
        results = list(pool.map(lambda n: _check_account(n, lang), names))
    for result in results:
        state.record_check(**result, started=started)
    return results


@app.route('/api/scan/status/all')
@handle_errors
def api_scan_status_all():
    return jsonify({'accounts': [{'account': name, **state.snapshot(name)} for name in accounts.list_accounts()]})


@app.route('/api/scan/status')
@handle_errors
def api_scan_status():
    return jsonify(state.snapshot(_current_paths().account))


# --- İşlem günlüğü -----------------------------------------------------------

@app.route('/activity-log')
def log_page():
    paths = _page_paths()
    summary = activity.monthly_summary(paths, subscriptions.exit_times(paths)) if paths else []
    return render_template('activity_log.html', events=activity.recent(paths) if paths else [], summary=summary)


# --- Abonelikler ve bildirimler ----------------------------------------------

@app.route('/subscriptions')
def subscriptions_page():
    paths = _page_paths()
    cache = read_json(paths.scan_cache, {}) if paths else {}
    if paths:
        subscriptions.backfill_from_history(paths)  # eski çıkışların ad/kategori/silinen mail bilgisini günlükten doldurur
    rows = subscriptions.rows(paths, cache, only_links=True, include_exited=True) if paths else []
    without_links = len(subscriptions.rows(paths, cache)) - len(rows) if paths else 0
    if paths:
        guarded = protected.load_protected(paths)
        links = subscriptions.exit_links(paths)
        for r in rows:
            r['korunan'] = protected.is_protected(r['adres'], guarded)
            r['cikis_hatasi'] = None if r['cikis'] else links.get(r['adres'], {}).get('basarisiz')
            r['gmail_url'] = subscriptions.gmail_url(paths.account, r['son_id']) if r['son_id'] else ''
    return render_template('subscriptions.html', rows=rows, without_links=without_links,
                           scanned=bool(paths and os.path.exists(paths.scan_cache)))


@app.route('/notifications')
def notifications_page():
    paths = _page_paths()
    return render_template('notifications.html', notifications=subscriptions.all_notifications(paths) if paths else [])


@app.route('/api/notifications/unread')
@handle_errors
def api_notifications_unread():
    return jsonify({'unread': subscriptions.unread_count(_current_paths())})


@app.route('/api/notifications/read', methods=['POST'])
@handle_errors
def api_notifications_read():
    body = _json_body()
    ids = body.get('ids')
    if ids is not None and not (isinstance(ids, list) and all(isinstance(i, str) for i in ids)):
        raise ValueError(t('err.unexpected'))
    read = body.get('read', True) is not False  # read:false → okunmadı yap
    return jsonify({'unread': subscriptions.set_read(_current_paths(body), ids, read)})


@app.route('/api/subscriptions/mark', methods=['POST'])
@handle_errors
def api_subscriptions_mark():
    body = _json_body()
    paths = _current_paths(body)
    address = extract_email(str(body.get('sender', '')))
    subscriptions.mark(paths, address.lower(), body.get('unsubscribed') is True)
    unsubscribed = body.get('unsubscribed') is True
    return jsonify({'sender': address.lower(), 'unsubscribed': unsubscribed,
                    'when': datetimeformat(time.time()) + ' · ' + t('method.manual') if unsubscribed else ''})


# --- Korunanlar --------------------------------------------------------------

@app.route('/api/subscriptions/recover', methods=['POST'])
@handle_errors
def api_subscriptions_recover():
    paths = _current_paths(_json_body())
    service = accounts.get_service(paths.account)
    found, missing = subscriptions.recover_from_gmail(paths, service)
    activity.record(paths, 'bilgi_kurtarma', bulunan=found, bulunamayan=missing)
    return jsonify({'found': found, 'missing': missing})


@app.route('/api/protected')
@handle_errors
def api_protected():
    return jsonify(protected.load_protected(_current_paths()))


@app.route('/api/protected', methods=['POST'])
@handle_errors
def api_protected_update():
    body = _json_body()
    paths = _current_paths(body)
    with state.mutation(paths.account):
        if body.get('protected', True):
            filters.check_protection_change(paths, body.get('value'))
        result = protected.set_protected(paths, body.get('value'), body.get('protected', True))
    mailbox.clear_verify_cache(paths.account)
    return jsonify(result)


# --- Sayma, taşıma, geri alma, önizleme, abonelik ----------------------------

def _senders_request():
    """Gönderen listesi alan isteklerin ortak doğrulaması: hesap, gönderenler, adresler."""
    body = _json_body()
    paths = _current_paths(body)
    senders = _validated_senders(body)
    # Hepsini önce doğrula: geçersiz bir adres yüzünden işlem yarıda kalmasın.
    emails = [extract_email(sender) for sender in senders]
    return body, paths, senders, emails


@app.route('/api/count', methods=['POST'])
@handle_errors
def api_count():
    body, paths, senders, emails = _senders_request()
    return jsonify(mailbox.count(paths, senders, emails, _validated_scope(body),
                                 action=body.get('action', 'delete'), label_id=body.get('label_id')))


def _mutation_response(paths, kind, operation):
    account = paths.account
    if _json_body().get('background') is not True:
        with state.mutation(account):
            return jsonify(operation(None))

    lang = current_language()
    job = dict(id=uuid.uuid4().hex, kind=kind, running=True, processed=0, total=0)
    state.reserve_mutation(account)
    with state.lock:
        state.jobs[account] = dict(job)

    def progress(done, total):
        state.update_job(account, processed=done, total=total)

    def work():
        with use_language(lang):
            result, error = None, None
            try:
                result = operation(progress)
            except RefreshError:
                state.record_check(account, reauth=True)
                error = login_expired_message()
            except HttpError as exc:
                if exc.status_code == 401:
                    state.record_check(account, reauth=True)
                error = _http_error_message(exc)
            except ValueError as exc:
                error = str(exc)
            except Exception:
                app.logger.exception('Mailbox job failed')
                error = t('err.unexpected')
            finally:
                state.update_job(account, running=False, result=result, error=error)

    try:
        threading.Thread(target=work, daemon=False).start()
    except Exception:
        state.update_job(account, running=False, error=t('err.unexpected'))
        raise
    return jsonify(job), 202


@app.get('/api/mutation/status')
@handle_errors
def mutation_status():
    return jsonify(state.job_snapshot(_current_paths().account))


@app.route('/api/delete', methods=['POST'])
@handle_errors
def api_delete():
    body, paths, senders, emails = _senders_request()
    scope = _validated_scope(body)
    protected.reject_protected(paths, emails)

    def operation(progress):
        try:
            protected.reject_protected(paths, emails)
            result = mailbox.delete_senders(paths, senders, emails, scope, progress, body.get('confirm_token'))
        except Exception as e:
            activity.record(paths, 'silme', kapsam=scope, gonderenler=emails, hata=str(e) or type(e).__name__)
            raise
        activity.record(paths, 'silme', kapsam=scope, toplam=result['total_deleted'],
                        gonderenler={d['email']: d['deleted'] for d in result['details']})
        return result

    return _mutation_response(paths, 'delete', operation)


@app.route('/api/undo')
@handle_errors
def api_undo_info():
    return jsonify(mailbox.undo_info(_current_paths()))


@app.route('/api/undo', methods=['POST'])
@handle_errors
def api_undo():
    paths = _current_paths()
    expected = _json_body().get('id')

    def operation(progress):
        if expected is not None:
            history = mailbox.undo_history(paths)
            if not history or history[0]['id'] != expected:
                raise ValueError(t('job.lost'))
        result = mailbox.undo_last(paths, progress)
        activity.record(paths, 'geri_alma', action=result.get('action', 'delete'), geri_alinan=result['restored'], bulunamayan=result['missing'],
                        gonderenler=result['senders'])
        return result

    return _mutation_response(paths, 'undo', operation)


@app.get('/detail')
def sender_detail():
    return render_template('detail.html')


@app.route('/api/preview', methods=['POST'])
@handle_errors
def api_preview():
    body = _json_body()
    paths = _current_paths(body)
    sender = body.get('sender')
    if not isinstance(sender, str) or not sender.strip():
        raise ValueError(t('err.sender_text_required'))
    scope = _validated_scope(body)
    return jsonify(mailbox.preview(paths, sender, extract_email(sender), scope))


@app.route('/api/unsubscribe', methods=['POST'])
@handle_errors
def api_unsubscribe():
    body, paths, senders, emails = _senders_request()
    confirm_one_click = body.get('confirm_one_click') is True
    protected.reject_protected(paths, emails)
    service = accounts.get_service(paths.account)
    results = [{'sender': sender, 'email': email, **find_unsubscribe_info(service, email, confirm_one_click)}
               for sender, email in zip(senders, emails)]
    if confirm_one_click:
        for r in results:
            if r['status'] == 'done':
                subscriptions.mark(paths, r['email'], True, how='auto')
    # Onay beklerken tek tıkla çıkış da önce bağlantı olarak gösterilir (onaylanmazsa bağlantı kalır).
    now = time.time()
    subscriptions.remember_exit_links(paths, {
        r['email']: {'status': 'manual_link' if r['status'] == 'one_click_available' else r['status'], 'url': r['url'],
                     **({'basarisiz': now} if r.get('one_click_failed') else {})}
        for r in results if r['status'] in ('manual_link', 'manual_mailto', 'one_click_available')})
    activity.record(paths, 'abonelik', onayli=confirm_one_click,
                    sonuclar={r['email']: r['status'] for r in results})
    return jsonify({'results': results})


@app.route('/api/views', methods=['GET', 'POST'])
@handle_errors
def saved_views():
    paths = _current_paths()
    path = os.path.join(paths.root, 'saved_views.json')
    if request.method == 'GET':
        return jsonify(views=read_json(path, {}))
    body = _json_body()
    name, values = body.get('name'), body.get('values')
    if not isinstance(name, str) or not name.strip() or len(name) > 80 or name in ('__proto__', 'constructor'):
        raise ValueError(t('desk.name'))
    with state.mutation(paths.account):
        views = read_json(path, {})
        if body.get('remove') is True:
            views.pop(name, None)
        elif isinstance(values, dict) and len(str(values)) < 4096 and (name in views or len(views) < 100):
            views[name] = values
        else:
            raise ValueError(t('desk.saved'))
        write_json(path, views)
    return jsonify(views=views)


from .actions import bp as actions_bp  # noqa: E402
app.register_blueprint(actions_bp)


def main():
    if not settings.demo:
        for old, new in migrate.run():
            print(t('migrate.moved', old=old, new=new))
    if settings.demo:
        from . import demo
        demo.enable()
    app.run(debug=settings.flask_debug, port=settings.port, threaded=True)
