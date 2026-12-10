"""Initialize private settings once. Never include generated files in a release."""
import argparse
import json
import os
from pathlib import Path
import secrets

parser = argparse.ArgumentParser()
parser.add_argument('--runtime', required=True)
parser.add_argument('--origin', default='https://eentdms.team')
args = parser.parse_args()
root = Path(args.runtime).resolve()
shared = root/'shared'
shared.mkdir(parents=True, exist_ok=True)
config = shared/'portal.json'
if config.exists():
    raise SystemExit('Existing settings preserved. Use manage.py to rotate the password deliberately.')
data = dict(PORTAL_DATA=str(shared/'data'), PORTAL_ORIGIN=args.origin)
with config.open('x', encoding='utf-8') as fh:
    json.dump(data, fh, indent=2)
for key, value in data.items():
    os.environ[key] = value
from .app import set_account
password = secrets.token_urlsafe(18)
set_account('department', '科室共享入口', password)
(shared/'initial-access-password.txt').write_text('eentdms.team 科室访问密码（仅供管理员分发）\n'+password+'\n', encoding='utf-8')
print('Private configuration and initial password created under the runtime shared directory. Values not printed.')
