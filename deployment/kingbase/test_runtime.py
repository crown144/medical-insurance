"""Run the delivered pair with isolated bind mounts and a Docker test double."""
import json
import shutil
import sys
from pathlib import Path

from test_full_update import FakeDocker
from test_package_split_fix import InstallerFixture


class RuntimeReleaseTests(InstallerFixture):
    def build_scripts(self):
        delivery = self.root / 'air gap'
        shutil.copytree(Path(__file__).resolve().parents[2] / 'release', delivery)
        self.assertEqual(len(list(delivery.iterdir())), 2)
        self.script = delivery / 'deploy-yibao.sh'
        self.archive = next(delivery.glob('*.tar.xz'))
        self.release = delivery / self.archive.name[:-7]
        self.static = self.root / 'portal'
        self.write(self.static, 'index.html', b'old /yibao/')
        self.write(self.app, 'deploy_settings.py', b'# local')
        self.env['STATIC'] = str(self.static)
        (self.root / 'rows').write_text(json.dumps(FakeDocker(self.app, self.static).rows))
        (self.bin / 'docker').write_text(f'#!{sys.executable}\n' + """
import sys, json, os
from pathlib import Path
cmd, *args = sys.argv[1:]
with open(os.environ['CALLS'], 'a') as calls:
    print(cmd, file=calls)
if cmd == 'inspect':
    rows = json.loads(Path(os.environ['ROWS']).read_text())
    print(json.dumps([rows[name] for name in args]))
elif cmd == 'exec':
    if 'cat' in args:
        sys.stdout.buffer.write((Path(os.environ['STATIC']) / args[-1].split('/html/')[1]).read_bytes())
    elif 'nginx' in args and os.environ.get('FAIL_FRONTEND') and Path(os.environ['STATIC'], 'DEPLOY_VERSION.json').exists():
        sys.exit(13)
    elif set(args) & {'--apply','install_split_rule','migrate','flush','seed_hainan_sql_rules'} or 'ALTER TABLE' in str(args):
        sys.exit(99)
    else:
        print('probe')
elif cmd not in ('stop', 'start'):
    sys.exit(99)
""")

    def test_roundtrip(self):
        self.invoke()
        self.assertTrue((self.app / 'tasks/audit_export.py').is_file())
        self.assertEqual((self.app / 'DEPLOY_VERSION.json').read_bytes(),
                         (self.static / 'DEPLOY_VERSION.json').read_bytes())
        self.invoke('--check')
        self.invoke()
        self.assertEqual(self.calls.read_text().splitlines().count('stop'), 1)
        self.invoke('--rollback')
        self.assert_restored()

    def assert_restored(self):
        self.assertEqual((self.static / 'index.html').read_text(), 'old /yibao/')
        self.assertEqual((self.app / 'manage.py').read_text(), '# existing')
        self.assertFalse((self.app / 'tasks/audit_export.py').exists())
        self.assertEqual((self.app / '.env').read_text(), 'preserve')
        self.assertEqual((self.app / 'deploy_settings.py').read_text(), '# local')
        self.assertEqual(json.loads((self.release / 'DEPLOY_STATE.json').read_text())['status'], 'rolled_back')

    def test_automatic_rollback(self):
        self.env['FAIL_FRONTEND'] = '1'
        self.invoke(success=False)
        self.assert_restored()

    def test_damaged_archive(self):
        with self.archive.open('ab') as stream:
            stream.write(b'x')
        self.invoke(success=False)
        self.assertFalse(self.release.exists())
        self.assertFalse(self.calls.exists())

    def test_split(self):
        for component in ('backend', 'frontend'):
            self.invoke('--deploy', component)
            self.invoke('--check', component)
            self.invoke('--rollback')
            self.assert_restored()
            shutil.rmtree(self.release)


if __name__ == '__main__':
    import unittest
    unittest.main()
