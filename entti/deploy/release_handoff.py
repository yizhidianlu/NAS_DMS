"""Prepare verified ENT-TI releases for offline transfer and dispatch them locally."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ARCHIVE = re.compile(r'entti-(?P<flavor>forms-|windows-)?v(?P<version>\d+\.\d+\.\d+)(?P<revision>-r\d+)?\.zip', re.ASCII)
HANDOFF_SUFFIX = '.handoff.json'
MAX_METADATA = 4096


def digest(path, destination=None):
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            checksum.update(chunk)
            if destination is not None:
                destination.write(chunk)
    return checksum.hexdigest()


def read_small(path):
    with path.open('rb') as stream:
        data = stream.read(MAX_METADATA + 1)
    if len(data) > MAX_METADATA:
        raise ValueError(f'metadata too large: {path.name}')
    return data.decode('utf-8-sig')


def write_text(path, content):
    # Closed before replace so this works on Windows as well as Linux.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix='.tmp') as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content.encode('utf-8'))
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def metadata(archive_name, size, sha256):
    match = ARCHIVE.fullmatch(archive_name)
    if not match or type(size) is not int or size <= 0 or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('invalid release metadata')
    kind = {None: 'nas', 'forms-': 'portal', 'windows-': 'windows'}[match['flavor']]
    return {'format': 1, 'archive': archive_name, 'kind': kind, 'version': match['version'],
            'bytes': size, 'sha256': sha256}


def prepare(archive):
    """Called after release validation has passed and the ZIP checksum is written."""
    checksum_path = archive.with_name(archive.name + '.sha256')
    expected, separator, name = read_small(checksum_path).strip().partition('  ')
    if not separator or name != archive.name:
        raise ValueError(f'checksum file does not identify {archive.name}')
    manifest = metadata(archive.name, archive.stat().st_size, expected)
    if digest(archive) != expected:
        raise ValueError(f'release checksum mismatch: {archive.name}')
    path = archive.with_name(archive.name + HANDOFF_SUFFIX)
    write_text(path, json.dumps(manifest, indent=2) + '\n')
    return path


def stage_verified(source, target, manifest):
    if target.exists():
        if target.stat().st_size != manifest['bytes'] or digest(target) != manifest['sha256']:
            raise ValueError(f'conflicting local archive: {target.name}')
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix='.part') as stream:
        temporary = Path(stream.name)
        try:
            sha256 = digest(source, stream)
            stream.close()
            if temporary.stat().st_size != manifest['bytes'] or sha256 != manifest['sha256']:
                raise ValueError(f'incomplete or damaged archive: {source.name}')
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def receive_one(path, inbox, command):
    manifest = json.loads(read_small(path))
    expected = metadata(manifest['archive'], manifest['bytes'], manifest['sha256'])
    if manifest != expected or path.name != expected['archive'] + HANDOFF_SUFFIX:
        raise ValueError('manifest does not match its filename or release type')

    archive = inbox / expected['archive']
    receipt = archive.with_name(archive.name + '.submitted')
    if receipt.exists():
        if read_small(receipt).strip() != expected['sha256']:
            raise ValueError(f'version already submitted with a different checksum: {archive.name}')
        return 'already submitted'

    stage_verified(path.with_name(archive.name), archive, expected)
    request = archive.with_name(archive.name + '.request.md')
    release_kind = {'nas': 'NAS', 'portal': '外网表单', 'windows': 'Windows 迁移'}[expected['kind']]
    write_text(request, '\n'.join([
        '# ENT-TI 升级交接', '', f'发布编号 {archive.stem}',
        f'类型 {release_kind}', f'版本 {expected["version"]}',
        f'本机安装包 {archive}', f'SHA-256 {expected["sha256"]}', '',
        '请依据包内升级说明和本机部署规则，核对当前版本与目标环境。',
        '按既定授权处理升级，包括备份、健康检查和回退。请记录处理结果。', '',
    ]))
    if not command:
        return f'request ready: {request}'
    # Only the deployment machine's configured command is executed. The release
    # cannot supply commands or deployment credentials through its manifest.
    subprocess.run([*command, str(request)], check=True, timeout=120)
    write_text(receipt, expected['sha256'] + '\n')
    return 'submitted to local command'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    publisher = modes.add_parser('prepare')
    publisher.add_argument('archive', type=Path)
    receiver = modes.add_parser('receive')
    receiver.add_argument('source', type=Path, help='folder containing ZIP and its handoff manifest')
    receiver.add_argument('inbox', type=Path, help='local staging directory on the deployment machine')
    receiver.add_argument('--notify', nargs=argparse.REMAINDER,
                          help='local command accepting a request-file path as its final argument')
    args = parser.parse_args()
    if args.mode == 'prepare':
        print(prepare(args.archive.resolve(strict=True)))
        return 0

    if not args.source.is_dir():
        return 0  # Offline media is not connected yet.
    if args.source.resolve() == args.inbox.resolve():
        parser.error('source and inbox must be separate directories')
    args.inbox.mkdir(parents=True, exist_ok=True)
    failed = False
    for path in sorted(args.source.glob(f'*{HANDOFF_SUFFIX}')):
        try:
            print(f'{path.name}: {receive_one(path, args.inbox.resolve(), args.notify)}')
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            print(f'{path.name}: {exc}', file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
