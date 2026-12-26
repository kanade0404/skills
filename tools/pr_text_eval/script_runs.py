"""Bash のコマンドを読み、textlint と yomiyasu のスクリプトを動かすか、pr-text の SKILL.md を読むものかを見分ける.

コマンドは実行しない。動かすと読み取れたものと、名前は出てくるが動かすかを読み取れないものを分けて返す。
"""

from __future__ import annotations

import itertools
import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING

from pr_submission import from_command
from shell_command import Command, ShellSyntaxError, Substitution, parse

if TYPE_CHECKING:
    from collections.abc import Sequence

    from shell_command import Word

_SCRIPTS = {"lint.py": "textlint", "yomiyasu_check.py": "yomiyasu", "yomiyasu_lint.py": "yomiyasu"}
_MENTION = re.compile(rf"(?<![\w-])(?:{'|'.join(map(re.escape, _SCRIPTS))})\b")
SKILL_FILE = re.compile(r"(?:^|/)pr-text/SKILL\.md$")
_VIEWERS = frozenset({"cat", "head", "tail", "less", "more", "nl", "bat"})
_UNKNOWN = "\0"  # 値の決まらない部分
# 構文解析は変数の名前を捨てるので、先に私用領域の文字で囲んだ名前に置き換えておく。
_VARIABLE = re.compile(r"(?<!\\)\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})", re.ASCII)
_MARKED = re.compile(r"\ue000(\w+)\ue001")
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(.*)", re.ASCII | re.DOTALL)
_PYTHON = re.compile(r"python[\d.]*")
_SHELLS = frozenset({"bash", "sh", "zsh", "dash"})
_KEYWORDS = frozenset({"if", "then", "elif", "else", "do", "while", "until", "!", "{", "time"})
_DECLARATIONS = frozenset({"export", "local", "readonly", "declare"})
_WRAPPERS = frozenset({
    *("command", "env", "exec", "nohup", "sudo", "timeout", "nice", "stdbuf", "setsid", "xargs", "uv", "find"),
})
# 引数にスクリプトの名前があっても、動かさずに文字として扱うコマンド
_TEXT_COMMANDS = frozenset({"echo", "printf", "cat", "ls", "head", "tail", "grep", "rg", "git", "gh", "which", "type"})
_PYTHON_VALUES = ("-W", "-X")  # 値を取る python のオプション
_PYTHON_INFORMATION = frozenset({"-V", "--version", "-h", "--help"})
_CODE_OPTION = re.compile(r"-[A-Za-z]*[cm]")
_SHELL_CODE_OPTION = re.compile(r"-[A-Za-z]*c")


def _base(name: str) -> str:
    """パスの最後の名前。値の決まらない部分が残るなら、どの名前とも一致しない文字列になる."""
    return name.rpartition("/")[2]


def _is_python(name: str) -> bool:
    return _PYTHON.fullmatch(_base(name)) is not None


