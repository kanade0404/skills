from __future__ import annotations

import pytest

from script_runs import find_checkers

LINT = "/p/textlint/scripts/lint.py"
CHECK = "/p/yomiyasu/scripts/yomiyasu_check.py"
TEXTLINT = {"textlint"}
BOTH = {"textlint", "yomiyasu"}
NONE: set[str] = set()


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        # スキルに書いてある形
        (f"python3 {LINT} --pr title.md body.md", TEXTLINT),
        (f"python3 {CHECK} run --stdin <<'EOF'\n本文\nEOF", {"yomiyasu"}),
        ("cd /p/yomiyasu/scripts && python3 yomiyasu_lint.py a.md", {"yomiyasu"}),
        (f'/usr/bin/python3.12 -B -X dev -Wd "{LINT}" a.md 2>&1 | head -5', TEXTLINT),
        (f"python3 {LINT} a.md; python3 {CHECK} run", BOTH),
        (f"python3 \\\n  {LINT} \\\n  a.md", TEXTLINT),
        # 変数を通したパス
        (f'LINT={LINT}\npython3 "$LINT" a.md', TEXTLINT),
        ('export S=/p; T="${S}/textlint/scripts"; python3 "$T/lint.py" a.md', TEXTLINT),
        ('python3 "$CLAUDE_PLUGIN_ROOT/skills/textlint/scripts/lint.py" a.md', TEXTLINT),
        ('python3 "$(dirname "$X")/textlint/scripts/lint.py" a.md', TEXTLINT),
        (f'CMD="python3 {LINT}"; $CMD a.md', TEXTLINT),
        (f'ARGS="{LINT} --pr"; python3 $ARGS a.md b.md', TEXTLINT),
        (f'PY=/usr/bin/python3; "$PY" {LINT} a.md', TEXTLINT),
        # 置換と制御構文の中
        (f'out=$(python3 {LINT} a.md); echo "$out"', TEXTLINT),
        (f'echo "`python3 {LINT} a.md`"', TEXTLINT),
        (f"cat <<EOF\n$(python3 {LINT} a.md)\nEOF", TEXTLINT),
        (f"diff a <(python3 {LINT} a.md)", TEXTLINT),
        (f"for f in a.md b.md; do python3 {LINT} $f; done", TEXTLINT),
        ("for s in textlint/scripts/lint.py yomiyasu/scripts/yomiyasu_check.py; do python3 /p/$s a.md; done", BOTH),
        (f"if ! python3 {LINT} a.md; then echo x; else python3 {CHECK} run; fi", BOTH),
        (f"(cd x; python3 {LINT} a.md)", TEXTLINT),
        (f"check() {{ python3 {LINT} a.md; }}; check", TEXTLINT),
        (f"case $x in a) python3 {LINT} a.md ;; esac", TEXTLINT),
        # ほかのコマンドを通した実行
        (f"env -u X A=1 python3 {LINT} a.md", TEXTLINT),
        (f"A=1 timeout -k 5 60 python3 {LINT} a.md", TEXTLINT),
        (f"CMD='python3 {LINT}'; timeout 60 $CMD a.md", TEXTLINT),
        (f"uv run --with x python3 {LINT} a.md", TEXTLINT),
        (f"uv run --no-project {LINT} a.md", TEXTLINT),
        ("for s in lint yomiyasu_check; do python3 /p/$s.py a.md; done", BOTH),
        (f"ls *.md | xargs -n1 python3 {LINT}", TEXTLINT),
        (f"find . -name '*.md' -exec python3 {LINT} {{}} +", TEXTLINT),
        (f"bash -euo pipefail -c 'python3 {LINT} a.md'", TEXTLINT),
        (f"bash -c \"python3 '{LINT}' a.md\"", TEXTLINT),
        (f"eval 'python3 {LINT}' a.md", TEXTLINT),
        (f"bash <<'EOF'\npython3 {LINT} a.md\nEOF", TEXTLINT),
        # 引用しただけ、書いただけの形
        (f"cat > run.sh <<'EOF'\npython3 {LINT} a.md\npython3 {CHECK} run\nEOF", NONE),
        (f"echo 'python3 {LINT} a.md' > run.sh", NONE),
        (f"echo python3 {LINT} a.md", NONE),
        (f"grep -rn python3 {LINT}", NONE),
        (f"cat {LINT}; ls {CHECK}; chmod +x {LINT}", NONE),
        (f"git commit -m 'python3 {LINT} を使う'", NONE),
        (f"gh pr create --title a --body 'python3 {LINT} a.md を実行した'", NONE),
        (f"# python3 {LINT} a.md\nls", NONE),
        (f"X='python3 {LINT} a.md'", NONE),
        (f"find /p -name lint.py; python3 other.py {LINT}", NONE),
        (f"command -v python3; python3 --version; cat {LINT}", NONE),
        ("python3 /p/pylint.py a.md; python3 my-lint.py", NONE),
        ("python3 -c 'print(1)'; bash run.sh", NONE),
        ("find . -name '*.md' -exec cat {} +; env; xargs", NONE),
        ("echo 'closed'; echo 'not closed", NONE),
    ],
)
def test_determined(command: str, expected: set[str]) -> None:
    assert find_checkers(command) == (expected, NONE, NONE)


