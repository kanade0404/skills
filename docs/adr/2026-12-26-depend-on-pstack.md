# productivity の依存に pstack を書く

- 状態: 提案（この ADR を含む PR の merge をもって承認とする）
- 日付: 2026-12-26

この ADR は、[2026-12-26-delegate-with-pstack.md](2026-12-26-delegate-with-pstack.md)の「検討した代替案」のうち、`plugin.json` の `dependencies` に pstack を書かないとした判断だけを改める。サブエージェントの使い方を pstack に合わせる決定は変えない。

## 背景

`productivity` のスキルは pstack のファイルを読むので、pstack がないと手順の一部を実行できない。依存を書かなかったのは、pstack をアカウントの同期だけで入れた環境で `productivity` が読み込まれなくなるためだった。

その後、`productivity` と pstack の両方がアカウントの同期で読み込まれていれば、依存は満たされることを確かめた（Claude Code 2.1.358）。

`productivity` は Codex と Antigravity でも使う。どちらにも `dependencies` に当たる仕組みはなく、上流にも専用の pstack はない。

## 決定

- この marketplace に pstack を載せる。ファイルは置かず、cursor/plugins への参照を `git-subdir` で書き、コミットを `sha` で固定する。Codex 向けの `.agents/plugins/marketplace.json` にも同じ `git-subdir` 参照を載せる
- `productivity` の Claude Code 用の `plugin.json` で、`dependencies` に pstack を書く。Cursor 用と Antigravity 用のマニフェストには書かない
- Codex と Antigravity でも、上流が Claude Code 用に生成した pstack を使う。Codex はこの marketplace から、Antigravity は同じコミットを checkout したディレクトリから、利用者が別に入れる
- `ja-writing` と `productivity` に、Antigravity 用のマニフェストを足す
- `productivity` のスキルには、pstack の場所をツールごとに探す手順と、ツールにない機能を使う手順の扱いを書く

## 影響

- Claude Code でこの marketplace から `productivity` を入れると、pstack も入る
- Claude Code では、pstack がないと `productivity` も読み込まれない。クラウドで使うには、claude.ai のプラグイン設定で pstack も有効にする
- pstack のバージョンを上げるには、上流のコミットを見直して `sha` を書き換える
- Codex と Antigravity では、pstack を入れ忘れても `productivity` が入る。スキルは、pstack が見つからなければ利用者に伝える
- pstack のうち、サブエージェント、質問、モデルの指定など Claude Code の機能に頼る部分は、ほかのツールで同じようには動かない
- 確かめたのは、Codex 0.180.0 では導入とスキルの認識までである。Antigravity は公式の文書で手順を確かめただけで、実行していない

## 検討した代替案

- pstack のファイルをこのリポジトリに置く: 200 近いファイルが増え、取り込む道具と検査の除外も要る。`sha` で固定すれば上流の変更は自動では入らないので採らない
- 依存を書かず、README で pstack も入れるように案内する: 入れ忘れても `productivity` は読み込まれ、スキルを使う段階まで気づけないので採らない
- Codex 向けの marketplace に pstack を載せない: `.agents/plugins/marketplace.json` から入れたときに pstack を参照できなくなる。そのため `.claude-plugin/marketplace.json` と同じ `git-subdir` 参照および `sha` を載せ、整合性をテストで守る

## 戻し方

依存だけをやめるなら、次の 3 つを直す。marketplace の pstack の項目は残るので、pstack を別に入れるコマンドはどのツールでもそのまま使える。

- `productivity` の `plugin.json` から `dependencies` を消す
- `tests/test_manifests.py` の `test_dependencies_are_in_the_same_marketplace` の期待値を空にする
- README で依存、自動での導入、依存がないときの読み込みの失敗に触れた説明を改め、Claude Code でも pstack を別に入れるように案内する

marketplace からも pstack を外すなら、続けて次の 3 つを直す。

- `.claude-plugin/marketplace.json` と `.agents/plugins/marketplace.json` から pstack の項目を消す
- `tests/test_manifests.py` の `NOT_IN_CURSOR` を空にする
- README の pstack の入れ方を、cursor/plugins から直接入れる手順に変え、使うコミットの `sha` も README に書く

Antigravity 用のマニフェストは pstack に依存しないので、どちらの場合も残してよい。
