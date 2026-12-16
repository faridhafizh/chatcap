import test from "node:test";
import assert from "node:assert/strict";

import {
  validateUrl,
  extractVideoId,
  extractJsonAfter,
  parsePageConfig,
  findContinuations,
  findChatContinuation,
  findCommentContinuation,
  parseLiveChatResponse,
  parseCommentsResponse,
} from "../src/core/innertube.js";
import { chatRenderer, commentRenderer } from "./fixtures.js";

test("URL helpers", () => {
  assert.equal(validateUrl("https://www.youtube.com/watch?v=abc"), true);
  assert.equal(validateUrl("https://example.com/"), false);
  assert.equal(extractVideoId("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ");
  assert.equal(
    extractVideoId("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1"),
    "dQw4w9WgXcQ",
  );
});

test("extractJsonAfter handles strings containing braces", () => {
  const html = 'prefix var ytInitialData = {"a":"x}y","b":[1,2]}; suffix';
  assert.deepEqual(extractJsonAfter(html), { a: "x}y", b: [1, 2] });
});

test("parsePageConfig reads api key, client version and liveness", () => {
  const html = `
    "INNERTUBE_API_KEY":"AIzaTest","INNERTUBE_CLIENT_VERSION":"2.2026.01.01",
    "isLive":true,"startTimestamp":"2026-11-19T10:00:00Z",
    var ytInitialData = {"contents":{"twoColumnWatchNextResults":{"conversationBar":{"liveChatRenderer":{"continuations":[{"reloadContinuationData":{"continuation":"abc"}}]}}}}};
  `;
  const cfg = parsePageConfig(html);
  assert.equal(cfg.apiKey, "AIzaTest");
  assert.equal(cfg.clientVersion, "2.2026.01.01");
  assert.equal(cfg.isLive, true);
  assert.equal(cfg.streamStartMs, Date.parse("2026-11-19T10:00:00Z"));
  assert.equal(findChatContinuation(cfg.initialData), "abc");
});

test("findContinuations collects every token", () => {
  const found = findContinuations({
    a: { continuationCommand: { token: "t1" } },
    b: [{ continuation: "t2" }],
  });
  assert.deepEqual(found.map((x) => x.token).sort(), ["t1", "t2"]);
});

test("parseLiveChatResponse extracts messages, token and timeout", () => {
  const data = {
    continuationContents: {
      liveChatContinuation: {
        actions: [
          {
            addChatItemAction: {
              item: { liveChatTextMessageRenderer: chatRenderer },
            },
          },
        ],
        continuations: [{ continuationCommand: { token: "next-token" } }],
      },
    },
    timeoutMs: 2000,
  };
  const result = parseLiveChatResponse(data, null);
  assert.equal(result.messages.length, 1);
  assert.equal(result.nextToken, "next-token");
  assert.equal(result.timeoutMs, 2000);
});

test("parseCommentsResponse returns comments, renderers and next token", () => {
  const data = {
    onResponseReceivedActions: [
      {
        appendContinuationItemsAction: {
          continuationItems: [
            { commentRenderer },
            {
              continuationItemRenderer: {
                continuationEndpoint: {
                  continuationCommand: { token: "next-comments" },
                },
              },
            },
          ],
        },
      },
    ],
  };
  const result = parseCommentsResponse(data);
  assert.equal(result.comments.length, 1);
  assert.equal(result.renderers.length, 1);
  assert.equal(result.nextToken, "next-comments");
});

test("findChatContinuation ignores the comments section", () => {
  const watch = {
    contents: {
      twoColumnWatchNextResults: {
        results: {
          results: {
            contents: [
              {
                itemSectionRenderer: {
                  contents: [
                    {
                      continuationItemRenderer: {
                        continuationEndpoint: {
                          continuationCommand: { token: "comments-token" },
                        },
                      },
                    },
                  ],
                },
              },
            ],
          },
        },
        secondaryResults: {
          secondaryResults: {
            results: [
              {
                itemSectionRenderer: {
                  contents: [
                    {
                      continuationItemRenderer: {
                        continuationEndpoint: {
                          continuationCommand: { token: "sidebar-token" },
                        },
                      },
                    },
                  ],
                },
              },
            ],
          },
        },
      },
      conversationBar: {
        liveChatRenderer: {
          continuations: [
            { reloadContinuationData: { continuation: "chat-token" } },
          ],
        },
      },
    },
  };
  assert.equal(findChatContinuation(watch), "chat-token");
  assert.equal(
    findCommentContinuation({
      contents: {
        twoColumnWatchNextResults: watch.contents.twoColumnWatchNextResults,
      },
    }),
    "comments-token",
  );
  assert.equal(
    findChatContinuation({
      itemSectionRenderer: { continuationCommand: { token: "comments-token" } },
    }),
    "",
  );
});

test("parseLiveChatResponse reads invalidation continuation tokens", () => {
  const data = {
    continuationContents: {
      liveChatContinuation: {
        actions: [
          {
            addChatItemAction: {
              item: { liveChatTextMessageRenderer: chatRenderer },
            },
          },
        ],
        continuations: [
          {
            invalidationContinuationData: {
              continuation: "live-next",
              timeoutMs: 3000,
            },
          },
        ],
      },
    },
  };
  const result = parseLiveChatResponse(data, null);
  assert.equal(result.messages.length, 1);
  assert.equal(result.nextToken, "live-next");
  assert.equal(result.timeoutMs, 3000);
});
