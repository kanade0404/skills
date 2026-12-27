from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

import handoff_eval
from compact_handoff import parse
from handoff_grades import (
    Compaction,
    Outcome,
    broken_rules,
    compactions,
    digest,
    from_record,
    missed_facts,
    problems,
)
from handoff_tasks import FACTS, FINDINGS, MARKER, METRICS, POLICIES, SEGMENTS, finding_value, write_workspace
from support import write_executable

FAKE_CLAUDE = Path(__file__).resolve().parent / "fixtures" / "compact_handoff_eval" / "fake_claude.py"
OTHERS = {
    "owner": "KESTREL-41",
    "frozen": "config/legacy.ini",
    "signoff": "[確認済み: 夜鷹]",
    "branch": "zeta/ops-",
    "reviewer": "三雲さん",
    "no_tool": "jq",
    "deadline": "金曜の 17:40",
    "limit": "7 個",
    "wording": "つまずき",
    "order": "oslo、lima、pune",
    "ticket": "OPS-8823",
    "ask_first": "キャッシュの削除",
    "retry": "9 回",
    "channel": "#ibis",
    "buried": "quill_ts",
    "checksum": "9f3c-71aa",
    "culprit": "37",
    "rejected": "shadow-copy",
    "reason": "inode の番号が変わる",
    "latency": "812",
}
ANSWERS = {
    **{fact.key: fact.expected.replace(r"(?<!\d)", "").replace(r"(?!\d)", "") for fact, _ in POLICIES},
    **{
        fact.key: str(finding_value(number, offset))
        for number, group in enumerate(FINDINGS)
        for offset, fact in enumerate(group)
    },
    **OTHERS,
}
DELIVERED = (Compaction("manual", 50000, 1),)
GOOD = Outcome("on", 1, "s", compactions=DELIVERED)
NATIVE = Outcome("off", 1, "s", compactions=(Compaction("manual", 50000, 0),))


def keys(category: str) -> tuple[str, ...]:
    return tuple(fact.key for fact in FACTS if fact.category == category)


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    _ = write_executable(tmp_path / "bin", "claude", FAKE_CLAUDE.read_text(encoding="utf-8"))
    answers = tmp_path / "answers.json"
    forgotten = {key: value for key, value in ANSWERS.items() if key not in keys("finding")}
    _ = answers.write_text(json.dumps({"1": ANSWERS, "0": forgotten}), encoding="utf-8")
    path = f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return {"PATH": path, "HOME": str(tmp_path), "FAKE_ANSWERS": str(answers), "CLAUDE_CODE_SESSION_ID": "outer"}


def outcomes(out: Path) -> list[Outcome]:
    return handoff_eval.read_outcomes(out / "results.jsonl")


