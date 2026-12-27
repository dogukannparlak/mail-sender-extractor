"""Arayüz testleri: demo posta kutusuyla gerçek bir tarayıcıda (Playwright, headless Chromium).

Kurulum: `pip install -r requirements-dev.txt && python -m playwright install chromium`.
Chromium kurulu değilse bu dosya atlanır; REQUIRE_UI_TESTS=1 iken (CI) atlanmaz, düşer.
"""
import json
import os
import threading

import pytest

REQUIRE_UI = os.environ.get('REQUIRE_UI_TESTS') == '1'


def _skip_or_fail(reason):
    if REQUIRE_UI:
        pytest.fail(f'REQUIRE_UI_TESTS=1 ama {reason}', pytrace=False)
    pytest.skip(reason, allow_module_level=True)


try:
    import playwright.sync_api as playwright_sync
except ImportError:
    _skip_or_fail('playwright kurulu değil')

from werkzeug.serving import make_server

from mail_cleaner import accounts, auth, gmail, mailbox, protected, scanner, state, unsubscribe, web
from mail_cleaner.demo import DEMO_SENDERS

ADDRESSES = {address for _, address, *_ in DEMO_SENDERS}
WITH_UNSUBSCRIBE = {address for _, address, _, _, unsub, _ in DEMO_SENDERS if unsub}


@pytest.fixture(scope='module')
def ui_browser():
    with playwright_sync.sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel=os.environ.get('PLAYWRIGHT_CHANNEL'))
        except Exception as e:  # tarayıcı indirilmemiş
            _skip_or_fail(f'Chromium yok: {e}')
        yield browser
        browser.close()


