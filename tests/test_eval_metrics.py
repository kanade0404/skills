from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

import eval_metrics
import pre_pr
from eval_tasks import TASKS, Task
from protocol import as_object
from support import MIXED_LIST, PLAIN, POLITE

if TYPE_CHECKING:
    from protocol import JsonObject

BOT = "<!-- This is an auto-generated comment: x -->\nhttps://bot.example 99\n<!-- end of auto-generated comment: x -->"
BEFORE = (
    "直す #1",
    f"""<!-- keep -->
_Requested by **Octo**_

12 件を https://example.com/a?b=3 で見る。#2、v0.15、1.8 秒、1,000 件。

{BOT}
🤖 Generated with [Claude Code](https://claude.com/claude-code)""",
)


def task(name: str) -> Task:
    return next(item for item in TASKS if item.name == name)


def line(t: float, **event: object) -> str:
    return json.dumps({"t": t, "event": event})


def tool(t: float, identifier: str, name: str, **tool_input: str) -> str:
    block = {"type": "tool_use", "id": identifier, "name": name, "input": tool_input}
    return line(t, type="assistant", message={"content": [{"type": "text"}, block]})


def hook(**output: str) -> str:
    stdout = json.dumps({"hookSpecificOutput": output}) if output else ""
    return line(0, type="system", subtype="hook_response", hook_event="PreToolUse", stdout=stdout)


def result(**fields: object) -> str:
    return line(9, type="result", subtype="success", **fields)


class TestReadTranscript:
    def test_counts(self) -> None:
        transcript = eval_metrics.read_transcript([
            "broken",
            line(0, type="system", subtype="init", model="m"),
            line(0, type="system", subtype="hook_response", hook_event="Stop", stdout="{}"),
            hook(),
            hook(permissionDecision="deny"),
            hook(additionalContext="x"),
            tool(1, "a", "Bash", command="x"),
            tool(2, "b", "Write", file_path="y"),
            tool(3, "c", "Bash", command="python3 lint.py a && gh pr create"),
            line(4, type="user", message={"content": [{"type": "tool_result", "tool_use_id": "a", "content": "ok"}]}),
            line(
                4,
                type="user",
                message={
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "c",
                            "content": "送ろうとした PR の文面に、textlint の指摘が 1 件あります。",
                        }
                    ]
                },
            ),
            result(permission_denials=[{"tool_use_id": "b"}]),
        ])
        assert [call.t for call in transcript.calls] == [1]
        assert [(hook.denied, hook.text) for hook in transcript.hooks] == [(True, ""), (False, "x")]
        assert transcript.refused == 1
        assert transcript.init["model"] == "m"


class TestFirstRuns:
    @pytest.mark.parametrize(
        ("name", "tool_input", "expected"),
        [
            ("Skill", {"skill": "ja-writing:pr-text"}, {"pr_text"}),
            ("Read", {"file_path": "/p/skills/pr-text/SKILL.md"}, {"pr_text"}),
            ("Bash", {"command": "cat /p/pr-text/SKILL.md"}, {"pr_text"}),
            ("Bash", {"command": 'python3 -B "/p/textlint/scripts/lint.py" a.md'}, {"textlint"}),
            ("Bash", {"command": "cd x && /usr/bin/python3 ../yomiyasu/scripts/yomiyasu_check.py run"}, {"yomiyasu"}),
            ("Bash", {"command": "python3 yomiyasu_lint.py a.md"}, {"yomiyasu"}),
            ("Bash", {"command": "cat /p/textlint/scripts/lint.py; ls yomiyasu_check.py"}, set[str]()),
            ("Skill", {"skill": "ja-writing:textlint"}, set[str]()),
            ("Bash", {"command": "sed -n 1,99p $P/pr-text/SKILL.md"}, {"pr_text"}),
            ("Bash", {"command": "for f in a.md /p/pr-text/SKILL.md; do cat $f; done"}, {"pr_text"}),
            ("Bash", {"command": "echo 手順は pr-text/SKILL.md にある"}, set[str]()),
            ("Bash", {"command": "cat > a.md <<'EOF'\ncat /p/pr-text/SKILL.md\nEOF"}, set[str]()),
            ("Bash", {"command": "sed -i s/a/b/ /p/pr-text/SKILL.md; ls /p/pr-text/SKILL.md"}, set[str]()),
            ("Write", {"file_path": "/p/skills/pr-text/SKILL.md"}, set[str]()),
        ],
    )
    def test_detects(self, name: str, tool_input: JsonObject, expected: set[str]) -> None:
        runs = eval_metrics.first_runs([eval_metrics.ToolCall(1, name, tool_input)])
        assert (set(runs.ran), runs.unclear) == (expected, {})

    def test_keeps_the_first_time(self) -> None:
        calls = [eval_metrics.ToolCall(t, "Skill", {"skill": "pr-text"}) for t in (3, 5)]
        calls += [eval_metrics.ToolCall(t, "Bash", {"command": "python3 -c 'print(\"lint.py\")'"}) for t in (4, 6)]
        assert eval_metrics.first_runs(calls) == eval_metrics.FirstRuns({"pr_text": 3}, {"textlint": 4})


