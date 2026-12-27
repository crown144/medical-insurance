#!/usr/bin/env python3
"""Cumulative update for the December 17 and December 26 audit releases."""
import argparse
from datetime import date
import io
from pathlib import Path
import json
import tempfile

import package_split_fix as previous
from package_full_release import (
    ROOT, APP, TOOLS, frontend_files, validate_feedback_portal,
    write_archive, write_standalone_installer, digest, manifest_for,
)


HISTORY_RELEASE = 'yibao-split-history-20261217-0084dee23c.sh'
AUDIT_RELEASE = 'yibao-full-audit-20261226-5ea86227dd.sh'
EXPORT_FILES = {'tasks/audit_checks.py', 'tasks/audit_export.py'}
SOURCE_FILES = {'tasks/audit_sources.py'}
NEW = {'engine/rule_compat.py', 'engine/imported_drugs.py', 'engine/rule_locations.py',
       'rules/management/commands/check_audit_rules.py'}
CHANGED = {
    'engine/over_standard_v2.py', 'engine/split_admission.py', 'cases/hainan.py',
    'engine/rule_diagnostics.py', 'tasks/tasks.py', 'tasks/views.py',
    'results/report_generator.py', 'results/word_generator.py',
    'tasks/rule_versions.py', 'tasks/serializers.py', 'results/serializers.py',
    'rules/views.py', 'rules/serializers.py', 'rules/services/rule_export.py', 'rules/services/dependency_sources.py',
    'rules/services/feedback_code.py', 'rules/services/agenta_service.py',
    'rules/management/commands/import_rules.py', 'rule_import/services/importer.py',
}


def baselines(folder):
    versions, updater = previous.baselines(folder)
    history = previous.embedded(
        folder / HISTORY_RELEASE, 'eee06268f50ae69af0ef2d89810b2bbe7dfaab1127518fecdc6c7b41fbedb99f')
    versions['history'] = previous.installed_overlay(history, HISTORY_RELEASE, versions, updater)
    main = previous.embedded(
        folder / previous.MAIN, '6476370a3c9302843c300a469e771cff1e1ba800f5a5cf0b4137cbb250d3225c')
    original = previous.read_bundle(io.BytesIO(main['yibao-backend-audit-feedback-20261217.tar.gz']))
    for name in (CHANGED | NEW) - versions['history'][1].keys():
        key = str(APP / name)
        if (key not in original) != (name in NEW):
            raise RuntimeError('Unexpected base release file: ' + name)
        for _, files in versions.values():
            files[name] = original.get(key)
    # The first audit release contained its own pinned backend archive. Derive the
    # exact installed code from all upgrade paths before adding new export files.
    prior = previous.embedded(
        folder / AUDIT_RELEASE, '359e3746fded8439c2415d651e4c45d439b91374456be8f46548daeead6ccb5a')
    with tempfile.TemporaryDirectory() as temp:
        inner = Path(temp) / 'yibao-rule-repair-20261226-15b274275f.sh'
        inner.write_bytes(prior['backend.sh'])
        bundle = previous.embedded(inner, 'd26f88b9518a5eafcf466111fde540bb4ea28f41d837b53276363086b800a7f6')
        versions['audit'] = previous.installed_overlay(bundle, inner.name, versions, updater)
    for name in EXPORT_FILES:
        if str(APP / name) in original:
            raise RuntimeError('Unexpected export module in old release: ' + name)
        for _, files in versions.values():
            files[name] = None
    excel = previous.embedded(folder / 'yibao-full-audit-20261226-2ffa831ebf.sh',
                              'cdc55e2802007170d885a2192955b2a6ba51384dfea2ce6f3190d6b3c2ed9f50')
    with tempfile.TemporaryDirectory() as temp:
        inner = Path(temp) / 'yibao-rule-repair-20261226-cdc65bbdc6.sh'
        inner.write_bytes(excel['backend.sh'])
        bundle = previous.embedded(inner, '3153a9194f15fadf17b0c120775282866be14da0019fbc581abc625cebb635d7')
        versions['excel'] = previous.installed_overlay(bundle, inner.name, versions, excel[previous.UPDATER])
    for _, files in versions.values():
        files.update(dict.fromkeys(SOURCE_FILES))
    snapshot = previous.embedded(folder / 'yibao-full-audit-20261226-fcf92545bf.sh',
                                 '6f639494a74e33d25d7105f061dca3cfa396c1284df84fae7156a8ef209ef611')
    with tempfile.TemporaryDirectory() as temp:
        inner = Path(temp) / 'yibao-rule-repair-20261226-aa334a7044.sh'
        inner.write_bytes(snapshot['backend.sh'])
        bundle = previous.embedded(inner, '27322bc5fb7c58b3953dec5f7a8427c636e08cbee4eda9c420751456715675ca')
        versions['snapshot'] = previous.installed_overlay(bundle, inner.name, versions, snapshot[previous.UPDATER])
    return versions, updater


