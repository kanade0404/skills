from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import stop
from protocol import StopInput, as_object, objects, parse_object, string
from support import AI_LIKE, CLEAN, set_stdin

if TYPE_CHECKING:
    from protocol import Host

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "ja-writing"


def entry(kind: str, content: object) -> str:
    return json.dumps({"type": kind, "message": {"content": content}})


TRANSCRIPT = [
    entry("user", "最初の発言"),
    entry("assistant", [{"type": "text", "text": "古い答え"}]),
    entry("user", [{"type": "text", "text": "次の発言"}]),
    entry("assistant", [{"type": "text", "text": "前半"}, {"type": "tool_use", "name": "Bash"}]),
    entry("user", [{"type": "tool_result", "content": "ok"}]),
    "",
    "not json",
    json.dumps({"type": "assistant", "message": "broken"}),
    entry("assistant", [{"type": "text", "text": "後半"}, {"type": "text", "text": ""}]),
]

ANTIGRAVITY_TRANSCRIPT = [
    json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "最初の発言"}),
    json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "content": "古い答え"}),
    json.dumps({"step_index": 2, "type": "USER_INPUT", "content": "次の発言"}),
    json.dumps({"step_index": 3, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file"}]}),
    json.dumps({"step_index": 4, "type": "GENERIC", "content": "ツールの出力"}),
    json.dumps({"step_index": 5, "type": "SYSTEM_MESSAGE", "content": "システム通知"}),
    json.dumps({"step_index": 6, "type": "PLANNER_RESPONSE", "content": "前半"}),
    json.dumps({"step_index": 7, "type": "PLANNER_RESPONSE", "content": "後半"}),
]


class TestLastTurnText:
    def test_takes_text_after_last_prompt(self) -> None:
        assert stop.last_turn_text(TRANSCRIPT) == "前半\n\n後半"

    def test_antigravity_transcript(self) -> None:
        assert stop.last_turn_text(ANTIGRAVITY_TRANSCRIPT) == "前半\n\n後半"

    def test_without_prompt(self) -> None:
        assert stop.last_turn_text([entry("assistant", "だけ")]) == "だけ"


class TestAnswerText:
    def test_last_assistant_message(self) -> None:
        assert stop.answer_text(StopInput("答え", None, stop_hook_active=False)) == "答え"

    def test_transcript(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        _ = path.write_text("\n".join(TRANSCRIPT), encoding="utf-8")
        assert stop.answer_text(StopInput(None, str(path), stop_hook_active=False)) == "前半\n\n後半"

    def test_missing_transcript(self, tmp_path: Path) -> None:
        assert not stop.answer_text(StopInput(None, str(tmp_path / "none.jsonl"), stop_hook_active=False))

    def test_nothing(self) -> None:
        assert not stop.answer_text(StopInput(None, None, stop_hook_active=False))


class TestBuildOutput:
    def test_notify_short(self) -> None:
        output = stop.build_output(["a", "b"], "notify")
        assert output == {"systemMessage": "textlint: 答えに 2 件の指摘\na\nb"}

    def test_notify_long(self) -> None:
        output = stop.build_output([str(index) for index in range(7)], "notify")
        assert output == {"systemMessage": "textlint: 答えに 7 件の指摘\n0\n1\n2\n3\n4\nほか 2 件"}

    @pytest.mark.parametrize("host", ["claude", "codex"])
    def test_block_claude_and_codex(self, host: Host) -> None:
        reason = (
            "直前の答えに textlint の指摘が 1 件あります。\na\n\n指摘された箇所を直した答えを、短く書き直してください。"
        )
        assert stop.build_output(["a"], "block", host) == {"decision": "block", "reason": reason}

    def test_cursor_followup(self) -> None:
        reason = (
            "直前の答えに textlint の指摘が 1 件あります。\na\n\n指摘された箇所を直した答えを、短く書き直してください。"
        )
        assert stop.build_output(["a"], "block", "cursor") == {"followup_message": reason}

    def test_antigravity_continue(self) -> None:
        reason = (
            "直前の答えに textlint の指摘が 1 件あります。\na\n\n指摘された箇所を直した答えを、短く書き直してください。"
        )
        assert stop.build_output(["a"], "block", "antigravity") == {"decision": "continue", "reason": reason}


class TestRun:
    @pytest.mark.parametrize(
        ("stdin", "env", "host"),
        [
            (json.dumps({"last_assistant_message": AI_LIKE}), {"TEXTLINT_STOP_MODE": "off"}, "claude"),
            ("not json", {}, "claude"),
            (json.dumps({"last_assistant_message": AI_LIKE, "stop_hook_active": True}), {}, "claude"),
            (json.dumps({"last_assistant_message": "English only"}), {}, "claude"),
            (json.dumps({"last_assistant_message": AI_LIKE, "status": "completed", "loop_count": 0}), {}, "cursor"),
            (
                json.dumps({"last_assistant_message": AI_LIKE, "status": "completed", "loop_count": 1}),
                {"TEXTLINT_STOP_MODE": "block"},
                "cursor",
            ),
            (
                json.dumps({"last_assistant_message": AI_LIKE, "status": "aborted", "loop_count": 0}),
                {"TEXTLINT_STOP_MODE": "block"},
                "cursor",
            ),
        ],
    )
    def test_skips(self, stdin: str, env: dict[str, str], host: Host) -> None:
        assert stop.run(stdin, env, host=host) == ("", "")

    def test_reports_textlint_error(self, tmp_path: Path) -> None:
        stdout, stderr = stop.run(json.dumps({"last_assistant_message": CLEAN}), {"PATH": str(tmp_path)})
        assert not stdout
        assert "bun が見つかりません" in stderr

    def test_reports_install_error(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        _ = (tmp_path / "file").write_text("", encoding="utf-8")
        env = {**real_env, "TEXTLINT_SKILL_DEPS_DIR": str(tmp_path / "file" / "deps")}
        stdout, stderr = stop.run(json.dumps({"last_assistant_message": CLEAN}), env)
        assert not stdout
        assert stderr.startswith("ja-writing: ")

    def test_clean(self, real_env: dict[str, str]) -> None:
        assert stop.run(json.dumps({"last_assistant_message": CLEAN}), real_env) == ("", "")

    @pytest.mark.parametrize("host", ["claude", "codex"])
    def test_notify(self, real_env: dict[str, str], host: Host) -> None:
        stdout, _stderr = stop.run(json.dumps({"last_assistant_message": AI_LIKE}), real_env, host=host)
        output = parse_object(stdout)
        assert output is not None
        assert set(output) == {"systemMessage"}

    @pytest.mark.parametrize("host", ["claude", "codex"])
    def test_block(self, real_env: dict[str, str], host: Host) -> None:
        env = {**real_env, "CLAUDE_PLUGIN_OPTION_STOP_MODE": "block"}
        stdout, _stderr = stop.run(json.dumps({"last_assistant_message": AI_LIKE}), env, host=host)
        output = parse_object(stdout)
        assert output is not None
        assert set(output) == {"decision", "reason"}
        assert output["decision"] == "block"

    def test_cursor_block_completed_and_omitted_status(self, real_env: dict[str, str]) -> None:
        env = {**real_env, "TEXTLINT_STOP_MODE": "block"}
        completed = json.dumps({"last_assistant_message": AI_LIKE, "status": "completed", "loop_count": 0})
        stdout, _stderr = stop.run(completed, env, host="cursor")
        output = parse_object(stdout)
        assert output is not None
        assert set(output) == {"followup_message"}

        omitted_status = json.dumps({"last_assistant_message": AI_LIKE, "loop_count": 0})
        stdout_omitted, _stderr = stop.run(omitted_status, env, host="cursor")
        assert "followup_message" in stdout_omitted

    def test_antigravity_block_from_transcript(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        transcript = tmp_path / "transcript.jsonl"
        lines = [
            json.dumps({"type": "USER_INPUT", "content": "紹介文を書いて"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": AI_LIKE}),
        ]
        _ = transcript.write_text("\n".join(lines), encoding="utf-8")
        env = {**real_env, "TEXTLINT_STOP_MODE": "block"}

        stdin = json.dumps({
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
            "continuationActive": False,
        })
        stdout, _stderr = stop.run(stdin, env, host="antigravity")
        output = parse_object(stdout)
        assert output is not None
        assert set(output) == {"decision", "reason"}
        assert output["decision"] == "continue"

        omitted_reason = json.dumps({"transcriptPath": str(transcript), "continuationActive": False})
        stdout_omitted, _stderr = stop.run(omitted_reason, env, host="antigravity")
        assert '"decision": "continue"' in stdout_omitted

    def test_antigravity_skips(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        transcript = tmp_path / "transcript.jsonl"
        lines = [
            json.dumps({"type": "USER_INPUT", "content": "紹介文を書いて"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": AI_LIKE}),
        ]
        _ = transcript.write_text("\n".join(lines), encoding="utf-8")
        block_env = {**real_env, "TEXTLINT_STOP_MODE": "block"}

        control = json.dumps({
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
            "continuationActive": False,
        })
        control_stdout, _stderr = stop.run(control, block_env, host="antigravity")
        control_output = parse_object(control_stdout)
        assert control_output is not None
        assert control_output["decision"] == "continue"

        assert stop.run(control, real_env, host="antigravity") == ("", "")
        assert stop.run(
            json.dumps({
                "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": True,
            }),
            block_env,
            host="antigravity",
        ) == ("", "")
        assert stop.run(
            json.dumps({
                "transcriptPath": str(transcript),
                "terminationReason": "USER_CANCELED",
                "continuationActive": False,
            }),
            block_env,
            host="antigravity",
        ) == ("", "")


def test_main(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["stop.py"])
    set_stdin(monkeypatch, "not json")
    assert stop.main() == 0
    assert not capsys.readouterr().out


def test_main_with_host_flag(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["stop.py", "--host", "cursor"])
    set_stdin(monkeypatch, "not json")
    assert stop.main() == 0
    assert not capsys.readouterr().out


def test_hook_configs_wire_stop() -> None:
    codex = parse_object((PLUGIN_DIR / "hooks" / "codex" / "hooks.json").read_text(encoding="utf-8"))
    assert codex is not None
    codex_hooks = as_object(codex["hooks"])
    assert codex_hooks is not None
    codex_entries = objects(objects(codex_hooks["Stop"])[0]["hooks"])
    assert string(codex_entries[0], "command") == (
        'python3 -B "${PLUGIN_ROOT}/skills/textlint/scripts/stop.py" --host codex'
    )

    cursor = parse_object((PLUGIN_DIR / "hooks" / "cursor" / "hooks.json").read_text(encoding="utf-8"))
    assert cursor is not None
    cursor_hooks = as_object(cursor["hooks"])
    assert cursor_hooks is not None
    assert string(objects(cursor_hooks["stop"])[0], "command") == (
        'python3 -B "${CURSOR_PLUGIN_ROOT}/skills/textlint/scripts/stop.py" --host cursor'
    )

    antigravity = parse_object((PLUGIN_DIR / "hooks.json").read_text(encoding="utf-8"))
    assert antigravity is not None
    ag_spec = as_object(antigravity["ja-writing-textlint"])
    assert ag_spec is not None
    assert string(objects(ag_spec["Stop"])[0], "command") == (
        "python3 -B ./skills/textlint/scripts/stop.py --host antigravity"
    )
