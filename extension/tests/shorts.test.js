// Shorts URL detection, page classification and auto-mode fallback.
import test from "node:test";
import assert from "node:assert/strict";

import {
  classifyPage,
  fetchWatchPage,
  isShortsUrl,
  parseCommentsResponse,
} from "../src/core/innertube.js";
import { CaptureEngine } from "../src/background/capture.js";

const htmlResponse = (html) => ({
  ok: true,
  status: 200,
  text: async () => html,
});
const jsonResponse = (data) => ({
  ok: true,
  status: 200,
  json: async () => data,
});

function pageHtml({ chat = false, comments = false, liveNow = false } = {}) {
  const contents = {};
  if (chat)
    contents.liveChatContinuation = {
      continuationItemRenderer: { continuationCommand: { token: "chat-tok" } },
    };
  if (comments)
    contents.commentSectionRenderer = {
      continuationItemRenderer: {
        continuationCommand: { token: "comment-tok" },
      },
    };
  return `"INNERTUBE_API_KEY":"AIzaFake","INNERTUBE_CLIENT_VERSION":"2.2026.01.01","isLive":${liveNow},"isLiveNow":${liveNow},var ytInitialData = ${JSON.stringify({ contents })};`;
}

function memoryStorage() {
  const sessions = new Map();
  const messages = new Map();
  return {
    sessions,
    messages,
    createSession: async (meta) => {
      const session = { id: "session-1", ...meta };
      sessions.set(session.id, session);
      return session;
    },
    updateSession: async (id, patch) => {
      sessions.set(id, { ...sessions.get(id), ...patch });
    },
    appendMessages: async (id, batch, startSeq) => {
      messages.set(id, [
        ...(messages.get(id) || []),
        ...batch.map((m, i) => ({ ...m, seq: startSeq + i })),
      ]);
    },
  };
}

const legacyCommentPage = {
  onResponseReceivedActions: [
    {
      appendContinuationItemsAction: {
        continuationItems: [
          {
            commentRenderer: {
              commentId: "c1",
              authorText: { runs: [{ text: "@bob" }] },
              contentText: { runs: [{ text: "shorts comment" }] },
              publishedTimeUsec: "1763546400000000",
              voteCount: { simpleText: "5" },
            },
          },
        ],
      },
    },
  ],
};

test("isShortsUrl recognizes Shorts URL forms only", () => {
  assert.equal(isShortsUrl("https://www.youtube.com/shorts/abc123XYZ12"), true);
  assert.equal(
    isShortsUrl("https://m.youtube.com/shorts/abc123XYZ12?si=x"),
    true,
  );
  assert.equal(isShortsUrl("https://youtu.be/shorts/abc123XYZ12"), true);
  assert.equal(
    isShortsUrl("https://www.youtube.com/watch?v=abc123XYZ12"),
    false,
  );
  assert.equal(isShortsUrl("https://youtu.be/abc123XYZ12"), false);
  assert.equal(isShortsUrl(""), false);
});

test("classifyPage picks kinds and recommended modes", () => {
  const livePage = {
    isLive: true,
    isLiveNow: true,
    initialData: {
      contents: {
        liveChatContinuation: {
          continuationItemRenderer: { continuationCommand: { token: "t" } },
        },
      },
    },
  };
  assert.equal(
    classifyPage(livePage, "https://www.youtube.com/watch?v=x").kind,
    "live",
  );
  assert.equal(
    classifyPage(livePage, "https://www.youtube.com/watch?v=x").recommendedMode,
    "live",
  );

  const shortsPage = { isLive: false, isLiveNow: false, initialData: {} };
  const shorts = classifyPage(
    shortsPage,
    "https://www.youtube.com/shorts/vid12345678",
  );
  assert.equal(shorts.kind, "shorts");
  assert.equal(shorts.recommendedMode, "comment");

  const upcoming = classifyPage(
    { isLive: false, isPremiereUpcoming: true, initialData: {} },
    "https://www.youtube.com/watch?v=x",
  );
  assert.equal(upcoming.kind, "upcoming_premiere");

  const regular = classifyPage(
    {
      isLive: false,
      initialData: {
        contents: {
          commentSectionRenderer: {
            continuationItemRenderer: { continuationCommand: { token: "c" } },
          },
        },
      },
    },
    "https://www.youtube.com/watch?v=x",
  );
  assert.equal(regular.kind, "regular");
  assert.equal(regular.recommendedMode, "comment");
});

