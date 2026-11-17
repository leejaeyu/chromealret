import assert from "node:assert/strict";
import test from "node:test";

import { loginUrlFor, safeNextPath } from "../lib/authRedirect.ts";

test("stock login preserves the exact internal destination", () => {
  assert.equal(loginUrlFor("/stock?hours=24#latest"), "/login?next=%2Fstock%3Fhours%3D24%23latest");
  assert.equal(safeNextPath("/stock?hours=24#latest"), "/stock?hours=24#latest");
});

test("unsafe or looping destinations fall back to dashboard", () => {
  assert.equal(safeNextPath("https://attacker.example/stock"), "/dashboard");
  assert.equal(safeNextPath("//attacker.example/stock"), "/dashboard");
  assert.equal(safeNextPath("/login"), "/dashboard");
  assert.equal(safeNextPath(null), "/dashboard");
});
