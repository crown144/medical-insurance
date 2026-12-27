"""Verify release contents and run the extracted CLI with a recording Docker stub."""
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

from package_backend import ROOT, APP, package
from deployment_context import context


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.work = Path(cls.temp.name)
        cls.archive = package(ROOT, cls.work / 'output')
        cls.extract = cls.work / 'extracted'
        cls.extract.mkdir()
        with tarfile.open(cls.archive) as tar:
            tar.extractall(cls.extract, filter='data')
        cls.release = next(cls.extract.iterdir())

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_complete_working_tree_code_and_no_deployment_credentials(self):
        for name in ['data_adapter/source_db.py', 'kingbase_settings.py',
                     'yibao_kingbase/adapters.py',
                     'yibao_kingbase/apps.py', 'yibao_kingbase/_django/DJANGO_LICENSE']:
            self.assertEqual((self.release / APP / name).read_bytes(), (ROOT / APP / name).read_bytes())
        files = [p for p in self.release.rglob('*') if p.is_file()]
        self.assertFalse(any(p.name.startswith('.env') or p.name == 'deploy_settings.py' for p in files))
        self.assertFalse(any('medical-insurance-system-front' in p.parts or 'outputs' in p.parts for p in files))
        self.assertFalse(any(p.suffix in {'.sql', '.whl', '.sqlite3', '.zip'} for p in files))
        for path in files:
            if path.suffix == '.py':
                ast.parse(path.read_bytes(), filename=str(path))

    def test_all_archived_files_match_manifest(self):
        checked = set()
        for line in (self.release / 'SHA256SUMS').read_text().splitlines():
            expected, name = line.split('  ', 1)
            self.assertEqual(hashlib.sha256((self.release / name).read_bytes()).hexdigest(), expected, name)
            checked.add(name)
        actual = {str(p.relative_to(self.release)) for p in self.release.rglob('*') if p.is_file()}
        self.assertEqual(actual, checked | {'SHA256SUMS'})
        self.assertNotIn('RELEASE_NAME', (self.release / '使用说明.md').read_text())
        version = json.loads((self.release / 'DEPLOY_VERSION.json').read_text())
        self.assertTrue(version['working_tree_snapshot'])
        self.assertEqual(version['image'], (self.release / 'IMAGE_TAG').read_text().strip())
        self.assertEqual(version['image'], 'yibao:kingbase-test')
        self.assertFalse(version['build_required'])
        self.assertFalse((self.release / 'build.sh').exists())

    def run_stubbed(self, command):
        case = Path(tempfile.mkdtemp(dir=self.work))
        backend = case / 'backend'
        (backend / 'medical_audit_project').mkdir(parents=True)
        for rel in ['.env', 'docker-compose.yml', 'medical_audit_project/deploy_settings.py']:
            (backend / rel).write_text('')
        (backend / 'medical_audit_project/deploy_settings.py').write_text('# site-only-settings')
        stub = case / 'docker'
        stub.write_text(f'#!{sys.executable}\nimport hashlib,json,os,sys\nfrom pathlib import Path\n'
                        'args=sys.argv[1:]\nresult={"args":args}\n'
                        'for arg in args:\n'
                        ' if arg.endswith(":/app:ro"):\n'
                        '  stage=Path(arg[:-len(":/app:ro")])\n'
                        '  result["stage"]=str(stage)\n'
                        '  result["code_hash"]=hashlib.sha256((stage/"kingbase_settings.py").read_bytes()).hexdigest()\n'
                        '  result["site"]=(stage/"deploy_settings.py").read_text()\n'
                        'result["tools_dir"]=os.environ.get("YIBAO_KINGBASE_TOOLS_DIR")\n'
                        'Path(os.environ["CAPTURE"]).write_text(json.dumps(result))\n')
        stub.chmod(0o755)
        (case / 'docker-compose').symlink_to(stub)
        env = {**os.environ, 'PATH': str(case) + os.pathsep + os.environ['PATH'],
               'YIBAO_BACKEND_ROOT': str(backend), 'KB_NAME': 'accepted-copy',
               'KB_HOST': 'gateway', 'KB_USER': 'test-user', 'KB_PASSWORD': 'test-only-secret',
               'CAPTURE': str(case / 'capture.json')}
        subprocess.run(['bash', str(self.release / command[0]), *command[1:]], env=env, check=True)
        return json.loads((case / 'capture.json').read_text()), backend

    def test_release_check_reuses_image_and_stages_new_code_with_site_settings(self):
        result, backend = self.run_stubbed(['check.sh', '--prepare-portal', '--apply'])
        args = result['args']
        self.assertIn('yibao:kingbase-test', args)
        self.assertEqual(result['code_hash'], hashlib.sha256((self.release / APP / 'kingbase_settings.py').read_bytes()).hexdigest())
        self.assertEqual(result['site'], '# site-only-settings')
        self.assertFalse(Path(result['stage']).exists(), 'temporary settings copy must be removed')
        self.assertIn(f'{self.release}/deployment/kingbase:/opt/yibao-kingbase:ro', args)
        self.assertEqual(args[-2:], ['/opt/yibao-kingbase/prepare_portal_tables.py', '--apply'])
        self.assertNotIn('test-only-secret', ' '.join(args))

    def test_compose_wrapper_supplies_tools_mount_and_existing_project(self):
        result, backend = self.run_stubbed(['dc', 'config', '--quiet'])
        self.assertEqual(result['args'], ['-p', 'yibao-backend-1012', '-f', f'{backend}/docker-compose.yml',
                                         '-f', f'{self.release}/deployment/kingbase/compose-kingbase.yml',
                                         'config', '--quiet'])
        self.assertEqual(result['tools_dir'], str(self.release / 'deployment/kingbase'))

    def test_image_preflight_never_builds_or_installs(self):
        result, backend = self.run_stubbed(['check-image.sh'])
        args = result['args']
        self.assertEqual(args[:7], ['run', '--rm', '--network', 'none', '--entrypoint', 'python', 'yibao:kingbase-test'])
        self.assertIn('import platform, sys, django, ksycopg2', args[-1])

    def run_deploy(self, failure=''):
        case = Path(tempfile.mkdtemp(dir=self.work))
        backend = case / 'backend'
        app = backend / 'medical_audit_project'
        app.mkdir(parents=True)
        (app / 'manage.py').write_text('# original-code')
        (app / 'deploy_settings.py').write_text('# original-site-config')
        (app / 'local_settings.py').write_text('# keep-local')
        (backend / '.env').write_text('DB_PASSWORD=original-test-only\n')
        (backend / 'docker-compose.yml').write_text('# existing-compose')
        (backend / 'compose-extra.yml').write_text('# existing-extra')
        stub = case / 'docker'
        stub.write_text(f'#!{sys.executable}\n' + '''
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
root = Path(os.environ['FAKE_ROOT'])
state = root / 'started'
with (root / 'events.jsonl').open('a') as log:
    log.write(json.dumps({'tool': Path(sys.argv[0]).name, 'args': args}) + '\\n')
failure = os.environ.get('FAKE_FAILURE', '')
if Path(sys.argv[0]).name == 'docker-compose':
    if 'stop' in args:
        state.unlink(missing_ok=True)
    if 'run' in args and failure == 'runtime-check':
        sys.exit(2)
    if 'up' in args:
        state.touch()
    sys.exit(0)
if args[:2] == ['image', 'inspect']:
    sys.exit(2 if failure == 'missing-image' else 0)
if args[0] == 'inspect':
    rows = []
    for service in ['backend', 'celery']:
        rows.append({'Name': service, 'State': {'Running': state.exists()},
            'Mounts': [{'Destination': '/app', 'Type': 'bind', 'Source': str(root / 'backend/medical_audit_project')}],
            'Config': {'Image': 'yibao:kingbase-test' if state.exists() else 'yibao:v1',
                'Cmd': ['gunicorn', 'medical_audit_project.wsgi'] if service == 'backend' else ['celery', '-A', 'medical_audit_project', 'worker'],
                'Env': ['DJANGO_SETTINGS_MODULE=kingbase_settings', 'KB_NAME=' + os.environ['KB_NAME']],
                'Labels': {'com.docker.compose.project': 'actual-existing-project',
                    'com.docker.compose.project.config_files': str(root / 'backend/docker-compose.yml') + ',' + str(root / 'backend/compose-extra.yml')}}})
    print(json.dumps(rows))
if args[0] == 'run' and failure == 'host-check' and any('smoke_kingbase.py' in a for a in args):
    sys.exit(2)
''')
        stub.chmod(0o755)
        (case / 'docker-compose').symlink_to(stub)
        (case / 'python3').symlink_to(sys.executable)
        curl = case / 'curl'
        curl.write_text('#!/bin/sh\nexit 0\n')
        curl.chmod(0o755)
        env = {**os.environ, 'PATH': str(case) + os.pathsep + os.environ['PATH'],
               'FAKE_ROOT': str(case), 'FAKE_FAILURE': failure,
               'KB_NAME': 'accepted-copy', 'KB_PASSWORD': 'hidden-test-only',
               'KB_HOST': 'gateway', 'KB_USER': 'test-user'}
        env.pop('YIBAO_BACKEND_ROOT', None)
        env.pop('YIBAO_ORIGINAL_COMPOSE_FILES', None)
        shutil.copy2(self.archive, case / self.archive.name)
        shutil.copy2(self.work / 'output/install-kingbase.sh', case / 'install-kingbase.sh')
        result = subprocess.run(['bash', str(case / 'install-kingbase.sh')], env=env,
                                capture_output=True, text=True)
        events = [json.loads(line) for line in (case / 'events.jsonl').read_text().splitlines()]
        self.assertNotIn('hidden-test-only', result.stdout + result.stderr + json.dumps(events))
        return result, case, events

    def test_one_click_deploy_updates_code_preserves_site_and_starts_both(self):
        result, case, events = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('DEPLOYMENT_COMPLETED', result.stdout)
        app = case / 'backend/medical_audit_project'
        self.assertEqual((app / 'deploy_settings.py').read_text(), '# original-site-config')
        self.assertEqual((app / 'local_settings.py').read_text(), '# keep-local')
        self.assertEqual((case / 'backend/.env').read_text(), 'DB_PASSWORD=original-test-only\n')
        self.assertEqual((app / 'kingbase_settings.py').read_bytes(), (self.release / APP / 'kingbase_settings.py').read_bytes())
        backups = list(case.glob('code-before-*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / 'manage.py').read_text(), '# original-code')
        compose = [event['args'] for event in events if event['tool'] == 'docker-compose']
        self.assertTrue(any('up' in args and args[-2:] == ['backend', 'celery'] for args in compose))
        for args in compose:
            self.assertEqual(args[:2], ['-p', 'actual-existing-project'])
            self.assertIn(str((case / 'backend/compose-extra.yml').resolve()), args)
        self.assertFalse(any(event['args'][0] in {'build', 'pull', 'load'} for event in events))

    def test_preflight_failure_does_not_stop_or_modify_original_services(self):
        result, case, events = self.run_deploy('host-check')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((case / 'backend/medical_audit_project/manage.py').read_text(), '# original-code')
        self.assertFalse(any('stop' in e['args'] or 'up' in e['args'] for e in events))
        self.assertFalse(list(case.glob('code-before-*')))

    def test_runtime_failure_keeps_backup_and_never_starts_worker(self):
        result, case, events = self.run_deploy('runtime-check')
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(list(case.glob('code-before-*')))
        self.assertFalse(any('up' in e['args'] for e in events))
        self.assertGreaterEqual(sum('stop' in e['args'] for e in events), 2)

    def test_context_rejects_hardcoded_mysql_settings(self):
        case = Path(tempfile.mkdtemp(dir=self.work))
        app = case / 'medical_audit_project'
        app.mkdir()
        (app / 'manage.py').write_text('')
        compose = case / 'docker-compose.yml'
        compose.write_text('')
        row = {'Mounts': [{'Type': 'bind', 'Destination': '/app', 'Source': str(app)}],
               'Config': {'Cmd': ['gunicorn', '--settings=deploy_settings'], 'Labels': {
                   'com.docker.compose.project': 'existing', 'com.docker.compose.project.config_files': str(compose)}}}
        with self.assertRaisesRegex(ValueError, 'overrides Django settings'):
            context([row, row])


if __name__ == '__main__':
    unittest.main(verbosity=2)
