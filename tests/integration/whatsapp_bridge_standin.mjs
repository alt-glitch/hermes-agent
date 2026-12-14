// A stand-in for scripts/whatsapp-bridge/bridge.js: the same command line, the same HTTP routes and
// shapes (`main`'s bridge.js and bridge_helpers.js), and no WhatsApp behind it. The test drives it
// through `/_standin/*` routes, which need no token:
//   POST /_standin/inbound  {event}          queue a bridge event for the next GET /messages
//   GET  /_standin/calls                     every request the adapter made: {method, path, body, authorized}
//   POST /_standin/fail     {path, status, body, times}   answer the next `times` calls of `path` so
//   GET  /_standin/env                       the environment it was started with (names and values)
// The calls are also written to `standin-calls.json` in the session dir after each one, so a test can read
// what the adapter sent after the adapter has stopped the bridge.
// A file `standin-exit` in the session dir makes it exit at once with the number it holds.
import { createServer } from 'node:http';
import { createHmac } from 'node:crypto';
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
const arg = (name, fallback) => {
  const at = args.indexOf(`--${name}`);
  return at !== -1 && args[at + 1] ? args[at + 1] : fallback;
};
const PORT = parseInt(arg('port', '3000'), 10);
const SESSION = arg('session', '');
const MODE = arg('mode', 'self-chat');
const TOKEN = process.env.HERMES_WHATSAPP_BRIDGE_TOKEN || '';

const exitFile = path.join(SESSION, 'standin-exit');
if (existsSync(exitFile)) {
  console.error('stand-in told to exit');
  process.exit(parseInt(readFileSync(exitFile, 'utf8'), 10));
}
if (!TOKEN) {
  console.error('HERMES_WHATSAPP_BRIDGE_TOKEN is required; start the bridge through `hermes gateway`.');
  process.exit(1);
}

const queue = [];
const calls = [];
const failures = [];
let sent = 0;

function reply(res, status, value) {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(value));
}

function scripted(route) {
  const at = failures.findIndex((f) => f.path === route && f.times > 0);
  if (at === -1) return null;
  failures[at].times -= 1;
  return failures[at];
}

async function body(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const text = Buffer.concat(chunks).toString('utf8');
  return text ? JSON.parse(text) : null;
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  const route = url.pathname;
  const data = await body(req);
  if (route === '/_standin/inbound') {
    queue.push(data);
    return reply(res, 200, { queued: queue.length });
  }
  if (route === '/_standin/calls') return reply(res, 200, calls);
  if (route === '/_standin/env') return reply(res, 200, process.env);
  if (route === '/_standin/fail') {
    failures.push(data);
    return reply(res, 200, { ok: true });
  }
  if (route === '/auth-proof') {
    const challenge = req.headers['x-hermes-bridge-challenge'];
    if (!challenge) return reply(res, 400, { error: 'Missing bridge challenge' });
    return reply(res, 200, { authProof: createHmac('sha256', TOKEN).update(String(challenge)).digest('hex') });
  }
  const authorized = req.headers.authorization === `Bearer ${TOKEN}`;
  calls.push({ method: req.method, path: route, body: data, authorized });
  if (SESSION) {
    // Whole or not at all: the adapter may kill the bridge mid-write (main does right after a media send).
    const file = path.join(SESSION, 'standin-calls.json');
    writeFileSync(`${file}.part`, JSON.stringify(calls));
    renameSync(`${file}.part`, file);
  }
  if (!authorized) return reply(res, 401, { error: 'Unauthorized' });
  const failure = scripted(route);
  if (failure) return reply(res, failure.status, failure.body);
  switch (route) {
    case '/health':
      return reply(res, 200, {
        status: 'connected', healthy: true, decrypt: { state: 'ok' }, queueLength: queue.length,
        uptime: process.uptime(), session: path.resolve(SESSION), mode: MODE,
        capabilities: { outboundMentions: true },
      });
    case '/messages': {
      const batch = queue.splice(0, queue.length);
      batch.push({ event: 'session_health', state: 'ok', failedMessages: 0, hint: '' });
      return reply(res, 200, batch);
    }
    case '/send':
    case '/send-media':
      sent += 1;
      return reply(res, 200, { success: true, messageId: `3EB0SENT${sent}`, messageIds: [`3EB0SENT${sent}`] });
    case '/edit':
      return reply(res, 200, { success: true, messageIds: [] });
    case '/typing':
    case '/read':
      return reply(res, 200, { success: true });
    default:
      return reply(res, 404, { error: `no route ${route}` });
  }
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`stand-in bridge listening on port ${PORT} (mode: ${MODE}), session ${SESSION}`);
});
server.on('error', (err) => {
  console.error(`FATAL: ${err.message}`);
  process.exit(1);
});
