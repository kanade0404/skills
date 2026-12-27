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
from protocol import parse_host, parse_pre_tool_use
from textlint_runner import (
    SKILL_ROOT,
    Document,
    Message,
    TextlintError,
    choose_file_config,
    for_pull_request,
    lint_documents,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Literal

    from protocol import Host, PreToolUseInput, PreToolUsePayload

# hooks.json の timeout(120 秒)で止められると何も伝えられないので、それより早く検査を打ち切る。
TIME_LIMIT_S = 100.0
SKILL = SKILL_ROOT.parent / "pr-text" / "SKILL.md"

# 評価スクリプト(tools/pr_text_eval)は、次の 4 つの言葉でフックの出力を見分ける。
FOUND = "送ろうとした PR の文面に、textlint の指摘が"
NOT_CHECKED = "PR の文面を textlint で検査できませんでした。"
UNREADABLE = "送られる中身をコマンドから確かに読めず、"
UNREADABLE_DENIED = "検査できないので送信を止めました。"

_NOT_CHECKED = f"{NOT_CHECKED}送信は止めていません。利用者への報告に、textlint は未実施と書いてください。"
_PARTLY_CHECKED = "ほかの検査は、エラーで動きませんでした。"
_RESEND = "残ったのが誤検知だけなら、同じ文面をそのまま再送すれば通ります。残した指摘と理由は、利用者に伝えてください。"
_RESEND_AFTER_WORDS = "使わない言葉を直したあとも残れば、もう一度止めます。" + _RESEND
_HOW_TO_RESEND = (
    "コマンドは何も動いていません。次の形に直して送ってください。\n"
    "1. 題名と本文のファイルは、送信より前の別のコマンドで書き終える。\n"
    "2. 送信だけのコマンドで、本文のファイルは絶対パスを直接書いて渡す(--body-file /tmp/x/body.md、"
    "gh api なら -F body=@/tmp/x/body.md)。\n"
    "3. 題名は、引用符で囲んだ文字のまま書く。\n"
    "題名にもパスにも、変数($T など)、$(...)、--fill を使わないでください。"
    "この形ではどうしても送れないときだけ、同じコマンドをもう一度送ってください。"
    "そのときは検査なしで送られるので、textlint は未実施だと利用者に伝えてください。"
)
_LINK_SPACE = "ja-spacing/ja-space-around-link"
_BARE_URL_END = re.compile(r"(?<!\]\()(?<![<\[])https?://[^\s<>\]]+$")
_BARE_URL_START = re.compile(r"\s+https?://")
_ISSUE = r"(?:(?:[\w.-]+/[\w.-]+)?#\d+|https://github\.com/[\w.-]+/[\w.-]+/(?:issues|pull)/\d+)"
# 「関連: #57」「Closes #12, #13」のように、issue か PR を指すだけの行
_ISSUE_LINE = re.compile(
    r"\s*(?:[^:\uff1a。、#\s][^:\uff1a。、#]{0,19}[:\uff1a]|(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?)\b)?"
    rf"\s*{_ISSUE}(?:(?:\s*[,、]\s*|\s+){_ISSUE})*\s*",
    re.IGNORECASE,
)


def _beside_bare_url(message: Message, line: str) -> bool:
    before = text_before(line, message.column)
    if message.message == "リンクの後にスペースを入れません。":  # column は空白の次の文字を指す
        return _BARE_URL_END.search(before.rstrip()) is not None
    return _BARE_URL_START.match(line, len(before)) is not None


def is_exempt(side: str, text: str, message: Message) -> bool:
    """pr-text スキルの「直さないもの」のうち、機械的に決まる指摘かを答える."""
    line = text.split("\n")[message.line - 1]
    if message.rule_id == "ja-technical-writing/ja-no-mixed-period" and (
        side == TITLE or _ISSUE_LINE.fullmatch(line) is not None
    ):
        return True
    if message.rule_id == _LINK_SPACE and _beside_bare_url(message, line):
        return True
    return in_bot_section(side, text, message)


def digest(submissions: Sequence[Submission]) -> str:
    """同じ文面の再送かを見分ける値。渡し方で変わる改行コードと末尾の改行は無視する."""
    texts = [
        [None if text is None else text.replace("\r\n", "\n").rstrip("\n") for text in (item.title, item.body)]
        for item in submissions
    ]
    return hashlib.sha256(json.dumps(texts).encode()).hexdigest()


def _command_digest(command: str | None) -> str:
    """読めない文面は比べられないので、同じコマンドかで再送を見分ける."""
    return hashlib.sha256(f"unreadable\n{command}".encode(errors="surrogatepass")).hexdigest()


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


def _named_texts(submissions: Sequence[Submission], *, together: bool = False) -> list[tuple[str, str, str]]:
    """かなを含む文面。together なら、題名と本文の片方にかながあれば、漢字だけのもう片方も含める."""
    many = len(submissions) > 1
    return [
        (f"{number} 件目の{side}" if many else side, side, unify_line_breaks(text))
        for number, item in enumerate(submissions, start=1)
        for side, text in ((TITLE, item.title), (BODY, item.body))
        if text is not None and KANA.search(f"{item.title or ''}{item.body or ''}" if together else text)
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
    config = for_pull_request(choose_file_config(project_dir, env))
    report = lint_documents(documents, config=config, env=env, deadline=deadline)
    return [
        _format(name, message)
        for (name, side, text), result in zip(named, report.results)
        for message in result.messages
        if message.severity in REPORTED_SEVERITIES and not is_exempt(side, text, message)
    ]


def find_word_messages(submissions: Sequence[Submission], env: Mapping[str, str], deadline: float) -> list[str]:
    named = _named_texts(submissions, together=True)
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
    parts = [f"{FOUND} {len(words) + len(others)} 件あります。"]
    if words:
        parts.append(f"使わない言葉が {len(words)} 件あります。\n" + "\n".join(words) + f"\n{HOW_TO_FIX}")
    if others:
        head = f"ほかの指摘が {len(others)} 件あります。\n" if words else ""
        parts.append(head + "\n".join(others))
    parts.append(
        f"pr-text スキル({SKILL})の手順で推敲し、指摘を直してください。指摘を消すために内容を削らないでください。"
    )
    return "\n\n".join(parts)


def _unreadable_note(sides: str, *, denied: bool) -> str:
    if denied:
        return (
            f"PR の{sides}は、{UNREADABLE}{UNREADABLE_DENIED}{_HOW_TO_RESEND}"
            f"送る前の推敲と検査は、pr-text スキル({SKILL})の手順に従ってください。"
        )
    return (
        f"PR の{sides}は、{UNREADABLE}textlint で検査できませんでした。"
        f"pr-text スキル({SKILL})で検査したファイルを、書き込みとは別のコマンドで、パスを直接書いて渡してください。"
        "検査していない文面を送ったあとなら、検査してから編集し直してください。かなを含まない文面なら、そのままで構いません。"
    )


def _context(*notes: str, host: Host) -> str:
    if host == "antigravity":
        return ""
    text = "\n\n".join(note for note in notes if note)
    output: PreToolUsePayload = (
        {"permission": "allow", "agent_message": text}
        if host == "cursor"
        else {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text}}
    )
    return json.dumps(output, ensure_ascii=False)


def _deny(*notes: str, host: Host) -> str:
    text = "\n\n".join(note for note in notes if note)
    output: PreToolUsePayload
    if host == "cursor":
        output = {"permission": "deny", "agent_message": text}
    elif host == "antigravity":
        output = {"decision": "deny", "reason": text}
    else:
        output = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": text,
            }
        }
    return json.dumps(output, ensure_ascii=False)


