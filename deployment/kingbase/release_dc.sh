#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "$0")/release_common.sh"
override="$release_tools/compose-kingbase.yml"
if [[ ${1:-} == --original ]]; then
    override="$release_root/deployment/backend/compose-no-migrate.yml"
    shift
else
    docker image inspect "$KB_IMAGE" >/dev/null
fi
cd -- "$YIBAO_BACKEND_ROOT"
compose_args=(-p "${YIBAO_COMPOSE_PROJECT:-yibao-backend-1012}")
IFS=',' read -r -a original_files <<< "${YIBAO_ORIGINAL_COMPOSE_FILES:-$YIBAO_BACKEND_ROOT/docker-compose.yml}"
for file in "${original_files[@]}"; do
    test -f "$file"
    compose_args+=(-f "$file")
done
compose_args+=(-f "$override")
if command -v docker-compose >/dev/null 2>&1; then
    exec docker-compose "${compose_args[@]}" "$@"
fi
exec docker compose "${compose_args[@]}" "$@"
