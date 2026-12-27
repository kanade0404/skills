from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence

MAX_BUDGET = 9_900
MIN_BUDGET = 3_000
TOKENS_PER_UNIT = 16
MIN_CAP = 160
ROOT = ""
UNKNOWN = "?"
PRE_COMPACT = """\
要約では、ユーザーの発言に加えて、次の内容を省かずに残す。

- 決めたことと、その理由
- 試した方法と退けた案、それぞれをやめた理由
- ファイルやコマンドの出力から分かった正確な値、識別子、パス、エラーの文面。丸めたり言い換えたりせず、そのまま書く
- 確かめたことと、まだ確かめていないことの区別。確かめたものには、何で確かめたかを添える
- 今の状態(終わった作業、途中の作業、変更したファイル)と、次にやること
- 前の compact の要約にある項目のうち、今も有効なもの。内容を変えずに引き継ぐ

確かでないことは推測で埋めず、不確かだと明記する。"""
HEADER = """\
# compact をまたぐ引き継ぎ: ユーザーの発言の原文

このセッションでユーザーが述べた内容を、要約ではなく元の記録から、時刻の順にそのまま抜き出した。

- 要約と食い違うときは、この原文を優先する。
- 原文どうしが食い違うときは、後の発言を優先する。
- すでに終わった依頼も含む。進み具合は要約で確かめ、済んだ作業をやり直さない。
- 制約と禁止は、ユーザーが取り消すまで有効である。"""

_FALSY = frozenset({"0", "false", "no", "off"})
_FLAGS = ("isCompactSummary", "isMeta", "isSidechain")
_MARKERS = (b'"uuid"', b'"user"', b'"queued_command"')
_HARNESS_PREFIXES = (
    "<local-command-",
    "<task-notification>",
    "<bash-input>",
    "<bash-stdout>",
    "<bash-stderr>",
    "[Request interrupted by user",
)
_COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_COMMAND_ARGS = re.compile(r"<command-args>(.*)</command-args>", re.DOTALL)

Kind = Literal["発言", "質問への回答", "ツールを拒否した理由"]


@dataclass(frozen=True)
class Statement:
    kind: Kind
    line: int
    text: str
    uuid: str


def as_dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def as_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def as_int(value: object) -> int:
    return value if isinstance(value, int) else 0


def parse(raw: bytes) -> dict[str, object]:
    try:
        return as_dict(cast("object", json.loads(raw)))
    except (ValueError, RecursionError):
        return {}


def enabled(env: Mapping[str, str]) -> bool:
    value = env.get("COMPACT_HANDOFF") or env.get("CLAUDE_PLUGIN_OPTION_COMPACT_HANDOFF") or "true"
    return value.lower() not in _FALSY


def spoken(raw: str) -> str:
    text = raw.strip()
    if text.startswith(_HARNESS_PREFIXES):
        return ""
    name = _COMMAND_NAME.search(text) if text.startswith("<command-") else None
    if name is None:
        return text
    args = _COMMAND_ARGS.search(text)
    task = args.group(1).strip() if args else ""
    return f"{name.group(1).strip()} {task}" if task else ""


def message_text(content: object) -> str:
    if isinstance(content, str):
        return spoken(content)
    parts: list[str] = []
    for block in map(as_dict, as_list(content)):
        if block.get("type") == "text":
            parts.append(spoken(as_text(block.get("text"))))
        elif block.get("type") == "image":
            parts.append("[画像]")
    return "\n".join(part for part in parts if part)


def answers_text(result: dict[str, object]) -> str:
    if not isinstance(result.get("questions"), list):
        return ""
    answers = as_dict(result.get("answers"))
    annotations = as_dict(result.get("annotations"))
    parts: list[str] = []
    for question in dict.fromkeys([*answers, *annotations]):
        answer = as_text(answers.get(question))
        notes = as_text(as_dict(annotations.get(question)).get("notes"))
        said = [f"{label}: {value}" for label, value in (("回答", answer), ("補足", notes)) if value]
        if said:
            parts.append("\n".join([f"質問: {question}", *said]))
    return "\n".join(parts)


def rejection_text(record: dict[str, object]) -> str:
    return as_text(record.get("userFeedback")).strip() if record.get("toolDenialKind") == "user-rejected" else ""


def question_ids(record: dict[str, object]) -> Iterator[str]:
    if record.get("type") == "assistant":
        for block in map(as_dict, as_list(as_dict(record.get("message")).get("content"))):
            if block.get("type") == "tool_use" and block.get("name") == "AskUserQuestion":
                yield as_text(block.get("id"))


def from_user(source: dict[str, object]) -> bool:
    kind = as_dict(source.get("origin")).get("kind")
    return (kind is None or kind == "human") and not any(source.get(flag) is True for flag in _FLAGS)


def said_in(record: dict[str, object], questions: Container[str]) -> Iterator[tuple[Kind, str]]:
    if not from_user(record):
        return
    if record.get("type") == "attachment":
        attachment = as_dict(record.get("attachment"))
        is_prompt = attachment.get("type") == "queued_command" and attachment.get("commandMode") == "prompt"
        if is_prompt and from_user(attachment):
            yield "発言", message_text(attachment.get("prompt"))
    elif record.get("type") == "user":
        content = as_dict(record.get("message")).get("content")
        results = [as_text(block.get("tool_use_id")) for block in map(as_dict, as_list(content))]
        if any(result in questions for result in results if result):
            yield "質問への回答", answers_text(as_dict(record.get("toolUseResult")))
        yield "ツールを拒否した理由", rejection_text(record)
        yield "発言", message_text(content)


