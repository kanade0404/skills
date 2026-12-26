from __future__ import annotations

from pathlib import Path

import pytest

import subagent_reminder
from protocol import as_object, integer, objects, parse_object, string

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "productivity"
HOOKS = PLUGIN_DIR / "hooks" / "hooks.json"
CODEX_HOOKS = PLUGIN_DIR / "hooks" / "codex" / "hooks.json"
CURSOR_HOOKS = PLUGIN_DIR / "hooks" / "cursor" / "hooks.json"
ANTIGRAVITY_HOOKS = PLUGIN_DIR / "hooks.json"


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, True),
        ({"SUBAGENT_JUDGMENT_REMINDER": "off"}, False),
        ({"CLAUDE_PLUGIN_OPTION_SUBAGENT_REMINDER": "false"}, False),
        ({"SUBAGENT_JUDGMENT_REMINDER": "1", "CLAUDE_PLUGIN_OPTION_SUBAGENT_REMINDER": "false"}, True),
    ],
)
def test_enabled(env: dict[str, str], *, expected: bool) -> None:
    assert subagent_reminder.enabled(env) is expected


def test_injects_context_without_decision() -> None:
    raw = subagent_reminder.run({})
    output = as_object((parse_object(raw) or {}).get("hookSpecificOutput")) or {}
    assert output == {"hookEventName": "PreToolUse", "additionalContext": subagent_reminder.REMINDER}
    assert "/productivity:subagent-judgment" in subagent_reminder.REMINDER
    assert raw.isascii()


def test_session_start_injects_context() -> None:
    raw = subagent_reminder.run({}, "session-start")
    output = as_object((parse_object(raw) or {}).get("hookSpecificOutput")) or {}
    assert output == {"hookEventName": "SessionStart", "additionalContext": subagent_reminder.SESSION_START_REMINDER}
    assert "/productivity:subagent-judgment" in subagent_reminder.SESSION_START_REMINDER
    assert raw.isascii()


def test_codex_outputs() -> None:
    pre = subagent_reminder.run({}, host="codex")
    pre_output = as_object((parse_object(pre) or {}).get("hookSpecificOutput")) or {}
    assert pre_output == {"hookEventName": "PreToolUse", "additionalContext": subagent_reminder.GENERIC_REMINDER}
    assert pre.isascii()

    start = subagent_reminder.run({}, "session-start", host="codex")
    start_output = as_object((parse_object(start) or {}).get("hookSpecificOutput")) or {}
    assert start_output == {
        "hookEventName": "SessionStart",
        "additionalContext": subagent_reminder.GENERIC_SESSION_START_REMINDER,
    }
    assert start.isascii()

    for text in (subagent_reminder.GENERIC_REMINDER, subagent_reminder.GENERIC_SESSION_START_REMINDER):
        assert "`subagent-judgment`" in text
        assert "/productivity:" not in text


def test_cursor_outputs() -> None:
    pre = subagent_reminder.run({}, host="cursor")
    assert parse_object(pre) == {"permission": "allow", "agent_message": subagent_reminder.GENERIC_REMINDER}
    assert pre.isascii()

    start = subagent_reminder.run({}, "session-start", host="cursor")
    assert parse_object(start) == {"additional_context": subagent_reminder.GENERIC_SESSION_START_REMINDER}
    assert start.isascii()


def test_antigravity_outputs() -> None:
    start = subagent_reminder.run({}, "session-start", host="antigravity")
    assert parse_object(start) == {
        "injectSteps": [{"systemMessage": {"systemMessage": subagent_reminder.GENERIC_SESSION_START_REMINDER}}],
    }
    assert start.isascii()
    assert not subagent_reminder.run({}, host="antigravity")


