from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from pr_submission import BODY, TITLE, Submission, find_submissions, from_command
from protocol import PreToolUseInput

if TYPE_CHECKING:
    from pathlib import Path

UNREADABLE_BODY = Submission(title="t", unreadable=(BODY,))


@pytest.fixture
def cwd(tmp_path: Path) -> Path:
    _ = (tmp_path / "b.md").write_text("本文です。\n", encoding="utf-8")
    _ = (tmp_path / "t.md").write_text("題名\n", encoding="utf-8")
    _ = (tmp_path / "in.json").write_text('{"title": "題名", "state": "open"}', encoding="utf-8")
    _ = (tmp_path / "bad.md").write_bytes("本文".encode("cp932"))
    (tmp_path / "sub").mkdir()
    _ = (tmp_path / "sub" / "c.md").write_text("下の本文\n", encoding="utf-8")
    _ = (tmp_path / "sub" / "b.md").write_text("別の本文\n", encoding="utf-8")
    return tmp_path


def one(command: str, cwd: Path) -> Submission:
    (submission,) = from_command(command, cwd, str(cwd))
    return submission


class TestIgnored:
    @pytest.mark.parametrize(
        "command",
        [
            "ls -la",
            "gh auth status",
            "gh pr view 3 --json title,body",
            "gh pr list && gh pr checkout 3",
            "gh pr edit 3 --add-label bug",
            "gh pr edit $N --add-label bug",
            'gh pr edit 3 --add-label "$LABEL"',
            "gh pr",
            "gh",
            "gh issue create --title t --body pr",
            "echo 'gh pr create --title t'",
            "echo gh pr create --title t",
            "git commit -m 'gh pr create の説明'",
            "gh api repos/o/r/pulls/3",
            "gh api repos/o/r/pulls/3 --jq .body",
            "gh api -X GET repos/o/r/pulls -f title=t",
            "gh api -X DELETE repos/o/r/pulls/3 -f title=t",
            "gh api -X PATCH repos/o/r/pulls/3 -f state=closed",
            "gh api -X PATCH repos/o/r/issues/3 -f body=x # /pulls",
            "gh api -X POST repos/o/r/pulls/3/comments -f body=x",
            "gh api # /pulls",
            "gh pr view 'unclosed",
        ],
    )
    def test_nothing(self, command: str, cwd: Path) -> None:
        assert from_command(command, cwd, "/") == []


