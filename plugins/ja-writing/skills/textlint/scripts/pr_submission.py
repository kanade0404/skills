"""ツールの呼び出しから、GitHub に送る PR の題名と本文を取り出す.

コマンドは読むだけで、実行しない。送られる中身を確かに読めないときは、読めないことを結果に残す。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISDIR
from typing import TYPE_CHECKING

from protocol import parse_object, string
from shell_command import PIPES, Command, ShellSyntaxError, Substitution, drop_prefix, leading_text, parse

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from protocol import PreToolUseInput
    from shell_command import Word

TITLE = "題名"
BODY = "本文"

_MCP_TOOL = re.compile(r"(?:MCP:|mcp__.+__|mcp_[^_].*_)(?:create|update)_pull_request")
_PR_MCP_TOOLS = frozenset({"create_pull_request", "update_pull_request"})
_SHELL_TOOLS = frozenset({"Bash", "Shell", "run_command"})
_MENTIONS_GH = re.compile(r"\bgh\b")
_MENTIONS_PR = re.compile(r"\bpr\b|/pulls\b")
_SUBMITS = re.compile(r"\bgh\b.*?(?:\bpr\s+(?:create|new|edit)\b|\bapi\b.*?/pulls\b)", re.DOTALL)
# コマンドの前に付く変数の代入と、timeout の秒数
_BEFORE_COMMAND = re.compile(r"\w+\+?=|\d+[smhd]?$", re.ASCII)
_PULLS = re.compile(r"(?:https://api\.github\.com)?/?repos/(?:[^/]+/[^/]+|\0)/pulls(?P<number>/[^/?]+)?/?(?:\?.*)?")
_WRITES = frozenset({">", ">>", ">|", "&>", "&>>", "<>"})
_DUPLICATE = re.compile(r"\d+-?|-", re.ASCII)  # >& の右がこの形なら、ファイルではなく記述子を指す
_PLACEHOLDER = re.compile(r"\{(?:owner|repo|branch)\}")  # gh api が -F の値の中で置き換える
_READS = frozenset({"<", "<<", "<<-", "<<<"})
_PREFIXES = frozenset({
    *("if", "then", "elif", "else", "do", "while", "until", "!", "{", "time"),
    *("command", "env", "exec", "nohup", "sudo", "timeout"),
})
# 本文を書く順番が、コマンドに現れる順番と変わりうる構文。for や case は _HARMLESS にないので、ここに書かなくてよい。
_LOOPS = frozenset({"while", "until"})
_BRANCH_ENDS = frozenset({"elif", "else", "fi"})
_IN_SUBSHELL = PIPES | {"&"}  # 前後のコマンドをサブシェルで動かす演算子
_ENDS_LIST = frozenset({"", "\n", ";", ";;", ")", "&"})
# ファイルを書き換えないコマンド。これ以外のコマンドのあとでは、ファイルの中身を信じない。
_HARMLESS = frozenset({
    *("cat", "echo", "printf", "true", "false", ":", "test", "[", "[[", "ls", "pwd", "head", "tail", "grep", "rg"),
    *("wc", "diff", "cmp", "jq", "date", "sleep", "mkdir", "export", "set", "which", "}", "fi"),
})
_HARMLESS_GIT = frozenset({"add", "commit", "push", "fetch", "status", "log", "diff", "show", "branch", "rev-parse"})
_HARMLESS_GH = frozenset({"pr", "auth", "issue"})
_CHECKERS = ("/textlint/scripts/lint.py", "/yomiyasu/scripts/yomiyasu_check.py")

_PR_FLAGS = {
    "a": "assignee",
    "B": "base",
    "b": "body",
    "F": "body-file",
    "H": "head",
    "l": "label",
    "m": "milestone",
    "p": "project",
    "r": "reviewer",
    "R": "repo",
    "T": "template",
    "t": "title",
}
_PR_LONG_FLAGS = frozenset({
    *_PR_FLAGS.values(),
    *(f"{verb}-{name}" for verb in ("add", "remove") for name in ("assignee", "label", "project", "reviewer")),
    "recover",
})
_API_FLAGS = {
    "F": "field",
    "f": "raw-field",
    "H": "header",
    "p": "preview",
    "q": "jq",
    "t": "template",
    "X": "method",
}
_API_LONG_FLAGS = frozenset({*_API_FLAGS.values(), "cache", "hostname", "input"})


@dataclass(frozen=True)
class Submission:
    title: str | None = None
    body: str | None = None
    unreadable: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Arguments:
    positional: tuple[Word, ...]
    flags: tuple[tuple[str, Word], ...]

    def last(self, name: str) -> Word | None:
        return next((value for flag, value in reversed(self.flags) if flag == name), None)


def _parse_arguments(words: Sequence[Word], short: Mapping[str, str], long: frozenset[str]) -> _Arguments:
    """Gh のフラグの書き方(-t x、-tx、-dt x、--title x、--title=x)で引数を分ける.

    Returns:
        フラグでない引数と、フラグの名前と値の組。値を取らないフラグの値は空にする。
    """
    positional: list[Word] = []
    flags: list[tuple[str, Word]] = []
    remaining = iter(words)
    for word in remaining:
        lead = leading_text(word)
        if lead.startswith("--"):
            name, equals, _value = lead[2:].partition("=")
            if equals:
                flags.append((name, drop_prefix(word, len(name) + 3)))
            else:
                flags.append((name, next(remaining, ()) if name in long else ()))
        elif lead.startswith("-") and lead != "-":
            for index, letter in enumerate(lead[1:], start=2):
                if letter in short:
                    value = drop_prefix(word, index)
                    if leading_text(value).startswith("="):
                        value = drop_prefix(value, 1)
                    flags.append((short[letter], value or next(remaining, ())))
                    break
                flags.append((letter, ()))
        else:
            positional.append(word)
    return _Arguments(tuple(positional), tuple(flags))


def _is_directory(path: Path) -> bool:
    try:
        return S_ISDIR(path.stat().st_mode)
    except OSError:  # ない場所、長すぎる名前、権限のない場所など
        return False


def _program(name: str | None) -> str | None:
    return name.rpartition("/")[2] if name else None


class _Shell:
    def __init__(self, cwd: Path, home: str) -> None:
        self.submissions: list[Submission] = []
        self._home: str = home
        self._cwd: Path | None = cwd
        self._cwd_group: tuple[int, ...] = ()
        self._cwd_lost_by: frozenset[str] = frozenset()  # 次に来たら、cd の結果を信じられなくなる演算子
        self._cwd_before_branch: list[Path | None] = []
        self._written: set[Path] = set()
        self._files_trusted: bool = True

    def run(self, commands: Sequence[Command]) -> None:
        for command in commands:
            self._follow(command)
            for word in (*command.words, *(redirect.target for redirect in command.redirects)):
                for part in word:
                    if isinstance(part, Substitution):
                        before = self._cwd, self._cwd_group, self._cwd_lost_by
                        self._cwd_group, self._cwd_lost_by = (), frozenset()
                        self.run(part.commands)
                        self._cwd, self._cwd_group, self._cwd_lost_by = before
            self._visit(command)

    def _follow(self, command: Command) -> None:
        """前の cd が動いたとは限らない位置に来たら、今のディレクトリを分からないことにする."""
        if command.group[: len(self._cwd_group)] != self._cwd_group or command.operator in self._cwd_lost_by:
            self._cwd = None
            self._cwd_group = ()
        self._cwd_lost_by = frozenset() if command.operator in _ENDS_LIST else self._cwd_lost_by - PIPES

    def _follow_branch(self, name: str | None) -> None:
        """If の片方だけで cd したあとは、今のディレクトリを分からないことにする."""
        if name == "if":
            self._cwd_before_branch.append(self._cwd)
        elif name in _BRANCH_ENDS and [self._cwd] != self._cwd_before_branch[-1:]:
            self._cwd = None
            self._cwd_before_branch[-1:] = [None]  # あとの枝で元に戻っても、信じない
        if name == "fi":
            del self._cwd_before_branch[-1:]

    def _visit(self, command: Command) -> None:
        # シェルはコマンドを始める前に出力先のファイルを空にするので、先に数える。
        for redirect in command.redirects:
            target = self._resolve(redirect.target)
            if redirect.operator in _WRITES or (redirect.operator == ">&" and not _DUPLICATE.fullmatch(target or "")):
                self._write(target)
        words = list(command.words)
        while words:
            name = self._resolve(words[0])
            if name is not None and name.startswith("-"):  # sudo -u me gh のように、前のコマンドに付くオプション
                start = next((index for index, word in enumerate(words) if _program(self._resolve(word)) == "gh"), 0)
                if start:
                    del words[:start]
                    self._files_trusted = False  # env -C のように、ディレクトリを変えるオプションもある
                    continue
            if name in _LOOPS:
                self._files_trusted = False
            self._follow_branch(name)
            if name not in _PREFIXES and _BEFORE_COMMAND.match(leading_text(words[0])) is None:
                self._execute(command, name, words[1:])
                return
            _ = words.pop(0)

    def _execute(self, command: Command, name: str | None, arguments: list[Word]) -> None:
        program = _program(name)
        if program == "gh":
            self._gh(command, arguments)
        elif program == "cd":
            self._cd(command, arguments)
        elif not self._harmless(program, arguments):
            self._files_trusted = False

    def _harmless(self, program: str | None, arguments: list[Word]) -> bool:
        values = [self._resolve(word) for word in arguments]
        if program == "git":
            writes = any(value is None or value.startswith("--output") for value in values)
            return not writes and next(iter(values), None) in _HARMLESS_GIT
        if program in {"python3", "python"}:
            script = next((value for value in values if value is None or not value.startswith("-")), None)
            return script is not None and script.endswith(_CHECKERS) and "--fix" not in values
        return program in _HARMLESS

    def _cd(self, command: Command, arguments: list[Word]) -> None:
        target = self._resolve(arguments[0]) if len(arguments) == 1 else None
        joined = None if target is None else self._path(target)
        # シェルの cd は、シンボリックリンクをたどる前の名前で .. を解く。
        path = None if joined is None else Path(os.path.normpath(joined))
        certain = command.operator not in {"||", *PIPES}
        self._cwd = path if certain and path is not None and _is_directory(path) else None
        self._cwd_group = command.group
        self._cwd_lost_by = _IN_SUBSHELL | ({"||", *_ENDS_LIST} if command.operator == "&&" else set())

    def _path(self, name: str) -> Path | None:
        path = Path(name)
        if path.is_absolute():
            return path
        return None if self._cwd is None else self._cwd / path

    def _write(self, name: str | None) -> None:
        path = None if name is None else self._path(name)
        if path is None:
            self._files_trusted = False
        else:
            self._written.add(path.resolve())

    def _read(self, name: str) -> str | None:
        path = self._path(name)
        if not self._files_trusted or path is None:
            return None
        try:
            # /dev/stdin や名前付きパイプは、読むと中身が変わるか、書き手を待って止まる。
            readable = path.is_file() and path.resolve() not in self._written
            return path.read_text(encoding="utf-8") if readable else None
        except (OSError, ValueError):  # 長すぎる名前、UTF-8 でない中身など
            return None

    def _stdin(self, command: Command) -> str | None:
        redirect = next((item for item in reversed(command.redirects) if item.descriptor == "0"), None)
        value = None if redirect is None else self._resolve(redirect.target)
        if redirect is None or value is None or redirect.operator not in _READS:
            return None
        if redirect.operator == "<":
            return self._read(value)
        return f"{value}\n" if redirect.operator == "<<<" else value

    def _read_input(self, command: Command, word: Word) -> str | None:
        name = self._resolve(word)
        if name is None:
            return None
        return self._stdin(command) if name == "-" else self._read(name)

    def _resolve(self, word: Word) -> str | None:
        values: list[str] = []
        for part in word:
            value = self._cat(part.commands) if isinstance(part, Substitution) else part
            if value is None:
                return None
            values.append(value)
        return "".join(values)

    def _cat(self, commands: tuple[Command, ...]) -> str | None:
        """$(cat ファイル)、$(< ファイル)、$(cat <<'EOF' ...) の値を求める。それ以外は None を返す."""
        if len(commands) != 1:
            return None
        command = commands[0]
        words = [self._resolve(word) for word in command.words]
        if any(redirect.operator not in _READS for redirect in command.redirects) or words[:1] not in ([], ["cat"]):
            return None
        names = [name for name in words[1:] if name != "--"] or ["-"]
        values = [
            None
            if name is None or (name.startswith("-") and name != "-")
            else self._stdin(command)
            if name == "-"
            else self._read(name)
            for name in names
        ]
        known = [value for value in values if value is not None]
        return "".join(known).rstrip("\n") if len(known) == len(values) else None

    def _gh(self, command: Command, words: list[Word]) -> None:
        if words and self._resolve(words[0]) == "api":
            self._api(command, _parse_arguments(words[1:], _API_FLAGS, _API_LONG_FLAGS))
            return
        arguments = _parse_arguments(words, _PR_FLAGS, _PR_LONG_FLAGS)
        subcommand = [self._resolve(word) for word in arguments.positional[:2]]
        if subcommand in (["pr", "create"], ["pr", "new"], ["pr", "edit"]):
            self._pr(command, arguments, creates=subcommand[1] != "edit")
        elif next(iter(subcommand), None) not in _HARMLESS_GH or subcommand[1:] == ["checkout"]:
            self._files_trusted = False

    def _pr(self, command: Command, arguments: _Arguments, *, creates: bool) -> None:
        title, body, body_file = (arguments.last(name) for name in ("title", "body", "body-file"))
        sides: dict[str, str | None] = {}
        if title is not None:
            sides[TITLE] = self._resolve(title)
        if body_file is not None:
            sides[BODY] = self._read_input(command, body_file)
        elif body is not None:
            sides[BODY] = self._resolve(body)
        # コミットから作る文面と、変数に入れて渡した引数は、ここからは見えない。
        others = arguments.positional[2:]
        hidden = any(self._resolve(word) is None for word in others)
        if creates:
            hidden = hidden or any(name == "f" or name.startswith("fill") for name, _value in arguments.flags)
        elif len(others) == 1 and arguments.flags:
            hidden = False  # gh pr edit $N --add-label bug のような、PR の番号
        self._add(sides, hidden=hidden)

    def _api(self, command: Command, arguments: _Arguments) -> None:
        endpoint = arguments.positional[0] if arguments.positional else ()
        pulls = _PULLS.fullmatch("".join(part if isinstance(part, str) else "\0" for part in endpoint))
        fields = [(name, value) for name, value in arguments.flags if name in {"field", "raw-field"}]
        source = arguments.last("input")
        method = arguments.last("method")
        verb = ("POST" if fields or source is not None else "GET") if method is None else self._resolve(method)
        if pulls is None or (verb or "PATCH").upper() not in {"POST", "PATCH"}:
            return
        if source is None:
            self._api_fields(command, fields)
            return
        payload = parse_object(self._read_input(command, source) or "")
        values = {} if payload is None else {TITLE: string(payload, "title"), BODY: string(payload, "body")}
        self._add({side: value for side, value in values.items() if value is not None}, hidden=payload is None)

    def _api_fields(self, command: Command, fields: list[tuple[str, Word]]) -> None:
        sides: dict[str, str | None] = {}
        hidden = False
        for name, word in fields:
            key, equals, _value = leading_text(word).partition("=")
            hidden = hidden or not equals
            side = {"title": TITLE, "body": BODY}.get(key)
            if side is not None and equals:
                value = self._resolve(drop_prefix(word, len(key) + 1))
                is_file = name == "field" and value is not None and value.startswith("@")
                if name == "field" and not is_file and _PLACEHOLDER.search(value or "") is not None:
                    value = None
                sides[side] = self._read_input(command, drop_prefix(word, len(key) + 2)) if is_file else value
        self._add(sides, hidden=hidden)

    def _add(self, sides: Mapping[str, str | None], *, hidden: bool) -> None:
        unreadable = tuple(
            side for side in (TITLE, BODY) if (side in sides and sides[side] is None) or (hidden and side not in sides)
        )
        if sides or unreadable:
            self.submissions.append(Submission(sides.get(TITLE), sides.get(BODY), unreadable))


def from_command(text: str, cwd: Path, home: str) -> list[Submission]:
    if _MENTIONS_GH.search(text) is None or _MENTIONS_PR.search(text) is None:
        return []
    shell = _Shell(cwd, home)
    try:
        shell.run(parse(text, home))
    except ShellSyntaxError:
        return [Submission(unreadable=(TITLE, BODY))] if _SUBMITS.search(text) else []
    return shell.submissions


def _is_pr_mcp_tool(tool_use: PreToolUseInput) -> bool:
    name = tool_use.tool_name or ""
    if tool_use.is_mcp and name in _PR_MCP_TOOLS:
        return True
    return _MCP_TOOL.fullmatch(name) is not None


def _shell_cwd(tool_use: PreToolUseInput) -> Path:
    base = Path(tool_use.cwd or tool_use.workspace_dir or Path.cwd())
    return base / tool_use.working_dir if tool_use.working_dir else base


def find_submissions(tool_use: PreToolUseInput, home: str) -> list[Submission]:
    if not tool_use.is_mcp and tool_use.tool_name in _SHELL_TOOLS:
        return from_command(tool_use.command or "", _shell_cwd(tool_use), home)
    if _is_pr_mcp_tool(tool_use) and (tool_use.title or tool_use.body):
        return [Submission(tool_use.title, tool_use.body)]
    return []
