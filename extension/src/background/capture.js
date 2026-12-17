// Capture engine for Phase 2. Runs inside the offscreen document so polling
// continues even when the side panel is closed. No Python involved.

import {
  validateUrl,
  extractVideoId,
  isShortsUrl,
  fetchWatchPage,
  getLiveChat,
  getCommentsPage,
  parseLiveChatResponse,
  parseCommentsResponse,
  findChatContinuation,
  findCommentContinuation,
  classifyPage,
} from "../core/innertube.js";
import * as defaultStorage from "../storage/db.js";

export class CaptureEngine {
  constructor(config, port, deps = {}) {
    this.config = config;
    this.port = port;
    this.storage = deps.storage || defaultStorage;
    this.fetchFn = deps.fetchFn || fetch;
    this.stopped = false;
    this.reason = "";
    this.seen = new Set();
    this.buffer = [];
    this.seq = 0;
    this.count = 0;
    this.lastFlush = 0;
    this.waiters = new Set();
    this.session = null;
    this.videoId = "";
  }

  emit(message) {
    try {
      this.port?.postMessage(message);
    } catch {
      /* panel or service worker is not listening right now */
    }
  }

  wait(ms) {
    if (this.stopped) return Promise.resolve(false);
    return new Promise((resolve) => {
      const entry = {
        done: () => {
          clearTimeout(entry.id);
          this.waiters.delete(entry);
          resolve(!this.stopped);
        },
      };
      entry.id = setTimeout(entry.done, ms);
      this.waiters.add(entry);
    });
  }

  stop() {
    if (this.stopped) return;
    this.stopped = true;
    for (const waiter of [...this.waiters]) waiter.done();
    this.emit({ type: "status", text: "Stopping…" });
  }

  async flush(force = false) {
    if (!this.session || !this.buffer.length) return;
    const now = Date.now();
    if (!force && now - this.lastFlush < 1000) return;
    const batch = this.buffer.splice(0);
    await this.storage.appendMessages(this.session.id, batch, this.seq);
    this.seq += batch.length;
    this.lastFlush = now;
    await this.storage.updateSession(this.session.id, { count: this.count });
  }

  accept(msg) {
    // View filters are deliberately not capture filters: a session is an
    // evidence record and must retain messages that are currently dimmed.
    if (this.stopped) return false;
    const mid = msg.message_id;
    if (mid && this.seen.has(mid)) return false;
    if (mid) this.seen.add(mid);
    this.buffer.push(msg);
    this.count++;
    this.emit({ type: "message", msg, count: this.count });
    return true;
  }

  async start() {
    try {
      if (!validateUrl(this.config.url))
        throw new Error("Only YouTube URLs are supported");
      this.videoId = extractVideoId(this.config.url);
      if (!this.videoId)
        throw new Error("Could not find a video id in the URL");

      this.isShorts = isShortsUrl(this.config.url);
      this.session = await this.storage.createSession({
        url: this.config.url,
        mode: this.config.mode || "auto",
        output: this.config.output || `chatcap-${this.videoId}`,
        videoId: this.videoId,
        keywords: this.config.keywords || [],
        users: this.config.users || [],
        filterMode: "highlight",
        backupPending: Boolean(this.config.autoBackup),
      });
      const requestedMode = this.config.mode || "auto";
      this.emit({
        type: "status",
        text:
          requestedMode === "auto"
            ? "Detecting video type…"
            : requestedMode === "comment"
              ? "Scraping comments…"
              : "Connecting to live chat…",
      });

      const page = await fetchWatchPage(this.videoId, this.fetchFn, {
        shorts: this.isShorts,
      });
      if (!page.apiKey)
        throw new Error("Could not extract the YouTube API key");

      // Resolve "auto" from the page itself: live/replay -> chat, Shorts and
      // chat-less videos -> comments (mirrors chatcap/video_mode.py).
      let mode = requestedMode;
      if (mode === "auto") {
        mode = classifyPage(page, this.config.url).recommendedMode;
        this.emit({
          type: "status",
          text:
            mode === "comment"
              ? "Scraping comments…"
              : "Connecting to live chat…",
        });
      }
      this.resolvedMode = mode;
      await this.storage
        .updateSession(this.session.id, { mode })
        .catch(() => {});

      try {
        if (mode === "comment") await this.captureComments(page);
        else await this.captureChat(page);
      } catch (error) {
        await this.fallbackOnce(mode, page, error);
      }
    } catch (error) {
      if (!this.stopped) {
        this.emit({ type: "error", message: error?.message || String(error) });
        this.reason = `Error: ${error?.message || error}`;
      }
    } finally {
      try {
        await this.flush(true);
      } catch (error) {
        this.emit({ type: "error", message: `Save failed: ${error.message}` });
      }
      if (this.session) {
        let backupPending = false;
        if (
          this.config.autoBackup &&
          this.storage.getMessages &&
          this.config.backup
        ) {
          try {
            await this.config.backup(
              await this.storage.getMessages(this.session.id),
              this.session,
            );
          } catch {
            backupPending = true;
          }
        }
        await this.storage
          .updateSession(this.session.id, {
            count: this.count,
            mode: this.resolvedMode || this.config.mode || "auto",
            status: this.reason.startsWith("Error") ? "error" : "done",
            finishedAt: new Date().toISOString(),
            backupPending,
          })
          .catch(() => {});
      }
      this.emit({
        type: "ended",
        reason: this.reason || (this.stopped ? "Stopped by user." : "Done."),
        count: this.count,
      });
      this.emit({
        type: "saved",
        sessionId: this.session?.id || "",
        count: this.count,
      });
    }
  }

