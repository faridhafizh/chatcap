// Shared fixtures for the engine tests.

export const USEC = "1700000000000000"; // 2023-11-14T22:13:20Z
export const chatRenderer = {
  id: "m1",
  authorName: { simpleText: "@alice" },
  authorExternalChannelId: "UC1",
  timestampUsec: USEC,
  message: { runs: [{ text: "hello " }, { text: "world" }] },
  authorBadges: [
    { liveChatAuthorBadgeRenderer: { tooltip: "Member (1 year)" } },
  ],
};

export const commentRenderer = {
  commentId: "c1",
  authorText: { runs: [{ text: "@bob" }] },
  authorExternalChannelId: "UC2",
  publishedTimeUsec: USEC,
  contentText: { runs: [{ text: "nice video" }] },
  voteCount: { simpleText: "1.2K" },
  authorThumbnail: { thumbnails: [{ url: "https://img/avatar.png" }] },
  replyButton: {
    buttonRenderer: {
      command: { continuationCommand: { token: "reply-token" } },
    },
  },
};

export const msg = (user, text, offsetMin, likes) => ({
  user_id: user === "Alice" ? "UC1" : "UC2",
  user_display_name: user,
  user_handle: `@${user}`,
  datetime: new Date(
    Date.parse("2026-11-19T10:00:00Z") + offsetMin * 60000,
  ).toISOString(),
  timestamp: `10:${String(offsetMin).padStart(2, "0")}`,
  comment: text,
  message_type: "comment",
  video_offset_ms: String(offsetMin * 60000),
  ...(likes == null ? {} : { like_count: likes }),
  message_id: `${user}-${offsetMin}`,
});
