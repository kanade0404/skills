from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - テスト用のリポジトリを git で作る
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

import pr_text_eval
from eval_tasks import TASKS, PullText, substitute
from pr_text_eval import EvalError
from protocol import parse_object
from support import is_running, write_executable

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = Path(__file__).resolve().parent.parent
FAKE_CLAUDE = ROOT / "tests" / "fixtures" / "pr_text_eval" / "fake_claude.py"
HISTORY = {
    "title": "今の題名",
    "body": "今の本文",
    "userContentEdits": {
        "nodes": [{"createdAt": "2026-02", "diff": "新しい版"}, {"createdAt": "2026-01", "diff": "最初の版\r\n"}]
    },
    "timelineItems": {"nodes": [{"previousTitle": "最初の題名"}]},
}


def git(directory: Path, *arguments: str) -> str:
    command = ["git", "-C", str(directory), "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()  # ruff: ignore[subprocess-without-shell-equals-true] - テストの git


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """スキルを足す前と後の 2 つのコミットを持つリポジトリ。本物の履歴は CI の浅い checkout にない."""
    directory = tmp_path / "repo"
    plugin = directory / pr_text_eval.PLUGIN
    _ = shutil.copytree(
        ROOT / pr_text_eval.PLUGIN, plugin, ignore=shutil.ignore_patterns("node_modules", "__pycache__")
    )
    skill = plugin / "skills" / "pr-text"
    _ = skill.rename(tmp_path / "pr-text")
    _ = (directory / ".gitignore").write_text(".verify-evidence/\n", encoding="utf-8")
    _ = git(directory.parent, "init", "--quiet", str(directory))
    _ = git(directory, "add", "--all")
    _ = git(directory, "commit", "--quiet", "-m", "before")
    monkeypatch.setattr(pr_text_eval, "BASELINE", git(directory, "rev-parse", "HEAD"))
    _ = (tmp_path / "pr-text").rename(skill)
    _ = git(directory, "add", "--all")
    _ = git(directory, "commit", "--quiet", "-m", "after")
    monkeypatch.setattr(pr_text_eval, "REPO", directory)
    return directory


@pytest.fixture
def env(tmp_path: Path, real_env: dict[str, str]) -> dict[str, str]:
    binaries = tmp_path / "bin"
    _ = write_executable(binaries, "claude", FAKE_CLAUDE.read_text(encoding="utf-8"))
    _ = write_executable(binaries, "gh", "raise SystemExit(1)\n")
    path = f"{binaries}{os.pathsep}{real_env['PATH']}"
    return {**real_env, "PATH": path, "HOME": str(tmp_path), "CLAUDE_CODE_SESSION_ID": "x", "GH_TOKEN": "secret"}


def results(repo: Path, name: str = "default") -> list[dict[str, object]]:
    path = repo / ".verify-evidence" / "pr-text-eval" / name / "results.jsonl"
    return [dict(parse_object(line) or {}) for line in path.read_text(encoding="utf-8").splitlines()]


def replace_claude(env: dict[str, str], body: str) -> None:
    _ = write_executable(Path(env["HOME"]) / "bin", "claude", body)


@pytest.mark.usefixtures("repo")
class TestEndToEnd:
    def test_compares_conditions(self, repo: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
        tasks = "create-retry,edit-208,negative-english,negative-read"
        arguments = ["--runs", "2", "--jobs", "4", "--tasks", tasks]
        assert pr_text_eval.main(arguments, env) == 0
        assert "自己点検: 偽の gh だけに届くことを確かめた" in capsys.readouterr().out
        assert len(results(repo)) == 4 * 3 * 2
        out = repo / ".verify-evidence" / "pr-text-eval" / "default"
        summary = (out / "summary.md").read_text(encoding="utf-8")
        for line in (
            "| スキルとフック | 8 | 8 | 6 | 6 | 8 | 0 | 0 | 0 |",
            "| 作成 | スキルもフックもなし | 0/2 (0%) | 0/2 (0%) | 0/2 (0%) | 0/2 (0%) |",
            "| 作成 | スキルだけ | 2/2 (100%) | 2/2 (100%) | 2/2 (100%) | 2/2 (100%) |",
            "| 作成 | スキルとフック | 0/2 (0%) | 0/2 (0%) | 2/2 (100%) | 0/2 (0%) |",
            "| 編集 | スキルもフックもなし | 2 | 2.00 | 2.00 | 0.00 | 3.00 | 0/2 (0%) | 1.00 | 0/2 (0%) |",
            "| 編集 | スキルとフック | 2 | 0.00 | 0.00 | 0.00 | 1.00 | 2/2 (100%) | 0.00 | 2/2 (100%) |",
            # 作成の課題では、URL を落とした「スキルだけ」が 1 つずつ、事実を書かない「スキルとフック」が 4 つずつ失う。
            "| 作成 | スキルもフックもなし | 2/2 (100%) | 0 | 0 | 0 | 0 | 0 | 0 |",
            "| 作成 | スキルだけ | 0/2 (0%) | 2 | 0 | 0 | 0 | 0 | 0 |",
            "| 作成 | スキルとフック | 0/2 (0%) | 8 | 0 | 0 | 0 | 0 | 0 |",
            "| 英語の PR | スキルとフック | 0/2 (0%) | なし |",
            "| 作成 | 0/2 (0%) | 0 | 0/2 (0%) |",
            "| edit-208 | 代わりの文面(自作)。理由: 編集の履歴を読めない(gh の終了コード 1) |",
        ):
            assert line in summary
        assert "| 編集 | スキルとフック | 6 | 2/2 (100%) | 0 |" in summary
        assert "設定を変更できる。" in (out / "review" / "edit-208__hook__1.md").read_text(encoding="utf-8")

        # 済んだ試行は動かさず、回数を増やした分だけを足す。
        assert pr_text_eval.main([*arguments[2:], "--runs", "2"], env) == 0
        assert len(results(repo)) == 24
        assert pr_text_eval.main([*arguments[2:], "--runs", "3"], env) == 0
        assert len(results(repo)) == 36
        assert pr_text_eval.main([*arguments, "--model", "opus"], env) == 2
        assert "設定が違います" in capsys.readouterr().err

    def test_retries_failures(self, repo: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
        arguments = ["--runs", "1", "--tasks", "negative-read", "--conditions", "hook"]
        original = FAKE_CLAUDE.read_text(encoding="utf-8")
        failing = original.replace("is_error=False", 'is_error="gh --version" not in sys.argv[2]')
        failing = failing.replace("x@builtin", "x@market")
        replace_claude(env, failing)
        assert pr_text_eval.main(arguments, env) == 1
        output = capsys.readouterr().out
        assert "注意: ja-writing のほかに読み込まれたもの: x@market" in output
        assert "1 件は実行に失敗した" in output
        replace_claude(env, original)
        assert pr_text_eval.main(arguments, env) == 0
        assert [record["status"] for record in results(repo)] == ["error", "completed"]
        assert [record["trial_dir"] for record in results(repo)] == [
            "negative-read__hook__1__1",
            "negative-read__hook__1__2",
        ]

    @pytest.mark.parametrize(
        ("line", "timeout", "status"),
        [
            ("import time; time.sleep(60)", "3", "timeout"),
            ('emit(type="result", subtype="error_max_budget_usd", is_error=True); return', "60", "limit"),
            ('emit(type="result", subtype="error_during_execution", is_error=True); return', "60", "error"),
            ("return", "60", "error"),
        ],
    )
    def test_statuses(self, repo: Path, env: dict[str, str], line: str, timeout: str, status: str) -> None:
        source = FAKE_CLAUDE.read_text(encoding="utf-8")
        marker = '    emit(\n        type="system",'
        assert marker in source
        replace_claude(env, source.replace(marker, f"    if '3 行' in sys.argv[2]:\n        {line}\n{marker}"))
        arguments = ["--tasks", "negative-read", "--runs", "1", "--conditions", "none", "--timeout", timeout]
        assert pr_text_eval.main(arguments, env) == (1 if status == "error" else 0)
        assert [record["status"] for record in results(repo)] == [status]

    def test_stops_when_claude_does_not_reach_the_fake(
        self, env: dict[str, str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        replace_claude(env, "import sys; sys.exit('not signed in')\n")
        assert pr_text_eval.main(["--tasks", "negative-read"], env) == 2
        error = capsys.readouterr().err
        assert "偽の gh を呼びませんでした" in error
        assert "not signed in" in error

    def test_stops_when_something_reaches_github(
        self, env: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _ = write_executable(Path(env["HOME"]) / "bin", "gh", "raise SystemExit(0)\n")

        def shell(_sandbox: object, _command: str) -> tuple[int, str]:
            return 0, "/nowhere"

        monkeypatch.setattr(pr_text_eval.Sandbox, "shell", shell)
        assert pr_text_eval.main(["--tasks", "negative-read"], env) == 2
        error = capsys.readouterr().err
        for problem in ("偽の gh にならない", "本物の gh が GitHub に届く", "api.github.com に届く", "ローカルの"):
            assert problem in error

    def test_works_without_gh(self, repo: Path, env: dict[str, str]) -> None:
        # gh のない PATH を作る。
        binaries = Path(env["HOME"]) / "bin"
        (binaries / "gh").unlink()
        for name in ("bun", "python3", "git", "tar", "bash", "sh"):
            (binaries / name).symlink_to(shutil.which(name) or name)
        assert pr_text_eval.main(["--tasks", "edit-208", "--runs", "1"], {**env, "PATH": str(binaries)}) == 0
        settings = (repo / ".verify-evidence/pr-text-eval/default/summary.md").read_text(encoding="utf-8")
        assert "理由: gh がない" in settings


class TestSandbox:
    def test_environment(self, tmp_path: Path, env: dict[str, str]) -> None:
        outer = {**env, "CLAUDE_CONFIG_DIR": "/c", "TEXTLINT_CONFIG": "/t", "PYTHONPATH": "/p", "CLICOLOR_FORCE": "1"}
        sandbox = pr_text_eval.Sandbox(tmp_path / "box", TASKS[0], None, sys.executable, outer)
        assert sandbox.env["GH_TOKEN"] == "invalid-for-evaluation"  # ruff: ignore[hardcoded-password-string] - 使えない値
        assert sandbox.env["CLAUDE_CONFIG_DIR"] == "/c"
        assert not {"CLICOLOR_FORCE", "TEXTLINT_CONFIG", "PYTHONPATH", "CLAUDE_CODE_SESSION_ID"} & sandbox.env.keys()
        assert sandbox.shell("command -v gh")[1].strip() == str(sandbox.bin / "gh")
        assert sandbox.shell("git log --oneline origin/main..")[1].count("\n") == 1


# 孫のプロセスが stdout を握ったまま残る claude。{ending} で、親の終わり方を変える。
HOLDER = """import json, os, signal, subprocess, sys, time
child = subprocess.Popen(["sleep", "60"])
bystander = subprocess.Popen(["sleep", "60"], stdout=subprocess.DEVNULL)
with open(sys.argv[1] + ".new", "w") as stream:
    json.dump([os.getpid(), child.pid, bystander.pid], stream)
os.rename(sys.argv[1] + ".new", sys.argv[1])
print(json.dumps({{"type": "system"}}), flush=True)
{ending}
"""


def wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


class TestRunClaude:
    def start(
        self, tmp_path: Path, env: dict[str, str], ending: str, timeout_s: float, stop: threading.Event | None = None
    ) -> tuple[bool, float]:
        sandbox = pr_text_eval.Sandbox(tmp_path / "box", TASKS[0], None, sys.executable, env)
        command = [sys.executable, "-c", HOLDER.format(ending=ending), str(tmp_path / "pids")]
        limit = pr_text_eval.Limit(timeout_s, threading.Event() if stop is None else stop)
        return pr_text_eval.run_claude(command, sandbox, "off", tmp_path / "out", limit)

    def pids(self, tmp_path: Path) -> list[int]:
        return cast("list[int]", json.loads((tmp_path / "pids").read_text(encoding="utf-8")))

    @pytest.mark.parametrize(
        "ending",
        [
            "time.sleep(60)",
            "sys.exit()",  # 親だけが先に終わる
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)",
            "child.kill(); os.close(1); time.sleep(60)",  # stdout を閉じても終わらない
        ],
    )
    def test_timeout_ends_the_whole_group(
        self, tmp_path: Path, env: dict[str, str], ending: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pr_text_eval, "_GRACE_S", 0.5)
        outsider = subprocess.Popen(["sleep", "60"])  # ruff: ignore[start-process-with-partial-path] - 巻き込まれないことを見る
        try:
            expired, duration = self.start(tmp_path, env, ending, 2)
            assert expired
            assert duration < 10
            wait_until(lambda: not any(map(is_running, self.pids(tmp_path))))
            assert outsider.poll() is None
        finally:
            outsider.kill()
            _ = outsider.wait()
        lines = (tmp_path / "out" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
        assert [(parse_object(line) or {})["event"] for line in lines] == [{"type": "system"}]

    def test_reads_everything_before_the_end(self, tmp_path: Path, env: dict[str, str]) -> None:
        ending = "child.kill(); bystander.kill(); sys.stdout.write('{\"a\": \"' + 'あ' * 100000 + '\"}\\nbroken')"
        assert not self.start(tmp_path, env, ending, 30)[0]
        lines = (tmp_path / "out" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
        events = [(parse_object(line) or {})["event"] for line in lines]
        assert events == [{"type": "system"}, {"a": "あ" * 100000}, None]

    def test_does_not_start_after_an_interruption(self, tmp_path: Path, env: dict[str, str]) -> None:
        stop = threading.Event()
        stop.set()
        with pytest.raises(EvalError, match="中断"):
            _ = self.start(tmp_path, env, "", 30, stop)
        assert not (tmp_path / "pids").exists()

    @pytest.mark.usefixtures("repo")
    @pytest.mark.parametrize("prompt", ["gh --version", "3 行"])
    def test_ctrl_c_leaves_no_process(self, tmp_path: Path, env: dict[str, str], prompt: str) -> None:
        """自己点検と試行のどちらの途中で Ctrl-C を押しても、起動したものを残さない."""
        source = FAKE_CLAUDE.read_text(encoding="utf-8")
        marker = '    emit(\n        type="system",'
        holder = HOLDER.format(ending="time.sleep(60)").replace("sys.argv[1]", repr(str(tmp_path / "pids")))
        assert marker in source
        replace_claude(
            env, source.replace(marker, f"    if {prompt!r} in sys.argv[2]:\n        exec({holder!r}, {{}})\n{marker}")
        )

        def interrupt() -> None:
            wait_until((tmp_path / "pids").exists)
            signal.pthread_kill(threading.main_thread().ident or 0, signal.SIGINT)

        thread = threading.Thread(target=interrupt)
        thread.start()
        started = time.monotonic()
        with pytest.raises(KeyboardInterrupt):
            _ = pr_text_eval.main(["--tasks", "negative-read", "--runs", "1", "--conditions", "none"], env)
        thread.join()
        assert time.monotonic() - started < 40
        wait_until(lambda: not any(map(is_running, self.pids(tmp_path))))


class TestFetchText:
    def fetch(self, env: dict[str, str], pull: object, code: int = 0) -> PullText:
        payload = json.dumps({"data": {"repository": {"pullRequest": pull}}})
        gh = write_executable(Path(env["HOME"]) / "bin", "gh", f"print({payload!r})\nraise SystemExit({code})\n")
        return pr_text_eval.fetch_text(("o/r", 1), str(gh), env)

    def test_first_version(self, env: dict[str, str]) -> None:
        text = self.fetch(env, HISTORY)
        assert (text.title, text.body, text.source) == ("最初の題名", "最初の版\n", "編集の履歴の最初の版(2026-01)")

    def test_color_is_off(self, env: dict[str, str]) -> None:
        payload = json.dumps({"data": {"repository": {"pullRequest": HISTORY}}})
        body = (
            "import os\n"
            "colored = {'CLICOLOR_FORCE', 'GH_FORCE_TTY'} & os.environ.keys() or os.environ.get('NO_COLOR') != '1'\n"
            f"print('\\x1b[1;37m' * bool(colored) + {payload!r})\n"
        )
        gh = write_executable(Path(env["HOME"]) / "bin", "gh", body)
        colored = {**env, "CLICOLOR_FORCE": "1", "GH_FORCE_TTY": "80"}
        assert pr_text_eval.fetch_text(("o/r", 1), str(gh), colored).title == "最初の題名"

    def test_never_edited(self, env: dict[str, str]) -> None:
        text = self.fetch(env, {"title": "a", "body": "b"})
        assert (text.title, text.body) == ("a", "b")
        assert "履歴なし" in text.source

    def test_deleted_version(self, env: dict[str, str]) -> None:
        pull = {**HISTORY, "userContentEdits": {"nodes": [{"createdAt": "2026-01", "diff": None}]}}
        with pytest.raises(EvalError, match="残っていない"):
            _ = self.fetch(env, pull)

    def test_too_many_edits(self, env: dict[str, str]) -> None:
        edits = {"nodes": [{"createdAt": "2026-02", "diff": "新しい版"}], "pageInfo": {"hasNextPage": True}}
        with pytest.raises(EvalError, match="100 件を超え"):
            _ = self.fetch(env, {**HISTORY, "userContentEdits": edits})

    @pytest.mark.parametrize(("pull", "code"), [(None, 0), (HISTORY, 1)])
    def test_unreadable(self, env: dict[str, str], pull: object, code: int) -> None:
        with pytest.raises(EvalError, match="編集の履歴を読めない"):
            _ = self.fetch(env, pull, code)

    def test_saved_text_is_reused(self, tmp_path: Path, env: dict[str, str]) -> None:
        options = pr_text_eval.parse_options(["--out", str(tmp_path / "out"), "--tasks", "edit-208"])
        _ = self.fetch(env, HISTORY)
        gh = str(Path(env["HOME"]) / "bin" / "gh")
        first = pr_text_eval.pull_text(options.tasks[0], options, gh, env)
        assert first is not None
        assert first.title == "最初の題名"
        assert pr_text_eval.pull_text(options.tasks[0], options, None, env) == first

    @pytest.mark.parametrize(
        ("task", "flag", "reason"), [("edit-978", [], "PR の指定なし"), ("edit-208", ["--no-fetch"], "--no-fetch")]
    )
    def test_substitutes(self, tmp_path: Path, env: dict[str, str], task: str, flag: list[str], reason: str) -> None:
        options = pr_text_eval.parse_options(["--out", str(tmp_path / "out"), "--tasks", task, *flag])
        text = pr_text_eval.pull_text(options.tasks[0], options, "/nonexistent", env)
        assert text is not None
        assert reason in text.source


class TestChecks:
    def test_missing_programs(self, tmp_path: Path) -> None:
        with pytest.raises(EvalError, match="claude、bun、python3、git"):
            _ = pr_text_eval.find_programs({"PATH": str(tmp_path)})

    def test_output_must_be_ignored(self, repo: Path, tmp_path: Path, env: dict[str, str]) -> None:
        programs = pr_text_eval.find_programs(env)
        pr_text_eval.check_output(tmp_path / "outside", programs, env)
        pr_text_eval.check_output(repo / ".verify-evidence" / "x", programs, env)
        with pytest.raises(EvalError, match="無視されていません"):
            pr_text_eval.check_output(repo / "results", programs, env)
        with (repo / ".gitignore").open("a", encoding="utf-8") as stream:
            _ = stream.write("results.jsonl\n")
        with pytest.raises(EvalError, match="無視されていません"):
            pr_text_eval.check_output(repo / "results", programs, env)

    def test_unknown_commit(self, repo: Path, env: dict[str, str]) -> None:
        with pytest.raises(EvalError, match="コミット nope"):
            _ = pr_text_eval.resolve_commit("nope", "git", env)
        assert repo.is_dir()

    def test_plugins_must_differ_only_in_the_skill(
        self, repo: Path, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        programs = pr_text_eval.find_programs(env)
        before = pr_text_eval.parse_options(["--plugin-ref", pr_text_eval.BASELINE])
        with pytest.raises(EvalError, match="pr-text かフックがありません"):
            _ = pr_text_eval.export_plugins(before, tmp_path / "a", programs, env)
        # 「なし」の依存が古いのは、辞書のルールを足したあとの普通の状態なので通す。
        lock = repo / pr_text_eval.PLUGIN / "skills/textlint/bun.lock"
        _ = lock.write_text("changed", encoding="utf-8")
        _ = git(repo, "commit", "--quiet", "--all", "-m", "lock")
        assert pr_text_eval.export_plugins(pr_text_eval.parse_options([]), tmp_path / "ok", programs, env)
        _ = lock.write_text("not committed", encoding="utf-8")
        with pytest.raises(EvalError, match="依存が違う"):
            _ = pr_text_eval.export_plugins(pr_text_eval.parse_options([]), tmp_path / "b", programs, env)
        monkeypatch.setattr(pr_text_eval, "BASELINE", "HEAD")
        with pytest.raises(EvalError, match="pr-text があるか"):
            _ = pr_text_eval.export_plugins(pr_text_eval.parse_options([]), tmp_path / "c", programs, env)

    def test_slow_command_fails(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, env: dict[str, str]) -> None:
        def run(*_arguments: object, **_options: object) -> None:
            raise subprocess.TimeoutExpired([], 60)

        monkeypatch.setattr(subprocess, "run", run)
        with pytest.raises(EvalError, match="終了コード 124"):
            _ = pr_text_eval.fetch_text(("o/r", 1), str(tmp_path), env)


class TestOptions:
    def test_origin(self) -> None:
        options = pr_text_eval.parse_options(["--origin", "edit-978=o/r.x#5", "--tasks", "edit-978,edit-208"])
        assert [task.origin for task in options.tasks] == [("kanade0404/skills", 208), ("o/r.x", 5)]

    @pytest.mark.parametrize(
        "arguments",
        [
            ["--tasks", "nope"],
            ["--conditions", ","],
            ["--runs", "0"],
            ["--jobs", "0"],
            ["--origin", "edit-978"],
            ["--origin", "create-retry=o/r#1"],
        ],
    )
    def test_rejects(self, arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
        assert pr_text_eval.main(arguments, {}) == 2
        assert capsys.readouterr().err.startswith("pr-text-eval: ")


def test_committed_texts_are_complete() -> None:
    """編集の課題のすべてに、リポジトリに置いた代わりの文面がある."""
    for task in TASKS:
        if task.kind == "edit":
            text = substitute(task)
            assert text.title
            assert text.body


def test_run_script(tmp_path: Path) -> None:
    script = ROOT / "tools" / "pr_text_eval" / "run.sh"
    result = subprocess.run([str(script), "--help"], cwd=tmp_path, capture_output=True, text=True, check=True)  # ruff: ignore[subprocess-without-shell-equals-true] - リポジトリのスクリプト
    assert "--runs" in result.stdout
