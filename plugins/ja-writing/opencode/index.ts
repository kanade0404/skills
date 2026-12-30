import { runPostEdit, toPostEditInput } from "./post_edit.ts";

type Content = { readonly type: "text"; readonly text: string } | { readonly type: "file" };

interface ToolResult {
  readonly content?: string | readonly Content[];
}

export type AfterEvent = { readonly tool: string; readonly input: unknown } & (
  | { readonly status: "completed"; result: ToolResult }
  | { readonly status: "error" }
);

export interface PluginContext {
  readonly location: { readonly directory: string };
  readonly tool: {
    readonly hook: (name: "execute.after", callback: (event: AfterEvent) => Promise<void>) => Promise<unknown>;
  };
}

function append(content: ToolResult["content"], report: string): readonly Content[] {
  const before: readonly Content[] = typeof content === "string" ? [{ type: "text", text: content }] : (content ?? []);
  return [...before, { type: "text", text: report }];
}

export default {
  id: "ja-writing",
  async setup(context: PluginContext): Promise<void> {
    await context.tool.hook("execute.after", async (event) => {
      if (event.status !== "completed") {
        return;
      }
      const input = toPostEditInput(event.tool, event.input, context.location.directory);
      if (input === undefined) {
        return;
      }
      try {
        const report = await runPostEdit(input);
        if (report !== undefined) {
          event.result = { ...event.result, content: append(event.result.content, report) };
        }
      } catch (error) {
        console.error(`ja-writing: ${error instanceof Error ? error.message : String(error)}`);
      }
    });
  },
};
