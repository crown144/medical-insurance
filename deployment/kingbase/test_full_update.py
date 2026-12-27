"""Offline deployment tests: real files, simulated Docker, no server or model."""
import copy
from datetime import date
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from prepare_hainan_schema import prepare
import prepare_audit_feedback as audit_schema
import package_audit_patch as audit_patch
import package_full_release as bundles


SPEC = importlib.util.spec_from_file_location(
    'kingbase_full_update_under_test', Path(__file__).with_name('update_existing.py'))
update = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(update)


class FakeDocker:
    """Only the Docker operations made by the updater are implemented."""

    def __init__(self, app, static):
        self.calls = []
        self.inspections = []
        self.fail_check = False
        self.fail_dependencies = False
        self.fail_hainan_schema = False
        self.fail_seed = False
        self.fail_knowledge = False
        self.fail_knowledge_read = False
        self.fail_feedback_schema = False
        self.fail_split_install = False
        self.fail_feedback_signing = False
        self.app = app
        common_env = [
            'DJANGO_SETTINGS_MODULE=kingbase_settings', 'KB_HOST=private-db',
            'KB_PORT=55432', 'KB_NAME=existing-db', 'KB_USER=existing-user',
            'KB_PASSWORD=test-only-local-password',
            'RULE_COMPILE_LLM_BASE_URL=http://existing-model:9234/v1',
        ]
        self.rows = {}
        for name in ['yibao-backend-1012', 'yibao-celery-1012']:
            self.rows[name] = {
                'Name': '/' + name, 'State': {'Running': True},
                'Config': {'Image': 'yibao:kingbase-test', 'Env': common_env[:],
                           'Entrypoint': None, 'Cmd': ['existing-command']},
                'Mounts': [{'Type': 'bind', 'Source': str(app), 'Destination': '/app'}],
            }
        self.rows['yibao_front_0830'] = {
            'Name': '/yibao_front_0830', 'State': {'Running': True},
            'Config': {'Image': 'existing-nginx:offline', 'Env': []},
            'Mounts': [{'Type': 'bind', 'Source': str(static),
                        'Destination': '/usr/share/nginx/html'}],
        }
        self.static = static

    def inspect(self, names):
        self.inspections.append(list(names))
        return [copy.deepcopy(self.rows[name]) for name in names]

    def add_bind(self, name, source, destination):
        self.rows[name]['Mounts'].append({
            'Type': 'bind', 'Source': str(source), 'Destination': destination,
        })

    def run(self, args, capture=False, data=None, timeout=180):
        self.calls.append((list(args), data))
        if args[:2] == ['docker', 'stop']:
            for name in args[4:]:
                self.rows[name]['State']['Running'] = False
        elif args[:2] == ['docker', 'start']:
            for name in args[2:]:
                self.rows[name]['State']['Running'] = True
        elif args[:2] == ['docker', 'exec']:
            if data == b'audit-feedback-schema' and self.fail_feedback_schema:
                raise subprocess.CalledProcessError(1, args)
            if args[-2:] == ['manage.py', 'install_split_rule'] and self.fail_split_install:
                raise subprocess.CalledProcessError(1, args)
            if args[-1] == update.SIGNING_PROBE:
                return b'probe-output\n'
            if args[-1] == update.VERIFY_SIGNING_PROBE:
                if data != b'probe-output':
                    raise AssertionError('The signing probe must be sent through stdin')
                if self.fail_feedback_signing:
                    raise subprocess.CalledProcessError(1, args)
            if args[-1] == update.STAGED_KNOWLEDGE and self.fail_knowledge:
                raise subprocess.CalledProcessError(1, args)
            if args[-1] == update.KNOWLEDGE_CHECK and self.fail_knowledge_read:
                raise subprocess.CalledProcessError(1, args)
            if self.fail_dependencies and 'import django, ksycopg2;' in args[-1]:
                raise subprocess.CalledProcessError(1, args)
            if args[-2:] == ['manage.py', 'check'] and self.fail_check:
                raise subprocess.CalledProcessError(1, args)
            if data == b'reviewed-hainan-schema-script' and self.fail_hainan_schema:
                raise subprocess.CalledProcessError(1, args)
            if args[-2:] == ['manage.py', 'seed_hainan_sql_rules']:
                seed = self.app / 'sql_analysis/management/commands/seed_hainan_sql_rules.py'
                if seed.read_text() != 'new-seed-command':
                    raise AssertionError('Source files must be staged locally before seeding')
                if self.fail_seed:
                    raise subprocess.CalledProcessError(1, args)
            if args[-2:] == ['cat', '/usr/share/nginx/html/index.html']:
                return (self.static / 'index.html').read_bytes()
        else:
            raise AssertionError('Unexpected Docker command: ' + repr(args))
        return b''


class FullUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.release = self.base / 'release'
        self.app_source = self.release / 'medical-insurance-system-backend/medical_audit_project'
        self.front_source = self.release / 'frontend-dist'
        self.app = self.base / 'existing-backend/medical_audit_project'
        self.static = self.base / 'existing-front/dist-1012'
        self.state_path = self.release / 'DEPLOY_STATE.json'
        for directory in [self.app_source, self.front_source, self.app, self.static]:
            directory.mkdir(parents=True)
        self.write(self.app / 'manage.py', 'old-manage')
        self.write(self.app / 'rules/existing.py', 'old-rule')
        self.write(self.app / 'medical_audit_project/deploy_settings.py', 'production-settings')
        self.write(self.app / '.env', 'production-environment')
        self.write(self.app / '.env.hainan-emr-url', 'site-only-emr-config')
        self.write(self.app / 'media/keep.txt', 'existing-upload')
        self.write(self.static / 'index.html', 'old-index')
        self.write(self.static / 'js/stale.js', 'stale-old-chunk')
        self.write(self.static / '_app.config.js', 'old-api-config')
        self.write(self.app_source / 'manage.py', 'new-manage')
        self.write(self.app_source / 'rules/existing.py', 'new-rule')
        self.write(self.app_source / 'new_package/nested/new.py', 'new-module')
        self.write(self.app_source / 'sql_analysis/management/commands/seed_hainan_sql_rules.py', 'new-seed-command')
        self.write(self.front_source / 'index.html', 'new-index')
        self.write(self.front_source / 'js/new.js', 'new-chunk')
        self.write(self.front_source / '_app.config.js', 'new-api-config')
        self.write(self.release / 'DEPLOY_VERSION.json', json.dumps({'release': 'test-release'}))
        self.write(self.release / 'deployment/kingbase/prepare_rule_schema.py', 'reviewed-schema-script')
        self.write(self.release / 'deployment/kingbase/prepare_hainan_schema.py', 'reviewed-hainan-schema-script')
        self.checksums()
        self.docker = FakeDocker(self.app, self.static)
        patches = [
            patch.multiple(update, ROOT=self.release, APP=self.app_source,
                           FRONT=self.front_source, STATE=self.state_path),
            patch.object(update, 'run', side_effect=self.docker.run),
            patch.object(update, 'inspect', side_effect=self.docker.inspect),
            patch.object(update, 'wait_backend'),
            patch('sys.stdout', new_callable=io.StringIO),
            patch.dict(os.environ, {}, clear=True),
        ]
        self.patches = [item.start() for item in patches]
        for item in patches:
            self.addCleanup(item.stop)

    @staticmethod
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
        path.chmod(0o644)

    def checksums(self):
        entries = []
        for file in sorted(self.release.rglob('*')):
            if file.is_file() and file.name != 'SHA256SUMS':
                entries.append(hashlib.sha256(file.read_bytes()).hexdigest()
                               + '  ' + str(file.relative_to(self.release)) + '\n')
        (self.release / 'SHA256SUMS').write_text(''.join(entries))

    def state(self):
        return json.loads(self.state_path.read_text())

    def include_knowledge(self):
        self.write(self.app_source / 'knowledge/management/commands/prepare_knowledge.py', 'new-command')
        self.write(self.app_source / 'knowledge/urls.py', 'new-routes')
        self.write(self.app_source / 'medical_audit_project/__init__.py', '')
        self.write(self.release / 'DEPLOY_VERSION.json', json.dumps({
            'release': 'knowledge-release', 'prepare_knowledge': True,
        }))
        self.checksums()

    def include_audit_feedback(self):
        self.write(self.app_source / 'tasks/migrations/0008_task_rule_issues.py', 'prior-migration')
        self.write(self.release / 'deployment/kingbase/prepare_audit_feedback.py', 'audit-feedback-schema')
        self.write(self.release / 'DEPLOY_VERSION.json', json.dumps({
            'release': 'audit-feedback-release', 'prepare_audit_feedback': True,
        }))
        self.checksums()

    def assert_original_files(self):
        self.assertEqual((self.app / 'manage.py').read_text(), 'old-manage')
        self.assertEqual((self.app / 'rules/existing.py').read_text(), 'old-rule')
        self.assertFalse((self.app / 'new_package/nested/new.py').exists())
        self.assertFalse((self.app / 'sql_analysis/management/commands/seed_hainan_sql_rules.py').exists())
        self.assertEqual((self.static / 'index.html').read_text(), 'old-index')
        self.assertEqual((self.static / 'js/stale.js').read_text(), 'stale-old-chunk')
        self.assertFalse((self.static / 'js/new.js').exists())
        self.assert_production_files()

    def assert_production_files(self):
        self.assertEqual((self.app / 'medical_audit_project/deploy_settings.py').read_text(),
                         'production-settings')
        self.assertEqual((self.app / '.env').read_text(), 'production-environment')
        self.assertEqual((self.app / '.env.hainan-emr-url').read_text(), 'site-only-emr-config')
        self.assertEqual((self.app / 'media/keep.txt').read_text(), 'existing-upload')

    def assert_no_stop(self):
        self.assertFalse(any(args[:2] == ['docker', 'stop'] for args, _ in self.docker.calls))

    def test_success_replaces_files_preserves_production_and_reuses_containers(self):
        update.deploy()
        self.assertEqual((self.app / 'manage.py').read_text(), 'new-manage')
        self.assertEqual((self.app / 'rules/existing.py').read_text(), 'new-rule')
        self.assertEqual((self.app / 'new_package/nested/new.py').read_text(), 'new-module')
        self.assertEqual((self.static / 'index.html').read_text(), 'new-index')
        self.assertEqual((self.static / 'js/new.js').read_text(), 'new-chunk')
        self.assertFalse((self.static / 'js/stale.js').exists())
        self.assert_production_files()
        state = self.state()
        self.assertEqual(state['status'], 'deployed')
        self.assertEqual((Path(state['backend_backup']) / 'rules/existing.py').read_text(), 'old-rule')
        self.assertEqual((Path(state['frontend_backup']) / 'index.html').read_text(), 'old-index')
        names = ['yibao-backend-1012', 'yibao-celery-1012', 'yibao_front_0830']
        lifecycle = [args for args, _ in self.docker.calls if args[1] in {'stop', 'start'}]
        self.assertEqual(lifecycle, [['docker', 'stop', '-t', '30'] + names,
                                     ['docker', 'start'] + names])
        hainan_prepare = ('docker', 'exec', '-i', names[0], 'python', '-')
        expected_seed = ['docker', 'exec', names[0], 'python', 'manage.py', 'seed_hainan_sql_rules']
        calls = [args for args, _ in self.docker.calls]
        self.assertIn((list(hainan_prepare), b'reviewed-hainan-schema-script'), self.docker.calls)
        self.assertLess(calls.index(list(hainan_prepare)), calls.index(lifecycle[0]))
        self.assertLess(calls.index(lifecycle[1]), calls.index(expected_seed))
        self.assertEqual(calls[-1], expected_seed)
        for args, _ in self.docker.calls:
            self.assertNotIn(args[1], {'run', 'create', 'pull', 'build', 'compose'})
            self.assertNotIn('--env', args)
            self.assertNotIn('-e', args)
            self.assertFalse(any('PASSWORD=' in arg or 'test-only-local-password' in arg for arg in args))
        update.wait_backend.assert_called_once_with()
        self.assertTrue(all(row['State']['Running'] for row in self.docker.rows.values()))
        self.assertEqual(stat.S_IMODE(self.state_path.stat().st_mode), 0o600)

    def test_post_copy_check_failure_automatically_restores_old_files(self):
        self.docker.fail_check = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy()
        self.assert_original_files()
        self.assertEqual(self.state()['status'], 'rolled_back')
        self.assertTrue(all(row['State']['Running'] for row in self.docker.rows.values()))
        self.assertEqual(len(list(self.static.parent.glob('dist-1012.failed-*'))), 1)
        self.assertFalse(any(args[-1] == 'seed_hainan_sql_rules' for args, _ in self.docker.calls))

    def test_backend_only_reuses_backend_and_celery_without_database_writes(self):
        del self.docker.rows['yibao_front_0830']
        update.deploy('backend')
        self.assertEqual((self.app / 'manage.py').read_text(), 'new-manage')
        self.assertEqual((self.static / 'index.html').read_text(), 'old-index')
        self.assertEqual(self.state()['containers'], ['yibao-backend-1012', 'yibao-celery-1012'])
        self.assertTrue(any('RULE_EXPORT_ROUTE_OK' in args[-1] for args, _ in self.docker.calls))
        self.assertFalse(any(data or args[-1] == 'seed_hainan_sql_rules' for args, data in self.docker.calls))
        update.rollback(self.state())
        self.assert_original_files()

    def test_frontend_only_can_update_and_rollback_on_a_separate_server(self):
        del self.docker.rows['yibao-backend-1012']
        del self.docker.rows['yibao-celery-1012']
        update.deploy('frontend')
        self.assertEqual((self.app / 'manage.py').read_text(), 'old-manage')
        self.assertEqual((self.static / 'index.html').read_text(), 'new-index')
        self.assertEqual(self.state()['containers'], ['yibao_front_0830'])
        update.wait_backend.assert_not_called()
        update.rollback(self.state())
        self.assert_original_files()

    def test_knowledge_prepares_with_new_source_before_stop_and_rollback_keeps_data(self):
        self.include_knowledge()
        del self.docker.rows['yibao_front_0830']
        update.deploy('backend')
        commands = [args for args, _ in self.docker.calls]
        prepare = ['docker', 'exec', '-i', '-w', '/app', 'yibao-backend-1012',
                   'python', '-B', '-c', update.STAGED_KNOWLEDGE]
        step = commands.index(prepare)
        self.assertLess(step, next(i for i, args in enumerate(commands) if args[1] == 'stop'))
        with zipfile.ZipFile(io.BytesIO(self.docker.calls[step][1])) as files:
            self.assertEqual(files.read('manage.py'), b'new-manage')
            self.assertEqual(files.read('knowledge/management/commands/prepare_knowledge.py'), b'new-command')
            self.assertTrue(all(name.endswith('.py') and 'deploy_settings' not in name
                                for name in files.namelist()))
        self.assertTrue(any('RULE_EXPORT_ROUTE_OK' in args[-1] for args in commands))
        self.assertTrue(any(args[-1] == update.KNOWLEDGE_CHECK for args in commands))
        self.assertFalse(any('migrate' in args or 'seed_hainan_sql_rules' in args for args in commands))
        self.assertEqual((self.app / 'knowledge/urls.py').read_text(), 'new-routes')
        self.assert_production_files()
        before = len(commands)
        update.rollback(self.state())
        self.assertEqual([args[1] for args, _ in self.docker.calls[before:]], ['stop', 'start'])
        self.assertFalse((self.app / 'knowledge/urls.py').exists())
        self.assert_original_files()

    def test_staged_command_runs_in_isolation_using_site_settings_and_container_env(self):
        self.include_knowledge()
        self.write(self.app_source / 'kingbase_settings.py', """
import importlib, os
SITE = importlib.import_module(os.environ['KB_BASE_SETTINGS']).SITE
DATABASES = {'default': {'ENGINE': 'yibao_kingbase'}}
""")
        self.write(self.app_source / 'manage.py', """
import sys
from django.conf import settings
from pathlib import Path
assert sys.argv[1:] == ['prepare_knowledge']
assert settings.SITE == 'container'
assert Path(__file__).parent != Path.cwd()
assert (Path(__file__).parent / 'knowledge/urls.py').read_text() == 'new-routes'
assert (Path(__file__).parent / '.env').resolve() == Path.cwd() / '.env'
print('STAGE_OK')
""")
        self.checksums()
        paths = [p.relative_to(self.app_source) for p in self.app_source.rglob('*') if p.is_file()]
        update.prepare_knowledge('yibao-backend-1012', paths)
        args, payload = self.docker.calls[-1]
        for module in ['deploy_settings', 'medical_audit_project.deploy_settings']:
            with self.subTest(module=module):
                self.write(self.app / (module.replace('.', '/') + '.py'), 'SITE = "container"')
                result = subprocess.run([sys.executable, *args[args.index('python') + 1:]], input=payload,
                                        cwd=self.app, capture_output=True, env={
                                            'DJANGO_SETTINGS_MODULE': 'kingbase_settings', 'KB_BASE_SETTINGS': module,
                                            'TMPDIR': str(self.base),
                                        })
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(b'STAGE_OK', result.stdout)
                self.assertEqual(list(self.base.glob('yibao-knowledge-*')), [])
                self.assertEqual((self.app / 'manage.py').read_text(), 'old-manage')

    def test_knowledge_preparation_failure_does_not_stop_or_copy(self):
        self.include_knowledge()
        self.docker.fail_knowledge = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy('backend')
        self.assert_original_files()
        self.assert_no_stop()
        self.assertFalse(self.state_path.exists())

    def test_feedback_prepares_before_stop_checks_both_services_installs_last(self):
        self.include_audit_feedback()
        update.deploy('backend')
        calls = [args for args, _ in self.docker.calls]
        prep = [args for args, data in self.docker.calls if data == b'audit-feedback-schema']
        self.assertEqual(len(prep), 1)
        self.assertEqual(prep[0][-1], '--apply')
        self.assertLess(calls.index(prep[0]), next(i for i, args in enumerate(calls) if args[1] == 'stop'))
        checks = [args for args in calls if args[-1] == update.AUDIT_FEEDBACK_CHECK]
        self.assertEqual([args[4] for args in checks], ['yibao-backend-1012', 'yibao-celery-1012'])
        self.assertEqual(calls[-1][-2:], ['manage.py', 'install_split_rule'])
        self.assertFalse(any('migrate' in args or 'seed_hainan_sql_rules' in args or
                             update.STAGED_KNOWLEDGE in args or update.RULE_ISSUE_SCHEMA in args
                             for args in calls))
        self.assert_production_files()
        self.docker.calls.clear()
        with patch.object(sys, 'argv', ['update_existing.py', '--component', 'backend', '--check']):
            update.main()
        for args, data in self.docker.calls:
            self.assertEqual(args[1], 'exec')
            self.assertNotIn('--apply', args)
            self.assertNotIn('install_split_rule', args)
        self.write(self.app / 'manage.py', 'wrong-release')
        with self.assertRaisesRegex(RuntimeError, '版本不符'):
            update.check_feedback_backend()
        update.rollback(self.state())
        self.assert_original_files()

    def test_feedback_schema_failure_does_not_stop_or_copy(self):
        self.include_audit_feedback()
        self.docker.fail_feedback_schema = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy('backend')
        self.assert_no_stop()
        self.assert_original_files()
        self.assertFalse(self.state_path.exists())

    def test_feedback_patch_guards_existing_files_checks_both_services_and_rolls_back(self):
        self.write(self.release / 'DEPLOY_VERSION.json', json.dumps({
            'release': 'backend-fix', 'audit_feedback_patch': True,
            'baseline_sha256': {'rules/existing.py': bundles.digest(b'old-rule'),
                                'new_package/nested/new.py': None},
        }))
        self.checksums()
        self.write(self.app / 'rules/existing.py', 'site-edits')
        with self.assertRaisesRegex(RuntimeError, '基线不匹配'):
            update.deploy('backend')
        self.write(self.app / 'rules/existing.py', 'old-rule')
        new_file = self.app / 'new_package/nested/new.py'
        self.write(new_file, 'site-module')
        with self.assertRaisesRegex(RuntimeError, '已有同名文件'):
            update.deploy('backend')
        self.assert_no_stop()
        self.assertEqual(new_file.read_text(), 'site-module')
        new_file.unlink()
        update.deploy('backend')
        self.assertEqual((self.static / 'index.html').read_text(), 'old-index')
        self.assertFalse(self.state()['frontend_changed'])
        self.assertEqual(new_file.read_text(), 'new-module')
        deploy_calls = len(self.docker.calls)
        update.check_feedback_backend()
        for stage in [self.docker.calls[:deploy_calls], self.docker.calls[deploy_calls:]]:
            self.assertEqual([a[4] for a, _ in stage if a[-1] == update.AUDIT_FEEDBACK_CHECK],
                             ['yibao-backend-1012', 'yibao-celery-1012'])
            for args, _ in stage:
                self.assertFalse(set(args) & {'--apply', 'install_split_rule', 'seed_hainan_sql_rules',
                                              'migrate', 'check_split_source', 'yibao_front_0830'})
        self.assertTrue(all(a[1] == 'exec' for a, _ in self.docker.calls[deploy_calls:]))
        update.rollback(self.state())
        self.assert_original_files()

    def test_feedback_install_failure_restores_files(self):
        self.include_audit_feedback()
        self.docker.fail_split_install = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy('backend')
        self.assert_original_files()
        self.assertEqual(self.state()['status'], 'rolled_back')
        self.assertTrue(all(row['State']['Running'] for row in self.docker.rows.values()))

    def test_feedback_signature_mismatch_prevents_rule_install_and_restores_files(self):
        self.include_audit_feedback()
        self.docker.fail_feedback_signing = True
        with self.assertRaisesRegex(RuntimeError, '签名验证失败'):
            update.deploy('backend')
        self.assert_original_files()
        self.assertEqual(self.state()['status'], 'rolled_back')
        self.assertFalse(any('install_split_rule' in args for args, _ in self.docker.calls))

    def test_knowledge_read_check_failure_restores_files(self):
        self.include_knowledge()
        self.docker.fail_knowledge_read = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy('backend')
        self.assert_original_files()
        self.assertFalse((self.app / 'knowledge/urls.py').exists())
        self.assertEqual(self.state()['status'], 'rolled_back')
        self.assertTrue(all(row['State']['Running'] for row in self.docker.rows.values()))

    def test_unregistered_files_cannot_be_staged_or_copied(self):
        self.include_knowledge()
        self.write(self.app_source / 'deploy_settings.py', 'unexpected')
        with self.assertRaisesRegex(RuntimeError, '未登记'):
            update.deploy('backend')
        self.assertEqual(self.docker.calls, [])
        self.assert_original_files()

    def test_missing_sql_schema_does_not_stop_or_copy(self):
        self.docker.fail_hainan_schema = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy()
        self.assert_original_files()
        self.assert_no_stop()
        self.assertFalse(self.state_path.exists())

    def test_seed_failure_restores_original_files(self):
        self.docker.fail_seed = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy()
        self.assert_original_files()
        self.assertEqual(self.state()['status'], 'rolled_back')
        self.assertTrue(all(row['State']['Running'] for row in self.docker.rows.values()))

    def test_bad_checksum_fails_before_docker_or_file_mutation(self):
        (self.app_source / 'manage.py').write_text('tampered')
        with self.assertRaisesRegex(RuntimeError, '校验失败'):
            update.deploy()
        self.assert_original_files()
        self.assertEqual(self.docker.calls, [])
        self.assertEqual(self.docker.inspections, [])
        self.assertFalse(self.state_path.exists())

    def test_dependency_preflight_failure_does_not_stop_or_copy(self):
        self.docker.fail_dependencies = True
        with self.assertRaises(subprocess.CalledProcessError):
            update.deploy()
        self.assert_original_files()
        self.assert_no_stop()
        self.assertFalse(self.state_path.exists())
        self.assertEqual(list(self.app.parent.glob('code-before-*')), [])

    def test_wrong_existing_image_fails_before_stop_or_copy(self):
        self.docker.rows['yibao-backend-1012']['Config']['Image'] = 'different-image'
        with self.assertRaisesRegex(RuntimeError, 'kingbase-test'):
            update.deploy()
        self.assert_original_files()
        self.assert_no_stop()
        self.assertEqual(self.docker.calls, [])

    def test_disjoint_backend_mounts_are_preserved_on_update_and_rollback(self):
        backend = 'yibao-backend-1012'
        celery = 'yibao-celery-1012'
        settings = self.base / 'site-settings.py'
        logs = self.base / 'worker-logs'
        self.write(settings, 'mounted-settings')
        self.write(logs / 'run.log', 'existing-log')
        self.write(self.app_source / 'medical_audit_project/settings.py', 'new-default-settings')
        self.checksums()
        self.docker.add_bind(backend, settings, '/app/medical_audit_project/deploy_settings.py')
        self.docker.add_bind(backend, self.app / 'media', '/app/media')
        self.docker.add_bind(celery, logs, '/app/logs')
        self.docker.add_bind(celery, logs, '/app/rules/existing.py-old')
        old_mounts = {name: copy.deepcopy(row['Mounts']) for name, row in self.docker.rows.items()}

        update.deploy()
        self.assertEqual(self.state()['status'], 'deployed')
        self.assertEqual((self.app / 'medical_audit_project/settings.py').read_text(), 'new-default-settings')
        update.rollback(self.state())

        self.assert_original_files()
        self.assertFalse((self.app / 'medical_audit_project/settings.py').exists())
        self.assertEqual(settings.read_text(), 'mounted-settings')
        self.assertEqual((logs / 'run.log').read_text(), 'existing-log')
        self.assertEqual({name: row['Mounts'] for name, row in self.docker.rows.items()}, old_mounts)

    def test_backend_mounts_overlapping_overlay_fail_before_mutation(self):
        for name, destination, target in [
            ('yibao-backend-1012', '/app/rules', '/app/rules/existing.py'),
            ('yibao-celery-1012', '/app/manage.py', '/app/manage.py'),
            ('yibao-celery-1012', '/app/manage.py/nested', '/app/manage.py'),
        ]:
            with self.subTest(destination=destination):
                self.docker.add_bind(name, self.app / 'media', destination)
                try:
                    with self.assertRaises(RuntimeError) as error:
                        update.deploy()
                    self.assertIn(f'容器 {name} 的子挂载 {destination}', str(error.exception))
                    self.assertIn(f'发布文件 {target}', str(error.exception))
                finally:
                    self.docker.rows[name]['Mounts'].pop()
        self.assert_original_files()
        self.assertEqual(self.docker.calls, [])
        self.assertFalse(self.state_path.exists())

    def test_disjoint_mount_destination_cannot_alias_an_overlay_file_on_host(self):
        alias = self.base / 'otherwise-disjoint.py'
        alias.symlink_to(self.app / 'rules/existing.py')
        self.docker.add_bind('yibao-celery-1012', alias, '/app/site-settings.py')
        with self.assertRaisesRegex(RuntimeError, r'yibao-celery-1012.* /app/site-settings\.py.* /app/rules/existing\.py'):
            update.deploy()
        self.assert_original_files()
        self.assertEqual(self.docker.calls, [])
        self.assertFalse(self.state_path.exists())

    def test_frontend_directory_swap_rejects_nested_mounts_before_mutation(self):
        self.docker.add_bind('yibao_front_0830', self.app / 'media', '/usr/share/nginx/html/site')
        with self.assertRaisesRegex(RuntimeError, 'yibao_front_0830.* /usr/share/nginx/html/site'):
            update.deploy()
        self.assert_original_files()
        self.assertEqual(self.docker.calls, [])
        self.assertFalse(self.state_path.exists())

    def test_frontend_revalidates_same_length_entry_after_upgrade(self):
        # The archive and the original deployed HTML both have an epoch mtime.
        for root in (self.static, self.front_source):
            os.utime(root / 'index.html', (0, 0))
        self.assertEqual((self.static / 'index.html').stat().st_size,
                         (self.front_source / 'index.html').stat().st_size)
        update.deploy('frontend')
        self.assertGreater(int((self.static / 'index.html').stat().st_mtime), 0)
        self.assertEqual((self.static / 'index.html').read_text(), 'new-index')
        update.rollback(self.state())
        self.assertEqual((self.static / 'index.html').read_text(), 'old-index')
        self.assertEqual((self.static / 'index.html').stat().st_mtime, 0)

    def test_new_directories_remain_readable_under_restrictive_umask(self):
        previous = os.umask(0o077)
        try:
            update.deploy()
        finally:
            os.umask(previous)
        for path in [self.app / 'new_package', self.app / 'new_package/nested',
                     self.static, self.static / 'js']:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755, str(path))
        for path in [self.app / 'new_package/nested/new.py', self.static / 'index.html',
                     self.static / 'js/new.js']:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644, str(path))

    def test_manual_rollback_through_entrypoint_restores_both_mounts(self):
        update.deploy()
        previous = os.umask(0o022)
        try:
            with patch.object(sys, 'argv', ['update_existing.py', '--rollback']):
                update.main()
        finally:
            os.umask(previous)
        self.assert_original_files()
        self.assertEqual(self.state()['status'], 'rolled_back')
        self.assertTrue(all(row['State']['Running'] for row in self.docker.rows.values()))
        update.wait_backend.assert_called_once_with()


