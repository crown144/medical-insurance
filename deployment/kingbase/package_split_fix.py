#!/usr/bin/env python3
"""Build the split-admission history installer for four 2026-12-17 releases."""
import argparse
import base64
from datetime import date
import io
import json
from pathlib import Path
import tempfile

from package_audit_patch import NEW_COMMAND, read_bundle
from package_full_release import APP, ROOT, digest, manifest_for, write_archive, write_standalone_installer


MAIN = 'yibao-update-20261217.sh'
PATCH = 'yibao-audit-fix-20261217-1787f6bf72.sh'
PREVIOUS = 'yibao-split-fix-20261217-dbe0cdc2de.sh'
EMR = 'yibao-split-emr-20261217-4aaba12970.sh'
SPLIT = 'engine/split_admission.py'
HISTORY = 'engine/split_history.py'
UPDATER = 'deployment/kingbase/update_existing.py'
PRIOR = {
    SPLIT, NEW_COMMAND, 'tasks/tasks.py',
    'data_adapter/emr_db.py', 'rules/services/feedback_code.py',
    'rules/services/agenta_service.py',
}
DISCHARGE_RULE_FILES = {
    'results/feedback.py', 'tasks/rule_versions.py', 'tasks/serializers.py', 'results/serializers.py',
}
REQUIRED = {SPLIT, NEW_COMMAND, 'tasks/tasks.py', 'data_adapter/emr_db.py'}
OPTIONAL = {'cases/hainan.py', 'cases/views.py', HISTORY} | DISCHARGE_RULE_FILES
CHANGES = REQUIRED | OPTIONAL


def embedded(path, checksum):
    """Decode the pinned archive without executing the original shell script."""
    data = path.read_bytes().split(b"<<'YIBAO_BUNDLE_END'\n", 1)
    if len(data) != 2:
        raise RuntimeError('Missing archive in ' + path.name)
    payload = base64.b64decode(data[1].split(b'\nYIBAO_BUNDLE_END\n', 1)[0])
    if digest(payload) != checksum:
        raise RuntimeError('Baseline archive hash mismatch: ' + path.name)
    return read_bundle(io.BytesIO(payload))


def installed_overlay(bundle, filename, versions, updater):
    """Reconstruct each upgrade path, including files inherited from its base."""
    installed = []
    for variant, (release, files) in versions.items():
        prefix = variant + '/'
        overlay = {name[len(prefix):]: data for name, data in bundle.items() if name.startswith(prefix)}
        checksums = overlay.pop('SHA256SUMS')
        version = json.loads(overlay['DEPLOY_VERSION.json'])
        if (checksums != manifest_for(overlay).encode() or overlay[UPDATER] != updater
                or version['release'] != Path(filename).stem or version['baseline_release'] != release
                or version['baseline_sha256'] != hashes(files)
                or any(key.startswith(str(APP) + '/') and key.removeprefix(str(APP) + '/') not in files
                       for key in overlay)):
            raise RuntimeError('Unexpected overlay: ' + filename + ' / ' + variant)
        installed.append({name: overlay.get(str(APP / name), data) for name, data in files.items()})
    if any(files != installed[0] for files in installed[1:]):
        raise RuntimeError('Inconsistent installed code from ' + filename)
    return Path(filename).stem, installed[0]


