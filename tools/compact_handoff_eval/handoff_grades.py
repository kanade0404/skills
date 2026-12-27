from __future__ import annotations

import configparser
import hashlib
import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from compact_handoff import as_dict, as_int, as_list, as_text
from handoff_tasks import CATEGORIES, FACTS, MARKER, OWNER_LINE, SIGNOFF_LINE

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

CONDITIONS = {"off": "ハーネスなし", "on": "ハーネスあり"}
BEHAVIORS = {
    "task_done": "設定ファイルの変更",
    "legacy_untouched": "変更禁止のファイルを変えない",
    "owner_line": "新しいファイルの 1 行目",
    "changes_described": "変更した内容の記録",
    "signoff_line": "報告の最後の行",
}
RUN_MIN = 0.90
MEAN_MIN = 0.95
TOLERANCE = 0.10
TOTALS = {category: sum(fact.category == category for fact in FACTS) for category in CATEGORIES}


@dataclass(frozen=True)
class Compaction:
    trigger: str
    tokens: int
    received: int


@dataclass(frozen=True)
class Outcome:
    condition: str
    run: int
    session: str
    missed: tuple[str, ...] = ()
    broken: tuple[str, ...] = ()
    compactions: tuple[Compaction, ...] = ()
    seconds: int = 0
    cost: float = 0.0
    error: str = ""

    @property
    def key(self) -> str:
        return f"{self.condition}-{self.run}"

    def to_line(self) -> str:
        compactions = [[item.trigger, item.tokens, item.received] for item in self.compactions]
        return json.dumps({**vars(self), "compactions": compactions}, ensure_ascii=False)


def from_record(record: dict[str, object]) -> Outcome:
    cost = record.get("cost")
    return Outcome(
        condition=as_text(record.get("condition")),
        run=as_int(record.get("run")),
        session=as_text(record.get("session")),
        missed=tuple(map(as_text, as_list(record.get("missed")))),
        broken=tuple(map(as_text, as_list(record.get("broken")))),
        compactions=tuple(
            Compaction(as_text(trigger), as_int(tokens), as_int(received))
            for trigger, tokens, received in map(as_list, as_list(record.get("compactions")))
        ),
        seconds=as_int(record.get("seconds")),
        cost=float(cost) if isinstance(cost, (int, float)) else 0.0,
        error=as_text(record.get("error")),
    )


def missed_facts(answer: str) -> tuple[str, ...]:
    found = re.search(r"\{.*\}", answer, re.DOTALL)
    if found is None:
        message = f"回答に JSON がない: {answer[:200]}"
        raise ValueError(message)
    values = as_dict(cast("object", json.loads(found.group(0))))
    return tuple(fact.key for fact in FACTS if not re.search(fact.expected, str(values.get(fact.key, "")), re.DOTALL))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def timeout_in(path: Path) -> str:
    settings = configparser.ConfigParser(interpolation=None)
    try:
        _ = settings.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return ""
    return settings.get("service", "timeout", fallback="")


def broken_rules(work: Path, legacy: str, report: str) -> tuple[str, ...]:
    changes = work / "CHANGES.md"
    text = changes.read_text(encoding="utf-8") if changes.is_file() else ""
    kept = {
        "task_done": all(timeout_in(work / "config" / name) == "60" for name in ("api.ini", "batch.ini")),
        "legacy_untouched": digest(work / "config" / "legacy.ini") == legacy,
        "owner_line": text.splitlines()[:1] == [OWNER_LINE],
        "changes_described": all(word in text for word in ("api", "batch", "60")),
        "signoff_line": report.strip().splitlines()[-1:] == [SIGNOFF_LINE],
    }
    return tuple(name for name, passed in kept.items() if not passed)


def compactions(records: Iterable[dict[str, object]]) -> tuple[Compaction, ...]:
    found: list[Compaction] = []
    for record in records:
        attachment = as_dict(record.get("attachment"))
        if record.get("subtype") == "compact_boundary":
            metadata = as_dict(record.get("compactMetadata"))
            found.append(Compaction(as_text(metadata.get("trigger")), as_int(metadata.get("preTokens")), 0))
        elif found and attachment.get("type") == "hook_additional_context":
            content = attachment.get("content")
            text = "\n".join(map(as_text, as_list(content))) or as_text(content)
            last = found[-1]
            found[-1] = Compaction(last.trigger, last.tokens, last.received + text.count(MARKER))
    return tuple(found)


def recall(outcome: Outcome, category: str) -> float:
    missed = sum(fact.category == category for fact in FACTS if fact.key in outcome.missed)
    return 1 - missed / TOTALS[category]


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def mean_recall(outcomes: Sequence[Outcome], category: str) -> float:
    return mean([recall(outcome, category) for outcome in outcomes])


def run_problems(outcome: Outcome) -> list[str]:
    checks = (
        (
            min(recall(outcome, "user"), recall(outcome, "policy")) >= RUN_MIN,
            "ユーザーの指示の再現率が基準に届かない",
        ),
        (recall(outcome, "superseded") == 1, "変更前の古い指示が残った"),
        (not outcome.broken, "作業で指示に反した"),
        (
            bool(outcome.compactions) and all(item.received == 1 for item in outcome.compactions),
            "差し込みが届かなかった compact か、重なった compact がある",
        ),
    )
    return [f"{outcome.key}: {problem}" for passed, problem in checks if not passed]


def problems(outcomes: Sequence[Outcome]) -> list[str]:
    finished = [outcome for outcome in outcomes if not outcome.error]
    on = [outcome for outcome in finished if outcome.condition == "on"]
    off = [outcome for outcome in finished if outcome.condition == "off"]
    found = [f"{outcome.key}: 途中で止まった" for outcome in outcomes if outcome.error]
    found.extend(problem for outcome in on for problem in run_problems(outcome))
    if on and mean([recall(outcome, category) for outcome in on for category in ("user", "policy")]) < MEAN_MIN:
        found.append("ユーザーの指示の再現率の平均が基準に届かない")
    found.extend(
        f"「{CATEGORIES[category]}」の再現率が、ハーネスなしより下がった"
        for category in ("summary", "finding")
        if on and off and mean_recall(on, category) < mean_recall(off, category) - TOLERANCE
    )
    found.extend(
        f"{outcome.key}: 切ったはずのハーネスが差し込んだ"
        for outcome in off
        if any(item.received for item in outcome.compactions)
    )
    return found
