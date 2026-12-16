import test from "node:test";
import assert from "node:assert/strict";

import { makeFilter, userColor } from "../src/core/filter.js";

test("makeFilter matches keywords and users (case-insensitive)", () => {
  const filter = makeFilter(["GG"], ["@alice"]);
  assert.equal(filter({ comment: "gg wp", user_display_name: "bob" }), true);
  assert.equal(filter({ comment: "hello", user_display_name: "ALICE" }), true);
  assert.equal(filter({ comment: "hello", user_display_name: "bob" }), false);
  assert.equal(makeFilter()({}), true);
});

test("userColor is deterministic", () => {
  assert.equal(userColor("alice"), userColor("alice"));
  assert.match(userColor("alice"), /^#/);
});
