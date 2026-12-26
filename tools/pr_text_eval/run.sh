#!/bin/sh
# pr-text スキルと PreToolUse フックの効果を測る。引数は --help を参照。
set -eu
here=$(cd "$(dirname "$0")" && pwd)
PYTHONPATH="$here:$here/../../plugins/ja-writing/skills/textlint/scripts" exec python3 -B "$here/pr_text_eval.py" "$@"