  // One-hop fallback (see chatcap/capture.py): live chat without a
  // continuation -> comments; empty comments on a video that detection saw
  // chat for -> chat. Disabled by config.autoFallback === false.
  async fallbackOnce(mode, page, error) {
    if (this.stopped || this.config.autoFallback === false || this.count > 0) {
      throw error;
    }
    const message = error?.message || String(error);
    if (
      mode !== "comment" &&
      /live-chat continuation|live chat/i.test(message)
    ) {
      this.emit({
        type: "status",
        text: `No live chat (${message}); falling back to comments…`,
      });
      this.resolvedMode = "comment";
      await this.storage
        .updateSession(this.session.id, { mode: "comment" })
        .catch(() => {});
      const commentPage = await this.pageWithComments(page);
      await this.captureComments(commentPage);
      this.reason = `Fell back to comments. ${this.reason || ""}`.trim();
      return;
    }
    if (mode === "comment" && /No comments found/.test(message)) {
      const detection = classifyPage(page, this.config.url);
      if (detection.hasChat) {
        this.emit({
          type: "status",
          text: "No comments found; falling back to live chat…",
        });
        this.resolvedMode = "live";
        await this.storage
          .updateSession(this.session.id, { mode: "live" })
          .catch(() => {});
        await this.captureChat(page);
        this.reason = `Fell back to live chat. ${this.reason || ""}`.trim();
        return;
      }
    }
    throw error;
  }

  // Shorts pages and watch pages expose the comments continuation in
  // different places; use whichever page actually has one.
  async pageWithComments(page) {
    if (findCommentContinuation(page?.initialData)) return page;
    try {
      const alt = await fetchWatchPage(this.videoId, this.fetchFn, {
        shorts: !this.isShorts,
      });
      return findCommentContinuation(alt?.initialData) ? alt : page;
    } catch {
      return page;
    }
  }

