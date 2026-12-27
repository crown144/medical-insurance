#!/usr/bin/env bash
set -uo pipefail

usage() {
  cat <<'EOF'
用法：bash check_runtime_versions.sh [--db-container 容器名] [--kingbase-container 容器名] [应用容器名 ...]

默认检查宿主机和所有运行中容器的 Python 环境。可用应用容器名缩小容器检查范围。
--db-container        从指定 Django 容器读取默认数据库版本。默认识别医保后端容器。
--kingbase-container  通过指定金仓容器中的 ksql 查询数据库版本。

可选环境变量：HOST_PYTHON、CONTAINER_PYTHON（指定 Python 路径），
DJANGO_SETTINGS、DJANGO_WORKDIR（默认 /app），KSQL_BIN（默认 ksql）。
ksql 使用其运行环境中的 PGHOST、PGPORT、PGDATABASE、PGUSER 和认证配置，不会提示输入密码。
无法确认金仓服务端版本时，脚本仍显示其他检测结果，并返回退出码 1。
EOF
}

db_container=''
kingbase_container=''
containers=()
while (( $# )); do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --db-container|--kingbase-container)
      if (( $# < 2 )) || [[ -z "$2" || "$2" == -* ]]; then
        printf '%s 需要容器名\n' "$1" >&2
        exit 2
      fi
      if [[ "$1" == --db-container ]]; then
        db_container=$2
      else
        kingbase_container=$2
      fi
      shift 2
      ;;
    -*) printf '未知参数：%s\n' "$1" >&2; exit 2 ;;
    *) containers+=("$1"); shift ;;
  esac
done

python_versions=$(cat <<'PY'
import sys

print('Python       {} ({})'.format(sys.version.split()[0], sys.executable))
try:
    from importlib.metadata import PackageNotFoundError, version
except ImportError:
    try:
        from pkg_resources import DistributionNotFound as PackageNotFoundError
        from pkg_resources import get_distribution
    except ImportError:
        print('  无法读取此 Python 环境的包版本元数据')
        sys.exit(0)

    def version(name):
        return get_distribution(name).version

for name in ('Celery', 'FastAPI', 'Uvicorn', 'Django', 'Gunicorn'):
    try:
        value = version(name)
    except PackageNotFoundError:
        value = '未安装'
    print('{:<12} {}'.format(name, value))
PY
)

django_db_version=$(cat <<'PY'
import importlib.util
import os
import sys
from contextlib import redirect_stdout

try:
    settings_override = sys.argv[1]
    if settings_override:
        os.environ['DJANGO_SETTINGS_MODULE'] = settings_override
    elif not os.environ.get('DJANGO_SETTINGS_MODULE'):
        if os.environ.get('KB_NAME') and importlib.util.find_spec('kingbase_settings'):
            os.environ['DJANGO_SETTINGS_MODULE'] = 'kingbase_settings'
        elif importlib.util.find_spec('deploy_settings'):
            os.environ['DJANGO_SETTINGS_MODULE'] = 'deploy_settings'
        else:
            os.environ['DJANGO_SETTINGS_MODULE'] = 'medical_audit_project.settings'

    with redirect_stdout(sys.stderr):
        from django.db import connections

        engine = connections.databases['default']['ENGINE'].lower()
        compatible_engine = 'kingbase' in engine or 'postgresql' in engine
    if not compatible_engine:
        print('Django 默认库未配置为金仓或 PostgreSQL 兼容后端')
        sys.exit(1)

    with redirect_stdout(sys.stderr):
        wrapper = connections['default']
        params = wrapper.get_connection_params()
        params.setdefault('connect_timeout', 5)
        connection = wrapper.get_new_connection(params)
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT version()')
                banner = cursor.fetchone()[0]
        finally:
            connection.close()
    print(banner)
except Exception as exc:
    print('Django 数据库查询失败（{}）'.format(type(exc).__name__))
    sys.exit(1)
PY
)

printf '\n== Docker 和 Compose ==\n'
docker_available=0
running=''
if command -v docker >/dev/null 2>&1; then
  docker --version
  if server_version=$(docker version --format '{{.Server.Version}}' 2>/dev/null) && [[ -n "$server_version" ]]; then
    printf 'Docker Engine: %s\n' "$server_version"
  else
    printf 'Docker Engine: 无法读取服务端版本，请检查 Docker 服务和当前账号权限\n'
  fi
  if running=$(docker ps --format '{{.Names}}' 2>/dev/null); then
    docker_available=1
  fi
else
  printf 'Docker: 未找到命令\n'
fi
if compose_version=$(docker compose version 2>/dev/null); then
  printf '%s\n' "$compose_version"
elif compose_version=$(docker-compose version --short 2>/dev/null); then
  printf 'Docker Compose（独立命令）: %s\n' "$compose_version"
else
  printf 'Docker Compose: 未找到可用命令\n'
fi

printf '\n== 宿主机 Python ==\n'
if host_versions=$(
  if [[ -n "${HOST_PYTHON:-}" ]]; then
    "$HOST_PYTHON" -B -c "$python_versions"
  else
    python3 -B -c "$python_versions" || python -B -c "$python_versions"
  fi
) 2>/dev/null; then
  printf '%s\n' "$host_versions"
else
  printf '未找到可用的 Python\n'
fi

container_python() {
  local container=$1 candidate
  local -a candidates=(python python3 /opt/venv/bin/python /app/.venv/bin/python)
  if [[ -n "${CONTAINER_PYTHON:-}" ]]; then
    candidates=("$CONTAINER_PYTHON")
  fi
  for candidate in "${candidates[@]}"; do
    if docker exec "$container" "$candidate" -B -c 'import sys; sys.exit(sys.version_info[0] != 3)' >/dev/null 2>&1; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

printf '\n== 应用容器 ==\n'
if (( docker_available )); then
  targeted=${#containers[@]}
  container_list=$running
  if (( targeted )); then
    container_list=$(printf '%s\n' "${containers[@]}")
  fi
  found_python=0
  while IFS= read -r container; do
    [[ -n "$container" ]] || continue
    if interpreter=$(container_python "$container") &&
        versions=$(docker exec "$container" "$interpreter" -B -c "$python_versions" 2>/dev/null); then
      printf '\n[%s]\n%s\n' "$container" "$versions"
      found_python=1
    elif (( targeted )); then
      printf '[%s] 容器未运行或无法读取 Python 环境\n' "$container"
    fi
  done <<< "$container_list"
  if (( ! found_python )); then
    printf '没有得到应用容器的 Python 版本\n'
  fi
else
  printf '无法读取 Docker 容器列表\n'
fi

printf '\n== 人大金仓数据库服务端 ==\n'
if [[ -z "$db_container" ]] && (( docker_available )); then
  for candidate in yibao-backend-1012 yibao-backend; do
    if [[ $'\n'"$running"$'\n' == *$'\n'"$candidate"$'\n'* ]]; then
      db_container=$candidate
      break
    fi
  done
fi

if [[ -z "$kingbase_container" && -n "$db_container" ]]; then
  if interpreter=$(container_python "$db_container"); then
    if banner=$(docker exec -w "${DJANGO_WORKDIR:-/app}" "$db_container" "$interpreter" -B \
        -c "$django_db_version" "${DJANGO_SETTINGS:-}" 2>/dev/null); then
      if [[ "$banner" == *Kingbase* ]]; then
        printf '来源：%s 的 Django 默认库\n%s\n' "$db_container" "$banner"
        exit 0
      fi
      printf '%s 的默认库未返回 Kingbase 版本标识\n' "$db_container"
    else
      printf '%s：%s\n' "$db_container" "${banner:-无法执行 Django 数据库版本查询}"
    fi
  else
    printf '%s：无法读取此容器的 Python 环境\n' "$db_container"
  fi
fi

ksql=()
if [[ -n "$kingbase_container" ]]; then
  ksql=(docker exec -e PGCONNECT_TIMEOUT=5 "$kingbase_container" "${KSQL_BIN:-ksql}")
elif command -v "${KSQL_BIN:-ksql}" >/dev/null 2>&1; then
  ksql=(env PGCONNECT_TIMEOUT=5 "${KSQL_BIN:-ksql}")
fi
if (( ${#ksql[@]} )) && banner=$("${ksql[@]}" -X -w -At -c 'SELECT version();' 2>/dev/null) &&
    [[ "$banner" == *Kingbase* ]]; then
  printf '来源：%s 的 ksql 连接\n%s\n' "${kingbase_container:-宿主机}" "$banner"
  exit 0
fi
printf '未能确认金仓服务端版本。可用 --db-container 指定 Django 容器，或用可连接金仓的 ksql 查询。\n'
exit 1
