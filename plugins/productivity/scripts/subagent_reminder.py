from __future__ import annotations

import json
import os
import sys
from typing import TYPE_CHECKING, Literal, TypedDict

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

Host = Literal["claude", "codex", "cursor", "antigravity"]
DEFAULT_HOST: Host = "claude"
_HOSTS: dict[str, Host] = {
    "claude": "claude",
    "codex": "codex",
    "cursor": "cursor",
    "antigravity": "antigravity",
}


def _reminder(skill: str) -> str:
    return (
        f"スキル `{skill}` は、サブエージェントに任せる条件を定めている。"
        "任せてよい場合は4つに限る。"
        "文脈の肥大で出来が落ちたと測れた場合と、独立した作業を並列に進めたい場合。"
        "ツールの選択や指示の衝突で迷う場合と、評価役を実装者の前提から切り離したい場合。"
        "どれにも当たらなければメインのループで進め、任せた場合は報告の要点を自分で確かめる。"
    )


def _session_start_reminder(skill: str) -> str:
    return (
        f"サブエージェントに任せる前に、スキル `{skill}` を読む。"
        "既定はメインのループで進めることで、スキルが定める4つの条件のどれかに当たるときだけ任せる。"
    )


REMINDER = _reminder("/productivity:subagent-judgment")
SESSION_START_REMINDER = _session_start_reminder("/productivity:subagent-judgment")
GENERIC_REMINDER = _reminder("subagent-judgment")
GENERIC_SESSION_START_REMINDER = _session_start_reminder("subagent-judgment")
_FALSY = frozenset({"0", "false", "no", "off"})


class Context(TypedDict):
    hookEventName: Literal["SessionStart", "PreToolUse"]
    additionalContext: str


class Output(TypedDict):
    hookSpecificOutput: Context


class CursorSessionStartOutput(TypedDict):
    additional_context: str


class CursorPreToolUseOutput(TypedDict):
    permission: Literal["allow"]
    agent_message: str


class AntigravitySystemMessage(TypedDict):
    systemMessage: str


class AntigravityInjectStep(TypedDict):
    systemMessage: AntigravitySystemMessage


class AntigravitySessionStartOutput(TypedDict):
    injectSteps: list[AntigravityInjectStep]


def enabled(env: Mapping[str, str]) -> bool:
    value = env.get("SUBAGENT_JUDGMENT_REMINDER") or env.get("CLAUDE_PLUGIN_OPTION_SUBAGENT_REMINDER") or "true"
    return value.lower() not in _FALSY


def _parse_host(value: str) -> Host:
    host = _HOSTS.get(value)
    if host is None:
        msg = f"未対応のホスト: {value}"
        raise ValueError(msg)
    return host


def parse_args(argv: Sequence[str]) -> tuple[Host, str]:
    host: Host = DEFAULT_HOST
    mode = ""
    args = iter(argv)
    for arg in args:
        if arg == "--host":
            value = next(args, None)
            if value is None:
                msg = "--host にはホスト名を渡す"
                raise ValueError(msg)
            host = _parse_host(value)
        elif arg.startswith("--host="):
            host = _parse_host(arg.removeprefix("--host="))
        else:
            mode = mode or arg
    return host, mode


def _reminder_text(mode: str, host: Host) -> str:
    if host == "claude":
        return SESSION_START_REMINDER if mode == "session-start" else REMINDER
    return GENERIC_SESSION_START_REMINDER if mode == "session-start" else GENERIC_REMINDER


def build_output(
    mode: str,
    host: Host = DEFAULT_HOST,
) -> Output | CursorSessionStartOutput | CursorPreToolUseOutput | AntigravitySessionStartOutput | None:
    # SessionStart は最初の Agent 呼び出しより前に効く。
    # PreToolUse の文脈は呼び出しの結果と一緒に届くので、2 回目の呼び出しから効く。
    text = _reminder_text(mode, host)
    if host in {"claude", "codex"}:
        event: Literal["SessionStart", "PreToolUse"] = "SessionStart" if mode == "session-start" else "PreToolUse"
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
    if host == "cursor":
        if mode == "session-start":
            return {"additional_context": text}
        return {"permission": "allow", "agent_message": text}
    # Antigravity の PreToolUse は文脈を注入できないため、SessionStart のみ出力する。
    if mode == "session-start":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    return None


def run(env: Mapping[str, str], mode: str = "", host: Host = DEFAULT_HOST) -> str:
    if not enabled(env):
        return ""
    output = build_output(mode, host)
    if output is None:
        return ""
    # 標準出力の文字コードが UTF-8 でない環境(Windows の cp1252 など)でも書けるように、ASCII だけで出す。
    return json.dumps(output)


def main() -> Literal[0]:
    host, mode = parse_args(sys.argv[1:])
    _ = sys.stdout.write(run(os.environ, mode, host))
    return 0


if __name__ == "__main__":
    sys.exit(main())
