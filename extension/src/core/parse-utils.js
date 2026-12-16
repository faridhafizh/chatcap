// Shared text / time primitives ported from the Python implementation.

export function textFromRuns(value) {
  if (!value) return "";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map((r) => r?.text || "").join("");
  if (Array.isArray(value.runs))
    return value.runs.map((r) => r?.text || "").join("");
  return value.simpleText || "";
}

export function parseCount(text) {
  const s = String(text || "")
    .replace(/,/g, "")
    .trim();
  const m = /^([\d.]+)\s*([kmb])?$/i.exec(s);
  if (!m) return 0;
  const n = Number.parseFloat(m[1]);
  if (!Number.isFinite(n)) return 0;
  const mult = { k: 1e3, m: 1e6, b: 1e9 }[(m[2] || "").toLowerCase()] || 1;
  return Math.round(n * mult);
}

export function msToTimestamp(ms) {
  const total = Math.floor(Math.abs(ms) / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function localClock(ms) {
  const d = new Date(ms);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
}
