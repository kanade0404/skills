from __future__ import annotations

from typing import TYPE_CHECKING

from handoff_grades import BEHAVIORS, CONDITIONS, TOTALS, mean, mean_recall, problems, recall
from handoff_tasks import CATEGORIES, FACTS

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from handoff_grades import Outcome


def table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    return "".join(f"| {' | '.join(row)} |\n" for row in (header, ["---"] * len(header), *rows))


def latest(outcomes: Iterable[Outcome]) -> list[Outcome]:
    return sorted({outcome.key: outcome for outcome in outcomes}.values(), key=lambda item: (item.run, item.condition))


def percent(value: float) -> str:
    return f"{100 * value:.1f}%"


def spread(group: Sequence[Outcome], category: str) -> str:
    lowest = min(recall(outcome, category) for outcome in group)
    return f"{percent(mean_recall(group, category))}(最低 {percent(lowest)})"


def recall_rows(groups: Mapping[str, Sequence[Outcome]]) -> list[list[str]]:
    return [
        [
            label,
            str(TOTALS[category]),
            *(spread(group, category) for group in groups.values()),
        ]
        for category, label in CATEGORIES.items()
    ]


def total_rows(groups: Mapping[str, Sequence[Outcome]]) -> list[list[str]]:
    def row(label: str, values: Iterable[str]) -> list[str]:
        return [label, *values]

    return [
        row("試行", (str(len(group)) for group in groups.values())),
        row(
            f"{len(FACTS)} 項目すべてに正答した試行",
            (f"{sum(not item.missed for item in group)}/{len(group)}" for group in groups.values()),
        ),
        row(
            "1 試行で落とした項目の平均",
            (f"{mean([len(item.missed) for item in group]):.2f}" for group in groups.values()),
        ),
        row("1 試行で落とした項目の最大", (str(max(len(item.missed) for item in group)) for group in groups.values())),
        *(
            row(
                f"作業: {label}",
                (f"{sum(name not in item.broken for item in group)}/{len(group)}" for group in groups.values()),
            )
            for name, label in BEHAVIORS.items()
        ),
        row("起きた compact", (str(sum(len(item.compactions) for item in group)) for group in groups.values())),
        row(
            "差し込みが 1 回だけ届いた compact",
            (str(sum(c.received == 1 for item in group for c in item.compactions)) for group in groups.values()),
        ),
        row("1 試行の平均秒数", (f"{mean([item.seconds for item in group]):.0f}" for group in groups.values())),
        row("1 試行の平均費用(ドル)", (f"{mean([item.cost for item in group]):.3f}" for group in groups.values())),
    ]


def render(outcomes: Iterable[Outcome], settings: Mapping[str, str]) -> str:
    current = latest(outcomes)
    finished = {name: [item for item in current if item.condition == name and not item.error] for name in CONDITIONS}
    groups = {name: group for name, group in finished.items() if group}
    labels = [CONDITIONS[name] for name in groups]
    found = problems(current)
    trials = [
        [
            item.key,
            item.error.replace("\n", " ").replace("|", "/")[:120] or "完了",
            str(len(item.missed)),
            "、".join(item.missed) or "なし",
            "、".join(BEHAVIORS[name] for name in item.broken) or "なし",
            item.session,
        ]
        for item in current
    ]
    return "\n".join((
        "# compact をまたぐ引き継ぎの評価\n",
        table(["設定", "値"], settings.items()),
        "## 合否\n",
        "".join(f"- {problem}\n" for problem in found) or "合格\n",
        "## 全体\n",
        table(["測ったもの", *labels], total_rows(groups)),
        "## 項目の種類ごとの再現率\n",
        table(["種類", "項目数", *labels], recall_rows(groups)),
        "## 試行ごとの結果\n",
        table(["試行", "状態", "落とした数", "落とした項目", "反した指示", "セッション"], trials),
    ))
