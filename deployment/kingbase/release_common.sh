#!/usr/bin/env bash
# Sourced only by the release commands below.
release_tools=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
release_root=$(cd -- "$release_tools/../.." && pwd)
export YIBAO_BACKEND_ROOT=${YIBAO_BACKEND_ROOT:-/root/workspace/hainan/yibao/backend/backend-1012/medical-insurance-system-backend}
export KB_IMAGE=yibao:kingbase-test
export YIBAO_KINGBASE_TOOLS_DIR="$release_tools"
