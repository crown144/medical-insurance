#!/usr/bin/env python3
"""Bundle the working backend, built portal frontend and existing-container updater."""
import argparse
import base64
from datetime import date
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from package_backend import APP, AUDIT_FEEDBACK_APP_FILES, CURRENT_RUNTIME, ROOT, collect

FRONT = ROOT / 'medical-insurance-system-front/vue-vben-admin/apps/web-ele/dist'
TOOLS = ROOT / 'deployment/kingbase'
REQUIRED_APP_FILES = (
    *CURRENT_RUNTIME,
    'rules/test_compilation.py',
    'sql_analysis/tests.py',
    'tasks/test_hainan_emr.py',
)
KNOWLEDGE_COMMAND = 'knowledge/management/commands/prepare_knowledge.py'
KNOWLEDGE_APP_FILES = (
    'knowledge/__init__.py', 'knowledge/models.py', 'knowledge/urls.py',
    'knowledge/views.py', 'knowledge/catalog.py', 'knowledge/csv_import.py',
    'knowledge/migrations/__init__.py', 'knowledge/migrations/0001_initial.py',
    'knowledge/management/__init__.py', 'knowledge/management/commands/__init__.py',
    'knowledge/bootstrap.py', KNOWLEDGE_COMMAND,
)
NON_RUNTIME_SCRIPTS = {
    'mock_server.py', 'debug_duplicates.py', 'debug_script.py', 'migrate_rules.py',
    'scripts/run_type1_demo.py', 'engine/example_rules.py', 'engine/zz_test.py',
    'engine/predefined_functions old.py', 'data_adapter/sl.py', 'data_adapter/views.py',
    'rules/management/commands/setup_initial_data.py',
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def frontend_files():
    html = (FRONT / 'index.html').read_text()
    if '/yibao/jse/' not in html or re.search(r'<script(?![^>]*\bsrc=)[^>]*>', html):
        raise RuntimeError('Rebuild frontend in portal mode with external startup scripts.')
    config = (FRONT / '_app.config.js').read_text()
    if '/yibao-api' not in config:
        raise RuntimeError('Frontend must use the existing /yibao-api gateway.')
    files = {}
    for path in sorted(FRONT.rglob('*')):
        if not path.is_file():
            continue
        if path.is_symlink() or path.suffix == '.map' or path.name.startswith('.env'):
            raise RuntimeError('Unexpected frontend artifact: ' + str(path))
        files['frontend-dist/' + str(path.relative_to(FRONT))] = path.read_bytes()
    return files


def backend_files(required=REQUIRED_APP_FILES):
    files = {name: data for name, data in collect(ROOT).items() if name.startswith(str(APP) + '/')}
    for name in required:
        path = ROOT / APP / name
        if path.is_symlink() or not path.is_file():
            raise RuntimeError('Missing or invalid release file: ' + str(APP / name))
        files[(APP / name).as_posix()] = path.read_bytes()
    return files


def knowledge_files(extra_required=()):
    # This is a code overlay. Do not transfer patients, example .env files,
    # test fixtures or source spreadsheets into the hospital's /app mount.
    files = backend_files((*CURRENT_RUNTIME, *KNOWLEDGE_APP_FILES, *extra_required))
    output = {}
    for name, data in files.items():
        rel = Path(name).relative_to(APP)
        if ('tests' in rel.parts or rel.name.startswith('test') or 'deploy' in rel.parts
                or rel.as_posix() in NON_RUNTIME_SCRIPTS or 'mock_patient_data' in rel.parts):
            continue
        if (rel.suffix == '.py' or 'static' in rel.parts or rel.name == 'DJANGO_LICENSE'
                or rel.name in {'requirements.txt', 'requirements-kingbase.txt'}):
            output[name] = data
    return output


def validate_feedback_portal(files):
    chunks = {name: data for name, data in files.items() if name.endswith('.js')}
    for marker in ('/feedback/', '/apply-feedback/', 'hospitalization_ids', '分解住院'):
        if not any(marker.encode() in data for data in chunks.values()):
            raise RuntimeError('Rebuild the audit feedback portal. Missing ' + marker)
    for page in ('AuditDetail-', 'TaskExecutionAddNewTask-'):
        if not any('/js/' + page in name for name in chunks):
            raise RuntimeError('Missing portal page ' + page)


def write_archive(archive, release, files):
    # Stable gzip header so the same source and release name produce the same installer.
    with gzip.GzipFile(archive, 'xb', mtime=0) as stream, tarfile.open(fileobj=stream, mode='w') as tar:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(release + '/' + name)
            info.size = len(data)
            info.mode = 0o755 if name == 'deploy.sh' else 0o644
            tar.addfile(info, io.BytesIO(data))


def manifest_for(files):
    return ''.join(digest(data) + '  ' + name + '\n' for name, data in sorted(files.items()))


def package(output, release_date=None):
    day = (release_date or date.today()).strftime('%Y%m%d')
    files = backend_files()
    files.update(frontend_files())
    for name in ['update_existing.py', 'prepare_rule_schema.py', 'prepare_hainan_schema.py']:
        files['deployment/kingbase/' + name] = (TOOLS / name).read_bytes()
    manifest = manifest_for(files)
    release = f'yibao-kingbase-full-{day}-' + digest(manifest.encode())[:8]
    metadata = {
        'release': release, 'branch': subprocess.check_output(['git', 'branch', '--show-current'], cwd=ROOT).decode().strip(),
        'base_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip(),
        'working_tree_snapshot': True, 'payload_manifest_sha256': digest(manifest.encode()),
        'backend_image': 'yibao:kingbase-test', 'reuse_existing_containers': True,
        'includes_frontend_build': True, 'frontend_build_mode': 'portal',
        'frontend_base': '/yibao/', 'frontend_api': '/yibao-api',
        'requires_internet': False, 'contains_images': False, 'contains_hainan_connection_credentials': False,
        'preserve_runtime_credentials_and_configuration': True,
        'full_database_migrations': False, 'prepare_rule_soft_delete_column_if_absent': True,
        'prepare_knowledge': (APP / KNOWLEDGE_COMMAND).as_posix() in files,
        'prepare_hainan_task_fields': True, 'seed_hainan_sql_rules': True,
        'server_acceptance': 'not_run',
    }
    version = (json.dumps(metadata, ensure_ascii=False, indent=2) + '\n').encode()
    files['DEPLOY_VERSION.json'] = version
    files[str(APP / 'DEPLOY_VERSION.json')] = version
    files['frontend-dist/DEPLOY_VERSION.json'] = version
    instructions = f'''本包更新当前运行的金仓 Docker 部署，修复结果审计详情中的违规条目和病历全文加载，并包含海南电子病历审核、两条 SQL 监管规则和规则生成修复。前端静态文件已按门户模式构建。

上传本目录的压缩包和 deploy-yibao.sh 到服务器同一个文件夹，例如 /root/uploads/yibao-{day}，然后执行：

    cd /root/uploads/yibao-{day}
    bash deploy-yibao.sh

上传目录可以自选，不要手工解压到正在使用的代码目录。无需输入金仓密码：脚本直接沿用现有容器环境，密码不会写入包、命令参数或部署记录。

脚本自动识别 yibao-backend-1012、yibao-celery-1012 和 yibao_front_0830 的实际挂载；备份将被覆盖的后端文件以及完整旧前端；停止服务、替换文件、启动原容器并检查后端、规则读取和前端文件。容器名称不同可在命令前设置 BACKEND_CONTAINER / CELERY_CONTAINER / FRONTEND_CONTAINER。

后端和 Celery 的 /app 可以保留独立挂载的配置、上传目录和日志目录。子挂载与本次源码更新路径重叠时，脚本会在切换前指出容器和挂载路径。

继续复用 yibao:kingbase-test 和原前端镜像，不需要导入镜像、联网、安装 Python/Node 依赖。保留当前数据库地址、库名、密码、模型连接、.env、deploy_settings.py、local_settings.py、端口、网络、Nginx 与外层网关。不会切回 MySQL，也不会重新创建容器。

部署先检查当前 SQL 规则与执行记录表，再按需补齐 tasks_task.data_source、tasks_task.dss_nm，并将机构编码字段放宽到至少 64 字符。原有规则软删除字段仍按需补齐。各服务和站点检查通过后，脚本向当前金仓业务库导入两条 SQL 规则，已有执行记录保留。脚本无需运行全库迁移。

海南病例审核使用后端和 Celery 各自的环境变量 `HAINAN_EMR_DATABASE_URL`。若容器尚未设置该变量，可在二者共用的 /app 宿主机挂载目录创建 `.env.hainan-emr-url`，仅允许服务账号读取，文件只写一行 `mysql+pymysql://` 连接串。配置凭据取自现场。病历账户需可读 record_store_medicalrecordexport。

两条 SQL 规则在 SQL 分析的规则列表中显示。`同院同诊断15日内再次入院` 查询原 ODS 数据源的 mdtrt_d，筛选期间内的再次入院。`医保结算药品缺少销售记录` 查询 fee_list_d 和 trns_sell，按原规则比对全历史，所选日期仅随执行记录保存。原 ODS 账户需要有这三张表的 SELECT 权限。部署导入按规则名称补缺，保留现场已有定义。

看到 DEPLOYMENT_COMPLETED 表示部署检查通过。打开前端入口 http://10.130.76.47:8080/yibao/ 并强制刷新，登录后从任务明细打开一条已有违规结果，检查违规条目和病历全文，再用目标规则验证编译。

切换中失败会尝试恢复原文件并启动原容器。恢复代码时保留新增的兼容字段、已导入的 SQL 规则和执行记录。成功部署后若要恢复文件，在同一个上传目录执行：

    bash deploy-yibao.sh --rollback

保留解压目录中的 DEPLOY_STATE.json 和脚本打印的备份目录，不要删除或混用其他版本。该脚本面向已运行的金仓版本，不用于首次安装或 MySQL 切换。
'''
    files['使用说明.txt'] = instructions.encode()
    files['SHA256SUMS'] = manifest_for(files).encode()
    output.mkdir(parents=True, exist_ok=True)
    archive = output / (release + '.tar.gz')
    if archive.exists() or (output / 'deploy-yibao.sh').exists():
        raise RuntimeError('Output already contains a release; choose another directory.')
    write_archive(archive, release, files)
    archive_hash = digest(archive.read_bytes())
    installer = output / 'deploy-yibao.sh'
    installer.write_text('''#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
for command in docker python3 sha256sum tar; do
    command -v "$command" >/dev/null || { printf '缺少命令：%s\\n' "$command" >&2; exit 1; }
done
printf '%s  %s\\n' 'ARCHIVE_HASH' 'ARCHIVE_NAME' | sha256sum -c -
if [[ ! -e 'RELEASE_NAME' ]]; then
    tar -xzf 'ARCHIVE_NAME'
fi
exec python3 'RELEASE_NAME/deployment/kingbase/update_existing.py' "$@"
'''.replace('ARCHIVE_HASH', archive_hash).replace('ARCHIVE_NAME', archive.name).replace('RELEASE_NAME', release))
    installer.chmod(0o755)
    (output / '使用说明.txt').write_text(instructions)
    (output / 'DEPLOY_VERSION.json').write_bytes(version)
    (output / 'SHA256SUMS').write_text(''.join(digest(path.read_bytes()) + '  ' + path.name + '\n'
                                            for path in [archive, installer, output / '使用说明.txt', output / 'DEPLOY_VERSION.json']))
    print(archive)
    return archive


def package_rule_export(output, release_date, *, feature='rule-export'):
    day = release_date.strftime('%Y%m%d')
    feedback = feature == 'audit-feedback'
    portal = feature in {'knowledge', 'audit-feedback'}
    backend = knowledge_files(AUDIT_FEEDBACK_APP_FILES if feedback else ()) if portal else backend_files()
    sources = {'backend': backend, 'frontend': frontend_files()}
    if not any(b'/rules/export' in data for name, data in sources['frontend'].items()
               if name.endswith('.js')):
        raise RuntimeError('The portal build does not contain the rule export endpoint.')
    if portal and not any(
            all(marker in data for marker in (b'/knowledge/', b'bulk-delete/', b'template/', b'import/'))
            for name, data in sources['frontend'].items() if name.endswith('.js')):
        raise RuntimeError('Rebuild the portal with the knowledge API client.')
    if portal:
        markers = ('病例问题', '/rule-issues/', '下载全部报错', 'rule_issues')
        if not (any(all(marker.encode() in data for marker in markers)
                    for name, data in sources['frontend'].items()
                    if '/js/CaseIssuesButton' in name and name.endswith('.js'))
                and any('下载完整报告 Word'.encode() in data
                        for name, data in sources['frontend'].items()
                        if '/js/SpecificTaskResult-' in name and name.endswith('.js'))):
            raise RuntimeError('Rebuild the portal with rule issue details and downloads.')
        sources['frontend']['deployment/kingbase/check_frontend_version.py'] = (
            TOOLS / 'check_frontend_version.py').read_bytes()
    if feedback:
        validate_feedback_portal(sources['frontend'])
        sources['backend']['deployment/kingbase/prepare_audit_feedback.py'] = (
            TOOLS / 'prepare_audit_feedback.py').read_bytes()
    output.mkdir(parents=True, exist_ok=True)
    release_names = {component: f'yibao-{component}-{feature}-{day}' for component in sources}
    archives = {component: output / f'{release}.tar.gz' for component, release in release_names.items()}
    if any(path.exists() for path in [*archives.values(), output / 'SHA256SUMS']):
        raise RuntimeError('Output already contains a release; choose another directory.')

    updater = (TOOLS / 'update_existing.py').read_bytes()
    base_commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip()
    for component, files in sources.items():
        release = release_names[component]
        files['deployment/kingbase/update_existing.py'] = updater
        files['deploy.sh'] = f'''#!/usr/bin/env bash
set +x
set -euo pipefail
cd -- "$(dirname -- "${{BASH_SOURCE[0]}}")"
exec python3 deployment/kingbase/update_existing.py --component {component} "$@"
'''.encode()
        payload_hash = digest(manifest_for(files).encode())
        prepare_knowledge = not feedback and (APP / KNOWLEDGE_COMMAND).as_posix() in files
        prepare_feedback = feedback and component == 'backend'
        metadata = {
            'release': f'{release}-{payload_hash[:8]}', 'component': component,
            'base_commit': base_commit, 'working_tree_snapshot': True,
            'payload_manifest_sha256': payload_hash, 'reuse_existing_containers': True,
            'database_schema_changes': prepare_knowledge or prepare_feedback,
            'prepare_knowledge': prepare_knowledge, 'audit_feedback': feedback,
            'prepare_audit_feedback': prepare_feedback,
            'full_database_migrations': False, 'seed_hainan_sql_rules': False,
            'requires_internet': False, 'server_acceptance': 'not_run',
        }
        version = (json.dumps(metadata, ensure_ascii=False, indent=2) + '\n').encode()
        files['DEPLOY_VERSION.json'] = version
        prefix = APP if component == 'backend' else Path('frontend-dist')
        files[(prefix / 'DEPLOY_VERSION.json').as_posix()] = version
        files['SHA256SUMS'] = manifest_for(files).encode()
        write_archive(archives[component], release, files)
        print(archives[component])

    (output / 'SHA256SUMS').write_text(''.join(
        f'{digest(archive.read_bytes())}  {archive.name}\n' for archive in archives.values()))


def write_standalone_installer(archive, installer, target):
    """Embed the verified component bundle in the existing Bash installer."""
    script = installer.read_text()
    marker = f"archive='{archive.name}'"
    content = archive.read_bytes()
    checksum = digest(content)
    if script.count(marker) != 1 or checksum not in script:
        raise RuntimeError('Installer and component archive do not match.')
    payload = base64.encodebytes(content).decode('ascii')
    unpack = f"""mkdir -p -- '{target.stem}'
cd -- '{target.stem}'
{marker}
if [[ ! -f "$archive" ]]; then
    printf '%s\\n' '正在解出内置医保升级包……'
    tmp=$(mktemp "./$archive.XXXXXX")
    trap 'rm -f -- "$tmp"' EXIT
    python3 -c 'import base64, sys; base64.decode(sys.stdin.buffer, sys.stdout.buffer)' > "$tmp" <<'YIBAO_BUNDLE_END'
{payload}YIBAO_BUNDLE_END
    printf '%s  %s\\n' '{checksum}' "$tmp" | sha256sum -c -
    mv -- "$tmp" "$archive"
    trap - EXIT
fi"""
    script = script.replace('deploy-yibao.sh', target.name).replace(marker, unpack)
    with target.open('x', encoding='utf-8') as output:
        output.write(script)
    target.chmod(0o755)
    print(target)


def combine_rule_export(source, output, release_date, *, feature='rule-export'):
    day = release_date.strftime('%Y%m%d')
    checksums = dict(line.split('  ', 1)[::-1] for line in (source / 'SHA256SUMS').read_text().splitlines())
    files = {}
    for component in ('backend', 'frontend'):
        name = f'yibao-{component}-{feature}-{day}.tar.gz'
        data = (source / name).read_bytes()
        if digest(data) != checksums.get(name):
            raise RuntimeError('Component checksum failed: ' + name)
        files[name] = data
    component_manifest = manifest_for(files)
    files['SHA256SUMS'] = component_manifest.encode()

    release = f'yibao-{feature}-{day}'
    extracted_dir = release + '-' + digest(component_manifest.encode())[:8]
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f'{release}.tar.gz'
    installer = output / 'deploy-yibao.sh'
    if archive.exists() or installer.exists():
        raise RuntimeError('Output already contains a release; choose another directory.')
    write_archive(archive, extracted_dir, files)

    template = (TOOLS / 'release_rule_export.sh').read_text()
    installer.write_text(template.replace('@@ARCHIVE@@', archive.name)
                         .replace('@@SHA256@@', digest(archive.read_bytes()))
                         .replace('@@DIRECTORY@@', extracted_dir)
                         .replace('@@FEATURE@@', feature)
                         .replace('@@DATE@@', day))
    installer.chmod(0o755)
    print(archive)
    print(installer)
    if feature == 'audit-feedback':
        write_standalone_installer(archive, installer, output / f'yibao-update-{day}.sh')


def package_knowledge(output, release_date, *, feature='knowledge'):
    with tempfile.TemporaryDirectory(prefix='yibao-components-') as tmp:
        package_rule_export(Path(tmp), release_date, feature=feature)
        combine_rule_export(Path(tmp), output, release_date, feature=feature)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--release-date', type=date.fromisoformat, metavar='YYYY-MM-DD')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--audit-feedback', action='store_true',
                      help='Build the offline split-admission and result feedback update.')
    mode.add_argument('--knowledge', action='store_true', help='Build one offline knowledge archive and installer.')
    mode.add_argument('--rule-export-split', action='store_true')
    mode.add_argument('--combine-rule-export-from', type=Path)
    args = parser.parse_args()
    if args.audit_feedback:
        package_knowledge(args.output.resolve(), args.release_date or date.today(), feature='audit-feedback')
    elif args.knowledge:
        package_knowledge(args.output.resolve(), args.release_date or date.today())
    elif args.rule_export_split:
        package_rule_export(args.output.resolve(), args.release_date or date.today())
    elif args.combine_rule_export_from:
        combine_rule_export(args.combine_rule_export_from.resolve(), args.output.resolve(),
                            args.release_date or date.today())
    else:
        package(args.output.resolve(), args.release_date)