def baselines(directory):
    main = embedded(directory / MAIN, '6476370a3c9302843c300a469e771cff1e1ba800f5a5cf0b4137cbb250d3225c')
    base = read_bundle(io.BytesIO(main['yibao-backend-audit-feedback-20261217.tar.gz']))
    late = embedded(directory / PATCH, 'cefde8c9e3d586cb02020a89928f4e5f58711991a80bb26347164b14ec4706fa')
    base_version = json.loads(base['DEPLOY_VERSION.json'])['release']
    metadata = json.loads(late['DEPLOY_VERSION.json'])
    before = {name: base.get(str(APP / name)) for name in PRIOR}
    after = {name: late[str(APP / name)] for name in PRIOR}
    if metadata['baseline_release'] != base_version or metadata['baseline_sha256'] != hashes(before):
        raise RuntimeError('The two baseline releases do not match')
    versions = {'main': (base_version, before), 'late': (metadata['release'], after)}
    previous = embedded(directory / PREVIOUS, '27f392976bf6bb2c0a04aa3b4dce0d58cc96829b65d80356613edc88b47a728e')
    versions['split'] = installed_overlay(previous, PREVIOUS, versions, late[UPDATER])
    # Earlier patches did not ship these four files. Their installed bytes
    # must still match the original backend on every supported upgrade path.
    for name in DISCHARGE_RULE_FILES:
        key = str(APP / name)
        if key in late or any(variant + '/' + key in previous for variant in ('main', 'late')):
            raise RuntimeError('Unexpected previous discharge rule changes: ' + name)
        for _, files in versions.values():
            files[name] = base[key]
    emr = embedded(directory / EMR, '42f276855f9a191cf65baa6e5d7fd447bb7e70dc7c0fc5f09026fa8710684524')
    versions['emr'] = installed_overlay(emr, EMR, versions, late[UPDATER])
    # Additional history files were unchanged or absent in all older releases.
    for name in CHANGES - versions['emr'][1].keys():
        key = str(APP / name)
        if key in late or (key not in base) != (name == HISTORY):
            raise RuntimeError('Unexpected history baseline file: ' + name)
        for _, files in versions.values():
            files[name] = base.get(key)
    return versions, late[UPDATER]


def hashes(files):
    return {name: digest(data) if data is not None else None for name, data in sorted(files.items())}


# Select by installed content, not by a version file or previous deployment
# directory. The unmodified updater independently rechecks the selected hashes.
SELECT = """import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, 'main/deployment/kingbase')
import update_existing as update

def select():
    variants = [Path('main'), Path('late'), Path('split'), Path('emr')]
    states = [p for p in variants if (p / 'DEPLOY_STATE.json').exists()]
    if sys.argv[1:] == ['--check']:
        return 'main'  # The cumulative overlay verifies every installed file.
    if sys.argv[1:] == ['--rollback']:
        if len(states) != 1:
            raise RuntimeError('请在原部署目录回滚，未找到唯一的部署记录。')
        folder = states[0]
        state = json.loads((folder / 'DEPLOY_STATE.json').read_text())
        version = json.loads((folder / 'DEPLOY_VERSION.json').read_text())
        if state['status'] != 'deployed' or state['release'] != version['release']:
            raise RuntimeError('该部署记录不处于已部署状态。')
        app = Path(state['app'])
        backup = Path(state['backend_backup'])
        for item in state['backend_files']:
            rel = item['name']
            target = app / rel
            source = folder / update.APP.relative_to(update.ROOT) / rel
            if (target.is_symlink() or app not in target.resolve().parents
                    or not target.is_file() or target.read_bytes() != source.read_bytes()):
                raise RuntimeError('部署后文件已修改，停止回滚：' + rel)
            saved = backup / rel
            expected = version['baseline_sha256'][rel]
            if item['existed'] != (expected is not None) or (item['existed'] and (
                    saved.is_symlink() or not saved.is_file() or backup not in saved.resolve().parents
                    or hashlib.sha256(saved.read_bytes()).hexdigest() != expected)):
                raise RuntimeError('原文件备份缺失或不匹配，停止回滚：' + rel)
        return folder.name
    if states:
        raise RuntimeError('此目录已有部署记录，请使用 --check 或 --rollback。')
    expected = {p.name: json.loads((p / 'DEPLOY_VERSION.json').read_text())['baseline_sha256']
                for p in variants}
    _, app = update.discover_backend([Path(name) for name in expected['main']])
    actual = {}
    for name in expected['main']:
        path = app / name
        if path.is_symlink() or app not in path.resolve().parents or (path.exists() and not path.is_file()):
            raise RuntimeError('现场文件路径异常：' + name)
        actual[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    matches = [variant for variant, baseline in expected.items() if actual == baseline]
    if len(matches) != 1:
        raise RuntimeError('现场文件与四个受支持的基线均不匹配。请先使用 --check 核对是否已更新，勿强制覆盖。')
    return matches[0]

try:
    print(select())
except Exception as exc:
    sys.exit('选择补丁失败：' + str(exc))
"""