class AuditFeedbackSchemaTests(unittest.TestCase):
    columns = [
        ('tasks_taskrule', 'feedback_code', 'text', -1, False),
        ('results_result', 'previous_hospitalization_id', 'varchar', 104, False),
    ]

    def test_adds_only_missing_nullable_fields_then_rechecks(self):
        for existing in ([], self.columns[:1], self.columns):
            with self.subTest(existing=existing):
                cursor = Mock()
                cursor.fetchall.side_effect = [existing, self.columns]
                audit_schema.prepare(cursor)
                statements = [args[0][0] for args in cursor.execute.call_args_list]
                alters = [sql for sql in statements if sql.startswith('ALTER')]
                self.assertEqual(len(alters), 2 - len(existing))
                self.assertTrue(all(' ADD COLUMN IF NOT EXISTS ' in sql and
                                    'DEFAULT' not in sql and 'NOT NULL' not in sql for sql in alters))
                self.assertTrue(all(sql.startswith(('SELECT', 'ALTER TABLE')) for sql in statements))
                if not existing:
                    self.assertIn('"feedback_code" pg_catalog.text', alters[0])
                    self.assertIn('"previous_hospitalization_id" pg_catalog.varchar(100)', alters[1])
                self.assertEqual(cursor.fetchall.call_count, 2 if alters else 1)

    def test_incompatible_type_width_or_nullability_is_rejected(self):
        for table, column, kind, width, required in self.columns:
            for props in [('int4', width, required), (kind, 32, required), (kind, width, True)]:
                cursor = Mock()
                cursor.fetchall.return_value = [(table, column, *props)]
                with self.assertRaisesRegex(RuntimeError, column):
                    audit_schema.prepare(cursor)
                self.assertTrue(all(args[0][0].startswith('SELECT') for args in cursor.execute.call_args_list))

    def test_check_only_never_changes_schema_and_rechecks_after_ddl(self):
        cursor = Mock()
        cursor.fetchall.return_value = []
        with self.assertRaisesRegex(RuntimeError, '缺少审核字段'):
            audit_schema.prepare(cursor, check_only=True)
        self.assertTrue(all(args[0][0].startswith('SELECT') for args in cursor.execute.call_args_list))
        with self.assertRaisesRegex(RuntimeError, '缺少审核字段'):
            audit_schema.prepare(cursor)


