#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "$0")/release_common.sh"
test -f "$YIBAO_BACKEND_ROOT/.env"
test -f "$YIBAO_BACKEND_ROOT/medical_audit_project/deploy_settings.py"
: "${KB_PASSWORD:?Input and export KB_PASSWORD before checking}"
: "${KB_NAME:?Set the accepted target database}"
check_script=smoke_kingbase.py
if [[ ${1:-} == --prepare-portal ]]; then
    check_script=prepare_portal_tables.py
    shift
elif [[ ${1:-} == --prepare-rules ]]; then
    check_script=prepare_rule_schema.py
    shift
fi
# Stage this release's code with the original deployment settings at /app.
# A private temporary directory avoids adding secrets to the release or trying
# to create a nested file mount inside a read-only source directory.
docker image inspect "$KB_IMAGE" >/dev/null
umask 077
check_app=$(mktemp -d)
trap 'rm -rf -- "$check_app"' EXIT
cp -a "$release_root/medical-insurance-system-backend/medical_audit_project/." "$check_app/"
cp -p "$YIBAO_BACKEND_ROOT/medical_audit_project/deploy_settings.py" "$check_app/deploy_settings.py"
for config in local_settings.py .env; do
    if [[ -f "$YIBAO_BACKEND_ROOT/medical_audit_project/$config" ]]; then
        cp -p "$YIBAO_BACKEND_ROOT/medical_audit_project/$config" "$check_app/$config"
    fi
done
docker run --rm --network host \
    --env-file "$YIBAO_BACKEND_ROOT/.env" \
    -e KB_PASSWORD -e "KB_NAME=$KB_NAME" -e "KB_HOST=${KB_HOST:-127.0.0.1}" \
    -e "KB_PORT=${KB_PORT:-55432}" -e "KB_USER=${KB_USER:-system}" \
    -e KB_BASE_SETTINGS=deploy_settings -e DJANGO_SETTINGS_MODULE=kingbase_settings \
    -e PYTHONPATH=/app:/opt/yibao-kingbase -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$check_app:/app:ro" -v "$release_tools:/opt/yibao-kingbase:ro" \
    --entrypoint python "$KB_IMAGE" "/opt/yibao-kingbase/$check_script" "$@"
