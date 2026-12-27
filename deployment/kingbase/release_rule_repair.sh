#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
usage() { echo '用法 bash deploy-yibao.sh [all|backend|frontend] [--check|--rollback]'; }
scope=all
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  all|backend|frontend) scope="$1"; shift ;;
esac
case "${1:-}" in ''|--check|--rollback) ;; *) usage >&2; exit 2 ;; esac
if (( $# > 1 )); then usage >&2; exit 2; fi
for command in python3 docker tar sha256sum; do
    command -v "$command" >/dev/null || { echo "缺少命令 $command" >&2; exit 1; }
done
archive='repair.tar.gz'
printf '%s  %s\n' '@@ARCHIVE@@' "$archive" | sha256sum -c -
if [[ ! -e repair ]]; then tar -xzf "$archive"; fi
cd -- repair
printf '%s  SHA256SUMS\n' '@@MANIFEST@@' | sha256sum -c -
sha256sum -c --quiet SHA256SUMS
backend() { bash backend.sh "$@"; }
frontend() {
    python3 -B deployment/kingbase/repair_portal.py "$@"
}
if [[ "$scope" == backend ]]; then backend "$@"; exit; fi
if [[ "$scope" == frontend ]]; then frontend "$@"; exit; fi
case "${1:-}" in
  --check) backend --check; frontend --check ;;
  --rollback) frontend --rollback; backend --rollback ;;
  *)
    frontend --preflight
    backend
    if ! frontend; then
        echo '前端切换失败，正在恢复本次更新前的后端。' >&2
        backend --rollback
        exit 1
    fi
    echo '前后端部署完成。请强制刷新页面，在“病例问题”中选择“下载全部报错 Excel”。'
    ;;
esac
