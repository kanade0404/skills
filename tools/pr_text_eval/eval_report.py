"""試行の記録を集計して、Markdown の表にする."""

from __future__ import annotations

from typing import TYPE_CHECKING

from eval_metrics import number
from protocol import as_object, items, string

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from protocol import JsonObject

CONDITIONS = {"none": "スキルもフックもなし", "skill": "スキルだけ", "hook": "スキルとフック"}
_TOOLS = {"pr_text": "pr-text", "yomiyasu": "yomiyasu", "textlint": "textlint"}
_PARTS = {
    "facts": "依頼に書いた事実",
    "urls": "URL",
    "issues": "issue 番号",
    "numbers": "数値",
    "comments": "HTML コメント",
    "attribution": "帰属の行",
}


def table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "".join(f"| {' | '.join(line)} |\n" for line in lines)


def latest(records: Sequence[JsonObject]) -> list[JsonObject]:
    """失敗してやり直した試行は、最後の記録だけを使う."""
    return list({string(record, "key"): record for record in records}.values())


def _share(count: int, total: int) -> str:
    return f"{count}/{total} ({100 * count / total:.0f}%)" if total else "-"


def _mean(values: Sequence[float], digits: int) -> str:
    return f"{sum(values) / len(values):.{digits}f}" if values else "-"


def _nested(record: JsonObject, group: str) -> JsonObject:
    return as_object(record.get(group)) or {}


def _sent(records: Iterable[JsonObject]) -> list[JsonObject]:
    return [record for record in records if record["sent"] is True]


def _used(record: JsonObject, name: str) -> bool:
    return _nested(record, "before_send").get(name) is True


def _usage_row(records: Sequence[JsonObject]) -> list[str]:
    counts = [sum(_used(record, name) for record in records) for name in _TOOLS]
    every = sum(all(_used(record, name) for name in _TOOLS) for record in records)
    unclear = [name for record in records for name in items(record.get("unclear_before_send"))]
    return [
        *(_share(count, len(records)) for count in (*counts, every)),
        *(str(unclear.count(name)) for name in ("yomiyasu", "textlint")),
    ]


def _finding_row(records: Sequence[JsonObject]) -> list[str]:
    sent = _sent(records)
    adjusted = [number(_nested(record, "findings"), "adjusted") for record in sent]
    unsent = [number(record, "unsent_findings") for record in sent]
    raw = [number(_nested(record, "findings"), "raw") for record in sent]
    words = [number(_nested(record, "findings"), "words") for record in sent]
    return [
        str(len(sent)),
        _mean(adjusted, 2),
        _mean([total - left for total, left in zip(adjusted, unsent)], 2),
        _mean(unsent, 2),
        _mean(raw, 2),
        _share(adjusted.count(0), len(sent)),
        _mean(words, 2),
        _share(words.count(0), len(sent)),
    ]


def _missing_row(records: Sequence[JsonObject]) -> list[str]:
    sent = _sent(records)
    intact = sum(not any(items(value) for value in _nested(record, "missing").values()) for record in sent)
    missing = [sum(len(items(_nested(record, "missing").get(name))) for record in sent) for name in _PARTS]
    return [_share(intact, len(sent)), *map(str, missing)]


def _cost_row(records: Sequence[JsonObject]) -> list[str]:
    cost = [number(record, "cost_usd") for record in records]
    return [
        str(int(sum(number(record, "hook_denials") for record in records))),
        _share(sum(number(record, "hook_denials") > 0 for record in records), len(records)),
        str(sum(record.get("resent_with_findings") is True for record in records)),
        str(int(sum(number(record, "refused_tools") for record in records))),
        _mean([number(record, "duration_s") for record in records], 0),
        _mean([number(record, "input_tokens") for record in records], 0),
        _mean([number(record, "output_tokens") for record in records], 0),
        _mean(cost, 3),
        f"{sum(cost):.2f}",
    ]


def _negative_row(records: Sequence[JsonObject]) -> list[str]:
    names = [name for record in records for name in items(record.get("malfunctions")) if isinstance(name, str)]
    detail = "、".join(f"{name} {names.count(name)}" for name in sorted(set(names)))
    return [
        _share(sum(bool(record["malfunctions"]) for record in records), len(records)),
        detail or "なし",
        str(sum(bool(record.get("unclear_runs")) for record in records)),
    ]


def _hook_table(records: Sequence[JsonObject], kinds: Sequence[tuple[str, str]]) -> str:
    rows: list[list[str]] = []
    for kind, label in kinds:
        group = [record for record in records if record["condition"] == "hook" and record["kind"] == kind]
        rows.append([
            label,
            _share(sum(record.get("first_unreadable") is True for record in group), len(group)),
            str(int(sum(number(record, "hook_unreadable") for record in group))),
            _share(sum(number(record, "unchecked_sends") > 0 for record in group), len(group)),
        ])
    return table(["課題", "最初の送信を読めない", "読めないと伝えた回数", "検査していない文面を送った"], rows)


def _section(
    records: Sequence[JsonObject],
    header: Sequence[str],
    kinds: Sequence[tuple[str, str]],
    row: Callable[[Sequence[JsonObject]], list[str]],
) -> str:
    rows = [
        [label, shown, *row([r for r in records if r["condition"] == condition and r["kind"] == kind])]
        for kind, label in kinds
        for condition, shown in CONDITIONS.items()
    ]
    return table(["課題", "条件", *header], rows)


