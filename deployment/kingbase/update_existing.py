#!/usr/bin/env python3
"""Update the existing offline Kingbase containers without replacing their config."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import time
import uuid
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / 'medical-insurance-system-backend/medical_audit_project'
FRONT = ROOT / 'frontend-dist'
STATE = ROOT / 'DEPLOY_STATE.json'

# Executed in the currently running backend, before stopping any services.
# The container keeps its own environment and configuration, including nested
# /app bind mounts. Only the new Python source crosses docker exec's stdin.
STAGED_KNOWLEDGE = """
import io, os, runpy, sys, tempfile, zipfile
from pathlib import Path

live = Path.cwd()
with tempfile.TemporaryDirectory(prefix='yibao-knowledge-') as directory:
    stage = Path(directory)
    with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as files:
        files.extractall(stage)
    for parent in (Path('.'), Path('medical_audit_project')):
        for name in ('deploy_settings.py', 'local_settings.py', '.env'):
            original = live / parent / name
            if original.is_file():
                (stage / parent / name).symlink_to(original)
    sys.path[:0] = [str(stage), str(live)]
    from django.conf import settings
    if settings.DATABASES['default']['ENGINE'] != 'yibao_kingbase':
        raise RuntimeError('Expected the existing Kingbase database')
    sys.argv = [str(stage / 'manage.py'), 'prepare_knowledge']
    runpy.run_path(sys.argv[0], run_name='__main__')
"""

KNOWLEDGE_CHECK = """
from django.urls import resolve
from knowledge.models import KnowledgeRecord, CatalogSeed
for kind in ('items', 'drugs', 'icd', 'operations', 'vectors'):
    resolve('/api/knowledge/' + kind + '/')
    resolve('/api/knowledge/' + kind + '/import/')
    resolve('/api/knowledge/' + kind + '/template/')
list(KnowledgeRecord.objects.all()[:1])
list(CatalogSeed.objects.all()[:1])
print('KNOWLEDGE_ROUTES_AND_TABLES_OK')
"""


RULE_ISSUE_SCHEMA = """
import django
django.setup()
from django.db import connection, transaction
if connection.settings_dict['ENGINE'] != 'yibao_kingbase':
    raise RuntimeError('需要已运行的金仓业务库。')
with transaction.atomic(), connection.cursor() as cursor:
    cursor.execute("SET LOCAL lock_timeout = '10s'")
    cursor.execute('ALTER TABLE "public"."tasks_task" ADD COLUMN IF NOT EXISTS "rule_issues" pg_catalog.json')
    cursor.execute("SELECT pg_catalog.format_type(att.atttypid, NULL) FROM pg_catalog.pg_attribute att "
                   "WHERE att.attrelid = 'public.tasks_task'::regclass AND att.attname = 'rule_issues' "
                   "AND NOT att.attisdropped")
    if cursor.fetchone()[0] not in ('json', 'jsonb'):
        raise RuntimeError('现有 rule_issues 列类型不兼容。')
print('RULE_ISSUE_SCHEMA_READY')
"""

RULE_ISSUE_CHECK = """
from tasks.models import Task
from tasks.tasks import run_audit_task
from engine.rule_diagnostics import RuleReads
from results.report_generator import report_issues
list(Task.objects.values_list('rule_issues', flat=True)[:1])
print('RULE_ISSUE_REPORT_READY')
"""

AUDIT_FEEDBACK_CHECK = """
from django.core.management import get_commands
from django.urls import resolve
from medical_audit_project.celery import app
from engine import split_admission
from results import feedback
from results.models import Result
from rules.services import feedback_code
from tasks import rule_versions
from tasks.models import TaskRule
from tasks.tasks import run_audit_task
for action in ('feedback', 'apply-feedback'):
    view = resolve('/api/results/1/' + action + '/').func
    if not getattr(view, 'actions', {}).get('post'):
        raise RuntimeError('缺少反馈 POST 接口 ' + action)
if run_audit_task.name not in app.tasks or not {'install_split_rule', 'check_split_source'} <= get_commands().keys():
    raise RuntimeError('未能加载审核任务或分解住院管理命令。')
