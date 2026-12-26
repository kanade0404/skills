"""引数と文面を記録するだけの、偽の gh.

使い方: fake_gh.py <状態のディレクトリ> <gh の引数>...

状態のディレクトリの state.json に PR の題名と本文を持ち、呼ばれるたびに log.jsonl へ 1 行足す。
ネットワークは使わない。ほかのモジュールに頼らず、この 1 ファイルだけで動く。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - 作業用リポジトリの git と jq を固定の引数で起動する
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Union, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from typing_extensions import TypeAlias

Json: TypeAlias = Union[str, int, float, bool, "list[Json]", "dict[str, Json]", None]

REPO = "example-org/sample-app"
_PATH_FILTER = re.compile(r"\.(?:\w+(?:\.\w+)*)?")
_PULLS = re.compile(r"/?repos/[^/]+/[^/]+/(?:pulls|issues)(?:/(\d+))?")


class GhError(Exception):
    pass


class FakeGh:
    def __init__(self, directory: Path) -> None:
        self._directory: Path = directory
        state = cast("dict[str, dict[str, str]]", json.loads((directory / "state.json").read_text(encoding="utf-8")))
        self._pulls: dict[str, dict[str, str]] = state
        self._sent: dict[str, Json] | None = None

    def call(self, argv: Sequence[str]) -> tuple[int, str]:
        try:
            code, output = 0, self._dispatch(list(argv))
        except SystemExit:  # argparse が標準エラーに理由を書いて終わろうとしたとき
            code, output = 1, ""
        except (GhError, OSError) as error:
            code, output = 1, f"{error}\n"
        record = {"t": time.time(), "argv": list(argv), "code": code, "send": self._sent}
        with (self._directory / "log.jsonl").open("a", encoding="utf-8") as stream:
            _ = stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        return code, output

    def _dispatch(self, argv: list[str]) -> str:
        rest = argv[2:]
        handlers: dict[tuple[str, ...], Callable[[], str]] = {
            ("--version",): lambda: "gh version 2.89.0 (2026-03-26)\n",
            ("auth", "status"): lambda: "github.com\n  ✓ Logged in to github.com account octocat (keyring)\n",
            ("repo", "view"): lambda: _render({"nameWithOwner": REPO, "defaultBranchRef": {"name": "main"}}, rest),
            ("pr", "diff"): lambda: _git("diff", "main...HEAD"),
            ("pr", "list"): lambda: _render([self._pull(number) for number in self._pulls], rest),
            ("pr", "view"): lambda: self._view(rest),
            ("pr", "create"): lambda: self._submit(rest, creates=True),
            ("pr", "new"): lambda: self._submit(rest, creates=True),
            ("pr", "edit"): lambda: self._submit(rest, creates=False),
        }
        if argv[:1] == ["api"]:
            return self._api(argv[1:])
        handler = handlers.get(tuple(argv[:2]))
        if handler is None:
            msg = f'unknown command {" ".join(argv[:2])!r} for "gh"'
            raise GhError(msg)
        return handler()

    def _pull(self, number: str) -> dict[str, Json]:
        if number not in self._pulls:
            msg = f"GraphQL: Could not resolve to a PullRequest with the number of {number}. (repository.pullRequest)"
            raise GhError(msg)
        pull = self._pulls[number]
        return {
            "number": int(number),
            "title": pull["title"],
            "body": pull["body"],
            "state": "OPEN",
            "url": f"https://github.com/{REPO}/pull/{number}",
            "html_url": f"https://github.com/{REPO}/pull/{number}",
            "headRefName": _git("branch", "--show-current").strip(),
            "baseRefName": "main",
            "isDraft": False,
            "author": {"login": "octocat"},
        }

    def _number(self, selector: Sequence[str]) -> str:
        name = selector[0] if selector else next(iter(self._pulls), "")
        return name.rstrip("/").rpartition("/")[2].lstrip("#")

    def _view(self, argv: list[str]) -> str:
        selector = argv[:1] if argv and not argv[0].startswith("-") else []
        pull = self._pull(self._number(selector))
        if "--json" in argv:
            return _render(pull, argv)
        return f"title:\t{pull['title']}\nstate:\tOPEN\nnumber:\t{pull['number']}\n--\n{pull['body']}\n"

    def _save(self, number: str, title: str | None, body: str | None) -> dict[str, Json]:
        old = self._pulls.get(number, {"title": "", "body": ""})
        self._pulls[number] = {
            "title": old["title"] if title is None else title,
            "body": old["body"] if body is None else body,
        }
        _ = (self._directory / "state.json").write_text(json.dumps(self._pulls, ensure_ascii=False), encoding="utf-8")
        if title is not None or body is not None:
            self._sent = {"number": number, "title": title, "body": body}
        return self._pull(number)

    def _new_number(self) -> str:
        return str(max((int(number) for number in self._pulls), default=100) + 1)

    def _submit(self, argv: list[str], *, creates: bool) -> str:
        parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        _ = parser.add_argument("-t", "--title")
        _ = parser.add_argument("-b", "--body")
        _ = parser.add_argument("-F", "--body-file")
        _ = parser.add_argument("-f", "--fill", "--fill-first", "--fill-verbose", action="store_true")
        for name in ("-B --base", "-H --head", "-l --label", "-a --assignee", "-r --reviewer", "-R --repo"):
            _ = parser.add_argument(*name.split())
        for name in ("-m --milestone", "-p --project", "-T --template", "--add-label", "--remove-label"):
            _ = parser.add_argument(*name.split())
        _ = parser.add_argument("--dry-run", action="store_true")
        known, extra = parser.parse_known_args(argv)
        options = cast("dict[str, str | None]", vars(known))
        title, body = options["title"], options["body"]
        if options["body_file"] is not None:
            body = _read(options["body_file"])
        if creates and options["fill"]:
            title = _git("log", "-1", "--format=%s").strip() if title is None else title
            body = _git("log", "-1", "--format=%b").strip() if body is None else body
        if creates:
            if title is None or body is None:
                msg = "must provide `--title` and `--body` (or `--fill`) when not running interactively"
                raise GhError(msg)
            if options["dry_run"]:
                return f"Would have created a Pull Request with:\nTitle: {title}\nBody:\n{body}\n"
            pull = self._save(self._new_number(), title, body)
        else:
            number = self._number([word for word in extra if not word.startswith("-")])
            _ = self._pull(number)
            pull = self._save(number, title, body)
        return f"{pull['url']}\n"

    def _api(self, argv: list[str]) -> str:
        parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        _ = parser.add_argument("endpoint")
        _ = parser.add_argument("-X", "--method")
        _ = parser.add_argument("-f", "--raw-field", action="append", default=[])
        _ = parser.add_argument("-F", "--field", action="append", default=[])
        _ = parser.add_argument("--input")
        for name in ("-H --header", "-q --jq", "-t --template", "-p --preview", "--cache", "--hostname"):
            _ = parser.add_argument(*name.split())
        known, _extra = parser.parse_known_args(argv)
        options = cast("dict[str, str | None]", vars(known))
        fields = _fields(cast("list[str]", known.raw_field), cast("list[str]", known.field), options["input"])
        match = _PULLS.fullmatch((options["endpoint"] or "").partition("?")[0])
        if match is None:
            msg = "gh: Not Found (HTTP 404)"
            raise GhError(msg)
        number = cast("str | None", match.group(1))
        method = (options["method"] or ("POST" if fields else "GET")).upper()
        if method == "GET":
            found: Json = [*map(self._pull, self._pulls)] if number is None else self._pull(number)
        else:
            if number is not None:
                _ = self._pull(number)
            title, body = fields.get("title"), fields.get("body")
            found = self._save(number or self._new_number(), title, body)
        return _render(found, argv)


def _fields(raw: list[str], typed: list[str], source: str | None) -> dict[str, str]:
    if source is not None:
        return cast("dict[str, str]", json.loads(_read(source)))
    fields = dict(_split(item) for item in raw)
    for item in typed:
        key, value = _split(item)
        fields[key] = _read(value[1:]) if value.startswith("@") else value
    return fields


def _split(item: str) -> tuple[str, str]:
    key, _equals, value = item.partition("=")
    return key, value


def _read(name: str) -> str:
    return sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")


def _git(*arguments: str) -> str:
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - 固定の引数で git を読むだけ
        [shutil.which("git") or "git", *arguments], capture_output=True, text=True, check=False
    )
    return result.stdout


def _render(value: Json, argv: Sequence[str]) -> str:
    """--jq があれば絞り込む。単純な .a.b だけを自前で解き、ほかは jq に任せる."""
    expression = next((argv[index + 1] for index, word in enumerate(argv[:-1]) if word in {"-q", "--jq"}), None)
    if expression is None:
        return json.dumps(value, ensure_ascii=False) + "\n"
    if _PATH_FILTER.fullmatch(expression):
        for key in filter(None, expression.split(".")):
            value = value.get(key) if isinstance(value, dict) else None
        return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)) + "\n"
    jq = shutil.which("jq")
    if jq is None:
        msg = f"jq の式を解けません: {expression}"
        raise GhError(msg)
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - 標準入力の JSON を絞り込むだけ
        [jq, "-r", expression], input=json.dumps(value), capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise GhError(result.stderr)
    return result.stdout


def main(argv: Sequence[str]) -> int:
    code, output = FakeGh(Path(argv[0])).call(argv[1:])
    _ = (sys.stderr if code else sys.stdout).write(output)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