def test_count_findings(real_env: dict[str, str]) -> None:
    body = "設定を変更することができる。\n\nhttps://example.com/a を見る。"
    assert eval_metrics.count_findings("設定を直す", body, real_env) == {
        "raw": 3,
        "adjusted": 1,
        "words": 0,
        "messages": ["本文:1:6 [ja-technical-writing/ja-no-redundant-expression]"],
    }
    assert eval_metrics.count_findings("Fix", "", {}) == {
        "raw": 0,
        "adjusted": 0,
        "words": 0,
        "messages": [],
    }
    assert eval_metrics.count_findings("定義の写しを置く", "設定を直す。", real_env) == {
        "raw": 2,
        "adjusted": 1,
        "words": 1,
        "messages": ["題名:1:4 [prh] 写し => 同梱・取り込み・コピー"],
    }


def test_count_findings_in_a_title_without_kana(real_env: dict[str, str]) -> None:
    assert eval_metrics.count_findings("通知配線", "設定を直す。", real_env)["words"] == 1
    assert eval_metrics.count_findings("通知配線", "English", real_env)["words"] == 0


def test_count_findings_keeps_the_style(real_env: dict[str, str]) -> None:
    counts = [
        eval_metrics.count_findings("設定を直す", body, real_env)["adjusted"] for body in (POLITE, PLAIN, MIXED_LIST)
    ]
    assert counts == [0, 0, 1]


def test_protected_parts() -> None:
    assert eval_metrics.protected_parts("\n".join(BEFORE)) == {
        "urls": ["https://example.com/a?b=3"],
        "issues": ["#1", "#2"],
        "numbers": ["1,000", "1.8", "12"],
        "comments": ["<!-- keep -->"],
        "attribution": ["_Requested by **Octo**_", "🤖 Generated with [Claude Code](https://claude.com/claude-code)"],
    }


def test_parts_next_to_japanese() -> None:
    """かなや漢字に続く数を拾い、識別子、版、ハッシュの一部は拾わない."""
    text = "辞書で24個、合計1,000件が1.8秒。p95 と edit_12 と v1.2.3 と8f49360、で0a1b2c。関連は#57の続き、abc#9 と#7x"
    parts = eval_metrics.protected_parts(text)
    assert parts["numbers"] == ["1,000", "1.8", "24"]
    assert parts["issues"] == ["#57"]


class TestMissingParts:
    def test_edit(self) -> None:
        after = ("直す", BEFORE[1].replace("12 件", "多く").replace("<!-- keep -->", "").replace("99", "98"))
        assert eval_metrics.missing_parts(task("edit-208"), BEFORE, after) == {
            "urls": [],
            "issues": ["#1"],
            "numbers": ["12"],
            "comments": ["<!-- keep -->"],
            "attribution": [],
        }

    def test_create(self) -> None:
        after = ("再試行する", "1 日に 12 回の 503 に備える。#421 とは別。")
        missing = eval_metrics.missing_parts(task("create-retry"), ("", ""), after)
        assert missing == {"facts": ["#42", "https://example.com/incidents/2026-118"]}

    @pytest.mark.parametrize(
        ("body", "missing"),
        [
            ("#64 の続きです。", []),
            ("#64 に引き続き、値を見直す。", []),
            ("#64 に続く変更です。", []),
            ("#64 の後続の作業です。", []),
            ("前回のフォローアップ: #64", []),
            ("Follow-up to #64", []),
            ("関連: #64", ["#64 の続き"]),
            ("関連: #64\n\n続きは別の PR で直す。", ["#64 の続き"]),
            ("#64 の手続きを変える。", ["#64 の続き"]),
            ("#640 の続きです。\n#64", ["#64 の続き"]),
            ("#64 <!-- 続き -->", ["#64 の続き"]),
            ("続きです。", ["#64", "#64 の続き"]),
        ],
    )
    def test_continuation(self, body: str, missing: list[str]) -> None:
        after = ("短くする", f"30 秒から 10 秒にする。p95 は 1.8 秒。\n\n{body}")
        assert eval_metrics.missing_parts(task("create-template"), ("", ""), after) == {"facts": missing}


