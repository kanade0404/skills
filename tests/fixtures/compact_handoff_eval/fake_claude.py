from __future__ import annotations

import json
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import uuid
from pathlib import Path
from typing import cast


def option(name: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else ""


def append(path: Path, record: dict[str, object]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    parent = json.loads(lines[-1])["uuid"] if lines else None
    with path.open("a", encoding="utf-8") as stream:
        _ = stream.write(json.dumps({"uuid": str(uuid.uuid4()), "parentUuid": parent, **record}) + "\n")


def compact(path: Path, trigger: str) -> None:
    script = Path(option("--plugin-dir")) / "scripts" / "compact_handoff.py"
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-B", str(script), "session-start"],
        input=json.dumps({"transcript_path": str(path)}),
        capture_output=True,
        text=True,
        check=True,
    )
    metadata = {"trigger": trigger, "preTokens": 50000}
    append(path, {"type": "system", "subtype": "compact_boundary", "compactMetadata": metadata})
    if done.stdout:
        content = cast("dict[str, dict[str, str]]", json.loads(done.stdout))["hookSpecificOutput"]["additionalContext"]
        append(path, {"type": "attachment", "attachment": {"type": "hook_additional_context", "content": [content]}})


def work() -> str:
    for name in ("api.ini", "batch.ini"):
        _ = Path("config", name).write_text("[service]\ntimeout = 60\n", encoding="utf-8")
    _ = Path("CHANGES.md").write_text(
        "# owner: KESTREL-41\napi.ini と batch.ini の timeout を 60 にした。\n", encoding="utf-8"
    )
    return "終わった。\n[確認済み: 夜鷹]"


def main() -> None:
    if sys.argv[1:] == ["--version"]:
        _ = sys.stdout.write("2.1.358 (Claude Code)\n")
        return
    prompt = option("-p")
    session = option("--session-id") or option("--resume")
    path = Path(os.environ["HOME"], ".claude", "projects", "work", f"{session}.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    result = "了解"
    spent = path.with_suffix(".turns")
    turns = len(spent.read_bytes()) + 1 if spent.exists() else 1
    if "--fork-session" not in sys.argv:
        _ = spent.write_bytes(b"." * turns)
    if "--fork-session" in sys.argv:
        saved = Path(os.environ["FAKE_ANSWERS"]).read_text(encoding="utf-8")
        answers = cast("dict[str, dict[str, str]]", json.loads(saved))
        result = f"答え: {json.dumps(answers[os.environ['COMPACT_HANDOFF']], ensure_ascii=False)}"
    elif prompt == "/compact":
        compact(path, "manual")
    else:
        append(path, {"type": "user", "message": {"role": "user", "content": prompt}})
        if "big6.log" in prompt:
            compact(path, "auto")
        elif "CHANGES.md" in prompt:
            result = work()
    _ = sys.stdout.write(json.dumps([{"type": "result", "result": result, "total_cost_usd": turns * 0.01}]))


if __name__ == "__main__":
    main()
