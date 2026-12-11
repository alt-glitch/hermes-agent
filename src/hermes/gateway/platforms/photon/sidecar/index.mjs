// Hermes Photon sidecar: Photon's Spectrum SDK (TypeScript only, a gRPC stream) on one side,
// a loopback HTTP API for the gateway's Photon adapter on the other. The adapter starts it,
// holds its stdin (EOF = the gateway is gone, so it exits) and stops it.
//
// Environment: PHOTON_PROJECT_ID, PHOTON_PROJECT_SECRET, PHOTON_SIDECAR_PORT, PHOTON_SIDECAR_TOKEN
// (required); PHOTON_SIDECAR_BIND (127.0.0.1), PHOTON_TELEMETRY, PHOTON_READ_RECEIPTS (true),
// PHOTON_MAX_INLINE_ATTACHMENT_BYTES (20 MB), PHOTON_SIDECAR_WATCH_STDIN ("1").
//
// Every request carries `X-Hermes-Sidecar-Token`.
//   GET  /inbound          NDJSON, one event per line, a blank line every 25 s; one reader at a time.
//                          Events wait in the SDK while no reader is attached.
//   POST /healthz          {"ok": true, "stream": {"state", "lastIssue"}}
//   POST /send             {spaceId, text, format: "text"|"markdown"} -> {"ok": true, "messageId"}
//   POST /send-richlink    {spaceId, url}
//   POST /send-attachment  {spaceId, path, name?, mimeType?, caption?, kind: "attachment"|"voice"}
//   POST /react            {spaceId, messageId, emoji} -> {"ok": true, "reactionId"}
//   POST /unreact          {spaceId, messageId}
//   POST /typing           {spaceId, state: "start"|"stop"}
//   POST /shutdown
// A failed call answers {"ok": false, "error", "error_class", "retryable"}.

import crypto from "node:crypto";
import { once } from "node:events";
import http from "node:http";

const env = process.env;
const port = Number.parseInt(env.PHOTON_SIDECAR_PORT || "8789", 10);
const bind = env.PHOTON_SIDECAR_BIND || "127.0.0.1";
const token = Buffer.from(env.PHOTON_SIDECAR_TOKEN || "");
const inlineCap = Number(env.PHOTON_MAX_INLINE_ATTACHMENT_BYTES) || 20 * 1024 * 1024;
const readReceipts = (env.PHOTON_READ_RECEIPTS || "true").trim().toLowerCase() !== "false";
const URL_IN_TEXT = /https?:\/\/[^\s)'"<>]+/i;
const DM_GUID = /^any;-;(\+\d{6,})$/;
const PHONE = /^\+\d{6,}$/;
const KEEP = 2048;

if (!env.PHOTON_PROJECT_ID || !env.PHOTON_PROJECT_SECRET || token.length === 0) {
  console.error("photon-sidecar: PHOTON_PROJECT_ID, PHOTON_PROJECT_SECRET and PHOTON_SIDECAR_TOKEN are required");
  process.exit(2);
}

let sdk;
let imessage;
try {
  sdk = await import("spectrum-ts");
  ({ imessage } = await import("spectrum-ts/providers/imessage"));
} catch (error) {
  console.error(`photon-sidecar: spectrum-ts is not installed (npm ci in this folder): ${error?.message || error}`);
  process.exit(3);
}

let app;
try {
  app = await sdk.Spectrum({
    projectId: env.PHOTON_PROJECT_ID,
    projectSecret: env.PHOTON_PROJECT_SECRET,
    providers: [imessage.config()],
    options: { flattenGroups: true },
    telemetry: /^(1|true|yes|on)$/i.test((env.PHOTON_TELEMETRY || "").trim()),
  });
} catch (error) {
  // Exit 78 (EX_CONFIG) when Photon refused the project itself: starting again cannot help.
  const refused = [401, 403, 404, 422].includes(error?.status);
  console.error(`photon-sidecar: Photon ${refused ? "refused the project credentials" : "is unreachable"}: ` +
                `${error?.status ?? ""} ${error?.code ?? ""} ${error?.message || error}`.trim());
  process.exit(refused ? 78 : 1);
}

