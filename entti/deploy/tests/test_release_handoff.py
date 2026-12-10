import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


SCRIPT = Path(__file__).resolve().parents[1] / 'release_handoff.py'


class ReleaseHandoffTest(unittest.TestCase):
    def test_damaged_copy_retry_and_deduplication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / '离线 中转'
            source.mkdir()
            inbox = root / '本机 收件箱'
            archive = source / 'entti-v9.9.9.zip'
            with ZipFile(archive, 'w') as bundle:
                bundle.writestr('DEPLOY.md', 'test-only package')
            original = archive.read_bytes()
            checksum = hashlib.sha256(original).hexdigest()
            archive.with_suffix('.zip.sha256').write_text(f'{checksum}  {archive.name}\n', encoding='utf-8')

            def run(*arguments):
                return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)],
                                      capture_output=True, text=True, timeout=30)

            prepared = run('prepare', archive)
            self.assertEqual(prepared.returncode, 0, prepared.stderr)

            callback = root / '模拟协作者.py'
            attempts = root / 'attempts.txt'
            callback.write_text(
                'from pathlib import Path\n'
                'import sys\n'
                'attempts, request = map(Path, sys.argv[1:])\n'
                "assert 'entti-v9.9.9' in request.read_text(encoding='utf-8')\n"
                'retry = attempts.exists()\n'
                "with attempts.open('a', encoding='utf-8') as log: log.write('submit\\n')\n"
                'sys.exit(0 if retry else 1)\n', encoding='utf-8')
            command = ('receive', source, inbox, '--notify', sys.executable, callback, attempts)
            archive.write_bytes(original[:-1])
            damaged = run(*command)
            self.assertEqual(damaged.returncode, 1, damaged.stderr)
            self.assertFalse(attempts.exists())
            self.assertFalse((inbox / archive.name).exists())

            archive.write_bytes(original)
            retry_later = run(*command)
            self.assertEqual(retry_later.returncode, 1, retry_later.stderr)
            receipt = inbox / (archive.name + '.submitted')
            self.assertFalse(receipt.exists())
            submitted = run(*command)
            self.assertEqual(submitted.returncode, 0, submitted.stderr)
            self.assertEqual(receipt.read_text(encoding='utf-8').strip(), checksum)
            again = run(*command)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual(attempts.read_text(encoding='utf-8').splitlines(), ['submit', 'submit'])
            self.assertEqual((inbox / archive.name).read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
