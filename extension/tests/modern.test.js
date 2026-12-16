import test from "node:test";
import assert from "node:assert/strict";

import { parseCommentsResponse } from "../src/core/innertube.js";

test("parseCommentsResponse supports commentViewModel entity payloads", () => {
  const data = {
    onResponseReceivedEndpoints: [
      {
        reloadContinuationItemsCommand: {
          continuationItems: [
            {
              commentsHeaderRenderer: {
                sortMenu: {
                  sortFilterSubMenuRenderer: {
                    subMenuItems: [
                      {
                        title: "Top",
                        serviceEndpoint: {
                          continuationCommand: { token: "top-token" },
                        },
                      },
                      {
                        title: "Newest",
                        serviceEndpoint: {
                          continuationCommand: { token: "newest-token" },
                        },
                      },
                    ],
                  },
                },
              },
            },
          ],
        },
      },
      {
        reloadContinuationItemsCommand: {
          continuationItems: [
            {
              commentThreadRenderer: {
                commentViewModel: {
                  commentViewModel: { commentKey: "k1", commentId: "c1" },
                },
                replies: {
                  commentRepliesRenderer: {
                    contents: [
                      {
                        continuationItemRenderer: {
                          continuationEndpoint: {
                            continuationCommand: { token: "reply-token" },
                          },
                        },
                      },
                    ],
                  },
                },
              },
            },
            {
              continuationItemRenderer: {
                continuationEndpoint: {
                  continuationCommand: { token: "next-page" },
                },
              },
            },
          ],
        },
      },
    ],
    frameworkUpdates: {
      entityBatchUpdate: {
        mutations: [
          {
            entityKey: "k1",
            payload: {
              commentEntityPayload: {
                properties: {
                  commentId: "c1",
                  content: { content: "modern comment" },
                  publishedTime: "2 hours ago",
                  replyLevel: 0,
                },
                author: {
                  channelId: "UC1",
                  displayName: "@alice",
                  avatarThumbnailUrl: "https://img/avatar.png",
                  isCreator: true,
                  isVerified: true,
                },
                toolbar: { likeCountNotliked: "42" },
              },
            },
          },
        ],
      },
    },
  };

  const result = parseCommentsResponse(data);
  assert.equal(result.comments.length, 1);
  const [comment] = result.comments;
  assert.equal(comment.message_id, "c1");
  assert.equal(comment.user_display_name, "alice");
  assert.equal(comment.user_handle, "@alice");
  assert.equal(comment.comment, "modern comment");
  assert.equal(comment.like_count, 42);
  assert.equal(comment.author_is_uploader, true);
  assert.deepEqual(comment.badges, ["Verified"]);
  assert.equal(comment.relative_time, "2 hours ago");
  assert.equal(comment.datetime_estimated, true);
  assert.equal(result.nextToken, "next-page");
  assert.equal(result.sortToken, "newest-token");
  assert.deepEqual(result.replies, [{ parentId: "c1", token: "reply-token" }]);
});
