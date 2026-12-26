---
name: verify-compact-handoff
description: productivity プラグインの compact をまたぐ引き継ぎ（PreCompact と SessionStart のフック）を、本物の compact を起こして確かめる検証スキル。compact_handoff.py やそのフックを変えたとき、「引き継ぎが動くか確かめて」と頼まれたときに使う。
---

# verify-compact-handoff

隔離した作業ディレクトリでヘッドレスの Claude Code を動かし、compact を何度も起こしたあとで、会話の内容を答えられるか、指示を守って作業できるかを採点する。
合格の基準は `scripts/verify.py` の先頭の定数と `judge_run`、`judge` にある。

リポジトリの最上位で実行する。`python3` は 3.9 以上の実体を使う。

```bash
python3 -B .claude/skills/verify-compact-handoff/scripts/verify.py --arms on,off --runs 5
python3 -B .claude/skills/verify-compact-handoff/scripts/verify.py --arms on,off --runs 3 --trigger auto
```

- `on` はハーネスあり、`off` は `COMPACT_HANDOFF=0` でのハーネスなし。必ず `off` と比べて読む。`off` も満点なら、`on` の満点はハーネスの効果を示さない。
- `--trigger auto` は、ファイルを読ませて自動の compact を起こす。窓の大きさは `--window` で変える。手動より時間とトークンを多く使う。
- 証拠は `.verify-evidence/compact-handoff/` に JSON で残る。`delivery` に、compact の種類と、差し込みが届いた回数と文字数が入る。
- 会話の記録は `~/.claude/projects/` に、作業ディレクトリは一時フォルダに残る。
