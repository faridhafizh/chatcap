// Toast + status-pill feedback for the side panel.

import { el } from "./log-view.js";

let toastTimer = null;

export function toast(text) {
  const node = el("toast");
  node.textContent = text;
  node.title = text;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.hidden = true;
  }, 6000);
}

export function status(text, kind = "idle") {
  const node = el("status");
  node.textContent = text;
  node.className = `pill ${kind}`;
}
