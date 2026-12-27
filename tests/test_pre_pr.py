from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import TYPE_CHECKING

import pytest

import pre_pr
from pr_submission import BODY, TITLE, Submission, from_command
from protocol import as_object, integer, objects, parse_object, string
from support import CLEAN, MIXED_LIST, PLAIN, POLITE, is_running, set_stdin, write_executable
from textlint_runner import SKILL_ROOT, Message

if TYPE_CHECKING:
    from pathlib import Path

# step の引数で呼ばれたら、標準出力を引き継いだ子を起動し、子と一緒に止まる bun
STUCK_BUN = """
import os, subprocess, sys, time
if "{step}" in sys.argv:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    with open("{pids}", "a") as stream:
        stream.write(f"{{os.getpid()}} {{child.pid}} ")
    time.sleep(30)
print("1.3.0")
"""
BAD = "設定を変更することができる。"
LINK_AFTER = "リンクの後にスペースを入れません。"


@pytest.fixture
def env(tmp_path: Path, real_env: dict[str, str]) -> dict[str, str]:
    return {**real_env, "HOME": str(tmp_path), "XDG_CACHE_HOME": str(tmp_path / "cache")}


def bash(command: str, session_id: str | None = "s") -> str:
    fields = {"tool_name": "Bash", "tool_input": {"command": command}}
    return json.dumps(fields if session_id is None else {**fields, "session_id": session_id})


def decide(stdin: str, env: dict[str, str]) -> tuple[str | None, str]:
    """フックの出力を、permissionDecision と、理由か文脈の組にする."""
    output = as_object((parse_object(pre_pr.run(stdin, env)) or {}).get("hookSpecificOutput")) or {}
    text = string(output, "permissionDecisionReason") or string(output, "additionalContext") or ""
    return string(output, "permissionDecision"), text


class TestIsExempt:
    def message(self, rule: str, text: str, line: int = 1, column: int = 1) -> Message:
        return Message(rule, text, line, column, 2)

    def test_title_period(self) -> None:
        message = self.message("ja-technical-writing/ja-no-mixed-period", "m")
        assert pre_pr.is_exempt(TITLE, "題名", message)
        assert not pre_pr.is_exempt(BODY, "題名", message)

    @pytest.mark.parametrize(
        ("text", "exempt"),
        [
            ("https://example.com/a を見る。", True),
            ("🎉 (https://example.com/a を見る。", True),
            ("[a](https://example.com/a) を見る。", False),
            ("[https://example.com/a](https://example.com/a) を見る。", False),
            ("<https://example.com/a> を見る。", False),
        ],
    )
    def test_space_after_link(self, text: str, *, exempt: bool) -> None:
        column = len(text[: text.index(" を") + 1].encode("utf-16-le")) // 2 + 1
        message = self.message("ja-spacing/ja-space-around-link", LINK_AFTER, column=column)
        assert pre_pr.is_exempt(BODY, text, message) is exempt

    @pytest.mark.parametrize(
        ("text", "exempt"),
        [
            ("詳細は https://example.com/a を見る。", True),
            ("🎉は http://example.com/a", True),
            ("詳細は [a](https://example.com/a) を見る。", False),
            ("詳細は <https://example.com/a> を見る。", False),
            ("https://example.com/a は [a](https://example.com/a)", False),
        ],
    )
    def test_space_before_link(self, text: str, *, exempt: bool) -> None:
        column = len(text[: text.index("は ") + 1].encode("utf-16-le")) // 2 + 1
        message = self.message("ja-spacing/ja-space-around-link", "リンクの前にスペースを入れません。", column=column)
        assert pre_pr.is_exempt(BODY, text, message) is exempt

    @pytest.mark.parametrize(
        ("text", "exempt"),
        [
            ("関連: #57", True),
            ("関連 issue\uff1ao/r#57、#58", True),
            ("Closes #12", True),
            ("Refs: https://github.com/o/r/issues/3, #4", True),
            ("#57", True),
            ("関連は #57", False),
            ("関連: #57 の続き", False),
            ("直した。関連: #57", False),
            ("関連: 前の PR", False),
            ("Closest #12", False),
        ],
    )
    def test_issue_line_period(self, text: str, *, exempt: bool) -> None:
        message = self.message("ja-technical-writing/ja-no-mixed-period", "m", line=2)
        assert pre_pr.is_exempt(BODY, f"直す\n{text}", message) is exempt
        assert not pre_pr.is_exempt(BODY, text, self.message("r", "m"))

    @pytest.mark.parametrize(("line", "exempt"), [(1, False), (2, True), (3, True), (4, True), (5, False)])
    def test_bot_section(self, line: int, *, exempt: bool) -> None:
        text = (
            "a\n<!-- This is an auto-generated comment: release notes -->\nb\n"
            "<!-- end of auto-generated comment: release notes -->\nc"
        )
        message = self.message("r", "m", line)
        assert pre_pr.is_exempt(BODY, text, message) is exempt
        assert not pre_pr.is_exempt(TITLE, text, message)

    def test_bot_section_shares_a_line(self) -> None:
        text = "🎉 <!-- This is an auto-generated comment: x -->b<!-- end of auto-generated comment: x -->c"
        exempt = [
            pre_pr.is_exempt(BODY, text, self.message("r", "m", column=column)) for column in range(1, len(text) + 2)
        ]
        assert exempt == [False] * 3 + [True] * (len(text) - 3) + [False]


