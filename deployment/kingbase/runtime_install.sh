#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
release='@@VERSION@@'
archive="$release.tar.xz"
action=${1:---deploy}
scope=${2:-all}
usage() { echo 'bash deploy-yibao.sh [--deploy|--check|--rollback] [all|backend|frontend]'; }
if (( $# > 2 )); then usage >&2; exit 2; fi
case "$action" in
  -h|--help) usage; exit 0 ;;
  --deploy|--check|--rollback) ;;
  *) usage >&2; exit 2 ;;
esac
case "$scope" in all|backend|frontend) ;; *) usage >&2; exit 2 ;; esac
for tool in docker python3 sha256sum; do
  command -v "$tool" >/dev/null || { echo "缺少命令 $tool" >&2; exit 1; }
done
printf '%s  %s\n' '@@ARCHIVE@@' "$archive" | sha256sum -c -
lock="$PWD/.$release.lock"
mkdir "$lock" || { echo '该目录已有部署进程，请核实。' >&2; exit 1; }
trap 'rmdir -- "$lock" || true' EXIT
if [[ -L "$release" || ( -e "$release" && ! -d "$release" ) ]]; then
  echo "解压路径异常，未覆盖已有文件。" >&2; exit 1
fi
if [[ ! -d "$release" ]]; then
  python3 -m tarfile -e "$archive" "$lock"
  mv -- "$lock/$release" "$release"
fi
cd -- "$release"
printf '%s  SHA256SUMS\n' '@@MANIFEST@@' | sha256sum -c -
sha256sum -c SHA256SUMS >/dev/null
tools=deployment/kingbase
if [[ "$action" == --rollback ]]; then
  python3 -B "$tools/update_existing.py" --rollback
  exit
fi
if [[ "$action" == --deploy && ! -e DEPLOY_STATE.json ]]; then
  python3 -B "$tools/update_existing.py" --component "$scope"
  exit
fi
if [[ "$scope" != frontend ]]; then
  python3 -B "$tools/update_existing.py" --component backend --check
fi
if [[ "$scope" != backend ]]; then
  python3 -B "$tools/repair_portal.py" --check
fi
