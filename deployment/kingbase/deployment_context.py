"""Read the two existing containers' deployment context without printing secrets."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


def context(containers):
    roots, projects, file_lists = set(), set(), set()
    for container in containers:
        app_mounts = [m for m in container.get('Mounts', []) if m['Destination'] == '/app']
        if len(app_mounts) != 1 or app_mounts[0].get('Type') != 'bind':
            raise ValueError('Expected one existing bind mount at /app for backend and Celery.')
        app = Path(app_mounts[0]['Source']).resolve()
        if app.name != 'medical_audit_project' or not (app / 'manage.py').is_file():
            raise ValueError('Existing /app is not a medical_audit_project source directory.')
        roots.add(str(app.parent))
        labels = container.get('Config', {}).get('Labels') or {}
        project = labels.get('com.docker.compose.project')
        if not project:
            raise ValueError('Cannot read the existing Compose project label.')
        projects.add(project)
        originals = labels.get('com.docker.compose.project.config_files') or str(app.parent / 'docker-compose.yml')
        files = []
        for name in originals.split(','):
            path = Path(name)
            if not path.is_absolute():
                path = app.parent / path
            if not path.is_file():
                raise ValueError('Existing Compose file is missing: ' + str(path))
            files.append(str(path.resolve()))
        file_lists.add(','.join(files))
        command = container.get('Config', {}).get('Cmd') or []
        if isinstance(command, list):
            command = ' '.join(command)
        # Explicit command-line settings override the environment supplied by dc.
        tokens = shlex.split(command)
        for i, token in enumerate(tokens):
            value = None
            if token == '--settings' and i + 1 < len(tokens):
                value = tokens[i + 1]
            elif token.startswith('--settings='):
                value = token.split('=', 1)[1]
            elif token.startswith('DJANGO_SETTINGS_MODULE='):
                value = token.split('=', 1)[1]
            if value is not None and value != 'kingbase_settings':
                raise ValueError('Existing service command overrides Django settings; change it to kingbase_settings first.')
        if re.search(r'\bmanage\.py\s+(?:migrate|flush)\b', command):
            raise ValueError('Existing service command contains automatic database DDL; remove it first.')
    if len(roots) != 1 or len(projects) != 1 or len(file_lists) != 1:
        raise ValueError('Backend and Celery must share one source directory and Compose project/configuration.')
    return roots.pop(), projects.pop(), file_lists.pop()


if __name__ == '__main__':
    try:
        names = [os.environ.get('BACKEND_CONTAINER', 'yibao-backend-1012'),
                 os.environ.get('CELERY_CONTAINER', 'yibao-celery-1012')]
        containers = json.loads(subprocess.check_output(['docker', 'inspect', *names]))
        if len(containers) != 2:
            raise ValueError('Expected the existing backend and Celery containers.')
        print('\t'.join(context(containers)))
    except (ValueError, subprocess.CalledProcessError) as exc:
        print('Deployment context error: ' + str(exc), file=sys.stderr)
        sys.exit(2)
