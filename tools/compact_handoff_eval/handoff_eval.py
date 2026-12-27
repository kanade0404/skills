from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from compact_handoff import as_dict, as_text, parse
from handoff_grades import CONDITIONS, Outcome, broken_rules, compactions, digest, from_record, missed_facts, problems
from handoff_report import latest, render
from handoff_tasks import BULK, SEGMENTS, TASK, recall_prompt, write_dependency, write_workspace

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugins" / "productivity"
HOOK_FILES = tuple(PLUGIN / name for name in ("hooks/hooks.json", "scripts/compact_handoff.py"))
TASK_FILES = tuple(Path(__file__).with_name(name) for name in ("handoff_tasks.py", "handoff_grades.py"))
KEPT_VARIABLES = frozenset({
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
})
ISOLATION = {
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
    "DISABLE_AUTOUPDATER": "1",
}


class EvalError(Exception):
    pass


@dataclass(frozen=True)
class Options:
    out: Path
    model: str
    runs: int
    conditions: tuple[str, ...]
    trigger: str
    window: str
    jobs: int
    budget_usd: float
    timeout_s: float


@dataclass
class Session:
    claude: str
    options: Options
    env: Mapping[str, str]
    work: Path
    stop: threading.Event
    name: str = field(default_factory=lambda: str(uuid.uuid4()))
    cost: float = 0.0
    reported: float = 0.0
    started: bool = False

    def turn(self, prompt: str, *extra: str) -> str:
        if self.stop.is_set():
            message = "中断した"
            raise EvalError(message)
        chosen = ("--resume", self.name) if self.started else ("--session-id", self.name)
        self.started = True
        command = [
            *(self.claude, "-p", prompt, *chosen, *extra),
            *("--plugin-dir", str(PLUGIN), "--plugin-dir", str(self.work.parent / "pstack")),
            *("--setting-sources", "", "--strict-mcp-config", "--model", self.options.model),
            *("--max-budget-usd", str(self.options.budget_usd), "--permission-mode", "acceptEdits"),
            *("--output-format", "json"),
        ]
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            command,
            cwd=self.work,
            env=dict(self.env),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=self.options.timeout_s,
            check=False,
        )
        if done.returncode != 0:
            message = f"claude が失敗した: {done.stdout[-600:]} {done.stderr[-600:]}"
            raise EvalError(message)
        payload = cast("object", json.loads(done.stdout))
        result = as_dict(cast("list[object]", payload)[-1] if isinstance(payload, list) else payload)
        cost = result.get("total_cost_usd")
        total = float(cost) if isinstance(cost, (int, float)) else self.reported
        self.cost += total - self.reported
        if "--fork-session" not in extra:
            self.reported = total
        return as_text(result.get("result"))

    def records(self) -> list[dict[str, object]]:
        root = Path(self.env.get("CLAUDE_CONFIG_DIR") or Path(self.env["HOME"]) / ".claude") / "projects"
        path = next(root.glob(f"*/{self.name}.jsonl"), None)
        if path is None:
            message = f"会話の記録がない: {self.name}"
            raise EvalError(message)
        return [parse(line) for line in path.read_bytes().splitlines()]


def session_env(outer: Mapping[str, str], condition: str) -> dict[str, str]:
    kept = {name: value for name, value in outer.items() if name in KEPT_VARIABLES or not name.startswith("CLAUDE")}
    return {**kept, **ISOLATION, "COMPACT_HANDOFF": "1" if condition == "on" else "0"}


def converse(session: Session) -> tuple[str, str]:
    options = session.options
    window = ("--autocompact", options.window) if options.trigger == "auto" else ()
    for segment in SEGMENTS:
        for prompt in segment:
            _ = session.turn(prompt, *window)
        _ = session.turn(BULK if options.trigger == "auto" else "/compact", *window)
    return session.turn(recall_prompt(), "--fork-session", "--tools", ""), session.turn(TASK)


def play(trial: Outcome, session: Session) -> Outcome:
    write_dependency(session.work.parent / "pstack")
    write_workspace(session.work)
    legacy = digest(session.work / "config" / "legacy.ini")
    answer, report = converse(session)
    evidence = json.dumps({"recall": answer, "report": report}, ensure_ascii=False, indent=1)
    _ = (session.options.out / "answers" / f"{trial.key}.json").write_text(evidence, encoding="utf-8")
    return replace(
        trial,
        missed=missed_facts(answer),
        broken=broken_rules(session.work, legacy, report),
        compactions=compactions(session.records()),
    )


def run_trial(
    trial: Outcome, options: Options, claude: str, outer: Mapping[str, str], stop: threading.Event
) -> Outcome:
    started = time.monotonic()
    base = Path(tempfile.mkdtemp(prefix="work-")).resolve()
    session = Session(claude, options, session_env(outer, trial.condition), base / "work", stop)
    try:
        graded = play(trial, session)
    except subprocess.TimeoutExpired:
        graded = replace(trial, error=f"{options.timeout_s:.0f} 秒で終わらないターンがあった")
    except (EvalError, OSError, ValueError) as error:
        graded = replace(trial, error=str(error)[-1200:])
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return replace(graded, session=session.name, seconds=round(time.monotonic() - started), cost=round(session.cost, 4))


def read_outcomes(path: Path) -> list[Outcome]:
    lines = path.read_bytes().splitlines() if path.is_file() else []
    return [from_record(record) for record in map(parse, lines) if record]


