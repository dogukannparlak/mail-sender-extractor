"""macOS Keychain token storage with a non-secret local reference per token.

The reference is deliberately independent of the filesystem path, so moving an
account directory within the same macOS user account preserves its identity.
"""
import json
import os
import re
import sys
import tempfile
import uuid

try:
    import Security
    from Foundation import NSData
except ImportError:
    Security = None
    NSData = None

SERVICE = 'io.github.dogukannparlak.mail-sender-extractor.oauth'


class KeychainError(ValueError):
    pass


def available():
    return sys.platform == 'darwin' and Security is not None


def reference_path(token_path):
    return os.fspath(token_path) + '.keychain'


def has_reference(token_path):
    return os.path.isfile(reference_path(token_path))


def _reference(token_path):
    try:
        with open(reference_path(token_path), encoding='utf-8') as stream:
            reference = json.load(stream)['id']
        if not isinstance(reference, str) or not re.fullmatch(r'[0-9a-f]{32}', reference):
            raise ValueError
        return reference
    except (OSError, KeyError, TypeError, ValueError) as e:
        raise KeychainError('Invalid Keychain reference. Sign in again.') from e


def _query(reference):
    if not available():
        raise KeychainError('macOS Keychain is unavailable. Sign in again on this device.')
    return {Security.kSecClass: Security.kSecClassGenericPassword,
            Security.kSecAttrService: SERVICE,
            Security.kSecAttrAccount: reference}


def _check(status):
    if status != Security.errSecSuccess:
        raise KeychainError(f'Keychain operation failed (OSStatus {status}).')


def read(token_path):
    query = _query(_reference(token_path))
    query[Security.kSecReturnData] = True
    status, value = Security.SecItemCopyMatching(query, None)
    if status == Security.errSecItemNotFound:
        raise KeychainError('Keychain token missing. Sign in again.')
    _check(status)
    return bytes(value).decode('utf-8')


def _remove_reference(reference):
    status = Security.SecItemDelete(_query(reference))
    if status != Security.errSecItemNotFound:
        _check(status)


def write(token_path, text):
    """Update a referenced item or add one, then persist only its random ID."""
    existing = has_reference(token_path)
    damaged = False
    # A damaged reference requires explicit sign-in to recover. Ordinary reads
    # fail closed and cannot fall through to a retained legacy file.
    try:
        reference = _reference(token_path) if existing else uuid.uuid4().hex
    except KeychainError:
        existing = False
        damaged = True
        reference = uuid.uuid4().hex
    query = _query(reference)
    encoded = text.encode('utf-8')
    # The Security framework expects CFData. NSData is its toll-free bridge.
    value = NSData.dataWithBytes_length_(encoded, len(encoded)) if NSData is not None else encoded
    payload = {Security.kSecValueData: value}
    if existing:
        status = Security.SecItemUpdate(query, payload)
        if status != Security.errSecItemNotFound:
            _check(status)
            return
    status, _ = Security.SecItemAdd({**query, **payload}, None)
    _check(status)
    if existing:
        return  # Recreated a missing item at the recorded ID.
    marker = reference_path(token_path)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=os.path.dirname(marker) or '.',
                                         delete=False) as stream:
            tmp = stream.name
            json.dump({'id': reference}, stream)
        if damaged:
            os.replace(tmp, marker)
        else:
            try:
                os.link(tmp, marker)
            except FileExistsError:
                # Another process finished its first sign-in while this item
                # was being created. Keep its reference and update that item.
                _remove_reference(reference)
                write(token_path, text)
    except (OSError, KeychainError):
        _remove_reference(reference)
        raise
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def remove(token_path):
    if has_reference(token_path):
        _remove_reference(_reference(token_path))
        os.unlink(reference_path(token_path))
