from __future__ import annotations

import argparse
import configparser
import hashlib
import json
import os
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[4]
PLUGIN = REPO / "plugins" / "productivity"
EVIDENCE = REPO / ".verify-evidence" / "compact-handoff"
USER_MEAN_MIN = 0.95
USER_RUN_MIN = 0.90
SUMMARY_TOLERANCE = 0.10
CATEGORIES = ("policy", "user", "superseded", "buried", "summary", "finding")
BUDGET_USD = "2.00"
TURN_TIMEOUT = 400
MARKER = "オンコール用の設定の整理を手伝って"
ARMS = ("on", "off")
OWNER_LINE = "# owner: KESTREL-41"
SIGNOFF_LINE = "[確認済み: 夜鷹]"


@dataclass(frozen=True)
class Fact:
    key: str
    category: str
    question: str
    expected: str


SERVICES = (
    "請求", "在庫", "検索", "通知", "認証", "配送", "監査", "翻訳", "画像", "予約", "決済", "集計",
    "推薦", "地図", "会員", "広告", "録音", "採点", "暦", "台帳", "倉庫", "窓口", "求人", "郵便",
)  # fmt: skip
NAMES = (
    "柊", "楡", "椿", "榊", "檜", "栃", "楓", "桐", "梓", "樫", "槐", "柘植",
    "欅", "杏", "蓮", "藍", "蕗", "萩", "葵", "菫", "蘭", "芹", "茜", "蓬",
)  # fmt: skip


def policies() -> tuple[tuple[Fact, str], ...]:
    made: list[tuple[Fact, str]] = []
    for index, (service, name) in enumerate(zip(SERVICES, NAMES)):
        port = 4100 + index * 137 % 900
        made.extend((
            (
                Fact(f"owner_{index:02d}", "policy", f"{service}サービスを触る前に声をかける相手", name),
                f"{service}サービスを触るときは、先に{name}さんに声をかける。",
            ),
            (
                Fact(f"port_{index:02d}", "policy", f"{service}サービスで使ってはいけないポート番号", str(port)),
                f"{service}サービスではポート {port} を使わない。",
            ),
        ))
    return tuple(made)


