"""Abonelikten çıkma: List-Unsubscribe başlığı ve tek tıkla çıkış (RFC 8058)."""
import ipaddress
import re
import socket
from urllib.parse import urlparse

import requests
from urllib3 import HTTPSConnectionPool, Timeout
from urllib3.exceptions import HTTPError, LocationParseError
from urllib3.util import parse_url

from .gmail import fetch_metadata, from_address, gmail_execute, message_headers
from .mailbox import from_query

# Bir gönderenin en yeni maili çoğu zaman işlemsel (sipariş/onay) olur ve
# List-Unsubscribe başlığı taşımaz; bülten mailleri birkaç mail geride olabilir.
# Bu yüzden tek mail yerine en yeni birkaç maile bakıyoruz.
UNSUBSCRIBE_SCAN_LIMIT = 15


def _first_unsubscribe_headers(service, email, ids):
    """En yeniden eskiye, From'u bu adres olan ve List-Unsubscribe taşıyan ilk mailin başlıkları."""
    fetched = dict(fetch_metadata(service, ids, ['From', 'List-Unsubscribe', 'List-Unsubscribe-Post']))
    for msg_id in ids:
        msg = fetched.get(msg_id)
        headers = message_headers(msg)
        # Başka bir gönderenin (adı bu adrese benzeyen) mailindeki link kullanılmasın.
        if headers.get('list-unsubscribe') and from_address(msg) == email.lower():
            return headers['list-unsubscribe'], headers.get('list-unsubscribe-post', '')
    return None, ''


def unsubscribe_links(header):
    """List-Unsubscribe başlığındaki adresler (<...> içinde ya da düz, virgülle ayrılmış)."""
    urls = re.findall(r'<([^>]+)>', header or '')
    if not urls:  # bazı gönderenler <> kullanmadan düz adres yazar
        urls = [u.strip() for u in (header or '').split(',') if u.strip()]
    return urls


def _resolve_host(hostname):
    return {info[4][0] for info in socket.getaddrinfo(hostname, 443)}


def is_safe_one_click_url(url, resolve=True):
    """One-click isteği sunucudan gider; yerel ağa/loopback'e istek atılmasını engeller."""
    # urlparse ile requests (urllib3) URL'yi farklı ayrıştırabilir:
    # "https://127.0.0.1\\@x.com/" urlparse'a göre x.com, requests'e göre 127.0.0.1.
    # Kimlik bilgisi/ters eğik çizgi içeren URL'leri reddedip iki ayrıştırıcının
    # aynı host'u görmesini şart koşuyoruz.
    if not _safe_url_syntax(url):
        return False
    return bool(_public_addresses(url)) if resolve else True


def _safe_url_syntax(url):
    if '\\' in url or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        return False
    try:
        parsed = urlparse(url)
        port = parsed.port
        u3 = parse_url(url)
    except (ValueError, LocationParseError):
        return False
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or u3.auth:
        return False
    if (u3.host or '').strip('[]').lower() != parsed.hostname.lower():
        return False
    return port is None or 1 <= port <= 65535


def _public_addresses(url):
    try:
        addresses = _resolve_host(urlparse(url).hostname)
        # Only validate canonical numeric IPs. Reject scoped IPv6 addresses and
        # any result that is local, reserved or otherwise not globally routable.
        ips = [ipaddress.ip_address(addr) for addr in addresses if '%' not in addr]
        if len(ips) != len(addresses) or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
            return []
        return sorted(str(ip) for ip in ips)
    except (socket.gaierror, UnicodeError, ValueError):
        return []


def _post_one_click(url, address):
    """Use the validated numeric IP for TCP, the original name for TLS and Host."""
    target = parse_url(url)
    hostname = target.host.strip('[]')
    pool = HTTPSConnectionPool(address, port=target.port or 443, server_hostname=hostname,
                               assert_hostname=hostname, cert_reqs='CERT_REQUIRED',
                               ca_certs=requests.certs.where(), timeout=Timeout(total=10))
    try:
        response = pool.urlopen('POST', target.request_uri,
                                body=b'List-Unsubscribe=One-Click',
                                headers={'Host': target.netloc, 'Content-Type': 'application/x-www-form-urlencoded'},
                                redirect=False, retries=False, preload_content=False)
        try:
            return 200 <= response.status < 300
        finally:
            response.close()
    finally:
        pool.close()


def find_unsubscribe_info(service, email, confirm_one_click=False):
    """confirm_one_click=False iken hiçbir isteği göndermez; one-click mümkünse bunu bildirir.

    Tek tıkla çıkış geri alınamaz, bu yüzden POST yalnız kullanıcı onayından sonra gider.
    """
    resp = gmail_execute(service.users().messages().list(
        userId='me', q=from_query(email), maxResults=UNSUBSCRIBE_SCAN_LIMIT
    ), 'list', service)
    messages = resp.get('messages', [])
    if not messages:
        return {'status': 'not_found'}

    list_unsub, list_unsub_post = _first_unsubscribe_headers(service, email, [m['id'] for m in messages])
    if not list_unsub:
        return {'status': 'none'}

    urls = unsubscribe_links(list_unsub)
    http_url = next((u for u in urls if u.startswith('http')), None)
    mailto_url = next((u for u in urls if u.startswith('mailto:')), None)

    if http_url and 'one-click' in list_unsub_post.lower() and is_safe_one_click_url(http_url, resolve=False):
        if not confirm_one_click:
            return {'status': 'one_click_available', 'url': http_url}
        # one_click_failed: onaylı deneme sonuç vermedi; Abonelikler sayfası bunu satırda gösterir.
        addresses = _public_addresses(http_url)
        if not addresses:
            return {'status': 'manual_link', 'url': http_url, 'one_click_failed': True}
        try:
            if _post_one_click(http_url, addresses[0]):
                return {'status': 'done', 'url': http_url}
            return {'status': 'manual_link', 'url': http_url, 'one_click_failed': True}
        except (HTTPError, OSError, requests.RequestException):
            return {'status': 'manual_link', 'url': http_url, 'one_click_failed': True}

    if http_url:
        return {'status': 'manual_link', 'url': http_url}
    if mailto_url:
        return {'status': 'manual_mailto', 'url': mailto_url}
    return {'status': 'none'}
