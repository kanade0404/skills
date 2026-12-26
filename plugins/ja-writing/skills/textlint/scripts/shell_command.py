"""シェルのコマンドを、実行せずに読むための構文解析.

PR の送信を見分けるのに要る範囲だけを扱う。変数やグロブのように、実行しないと値が決まらない部分は None にする。
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Union

if TYPE_CHECKING:
    from typing_extensions import TypeAlias


@dataclass(frozen=True)
class Substitution:
    commands: tuple[Command, ...]


# None は、値が決まらない部分。
Part: TypeAlias = Union[str, Substitution, None]
Word: TypeAlias = "tuple[Part, ...]"


@dataclass
class Redirect:
    operator: str
    target: Word  # ヒアドキュメントでは本文
    descriptor: str  # つなぎ替えるファイル記述子の番号


@dataclass
class Command:
    group: tuple[int, ...]  # 入っているサブシェルの番号
    words: list[Word] = field(default_factory=list)
    redirects: list[Redirect] = field(default_factory=list)
    operator: str = ""  # 直前のコマンドとのつなぎ方。最初のコマンドでは空


@dataclass
class _Heredoc:
    redirect: Redirect
    delimiter: str
    quoted: bool
    strip_tabs: bool


class ShellSyntaxError(Exception):
    pass


_SEPARATOR = re.compile(r"&&|\|\||\|&|;;|[;|]|&(?!>)")
_REDIRECT = re.compile(r"(?:\d*(?:<<<|<<-|<<|<>|<&|<(?!\()|>>|>\||>&|>(?!\())|&>>|&>)")
_BLANK = re.compile(r"(?:[ \t\r]|\\\n)+")
_COMMENT = re.compile(r"#[^\n]*")
_BRACE_EXPANSION = re.compile(r"\{[^\s{}]*(?:,|\.\.)[^\s{}]*\}")
_TEST_BRACKET = re.compile(r"\[\[?(?=\s)")
_VARIABLE = re.compile(r"\$(?:\w+|[@*#?$!-])", re.ASCII)
_ANSI_QUOTE = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
_ANSI_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_ANSI_VALUES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"'}
_BACKTICK = re.compile(r"`((?:[^`\\]|\\.)*)`", re.DOTALL)
_BACKTICK_ESCAPE = re.compile(r"\\([`$\\])")
_WORD_END = frozenset(" \t\r\n;&|()")
PIPES = frozenset({"|", "|&"})
_CONTINUED = frozenset({"&&", "||", *PIPES})  # あとに改行があっても、次のコマンドにつながる演算子


def _merge(parts: list[Part]) -> Word:
    merged: list[Part] = []
    for part in parts:
        last = merged[-1] if merged else None
        if isinstance(part, str) and isinstance(last, str):
            merged[-1] = last + part
        elif part != "":  # ruff: ignore[compare-to-empty-string] - None(値が決まらない部分)は残す
            merged.append(part)
    return tuple(merged)


class _Parser:
    def __init__(self, text: str, home: str) -> None:
        self._text: str = text
        self._home: str = home
        self._pos: int = 0

    def _peek(self, length: int = 1) -> str:
        return self._text[self._pos : self._pos + length]

    def _take(self, pattern: re.Pattern[str]) -> re.Match[str] | None:
        match = pattern.match(self._text, self._pos)
        if match is not None:
            self._pos = match.end()
        return match

    def _until(self, end: str) -> str:
        found = self._text.find(end, self._pos)
        if found < 0:
            msg = f"{end} で閉じていません"
            raise ShellSyntaxError(msg)
        taken = self._text[self._pos : found]
        self._pos = found + len(end)
        return taken

    def script(self, *, nested: bool) -> tuple[Command, ...]:
        """コマンドの並びを読む。nested なら、対応する閉じ括弧まで読む."""
        group: tuple[int, ...] = ()
        commands = [Command(group)]
        heredocs: list[_Heredoc] = []
        while True:
            _ = self._take(_BLANK)
            _ = self._take(_COMMENT)
            char = operator = self._peek()
            if not char or (char == ")" and nested and not group):
                break
            if char == ")":
                self._pos += 1
                group = group[:-1]
            elif char == "(":
                self._pos += 1
                group = (*group, len(commands))
                operator = commands[-1].operator
            elif char == "\n":
                self._pos += 1
                self._read_heredocs(heredocs)
                pending = commands[-1]
                if pending.operator in _CONTINUED and not pending.words and not pending.redirects:
                    continue
            elif (separator := self._take(_SEPARATOR)) is not None:
                operator = separator.group()
            else:
                self._read_token(commands[-1], heredocs)
                continue
            commands.append(Command(group, operator=operator))
        self._pos += len(char)
        if heredocs or (nested and not char):
            msg = "コマンドが途中で終わっています"
            raise ShellSyntaxError(msg)
        return tuple(command for command in commands if command.words or command.redirects)

    def _read_token(self, command: Command, heredocs: list[_Heredoc]) -> None:
        operator = self._take(_REDIRECT)
        if operator is None:
            command.words.append(self._word())
        else:
            command.redirects.append(self._redirect(operator.group(), heredocs))

    def _redirect(self, numbered: str, heredocs: list[_Heredoc]) -> Redirect:
        operator = numbered.lstrip(string.digits)
        descriptor = numbered[: -len(operator)] or ("0" if operator.startswith("<") else "1")
        _ = self._take(_BLANK)
        start = self._pos
        redirect = Redirect(operator, self._word(), descriptor)
        if operator in {"<<", "<<-"}:
            raw = self._text[start : self._pos]
            delimiter = "".join(part for part in redirect.target if isinstance(part, str))
            heredocs.append(_Heredoc(redirect, delimiter, any(c in raw for c in "'\"\\"), operator == "<<-"))
        return redirect

    def _read_heredocs(self, heredocs: list[_Heredoc]) -> None:
        for heredoc in heredocs:
            lines: list[str] = []
            while True:
                if self._pos >= len(self._text):
                    msg = f"ヒアドキュメントが {heredoc.delimiter} で閉じていません"
                    raise ShellSyntaxError(msg)
                line, newline, _rest = self._text[self._pos :].partition("\n")
                self._pos += len(line) + len(newline)
                line = line.lstrip("\t") if heredoc.strip_tabs else line
                if line == heredoc.delimiter:
                    break
                lines.append(line + newline)
            text = "".join(lines)
            heredoc.redirect.target = (
                _merge([text]) if heredoc.quoted else _merge(_Parser(text, self._home).expansion(""))
            )
        heredocs.clear()

    def _word(self) -> Word:
        parts: list[Part] = []
        start = self._pos
        while (char := self._peek()) and char not in _WORD_END:
            if char in "<>":
                if self._peek(2)[1:] != "(":
                    break
                self._pos += 2
                parts.extend((Substitution(self.script(nested=True)), None))
            elif char == "\\":
                parts.append(self._peek(2)[1:].replace("\n", ""))
                self._pos += 2
            elif char == "'":
                self._pos += 1
                parts.append(self._until("'"))
            elif char == '"' or self._peek(2) == '$"':
                self._pos += 1 if char == '"' else 2
                parts.extend(self.expansion('"'))
            elif (quoted := self._take(_ANSI_QUOTE)) is not None:
                known = all(escape[1] in _ANSI_VALUES for escape in _ANSI_ESCAPE.finditer(quoted.group(1)))
                parts.append(_ANSI_ESCAPE.sub(_ansi_value, quoted.group(1)) if known else None)
            elif char in "$`":
                parts.append(self._dollar_or_backtick())
            else:
                parts.append(self._plain(char, at_start=self._pos == start))
        if self._pos == start:
            msg = f"語を読めません: {self._peek(10)}"
            raise ShellSyntaxError(msg)
        return _merge(parts)

    def _plain(self, char: str, *, at_start: bool) -> Part:
        if at_start and (bracket := self._take(_TEST_BRACKET)) is not None:
            return bracket.group()
        if self._take(_BRACE_EXPANSION) is not None:
            return None
        self._pos += 1
        if char in "*?[":
            return None
        if char == "~" and at_start:
            following = self._peek()
            return self._home if not following or following == "/" or following in _WORD_END else None
        return char

    def expansion(self, end: str) -> list[Part]:
        """二重引用符の中身を読む。end が空なら、引用符のないヒアドキュメントの本文として終わりまで読む."""
        parts: list[Part] = []
        escapable = f"$`\\{end}"
        while (char := self._peek()) != end:
            if not char:
                msg = f"{end} で閉じていません"
                raise ShellSyntaxError(msg)
            if char == "\\":
                following = self._peek(2)[1:]
                parts.append("" if following == "\n" else following if following in escapable else char + following)
                self._pos += 2
            elif char in "$`":
                parts.append(self._dollar_or_backtick())
            else:
                parts.append(char)
                self._pos += 1
        self._pos += 1
        return parts

    def _dollar_or_backtick(self) -> Part:
        if (backtick := self._take(_BACKTICK)) is not None:
            inner = _BACKTICK_ESCAPE.sub(r"\1", backtick.group(1))
            return Substitution(_Parser(inner, self._home).script(nested=False))
        if self._take(_VARIABLE) is not None:
            return None
        if self._peek(3) == "$((":
            self._skip_balanced("(", ")")
            return None
        if self._peek(2) == "${":
            self._skip_balanced("{", "}")
            return None
        if self._peek(2) == "$(":
            self._pos += 2
            return Substitution(self.script(nested=True))
        if self._peek() == "`":
            msg = "` で閉じていません"
            raise ShellSyntaxError(msg)
        self._pos += 1
        return "$"

    def _skip_balanced(self, opening: str, closing: str) -> None:
        self._pos += 1
        depth = 0
        while True:
            char = self._peek()
            if not char:
                msg = f"{closing} で閉じていません"
                raise ShellSyntaxError(msg)
            self._pos += 1
            depth += (char == opening) - (char == closing)
            if depth == 0:
                return


def _ansi_value(match: re.Match[str]) -> str:
    return _ANSI_VALUES[match.group(1)]


def parse(text: str, home: str) -> tuple[Command, ...]:
    return _Parser(text, home).script(nested=False)


def leading_text(word: Word) -> str:
    first = word[0] if word else None
    return first if isinstance(first, str) else ""


def drop_prefix(word: Word, length: int) -> Word:
    rest = leading_text(word)[length:]
    return (rest, *word[1:]) if rest else word[1:]
