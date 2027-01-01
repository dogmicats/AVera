'use strict';
// Real Store, HTTP lifecycle and page-session modules. Stub only native and
// peripheral services. Resolve requests manually so order is deterministic.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../apps/web/node_modules/typescript');
const tick = () => new Promise(resolve => setImmediate(resolve));

function fixture(token = 'fixture') {
  const queue = [], trace = [];
  let session = 0;
  const nop = () => {};
  const mocks = {
    '@kit.ArkTS': { util: { generateRandomUUID: () => String(++session) } },
    '@kit.NetworkKit': { http: {
      RequestMethod: { GET: 'GET' }, HttpDataType: { STRING: 0 },
      createHttp() {
        const pending = { destroyed: false };
        return {
          request(url, opts) {
            return new Promise(resolve => {
              pending.path = new URL(url).pathname;
              pending.timeout = opts.readTimeout;
              pending.hasAuth = Boolean(opts.header.Authorization);
              pending.reply = (body, code = 200) => resolve({
                responseCode: code, result: typeof body === 'string' ? body : JSON.stringify(body),
              });
              queue.push(pending);
            });
          },
          destroy() { pending.destroyed = true; },
        };
      },
    } },
    './Downloader': { Downloader: { syncScope: nop } },
    './AppConfig': { AppConfig: { applyCapabilities: () => trace.push('capabilities') } },
    './Tonight': { Tonight: { reset: nop } },
    './ExperienceFocus': { ExperienceFocus: {
      bindSessionProvider: nop, resetSession: nop, syncSession: nop,
      onSessionReady: () => trace.push('ready'),
    } },
  };
  const storage = { setOrCreate(key, value) {
    if (key === 'averaUserName' && value) trace.push(value);
  } };
  for (const name of ['PageCache', 'ImgCache', 'Http', 'Store']) {
    const src = fs.readFileSync(path.join(__dirname, '../apps/harmony/entry/src/main/ets/common', name + '.ets'), 'utf8');
    const out = ts.transpileModule(src, {
      fileName: name + '.ts',
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    }).outputText;
    const target = {};
    new Function('exports', 'require', 'AppStorage', out)(target, id => mocks[id] ?? {}, storage);
    mocks['./' + name] = target;
  }
  const store = mocks['./Store'].Store.I;
  Object.assign(store, {
    ensureVaultReady: async () => {}, prefString: () => '', prefSetString: nop, token,
    serverId: 'fixture', lanUser: 'https://lan.invalid', user: 'https://lan.invalid',
    wanUser: 'https://wan.invalid', lanAmane: '', wanAmane: '',
  });
  return { store, trace, queue, pages: mocks['./PageCache'] };
}

const me = { username: 'first', user_id: 9, role: 'viewer', allowed_library_ids: ['a'] };

test('Capability and account requests start together and publish in order before config', async () => {
  const { store, trace, queue } = fixture();
  const result = store.loadConfig();
  await tick();
  assert.deepEqual(queue.map(r => r.path), ['/api/v1/capabilities', '/api/v1/auth/me']);
  queue[1].reply(me);
  await tick();
  assert.deepEqual(trace, []);
  assert.equal(queue.length, 2);
  queue[0].reply({});
  await tick();
  assert.deepEqual(trace, ['capabilities', 'first']);
  assert.deepEqual(store.me.allowed_library_ids, ['a']);
  assert.equal(queue[2].path, '/api/user/config');
  assert.equal(store.ready, false);
  queue[2].reply({ libraries: ['current'] });
  await result;
  assert.deepEqual(trace, ['capabilities', 'first', 'ready']);
  assert.deepEqual(store.libraries, ['current']);
  assert.ok(queue.every(r => r.destroyed && r.timeout === 25000 && r.hasAuth));
});

test('Legacy service accepts absent optional routes, malformed responses and no login', async () => {
  const f = fixture('');
  const guest = f.store.loadConfig();
  await tick();
  assert.equal(f.queue.length, 1);
  f.queue[0].reply({}, 404);
  await tick();
  assert.equal(f.queue[1].path, '/api/user/config');
  f.queue[1].reply({});
  await guest;
  assert.deepEqual(f.trace, ['ready']);
  assert.ok(f.queue.every(r => !r.hasAuth));
  for (const operation of ['capabilities', 'account']) {
    const { queue, trace, store } = fixture();
    const done = store.loadConfig();
    await tick();
    queue[0].reply(operation === 'capabilities' ? 'broken' : {});
    queue[1].reply(me, operation === 'account' ? 404 : 200);
    await tick();
    queue[2].reply({});
    await done;
    assert.deepEqual(trace, [operation === 'capabilities' ? 'first' : 'capabilities', 'ready']);
  }
});

