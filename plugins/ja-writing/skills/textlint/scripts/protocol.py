from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypedDict, Union, cast

if TYPE_CHECKING:
    from collections.abc import Sequence

    from typing_extensions import TypeAlias

JsonValue: TypeAlias = Union[str, int, float, bool, "list[JsonValue]", "dict[str, JsonValue]", None]
JsonObject: TypeAlias = "dict[str, JsonValue]"
Host: TypeAlias = Literal["claude", "codex", "cursor", "antigravity", "opencode"]

_HOST_BY_NAME: dict[str, Host] = {
    "claude": "claude",
    "codex": "codex",
    "cursor": "cursor",
    "antigravity": "antigravity",
    "opencode": "opencode",
}
_ANTIGRAVITY_PATH_KEYS = ("Path", "TargetFile", "file_path", "path")
_PRE_TOOL_SESSION_KEYS = ("session_id", "conversation_id", "conversationId")
_ANTIGRAVITY_COMMAND_KEYS = ("CommandLine", "command")
_ANTIGRAVITY_MCP_TOOL_KEYS = ("ToolName", "toolName")


def parse_host(args: Sequence[str]) -> Host:
    iterator = iter(args)
    for arg in iterator:
        flag, sep, value = arg.partition("=")
        if flag != "--host":
            continue
        raw = value if sep else next(iterator, "")
        host = _HOST_BY_NAME.get(raw)
        if host is None:
            msg = f"未対応のホストです: {raw}"
            raise ValueError(msg)
        return host
    return "claude"


def loads(text: str) -> JsonValue:
    return cast("JsonValue", json.loads(text))


def as_object(value: JsonValue) -> JsonObject | None:
    return value if isinstance(value, dict) else None


def parse_object(text: str) -> JsonObject | None:
    try:
        return as_object(loads(text))
    except ValueError:
        return None


def items(value: JsonValue) -> list[JsonValue]:
    return value if isinstance(value, list) else []


def objects(value: JsonValue) -> list[JsonObject]:
    return [item for item in items(value) if isinstance(item, dict)]


def string(fields: JsonObject, key: str) -> str | None:
    value = fields.get(key)
    return value if isinstance(value, str) else None


def integer(fields: JsonObject, key: str) -> int | None:
    value = fields.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _first_string(value: JsonValue) -> str | None:
    for item in items(value):
        if isinstance(item, str) and item:
            return item
    return None


