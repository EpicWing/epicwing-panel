import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import ts from "typescript";

// nodeInstall.ts has no runtime imports, so it can be transpiled and loaded directly.
const source = readFileSync(new URL("../src/lib/nodeInstall.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { installCommand, windowsInstallCommand } = await import(
  "data:text/javascript;base64," + Buffer.from(js).toString("base64")
);

const PANEL = "https://panel.example.com";

test("linux command passes the token as environment variable", () => {
  const command = installCommand("abc", PANEL);
  assert.match(command, /^EPICWING_ENROLL_TOKEN='abc' bash <\(curl -fsSL https:\/\/raw\.githubusercontent\.com\/.+\/install\.sh\) node --panel https:\/\/panel\.example\.com$/);
});

test("windows command sets everything before irm | iex", () => {
  const command = windowsInstallCommand("abc", { start: 25000, end: 25999 }, PANEL);
  assert.equal(
    command,
    "$env:EPICWING_PANEL='https://panel.example.com'; $env:EPICWING_ENROLL_TOKEN='abc'; " +
      "$env:EPICWING_PORTS='25000-25999'; " +
      "irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1 | iex",
  );
});

test("windows command doubles single quotes and skips missing ports", () => {
  const command = windowsInstallCommand("a'b", null, PANEL);
  assert.ok(command.includes("$env:EPICWING_ENROLL_TOKEN='a''b';"));
  assert.ok(!command.includes("EPICWING_PORTS"));
});
