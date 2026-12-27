"""Exercise the offline installer against temporary bind mounts and fake Docker."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import package_split_fix as build
from test_full_update import FakeDocker


class InstallerFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = self.root / 'app'
        self.app.mkdir()
        (self.app / 'manage.py').write_text('# existing')
        (self.app / '.env').write_text('preserve')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        docker = self.bin / 'docker'
        docker.write_text('''#!/bin/sh
echo "$1" >> "$CALLS"
case "$1" in
    inspect) cat "$ROWS" ;;
    exec)
        for arg in "$@"; do
            case "$arg" in
                --apply|install_split_rule|check_split_source|seed_hainan_sql_rules|migrate|flush) exit 99 ;;
                check) if [ "$FAIL_CHECK" = 1 ]; then exit 12; fi ;;
            esac
        done
        echo probe ;;
    stop|start) ;;
    *) exit 99 ;;
esac
''')
        docker.chmod(0o755)
        (self.bin / 'python3').symlink_to(sys.executable)
        # Replace the updater's HTTP health probe in child processes only.
        (self.bin / 'sitecustomize.py').write_text(
            'import contextlib, types, urllib.request\n'
            'urllib.request.urlopen = lambda *a, **kw: contextlib.nullcontext(types.SimpleNamespace(status=200))\n')
        self.calls = self.root / 'calls'
        rows = self.root / 'rows'
        rows.write_text(json.dumps(FakeDocker(self.app, None).inspect(['yibao-backend-1012', 'yibao-celery-1012'])))
        self.env = {'PATH': str(self.bin) + os.pathsep + os.environ['PATH'], 'PYTHONPATH': str(self.bin),
                    'CALLS': str(self.calls), 'ROWS': str(rows), 'PYTHONDONTWRITEBYTECODE': '1',
                    'YIBAO_HEALTH_URL': 'file:///disabled'}
        self.build_scripts()

    def build_scripts(self):
        folder = build.ROOT / 'outputs'
        if not all((folder / name).exists() for name in (build.MAIN, build.PATCH, build.PREVIOUS, build.EMR)):
            self.skipTest('Requires all four original 12/17 release files')
        self.versions, _ = build.baselines(folder)
        self.final = self.versions['emr'][1].copy()
        for name in build.CHANGES:
            if name == build.HISTORY and not (build.ROOT / build.APP / name).exists():
                continue
            self.final[name] = (build.ROOT / build.APP / name).read_bytes()
            self.write(self.root / build.APP, name, self.final[name])
        with patch.object(build, 'ROOT', self.root):
            self.script = build.package(folder, self.root / 'first', date(2026, 12, 17))
            second = build.package(folder, self.root / 'second', date(2026, 12, 17))
            self.assertEqual(second.read_bytes(), self.script.read_bytes())
            self.assertTrue(self.script.name.startswith('yibao-split-history-'))
        subprocess.run(['bash', '-n', self.script], check=True)

    @staticmethod
    def write(base, name, data):
        path = base / name
        if data is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def install_baseline(self, variant):
        for name, data in self.versions[variant][1].items():
            self.write(self.app, name, data)

    def invoke(self, *args, success=True, script=None):
        result = subprocess.run(['bash', script or self.script, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)

    def exercise(self, variant):
        self.install_baseline(variant)
        self.invoke()
        self.invoke('backend', '--check')
        for name, data in self.final.items():
            path = self.app / name
            self.assertEqual(path.read_bytes() if path.exists() else None, data)
        state = json.loads((self.script.with_suffix('') / 'backend' / variant / 'DEPLOY_STATE.json').read_text())
        changed = {name for name, old in self.versions[variant][1].items() if old != self.final[name]}
        self.assertEqual({r['name'] for r in state['backend_files']}, changed)
        self.assertFalse(state['frontend_changed'])
        self.assertEqual(self.calls.read_text().splitlines().count('stop'), 1)
        self.invoke('--rollback')
        for name, data in self.versions[variant][1].items():
            target = self.app / name
            self.assertEqual(target.read_bytes() if target.exists() else None, data)
        self.assertEqual((self.app / '.env').read_text(), 'preserve')

class SplitPackageTests(InstallerFixture):
    def test_main(self):
        self.exercise('main')

    def test_late(self):
        self.exercise('late')

    def test_split(self):
        self.exercise('split')

    def test_emr(self):
        self.exercise('emr')

    def test_failed_runtime_check_restores_previously_installed_emr(self):
        self.install_baseline('emr')
        self.env['FAIL_CHECK'] = '1'
        self.invoke(success=False)
        state = json.loads((self.script.with_suffix('') / 'backend/emr/DEPLOY_STATE.json').read_text())
        self.assertEqual(state['status'], 'rolled_back')
        for name, data in self.versions['emr'][1].items():
            path = self.app / name
            self.assertEqual(path.read_bytes() if path.exists() else None, data)
        self.assertEqual((self.app / '.env').read_text(), 'preserve')

    def test_upgrade_and_rollback_with_previous_installer(self):
        # Reproduce the actual installation chain, including the previous
        # script's own backup and deployment state, inside the temporary root.
        previous = self.script.parent / build.PREVIOUS
        data = (build.ROOT / 'outputs' / build.PREVIOUS).read_bytes()
        self.assertEqual(build.digest(data), '7a3829537f6f59ecb60bf3cb281c5b331c56226a72b7a45c34c6be00b3a2ce4a')
        previous.write_bytes(data)
        emr = self.script.parent / build.EMR
        data = (build.ROOT / 'outputs' / build.EMR).read_bytes()
        self.assertEqual(build.digest(data), '0b4abf63b6a7287b2dfe7f574f213c4ed25751f031717a11929197a2793ac39f')
        emr.write_bytes(data)
        self.install_baseline('late')
        self.invoke(script=previous)
        self.invoke('--check', script=previous)
        self.invoke(script=emr)
        self.invoke('--check', script=emr)
        self.invoke()
        self.invoke('--check')
        self.invoke('--rollback')
        self.invoke('--check', script=emr)
        self.invoke('--rollback', script=emr)
        self.invoke('--check', script=previous)
        self.invoke('--rollback', script=previous)
        for name, data in self.versions['late'][1].items():
            path = self.app / name
            self.assertEqual(path.read_bytes() if path.exists() else None, data)

    def test_optional_change_and_new_module_only_installed_when_needed(self):
        name = 'cases/hainan.py'
        original = self.versions['emr'][1][name]
        self.write(self.root / build.APP, build.HISTORY, b'# synthetic history module')
        for changed in (False, True):
            with self.subTest(changed=changed):
                revision = original + (b'\n# synthetic change\n' if changed else b'')
                self.write(self.root / build.APP, name, revision)
                folder = build.ROOT / 'outputs'
                with patch.object(build, 'ROOT', self.root):
                    script = build.package(folder, self.root / str(changed), date(2026, 12, 17))
                self.install_baseline('emr')
                if not changed:
                    self.write(self.app, name, b'# unrelated customization')
                self.invoke(script=script)
                self.invoke('--check', script=script)
                self.assertEqual((self.app / name).read_bytes(), revision if changed else b'# unrelated customization')
                state = json.loads((script.with_suffix('') / 'backend/emr/DEPLOY_STATE.json').read_text())
                installed = {r['name'] for r in state['backend_files']}
                self.assertIn(build.HISTORY, installed)
                self.assertTrue(build.REQUIRED <= installed)
                self.assertEqual(name in installed, changed)
                self.invoke('--rollback', script=script)
                self.assertFalse((self.app / build.HISTORY).exists())
                self.assertEqual((self.app / name).read_bytes(), original if changed else b'# unrelated customization')

    def test_new_module_must_not_replace_local_file(self):
        folder = build.ROOT / 'outputs'
        self.write(self.root / build.APP, build.HISTORY, b'# new module')
        with patch.object(build, 'ROOT', self.root):
            script = build.package(folder, self.root / 'new', date(2026, 12, 17))
        self.install_baseline('emr')
        self.write(self.app, build.HISTORY, b'# existing local file')
        self.invoke(script=script, success=False)
        self.assertNotIn('stop', self.calls.read_text().splitlines())
        self.assertEqual((self.app / build.HISTORY).read_bytes(), b'# existing local file')

    def test_discharge_files_are_checked_before_overwrite(self):
        for name in build.DISCHARGE_RULE_FILES:
            with self.subTest(name=name):
                self.install_baseline('split')
                self.write(self.app, name, b'# hospital customization')
                self.invoke(success=False)
                self.assertEqual((self.app / name).read_bytes(), b'# hospital customization')
        self.assertNotIn('stop', self.calls.read_text().splitlines())

    def test_missing_required_change_blocks_build(self):
        folder = build.ROOT / 'outputs'
        name = build.SPLIT
        self.write(self.root / build.APP, name, self.versions['emr'][1][name])
        with patch.object(build, 'ROOT', self.root), self.assertRaisesRegex(RuntimeError, name):
            build.package(folder, self.root / 'incomplete', date(2026, 12, 17))

    def test_mixed_or_custom_code_is_rejected_before_stop(self):
        self.install_baseline('main')
        self.write(self.app, build.SPLIT, self.versions['late'][1][build.SPLIT])
        self.invoke(success=False)
        self.install_baseline('late')
        self.write(self.app, build.NEW_COMMAND, b'# local command')
        self.invoke(success=False)
        self.assertEqual((self.app / build.NEW_COMMAND).read_bytes(), b'# local command')
        self.install_baseline('split')
        self.write(self.app, 'tasks/tasks.py', self.versions['late'][1]['tasks/tasks.py'])
        self.invoke(success=False)
        self.install_baseline('emr')
        self.write(self.app, 'tasks/tasks.py', self.versions['split'][1]['tasks/tasks.py'])
        self.invoke(success=False)
        self.assertNotIn('stop', self.calls.read_text().splitlines())

    def test_rollback_preserves_later_customizations(self):
        self.install_baseline('late')
        self.invoke()
        self.write(self.app, build.SPLIT, b'# local change')
        self.invoke('--check', success=False)
        self.invoke('--rollback', success=False)
        self.assertEqual((self.app / build.SPLIT).read_bytes(), b'# local change')
        self.assertEqual(self.calls.read_text().splitlines().count('stop'), 1)

    def test_damaged_backup_is_rejected_before_stop(self):
        self.install_baseline('main')
        self.invoke()
        state = json.loads((self.script.with_suffix('') / 'backend/main/DEPLOY_STATE.json').read_text())
        self.write(Path(state['backend_backup']), build.SPLIT, b'# changed backup')
        self.invoke('--rollback', success=False)
        self.assertEqual((self.app / build.SPLIT).read_bytes(), self.final[build.SPLIT])
        self.assertEqual(self.calls.read_text().splitlines().count('stop'), 1)


if __name__ == '__main__':
    unittest.main()
