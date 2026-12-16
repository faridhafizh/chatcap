// Chatcap Side Panel — Phase 2. Talks to the service worker and reads
// IndexedDB directly; there is no native host and no Python involved.

import { analyzeMessages } from "../src/core/analytics.js";
import {
  toCsv,
  toJson,
  toMarkdown,
  toHtml,
  toNdjson,
  anonymizeMessages,
} from "../src/core/exporters.js";
import { getMessages, listSessions } from "../src/storage/db.js";
import { CaptureEngine } from "../src/background/capture.js";
import { clearView, el, MAX_LINES, render } from "./log-view.js";
import { status, toast } from "./status.js";
let running = false;
let count = 0;
let outputTouched = false;
let currentSessionId = "";

let panelPort = null;
let localEngine = null;

const splitList = (value) =>
  String(value)
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

function toggleButtons() {
  el("start").disabled = running;
  el("stop").disabled = !running;
}

async function refreshSessions() {
  const sessions = await listSessions();
  const select = el("session");
  const keep = select.value;
  select.replaceChildren(new Option("Current", ""));
  for (const s of sessions) {
    select.appendChild(
      new Option(
        `${s.mode === "comment" ? "Comments" : "Chat"} · ${s.count ?? 0} · ${String(s.startedAt).slice(11, 19)}`,
        s.id,
      ),
    );
  }
  const has = (id) =>
    Boolean(id) && [...select.options].some((option) => option.value === id);
  select.value = has(currentSessionId)
    ? currentSessionId
    : has(keep)
      ? keep
      : "";
}

function onEngineMessage(message) {
  switch (message?.type) {
    case "status":
      status(message.text || "Working…", "busy");
      break;
    case "message":
      count = message.count ?? count + 1;
      render(message.msg || {});
      el("count").textContent = `${count} messages`;
      if (!running) {
        running = true;
        toggleButtons();
        status("● Capturing", "live");
      }
      break;
    case "saved":
      currentSessionId = message.sessionId || currentSessionId;
      el("path").textContent =
        `Saved locally · ${message.count ?? count} messages · session ${currentSessionId.slice(0, 8)}`;
      refreshSessions();
      break;
    case "ended":
      running = false;
      toggleButtons();
      status(
        `✓ ${message.reason || "Done"} · ${message.count ?? count} messages`,
        "ok",
      );
      break;
    case "error":
      console.error("Chatcap engine error:", message.message);
      status(`Error: ${message.message}`, "error");
      toast(message.message);
      break;
    default:
      console.debug("Chatcap engine message", message);
  }
}

function connect() {
  if (panelPort) return;
  panelPort = chrome.runtime.connect({ name: "chatcap-panel" });
  panelPort.onMessage.addListener(onEngineMessage);
  panelPort.onDisconnect.addListener(() => {
    panelPort = null;
  });
}

async function fillFromTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  let host = "";
  try {
    host = new URL(tab?.url || "").hostname;
  } catch {
    /* not a URL */
  }
  if (
    !host ||
    !(
      host === "youtube.com" ||
      host === "youtu.be" ||
      host.endsWith(".youtube.com")
    )
  ) {
    toast("The active tab is not a YouTube page.");
    return;
  }
  let info = null;
  try {
    info = await chrome.tabs.sendMessage(tab.id, { type: "chatcap:page-info" });
  } catch {
    /* content script may not be injected yet */
  }
  el("url").value = info?.url || tab.url;
  el("video-title").textContent = info?.title || "";
  const cfg = await chrome.storage.local.get([
    "chatcap_output_prefix",
    "chatcap_auto_name",
  ]);
  const prefix = cfg.chatcap_output_prefix || "chatcap";
  if (!outputTouched && info?.videoId && cfg.chatcap_auto_name !== false) {
    el("output").value = `${prefix}-${info.videoId}`;
  }
  persistConfig();
}

function persistConfig() {
  chrome.storage.local.set({
    chatcap_url: el("url").value,
    chatcap_mode: el("mode").value,
    chatcap_output: el("output").value,
    chatcap_keywords: el("keywords").value,
    chatcap_users: el("users").value,
  });
}

function startLocalEngine(config) {
  localEngine = new CaptureEngine(config, { postMessage: onEngineMessage });
  localEngine
    .start()
    .catch((error) => {
      console.error("Chatcap: panel engine failed", error);
      status(`Capture failed: ${error.message}`, "error");
      toast(error.message);
    })
    .finally(() => {
      localEngine = null;
    });
  status("Capturing in this panel — keep it open.", "live");
}

async function start() {
  const url = el("url").value.trim();
  if (!/^https?:\/\/([^/]*\.)?(youtube\.com|youtu\.be)\//i.test(url)) {
    toast("Enter a valid YouTube URL (or click ↻ on a YouTube tab).");
    return;
  }
  const config = {
    url,
    mode: el("mode").value,
    output: el("output").value.trim(),
    keywords: splitList(el("keywords").value),
    users: splitList(el("users").value),
  };
  connect();
  try {
    const response = await chrome.runtime.sendMessage({
      type: "chatcap:start",
      config,
    });
    if (!response)
      throw new Error(
        "The background service worker did not respond. Reload the extension and try again.",
      );
    if (!response.ok)
      throw new Error(
        response.error || "The background service worker rejected the request.",
      );
    running = true;
    count = 0;
    el("count").textContent = "0 messages";
    el("session").value = "";
    toggleButtons();
    status("Connecting…", "busy");
    persistConfig();
    if (response.mode === "panel") {
      console.warn(
        "Chatcap: offscreen unavailable, using the panel fallback:",
        response.warning,
      );
      startLocalEngine(config);
    }
  } catch (error) {
    console.error("Chatcap: start failed", error);
    status(`Cannot start: ${error.message}`, "error");
    toast(error.message);
  }
}

