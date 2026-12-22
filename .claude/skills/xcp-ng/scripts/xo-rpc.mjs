// Minimal Xen Orchestra JSON-RPC client (WebSocket at $XO_URL/api/), for the few things
// the REST API does not cover. Called by xo-cloud-config; not meant to be run directly.
//   XO_URL=.. XO_TOKEN=.. node xo-rpc.mjs <method> < params.json
// Signs in with the same authentication token as the REST wrapper (from the environment,
// never argv), calls one method and prints its result as JSON.
import { readFileSync } from 'node:fs';

const [method] = process.argv.slice(2);
const { XO_URL, XO_TOKEN } = process.env;
if (!method || !XO_URL || !XO_TOKEN) {
  console.error('usage: XO_URL=.. XO_TOKEN=.. node xo-rpc.mjs <method> < params.json');
  process.exit(2);
}
if (typeof WebSocket !== 'function') {
  console.error(`Node ${process.version} has no built-in WebSocket; Node 22 or later is needed.`);
  process.exit(2);
}
const input = readFileSync(0, 'utf8').trim();
const params = input ? JSON.parse(input) : {};

const fail = (msg) => { console.error(msg); process.exit(1); };
const timer = setTimeout(() => fail('XO JSON-RPC: no answer within 20 s'), 20_000);

const ws = new WebSocket(XO_URL.replace(/^http/, 'ws').replace(/\/$/, '') + '/api/');
let nextId = 0;
const pending = new Map();
const call = (m, p) => new Promise((resolve, reject) => {
  const id = ++nextId;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ jsonrpc: '2.0', id, method: m, params: p }));
});

ws.onmessage = (event) => {
  const msg = JSON.parse(event.data);
  const p = pending.get(msg.id);
  if (!p) return; // notifications (object updates) are ignored
  pending.delete(msg.id);
  if (msg.error) p.reject(msg.error); else p.resolve(msg.result);
};
ws.onerror = (event) => fail(`XO JSON-RPC: WebSocket error ${event.message ?? ''}`);
ws.onopen = async () => {
  try {
    await call('session.signInWithToken', { token: XO_TOKEN });
    const result = await call(method, params);
    process.stdout.write(JSON.stringify(result ?? null) + '\n');
    clearTimeout(timer);
    ws.close();
  } catch (err) {
    // XO errors carry code/message/data; none of them echo the token.
    fail(`XO JSON-RPC ${method}: ${JSON.stringify({ code: err.code, message: err.message, data: err.data })}`);
  }
};
