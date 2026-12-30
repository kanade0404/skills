# skills

エージェント向けのプラグインとスキルを置くリポジトリ。Claude Code、Codex、Antigravity、Cursor、opencode にはプラグインとして、その他のエージェントにはスキルとして入れる。

## 入れ方

`productivity` のスキルは[pstack](#pstack)のファイルを読むので、pstack も入れる。`productivity` と一緒に pstack が自動で入るのは Claude Code だけで、ほかのツールでは別に入れる。

### Claude Code

```
/plugin marketplace add kanade0404/skills
/plugin install ja-writing@kanade0404-skills
/plugin install productivity@kanade0404-skills
```

pstack だけを入れるときは `/plugin install pstack@kanade0404-skills` とする。

### Codex

```
codex plugin marketplace add kanade0404/skills
codex plugin add ja-writing@kanade0404-skills
codex plugin add productivity@kanade0404-skills
codex plugin add pstack@kanade0404-skills
```

- Codex 向けのマニフェストは `.agents/plugins/marketplace.json` と各プラグインの `.codex-plugin/plugin.json` に置いている。`ja-writing` のフックは `hooks/codex/hooks.json` を参照する
- `ja-writing` のフックは、`/hooks` で確認して信頼するまで動かない
- pstack の 2 つのサブエージェントは使えない
- pstack のスキルの多くは、利用者が呼んだときだけ動くように `disable-model-invocation` を指定している。Codex はこの指定を解釈しないので、指示がなくても呼ばれることがある

### Antigravity

```
agy plugin install https://github.com/kanade0404/skills/tree/master/plugins/ja-writing
agy plugin install https://github.com/kanade0404/skills/tree/master/plugins/productivity
git clone https://github.com/cursor/plugins.git cursor-plugins
git -C cursor-plugins checkout <sha>
agy plugin install ./cursor-plugins/harness/pstack/claude-code
```

`<sha>` には、`.claude-plugin/marketplace.json` に書いた pstack の `sha` を入れる。`ja-writing` には Antigravity 向けのマニフェスト（`.antigravity-plugin/plugin.json`）とプラグイン直下の `hooks.json` を置いている。ワークスペース全体で使うなら、clone したリポジトリの `plugins` ディレクトリを `.agents/plugins.json` の `entries` に登録してもよい。

### 確かめた範囲

| ツール | 確かめたこと | 確かめていないこと |
| --- | --- | --- |
| Claude Code 2.1.358 | `productivity` を入れると pstack も入り、60 スキルと 2 つのサブエージェントが認識される | claude.ai の画面からの追加 |
| Codex 0.180.0 | 3 つのプラグインが入り、pstack の 60 スキルが認識される | スキルとフックを実行したときの動作 |
| Antigravity | `agy plugin validate` でのマニフェストと `hooks.json` の検証、公式文書での手順確認 | 実機での導入とフックの実行 |
| Cursor | マニフェストと `hooks/cursor/hooks.json` の入出力テスト | 実機での導入とフックの実行 |
| opencode 2.5.1 | `write` と `edit` のあとに `ja-writing` の検査が動き、指摘がモデルに届く | `patch` のあとの検査の実機での実行 |

### Cursor

Cursor には、Customize の From GitHub Repository で `kanade0404/skills` を取り込み、プラグインを選んで入れる。Cursor 向けのマニフェストは `.cursor-plugin/` にあり、`ja-writing` では `hooks/cursor/hooks.json` をフックとして参照する。`productivity` にはフックを含めていない。textlint を使うなら、作業するリポジトリの環境に Python 3.9 以上と bun 1.3 以上を用意する。

プラグインで入れたスキルがクラウドエージェントに届くかは、まだ確かめていない。届かなければ、スキルを同期される `~/.cursor/skills/` にコピーで入れ、Settings → Agents → Context and Tools の Sync Skills for Cloud Agents を有効にする。

```
npx skills add kanade0404/skills -g -a cursor --copy
```

### opencode

このリポジトリを clone し、`opencode.jsonc` にそのパスを書く。`plugins` はフックを、`skills` はスキルを読み込む。

```jsonc
{
  "plugins": ["~/path/to/skills/plugins/ja-writing"],
  "skills": ["~/path/to/skills/plugins/ja-writing/skills"]
}
```

### その他のエージェント

Gemini CLI などには、スキルだけを次のコマンドで入れる。

```
npx skills add kanade0404/skills
```

## pstack を前提にする

`ja-writing` と `productivity` は、pstack が一緒に入っていることを前提にする。pstack にある手順は持たず、pstack に足りない部分だけを置く。

`productivity` は、Claude Code 用の `plugin.json` の `dependencies` に pstack を書いている。Claude Code では、pstack がないと `productivity` も読み込まれない。Codex と Antigravity には依存を解決する仕組みがないので、pstack がなくても `productivity` は入り、pstack を読む手順だけが実行できない。`ja-writing` には依存を書いていない。

ここのスキルから pstack を使うときは、Skill ツールなどで呼び出さず、`SKILL.md` やプレイブックを Read するように書く。`disable-model-invocation` を指定したスキルは、Claude Code の Skill ツールでは呼べないからだ。pstack の場所はツールと入れ方で変わるので、スキルにはパスやバージョンを書かず、ツールごとの探し方を書く。

## ja-writing

日本語の文章を検査、推敲するプラグイン。次の 3 つのスキルとフックを含む。

- `textlint`: textlint で `.md`・`.txt` を検査し、指摘を直す
- `yomiyasu`: AI が書いた日本語を、意味を保ったまま読みやすく直す（[nanaism/yomiyasu](https://github.com/nanaism/yomiyasu)の写し）
- `pr-text`: PR を作るときと、題名か本文を編集するときに、送る前の文面へ yomiyasu と textlint をかける

textlint には次のルールを同梱している。フィルタは comments と allowlist を有効にしている。

- `textlint-rule-preset-ja-technical-writing`
- `textlint-rule-preset-ja-spacing`
- `@textlint-ja/textlint-rule-preset-ai-writing`

### フック

Claude Code・Codex・Cursor・Antigravity の 4 つでフックが動く。設定ファイルは次の場所に置いている。

- Claude Code: `hooks/hooks.json`
- Codex: `hooks/codex/hooks.json`
- Cursor: `hooks/cursor/hooks.json`
- Antigravity: `hooks.json`

opencode では `opencode/index.ts` が入口になり、表の PostToolUse にあたる検査だけが動く。指摘は、ファイルを書き換えたツールの結果の末尾に足す。`block` と `warn` の差はない。

| フック | 内容 | 切り替え |
| --- | --- | --- |
| SessionStart | 依存を入れ、文章の規約（`config/guidelines.md`）を文脈に渡す | `TEXTLINT_SESSION_CONTEXT`（`session_context`） |
| PostToolUse | エージェントが書き換えた `.md`・`.txt` を検査し、指摘を返す | `TEXTLINT_HOOK_MODE`（`hook_mode`）: `block`・`warn`・`off` |
| PreToolUse | PR の題名と本文を、送る前に検査する。指摘があれば送信を止める | `TEXTLINT_PR_MODE`（`pr_mode`）: `block`・`warn`・`off` |
| Stop | ターンの最後の答えを検査する。既定では利用者にだけ表示する | `TEXTLINT_STOP_MODE`（`stop_mode`）: `notify`・`block`・`off` |

括弧の中は Claude Code のプラグイン設定（`userConfig`）の名前。Codex・Cursor・Antigravity では環境変数を使う。かなを含まない本文は検査しない。規約は数百トークン。Claude Code と Codex ではセッション開始・`/clear`・compact のたびに、Cursor ではセッション開始時に、Antigravity では新しい会話の開始時に 1 回入る。

PreToolUse は、`gh pr create`、`gh pr edit`、`gh api` での `pulls` への POST と PATCH を検査する。MCP ツールは `create_pull_request` と `update_pull_request` を検査する。GraphQL での送信と、`bash -c` やスクリプトの中からの送信は見つけられない。見るのは送る文面だけなので、本文だけを編集するとき、今の題名に残る言葉は指摘しない。止めたあとに同じ文面を同じセッションで再送すると、誤検知とみなして通す。ただし、辞書 `config/pr-words.yml` にある使わない言葉は、再送しても止める。変数や `--fill` を使うなどして送られる中身を読めないときは、一度止めて、読める形での送り直しを求める。同じコマンドをもう一度送れば、検査していないと伝えて通す。textlint を動かせないときも、そう伝えて通す。

エージェントごとの違いをまとめる。

- Cursor のイベント名は `sessionStart`・`preToolUse`・`postToolUse`・`stop` を使う
- `PreToolUse` は 4 つすべてのエージェントで、シェルコマンドと GitHub MCP の PR ツール（`create_pull_request`・`update_pull_request`）の両方を検査する。対象シェルツールは Claude Code と Codex が `Bash`、Cursor が `Shell`、Antigravity が `run_command` になる。送信を止めるとき、Cursor は `permission: "deny"` と `agent_message`、Antigravity は `decision: "deny"` と `reason` を返す。Cursor と Antigravity は `allow` 時に追加文脈を返せないため、`block` モードで送信を止めるときだけ動き、`warn` モードや送信を止めない通知では何も出さない
- `PostToolUse` は、Claude Code と Codex なら `block` モードで修正を求め、`warn` モードなら文脈へ渡す。Cursor の `postToolUse` は `additional_context` を返す。Antigravity の `PostToolUse` は、指摘があるときだけ `overwriteResult` でツール結果を置き換える。Cursor・Antigravity では `block` と `warn` の差はない
- Claude Code と Codex の `Stop` は、既定（`notify`）で利用者だけに表示し、`block` モードなら 1 回まで書き直させる。Cursor と Antigravity には利用者だけの通知がない。そのため `notify` モードでは何も出さず、`block` モードのときだけ 1 回まで再応答を促す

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
- `coderabbit-review-gate`: PR に push したあと、READY になるまで CodeRabbit の指摘に対応する。CI とスレッドの一般的な扱いは pstack の Babysit に従い、CodeRabbit 固有の部分を足す。CodeRabbit のスレッドはエージェントが解決せず、残ったものは利用者に報告する。Babysit が報告して止まる conflict は、base ブランチを merge で取り込んで解消する。判定は `scripts/coderabbit_gate.py` が受け持つ。CodeRabbit のレビューが head に届いたか、未解決のスレッドとレビュー本文にだけある指摘が残っていないか、CI が通ったかを見る。判定スクリプトは `gh` と Python 3.9 以上で動く
- `review-learning`: レビューの指摘を `harness/review-learnings.jsonl` に追記して、種類ごとに数える。2 回起きた種類と CodeRabbit が見逃した種類は、ast-grep の規則や CodeRabbit の `path_instructions` に昇格させる。どの仕組みで強制するかは pstack の `correct` に従う。集計は `scripts/review_learning.py` が受け持つ。規則と強制する仕組みの対応表は `harness/review-rules.md` にある
- `verify-compact-handoff`: 下の compact をまたぐ引き継ぎが効くかを、Claude Code で本物の compact を起こして確かめる。評価は `scripts/handoff_eval.py` が受け持つ

Claude Code では、compact のたびに、ユーザーの発言の原文を元の会話の記録から文脈に入れ直し、決定の理由や正確な値を要約に残すよう指示する。切り替えは `COMPACT_HANDOFF`（プラグイン設定の `compact_handoff`）で、`0`・`false`・`no`・`off` のどれかにすると何もしない。

## pstack

設計、実装、検証を厳密に進めるための、Lauren Tan のスキルとサブエージェント。普段は `/pstack:poteto-mode <作業>` から始める。どのスキルを使うか迷ったら `/pstack:poteto-help` で聞く。

このリポジトリに pstack のファイルは置いていない。`.claude-plugin/marketplace.json` と `.agents/plugins/marketplace.json` に[cursor/plugins](https://github.com/cursor/plugins/tree/main/harness/pstack/claude-code)（MIT）への参照だけを書く。Claude Code と Codex は入れるときに上流から取得する。取得するコミットは `sha` で固定しているので、上流の変更は自動では入らない。Antigravity はこの marketplace を読まないので、同じコミットを手で取得する。バージョンを上げるときは、新しいコミットの内容を見直してから `sha` を書き換える。

参照先は、上流が Claude Code 用に生成したツリー。上流に Codex 用と Antigravity 用はないので、どちらにもこれを入れる。Cursor の一覧には載せていないので、Cursor では上流の pstack を使う。

Claude Code で、cursor/plugins の marketplace などから pstack をすでに入れているなら、そちらを無効にして `pstack@kanade0404-skills` を残す。`productivity` はこの ID の pstack に依存するので、これを無効にすると `productivity` も読み込まれない。両方を有効にすると、`productivity` のスキルがどちらの版を読むか決まらない。

### クラウドで使う

クラウドのセッションは、リポジトリの `.claude/settings.json` に書いた marketplace（`extraKnownMarketplaces`）を[追加しない](https://code.claude.com/docs/en/cloud-environments.md)。claude.ai のプラグイン設定で有効にしたものが、アカウントの同期で入る。

- `productivity` を使うなら、claude.ai のプラグイン設定で pstack も有効にする。`productivity` だけを有効にすると、依存が満たされず読み込まれない
- 両方を有効にすれば依存は満たされる。pstack の入手先がこの marketplace でなくてもよい
- この marketplace の pstack を claude.ai の画面から追加できるかは、確かめていない
- 同じプラグインを同期と marketplace の両方で入れると、marketplace から入れたほうだけが読み込まれる

### モデルの割り当て

ロールごとのモデルは `.claude/rules/pstack-models.md` で決める。このリポジトリで作業するときの設定なので、ほかのリポジトリで使うときは、そのリポジトリに同じファイルを置く。全体の設定は `/pstack:setup-pstack` で `~/.claude/rules/pstack-models.md` に書ける。このファイルを自動で読むのは Claude Code だけで、Codex と Antigravity は読まない。

## 上流から写したスキル

yomiyasu と handoff は依存として取り込まず、見直したコミットを写している。上流の変更は自動では入らない。写す元は `tools/vendored.json` にまとめている。

写したファイルの先頭には、参照元のコミットを書いている。ライセンスの本文も `LICENSE` として一緒に写す。更新するときは、新しいコミットを見直してから写し直す。

```
git clone <tools/vendored.json の repository> /tmp/upstream
git -C /tmp/upstream checkout <見直したコミット>
uv run python tools/vendor_skill.py <tools/vendored.json の destination> /tmp/upstream
```

git に記録されたファイルだけを写し、シンボリックリンクは拒否する。新しい写しが完成してから既存の写しと置き換えるので、途中で失敗しても既存の写しは残る。

写したスキルは、検査とレビューの対象から外す。`tools/vendored.json` の項目を変えたら、`python3 tools/vendored_paths.py sync` で `pyproject.toml` と `.coderabbit.config.ts` の除外を書き直す。書き直し忘れはテストで落ちる。semgrep と Claude の PR レビューは、実行するたびに `tools/vendored.json` を読む。

## 開発

開発に使うツール（uv、Python、bun、semgrep、git）は `flake.nix` の開発シェルで用意し、バージョンは `flake.lock` で固定する。CI も同じシェルで動く。Python の依存は `uv.lock`、TypeScript の依存は `bun.lock` で固定する。

```
nix develop
uv sync
bun install --frozen-lockfile --ignore-scripts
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
| CodeRabbit の設定 | `bun --bun run check` | `.coderabbit.config.ts` の tsc と、`profile` が `assertive` であること、これより優先される `.coderabbit.yaml`・`.coderabbit.yml` がルートに無いこと |
| 全体 | `semgrep scan ...`（引数は `.github/workflows/ci.yml`） | semgrep の python・security-audit・secrets・github-actions・typescript |
| 全体 | `uv run ast-grep test --skip-snapshot-tests` と `uv run ast-grep scan ...`（引数は `.github/workflows/ci.yml`） | レビューの指摘から昇格させた `harness/ast-grep/review-rules/` の規則 |

ruff と oxlint で外したルールは、それぞれ `pyproject.toml` と `.oxlintrc.json` に理由を書いている。上流から写したスキルは手を加えないので検査しない。

`pr-text` スキルと PreToolUse フックの効果は、`tools/pr_text_eval/run.sh` で測る。ログイン済みの Claude Code をヘッドレスで動かし、「なし」「スキルだけ」「スキルとフック」の 3 条件を同じ課題で比べる。`gh` は記録するだけの偽物に置き換えるので、GitHub には書き込まない。結果は `.verify-evidence/pr-text-eval/` に残る。PR の文面が入るので、コミットしない。

```
tools/pr_text_eval/run.sh --id first --model sonnet --runs 5
```

compact をまたぐ引き継ぎの効果は、`verify-compact-handoff` スキルが使う `plugins/productivity/scripts/handoff_eval.py` で測る。ログイン済みの Claude Code をヘッドレスで動かし、本物の compact を何度も起こしてから、ハーネスの有無で、会話の内容の再現率と指示を守った作業を比べる。結果は、動かしたディレクトリの `.verify-evidence/compact-handoff/` に残る。

```
python3 -B plugins/productivity/scripts/handoff_eval.py --id first
```

PR のチェックは、`.github/workflows/automerge-gate.yml` の[pkgdeps/automerge-gate](https://github.com/pkgdeps/automerge-gate)で 1 つのチェック `automerge-gate/all-passed` にまとめる。リポジトリが公開でフォークからの PR を受けるので、public モードで動かす。CodeRabbit のチェックはレビューしなくても skipped や neutral で通るので集約から除き、レビューの確認は productivity の `coderabbit-review-gate` で行う。コメントで動く `claude.yml` もコミットの検査ではないので除いている。
