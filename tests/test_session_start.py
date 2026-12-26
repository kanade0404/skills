from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import session_start
from protocol import as_object, objects, parse_object, string
from textlint_runner import SKILL_ROOT

if TYPE_CHECKING:
    from protocol import Host

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "ja-writing"


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, True),
        ({"TEXTLINT_SESSION_CONTEXT": "0"}, False),
        ({"CLAUDE_PLUGIN_OPTION_SESSION_CONTEXT": "false"}, False),
        ({"TEXTLINT_SESSION_CONTEXT": "yes"}, True),
    ],
)
def test_context_enabled(env: dict[str, str], *, expected: bool) -> None:
    assert session_start.context_enabled(env) is expected


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_injects_guidelines_claude_and_codex(real_env: dict[str, str], host: Host) -> None:
    stdout, stderr = session_start.run(real_env, host=host)
    context = (as_object((parse_object(stdout) or {}).get("hookSpecificOutput")) or {}).get("additionalContext")
    assert context == session_start.GUIDELINES.read_text(encoding="utf-8")
    assert not stderr


def test_injects_guidelines_cursor(real_env: dict[str, str]) -> None:
    stdout, stderr = session_start.run(real_env, host="cursor")
    payload = parse_object(stdout)
    assert payload == {"additional_context": session_start.GUIDELINES.read_text(encoding="utf-8")}
    assert not stderr


def test_injects_guidelines_antigravity(real_env: dict[str, str]) -> None:
    stdout, stderr = session_start.run(real_env, host="antigravity")
    payload = parse_object(stdout)
    assert payload == {
        "injectSteps": [{"systemMessage": {"systemMessage": session_start.GUIDELINES.read_text(encoding="utf-8")}}]
    }
    assert not stderr


def test_install_failure_still_injects(tmp_path: Path) -> None:
    stdout, stderr = session_start.run({"PATH": str(tmp_path), "TEXTLINT_SKILL_DEPS_DIR": str(tmp_path / "d")})
    assert "additionalContext" in stdout
    assert "bun が見つかりません" in stderr


def test_unreadable_guidelines(tmp_path: Path, real_env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_start, "GUIDELINES", tmp_path / "missing.md")
    stdout, stderr = session_start.run(real_env)
    assert not stdout
    assert stderr.startswith("ja-writing: ")


@pytest.mark.parametrize("host", ["claude", "codex", "cursor", "antigravity"])
def test_disabled(real_env: dict[str, str], host: Host) -> None:
    assert session_start.run({**real_env, "TEXTLINT_SESSION_CONTEXT": "off"}, host=host) == ("", "")


def test_main(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["session_start.py"])
    monkeypatch.setenv("TEXTLINT_SESSION_CONTEXT", "off")
    monkeypatch.setenv("TEXTLINT_SKILL_DEPS_DIR", str(SKILL_ROOT))
    assert session_start.main() == 0
    assert not capsys.readouterr().out


def test_main_with_host_flag(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["session_start.py", "--host", "cursor"])
    monkeypatch.delenv("TEXTLINT_SESSION_CONTEXT", raising=False)
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_SESSION_CONTEXT", raising=False)
    monkeypatch.setenv("TEXTLINT_SKILL_DEPS_DIR", str(SKILL_ROOT))
    assert session_start.main() == 0
    payload = parse_object(capsys.readouterr().out)
    assert payload is not None
    assert "additional_context" in payload


def test_hook_configs_wire_session_start() -> None:
    codex = parse_object((PLUGIN_DIR / "hooks" / "codex" / "hooks.json").read_text(encoding="utf-8"))
    assert codex is not None
    assert set(codex) == {"hooks"}
    codex_hooks = as_object(codex["hooks"])
    assert codex_hooks is not None
    codex_entries = objects(objects(codex_hooks["SessionStart"])[0]["hooks"])
    assert string(codex_entries[0], "command") == (
        'python3 -B "${PLUGIN_ROOT}/skills/textlint/scripts/session_start.py" --host codex'
    )

    cursor = parse_object((PLUGIN_DIR / "hooks" / "cursor" / "hooks.json").read_text(encoding="utf-8"))
    assert cursor is not None
    assert cursor["version"] == 1
    cursor_hooks = as_object(cursor["hooks"])
    assert cursor_hooks is not None
    assert string(objects(cursor_hooks["sessionStart"])[0], "command") == (
        "python3 -B ./skills/textlint/scripts/session_start.py --host cursor"
    )

    antigravity = parse_object((PLUGIN_DIR / "hooks.json").read_text(encoding="utf-8"))
    assert antigravity is not None
    ag_spec = as_object(antigravity["ja-writing-textlint"])
    assert ag_spec is not None
    assert string(objects(ag_spec["SessionStart"])[0], "command") == (
        "python3 -B ./skills/textlint/scripts/session_start.py --host antigravity"
    )
