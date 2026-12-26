import { expect, test } from "bun:test";
import { existsSync } from "node:fs";
import path from "node:path";

import config from "../.coderabbit.config.ts";

test("CodeRabbit のレビューは assertive で動く", () => {
  expect(config.reviews?.profile).toBe("assertive");
});

// YAML があると CodeRabbit は .coderabbit.config.ts を読まず、profile が既定の chill に戻る。
test.each([".coderabbit.yaml", ".coderabbit.yml"])("ルートに %s を置かない", (name) => {
  expect(existsSync(path.join(import.meta.dir, "..", name))).toBe(false);
});
