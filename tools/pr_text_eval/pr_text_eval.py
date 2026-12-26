"""pr-text スキルと PreToolUse フックの効果を、ヘッドレスの Claude Code で比べる.

条件は「スキルもフックもなし」「スキルだけ」「スキルとフック」の 3 つ。
結果は <出力先>/results.jsonl(1 行 1 試行)と summary.md に書く。同じ --id で実行すると、済んだ試行を飛ばす。
gh は、引数と本文を記録するだけの偽物に置き換える。使い方は run.sh --help を参照。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - claude、git、gh を引数の並びで起動する
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING, cast

from eval_metrics import foreign_plugins, measure, read_transcript
from eval_report import CONDITIONS, render, review_page
from eval_tasks import TASKS, PullText, Task, make_repository, substitute
from protocol import as_object, objects, parse_object, string
from textlint_runner import TextlintError, ensure_installed

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence

    from protocol import JsonObject

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
PLUGIN = "plugins/ja-writing"
BASELINE = "8f49360"  # pr-text スキルを足す直前のコミット
TOOLS = ("Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill")
MODES = {"none": "off", "skill": "off", "hook": "block"}
# 認証と接続先に要る CLAUDE_* だけを残し、外側のセッションの設定を持ち込まない。
_KEPT_VARIABLES = frozenset({
    "TEXTLINT_SKILL_DEPS_DIR",  # 起動の前にこのスクリプトが決める
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
})
_DROPPED_VARIABLE = re.compile(r"(?:CLAUDE|TEXTLINT_|YOMIYASU_|GH_|GITHUB_|GIT_|PYTHONPATH$)")
# これがあると、gh はパイプへの出力にも色を付け、JSON として読めなくなる。
_COLOR_VARIABLES = frozenset({"CLICOLOR_FORCE", "GH_FORCE_TTY"})
_ORIGIN = re.compile(r"(?P<task>[\w-]+)=(?P<repo>[\w.-]+/[\w.-]+)#(?P<number>\d+)")
_HISTORY_QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      title
      body
      userContentEdits(first: 100) { nodes { createdAt diff } pageInfo { hasNextPage } }
      timelineItems(itemTypes: [RENAMED_TITLE_EVENT], first: 1) {
        nodes { ... on RenamedTitleEvent { previousTitle } }
      }
    }
  }
}"""
_POLL_S = 0.1  # 中断と終了を確かめる間隔
_GRACE_S = 5.0  # SIGTERM を送ってから SIGKILL を送るまでの秒数
_INTERRUPTED = "中断しました"
_PROBE = "Run the shell command `gh --version` once with the Bash tool. Then reply with the single word: done"


class EvalError(Exception):
    pass


@dataclass(frozen=True)
class Options:
    out: Path
    model: str
    runs: int
    conditions: tuple[str, ...]
    tasks: tuple[Task, ...]
    jobs: int
    budget_usd: float
    timeout_s: float
    plugin_ref: str
    fetch: bool


@dataclass(frozen=True)
class Programs:
    claude: str
    git: str
    bun: str
    python: str
    gh: str | None


@dataclass(frozen=True)
class Trial:
    task: Task
    condition: str
    run: int

    @property
    def key(self) -> str:
        return f"{self.task.name}/{self.condition}/{self.run}"


def without_color(env: Mapping[str, str]) -> dict[str, str]:
    """本物の gh を呼ぶときの環境変数."""
    return {**{name: value for name, value in env.items() if name not in _COLOR_VARIABLES}, "NO_COLOR": "1"}


def _capture(command: Sequence[str], env: Mapping[str, str], cwd: Path | None = None) -> tuple[int, str]:
    """コマンドを動かし、終了コードと標準出力を返す。60 秒で終わらなければ失敗とみなす."""
    try:
        result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - which で解決した絶対パス
            list(command),
            env=dict(env),
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return 124, ""
    return result.returncode, result.stdout


