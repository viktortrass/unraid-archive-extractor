"""Run with SEVEN_ZIP=/path/to/7zz python3 tests/test_delete.py."""
import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'src/scripts/extract.sh'
BIN = shutil.which(os.getenv('SEVEN_ZIP', '7zz'))
if not BIN:
    raise SystemExit('Set SEVEN_ZIP to a 7-Zip executable')
BIN = str(Path(BIN).resolve())


class DeleteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.job = self.root / 'job'
        self.dest = self.root / 'out'
        self.src = self.root / 'in'
        for folder in (self.job, self.dest, self.src):
            folder.mkdir()
        (self.src / 'a').write_bytes(b'unique')
        (self.dest / 'a').write_bytes(b'old')

    def run_job(self, policy='skip', delete=1, mode='x', kind='zip',
                cancel=False, rc=None, lang='es', corrupt=False):
        arc = self.root / ('sample file.' + kind)
        if kind == 'tar.gz':
            subprocess.run(['tar', '-czf', arc, 'a'], cwd=self.src, check=True)
        else:
            opts = ['-mx0', '-v1024b'] if kind == '7z' else []
            subprocess.run([BIN, 'a', *opts, arc, *sorted(os.listdir(self.src))],
                           cwd=self.src, check=True, stdout=subprocess.DEVNULL)
        if corrupt:
            arc.write_bytes(b'broken zip')
        parts = sorted(self.root.glob('sample file.*'))
        if kind == '7z':
            self.assertGreater(len(parts), 1)
        self.originals = {p: p.read_bytes() for p in parts}
        (self.job / 'volumes').write_bytes(b''.join(os.fsencode(p)+b'\0' for p in parts))
        params = dict(archive=parts[0], dest=self.dest, mode=mode, overwrite=policy,
                      delete=delete, notify=0, chown=0, lang=lang, tarpipe=int(kind=='tar.gz'))
        (self.job / 'params').write_text(''.join(
            f'{k}={base64.b64encode(str(v).encode()).decode()}\n' for k,v in params.items()))
        if cancel:
            (self.job / 'cancel').touch()
        binary = BIN
        if rc is not None:
            binary = self.root / 'stub'
            binary.write_text(f'#!/bin/bash\nexit {rc}\n')
            binary.chmod(0o700)
        # Redirect only absolute Unraid paths in a disposable copy.
        script = SCRIPT.read_text()
        for key in ('BIN', 'DIR', 'NOTIFY'):
            lines = [line for line in script.splitlines() if line.startswith(key+'=')]
            self.assertEqual(len(lines), 1)
            script = script.replace(lines[0], key+'="$TEST_'+key+'"')
        runner = self.root / 'runner'
        runner.write_text(script)
        subprocess.run(['bash', runner, 'job'], cwd=self.root, timeout=30, check=True,
                       env=dict(PATH=os.environ['PATH'], TEST_BIN=str(binary),
                                TEST_DIR=str(self.job), TEST_NOTIFY='/dev/null'))
        self.log = (self.job / 'log').read_text(errors='replace')
        self.state = (self.job / 'state').read_text().strip()
        self.assertEqual(int((self.job / 'exitcode').read_text()), 2 if corrupt else (rc or 0), self.log)

    def kept(self, state='warning'):
        self.assertEqual([p.exists() for p in self.originals],
                         [True]*len(self.originals), self.log)
        for p, data in self.originals.items():
            self.assertEqual(p.read_bytes(), data)
        self.assertEqual(self.state, state, self.log)

    def test_skip(self):
        self.run_job()
        self.assertEqual((self.dest/'a').read_bytes(), b'old')
        self.kept()
        self.assertIn('conservan', self.log)

    def test_partial_split(self):
        data = bytes(range(256))*16
        (self.src/'b').write_bytes(data)
        self.run_job(kind='7z')
        self.assertEqual((self.dest/'a').read_bytes(), b'old')
        self.assertEqual((self.dest/'b').read_bytes(), data)
        self.kept()

    def test_tarpipe(self):
        self.run_job(kind='tar.gz')
        self.assertEqual((self.dest/'a').read_bytes(), b'old')
        self.kept()

    def test_default(self):
        self.run_job('unknown', lang='en')
        self.kept()
        self.assertIn('retained', self.log)

    def test_empty_dest(self):
        (self.dest/'a').unlink()
        self.run_job()
        self.assertEqual((self.dest/'a').read_bytes(), b'unique')
        self.kept()

    def test_overwrite(self):
        self.run_job('overwrite')
        self.assertEqual((self.dest/'a').read_bytes(), b'unique')
        self.assertEqual(self.state, 'done')
        self.assertFalse(any(p.exists() for p in self.originals))

    def test_rename(self):
        self.run_job('rename')
        self.assertEqual((self.dest/'a').read_bytes(), b'old')
        self.assertIn(b'unique', [p.read_bytes() for p in self.dest.iterdir()])
        self.assertEqual(self.state, 'done')
        self.assertFalse(any(p.exists() for p in self.originals))

    def test_no_delete(self):
        self.run_job(delete=0)
        self.kept('done')

    def test_integrity(self):
        self.run_job('overwrite', mode='t')
        self.kept('done')

    def test_warning(self):
        self.run_job('overwrite', rc=1)
        self.kept()

    def test_error(self):
        self.run_job('overwrite', rc=2)
        self.kept('error')

    def test_corrupt_zip(self):
        self.run_job('overwrite', corrupt=True)
        self.kept('error')

    def test_cancel(self):
        self.run_job('overwrite', cancel=True)
        self.kept('cancelled')


if __name__ == '__main__':
    unittest.main()
