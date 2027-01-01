#!/bin/sh
set -eu
directory=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
exec "${QMH_PYTHON:-python3}" -I -S "$directory/install.py" "$@"