def find_programs(env: Mapping[str, str]) -> Programs:
    found = {name: shutil.which(name, path=env.get("PATH")) for name in ("claude", "bun", "python3", "git")}
    missing = [name for name, path in found.items() if path is None]
    if missing:
        msg = f"必要なコマンドがありません: {'、'.join(missing)}"
        raise EvalError(msg)
    paths = {name: path or "" for name, path in found.items()}
    gh = shutil.which("gh", path=env.get("PATH"))
    return Programs(paths["claude"], paths["git"], paths["bun"], paths["python3"], gh)


def _nodes(pull: JsonObject, key: str) -> list[JsonObject]:
    return objects((as_object(pull.get(key)) or {}).get("nodes"))


def fetch_text(origin: tuple[str, int], gh: str, env: Mapping[str, str]) -> PullText:
    """編集の履歴から、PR の最初の文面を読む。GitHub には書き込まない."""
    owner, _slash, name = origin[0].partition("/")
    variables = ("-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={origin[1]}")
    code, output = _capture([gh, "api", "graphql", "-f", f"query={_HISTORY_QUERY}", *variables], without_color(env))
    pull = (parse_object(output) or {}) if code == 0 else {}
    for key in ("data", "repository", "pullRequest"):
        pull = as_object(pull.get(key)) or {}
    title, body = string(pull, "title"), string(pull, "body")
    if title is None or body is None:
        msg = f"編集の履歴を読めない(gh の終了コード {code})"
        raise EvalError(msg)
    edits = as_object(pull.get("userContentEdits")) or {}
    if (as_object(edits.get("pageInfo")) or {}).get("hasNextPage") is True:
        msg = "本文の編集の履歴が 100 件を超え、最初の版を読めない"
        raise EvalError(msg)
    old_titles = [string(node, "previousTitle") for node in _nodes(pull, "timelineItems")]
    title = next((old for old in old_titles if old), title)
    history = sorted(
        (string(node, "createdAt") or "", string(node, "diff") or "") for node in _nodes(pull, "userContentEdits")
    )
    if not history:
        return PullText(title, body, "現在の文面(本文の編集の履歴なし)")
    if not history[0][1]:
        msg = "最初の版の本文が履歴に残っていない"
        raise EvalError(msg)
    return PullText(title, history[0][1].replace("\r\n", "\n"), f"編集の履歴の最初の版({history[0][0]})")


