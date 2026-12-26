# productivity の依存に pstack を書く

- 状態: 提案（この ADR を含む PR の merge をもって承認とする）
- 日付: 2026-12-26

この ADR は、[2026-12-26-delegate-with-pstack.md](2026-12-26-delegate-with-pstack.md)の「検討した代替案」のうち、`plugin.json` の `dependencies` に pstack を書かないとした判断だけを改める。サブエージェントの使い方を pstack に合わせる決定は変えない。

## 背景

`productivity` のスキルは pstack のファイルを読むので、pstack がないと手順の一部を実行できない。依存を書かなかったのは、pstack をアカウントの同期だけで入れた環境で `productivity` が読み込まれなくなるためだった。

その後、`productivity` と pstack の両方がアカウントの同期で読み込まれていれば、依存は満たされることを確かめた（Claude Code 2.1.358）。

## 決定

- この marketplace に pstack を載せる。ファイルは置かず、cursor/plugins への参照を `git-subdir` で書き、コミットを `sha` で固定する
- `productivity` の Claude Code 用の `plugin.json` で、`dependencies` に pstack を書く。Cursor 用のマニフェストには書かない

## 影響

- Claude Code でこの marketplace から `productivity` を入れると、pstack も入る
- pstack がない環境では、`productivity` も読み込まれない。クラウドで使うには、claude.ai のプラグイン設定で pstack も有効にする
- pstack のバージョンを上げるには、上流のコミットを見直して `sha` を書き換える

## 検討した代替案

- pstack のファイルをこのリポジトリに置く: 200 近いファイルが増え、取り込む道具と検査の除外も要る。`sha` で固定すれば上流の変更は自動では入らないので採らない
- 依存を書かず、README で pstack も入れるように案内する: 入れ忘れても `productivity` は読み込まれ、スキルを使う段階まで気づけないので採らない

## 戻し方

`plugin.json` の `dependencies` と、marketplace の pstack の項目を消す。
