from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from protocol import (
    PreToolUseInput,
    StopInput,
    ToolUseInput,
    TranscriptEntry,
    as_object,
    integer,
    items,
    objects,
    parse_host,
    parse_object,
    parse_pre_tool_use,
    parse_stop,
    parse_tool_use,
    parse_transcript_line,
    string,
)

if TYPE_CHECKING:
    from protocol import Host


class TestParseHost:
    @pytest.mark.parametrize(
        ("args", "expected"),
        [
            ([], "claude"),
            (["--other", "value"], "claude"),
            (["--host", "claude"], "claude"),
            (["--host", "codex"], "codex"),
            (["--host", "cursor"], "cursor"),
            (["--host", "antigravity"], "antigravity"),
            (["--host", "opencode"], "opencode"),
            (["--host=cursor"], "cursor"),
            (["--other", "--host=antigravity"], "antigravity"),
        ],
    )
    def test_valid(self, args: list[str], expected: Host) -> None:
        assert parse_host(args) == expected

    @pytest.mark.parametrize("args", [["--host", "unknown"], ["--host"], ["--host="]])
    def test_invalid(self, args: list[str]) -> None:
        with pytest.raises(ValueError, match="未対応のホスト"):
            _ = parse_host(args)


class TestAccessors:
    @pytest.mark.parametrize("text", ["", "not json", "[]", "1", "null"])
    def test_parse_object_rejects_non_objects(self, text: str) -> None:
        assert parse_object(text) is None

    def test_parse_object(self) -> None:
        assert parse_object('{"a": [1]}') == {"a": [1]}

    def test_as_object(self) -> None:
        assert as_object({"a": 1}) == {"a": 1}
        assert as_object([1]) is None

    def test_items_and_objects(self) -> None:
        assert items("x") == []
        assert objects([{"a": 1}, "x", 1, None]) == [{"a": 1}]

    def test_string(self) -> None:
        assert string({"a": "x", "b": 1}, "a") == "x"
        assert string({"a": "x", "b": 1}, "b") is None
        assert string({}, "a") is None

    @pytest.mark.parametrize(("value", "expected"), [(1, 1), (True, None), (1.0, None), ("1", None)])
    def test_integer_rejects_bool_and_others(self, value: object, expected: int | None) -> None:
        fields = parse_object(json.dumps({"v": value}))
        assert fields is not None
        assert integer(fields, "v") == expected


class TestParseToolUse:
    def test_claude_code(self) -> None:
        text = json.dumps({"cwd": "/p", "tool_input": {"file_path": "a.md"}})
        assert parse_tool_use(text) == ToolUseInput(cwd="/p", file_path="a.md", command=None)

    def test_codex_command_list_is_joined(self) -> None:
        text = json.dumps({"tool_input": {"command": ["apply_patch", 1]}})
        assert parse_tool_use(text) == ToolUseInput(cwd=None, file_path=None, command="apply_patch\n1")

    def test_cursor_post_tool_use_and_top_level_file_path(self) -> None:
        post = json.dumps({"workspace_roots": ["/repo"], "tool_input": {"file_path": "a.md"}})
        assert parse_tool_use(post) == ToolUseInput(cwd=None, file_path="a.md", command=None, workspace_dir="/repo")

        after = json.dumps({"workspace_roots": ["", "/repo"], "file_path": "b.md"})
        assert parse_tool_use(after) == ToolUseInput(cwd=None, file_path="b.md", command=None, workspace_dir="/repo")

        invalid_roots = json.dumps({"workspace_roots": [1, ""], "file_path": "c.md"})
        assert parse_tool_use(invalid_roots) == ToolUseInput(cwd=None, file_path="c.md", command=None)

    @pytest.mark.parametrize("key", ["Path", "TargetFile", "file_path", "path"])
    def test_antigravity_tool_call_args(self, key: str) -> None:
        text = json.dumps({"cwd": "/w", "workspacePaths": ["/ws"], "toolCall": {"args": {key: "/w/a.md"}}})
        assert parse_tool_use(text) == ToolUseInput(cwd="/w", file_path="/w/a.md", command=None, workspace_dir="/ws")

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            ("exit status 1", True),
            ({"message": "failed"}, True),
            (True, True),
            ("", False),
            ("   ", False),
            ({}, False),
            (False, False),
            (None, False),
        ],
    )
    def test_antigravity_error_field(self, error: object, *, expected: bool) -> None:
        text = json.dumps({"cwd": "/w", "toolCall": {"args": {"Path": "/w/a.md"}}, "error": error})
        assert parse_tool_use(text) == ToolUseInput(cwd="/w", file_path="/w/a.md", command=None, has_error=expected)

    def test_malformed_fields(self) -> None:
        text = json.dumps({"cwd": 1, "tool_input": {"file_path": 1, "command": 1}, "toolCall": "bad"})
        assert parse_tool_use(text) == ToolUseInput(cwd=None, file_path=None, command=None)

    @pytest.mark.parametrize("text", ["", "not json", "[]", "{}"])
    def test_empty(self, text: str) -> None:
        assert parse_tool_use(text) is None


