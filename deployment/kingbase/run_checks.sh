#!/usr/bin/env bash
set -euo pipefail
adapter_dir=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ -z ${KB_PASSWORD:-} ]]; then
    read -r -s -p 'Kingbase password: ' KB_PASSWORD
    printf '\n'
fi
export KB_PASSWORD
export KB_NAME=${KB_NAME:?Set the accepted target database}
exec bash "$adapter_dir/release_check.sh" "$@"
