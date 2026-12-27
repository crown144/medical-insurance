"""SQL/conversion tests on macOS without a Kingbase binary driver.

Explicitly substitutes psycopg2 ONLY in this test process. Connections are
blocked. This does not validate ksycopg2 or Kingbase behavior. On Linux run
test_adapter.py with the real ksycopg2 wheel instead.
"""
import importlib
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / 'medical-insurance-system-backend/medical_audit_project'))
for suffix in ('', '.extensions', '.extras', '.errors', '.sql'):
    sys.modules['ksycopg2' + suffix] = importlib.import_module('psycopg2' + suffix)
print('SQL_ONLY: psycopg2 test substitute; real driver/server NOT tested.', flush=True)
with patch('psycopg2.connect', side_effect=AssertionError('Offline tests cannot connect')):
    runpy.run_path(str(Path(__file__).with_name('test_adapter.py')), run_name='__main__')
