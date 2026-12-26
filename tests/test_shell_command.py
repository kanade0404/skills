from __future__ import annotations

import pytest

from shell_command import Command, ShellSyntaxError, Substitution, drop_prefix, leading_text, parse


def words(text: str) -> list[object]:
    return [word for command in parse(text, "/home/me") for word in command.words]


class TestWords:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("a  b\tc", [("a",), ("b",), ("c",)]),
            ("a \\\n b", [("a",), ("b",)]),
            ("a\\ b\\\nc", [("a bc",)]),
            ("'a $b \"c\"'", [('a $b "c"',)]),
            ("''", [()]),
            ('"a \\"b\\" \\$c \\d \\\ne"', [('a "b" $c \\d e',)]),
            ('$"a"', [("a",)]),
            ("$'a\\n\\'b\\''", [("a\n'b'",)]),
            ("$'\\x41'", [(None,)]),
            ('"$a"b', [(None, "b")]),
            ("a$", [("a$",)]),
            ("$日本", [("$日本",)]),
            ("${a:-{b}}c", [(None, "c")]),
            ("$((1 + (2)))c", [(None, "c")]),
            ("*.md a?b x[1]", [(None, ".md"), ("a", None, "b"), ("x", None, "1]")]),
            ("{a,b} {owner} {1..3}", [(None,), ("{owner}",), (None,)]),
            ("[ [[ ]]", [("[",), ("[[",), ("]]",)]),
            ("a<b", [("a",)]),
            ("~ ~/a ~me a~", [("/home/me",), ("/home/me/a",), (None, "me"), ("a~",)]),
            ("a # b\nc a#b", [("a",), ("c",), ("a#b",)]),
        ],
    )
    def test_parts(self, text: str, expected: list[object]) -> None:
        assert words(text) == expected

    @pytest.mark.parametrize("text", ["$(cat 'a)')", "`cat 'a)'`", '"$(cat "a)")"'])
    def test_substitution(self, text: str) -> None:
        assert words(text) == [(Substitution((Command((), [("cat",), ("a)",)]),)),)]

    def test_backtick_escape(self) -> None:
        assert words("`a \\`b\\` \\$c \\d`") == [
            (Substitution((Command((), [("a",), (Substitution((Command((), [("b",)]),)),), (None,), ("d",)]),)),)
        ]

    def test_process_substitution(self) -> None:
        assert words("<(a) x>(b)") == [
            (Substitution((Command((), [("a",)]),)), None),
            ("x", Substitution((Command((), [("b",)]),)), None),
        ]

    @pytest.mark.parametrize(
        "text",
        ["'a", '"a', "`a", "$(a", "${a", "$((1)", "cat <<EOF\na", "cat <<EOF", "$(cat <<EOF)", "a > ;", "<(a"],
    )
    def test_unfinished(self, text: str) -> None:
        with pytest.raises(ShellSyntaxError):
            _ = parse(text, "/")


class TestCommands:
    def test_separators(self) -> None:
        commands = parse("a && b || c | d |& e & f; g ;; h\ni", "/")
        assert [command.words for command in commands] == [[(name,)] for name in "abcdefghi"]

    def test_operators(self) -> None:
        commands = parse("a &&\nb || (c; d)\ne |\n\nf & g", "/")
        assert [command.operator for command in commands] == ["", "&&", "||", ";", "\n", "|", "&"]

    def test_groups(self) -> None:
        groups = [command.group for command in parse("a; (b; (c); d); (e); f) g", "/")]
        assert [len(group) for group in groups] == [0, 1, 2, 1, 1, 0, 0]
        assert groups[2][:1] == groups[1] == groups[3] != groups[4]

    def test_redirects(self) -> None:
        (command,) = parse("a 2>&1 >b >> c <d &>e 1<>f >|g 12", "/")
        assert [(item.descriptor, item.operator, item.target) for item in command.redirects] == [
            ("2", ">&", ("1",)),
            ("1", ">", ("b",)),
            ("1", ">>", ("c",)),
            ("0", "<", ("d",)),
            ("1", "&>", ("e",)),
            ("1", "<>", ("f",)),
            ("1", ">|", ("g",)),
        ]
        assert command.words == [("a",), ("12",)]

    def test_heredocs(self) -> None:
        text = 'a <<\'A\' <<-B <<"C"\n$x\nA\n\t\\$y "$z" \\"\n\tB\nC\nb <<< w'
        first, second = parse(text, "/")
        assert [item.target for item in first.redirects] == [("$x\n",), ('$y "', None, '" \\"\n'), ()]
        assert second.words == [("b",)]
        assert [(item.operator, item.target) for item in second.redirects] == [("<<<", ("w",))]


def test_prefix() -> None:
    assert leading_text(("ab", None)) == "ab"
    assert not leading_text((None, "ab"))
    assert not leading_text(())
    assert drop_prefix(("ab", None), 1) == ("b", None)
    assert drop_prefix(("ab", None), 2) == (None,)