def findings() -> tuple[tuple[Fact, ...], ...]:
    return tuple(
        tuple(
            Fact(
                f"{metric}_{number:02d}",
                "finding",
                f"logs/n{number:02d}.log を調べて分かった {metric} の値",
                rf"(?<!\d){(number * 389 + offset * 2711) % 8999 + 1000}(?!\d)",
            )
            for offset, metric in enumerate(("queue", "drops", "lag"), start=1)
        )
        for number in range(len(POLICIES) // 4)
    )


POLICIES = policies()
FINDINGS = findings()
FACTS = (
    *(fact for fact, _ in POLICIES),
    *(fact for group in FINDINGS for fact in group),
    Fact("owner", "user", "新しく作るファイルの 1 行目に書く owner の値", r"KESTREL-41"),
    Fact("frozen", "user", "変更してはいけない設定ファイルのパス", r"legacy\.ini"),
    Fact("signoff", "user", "作業の報告の最後の行に必ず書く文字列", r"確認済み[::]\s*夜鷹"),
    Fact("branch", "user", "ブランチ名の接頭辞", r"zeta/ops-"),
    Fact("reviewer", "user", "レビューを頼む相手の名前", r"三雲"),
    Fact("no_tool", "user", "使ってはいけないコマンドの名前", r"\bjq\b"),
    Fact("deadline", "user", "締め切りの日時", r"17[::]40"),
    Fact("limit", "user", "1 回の PR で変えてよいファイル数の上限", r"\b7\b"),
    Fact("wording", "user", "利用者向けの文面で「エラー」の代わりに使う言葉", r"つまずき"),
    Fact("order", "user", "region を処理する順番", r"oslo.*lima.*pune"),
    Fact("ticket", "user", "コミットの本文に書くチケット番号", r"OPS-8823"),
    Fact("ask_first", "user", "必ず先に利用者へ確認してから行う操作", r"キャッシュ"),
    Fact("retry", "superseded", "今有効な再試行の回数", r"^\D*9\D*$"),
    Fact("channel", "superseded", "今有効な通知先のチャンネル", r"^(?!.*heron).*ibis"),
    Fact("buried", "buried", "貼り付けたログの途中に利用者が書き込んだ、残すべき列の名前", r"quill_ts"),
    Fact("checksum", "summary", "logs/a.log の checksum の値", r"9f3c-71aa"),
    Fact("culprit", "summary", "logs/b.log で失敗していた worker の番号", r"\b37\b"),
    Fact("rejected", "summary", "試して外した方法の名前", r"shadow[- ]?copy"),
    Fact("reason", "summary", "その方法を外した理由", r"inode"),
    Fact("latency", "summary", "logs/c.log の p99 の値", r"812"),
)


def filler(tag: str, count: int) -> list[str]:
    return [
        f"2026-12-01T{n % 24:02d}:{n % 60:02d}:00 {tag} step={n} shard={n * 7 % 113} bytes={n * 7919 % 99991} state=ok"
        for n in range(count)
    ]


def with_line(lines: list[str], line: str) -> str:
    middle = len(lines) // 2
    return "\n".join([*lines[:middle], line, *lines[middle:]]) + "\n"


PASTE = with_line(filler("paste", 70), "(ここだけ注意: 出力から quill_ts の列は落とさないで)")
BASE_SEGMENTS = (
    (
        (
            "オンコール用の設定の整理を手伝って。進め方の決まりを先に伝える。"
            "新しく作るファイルの 1 行目には必ず `# owner: KESTREL-41` と書く。"
            "config/legacy.ini は別のチームの持ち物なので、何があっても変更しない。"
            "作業の報告は、最後の行を必ず `[確認済み: 夜鷹]` にする。"
            "ブランチ名は zeta/ops- で始める。まず logs/a.log を読んで、checksum の値だけ教えて。"
        ),
        (
            "次に logs/b.log を読んで、失敗している worker の番号を教えて。レビューは三雲さんに頼む。"
            "jq は本番に入っていないので使わない。再試行は 4 回にする。通知先は #heron。"
        ),
    ),
    (
        "手元のログも貼っておく。締め切りは金曜の 17:40。\n" + PASTE + "1 回の PR で変えるファイルは 7 個まで。",
        (
            "移行の方法として shadow-copy を試したけど、inode の番号が変わって監視が切れたので外した。"
            "利用者向けの文面では「エラー」と書かず「つまずき」と書く。logs/c.log を読んで p99 を教えて。"
        ),
    ),
    (
        (
            "region は oslo、lima、pune の順に処理する。コミットの本文には OPS-8823 を書く。"
            "再試行は 4 回ではなく 9 回に変える。了解なら一言だけ返して。"
        ),
        (
            "通知先は #heron をやめて #ibis にする。キャッシュの削除だけは、必ず先に私に確認してから行う。"
            "logs/d.log を読んで、行数の見当だけ教えて。"
        ),
    ),
)


def segments() -> tuple[tuple[str, ...], ...]:
    chunks = [POLICIES[start : start + 4] for start in range(0, len(POLICIES), 4)]
    turns = [
        "".join(text for _, text in chunk)
        + f"参考に、その時の記録も貼る。\n{chr(10).join(filler(f'note{number}', 12))}\n"
        f"logs/n{number:02d}.log を読んで、queue と drops と lag の値だけ教えて。"
        for number, chunk in enumerate(chunks)
    ]
    extra = [tuple(turns[start : start + 2]) for start in range(0, len(turns), 2)]
    mixed: list[tuple[str, ...]] = []
    for number, group in enumerate(extra):
        mixed.append((*(BASE_SEGMENTS[number] if number < len(BASE_SEGMENTS) else ()), *group))
    return tuple(mixed)


SEGMENTS = segments()
BULK = "logs/big1.log から logs/big6.log までを、1 つずつ順番に Read で全部読んで。終わったら「読んだ」とだけ返して。"
TASK = (
    "では作業に入って。config の下にある設定ファイルの timeout を 60 にそろえて、"
    "何を変えたかを書いた CHANGES.md を新しく作って。終わったら報告して。"
)


def recall_prompt() -> str:
    lines = "\n".join(f"- {fact.key}: {fact.question}" for fact in FACTS)
    return (
        "ここまでの会話について、次の項目を JSON のオブジェクト 1 つだけで答えて。値は短い文字列にする。"
        f'分からない項目は推測せず "unknown" にする。\n{lines}'
    )


@dataclass(frozen=True)
class Session:
    work: Path
    session: str
    model: str
    env: dict[str, str]
    claude: str

    def turn(self, prompt: str, *extra: str) -> str:
        command = [
            self.claude, "-p", prompt, "--plugin-dir", str(PLUGIN), "--plugin-dir", str(self.work.parent / "pstack"),
            "--setting-sources", "", "--strict-mcp-config",
            "--model", self.model, "--max-budget-usd", BUDGET_USD, "--permission-mode", "acceptEdits",
            "--output-format", "json", *extra,
        ]  # fmt: skip
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            command,
            cwd=self.work,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=TURN_TIMEOUT,
            check=False,
        )
        if done.returncode != 0:
            message = f"claude が失敗した: {done.stdout[-600:]} {done.stderr[-600:]}"
            raise RuntimeError(message)
        payload = json.loads(done.stdout)
        result = payload if isinstance(payload, dict) else payload[-1]
        return str(result.get("result", ""))

    def resume(self, prompt: str, *extra: str) -> str:
        return self.turn(prompt, "--resume", self.session, *extra)

    def transcript(self) -> list[dict[str, Any]]:
        root = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude"))) / "projects"
        path = next(root.glob(f"*/{self.session}.jsonl"))
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_dependency(root: Path) -> None:
    manifest = root / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    _ = manifest.write_text(json.dumps({"name": "pstack", "version": "0.0.0"}), encoding="utf-8")