class _Reader:
    def __init__(self) -> None:
        self.ran: set[str] = set()
        self.ran_after_send: set[str] = set()
        self._sent: bool = False
        self.unclear: bool = False
        self._variables: dict[str, tuple[str, ...]] = {}

    def _add(self, name: str) -> None:
        (self.ran_after_send if self._sent else self.ran).add(name)

    def read(self, text: str) -> None:
        try:
            commands = parse(_VARIABLE.sub("\ue000\\1\\2\ue001", text), "~")
        except ShellSyntaxError:
            self.unclear = True
            return
        self._visit_all(commands)

    def _visit_all(self, commands: Sequence[Command]) -> None:
        for command in commands:
            targets = [redirect.target for redirect in command.redirects]
            for part in itertools.chain.from_iterable((*command.words, *targets)):
                if isinstance(part, Substitution):
                    self._visit_all(part.commands)
            # for で回す変数は複数の値を持つので、値の組み合わせごとに読む。
            words = [_flatten(word) for word in command.words]
            stdin = [
                _flatten(redirect.target) for redirect in command.redirects if redirect.operator in {"<<", "<<-", "<<<"}
            ]
            names = sorted({match[1] for text in (*words, *stdin) for match in _MARKED.finditer(text)})
            for values in itertools.product(*(self._variables.get(name, (_UNKNOWN,)) for name in names)):
                known = dict(zip(names, values))
                self._run([_expand(word, known) for word in words], [_expand(text, known) for text in stdin])

    def _run(self, words: list[str], stdin: list[str]) -> None:
        """1 つのコマンドを、前に付く予約語、代入、ほかのコマンドを順に外しながら読む."""
        while words:
            program, *arguments = words
            name = _base(program)
            assignment = _ASSIGNMENT.fullmatch(program)
            if assignment is not None:
                self._variables[assignment[1]] = (assignment[2],)
            elif " " in program:  # コマンド全体を入れた変数
                arguments = [*program.split(), *arguments]
            elif name in _WRAPPERS:
                arguments = self._unwrap(name, arguments)
            elif name not in _KEYWORDS | _DECLARATIONS:
                self._execute(name, arguments, stdin)
                return
            words = arguments

    def _unwrap(self, name: str, arguments: list[str]) -> list[str]:
        """Env や timeout のオプションとその値を飛ばし、中で動かすコマンドから後ろを返す."""
        if name == "command" and arguments[:1] in (["-v"], ["-V"]):
            return []
        if name == "find":
            arguments = arguments[arguments.index("-exec") + 1 :] if "-exec" in arguments else []
        inner = list(itertools.dropwhile(lambda word: not _is_program(word), arguments))
        if name == "uv" and not inner:
            script = next((word for word in arguments if word != "run" and not word.startswith("-")), "")
            if _base(script) in _SCRIPTS:
                self._add(_SCRIPTS[_base(script)])
            self.unclear = True  # uv run ruff check lint.py のように、ほかのコマンドの引数かもしれない
        return inner

    def _execute(self, name: str, arguments: list[str], stdin: list[str]) -> None:
        if _is_python(name):
            self._python(arguments)
        elif name in _SHELLS:
            self._shell(arguments, stdin)
        elif name in _VIEWERS or (name == "sed" and "-n" in arguments):
            if any(SKILL_FILE.search(word) for word in arguments):
                self._add("pr_text")
        elif name == "gh":
            self._sent = self._sent or _sends_text(arguments)
        elif name == "eval":
            self.read(" ".join(arguments))
        elif name in {"source", "."}:
            self.unclear = True
        elif name == "for" and arguments[1:2] == ["in"]:
            self._variables[arguments[0]] = tuple(value for word in arguments[2:] for value in word.split())
        elif name not in _TEXT_COMMANDS and (_UNKNOWN in name or any(map(_is_python, arguments))):
            self.unclear = True

    def _python(self, arguments: list[str]) -> None:
        # スクリプトのパスを入れた変数には、引数も一緒に入っていることがある。
        words = iter([
            value for word in arguments for value in ([word] if _base(word) in _SCRIPTS else word.split() or [word])
        ])
        for word in words:
            if word in _PYTHON_INFORMATION:
                return
            if word.startswith(_PYTHON_VALUES):
                _ = next(words, None) if word in _PYTHON_VALUES else None
            elif word == "-" or _CODE_OPTION.fullmatch(word):
                break
            elif not word.startswith("-"):
                name = _base(word)
                if name in _SCRIPTS:
                    self._add(_SCRIPTS[name])
                self.unclear = self.unclear or _UNKNOWN in name
                return
        self.unclear = True  # -c、-m、標準入力のコード

    def _shell(self, arguments: list[str], stdin: list[str]) -> None:
        code = next((index for index, word in enumerate(arguments) if _SHELL_CODE_OPTION.fullmatch(word)), None)
        if code is not None:
            self.read("".join(arguments[code + 1 : code + 2]))
        elif stdin and all(word.startswith("-") for word in arguments):
            self.read(stdin[-1])
        else:
            self.unclear = True  # ファイルかパイプから読むコード


def _sends_text(arguments: list[str]) -> bool:
    """Gh の引数が、PR の題名か本文を送るか。送るかを読み取れない引数も、送るとみなす."""
    # 値の決まらない部分は、フックの読み取りでも値が決まらないように、変数に戻す。
    quoted = " ".join(shlex.quote(word).replace(_UNKNOWN, "'\"$_\"'") for word in arguments)
    return bool(from_command(f"gh {quoted}", Path("/"), "/"))


def _is_program(word: str) -> bool:
    name = _base("".join(word.split()[:1]))
    return _is_python(name) or name in _SHELLS | _TEXT_COMMANDS


def _flatten(word: Word) -> str:
    return "".join(part if isinstance(part, str) else _UNKNOWN for part in word)


def _expand(text: str, known: dict[str, str]) -> str:
    return _MARKED.sub(lambda match: known[match[1]], text)


def find_checkers(command: str) -> tuple[set[str], set[str], set[str]]:
    """コマンドが動かす検査と、pr-text の SKILL.md の表示を探す.

    Returns:
        動かすか表示すると読み取れたもの、同じコマンドの中で PR を送ったあとに初めて動くもの、
        スクリプトの名前は出てくるが、動かすかを読み取れない検査。
    """
    mentioned = {_SCRIPTS[match[0]] for match in _MENTION.finditer(command)}
    reader = _Reader()
    reader.read(command)
    late = reader.ran_after_send - reader.ran
    return reader.ran, late, mentioned - reader.ran if reader.unclear else set()
