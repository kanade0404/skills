#!/bin/sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
PYTHONPATH="$here:$here/../../plugins/productivity/scripts" exec python3 -B "$here/handoff_eval.py" "$@"
