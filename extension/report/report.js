import { analyzeMessages } from "../src/core/analytics.js";

const $ = (id) => document.getElementById(id);
function esc(v) {
  const d = document.createElement("div");
  d.textContent = String(v ?? "");
  return d.innerHTML;
}
function render(data) {
  const valid = data.filter((row) => row && typeof row === "object");
  const a = analyzeMessages(valid, {
    hasLikes: valid.some((m) => "like_count" in m),
  });
  $("quality").textContent =
    `${valid.length} valid messages${data.length - valid.length ? `; skipped ${data.length - valid.length} malformed rows` : ""}. Estimated comment times are marked as approximate.`;
  const rows = a.mostActiveUsers
    .map(
      (u) =>
        `<tr><td>${u.rank}</td><td>${esc(u.user)}</td><td>${u.messages}</td><td>${u.share_pct}%</td></tr>`,
    )
    .join("");
  const words = a.mostRepeatedWords
    .map((w) => `${esc(w.word)} <b>${w.count}</b>`)
    .join(" · ");
  const max = Math.max(1, ...a.timeline.map((b) => b.count));
  const timeline = a.timeline
    .map(
      (b) =>
        `<div title="${esc(b.start)}: ${b.count}" class="bar" style="width:${Math.max(2, (b.count / max) * 100)}%"></div>`,
    )
    .join("");
  $("report").innerHTML =
    `<div class="cards">` +
    `<div class="card"><b>${a.summary.total_messages}</b>Messages</div>` +
    `<div class="card"><b>${a.summary.unique_users}</b>Unique users</div>` +
    `<div class="card"><b>${a.summary.avg_messages_per_minute ?? "—"}</b>Messages / min</div>` +
    `<div class="card"><b>${a.summary.message_types.super_chat || 0}</b>Super Chats</div>` +
    `</div>` +
    `<section><h2>Activity</h2>${timeline || "<span class=muted>No timestamp data.</span>"}</section>` +
    `<section><h2>Top users</h2><table><tr><th>#</th><th>User</th><th>Messages</th><th>Share</th></tr>${rows}</table></section>` +
    `<section><h2>Top words</h2>${words || "<span class=muted>No words.</span>"}</section>`;
}
async function load(file) {
  try {
    const data = JSON.parse(await file.text());
    if (!Array.isArray(data)) throw Error("Expected a JSON array of messages.");
    render(data);
  } catch (e) {
    $("quality").textContent = `Could not import: ${e.message}`;
  }
}
$("file").onchange = (e) => e.target.files[0] && load(e.target.files[0]);
$("drop").ondragover = (e) => e.preventDefault();
$("drop").ondrop = (e) => {
  e.preventDefault();
  if (e.dataTransfer.files[0]) load(e.dataTransfer.files[0]);
};
