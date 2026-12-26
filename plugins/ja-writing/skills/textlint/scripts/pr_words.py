"""PR の題名と本文から、辞書(config/pr-words.yml)にある使わない言葉を探す."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pr_submission import BODY, TITLE
from textlint_runner import PR_WORDS, Document, Message, lint_words

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

HOW_TO_FIX = (
    "「=>」の右の候補から、文脈に合うものを選んで言い換えてください。同じ文面を再送しても通りません。"
    "その言葉が正しい箇所は、利用者が同意したときだけ、"
    "本文のその箇所を <!-- textlint-disable prh --> と <!-- textlint-enable prh --> で囲んでください。"
    "題名では使えないので、言い換えてください。"
)

# CodeRabbit が PR の本文に書き足す部分
BOT_SECTION = re.compile(
    r"<!-- This is an auto-generated comment: .*?(?:<!-- end of auto-generated comment: .*?-->|\Z)", re.DOTALL
)
_LINE_BREAK = re.compile(r"\r\n|[\r\u2028\u2029]")
_BARE_URL = re.compile(r"(?<!\]\()https?://[^\s<>)\]]+")
_OTHER_DISABLE = re.compile(r"textlint-disable(?!\s+prh\b)")
_HTML_CODE = re.compile(r"<(code|pre|blockquote)\b[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
_NARROW_LETTER = re.compile(r"[^\n\U00010000-\U0010ffff]")  # UTF-16 で 1 単位の文字
_FOLDING_TAG = re.compile(r"</?(?:details|summary)\b[^<>\n]*>", re.IGNORECASE)


def unify_line_breaks(text: str) -> str:
    """Textlint が行の区切りとみなす文字を改行にそろえ、指摘の行番号で行を引けるようにする."""
    return _LINE_BREAK.sub("\n", text)


def text_before(line: str, column: int) -> str:
    """指摘の位置より前の部分。column は UTF-16 の単位で 1 から数える."""
    return line.encode("utf-16-le", errors="surrogatepass")[: (column - 1) * 2].decode("utf-16-le", errors="ignore")


def in_bot_section(side: str, text: str, message: Message) -> bool:
    """本文のうち CodeRabbit が書いた部分への指摘か。題名では、印もそのまま文字として表示される."""
    lines = text.split("\n")
    position = sum(len(line) + 1 for line in lines[: message.line - 1])
    position += len(text_before(lines[message.line - 1], message.column))
    return side == BODY and any(section.start() <= position < section.end() for section in BOT_SECTION.finditer(text))


def _in_bare_url(line: str, column: int) -> bool:
    position = len(text_before(line, column))
    return any(url.start() <= position < url.end() for url in _BARE_URL.finditer(line))


def _close_loopholes(side: str, text: str) -> str:
    """辞書の検査を外す書き方を <!-- textlint-disable prh --> だけにする。位置がずれないよう、長さは変えない."""
    text = _OTHER_DISABLE.sub("textlint_disable", text)
    text = text.replace("prh:disable", "prh_disable")  # prh が段落ごと検査を外す印
    # HTML で書いたコードと引用は、Markdown で書いたものと同じく検査しない。
    text = _HTML_CODE.sub(lambda code: _NARROW_LETTER.sub("〓", code.group()), text)
    # <details> と <summary> の行は HTML とみなされ、中の文が検査されない。
    text = _FOLDING_TAG.sub(lambda tag: _NARROW_LETTER.sub("〓", tag.group()), text)
    # 題名の HTML コメントは、そのまま文字として表示される。
    return text.replace("<!--", "〓!--") if side == TITLE else text


def find_words(
    texts: Sequence[tuple[str, str]], env: Mapping[str, str], deadline: float | None = None
) -> list[list[Message]]:
    """題名か本文かの別と文面の組ごとに、使わない言葉の指摘を返す."""
    if not texts:
        return []
    texts = [(side, unify_line_breaks(text)) for side, text in texts]
    documents = [Document(f"{side}.md", _close_loopholes(side, text)) for side, text in texts]
    report = lint_words(documents, dictionary=PR_WORDS, env=env, deadline=deadline)
    return [
        [
            message
            for message in result.messages
            if not in_bot_section(side, text, message)
            and not _in_bare_url(text.split("\n")[message.line - 1], message.column)
        ]
        for (side, text), result in zip(texts, report.results)
    ]
