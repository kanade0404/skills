from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from post_edit import KANA, REPORTED_SEVERITIES
from pr_submission import BODY, TITLE, Submission, find_submissions
from protocol import PreToolUseInput, PreToolUseOutput, parse_pre_tool_use
from textlint_runner import SKILL_ROOT, Document, Message, TextlintError, choose_file_config, lint_documents

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Literal

SKILL = SKILL_ROOT.parent / "pr-text" / "SKILL.md"

_NOT_CHECKED = (
    "PR の文面を textlint で検査できませんでした。送信は止めていません。"
    "利用者への報告に、textlint は未実施と書いてください。"
)
_RESEND = "残ったのが誤検知だけなら、同じ文面をそのまま再送すれば通ります。残した指摘と理由は、利用者に伝えてください。"
_SPACE_AFTER_LINK = ("ja-spacing/ja-space-around-link", "リンクの後にスペースを入れません。")
_BARE_URL_END = re.compile(r"(?<!\]\()(?<![<\[])https?://[^\s<>\]]+$")
# CodeRabbit が PR の本文に書き足す部分
BOT_SECTION = re.compile(
    r"<!-- This is an auto-generated comment: .*?(?:<!-- end of auto-generated comment: .*?-->|\Z)", re.DOTALL
)


def _follows_bare_url(line: str, column: int) -> bool:
    # column は UTF-16 の単位で 1 から数え、空白の次の文字を指す。
    before = line.encode("utf-16-le")[: (column - 1) * 2].decode("utf-16-le", errors="ignore")
    return _BARE_URL_END.search(before.rstrip()) is not None


def is_exempt(side: str, text: str, message: Message) -> bool:
    """pr-text スキルの「直さないもの」のうち、機械的に決まる指摘かを答える."""
    if side == TITLE and message.rule_id == "ja-technical-writing/ja-no-mixed-period":
        return True
    lines = text.split("\n")
    if (message.rule_id, message.message) == _SPACE_AFTER_LINK:
        return _follows_bare_url(lines[message.line - 1], message.column)
    return any(
        text.count("\n", 0, section.start()) < message.line <= text.count("\n", 0, section.end()) + 1
        for section in BOT_SECTION.finditer(text)
    )


def digest(submissions: Sequence[Submission]) -> str:
    """同じ文面の再送かを見分ける値。渡し方で変わる改行コードと末尾の改行は無視する."""
    texts = [
        [None if text is None else text.replace("\r\n", "\n").rstrip("\n") for text in (item.title, item.body)]
        for item in submissions
    ]
    return hashlib.sha256(json.dumps(texts).encode()).hexdigest()


def _record_path(session_id: str, env: Mapping[str, str]) -> Path:
    cache = Path(env.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "ja-writing-pr-text" / hashlib.sha256(session_id.encode()).hexdigest()


def already_denied(session_id: str, key: str, env: Mapping[str, str]) -> bool:
    try:
        return key in _record_path(session_id, env).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False


def remember(session_id: str, key: str, env: Mapping[str, str]) -> bool:
    path = _record_path(session_id, env)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            _ = stream.write(f"{key}\n")
    except OSError:
        return False
    return True


def _named_texts(submissions: Sequence[Submission]) -> list[tuple[str, str, str]]:
    many = len(submissions) > 1
    return [
        (f"{number} 件目の{side}" if many else side, side, text)
        for number, item in enumerate(submissions, start=1)
        for side, text in ((TITLE, item.title), (BODY, item.body))
        if text is not None and KANA.search(text)
    ]


def find_messages(submissions: Sequence[Submission], project_dir: Path, env: Mapping[str, str]) -> list[str]:
    named = _named_texts(submissions)
    if not named:
        return []
    documents = [Document(f"{name}.md", text) for name, _side, text in named]
    report = lint_documents(documents, config=choose_file_config(project_dir, env), env=env)
    return [
        f"{name}:{message.line}:{message.column} [{message.rule_id}] {message.message}"
        for (name, side, text), result in zip(named, report.results)
        for message in result.messages
        if message.severity in REPORTED_SEVERITIES and not is_exempt(side, text, message)
    ]


def _describe(lines: Sequence[str]) -> str:
    return (
        f"送ろうとした PR の文面に、textlint の指摘が {len(lines)} 件あります。\n"
        + "\n".join(lines)
        + f"\n\npr-text スキル({SKILL})の手順で推敲し、指摘を直してください。"
        "指摘を消すために内容を削らないでください。"
    )


def _unreadable_note(submissions: Sequence[Submission]) -> str:
    sides = [side for side in (TITLE, BODY) if any(side in item.unreadable for item in submissions)]
    if not sides:
        return ""
    return (
        f"PR の{'と'.join(sides)}は、送られる中身をコマンドから確かに読めず、textlint で検査できませんでした。"
        f"pr-text スキル({SKILL})で検査したファイルを、書き込みとは別のコマンドで、パスを直接書いて渡してください。"
        "検査していない文面を送ったあとなら、検査してから編集し直してください。かなを含まない文面なら、そのままで構いません。"
    )


def _context(*notes: str) -> str:
    output: PreToolUseOutput = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": "\n\n".join(note for note in notes if note),
        }
    }
    return json.dumps(output, ensure_ascii=False)


def _deny(*notes: str) -> str:
    output: PreToolUseOutput = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "\n\n".join(note for note in notes if note),
        }
    }
    return json.dumps(output, ensure_ascii=False)


def _project_dir(tool_use: PreToolUseInput, env: Mapping[str, str]) -> Path:
    return Path(env.get("CLAUDE_PROJECT_DIR") or tool_use.cwd or Path.cwd())


def _check(tool_use: PreToolUseInput, submissions: Sequence[Submission], mode: str, env: Mapping[str, str]) -> str:
    note = _unreadable_note(submissions)
    passing = _context(note) if note else ""
    session_id = tool_use.session_id
    key = digest(submissions)
    if session_id is not None and already_denied(session_id, key, env):
        return passing
    try:
        lines = find_messages(submissions, _project_dir(tool_use, env), env)
    except (TextlintError, OSError) as error:
        return _context(f"{_NOT_CHECKED}\n{error}", note)
    if not lines:
        return passing
    # 記録できなければ再送を見分けられず、誤検知だけの文面を送れなくなるので、止めずに伝える。
    if mode == "warn" or session_id is None or not remember(session_id, key, env):
        return _context(_describe(lines), note)
    return _deny(_describe(lines), _RESEND, note)


def run(stdin_text: str, env: Mapping[str, str]) -> str:
    mode = env.get("TEXTLINT_PR_MODE") or env.get("CLAUDE_PLUGIN_OPTION_PR_MODE") or "block"
    tool_use = parse_pre_tool_use(stdin_text)
    if mode == "off" or tool_use is None:
        return ""
    submissions = find_submissions(tool_use, env.get("HOME") or str(Path.home()))
    return _check(tool_use, submissions, mode, env) if submissions else ""


def main() -> Literal[0]:
    # textlint が動かないことも文脈で伝えるので、標準エラーには何も書かない。
    _ = sys.stdout.write(run(sys.stdin.read(), os.environ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
