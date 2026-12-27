"""Use real archived baselines, temporary bind mounts and simulated Docker."""
from datetime import date
import json
import subprocess
import sys
import unittest

from test_package_split_fix import InstallerFixture
from test_full_update import FakeDocker
import package_rule_repair as build


class RepairInstallerTests(InstallerFixture):
    def build_scripts(self):
        folder = build.ROOT / 'outputs'
        self.versions, _ = build.baselines(folder)
        self.final = self.versions['history'][1].copy()
        for name in build.NEW | build.CHANGED | build.EXPORT_FILES | build.SOURCE_FILES:
            self.final[name] = (build.ROOT / build.APP / name).read_bytes()
        self.script = build.package(folder, self.root / 'first', date(2026, 12, 26))
        second = build.package(folder, self.root / 'second', date(2026, 12, 26))
        self.assertEqual(self.script.read_bytes(), second.read_bytes())
        subprocess.run(['bash', '-n', self.script], check=True)

    def test_main(self):
        self.exercise('main')

    def test_late(self):
        self.exercise('late')

    def test_split(self):
        self.exercise('split')

    def test_emr(self):
        self.exercise('emr')

    def test_history(self):
        self.exercise('history')

    def test_first_audit_release(self):
        self.exercise('audit')

    def test_excel_release(self):
        self.exercise('excel')

    def test_full_source_release(self):
        self.exercise('snapshot')

    def test_refuse_local_change_before_stop(self):
        self.install_baseline('history')
        self.write(self.app, 'engine/over_standard_v2.py', b'# site-specific custom rule')
        self.invoke(success=False)
        self.assertNotIn('stop', self.calls.read_text())

    def test_failure_reverts_including_new_modules(self):
        self.install_baseline('history')
        self.env['FAIL_CHECK'] = '1'
        self.invoke(success=False)
        for name, expected in self.versions['history'][1].items():
            path = self.app / name
            self.assertEqual(path.read_bytes() if path.exists() else None, expected)


class CombinedTests(InstallerFixture):
    def build_scripts(self):
        folder = build.ROOT / 'outputs'
        self.versions, _ = build.baselines(folder)
        self.install_baseline('history')
        self.script = build.combined(folder, self.root / 'release', date(2026, 12, 26))
        self.static = self.root / 'static'
        self.static.mkdir()
        (self.static / 'index.html').write_text('old /yibao/')
        self.env['STATIC'] = str(self.static)
        (self.root / 'rows').write_text(json.dumps(FakeDocker(self.app, self.static).rows))
        (self.bin / 'docker').write_text(f'#!{sys.executable}\n' + """
import sys,json,os
from pathlib import Path
cmd,*args = sys.argv[1:]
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
    elif set(args) & {'--apply','install_split_rule','migrate','flush','seed_hainan_sql_rules'}:
        sys.exit(99)
    else:
        print('probe')
elif cmd not in ('stop', 'start'):
    sys.exit(99)
""")

    def test_combined(self):
        self.invoke()
        self.invoke('--check')
        self.assertTrue((self.app / 'engine/rule_locations.py').is_file())
        self.assertTrue((self.app / 'tasks/audit_export.py').is_file())
        self.assertTrue((self.app / 'tasks/audit_checks.py').is_file())
        self.invoke('--rollback')
        self.assertFalse((self.app / 'engine/rule_locations.py').exists())
        self.assertFalse((self.app / 'tasks/audit_export.py').exists())
        self.assertEqual((self.static / 'index.html').read_text(), 'old /yibao/')

    def test_separate(self):
        self.invoke('backend')
        self.invoke('frontend')
        self.invoke('backend', '--check')
        self.invoke('frontend', '--check')
        self.invoke('frontend', '--rollback')
        self.invoke('backend', '--rollback')

    def test_failed_frontend_restores_both(self):
        self.env['FAIL_FRONTEND'] = '1'
        self.invoke(success=False)
        self.assertEqual((self.static / 'index.html').read_text(), 'old /yibao/')
        self.assertFalse((self.app / 'engine/rule_locations.py').exists())
        self.assertEqual(self.calls.read_text().splitlines().count('stop'), 4)


if __name__ == '__main__':
    unittest.main()
