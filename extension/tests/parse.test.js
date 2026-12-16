import test from "node:test";
import assert from "node:assert/strict";

import {
  parseChatActions,
  parseChatRenderer,
  parseCommentRenderer,
  parseCommentItems,
  findReplyToken,
  tokenFromNode,
  parseCount,
  msToTimestamp,
} from "../src/core/parse.js";
import { USEC, chatRenderer, commentRenderer } from "./fixtures.js";

test("parseChatRenderer builds the CLI message schema", () => {
  const msg = parseChatRenderer(chatRenderer);
  assert.equal(msg.user_display_name, "@alice");
  assert.equal(msg.comment, "hello world");
  assert.equal(msg.message_type, "text");
  assert.deepEqual(msg.badges, ["Member (1 year)"]);
  assert.equal(msg.message_id, "m1");
  assert.equal(msg.video_offset_ms, "0");
});

test("super chat and membership are detected", () => {
  const paid = parseChatRenderer({
    ...chatRenderer,
    purchaseAmountText: { runs: [{ text: "R$10" }] },
  });
  assert.equal(paid.message_type, "super_chat");
  assert.equal(paid.purchase_amount, "R$10");
  const member = parseChatRenderer({
    ...chatRenderer,
    headerSubtext: { runs: [{ text: "1 year" }] },
  });
  assert.equal(member.message_type, "membership");
});

test("parseChatActions flattens replay actions and applies stream stamps", () => {
  const start = Number(USEC) / 1000 - 1000;
  const actions = [
    {
      replayChatItemAction: {
        actions: [
          {
            addChatItemAction: {
              item: { liveChatTextMessageRenderer: chatRenderer },
            },
          },
        ],
      },
    },
  ];
  const msgs = parseChatActions(actions, start);
  assert.equal(msgs.length, 1);
  assert.equal(msgs[0].video_offset_ms, "1000");
  assert.equal(msgs[0].timestamp, "0:00:01");
});

test("parseCommentRenderer and parseCommentItems", () => {
  const msg = parseCommentRenderer(commentRenderer);
  assert.equal(msg.user_display_name, "bob");
  assert.equal(msg.user_handle, "@bob");
  assert.equal(msg.like_count, 1200);
  assert.equal(msg.is_reply, false);
  assert.equal(findReplyToken(commentRenderer), "reply-token");

  const result = parseCommentItems(
    [
      { commentRenderer },
      {
        continuationItemRenderer: {
          continuationEndpoint: { continuationCommand: { token: "next" } },
        },
      },
    ],
    "parent-1",
  );
  assert.equal(result.comments.length, 1);
  assert.equal(result.comments[0].is_reply, true);
  assert.equal(result.comments[0].parent_id, "parent-1");
  assert.equal(result.nextToken, "next");
});

test("tokenFromNode reads Show more replies button continuations", () => {
  const item = {
    continuationItemRenderer: {
      button: {
        buttonRenderer: {
          text: { runs: [{ text: "Show more replies" }] },
          command: { continuationCommand: { token: "more-replies" } },
        },
      },
    },
  };
  assert.equal(tokenFromNode(item), "more-replies");
  assert.equal(
    tokenFromNode({
      button: {
        buttonRenderer: {
          navigationEndpoint: { continuationCommand: { token: "nav-more" } },
        },
      },
    }),
    "nav-more",
  );
});

test("count and timestamp helpers", () => {
  assert.equal(parseCount("1.2K"), 1200);
  assert.equal(parseCount("13"), 13);
  assert.equal(parseCount("n/a"), 0);
  assert.equal(msToTimestamp(12891410), "3:34:51");
});
