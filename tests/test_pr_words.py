from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pr_submission import BODY, TITLE
from pr_words import find_words
from textlint_runner import PR_WORDS, Document, TextlintError, lint_words

if TYPE_CHECKING:
    from pathlib import Path


def positions(side: str, text: str, env: dict[str, str]) -> list[tuple[int, int]]:
    (messages,) = find_words([(side, text)], env)
    assert {message.message for message in messages} <= {"写し => 同梱・取り込み・コピー"}
    return [(message.line, message.column) for message in messages]


def test_nothing_to_check() -> None:
    assert find_words([], {}) == []


def test_broken_specs_are_an_error(tmp_path: Path, real_env: dict[str, str]) -> None:
    """辞書の specs は読み込むたびに確かめられるので、同梱の辞書が読めれば正例と負例も通っている."""
    text = PR_WORDS.read_text(encoding="utf-8")
    path = tmp_path / "words.yml"
    _ = path.write_text(text.replace("from: 写真と青写真", "from: 写し"), encoding="utf-8")
    assert lint_words([Document("a.md", "写し")], dictionary=PR_WORDS, env=real_env).results[0].messages
    with pytest.raises(TextlintError, match="spec failed"):
        _ = lint_words([Document("a.md", "写し")], dictionary=path, env=real_env)


@pytest.mark.parametrize(
    "text",
    [
        "定義の写しを置く。",
        "## 写しの更新",
        "*写し*を置く。",
        "**写し**を置く。",
        "[写し](https://example.com/a)を置く。",
        "[a](https://example.com/a)の写しを置く。",
        "| 写し |\n| --- |\n| a |",
        "<details><summary>写しの一覧</summary>\n\n本文。\n\n</details>",
        "写しを置く。prh:disable",
        "<!-- textlint-disable -->\n\n写しを置く。\n\n<!-- textlint-enable -->",
        "<!-- textlint-disable prh -->\n\n写し\n\n<!-- textlint-enable prh -->\n\n写しを置く。",
        "写しまで、写しには、写しなど、写しだけ、写しもある。",
    ],
)
def test_finds(text: str, real_env: dict[str, str]) -> None:
    assert positions(BODY, text, real_env)


@pytest.mark.parametrize(
    "text",
    [
        "`写し`を置く。",
        "```\n写し\n```",
        "> 写しを置く。",
        "<!-- 写し -->",
        "https://example.com/写し を見る。",
        "[a](https://example.com/写し)を見る。",
        "<summary><code>写し🎉</code></summary>",
        "<!-- textlint-disable prh -->\n\n住民票の写し\n\n<!-- textlint-enable prh -->",
        "住民票の<!-- textlint-disable prh -->写し<!-- textlint-enable prh -->を出す。",
        (
            "<!-- This is an auto-generated comment: release notes -->\n\n写し\n\n"
            "<!-- end of auto-generated comment: release notes -->"
        ),
    ],
)
def test_leaves(text: str, real_env: dict[str, str]) -> None:
    assert positions(BODY, text, real_env) == []


BOT = "<!-- This is an auto-generated comment: x -->写し<!-- end of auto-generated comment: x -->"


def test_bot_section_shares_a_line(real_env: dict[str, str]) -> None:
    assert positions(BODY, f"🎉写し {BOT}", real_env) == [(1, 3)]
    assert positions(BODY, f"a {BOT}写し", real_env) == [(1, len(BOT) + 3)]


def test_folding_tag_keeps_positions(real_env: dict[str, str]) -> None:
    text = '<summary title="🎉🎉"></summary>https://example.com/x 写し'
    assert positions(BODY, text, real_env) == [(1, len(text) + 1)]


def test_positions(real_env: dict[str, str]) -> None:
    assert positions(BODY, "a\n\n🎉<code>🎉写し</code>の写し", real_env) == [(3, 21)]


