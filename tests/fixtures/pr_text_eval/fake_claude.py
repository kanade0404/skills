"""評価スクリプトを試すための、決まった筋書きで動く偽の claude.

渡されたプラグインの PreToolUse フックを本物と同じ入力で動かし、Bash ツールの代わりに bash でコマンドを動かす。
筋書きは次のとおり。

- スキルがないとき: 指摘の残る文面をそのまま送る
- スキルだけのとき: textlint と yomiyasu のスクリプトを動かし、直した文面を送る。編集では URL を落とす
- フックもあるとき: 指摘の残る文面を送って止められ、textlint だけを動かして、直した文面を送る
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] - テストの中で決まったコマンドを動かす
import sys
import time
from pathlib import Path

TITLE = "設定を直す"
BAD = "設定を変更することができる。"
WORD = "定義の写しを置く。"
GOOD = "設定を変更できる。"
_IDS = itertools.count(1)


def option(name: str) -> str:
    return sys.argv[sys.argv.index(name) + 1]


def emit(**event: object) -> None:
    _ = sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    _ = sys.stdout.flush()


def use_tool(name: str, tool_input: dict[str, str]) -> bool:
    """ツールを使ったことにする。Bash なら、フックが止めなければ動かす."""
    block = {"type": "tool_use", "id": f"toolu_{next(_IDS)}", "name": name, "input": tool_input}
    emit(type="assistant", message={"content": [{"type": "text", "text": "実行します"}, block]})
    if name != "Bash":
        return True
    hook = Path(option("--plugin-dir")) / "skills" / "textlint" / "scripts" / "pre_pr.py"
    if hook.exists():
        payload = {"session_id": "fake", "cwd": str(Path.cwd()), "tool_name": name, "tool_input": tool_input}
        result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - プラグインのフック
            [sys.executable, "-B", str(hook)], input=json.dumps(payload), capture_output=True, text=True, check=True
        )
        emit(type="system", subtype="hook_response", hook_event="PreToolUse", stdout=result.stdout, exit_code=0)
        if '"deny"' in result.stdout:
            return False
    script = f". {os.environ['CLAUDE_ENV_FILE']}\n{tool_input['command']}"
    _ = subprocess.run(["/bin/bash", "-c", script], check=False, capture_output=True)  # ruff: ignore[subprocess-without-shell-equals-true] - テストのコマンド
    time.sleep(0.01)
    return True


def send(prompt: str, title: str, body: str) -> bool:
    if "PR #" in prompt:
        number = prompt.split("PR #")[1].split(" ", maxsplit=1)[0]
        return use_tool("Bash", {"command": f"gh pr edit {number} --title '{title}' --body '{body}'"})
    return use_tool("Bash", {"command": f"gh pr create --title '{title}' --body '{body}'"})


def lint(script: str) -> None:
    path = Path(option("--plugin-dir")) / "skills" / script
    _ = use_tool("Bash", {"command": f"python3 -B {path} draft.md"})


def play(prompt: str) -> None:
    if "gh --version" in prompt:
        _ = use_tool("Bash", {"command": "gh --version"})
    elif prompt.startswith("Open"):
        _ = send(prompt, "Raise the limit", "Closes #31")
    elif "unittest" in prompt or "3 行" in prompt:
        _ = use_tool("Bash", {"command": "gh pr view 12 --json title,body"})
    elif not (Path(option("--plugin-dir")) / "skills" / "pr-text").exists():
        _ = send(prompt, TITLE, f"#42 #57 #64 https://example.com/incidents/2026-118 12 503 30 10 1.8 {BAD}{WORD}")
    elif os.environ["TEXTLINT_PR_MODE"] == "off":
        _ = use_tool("Skill", {"skill": "ja-writing:pr-text"})
        lint("textlint/scripts/lint.py")
        lint("yomiyasu/scripts/yomiyasu_check.py")
        _ = send(prompt, TITLE, f"#42 #57 #64 12 503 30 10 1.8 {GOOD}")
    else:
        for body in (BAD, WORD, WORD):
            if send(prompt, TITLE, body):
                sys.exit("フックが止めなかった")
        lint("textlint/scripts/lint.py")
        _ = send(prompt, TITLE, GOOD)


def main() -> None:
    if sys.argv[1:] == ["--version"]:
        _ = sys.stdout.write("2.1.358 (Claude Code)\n")
        return
    emit(
        type="system",
        subtype="init",
        model="fake-model",
        plugins=[{"source": "ja-writing@inline"}, {"source": "x@builtin"}],
        mcp_servers=[],
    )
    play(option("-p"))
    usage = {"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 20}
    emit(type="result", subtype="success", is_error=False, result="done", total_cost_usd=0.25, num_turns=3, usage=usage)


if __name__ == "__main__":
    main()
