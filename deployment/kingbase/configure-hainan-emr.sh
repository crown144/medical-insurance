#!/usr/bin/env bash
set +x
set +v
set -euo pipefail

backend=${BACKEND_CONTAINER:-yibao-backend-1012}
celery=${CELERY_CONTAINER:-yibao-celery-1012}
mount_format='{{range .Mounts}}{{if and (eq .Destination "/app") (eq .Type "bind")}}{{.Source}}{{end}}{{end}}'
backend_mount=$(docker inspect --format "$mount_format" "$backend")
celery_mount=$(docker inspect --format "$mount_format" "$celery")
if [[ -z "$backend_mount" || "$backend_mount" != "$celery_mount" ]]; then
  printf '后端和 Celery 需要共用 /app 源码挂载目录。\n' >&2
  exit 1
fi

settings_check=$(cat <<'PY'
from pathlib import Path

from django.conf import settings

if (getattr(settings, 'HAINAN_EMR_DATABASE_URL', '') or '').strip():
    raise SystemExit('当前容器已有 HAINAN_EMR_DATABASE_URL 设置，请在原配置中维护。')
base = Path(settings.BASE_DIR).resolve()
if base != Path('/app') and Path('/app') not in base.parents:
    raise SystemExit('当前容器的 Django 配置目录不在 /app 挂载内。')
print(base)
PY
)
backend_base=$(docker exec -w /app "$backend" python manage.py shell -c "$settings_check")
celery_base=$(docker exec -w /app "$celery" python manage.py shell -c "$settings_check")
if [[ "$backend_base" != "$celery_base" ]]; then
  printf '后端和 Celery 的 Django 配置目录不同。\n' >&2
  exit 1
fi

IFS= read -r -s -p '粘贴文档中从 mysql+pymysql:// 开始的完整连接串，然后回车：' hainan_url
printf '\n'
if [[ "$hainan_url" != mysql+pymysql://* ]]; then
  printf '请粘贴完整的 mysql+pymysql:// 连接串。\n' >&2
  exit 1
fi

probe=$(cat <<'PY'
import os
import socket
import sys

from django.conf import settings
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.pool import NullPool

from data_adapter.emr_db import HainanEmrError, get_hainan_emr_url

settings.HAINAN_EMR_DATABASE_URL = sys.stdin.read().strip()
try:
    url = get_hainan_emr_url()
except HainanEmrError as exc:
    raise SystemExit(str(exc)) from None

address = f'{url.host}:{url.port or 3306}'
try:
    with socket.create_connection((url.host, url.port or 3306), timeout=5):
        pass
except socket.gaierror:
    raise SystemExit(f'域名解析失败，当前容器无法解析 {url.host}。请核对病历库和当前容器的 Docker 网络。') from None
except TimeoutError:
    raise SystemExit(f'端口连接超时，当前容器无法连通 {address}。') from None
except ConnectionRefusedError:
    raise SystemExit(f'端口拒绝连接，请核对 {address} 的 MySQL 监听状态。') from None
except OSError:
    raise SystemExit(f'无法连通 {address}，请核对路由和端口访问。') from None

list_orgs = os.environ.get('HAINAN_SETUP_LIST_ORGS') == '1'
sql = (
    'SELECT DISTINCT mdc_org_cd, mdc_org_nm FROM record_store_medicalrecordexport ORDER BY mdc_org_cd'
    if list_orgs else 'SELECT mdc_org_cd, mdc_org_nm FROM record_store_medicalrecordexport LIMIT 0'
)
try:
    engine = create_engine(
        url, poolclass=NullPool, hide_parameters=True,
        connect_args={'connect_timeout': 5, 'read_timeout': 10, 'write_timeout': 10},
    )
    try:
        with engine.connect() as connection:
            rows = connection.execute(text(sql)).fetchall()
    finally:
        engine.dispose()
except DBAPIError as exc:
    args = getattr(exc.orig, 'args', ())
    code = args[0] if args and isinstance(args[0], int) else None
    errors = {
        1044: '账号没有访问海南病历库的权限。',
        1045: 'MySQL 拒绝登录。请核对密码和账号允许登录的来源主机。',
        1049: '连接串指定的数据库不存在。',
        1054: '病历表缺少查询所需字段。',
        1130: 'MySQL 不允许当前容器所在的主机连接。',
        1142: '账号没有病历表的 SELECT 权限。',
        1143: '账号没有病历表字段的 SELECT 权限。',
        1146: '目标库找不到 record_store_medicalrecordexport 表。',
        2003: 'MySQL 连接失败，请核对服务器和端口。',
        2005: 'MySQL 主机名解析失败。',
        2006: 'MySQL 连接中断。',
        2013: 'MySQL 连接中断或查询超时。',
    }
    message = errors.get(code, 'MySQL 连接或查询失败。')
    raise SystemExit(f'MySQL 错误 {code}：{message}' if code is not None else message) from None
except (OSError, RuntimeError, SQLAlchemyError):
    raise SystemExit('MySQL 驱动无法完成连接，请核对驱动和认证方式。') from None

print('连接及病历表读取权限验证通过。')
if list_orgs:
    print('医疗机构代码\t医院名称')
    for code, name in rows:
        print(f'{code}\t{name}')
    if not rows:
        print('源库暂无机构记录。')
PY
)

probe_failed=0
for container in "$backend" "$celery"; do
  printf '\n检查容器 %s\n' "$container"
  if ! printf '%s\n' "$hainan_url" | docker exec -i -e HAINAN_SETUP_LIST_ORGS=0 -w /app "$container" python manage.py shell -c "$probe"; then
    probe_failed=1
  fi
done
if (( probe_failed )); then
  printf '\n连接验证失败，配置文件未写入。\n' >&2
  exit 1
fi

configure=$(cat <<'PY'
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.conf import settings

url = sys.stdin.read().strip()
target = Path(settings.BASE_DIR) / '.env.hainan-emr-url'
temporary = None
try:
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent, delete=False) as config:
        temporary = Path(config.name)
        config.write(url + '\n')
    temporary.replace(target)
except OSError:
    raise SystemExit('连接已验证，但无法写入 /app 下的配置文件。请检查后端挂载目录的写权限。') from None
finally:
    if temporary is not None:
        temporary.unlink(missing_ok=True)

print('连接配置已保存。')
PY
)
printf '%s\n' "$hainan_url" | docker exec -i -w /app "$backend" python manage.py shell -c "$configure"

docker exec -w /app "$celery" python manage.py shell -c '
from data_adapter.emr_db import HainanEmrError, get_hainan_emr_url

try:
    get_hainan_emr_url()
except HainanEmrError as exc:
    raise SystemExit(f"Celery 验证失败：{exc}") from None
print("Celery 读取配置成功。")
'

if ! printf '%s\n' "$hainan_url" | docker exec -i -e HAINAN_SETUP_LIST_ORGS=1 -w /app "$backend" python manage.py shell -c "$probe"; then
  printf '连接配置已生效，医院清单查询失败。\n' >&2
fi
unset hainan_url