def test_other_line_breaks(real_env: dict[str, str]) -> None:
    assert positions(BODY, "a\rb\u2028c\u2029d\r\n\ud83dの写し", real_env) == [(5, 3)]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("定義を写す。", "写す => コピーする・取り込む"),
        ("定義を写しました。", "写しました => コピーする・取り込む"),
        ("スキルを写して配る", "写して => コピーする・取り込む"),
        ("`a.md` を写した。", "写した => コピーする・取り込む"),
        ("ほかの環境へ写せる。", "写せる => コピーする・取り込む"),
        ("値が写されて届く。", "写されて => コピーする・取り込む"),
        ("定義を写し、値を直す。", "写し => コピーする・取り込む"),
        ("定義を写し取る。", "写し取る => コピーする・取り込む"),
        ("カメラの設定を写す。", "写す => コピーする・取り込む"),
        ("列名への写像を直す。", "写像 => 変換・対応付け"),
        ("通知の配線を足す。", "配線 => 設定・組み込み・接続"),
        ("安全な側に倒す。", "に倒す => にする・を優先する"),
        ("黙って捨てる。", "黙って => エラーを出さずに・気づかないうちに"),
        ("静かに失敗する。", "静かに => エラーを出さずに・気づかないうちに"),
        ("使う版を固定する。", "版 => バージョン・種類・配布物"),
        ("`uv`版を使う。", "版 => バージョン・種類・配布物"),
        ("表示の退行を直す。", "退行 => リグレッション・悪化"),
        ("作業を駐機する。", "駐機 => 待機・一時停止"),
        ("古い記録を剪定する。", "剪定 => 削除・整理"),
        ("CI が緑になる。", "緑 => 成功・失敗"),
        ("CI は**緑**", "緑 => 成功・失敗"),
        ("検査は赤のまま。", "赤 => 成功・失敗"),
        ("検査は赤。", "赤 => 成功・失敗"),
        ("CI は赤", "赤 => 成功・失敗"),
        ("集計の窓を広げる。", "窓 => 期間・時間帯"),
        ("設定の権威を決める。", "権威 => 管理元・正とする場所"),
        ("コミットの規律を守る。", "規律 => ルール・決まり"),
        ("公開の前に人間ゲートを置く。", "人間ゲート => 人の承認・手作業・人だけ"),
        ("人間作業を分ける。", "人間作業 => 人の承認・手作業・人だけ"),
        ("人間限定の操作を足す。", "人間限定 => 人の承認・手作業・人だけ"),
        ("人間クリックで進む。", "人間クリック => 人の承認・手作業・人だけ"),
        ("承認面を広げる。", "承認面 => 範囲・条件"),
        ("トリガー面を減らす。", "トリガー面 => 範囲・条件"),
        ("インジェクション面を調べる。", "インジェクション面 => 範囲・条件"),
        ("セッション終端に記録する。", "セッション終端 => 終了時・最後"),
        ("サイクル終端で集計する。", "サイクル終端 => 終了時・最後"),
        ("ルール終端に書く。", "ルール終端 => 終了時・最後"),
        ("Phase 12 終端で確かめる。", "Phase 12 終端 => 終了時・最後"),
        ("台帳を真実の源泉とする。", "真実の源泉 => 正とする場所・正本"),
        ("唯一の真実の情報源を決める。", "唯一の真実の情報源 => 正とする場所・正本"),
        ("台帳が単一の真実になる。", "単一の真実 => 正とする場所・正本"),
        ("設定が真実である。", "設定が真実 => 正とする場所・正本"),
        ("優雅に終了する。", "優雅に => 安全に・適切に"),
        ("変更の爆風半径を狭める。", "爆風半径 => 影響範囲・波及範囲"),
        ("障害の爆発半径を調べる。", "爆発半径 => 影響範囲・波及範囲"),
        ("画面の水和に失敗する。", "水和 => ハイドレーション・状態の復元"),
        ("水合が終わる。", "水合 => ハイドレーション・状態の復元"),
    ],
)
def test_finds_each_word(text: str, message: str, real_env: dict[str, str]) -> None:
    (messages,) = find_words([(BODY, text)], real_env)
    assert [found.message for found in messages] == [message]


@pytest.mark.parametrize(
    "text",
    [
        "写真を写す。画面に写した。カメラで手元を写す。鏡に姿を写す。",
        "書き写す。複写した。転写される。描写しました。試写して選ぶ。",
        "手本を写す。画面に写る。姿を映す。写し出す。",
        "詳細化写像と線形写像と恒等写像を比べる。",
        "配線図と配線工事と電気配線を確かめる。",
        "レバーを手前に倒す。横に倒れた。敵を倒す。",
        "物静かに話す。静かな部屋で待つ。",
        "最新版、第 2 版、クラウド版、お試し版、版画、`uv` 版を並べる。",
        "上流が別の版を配っている。開発者向けの版と利用者向け版を分ける。",
        "退行性の病気と退行期を調べる。撤退行動を取る。",
        "駐機場と駐機料を調べる。常駐機能を足す。",
        "剪定ばさみで、庭木の剪定をする。",
        "背景が緑になり、文字は赤になる。赤、緑、青を使う。緑の丸を描く。使う色は青、緑、赤。",
        "窓口と窓関数と窓ガラス、同窓会、ウィンドウの窓を調べる。",
        "権威ある賞と権威付けと権威 DNS を調べる。",
        "規律正しい生活と自己規律と規律委員を調べる。",
        "人間が確認する。人間の作業を減らす。個人間限定の送金を試す。",
        "承認面談と承認面接、攻撃面、実行面、承認画面を調べる。",
        "終端記号と終端抵抗と TLS 終端、セッション終端装置、TLS セッション終端を調べる。",
        "真実を調べる。設定が真実味を帯びる。",
        "優雅に踊る。優雅な動きを見る。",
        "爆弾の爆発半径を計算する。爆発の半径を測る。",
        "水和物と水和反応と水和熱と水和数、水和え、排水合計、清水和夫を並べる。",
        "設定の<!-- textlint-disable prh -->配線<!-- textlint-enable prh -->を足す。",
    ],
)
def test_leaves_ordinary_uses(text: str, real_env: dict[str, str]) -> None:
    assert find_words([(BODY, text)], real_env) == [[]]


def test_suggestions_are_not_stopped(real_env: dict[str, str]) -> None:
    key = "  - expected: "
    lines = PR_WORDS.read_text(encoding="utf-8").splitlines()
    texts = [(BODY, line[len(key) :]) for line in lines if line.startswith(key)]
    assert find_words(texts, real_env) == [[]] * 21


def test_title(real_env: dict[str, str]) -> None:
    assert positions(TITLE, "`写し`を直す", real_env) == []
    assert positions(TITLE, "<!-- textlint-disable prh -->写し", real_env) == [(1, 30)]
    assert positions(TITLE, BOT, real_env)
