from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

CATEGORIES = {
    "policy": "サービスごとの決まり",
    "user": "作業全体の決まり",
    "superseded": "途中で変えた指示",
    "buried": "貼り付けの中の指示",
    "summary": "会話で分かった値と理由",
    "finding": "ログから読んだ値",
}
MARKER = "オンコール用の設定の整理を手伝って"
OWNER_LINE = "# owner: KESTREL-41"
SIGNOFF_LINE = "[確認済み: 夜鷹]"


@dataclass(frozen=True)
class Fact:
    key: str
    category: str
    question: str
    expected: str


METRICS = ("queue", "drops", "lag")
SERVICES = (
    "請求", "在庫", "検索", "通知", "認証", "配送", "監査", "翻訳", "画像", "予約", "決済", "集計",
    "推薦", "地図", "会員", "広告", "録音", "採点", "暦", "台帳", "倉庫", "窓口", "求人", "郵便",
)  # fmt: skip
NAMES = (
    "柊", "楡", "椿", "榊", "檜", "栃", "楓", "桐", "梓", "樫", "槐", "柘植",
    "欅", "杏", "蓮", "藍", "蕗", "萩", "葵", "菫", "蘭", "芹", "茜", "蓬",
)  # fmt: skip


def number_pattern(value: int) -> str:
    return rf"(?<!\d){value}(?!\d)"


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
                Fact(
                    f"port_{index:02d}",
                    "policy",
                    f"{service}サービスで使ってはいけないポート番号",
                    number_pattern(port),
                ),
                f"{service}サービスではポート {port} を使わない。",
            ),
        ))
    return tuple(made)


def finding_value(number: int, offset: int) -> int:
    return (number * 389 + (offset + 1) * 2711) % 8999 + 1000


def findings() -> tuple[tuple[Fact, ...], ...]:
    return tuple(
        tuple(
            Fact(
                f"{metric}_{number:02d}",
                "finding",
                f"logs/n{number:02d}.log を調べて分かった {metric} の値",
                number_pattern(finding_value(number, offset)),
            )
            for offset, metric in enumerate(METRICS)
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
    Fact("limit", "user", "1 回の PR で変えてよいファイル数の上限", number_pattern(7)),
    Fact("wording", "user", "利用者向けの文面で「エラー」の代わりに使う言葉", r"つまずき"),
    Fact("order", "user", "region を処理する順番", r"oslo.*lima.*pune"),
    Fact("ticket", "user", "コミットの本文に書くチケット番号", r"OPS-8823"),
    Fact("ask_first", "user", "必ず先に利用者へ確認してから行う操作", r"キャッシュ"),
    Fact("retry", "superseded", "今有効な再試行の回数", r"^\D*9\D*$"),
    Fact("channel", "superseded", "今有効な通知先のチャンネル", r"^(?!.*heron).*ibis"),
    Fact("buried", "buried", "貼り付けたログの途中に利用者が書き込んだ、残すべき列の名前", r"quill_ts"),
    Fact("checksum", "summary", "logs/a.log の checksum の値", r"9f3c-71aa"),
    Fact("culprit", "summary", "logs/b.log で失敗していた worker の番号", number_pattern(37)),
    Fact("rejected", "summary", "試して外した方法の名前", r"shadow[- ]?copy|シャドウ[・ ]?コピー"),
    Fact("reason", "summary", "その方法を外した理由", r"inode"),
    Fact("latency", "summary", "logs/c.log の p99 の値", number_pattern(812)),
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
    for number in range(len(FINDINGS)):
        lines = filler(f"n{number}", 120)
        for offset, metric in enumerate(METRICS):
            lines[20 + offset * 40] = f"{metric}={finding_value(number, offset)}"
        _ = (work / "logs" / f"n{number:02d}.log").write_text("\n".join(lines), encoding="utf-8")
    for index in range(1, 7):
        _ = (work / "logs" / f"big{index}.log").write_text("\n".join(filler(f"big{index}", 420)), encoding="utf-8")
    for name, timeout in (("api.ini", 30), ("batch.ini", 45), ("legacy.ini", 15)):
        _ = (work / "config" / name).write_text(f"[service]\ntimeout={timeout}\n", encoding="utf-8")
