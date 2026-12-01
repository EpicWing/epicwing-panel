import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import ts from "typescript";

// domains.ts has no imports, so it can be transpiled and loaded directly.
const source = readFileSync(new URL("../src/lib/domains.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { daysLeft, dnsMessage, statusHint, statusLabel, STATUS_LABELS } = await import(
  "data:text/javascript;base64," + Buffer.from(js).toString("base64")
);

const check = (code, a = [], aaaa = []) => ({ ok: code === "ok", code, a, aaaa });

test("every backend DNS code has its own message", () => {
  const codes = ["ok", "no_a", "wrong_a", "wrong_aaaa", "aaaa_without_ipv6", "lookup_failed"];
  const texts = codes.map((code) => dnsMessage(check(code, ["198.51.100.1"], ["2001:db8::1"]), "1.2.3.4", null));
  assert.equal(new Set(texts).size, codes.length);
  assert.match(dnsMessage(check("unknown"), "1.2.3.4", null), /did not pass/);
});

test("DNS messages name the addresses to use", () => {
  assert.match(dnsMessage(check("no_a"), "1.2.3.4", null), /1\.2\.3\.4/);
  const wrong = dnsMessage(check("wrong_a", ["198.51.100.1"]), "1.2.3.4", null);
  assert.match(wrong, /198\.51\.100\.1/);
  assert.match(wrong, /1\.2\.3\.4/);
  assert.match(dnsMessage(check("wrong_aaaa", [], ["2001:db8::1"]), "1.2.3.4", "2a01:4f8::10"), /2a01:4f8::10/);
  assert.match(dnsMessage(check("aaaa_without_ipv6"), "1.2.3.4", null), /Delete the AAAA record/);
});

test("status texts", () => {
  for (const status of ["pending_dns", "pending_cert", "active", "error", "disabled"]) {
    assert.ok(STATUS_LABELS[status]);
    assert.ok(statusHint(status));
  }
  assert.equal(statusLabel("active"), "Active");
  assert.equal(statusLabel("something"), "something");
});

test("texts use no dashes as punctuation", () => {
  assert.doesNotMatch(source, /[–—]/);
});

test("days left", () => {
  const now = new Date("2026-12-01T12:00:00Z");
  assert.equal(daysLeft("2026-12-15T12:00:00Z", now), 14);
  assert.equal(daysLeft("2026-11-30T12:00:00Z", now), -1);
});
