// Time buckets and the ASCII bar renderer.

const BUCKET_MAP = {
  s: 1,
  sec: 1,
  secs: 1,
  second: 1,
  seconds: 1,
  m: 60,
  min: 60,
  mins: 60,
  minute: 60,
  minutes: 60,
  h: 3600,
  hr: 3600,
  hrs: 3600,
  hour: 3600,
  hours: 3600,
  d: 86400,
  day: 86400,
  days: 86400,
};

export function parseBucket(spec) {
  const s = String(spec || "")
    .trim()
    .toLowerCase();
  if (!s) throw new Error("empty bucket spec");
  const m = /^(\d+(?:\.\d+)?)\s*([a-z]+)?$/.exec(s);
  if (!m) throw new Error(`bad bucket spec: ${spec}`);
  if (!m[2]) return Number.parseInt(m[1], 10);
  if (!(m[2] in BUCKET_MAP)) throw new Error(`bad bucket unit: ${m[2]}`);
  return Math.trunc(Number.parseFloat(m[1]) * BUCKET_MAP[m[2]]);
}

export function chooseAutoBucket(seconds) {
  if (seconds < 2 * 3600) return 60;
  if (seconds < 8 * 3600) return 300;
  return 3600;
}

export function bar(n, max, width = 30) {
  if (max <= 0) return "";
  const filled = Math.round((width * n) / max);
  return "█".repeat(filled) + "░".repeat(width - filled);
}