  async captureChat(page) {
    let token = findChatContinuation(page.initialData);
    if (!token)
      throw new Error("No live-chat continuation found — try Comments mode");
    let isLive = page.isLive;
    const args = { apiKey: page.apiKey, clientVersion: page.clientVersion };

    let data;
    try {
      data = await getLiveChat({
        ...args,
        token,
        replay: !isLive,
        fetchFn: this.fetchFn,
      });
    } catch (error) {
      if (error.status !== 400) throw error;
      isLive = !isLive; // mirror the CLI's live/replay fallback
      data = await getLiveChat({
        ...args,
        token,
        replay: !isLive,
        fetchFn: this.fetchFn,
      });
    }

    let idlePolls = 0;
    const seenTokens = new Set();
    while (!this.stopped) {
      const { messages, nextToken, timeoutMs } = parseLiveChatResponse(
        data,
        isLive ? page.streamStartMs : null,
      );
      for (const message of messages) this.accept(message);

      if (!nextToken) {
        if (!isLive) {
          this.reason = "End of replay.";
          break;
        }
        idlePolls++;
        if (idlePolls >= 5) {
          try {
            const fresh = await fetchWatchPage(this.videoId, this.fetchFn);
            const refresh = findChatContinuation(fresh.initialData);
            if (refresh) token = refresh;
            idlePolls = 0;
          } catch {
            /* keep polling the old token */
          }
        }
        if (!(await this.wait(5000))) break;
        try {
          const fresh = await fetchWatchPage(this.videoId, this.fetchFn);
          token = findChatContinuation(fresh.initialData) || token;
          data = await getLiveChat({
            ...args,
            token,
            replay: !isLive,
            fetchFn: this.fetchFn,
          });
        } catch (error) {
          this.emit({ type: "status", text: `Retrying: ${error.message}` });
          if (!(await this.wait(10000))) break;
          data = {};
        }
        continue;
      }

      token = nextToken;
      idlePolls = 0;
      if (!isLive && seenTokens.has(token)) {
        this.reason = "End of replay.";
        break;
      }
      seenTokens.add(token);

      const delay = isLive
        ? Math.min(5000, Math.max(1000, timeoutMs || 1000))
        : 80;
      if (!(await this.wait(delay))) break;
      try {
        data = await getLiveChat({
          ...args,
          token,
          replay: !isLive,
          fetchFn: this.fetchFn,
        });
      } catch (error) {
        if (!isLive) throw error;
        this.emit({
          type: "status",
          text: `Retrying after error: ${error.message}`,
        });
        if (!(await this.wait(10000))) break;
        data = {};
      }
    }
  }

  async captureComments(page) {
    const initial = findCommentContinuation(page.initialData);
    if (!initial) throw new Error("No comments found — they may be disabled");
    const args = { apiKey: page.apiKey, clientVersion: page.clientVersion };
    const seenTokens = new Set();
    let token = initial;
    let firstPage = true;

    while (!this.stopped && token) {
      if (seenTokens.has(token)) break;
      seenTokens.add(token);
      let data = await getCommentsPage({
        ...args,
        token,
        fetchFn: this.fetchFn,
      });

      // The watch page starts on the "Top" sort, which only returns featured
      // comments and no pagination. Switch to "Newest" once so we get the
      // full, chronological thread like the Python CLI did.
      if (firstPage) {
        firstPage = false;
        const { sortToken } = parseCommentsResponse(data);
        if (sortToken && sortToken !== token && !seenTokens.has(sortToken)) {
          token = sortToken;
          seenTokens.add(sortToken);
          data = await getCommentsPage({
            ...args,
            token,
            fetchFn: this.fetchFn,
          });
        }
      }

      const { comments, nextToken, replies } = parseCommentsResponse(data);
      for (const comment of comments) {
        if (this.stopped) break;
        if (this.isShorts) comment.is_shorts = true;
        this.accept(comment);
      }

      for (const reply of replies) {
        let replyToken = reply.token;
        let replyPages = 0;
        while (
          !this.stopped &&
          replyToken &&
          !seenTokens.has(replyToken) &&
          replyPages < 100
        ) {
          seenTokens.add(replyToken);
          replyPages++;
          try {
            const replyPage = await getCommentsPage({
              ...args,
              token: replyToken,
              fetchFn: this.fetchFn,
            });
            const replyResult = parseCommentsResponse(
              replyPage,
              reply.parentId,
            );
            for (const message of replyResult.comments) {
              if (this.isShorts) message.is_shorts = true;
              this.accept(message);
            }
            replyToken = replyResult.nextToken;
          } catch (error) {
            this.emit({
              type: "status",
              text: `Could not load replies: ${error.message}`,
            });
            break;
          }
        }
      }

      token = nextToken;
      if (!this.stopped) await this.wait(50);
    }
    this.reason ||= "Comments finished.";
  }
}