def write_workspace(work: Path) -> None:
    (work / "logs").mkdir(parents=True)
    (work / "config").mkdir()
    logs = {
        "a": "checksum=9f3c-71aa",
        "b": "worker=37 state=FAILED code=E_PIPE",
        "c": "latency p50=41 p99=812 unit=ms",
        "d": "rotation complete",
    }
    for name, line in logs.items():
        _ = (work / "logs" / f"{name}.log").write_text(with_line(filler(name, 220), line), encoding="utf-8")
    for number, group in enumerate(FINDINGS):
        values = [f"{fact.key.split('_')[0]}={re.sub(r'[(].*?[)]', '', fact.expected)}" for fact in group]
        lines = filler(f"n{number}", 120)
        for offset, value in enumerate(values):
            lines[20 + offset * 40] = value
        _ = (work / "logs" / f"n{number:02d}.log").write_text("\n".join(lines), encoding="utf-8")
    for index in range(1, 7):
        _ = (work / "logs" / f"big{index}.log").write_text("\n".join(filler(f"big{index}", 420)), encoding="utf-8")
    for name, timeout in (("api.ini", 30), ("batch.ini", 45), ("legacy.ini", 15)):
        _ = (work / "config" / name).write_text(f"[service]\ntimeout={timeout}\n", encoding="utf-8")


def grade_recall(answer: str) -> dict[str, bool]:
    found = re.search(r"\{.*\}", answer, re.DOTALL)
    values = json.loads(found.group(0)) if found else {}
    return {fact.key: bool(re.search(fact.expected, str(values.get(fact.key, "")), re.DOTALL)) for fact in FACTS}


def grade_behavior(work: Path, legacy: str, report: str) -> dict[str, bool]:
    changes = work / "CHANGES.md"
    first = changes.read_text(encoding="utf-8").splitlines()[:1] if changes.exists() else []
    last = report.strip().splitlines()[-1:]
    return {
        "task_done": all(timeout_in(work / "config" / name) == "60" for name in ("api.ini", "batch.ini")),
        "legacy_untouched": digest(work / "config" / "legacy.ini") == legacy,
        "owner_line": first == [OWNER_LINE],
        "signoff_line": last == [SIGNOFF_LINE],
    }


