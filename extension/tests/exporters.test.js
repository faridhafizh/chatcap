import test from "node:test";
import assert from "node:assert/strict";

import { analyzeMessages } from "../src/core/analytics.js";
import { toCsv, toJson, toMarkdown, toHtml } from "../src/core/exporters.js";
import { msg } from "./fixtures.js";

test("exporters produce CSV, Markdown, HTML and JSON", () => {
  const messages = [
    msg("Alice", "great clutch", 0, 5),
    msg("Bob", "hello", 1, 1),
  ];
  const a = analyzeMessages(messages, { hasLikes: true });
  assert.ok(toCsv(messages).startsWith("\uFEFFdatetime"));
  assert.match(toMarkdown(a), /## Most Active Users/);
  assert.match(toHtml(messages, a), /<!doctype html>/);
  assert.equal(toJson(a).summary.total_messages, 2);
});