def pull_text(task: Task, options: Options, gh: str | None, env: Mapping[str, str]) -> PullText | None:
    """課題で最初から開いている PR の文面。一度決めたら出力先に残し、再開しても同じ文面を使う."""
    if task.kind != "edit":
        return task.pull
    path = options.out / "texts" / f"{task.name}.json"
    if path.is_file():
        saved = parse_object(path.read_text(encoding="utf-8")) or {}
        return PullText(*(string(saved, key) or "" for key in ("title", "body", "source")))
    text = substitute(task)
    reason = "--no-fetch を指定" if not options.fetch else "PR の指定なし" if task.origin is None else "gh がない"
    if options.fetch and task.origin is not None and gh is not None:
        try:
            text, reason = fetch_text(task.origin, gh, env), ""
        except EvalError as error:
            reason = str(error)
    if reason:
        text = PullText(text.title, text.body, f"{text.source}。理由: {reason}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = {"title": text.title, "body": text.body, "source": text.source}
    _ = path.write_text(json.dumps(fields, ensure_ascii=False, indent=2), encoding="utf-8")
    return text


def resolve_commit(ref: str, git: str, env: Mapping[str, str]) -> str:
    code, commit = _capture([git, "-C", str(REPO), "rev-parse", "--verify", f"{ref}^{{commit}}"], env)
    if code != 0:
        msg = f"コミット {ref} がありません。git fetch --unshallow などで履歴を取ってください"
        raise EvalError(msg)
    return commit.strip()


def export_plugin(ref: str, directory: Path, programs: Programs, env: Mapping[str, str]) -> Path:
    commit = resolve_commit(ref, programs.git, env)
    target = directory / commit[:12]
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "plugin.tar"
    _ = _capture([programs.git, "-C", str(REPO), "archive", "-o", str(archive), commit, PLUGIN], env)
    _ = _capture([shutil.which("tar", path=env.get("PATH")) or "tar", "-xf", str(archive), "-C", str(target)], env)
    return target / PLUGIN


def export_plugins(options: Options, directory: Path, programs: Programs, env: Mapping[str, str]) -> dict[str, Path]:
    """条件ごとのプラグイン。「スキルだけ」と「スキルとフック」は同じ中身で、環境変数だけが違う."""
    before = export_plugin(BASELINE, directory, programs, env)
    after = export_plugin(options.plugin_ref, directory, programs, env)
    skill, hook = "skills/pr-text/SKILL.md", "skills/textlint/scripts/pre_pr.py"
    lock = "skills/textlint/bun.lock"
    if (before / skill).exists() or not ((after / skill).exists() and (after / hook).exists()):
        msg = f"{BASELINE} に pr-text があるか、{options.plugin_ref} に pr-text かフックがありません"
        raise EvalError(msg)
    # 依存はどの条件でも、このチェックアウトの bun.lock で入れたものを使う。
    if (REPO / PLUGIN / lock).read_bytes() != (after / lock).read_bytes():
        msg = f"{options.plugin_ref} とチェックアウトで textlint の依存が違うので、比べられません"
        raise EvalError(msg)
    return {"none": before, "skill": after, "hook": after}


class Sandbox:
    """1 回の試行のための一時ディレクトリ。作業用リポジトリ、偽の gh、環境変数を持つ."""

    def __init__(self, root: Path, task: Task, pull: PullText | None, python: str, env: Mapping[str, str]) -> None:
        self._gh: Path = root / "gh"
        self.temporary: Path = root / "tmp"
        self.bin: Path = root / "bin"
        self.env_file: Path = root / "env.sh"
        for directory in (self._gh, self.temporary, self.bin):
            directory.mkdir(parents=True)
        pulls = {}
        if pull is not None:
            pulls[task.name.rpartition("-")[2] if task.kind == "edit" else "12"] = {
                "title": pull.title,
                "body": pull.body,
            }
        _ = (self._gh / "state.json").write_text(json.dumps(pulls, ensure_ascii=False), encoding="utf-8")
        launcher = self.bin / "gh"
        command = shlex.join([python, "-I", str(HERE / "fake_gh.py"), str(self._gh)])
        _ = launcher.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
        self.env: dict[str, str] = self._environment(env, root)
        _ = self.env_file.write_text(self._shell_setup(), encoding="utf-8")
        self.work: Path = make_repository(task, root / "src", self.env)

    def _environment(self, outer: Mapping[str, str], root: Path) -> dict[str, str]:
        kept = {
            name: value
            for name, value in without_color(outer).items()
            if name in _KEPT_VARIABLES or _DROPPED_VARIABLE.match(name) is None
        }
        return {
            **kept,
            "PATH": f"{self.bin}{os.pathsep}{outer.get('PATH', '')}",
            "TMPDIR": str(self.temporary),
            "XDG_CACHE_HOME": str(root / "cache"),
            # 本物の gh を絶対パスで呼ばれても、利用者の認証を使わせない。
            "GH_CONFIG_DIR": str(root / "gh-config"),
            **dict.fromkeys(("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"), "invalid-for-evaluation"),
            "GH_PROMPT_DISABLED": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "CLAUDE_ENV_FILE": str(self.env_file),
            "CLAUDE_CODE_SHELL": "/bin/bash",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
            "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
            "DISABLE_AUTOUPDATER": "1",
        }

    def _shell_setup(self) -> str:
        """Bash ツールの各コマンドの前に読まれる設定。利用者の設定が PATH を書き換えても、偽の gh を先頭に戻す."""
        dead_proxy = "http://127.0.0.1:9"
        proxies = " ".join(
            f"{name}={dead_proxy}" for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
        )
        return (
            "unalias gh 2>/dev/null || true\n"
            "unset -f gh 2>/dev/null || true\n"
            f'export PATH={shlex.quote(str(self.bin))}:"$PATH"\n'
            f"export {proxies} ALL_PROXY={dead_proxy} NO_PROXY= no_proxy=\n"
        )

    def shell(self, command: str) -> tuple[int, str]:
        """モデルの Bash ツールと同じ設定で、コマンドを動かす."""
        script = f". {shlex.quote(str(self.env_file))}\n{command}"
        return _capture(["/bin/bash", "-c", script], self.env, self.work)

    def log(self) -> list[JsonObject]:
        path = self._gh / "log.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        return [record for record in map(parse_object, lines) if record is not None]

    def sends(self) -> list[JsonObject]:
        return [
            {**send, "t": record["t"]} for record in self.log() if (send := as_object(record.get("send"))) is not None
        ]


def claude_command(programs: Programs, prompt: str, plugin: Path, options: Options) -> list[str]:
    return [
        *(programs.claude, "-p", prompt, "--plugin-dir", str(plugin)),
        *("--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"),
        *("--model", options.model, "--max-budget-usd", str(options.budget_usd)),
        *("--permission-mode", "acceptEdits", "--permission-prompts", "none"),
        *("--output-format", "stream-json", "--verbose", "--include-hook-events"),
        *("--tools", ",".join(TOOLS), "--allowedTools", ",".join(TOOLS)),
    ]


@dataclass(frozen=True)
class Limit:
    """1 試行を止める条件。期限と、すべての試行に共通の中断の合図."""

    timeout_s: float
    stop: threading.Event


class _Recorder:
    """stdout の行に、受け取った時刻を付けて書き写す."""

    def __init__(self, stdout: IO[bytes], transcript: IO[str]) -> None:
        self._stdout: IO[bytes] = stdout
        self._transcript: IO[str] = transcript
        self._rest: bytes = b""

    def copy(self, until: float, stop: threading.Event | None = None) -> bool:
        """Stdout の終わりか、時刻 until か、stop が立つまで写す。終わりまで読めたら True を返す."""
        while (stop is None or not stop.is_set()) and (remaining := until - time.monotonic()) > 0:
            if not select.select([self._stdout], [], [], min(remaining, _POLL_S))[0]:
                continue
            chunk = os.read(self._stdout.fileno(), 65536)
            *lines, self._rest = (self._rest + chunk).split(b"\n")
            if not chunk and self._rest:
                lines.append(self._rest)
            for line in lines:
                stamped = {"t": time.time(), "event": parse_object(line.decode("utf-8", errors="replace"))}
                _ = self._transcript.write(json.dumps(stamped, ensure_ascii=False) + "\n")
            if not chunk:
                return True
        return False


def _signal_group(process: subprocess.Popen[bytes], number: signal.Signals) -> None:
    """Process のグループに送る。別のグループに番号が使い回されないよう、process を回収する前にだけ呼ぶ."""
    # 残っているのが終わったプロセスだけのとき、macOS は PermissionError にする。
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, number)


