# skills

エージェント向けのプラグインとスキルを置くリポジトリ。Claude Code・Codex・Cursor・Antigravity にはプラグインとして、その他のエージェントにはスキルとして入れる。

## ja-writing

日本語の文章を検査、推敲するプラグイン。次の 2 つのスキルとフックを含む。

- `textlint`: textlint で `.md`・`.txt` を検査し、指摘を直す
- `yomiyasu`: AI が書いた日本語を、意味を保ったまま読みやすく直す（[nanaism/yomiyasu](https://github.com/nanaism/yomiyasu)の写し）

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

Codex 向けマニフェストは `.agents/plugins/marketplace.json` と `.codex-plugin/plugin.json` に置いている。Codex は信頼していないフックを実行しない。入れたあとに `/hooks` でフックを確認して信頼する。

Cursor には、Customize の From GitHub Repository で `kanade0404/skills` を取り込み、プラグインを選んで入れる。Cursor 向けマニフェスト（`.cursor-plugin/`）は、`hooks/cursor/hooks.json` をフックとして参照する。作業環境には Python 3.9 以上と bun 1.3 以上を用意する。

プラグインで入れたスキルがクラウドエージェントに届くかは、まだ確かめていない。届かなければ、スキルを同期される `~/.cursor/skills/` にコピーで入れ、Settings → Agents → Context and Tools の Sync Skills for Cloud Agents を有効にする。

```
npx skills add kanade0404/skills -g -a cursor --copy
```

Antigravity には、clone したリポジトリからプラグインのディレクトリを指定して入れる。Antigravity 向けマニフェスト（`.antigravity-plugin/plugin.json`）と、プラグイン直下の `hooks.json` を使う。ワークスペース全体で使うなら、`.agents/plugins.json` の `entries` に `plugins` ディレクトリを登録してもよい。

```
agy plugin install ./plugins/ja-writing
```

Gemini CLI などのその他のエージェントには、スキルだけを次のコマンドで入れる。

```
npx skills add kanade0404/skills
```

### フック

Claude Code・Codex・Cursor・Antigravity の 4 つでフックが動く。設定ファイルは次の場所に置いている。

- Claude Code: `hooks/hooks.json`
- Codex: `hooks/codex/hooks.json`
- Cursor: `hooks/cursor/hooks.json`
- Antigravity: `hooks.json`

| フック | 内容 | 切り替え |
| --- | --- | --- |
| SessionStart | 依存を入れ、文章の規約（`config/guidelines.md`）を文脈に渡す | `TEXTLINT_SESSION_CONTEXT`（`session_context`） |
| PostToolUse | エージェントが書き換えた `.md`・`.txt` を検査し、指摘を返す | `TEXTLINT_HOOK_MODE`（`hook_mode`）: `block`・`warn`・`off` |
| Stop | ターンの最後の答えを検査する | `TEXTLINT_STOP_MODE`（`stop_mode`）: `notify`・`block`・`off` |

括弧内は Claude Code のプラグイン設定（`userConfig`）を表す。Codex・Cursor・Antigravity では環境変数を使う。かなを含まない本文は検査しない。規約は数百トークンで、セッションの開始、`/clear`、compact のたびに 1 回だけ入る。

エージェントごとの違いをまとめる。

- Cursor のイベント名は `sessionStart`・`postToolUse`・`stop` を使う
- `PostToolUse` は、Claude Code と Codex なら `block` モードで修正を求め、`warn` モードなら文脈へ渡す。Cursor の `postToolUse` は `additional_context` を返す。Antigravity の `PostToolUse` は、指摘があるときだけ `overwriteResult` でツール結果を置き換える。どちらも `block` と `warn` の差はない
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

- `handoff`: 今の会話を、次のエージェントが引き継ぐための文書にまとめる（[mattpocock/skills](https://github.com/mattpocock/skills/tree/main/skills/productivity/handoff)の写し）。Claude Code では `/productivity:handoff [次のセッションでやること]` で呼ぶ
- `subagent-judgment`: サブエージェントに任せるかを判断する条件と、任せるときの指示の書き方を定める。Anthropic の記事「[Building agents: When to fold subagents into your main agent loop](https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop)」の要点に、このリポジトリの例外を加えた
- `coderabbit-review-gate`: PR に push したあと、READY になるまで CodeRabbit の指摘に対応する。判定は `scripts/coderabbit_gate.py` が受け持つ。CodeRabbit のレビューが head に届いたか、未解決のスレッドとレビュー本文にだけある指摘が残っていないか、CI が通ったかを見る。判定スクリプトは `gh` と Python 3.9 以上で動く
- `review-learning`: レビューの指摘を `harness/review-learnings.jsonl` に追記して、種類ごとに数える。2 回起きた種類と CodeRabbit が見逃した種類は、ast-grep の規則や CodeRabbit の `path_instructions` に昇格させる。集計は `scripts/review_learning.py` が受け持つ。規則と強制する仕組みの対応表は `harness/review-rules.md` にある

入れ方は ja-writing と同じで、プラグイン名を `productivity` にする。

Claude Code・Codex・Cursor・Antigravity では、フックが `subagent-judgment` の条件を文脈へ入れる。エージェントごとのフック構成をまとめる。

- Claude Code（`hooks/hooks.json`）: `SessionStart` と `PreToolUse`（`Agent|Task`）
- Codex（`hooks/codex/hooks.json`）: `SessionStart` と `PreToolUse`（`Agent|Task|spawn_agent`）
- Cursor（`hooks/cursor/hooks.json`）: `sessionStart` と `preToolUse`（`Task`、許可しつつ `agent_message` を渡す）
- Antigravity（`hooks.json`）: `SessionStart` のみ（`PreToolUse` に文脈を足す仕組みがないため）

セッション開始時に `SessionStart` が短い注意を入れ、最初のサブエージェント呼び出しをカバーする。`PreToolUse` は 2 回目以降の呼び出しを受け持つ。どちらも呼び出しは止めない。切り替えは `SUBAGENT_JUDGMENT_REMINDER`（Claude Code のプラグイン設定 `subagent_reminder`）で、`0`・`false`・`no`・`off` のどれかにすると入れない。フックは ja-writing と同じく `python3` コマンドで動くので、Python 3.9 以上を `python3` の名前で呼べるようにしておく。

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

PR のチェックは、`.github/workflows/automerge-gate.yml` の[pkgdeps/automerge-gate](https://github.com/pkgdeps/automerge-gate)で 1 つのチェック `automerge-gate/all-passed` にまとめる。リポジトリが公開でフォークからの PR を受けるので、public モードで動かす。CodeRabbit のチェックはレビューしなくても skipped や neutral で通るので集約から除き、レビューの確認は productivity の `coderabbit-review-gate` で行う。コメントで動く `claude.yml` もコミットの検査ではないので除いている。
