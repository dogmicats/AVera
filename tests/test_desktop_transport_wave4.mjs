import assert from 'node:assert/strict';
import { test } from 'node:test';
import { build } from '../apps/web/node_modules/esbuild/lib/main.js';

const bundle = await build({
  entryPoints: ['apps/web/src/adapters/transport.ts'],
  bundle: true, format: 'esm', platform: 'node', write: false,
  tsconfig: 'apps/web/tsconfig.json',
});
let serial = 0;
function makeStorage() {
  const values = new Map();
  return { getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value), removeItem: (key) => values.delete(key) };
}
async function makeTransport(invoke, storage = makeStorage()) {
  globalThis.localStorage = storage;
  globalThis.window = { __TAURI_INTERNALS__: { invoke }, setTimeout, clearTimeout };
  const url = `data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].text).toString('base64')}#${serial++}`;
  return (await import(url)).transport;
}

test('switching servers clears bearer before the next native request', async () => {
  let stored = '';
  const requests = [];
  const transport = await makeTransport(async (cmd, args) => {
    if (cmd === 'avera_keyring_set') { stored = args.token; return true; }
    if (cmd === 'avera_keyring_delete') { stored = ''; return true; }
    if (cmd === 'avera_keyring_get') return stored;
    if (cmd === 'avera_http_request') {
      requests.push(args.payload);
      return { ok: true, status: 200, headers: {}, body: '{}' };
    }
    return null;
  });
  transport.setConfig({ serverBase: 'http://server-a', serverId: 'a' });
  transport.setConfig({ token: 'test-session' });
  await transport.hydrateKeyring();
  transport.setConfig({ serverBase: 'http://server-b', serverId: 'b' });
  await transport.request('/api/v1/auth/me');
  assert.equal(requests[0].url, 'http://server-b/api/v1/auth/me');
  assert.equal(requests[0].headers.authorization, undefined);
  await transport.clearSession();
  assert.equal(stored, '');
});

test('delayed keyring reads cannot restore a prior server session', async () => {
  let release;
  let started;
  const reading = new Promise((resolve) => { started = resolve; });
  const transport = await makeTransport(async (cmd) => {
    if (cmd === 'avera_keyring_get') {
      started();
      return new Promise((resolve) => { release = resolve; });
    }
    return true;
  });
  const hydration = transport.hydrateKeyring();
  await reading;
  transport.setConfig({ serverBase: 'http://server-b', serverId: 'b' });
  release('old-session');
  await hydration;
  assert.equal(transport.getConfig().token, '');
  transport.setConfig({ token: 'new-session' });
  transport.setConfig({ serverBase: 'http://server-b-new', serverId: 'b' });
  assert.equal(transport.getConfig().token, '');
  await transport.clearSession();
});

test('discovery of the same server at a new address preserves the session', async () => {
  const transport = await makeTransport(async (cmd) => {
    if (cmd === 'avera_http_request') return { ok: false, status: 0, headers: {}, error: 'offline' };
    if (cmd === 'avera_lan_discover') return [{ server_id: 'a', url: 'http://server-a-new' }];
    return true;
  });
  transport.setConfig({ serverBase: 'http://server-a', serverId: 'a' });
  transport.setConfig({ token: 'same-server-session' });
  assert.equal(await transport.probeBestRoute(), 'http://server-a-new');
  assert.equal(transport.getConfig().token, 'same-server-session');
  await transport.clearSession();
});

test('a failed keyring deletion cannot restore the old token after restart', async () => {
  const storage = makeStorage();
  let saved = '';
  const invoke = async (cmd, args) => {
    if (cmd === 'avera_keyring_set') { saved = args.token; return true; }
    if (cmd === 'avera_keyring_delete') return false;
    if (cmd === 'avera_keyring_get') return saved;
    return null;
  };
  const first = await makeTransport(invoke, storage);
  first.setConfig({ serverBase: 'http://server-a', serverId: 'a' });
  first.setConfig({ token: 'old-session' });
  await first.hydrateKeyring();
  first.setConfig({ serverBase: 'http://server-b', serverId: 'b' });
  await first.clearSession();
  assert.equal(saved, 'old-session');
  const reopened = await makeTransport(invoke, storage);
  assert.equal(await reopened.hydrateKeyring(), '');
});