test('Mandatory 401 remains visible while old responses cannot replace a new login or endpoint', async () => {
  const current = fixture();
  const denied = current.store.loadConfig();
  await tick();
  current.queue[0].reply({}, 404);
  current.queue[1].reply({}, 401);
  await tick();
  current.queue[2].reply({}, 401);
  await assert.rejects(denied, { code: 401 });
  assert.equal(current.store.ready, false);

  const rotating = fixture();
  const oldConfig = rotating.store.loadConfig();
  await tick();
  rotating.queue[0].reply({});
  rotating.queue[1].reply(me);
  await tick();
  rotating.store.replaceAccountSession('second');
  rotating.queue[2].reply({}, 401);
  await assert.rejects(oldConfig, { code: -2 });
  assert.equal(rotating.store.me, undefined);
  assert.equal(rotating.store.ready, false);

  for (const transition of ['logout', 'switch', 'server', 'route', 'page']) {
    const { queue, trace, store, pages } = fixture();
    const old = store.loadConfig();
    await tick();
    queue[1].reply(me);
    await tick();
    if (transition === 'page') pages.bindPageSession('replacement');
    if (transition === 'server') store.serverId = 'second';
    if (transition === 'route') { store.useWan(); store.useLan(); }
    if (transition === 'logout') store.replaceAccountSession('');
    if (transition === 'switch') store.replaceAccountSession('second');
    queue[0].reply({}, 401);
    await assert.rejects(old, { code: -2 });
    assert.equal(store.me, undefined);
    assert.equal(store.ready, false);
    assert.equal(queue.length, 2);
    assert.deepEqual(trace, []);
    assert.ok(queue.every(r => r.destroyed));
  }
});

test('Verified cold boot overlaps both required reads but publishes in the original order', async () => {
  for (const favFirst of [true, false]) {
    const { store, queue } = fixture();
    const loading = store.loadConfig(true);
    await tick();
    queue[0].reply({});
    queue[1].reply(me);
    await tick();
    assert.deepEqual(queue.slice(2).map(r => r.path), ['/api/user/config', '/api/user/favorites/ids']);
    const config = () => queue[2].reply({ libraries: ['active'] });
    const favorites = () => queue[3].reply({ ids: [9, 10, 9] });
    (favFirst ? favorites : config)();
    await tick();
    assert.equal(store.ready, !favFirst);
    assert.deepEqual([...store.favIds], []);
    (favFirst ? config : favorites)();
    await loading;
    assert.deepEqual([...store.favIds], [9, 10]);
    assert.ok(queue.every(r => r.hasAuth && r.destroyed && r.timeout === 25000));
  }
});

test('Cold favorites cannot beat a failed config, a server switch, or a revoked account', async () => {
  for (const outcome of ['both-fail', 'expired', 'switch', 'route', 'reconnect', 'guest', 'legacy']) {
    const { store, queue } = fixture(outcome === 'guest' ? '' : 'fixture');
    store.ready = outcome === 'reconnect';
    const loading = store.loadConfig(true);
    await tick();
    queue[0].reply({});
    if (outcome !== 'guest') queue[1].reply(me, outcome === 'legacy' ? 404 : 200);
    await tick();
    const config = queue.find(r => r.path === '/api/user/config');
    if (['reconnect', 'guest', 'legacy'].includes(outcome)) {
      assert.equal(queue.at(-1), config);
      config.reply({});
      await tick();
      assert.equal(queue.at(-1).path, '/api/user/favorites/ids');
      queue.at(-1).reply({ ids: [5] });
      await loading;
      assert.deepEqual([...store.favIds], [5]);
      continue;
    }
    queue[3].reply({ ids: [77] }, outcome === 'both-fail' || outcome === 'expired' ? 403 : 200);
    await tick();
    if (outcome === 'switch') store.replaceAccountSession('other');
    if (outcome === 'route') { store.useWan(); store.useLan(); }
    config.reply({}, outcome === 'both-fail' ? 401 : 200);
    await assert.rejects(loading, { code: outcome === 'both-fail' ? 401 : outcome === 'expired' ? 403 : -2 });
    assert.equal(store.favIds.size, 0);
  }
});