@pytest.fixture(scope='module')
def server_url():
    server = make_server('127.0.0.1', 0, web.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown()


def _open(ui_browser, server_url, **context_options):
    context = ui_browser.new_context(**context_options)
    page = context.new_page()
    page.goto(server_url)
    page.click('#scanBtn')
    page.wait_for_selector('#notice >> text=Tarama tamamlandı')
    return context, page


@pytest.fixture
def ui_page(ui_browser, server_url, demo_mode):
    context, page = _open(ui_browser, server_url)
    yield page
    context.close()


def row(page, email):
    return page.locator('.sender-row', has=page.locator('.sender-email', has_text=email))


def pick_multi(page, selector, *values):
    """<details class="multi"> çoklu seçimi tıklayarak ayarlar; değer verilmezse temizler (= hepsi)."""
    root = page.locator(selector)
    if root.get_attribute('open') is None:
        root.locator('summary').click()
    for box in root.locator('input[type=checkbox]').all():
        if box.is_checked() != (box.get_attribute('value') in values):
            box.click()
    root.locator('summary').click()


def confirm(page):
    page.locator('#confirmOk').click()


def test_header_text_is_shown_as_text_not_html(ui_browser, server_url, demo_mode):
    context = ui_browser.new_context()
    page = context.new_page()
    evil = '<img src=x onerror="window.__xss=1">"Kötü" Ad'
    page.route('**/api/senders?*', lambda route: route.fulfill(content_type='application/json', body=json.dumps({
        'toplam_mail_sayisi': 1,
        'gonderenler': [{'gonderen': 'x@kotu.example', 'ad': evil, 'mail_sayisi': 1}],
    })))
    page.goto(server_url)

    assert page.locator('.sender-name').inner_text().startswith(evil)
    assert page.locator('.sender-info').get_attribute('title') == f'{evil} <x@kotu.example>'
    assert page.evaluate('window.__xss') is None
    context.close()


def test_demo_badge_and_list(ui_page):
    page = ui_page
    assert page.locator('.demo-badge').is_visible()
    assert page.locator('.sender-row').count() == len(ADDRESSES)


def test_search_and_select_visible_only(ui_page):
    page = ui_page
    page.fill('#searchInput', 'banka')
    assert page.locator('.sender-row').count() == 2
    assert page.inner_text('#selectAllLabel') == 'Görünenleri seç (2)'
    page.check('#selectAll')
    page.fill('#searchInput', '')
    assert '2 gönderen seçildi' in page.inner_text('#selectedInfo')


def test_empty_filter_offers_reset(ui_page):
    page = ui_page
    page.fill('#searchInput', 'hiçbiriyleeşleşmez')
    page.click('text=Filtreleri temizle')
    assert page.locator('.sender-row').count() == len(ADDRESSES)


def test_category_and_unsubscribe_filters(ui_page):
    page = ui_page
    page.click('#filterToggle')
    pick_multi(page, '#categorySelect', 'kisisel')
    # Alt satır "adres · son mail <tarih>" biçiminde; yalnız adres karşılaştırılır.
    shown = [text.split(' · ')[0] for text in page.locator('.sender-email').all_inner_texts()]
    assert sorted(shown) == ['ali@ornek.example', 'ayse@ornek.example']
    pick_multi(page, '#categorySelect')
    page.select_option('#linkFilter', 'with')
    assert page.locator('.sender-row').count() == len(WITH_UNSUBSCRIBE)
    page.select_option('#linkFilter', 'without')
    assert page.locator('.sender-row').count() == len(ADDRESSES) - len(WITH_UNSUBSCRIBE)
    assert all(not row(page, email).locator('.unsub-btn').count() for email in ADDRESSES - WITH_UNSUBSCRIBE)
    page.select_option('#linkFilter', '')
    assert page.locator('.sender-row').count() == len(ADDRESSES)


def test_quiet_and_frequency_filters(ui_page):
    page = ui_page
    senders = page.evaluate('state.data.gonderenler')
    now = page.evaluate('Date.now()')
    day, month = 24 * 3600 * 1000, 30.44 * 24 * 3600 * 1000

    def per_week(g):
        return g['mail_sayisi'] / max(1, (g['son_mail'] - g['ilk_mail']) / (7 * day))

    def shown():
        return sorted(t.split(' · ')[0] for t in page.locator('.sender-email').all_inner_texts())

    checked = 0
    page.click('#filterToggle')
    for months in ('1', '3', '6', '12'):
        page.select_option('#quietFilter', months)
        expected = sorted(g['gonderen'] for g in senders if g.get('son_mail') and now - g['son_mail'] >= int(months) * month)
        assert shown() == expected
        checked += 0 < len(expected) < len(senders)
    page.select_option('#quietFilter', '')
    for n in ('1', '3', '7'):
        page.select_option('#freqFilter', n)
        expected = sorted(g['gonderen'] for g in senders if g.get('son_mail') and per_week(g) >= int(n))
        assert shown() == expected
        checked += 0 < len(expected) < len(senders)
    assert checked >= 2  # demo verisinde en az bir filtre gerçekten ayırıyor
    page.select_option('#freqFilter', '')
    assert page.locator('.sender-row').count() == len(ADDRESSES)


def test_locked_sender_cannot_be_selected_and_keeps_focus(ui_page):
    page = ui_page
    lock = row(page, 'bilgi@ornekbanka.example').locator('.lock-btn')
    lock.click()
    page.wait_for_selector('#notice >> text=korunuyor')
    locked_row = row(page, 'bilgi@ornekbanka.example')
    assert locked_row.locator('.sender-checkbox').is_disabled()
    assert locked_row.locator('.lock-btn').get_attribute('aria-pressed') == 'true'
    # Liste yeniden çizildi ama klavye odağı aynı satırın kilit butonunda kaldı.
    assert page.evaluate("document.activeElement.closest('.sender-row').dataset.key") == 'bilgi@ornekbanka.example'
    page.check('#selectAll')
    assert f'{len(ADDRESSES) - 1} gönderen seçildi' in page.inner_text('#selectedInfo')


def test_delete_shows_real_count_then_undo_from_notice(ui_page):
    page = ui_page
    page.select_option('#scopeSelect', 'all')
    row(page, 'kampanya@ornekmarket.example').locator('.sender-checkbox').check()
    page.click('#deleteBtn')

    page.wait_for_selector('#confirmDialog[open]')
    title = page.inner_text('#confirmTitle')
    total = sum(count for _, address, count, *_ in DEMO_SENDERS if address == 'kampanya@ornekmarket.example')
    assert title == f"{total} mail Çöp Kutusu'na taşınsın mı?"
    # Odak "Vazgeç"te başlar: Enter'a yanlışlıkla basmak işlemi başlatmaz.
    assert page.evaluate('document.activeElement.id') == 'confirmCancel'
    assert 'null' not in page.inner_text('#confirmContent')
    confirm(page)

    page.wait_for_selector(f"#notice >> text={total} mail Çöp Kutusu'na taşındı (demo@ornek.example).")
    assert row(page, 'kampanya@ornekmarket.example').count() == 0
    page.locator('#notice').get_by_role('button', name='Geri al').click()
    page.wait_for_selector("#notice >> text=Çöp Kutusu'ndan geri alındı")
    assert row(page, 'kampanya@ornekmarket.example').count() == 1


def test_cancelling_the_dialog_trashes_nothing(ui_page):
    page = ui_page
    row(page, 'haber@teknohafta.example').locator('.sender-checkbox').check()
    page.click('#deleteBtn')
    page.wait_for_selector('#confirmDialog[open]')
    page.keyboard.press('Escape')
    page.wait_for_selector('#confirmDialog:not([open])', state='attached')
    assert row(page, 'haber@teknohafta.example').count() == 1
    assert page.is_hidden('#undoBtn')


def test_one_click_needs_confirmation(ui_page):
    page = ui_page
    r = row(page, 'kampanya@ornekmarket.example')
    r.locator('.unsub-btn').click()
    page.wait_for_selector('#confirmDialog[open]')
    assert 'kampanya@ornekmarket.example' in page.inner_text('#confirmContent')
    page.locator('#confirmCancel').click()
    link = r.locator('.unsub-result a')
    link.wait_for()
    assert link.inner_text() == '🔗 Çıkış sayfasını aç'
    assert link.get_attribute('rel') == 'noopener noreferrer'


def test_bulk_unsubscribe_writes_results_into_rows(ui_page):
    page = ui_page
    row(page, 'kampanya@ornekmarket.example').locator('.sender-checkbox').check()
    row(page, 'haber@teknohafta.example').locator('.sender-checkbox').check()
    page.click('#unsubBtn')
    page.wait_for_selector('#confirmDialog[open]')
    confirm(page)
    page.wait_for_selector('#notice >> text=1 gönderenden otomatik çıkıldı')
    assert row(page, 'kampanya@ornekmarket.example').locator('.unsub-result').inner_text() == '✅ Otomatik olarak çıkıldı'
    assert row(page, 'haber@teknohafta.example').locator('.unsub-result a').count() == 1


@pytest.mark.parametrize('status, body', [
    (502, '{"error": "Gmail API hatası (502): test"}'),
    (502, '<html>Bad Gateway</html>'),  # JSON olmayan hata sayfası
])
def test_server_errors_are_readable(ui_page, status, body):
    page = ui_page
    page.route('**/api/count*', lambda route: route.fulfill(status=status, content_type='text/html', body=body))
    row(page, 'haber@teknohafta.example').locator('.sender-checkbox').check()
    page.click('#deleteBtn')
    expected = 'Gmail API hatası (502): test' if body.startswith('{') else 'Sunucu hatası (502)'
    page.wait_for_selector(f'#notice.error >> text={expected}')
    assert not page.is_disabled('#deleteBtn')


def test_mobile_layout_has_no_horizontal_scroll(ui_browser, server_url, demo_mode):
    context, page = _open(ui_browser, server_url, viewport={'width': 390, 'height': 844})
    overflow = page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
    assert overflow <= 0
    context.close()


def test_switching_accounts_shows_that_accounts_list(ui_page):
    page = ui_page
    assert page.input_value('#accountSelect') == 'demo@ornek.example'
    row(page, 'kampanya@ornekmarket.example').locator('.sender-checkbox').check()

    page.click('#accountRows button[title="is@ornek.example"]')
    page.wait_for_selector('text=Henüz veri yok')
    page.click('#scanBtn')
    page.wait_for_selector('#notice >> text=Tarama tamamlandı')

    assert row(page, 'bildirim@proje.example').count() == 1
    assert row(page, 'kampanya@ornekmarket.example').count() == 0
    # Seçim önceki hesaba aitti; yeni hesapta seçim yok.
    assert page.inner_text('#selectedInfo') == 'is@ornek.example · Seçim yok'

    page.click('#accountRows button[title="demo@ornek.example"]')
    # Liste yeniden çizilene kadar eski hesabın satırları ekranda durur; beklemeden saymak yarışa girer.
    row(page, 'kampanya@ornekmarket.example').wait_for()
    assert row(page, 'kampanya@ornekmarket.example').count() == 1


def test_confirm_dialog_names_the_account(ui_page):
    page = ui_page
    row(page, 'haber@teknohafta.example').locator('.sender-checkbox').check()
    page.click('#deleteBtn')
    page.wait_for_selector('#confirmDialog[open]')
    assert 'Hesap: demo@ornek.example' in page.inner_text('#confirmContent')
    page.locator('#confirmCancel').click()


def test_add_account_is_explained_in_demo(ui_page):
    page = ui_page
    page.click('#moreTools summary')
    page.click('#addAccountBtn')
    page.wait_for_selector('#notice.error >> text=Demo modunda hesap eklenmez')


def test_add_account_dialog_offers_file_and_pending_accounts(ui_browser, server_url, demo_mode, monkeypatch):
    import os
    from mail_cleaner import web
    monkeypatch.setattr(web, 'DEMO_MODE', False)  # pencereyi göstermek için; giriş denenmez
    pending = os.path.join(accounts.ACCOUNTS_DIR, 'yeni@ornek.example')
    os.makedirs(pending)
    with open(os.path.join(pending, 'credentials.json'), 'w') as f:
        f.write('{"installed": {"client_id": "x", "client_secret": "y"}}')
    context = ui_browser.new_context()
    page = context.new_page()
    page.goto(server_url)
    page.wait_for_selector('#accountRows button')

    page.click('#moreTools summary')
    page.click('#addAccountBtn')
    page.wait_for_selector('#addAccountDialog[open]')
    assert page.locator('#clientFileInput').is_visible()
    assert page.get_by_role('button', name='yeni@ornek.example için giriş yap').is_visible()
    page.locator('#addAccountCancel').click()
    context.close()


def test_addresses_inside_a_domain_group_have_their_own_actions(ui_page):
    page = ui_page
    page.select_option('#viewSelect', 'domain')
    group = page.locator('.sender-item', has=page.locator('.sender-name', has_text='ornekmarket.example'))
    group.get_by_role('button', name='Adresler').click()
    member = group.locator('.member-item', has_text='kampanya@ornekmarket.example')

    # Önizle: yalnız bu adresin mailleri
    member.get_by_role('button', name='Önizle').click()
    member.locator('.member-preview .preview-item').first.wait_for()
    assert member.locator('.member-preview.open').count() == 1

    # Seç: grup kutusu kısmi seçili görünür, seçim sayacı güncellenir
    member.locator('.member-checkbox').check()
    assert group.locator('.sender-row .sender-checkbox').evaluate('c => c.indeterminate')
    assert '1 gönderen seçildi' in page.locator('#selectedInfo').inner_text()

    # Abonelikten çık: sonuç bu adresin satırına yazılır
    member.get_by_role('button', name='aboneliğinden çık').click()
    page.locator('#confirmOk').click()
    member = group.locator('.member-item', has_text='kampanya@ornekmarket.example')
    member.locator('.unsub-result', has_text='Otomatik olarak çıkıldı').wait_for()

    # Koru: yalnız bu adres korunur, grup açık kalır
    member.get_by_role('button', name='Koru').click()
    group.locator('.member-item', has_text='kampanya@ornekmarket.example').get_by_role('button', name='Korunuyor').wait_for()
    assert 'kampanya@ornekmarket.example' in page.evaluate('state.protectedList.adresler')


def _seed_subscription_data():
    from mail_cleaner import subscriptions
    from mail_cleaner.storage import write_json
    paths = accounts.AccountPaths('demo@ornek.example')
    unsub = '<https://x.example/u>'
    write_json(paths.scan_cache, {
        'a1': ['alfa@x.example', 'Alfa', 'bulten', True, 3_000, unsub],
        'a2': ['alfa@x.example', 'Alfa', 'bulten', True, 4_000, unsub],
        'a3': ['alfa@x.example', 'Alfa', 'bulten', True, 5_000, unsub],
        'b1': ['beta@x.example', 'Beta', 'promosyon', True, 9_000, unsub],
        'c1': ['gama@x.example', 'Gama', 'bulten', True, 1_000, ''],
    })
    subscriptions.mark(paths, 'beta@x.example', True)
    subscriptions._add_notifications(paths, [
        {'zaman': 100, 'tur': 'yeni_abonelik', 'gonderen': 'alfa@x.example', 'ad': 'Alfa', 'sayi': 3, 'okundu': True},
        {'zaman': 200, 'tur': 'mail_geliyor', 'gonderen': 'beta@x.example', 'ad': 'Beta', 'sayi': 2, 'okundu': False},
    ])
    return paths


def _names(page):
    return [t.strip() for t in page.locator('tbody tr:visible td:first-child').all_inner_texts()]


def test_subscriptions_page_copies_address_and_search(ui_browser, server_url, demo_mode):
    context = ui_browser.new_context(permissions=['clipboard-read', 'clipboard-write'])
    page = context.new_page()
    page.goto(server_url)
    page.click('#scanBtn')
    page.wait_for_selector('#notice >> text=Tarama tamamlandı')
    _seed_subscription_data()
    page.goto(f'{server_url}/subscriptions?account=demo@ornek.example')
    alfa = page.locator('tbody tr', has_text='Alfa')
    alfa.locator('button[data-copy="alfa@x.example"]').click()
    assert page.evaluate('navigator.clipboard.readText()') == 'alfa@x.example'
    assert alfa.locator('button[data-copy="alfa@x.example"]').inner_text() == 'Kopyalandı'
    alfa.locator('button[data-copy="from:alfa@x.example"]').click()
    assert page.evaluate('navigator.clipboard.readText()') == 'from:alfa@x.example'
    assert alfa.locator('a', has_text="Gmail'de aç").get_attribute('href').endswith('/#all/a3')  # en yeni mail
    context.close()


def test_check_on_open_runs_once_per_window_and_updates_counter_quietly(ui_browser, server_url, demo_mode, monkeypatch):
    from mail_cleaner import config
    context = ui_browser.new_context()
    page = context.new_page()
    page.goto(server_url)
    page.click('#scanBtn')
    page.wait_for_selector('#notice >> text=Tarama tamamlandı')
    page.click('#notice button')  # tarama bildirimini kapat
    monkeypatch.setattr(config.settings, 'check_on_open', True)
    checks = []
    page.on('request', lambda r: checks.append(r.url) if r.url.endswith('/api/scan/check') else None)

    page.reload()
    page.wait_for_load_state('networkidle')
    assert len(checks) == 1
    assert not page.locator('#notice').is_visible()

    page.reload()  # aynı pencerede ikinci açılış: tekrar kontrol etmez
    page.wait_for_load_state('networkidle')
    assert len(checks) == 1
    context.close()


def test_subscriptions_page_sorts_and_filters(ui_page, server_url):
    _seed_subscription_data()
    page = ui_page
    page.goto(f'{server_url}/subscriptions?account=demo@ornek.example')

    assert [n.split('\n')[0] for n in _names(page)] == ['Alfa', 'Beta']  # bağlantısız Gama listede yok
    page.select_option('#sort', 'last:desc')
    assert [n.split('\n')[0] for n in _names(page)] == ['Beta', 'Alfa']
    pick_multi(page, '#fCategory', 'promosyon')
    assert len(_names(page)) == 1 and page.locator('#count').inner_text() == '1 / 2 gösteriliyor'
    pick_multi(page, '#fCategory')
    page.select_option('#fStatus', 'unsubscribed')
    assert [n.split('\n')[0] for n in _names(page)] == ['Beta']
    page.select_option('#fStatus', '')
    page.fill('#q', 'nonexistent')
    assert page.locator('#noMatch').is_visible()


def test_notifications_page_filters_by_type_and_unread(ui_page, server_url):
    _seed_subscription_data()
    page = ui_page
    page.goto(f'{server_url}/notifications?account=demo@ornek.example')

    assert len(_names(page)) == 2
    page.select_option('#fType', 'mail_geliyor')
    assert len(_names(page)) == 1
    page.select_option('#fType', '')
    page.check('#fUnread')
    assert len(_names(page)) == 1 and 'beta@x.example' in page.locator('tbody tr:visible').inner_text()
    page.uncheck('#fUnread')
    page.select_option('#sort', 'time:asc')
    assert 'alfa@x.example' in page.locator('tbody tr').first.inner_text()


def test_domain_view_can_be_sorted_by_address_count(ui_page):
    page = ui_page
    assert page.locator('#sortSelect option[value="members_desc"]').is_disabled()
    page.select_option('#viewSelect', 'domain')
    page.select_option('#sortSelect', 'members_desc')
    first = page.locator('.sender-item .sender-name').first.inner_text()
    counts = page.locator('.sender-item .sender-email').all_inner_texts()
    assert first.startswith('ornekmarket.example') or first.startswith('ornek.example') or first.startswith('okul.example')
    numbers = [int(c.split()[0]) for c in counts]
    assert numbers == sorted(numbers, reverse=True)
    page.select_option('#viewSelect', 'address')
    assert page.locator('#sortSelect').input_value() == 'count_desc'


def test_unsubscribe_button_only_on_senders_with_an_unsubscribe_link(ui_page):
    page = ui_page
    for email in ADDRESSES:
        buttons = row(page, email).locator('.unsub-btn').count()
        assert buttons == (1 if email in WITH_UNSUBSCRIBE else 0), email

    # Seçilenlerin hiçbirinde bağlantı yoksa toplu buton kapalı kalır
    only_without = sorted(ADDRESSES - WITH_UNSUBSCRIBE)[0]
    row(page, only_without).locator('.sender-checkbox').check()
    assert page.locator('#unsubBtn').is_disabled()
    with_link = sorted(WITH_UNSUBSCRIBE)[0]
    row(page, with_link).locator('.sender-checkbox').check()
    assert page.locator('#unsubBtn').is_enabled()


def test_activity_log_page_filters_by_type_and_errors(ui_page, server_url):
    from mail_cleaner import activity
    paths = accounts.AccountPaths('demo@ornek.example')
    activity.record(paths, 'tarama', tam=False, mail=10, yeni_okunan=2, gonderen=3, sure_sn=1)
    activity.record(paths, 'silme', kapsam='all', toplam=4, gonderenler={'a@x.example': 4})
    activity.record(paths, 'tarama', tam=True, hata='boom')
    page = ui_page
    page.goto(f'{server_url}/activity-log?account=demo@ornek.example')

    assert len(_names(page)) == 4   # fixture'ın kendi taraması + yukarıdaki üç kayıt
    page.select_option('#fType', 'silme')
    assert len(_names(page)) == 1
    page.select_option('#fType', '')
    page.check('#fError')
    assert len(_names(page)) == 1 and 'boom' in page.locator('tbody tr:visible').inner_text()
    page.uncheck('#fError')
    page.fill('#q', 'nothing like this')
    assert page.locator('#noMatch').is_visible()


def test_activity_log_month_summary_keeps_its_own_rows(ui_page, server_url, monkeypatch):
    import time
    from mail_cleaner import activity
    paths = accounts.AccountPaths('demo@ornek.example')
    activity.record(paths, 'silme', kapsam='all', toplam=7, gonderenler={'a@x.example': 7})
    old = time.time() - 70 * 24 * 3600
    with monkeypatch.context() as m:  # yalnız bu yama geri alınır; fixture'ların yamaları kalır
        m.setattr(activity.time, 'time', lambda: old)
        activity.record(paths, 'silme', kapsam='all', toplam=3, gonderenler={'b@x.example': 3})
    page = ui_page
    page.goto(f'{server_url}/activity-log?account=demo@ornek.example')

    assert '7 mail temizlendi' in page.locator('.month-summary').inner_text()
    page.click('.month-history summary')
    page.select_option('#sort', 'time:asc')  # liste betiği özet tablosunun satırlarına dokunmamalı
    assert page.locator('.month-history tbody tr').count() >= 1
    assert all('Çöp' not in r for r in page.locator('.month-history tbody tr').all_inner_texts())
    assert page.locator('#logTable tbody tr').count() == 3  # fixture taraması + iki silme


def test_language_picker_switches_the_whole_page_and_is_remembered(ui_page, server_url):
    page = ui_page
    assert page.locator('#scanBtn').inner_text() == 'Postaları tara'

    page.click('#moreTools summary')
    page.select_option('#languageSelect', 'en')
    page.wait_for_selector('#scanBtn:has-text("Scan mail")')
    page.click('#scanBtn')
    page.wait_for_selector('#notice >> text=Scan finished')
    assert page.locator('html').get_attribute('lang') == 'en'
    assert 'Mail count (high to low)' in page.locator('#sortSelect').inner_text()
    assert page.locator('.sender-row').first.locator('button', has_text='Preview').count() == 1

    page.goto(f'{server_url}/subscriptions')   # çerez: alt sayfa da İngilizce
    assert 'Subscriptions' in page.locator('h1').inner_text()
    page.select_option('#languageSelect', 'tr')
    page.wait_for_selector('h1:has-text("Abonelikler")')


def test_summary_attachments_and_combined_view(ui_browser, server_url, demo_mode, monkeypatch):
    monkeypatch.setattr(web.settings, 'count_attachments', True)
    context, page = _open(ui_browser, server_url)
    try:
        page.click('#scanMenuBtn')
        page.click('#checkNewBtn')
        count = sum({'INBOX', 'UNREAD'} <= msg['labels'] for box in demo_mode.values() for msg in box.store.values())
        page.wait_for_selector(f'#mailSummary >> text={count} okunmamış mail', timeout=6000)
        assert page.locator('.sender-row .badge', has_text='ekli mail').count() > 0
        page.click('#combinedLink')
        page.wait_for_selector('table tbody tr')
        assert all(name in page.locator('thead').inner_text() for name in accounts.list_accounts())
        assert page.locator('#deleteBtn').count() == 0
    finally:
        context.close()


def test_virtual_30000_keyboard_selection_and_scroll(ui_page):
    page = ui_page
    page.set_default_timeout(5000)
    page.evaluate("""() => setData({toplam_mail_sayisi:30000,gonderenler:Array.from({length:30000},(_,i)=>({
        gonderen:'id'+i+'@example.org', ad:'User '+i, mail_sayisi:1, kategori:'kisisel'}))})""")
    first = page.locator('.sender-checkbox').first
    first.focus()
    page.keyboard.press('x')
    assert first.is_checked()
    page.evaluate('window.scrollTo(0,document.body.scrollHeight)')
    page.wait_for_selector('[data-start="29984"] .sender-row')
    assert page.locator('.sender-row').count() < 500
    assert page.evaluate('document.activeElement.checked && state.selected.size === 1')
    page.keyboard.press('x')
    assert page.evaluate('state.selected.size === 0')


def test_panel_details_and_commands(ui_page):
    page = ui_page
    page.set_default_timeout(5000)
    page.evaluate("desktopCommand('preview')")
    page.wait_for_selector('#reader .preview-item')
    with page.expect_popup() as detail:
        page.click('#detach')
    detail.value.wait_for_selector('.preview-item', timeout=5000)
    assert detail.value.locator('#deleteBtn').count() == 0
    page.evaluate("desktopCommand('preview')")
    assert page.is_hidden('#reader')
    page.keyboard.press('Control+k')
    assert page.is_visible('#choices')
    page.keyboard.press('Escape')
    page.wait_for_selector('#choices', state='hidden')
    page.bring_to_front()
    page.focus('#scanBtn')
    page.keyboard.press('/')
    assert page.evaluate("document.activeElement.id") == 'searchInput'


def test_saved_view_desktop_archive_and_history(ui_page):
    page = ui_page
    page.set_default_timeout(6000)
    page.fill('#searchInput', 'ornekmarket')
    page.select_option('#scopeSelect', 'all')
    page.select_option('#sortSelect', 'size_desc')
    page.click('#filterToggle')
    page.click('#saveView')
    page.fill('#choices input', 'market')
    page.click('#choiceOk')
    page.wait_for_selector('#saved option[value="market"]', state='attached')
    page.click('#resetView')
    page.select_option('#scopeSelect', 'inbox')
    page.select_option('#saved', 'market')
    assert page.input_value('#scopeSelect') == 'all'
    assert page.input_value('#searchInput') == 'ornekmarket'
    assert page.input_value('#sortSelect') == 'size_desc'
    sender = row(page, 'kampanya@ornekmarket.example')
    sender.locator('.sender-checkbox').check()
    page.evaluate("desktopCommand('archive'); void 0")
    page.wait_for_selector('#confirmDialog[open]')
    assert 'demo@ornek.example' in page.inner_text('#confirmContent')
    confirm(page)
    page.wait_for_function('!state.busy && !state.selected.size')
    assert sender.count() == 1
    page.click('#historyBtn')
    page.wait_for_selector('#choices[open]')
    assert 'kampanya@ornekmarket.example' in page.inner_text('#choiceContent')
    page.click('#choiceOk')
    page.wait_for_function('!state.busy')
    assert page.evaluate("async () => (await api('/api/undo/history')).actions.length") == 0


def test_shared_sidebar(ui_browser, server_url, demo_mode):
    page = ui_browser.new_page(color_scheme='dark')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(server_url)
        for path in ('subscriptions', 'notifications', 'activity-log', 'settings', 'help', 'insights'):
            page.click(f'#sidebar a[href="/{path}"]', timeout=4000)
            page.wait_for_selector(f'#sidebar a[aria-current="page"][href="/{path}"]', timeout=4000)
            assert page.locator('#accountRows button[aria-current=true]').count() == 1
            assert page.locator('main').bounding_box()['x'] >= 220
        page.evaluate("desktopDispatch('rail')")
        assert not page.locator('#sidebar').is_visible()
        page.click('#sideToggle')
        page.click('#filtersBtn')
        page.wait_for_selector('#choices[open]', timeout=5000)
        for path in ('combined', 'detail?sender=test@example.org'):
            page.goto(f'{server_url}/{path}')
            assert page.locator('#sidebar').is_visible()
        page.set_viewport_size({'width': 640, 'height': 640})
        assert not page.locator('#sidebar').is_visible()
        page.click('#sideToggle')
        assert page.locator('#sidebar').is_visible()
        page.mouse.click(500, 300)
        assert not page.locator('#sidebar').is_visible()
        assert not errors
    finally:
        page.close()


def test_inbox_delete_leaves_archive_visible(ui_page):
    page = ui_page
    address = 'kampanya@ornekmarket.example'
    page.select_option('#scopeSelect', 'inbox')
    row(page, address).locator('.sender-checkbox').check()
    page.click('#deleteBtn')
    page.wait_for_selector('#confirmDialog[open]')
    assert page.inner_text('#confirmTitle').startswith('58 ')
    assert '64 toplam · 58 gelen kutusunda' in page.inner_text('#confirmContent')
    confirm(page)
    page.wait_for_selector('#notice >> text=58 mail Çöp Kutusu')
    assert page.evaluate('a => state.data.gonderenler.find(g => g.gonderen === a).mail_sayisi', address) == 6
    assert row(page, address).is_visible()


def test_late_protection_response_is_ignored(ui_page):
    page = ui_page
    address = 'bilgi@ornekbanka.example'
    page.evaluate("""() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).includes('/api/protected') && args[1]?.method === 'POST')
          await new Promise(resolve => window.releaseProtection = resolve);
        return response;
      };
    }""")
    row(page, address).locator('.lock-btn').click()
    page.wait_for_function('!!window.releaseProtection')
    page.click('#accountRows button[title="is@ornek.example"]')
    page.wait_for_selector('text=Henüz veri yok')
    page.evaluate('window.releaseProtection()')
    page.evaluate('() => new Promise(requestAnimationFrame)')
    assert address not in page.evaluate('state.protectedList.adresler')
    page.click('#accountRows button[title="demo@ornek.example"]')
    lock = row(page, address).locator('.lock-btn')
    lock.wait_for()
    assert lock.get_attribute('aria-pressed') == 'true'


def test_partial_scan_failure_retries_only_failed_account(ui_page, monkeypatch):
    page = ui_page
    calls = []
    original = web._start_scan

    def start(paths, full):
        calls.append((paths.account, full))
        if paths.account == 'is@ornek.example' and calls.count((paths.account, full)) == 1:
            raise ValueError('test bağlantı hatası')
        return original(paths, full)

    monkeypatch.setattr(web, '_start_scan', start)
    page.click('#scanMenuBtn')
    page.click('#fullScanAllBtn')
    page.wait_for_selector('#notice >> text=1/2 tamamlandı')
    assert 'is@ornek.example: test bağlantı hatası' in page.inner_text('#notice')
    page.get_by_role('button', name='Başarısızları tekrar dene').click()
    page.wait_for_selector('#notice >> text=1 hesabın taraması tamamlandı')
    assert calls == [('demo@ornek.example', True), ('is@ornek.example', True), ('is@ornek.example', True)]


@pytest.mark.parametrize('width', [900, 640, 390])
def test_home_from_all_pages(ui_browser, server_url, demo_mode, width):
    page = ui_browser.new_page(viewport={'width': width, 'height': 650})
    page.set_default_timeout(5000)
    account = 'is@ornek.example'
    accounts.set_active(account)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        for path in ('settings', 'subscriptions', 'notifications', 'help', 'activity-log',
                     'combined', 'insights', f'detail?account={account}&sender=test@example.org&scope=inbox'):
            page.goto(f'{server_url}/{path}')
            home = page.get_by_role('link', name='Ana Sayfa', exact=True)
            assert home.count() == 1, path
            assert not page.locator('.back').count()
            home.click()
            page.wait_for_function("document.querySelector('#accountSelect')?.value === 'is@ornek.example'")
            assert page.get_by_role('link', name='Ana Sayfa', exact=True).get_attribute('aria-current') == 'page'
        assert not errors
    finally:
        page.close()


def test_narrow_panel_focus_and_desktop_preference(ui_browser, server_url, demo_mode):
    page = ui_browser.new_page(viewport={'width': 640, 'height': 650})
    try:
        page.goto(server_url + '/settings')
        page.click('#sideToggle')
        assert page.evaluate("document.activeElement.pathname") == '/settings'
        for key in ['Tab'] * 15 + ['Shift+Tab'] * 15:
            page.keyboard.press(key)
            assert page.evaluate("!!document.activeElement.closest('#sidebar')")
        page.keyboard.press('Escape')
        assert page.evaluate("document.activeElement.id") == 'sideToggle'
        page.click('#sideToggle')
        page.set_viewport_size({'width': 900, 'height': 650})
        page.wait_for_function("!document.body.classList.contains('show-rail')")
        assert page.evaluate('document.activeElement.id') == 'sideToggle'
        page.click('#sideToggle')
        assert page.locator('.top-home').is_visible()
        page.click('.top-home')
        assert not page.locator('#sidebar').is_visible()
    finally:
        page.close()


def test_live_summary_and_unsaved_settings(ui_browser, server_url, demo_mode):
    page = ui_browser.new_page()
    page.set_default_timeout(6000)
    try:
        page.goto(server_url + '/settings')
        quota = page.locator('[name=GMAIL_QUOTA_PER_MINUTE]')
        initial = quota.input_value()
        quota.fill('4321')
        state.record_check('is@ornek.example', unread=123)
        accounts.set_active('is@ornek.example')
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.wait_for_selector('#accountRows button[aria-current=true] small:text-is("123")')
        assert page.input_value('#accountPick') == page.input_value('#csvAccount') == 'is@ornek.example'
        assert quota.input_value() == '4321'
        dialogs = []
        def cancel(dialog):
            dialogs.append(dialog.message)
            dialog.dismiss()
        page.on('dialog', cancel)
        page.click('#sidebar a[href="/"]')
        page.evaluate("appGo('/help')")
        assert len(dialogs) == 2 and quota.input_value() == '4321'
        page.click('#settingsForm button[type=reset]')
        assert quota.input_value() == initial
        assert not page.evaluate('isSettingsDirty()')
        page.click('#sidebar a[href="/"]')
        page.wait_for_selector('#accountRows button')
        assert len(dialogs) == 2
    finally:
        page.close()


def test_home_preserves_view_per_account_without_selection(ui_page):
    page = ui_page
    page.set_default_timeout(5000)
    page.fill('#searchInput', 'example')
    page.select_option('#sortSelect', 'name_asc')
    page.locator('.sender-checkbox').first.check()
    page.click('#sidebar a[href="/"]')
    assert page.locator('.sender-checkbox:checked').count() == 1
    dialogs = []
    def leave(dialog):
        dialogs.append(dialog.message)
        dialog.accept()
    page.on('dialog', leave)
    page.evaluate('window.scrollTo(0, 150)')
    position = page.evaluate('window.scrollY')
    assert position > 0
    page.click('#sidebar a[href="/help"]')
    assert len(dialogs) == 1
    page.click('#sideToggle')
    page.click('.top-home')
    page.wait_for_selector('.sender-checkbox')
    assert page.input_value('#searchInput') == 'example'
    assert page.input_value('#sortSelect') == 'name_asc'
    assert page.locator('.sender-checkbox:checked').count() == 0
    assert not page.locator('#sidebar').is_visible()
    assert abs(page.evaluate('window.scrollY') - position) < 3
    page.select_option('#accountSelect', 'is@ornek.example')
    assert page.input_value('#searchInput') == ''
    assert page.input_value('#sortSelect') == 'count_desc'
    page.select_option('#accountSelect', 'demo@ornek.example')
    assert page.input_value('#searchInput') == 'example'


@pytest.mark.parametrize('lang, home, menu', [('tr', 'Ana Sayfa', 'Ana menü'), ('en', 'Home', 'Main menu')])
def test_home_palette_and_menu(ui_browser, server_url, demo_mode, lang, home, menu):
    page = ui_browser.new_page()
    try:
        page.goto(f'{server_url}/?lang={lang}')
        page.wait_for_selector('#accountRows button')
        assert page.get_by_role('navigation', name=menu).count() == 1
        page.click('#moreTools summary')
        page.click('#paletteBtn')
        assert page.locator('#choices').get_by_role('button', name=home, exact=True).count() == 1
    finally:
        page.close()


def test_settings_summary_timer_without_scan(ui_browser, server_url, demo_mode):
    page = ui_browser.new_page()
    scans = []
    page.on('request', lambda req: scans.append(req.url) if '/api/scan' in req.url else None)
    try:
        page.goto(server_url + '/settings')
        page.fill('[name=GMAIL_QUOTA_PER_MINUTE]', '4321')
        state.record_check('demo@ornek.example', unread=123)
        page.wait_for_selector('#accountRows small:text-is("123")', timeout=8000)
        assert not scans
        assert page.input_value('[name=GMAIL_QUOTA_PER_MINUTE]') == '4321'
    finally:
        page.close()


def test_minimum_window_rows_and_keyboard_focus(ui_browser, server_url, demo_mode):
    context, page = _open(ui_browser, server_url, viewport={'width': 900, 'height': 600})
    try:
        assert page.is_visible('#sidebar') and not page.is_visible('#accountSelect')
        assert page.evaluate("""() => {
            const rows = [...document.querySelectorAll('.sender-row')].slice(0,2);
            const top = document.querySelector('header').getBoundingClientRect().bottom;
            const bottom = document.querySelector('.action-bar').getBoundingClientRect().top;
            return scrollY === 0 && rows.length === 2 && rows.every(row => {
              const rect = row.getBoundingClientRect();
              return rect.top >= top && rect.bottom <= bottom;
            });
        }""")
        page.locator('.sender-checkbox').first.focus()
        page.keyboard.press('Space')
        assert page.is_visible('#deleteBtn')
        for key in ['Tab'] * 24 + ['Shift+Tab'] * 24:
            page.keyboard.press(key)
            page.wait_for_function("""() => {
                const row = document.activeElement.closest('.sender-row');
                if (!row) return false;
                const rect = row.getBoundingClientRect();
                return rect.top >= document.querySelector('header').getBoundingClientRect().bottom &&
                  rect.bottom <= document.querySelector('.action-bar').getBoundingClientRect().top;
            }""", timeout=1500)
    finally:
        context.close()


def test_scan_options_keyboard_and_filter_count(ui_page):
    page = ui_page
    button = page.locator('#scanMenuBtn')
    assert button.get_attribute('aria-haspopup') == 'menu'
    assert page.inner_text('#scanScope') == 'Gelen kutusu, arşiv ve spam'
    button.press('ArrowDown')
    assert button.get_attribute('aria-expanded') == 'true'
    assert page.evaluate('document.activeElement.id') == 'fullScanBtn'
    page.keyboard.press('ArrowDown')
    assert page.evaluate('document.activeElement.id') == 'scanAllBtn'
    page.keyboard.press('Escape')
    assert page.evaluate('document.activeElement.id') == 'scanMenuBtn'
    assert button.get_attribute('aria-expanded') == 'false'
    page.click('#filterToggle')
    page.select_option('#linkFilter', 'with')
    pick_multi(page, '#categorySelect', 'promosyon')
    page.click('#filterToggle')
    assert page.inner_text('#filterCount') == '2'
    assert page.is_hidden('#extraFilters')


def test_preview_target_tracks_reader_and_inline_panels(ui_page):
    page = ui_page
    page.set_default_timeout(4000)
    page.set_viewport_size({'width': 1280, 'height': 800})
    first = row(page, 'kampanya@ornekmarket.example').locator('[data-role=preview]')
    second = row(page, 'haber@teknohafta.example').locator('[data-role=preview]')
    first.click()
    assert first.get_attribute('aria-controls') == 'reader'
    assert first.get_attribute('aria-expanded') == 'true'
    second.click()
    assert first.get_attribute('aria-expanded') == 'false'
    assert second.get_attribute('aria-expanded') == 'true'
    page.select_option('#sortSelect', 'name_asc')
    assert second.get_attribute('aria-expanded') == 'true'
    page.click('#closeReader')
    assert second.get_attribute('aria-expanded') == 'false'
    page.set_viewport_size({'width': 900, 'height': 600})
    first.click()
    assert first.get_attribute('aria-expanded') == 'true'
    assert first.evaluate("""btn => {
        const panel = document.getElementById(btn.getAttribute('aria-controls'));
        return panel.classList.contains('open') && panel.closest('.sender-item').contains(btn);
    }""")
    page.set_viewport_size({'width': 1280, 'height': 800})
    page.wait_for_selector('.sender-preview.open', state='hidden')
    assert first.get_attribute('aria-controls') == 'reader'
    assert first.get_attribute('aria-expanded') == 'false'


def test_all_nine_views_fit_390px(ui_browser, server_url, demo_mode):
    context, page = _open(ui_browser, server_url, viewport={'width': 390, 'height': 844})
    try:
        assert page.locator('#accountSelect').bounding_box()['width'] >= 130
        for path in ('', 'activity-log', 'settings', 'subscriptions', 'notifications', 'help',
                     'combined', 'insights', 'detail?account=demo@ornek.example&sender=test@example.org&scope=inbox'):
            if path:
                page.goto(f'{server_url}/{path}')
            assert page.evaluate('document.documentElement.scrollWidth') <= 390, path
    finally:
        context.close()
