"""Uygulama içi araçlar: ayarlar sayfası, CSV dışa aktarma, veri klasörü/yedek, belgeler, dış bağlantılar.

Hepsi yerel sunucuda çalışır; böylece hem macOS penceresinde hem tarayıcıda aynı şekilde kullanılır.
"""
import datetime
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import webbrowser
import zipfile
from pathlib import PurePosixPath

from flask import Blueprint, abort, jsonify, render_template, request, send_from_directory

from . import accounts, auth, keychain, storage
from . import config
from .config import BASE_DIR
from .gmail import EMAIL_RE, quota
from .i18n import current_language, t

bp = Blueprint('tools', __name__)

# Kaynak klasörü: PyInstaller paketinde belgeler _MEIPASS içindedir.
RESOURCE_DIR = getattr(sys, '_MEIPASS', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HELP_PAGES = ['README', 'setup', 'features', 'configuration', 'architecture', 'development']
# Ayarlar sayfasından değiştirilebilen .env anahtarları (PORT/DEMO/hesap yolları dosyada elle kalır).
EDITABLE = ('LANGUAGE', 'DEFAULT_SCOPE', 'GMAIL_QUOTA_PER_MINUTE', 'COMPACT_FILES', 'CHECK_ON_OPEN', 'COUNT_ATTACHMENTS',
            'RUN_IN_BACKGROUND', 'BACKGROUND_CHECK_MINUTES')


def downloads_dir():
    return os.path.expanduser('~/Downloads')


def reveal(path):
    """macOS'ta dosyayı Finder'da gösterir; başka sistemde sessizce geçer."""
    if sys.platform == 'darwin':
        subprocess.run(['open', '-R', path], check=False)


def _json_error(message, status=400):
    return jsonify({'error': message}), status


# --- Ayarlar ------------------------------------------------------------------

def update_env_file(path, changes):
    """`.env` içinde yalnız verilen anahtarları değiştirir; yorumlar ve diğer satırlar korunur."""
    lines = []
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()
    remaining = dict(changes)
    for i, line in enumerate(lines):
        match = re.match(r'\s*([A-Z_][A-Z0-9_]*)\s*=', line)
        if match and match.group(1) in remaining:
            lines[i] = f'{match.group(1)}={remaining.pop(match.group(1))}'
    lines.extend(f'{key}={value}' for key, value in remaining.items())
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.replace(tmp, path)


def current_values():
    s = config.settings
    return {'LANGUAGE': s.language, 'DEFAULT_SCOPE': s.default_scope,
            'GMAIL_QUOTA_PER_MINUTE': str(s.quota_per_minute), 'COMPACT_FILES': '1' if s.compact_files else '0',
            'COUNT_ATTACHMENTS': '1' if s.count_attachments else '0',
            'CHECK_ON_OPEN': '1' if s.check_on_open else '0',
            'RUN_IN_BACKGROUND': '1' if s.run_in_background else '0',
            'BACKGROUND_CHECK_MINUTES': str(s.background_check_minutes)}


@bp.route('/settings')
def settings_page():
    return render_template('settings.html', values=current_values(), data_dir=BASE_DIR, env_path=config.ENV_PATH,
                           account_list=accounts.list_accounts())


@bp.route('/api/settings', methods=['POST'])
def api_settings():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_error(t('err.unexpected'))
    changes = {k: str(body[k]).strip() for k in EDITABLE if k in body}
    merged = {**config.read_env_file(config.ENV_PATH), **changes}
    try:
        candidate = config.Settings(merged)  # aynı doğrulama: hatalı değer ConfigError (ValueError) fırlatır
    except ValueError as e:
        return _json_error(str(e))
    update_env_file(config.ENV_PATH, changes)
    # Canlı uygula: yeniden başlatmak gerekmesin.
    s = config.settings
    s.language, s.default_scope = candidate.language, candidate.default_scope
    s.quota_per_minute, s.compact_files = candidate.quota_per_minute, candidate.compact_files
    s.count_attachments = candidate.count_attachments
    s.check_on_open = candidate.check_on_open
    s.run_in_background, s.background_check_minutes = candidate.run_in_background, candidate.background_check_minutes
    from . import web
    web.DEFAULT_SCOPE = candidate.default_scope
    storage.COMPACT = candidate.compact_files
    quota.units_per_minute = candidate.quota_per_minute
    return jsonify({'ok': True})


# --- Dışa aktarma ve yedek ----------------------------------------------------

# These files are account data and desktop OAuth client settings. Access and
# refresh tokens and Keychain references are never exported or imported.
BACKUP_ACCOUNT_FILES = {'credentials.json', 'senders.csv', 'last_action.json', 'scan_ids.json',
                        'scan_cache.json', 'activity_log.jsonl', 'subscriptions.json',
                        'notifications.json', 'protected.json', 'managed_filters.json',
                        'account_status.json', 'saved_views.json', 'insights_history.json'}
BACKUP_MAX_BYTES = 256 * 1024 * 1024
BACKUP_MAX_ENTRIES = 10000


def _demo_mode():
    from . import web
    return web.DEMO_MODE


def _backup_files():
    if not _demo_mode():
        if config.ENV_PATH and os.path.isfile(config.ENV_PATH) and not os.path.islink(config.ENV_PATH):
            # Only settings controlled by this application travel between machines.
            values = config.read_env_file(config.ENV_PATH)
            yield '.env', '\n'.join(f'{key}={values[key]}' for key in EDITABLE if key in values) + '\n'
        if os.path.isfile(auth.CREDENTIALS_PATH) and not os.path.islink(auth.CREDENTIALS_PATH):
            yield 'credentials.json', auth.CREDENTIALS_PATH
    for account in sorted(accounts._folder_names()):
        paths = accounts.AccountPaths(account)
        if not os.path.isdir(paths.root) or os.path.islink(paths.root):
            continue
        for name in sorted(BACKUP_ACCOUNT_FILES):
            path = os.path.join(paths.root, name)
            if os.path.isfile(path) and not os.path.islink(path):
                yield f'accounts/{account}/{name}', path


def _restore_target(filename):
    name = PurePosixPath(filename)
    if (name.is_absolute() or '..' in name.parts or '\\' in filename or
            filename.rstrip('/') != name.as_posix()):
        raise ValueError('Unsafe path in backup.')
    if name.parts == ('.env',):
        return config.ENV_PATH or None
    if name.parts == ('credentials.json',):
        return auth.CREDENTIALS_PATH
    if len(name.parts) == 3 and name.parts[0] == 'accounts':
        _, account, file = name.parts
        if account == account.lower() and EMAIL_RE.fullmatch(account) and file in BACKUP_ACCOUNT_FILES:
            root = accounts.AccountPaths(account).root
            if os.path.islink(root):
                raise ValueError('Unsafe account directory.')
            return os.path.join(root, file)
    return None


def _restore_backup(stream):
    restored = skipped = 0
    with zipfile.ZipFile(stream) as archive, tempfile.TemporaryDirectory() as stage:
        members = archive.infolist()
        if len(members) > BACKUP_MAX_ENTRIES or sum(i.file_size for i in members) > BACKUP_MAX_BYTES:
            raise ValueError('Backup is too large.')
        destinations = set()
        pending = []
        # Stage every accepted member before writing anything to live account files.
        for index, info in enumerate(members):
            target = _restore_target(info.filename)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode) or info.flag_bits & 1:
                raise ValueError('Unsupported entry in backup.')
            if info.is_dir():
                continue
            if not target:
                skipped += 1  # Legacy backups may contain tokens and unrelated files.
                continue
            if target in destinations:
                raise ValueError('Duplicate entry in backup.')
            destinations.add(target)
            if os.path.lexists(target):
                skipped += 1
                continue
            temporary = os.path.join(stage, str(index))
            with archive.open(info) as source, open(temporary, 'wb') as output:
                shutil.copyfileobj(source, output)
            if info.filename == '.env':
                settings = {key: value for key, value in config.read_env_file(temporary).items() if key in EDITABLE}
                config.Settings(settings)
                with open(temporary, 'w', encoding='utf-8') as output:
                    output.write('\n'.join(f'{key}={value}' for key, value in settings.items()) + '\n')
            elif info.filename.endswith('/credentials.json') or info.filename == 'credentials.json':
                auth.validate_client_config(auth.load_client_config(temporary))
            pending.append((temporary, target))
        for temporary, target in pending:
            folder = os.path.dirname(target) or '.'
            os.makedirs(folder, mode=0o700, exist_ok=True)
            partial = None
            try:
                with tempfile.NamedTemporaryFile(dir=folder, delete=False) as output, open(temporary, 'rb') as source:
                    partial = output.name
                    shutil.copyfileobj(source, output)
                # Atomic installation with no replacement, even if the account
                # changed while the archive was being staged.
                try:
                    os.link(partial, target)
                    restored += 1
                except FileExistsError:
                    skipped += 1
            finally:
                if partial:
                    os.unlink(partial)
    return restored, skipped