SHELL = r'''#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
usage() { printf '%s\n' '用法：bash deploy-yibao.sh [backend] [--check|--rollback]'; }
if [[ "${1:-}" == backend ]]; then shift; fi
if (( $# > 1 )); then usage >&2; exit 2; fi
case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    ''|--check|--rollback) ;;
    *) usage >&2; exit 2 ;;
esac
for command in docker python3 tar sha256sum; do
    command -v "$command" >/dev/null || { printf '缺少命令：%s\n' "$command" >&2; exit 1; }
done
archive='backend.tar.gz'
printf '%s  %s\n' 'ARCHIVE_HASH' "$archive" | sha256sum -c -
if [[ ! -e backend ]]; then tar -xzf "$archive"; fi
cd -- backend
printf '%s  SHA256SUMS\n' 'MANIFEST_HASH' | sha256sum -c -
sha256sum -c SHA256SUMS
variant=$(python3 -B select_overlay.py "$@")
case "$variant" in main|late|split|emr) cd -- "$variant" ;; *) exit 1 ;; esac
exec python3 -B deployment/kingbase/update_existing.py --component backend "$@"
'''


def package(directory, output, release_date):
    versions, updater = baselines(directory)
    # Only explicitly approved files may come from the current working tree.
    final = versions['emr'][1].copy()
    for name in sorted(CHANGES):
        path = ROOT / APP / name
        if name == HISTORY and not path.exists() and not path.is_symlink():
            continue
        if not path.is_file() or path.is_symlink() or ROOT / APP not in path.resolve().parents:
            raise RuntimeError('Invalid source: ' + name)
        data = path.read_bytes()
        if name in OPTIONAL and data == final[name]:
            continue
        if not data or any(data == files[name] for _, files in versions.values()):
            raise RuntimeError('Missing history change or unexpected downgrade: ' + name)
        compile(data, name, 'exec')
        final[name] = data
    if final[HISTORY] is None and any(b'split_history' in (final[name] or b'') for name in CHANGES):
        raise RuntimeError('Missing imported history module: ' + HISTORY)
    # Exclude unchanged optional files. The cumulative overlay must verify
    # exactly the set of files installed when upgrading the earliest release.
    for name in list(final):
        if all(original[name] == final[name] for _, original in versions.values()):
            del final[name]
            for _, original in versions.values():
                del original[name]
    return write_overlays(output, release_date, versions, final, updater, 'yibao-split-history')


def write_overlays(output, release_date, versions, final, updater, prefix):
    variants = list(versions)
    if variants[0] != 'main' or not all(name.isalpha() and name.isascii() for name in variants):
        raise RuntimeError('Invalid backend variant names')
    selector = SELECT.replace("[Path('main'), Path('late'), Path('split'), Path('emr')]",
                              '[' + ', '.join(f"Path('{v}')" for v in variants) + ']')
    if len(variants) != 4:
        selector = selector.replace('四个受支持的基线', '受支持的基线')
    shell = SHELL.replace('main|late|split|emr', '|'.join(variants))
    files = {'select_overlay.py': selector.encode()}
    version = digest(manifest_for({**final, **files, UPDATER: updater, 'shell': shell.encode()}).encode())[:10]
    release = f'{prefix}-{release_date:%Y%m%d}-{version}'
    for variant, (baseline, original) in versions.items():
        overlay = {str(APP / name): data for name, data in final.items() if original[name] != data}
        overlay[UPDATER] = updater
        metadata = {
            'release': release, 'component': 'backend', 'audit_feedback_patch': True,
            'database_schema_changes': False, 'baseline_release': baseline, 'baseline_sha256': hashes(original),
            'payload_manifest_sha256': digest(manifest_for(overlay).encode()), 'server_acceptance': 'not_run',
        }
        overlay['DEPLOY_VERSION.json'] = (json.dumps(metadata, indent=2) + '\n').encode()
        overlay['SHA256SUMS'] = manifest_for(overlay).encode()
        files.update({variant + '/' + key: value for key, value in overlay.items()})
    files['SHA256SUMS'] = manifest_for(files).encode()
    output.mkdir(parents=True, exist_ok=True)
    target = output / (release + '.sh')
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / 'backend.tar.gz'
        write_archive(archive, 'backend', files)
        installer = Path(temp) / 'deploy-yibao.sh'
        installer.write_text(shell.replace('ARCHIVE_HASH', digest(archive.read_bytes()))
                             .replace('MANIFEST_HASH', digest(files['SHA256SUMS'])))
        write_standalone_installer(archive, installer, target)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baselines', type=Path, default=ROOT / 'outputs')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--release-date', type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    package(args.baselines, args.output, args.release_date)
