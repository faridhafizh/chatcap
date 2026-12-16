// IndexedDB storage — replaces storage.py's atomic whole-file rewrites.
// Both the offscreen poller and the side panel use this same database.

const DB_NAME = "chatcap";
const VERSION = 2;

export function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, VERSION);
    req.onupgradeneeded = (event) => {
      const db = req.result;
      if (!db.objectStoreNames.contains("sessions")) {
        db.createObjectStore("sessions", { keyPath: "id" });
      }
      if (!db.objectStoreNames.contains("messages")) {
        const store = db.createObjectStore("messages", {
          keyPath: ["sessionId", "key"],
        });
        store.createIndex("sessionId", "sessionId");
      }
      const messages = req.transaction.objectStore("messages");
      if (!messages.indexNames.contains("session_seq")) {
        messages.createIndex("session_seq", ["sessionId", "seq"]);
      }
      if (!db.objectStoreNames.contains("sessionUsers")) {
        const users = db.createObjectStore("sessionUsers", {
          keyPath: ["sessionId", "userId"],
        });
        users.createIndex("userId", "userId");
      }
      // v1 rows remain valid: history is only recorded as messages are added
      // after this migration, rather than guessing identities from old captures.
      if (event.oldVersion < 2) {
        const sessions = req.transaction.objectStore("sessions");
        sessions.openCursor().onsuccess = (cursorEvent) => {
          const cursor = cursorEvent.target.result;
          if (!cursor) return;
          cursor.update({
            title: "",
            videoId: "",
            keywords: [],
            users: [],
            filterMode: "highlight",
            finishedAt: "",
            status: cursor.value.status || "done",
            error: "",
            backupPending: false,
            source: "capture",
            bytes: 0,
            ...cursor.value,
          });
          cursor.continue();
        };
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function request(req) {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function createSession(meta) {
  const db = await openDb();
  const session = {
    id: crypto.randomUUID(),
    startedAt: new Date().toISOString(),
    count: 0,
    status: "running",
    title: "",
    videoId: "",
    keywords: [],
    users: [],
    filterMode: "highlight",
    finishedAt: "",
    error: "",
    backupPending: false,
    source: "capture",
    bytes: 0,
    ...meta,
  };
  await request(
    db
      .transaction("sessions", "readwrite")
      .objectStore("sessions")
      .put(session),
  );
  return session;
}

export async function updateSession(id, patch) {
  const db = await openDb();
  const current = await request(
    db.transaction("sessions", "readonly").objectStore("sessions").get(id),
  );
  if (!current) return null;
  const next = { ...current, ...patch };
  await request(
    db.transaction("sessions", "readwrite").objectStore("sessions").put(next),
  );
  return next;
}

export async function appendMessages(sessionId, messages, startSeq = 0) {
  if (!messages.length) return;
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(["messages", "sessionUsers"], "readwrite");
    const store = tx.objectStore("messages");
    const users = tx.objectStore("sessionUsers");
    messages.forEach((msg, i) => {
      const seq = startSeq + i;
      store.put({
        ...msg,
        sessionId,
        key: msg.message_id || `${sessionId}-${seq}`,
        seq,
      });
      const userId = String(msg.user_id || "").trim();
      if (userId)
        users.put({
          sessionId,
          userId,
          displayName: msg.user_display_name || "",
          lastSeq: seq,
        });
    });
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function getSession(id) {
  const db = await openDb();
  return (
    (await request(
      db.transaction("sessions", "readonly").objectStore("sessions").get(id),
    )) || null
  );
}

export async function listSessions() {
  const db = await openDb();
  const all = await request(
    db.transaction("sessions", "readonly").objectStore("sessions").getAll(),
  );
  return all.sort((a, b) =>
    String(b.startedAt).localeCompare(String(a.startedAt)),
  );
}

export async function getMessages(sessionId) {
  const db = await openDb();
  const index = db
    .transaction("messages", "readonly")
    .objectStore("messages")
    .index("sessionId");
  const rows = await request(index.getAll(sessionId));
  return rows
    .sort((a, b) => a.seq - b.seq)
    .map(({ sessionId: _s, key: _k, seq: _q, ...msg }) => msg);
}

export async function getMessagesPage(sessionId, offset = 0, limit = 200) {
  const db = await openDb();
  const index = db
    .transaction("messages", "readonly")
    .objectStore("messages")
    .index("session_seq");
  const range = IDBKeyRange.bound(
    [sessionId, -Infinity],
    [sessionId, Infinity],
  );
  const rows = [];
  return new Promise((resolve, reject) => {
    let skipped = 0;
    const req = index.openCursor(range);
    req.onsuccess = () => {
      const cursor = req.result;
      if (!cursor || rows.length >= limit) {
        resolve(rows.map(({ sessionId: _s, key: _k, seq: _q, ...msg }) => msg));
        return;
      }
      if (skipped++ >= offset) rows.push(cursor.value);
      cursor.continue();
    };
    req.onerror = () => reject(req.error);
  });
}

export async function deleteSession(id) {
  const db = await openDb();
  // Read keys in their own transaction: an IDB transaction closes as soon as
  // its last request completes, so writes must happen in a fresh one.
  const index = db
    .transaction("messages", "readonly")
    .objectStore("messages")
    .index("sessionId");
  const keys = await request(index.getAllKeys(id));
  const userIndex = db
    .transaction("sessionUsers", "readonly")
    .objectStore("sessionUsers")
    .getAllKeys(IDBKeyRange.bound([id, ""], [id, "\uffff"]));
  const userKeys = await request(userIndex);
  return new Promise((resolve, reject) => {
    const tx = db.transaction(
      ["sessions", "messages", "sessionUsers"],
      "readwrite",
    );
    tx.objectStore("sessions").delete(id);
    const store = tx.objectStore("messages");
    keys.forEach((key) => store.delete(key));
    userKeys.forEach((key) => tx.objectStore("sessionUsers").delete(key));
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
