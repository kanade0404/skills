from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import post_edit
from protocol import as_object, objects, parse_object, parse_tool_use, string
from support import AI_LIKE, CLEAN, set_stdin
from textlint_runner import DocumentResult, Message, Report

if TYPE_CHECKING:
    from protocol import Host

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "plugins" / "ja-writing"


def payload(cwd: Path, tool_input: object) -> str:
    return json.dumps({"cwd": str(cwd), "tool_input": tool_input})


def touched(tool_input: object) -> list[str]:
    tool_use = parse_tool_use(json.dumps({"tool_input": tool_input}))
    assert tool_use is not None
    return post_edit.touched_files(tool_use)


class TestTouchedFiles:
    def test_claude_code(self) -> None:
        assert touched({"file_path": "/a/b.md"}) == ["/a/b.md"]

    def test_codex_patch(self) -> None:
        patch = "*** Begin Patch\n*** Update File: a.md\n*** Move to: b.md\n*** Add File: c.txt\n*** End Patch"
        assert touched({"command": patch}) == ["a.md", "b.md", "c.txt"]

    def test_codex_patch_as_list(self) -> None:
        assert touched({"command": ["apply_patch", "*** Add File: a.md"]}) == ["a.md"]

    @pytest.mark.parametrize("tool_input", [None, "x", {}, {"command": 1}])
    def test_nothing(self, tool_input: object) -> None:
        assert touched(tool_input) == []


class TestReadLintable:
    def test_kana(self, tmp_path: Path) -> None:
        path = tmp_path / "a.MD"
        _ = path.write_text(CLEAN, encoding="utf-8")
        assert post_edit.read_lintable(path) == CLEAN

    def test_wrong_extension(self, tmp_path: Path) -> None:
        path = tmp_path / "a.py"
        _ = path.write_text(CLEAN, encoding="utf-8")
        assert post_edit.read_lintable(path) is None

    def test_no_kana(self, tmp_path: Path) -> None:
        path = tmp_path / "a.md"
        _ = path.write_text("# English only\n", encoding="utf-8")
        assert post_edit.read_lintable(path) is None

    def test_unreadable(self, tmp_path: Path) -> None:
        assert post_edit.read_lintable(tmp_path / "missing.md") is None

    def test_not_utf8(self, tmp_path: Path) -> None:
        path = tmp_path / "a.md"
        _ = path.write_bytes("テスト".encode("cp932"))
        assert post_edit.read_lintable(path) is None