const stream = { state: "starting", lastIssue: null };
const spaces = new Map();
const messages = new Map();
const reactions = new Map();

function remember(map, key, value) {
  if (!key) return;
  map.delete(key);
  map.set(key, value);
  if (map.size > KEEP) map.delete(map.keys().next().value);
}

function phoneOf(spaceId) {
  if (typeof spaceId !== "string") return null;
  if (PHONE.test(spaceId)) return spaceId;
  return spaceId.match(DM_GUID)?.[1] ?? null;
}

// --- in: the SDK's message stream to the one reader --------------------------------------------

let reader = null;
let waiting = [];

function attach(res) {
  if (reader && reader !== res) reader.end();
  reader = res;
  for (const wake of waiting.splice(0)) wake();
}

async function deliver(line) {
  for (;;) {
    if (!reader) await new Promise((wake) => waiting.push(wake));
    const res = reader;
    try {
      if (!res.write(`${line}\n`)) await once(res, "drain");
      return;
    } catch {
      if (reader === res) reader = null;
    }
  }
}

function quoted(target) {
  const content = target?.content;
  const first = content?.type === "group"
    ? (content.items || []).map((item) => item?.content).find((c) => c?.type === "text" || c?.type === "richlink")
    : content;
  const text = first?.type === "text" ? first.text : first?.type === "richlink" ? first.url : null;
  return typeof text === "string" && text ? text.slice(0, 2000) : null;
}

async function binary(content) {
  const out = { type: content.type, id: content.id ?? null, name: content.name ?? null,
                mimeType: content.mimeType ?? null, size: typeof content.size === "number" ? content.size : null };
  if (content.type === "voice" && typeof content.duration === "number") out.duration = content.duration;
  if ((out.size ?? 0) > inlineCap || typeof content.read !== "function") return out;
  try {
    const bytes = await content.read();
    if (bytes && bytes.length <= inlineCap) {
      out.data = Buffer.from(bytes).toString("base64");
      out.encoding = "base64";
    }
  } catch (error) {
    console.error(`photon-sidecar: could not read ${out.name ?? out.id}: ${error?.message || error}`);
  }
  return out;
}

async function content(value) {
  if (!value || typeof value !== "object") return { type: "unknown" };
  const target = value.target;
  switch (value.type) {
    case "text":
      return { type: "text", text: value.text || "" };
    case "richlink":
      return { type: "richlink", url: value.url || "",
               ...(typeof value.title === "string" ? { title: value.title } : {}),
               ...(typeof value.summary === "string" ? { summary: value.summary } : {}) };
    case "attachment":
    case "voice":
      return binary(value);
    case "group":
      return { type: "group", items: await Promise.all((value.items || []).map(async (item) => ({
        id: item?.id ?? null, content: await content(item?.content) }))) };
    case "read":
      return { type: "read", targetMessageId: target?.id ?? null, targetDirection: target?.direction ?? null };
    case "reaction":
      return { type: "reaction", emoji: value.emoji || "", targetMessageId: target?.id ?? null,
               targetDirection: target?.direction ?? null, targetText: quoted(target) };
    case "reply":
      return { type: "reply", content: await content(value.content), targetMessageId: target?.id ?? null,
               targetDirection: target?.direction ?? null, targetText: quoted(target) };
    case "poll_option":
      return { type: "poll_option", title: value.option?.title ?? value.title ?? "", selected: value.selected !== false };
    default:
      return { type: value.type || "unknown" };
  }
}