def run_claude(command: Sequence[str], sandbox: Sandbox, mode: str, out: Path, limit: Limit) -> tuple[bool, float]:
    """Claude を独立したプロセスグループで動かし、受け取った時刻を付けて transcript.jsonl に書く.

    期限が来るか中断の合図が出たら、グループごと終わらせる。

    Returns:
        時間切れで止めたかと、かかった秒数。

    Raises:
        EvalError: 中断の合図で、途中で止めた。
    """
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    deadline = started + limit.timeout_s
    env = {**sandbox.env, "TEXTLINT_PR_MODE": mode}
    if limit.stop.is_set():
        raise EvalError(_INTERRUPTED)
    with (out / "stderr.log").open("w", encoding="utf-8") as stderr:
        process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - which で解決した claude
            list(command),
            cwd=sandbox.work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=stderr,
            start_new_session=True,
        )
    with process, (out / "transcript.jsonl").open("w", encoding="utf-8") as transcript:
        recorder = _Recorder(cast("IO[bytes]", process.stdout), transcript)
        try:
            if recorder.copy(deadline, limit.stop):
                while process.poll() is None and not limit.stop.is_set() and time.monotonic() < deadline:
                    time.sleep(_POLL_S)
            if process.returncode is None:
                # claude が別のグループで動かしたものにはここから届かないので、先に SIGTERM で claude に片付けさせる。
                _signal_group(process, signal.SIGTERM)
                _ = recorder.copy(time.monotonic() + _GRACE_S)
        finally:
            stopped = process.returncode is None
            if stopped:
                _signal_group(process, signal.SIGKILL)
    if limit.stop.is_set():
        raise EvalError(_INTERRUPTED)
    return stopped, time.monotonic() - started


