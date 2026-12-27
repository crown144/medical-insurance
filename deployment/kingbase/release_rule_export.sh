#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

usage() {
    cat <<'EOF'
用法：bash deploy-yibao.sh [all|backend|frontend] [--check|--rollback]
审核反馈包可用 --check 核验所选组件，知识库包可用 --check 核验前端。
同机更新：bash deploy-yibao.sh
后端主机：bash deploy-yibao.sh backend
前端主机：bash deploy-yibao.sh frontend
同机回滚：bash deploy-yibao.sh --rollback
分机回滚：先在前端主机用 frontend --rollback，再在后端主机用 backend --rollback。
沿用原容器、绑定挂载和数据库配置。容器名可通过 BACKEND_CONTAINER、
CELERY_CONTAINER 和 FRONTEND_CONTAINER 覆盖；后端健康地址可设 YIBAO_HEALTH_URL。
EOF
}

scope=all
feature='@@FEATURE@@'
check_only=false
rollback=false
if [[ "${1:-}" == '-h' || "${1:-}" == '--help' ]]; then
    usage
    exit 0
fi
case "${1:-}" in
    all|backend|frontend) scope="$1"; shift ;;
esac
if [[ "${1:-}" == --check && ( "$feature" == audit-feedback || ( "$feature" == knowledge && "$scope" != backend ) ) ]]; then
    check_only=true
    shift
elif [[ "${1:-}" == '--rollback' ]]; then
    rollback=true
    shift
fi
if (( $# )); then
    usage >&2
    exit 2
fi

for command in docker python3 sha256sum tar; do
    command -v "$command" >/dev/null || { printf '缺少命令：%s\n' "$command" >&2; exit 1; }
done

archive='@@ARCHIVE@@'
release_dir='@@DIRECTORY@@'
printf '%s  %s\n' '@@SHA256@@' "$archive" | sha256sum -c -
if [[ ! -e "$release_dir" ]]; then
    tar -xzf "$archive"
fi
cd -- "$release_dir"
sha256sum -c SHA256SUMS

prepare_component() {
    local folder="yibao-$1-@@FEATURE@@-@@DATE@@"
    if [[ ! -e "$folder" ]]; then
        tar -xzf "$folder.tar.gz" || return
    fi
    (cd -- "$folder" && sha256sum -c --quiet SHA256SUMS)
}

check_frontend() {
    local checker='yibao-frontend-@@FEATURE@@-@@DATE@@/deployment/kingbase/check_frontend_version.py'
    prepare_component frontend || return
    YIBAO_PORTAL_URL="${YIBAO_PORTAL_URL:-http://10.130.76.47:8080/yibao/}" python3 -B "$checker"
}

apply_component() {
    local component="$1"
    shift
    local folder="yibao-${component}-@@FEATURE@@-@@DATE@@"
    prepare_component "$component" || return
    bash "$folder/deploy.sh" "$@"
}

if $check_only; then
    if [[ "$feature" == audit-feedback && "$scope" != frontend ]]; then
        apply_component backend --check
    fi
    if [[ "$scope" != backend ]]; then
        check_frontend
    fi
    exit 0
fi

rollback_component() {
    local component="$1"
    local state="yibao-${component}-@@FEATURE@@-@@DATE@@/DEPLOY_STATE.json"
    if [[ ! -e "$state" ]]; then
        printf '%s 无部署记录，跳过。\n' "$component"
        return
    fi
    local status
    status=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["status"])' "$state")
    case "$status" in
        deployed) apply_component "$component" --rollback ;;
        rolled_back|aborted_before_copy) printf '%s 已恢复或未切换，跳过。\n' "$component" ;;
        *) printf '%s 部署状态为 %s，请保留部署记录并核对备份。\n' "$component" "$status" >&2; return 1 ;;
    esac
}

if [[ "$scope" != all ]]; then
    if $rollback; then
        rollback_component "$scope"
    else
        apply_component "$scope"
    fi
elif $rollback; then
    rollback_component frontend
    rollback_component backend
else
    apply_component backend
    if apply_component frontend; then
        printf '\n前后端部署完成。\n'
    else
        printf '\n前端切换失败，正在回滚本次后端更新。\n' >&2
        if ! apply_component backend --rollback; then
            printf '后端自动回滚失败，请根据部署记录检查原容器和备份目录。\n' >&2
        fi
        exit 1
    fi
fi

# This check runs after the component transaction. An unreachable portal
# must not undo a working local deployment or its knowledge initialization.
if ! $rollback && [[ "$scope" != backend && ( "$feature" == knowledge || "$feature" == audit-feedback ) ]]; then
    if check_frontend; then
        printf '%s\n' '医保前端核验通过，请按 Ctrl+F5 刷新。'
    else
        printf '%s\n' '本机部署已完成，医保前端版本未确认。请核对上方提示，无需重复部署。' >&2
    fi
fi