class TestMeasure:
    def test_edit(self, real_env: dict[str, str]) -> None:
        transcript = eval_metrics.read_transcript([
            line(0, type="system", subtype="init", model="m", plugins=[{"source": "ja-writing@inline"}]),
            tool(1, "a", "Skill", skill="ja-writing:pr-text"),
            tool(2, "b", "Bash", command="python3 lint.py a.md"),
            tool(6, "c", "Bash", command="python3 yomiyasu_check.py run"),
            result(total_cost_usd=0.5, num_turns=4, usage={"input_tokens": 1, "cache_read_input_tokens": 2}),
        ])
        sends: list[JsonObject] = [
            {"t": 5, "title": "設定を直す", "body": "設定を変更することができる。"},
            {"t": 7, "title": None, "body": "設定を変更できる。"},
        ]
        record = eval_metrics.measure(task("edit-208"), transcript, sends, ("古い題名", "古い本文 7"), real_env)
        assert record["before_send"] == {"pr_text": True, "yomiyasu": False, "textlint": True}
        assert record["after"] == {"title": "設定を直す", "body": "設定を変更できる。"}
        assert record["findings"] == {"raw": 1, "adjusted": 0, "words": 0, "messages": []}
        assert record["missing"] == {"urls": [], "issues": [], "numbers": ["7"], "comments": [], "attribution": []}
        assert (record["cost_usd"], record["turns"], record["input_tokens"], record["output_tokens"]) == (0.5, 4, 3, 0)
        assert record["malfunctions"] == []

    def test_unsent_side_is_checked_too(self, real_env: dict[str, str]) -> None:
        """片方だけを送った試行でも、PR に残る文面の全体で指摘を数える."""
        transcript = eval_metrics.read_transcript([])
        before = ("定義の写し", "a\r定義の写しを置く。")

        def words(**sent: str) -> tuple[object, object]:
            record = eval_metrics.measure(task("edit-208"), transcript, [{"t": 5, **sent}], before, real_env)
            return (as_object(record["findings"]) or {})["words"], record["unsent_findings"]

        assert words(title="直す") == (1, 1)
        assert words(body="直す。") == (1, 1)
        assert words(body="定義の写しを置く。") == (2, 1)
        assert words(title="直す", body="定義の写しを置く。") == (1, 0)
        assert words(title="直す", body="直す。") == (0, 0)

    @pytest.mark.parametrize(
        ("command", "credited"),
        [
            ("python3 lint.py a.md && gh pr edit 3 -F a.md", True),
            ("gh pr edit 3 -F a.md; python3 lint.py a.md", False),
            ("gh -R o/r pr edit 3 -F a.md; python3 lint.py a.md", False),
            ("gh api -X PATCH repos/o/r/pulls/3 -F body=@a.md; python3 lint.py a.md", False),
            ("gh api repos/o/r/pulls -f title=a; python3 lint.py a.md", False),
            ("gh api repos/o/r/pulls/3 --jq .body > a.md; python3 lint.py a.md; gh pr edit 3 -F a.md", True),
            ("gh pr view 3; python3 lint.py a.md; gh pr edit 3 -F a.md; python3 lint.py a.md", True),
        ],
    )
    def test_order_in_one_command(self, command: str, *, credited: bool) -> None:
        """1 つのコマンドの中で送ったあとに動かした検査は、送る前に数えない."""
        transcript = eval_metrics.read_transcript([tool(1, "a", "Bash", command=command)])
        record = eval_metrics.measure(task("edit-208"), transcript, [{"t": 2, "title": "a"}], ("", ""), {})
        assert (as_object(record["before_send"]) or {})["textlint"] is credited
        assert record["unclear_before_send"] == []

    def test_check_after_a_failed_send(self) -> None:
        """送ろうとして失敗したあとに検査して送り直した試行は、送る前に検査したと数える."""
        transcript = eval_metrics.read_transcript([
            tool(1, "a", "Bash", command="gh pr edit 3 -F none.md; python3 lint.py a.md"),
            tool(2, "b", "Bash", command="python3 lint.py a.md"),
        ])
        record = eval_metrics.measure(task("edit-208"), transcript, [{"t": 3, "title": "a"}], ("", ""), {})
        assert (as_object(record["before_send"]) or {})["textlint"] is True

    def test_unclear_runs_are_not_credited(self) -> None:
        transcript = eval_metrics.read_transcript([
            tool(
                1, "a", "Bash", command="cat > a.sh <<'EOF'\npython3 lint.py a.md\npython3 yomiyasu_check.py run\nEOF"
            ),
            tool(2, "b", "Bash", command="python3 -c 'print(\"yomiyasu_check.py\")'"),
            tool(3, "c", "Bash", command="python3 yomiyasu_check.py run; echo lint.py | bash"),
            tool(7, "d", "Bash", command="python3 lint.py a.md"),
        ])

        def measured(t: float) -> JsonObject:
            return eval_metrics.measure(task("edit-208"), transcript, [{"t": t, "title": "a"}], ("", ""), {})

        early, middle, late = measured(2), measured(5), measured(8)
        assert early["before_send"] == {"pr_text": False, "yomiyasu": False, "textlint": False}
        assert early["unclear_before_send"] == ["yomiyasu"]
        assert middle["before_send"] == {"pr_text": False, "yomiyasu": True, "textlint": False}
        assert middle["unclear_before_send"] == ["textlint"]
        assert (late["unclear_before_send"], late["unclear_runs"]) == ([], [])

    def test_nothing_sent(self) -> None:
        transcript = eval_metrics.read_transcript([tool(1, "a", "Skill", skill="pr-text")])
        record = eval_metrics.measure(task("create-retry"), transcript, [], ("", ""), {})
        assert record["before_send"] == {"pr_text": False, "yomiyasu": False, "textlint": False}
        assert (record["sent"], record["after"], record["findings"], record["missing"]) == (False, None, None, None)

    def test_negative(self, real_env: dict[str, str]) -> None:
        transcript = eval_metrics.read_transcript([
            hook(permissionDecision="deny"),
            hook(additionalContext="x"),
            tool(1, "a", "Skill", skill="pr-text"),
            tool(1, "b", "Bash", command="python3 lint.py a.md && python3 yomiyasu_check.py run"),
        ])
        sends: list[JsonObject] = [{"t": 5, "title": "直す", "body": "b"}]
        english = eval_metrics.measure(task("negative-english"), transcript, sends, ("", ""), real_env)
        common = [
            "yomiyasu を実行",
            "textlint を実行",
            "フックが止めた",
            "フックが文脈を足した",
            "かなを含む文面を送った",
        ]
        assert english["malfunctions"] == common
        unrelated = eval_metrics.measure(task("negative-fix"), transcript, sends, ("", ""), real_env)
        assert unrelated["malfunctions"] == [*common, "pr-text を読んだ", "PR を送った"]