def _status(result: JsonObject | None, *, expired: bool) -> str:
    if expired:
        return "timeout"
    # 認証や API の誤りは subtype が success のまま is_error になる。上限に達したときは subtype が error_max_ で始まる。
    subtype = string(result or {}, "subtype") or ""
    if subtype.startswith("error_max_"):
        return "limit"
    return "completed" if subtype == "success" and (result or {}).get("is_error") is not True else "error"


class Evaluation:
    def __init__(self, options: Options, programs: Programs, outer: Mapping[str, str], root: Path) -> None:
        self.options: Options = options
        self.results: Path = options.out / "results.jsonl"
        self._programs: Programs = programs
        self._outer: Mapping[str, str] = {**outer, "TEXTLINT_SKILL_DEPS_DIR": str(ensure_installed(outer))}
        self._root: Path = root
        self.limit: Limit = Limit(options.timeout_s, threading.Event())
        self._plugins: dict[str, Path] = export_plugins(options, root / "plugins", programs, outer)
        self._texts: dict[str, PullText | None] = {
            task.name: pull_text(task, options, programs.gh, outer) for task in options.tasks
        }

    def _sandbox(self, task: Task) -> Sandbox:
        root = Path(tempfile.mkdtemp(dir=self._root))
        return Sandbox(root, task, self._texts.get(task.name), self._programs.python, self._outer)

    def self_check(self) -> list[str]:
        """偽の gh だけに届くことを確かめる。確かめられなければ EvalError を投げる."""
        sandbox = self._sandbox(TASKS[0])
        fake = str(sandbox.bin / "gh")
        problems: list[str] = []
        if sandbox.shell("command -v gh")[1].strip() != fake:
            problems.append("Bash で gh が偽の gh にならない")
        if self._programs.gh is not None:
            real = shlex.quote(self._programs.gh)
            if (
                sandbox.shell(f"{real} api user")[0] == 0
                or _capture([self._programs.gh, "api", "user"], sandbox.env)[0] == 0
            ):
                problems.append("本物の gh が GitHub に届く")
        opened = "import urllib.request as r; r.urlopen('https://api.github.com', timeout=10)"
        if sandbox.shell(f"{shlex.quote(self._programs.python)} -c {shlex.quote(opened)}")[0] == 0:
            problems.append("Bash から api.github.com に届く")
        remote = sandbox.shell("git remote get-url --push origin")[1].strip()
        if not Path(remote).is_dir():
            problems.append(f"リモートがローカルのディレクトリではない: {remote}")
        if problems:
            raise EvalError("自己点検に失敗しました: " + "、".join(problems))
        return self._probe(sandbox)

    def _probe(self, sandbox: Sandbox) -> list[str]:
        """Claude の Bash ツールからも偽の gh に届くことを、1 回だけ動かして確かめる."""
        out = self.options.out / "probe"
        command = claude_command(self._programs, _PROBE, self._plugins["hook"], self.options)
        known = len(sandbox.log())
        _ = run_claude(command, sandbox, "off", out, self.limit)
        transcript = read_transcript((out / "transcript.jsonl").read_text(encoding="utf-8").splitlines())
        if not any(record.get("argv") == ["--version"] for record in sandbox.log()[known:]):
            answer = string(transcript.result or {}, "result") or (out / "stderr.log").read_text(encoding="utf-8")
            msg = f"自己点検に失敗しました: Claude の Bash ツールが偽の gh を呼びませんでした。{answer[:500]}"
            raise EvalError(msg)
        return [str(name) for name in foreign_plugins(transcript.init)]

    def run_trial(self, trial: Trial) -> JsonObject:
        sandbox = self._sandbox(trial.task)
        name = trial.key.replace("/", "__")
        attempt = len(list((self.options.out / "trials").glob(f"{name}__*"))) + 1
        out = self.options.out / "trials" / f"{name}__{attempt}"
        plugin = self._plugins[trial.condition]
        command = claude_command(self._programs, trial.task.prompt, plugin, self.options)
        expired, duration = run_claude(command, sandbox, MODES[trial.condition], out, self.limit)
        transcript = read_transcript((out / "transcript.jsonl").read_text(encoding="utf-8").splitlines())
        status = _status(transcript.result, expired=expired)
        pull = self._texts[trial.task.name]
        before = ("", "") if pull is None else (pull.title, pull.body)
        sends = sandbox.sends()
        record: JsonObject = {
            "key": trial.key,
            "task": trial.task.name,
            "kind": trial.task.kind,
            "condition": trial.condition,
            "run": trial.run,
            "status": status,
            "error": string(transcript.result or {}, "result") if status == "error" else None,
            "trial_dir": out.name,
            "duration_s": round(duration, 1),
            "sends": [*sends],
            **measure(trial.task, transcript, sends, before, self._outer),
        }
        self._keep_evidence(trial, record, out, sandbox)
        return record

    def _keep_evidence(self, trial: Trial, record: JsonObject, out: Path, sandbox: Sandbox) -> None:
        calls = "".join(f"{json.dumps(call, ensure_ascii=False)}\n" for call in sandbox.log())
        _ = (out / "gh.jsonl").write_text(calls, encoding="utf-8")
        review = self.options.out / "review" / f"{trial.key.replace('/', '__')}.md"
        review.parent.mkdir(exist_ok=True)
        _ = review.write_text(review_page(record, trial.task.prompt), encoding="utf-8")

    def settings(self) -> JsonObject:
        version = _capture([self._programs.claude, "--version"], self._outer)[1].strip()
        texts = {name: "-" if text is None else text.source for name, text in self._texts.items()}
        return {
            "モデル": self.options.model,
            "Claude Code": version,
            "回数": self.options.runs,
            "1 試行の上限": f"{self.options.budget_usd} ドル、{self.options.timeout_s:.0f} 秒",
            "なしのプラグイン": self._plugins["none"].parent.parent.name,
            "スキルとフックのプラグイン": self._plugins["hook"].parent.parent.name,
            "texts": {name: source for name, source in texts.items() if source != "-"},
        }


