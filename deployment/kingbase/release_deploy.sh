#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
root_override=${YIBAO_BACKEND_ROOT:-}
source "$(dirname -- "$0")/release_common.sh"
cd -- "$release_root"
stage='初始化'
stopped=0
backup=''
backup_ready=0
on_error() {
    result=$?
    trap - ERR
    set +e
    printf '\n部署失败，阶段：%s\n' "$stage" >&2
    if [[ "$stopped" == 1 ]]; then
        bash "$release_tools/release_dc.sh" stop backend celery
        printf '两个业务服务已停下；保留现场，不自动切回 MySQL。\n' >&2
    fi
    if [[ "$backup_ready" == 1 ]]; then
        printf '代码备份：%s\n' "$backup" >&2
    elif [[ -n "$backup" ]]; then
        printf '备份尚未完成，请勿直接用于恢复：%s\n' "$backup" >&2
    fi
    exit "$result"
}
trap on_error ERR
trap 'unset KB_PASSWORD' EXIT
for command in docker python3 sha256sum cp curl; do command -v "$command" >/dev/null; done

stage='校验部署包'
sha256sum --quiet -c SHA256SUMS
stage='识别原部署目录、Compose 项目和启动命令'
context=$(python3 "$release_tools/deployment_context.py")
IFS=$'\t' read -r detected_root detected_project detected_files <<< "$context"
if [[ -n "$root_override" && "$(cd -- "$root_override" && pwd -P)" != "$detected_root" ]]; then
    printf '指定目录与当前 /app 挂载不一致。\n' >&2
    exit 2
fi
export YIBAO_BACKEND_ROOT="$detected_root"
export YIBAO_COMPOSE_PROJECT="$detected_project"
export YIBAO_ORIGINAL_COMPOSE_FILES="$detected_files"
app_dir="$YIBAO_BACKEND_ROOT/medical_audit_project"
test -f "$YIBAO_BACKEND_ROOT/.env"
test -f "$app_dir/deploy_settings.py"

export KB_NAME=${KB_NAME:?Set the accepted target database}
export KB_HOST=${KB_HOST:?Set the target database host}
export KB_PORT=${KB_PORT:-55432}
export KB_USER=${KB_USER:-system}
printf '镜像：%s\n原部署目录：%s\nCompose 项目：%s\n金仓目标：%s:%s/%s\n' \
    "$KB_IMAGE" "$YIBAO_BACKEND_ROOT" "$YIBAO_COMPOSE_PROJECT" "$KB_HOST" "$KB_PORT" "$KB_NAME"
stage='检查现有镜像及依赖'
bash "$release_tools/release_image_check.sh"
if [[ -z ${KB_PASSWORD:-} ]]; then
    read -r -s -p '请输入已验证的金仓密码（输入不显示）: ' KB_PASSWORD
    printf '\n'
fi
export KB_PASSWORD
test -n "$KB_PASSWORD"

stage='检查 Compose 配置'
bash "$release_tools/release_dc.sh" config --quiet
stage='检查并补齐指定 portal 表'
bash "$release_tools/release_check.sh" --prepare-portal --apply
stage='补齐规则软删除字段（保留历史规则与审核结果）'
bash "$release_tools/release_check.sh" --prepare-rules --apply
stage='检查新版 ORM 及临时表回滚写入'
bash "$release_tools/release_check.sh" --write-test

release_id=$(python3 -c 'import json; print(json.load(open("DEPLOY_VERSION.json"))["release"])')
backup="${YIBAO_BACKEND_ROOT%/*}/code-before-${release_id}-$(date +%Y%m%d-%H%M%S)-$$"
test ! -e "$backup"
stage='停止旧后端和 Celery'
stopped=1
bash "$release_tools/release_dc.sh" stop backend celery
stage='备份旧代码和安装新版代码'
cp -a "$app_dir" "$backup"
backup_ready=1
cp -a "$release_root/medical-insurance-system-backend/medical_audit_project/." "$app_dir/"
printf '代码备份：%s\n' "$backup"

stage='在实际容器网络中检查 backend'
bash "$release_tools/release_dc.sh" run --rm --no-deps -T backend \
    python /opt/yibao-kingbase/smoke_kingbase.py --write-test
stage='在实际容器网络中检查 Celery 配置'
bash "$release_tools/release_dc.sh" run --rm --no-deps -T celery \
    python /opt/yibao-kingbase/smoke_kingbase.py
stage='重新创建 backend 和 Celery'
bash "$release_tools/release_dc.sh" up -d --no-build --no-deps --force-recreate backend celery
stage='等待后端接口响应'
health_url=${YIBAO_HEALTH_URL:-http://127.0.0.1:8018/api/menu/all}
ready=0
for ((attempt=1; attempt<=30; attempt++)); do
    if curl -fsS --max-time 3 "$health_url" >/dev/null; then ready=1; break; fi
    sleep 2
done
test "$ready" == 1
stage='核对两个服务的运行状态'
docker inspect "${BACKEND_CONTAINER:-yibao-backend-1012}" "${CELERY_CONTAINER:-yibao-celery-1012}" | python3 -c '
import json, os, sys
rows = json.load(sys.stdin)
assert len(rows) == 2, "Expected two services"
for row in rows:
    assert row["State"]["Running"], "Service exited: " + row["Name"]
    assert row["Config"]["Image"] == "yibao:kingbase-test", "Wrong application image"
    env = dict(item.split("=", 1) for item in row["Config"].get("Env", []) if "=" in item)
    assert env.get("DJANGO_SETTINGS_MODULE") == "kingbase_settings", "Wrong Django settings"
    assert env.get("KB_NAME") == os.environ["KB_NAME"], "Wrong target database"
'
bash "$release_tools/release_dc.sh" ps
printf '\nDEPLOYMENT_COMPLETED\n后端接口：%s\n代码备份：%s\n' "$health_url" "$backup"
