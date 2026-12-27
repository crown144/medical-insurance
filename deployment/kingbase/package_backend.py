#!/usr/bin/env python3
"""Package the current backend working tree and Kingbase tooling, including new files."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[2]
APP = Path('medical-insurance-system-backend/medical_audit_project')
TOOLS = Path('deployment/kingbase')
BLOCKED_DIRS = {'__pycache__', 'media', 'uploads', 'feijian_imports', 'logs', 'staticfiles', '.git', '.venv'}
BLOCKED_NAMES = {'deploy_settings.py', 'local_settings.py', 'medical_insurance', '报错.txt'}
BLOCKED_SUFFIXES = {'.pyc', '.pyo', '.log', '.sqlite3', '.sql', '.zip', '.gz', '.whl'}
CURRENT_RUNTIME = (
    'cases/hainan.py',
    'cases/hainan_rule_fields.py',
    'data_adapter/emr_db.py',
    'rules/services/dependency_analysis.py',
    'rules/services/dependency_sources.py',
    'rules/services/rule_export.py',
    'rules/services/sql_dependencies.py',
    'sql_analysis/hainan_rules.py',
    'sql_analysis/management/__init__.py',
    'sql_analysis/management/commands/__init__.py',
    'sql_analysis/management/commands/seed_hainan_sql_rules.py',
    'tasks/migrations/0007_task_hainan_emr_source.py',
    'tasks/migrations/0008_task_rule_issues.py',
    'tasks/audit_checks.py', 'tasks/audit_export.py', 'tasks/audit_sources.py',
    'engine/rule_diagnostics.py',
    'engine/rule_compat.py', 'engine/rule_locations.py', 'engine/imported_drugs.py', 'engine/split_history.py',
    'rules/management/commands/check_audit_rules.py',
)
AUDIT_FEEDBACK_APP_FILES = (
    'engine/split_admission.py', 'rules/management/commands/install_split_rule.py',
    'rules/management/commands/check_split_source.py',
    'results/feedback.py', 'rules/services/feedback_code.py', 'tasks/rule_versions.py',
    'tasks/migrations/0009_taskrule_feedback_code.py',
    'results/migrations/0003_result_previous_hospitalization_id.py',
)


def allowed(path):
    return not (set(path.parts) & BLOCKED_DIRS or path.name in BLOCKED_NAMES
                or path.name.startswith('.env') or path.suffix in BLOCKED_SUFFIXES)


def collect(root):
    # Read files from disk, NOT git show HEAD: the release must include the
    # current uncommitted adapter and fixes. Existing unrelated outputs excluded.
    tracked = subprocess.check_output(['git', 'ls-files', '-z', '--', str(APP)], cwd=root)
    paths = {Path(p) for p in tracked.decode().split('\0') if p}
    paths.update(p.relative_to(root) for p in (root / APP / 'yibao_kingbase').rglob('*') if p.is_file())
    paths.update(APP / name for name in CURRENT_RUNTIME)
    paths.update(APP / name for name in AUDIT_FEEDBACK_APP_FILES)
    paths.update(p.relative_to(root) for p in (root / APP / 'knowledge').rglob('*.py') if p.is_file())
    paths.update([APP / 'kingbase_settings.py', APP / 'requirements-kingbase.txt'])
    paths.add(Path('deployment/backend/compose-no-migrate.yml'))
    paths.update(p.relative_to(root) for p in (root / TOOLS).rglob('*') if p.is_file())
    files = {}
    for rel in sorted(paths):
        path = root / rel
        if not allowed(rel) or not path.is_file():
            continue
        if APP / 'knowledge' in rel.parents and (
                'tests' in rel.parts or rel.name.startswith('test') or rel.suffix != '.py'):
            continue
        if path.is_symlink():
            raise RuntimeError(f'Symlink not allowed in release: {rel}')
        files[rel.as_posix()] = path.read_bytes()
    return files


def package(root, output):
    files = collect(root)
    for shortcut, script in [('deploy.sh', 'release_deploy.sh'),
                             ('check-image.sh', 'release_image_check.sh'), ('check.sh', 'release_check.sh'),
                             ('dc', 'release_dc.sh')]:
        files[shortcut] = (f'#!/usr/bin/env bash\nset -euo pipefail\n'
                           f'exec bash "$(dirname -- "$0")/deployment/kingbase/{script}" "$@"\n').encode()
    files['mysql-dc'] = b'#!/usr/bin/env bash\nset -euo pipefail\nexec bash "$(dirname -- "$0")/deployment/kingbase/release_dc.sh" --original "$@"\n'
    files['使用说明.md'] = files.pop(f'{TOOLS}/DEPLOY.md')
    source_manifest = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n'
                              for name, data in sorted(files.items()))
    digest = hashlib.sha256(source_manifest.encode()).hexdigest()
    release = f'yibao-kingbase-backend-20261124-{digest[:8]}'
    image = 'yibao:kingbase-test'
    files['使用说明.md'] = files['使用说明.md'].replace(b'RELEASE_NAME', release.encode())
    files['IMAGE_TAG'] = (image + '\n').encode()
    files['DEPLOY_VERSION.json'] = (json.dumps({
        'release': release, 'image': image, 'input_manifest_sha256': digest,
        'branch': subprocess.check_output(['git', 'branch', '--show-current'], cwd=root).decode().strip(),
        'base_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root).decode().strip(),
        'working_tree_snapshot': True, 'database_migrations': False,
        'requires_existing_image': 'yibao:kingbase-test', 'django': '4.2.23', 'ksycopg2': '2.9.1',
        'build_required': False, 'code_delivery': 'source overlay with existing /app mount',
        'rule_soft_delete_schema_upgrade': True,
        'server_kingbase_acceptance': 'pending',
    }, ensure_ascii=False, indent=2) + '\n').encode()
    files['SHA256SUMS'] = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n'
                                 for name, data in sorted(files.items())).encode()
    output.mkdir(parents=True, exist_ok=True)
    archive = output / (release + '.tar.gz')
    if archive.exists():
        raise RuntimeError('Archive already exists; select a new output directory.')
    with tarfile.open(archive, 'w:gz') as tar:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(release + '/' + name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith('.sh') or name in {'dc', 'mysql-dc'} else 0o644
            tar.addfile(info, io.BytesIO(data))
    archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
    installer = output / 'install-kingbase.sh'
    installer.write_text(f'''#!/usr/bin/env bash
set +x
set -euo pipefail
cd -- "$(dirname -- "${{BASH_SOURCE[0]}}")"
printf '%s  %s\\n' '{archive_hash}' '{archive.name}' | sha256sum -c -
if [[ ! -e '{release}' ]]; then
    tar -xzf '{archive.name}'
fi
cd -- '{release}'
exec bash deploy.sh
''')
    installer.chmod(0o755)
    installer_hash = hashlib.sha256(installer.read_bytes()).hexdigest()
    (output / 'SHA256SUMS').write_text(f'{archive_hash}  {archive.name}\n{installer_hash}  {installer.name}\n')
    (output / '使用说明.md').write_bytes(files['使用说明.md'])
    (output / 'DEPLOY_VERSION.json').write_bytes(files['DEPLOY_VERSION.json'])
    print(archive)
    return archive


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    package(ROOT, parser.parse_args().output.resolve())
