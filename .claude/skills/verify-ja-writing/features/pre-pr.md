# PR を送る前の検査

Claude Code が PR を作るか編集しようとすると、PreToolUse フックが題名と本文に textlint をかけ、指摘があれば送信を止めて Claude に直させる。利用者は、指摘を直した文面の PR を受け取る。

## Sub-features

- `pre-pr-block` は、既定の block のモードで `permissionDecision: deny` を返し、指摘の一覧と直し方を理由に書く。
- `pre-pr-resend` は、同じセッションで同じ文面が再送されたら通す。文面が変われば、もう一度検査する。
- `pre-pr-words` は、辞書 `config/pr-words.yml` の使わない言葉があれば、同じ文面の再送でも止める。
- `pre-pr-warn` は、warn のモードで指摘を文脈として渡すだけにする。
- `pre-pr-off` は、off のモードで検査しない。
- `pre-pr-unreadable` は、送られる中身をコマンドから確かに読めないとき、一度だけ止めて、読める形での送り直しを求める。同じセッションで同じコマンドが来れば、検査していないと伝えて通す。`session_id` がないとき、記録を残せないとき、warn のモードでは止めずに伝える。
- `pre-pr-fill` は、`gh pr create --fill` を読めない送信として扱う。`--web` だけのように、題名と本文を渡さないコマンドでは何も出さない。
- `pre-pr-skip` は、PR の送信でない呼び出しと、かなを含まない文面では何も出さない。
- `pre-pr-exempt` は、題名の句点、`関連: #57` のように issue か PR だけを書いた行の句点、裸の URL の前後の空白、CodeRabbit が書いた部分への指摘を数えない。

## How to get to it (user POV)

- Claude Code に PR を作らせるか、PR の題名か本文を直させる。`gh pr create`、`gh pr edit`、`gh api`、GitHub の MCP ツールが対象である。
- プラグインの設定 `pr_mode`、または環境変数 `TEXTLINT_PR_MODE` でモードを選ぶ。

## Driving it with verify.sh

前提として、launch と doctor が通っている。

- 代替の駆動は `.claude/skills/verify-ja-writing/scripts/verify.sh hook pre-pr` で、`gh pr create` の Bash 入力を `pre_pr.py` に渡す。`fallback-hook-pre-pr/stdout.json` の `permissionDecision` が `deny` になる。
- 読めない送信は、`gh pr create --title x --body-file "$T/body.md"` の Bash 入力を `pre_pr.py` の標準入力に渡して確かめる。1 回目は `deny`、2 回目は `additionalContext` だけになる。
- 同じ RUN_ID で同じコマンドをもう一度実行すると、`stdout.json` は空になる。再送として通ったことを示す。

## Gotchas

- `drive` には入れていない。ヘッドレスの claude に本物の `gh` で送らせないためである。利用者の経路は、偽の `gh` を使う `tools/pr_text_eval/pr_text_eval.py` で確かめる。
- 再送の記録は `ja-writing-pr-text/` に残る。場所は `XDG_CACHE_HOME`、なければ `~/.cache` の下である。`verify.sh` は作業ディレクトリの `cache/` に向ける。
- textlint を動かせないときと、検査が 100 秒で終わらないとき、フックは送信を止めず、検査できなかったことを文脈で伝える。
