import { afterEach, beforeEach, expect, spyOn, test } from "bun:test";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import plugin, { type AfterEvent } from "../plugins/ja-writing/opencode/index.ts";
import { runPostEdit } from "../plugins/ja-writing/opencode/post_edit.ts";
import manifest from "../plugins/ja-writing/package.json" with { type: "json" };

const SKILL_DIR = path.join(import.meta.dir, "..", "plugins", "ja-writing", "skills", "textlint");
const BAD = "- **高速**: 圧倒的な速度を実現します🚀\n";
const saved = { ...process.env };
let directory = "";

beforeEach(() => {
  directory = mkdtempSync(path.join(tmpdir(), "opencode-plugin-"));
  process.env["TEXTLINT_SKILL_DEPS_DIR"] = SKILL_DIR;
  delete process.env["TEXTLINT_HOOK_MODE"];
  delete process.env["TEXTLINT_CONFIG"];
});

afterEach(() => {
  process.env = { ...saved };
  rmSync(directory, { recursive: true });
});

function fakePython(body: string): void {
  const file = path.join(directory, "python3");
  writeFileSync(file, `#!/bin/sh\n${body}\n`);
  chmodSync(file, 0o755);
  process.env["PATH"] = `${directory}:${saved["PATH"]}`;
}

async function after(event: AfterEvent): Promise<AfterEvent> {
  const callbacks: ((event: AfterEvent) => Promise<void>)[] = [];
  await plugin.setup({
    location: { directory },
    tool: {
      hook: async (_name, callback) => {
        callbacks.push(callback);
      },
    },
  });
  for (const callback of callbacks) {
    await callback(event);
  }
  return event;
}

function completed(tool: string, input: unknown): AfterEvent {
  return { tool, input, status: "completed", result: { content: [{ type: "text", text: "ok" }] } };
}

test("package.json の入口はプラグイン本体を指す", async () => {
  const entry = path.join(SKILL_DIR, "..", "..", manifest.exports["."]);
  expect((await import(entry)).default).toBe(plugin);
});

test.each([
  ["write", { path: "a.md", content: BAD }],
  ["edit", { path: "a.md", oldString: "x", newString: "y" }],
  ["patch", { patchText: "*** Begin Patch\n*** Update File: a.md\n*** End Patch" }],
])("%s のあとに、元の結果を残して指摘を足す", async (tool, input) => {
  writeFileSync(path.join(directory, "a.md"), BAD);
  const event = await after(completed(tool, input));
  expect(event).toMatchObject({
    result: {
      content: [
        { type: "text", text: "ok" },
        { type: "text", text: expect.stringContaining("a.md:1:1") },
      ],
    },
  });
});

test("文字列の結果にも指摘を足す", async () => {
  writeFileSync(path.join(directory, "a.md"), BAD);
  const event = await after({ tool: "write", input: { path: "a.md" }, status: "completed", result: { content: "ok" } });
  expect(event).toMatchObject({ result: { content: [{ type: "text", text: "ok" }, { type: "text" }] } });
});

test("指摘がなければ結果を変えない", async () => {
  writeFileSync(path.join(directory, "a.md"), "この文書は問題のない文章です。\n");
  expect(await after(completed("write", { path: "a.md" }))).toEqual(completed("write", { path: "a.md" }));
});

test.each([
  completed("read", { path: "a.md" }),
  completed("write", {}),
  completed("patch", null),
  { tool: "write", input: { path: "a.md" }, status: "error" } satisfies AfterEvent,
])("対象でない呼び出しでは検査を起動しない: %j", async (event) => {
  fakePython(`touch "${directory}/started"`);
  await after(event);
  expect(await Bun.file(path.join(directory, "started")).exists()).toBe(false);
});

test("検査に失敗しても、書き込みの結果はそのまま返す", async () => {
  fakePython("echo broken >&2; exit 1");
  const log = spyOn(console, "error").mockImplementation(() => undefined);
  try {
    expect(await after(completed("write", { path: "a.md" }))).toEqual(completed("write", { path: "a.md" }));
    expect(log).toHaveBeenCalledWith("ja-writing: broken");
  } finally {
    log.mockRestore();
  }
});

test("時間を過ぎたら、孫プロセスも止める", async () => {
  fakePython(`sleep 30 &\necho $! > "${directory}/pid"\nwait`);
  const input = { cwd: directory, tool_input: { file_path: "a.md" } };
  await expect(runPostEdit(input, 1000)).rejects.toThrow("終わりませんでした");
  const pid = (await Bun.file(path.join(directory, "pid")).text()).trim();
  const running = () => !["", "Z"].includes(Bun.spawnSync(["ps", "-o", "stat=", "-p", pid]).stdout.toString().slice(0, 1).trim());
  for (let attempt = 0; attempt < 20 && running(); attempt += 1) {
    await Bun.sleep(50);
  }
  expect(running()).toBe(false);
});

test("出力を握ったプロセスが別のグループに残っても、時間切れで返す", async () => {
  const code = "import os, time; os.fork() and os._exit(0); os.setsid(); time.sleep(4)";
  fakePython(`exec "${Bun.which("python3")}" -c '${code}'`);
  const input = { cwd: directory, tool_input: { file_path: "a.md" } };
  const started = performance.now();
  await expect(runPostEdit(input, 1000)).rejects.toThrow("終わりませんでした");
  expect(performance.now() - started).toBeLessThan(3000);
});