class TestRun:
    @pytest.mark.parametrize(
        ("stdin", "extra"),
        [
            ("not json", {}),
            (bash("git status"), {}),
            (bash("gh pr create -t 'Fix bug' -b 'English only.'"), {}),
            (bash(f"gh pr create -t x -b '{BAD}'"), {"TEXTLINT_PR_MODE": "off"}),
        ],
    )
    def test_skips_without_textlint(self, stdin: str, extra: dict[str, str]) -> None:
        # PATH がないので、textlint を起動しようとすれば検査できなかったことが出力に出る。
        assert not pre_pr.run(stdin, {"HOME": "/", **extra})

    def test_clean(self, env: dict[str, str]) -> None:
        assert not pre_pr.run(bash(f"gh pr create -t '設定を直す' -b '{CLEAN}'"), env)

    def test_list_style(self, env: dict[str, str]) -> None:
        for body in (POLITE, PLAIN):
            assert not pre_pr.run(bash(f"gh pr create -t x -b '{body}'"), env)
        decision, reason = decide(bash(f"gh pr create -t x -b '{MIXED_LIST}'"), env)
        assert decision == "deny"
        assert "[ja-technical-writing/no-mix-dearu-desumasu] 箇条書き: " in reason

    def test_denies_then_passes_the_same_text(self, tmp_path: Path, env: dict[str, str]) -> None:
        decision, reason = decide(bash(f"gh pr create -t '{BAD}' -b '{BAD}'"), env)
        assert decision == "deny"
        assert "題名:1:6 [ja-technical-writing/ja-no-redundant-expression]" in reason
        assert "本文:1:6 [ja-technical-writing/ja-no-redundant-expression]" in reason
        assert str(SKILL_ROOT.parent / "pr-text" / "SKILL.md") in reason
        assert "同じ文面をそのまま再送すれば通ります" in reason
        # 渡し方だけを変えた再送も、同じ文面として通す。
        _ = (tmp_path / "b.md").write_text(f"{BAD}\r\n", encoding="utf-8")
        assert not pre_pr.run(bash(f"gh pr create -t '{BAD}' -F {tmp_path}/b.md"), env)
        assert decide(bash(f"gh pr create -t '{BAD}' -b 'また{BAD}'"), env)[0] == "deny"
        assert decide(bash(f"gh pr create -t '{BAD}' -b '{BAD}'", "other"), env)[0] == "deny"

    def test_mcp(self, env: dict[str, str]) -> None:
        stdin = json.dumps({
            "session_id": "s",
            "tool_name": "mcp__github__update_pull_request",
            "tool_input": {"title": "English", "body": BAD, "pullNumber": 1},
        })
        assert decide(stdin, env)[0] == "deny"
        assert not pre_pr.run(stdin, env)

    def test_other_line_breaks(self, env: dict[str, str]) -> None:
        payload = {"tool_name": "mcp__github__update_pull_request", "tool_input": {"body": f"a\r\u2028{BAD}"}}
        decision, reason = decide(json.dumps({**payload, "session_id": "s"}), env)
        assert decision == "deny"
        assert "本文:3:6 " in reason

    def test_word_is_denied_every_time(self, tmp_path: Path, env: dict[str, str]) -> None:
        _ = (tmp_path / ".textlintrc.json").write_text('{"rules": {}, "filters": {"allowlist": {"allow": ["写し"]}}}')
        stdin = bash("gh pr create -t '定義の写し' -b '定義の写しを置く。'")
        for environment in (env, env, {**env, "CLAUDE_PROJECT_DIR": str(tmp_path)}):
            decision, reason = decide(stdin, environment)
            assert decision == "deny"
            assert "題名:1:4 [prh] 写し => 同梱・取り込み・コピー" in reason
            assert "本文:1:4 [prh] 写し => 同梱・取り込み・コピー" in reason
            assert "同じ文面を再送しても通りません" in reason
            assert "そのまま再送すれば通ります" not in reason
        assert decide(bash("gh pr create -t x -b '定義の写しを置く。'", None), env)[0] == "deny"
        assert not pre_pr.run(bash("gh pr create -t '定義の同梱' -b '定義の同梱を置く。'"), env)

    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ("通知の配線を足す。", "本文:1:4 [prh] 配線 => 設定・組み込み・接続"),
            ("CI が緑になる。", "本文:1:5 [prh] 緑 => 成功・失敗"),
        ],
    )
    def test_added_words_are_denied_on_resend(self, body: str, message: str, env: dict[str, str]) -> None:
        for _attempt in range(2):
            decision, reason = decide(bash(f"gh pr create -t x -b '{body}'"), env)
            assert decision == "deny"
            assert message in reason
            assert "そのまま再送すれば通ります" not in reason
        allowed = body.replace("配線", "設定").replace("緑", "成功")
        assert not pre_pr.run(bash(f"gh pr create -t x -b '{allowed}'"), env)

    def test_word_without_kana(self, env: dict[str, str]) -> None:
        """片方にかながあれば、漢字だけのもう片方も辞書で検査する。どちらにもなければ、日本語とみなさない."""
        decision, reason = decide(bash(f"gh pr create -t '通知配線' -b '{CLEAN}'"), env)
        assert decision == "deny"
        assert "指摘が 1 件あります" in reason
        assert "題名:1:3 [prh] 配線" in reason
        assert not pre_pr.run(bash("gh pr create -t '通知配線' -b 'English'"), env)

    def test_word_is_denied_when_the_record_fails(self, tmp_path: Path, env: dict[str, str]) -> None:
        _ = (tmp_path / "file").write_text("", encoding="utf-8")
        broken = {**env, "XDG_CACHE_HOME": str(tmp_path / "file")}
        decision, reason = decide(bash(f"gh pr create -t x -b '{BAD}定義の写しを置く。'"), broken)
        assert decision == "deny"
        assert "ほかの指摘が 1 件" in reason
        assert "そのまま再送すれば通ります" not in reason

    def test_word_and_other_messages(self, env: dict[str, str]) -> None:
        stdin = bash(f"gh pr create -t x -b '{BAD}定義の写しを置く。'")
        decision, reason = decide(stdin, env)
        assert decision == "deny"
        assert "指摘が 2 件あります" in reason
        assert "使わない言葉を直したあとも残れば、もう一度止めます" in reason
        decision, reason = decide(stdin, env)
        assert decision == "deny"
        assert "指摘が 1 件あります" in reason
        assert "ja-no-redundant-expression" not in reason
        # 言葉を直した文面は初めて送る文面なので、ほかの指摘で一度止め、再送で通す。
        fixed = bash(f"gh pr create -t x -b '{BAD}定義の同梱を置く。'")
        assert decide(fixed, env)[0] == "deny"
        assert not pre_pr.run(fixed, env)

    def test_word_modes(self, env: dict[str, str]) -> None:
        stdin = bash("gh pr create -t x -b '定義の写しを置く。'")
        decision, context = decide(stdin, {**env, "TEXTLINT_PR_MODE": "warn"})
        assert decision is None
        assert "本文:1:4 [prh]" in context
        assert not pre_pr.run(stdin, {**env, "TEXTLINT_PR_MODE": "off"})

    def test_broken_project_config(self, tmp_path: Path, env: dict[str, str]) -> None:
        _ = (tmp_path / ".textlintrc.json").write_text("{", encoding="utf-8")
        broken = {**env, "CLAUDE_PROJECT_DIR": str(tmp_path)}
        decision, reason = decide(bash("gh pr create -t x -b '定義の写しを置く。'"), broken)
        assert decision == "deny"
        assert "ほかの検査は、エラーで動きませんでした" in reason
        decision, context = decide(bash(f"gh pr create -t x -b '{BAD}'"), broken)
        assert decision is None
        assert "textlint は未実施" in context

    def test_numbers_submissions(self, env: dict[str, str]) -> None:
        _decision, reason = decide(bash(f"gh pr edit 1 -t '直す'; gh pr edit 2 -t '{BAD}'"), env)
        assert "2 件目の題名:1:6" in reason
        assert "\n1 件目" not in reason

    def test_warn(self, env: dict[str, str]) -> None:
        stdin = bash(f"gh pr create -t x -b '{BAD}'")
        for _attempt in range(2):
            decision, context = decide(stdin, {**env, "CLAUDE_PLUGIN_OPTION_PR_MODE": "warn"})
            assert decision is None
            assert "本文:1:6" in context

    def test_textlint_does_not_run(self, tmp_path: Path) -> None:
        decision, context = decide(bash(f"gh pr create -t x -b '{BAD}'"), {"PATH": str(tmp_path), "HOME": "/"})
        assert decision is None
        assert "textlint は未実施" in context
        assert "bun が見つかりません" in context

    @pytest.mark.parametrize("step", ["--version", "install", "--no-env-file"])
    def test_time_limit(self, step: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Bun が応答しなければ、孫のプロセスまで止め、検査できなかったことを伝える."""
        pids = tmp_path / "pids"
        _ = write_executable(tmp_path / "bin", "bun", STUCK_BUN.format(step=step, pids=str(pids)))
        cache = tmp_path / "cache"
        env = {"PATH": str(tmp_path / "bin"), "HOME": "/", "XDG_CACHE_HOME": str(cache)}
        if step == "--no-env-file":
            env["TEXTLINT_SKILL_DEPS_DIR"] = str(SKILL_ROOT)
        monkeypatch.setattr(pre_pr, "TIME_LIMIT_S", 1.5)
        started = time.monotonic()
        decision, context = decide(bash(f"gh pr create -t x -b '{BAD}'"), env)
        assert time.monotonic() - started < 10
        assert decision is None
        assert "textlint は未実施" in context
        assert context.count("制限時間") == 1
        started_pids = pids.read_text(encoding="utf-8").split()
        assert len(started_pids) == 2
        assert not any(is_running(int(pid)) for pid in started_pids)
        assert not list(cache.glob("**/*.tmp-*"))

    def test_does_not_block_without_session(self, env: dict[str, str]) -> None:
        assert decide(bash(f"gh pr create -t x -b '{BAD}'", None), env)[0] is None

    def test_does_not_block_when_the_record_fails(self, tmp_path: Path, env: dict[str, str]) -> None:
        _ = (tmp_path / "file").write_text("", encoding="utf-8")
        decision, context = decide(
            bash(f"gh pr create -t x -b '{BAD}'"), {**env, "XDG_CACHE_HOME": str(tmp_path / "file")}
        )
        assert decision is None
        assert "本文:1:6" in context


class TestUnreadable:
    @pytest.mark.parametrize(
        ("command", "sides"),
        [
            ("make body; gh pr create -t '直す' -F /tmp/b.md", "本文"),
            ('gh pr create -t "$(cat $T/t.md)" -F $T/b.md', "題名と本文"),
            ("gh pr create -t 'Raise the limit' -F $T/b.md", "本文"),
            ("gh pr create --fill", "題名と本文"),
        ],
    )
    def test_unreadable_is_denied_once(self, command: str, sides: str, env: dict[str, str]) -> None:
        decision, reason = decide(bash(command), env)
        assert decision == "deny"
        assert reason.startswith(f"PR の{sides}は、{pre_pr.UNREADABLE}{pre_pr.UNREADABLE_DENIED}")
        assert "絶対パスを直接書いて" in reason
        assert "この形ではどうしても送れないときだけ" in reason
        decision, context = decide(bash(command), env)
        assert decision is None
        assert context.startswith(f"PR の{sides}は、{pre_pr.UNREADABLE}textlint で検査できませんでした。")
        assert decide(bash(f"{command} "), env)[0] == "deny"
        assert decide(bash(command, "other"), env)[0] == "deny"

    def test_literal_resend_is_checked(self, tmp_path: Path, env: dict[str, str]) -> None:
        assert decide(bash("gh pr create -t '直す' -F $T/b.md"), env)[0] == "deny"
        _ = (tmp_path / "b.md").write_text(BAD, encoding="utf-8")
        decision, reason = decide(bash(f"gh pr create -t '直す' -F {tmp_path}/b.md"), env)
        assert decision == "deny"
        assert "本文:1:6" in reason
        assert pre_pr.UNREADABLE not in reason

    def test_unreadable_does_not_block(self, tmp_path: Path, env: dict[str, str]) -> None:
        """再送を見分けられないときと、warn のモードでは、止めずに伝える."""
        _ = (tmp_path / "file").write_text("", encoding="utf-8")
        command = "gh pr create -t 'Raise the limit' -F $T/b.md"
        warn = {**env, "TEXTLINT_PR_MODE": "warn"}
        for stdin, environment in (
            (bash(command, None), env),
            (bash(command), {**env, "XDG_CACHE_HOME": str(tmp_path / "file")}),
            (bash(command), warn),
            (bash(command), warn),
        ):
            decision, context = decide(stdin, environment)
            assert decision is None
            assert pre_pr.UNREADABLE in context
        assert not pre_pr.run(bash(command), {**env, "TEXTLINT_PR_MODE": "off"})

    def test_unreadable_without_textlint(self, tmp_path: Path) -> None:
        """Textlint が動かないなら、読める形で送り直させても検査できないので止めない."""
        no_bun = {"PATH": str(tmp_path), "HOME": str(tmp_path)}
        decision, context = decide(bash("gh pr create -t '直す' -F $T/b.md"), no_bun)
        assert decision is None
        assert "bun が見つかりません" in context
        assert pre_pr.UNREADABLE in context

    def test_unreadable_body_with_word_in_title(self, env: dict[str, str]) -> None:
        stdin = bash("gh pr create -t '定義の写し' -F $T/b.md")
        for _attempt in range(3):
            decision, reason = decide(stdin, env)
            assert decision == "deny"
            assert "題名:1:4 [prh]" in reason
            assert pre_pr.UNREADABLE in reason

    def test_unreadable_body_with_bad_title(self, env: dict[str, str]) -> None:
        stdin = bash(f'gh pr create -t "{BAD}" -b "$BODY"')
        decision, reason = decide(stdin, env)
        assert decision == "deny"
        assert "PR の本文は、送られる中身を" in reason
        assert "そのまま再送すれば通ります" not in reason
        decision, context = decide(stdin, env)
        assert decision is None
        assert "PR の本文は、送られる中身を" in context


def test_skill_sends_in_readable_forms(tmp_path: Path) -> None:
    """pr-text スキルに載せた送り方は、どれもフックが題名と本文を読める."""
    _ = (tmp_path / "body.md").write_text("本文\n", encoding="utf-8")
    text = pre_pr.SKILL.read_text(encoding="utf-8")
    filled = {
        "<tmp>": str(tmp_path),
        "<題名>": "設定を '\\''直す'\\''",
        "<番号>": "3",
        "<owner>": "o",
        "<repo>": "r",
        "<ブランチ>": "b",
    }
    for name, value in filled.items():
        text = text.replace(name, value)
    commands = [match.group() for match in re.finditer(r"^gh (?:pr|api -X) .*$", text, re.MULTILINE)]
    assert len(commands) == 4
    for command in commands:
        assert from_command(command, tmp_path, "/") == [Submission("設定を '直す'", "本文\n")]


def test_digest_keeps_sides_apart() -> None:
    assert pre_pr.digest([Submission("a")]) != pre_pr.digest([Submission(None, "a")])


def test_time_limit_is_shorter_than_the_hook_timeout() -> None:
    hooks = parse_object((SKILL_ROOT.parent.parent / "hooks" / "hooks.json").read_text(encoding="utf-8")) or {}
    (group,) = objects((as_object(hooks["hooks"]) or {})["PreToolUse"])
    (hook,) = objects(group["hooks"])
    assert (integer(hook, "timeout") or 0) - 15 >= pre_pr.TIME_LIMIT_S


@pytest.mark.parametrize(
    ("name", "matches"),
    [
        ("Bash", True),
        ("mcp__github__create_pull_request", True),
        ("mcp__plugin_a_b__update_pull_request", True),
        ("BashOutput", False),
        ("mcp__github__create_pull_request_review", False),
    ],
)
def test_matcher(name: str, *, matches: bool) -> None:
    hooks = parse_object((SKILL_ROOT.parent.parent / "hooks" / "hooks.json").read_text(encoding="utf-8")) or {}
    (group,) = objects((as_object(hooks["hooks"]) or {})["PreToolUse"])
    assert (re.search(string(group, "matcher") or "", name) is not None) is matches


def test_main(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    set_stdin(monkeypatch, "not json")
    monkeypatch.setattr(sys, "argv", ["pre_pr.py"])
    assert pre_pr.main() == 0
    assert not capsys.readouterr().out


class TestMultiHost:
    def test_codex_deny_and_project_dir(self, tmp_path: Path, env: dict[str, str]) -> None:
        _ = (tmp_path / ".textlintrc.json").write_text("{", encoding="utf-8")
        stdin = json.dumps({
            "session_id": "s",
            "cwd": str(tmp_path),
            "tool_name": "Bash",
            "tool_input": {"command": f"gh pr create -t x -b '{BAD}'"},
        })
        output = as_object((parse_object(pre_pr.run(stdin, env, host="codex")) or {}).get("hookSpecificOutput")) or {}
        assert string(output, "hookEventName") == "PreToolUse"
        assert "textlint は未実施" in (string(output, "additionalContext") or "")

        clean_stdin = json.dumps({
            "session_id": "s2",
            "tool_name": "Bash",
            "tool_input": {"command": f"gh pr create -t x -b '{BAD}'"},
        })
        deny = as_object((parse_object(pre_pr.run(clean_stdin, env, host="codex")) or {}).get("hookSpecificOutput"))
        assert deny is not None
        assert string(deny, "permissionDecision") == "deny"

    def test_cursor_deny_and_non_blocking_empty(self, tmp_path: Path, env: dict[str, str]) -> None:
        stdin = json.dumps({
            "conversation_id": "c1",
            "workspace_roots": [str(tmp_path)],
            "tool_name": "Shell",
            "tool_input": {"command": f"gh pr create -t x -b '{BAD}'"},
        })
        denied = parse_object(pre_pr.run(stdin, env, host="cursor"))
        assert denied is not None
        assert string(denied, "permission") == "deny"
        assert "本文:1:6" in (string(denied, "agent_message") or "")
        assert not pre_pr.run(stdin, env, host="cursor")

        mcp_stdin = json.dumps({
            "conversation_id": "c-mcp",
            "workspace_roots": [str(tmp_path)],
            "tool_name": "MCP:create_pull_request",
            "tool_input": {"title": "English", "body": BAD},
        })
        mcp_denied = parse_object(pre_pr.run(mcp_stdin, env, host="cursor"))
        assert mcp_denied is not None
        assert string(mcp_denied, "permission") == "deny"
        assert "本文:1:6" in (string(mcp_denied, "agent_message") or "")
        assert not pre_pr.run(mcp_stdin, env, host="cursor")

        # warn モードおよび非ブロッキング経路では Cursor preToolUse の agent_message が届かないため空を返す。
        warn_stdin = json.dumps({
            "conversation_id": "c-warn",
            "workspace_roots": [str(tmp_path)],
            "tool_name": "Shell",
            "tool_input": {"command": f"gh pr create -t x -b '{BAD}'"},
        })
        assert not pre_pr.run(warn_stdin, {**env, "TEXTLINT_PR_MODE": "warn"}, host="cursor")
        no_session = json.dumps({"tool_name": "Shell", "tool_input": {"command": f"gh pr create -t x -b '{BAD}'"}})
        assert not pre_pr.run(no_session, env, host="cursor")

    def test_cursor_uses_cursor_project_dir(self, tmp_path: Path, env: dict[str, str]) -> None:
        _ = (tmp_path / ".textlintrc.json").write_text("{", encoding="utf-8")
        word_stdin = json.dumps({
            "conversation_id": "c2",
            "tool_name": "Shell",
            "tool_input": {"command": "gh pr create -t x -b '定義の写しを置く。'"},
        })
        denied = parse_object(pre_pr.run(word_stdin, {**env, "CURSOR_PROJECT_DIR": str(tmp_path)}, host="cursor"))
        assert denied is not None
        assert string(denied, "permission") == "deny"
        assert "ほかの検査は、エラーで動きませんでした" in (string(denied, "agent_message") or "")

        fail_open_stdin = json.dumps({
            "conversation_id": "c3",
            "tool_name": "Shell",
            "tool_input": {"command": f"gh pr create -t x -b '{BAD}'"},
        })
        assert not pre_pr.run(fail_open_stdin, {**env, "CURSOR_PROJECT_DIR": str(tmp_path)}, host="cursor")

    def test_cursor_shell_working_directory(self, tmp_path: Path, env: dict[str, str]) -> None:
        sub = tmp_path / "sub"
        sub.mkdir()
        _ = (tmp_path / "b.md").write_text("問題のない本文です。\n", encoding="utf-8")
        _ = (sub / "b.md").write_text(f"{BAD}\n", encoding="utf-8")
        stdin = json.dumps({
            "conversation_id": "c-wd",
            "cwd": str(tmp_path),
            "workspace_roots": [str(tmp_path)],
            "tool_name": "Shell",
            "tool_input": {"command": "gh pr create -t x -F b.md", "working_directory": str(sub)},
        })
        denied = parse_object(pre_pr.run(stdin, env, host="cursor"))
        assert denied is not None
        assert string(denied, "permission") == "deny"
        assert "本文:1:6" in (string(denied, "agent_message") or "")

    def test_antigravity_deny_and_non_blocking_empty(self, tmp_path: Path, env: dict[str, str]) -> None:
        stdin = json.dumps({
            "conversationId": "ag1",
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": f"gh pr create -t x -b '{BAD}'"},
            },
        })
        denied = parse_object(pre_pr.run(stdin, env, host="antigravity"))
        assert denied is not None
        assert string(denied, "decision") == "deny"
        assert "本文:1:6" in (string(denied, "reason") or "")
        assert not pre_pr.run(stdin, env, host="antigravity")
        # warn モードは Antigravity PreToolUse に additionalContext がないため何も出さない。
        assert not pre_pr.run(stdin, {**env, "TEXTLINT_PR_MODE": "warn"}, host="antigravity")
        # block モードでも非ブロッキングの通知(セッションなし)は空を返す。
        no_session = json.dumps({
            "toolCall": {"name": "run_command", "args": {"CommandLine": f"gh pr create -t x -b '{BAD}'"}}
        })
        assert not pre_pr.run(no_session, env, host="antigravity")

    def test_antigravity_mcp_tools(self, tmp_path: Path, env: dict[str, str]) -> None:
        wrapped_obj = json.dumps({
            "conversationId": "ag-mcp-1",
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "github",
                    "ToolName": "create_pull_request",
                    "Arguments": {"title": "English", "body": BAD},
                },
            },
        })
        denied_obj = parse_object(pre_pr.run(wrapped_obj, env, host="antigravity"))
        assert denied_obj is not None
        assert string(denied_obj, "decision") == "deny"
        assert "本文:1:6" in (string(denied_obj, "reason") or "")
        assert not pre_pr.run(wrapped_obj, env, host="antigravity")

        wrapped_str = json.dumps({
            "conversationId": "ag-mcp-2",
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "github",
                    "ToolName": "update_pull_request",
                    "Arguments": json.dumps({"title": "English", "body": BAD}),
                },
            },
        })
        denied_str = parse_object(pre_pr.run(wrapped_str, env, host="antigravity"))
        assert denied_str is not None
        assert string(denied_str, "decision") == "deny"

        eager = json.dumps({
            "conversationId": "ag-mcp-3",
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "name": "mcp_github_create_pull_request",
                "args": {"title": "English", "body": BAD},
            },
        })
        denied_eager = parse_object(pre_pr.run(eager, env, host="antigravity"))
        assert denied_eager is not None
        assert string(denied_eager, "decision") == "deny"

        unrelated = json.dumps({
            "conversationId": "ag-mcp-4",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": "github", "ToolName": "list_issues", "Arguments": {"body": BAD}},
            },
        })
        assert not pre_pr.run(unrelated, env, host="antigravity")

    def test_main_respects_host_flag(
        self, env: dict[str, str], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stdin = json.dumps({
            "conversationId": "ag-main",
            "toolCall": {"name": "run_command", "args": {"CommandLine": f"gh pr create -t x -b '{BAD}'"}},
        })
        set_stdin(monkeypatch, stdin)
        monkeypatch.setattr(sys, "argv", ["pre_pr.py", "--host", "antigravity"])
        monkeypatch.setattr(os, "environ", env)
        assert pre_pr.main() == 0
        parsed = parse_object(capsys.readouterr().out)
        assert parsed is not None
        assert string(parsed, "decision") == "deny"

    def test_host_hook_manifests(self) -> None:
        plugin_root = SKILL_ROOT.parent.parent

        codex = parse_object((plugin_root / "hooks" / "codex" / "hooks.json").read_text(encoding="utf-8")) or {}
        (codex_group,) = objects((as_object(codex["hooks"]) or {})["PreToolUse"])
        (codex_hook,) = objects(codex_group["hooks"])
        assert (
            string(codex_hook, "command")
            == 'python3 -B "${PLUGIN_ROOT}/skills/textlint/scripts/pre_pr.py" --host codex'
        )
        assert (integer(codex_hook, "timeout") or 0) - 15 >= pre_pr.TIME_LIMIT_S
        assert re.search(string(codex_group, "matcher") or "", "Bash") is not None
        assert re.search(string(codex_group, "matcher") or "", "mcp__github__create_pull_request") is not None

        cursor = parse_object((plugin_root / "hooks" / "cursor" / "hooks.json").read_text(encoding="utf-8")) or {}
        (cursor_hook,) = objects((as_object(cursor["hooks"]) or {})["preToolUse"])
        cursor_matcher = string(cursor_hook, "matcher") or ""
        assert string(cursor_hook, "command") == "python3 -B ./skills/textlint/scripts/pre_pr.py --host cursor"
        assert (integer(cursor_hook, "timeout") or 0) - 15 >= pre_pr.TIME_LIMIT_S
        for name in ("Shell", "MCP:create_pull_request", "MCP:update_pull_request", "mcp__github__update_pull_request"):
            assert re.search(cursor_matcher, name) is not None
        for name in ("ShellOutput", "MCP:create_pull_request_review", "MCP:get_pull_request", "create_pull_request"):
            assert re.search(cursor_matcher, name) is None

        antigravity = parse_object((plugin_root / "hooks.json").read_text(encoding="utf-8")) or {}
        (ag_group,) = objects((as_object(antigravity["ja-writing-textlint"]) or {})["PreToolUse"])
        (ag_hook,) = objects(ag_group["hooks"])
        ag_matcher = string(ag_group, "matcher") or ""
        assert string(ag_hook, "command") == "python3 -B ./skills/textlint/scripts/pre_pr.py --host antigravity"
        assert (integer(ag_hook, "timeout") or 0) - 15 >= pre_pr.TIME_LIMIT_S
        for name in (
            "run_command",
            "call_mcp_tool",
            "mcp_github_create_pull_request",
            "mcp_my_server_update_pull_request",
            "mcp__github__create_pull_request",
        ):
            assert re.search(ag_matcher, name) is not None
        for name in (
            "command_status",
            "call_mcp_tool_extra",
            "mcp_github_get_pull_request",
            "mcp_github_create_pull_request_review",
            "mcp_create_pull_request",
            "create_pull_request",
        ):
            assert re.search(ag_matcher, name) is None
