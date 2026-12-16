import test from "node:test";
import assert from "node:assert/strict";

import {
  analyzeMessages,
  tokenizeWords,
  chooseAutoBucket,
  parseBucket,
} from "../src/core/analytics.js";
import { msg } from "./fixtures.js";

test("bucket parsing and auto granularity", () => {
  assert.equal(parseBucket("5m"), 300);
  assert.equal(parseBucket("90"), 90);
  assert.throws(() => parseBucket("5x"));
  assert.equal(chooseAutoBucket(3600), 60);
  assert.equal(chooseAutoBucket(4 * 3600), 300);
  assert.equal(chooseAutoBucket(10 * 3600), 3600);
});

test("tokenize drops stopwords and keeps emojis", () => {
  const [words, emojis] = tokenizeWords(
    "Hello, WORLD!!! 😂 https://x.com @bob",
  );
  assert.ok(words.includes("hello"));
  assert.ok(!words.includes("world"));
  assert.ok(!words.includes("bob"));
  assert.ok(emojis.length >= 1);
});

test("analyzeMessages computes all metrics", () => {
  const messages = [
    msg("Alice", "awesome clutch", 0, 5),
    msg("Alice", "awesome play", 0, 9),
    msg("Alice", "awesome finish", 0, 2),
    msg("Bob", "hello", 5, 1),
  ];
  const a = analyzeMessages(messages, { hasLikes: true, top: 2 });
  assert.equal(a.summary.total_messages, 4);
  assert.equal(a.summary.unique_users, 2);
  assert.equal(a.mostActiveUsers[0].user, "Alice");
  assert.equal(a.mostLiked[0].like_count, 9);
  assert.ok(a.mostRepeatedWords.some((w) => w.word === "awesome"));
  assert.ok(a.timeline.length >= 2);
  assert.equal(a.peakActivity.busiest_count, 3);
  assert.equal(a.participationRanking.length, 2);
});

test("analyzeMessages handles empty input", () => {
  const a = analyzeMessages([]);
  assert.equal(a.summary.total_messages, 0);
  assert.deepEqual(a.timeline, []);
  assert.equal(a.peakActivity.busiest_count, 0);
});