def _first_string_field(fields: JsonObject, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = string(fields, key)
        if value is not None:
            return value
    return None


def _has_error(value: JsonValue) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def _mcp_arguments(fields: JsonObject) -> JsonObject:
    raw = fields.get("Arguments")
    if raw is None:
        raw = fields.get("arguments")
    if isinstance(raw, str):
        return parse_object(raw) or {}
    return as_object(raw) or {}


@dataclass(frozen=True)
class ToolUseInput:
    cwd: str | None
    file_path: str | None
    command: str | None
    workspace_dir: str | None = None
    has_error: bool = False


def parse_tool_use(text: str) -> ToolUseInput | None:
    payload = parse_object(text)
    if not payload:
        return None
    tool_input = as_object(payload.get("tool_input")) or {}
    tool_call_args = as_object((as_object(payload.get("toolCall")) or {}).get("args")) or {}
    command = tool_input.get("command")
    if isinstance(command, list):
        command = "\n".join(str(part) for part in command)
    file_path = (
        string(tool_input, "file_path")
        or string(payload, "file_path")
        or _first_string_field(tool_call_args, _ANTIGRAVITY_PATH_KEYS)
    )
    workspace_dir = _first_string(payload.get("workspace_roots")) or _first_string(payload.get("workspacePaths"))
    return ToolUseInput(
        cwd=string(payload, "cwd"),
        file_path=file_path,
        command=command if isinstance(command, str) else None,
        workspace_dir=workspace_dir,
        has_error=_has_error(payload.get("error")),
    )


@dataclass(frozen=True)
class PreToolUseInput:
    session_id: str | None
    cwd: str | None
    tool_name: str | None
    command: str | None
    title: str | None
    body: str | None
    workspace_dir: str | None = None
    is_mcp: bool = False
    working_dir: str | None = None


def parse_pre_tool_use(text: str) -> PreToolUseInput | None:
    payload = parse_object(text)
    if not payload:
        return None
    tool_input = as_object(payload.get("tool_input")) or {}
    tool_call = as_object(payload.get("toolCall")) or {}
    tool_call_args = as_object(tool_call.get("args")) or {}
    tool_name = string(payload, "tool_name") or string(tool_call, "name")
    is_mcp = tool_name == "call_mcp_tool"
    if is_mcp:
        tool_name = _first_string_field(tool_call_args, _ANTIGRAVITY_MCP_TOOL_KEYS)
        tool_call_args = _mcp_arguments(tool_call_args)
    working_dir = (
        None
        if is_mcp
        else (
            string(tool_input, "working_directory")
            or string(tool_call_args, "Cwd")
            or string(tool_call_args, "cwd")
            or None
        )
    )
    return PreToolUseInput(
        session_id=_first_string_field(payload, _PRE_TOOL_SESSION_KEYS),
        cwd=string(payload, "cwd"),
        tool_name=tool_name,
        command=string(tool_input, "command") or _first_string_field(tool_call_args, _ANTIGRAVITY_COMMAND_KEYS),
        title=string(tool_input, "title") or string(tool_call_args, "title"),
        body=string(tool_input, "body") or string(tool_call_args, "body"),
        workspace_dir=_first_string(payload.get("workspace_roots")) or _first_string(payload.get("workspacePaths")),
        is_mcp=is_mcp,
        working_dir=working_dir,
    )


@dataclass(frozen=True)
class StopInput:
    last_assistant_message: str | None
    transcript_path: str | None
    stop_hook_active: bool
    loop_count: int = 0
    status: str | None = None
    continuation_active: bool = False
    termination_reason: str | None = None


def parse_stop(text: str) -> StopInput | None:
    payload = parse_object(text)
    if not payload:
        return None
    loop_count = integer(payload, "loop_count")
    return StopInput(
        last_assistant_message=string(payload, "last_assistant_message"),
        transcript_path=string(payload, "transcript_path") or string(payload, "transcriptPath"),
        stop_hook_active=payload.get("stop_hook_active") is True,
        loop_count=loop_count if loop_count is not None else 0,
        status=string(payload, "status"),
        continuation_active=payload.get("continuationActive") is True,
        termination_reason=string(payload, "terminationReason"),
    )


@dataclass(frozen=True)
class TranscriptEntry:
    role: str | None
    texts: tuple[str, ...]


def parse_transcript_line(line: str) -> TranscriptEntry | None:
    entry = parse_object(line)
    if entry is None:
        return None
    entry_type = string(entry, "type") or string(entry, "role")
    if entry_type in {"USER_INPUT", "PLANNER_RESPONSE"}:
        role = "user" if entry_type == "USER_INPUT" else "assistant"
        text = string(entry, "content")
        return TranscriptEntry(role=role, texts=(text,) if text is not None else ())
    content = (as_object(entry.get("message")) or {}).get("content")
    if isinstance(content, str):
        texts: tuple[str, ...] = (content,)
    else:
        texts = tuple(string(block, "text") or "" for block in objects(content) if string(block, "type") == "text")
    return TranscriptEntry(role=entry_type, texts=texts)


class BlockOutput(TypedDict):
    decision: Literal["block"]
    reason: str


class SystemMessageOutput(TypedDict):
    systemMessage: str


class PostToolUseContext(TypedDict):
    hookEventName: Literal["PostToolUse"]
    additionalContext: str


class PostToolUseContextOutput(TypedDict):
    hookSpecificOutput: PostToolUseContext


class PreToolUseContext(TypedDict):
    hookEventName: Literal["PreToolUse"]
    additionalContext: str


class PreToolUseDenial(TypedDict):
    hookEventName: Literal["PreToolUse"]
    permissionDecision: Literal["deny"]
    permissionDecisionReason: str


class PreToolUseOutput(TypedDict):
    hookSpecificOutput: PreToolUseContext | PreToolUseDenial


class SessionStartContext(TypedDict):
    hookEventName: Literal["SessionStart"]
    additionalContext: str


class SessionStartOutput(TypedDict):
    hookSpecificOutput: SessionStartContext


class CursorContextOutput(TypedDict):
    additional_context: str


class CursorFollowupOutput(TypedDict):
    followup_message: str


class CursorPreToolUseDenial(TypedDict):
    permission: Literal["deny"]
    agent_message: str


class AntigravitySystemMessage(TypedDict):
    systemMessage: str


class AntigravityInjectStep(TypedDict):
    systemMessage: AntigravitySystemMessage


class AntigravitySessionStartOutput(TypedDict):
    injectSteps: list[AntigravityInjectStep]


class AntigravityPreToolUseDenial(TypedDict):
    decision: Literal["deny"]
    reason: str


class AntigravityPostToolUseOutput(TypedDict):
    overwriteResult: str


class AntigravityContinueOutput(TypedDict):
    decision: Literal["continue"]
    reason: str


SessionStartPayload: TypeAlias = Union[SessionStartOutput, CursorContextOutput, AntigravitySessionStartOutput]
PreToolUsePayload: TypeAlias = Union[PreToolUseOutput, CursorPreToolUseDenial, AntigravityPreToolUseDenial]
PostToolUsePayload: TypeAlias = Union[
    BlockOutput, PostToolUseContextOutput, CursorContextOutput, AntigravityPostToolUseOutput
]
StopPayload: TypeAlias = Union[BlockOutput, SystemMessageOutput, CursorFollowupOutput, AntigravityContinueOutput]
