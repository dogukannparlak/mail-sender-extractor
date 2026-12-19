"""Yalnız CSV: bir hesabın gelen kutusunu tarar, o hesabın senders.csv dosyasını yazar (web arayüzü olmadan).

python extract_senders.py                 → tek hesap varsa onu tarar
python extract_senders.py adres@gmail.com → o hesabı tarar
"""
import sys

from mail_cleaner import accounts, auth, migrate
from mail_cleaner.i18n import t
from mail_cleaner.scanner import extract_senders, print_progress

if __name__ == '__main__':
    try:
        migrate.run()
        paths = accounts.readonly_account(sys.argv[1] if len(sys.argv) > 1 else None)
        service = accounts.get_readonly_service(paths.account)
    except (ValueError, auth.RefreshError) as e:
        sys.exit(f'{e} ' + t('cli.accounts_list', accounts=', '.join(accounts.list_accounts()) or t('cli.none')))
    senders = extract_senders(service, progress=print_progress)
    print()
    accounts.save_senders(paths, senders)
    print(t('cli.senders_written', count=len(senders), file=paths.csv))