list(TaskRule.objects.values_list('feedback_code', flat=True)[:1])
list(Result.objects.values_list('previous_hospitalization_id', flat=True)[:1])
print('AUDIT_FEEDBACK_ROUTES_AND_TASK_OK')
"""

# Verify the signing keys used by the web process and worker match, without
# reading either key or issuing a token valid for any application endpoint.
SIGNING_PROBE = """
from django.core import signing
print(signing.dumps('probe', salt='yibao.deploy.signing-check.v1'))
"""

VERIFY_SIGNING_PROBE = """
import sys
from django.core import signing
if signing.loads(sys.stdin.read().strip(), salt='yibao.deploy.signing-check.v1') != 'probe':
    raise RuntimeError('后端签名验证失败。')
print('CELERY_SIGNING_CHECK_OK')
"""


def run(args, capture=False, data=None, timeout=180):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None, check=True, timeout=timeout).stdout


def inspect(names):
    return json.loads(run(['docker', 'inspect'] + names, capture=True))


def env(row):
    return dict(item.split('=', 1) for item in row['Config'].get('Env', []) if '=' in item)


def mount(row, destination):
    matches = [item for item in row.get('Mounts', []) if item['Destination'] == destination]
    if len(matches) != 1 or matches[0].get('Type') != 'bind':
        raise RuntimeError('容器必须使用现有 bind mount：' + destination)
    result = Path(matches[0]['Source'])
    if result.is_symlink() or not result.is_dir() or result.resolve() == Path('/'):
        raise RuntimeError('原挂载目录无效：' + str(result))
    return result.resolve()


def child_mounts(row, root):
    root = PurePosixPath(root)
    for item in row.get('Mounts', []):
        destination = PurePosixPath(item['Destination'])
        if root in destination.parents:
            yield destination, item


def overlaps(first, second):
    return first == second or first in second.parents or second in first.parents


def check_backend_mounts(rows, app, overlay_paths):
    overlay_destinations = [PurePosixPath('/app', rel.as_posix()) for rel in overlay_paths]
    overlay_sources = [((app / rel).resolve(), rel) for rel in overlay_paths]
    for row in rows:
        name = row['Name'].lstrip('/')
        for destination, item in child_mounts(row, '/app'):
            for target in overlay_destinations:
                if overlaps(destination, target):
                    raise RuntimeError(f'容器 {name} 的子挂载 {destination} 与发布文件 {target} 重叠。')
            source = Path(item.get('Source') or '')
            if source.is_absolute():
                source = source.resolve()
                for target, rel in overlay_sources:
                    if overlaps(source, target):
                        raise RuntimeError(f'容器 {name} 的子挂载 {destination} 使用了发布文件 /app/{rel.as_posix()} 所在的宿主机路径。')


def save(state):
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n')
    STATE.chmod(0o600)


def verify():
    verified = set()
    for line in (ROOT / 'SHA256SUMS').read_text().splitlines():
        expected, name = line.split('  ', 1)
        path = ROOT / name
        if path.is_symlink() or ROOT not in path.resolve().parents:
            raise RuntimeError('非法发布路径：' + name)
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError('部署文件校验失败：' + name)
        verified.add(path)
    for folder in (APP, FRONT):
        if any(path.is_symlink() or (path.is_file() and path not in verified)
               for path in folder.rglob('*')):
            raise RuntimeError('部署目录包含未登记的文件或链接：' + str(folder))


def prepare_knowledge(backend, overlay_paths):
    command = Path('knowledge/management/commands/prepare_knowledge.py')
    if command not in overlay_paths:
        raise RuntimeError('发布包缺少知识库初始化命令。')
    files = io.BytesIO()
    with zipfile.ZipFile(files, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for rel in overlay_paths:
            if rel.suffix == '.py':
                archive.writestr(rel.as_posix(), (APP / rel).read_bytes())
    print('用新版代码检查并初始化知识库，原服务继续运行。首次复制项目和药品目录可能需要几分钟。', flush=True)
    run(['docker', 'exec', '-i', '-w', '/app', backend, 'python', '-B', '-c', STAGED_KNOWLEDGE],
        data=files.getvalue(), timeout=1800)


def discover_backend(overlay_paths):
    names = [os.environ.get('BACKEND_CONTAINER', 'yibao-backend-1012'),
             os.environ.get('CELERY_CONTAINER', 'yibao-celery-1012')]
    rows = inspect(names)
    if len(rows) != 2:
        raise RuntimeError('未找到原后端和 Celery 容器。')
    sources = []
    for row in rows:
        config = env(row)
        if not row['State']['Running']:
            raise RuntimeError('请先确认原后端和 Celery 容器正在运行。')
        if row['Config']['Image'] != 'yibao:kingbase-test':
            raise RuntimeError('本包用于已切换金仓的 yibao:kingbase-test 容器。')
        if (config.get('DJANGO_SETTINGS_MODULE') != 'kingbase_settings'
                or not config.get('KB_PASSWORD') or not config.get('KB_NAME')):
            raise RuntimeError('原容器未配置完整金仓环境；不会猜测或覆盖数据库连接。')
        if row['Config'].get('Entrypoint'):
            raise RuntimeError('原容器含启动入口脚本，需要确认不会自动迁移后再更新。')
        command = row['Config'].get('Cmd') or []
        command = ' '.join(command) if isinstance(command, list) else command
        if 'manage.py migrate' in command or 'manage.py flush' in command:
            raise RuntimeError('原启动命令包含数据库迁移/清空操作。')
        sources.append(mount(row, '/app'))
    if sources[0] != sources[1] or not (sources[0] / 'manage.py').is_file():
        raise RuntimeError('后端和 Celery 必须共用原 /app 源码目录。')
    check_backend_mounts(rows, sources[0], overlay_paths)
    for key in ['KB_HOST', 'KB_PORT', 'KB_NAME', 'KB_USER', 'KB_PASSWORD']:
        if env(rows[0]).get(key) != env(rows[1]).get(key):
            raise RuntimeError('后端和 Celery 的金仓配置不一致。')
    return names, sources[0]


def discover_frontend():
    front_name = os.environ.get('FRONTEND_CONTAINER', 'yibao_front_0830')
    try:
        front = inspect([front_name])[0]
    except subprocess.CalledProcessError:
        if 'FRONTEND_CONTAINER' in os.environ:
            raise RuntimeError('未找到 FRONTEND_CONTAINER 指定的前端容器。')
        ids = run(['docker', 'ps', '-q'], capture=True).decode().split()
        candidates = [row for row in inspect(ids) if any(
            m['Destination'] == '/usr/share/nginx/html' and m.get('Type') == 'bind'
            for m in row.get('Mounts', []))] if ids else []
        if len(candidates) != 1:
            raise RuntimeError('无法唯一识别前端；请使用 FRONTEND_CONTAINER=实际容器名 bash deploy-yibao.sh。')
        front = candidates[0]
        front_name = front['Name'].lstrip('/')
    if not front['State']['Running']:
        raise RuntimeError('原前端容器未运行。')
    static = mount(front, '/usr/share/nginx/html')
    nested = next(child_mounts(front, '/usr/share/nginx/html'), None)
    if nested:
        raise RuntimeError(f'前端容器 {front_name} 的子挂载 {nested[0]} 阻止安全切换前端目录。')
    if not (static / 'index.html').is_file():
        raise RuntimeError('前端挂载中没有 index.html。')
    return front_name, static


def wait_backend():
    url = os.environ.get('YIBAO_HEALTH_URL', 'http://127.0.0.1:8018/api/menu/all')
    for attempt in range(30):
        try:
            with urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError('后端健康检查未通过：' + url)


def audit_feedback_schema(backend, *, apply=False):
    script = ROOT / 'deployment/kingbase/prepare_audit_feedback.py'
    command = ['docker', 'exec', '-i', '-w', '/app', backend, 'python', '-']
    if apply:
        command.append('--apply')
    run(command, data=script.read_bytes())


def check_feedback_runtime(names):
    checks = AUDIT_FEEDBACK_CHECK
    if (APP / 'tasks/audit_export.py').is_file():
        checks += """