@pytest.mark.parametrize(
    "command",
    [
        f"python3 {LINT} 'not closed",
        f'python3 "${{LINT:-{LINT}}}" a.md',
        'python3 "$(find / -name lint.py | head -1)" a.md',
        f'python3 -c \'import subprocess; subprocess.run(["python3", "{LINT}"])\'',
        f"python3 - <<'EOF'\nimport runpy; runpy.run_path('{LINT}')\nEOF",
        f"python3 <<'EOF'\nimport runpy; runpy.run_path('{LINT}')\nEOF",
        f"python3 -m coverage run {LINT} a.md",
        f"cat > run.sh <<'EOF'\npython3 {LINT} a.md\nEOF\nbash run.sh",
        f"echo 'python3 {LINT} a.md' | bash",
        f"echo 'python3 {LINT} a.md' > run.sh; . ./run.sh",
        f"bash -c 'python3 {LINT} \"a.md'",
        f'"$PY" {LINT} a.md',
        f"uv run ruff check --fix {LINT}",
        f"uv run --with x {LINT} a.md",
        f"tmux new-session python3 {LINT} a.md",
    ],
)
def test_undetermined(command: str) -> None:
    """動かしたかを読み取れないときは、名前の出てくるスクリプトを「判定できない」に数える."""
    assert find_checkers(command) == (NONE, NONE, TEXTLINT)


def test_a_run_wins_over_an_unclear_mention() -> None:
    command = f"python3 {LINT} a.md && python3 -c 'print(\"{LINT} {CHECK}\")'"
    assert find_checkers(command) == (TEXTLINT, NONE, {"yomiyasu"})


def test_unclear_before_send_is_kept() -> None:
    command = f"echo 'python3 {LINT} a.md' | bash; gh pr edit 3 -F a.md; python3 {LINT} a.md"
    assert find_checkers(command) == (NONE, TEXTLINT, TEXTLINT)


@pytest.mark.parametrize(
    "first",
    [
        "gh pr edit 3 -t 題名",
        "gh -R o/r pr edit 3 --add-label bug --body=本文",
        "gh pr edit 3 $ARGS",
        "gh pr create --fill",
        "gh api -X PATCH repos/$REPO/pulls/3 -F body=@a.md",
        "gh api repos/o/r/pulls --input a.json",
    ],
)
def test_check_after_sending_text_is_late(first: str) -> None:
    assert find_checkers(f"{first}; python3 {LINT} a.md") == (NONE, TEXTLINT, NONE)


@pytest.mark.parametrize(
    "first",
    [
        "gh pr edit 3 --add-label bug",
        'gh pr edit "$N" --add-label "$L" --base master',
        "gh pr view 3 --json body",
        "gh api -X PATCH repos/o/r/pulls/3 -f state=closed",
        "gh api repos/o/r/pulls/3/comments -f body=返信",
    ],
)
def test_gh_without_pr_text_is_not_a_send(first: str) -> None:
    command = f"{first}; python3 {LINT} a.md; gh pr edit 3 -F a.md"
    assert find_checkers(command) == (TEXTLINT, NONE, NONE)
