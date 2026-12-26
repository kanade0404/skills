from __future__ import annotations

import io
import json
import shutil
import sys
from typing import TYPE_CHECKING

import pytest

import fake_gh
from protocol import as_object, parse_object, string

if TYPE_CHECKING:
    from pathlib import Path

    from protocol import JsonObject


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    directory = tmp_path / "gh"
    directory.mkdir()
    _ = (directory / "state.json").write_text('{"12": {"title": "題名", "body": "本文"}}', encoding="utf-8")
    _ = (tmp_path / "b.md").write_text("新しい本文\n", encoding="utf-8")
    return directory


def call(state: Path, *argv: str) -> tuple[int, str]:
    return fake_gh.FakeGh(state).call(argv)


def last_record(state: Path) -> JsonObject:
    return parse_object((state / "log.jsonl").read_text(encoding="utf-8").splitlines()[-1]) or {}


def sent(state: Path) -> JsonObject | None:
    return as_object(last_record(state).get("send"))


class TestSubmit:
    def test_create(self, state: Path) -> None:
        code, output = call(state, "pr", "create", "-t", "a", "-F", "b.md", "--draft")
        assert (code, output) == (0, "https://github.com/example-org/sample-app/pull/13\n")
        assert sent(state) == {"number": "13", "title": "a", "body": "新しい本文\n"}

    def test_create_from_stdin(self, state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "stdin", io.StringIO("標準入力"))
        assert call(state, "pr", "new", "--title=a", "--body-file=-")[0] == 0
        assert string(sent(state) or {}, "body") == "標準入力"

    def test_first_number(self, state: Path) -> None:
        _ = (state / "state.json").write_text("{}", encoding="utf-8")
        assert call(state, "pr", "create", "-t", "a", "-b", "b")[1].endswith("/pull/101\n")

    def test_dry_run(self, state: Path) -> None:
        code, output = call(state, "pr", "create", "--dry-run", "-t", "a", "-b", "b")
        assert (code, sent(state)) == (0, None)
        assert "Title: a\n" in output
        assert call(state, "pr", "view", "13")[0] == 1

    def test_fill(self, state: Path) -> None:
        # git のリポジトリの外なので、コミットから取る文面は空になる。
        assert call(state, "pr", "create", "--fill")[0] == 0
        assert sent(state) == {"number": "13", "title": "", "body": ""}
        assert call(state, "pr", "create", "--fill", "-t", "a", "-b", "b")[0] == 0
        assert sent(state) == {"number": "14", "title": "a", "body": "b"}

    @pytest.mark.parametrize("arguments", [("-t", "a"), ("-b", "b"), ("-t",), ("-t", "a", "-F", "missing.md")])
    def test_create_fails(self, state: Path, arguments: tuple[str, ...]) -> None:
        assert call(state, "pr", "create", *arguments)[0] == 1
        assert sent(state) is None

    @pytest.mark.parametrize("selector", [("12",), ("#12",), ("https://github.com/o/r/pull/12",), ()])
    def test_edit(self, state: Path, selector: tuple[str, ...]) -> None:
        assert call(state, "pr", "edit", *selector, "--body", "b", "-R", "o/r")[0] == 0
        assert sent(state) == {"number": "12", "title": None, "body": "b"}
        assert call(state, "pr", "view", "12", "--json", "title,body", "-q", ".title")[1] == "題名\n"
        assert call(state, "pr", "view", "12", "--json", "title,body", "-q", ".body")[1] == "b\n"

    def test_edit_without_text(self, state: Path) -> None:
        assert call(state, "pr", "edit", "12", "--add-label", "bug")[0] == 0
        assert sent(state) is None

    def test_edit_unknown(self, state: Path) -> None:
        code, output = call(state, "pr", "edit", "99", "-t", "a")
        assert code == 1
        assert "number of 99" in output


class TestRead:
    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (("--version",), "gh version"),
            (("auth", "status"), "Logged in"),
            (("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"), "example-org/sample-app\n"),
            (("pr", "list"), '"number": 12'),
            (("pr", "view"), "title:\t題名"),
            (("pr", "view", "--json", "number"), '"number": 12'),
            (("pr", "diff"), ""),
            (("api", "repos/o/r/pulls"), '[{"number": 12'),
            (("api", "repos/o/r/pulls/12", "--jq", ".title"), "題名\n"),
            (("api", "repos/o/r/pulls/12", "--jq", ".number.x"), "null\n"),
            (("api", "repos/o/r/issues/12?x=1", "--jq", "."), '{"number": 12'),
        ],
    )
    def test_output(self, state: Path, argv: tuple[str, ...], expected: str) -> None:
        code, output = call(state, *argv)
        assert code == 0
        assert expected in output

    @pytest.mark.parametrize("argv", [("run", "list"), (), ("api", "graphql"), ("api", "repos/o/r/pulls/9")])
    def test_failure(self, state: Path, argv: tuple[str, ...]) -> None:
        assert call(state, *argv)[0] == 1
        assert last_record(state)["code"] == 1


class TestJq:
    FILTER: str = ".title + .body"

    def use_jq(self, monkeypatch: pytest.MonkeyPatch, body: str | None, directory: Path) -> None:
        path = directory / "jq"
        if body is not None:
            _ = path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
            path.chmod(0o755)

        def which(_name: str) -> str | None:
            return None if body is None else str(path)

        monkeypatch.setattr(shutil, "which", which)

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ('cat >/dev/null; echo "$2"', (0, ".title + .body\n")),
            ("cat >/dev/null; echo bad >&2; exit 3", (1, "bad\n\n")),
        ],
    )
    def test_jq(self, state: Path, monkeypatch: pytest.MonkeyPatch, body: str, expected: tuple[int, str]) -> None:
        self.use_jq(monkeypatch, body, state)
        assert call(state, "repo", "view", "-q", self.FILTER) == expected

    def test_without_jq(self, state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.use_jq(monkeypatch, None, state)
        assert call(state, "repo", "view", "-q", self.FILTER) == (1, "jq の式を解けません: .title + .body\n")


class TestApi:
    def test_patch(self, state: Path) -> None:
        argv = ("api", "-X", "PATCH", "repos/o/r/pulls/12", "-f", "title=a=b", "-F", "body=@b.md", "-F", "draft=true")
        assert call(state, *argv)[0] == 0
        assert sent(state) == {"number": "12", "title": "a=b", "body": "新しい本文\n"}

    def test_post(self, state: Path, tmp_path: Path) -> None:
        _ = (tmp_path / "in.json").write_text(json.dumps({"title": "a", "body": "b"}), encoding="utf-8")
        assert call(state, "api", "repos/o/r/pulls", "--input", "in.json", "--jq", ".number") == (0, "13\n")
        assert sent(state) == {"number": "13", "title": "a", "body": "b"}

    def test_patch_without_text(self, state: Path) -> None:
        argv = ("api", "-X", "PATCH", "repos/o/r/pulls/12", "-f", "state=closed", "--jq", ".title")
        assert call(state, *argv) == (0, "題名\n")
        assert sent(state) is None

    def test_patch_unknown(self, state: Path) -> None:
        assert call(state, "api", "-X", "PATCH", "repos/o/r/pulls/9", "-f", "title=a")[0] == 1


@pytest.mark.parametrize(("argument", "code"), [("--version", 0), ("bad", 1)])
def test_main(state: Path, capsys: pytest.CaptureFixture[str], argument: str, code: int) -> None:
    assert fake_gh.main([str(state), argument]) == code
    captured = capsys.readouterr()
    assert captured.err if code else captured.out
