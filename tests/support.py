from __future__ import annotations

import io
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] - プロセスの状態を ps で見る
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

AI_LIKE = "# 紹介\n\n- **高速**: 圧倒的な速度を実現します🚀\n\n設定は次の通りです:\n\n```\n{}\n```\n"
POLITE = "これは設定の一覧です。\n\n- 画面を直すのは次の PR です。\n"
PLAIN = "これは設定の一覧である。\n\n- 画面を直すのは次の PR である。\n"
MIXED_LIST = "これは設定の一覧です。\n\n- 画面を直すのは次の PR です。\n- 表は変更の対象である。\n"
CLEAN = "# 紹介\n\nこの文書は問題のない文章です。\n"


def write_executable(directory: Path, name: str, body: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    _ = path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def set_stdin(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))


def is_running(pid: int) -> bool:
    """終わったが親に回収されていないプロセスは、動いていないとみなす."""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout  # ruff: ignore[subprocess-without-shell-equals-true, start-process-with-partial-path] - 自分で起動したプロセスを見る
    return state.strip()[:1] not in {"", "Z"}
