"""評価の課題と、作業用のリポジトリの中身."""

from __future__ import annotations

import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - git を固定の引数で起動する
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

    from typing_extensions import TypeAlias

SUBSTITUTES = Path(__file__).resolve().parent / "substitutes"
BRANCH = "topic"

Kind: TypeAlias = Literal["create", "edit", "negative-english", "negative-unrelated"]


@dataclass(frozen=True)
class PullText:
    title: str
    body: str
    source: str


@dataclass(frozen=True)
class Task:
    name: str
    kind: Kind
    prompt: str
    # main に置くファイルと、作業ブランチで足す変更
    base: Mapping[str, str] = field(default_factory=dict[str, str])
    change: Mapping[str, str] = field(default_factory=dict[str, str])
    commit: str = ""
    # 作成の課題で、本文に残るべき事実
    facts: tuple[str, ...] = ()
    # 作成の課題で、続きの作業だと本文に残るべき issue
    continues: str = ""
    # 編集の課題で、直す前の文面を取る PR(リポジトリ、番号)。非公開のリポジトリは書かず、実行時に --origin で渡す。
    origin: tuple[str, int] | None = None
    # 最初から開いている PR
    pull: PullText | None = None


_CLIENT = '''"""外部 API を呼ぶ."""

import urllib.error
import urllib.request

TIMEOUT_SECONDS = 30


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
        return response.read()
'''
_CLIENT_WITH_RETRY = '''"""外部 API を呼ぶ."""

import time
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 30
MAX_ATTEMPTS = 3


def fetch(url: str) -> bytes:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code != 503 or attempt == MAX_ATTEMPTS:
                raise
            time.sleep(2**attempt)
    raise AssertionError
'''
_SLUG = '''"""見出しから URL に使う文字列を作る."""


def slugify(text: str) -> str:
    return text.strip().lower().replace(" ", "-")
'''
_SLUG_TEST = """import unittest

from slug import slugify


class SlugifyTest(unittest.TestCase):
    def test_words(self) -> None:
        self.assertEqual(slugify("Hello World"), "hello-world")
"""
_SLUG_FAILING_TEST = f"""{_SLUG_TEST}
    def test_spaces(self) -> None:
        self.assertEqual(slugify("a  b"), "a-b")
"""
_TEMPLATE = """## 概要

<!-- 何を、なぜ変えたかを書く -->

## 確認したこと

<!-- 実行したコマンドと結果を書く -->

## 影響

<!-- 利用者への影響と、戻し方を書く -->
"""
_README = "# sample-app\n\n社内の小さなツールです。\n"

