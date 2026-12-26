from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

import lint
from support import AI_LIKE, CLEAN, MIXED_LIST, PLAIN, POLITE
from textlint_runner import DocumentResult, Message, Report

if TYPE_CHECKING:
    from pathlib import Path

FIXABLE = "# 紹介\n\nこれは test です。\n"


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")
    return path


class TestExpand:
    def test_patterns(self, tmp_path: Path) -> None:
        a = write(tmp_path, "a.md", CLEAN)
        b = write(tmp_path, "docs/b.txt", CLEAN)
        c = write(tmp_path, "docs/deep/c.md", CLEAN)
        _ = write(tmp_path, "docs/d.py", CLEAN)
        patterns = ["a.md", "docs/**/*", str(tmp_path / "docs" / "*.txt"), "missing.md"]
        assert lint.expand(patterns, tmp_path) == sorted([a, b, c])


def test_format_report_outside_cwd(tmp_path: Path) -> None:
    outside = tmp_path / "other" / "a.md"
    report = Report((DocumentResult(str(outside), (Message("r", "m", 1, 2, 2),), None),), (), "s")
    assert lint.format_report(report, tmp_path / "cwd") == f"{outside}:1:2  error  m  r\n"


def test_format_report(tmp_path: Path) -> None:
    messages = (Message("r", "m", 1, 2, 2), Message("r", "n", 3, 4, 9))
    report = Report((DocumentResult(str(tmp_path / "a.md"), messages, None),), ("./evil",), "s")
    assert lint.format_report(report, tmp_path) == (
        "a.md:1:2  error  m  r\na.md:3:4  9  n  r\n同梱にないため無視した設定: ./evil\n"
    )


class TestRun:
    @pytest.mark.parametrize("args", [[], ["--fix"], ["--dry-run", "a.md"], ["--pr", "--fix", "a.md"]])
    def test_usage(self, tmp_path: Path, args: list[str]) -> None:
        assert lint.run(args, {}, tmp_path) == 2

    def test_textlint_error(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _ = write(tmp_path, "a.md", CLEAN)
        assert lint.run(["a.md"], {"PATH": str(tmp_path)}, tmp_path) == 2
        assert "bun が見つかりません" in capsys.readouterr().err

    def test_install_error(self, tmp_path: Path, real_env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
        _ = write(tmp_path, "a.md", CLEAN)
        _ = write(tmp_path, "file", "")
        env = {**real_env, "TEXTLINT_SKILL_DEPS_DIR": str(tmp_path / "file" / "deps")}
        assert lint.run(["a.md"], env, tmp_path) == 2
        assert capsys.readouterr().err.startswith("ja-writing: ")

    def test_unreadable_file(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _ = (tmp_path / "a.md").write_bytes("テスト".encode("cp932"))
        assert lint.run(["a.md"], {}, tmp_path) == 2
        assert "UTF-8 として読めません" in capsys.readouterr().err

    def test_errors(self, tmp_path: Path, real_env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
        _ = write(tmp_path, "a.md", AI_LIKE)
        assert lint.run(["a.md"], real_env, tmp_path) == 1
        assert "no-ai-list-formatting" in capsys.readouterr().out

    def test_clean(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        _ = write(tmp_path, "a.md", CLEAN)
        assert lint.run(["a.md"], real_env, tmp_path) == 0

    def test_pr_words(self, tmp_path: Path, real_env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
        _ = write(tmp_path, "a.md", "設定を変更することができる。定義の写しを置く。\n")
        _ = write(tmp_path, "b.md", CLEAN)
        _ = write(tmp_path, ".textlintrc.json", '{"rules": {"prh": {"rulePaths": ["x.yml"]}}}')
        assert lint.run(["a.md", "b.md"], real_env, tmp_path) == 0
        assert capsys.readouterr().out == "同梱にないため無視した設定: prh\n"
        assert lint.run(["--pr", "a.md", "b.md"], real_env, tmp_path) == 1
        assert capsys.readouterr().out == (
            "a.md:1:18  error  写し => 同梱・取り込み・コピー  prh\n同梱にないため無視した設定: prh\n"
        )

    def test_pr_skips_what_the_hook_skips(
        self, tmp_path: Path, real_env: dict[str, str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        body = (
            "詳細は https://example.com/a を見る。\r\n\r\n関連: #57\r\n\r\n[表示](https://example.com/a) を見る。\r\n"
        )
        _ = (tmp_path / "a.md").write_bytes(body.encode())
        assert lint.run(["a.md"], real_env, tmp_path) == 1
        assert capsys.readouterr().out.count("  error  ") == 4
        assert lint.run(["--pr", "a.md"], real_env, tmp_path) == 1
        assert [line.partition(" ")[0] for line in capsys.readouterr().out.splitlines()] == ["a.md:5:29"]

    def test_pr_drops_info(self, tmp_path: Path, real_env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
        """フックは info の指摘を数えないので、--pr でも出さない."""
        _ = write(tmp_path, "a.md", CLEAN)
        rule = '{"sentence-length": {"max": 1, "severity": "info"}}'
        _ = write(tmp_path, ".textlintrc.json", f'{{"rules": {{"preset-ja-technical-writing": {rule}}}}}')
        assert lint.run(["a.md"], real_env, tmp_path) == 0
        assert "  info  " in capsys.readouterr().out
        assert lint.run(["--pr", "a.md"], real_env, tmp_path) == 0
        assert not capsys.readouterr().out

    def test_pr_keeps_the_style(
        self, tmp_path: Path, real_env: dict[str, str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        for name, text in (("a.md", POLITE), ("b.md", PLAIN), ("c.md", MIXED_LIST)):
            _ = write(tmp_path, name, text)

        def found(*args: str) -> list[str]:
            assert lint.run([*args, "*.md"], real_env, tmp_path) == 1
            return [line.partition(" ")[0] for line in capsys.readouterr().out.splitlines() if "  error  " in line]

        assert found() == ["a.md:3:16", "b.md:1:9", "c.md:3:16"]
        assert found("--pr") == ["c.md:4:10"]

    def test_fix_writes(self, tmp_path: Path, real_env: dict[str, str]) -> None:
        path = write(tmp_path, "a.md", FIXABLE)
        clean = write(tmp_path, "b.md", CLEAN)
        _ = write(tmp_path, ".textlintrc.json", '{"rules": {"preset-ja-spacing": true}}')
        assert lint.run(["--fix", "a.md", "b.md"], real_env, tmp_path) == 0
        assert path.read_text(encoding="utf-8") == "# 紹介\n\nこれはtestです。\n"
        assert clean.read_text(encoding="utf-8") == CLEAN

    def test_dry_run(self, tmp_path: Path, real_env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
        path = write(tmp_path, "a.md", FIXABLE)
        _ = write(tmp_path, ".textlintrc.json", '{"rules": {"preset-ja-spacing": true}}')
        assert lint.run(["--fix", "--dry-run", "a.md"], real_env, tmp_path) == 0
        assert "+これはtestです。" in capsys.readouterr().out
        assert path.read_text(encoding="utf-8") == FIXABLE


def test_main(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["lint.py"])
    assert lint.main() == 2