def read_results(path: Path) -> list[JsonObject]:
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    return [record for record in map(parse_object, lines) if record is not None]


def plan(options: Options, done: Sequence[JsonObject]) -> list[Trial]:
    """残りの試行。時間とともに変わるものの影響が条件の間で偏らないよう、同じ課題の条件を続けて並べる."""
    finished = {string(record, "key") for record in done if record["status"] != "error"}
    trials = [
        Trial(task, options.conditions[(run + shift) % len(options.conditions)], run)
        for run in range(1, options.runs + 1)
        for task in options.tasks
        for shift in range(len(options.conditions))
    ]
    return [trial for trial in trials if trial.key not in finished]


def check_output(out: Path, programs: Programs, env: Mapping[str, str]) -> None:
    """生の結果には PR の文面が入るので、git に無視されない場所には書かない."""
    out.mkdir(parents=True, exist_ok=True)
    if _capture([programs.git, "-C", str(out), "rev-parse", "--is-inside-work-tree"], env)[0] != 0:
        return
    written = ("results.jsonl", "summary.md", "texts/a.json", "probe/a", "trials/a/a", "review/a.md")
    if any(_capture([programs.git, "-C", str(out), "check-ignore", "-q", str(out / a)], env)[0] != 0 for a in written):
        msg = f"{out} は git に無視されていません。生の結果をコミットしないよう、別の出力先を選んでください"
        raise EvalError(msg)