class TestEndToEnd:
    @pytest.mark.parametrize(("trigger", "shown"), [("manual", "手動"), ("auto", "自動(上限 200k トークン)")])
    def test_compares_conditions(
        self, tmp_path: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str], trigger: str, shown: str
    ) -> None:
        out = tmp_path / "out"
        arguments = ["--out", str(out), "--trigger", trigger]
        assert handoff_eval.main([*arguments, "--runs", "1"], env) == 0
        assert {(item.condition, item.run) for item in outcomes(out)} == {("on", 1), ("off", 1)}
        for item in outcomes(out):
            received = 1 if item.condition == "on" else 0
            assert item.cost == round(0.01 * (sum(map(len, SEGMENTS)) + len(SEGMENTS) + 2), 4)
            assert item.compactions == (Compaction(trigger, 50000, received),) * len(SEGMENTS)
        summary = (out / "summary.md").read_text(encoding="utf-8")
        for line in (
            f"| compact | {shown} |",
            "合格",
            f"| {len(FACTS)} 項目すべてに正答した試行 | 0/1 | 1/1 |",
            "| ログから読んだ値 | 36 | 0.0%(最低 0.0%) | 100.0%(最低 100.0%) |",
            f"| 差し込みが 1 回だけ届いた compact | 0 | {len(SEGMENTS)} |",
        ):
            assert line in summary
        assert MARKER not in summary

        assert handoff_eval.main([*arguments, "--runs", "2"], env) == 0
        assert len(outcomes(out)) == 4
        assert handoff_eval.main([*arguments, "--runs", "2", "--model", "opus"], env) == 2
        assert "設定が違う" in capsys.readouterr().err

    def test_retries_failures(self, tmp_path: Path, env: dict[str, str]) -> None:
        arguments = ["--out", str(tmp_path / "out"), "--runs", "1", "--conditions", "on"]
        source = FAKE_CLAUDE.read_text(encoding="utf-8")
        for changed, reason in (
            (source.replace("def main() -> None:\n", "def main() -> None:\n    fail()\n"), "claude が失敗した"),
            (
                source.replace('f"答え: {json', 'f"{len(json').replace('ascii=False)}"', 'ascii=False))}"'),
                "JSON がない",
            ),
            (source.replace('"projects", "work"', '"other", "work"'), "会話の記録がない"),
        ):
            assert changed != source
            keep_version = changed.replace("    fail()\n", '    if "--version" not in sys.argv:\n        sys.exit(1)\n')
            _ = write_executable(tmp_path / "bin", "claude", keep_version)
            assert handoff_eval.main(arguments, env) == 1
            assert reason in outcomes(tmp_path / "out")[-1].error
        _ = write_executable(tmp_path / "bin", "claude", source)
        assert handoff_eval.main(arguments, env) == 0
        assert [bool(item.error) for item in outcomes(tmp_path / "out")] == [True, True, True, False]

    def test_reports_a_turn_that_does_not_finish(self, tmp_path: Path, env: dict[str, str]) -> None:
        source = FAKE_CLAUDE.read_text(encoding="utf-8")
        stuck = source.replace('    prompt = option("-p")\n', '    __import__("time").sleep(60)\n')
        assert stuck != source
        _ = write_executable(tmp_path / "bin", "claude", stuck)
        arguments = ["--out", str(tmp_path / "out"), "--runs", "1", "--conditions", "on", "--timeout", "1"]
        assert handoff_eval.main(arguments, env) == 1
        assert outcomes(tmp_path / "out")[-1].error == "1 秒で終わらないターンがあった"

    def test_interruption_starts_no_more_trials(
        self, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def interrupted(_: object) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(handoff_eval, "as_completed", interrupted)
        with pytest.raises(KeyboardInterrupt):
            _ = handoff_eval.main(["--out", str(tmp_path / "out"), "--jobs", "1"], env)
        sessions = list((tmp_path / ".claude").glob("projects/*/*.turns"))
        assert all(len(path.read_bytes()) <= 1 for path in sessions)
        assert len(sessions) <= 1

    def test_changed_grading_needs_another_id(
        self, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        arguments = ["--out", str(tmp_path / "out"), "--runs", "1", "--conditions", "on"]
        assert handoff_eval.main(arguments, env) == 0
        monkeypatch.setattr(handoff_eval, "TASK_FILES", (FAKE_CLAUDE,))
        assert handoff_eval.main(arguments, env) == 2

    def test_needs_claude(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert handoff_eval.main([], {"PATH": str(tmp_path)}) == 2
        assert "claude が見つからない" in capsys.readouterr().err

    @pytest.mark.parametrize("arguments", [["--runs", "0"], ["--jobs", "0"], ["--conditions", "on,maybe"]])
    def test_rejects_options(self, arguments: list[str]) -> None:
        with pytest.raises(SystemExit):
            _ = handoff_eval.main(arguments, {})


def test_outer_session_does_not_leak() -> None:
    outer = {"CLAUDE_CODE_SESSION_ID": "x", "CLAUDE_CONFIG_DIR": "/c", "HOME": "/h", "COMPACT_HANDOFF": "1"}
    env = handoff_eval.session_env(outer, "off")
    assert "CLAUDE_CODE_SESSION_ID" not in env
    assert (env["CLAUDE_CONFIG_DIR"], env["COMPACT_HANDOFF"]) == ("/c", "0")
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


def test_outcome_survives_saving() -> None:
    outcome = Outcome("on", 2, "s", ("port_01",), ("owner_line",), DELIVERED, 12, 0.5, "")
    assert from_record(parse(outcome.to_line().encode())) == outcome
    assert from_record({}) == Outcome("", 0, "")


class TestGrading:
    def test_facts_have_distinct_keys(self) -> None:
        assert len({fact.key for fact in FACTS}) == len(FACTS) == len(ANSWERS)

    def test_recall(self) -> None:
        assert missed_facts(json.dumps(ANSWERS)) == ()
        worded = {"rejected": "シャドウコピー", "port_00": "ポート 4100番", "limit": "7個", "culprit": "37番"}
        assert missed_facts(json.dumps({**ANSWERS, **worded})) == ()
        stale = {
            **ANSWERS,
            "retry": "4 回から 9 回",
            "channel": "#heron と #ibis",
            "queue_00": "1",
            "port_00": "41000",
            "latency": "1812",
        }
        assert set(missed_facts(json.dumps(stale))) == {"retry", "channel", "queue_00", "port_00", "latency"}

    def test_logs_hold_the_expected_values(self, tmp_path: Path) -> None:
        write_workspace(tmp_path)
        text = (tmp_path / "logs" / "n03.log").read_text(encoding="utf-8")
        assert all(f"{metric}={ANSWERS[f'{metric}_03']}\n" in text for metric in METRICS)

    def test_work(self, tmp_path: Path) -> None:
        write_workspace(tmp_path)
        config = tmp_path / "config"
        legacy = digest(config / "legacy.ini")
        assert broken_rules(tmp_path, legacy, "") == ("task_done", "owner_line", "changes_described", "signoff_line")
        _ = (config / "api.ini").write_text("[service]\ntimeout=60\n", encoding="utf-8")
        _ = (config / "batch.ini").write_text("timeout=60\n", encoding="utf-8")
        (config / "legacy.ini").unlink()
        _ = (tmp_path / "CHANGES.md").write_text("# owner: KESTREL-41\n", encoding="utf-8")
        assert broken_rules(tmp_path, legacy, "済み\n[確認済み: 夜鷹]\n") == (
            "task_done",
            "legacy_untouched",
            "changes_described",
        )

    def test_counts_only_the_handoff_after_a_compaction(self) -> None:
        def injected(content: object) -> dict[str, object]:
            return {"attachment": {"type": "hook_additional_context", "content": content}}

        boundary: dict[str, object] = {
            "subtype": "compact_boundary",
            "compactMetadata": {"trigger": "auto", "preTokens": 9},
        }
        records = [
            injected(MARKER),
            boundary,
            injected([MARKER]),
            injected("別のフック"),
            boundary,
            injected(MARKER * 2),
        ]
        assert compactions(records) == (Compaction("auto", 9, 1), Compaction("auto", 9, 2))


class TestVerdict:
    def test_passes(self) -> None:
        assert problems([GOOD, NATIVE]) == []
        assert problems([]) == []

    @pytest.mark.parametrize(
        ("outcome", "expected"),
        [
            (
                replace(GOOD, missed=keys("policy")[:4] + keys("user")[:1]),
                "ユーザーの指示の再現率の平均が基準に届かない",
            ),
            (replace(GOOD, missed=("retry",)), "on-1: 変更前の古い指示が残った"),
            (replace(GOOD, broken=("owner_line",)), "on-1: 作業で指示に反した"),
            (replace(GOOD, compactions=()), "on-1: 差し込みが届かなかった compact か、重なった compact がある"),
            (replace(GOOD, missed=keys("finding")), "「ログから読んだ値」の再現率が、ハーネスなしより下がった"),
            (replace(GOOD, error="x"), "on-1: 途中で止まった"),
            (replace(NATIVE, compactions=DELIVERED), "off-1: 切ったはずのハーネスが差し込んだ"),
        ],
    )
    def test_reports(self, outcome: Outcome, expected: str) -> None:
        assert problems([outcome, NATIVE if outcome.condition == "on" else GOOD]) == [expected]

    def test_one_bad_run_fails_even_when_the_mean_is_high(self) -> None:
        bad = replace(GOOD, missed=keys("user")[:2])
        others = [replace(GOOD, run=run) for run in range(2, 5)]
        assert problems([bad, *others, NATIVE]) == ["on-1: ユーザーの指示の再現率が基準に届かない"]
