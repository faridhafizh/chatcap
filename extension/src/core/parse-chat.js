// Live chat renderer parsing.

import { localClock, msToTimestamp, textFromRuns } from "./parse-utils.js";

const CHAT_RENDERERS = [
  "liveChatTextMessageRenderer",
  "liveChatPaidMessageRenderer",
  "liveChatPaidStickerRenderer",
  "liveChatMembershipItemRenderer",
  "liveChatMembershipGiftPurchaseRenderer",
];

export function parseChatRenderer(renderer) {
  if (!renderer) return null;
  const usec = Number(renderer.timestampUsec || 0);
  const ms = usec > 0 ? usec / 1000 : 0;
  const datetime = ms ? new Date(ms).toISOString() : "";
  const amount =
    textFromRuns(renderer.purchaseAmountText?.runs) ||
    renderer.purchaseAmountText?.simpleText ||
    "";
  let messageType = "text";
  if (amount || renderer.purchaseAmountText) messageType = "super_chat";
  else if (renderer.headerSubtext || renderer.headerPrimaryText)
    messageType = "membership";

  const badges = (renderer.authorBadges || [])
    .map((b) => {
      const r = b.liveChatAuthorBadgeRenderer || b;
      return r.tooltip || textFromRuns(r.label) || r.icon?.iconType || "";
    })
    .filter(Boolean);

  return {
    user_id: renderer.authorExternalChannelId || "",
    user_display_name:
      renderer.authorName?.simpleText ||
      textFromRuns(renderer.authorName?.runs) ||
      "Unknown",
    user_handle: findHandle(renderer),
    datetime,
    timestamp: ms ? localClock(ms) : "",
    comment:
      textFromRuns(renderer.message?.runs) ||
      renderer.message?.simpleText ||
      "",
    message_type: messageType,
    badges,
    message_id: renderer.id || "",
    purchase_amount: amount,
    video_offset_ms: "0",
  };
}

function findHandle(renderer) {
  const candidates = [
    renderer.authorName,
    renderer.authorName?.accessibility,
    renderer.authorName?.accessibilityData?.label,
    renderer.authorName?.simpleText,
  ];
  for (const candidate of candidates) {
    const value = textFromRuns(candidate).trim();
    const match = /(^|\s)(@[\p{L}\p{N}_.-]+)/u.exec(value);
    if (match) return match[2];
  }
  return "";
}

function flattenActions(actions) {
  const out = [];
  for (const action of actions || []) {
    if (action?.replayChatItemAction?.actions?.length) {
      out.push(...action.replayChatItemAction.actions);
    } else {
      out.push(action);
    }
  }
  return out;
}

export function parseChatActions(actions, streamStartMs = null) {
  const messages = [];
  for (const action of flattenActions(actions)) {
    const item = action?.addChatItemAction?.item || action?.item;
    if (!item) continue;
    const key = CHAT_RENDERERS.find((k) => item[k]);
    if (!key) continue;
    const msg = parseChatRenderer(item[key]);
    if (!msg) continue;
    if (streamStartMs != null && msg.datetime) {
      const offset = Date.parse(msg.datetime) - streamStartMs;
      msg.timestamp = (offset < 0 ? "-" : "") + msToTimestamp(offset);
      msg.video_offset_ms = String(offset);
    }
    messages.push(msg);
  }
  return messages;
}