@bp.route('/api/export/csv', methods=['POST'])
def api_export_csv():
    body = request.get_json(silent=True) or {}
    try:
        paths = accounts.resolve(request.args.get('account') or body.get('account'))
    except ValueError as e:
        return _json_error(str(e))
    if not os.path.exists(paths.csv):
        return _json_error(t('tools.csv_missing'))
    stamp = datetime.date.today().strftime('%Y%m%d')
    target = os.path.join(downloads_dir(), f'senders-{paths.account}-{stamp}.csv')
    os.makedirs(downloads_dir(), exist_ok=True)
    with open(paths.csv, 'rb') as src, open(target, 'wb') as dst:
        dst.write(src.read())
    reveal(target)
    return jsonify({'path': target})


@bp.route('/api/data/open', methods=['POST'])
def api_data_open():
    os.makedirs(BASE_DIR, mode=0o700, exist_ok=True)
    if sys.platform == 'darwin':
        subprocess.run(['open', BASE_DIR], check=False)
    return jsonify({'path': BASE_DIR})


@bp.route('/api/data/backup', methods=['POST'])
def api_data_backup():
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    target = os.path.join(downloads_dir(), f'mail-sender-extractor-backup-{stamp}.zip')
    os.makedirs(downloads_dir(), exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as raw, zipfile.ZipFile(raw, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, source in _backup_files():
            if name == '.env':
                zf.writestr(name, source)
            else:
                zf.write(source, name)
    reveal(target)
    return jsonify({'path': target, 'tokens_included': False})


@bp.route('/api/data/restore', methods=['POST'])
def api_data_restore():
    if _demo_mode():
        return _json_error('Backup restore is unavailable in demo mode.')
    backup = request.files.get('backup')
    if not backup:
        return _json_error('Select a backup ZIP archive.')
    try:
        restored, skipped = _restore_backup(backup.stream)
    except (ValueError, zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
        return _json_error(str(e))
    return jsonify({'restored': restored, 'skipped': skipped, 'reauth_required': True})


@bp.route('/api/data/keychain', methods=['GET', 'POST'])
def api_data_keychain():
    if request.method == 'GET':
        items = []
        for account in sorted(accounts._folder_names() | set(accounts.EXTRA_ACCOUNT_TOKENS)):
            paths = accounts.AccountPaths(account)
            status = ('keychain' if keychain.has_reference(paths.token) else
                      'file' if os.path.isfile(paths.token) else 'missing')
            items.append({'account': account, 'status': status, 'external': paths.external_token,
                          'legacy_kept': status == 'keychain' and os.path.isfile(paths.token)})
        return jsonify({'available': keychain.available() and not _demo_mode(), 'accounts': items})
    if _demo_mode():
        return _json_error('Keychain migration is unavailable in demo mode.')
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get('confirmed') is not True or not isinstance(body.get('keep_legacy', True), bool):
        return _json_error('Confirm Keychain migration first.')
    try:
        paths = accounts.resolve(body.get('account'))
        kept = auth.migrate_token(paths.token, keep_legacy=body.get('keep_legacy', True))
        for token in (paths.readonly_token, paths.filter_token):
            if os.path.isfile(token):
                auth.migrate_token(token, keep_legacy=body.get('keep_legacy', True))
    except (ValueError, OSError) as e:
        return _json_error(str(e))
    return jsonify({'ok': True, 'status': 'keychain', 'legacy_kept': kept})


# --- Dış bağlantılar ----------------------------------------------------------

@bp.route('/api/open-url', methods=['POST'])
def api_open_url():
    """Pencere içinden tıklanan dış bağlantı varsayılan tarayıcıda açılır (pencere sitelere gitmesin)."""
    url = (request.get_json(silent=True) or {}).get('url', '')
    if not re.match(r'https?://', url or '', re.I):
        return _json_error(t('tools.url_invalid'))
    webbrowser.open(url)
    return jsonify({'ok': True})


# --- Belgeler -----------------------------------------------------------------

def _doc_dir():
    return os.path.join(RESOURCE_DIR, 'doc-tr' if current_language() == 'tr' else 'doc')


def _render_markdown(text):
    import markdown
    html = markdown.markdown(text, extensions=['tables', 'fenced_code', 'toc'])
    html = re.sub(r'(src=")(?:\.\./|doc/|doc-tr/)*screenshots/([^"]+)"', r'\1/help-img/\2"', html)

    def page_link(match):
        name = os.path.basename(match.group(1))[:-3]
        return f'href="/help/{name}{match.group(2)}"' if name in HELP_PAGES else match.group(0)

    return re.sub(r'href="(?!https?:|#|/)([^"#]*\.md)(#[^"]*)?"', page_link, html)


@bp.route('/help')
@bp.route('/help/<name>')
def help_page(name='README'):
    if name not in HELP_PAGES:
        abort(404)
    path = os.path.join(_doc_dir(), name + '.md')
    if not os.path.isfile(path):
        abort(404)
    with open(path, encoding='utf-8') as f:
        body = _render_markdown(f.read())
    return render_template('help.html', body=body, name=name, pages=HELP_PAGES)


@bp.route('/help-img/<path:filename>')
def help_image(filename):
    return send_from_directory(os.path.join(_doc_dir(), 'screenshots'), filename)


@bp.route('/api/login-item', methods=['GET', 'POST'])
def api_login_item():
    """Oturum açılışında başlatma (yalnız masaüstü uygulamasında anlamlı): GET durum, POST {"enabled": bool}."""
    from . import menubar
    from .i18n import current_language
    language = 'tr' if current_language() == 'tr' else 'en'
    if request.method == 'POST':
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get('enabled'), bool):
            return _json_error(t('err.unexpected'))
        error = menubar.set_login_item(body['enabled'])
        if error:
            return _json_error(menubar.TEXTS[language]['login_failed'].format(error=error))
    status, available = menubar.login_item_status(), menubar.login_item_available()
    return jsonify({'enabled': status == menubar.LOGIN_ENABLED, 'available': available,
                    'note': menubar.login_item_note(status, language, available)})