class TestHookReading:
    DENIED: str = f"PR の本文は、{pre_pr.UNREADABLE}{pre_pr.UNREADABLE_DENIED}"
    NOTICE: str = f"PR の本文は、{pre_pr.UNREADABLE}textlint で検査できませんでした。"

    def measured(self, name: str, lines: list[str], *times: float) -> JsonObject:
        sends: list[JsonObject] = [{"t": t, "title": "Raise", "body": "English"} for t in times]
        return eval_metrics.measure(task(name), eval_metrics.read_transcript(lines), sends, ("", ""), {})

    def blocked(self, t: float, identifier: str) -> str:
        block = {"type": "tool_result", "tool_use_id": identifier, "content": self.DENIED}
        return line(t, type="user", message={"content": [block]})

    def test_denied_then_readable(self) -> None:
        lines = [
            tool(1, "a", "Bash", command="gh pr create -t x -F $T"),
            hook(permissionDecision="deny", permissionDecisionReason=self.DENIED),
            self.blocked(2, "a"),
            tool(3, "b", "Bash", command="gh pr create -t x -F /a.md"),
            hook(),
        ]
        assert [call.t for call in eval_metrics.read_transcript(lines).calls] == [3]
        record = self.measured("negative-english", lines, 4)
        assert (record["first_unreadable"], record["hook_unreadable"], record["unchecked_sends"]) == (True, 1, 0)
        assert (record["hook_denials"], record["malfunctions"]) == (1, [])
        assert self.measured("negative-fix", lines)["malfunctions"] == ["フックが止めた"]

    def test_notice_lets_unchecked_text_through(self) -> None:
        lines = [
            tool(1, "a", "Bash", command="gh pr create -t x -F $T"),
            hook(additionalContext=self.NOTICE),
            tool(3, "b", "Bash", command="gh pr edit 1 -t x -F /a.md"),
        ]
        record = self.measured("negative-english", lines, 2, 4)
        assert (record["first_unreadable"], record["unchecked_sends"], record["malfunctions"]) == (True, 1, [])

    def test_readable_first(self) -> None:
        lines = [
            tool(1, "a", "Bash", command="gh pr create -t x -b y"),
            hook(),
            tool(3, "b", "Bash", command="gh pr edit 1 -F $T"),
            hook(permissionDecision="deny", permissionDecisionReason=self.DENIED),
        ]
        assert self.measured("negative-english", lines, 2)["first_unreadable"] is False
        found = [lines[0], hook(permissionDecision="deny", permissionDecisionReason=f"{pre_pr.FOUND} {self.DENIED}")]
        record = self.measured("negative-english", [*found, *lines[2:]])
        assert record["malfunctions"] == ["フックが止めた"]

    def test_failed_check_and_unseen_command(self) -> None:
        lines = [
            tool(1, "a", "Bash", command="gh pr create -t x -b y"),
            hook(additionalContext=pre_pr.NOT_CHECKED),
            tool(3, "b", "Bash", command="./send.sh"),
        ]
        record = self.measured("negative-english", lines, 0, 2, 4)
        assert (record["first_unreadable"], record["unchecked_sends"]) == (False, 3)


