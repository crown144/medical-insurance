#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "$0")/release_common.sh"
# Stop if missing; do not attempt to download an image or install dependencies.
docker image inspect "$KB_IMAGE" >/dev/null
docker run --rm --network none --entrypoint python "$KB_IMAGE" -c '
import platform, sys, django, ksycopg2
assert sys.version_info[:2] == (3, 11), "Expected Python 3.11"
assert django.VERSION[:3] == (4, 2, 23), "Expected Django 4.2.23"
assert ksycopg2.__version__.split()[0] == "2.9.1", "Expected ksycopg2 2.9.1"
print("IMAGE_READY", platform.machine(), "Python", platform.python_version(),
      "Django", django.get_version(), "ksycopg2", ksycopg2.__version__)
'