async function stop() {
  if (localEngine) {
    localEngine.stop();
    status("Stopping…", "busy");
    return;
  }
  try {
    const response = await chrome.runtime.sendMessage({ type: "chatcap:stop" });
    if (response && response.ok === false && running) {
      status(`Cannot stop: ${response.error}`, "error");
      return;
    }
    status("Stopping…", "busy");
  } catch (error) {
    console.error("Chatcap: stop failed", error);
    status(`Cannot stop: ${error.message}`, "error");
  }
}

async function loadSession(sessionId) {
  if (!sessionId) return;
  const [sessions, messages] = await Promise.all([
    listSessions(),
    getMessages(sessionId),
  ]);
  const session = sessions.find((s) => s.id === sessionId);
  el("log").replaceChildren();
  count = messages.length;
  el("count").textContent = `${count} messages`;
  if (!messages.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "This session has no saved messages.";
    el("log").appendChild(empty);
  } else {
    for (const message of messages.slice(-MAX_LINES)) render(message);
  }
  if (session) {
    el("url").value = session.url || el("url").value;
    el("mode").value = session.mode || el("mode").value;
    el("path").textContent =
      `Saved session · ${messages.length} messages · ${session.mode === "comment" ? "comments" : "chat"}`;
  }
}

async function onSessionChange() {
  const chosen = el("session").value;
  if (!chosen) {
    if (running) return;
    if (currentSessionId) await loadSession(currentSessionId);
    else clearView();
    return;
  }
  await loadSession(chosen);
}

async function exportFile(format) {
  const sessionId = el("session").value || currentSessionId;
  if (!sessionId) {
    toast("Start a capture first, or pick a saved session.");
    return;
  }
  let messages = await getMessages(sessionId);
  if (!messages.length) {
    toast("This session has no messages.");
    return;
  }
  const sessions = await listSessions();
  const session = sessions.find((s) => s.id === sessionId);
  const base = String(session?.output || "chatcap").replace(/\.json$/i, "");
  const hasLikes =
    session?.mode === "comment" || messages.some((m) => "like_count" in m);
  const anonymized = el("anonymize").checked;
  if (anonymized) messages = await anonymizeMessages(messages);
  const analysis = analyzeMessages(messages, { hasLikes });
  analysis.file = session?.url || base;

  let content;
  let extension = format === "analysis" ? "json" : format;
  if (format === "csv") content = toCsv(messages);
  else if (format === "md") content = toMarkdown(analysis);
  else if (format === "html") content = toHtml(messages, analysis);
  else if (format === "ndjson") content = toNdjson(messages);
  else if (format === "analysis")
    content = JSON.stringify(toJson(analysis), null, 2);
  else content = JSON.stringify(messages, null, 2);

  const mime = {
    json: "application/json",
    csv: "text/csv",
    md: "text/markdown",
    html: "text/html",
  }[extension];
  const url = URL.createObjectURL(
    new Blob([content], { type: `${mime};charset=utf-8` }),
  );
  const suffix =
    format === "analysis" ? ".analysis" : format === "json" ? ".messages" : "";
  const filename = `chatcap/${base}${suffix}.${extension}`;
  await chrome.downloads.download({ url, filename, saveAs: false });
  setTimeout(() => URL.revokeObjectURL(url), 60000);
  toast(`Downloaded ${base}.${extension}`);
}

async function restoreConfig() {
  const keys = [
    "chatcap_url",
    "chatcap_mode",
    "chatcap_output",
    "chatcap_keywords",
    "chatcap_users",
  ];
  const cfg = await chrome.storage.local.get(keys);
  if (cfg.chatcap_url) el("url").value = cfg.chatcap_url;
  if (cfg.chatcap_mode) el("mode").value = cfg.chatcap_mode;
  if (cfg.chatcap_output) {
    el("output").value = cfg.chatcap_output;
    outputTouched = true;
  }
  if (cfg.chatcap_keywords) el("keywords").value = cfg.chatcap_keywords;
  if (cfg.chatcap_users) el("users").value = cfg.chatcap_users;
  clearView();
  refreshSessions();
}

document.addEventListener("DOMContentLoaded", () => {
  restoreConfig();
  connect();
  el("refresh-tab").addEventListener("click", fillFromTab);
  el("start").addEventListener("click", start);
  el("stop").addEventListener("click", stop);
  el("clear").addEventListener("click", clearView);
  el("output").addEventListener("input", () => {
    outputTouched = true;
  });
  el("session").addEventListener("change", onSessionChange);
  for (const id of ["url", "mode", "keywords", "users"])
    el(id).addEventListener("change", persistConfig);
  document.querySelectorAll("[data-format]").forEach((button) => {
    button.addEventListener("click", async () => {
      status(`Exporting ${button.dataset.format.toUpperCase()}…`, "busy");
      try {
        await exportFile(button.dataset.format);
      } catch (error) {
        toast(`Export failed: ${error.message}`);
      }
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !running)
      start();
    if (event.key === "Escape" && running) stop();
  });
});
