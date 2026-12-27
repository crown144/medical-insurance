"""Generate an isolated Django 4.2.23 PostgreSQL-derived driver backend.

No monkeypatching django or psycopg2; the generated files live in this package.
The upstream Django license is copied alongside the derived modules.
"""
import ast
from pathlib import Path
import django
import importlib.metadata
import shutil

if django.VERSION[:3] != (4, 2, 23):
    raise SystemExit('Expected Django 4.2.23; refusing an unreviewed backend version.')
source = Path(django.__file__).parent / 'db/backends/postgresql'
import argparse
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--target', type=Path, default=Path(__file__).resolve().parents[2] /
                    'medical-insurance-system-backend/medical_audit_project/yibao_kingbase/_django')
target = parser.parse_args().target
target.mkdir(exist_ok=True)
for name in ('__init__', 'base', 'client', 'creation', 'features', 'introspection',
             'operations', 'schema', 'psycopg_any'):
    code = (source / (name + '.py')).read_text()
    if name == 'psycopg_any':
        tree = ast.parse(code)
        branch = next(n for n in tree.body if isinstance(n, ast.Try))
        # Force the driver-2 API; do not opportunistically load psycopg 3.
        code = '\n'.join(ast.unparse(n) for n in branch.handlers[0].body) + '\n'
    if name == 'base':
        old = '''try:
    try:
        import psycopg as Database
    except ImportError:
        import psycopg2 as Database
except ImportError:
    raise ImproperlyConfigured("Error loading psycopg2 or psycopg module")'''
        if old not in code:
            raise SystemExit('Unexpected Django driver loader.')
        code = code.replace(old, 'import ksycopg2 as Database', 1)
    code = code.replace('django.db.backends.postgresql', 'yibao_kingbase._django')
    code = code.replace('psycopg2', 'ksycopg2')
    # The initial replacement must not turn the existing ksycopg2 into ksyc... .
    code = code.replace('kksycopg2', 'ksycopg2')
    ast.parse(code)
    (target / (name + '.py')).write_text(code)
print('Isolated backend generated from Django', django.get_version())
dist = importlib.metadata.distribution('Django')
for file in dist.files or []:
    if str(file).endswith('LICENSE'):
        shutil.copyfile(dist.locate_file(file), target/'DJANGO_LICENSE')
        break
else:
    raise SystemExit('Django license not found; do not distribute generated backend.')