class TestParsePreToolUse:
    def test_claude_and_codex(self) -> None:
        text = json.dumps({
            "session_id": "s",
            "cwd": "/p",
            "tool_name": "Bash",
            "tool_input": {"command": "gh pr create -t a", "title": "t", "body": "b"},
        })
        assert parse_pre_tool_use(text) == PreToolUseInput("s", "/p", "Bash", "gh pr create -t a", "t", "b")

    def test_cursor(self) -> None:
        text = json.dumps({
            "conversation_id": "c1",
            "workspace_roots": ["/repo"],
            "tool_name": "Shell",
            "tool_input": {"command": "gh pr edit 1 -t a", "working_directory": "/repo/sub"},
        })
        assert parse_pre_tool_use(text) == PreToolUseInput(
            "c1", None, "Shell", "gh pr edit 1 -t a", None, None, workspace_dir="/repo", working_dir="/repo/sub"
        )

        empty_wd = json.dumps({
            "conversation_id": "c2",
            "cwd": "/repo",
            "tool_name": "Shell",
            "tool_input": {"command": "gh pr edit 1 -t a", "working_directory": ""},
        })
        assert parse_pre_tool_use(empty_wd) == PreToolUseInput(
            "c2", "/repo", "Shell", "gh pr edit 1 -t a", None, None, working_dir=None
        )

    @pytest.mark.parametrize(("key", "cwd_key"), [("CommandLine", "Cwd"), ("command", "cwd")])
    def test_antigravity(self, key: str, cwd_key: str) -> None:
        text = json.dumps({
            "conversationId": "ag1",
            "cwd": "/w",
            "workspacePaths": ["/ws"],
            "toolCall": {"name": "run_command", "args": {key: "gh pr create -t a", cwd_key: "/w/sub"}},
        })
        assert parse_pre_tool_use(text) == PreToolUseInput(
            "ag1", "/w", "run_command", "gh pr create -t a", None, None, workspace_dir="/ws", working_dir="/w/sub"
        )

    def test_antigravity_mcp(self) -> None:
        text = json.dumps({
            "conversationId": "ag2",
            "toolCall": {
                "name": "mcp_github_create_pull_request",
                "args": {"title": "題名", "body": "本文"},
            },
        })
        assert parse_pre_tool_use(text) == PreToolUseInput(
            "ag2", None, "mcp_github_create_pull_request", None, "題名", "本文"
        )

    @pytest.mark.parametrize(
        ("tool_key", "args_key", "raw_args"),
        [
            ("ToolName", "Arguments", {"title": "題名", "body": "本文"}),
            ("ToolName", "Arguments", json.dumps({"title": "題名", "body": "本文"})),
            ("toolName", "arguments", {"title": "題名", "body": "本文"}),
            ("toolName", "arguments", json.dumps({"title": "題名", "body": "本文"})),
        ],
    )
    def test_antigravity_call_mcp_tool(self, tool_key: str, args_key: str, raw_args: object) -> None:
        text = json.dumps({
            "conversationId": "ag3",
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": "github", tool_key: "create_pull_request", args_key: raw_args},
            },
        })
        assert parse_pre_tool_use(text) == PreToolUseInput(
            "ag3", None, "create_pull_request", None, "題名", "本文", is_mcp=True
        )

    @pytest.mark.parametrize(
        ("args", "expected_name"),
        [
            ({}, None),
            ({"ToolName": 123, "Arguments": "not json"}, None),
            ({"ToolName": "create_pull_request", "Arguments": "[1]"}, "create_pull_request"),
            ({"ToolName": "create_pull_request", "Arguments": 42}, "create_pull_request"),
        ],
    )
    def test_antigravity_call_mcp_tool_malformed(self, args: dict[str, object], expected_name: str | None) -> None:
        text = json.dumps({"conversationId": "ag4", "toolCall": {"name": "call_mcp_tool", "args": args}})
        assert parse_pre_tool_use(text) == PreToolUseInput("ag4", None, expected_name, None, None, None, is_mcp=True)

    @pytest.mark.parametrize("text", ["", "not json", "[]", "{}"])
    def test_empty(self, text: str) -> None:
        assert parse_pre_tool_use(text) is None