def _project_dir(tool_use: PreToolUseInput, env: Mapping[str, str], host: Host) -> Path:
    if host == "cursor":
        return Path(env.get("CURSOR_PROJECT_DIR") or tool_use.workspace_dir or tool_use.cwd or Path.cwd())
    if host == "antigravity":
        return Path(tool_use.cwd or tool_use.workspace_dir or Path.cwd())
    if host == "codex":
        return Path(tool_use.cwd or Path.cwd())
    return Path(env.get("CLAUDE_PROJECT_DIR") or tool_use.cwd or Path.cwd())


def _check(
    tool_use: PreToolUseInput,
    submissions: Sequence[Submission],
    mode: str,
    env: Mapping[str, str],
    *,
    host: Host,
) -> str:
    session_id = tool_use.session_id
    sides = "と".join(side for side in (TITLE, BODY) if any(side in item.unreadable for item in submissions))

    def stop_once(key: str) -> bool:
        # 記録できなければ再送を見分けられず、二度と送れなくなるので、止めない。
        return session_id is not None and not already_denied(session_id, key, env) and remember(session_id, key, env)

    key = digest(submissions)
    resent = session_id is not None and already_denied(session_id, key, env)
    findings = inspect(submissions, _project_dir(tool_use, env, host), env, resent=resent)
    described = _describe(findings) if findings.words or findings.others else ""
    errors = "\n".join(findings.errors)
    failure = f"{_PARTLY_CHECKED if described else _NOT_CHECKED}\n{errors}" if errors else ""
    if mode != "warn":
        resendable = bool(findings.others) and stop_once(key)
        # textlint が動かないなら、読める形で送り直させても検査できないので、読めないことだけでは止めない。
        blind = bool(sides) and not errors and stop_once(_command_digest(tool_use.command))
        if findings.words or resendable or blind:
            # 読めない側があれば、同じ文面の再送ではなく、読める形での送り直しを求める。
            resend = "" if not resendable or blind else _RESEND_AFTER_WORDS if findings.words else _RESEND
            return _deny(described, resend, failure, _unreadable_note(sides, denied=blind) if sides else "", host=host)
    note = _unreadable_note(sides, denied=False) if sides else ""
    return _context(described, failure, note, host=host) if described or failure or note else ""


def run(stdin_text: str, env: Mapping[str, str], host: Host = "claude") -> str:
    mode = env.get("TEXTLINT_PR_MODE") or env.get("CLAUDE_PLUGIN_OPTION_PR_MODE") or "block"
    tool_use = parse_pre_tool_use(stdin_text)
    if mode == "off" or (mode == "warn" and host == "antigravity") or tool_use is None:
        return ""
    submissions = find_submissions(tool_use, env.get("HOME") or str(Path.home()))
    return _check(tool_use, submissions, mode, env, host=host) if submissions else ""


def main() -> Literal[0]:
    # textlint が動かないことも文脈で伝えるので、標準エラーには何も書かない。
    _ = sys.stdout.write(run(sys.stdin.read(), os.environ, host=parse_host(sys.argv[1:])))
    return 0


if __name__ == "__main__":
    # フックごと止められたときも、別のセッションで動く bun を残さない。
    for received in (signal.SIGHUP, signal.SIGTERM):
        if signal.getsignal(received) is signal.SIG_DFL:
            _ = signal.signal(received, signal.default_int_handler)
    sys.exit(main())
