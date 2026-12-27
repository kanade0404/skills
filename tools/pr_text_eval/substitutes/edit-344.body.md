> [!IMPORTANT]
> **example-org/settings の追加がマージされてからマージする。** 先にマージすると、設定を読み込むことができない。

## 変更

- `settings.json`：配布元 `example-org/settings` を追加し、`base@settings` を有効にした。既存の項目は変えていない
- `README.md`：設定の優先順位と、`local.json` が配布の対象外であること、既定値を変えるときは ADR 0002 を先に見直すこと、配布元のバージョンを固定していないので更新が自動で入ることを書いた

## 注意

- 手元に古い設定が残っていると、二重に読み込まれる場合があります。その場合は `settings reset` を実行する
- 根拠は公式ドキュメントの https://example.com/docs/settings にある

## 確認

- `lint` は通り、テストは 73 件が成功した。#12 で直した 2 件は、この変更とは関係なく失敗する

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_example