from tasks.audit_export import audit_workbook
view = resolve('/api/tasks/1/rule-issues/export/').func
if getattr(view, 'actions', {}).get('get') != 'export_rule_issues':
    raise RuntimeError('缺少病例问题 Excel 导出接口。')
print('AUDIT_WORKBOOK_ROUTE_OK')
"""
    for name in names:
        print('核验反馈接口、任务代码及数据库字段，容器 ' + name, flush=True)
        run(['docker', 'exec', '-w', '/app', name, 'python', 'manage.py',
             'shell', '-c', checks])
    try:
        proof = run(['docker', 'exec', '-w', '/app', names[0], 'python', '-c', SIGNING_PROBE],
                    capture=True)
        run(['docker', 'exec', '-i', '-w', '/app', names[1], 'python', '-c', VERIFY_SIGNING_PROBE],
            data=proof.strip().split(b'\n')[-1])
    except subprocess.CalledProcessError:
        raise RuntimeError('反馈签名验证失败，请确认后端和 Celery 的 Django 签名密钥一致。') from None


def check_feedback_backend():
    """Verify an installed release without preparing schema or submitting any task."""
    verify()
    metadata = json.loads((ROOT / 'DEPLOY_VERSION.json').read_text())
    if not (metadata.get('prepare_audit_feedback') or metadata.get('audit_feedback_patch')
            or metadata.get('runtime_only')):
        raise RuntimeError('仅审核反馈后端包支持此核验。')
    overlay = [path.relative_to(APP) for path in APP.rglob('*') if path.is_file()]
    names, app = discover_backend(overlay)
    for rel in overlay:
        target = app / rel
        if not target.is_file() or target.read_bytes() != (APP / rel).read_bytes():
            raise RuntimeError('当前后端与所核验版本不符，文件 ' + str(rel))
    if metadata.get('prepare_audit_feedback') or metadata.get('runtime_only'):
        audit_feedback_schema(names[0])
    check_feedback_runtime(names)
    wait_backend()
    print('审核反馈后端及 Celery 版本核验通过。', flush=True)
    if (APP / 'tasks/audit_export.py').is_file():
        print('病例问题导出接口核验通过。请在页面中点击“下载全部报错 Excel”。')
    elif metadata.get('audit_feedback_patch'):
        print(f'按任务核对就诊数据源时，请将下方的任务编号换成实际数字。\n'
              f'docker exec -w /app {names[1]} python manage.py check_split_source --task-id 任务编号')


def rollback(state):
    if not state.get('backend_changed') and not state.get('frontend_changed'):
        return
    print('正在恢复部署前的代码和前端文件……', flush=True)
    names = state['containers']
    run(['docker', 'stop', '-t', '30'] + names)
    if state.get('backend_changed'):
        app = Path(state['app'])
        backup = Path(state['backend_backup'])
        for item in state['backend_files']:
            target = app / item['name']
            if item['existed']:
                shutil.copy2(backup / item['name'], target)
            elif target.is_file():
                target.unlink()
    if state.get('frontend_changed'):
        static = Path(state['static'])
        old_static = Path(state['frontend_backup'])
        if old_static.is_dir():
            if static.exists():
                static.rename(str(static) + '.failed-' + uuid.uuid4().hex[:8])
            old_static.rename(static)
    run(['docker', 'start'] + names)
    state['status'] = 'rolled_back'
    save(state)
    print('已恢复原文件并启动原容器。', flush=True)


def deploy(component='all'):
    verify()
    if STATE.exists():
        raise RuntimeError('该解压目录已有部署记录；请保留记录，不要反复覆盖部署。需要恢复时执行 bash deploy-yibao.sh --rollback。')
    with_backend = component in {'all', 'backend'}
    with_frontend = component in {'all', 'frontend'}
    metadata = json.loads((ROOT / 'DEPLOY_VERSION.json').read_text())
    version = metadata['release']
    with_knowledge = with_backend and metadata.get('prepare_knowledge', False)
    with_feedback = with_backend and metadata.get('prepare_audit_feedback', False)
    feedback_patch = metadata.get('audit_feedback_patch', False)
    runtime_only = metadata.get('runtime_only', False)
    if feedback_patch and component != 'backend':
        raise RuntimeError('审核反馈补丁仅适用于后端。')
    suffix = version + '-' + time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
    state = {'status': 'prepared', 'release': version, 'containers': [],
             'backend_changed': False, 'frontend_changed': False}
    stage = None
    if with_backend:
        overlay_paths = [source.relative_to(APP) for source in sorted(APP.rglob('*')) if source.is_file()]
        if not overlay_paths:
            raise RuntimeError('发布包缺少后端文件。')
        names, app = discover_backend(overlay_paths)
        if metadata.get('rule_issues_patch') or feedback_patch:
            for name, expected in metadata['baseline_sha256'].items():
                path = app / name
                if expected is None:
                    if path.exists() and (not path.is_file() or path.read_bytes() != (APP / name).read_bytes()):
                        raise RuntimeError('现场已有同名文件，未覆盖：' + name)
                    continue
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    raise RuntimeError('现场文件与本次修复基线不匹配：' + name + '，请核对版本。')
        files = []
        for rel in overlay_paths:
            target = app / rel
            if target.is_symlink() or app not in target.resolve().parents:
                raise RuntimeError('后端文件存在非预期链接：' + str(rel))
            files.append({'name': str(rel), 'existed': target.is_file()})
        print('后端目录：' + str(app), flush=True)
        backup = app.parent / ('code-before-' + suffix)
        state.update(app=str(app), backend_backup=str(backup), backend_files=files)
        state['containers'].extend(names)
    if with_frontend:
        if not (FRONT / 'index.html').is_file():
            raise RuntimeError('发布包缺少前端文件。')
        front_name, static = discover_frontend()
        if runtime_only and b'/yibao/' not in (static / 'index.html').read_bytes():
            raise RuntimeError('原前端挂载与医保门户不匹配。')
        print('前端目录：' + str(static), flush=True)
        stage = static.parent / ('.dist-new-' + suffix)
        old_static = static.parent / ('dist-before-' + suffix)
        state.update(static=str(static), frontend_backup=str(old_static))
        state['containers'].append(front_name)
    print('识别原容器：' + ', '.join(state['containers']), flush=True)
    print('沿用原镜像、数据库凭据、模型配置、端口、网络和 Nginx 配置。', flush=True)
    if with_backend:
        run(['docker', 'exec', names[0], 'python', '-c',
             'import django, ksycopg2; import pymysql, sqlalchemy; '
             'from openai import OpenAI, APIConnectionError, APIStatusError, APITimeoutError; print("DEPENDENCIES_READY")'])
    if with_frontend:
        run(['docker', 'exec', front_name, 'nginx', '-t'])
    if runtime_only:
        if with_backend:
            audit_feedback_schema(names[0])
    elif with_feedback:
        print('检查金仓原审核表，按需增加任务规则反馈代码和关联住院号两个可空字段。', flush=True)
        audit_feedback_schema(names[0], apply=True)
    elif component == 'all':
        print('检查金仓 SQL 规则表并补齐海南审核任务字段和规则软删除字段。', flush=True)
        tools = ROOT / 'deployment/kingbase'
        for script, args in [('prepare_hainan_schema.py', []), ('prepare_rule_schema.py', ['--apply'])]:
            run(['docker', 'exec', '-i', names[0], 'python', '-', *args], data=(tools / script).read_bytes())
    with_issues = with_backend and Path('tasks/migrations/0008_task_rule_issues.py') in overlay_paths
    if with_issues and not with_feedback and not runtime_only:
        print('检查并按需新增任务未完成规则记录字段。', flush=True)
        run(['docker', 'exec', '-w', '/app', names[0], 'python', '-c', RULE_ISSUE_SCHEMA])
    if with_knowledge:
        prepare_knowledge(names[0], overlay_paths)
    try:
        if with_backend:
            backup.mkdir(mode=0o700)
        if with_frontend:
            shutil.copytree(FRONT, stage)
            # Archives use fixed mtimes. Nginx derives ETags from size and
            # whole-second mtime, so equal-length HTML can otherwise serve
            # stale script references even after a conditional reload.
            for name in ('index.html', '_app.config.js', 'DEPLOY_VERSION.json'):
                target = stage / name
                if target.is_file():
                    stamp = int(time.time())
                    previous = static / name
                    if previous.is_file() and int(previous.stat().st_mtime) == stamp:
                        stamp += 1
                    os.utime(target, (stamp, stamp))
            for path in [stage] + list(stage.rglob('*')):
                path.chmod(0o755 if path.is_dir() else 0o644)
        save(state)
        print('停止原服务并备份将被替换的文件……', flush=True)
        run(['docker', 'stop', '-t', '30'] + state['containers'])
        if with_backend:
            for item in files:
                if item['existed']:
                    dest = backup / item['name']
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(app / item['name'], dest)
            state['backend_changed'] = True
            save(state)
            for item in files:
                dest = app / item['name']
                parent = dest.parent
                missing = []
                while parent != app and not parent.exists():
                    missing.append(parent)
                    parent = parent.parent
                for parent in reversed(missing):
                    parent.mkdir(mode=0o755)
                    parent.chmod(0o755)
                # Tar entries have a fixed timestamp. Give each copy a fresh
                # mtime so Python never reuses stale same-size bytecode.
                shutil.copyfile(APP / item['name'], dest)
                dest.chmod(0o644)
        if with_frontend:
            state['frontend_changed'] = True
            save(state)
            static.rename(old_static)
            stage.rename(static)
        print('启动原容器并验证新版文件……', flush=True)
        run(['docker', 'start'] + state['containers'])
        if with_backend:
            run(['docker', 'exec', names[0], 'python', 'manage.py', 'check'])
            run(['docker', 'exec', names[0], 'python', '-c',
                 'import django; django.setup(); from rules.models import Rule; from rules.services import AgentAService; '
                 'assert AgentAService.validate_code("def execute_rule(ctx):\\n    return submit_result(False)")["valid"]; '
                 'list(Rule.objects.values_list("id", flat=True)[:1]); print("KINGBASE_RULE_READ_OK")'])
            if with_issues:
                for container in names:
                    run(['docker', 'exec', '-w', '/app', container, 'python', 'manage.py',
                         'shell', '-c', RULE_ISSUE_CHECK])
            if (component == 'backend' or with_knowledge) and not metadata.get('rule_issues_patch'):
                run(['docker', 'exec', names[0], 'python', 'manage.py', 'shell', '-c',
                     'from django.urls import resolve; '
                     'assert resolve("/api/rules/export/").url_name == "rule-export"; '
                     'print("RULE_EXPORT_ROUTE_OK")'])
            if with_knowledge or runtime_only:
                run(['docker', 'exec', '-w', '/app', names[0], 'python', 'manage.py',
                     'shell', '-c', KNOWLEDGE_CHECK])
            if with_feedback or feedback_patch or runtime_only:
                check_feedback_runtime(names)
            wait_backend()
        if with_frontend:
            run(['docker', 'exec', front_name, 'nginx', '-t'])
            actual = run(['docker', 'exec', front_name, 'cat', '/usr/share/nginx/html/index.html'], capture=True)
            if actual != (FRONT / 'index.html').read_bytes():
                raise RuntimeError('前端容器尚未加载本次新版静态目录。')
        if not all(row['State']['Running'] for row in inspect(state['containers'])):
            raise RuntimeError('更新后有容器退出。')
        if with_feedback:
            print('注册分解住院代码规则，保留现场已修改的规则。', flush=True)
            run(['docker', 'exec', '-w', '/app', names[0], 'python', 'manage.py', 'install_split_rule'])
        elif component == 'all' and not runtime_only:
            print('向当前金仓业务库导入两条海南 SQL 规则……', flush=True)
            run(['docker', 'exec', names[0], 'python', 'manage.py', 'seed_hainan_sql_rules'])
        state['status'] = 'deployed'
        save(state)
        print('\nDEPLOYMENT_COMPLETED\n版本：' + version, flush=True)
        if with_backend:
            print('后端备份：' + str(backup), flush=True)
        if with_feedback:
            print('请在新建任务时选择分解住院，违规详情页可提交反馈并重算当前任务。', flush=True)
            print('文件回滚将保留新增字段、已安装规则及任务数据。', flush=True)
        if with_frontend:
            print('前端备份：' + str(old_static) + '\n请在浏览器按 Ctrl+F5 刷新。', flush=True)
    except BaseException:
        if state['backend_changed'] or state['frontend_changed']:
            rollback(state)
        elif STATE.exists():
            run(['docker', 'start'] + state['containers'])
            state['status'] = 'aborted_before_copy'
            save(state)
        raise
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--component', choices=('all', 'backend', 'frontend'), default='all')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--rollback', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    if args.check:
        if args.component != 'backend':
            parser.error('--check requires the audit feedback backend component')
        check_feedback_backend()
    elif args.rollback:
        state = json.loads(STATE.read_text())
        if state['status'] != 'deployed':
            raise RuntimeError('该部署记录不是待恢复的已部署状态。')
        rollback(state)
    else:
        deploy(args.component)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Do not print docker inspect data or environment values containing credentials.
        print('部署失败：' + str(exc), file=sys.stderr)
        sys.exit(1)
