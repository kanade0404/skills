---
name: verify-compact-handoff
description: productivity プラグインの compact をまたぐ引き継ぎ（PreCompact と SessionStart のフック）を、本物の compact を起こして確かめる検証スキル。compact_handoff.py やそのフックを変えたとき、「引き継ぎが動くか確かめて」「引き継ぎを評価して」と頼まれたときに使う。
---

# verify-compact-handoff

`tools/compact_handoff_eval/run.sh` を、手動と自動の compact の両方で動かす。引数は `--help` で見る。

```bash
tools/compact_handoff_eval/run.sh --id <名前>-manual
tools/compact_handoff_eval/run.sh --id <名前>-auto --trigger auto
```

- 出力先の `summary.md` に、合否、条件ごとの再現率、落とした項目が出る。合格の基準は `handoff_grades.py` の `run_problems` と `problems` にある。
- 必ず「ハーネスなし」と比べて読む。「ハーネスなし」も満点なら、「ハーネスあり」の満点は効果を示さない。
- 失敗した試行は、同じコマンドをもう一度実行するとやり直す。フックを変えたら、`--id` を変える。
- 会話の記録は `~/.claude/projects/` に残る。
