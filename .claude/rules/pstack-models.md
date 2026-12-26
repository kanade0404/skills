# pstack のロールごとのモデル設定。1 行 1 ロール。行を消すとスキルの既定値に戻る。
# 値が `inherit-parent` / `auto` のロールは親チャットのモデルで動く (Task の model を省略)。パネルのリストでは別名の要素も並列数に数える。
# defaults: 3
# budget: large (xhigh)
feature, refactoring: inherit-parent
bug-fix: inherit-parent
perf-issue: inherit-parent
hillclimb: inherit-parent
judgment and prose: opus xhigh
arena runners: opus high, inherit-parent
arena cross-judge pool: opus high, inherit-parent
swarm workers: inherit-parent
interrogate reviewers: opus high, inherit-parent