def package(folder, output, release_date, source=ROOT):
    versions, _ = baselines(folder)
    updater = (source / TOOLS / 'update_existing.py').read_bytes()
    final = versions['history'][1].copy()
    for name in sorted(NEW | CHANGED | EXPORT_FILES | SOURCE_FILES):
        path = source / APP / name
        if not path.is_file() or path.is_symlink() or source / APP not in path.resolve().parents:
            raise RuntimeError('Invalid source: ' + name)
        data = path.read_bytes()
        if not data or any(data == files[name] for tag, (_, files) in versions.items()
                           if tag not in ('audit', 'excel', 'snapshot')):
            raise RuntimeError('Missing expected update or code downgrade: ' + name)
        compile(data, name, 'exec')
        final[name] = data
    if any(not data or data == versions['main'][1][name] for name, data in final.items()):
        raise RuntimeError('Main overlay must cover all supported changes')
    return previous.write_overlays(output, release_date, versions, final, updater, 'yibao-rule-repair')


def combined(folder, output, release_date):
    files = frontend_files()
    validate_feedback_portal(files)
    markers = ('出错行号,出错列号,出错代码', '下载全部报错 Excel', '/rule-issues/export/', '错误规则完整代码')
    if not any(all(marker.encode() in data for marker in markers) for name, data in files.items()
               if '/js/CaseIssuesButton' in name and name.endswith('.js')):
        raise RuntimeError('Portal CSV and Excel exports are not up to date')
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        files['backend.sh'] = package(folder, temp, release_date).read_bytes()
        for item in ('update_existing.py', 'repair_portal.py'):
            files['deployment/kingbase/' + item] = (TOOLS / item).read_bytes()
        shell = (TOOLS / 'release_rule_repair.sh').read_text()
        version = digest(manifest_for(files).encode() + shell.encode())[:10]
        release = f'yibao-full-audit-{release_date:%Y%m%d}-{version}'
        metadata = {'release': release, 'component': 'frontend', 'database_schema_changes': False,
                    'server_acceptance': 'not_run'}
        files['DEPLOY_VERSION.json'] = files['frontend-dist/DEPLOY_VERSION.json'] = json.dumps(metadata).encode()
        files['SHA256SUMS'] = manifest_for(files).encode()
        archive = temp / 'repair.tar.gz'
        write_archive(archive, 'repair', files)
        installer = temp / 'deploy-yibao.sh'
        installer.write_text(shell.replace('@@ARCHIVE@@', digest(archive.read_bytes()))
                             .replace('@@MANIFEST@@', digest(files['SHA256SUMS'])))
        output.mkdir(parents=True, exist_ok=True)
        target = output / (release + '.sh')
        write_standalone_installer(archive, installer, target)
        return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baselines', type=Path, default=ROOT / 'outputs')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--release-date', type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    combined(args.baselines, args.output, args.release_date)
