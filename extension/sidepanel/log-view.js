// DOM helpers for the message log. No capture/extension state here.

export const MAX_LINES = 5000;
const COLORS = [
  "#22d3ee",
  "#f472b6",
  "#4ade80",
  "#facc15",
  "#60a5fa",
  "#fb7185",
  "#67e8f9",
  "#e879f9",
  "#86efac",
  "#fde047",
  "#93c5fd",
  "#fca5a5",
];

export const el = (id) => document.getElementById(id);

function colorFor(name) {
  let h = 2166136261;
  for (let i = 0; i < String(name).length; i++) {
    h ^= String(name).charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return COLORS[(h >>> 0) % COLORS.length];
}

function appendLine(parts, className = "") {
  const log = el("log");
  if (log.querySelector(".empty")) log.replaceChildren();
  const line = document.createElement("div");
  line.className = `line ${className}`.trim();
  for (const [text, cls] of parts) {
    if (!text) continue;
    const span = document.createElement("span");
    span.textContent = String(text);
    if (cls) span.className = cls;
    if (cls === "text") {
      span.style.color = colorFor(
        parts.find((p) => p[1] === "user")?.[0] || "",
      );
    }
    line.appendChild(span);
  }
  log.appendChild(line);
  while (log.childElementCount > MAX_LINES) log.firstElementChild.remove();
  log.scrollTop = log.scrollHeight;
}

export function render(msg) {
  const parts = [];
  if (msg.timestamp) parts.push([`[${msg.timestamp}] `, "ts"]);
  const type = String(msg.message_type || "text").toLowerCase();
  const user = msg.user_display_name || msg.author || "?";
  parts.push([msg.is_reply ? `↳ ${user}` : user, "user"]);
  parts.push([": ", "ts"]);
  parts.push([msg.comment || msg.message || "", "text"]);
  if (type === "super_chat" && msg.purchase_amount)
    parts.push([` ${msg.purchase_amount}`, "amount"]);
  if (type === "comment" && msg.like_count)
    parts.push([`  👍 ${msg.like_count}`, "ts"]);
  if (!["text", "comment", "chat", "textmessage"].includes(type))
    parts.push([`  [${type}]`, "tag"]);
  appendLine(parts, type === "comment" ? "comment" : type);
}

export function clearView() {
  el("log").replaceChildren();
  const empty = document.createElement("div");
  empty.className = "empty";
  empty.textContent = "Log cleared — messages are still being saved.";
  el("log").appendChild(empty);
}