async function event(space, message) {
  const own = message.space || {};
  const stamp = message.timestamp;
  return {
    messageId: message.id ?? null,
    space: { id: space.id ?? own.id ?? null, type: space.type ?? own.type ?? "dm", phone: space.phone ?? own.phone ?? null },
    sender: { id: message.sender?.id ?? null },
    content: await content(message.content),
    timestamp: stamp instanceof Date ? stamp.toISOString() : stamp ? String(stamp) : null,
  };
}

(async () => {
  let wait = 1000;
  for (;;) {
    try {
      for await (const [space, message] of app.messages) {
        stream.state = "healthy";
        wait = 1000;
        if (!message || (message.direction && message.direction !== "inbound")) continue;
        for (const id of [space?.id, message.space?.id]) {
          remember(spaces, id, space);
          remember(spaces, phoneOf(id), space);
        }
        remember(messages, message.id, message);
        await deliver(JSON.stringify(await event(space, message)));
        if (readReceipts && message.content?.type !== "read" && typeof message.read === "function") {
          message.read().catch((error) => console.error(`photon-sidecar: read receipt failed: ${error?.message}`));
        }
      }
      stream.lastIssue = "the message stream ended";
    } catch (error) {
      stream.lastIssue = String(error?.message || error);
      console.error(`photon-sidecar: the message stream failed, subscribing again: ${stream.lastIssue}`);
    }
    stream.state = "recovering";
    await new Promise((done) => setTimeout(done, wait * (1 + Math.random() * 0.2)));
    wait = Math.min(wait * 2, 30000);
  }
})();

// --- out: the gateway's calls -------------------------------------------------------------------

async function space(spaceId) {
  const known = spaces.get(spaceId);
  if (known) return known;
  const im = imessage(app);
  const phone = phoneOf(spaceId);
  let found = null;
  if (phone) found = await im.space.create(phone).catch(() => null);
  if (!found) found = await im.space.get(spaceId).catch(() => null);
  if (!found) throw new Error(`unable to resolve space id ${spaceId}`);
  remember(spaces, spaceId, found);
  remember(spaces, phone, found);
  return found;
}

function classify(error) {
  const text = String(error?.message || error).toLowerCase();
  if (text.includes("target not allowed")) return ["target_not_allowed", false];
  if (/unauthori[sz]ed|forbidden|permission|\b40[13]\b|invalid token|project secret|unable to resolve space/.test(text)) {
    return ["auth_or_config", false];
  }
  if (/timeout|timed out|econnreset|econnrefused|socket hang up|fetch failed|unavailable|upstream connect|reset reason|overflow|temporarily|\b429\b/.test(text)) {
    return ["upstream_transient", true];
  }
  return ["sidecar_internal", false];
}

function answer(res, status, body) {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
}

async function body(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const raw = Buffer.concat(chunks).toString("utf-8");
  return raw ? JSON.parse(raw) : {};
}