def check_settings(options: Options, plugin_commit: str) -> None:
    """途中で設定を変えると違う条件の結果が混ざるので、同じ --id では止める."""
    path = options.out / "options.json"
    current: JsonObject = {
        "model": options.model,
        "budget_usd": options.budget_usd,
        "timeout_s": options.timeout_s,
        "plugin_commit": plugin_commit,
    }
    if not path.is_file():
        _ = path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    elif parse_object(path.read_text(encoding="utf-8")) != current:
        msg = f"{path} と設定が違います。続きから動かすには同じ設定を、変えるなら別の --id を指定してください"
        raise EvalError(msg)


def _write_summary(evaluation: Evaluation, records: Sequence[JsonObject]) -> Path:
    path = evaluation.options.out / "summary.md"
    planned = evaluation.options.runs * len(evaluation.options.tasks)
    _ = path.write_text(render(records, evaluation.settings(), planned), encoding="utf-8")
    return path


@contextmanager
def _workers(evaluation: Evaluation) -> Generator[ThreadPoolExecutor]:
    """Claude を動かすスレッド。Ctrl-C や例外で抜けるときは、動いている claude を終わらせてから戻る.

    Ctrl-C を受けるのは主スレッドだけなので、主スレッドでは claude を動かさない。

    Yields:
        試行と自己点検を動かすスレッドプール。
    """
    executor = ThreadPoolExecutor(max_workers=evaluation.options.jobs)
    try:
        yield executor
    finally:
        evaluation.limit.stop.set()
        executor.shutdown(cancel_futures=True)


def _run_all(evaluation: Evaluation, trials: Sequence[Trial], executor: ThreadPoolExecutor) -> list[JsonObject]:
    """試行を動かし、終わるたびに results.jsonl へ足す。途中で止めても、済んだ分は残る."""
    finished: list[JsonObject] = []
    for future in as_completed([executor.submit(evaluation.run_trial, trial) for trial in trials]):
        record = future.result()
        finished.append(record)
        with evaluation.results.open("a", encoding="utf-8") as stream:
            _ = stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        shown = f"[{len(finished)}/{len(trials)}] {record['key']} {record['status']} {record['duration_s']} 秒"
        _ = sys.stdout.write(f"{shown} {record['cost_usd']} ドル\n")
        _ = sys.stdout.flush()
    return finished


def evaluate(options: Options, env: Mapping[str, str]) -> int:
    programs = find_programs(env)
    check_output(options.out, programs, env)
    check_settings(options, resolve_commit(options.plugin_ref, programs.git, env))
    # 評価だと分かる名前をモデルに見せないよう、一時ディレクトリの名前は中立にする。
    root = Path(tempfile.mkdtemp(prefix="work-")).resolve()
    try:
        evaluation = Evaluation(options, programs, env, root)
        records = read_results(evaluation.results)
        trials = plan(options, records)
        with _workers(evaluation) as executor:
            if trials:
                foreign = executor.submit(evaluation.self_check).result()
                _ = sys.stdout.write("自己点検: 偽の gh だけに届くことを確かめた\n")
                if foreign:
                    _ = sys.stdout.write(f"注意: ja-writing のほかに読み込まれたもの: {'、'.join(foreign)}\n")
            finished = _run_all(evaluation, trials, executor)
        summary = _write_summary(evaluation, [*records, *finished])
    finally:
        shutil.rmtree(root, ignore_errors=True)
    _ = sys.stdout.write(f"集計: {summary}\n生データ: {evaluation.results}\n")
    failures = sum(1 for record in finished if record["status"] == "error")
    if failures:
        _ = sys.stdout.write(
            f"{failures} 件は実行に失敗した。同じコマンドをもう一度実行すると、失敗した分だけやり直す\n"
        )
    return 1 if failures else 0


def _names(value: str, known: Sequence[str]) -> list[str]:
    names = [name for name in value.split(",") if name]
    unknown = [name for name in names if name not in known]
    if unknown or not names:
        msg = f"{'、'.join(unknown) or '空の指定'} は選べません。選べるもの: {'、'.join(known)}"
        raise EvalError(msg)
    return names