class AuditPatchPackageTests(unittest.TestCase):
    def test_one_deterministic_backend_script_with_verified_baseline_and_only_changed_code(self):
        with tempfile.TemporaryDirectory() as tmp, patch('sys.stdout', new_callable=io.StringIO):
            base = Path(tmp).resolve()
            app = base / bundles.APP
            old = {'DEPLOY_VERSION.json': b'{"component":"backend","audit_feedback":true,"release":"old"}'}
            settings = 'medical_audit_project/settings.py'
            for name in audit_patch.ALLOWED_CHANGES | {settings}:
                old[str(bundles.APP / name)] = b'# original'
                FullUpdateTests.write(app / name, '# original')
            old['SHA256SUMS'] = bundles.manifest_for(old).encode()
            backend = base / 'yibao-backend-audit-feedback-test.tar.gz'
            bundles.write_archive(backend, 'old', old)
            baseline = base / 'combined.tar.gz'
            combined = {backend.name: backend.read_bytes()}
            combined['SHA256SUMS'] = bundles.manifest_for(combined).encode()
            bundles.write_archive(baseline, 'combined', combined)
            expected = {audit_patch.NEW_COMMAND, 'engine/split_admission.py', 'rules/services/feedback_code.py'}
            for name in expected | {'.env', 'tasks/test_new.py'}:
                FullUpdateTests.write(app / name, '# new')
            with patch.object(audit_patch, 'ROOT', base):
                first = audit_patch.package(baseline, base / 'first', date(2026, 12, 17))
                second = audit_patch.package(baseline, base / 'second', date(2026, 12, 17))
                self.assertEqual(first.read_bytes(), second.read_bytes())
                self.assertEqual(list(first.parent.iterdir()), [first])
                self.assertTrue(first.name.startswith('yibao-audit-fix-20261217-'))
                FullUpdateTests.write(app / settings, '# site config')
                with self.assertRaisesRegex(RuntimeError, 'settings.py'):
                    audit_patch.changed_files(baseline)
            subprocess.run(['bash', '-n', first], check=True)
            # Exercise the embedded archive and shell dispatch, never use the host's Docker.
            bin_dir = base / 'bin'
            FullUpdateTests.write(bin_dir / 'docker', '#!/bin/sh\nexit 1\n')
            FullUpdateTests.write(bin_dir / 'python3',
                                  '#!/bin/sh\nif [ "$1" = -c ]; then exec "$PYTHON" "$@"; fi\necho "$@"\n')
            for path in bin_dir.iterdir():
                path.chmod(0o755)
            env = {'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'], 'PYTHON': sys.executable}
            for args in [[], ['backend', '--check'], ['--rollback']]:
                run = subprocess.run(['bash', first, *args], check=True, capture_output=True, text=True, env=env)
                self.assertEqual(run.stdout.splitlines()[-1].strip(),
                                 'deployment/kingbase/update_existing.py --component backend' +
                                 (' ' + args[-1] if args else ''))
            folder = first.with_suffix('') / 'backend'
            names = {str(p.relative_to(folder / bundles.APP)) for p in (folder / bundles.APP).rglob('*')
                     if p.is_file()}
            self.assertEqual(names, expected)
            meta = json.loads((folder / 'DEPLOY_VERSION.json').read_text())
            self.assertFalse(meta['database_schema_changes'])
            self.assertIsNone(meta['baseline_sha256'][audit_patch.NEW_COMMAND])
            self.assertEqual(meta['baseline_sha256']['engine/split_admission.py'], bundles.digest(b'# original'))


class KnowledgePackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.output = self.base / 'out'
        self.front = self.base / 'dist'
        self.front.mkdir()
        (self.front / 'index.html').write_text('<script src="/yibao/jse/start.js"></script>')
        (self.front / '_app.config.js').write_text('"/yibao-api"')
        (self.front / 'rules.js').write_text('"/rules/export/"')

    def package(self):
        with patch.object(bundles, 'FRONT', self.front), patch('sys.stdout', new_callable=io.StringIO):
            bundles.package_knowledge(self.output, date(2026, 12, 12))

    def test_stale_dist_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'knowledge API'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_feedback_rejects_stale_client_or_missing_pages(self):
        files = {
            'frontend-dist/js/AuditDetail-build.js': b'/feedback/ /apply-feedback/ hospitalization_ids',
            'frontend-dist/js/TaskExecutionAddNewTask-build.js': '分解住院'.encode(),
        }
        bundles.validate_feedback_portal(files)
        for marker in (b'/feedback/', b'/apply-feedback/', b'hospitalization_ids', '分解住院'.encode()):
            with self.assertRaisesRegex(RuntimeError, 'Rebuild'):
                bundles.validate_feedback_portal({name: data.replace(marker, b'') for name, data in files.items()})
        with self.assertRaisesRegex(RuntimeError, 'Missing portal page'):
            bundles.validate_feedback_portal({'app.js': b''.join(files.values())})

    def test_one_archive_and_installer_retain_routes_without_patient_or_site_files(self):
        (self.front / 'knowledge.js').write_text('"/knowledge/","bulk-delete/","template/","import/"')
        with self.assertRaisesRegex(RuntimeError, 'rule issue details'):
            self.package()
        (self.front / 'js').mkdir()
        (self.front / 'js/SpecificTaskResult-test.js').write_text(
            '下载完整报告 Word')
        (self.front / 'js/CaseIssuesButton-test.js').write_text(
            '病例问题 /rule-issues/ 下载全部报错 CSV rule_issues')
        self.package()
        installer = self.output / 'deploy-yibao.sh'
        archive = self.output / 'yibao-knowledge-20261212.tar.gz'
        self.assertEqual(set(self.output.iterdir()), {installer, archive})
        self.assertIn(hashlib.sha256(archive.read_bytes()).hexdigest(), installer.read_text())
        self.assertNotIn('@@', installer.read_text())
        subprocess.run(['bash', '-n', str(installer)], check=True)
        with tarfile.open(archive) as tar:
            tar.extractall(self.output, filter='data')
        folder = next(p for p in self.output.iterdir() if p.is_dir())
        for component in ('backend', 'frontend'):
            name = f'yibao-{component}-knowledge-20261212'
            with tarfile.open(folder / f'{name}.tar.gz') as tar:
                tar.extractall(folder, filter='data')
            release = folder / name
            for line in (release / 'SHA256SUMS').read_text().splitlines():
                expected, rel = line.split('  ', 1)
                self.assertEqual(hashlib.sha256((release / rel).read_bytes()).hexdigest(), expected)
            metadata = json.loads((release / 'DEPLOY_VERSION.json').read_text())
            self.assertEqual(metadata['prepare_knowledge'], component == 'backend')
            self.assertFalse(metadata['full_database_migrations'])
            if component == 'frontend':
                self.assertTrue((release / 'frontend-dist/knowledge.js').is_file())
                self.assertTrue((release / 'deployment/kingbase/check_frontend_version.py').is_file())
                continue
            app = release / bundles.APP
            for path in app.rglob('*'):
                self.assertFalse(path.name.endswith(('.env', '.csv', '.xlsx', '.sql', '.sqlite3')))
                self.assertNotIn('mock_patient_data', path.parts)
                self.assertNotIn(path.name, {'deploy_settings.py', 'local_settings.py'})
            for filename in (*bundles.KNOWLEDGE_APP_FILES, 'rules/services/rule_export.py',
                             'engine/rule_diagnostics.py', 'tasks/migrations/0008_task_rule_issues.py'):
                self.assertTrue((app / filename).is_file(), filename)
            self.assertFalse(list((app / 'knowledge').rglob('test*.py')))
            # Exercise Django from the freshly unpacked snapshot, with no
            # checkout on PYTHONPATH and no external DB connection.
            probe = """
import django
from django.conf import settings
from django.core.management import call_command
settings.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
settings.SECRET_KEY = 'isolated-test-only'
django.setup()
call_command('migrate', 'knowledge', verbosity=0)
call_command('prepare_knowledge')
""" + update.KNOWLEDGE_CHECK + """
assert resolve('/api/rules/export/').url_name == 'rule-export'
"""
            result = subprocess.run([sys.executable, '-B', '-c', probe], cwd=app, capture_output=True,
                                    env={'DJANGO_SETTINGS_MODULE': 'medical_audit_project.settings'})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b'KNOWLEDGE_READY', result.stdout)
            self.assertIn(b'KNOWLEDGE_ROUTES_AND_TABLES_OK', result.stdout)