@pytest.mark.parametrize("host", ["claude", "codex", "cursor", "antigravity"])
@pytest.mark.parametrize("mode", ["", "session-start"])
def test_disabled(host: subagent_reminder.Host, mode: str) -> None:
    assert not subagent_reminder.run({"SUBAGENT_JUDGMENT_REMINDER": "0"}, mode, host)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], ("claude", "")),
        (["session-start"], ("claude", "session-start")),
        (["--host", "codex"], ("codex", "")),
        (["--host", "codex", "session-start"], ("codex", "session-start")),
        (["session-start", "--host", "cursor"], ("cursor", "session-start")),
        (["--host=antigravity", "session-start"], ("antigravity", "session-start")),
        (["--host", "codex", "session-start", "extra"], ("codex", "session-start")),
    ],
)
def test_parse_args(argv: list[str], expected: tuple[subagent_reminder.Host, str]) -> None:
    assert subagent_reminder.parse_args(argv) == expected


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["--host"], "--host にはホスト名を渡す"),
        (["--host", "unknown"], "未対応のホスト: unknown"),
        (["--host=unknown"], "未対応のホスト: unknown"),
    ],
)
def test_parse_args_rejects_invalid_host(argv: list[str], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _ = subagent_reminder.parse_args(argv)


def test_hook_matches_agent_tool() -> None:
    hooks = as_object((parse_object(HOOKS.read_text(encoding="utf-8")) or {}).get("hooks")) or {}
    assert [string(entry, "matcher") for entry in objects(hooks.get("PreToolUse"))] == ["Agent|Task"]


def test_session_start_hook_uses_mode() -> None:
    hooks = as_object((parse_object(HOOKS.read_text(encoding="utf-8")) or {}).get("hooks")) or {}
    entries = objects(hooks.get("SessionStart"))
    assert len(entries) == 1
    assert "matcher" not in entries[0]
    commands = [string(hook, "command") or "" for hook in objects(entries[0].get("hooks"))]
    assert len(commands) == 1
    assert commands[0].endswith('subagent_reminder.py" session-start')


def test_codex_hooks_config() -> None:
    root = parse_object(CODEX_HOOKS.read_text(encoding="utf-8")) or {}
    assert set(root) == {"hooks"}
    hooks = as_object(root.get("hooks")) or {}
    assert set(hooks) == {"SessionStart", "PreToolUse"}

    start_entries = objects(hooks.get("SessionStart"))
    assert len(start_entries) == 1
    assert "matcher" not in start_entries[0]
    start_hooks = objects(start_entries[0].get("hooks"))
    assert start_hooks == [
        {
            "type": "command",
            "command": 'python3 -B "${PLUGIN_ROOT}/scripts/subagent_reminder.py" --host codex session-start',
            "timeout": 10,
        },
    ]

    pre_entries = objects(hooks.get("PreToolUse"))
    assert len(pre_entries) == 1
    assert string(pre_entries[0], "matcher") == "Agent|Task|spawn_agent"
    pre_hooks = objects(pre_entries[0].get("hooks"))
    assert pre_hooks == [
        {
            "type": "command",
            "command": 'python3 -B "${PLUGIN_ROOT}/scripts/subagent_reminder.py" --host codex',
            "timeout": 10,
        },
    ]


def test_cursor_hooks_config() -> None:
    root = parse_object(CURSOR_HOOKS.read_text(encoding="utf-8")) or {}
    assert set(root) == {"version", "hooks"}
    assert integer(root, "version") == 1
    hooks = as_object(root.get("hooks")) or {}
    assert set(hooks) == {"sessionStart", "preToolUse"}
    assert objects(hooks.get("sessionStart")) == [
        {
            "command": "python3 -B ./scripts/subagent_reminder.py --host cursor session-start",
            "timeout": 10,
        },
    ]
    assert objects(hooks.get("preToolUse")) == [
        {
            "matcher": "Task",
            "command": "python3 -B ./scripts/subagent_reminder.py --host cursor",
            "timeout": 10,
        },
    ]


def test_antigravity_hooks_config() -> None:
    root = parse_object(ANTIGRAVITY_HOOKS.read_text(encoding="utf-8")) or {}
    assert set(root) == {"productivity-subagent-reminder"}
    hook_config = as_object(root.get("productivity-subagent-reminder")) or {}
    assert set(hook_config) == {"SessionStart"}
    assert objects(hook_config.get("SessionStart")) == [
        {
            "type": "command",
            "command": "python3 -B ./scripts/subagent_reminder.py --host antigravity session-start",
            "timeout": 10,
        },
    ]


def test_main(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUBAGENT_JUDGMENT_REMINDER", raising=False)
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_SUBAGENT_REMINDER", raising=False)
    monkeypatch.setattr("sys.argv", ["subagent_reminder.py"])
    assert subagent_reminder.main() == 0
    assert "PreToolUse" in capsys.readouterr().out

    monkeypatch.setattr("sys.argv", ["subagent_reminder.py", "session-start"])
    assert subagent_reminder.main() == 0
    assert "SessionStart" in capsys.readouterr().out

    monkeypatch.setattr("sys.argv", ["subagent_reminder.py", "--host", "codex", "session-start"])
    assert subagent_reminder.main() == 0
    codex_out = capsys.readouterr().out
    assert "SessionStart" in codex_out
    assert "/productivity:" not in codex_out

    monkeypatch.setattr("sys.argv", ["subagent_reminder.py", "--host", "cursor"])
    assert subagent_reminder.main() == 0
    cursor_out = capsys.readouterr().out
    assert "agent_message" in cursor_out

    monkeypatch.setattr("sys.argv", ["subagent_reminder.py", "--host", "antigravity", "session-start"])
    assert subagent_reminder.main() == 0
    assert "injectSteps" in capsys.readouterr().out