class TestFormatMessages:
    def test_filters_info_and_shows_relative_path(self, tmp_path: Path) -> None:
        messages = (Message("r", "error", 1, 2, 2), Message("r", "warn", 3, 4, 1), Message("r", "info", 5, 6, 3))
        report = Report((DocumentResult(str(tmp_path / "a.md"), messages, None),), (), "s")
        assert post_edit.format_messages(report, tmp_path) == ["a.md:1:2 [r] error", "a.md:3:4 [r] warn"]

    def test_outside_project_is_absolute(self, tmp_path: Path) -> None:
        outside = tmp_path / "other" / "a.md"
        report = Report((DocumentResult(str(outside), (Message("r", "m", 1, 1, 2),), None),), (), "s")
        assert post_edit.format_messages(report, tmp_path / "project") == [f"{outside}:1:1 [r] m"]

    def test_other_drive(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def relpath(_path: str, _start: object) -> str:
            raise ValueError

        monkeypatch.setattr(os.path, "relpath", relpath)
        report = Report((DocumentResult("C:/a.md", (Message("r", "m", 1, 1, 2),), None),), (), "s")
        assert post_edit.format_messages(report, tmp_path) == ["C:/a.md:1:1 [r] m"]


@pytest.mark.parametrize(
    ("host", "mode", "key"),
    [
        ("claude", "block", "decision"),
        ("claude", "warn", "hookSpecificOutput"),
        ("claude", "other", "decision"),
        ("codex", "block", "decision"),
        ("codex", "warn", "hookSpecificOutput"),
        ("cursor", "block", "additional_context"),
        ("cursor", "warn", "additional_context"),
        ("antigravity", "block", "overwriteResult"),
        ("antigravity", "warn", "overwriteResult"),
        ("opencode", "block", "additional_context"),
        ("opencode", "warn", "additional_context"),
    ],
)
def test_build_output(host: Host, mode: str, key: str) -> None:
    assert key in post_edit.build_output(["x"], mode, host)


class TestRun:
    def test_off(self, tmp_path: Path) -> None:
        assert post_edit.run(payload(tmp_path, {}), {"TEXTLINT_HOOK_MODE": "off"}) == ("", "")

    @pytest.mark.parametrize("stdin", ["", "not json", "[]"])
    def test_bad_input(self, stdin: str) -> None:
        assert post_edit.run(stdin, {}) == ("", "")

    def test_nothing_to_lint(self, tmp_path: Path) -> None:
        assert post_edit.run(payload(tmp_path, {"file_path": "missing.md"}), {}) == ("", "")

    def test_reports_textlint_error(self, tmp_path: Path) -> None:
        _ = (tmp_path / "a.md").write_text(CLEAN, encoding="utf-8")
        stdout, stderr = post_edit.run(payload(tmp_path, {"file_path": "a.md"}), {"PATH": str(tmp_path)})
        assert not stdout
        assert "bun が見つかりません" in stderr

    def test_reports_install_error(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        _ = (tmp_path / "a.md").write_text(CLEAN, encoding="utf-8")
        _ = (tmp_path / "file").write_text("", encoding="utf-8")
        env = {**real_env, "TEXTLINT_SKILL_DEPS_DIR": str(tmp_path / "file" / "deps")}
        stdout, stderr = post_edit.run(payload(tmp_path, {"file_path": "a.md"}), env)
        assert not stdout
        assert stderr.startswith("ja-writing: ")

    def test_clean(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        _ = (tmp_path / "a.md").write_text(CLEAN, encoding="utf-8")
        assert post_edit.run(payload(tmp_path, {"file_path": "a.md"}), real_env) == ("", "")

    def test_block(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        stdout, _stderr = post_edit.run(payload(tmp_path, {"file_path": str(tmp_path / "a.md")}), real_env)
        output = parse_object(stdout)
        assert output is not None
        assert output["decision"] == "block"
        assert "a.md:3:1 [@textlint-ja/ai-writing/no-ai-list-formatting]" in str(output["reason"])

    def test_project_dir_from_env(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        env = {**real_env, "CLAUDE_PROJECT_DIR": str(tmp_path), "CLAUDE_PLUGIN_OPTION_HOOK_MODE": "warn"}
        stdout, _stderr = post_edit.run(json.dumps({"tool_input": {"file_path": "a.md"}}), env)
        assert "additionalContext" in stdout

    def test_project_dir_from_process(
        self, tmp_path: Path, real_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        stdout, _stderr = post_edit.run(json.dumps({"cwd": 1, "tool_input": {"file_path": "a.md"}}), real_env)
        assert "decision" in stdout

    def test_codex_uses_cwd_not_claude_env(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        other = tmp_path / "other"
        other.mkdir()
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        env = {**real_env, "CLAUDE_PROJECT_DIR": str(other)}
        stdout, _stderr = post_edit.run(payload(tmp_path, {"file_path": "a.md"}), env, host="codex")
        output = parse_object(stdout)
        assert output is not None
        assert output["decision"] == "block"
        assert "a.md:3:1" in str(output["reason"])

    def test_opencode_uses_cwd_not_claude_env(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        other = tmp_path / "other"
        other.mkdir()
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        env = {**real_env, "CLAUDE_PROJECT_DIR": str(other)}
        stdout, _stderr = post_edit.run(payload(tmp_path, {"file_path": "a.md"}), env, host="opencode")
        output = parse_object(stdout)
        assert output is not None
        assert "a.md:3:1" in str(output["additional_context"])

    @pytest.mark.parametrize("mode", ["block", "warn"])
    def test_cursor_emits_additional_context(self, tmp_path: Path, real_env: dict[str, str], mode: str) -> None:
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        stdin = json.dumps({"workspace_roots": [str(tmp_path)], "tool_input": {"file_path": "a.md"}})
        env = {**real_env, "TEXTLINT_HOOK_MODE": mode}
        stdout, _stderr = post_edit.run(stdin, env, host="cursor")
        output = parse_object(stdout)
        assert output is not None
        assert set(output) == {"additional_context"}
        assert "a.md:3:1" in str(output["additional_context"])

    def test_cursor_project_dir_precedence_and_top_level_file_path(
        self, tmp_path: Path, real_env: dict[str, str]
    ) -> None:
        other = tmp_path / "other"
        other.mkdir()
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        env = {**real_env, "CURSOR_PROJECT_DIR": str(tmp_path)}
        stdin = json.dumps({"workspace_roots": [str(other)], "file_path": "a.md"})
        stdout, _stderr = post_edit.run(stdin, env, host="cursor")
        assert "additional_context" in stdout

    @pytest.mark.parametrize("mode", ["block", "warn"])
    def test_antigravity_emits_overwrite_result(self, tmp_path: Path, real_env: dict[str, str], mode: str) -> None:
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        stdin = json.dumps({"cwd": str(tmp_path), "toolCall": {"args": {"Path": str(tmp_path / "a.md")}}})
        env = {**real_env, "TEXTLINT_HOOK_MODE": mode}
        stdout, _stderr = post_edit.run(stdin, env, host="antigravity")
        output = parse_object(stdout)
        assert output is not None
        assert set(output) == {"overwriteResult"}
        assert "a.md:3:1" in str(output["overwriteResult"])

    def test_antigravity_uses_workspace_paths_fallback_and_clean_returns_empty(
        self, tmp_path: Path, real_env: dict[str, str]
    ) -> None:
        _ = (tmp_path / "bad.md").write_text(AI_LIKE, encoding="utf-8")
        _ = (tmp_path / "clean.md").write_text(CLEAN, encoding="utf-8")
        bad_stdin = json.dumps({"workspacePaths": [str(tmp_path)], "toolCall": {"args": {"TargetFile": "bad.md"}}})
        stdout, _stderr = post_edit.run(bad_stdin, real_env, host="antigravity")
        assert "overwriteResult" in stdout

        clean_stdin = json.dumps({"workspacePaths": [str(tmp_path)], "toolCall": {"args": {"TargetFile": "clean.md"}}})
        assert post_edit.run(clean_stdin, real_env, host="antigravity") == ("", "")

    @pytest.mark.parametrize("error", ["target not found", {"message": "edit failed"}])
    def test_antigravity_skips_failed_tool_call(self, tmp_path: Path, real_env: dict[str, str], error: object) -> None:
        _ = (tmp_path / "a.md").write_text(AI_LIKE, encoding="utf-8")
        failed_stdin = json.dumps({
            "cwd": str(tmp_path),
            "toolCall": {"args": {"Path": str(tmp_path / "a.md")}},
            "error": error,
        })
        assert post_edit.run(failed_stdin, real_env, host="antigravity") == ("", "")

        empty_error_stdin = json.dumps({
            "cwd": str(tmp_path),
            "toolCall": {"args": {"Path": str(tmp_path / "a.md")}},
            "error": "",
        })
        stdout, _stderr = post_edit.run(empty_error_stdin, real_env, host="antigravity")
        assert "overwriteResult" in stdout


def test_main(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["post_edit.py"])
    set_stdin(monkeypatch, "not json")
    assert post_edit.main() == 0
    assert not capsys.readouterr().out


def test_main_with_host_flag(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["post_edit.py", "--host", "antigravity"])
    set_stdin(monkeypatch, "not json")
    assert post_edit.main() == 0
    assert not capsys.readouterr().out


def test_hook_configs_wire_post_edit() -> None:
    codex = parse_object((PLUGIN_DIR / "hooks" / "codex" / "hooks.json").read_text(encoding="utf-8"))
    assert codex is not None
    codex_hooks = as_object(codex["hooks"])
    assert codex_hooks is not None
    codex_group = objects(codex_hooks["PostToolUse"])[0]
    assert string(codex_group, "matcher") == "Write|Edit|MultiEdit|apply_patch|ApplyPatch"
    assert string(objects(codex_group["hooks"])[0], "command") == (
        'python3 -B "${PLUGIN_ROOT}/skills/textlint/scripts/post_edit.py" --host codex'
    )

    cursor = parse_object((PLUGIN_DIR / "hooks" / "cursor" / "hooks.json").read_text(encoding="utf-8"))
    assert cursor is not None
    cursor_hooks = as_object(cursor["hooks"])
    assert cursor_hooks is not None
    cursor_entry = objects(cursor_hooks["postToolUse"])[0]
    assert string(cursor_entry, "matcher") == "Write|Edit|StrReplace"
    assert string(cursor_entry, "command") == "python3 -B ./skills/textlint/scripts/post_edit.py --host cursor"

    antigravity = parse_object((PLUGIN_DIR / "hooks.json").read_text(encoding="utf-8"))
    assert antigravity is not None
    ag_spec = as_object(antigravity["ja-writing-textlint"])
    assert ag_spec is not None
    ag_group = objects(ag_spec["PostToolUse"])[0]
    assert string(ag_group, "matcher") == (
        "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content"
    )
    assert string(objects(ag_group["hooks"])[0], "command") == (
        "python3 -B ./skills/textlint/scripts/post_edit.py --host antigravity"
    )
