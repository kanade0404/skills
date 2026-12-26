from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pr_submission import BODY, TITLE
from pr_words import find_words
from textlint_runner import PR_WORDS, Document, TextlintError, lint_words

if TYPE_CHECKING:
    from pathlib import Path


def positions(side: str, text: str, env: dict[str, str]) -> list[tuple[int, int]]:
    (messages,) = find_words([(side, text)], env)
    assert {message.message for message in messages} <= {"写し => 同梱・取り込み"}
    return [(message.line, message.column) for message in messages]


def test_nothing_to_check() -> None:
    assert find_words([], {}) == []


def test_broken_specs_are_an_error(tmp_path: Path, real_env: dict[str, str]) -> None:
    """辞書の specs は読み込むたびに確かめられるので、同梱の辞書が読めれば正例と負例も通っている."""
    text = PR_WORDS.read_text(encoding="utf-8")
    path = tmp_path / "words.yml"
    _ = path.write_text(text.replace("from: 写真と青写真", "from: 写し"), encoding="utf-8")
    assert lint_words([Document("a.md", "写し")], dictionary=PR_WORDS, env=real_env).results[0].messages
    with pytest.raises(TextlintError, match="spec failed"):
        _ = lint_words([Document("a.md", "写し")], dictionary=path, env=real_env)


@pytest.mark.parametrize(
    "text",
    [
        "定義の写しを置く。",
        "## 写しの更新",
        "*写し*を置く。",
        "**写し**を置く。",
        "[写し](https://example.com/a)を置く。",
        "[a](https://example.com/a)の写しを置く。",
        "| 写し |\n| --- |\n| a |",
        "<details><summary>写しの一覧</summary>\n\n本文。\n\n</details>",
        "写しを置く。prh:disable",
        "<!-- textlint-disable -->\n\n写しを置く。\n\n<!-- textlint-enable -->",
        "<!-- textlint-disable prh -->\n\n写し\n\n<!-- textlint-enable prh -->\n\n写しを置く。",
        "写しまで、写しには、写しなど、写しだけ、写しもある。",
    ],
)
def test_finds(text: str, real_env: dict[str, str]) -> None:
    assert positions(BODY, text, real_env)


@pytest.mark.parametrize(
    "text",
    [
        "`写し`を置く。",
        "```\n写し\n```",
        "> 写しを置く。",
        "<!-- 写し -->",
        "https://example.com/写し を見る。",
        "[a](https://example.com/写し)を見る。",
        "<summary><code>写し🎉</code></summary>",
        "<!-- textlint-disable prh -->\n\n住民票の写し\n\n<!-- textlint-enable prh -->",
        "住民票の<!-- textlint-disable prh -->写し<!-- textlint-enable prh -->を出す。",
        (
            "<!-- This is an auto-generated comment: release notes -->\n\n写し\n\n"
            "<!-- end of auto-generated comment: release notes -->"
        ),
    ],
)
def test_leaves(text: str, real_env: dict[str, str]) -> None:
    assert positions(BODY, text, real_env) == []


BOT = "<!-- This is an auto-generated comment: x -->写し<!-- end of auto-generated comment: x -->"


def test_bot_section_shares_a_line(real_env: dict[str, str]) -> None:
    assert positions(BODY, f"🎉写し {BOT}", real_env) == [(1, 3)]
    assert positions(BODY, f"a {BOT}写し", real_env) == [(1, len(BOT) + 3)]


def test_folding_tag_keeps_positions(real_env: dict[str, str]) -> None:
    text = '<summary title="🎉🎉"></summary>https://example.com/x 写し'
    assert positions(BODY, text, real_env) == [(1, len(text) + 1)]


def test_positions(real_env: dict[str, str]) -> None:
    assert positions(BODY, "a\n\n🎉<code>🎉写し</code>の写し", real_env) == [(3, 21)]


def test_other_line_breaks(real_env: dict[str, str]) -> None:
    assert positions(BODY, "a\rb\u2028c\u2029d\r\n\ud83dの写し", real_env) == [(5, 3)]


def test_title(real_env: dict[str, str]) -> None:
    assert positions(TITLE, "`写し`を直す", real_env) == []
    assert positions(TITLE, "<!-- textlint-disable prh -->写し", real_env) == [(1, 30)]
    assert positions(TITLE, BOT, real_env)