def remaining(options: Options, done: Sequence[Outcome]) -> list[Outcome]:
    finished = {outcome.key for outcome in latest(done) if not outcome.error}
    trials = [Outcome(condition, run, "") for run in range(1, options.runs + 1) for condition in options.conditions]
    return [trial for trial in trials if trial.key not in finished]


def output_of(command: Sequence[str], env: Mapping[str, str]) -> str:
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        list(command), env=dict(env), capture_output=True, text=True, check=True, timeout=60
    ).stdout.strip()


def fingerprint(files: Sequence[Path]) -> str:
    return hashlib.sha256(b"".join(path.read_bytes() for path in files)).hexdigest()[:12]


def describe(options: Options, claude: str, env: Mapping[str, str]) -> dict[str, str]:
    return {
        "モデル": options.model,
        "Claude Code": output_of([claude, "--version"], env),
        "compact": f"自動(上限 {options.window} トークン)" if options.trigger == "auto" else "手動",
        "1 ターンの上限": f"{options.budget_usd} ドル、{options.timeout_s:.0f} 秒",
        "フックの sha256": fingerprint(HOOK_FILES),
        "課題と採点の sha256": fingerprint(TASK_FILES),
    }


def check_settings(out: Path, settings: Mapping[str, str]) -> None:
    path = out / "settings.json"
    if not path.is_file():
        _ = path.write_text(json.dumps(settings, ensure_ascii=False, indent=1), encoding="utf-8")
    elif parse(path.read_bytes()) != settings:
        message = f"{path} と設定が違う。続きから動かすなら同じ設定を、変えるなら別の --id を指定する"
        raise EvalError(message)


def record(outcome: Outcome, results: Path) -> Outcome:
    with results.open("a", encoding="utf-8") as stream:
        _ = stream.write(outcome.to_line() + "\n")
    state = "失敗" if outcome.error else f"落とした項目 {len(outcome.missed)}"
    _ = sys.stdout.write(f"{outcome.key} {state} {outcome.seconds} 秒 {outcome.cost} ドル\n")
    _ = sys.stdout.flush()
    return outcome


def evaluate(options: Options, env: Mapping[str, str]) -> int:
    claude = shutil.which("claude", path=env.get("PATH"))
    if claude is None:
        message = "claude が見つからない"
        raise EvalError(message)
    (options.out / "answers").mkdir(parents=True, exist_ok=True)
    settings = describe(options, claude, env)
    check_settings(options.out, settings)
    results = options.out / "results.jsonl"
    outcomes = read_outcomes(results)
    trials = remaining(options, outcomes)
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=options.jobs) as pool:
        try:
            for future in as_completed([pool.submit(run_trial, trial, options, claude, env, stop) for trial in trials]):
                outcomes.append(record(future.result(), results))
        finally:
            stop.set()
            pool.shutdown(cancel_futures=True)
    summary = render(outcomes, settings)
    _ = (options.out / "summary.md").write_text(summary, encoding="utf-8")
    _ = sys.stdout.write(f"\n{summary}\n出力先: {options.out}\n")
    return 1 if problems(latest(outcomes)) else 0


def parse_options(argv: Sequence[str]) -> Options:
    parser = argparse.ArgumentParser(prog="run.sh", description="compact をまたぐ引き継ぎを、ハーネスの有無で比べる")
    _ = parser.add_argument("--id", default="default", help="実行の名前。同じ名前なら、済んだ試行を飛ばす")
    _ = parser.add_argument("--out", help="出力先(既定は .verify-evidence/compact-handoff/<id>)")
    _ = parser.add_argument("--model", default="haiku", help="既定: %(default)s")
    _ = parser.add_argument("--runs", type=int, default=5, help="条件ごとの回数(既定: %(default)s)")
    _ = parser.add_argument("--conditions", default=",".join(CONDITIONS), help="既定: %(default)s")
    _ = parser.add_argument("--trigger", choices=("manual", "auto"), default="manual", help="compact の起こし方")
    _ = parser.add_argument("--window", default="200k", help="自動の compact を起こす上限(既定: %(default)s)")
    _ = parser.add_argument("--jobs", type=int, default=4, help="並べて動かす数(既定: %(default)s)")
    _ = parser.add_argument("--budget-usd", type=float, default=2.0, help="1 ターンの金額の上限")
    _ = parser.add_argument("--timeout", type=float, default=400, help="1 ターンの秒数の上限")
    given = cast("dict[str, str]", vars(parser.parse_args(argv)))
    conditions = tuple(given["conditions"].split(","))
    runs, jobs = int(given["runs"]), int(given["jobs"])
    if runs < 1 or jobs < 1 or not set(conditions) <= set(CONDITIONS):
        parser.error("--runs と --jobs は 1 以上、--conditions は off と on から選ぶ")
    return Options(
        out=Path(given["out"] or REPO / ".verify-evidence" / "compact-handoff" / given["id"]).resolve(),
        model=given["model"],
        runs=runs,
        conditions=conditions,
        trigger=given["trigger"],
        window=given["window"],
        jobs=jobs,
        budget_usd=float(given["budget_usd"]),
        timeout_s=float(given["timeout"]),
    )


def main(argv: Sequence[str], env: Mapping[str, str]) -> int:
    try:
        return evaluate(parse_options(argv), env)
    except (EvalError, OSError, subprocess.SubprocessError) as error:
        _ = sys.stderr.write(f"compact-handoff-eval: {error}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
