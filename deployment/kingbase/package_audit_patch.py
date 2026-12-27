#!/usr/bin/env python3
"""Build a standalone backend patch against an earlier combined audit-feedback archive."""
import argparse
from datetime import date
import io
import json
from pathlib import Path
import tarfile
import tempfile

from package_full_release import (
    APP, ROOT, TOOLS, digest, manifest_for, write_archive, write_standalone_installer,
)


ALLOWED_CHANGES = {
    'data_adapter/emr_db.py', 'engine/split_admission.py', 'tasks/tasks.py',
    'rules/services/feedback_code.py', 'rules/services/agenta_service.py', 'results/feedback.py',
}
NEW_COMMAND = 'rules/management/commands/check_split_source.py'


def read_bundle(stream):
    """Verify both levels of the old package in memory, without extracting into the workspace."""
    with tarfile.open(fileobj=stream, mode='r:gz') as tar:
        files = {}
        for member in tar:
            root, sep, name = member.name.partition('/')
            path = Path(name)
            if (not (root and sep and member.isfile()) or name != str(path)
                    or path.is_absolute() or '..' in path.parts or name in files):
                raise RuntimeError('Invalid baseline archive entry')
            files[name] = tar.extractfile(member).read()
    checksums = files.pop('SHA256SUMS', None)
    if checksums != manifest_for(files).encode():
        raise RuntimeError('Baseline checksum mismatch')
    return files


def changed_files(baseline):
    with baseline.open('rb') as stream:
        combined = read_bundle(stream)
    backends = [v for k, v in combined.items() if k.startswith('yibao-backend-audit-feedback-')]
    if len(backends) != 1:
        raise RuntimeError('Expected a single audit-feedback backend archive')
    files = read_bundle(io.BytesIO(backends[0]))
    previous = json.loads(files['DEPLOY_VERSION.json'])
    if not previous.get('audit_feedback') or previous.get('component') != 'backend':
        raise RuntimeError('Expected an audit-feedback backend baseline')
    sources = {name.removeprefix(str(APP) + '/'): content for name, content in files.items()
               if name.startswith(str(APP) + '/') and name != str(APP / 'DEPLOY_VERSION.json')}
    if not ALLOWED_CHANGES.issubset(sources) or NEW_COMMAND in sources:
        raise RuntimeError('Unexpected audit-feedback source baseline')
    sources[NEW_COMMAND] = None
    payload, hashes = {}, {}
    for name, old in sorted(sources.items()):
        path = ROOT / APP / name
        if not path.is_file() or path.is_symlink() or (ROOT / APP) not in path.resolve().parents:
            raise RuntimeError('Missing or invalid file: ' + name)
        new = path.read_bytes()
        if new == old:
            continue
        if name not in ALLOWED_CHANGES and name != NEW_COMMAND:
            raise RuntimeError('Unexpected backend change: ' + name)
        compile(new, name, 'exec')
        payload[str(APP / name)] = new
        hashes[name] = digest(old) if old is not None else None
    if not {'engine/split_admission.py', 'rules/services/feedback_code.py'}.issubset(hashes):
        raise RuntimeError('Missing split admission or feedback fix')
    return previous['release'], payload, hashes


def package(baseline, output, release_date):
    previous, files, hashes = changed_files(baseline)
    files['deployment/kingbase/update_existing.py'] = (TOOLS / 'update_existing.py').read_bytes()
    metadata = {
        'component': 'backend', 'audit_feedback_patch': True, 'database_schema_changes': False,
        'baseline_release': previous, 'baseline_sha256': hashes,
        'payload_manifest_sha256': digest(manifest_for(files).encode()), 'server_acceptance': 'not_run',
    }
    version = digest(json.dumps(metadata, sort_keys=True).encode())[:10]
    release = f'yibao-audit-fix-{release_date:%Y%m%d}-{version}'
    metadata['release'] = release
    files['DEPLOY_VERSION.json'] = (json.dumps(metadata, indent=2) + '\n').encode()
    files['SHA256SUMS'] = manifest_for(files).encode()
    output.mkdir(parents=True, exist_ok=True)
    target = output / (release + '.sh')
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / 'backend.tar.gz'
        write_archive(archive, 'backend', files)
        installer = Path(tmp) / 'deploy-yibao.sh'
        installer.write_text(f'''#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd -- "$(dirname -- "${{BASH_SOURCE[0]}}")"
usage() {{ printf '%s\\n' '用法：bash deploy-yibao.sh [backend] [--check|--rollback]'; }}
if [[ "${{1:-}}" == backend ]]; then shift; fi
if (( $# > 1 )); then usage >&2; exit 2; fi
case "${{1:-}}" in
    -h|--help) usage; exit 0 ;;
    ''|--check|--rollback) ;;
    *) usage >&2; exit 2 ;;
esac
for command in docker python3 tar sha256sum; do
    command -v "$command" >/dev/null || {{ printf '缺少命令：%s\\n' "$command" >&2; exit 1; }}
done
archive='{archive.name}'
printf '%s  %s\\n' '{digest(archive.read_bytes())}' "$archive" | sha256sum -c -
if [[ ! -e backend ]]; then tar -xzf "$archive"; fi
cd -- backend
sha256sum -c SHA256SUMS
exec python3 deployment/kingbase/update_existing.py --component backend "$@"
''')
        write_standalone_installer(archive, installer, target)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--release-date', type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    package(args.baseline, args.output, args.release_date)