class TestPr:
    @pytest.mark.parametrize(
        "command",
        [
            "gh pr create --title t --body b",
            "gh pr new --title=t --body=b",
            "gh pr edit 3 -t t -b b",
            "gh pr edit -tt -bb 3",
            "gh pr create -t=t -db=b",
            "gh -R o/r pr create -t x -t t -lbug -b b",
            "gh pr --repo o/r edit $N --add-label -b --title t -b b",
            "/opt/homebrew/bin/gh pr create -t t -b b -- x",
            "GH_TOKEN=x timeout 30 env A=1 gh pr create -t t -b b",
            "sudo -u me gh pr create -t t -b b",
            "timeout -k 5 30 gh pr create -t t -b b",
            "nohup -- /usr/bin/gh pr create -t t -b b",
            "git push && if true; then gh pr create -t t -b b; fi",
            "URL=$(gh pr create -t t -b b)",
            'echo "`gh pr create -t t -b b`"',
            "(cd /nowhere && gh pr create -t t -b b)",
        ],
    )
    def test_arguments(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == Submission("t", "b")

    @pytest.mark.parametrize(
        "command",
        [
            "gh pr edit 3 --body-file b.md",
            "gh pr edit 3 -F ./b.md",
            "gh pr edit 3 -F ~/b.md",
            "gh pr edit 3 -F - < b.md",
            "gh pr edit 3 -F - <<'EOF'\n本文です。\nEOF",
            "gh pr edit 3 -F - <<< 本文です。",
            "git add . && git commit -m x && git push 2>&1 | tail -3; gh pr edit 3 -F b.md > out.txt",
            "cat b.md > /dev/null; mkdir -p x; gh pr view 3; gh pr edit 3 -F b.md",
            "python3 -B /p/textlint/scripts/lint.py b.md && gh pr edit 3 -F b.md",
            "cd sub && cd .. && gh pr edit 3 -F b.md",
            "gh pr edit 3 -F - < b.md 2< t.md",
            "gh pr edit 3 -F - 0< b.md 3<<< x",
            "gh pr edit 3 -F - < b.md 2>&1 3<&-",
            "cat t.md 2>&1 >&2 2>&-; gh pr edit 3 -F b.md",
            "false && cd sub && cd ..; gh pr edit 3 -F ~/b.md",
            "if true; then cd .; fi; gh pr edit 3 -F b.md",
        ],
    )
    def test_body_file(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == Submission(body="本文です。\n")

    @pytest.mark.parametrize(
        "value",
        [
            "$(cat b.md)",
            "`cat b.md`",
            "$(cat -- b.md)",
            "$(< b.md)",
            "$(cat < b.md)",
            "$(cat - < b.md)",
            "$(cat <<'EOF'\n本文です。\nEOF\n)",
        ],
    )
    def test_substitution(self, value: str, cwd: Path) -> None:
        assert one(f'gh pr edit 3 --body "{value}"', cwd) == Submission(body="本文です。")

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub && gh pr edit 3 -F c.md",
            "cd sub; gh pr edit 3 -F c.md",
            "cd sub &&\n  gh pr edit 3 -F c.md",
            "git push && cd sub &&\n  gh pr edit 3 -F c.md",
            "git push && cd sub && git status | tail -3 && gh pr edit 3 -F c.md",
            "cd sub && git push 2>&1 | tail -3; gh pr edit 3 -F c.md",
            "git push && cd sub && (gh pr edit 3 -F c.md)",
            "git push && cd sub && URL=$(pwd; gh pr edit 3 -F c.md)",
            "git push && cd sub && echo $(pwd; pwd) && gh pr edit 3 -F c.md",
            "if cd sub; then gh pr edit 3 -F c.md; fi",
            "if true; then cd sub; gh pr edit 3 -F c.md; fi",
        ],
    )
    def test_cd_applies_to_later_commands(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == Submission(body="下の本文\n")

    @pytest.mark.parametrize(
        "command",
        [
            "gh pr edit 3 -F missing.md",
            "gh pr edit 3 -F sub",
            "gh pr edit 3 -F bad.md",
            "gh pr edit 3 -F $FILE",
            "gh pr edit 3 -F -",
            "gh pr edit 3 -F - < $FILE",
            "cat b.md | gh pr edit 3 -F -",
            'gh pr edit 3 -b "$BODY"',
            'gh pr edit 3 -b "$(make body)"',
            'gh pr edit 3 -b "$(cat -n b.md)"',
            'gh pr edit 3 -b "$(cat $FILE)"',
            'gh pr edit 3 -b "$(cat b.md; cat t.md)"',
            'gh pr edit 3 -b "$(cat b.md > t.md)"',
            "cat t.md > b.md && gh pr edit 3 -F b.md",
            "cat <<'EOF' > ./sub/../b.md\n新しい\nEOF\ngh pr edit 3 -F b.md",
            "echo x > $OUT; gh pr edit 3 -F b.md",
            "sed -i s/a/b/ b.md; gh pr edit 3 -F b.md",
            "$TOOL; gh pr edit 3 -F b.md",
            "git checkout x; gh pr edit 3 -F b.md",
            "git log $ARGS; gh pr edit 3 -F b.md",
            "git log --output=b.md; gh pr edit 3 -F b.md",
            "git; gh pr edit 3 -F b.md",
            "python3 build.py; gh pr edit 3 -F b.md",
            "python3; gh pr edit 3 -F b.md",
            "python3 /p/textlint/scripts/lint.py --fix b.md; gh pr edit 3 -F b.md",
            "gh pr checkout 3; gh pr edit 3 -F b.md",
            "gh run download; gh pr edit 3 -F b.md",
            "while true; do gh pr edit 3 -F b.md; echo x > b.md; done",
            "for n in 1 2; do gh pr edit $n -F b.md; done",
            "cd missing; gh pr edit 3 -F b.md",
            f"cd {'x' * 300}; gh pr edit 3 -F b.md",
            f"echo x > {'x' * 300}; echo x > b.md; gh pr edit 3 -F b.md",
            "env -C sub gh pr edit 3 -F b.md",
            "if true; then cd sub; else cd ~; fi; gh pr edit 3 -F b.md",
            "sudo -n make; gh pr edit 3 -F b.md",
            "cd; gh pr edit 3 -F b.md",
            "cd missing; echo x > y; gh pr edit 3 -F b.md",
            "(cd sub); gh pr edit 3 -F b.md",
            "(cd sub); echo $(gh pr edit 3 -F b.md)",
            "false && cd sub; gh pr edit 3 -F b.md",
            "false && cd sub\ngh pr edit 3 -F b.md",
            "false &&\ncd sub; gh pr edit 3 -F b.md",
            "false && cd sub || gh pr edit 3 -F b.md",
            "false && cd sub || (gh pr edit 3 -F b.md)",
            "false && cd sub; echo $(gh pr edit 3 -F b.md)",
            "true || cd sub && gh pr edit 3 -F b.md",
            "cd sub | cat; gh pr edit 3 -F b.md",
            "true | cd sub; gh pr edit 3 -F b.md",
            "cd sub && true & gh pr edit 3 -F b.md",
            "if false; then cd sub; fi; gh pr edit 3 -F b.md",
            "if false; then cd sub; if true; then true; fi; fi; gh pr edit 3 -F b.md",
            "if false; then echo x; cd sub; else gh pr edit 3 -F b.md; fi",
            "cat t.md >& b.md; gh pr edit 3 -F b.md",
            "cat t.md >&$OUT; gh pr edit 3 -F b.md",
            "exec 3< t.md; gh pr edit 3 -F - < b.md 0<&3",
            "gh pr edit 3 -F - < b.md <&$FD",
            "gh pr edit 3 -F - < b.md <> t.md",
            "gh pr edit 3 -F - 3< b.md",
            "gh pr edit 3 -F /dev/stdin < b.md",
        ],
    )
    def test_unreadable(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == Submission(unreadable=(BODY,))

    @pytest.mark.parametrize("name", ["あ" * 400, "a\0b"])
    def test_impossible_file_name(self, name: str, cwd: Path) -> None:
        assert one(f"gh pr edit 3 -F '{name}'", cwd) == Submission(unreadable=(BODY,))

    def test_cd_follows_links_like_the_shell(self, cwd: Path) -> None:
        (cwd / "sub" / "deep").mkdir()
        (cwd / "link").symlink_to(cwd / "sub" / "deep")
        assert one("cd link && cd .. && gh pr edit 3 -F b.md", cwd) == Submission(body="本文です。\n")

    @pytest.mark.parametrize("command", ["gh pr create -f", "gh pr create --fill-first", 'gh pr create "${ARGS[@]}"'])
    def test_hidden(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == Submission(unreadable=(TITLE, BODY))

    @pytest.mark.parametrize(
        "command", ['gh pr edit 3 "$ARGS"', 'gh pr edit "${ARGS[@]}"', 'gh pr edit $N "$ARGS" --add-label bug']
    )
    def test_hidden_edit(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == Submission(unreadable=(TITLE, BODY))

    def test_named_pipe(self, cwd: Path) -> None:
        os.mkfifo(cwd / "pipe")
        assert one("gh pr edit 3 -F pipe", cwd) == Submission(unreadable=(BODY,))

    def test_fill_with_title(self, cwd: Path) -> None:
        assert one("gh pr create --fill -t t", cwd) == UNREADABLE_BODY

    def test_syntax_error(self, cwd: Path) -> None:
        assert one("gh pr create -t 'unclosed", cwd) == Submission(unreadable=(TITLE, BODY))

    def test_missing_value(self, cwd: Path) -> None:
        assert one("gh pr edit 3 --title", cwd) == Submission(title="")

    def test_two_submissions(self, cwd: Path) -> None:
        assert from_command("gh pr edit 1 -t a; gh pr edit 2 -t b", cwd, "/") == [Submission("a"), Submission("b")]


class TestApi:
    @pytest.mark.parametrize(
        "command",
        [
            'gh api -X PATCH repos/o/r/pulls/3 -f title="$(cat t.md)" -F body=@b.md',
            'gh api --method=patch /repos/o/r/pulls/3 -f title=題名 --field "body=@b.md"',
            "gh api https://api.github.com/repos/o/r/pulls -f head=x -f title=題名 -F body=@- < b.md",
            'gh api -X "$METHOD" "repos/$REPO/pulls/$N" -f title=題名 -F body=@b.md',
            "gh api -XPOST 'repos/{owner}/{repo}/pulls' --raw-field title=題名 -F body=@b.md -F draft=true",
        ],
    )
    def test_fields(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == Submission("題名", "本文です。\n")

    def test_raw_field_is_not_a_file(self, cwd: Path) -> None:
        assert one("gh api repos/o/r/pulls -f title=t -f body=@b.md", cwd) == Submission("t", "@b.md")

    @pytest.mark.parametrize(
        "command",
        [
            "gh api repos/o/r/pulls -f title=t -F body=@missing.md",
            "gh api repos/o/r/pulls -f title=t -f body=$BODY",
            "gh api repos/o/r/pulls -f title=t -F 'body={branch} の変更'",
            'gh api repos/o/r/pulls -f title=t -f "$FIELD"',
        ],
    )
    def test_unreadable(self, command: str, cwd: Path) -> None:
        assert one(command, cwd) == UNREADABLE_BODY

    def test_input(self, cwd: Path) -> None:
        assert one("gh api -X PATCH repos/o/r/pulls/3 --input in.json", cwd) == Submission("題名")

    def test_unreadable_input(self, cwd: Path) -> None:
        command = "jq -n '{}' | gh api -X PATCH repos/o/r/pulls/3 --input -"
        assert one(command, cwd) == Submission(unreadable=(TITLE, BODY))


def tool_use(tool_name: str | None, *, is_mcp: bool = False, **fields: str) -> PreToolUseInput:
    return PreToolUseInput(
        session_id=None,
        cwd=None,
        tool_name=tool_name,
        command=fields.get("command"),
        title=fields.get("title"),
        body=fields.get("body"),
        is_mcp=is_mcp,
    )


class TestFindSubmissions:
    @pytest.mark.parametrize("name", ["Bash", "Shell", "run_command"])
    def test_shell_tools(self, name: str, cwd: Path) -> None:
        entry = PreToolUseInput(
            session_id=None,
            cwd=None,
            tool_name=name,
            command="gh pr edit 1 -F b.md",
            title=None,
            body=None,
            workspace_dir=str(cwd),
        )
        assert find_submissions(entry, "/") == [Submission(body="本文です。\n")]
        assert find_submissions(tool_use(name), "/") == []

    @pytest.mark.parametrize("relative", [True, False])
    def test_shell_working_dir_overrides_cwd(self, cwd: Path, *, relative: bool) -> None:
        sub = cwd / "sub"
        _ = (sub / "b.md").write_text("サブの本文。\n", encoding="utf-8")
        entry = PreToolUseInput(
            session_id=None,
            cwd=str(cwd),
            tool_name="Shell",
            command="gh pr create -t title -F b.md",
            title=None,
            body=None,
            working_dir="sub" if relative else str(sub),
        )
        assert find_submissions(entry, "/") == [Submission(title="title", body="サブの本文。\n")]

    @pytest.mark.parametrize(
        "name",
        [
            "mcp__github__create_pull_request",
            "mcp__plugin_x_my-server__update_pull_request",
            "MCP:create_pull_request",
            "MCP:update_pull_request",
            "mcp_github_create_pull_request",
            "mcp_my_server_update_pull_request",
        ],
    )
    def test_mcp(self, name: str) -> None:
        assert find_submissions(tool_use(name, title="a", body="b"), "/") == [Submission("a", "b")]
        assert find_submissions(tool_use(name), "/") == []

    @pytest.mark.parametrize("name", ["create_pull_request", "update_pull_request", "mcp_github_create_pull_request"])
    def test_wrapped_mcp(self, name: str) -> None:
        assert find_submissions(tool_use(name, is_mcp=True, title="a", body="b"), "/") == [Submission("a", "b")]
        assert find_submissions(tool_use(name, is_mcp=True), "/") == []

    @pytest.mark.parametrize("name", [None, "get_pull_request", "create_pull_request_review", "run_command"])
    def test_wrapped_mcp_ignores_non_pr_tools(self, name: str | None) -> None:
        assert find_submissions(tool_use(name, is_mcp=True, command="gh pr create -t a -b b", title="a"), "/") == []

    @pytest.mark.parametrize(
        "name",
        [
            None,
            "Write",
            "mcp__github__get_pull_request",
            "mcp_github_get_pull_request",
            "mcp_github_create_pull_request_review",
            "mcp_create_pull_request",
            "mcp__create_pull_request",
            "mcp__github_create_pull_request",
            "MCP:get_pull_request",
            "MCP:create_pull_request_review",
            "create_pull_request",
        ],
    )
    def test_other_tools(self, name: str | None) -> None:
        assert find_submissions(tool_use(name, title="a"), "/") == []
