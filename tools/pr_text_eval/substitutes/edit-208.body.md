<!-- generated-by: sample-bot {"login":"octocat"} -->
_Requested by **Octo** · [thread](https://example.com/threads/208)_

設定を一覧できる画面を追加しました。 `config list` で 24 個の項目を表示することができます。関連する issue は #198 です。

## 変更

- **一覧の表示**: `config list` を追加した
- **並び順**: 名前の順に並べることができるようにした
- 上流の [`config-spec`](https://example.com/spec/v0.15) に合わせて、項目の名前を 3 つ変えた。詳しくは https://example.com/spec/diff を参照してください。

## 確認

- 単体テストを 41 件実行し、すべて通った。表示にかかる時間は 120ms から 85ms に短くなった。

🤖 Generated with [Claude Code](https://claude.com/claude-code)
