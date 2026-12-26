# skills

エージェント向けのプラグインとスキルを置くリポジトリ。Claude Code と Codex にはプラグインとして、その他のエージェントにはスキルとして入れる。

## pstack を前提にする

ここのプラグインは、[pstack](https://github.com/cursor/plugins/tree/main/pstack)が一緒に入っていることを前提にする。pstack にある手順は持たず、pstack に足りない部分だけを置く。先に pstack を入れるか、claude.ai のアカウントで有効にしておく。

`plugin.json` の `dependencies` には書いていない。書くと、アカウントの同期だけで pstack が入る環境では、`productivity` が読み込まれなくなるからだ（Claude Code 2.1.358 で確認）。

pstack のスキルの多くは `disable-model-invocation` を指定していて、Skill ツールでは呼べない。ここのスキルから使うときは、pstack の `SKILL.md` やプレイブックを Read するように書く。pstack の場所は、入れ方で変わる。スキルには ID やバージョンを書かず、`claude plugin list --json` の `installPath` から求めるように書く。

## ja-writing

日本語の文章を検査、推敲するプラグイン。次の 3 つのスキルとフックを含む。

- `textlint`: textlint で `.md`・`.txt` を検査し、指摘を直す
- `yomiyasu`: AI が書いた日本語を、意味を保ったまま読みやすく直す（[nanaism/yomiyasu](https://github.com/nanaism/yomiyasu)の写し）
- `pr-text`: PR を作るときと、題名か本文を編集するときに、送る前の文面へ yomiyasu と textlint をかける

textlint には次のルールを同梱している。フィルタは comments と allowlist を有効にしている。

- `textlint-rule-preset-ja-technical-writing`
- `textlint-rule-preset-ja-spacing`
- `@textlint-ja/textlint-rule-preset-ai-writing`

### 入れ方

Claude Code:

```
/plugin marketplace add kanade0404/skills
/plugin install ja-writing@kanade0404-skills
```

Codex:

```
codex plugin marketplace add kanade0404/skills
codex plugin add ja-writing@kanade0404-skills
```

Codex は信頼していないフックを実行しない。入れたあとに `/hooks` でフックを確認して信頼する。

Cursor には、プラグインとしてスキルを入れる。Customize の From GitHub Repository で `kanade0404/skills` を取り込み、プラグインを選んで入れる。Cursor 向けのマニフェストは `.cursor-plugin/` にあり、フックは含めていない。textlint のスキルを使うなら、作業するリポジトリの環境に Python 3.9 以上と bun 1.3 以上を用意する。

プラグインで入れたスキルがクラウドエージェントに届くかは、まだ確かめていない。届かなければ、スキルを同期される `~/.cursor/skills/` にコピーで入れ、Settings → Agents → Context and Tools の Sync Skills for Cloud Agents を有効にする。

```
npx skills add kanade0404/skills -g -a cursor --copy
```

Gemini CLI などのその他のエージェントには、スキルだけを次のコマンドで入れる。

```
npx skills add kanade0404/skills
```

### フック

Claude Code と Codex では、次のフックが動く。括弧の中は Claude Code のプラグイン設定の名前。

| フック | 内容 | 切り替え |
| --- | --- | --- |
| SessionStart | 依存を入れ、文章の規約（`config/guidelines.md`）を文脈に渡す | `TEXTLINT_SESSION_CONTEXT`（`session_context`） |
| PostToolUse | エージェントが書き換えた `.md`・`.txt` を検査し、指摘を返す | `TEXTLINT_HOOK_MODE`（`hook_mode`）: `block`・`warn`・`off` |
| PreToolUse | PR の題名と本文を、送る前に検査する。指摘があれば送信を止める | `TEXTLINT_PR_MODE`（`pr_mode`）: `block`・`warn`・`off` |
| Stop | ターンの最後の答えを検査する。既定では利用者にだけ表示する | `TEXTLINT_STOP_MODE`（`stop_mode`）: `notify`・`block`・`off` |

かなを含まない本文は検査しない。規約は数百トークンで、セッションの開始、`/clear`、compact のたびに1回だけ入る。

PreToolUse は、`gh pr create`、`gh pr edit`、`gh api` での `pulls` への POST と PATCH を検査する。MCP ツールは `create_pull_request` と `update_pull_request` を検査する。GraphQL での送信と、`bash -c` やスクリプトの中からの送信は見つけられない。見るのは送る文面だけなので、本文だけを編集するとき、今の題名に残る言葉は指摘しない。止めたあとに同じ文面を同じセッションで再送すると、誤検知とみなして通す。ただし、辞書 `config/pr-words.yml` にある使わない言葉は、再送しても止める。変数や `--fill` を使うなどして送られる中身を読めないときは、一度止めて、読める形での送り直しを求める。同じコマンドをもう一度送れば、検査していないと伝えて通す。textlint を動かせないときも、そう伝えて通す。Codex でも同じ形の入出力で動くはずだが、実機では確かめていない。Cursor では動かない。

### 設定ファイル

ファイルの検査には、`TEXTLINT_CONFIG`、プロジェクトの `.textlintrc.json` か `.textlintrc`、同梱の `config/textlintrc.json` の順に探した設定を使う。答えの検査には、誤検知の少ない `config/chat.json` を使う。

検査は @textlint/kernel で行い、同梱のプリセットとフィルタだけを読み込む。プロジェクトの設定は、同梱ルールの有効・無効とオプションとしてだけ使うので、設定からプロジェクトのコードが実行されることはない。同梱にないルールの名前は無視して表示する。

### 依存

- Python 3.9 以上（フックとスキル、yomiyasu）
- bun 1.3 以上（textlint。kernel ランナーは TypeScript で、bun でそのまま動く）
- textlint の依存は、初回に `~/.cache/ja-writing-textlint/<ロックファイルのハッシュ>/` へ入れる。コマンドは `bun install --frozen-lockfile --production --ignore-scripts` で、バージョンは `skills/textlint/bun.lock` で固定している

## productivity

作業を進めるためのスキルをまとめたプラグイン。

- `handoff`: 今の会話を、次のエージェントが引き継ぐための文書にまとめる（[mattpocock/skills](https://github.com/mattpocock/skills/tree/main/skills/productivity/handoff)の写し）。Claude Code では `/productivity:handoff [次のセッションでやること]` で呼ぶ。pstack の Pause safely は実行中の作業をコミットして止め、Session pickup はその記録から再開する。`handoff` は、コミットせずに文書だけを作りたいときに使う
- `coderabbit-review-gate`: PR に push したあと、READY になるまで CodeRabbit の指摘に対応する。CI とスレッドの一般的な扱いは pstack の Babysit に従い、CodeRabbit 固有の部分を足す。Babysit が報告して止まる conflict は、base ブランチを merge で取り込んで解消する。判定は `scripts/coderabbit_gate.py` が受け持つ。CodeRabbit のレビューが head に届いたか、未解決のスレッドとレビュー本文にだけある指摘が残っていないか、CI が通ったかを見る。判定スクリプトは `gh` と Python 3.9 以上で動く
- `review-learning`: レビューの指摘を `harness/review-learnings.jsonl` に追記して、種類ごとに数える。2 回起きた種類と CodeRabbit が見逃した種類は、ast-grep の規則や CodeRabbit の `path_instructions` に昇格させる。どの仕組みで強制するかは pstack の `correct` に従う。集計は `scripts/review_learning.py` が受け持つ。規則と強制する仕組みの対応表は `harness/review-rules.md` にある

入れ方は ja-writing と同じで、プラグイン名を `productivity` にする。

## 上流から写したスキル

yomiyasu と handoff は依存として取り込まず、見直したコミットを写している。上流の変更は自動では入らない。写す元は `tools/vendored.json` にまとめている。

写したファイルの先頭には、参照元のコミットを書いている。ライセンスの本文も `LICENSE` として一緒に写す。更新するときは、新しいコミットを見直してから写し直す。

```
git clone <tools/vendored.json の repository> /tmp/upstream
git -C /tmp/upstream checkout <見直したコミット>
uv run python tools/vendor_skill.py <tools/vendored.json の destination> /tmp/upstream
```

git に記録されたファイルだけを写し、シンボリックリンクは拒否する。新しい写しが完成してから既存の写しと置き換えるので、途中で失敗しても既存の写しは残る。

写したスキルは、検査とレビューの対象から外す。`tools/vendored.json` に項目を足したり消したりしたら、`python3 tools/vendored_paths.py sync` で `pyproject.toml` と `.coderabbit.yaml` の除外を書き直す。書き直し忘れはテストで落ちる。semgrep と Claude の PR レビューは、実行するたびに `tools/vendored.json` を読む。

## 開発

開発に使うツール（uv、Python、bun、semgrep、git）は `flake.nix` の開発シェルで用意し、バージョンは `flake.lock` で固定する。CI も同じシェルで動く。Python の依存は `uv.lock`、TypeScript の依存は `bun.lock` で固定する。

```
nix develop
uv sync
bun install --frozen-lockfile --ignore-scripts --cwd plugins/ja-writing/skills/textlint
```

CI と同じ検査は次のとおり。

| 対象 | コマンド | 内容 |
| --- | --- | --- |
| Python | `uv run ruff format --check .` と `uv run ruff check .` | ruff の全ルール（preview を含む） |
| Python | `uv run mypy` | strict と追加のエラーコード |
| Python | `uv run basedpyright` | 全ルール（`all`） |
| Python | `uv run pytest` と `uv run --python 3.9 pytest` | 警告をエラーにし、分岐カバレッジ 100% を求める |
| TypeScript | `bun --bun run --cwd plugins/ja-writing/skills/textlint check` | tsc（strict と追加フラグ）、oxfmt、oxlint（nursery を含む全カテゴリ、型を使うルールを含む） |
| 全体 | `semgrep scan ...`（引数は `.github/workflows/ci.yml`） | semgrep の python・security-audit・secrets・github-actions・typescript |
| 全体 | `uv run ast-grep test --skip-snapshot-tests` と `uv run ast-grep scan ...`（引数は `.github/workflows/ci.yml`） | レビューの指摘から昇格させた `harness/ast-grep/review-rules/` の規則 |

ruff と oxlint で外したルールは、それぞれ `pyproject.toml` と `.oxlintrc.json` に理由を書いている。上流から写したスキルは手を加えないので検査しない。

`pr-text` スキルと PreToolUse フックの効果は、`tools/pr_text_eval/run.sh` で測る。ログイン済みの Claude Code をヘッドレスで動かし、「なし」「スキルだけ」「スキルとフック」の 3 条件を同じ課題で比べる。`gh` は記録するだけの偽物に置き換えるので、GitHub には書き込まない。結果は `.verify-evidence/pr-text-eval/` に残る。PR の文面が入るので、コミットしない。

```
tools/pr_text_eval/run.sh --id first --model sonnet --runs 5
```

PR のチェックは、`.github/workflows/automerge-gate.yml` の[pkgdeps/automerge-gate](https://github.com/pkgdeps/automerge-gate)で 1 つのチェック `automerge-gate/all-passed` にまとめる。リポジトリが公開でフォークからの PR を受けるので、public モードで動かす。CodeRabbit のチェックはレビューしなくても skipped や neutral で通るので集約から除き、レビューの確認は productivity の `coderabbit-review-gate` で行う。コメントで動く `claude.yml` もコミットの検査ではないので除いている。
