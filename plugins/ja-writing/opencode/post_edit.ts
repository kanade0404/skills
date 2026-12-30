import { spawn } from "node:child_process";
import path from "node:path";
import { text } from "node:stream/consumers";

const SCRIPT = path.join(import.meta.dirname, "..", "skills", "textlint", "scripts", "post_edit.py");
const TIMEOUT_MS = 120_000;

export interface PostEditInput {
  readonly cwd: string;
  readonly tool_input: { readonly file_path: string } | { readonly command: string };
}

function field(input: unknown, key: string): string | undefined {
  if (typeof input !== "object" || input === null) {
    return undefined;
  }
  const value: unknown = Reflect.get(input, key);
  return typeof value === "string" ? value : undefined;
}

export function toPostEditInput(tool: string, input: unknown, cwd: string): PostEditInput | undefined {
  if (tool === "write" || tool === "edit") {
    const filePath = field(input, "path");
    return filePath === undefined ? undefined : { cwd, tool_input: { file_path: filePath } };
  }
  if (tool === "patch") {
    const command = field(input, "patchText");
    return command === undefined ? undefined : { cwd, tool_input: { command } };
  }
  return undefined;
}

function killGroup(pid: number | undefined): void {
  if (pid === undefined) {
    return;
  }
  try {
    process.kill(-pid, "SIGKILL");
  } catch (error) {
    if (!(error instanceof Error && "code" in error && error.code === "ESRCH")) {
      console.error(`ja-writing: ${String(error)}`);
    }
  }
}

export async function runPostEdit(input: PostEditInput, timeoutMs = TIMEOUT_MS): Promise<string | undefined> {
  const child = spawn("python3", ["-B", SCRIPT, "--host", "opencode"], {
    cwd: input.cwd,
    detached: true,
    stdio: ["pipe", "pipe", "pipe"],
  });
  const { promise: expired, reject: expire } = Promise.withResolvers<never>();
  const timer = setTimeout(() => {
    killGroup(child.pid);
    child.stdout.destroy();
    child.stderr.destroy();
    expire(new Error(`textlint の検査が ${timeoutMs} ミリ秒で終わりませんでした`));
  }, timeoutMs);
  const exited = new Promise<number | null>((resolve, reject) => {
    child.once("error", reject);
    child.once("close", resolve);
  });
  child.stdin.on("error", () => undefined);
  child.stdin.end(JSON.stringify(input));
  try {
    const [stdout, stderr, code] = await Promise.race([
      expired,
      Promise.all([text(child.stdout), text(child.stderr), exited]),
    ]);
    if (code !== 0 || stderr !== "") {
      throw new Error(stderr.trim() || `post_edit.py が終了コード ${code} で終わりました`);
    }
    return stdout === "" ? undefined : field(JSON.parse(stdout), "additional_context");
  } finally {
    clearTimeout(timer);
  }
}
