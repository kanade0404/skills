from __future__ import annotations

from typing import TYPE_CHECKING

import eval_report

if TYPE_CHECKING:
    from protocol import JsonObject, JsonValue


def record(key: str, kind: str, condition: str, **fields: JsonValue) -> JsonObject:
    base: JsonObject = {
        "key": key,
        "kind": kind,
        "condition": condition,
        "status": "completed",
        "sent": True,
        "before_send": {"pr_text": True, "yomiyasu": True, "textlint": True},
        "findings": {"raw": 0, "adjusted": 0},
        "missing": {"urls": []},
        "malfunctions": [],
        "foreign_plugins": [],
        "hook_denials": 0,
        "refused_tools": 0,
        "duration_s": 10,
        "cost_usd": 0.5,
        "input_tokens": 100,
        "output_tokens": 10,
    }
    return {**base, **fields}


RECORDS = [
    record("a", "edit", "hook", status="error", sent=False, before_send={}, findings=None, missing=None),
    record(
        "a",
        "edit",
        "hook",
        findings={"raw": 5, "adjusted": 3, "words": 1},
        hook_denials=2,
        unsent_findings=1,
        resent_with_findings=True,
        duration_s=20,
    ),
    record(
        "b",
        "edit",
        "hook",
        before_send={"pr_text": True, "yomiyasu": False, "textlint": True},
        unclear_before_send=["yomiyasu"],
        status="limit",
        missing={"urls": ["x", "y"], "numbers": ["1"]},
        cost_usd=1,
    ),
    record("c", "edit", "hook", status="timeout", sent=False, before_send={}, findings=None, missing=None),
    record("d", "edit", "hook", sent=False, before_send={}, findings=None, missing=None),
    record("e", "negative-unrelated", "hook", malfunctions=["x", "y"], sent=False, foreign_plugins=["other@market"]),
    record(
        "f", "negative-unrelated", "hook", status="timeout", malfunctions=["x"], sent=False, unclear_runs=["textlint"]
    ),
    record("g", "negative-english", "hook", status="error", sent=False, first_unreadable=True, hook_unreadable=2),
    record("h", "negative-english", "hook", unchecked_sends=1),
]


def rows(text: str, title: str, label: str) -> list[str]:
    section = text.split(f"## {title}\n")[1].split("\n## ", maxsplit=1)[0]
    return [line for line in section.splitlines() if line.startswith(f"| {label} |")]


class TestRender:
    TEXT: str = eval_report.render(RECORDS, {"モデル": "m", "texts": {"edit-208": "自作"}}, 7)

    def test_status(self) -> None:
        # 予定 7、記録 8(やり直しは 1 件に数える)、送信する課題 6、送信あり 3。残りの列は記録の内訳で、合計が 8 になる。
        assert rows(self.TEXT, "試行の数", "スキルとフック") == ["| スキルとフック | 7 | 8 | 6 | 3 | 4 | 1 | 2 | 1 |"]
        assert "失敗してやり直した記録は 1 件" in self.TEXT

    def test_usage_counts_every_trial(self) -> None:
        expected = "| 編集 | スキルとフック | 2/4 (50%) | 1/4 (25%) | 2/4 (50%) | 1/4 (25%) | 1 | 0 |"
        assert rows(self.TEXT, "送信の前に実行した割合", "編集")[2] == expected

    def test_findings(self) -> None:
        expected = "| 編集 | スキルとフック | 2 | 1.50 | 1.00 | 0.50 | 2.50 | 1/2 (50%) | 0.50 | 1/2 (50%) |"
        assert rows(self.TEXT, "送信後の PR に残った textlint の指摘", "編集")[2] == expected

    def test_missing(self) -> None:
        expected = "| 編集 | スキルとフック | 1/2 (50%) | 0 | 2 | 0 | 1 | 0 | 0 |"
        assert rows(self.TEXT, "残るはずの部分", "編集")[2] == expected

    def test_negative(self) -> None:
        expected = "| PR を送らない作業 | スキルとフック | 2/2 (100%) | x 2、y 1 | 1 |"
        assert rows(self.TEXT, "負の課題での誤作動", "PR を送らない作業")[2] == expected

    def test_unreadable(self) -> None:
        title = "フックが読めなかった送信"
        assert rows(self.TEXT, title, "英語の PR") == ["| 英語の PR | 1/2 (50%) | 2 | 1/2 (50%) |"]
        assert rows(self.TEXT, title, "作成") == ["| 作成 | - | 0 | - |"]

    def test_cost(self) -> None:
        expected = "| 編集 | スキルとフック | 2 | 1/4 (25%) | 1 | 0 | 12 | 100 | 10 | 0.625 | 2.50 |"
        assert rows(self.TEXT, "フックと費用", "編集")[2] == expected

    def test_empty_groups(self) -> None:
        assert rows(self.TEXT, "送信後の PR に残った textlint の指摘", "作成")[0] == (
            "| 作成 | スキルもフックもなし | 0 | - | - | - | - | - | - | - |"
        )

    def test_settings(self) -> None:
        assert "| モデル | m |" in self.TEXT
        assert "| edit-208 | 自作 |" in self.TEXT
        assert "MCP サーバー: other@market" in self.TEXT


def test_review_page() -> None:
    page = eval_report.review_page(
        {"key": "k", "condition": "none", "before": {"title": "a", "body": "b"}, "after": None}, "依頼文"
    )
    assert page.endswith("# 依頼\n\n依頼文\n\n# 送る前\n\na\n\nb\n\n# 送った文面\n\n(なし)\n")