class TestParseStop:
    def test_fields(self) -> None:
        text = json.dumps({"last_assistant_message": "a", "transcript_path": "/t", "stop_hook_active": True})
        assert parse_stop(text) == StopInput("a", "/t", stop_hook_active=True)

    @pytest.mark.parametrize("active", [1, "true", False, None])
    def test_only_true_is_active(self, active: object) -> None:
        stop_input = parse_stop(json.dumps({"stop_hook_active": active}))
        assert stop_input == StopInput(None, None, stop_hook_active=False)

    def test_cursor_fields(self) -> None:
        text = json.dumps({"status": "completed", "loop_count": 2, "last_assistant_message": "m"})
        assert parse_stop(text) == StopInput("m", None, stop_hook_active=False, loop_count=2, status="completed")

        malformed = json.dumps({"loop_count": True, "status": 1})
        assert parse_stop(malformed) == StopInput(None, None, stop_hook_active=False, loop_count=0, status=None)

    def test_antigravity_fields(self) -> None:
        text = json.dumps({
            "transcriptPath": "/ag.jsonl",
            "continuationActive": True,
            "terminationReason": "NO_TOOL_CALL",
        })
        assert parse_stop(text) == StopInput(
            None,
            "/ag.jsonl",
            stop_hook_active=False,
            continuation_active=True,
            termination_reason="NO_TOOL_CALL",
        )

    @pytest.mark.parametrize("active", [1, "true", False, None])
    def test_only_true_is_continuation_active(self, active: object) -> None:
        stop_input = parse_stop(json.dumps({"continuationActive": active}))
        assert stop_input == StopInput(None, None, stop_hook_active=False, continuation_active=False)

    @pytest.mark.parametrize("text", ["", "[]", "{}"])
    def test_empty(self, text: str) -> None:
        assert parse_stop(text) is None


class TestParseTranscriptLine:
    def test_string_content(self) -> None:
        line = json.dumps({"type": "user", "message": {"content": "hi"}})
        assert parse_transcript_line(line) == TranscriptEntry("user", ("hi",))

    def test_role_fallback(self) -> None:
        line = json.dumps({"role": "assistant", "message": {"content": "hi"}})
        assert parse_transcript_line(line) == TranscriptEntry("assistant", ("hi",))

    def test_blocks_keep_only_text(self) -> None:
        content = [{"type": "text", "text": "a"}, {"type": "tool_use"}, {"type": "text"}, "junk"]
        line = json.dumps({"type": "assistant", "message": {"content": content}})
        assert parse_transcript_line(line) == TranscriptEntry("assistant", ("a", ""))

    def test_antigravity_entries(self) -> None:
        user_line = json.dumps({"type": "USER_INPUT", "content": "質問"})
        assert parse_transcript_line(user_line) == TranscriptEntry("user", ("質問",))

        assistant_line = json.dumps({"type": "PLANNER_RESPONSE", "content": "答え"})
        assert parse_transcript_line(assistant_line) == TranscriptEntry("assistant", ("答え",))

        tool_call_only = json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file"}]})
        assert parse_transcript_line(tool_call_only) == TranscriptEntry("assistant", ())

        generic_line = json.dumps({"type": "GENERIC", "content": "tool output"})
        assert parse_transcript_line(generic_line) == TranscriptEntry("GENERIC", ())

    def test_malformed(self) -> None:
        assert parse_transcript_line(json.dumps({"type": 1, "message": "x"})) == TranscriptEntry(None, ())
        assert parse_transcript_line("not json") is None