test("fetchWatchPage fetches the Shorts page when asked", async () => {
  const seen = [];
  const fetchFn = async (url) => {
    seen.push(url);
    return htmlResponse(pageHtml({ comments: true }));
  };
  await fetchWatchPage("vid12345678", fetchFn, { shorts: true });
  assert.match(seen[0], /\/shorts\/vid12345678$/);
  await fetchWatchPage("vid12345678", fetchFn);
  assert.match(seen[1], /\/watch\?v=vid12345678$/);
});

test("parseCommentsResponse deep-walk finds bare commentViewModel arrays", () => {
  const data = {
    somePanel: {
      content: {
        items: [
          {
            commentViewModel: {
              commentViewModel: { commentKey: "k2" },
            },
          },
        ],
      },
    },
    frameworkUpdates: {
      entityBatchUpdate: {
        mutations: [
          {
            entityKey: "k2",
            payload: {
              commentEntityPayload: {
                properties: {
                  commentId: "c2",
                  content: { content: "deep comment" },
                  publishedTime: "1 hour ago",
                },
                author: { channelId: "UC1", displayName: "@alice" },
                toolbar: {},
              },
            },
          },
        ],
      },
    },
  };
  const result = parseCommentsResponse(data);
  assert.equal(result.comments.length, 1);
  assert.equal(result.comments[0].comment, "deep comment");
});

test("auto mode on a Shorts URL scrapes comments and tags is_shorts", async () => {
  const fetchFn = async (url, options) => {
    if (url.includes("/shorts/"))
      return htmlResponse(pageHtml({ comments: true }));
    if (url.includes("/youtubei/v1/next")) {
      const token = JSON.parse(options.body).continuation;
      if (token === "comment-tok") return jsonResponse(legacyCommentPage);
      return jsonResponse({ onResponseReceivedActions: [] });
    }
    throw new Error(`unexpected fetch: ${url}`);
  };
  const storage = memoryStorage();
  const events = [];
  const engine = new CaptureEngine(
    { url: "https://www.youtube.com/shorts/vid12345678", mode: "auto" },
    { postMessage: (m) => events.push(m) },
    { fetchFn, storage },
  );
  await engine.start();

  const comments = events.filter((e) => e.type === "message").map((e) => e.msg);
  assert.equal(comments.length, 1);
  assert.equal(comments[0].message_id, "c1");
  assert.equal(comments[0].is_shorts, true);
  assert.equal(storage.sessions.get("session-1").mode, "comment");
});

test("live mode without chat continuation falls back to comments", async () => {
  const fetchFn = async (url, options) => {
    if (url.includes("/watch?"))
      return htmlResponse(pageHtml({ comments: true }));
    if (url.includes("/youtubei/v1/next")) {
      const token = JSON.parse(options.body).continuation;
      if (token === "comment-tok") return jsonResponse(legacyCommentPage);
      return jsonResponse({ onResponseReceivedActions: [] });
    }
    throw new Error(`unexpected fetch: ${url}`);
  };
  const storage = memoryStorage();
  const events = [];
  const engine = new CaptureEngine(
    { url: "https://www.youtube.com/watch?v=vid12345678", mode: "live" },
    { postMessage: (m) => events.push(m) },
    { fetchFn, storage },
  );
  await engine.start();

  const comments = events.filter((e) => e.type === "message").map((e) => e.msg);
  assert.equal(comments.length, 1);
  assert.equal(comments[0].message_id, "c1");
  assert.equal(storage.sessions.get("session-1").mode, "comment");
  assert.match(
    events.find((e) => e.type === "ended")?.reason || "",
    /Fell back to comments/,
  );
});
