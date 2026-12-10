"""Local administrator account management. Password is read interactively, never argv."""
import argparse
import getpass
from .app import database, set_account

parser = argparse.ArgumentParser()
parser.add_argument('action', choices=('create', 'disable'))
parser.add_argument('username')
parser.add_argument('--name')
parser.add_argument('--config', required=True)
args = parser.parse_args()
from .run import configure
configure(args.config)
if args.action == 'create':
    password = getpass.getpass('Password (12+ characters): ')
    if password != getpass.getpass('Repeat password: '):
        raise SystemExit('Passwords do not match')
    set_account(args.username, args.name or args.username, password)
else:
    with database() as db:
        db.execute('UPDATE accounts SET active=0 WHERE username=?', (args.username,))
        db.execute('DELETE FROM sessions WHERE username=?', (args.username,))
print('Account updated.')