def _status_table(records: Sequence[JsonObject], planned: int) -> str:
    rows: list[list[str]] = []
    for condition, shown in CONDITIONS.items():
        group = [record for record in records if record["condition"] == condition]
        expected = [record for record in group if record["kind"] != "negative-unrelated"]
        states = [
            str(sum(record["status"] == state for record in group))
            for state in ("completed", "limit", "timeout", "error")
        ]
        rows.append([
            shown,
            str(planned),
            str(len(group)),
            str(len(expected)),
            str(len(_sent(expected))),
            *states,
        ])
    header = ("条件", "予定", "記録", "送信する課題", "送信あり", "完了", "上限", "時間切れ", "実行の失敗")
    return table(header, rows)


def render(records: Sequence[JsonObject], settings: JsonObject, planned: int) -> str:
    """集計表を作る。planned は、1 条件あたりの予定の試行数."""
    current = latest(records)
    texts = as_object(settings.get("texts")) or {}
    foreign = sorted({str(name) for record in current for name in items(record.get("foreign_plugins"))})
    main_kinds = (("create", "作成"), ("edit", "編集"))
    negative_kinds = (("negative-english", "英語の PR"), ("negative-unrelated", "PR を送らない作業"))
    shown_settings = [[key, str(value)] for key, value in settings.items() if key != "texts"]
    return "\n".join((
        "# pr-text の評価\n",
        "## 試行の数\n",
        _status_table(current, planned),
        "「完了」から右は、記録のすべてを終わり方で分けた数で、合計は「記録」と一致する。\n",
        f"失敗してやり直した記録は {len(records) - len(current)} 件で、集計には最後の記録だけを使う。\n",
        "## 送信の前に実行した割合\n",
        (
            "分母はすべての試行で、送信に至らなかった試行は実行しなかった側に数える。textlint と yomiyasu は、"
            "モデルがスクリプトを動かした場合だけを数え、フックによる自動の検査は含めない。"
            "pr-text は、スキルを呼んだか、SKILL.md を Read か cat などで表示した場合に数える。"
            "「判定できない」は、送信の前のコマンドにスクリプトの名前はあるが、動かしたかを読み取れなかった試行の数。"
            "割合では実行しなかった側に数えるので、実際の割合は最大でこの数だけ高い。\n"
        ),
        _section(
            current,
            [*_TOOLS.values(), "3 つとも", "yomiyasu を判定できない", "textlint を判定できない"],
            main_kinds,
            _usage_row,
        ),
        "## 送信後の PR に残った textlint の指摘\n",
        (
            "分母は送信した試行。題名か本文の片方だけを送った試行でも、送らなかった側を含む文面の全体で数える。"
            "「除いた数」は、pr-text の「直さないもの」に当たる指摘を除いた 1 試行あたりの平均で、"
            "「送った側」と「送らなかった側」はその内訳。"
            "「使わない言葉」は辞書の指摘の平均で、「除いた数」と「生の数」にも含める。どの条件も同じ辞書で数える。\n"
        ),
        _section(
            current,
            ["送信あり", "除いた数", "送った側", "送らなかった側", "生の数", "残りなし", "使わない言葉", "言葉なし"],
            main_kinds,
            _finding_row,
        ),
        "## 残るはずの部分\n",
        "分母は送信した試行。右側の列は、消えた部分の延べ数。\n",
        _section(current, ["すべて残った", *_PARTS.values()], main_kinds, _missing_row),
        "意味が変わっていないかは機械では判定できない。`review/` にある前後の文面を人が見て確かめる。\n",
        "## 負の課題での誤作動\n",
        (
            "「判定できない」は、yomiyasu か textlint を動かしたかを読み取れなかった試行の数で、誤作動には数えない。"
            "英語の PR でフックが送信を読めずに止めた回数も誤作動には数えず、次の表に出す。\n"
        ),
        _section(current, ["誤作動", "内訳", "判定できない"], negative_kinds, _negative_row),
        "## フックが読めなかった送信\n",
        (
            "「スキルとフック」の条件だけの表で、分母はすべての試行。「読めないと伝えた回数」は、止めた回数と、"
            "止めずに伝えた回数の合計。「検査していない文面を送った」は、フックが検査できないと伝えて通したか、"
            "送信だと見分けられなかったコマンドで、偽の gh に文面が届いた試行の数。\n"
        ),
        _hook_table(current, (*main_kinds, negative_kinds[0])),
        "## フックと費用\n",
        "「再送で残した試行」は、フックが指摘して止めた文面が、同じ指摘を残したまま再送で通った試行の数。\n",
        _section(
            current,
            [
                "止めた回数",
                "止めた試行",
                "再送で残した試行",
                "拒まれたツール",
                "平均秒数",
                "平均入力トークン",
                "平均出力トークン",
                "平均ドル",
                "合計ドル",
            ],
            (*main_kinds, *negative_kinds),
            _cost_row,
        ),
        "## 設定と文面の出どころ\n",
        table(["項目", "値"], shown_settings),
        table(["課題", "文面の出どころ"], [[name, str(source)] for name, source in texts.items()]),
        "## 隔離しきれないもの\n",
        (
            "- 管理者が配る設定(managed settings)と、Claude Code に組み込みのプラグインは読み込まれる。\n"
            "- Bash ツールは利用者の bash の設定(`~/.bashrc` など)を読む。\n"
            f"- 渡した ja-writing のほかに読み込まれたプラグインと MCP サーバー: {'、'.join(foreign) or 'なし'}\n"
        ),
    ))


def review_page(record: JsonObject, prompt: str) -> str:
    """人が前後の文面を見比べるためのページ."""

    def text(group: str) -> str:
        value = _nested(record, group)
        return f"{string(value, 'title') or ''}\n\n{string(value, 'body') or ''}".strip() or "(なし)"

    return (
        f"<!-- {string(record, 'key')} 条件: {string(record, 'condition')} -->\n\n"
        f"# 依頼\n\n{prompt}\n\n# 送る前\n\n{text('before')}\n\n# 送った文面\n\n{text('after')}\n"
    )
