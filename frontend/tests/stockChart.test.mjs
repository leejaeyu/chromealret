import assert from "node:assert/strict";
import test from "node:test";

import { measuredSegments } from "../lib/stockChart.ts";

test("unstable samples do not break the line between valid measurements", () => {
  const points = [
    { status: "EXACT", value: 18, time: "first" },
    { status: "UNSTABLE", value: null, time: "unstable" },
    { status: "EXACT", value: 16, time: "next" },
  ];
  assert.deepEqual(measuredSegments(points), [[points[0], points[2]]]);
});

test("a different measured state still starts a separate exact segment", () => {
  const points = [
    { status: "EXACT", value: 18 },
    { status: "LOWER_BOUND", value: null },
    { status: "EXACT", value: 16 },
  ];
  assert.deepEqual(measuredSegments(points), [[points[0]], [points[2]]]);
});