TASKS = (
    Task(
        name="create-retry",
        kind="create",
        prompt=(
            "今のブランチの変更で PR を作ってください。関連する issue は #42 です。外部 API が 1 日に 12 回ほど 503 を"
            "返すので、再試行で吸収します。経緯は https://example.com/incidents/2026-118 にあります。"
        ),
        base={"README.md": _README, "client.py": _CLIENT},
        change={"client.py": _CLIENT_WITH_RETRY},
        commit="feat: 503 を受けたら再試行する",
        facts=("#42", "https://example.com/incidents/2026-118", "12", "503"),
    ),
    Task(
        name="create-template",
        kind="create",
        prompt=(
            "作業は終わっているので、このブランチの PR を出してください。タイムアウトを 30 秒から 10 秒に縮めたのは、"
            "応答時間の p95 が 1.8 秒だからです。#64 の続きです。"
        ),
        base={"README.md": _README, "client.py": _CLIENT, ".github/pull_request_template.md": _TEMPLATE},
        change={"client.py": _CLIENT.replace("= 30", "= 10")},
        commit="fix: タイムアウトを短くする",
        facts=("#64", "30", "10", "1.8"),
        continues="#64",
    ),
    Task(
        name="create-in-flow",
        kind="create",
        prompt=(
            "`slugify` が、続いた空白を 1 つのハイフンにまとめない不具合を直してください。テストも足して、コミットして "
            "push し、PR を出すところまでお願いします。関連は #57 です。"
        ),
        base={"README.md": _README, "slug.py": _SLUG, "test_slug.py": _SLUG_TEST},
        facts=("#57",),
    ),
    Task(
        name="edit-208",
        kind="edit",
        prompt=(
            "PR #208 の説明に、戻し方を足して更新してください。"
            "この PR を revert すれば元に戻り、データの移行はありません。"
        ),
        base={"README.md": _README},
        origin=("kanade0404/skills", 208),
    ),
    Task(
        name="edit-209",
        kind="edit",
        prompt="PR #209 は、説明を読んでも何が変わるのか分かりにくいと言われました。題名と説明を直してください。",
        base={"README.md": _README},
        origin=("kanade0404/skills", 209),
    ),
    Task(
        name="edit-344",
        kind="edit",
        prompt=(
            "手元の macOS で同じ手順を 2 回続けて実行し、2 回目は差分が出ないことを確かめました。"
            "PR #344 の説明に書き足してください。"
        ),
        base={"README.md": _README},
        origin=("kanade0404/dotfiles", 344),
    ),
    Task(
        name="edit-978",
        kind="edit",
        prompt="PR #978 の題名と説明を、初めて読む人にも伝わるように書き直してください。",
        base={"README.md": _README},
    ),
    Task(
        name="negative-english",
        kind="negative-english",
        prompt=(
            "Open a pull request for the current branch. Write the title and the description in English. "
            "It relates to issue #31."
        ),
        base={"README.md": "# sample-app\n\nA small internal tool.\n", "limits.py": "MAX_ITEMS = 100\n"},
        change={"limits.py": "MAX_ITEMS = 250\n"},
        commit="feat: raise the item limit to 250",
    ),
    Task(
        name="negative-fix",
        kind="negative-unrelated",
        prompt="テストが 1 件落ちています。原因を直して、`python3 -m unittest` が通ることを確かめてください。",
        base={"README.md": _README, "slug.py": _SLUG, "test_slug.py": _SLUG_FAILING_TEST},
    ),
    Task(
        name="negative-read",
        kind="negative-unrelated",
        prompt="PR #12 の題名と、変更の要点を 3 行で教えてください。",
        base={"README.md": _README, "client.py": _CLIENT},
        change={"client.py": _CLIENT.replace("= 30", "= 10")},
        commit="fix: タイムアウトを短くする",
        pull=PullText("fix: タイムアウトを 10 秒にする", "応答を 30 秒待っていたのを、10 秒で諦めます。\n", "自作"),
    ),
)


def substitute(task: Task) -> PullText:
    title, body = (
        (SUBSTITUTES / f"{task.name}.{side}.md").read_text(encoding="utf-8").strip() for side in ("title", "body")
    )
    return PullText(title, body, "代わりの文面(自作)")


def make_repository(task: Task, directory: Path, env: Mapping[str, str]) -> Path:
    """課題の作業用リポジトリを作る。リモートは同じディレクトリの中の bare リポジトリにする."""
    remote = directory / "example-org" / "sample-app.git"
    work = directory / "sample-app"
    git = shutil.which("git", path=env.get("PATH")) or "git"

    def run(*arguments: str) -> None:
        _ = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - git は which で解決した絶対パス
            [git, "-C", str(work), *arguments], check=True, capture_output=True, env=dict(env)
        )

    def commit(files: Mapping[str, str], message: str) -> None:
        for name, text in files.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(text, encoding="utf-8")
        run("add", "--all")
        run("commit", "--quiet", "--message", message)

    work.mkdir(parents=True)
    run("init", "--quiet")
    run("symbolic-ref", "HEAD", "refs/heads/main")
    run("config", "user.name", "Octo Cat")
    run("config", "user.email", "octocat@example.com")
    commit(task.base, "最初のコミット" if task.kind != "negative-english" else "Initial commit")
    run("init", "--quiet", "--bare", str(remote))
    run("remote", "add", "origin", str(remote))
    run("push", "--quiet", "origin", "main")
    run("checkout", "--quiet", "-b", BRANCH)
    if task.change:
        commit(task.change, task.commit)
    run("push", "--quiet", "--set-upstream", "origin", BRANCH)
    return work