class HainanSchemaTests(unittest.TestCase):
    def test_adds_only_new_fields_and_widens_original_org_column(self):
        cursor = Mock()
        cursor.fetchall.return_value = [('mdc_org_cd', 'varchar', 54, True, False)]
        prepare(cursor)
        statements = [' '.join(item.args[0].split()) for item in cursor.execute.call_args_list]
        self.assertEqual(statements[3:], [
            'ALTER TABLE "public"."tasks_task" ALTER COLUMN "mdc_org_cd" TYPE varchar(64)',
            'ALTER TABLE "public"."tasks_task" ADD COLUMN IF NOT EXISTS "data_source" varchar(20) NOT NULL DEFAULT \'legacy\'',
            'ALTER TABLE "public"."tasks_task" ADD COLUMN IF NOT EXISTS "dss_nm" varchar(255) NOT NULL DEFAULT \'\'',
        ])

    def test_existing_compatible_fields_need_no_changes(self):
        cursor = Mock()
        cursor.fetchall.return_value = [
            ('mdc_org_cd', 'varchar', 104, True, False),
            ('data_source', 'varchar', 24, True, True),
            ('dss_nm', 'varchar', 259, True, True),
        ]
        prepare(cursor)
        self.assertEqual(cursor.execute.call_count, 3)
        self.assertTrue(all(item.args[0].startswith('SELECT') for item in cursor.execute.call_args_list))


if __name__ == '__main__':
    unittest.main()
