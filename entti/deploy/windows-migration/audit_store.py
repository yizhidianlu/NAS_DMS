"""Audit the migrated local copy only. No app imports, network, or PHI output."""
import argparse
import hashlib
import json
import sqlite3
from pathlib import Path, PurePosixPath


def digest_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def audit(root, full=True):
    root = Path(root).resolve()
    db = root / 'data/entti.db'
    if not db.is_file():
        raise ValueError('Database missing; refusing to create an empty database')
    # A writable destination directory permits SQLite to handle copied WAL/SHM.
    # mode=ro prevents database updates; never run this against the NAS source.
    con = sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)
    try:
        con.execute('BEGIN')
        if con.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('SQLite integrity check failed')
        if con.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('SQLite foreign key check failed')
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                 if not r[0].startswith('sqlite_') and not r[0].startswith('cases_fts')]
        if not {'cases', 'videos', 'schedule'} <= set(names):
            raise ValueError('Not an ENT-TI database')
        tables = {}
        for name in names:
            q = '"' + name.replace('"', '""') + '"'
            columns = [r[1] for r in con.execute('PRAGMA table_info(' + q + ')')]
            hashes = []
            for row in con.execute('SELECT * FROM ' + q):
                raw = json.dumps(row, ensure_ascii=False, separators=(',', ':'),
                                 default=lambda v: {'blob_hex': v.hex()}).encode()
                hashes.append(hashlib.sha256(raw).hexdigest())
            tables[name] = dict(count=len(hashes), columns=columns,
                               digest=hashlib.sha256(''.join(sorted(hashes)).encode()).hexdigest())
        bad = []
        media_count = 0
        for ident, stored, expected_size, expected_hash in con.execute(
                'SELECT id,file_path,size,sha256 FROM videos ORDER BY id'):
            p = PurePosixPath(stored)
            if not p.is_absolute() or len(p.parts) < 3 or p.parts[1] != 'videos' or '..' in p.parts:
                bad.append(dict(id=ident, reason='unexpected archive path')); continue
            local = root.joinpath(*p.parts[1:]).resolve()
            if not local.is_relative_to(root / 'videos') or not local.is_file():
                bad.append(dict(id=ident, reason='missing archive')); continue
            if expected_size is not None and local.stat().st_size != expected_size:
                bad.append(dict(id=ident, reason='size mismatch')); continue
            if full and digest_file(local) != expected_hash:
                bad.append(dict(id=ident, reason='SHA256 mismatch')); continue
            media_count += 1
        if bad:
            # IDs only, never names, hospital identifiers or file names.
            raise ValueError('Media validation failed: ' + json.dumps(bad[:20]))
        return dict(integrity='ok', tables=tables, media_checked=media_count, full_hash=full)
    finally:
        con.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', default='/store')
    p.add_argument('--output', required=True)
    p.add_argument('--baseline')
    p.add_argument('--quick', action='store_true')
    args = p.parse_args()
    result = audit(args.root, not args.quick)
    if args.baseline:
        before = json.loads(Path(args.baseline).read_text(encoding='utf-8-sig'))
        if before['tables'] != result['tables']:
            raise ValueError('Business database contents changed after startup; keep services stopped for review')
    Path(args.output).write_text(json.dumps(result, indent=2), encoding='utf8')
    print('PASS database integrity, business table digests, and %s media records' % result['media_checked'])


if __name__ == '__main__':
    main()
