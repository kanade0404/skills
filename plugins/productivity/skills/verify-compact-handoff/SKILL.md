---
name: verify-compact-handoff
description: productivity プラグインの compact をまたぐ引き継ぎ（PreCompact と SessionStart のフック）を、本物の compact を起こして確かめる検証スキル。compact_handoff.py やそのフックを変えたとき、「引き継ぎが動くか確かめて」「引き継ぎを評価して」と頼まれたときに使う。
---

# verify-compact-handoff

productivity プラグインの `scripts/handoff_eval.py` を、手動と自動の compact の両方で動かす。引数は `--help` で見る。
このスキルのディレクトリから見ると `../../scripts/handoff_eval.py` にある。Python 3.9 以上と、ログイン済みの Claude Code が要る。

```bash
python3 -B <productivity プラグインのディレクトリ>/scripts/handoff_eval.py --id <名前>-manual
python3 -B <productivity プラグインのディレクトリ>/scripts/handoff_eval.py --id <名前>-auto --trigger auto
```

- 検証されるのは、動かした `handoff_eval.py` と同じプラグインにあるフック。変更中のフックを確かめるときは、インストール済みのプラグインではなく、変更したチェックアウトの `plugins/productivity` を使う。
- 本物の Claude Code を何度も動かすので、費用がかかる。回数は `--runs` で減らせる。
- 出力先は、今のディレクトリの `.verify-evidence/compact-handoff/<id>/`。変えるときは `--out` を使う。
- 出力先の `summary.md` に、合否、条件ごとの再現率、落とした項目が出る。合格の基準は、同じ `scripts/` にある `handoff_grades.py` の `run_problems` と `problems` にある。
- 必ず「ハーネスなし」と比べて読む。「ハーネスなし」も満点なら、「ハーネスあり」の満点は効果を示さない。
- 失敗した試行は、同じコマンドをもう一度実行するとやり直す。フックを変えたら、`--id` を変える。
- 会話の記録は `~/.claude/projects/` に残る。