@dataclass(frozen=True)
class History:
    statements: list[Statement]
    context_tokens: int


def context_tokens(record: dict[str, object]) -> int:
    if record.get("type") != "assistant" or record.get("isSidechain") is True:
        return 0
    usage = as_dict(as_dict(record.get("message")).get("usage"))
    return sum(
        as_int(usage.get(key)) for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )


def parent_of(record: dict[str, object]) -> str:
    parent = as_text(record.get("parentUuid")) or as_text(record.get("logicalParentUuid"))
    return parent or (UNKNOWN if record.get("type") == "system" else ROOT)


def active_branch(leaf: str, parents: Mapping[str, str]) -> frozenset[str]:
    active: set[str] = set()
    while leaf in parents and leaf not in active:
        active.add(leaf)
        leaf = parents[leaf]
    return frozenset(active | {leaf} if leaf == ROOT else active)


def without_undone(
    statements: Iterable[Statement], prompts: Container[str], parents: Mapping[str, str], leaf: str
) -> Iterator[Statement]:
    undone = dict.fromkeys(active_branch(leaf, parents), False)
    unknown: set[str] = set()
    for statement in statements:
        path: dict[str, None] = {}
        uuid = statement.uuid
        while uuid in parents and uuid not in undone and uuid not in path:
            path[uuid] = None
            uuid = parents[uuid]
        if uuid not in undone or uuid in unknown:
            unknown.update(path)
        cancelled = undone.get(uuid, False)
        for node in reversed(list(path)):
            cancelled = cancelled or (node in prompts and node not in unknown)
            undone[node] = cancelled
        if not undone.get(statement.uuid, False):
            yield statement


def read_history(lines: Iterable[bytes]) -> History:
    statements: list[Statement] = []
    prompts: set[str] = set()
    questions: set[str] = set()
    parents: dict[str, str] = {}
    leaf = ""
    tokens = 0
    for number, line in enumerate(lines, 1):
        if not any(marker in line for marker in _MARKERS):
            continue
        record = parse(line)
        uuid = as_text(record.get("uuid"))
        tokens = context_tokens(record) or tokens
        if uuid and record.get("isSidechain") is not True:
            parents[uuid] = parent_of(record)
            leaf = uuid
        questions.update(question_ids(record))
        for kind, raw in said_in(record, questions):
            if raw:
                text = raw.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
                statements.append(Statement(kind, number, text, uuid))
                if kind == "発言":
                    prompts.add(uuid)
    latest: dict[str, Statement] = {}
    for statement in without_undone(statements, prompts, parents, leaf):
        _ = latest.pop(statement.text, None)
        latest[statement.text] = statement
    return History(list(latest.values()), tokens)


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def shrink(statement: Statement, cap: int) -> str:
    raw = statement.text.encode("utf-16-le")
    total = len(raw) // 2
    if total <= cap:
        return statement.text

    def marker(omitted: int) -> str:
        return f"[…{omitted}字を省略、全文は{statement.line}行目…]"

    half = (cap - units(marker(total))) // 2 * 2
    head = raw[:half].decode("utf-16-le", "ignore")
    tail = raw[-half:].decode("utf-16-le", "ignore")
    return f"{head}{marker(total - units(head) - units(tail))}{tail}"


def render(statements: Sequence[Statement], transcript: str, newest: int, cap: int) -> str:
    split = len(statements) - newest
    dropped = statements[1:split]

    def entry(statement: Statement) -> str:
        return f"[{statement.line}行目 {statement.kind}]\n{shrink(statement, cap)}"

    gap = (
        [f"({dropped[0].line}行目から{dropped[-1].line}行目までの{len(dropped)}件は、入りきらないので省いた)"]
        if dropped
        else []
    )
    footer = (
        f"元の記録: {transcript}\n"
        "要約に無い値、理由、結果が要るときは、推測せずにこのファイルを検索する。"
        "大きいので全体は読まず、grep で絞り込む。行番号はこのファイルの行を指す。"
    )
    return "\n\n".join([HEADER, entry(statements[0]), *gap, *map(entry, statements[split:]), footer])


def largest(low: int, high: int, fits: Callable[[int], bool]) -> int:
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low


def budget_for(tokens: int) -> int:
    return max(MIN_BUDGET, min(MAX_BUDGET, tokens // TOKENS_PER_UNIT)) if tokens else MAX_BUDGET


def compose(history: History, transcript: str) -> str:
    statements = history.statements
    budget = budget_for(history.context_tokens)

    def fits(newest: int, cap: int) -> bool:
        return units(render(statements, transcript, newest, cap)) <= budget

    if not fits(0, MIN_CAP):
        return ""
    newest = largest(0, len(statements) - 1, lambda count: fits(count, MIN_CAP))
    cap = largest(MIN_CAP, budget, lambda size: fits(newest, size))
    return render(statements, transcript, newest, cap)


def session_start(payload: bytes) -> str:
    transcript = as_text(parse(payload).get("transcript_path"))
    try:
        with Path(transcript).open("rb") as lines:
            history = read_history(lines)
    except (OSError, ValueError):
        return ""
    context = compose(history, transcript) if history.statements else ""
    if not context:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}})


def main() -> Literal[0]:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if not enabled(os.environ):
        return 0
    if mode == "pre-compact":
        _ = sys.stdout.buffer.write(PRE_COMPACT.encode())
    elif mode == "session-start":
        _ = sys.stdout.write(session_start(sys.stdin.buffer.read()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
