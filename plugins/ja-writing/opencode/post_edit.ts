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

export async function runPostEdit(input: PostEditInput, timeoutMs = TIMEOUT_MS): Promise<string | undefined> {
  const child = spawn("python3", ["-B", SCRIPT, "--host", "opencode"], {
    cwd: input.cwd,
    detached: true,
    stdio: ["pipe", "pipe", "pipe"],
  });
  let expired = false;
  const timer = setTimeout(() => {
    expired = true;
    if (child.pid !== undefined) {
      process.kill(-child.pid, "SIGKILL");
    }
  }, timeoutMs);
  const exited = new Promise<number | null>((resolve, reject) => {
    child.once("error", reject);
    child.once("close", resolve);
  });
  child.stdin.on("error", () => undefined);
  child.stdin.end(JSON.stringify(input));
  try {
    const [stdout, stderr, code] = await Promise.all([text(child.stdout), text(child.stderr), exited]);
    if (expired) {
      throw new Error(`textlint の検査が ${timeoutMs} ミリ秒で終わりませんでした`);
    }
    if (code !== 0 || stderr !== "") {
      throw new Error(stderr.trim() || `post_edit.py が終了コード ${code} で終わりました`);
    }
    return stdout === "" ? undefined : field(JSON.parse(stdout), "additional_context");
  } finally {
    clearTimeout(timer);
  }
}