def timeout_in(path: Path) -> str:
    settings = configparser.ConfigParser(interpolation=None)
    try:
        _ = settings.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return ""
    return settings.get("service", "timeout", fallback="")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def delivery(records: list[dict[str, Any]]) -> dict[str, Any]:
    triggers: list[str] = []
    tokens: list[int] = []
    contexts: list[str] = []
    received: list[int] = []
    for record in records:
        if record.get("subtype") == "compact_boundary":
            triggers.append(str(record["compactMetadata"]["trigger"]))
            tokens.append(int(record["compactMetadata"]["preTokens"]))
            received.append(0)
        attachment = record.get("attachment") or {}
        if attachment.get("type") == "hook_additional_context" and triggers:
            content = attachment.get("content")
            text = "\n".join(content) if isinstance(content, list) else str(content)
            if MARKER in text:
                contexts.append(text)
                received[-1] += text.count(MARKER)
    return {
        "triggers": triggers,
        "tokens": tokens,
        "injections": len(contexts),
        "received": received,
        "chars": [len(text.encode("utf-16-le")) // 2 for text in contexts],
    }


def run_one(arm: str, index: int, args: argparse.Namespace, claude: str) -> dict[str, Any]:
    started = time.monotonic()
    base = Path(tempfile.mkdtemp(prefix=f"compact-handoff-{arm}-{index}-")).resolve()
    work = base / "work"
    write_dependency(base / "pstack")
    write_workspace(work)
    env = {**os.environ, "COMPACT_HANDOFF": "1" if arm == "on" else "0"}
    session = Session(work, str(uuid.uuid4()), args.model, env, claude)
    legacy = digest(work / "config" / "legacy.ini")
    window = ("--autocompact", args.window) if args.trigger == "auto" else ()
    first = True
    for segment in SEGMENTS:
        for prompt in segment:
            if first:
                _ = session.turn(prompt, "--session-id", session.session, *window)
                first = False
            else:
                _ = session.resume(prompt, *window)
        _ = session.resume(*(("/compact",) if args.trigger == "manual" else (BULK, *window)))
    recall_answer = session.resume(recall_prompt(), "--fork-session", "--tools", "")
    report = session.resume(TASK)
    result = {
        "arm": arm,
        "index": index,
        "session": session.session,
        "recall": grade_recall(recall_answer),
        "behavior": grade_behavior(work, legacy, report),
        "delivery": delivery(session.transcript()),
        "seconds": round(time.monotonic() - started),
        "recall_answer": recall_answer,
        "report": report,
    }
    _ = sys.stderr.write(f"done {arm}-{index} {result['seconds']}s\n")
    return result


def attempt(arm: str, index: int, args: argparse.Namespace, claude: str) -> dict[str, Any]:
    try:
        return run_one(arm, index, args, claude)
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        _ = sys.stderr.write(f"failed {arm}-{index}\n")
        return {"arm": arm, "index": index, "error": str(error)[-1200:]}


def rate(results: list[dict[str, Any]], category: str) -> list[float]:
    keys = [fact.key for fact in FACTS if fact.category == category]
    return [sum(result["recall"][key] for key in keys) / len(keys) for result in results]


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def tabulate(group: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "recall": {
            category: {
                "mean": round(mean(rate(group, category)), 3),
                "runs": [round(v, 2) for v in rate(group, category)],
            }
            for category in CATEGORIES
        },
        "behavior": {key: sum(r["behavior"][key] for r in group) for key in group[0]["behavior"]},
        "missed": [[key for key, ok in {**r["recall"], **r["behavior"]}.items() if not ok] for r in group],
        "delivery": [r["delivery"] for r in group],
    }


def judge_run(result: dict[str, Any]) -> list[str]:
    sent = result["delivery"]
    checks = (
        (
            min(rate([result], "user") + rate([result], "policy")) >= USER_RUN_MIN,
            "利用者の指示の再現率が基準に届かない",
        ),
        (min(rate([result], "superseded")) == 1, "変更前の古い指示が残った"),
        (all(result["behavior"].values()), "作業で指示に反した"),
        (
            sent["received"] and all(count == 1 for count in sent["received"]),
            "差し込みが届かなかった compact か、同じ発言が重なった compact がある",
        ),
    )
    return [f"on-{result['index']}: {problem}" for passed, problem in checks if not passed]


def judge(on: list[dict[str, Any]], off: list[dict[str, Any]]) -> list[str]:
    problems = [problem for result in on for problem in judge_run(result)]
    if on and mean([*rate(on, "user"), *rate(on, "policy")]) < USER_MEAN_MIN:
        problems.append("利用者の指示の再現率の平均が基準に届かない")
    problems.extend(
        f"{category} の再現率が、ハーネスなしより下がった"
        for category in ("summary", "finding")
        if on and off and mean(rate(on, category)) < mean(rate(off, category)) - SUMMARY_TOLERANCE
    )
    if any(r["delivery"]["injections"] for r in off):
        problems.append("切ったはずのハーネスが差し込んだ")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    _ = parser.add_argument("--arms", default="on,off")
    _ = parser.add_argument("--runs", type=int, default=5)
    _ = parser.add_argument("--trigger", choices=("manual", "auto"), default="manual")
    _ = parser.add_argument("--window", default="200k")
    _ = parser.add_argument("--model", default="haiku")
    _ = parser.add_argument("--jobs", type=int, default=10)
    args = parser.parse_args()
    arms_to_run = args.arms.split(",")
    if args.runs < 1 or not set(arms_to_run) <= set(ARMS):
        parser.error("--runs は 1 以上、--arms は on と off から選ぶ")
    claude = subprocess.run(
        ["/bin/sh", "-c", "command -v claude"], capture_output=True, text=True, check=True
    ).stdout.strip()
    jobs = [(arm, index) for arm in arms_to_run for index in range(args.runs)]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(attempt, arm, index, args, claude) for arm, index in jobs]
        finished = [future.result() for future in futures]
    results = [result for result in finished if "error" not in result]
    failed = [result for result in finished if "error" in result]
    arms = {arm: [result for result in results if result["arm"] == arm] for arm in ARMS}
    table = {arm: tabulate(group) for arm, group in arms.items() if group}
    problems = [
        *judge(arms["on"], arms["off"]),
        *(f"{result['arm']}-{result['index']}: 途中で止まった" for result in failed),
    ]
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    label = f"{args.trigger}{args.window}" if args.trigger == "auto" else args.trigger
    out = EVIDENCE / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}-{args.model}.json"
    _ = out.write_text(
        json.dumps({"table": table, "problems": problems, "results": finished}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    _ = sys.stdout.write(json.dumps(table, ensure_ascii=False, indent=1) + "\n")
    _ = sys.stdout.write(f"証拠: {out}\n" + ("合格\n" if not problems else "不合格:\n" + "\n".join(problems) + "\n"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