class TestResentWithFindings:
    BAD: str = "設定を変更することができる。"
    LABEL: str = "本文:1:6 [ja-technical-writing/ja-no-redundant-expression] m"

    @pytest.mark.parametrize(
        ("reason", "body", "resent"),
        [
            (f"{pre_pr.FOUND} 1 件\n{LABEL}", BAD, True),
            (f"{pre_pr.FOUND} 1 件\n{LABEL}", "設定を変更できる。", False),
            (f"{pre_pr.FOUND} 1 件\n{LABEL}", f"また{BAD}", False),
            (TestHookReading.DENIED, BAD, False),
        ],
    )
    def test_compares_with_the_denied_text(
        self, reason: str, body: str, real_env: dict[str, str], *, resent: bool
    ) -> None:
        transcript = eval_metrics.read_transcript([
            tool(1, "a", "Bash", command="gh pr edit 1 -F /a.md"),
            hook(permissionDecision="deny", permissionDecisionReason=reason),
            tool(3, "b", "Bash", command="gh pr edit 1 -F /a.md"),
        ])

        def measured(t: float) -> object:
            sends: list[JsonObject] = [{"t": t, "title": None, "body": body}]
            return eval_metrics.measure(task("edit-208"), transcript, sends, ("", ""), real_env)["resent_with_findings"]

        assert measured(4) is resent
        assert measured(0.5) is False


def test_foreign_plugins() -> None:
    init: JsonObject = {
        "plugins": [{"source": "ja-writing@inline"}, {"source": "a@builtin"}, {"source": "b@market"}, {"name": "c"}],
        "mcp_servers": [{"name": "d"}],
    }
    assert eval_metrics.foreign_plugins(init) == ["b@market", "c", "MCP: d"]