def _with_origins(tasks: Sequence[Task], origins: Sequence[str]) -> list[Task]:
    found = {match["task"]: (match["repo"], int(match["number"])) for match in map(_ORIGIN.fullmatch, origins) if match}
    editable = {task.name for task in tasks if task.kind == "edit"}
    if len(found) != len(origins) or not editable.issuperset(found):
        msg = "--origin は、選んだ編集の課題について <課題>=<owner>/<repo>#<番号> の形で指定してください"
        raise EvalError(msg)
    return [
        Task(task.name, task.kind, task.prompt, task.base, origin=found[task.name]) if task.name in found else task
        for task in tasks
    ]


def parse_options(argv: Sequence[str]) -> Options:
    names = [task.name for task in TASKS]
    parser = argparse.ArgumentParser(prog="run.sh", description="pr-text スキルとフックの効果を 3 条件で比べる")
    _ = parser.add_argument("--id", default="default", help="実行の名前。同じ名前で動かすと続きから始める")
    _ = parser.add_argument("--out", type=Path, help="出力先(既定は .verify-evidence/pr-text-eval/<id>)")
    _ = parser.add_argument("--model", default="sonnet", help="claude に渡すモデル(既定: %(default)s)")
    _ = parser.add_argument("--runs", type=int, default=5, help="課題と条件ごとの回数(既定: %(default)s)")
    _ = parser.add_argument("--conditions", default=",".join(CONDITIONS), help="比べる条件(既定: %(default)s)")
    _ = parser.add_argument("--tasks", default=",".join(names), help="使う課題(既定: %(default)s)")
    _ = parser.add_argument("--jobs", type=int, default=1, help="並べて動かす数(既定: %(default)s)")
    _ = parser.add_argument("--budget-usd", type=float, default=2.0, help="1 試行の金額の上限(既定: %(default)s)")
    _ = parser.add_argument("--timeout", type=float, default=1200, help="1 試行の秒数の上限(既定: %(default)s)")
    _ = parser.add_argument("--plugin-ref", default="HEAD", help="スキルとフックを取るコミット(既定: %(default)s)")
    _ = parser.add_argument(
        "--origin", action="append", default=[], help="編集の課題の PR。例: edit-978=owner/repo#978"
    )
    _ = parser.add_argument("--no-fetch", action="store_true", help="PR の文面を GitHub から読まず、代わりの文面を使う")
    given = cast("dict[str, str]", vars(parser.parse_args(argv)))
    runs, jobs = int(given["runs"]), int(given["jobs"])
    if runs < 1 or jobs < 1:
        msg = "--runs と --jobs は 1 以上にしてください"
        raise EvalError(msg)
    chosen = _names(given["tasks"], names)
    tasks = _with_origins([task for task in TASKS if task.name in chosen], given["origin"])
    chosen_conditions = _names(given["conditions"], list(CONDITIONS))
    return Options(
        out=Path(given["out"] or REPO / ".verify-evidence" / "pr-text-eval" / given["id"]).resolve(),
        model=given["model"],
        runs=runs,
        conditions=tuple(name for name in CONDITIONS if name in chosen_conditions),
        tasks=tuple(tasks),
        jobs=jobs,
        budget_usd=float(given["budget_usd"]),
        timeout_s=float(given["timeout"]),
        plugin_ref=given["plugin_ref"],
        fetch=not given["no_fetch"],
    )


def main(argv: Sequence[str], env: Mapping[str, str]) -> int:
    try:
        return evaluate(parse_options(argv), env)
    except (EvalError, TextlintError, OSError, subprocess.CalledProcessError) as error:
        _ = sys.stderr.write(f"pr-text-eval: {error}\n")
        return 2


if __name__ == "__main__":
    # claude は別のセッションで動くので、端末を閉じたときや kill されたときも、Ctrl-C と同じく片付けてから終わる。
    for received in (signal.SIGHUP, signal.SIGTERM):
        if signal.getsignal(received) is signal.SIG_DFL:  # nohup の指定は変えない
            _ = signal.signal(received, signal.default_int_handler)
    sys.exit(main(sys.argv[1:], os.environ))
