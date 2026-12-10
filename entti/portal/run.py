"""Production launcher: explicit private config, loopback only, no reload."""
import argparse
import json
import os
from pathlib import Path
import sys

def configure(path):
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    for key in ('PORTAL_DATA', 'PORTAL_ORIGIN'):
        if not data.get(key):
            raise ValueError('Missing setting: ' + key)
        os.environ[key] = str(data[key])
    for key in ('ENTTI_PORTAL_SITE_ID','ENTTI_PORTAL_KEY'):
        if data.get(key):
            os.environ[key]=str(data[key])
        else:
            os.environ.pop(key,None)
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--port', type=int, default=18087)
    parser.add_argument('--backup', help='Consistent SQLite backup destination')
    args = parser.parse_args()
    settings = configure(args.config)
    if args.backup:
        import sqlite3
        source = Path(settings['PORTAL_DATA'])/'portal.sqlite3'
        target = Path(args.backup)
        if target.exists():
            raise SystemExit('Backup destination already exists')
        target.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise SystemExit('Backup verification failed')
        print('Backup verified.')
    else:
        import uvicorn
        uvicorn.run('portal.app:app', host='127.0.0.1', port=args.port, workers=1, access_log=False)