const routes = {
  "/healthz": async () => ({ stream: { ...stream, ok: stream.state !== "degraded" } }),
  "/send": async ({ spaceId, text, format = "text" }) => {
    if (!spaceId || typeof text !== "string") throw new RangeError("spaceId and text are required");
    // The markdown builder turns on data detection, which the iMessage API refuses for raw URLs.
    const markdown = format === "markdown" && !URL_IN_TEXT.test(text);
    const sent = await (await space(spaceId)).send(markdown ? sdk.markdown(text) : sdk.text(text));
    return { messageId: sent?.id ?? null };
  },
  "/send-richlink": async ({ spaceId, url }) => {
    if (!spaceId || !/^https?:\/\//i.test(String(url || "").trim())) throw new RangeError("spaceId and http(s) url are required");
    const sent = await (await space(spaceId)).send(sdk.richlink(url.trim()));
    return { messageId: sent?.id ?? null };
  },
  "/send-attachment": async ({ spaceId, path, name, mimeType, caption, kind }) => {
    if (!spaceId || typeof path !== "string" || !path) throw new RangeError("spaceId and path are required");
    const target = await space(spaceId);
    const options = { ...(name ? { name } : {}), ...(mimeType ? { mimeType } : {}) };
    const build = kind === "voice" ? sdk.voice : sdk.attachment;
    const sent = await target.send(build(path, Object.keys(options).length ? options : undefined));
    if (typeof caption === "string" && caption) {
      // iMessage shows a caption as its own bubble, after the file.
      await target.send(sdk.text(caption)).catch((error) => console.error(`photon-sidecar: caption failed: ${error?.message}`));
    }
    return { messageId: sent?.id ?? null };
  },
  "/react": async ({ spaceId, messageId, emoji }) => {
    if (!spaceId || !messageId || !emoji) throw new RangeError("spaceId, messageId and emoji are required");
    const target = messages.get(messageId) ?? (await (await space(spaceId)).getMessage(messageId));
    const handle = target ? await target.react(emoji) : null;
    if (!handle) throw new RangeError("message not found or reactions not supported");
    remember(reactions, `${spaceId}\u0000${messageId}`, handle);
    return { reactionId: handle.id ?? null };
  },
  "/unreact": async ({ spaceId, messageId }) => {
    const key = `${spaceId}\u0000${messageId}`;
    const handle = reactions.get(key);
    if (!handle) throw new RangeError("no tracked reaction for message");
    await handle.unsend();
    reactions.delete(key);
    return {};
  },
  "/typing": async ({ spaceId, state = "start" }) => {
    if (!spaceId || (state !== "start" && state !== "stop")) throw new RangeError("spaceId and state start|stop are required");
    await (await space(spaceId)).send(sdk.typing(state));
    return {};
  },
};

const server = http.createServer(async (req, res) => {
  const given = Buffer.from(String(req.headers["x-hermes-sidecar-token"] || ""));
  if (given.length !== token.length || !crypto.timingSafeEqual(given, token)) {
    return answer(res, 401, { ok: false, error: "unauthorized" });
  }
  if (req.method === "GET" && req.url === "/inbound") {
    res.writeHead(200, { "Content-Type": "application/x-ndjson", "Cache-Control": "no-store" });
    attach(res);
    const beat = setInterval(() => res.write("\n"), 25000);
    req.on("close", () => {
      clearInterval(beat);
      if (reader === res) reader = null;
    });
    return;
  }
  if (req.method === "POST" && req.url === "/shutdown") {
    answer(res, 200, { ok: true });
    setTimeout(() => stop("/shutdown"), 50);
    return;
  }
  const route = req.method === "POST" ? routes[req.url] : undefined;
  if (!route) return answer(res, 404, { ok: false, error: "not found" });
  try {
    return answer(res, 200, { ok: true, ...(await route(await body(req))) });
  } catch (error) {
    if (error instanceof RangeError || error instanceof SyntaxError) {
      return answer(res, 400, { ok: false, error: error.message });
    }
    console.error(`photon-sidecar: ${req.url} failed: ${error?.stack || error}`);
    const [errorClass, retryable] = classify(error);
    return answer(res, 500, { ok: false, error: "internal sidecar error", error_class: errorClass, retryable });
  }
});

server.listen(port, bind, () => console.error(`photon-sidecar: listening on ${bind}:${port}`));

let stopping = false;
async function stop(why) {
  if (stopping) return;
  stopping = true;
  console.error(`photon-sidecar: stopping (${why})`);
  await Promise.race([app.stop().catch(() => {}), new Promise((done) => setTimeout(done, 3000))]);
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(1), 500).unref();
}

process.on("SIGINT", () => stop("SIGINT"));
process.on("SIGTERM", () => stop("SIGTERM"));
process.on("unhandledRejection", (reason) => console.error(`photon-sidecar: unhandled: ${reason?.stack || reason}`));
if (env.PHOTON_SIDECAR_WATCH_STDIN === "1") {
  process.stdin.resume();
  process.stdin.on("end", () => stop("the gateway closed stdin"));
  process.stdin.on("error", () => stop("the gateway's stdin failed"));
}
