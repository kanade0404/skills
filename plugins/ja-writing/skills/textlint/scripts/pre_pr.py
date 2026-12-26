from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from post_edit import KANA, REPORTED_SEVERITIES
from pr_submission import BODY, TITLE, Submission, find_submissions
from pr_words import HOW_TO_FIX, find_words, in_bot_section, text_before, unify_line_breaks
from protocol import PreToolUseInput, PreToolUseOutput, parse_pre_tool_use
from textlint_runner import SKILL_ROOT, Document, Message, TextlintError, choose_file_config, lint_documents

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Literal

# hooks.json の timeout(120 秒)で止められると何も伝えられないので、それより早く検査を打ち切る。
TIME_LIMIT_S = 100.0
SKILL = SKILL_ROOT.parent / "pr-text" / "SKILL.md"

_NOT_CHECKED = (
    "PR の文面を textlint で検査できませんでした。送信は止めていません。"
    "利用者への報告に、textlint は未実施と書いてください。"
)
_PARTLY_CHECKED = "ほかの検査は、エラーで動きませんでした。"
_RESEND = "残ったのが誤検知だけなら、同じ文面をそのまま再送すれば通ります。残した指摘と理由は、利用者に伝えてください。"
_RESEND_AFTER_WORDS = "使わない言葉を直したあとも残れば、もう一度止めます。" + _RESEND
_SPACE_AFTER_LINK = ("ja-spacing/ja-space-around-link", "リンクの後にスペースを入れません。")
_BARE_URL_END = re.compile(r"(?<!\]\()(?<![<\[])https?://[^\s<>\]]+$")


def _follows_bare_url(line: str, column: int) -> bool:
    # column は空白の次の文字を指す。
    return _BARE_URL_END.search(text_before(line, column).rstrip()) is not None


def is_exempt(side: str, text: str, message: Message) -> bool:
    """pr-text スキルの「直さないもの」のうち、機械的に決まる指摘かを答える."""
    if side == TITLE and message.rule_id == "ja-technical-writing/ja-no-mixed-period":
        return True
    lines = text.split("\n")
    if (message.rule_id, message.message) == _SPACE_AFTER_LINK:
        return _follows_bare_url(lines[message.line - 1], message.column)
    return in_bot_section(side, text, message)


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
        (f"{number} 件目の{side}" if many else side, side, unify_line_breaks(text))
        for number, item in enumerate(submissions, start=1)
        for side, text in ((TITLE, item.title), (BODY, item.body))
        if text is not None and KANA.search(text)
    ]


def _format(name: str, message: Message) -> str:
    return f"{name}:{message.line}:{message.column} [{message.rule_id}] {message.message}"


def find_messages(
    submissions: Sequence[Submission], project_dir: Path, env: Mapping[str, str], deadline: float
) -> list[str]:
    named = _named_texts(submissions)
    if not named:
        return []
    documents = [Document(f"{name}.md", text) for name, _side, text in named]
    report = lint_documents(documents, config=choose_file_config(project_dir, env), env=env, deadline=deadline)
    return [
        _format(name, message)
        for (name, side, text), result in zip(named, report.results)
        for message in result.messages
        if message.severity in REPORTED_SEVERITIES and not is_exempt(side, text, message)
    ]


def find_word_messages(submissions: Sequence[Submission], env: Mapping[str, str], deadline: float) -> list[str]:
    named = _named_texts(submissions)
    found = find_words([(side, text) for _name, side, text in named], env, deadline)
    return [_format(name, message) for (name, _side, _text), messages in zip(named, found) for message in messages]


@dataclass(frozen=True)
class Findings:
    words: tuple[str, ...]  # 辞書の言葉。再送でも通さない
    others: tuple[str, ...]
    errors: tuple[str, ...]


def _attempt(check: Callable[[], list[str]]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        return tuple(check()), ()
    except (TextlintError, OSError) as error:
        return (), (str(error),)


def inspect(submissions: Sequence[Submission], project_dir: Path, env: Mapping[str, str], *, resent: bool) -> Findings:
    """辞書とほかのルールを別々に動かす。片方が動かなくても、もう片方の指摘は返す."""
    deadline = time.monotonic() + TIME_LIMIT_S
    words, word_errors = _attempt(lambda: find_word_messages(submissions, env, deadline))
    if resent:
        return Findings(words, (), word_errors)
    others, other_errors = _attempt(lambda: find_messages(submissions, project_dir, env, deadline))
    return Findings(words, others, tuple(dict.fromkeys((*word_errors, *other_errors))))


def _describe(findings: Findings) -> str:
    words, others = findings.words, findings.others
    parts = [f"送ろうとした PR の文面に、textlint の指摘が {len(words) + len(others)} 件あります。"]
    if words:
        parts.append(f"使わない言葉が {len(words)} 件あります。\n" + "\n".join(words) + f"\n{HOW_TO_FIX}")
    if others:
        head = f"ほかの指摘が {len(others)} 件あります。\n" if words else ""
        parts.append(head + "\n".join(others))
    parts.append(
        f"pr-text スキル({SKILL})の手順で推敲し、指摘を直してください。指摘を消すために内容を削らないでください。"
    )
    return "\n\n".join(parts)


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
    session_id = tool_use.session_id
    key = digest(submissions)
    resent = session_id is not None and already_denied(session_id, key, env)
    findings = inspect(submissions, _project_dir(tool_use, env), env, resent=resent)
    errors = "\n".join(findings.errors)
    if not findings.words and not findings.others:
        failure = f"{_NOT_CHECKED}\n{errors}" if errors else ""
        return _context(failure, note) if failure or note else ""
    failure = f"{_PARTLY_CHECKED}\n{errors}" if errors else ""
    if mode == "warn":
        return _context(_describe(findings), failure, note)
    # 記録できなければ再送を見分けられず、誤検知だけの文面を送れなくなるので、辞書のほかの指摘だけなら止めずに伝える。
    resendable = bool(findings.others) and session_id is not None and remember(session_id, key, env)
    if not findings.words and not resendable:
        return _context(_describe(findings), failure, note)
    resend = "" if not resendable else _RESEND_AFTER_WORDS if findings.words else _RESEND
    return _deny(_describe(findings), resend, failure, note)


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
    # フックごと止められたときも、別のセッションで動く bun を残さない。
    for received in (signal.SIGHUP, signal.SIGTERM):
        if signal.getsignal(received) is signal.SIG_DFL:
            _ = signal.signal(received, signal.default_int_handler)
    sys.exit(main())
