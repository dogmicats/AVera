'use strict';
// Real ArkTS modules with controlled NetworkKit completions and private in-memory files.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../apps/web/node_modules/typescript');
const tick = () => new Promise(resolve => setImmediate(resolve));
const origin = 'https://fixture.invalid';
const media = i => origin + '/api/v1/media/proxy?asset=' + i;
const jpeg = () => new Uint8Array([255, 216, 255, ...Array(61).fill(0)]).buffer;

function fixture() {
  const files = new Map();
  const reads = [], fills = [];
  let id = 0;
  const timers = new Map();
  const nop = () => {};
  const io = {
    OpenMode: {}, accessSync: file => files.has(file), mkdirSync: nop,
    openSync: file => ({ fd: file }), closeSync: nop, unlinkSync: file => files.delete(file),
    listFileSync: () => [], readTextSync: file => files.get(file),
    writeSync: (fd, value) => files.set(fd, value),
  };
  const mocks = {
    '@kit.CoreFileKit': { fileIo: io },
    '@kit.NetworkKit': { http: {
      RequestMethod: { GET: 'GET', POST: 'POST' }, HttpDataType: { STRING: 0, ARRAY_BUFFER: 1 },
      createHttp() {
        const job = { destroyed: 0 };
        return {
          request(url, opts) {
            const pending = opts.expectDataType === 1 ? fills : reads;
            return new Promise((resolve, reject) => {
              Object.assign(job, { url, opts, fail: () => reject({ code: 7, message: 'unavailable' }),
                reply: (result = '{}', responseCode = 200) => resolve({ responseCode, result }) });
              pending.push(job);
            });
          },
          destroy() { job.destroyed++; },
        };
      },
    } },
    '@kit.ArkTS': { util: { generateRandomUUID: () => String(++id) } },
    './Downloader': { Downloader: { syncScope: nop } },
    './AppConfig': { AppConfig: { DEFAULT_AMANE: '', DEFAULT_USER: '' } },
    './Tonight': { Tonight: { reset: nop } },
    './ExperienceFocus': { ExperienceFocus: { bindSessionProvider: nop, resetSession: nop, syncSession: nop } },
  };
  for (const name of ['PageCache', 'ImgCache', 'Http', 'Store']) {
    const src = fs.readFileSync(path.join(__dirname, '../apps/harmony/entry/src/main/ets/common', name + '.ets'), 'utf8');
    const out = ts.transpileModule(src, {
      fileName: name + '.ts', compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    }).outputText;
    const target = {};
    new Function('exports', 'require', 'setTimeout', 'clearTimeout', 'AppStorage', 'console', out)(
      target, key => mocks[key] ?? {}, (fn, ms) => { timers.set(++id, { fn, ms }); return id; },
      n => timers.delete(n), { setOrCreate: nop }, { info: nop, error: nop });
    mocks['./' + name] = target;
  }
  const store = mocks['./Store'].Store.I;
  Object.assign(store, { user: origin, lanUser: origin, wanUser: 'https://wan.invalid',
    prefString: () => '', prefSetString: nop, ready: true, token: 'fixture' });
  const images = mocks['./ImgCache'], pages = mocks['./PageCache'];
  pages.cacheInit({ filesDir: '/fixture' });
  pages.bindPageSession('initial');
  images.imgCacheInit({ filesDir: '/fixture' });
  function runTimers(ms = 120) {
    for (const [n, job] of Array.from(timers)) {
      if (job.ms <= ms) { timers.delete(n); job.fn(); }
    }
  }
  return { store, http: mocks['./Http'], pages, images, files, timers, fills, reads, runTimers };
}

test('Cold home, browse, actor, gallery and radar page reads run together before optional disk traffic', async () => {
  const { store, http, images, fills, reads, runTimers } = fixture();
  const paths = [
    '/api/user/home?stage=first', '/api/user/home', '/api/user/browse?offset=0', '/api/user/actors',
    '/api/user/actors/5', '/api/user/actors/5/media?limit=10', '/api/user/cast/find?search=test',
    '/api/user/suggest?q=test', '/api/user/radar?compact=1', '/api/v1/radar/catalogue?offset=40',
    '/api/v1/radar/shelf?offset=0', '/api/v1/groups?include_previews=false',
    '/api/v1/filter/facets', '/api/user/visual-channels?include_hidden=1',
  ];
  assert.equal(store.img(media(0)), media(0)); // A pending 120 ms pump cannot bypass a new read.
  const requests = paths.map(route => http.httpGet(origin + route, 'fixture'));
  for (const route of ['/api/v1/gallery/browse', '/api/v1/gallery/actors']) {
    requests.push(http.httpPost(origin + route, 'fixture', '{}', 15000));
  }
  for (let i = 0; i < 120; ++i) assert.equal(store.img(media(i)), media(i));
  assert.equal(reads.length, requests.length);
  assert.ok(reads.every((r, i) => r.opts.connectTimeout === 8000 && r.opts.priority === 2 &&
    !r.opts.usingCache && r.opts.readTimeout === (i < paths.length ? 25000 : 15000)));
  runTimers();
  assert.equal(fills.length, 0);
  reads.slice(1).reverse().forEach(r => r.reply());
  await tick();
  runTimers();
  assert.equal(fills.length, 0);
  reads[0].reply();
  await Promise.all(requests);
  runTimers();
  assert.equal(fills.length, 2);
  assert.ok(fills.every(r => !r.opts.header && r.opts.readTimeout === 25000 && !r.opts.usingCache));
  const first = fills[0];
  const read = http.httpGet(origin + '/api/user/browse', 'fixture');
  first.reply(jpeg());
  fills[1].reply(jpeg());
  await tick();
  runTimers();
  assert.equal(fills.length, 2);
  assert.equal(images.imgCacheCount(), 2);
  assert.match(store.img(first.url), /^file:\/\//);
  reads.at(-1).fail();
  await assert.rejects(read, { code: -1 });
  runTimers();
  assert.equal(fills.length, 4);
  assert.ok(reads.every(r => r.destroyed === 1));
});

test('Clear, logout and endpoint changes cancel queued and active work even if a native response arrives late', async () => {
  for (const change of ['clear', 'logout', 'route']) {
    const { store, images, fills, runTimers, files } = fixture();
    for (let i = 0; i < 4; ++i) store.img(media(i));
    runTimers();
    const old = fills.slice();
    assert.equal(old.length, 2);
    if (change === 'clear') images.imgCacheClear();
    if (change === 'logout') store.replaceAccountSession('');
    if (change === 'route') { store.useWan(); store.useLan(); }
    assert.ok(old.every(r => r.destroyed === 1));
    runTimers();
    assert.equal(fills.length, 2);
    store.img(media(0));
    runTimers();
    assert.equal(fills.length, 3);
    old[0].reply(jpeg());
    old[1].fail();
    await tick();
    store.img(media(0));
    runTimers();
    assert.equal(fills.length, 3); // late completion cannot remove a new pending job for this URL
    assert.equal(images.imgCacheCount(), 0);
    assert.equal([...files.values()].filter(v => v instanceof ArrayBuffer).length, 0);
    fills[2].reply(jpeg());
    await tick();
    runTimers(1500);
    assert.equal(images.imgCacheCount(), 1);
    assert.equal(images.imgCacheBytes(), 64);
    assert.equal(images.imgCacheFetched(), 1);
    assert.equal(JSON.parse(files.get('/fixture/img-cache/index.json')).items.length, 1);
    assert.ok(fills.every(r => r.destroyed === 1));
  }
});

test('Old calls cannot release a new session pause, cache clear retains foreground ownership and 403 releases it', async () => {
  const { store, http, reads, fills, images, runTimers } = fixture();
  const old = http.httpGet(origin + '/api/user/radar', 'fixture');
  store.replaceAccountSession('next');
  const current = http.httpGet(origin + '/api/user/home', 'next');
  images.imgCacheClear();
  store.img(media(1));
  reads[0].reply();
  await assert.rejects(old, { code: -2 });
  runTimers();
  assert.equal(fills.length, 0);
  reads[1].reply('', 403);
  await assert.rejects(current, { code: 403 });
  runTimers();
  assert.equal(fills.length, 1);
});

test('Non-page requests do not pause image persistence and unrelated write calls retain default priority', async () => {
  const { store, http, reads, fills, runTimers } = fixture();
  const other = [http.httpPost(origin + '/api/user/radar/sync', 'fixture', '{}', 90000),
    http.httpGet(origin + '/api/v1/health?target=/api/user/home', 'fixture')];
  store.img(media(1));
  runTimers();
  assert.equal(fills.length, 1);
  assert.ok(reads.every(r => r.opts.priority === undefined));
  reads.forEach(r => r.reply());
  await Promise.all(other);
});

test('A login between GET completion and the cache writer cannot persist the previous account response', async () => {
  const { store, http, pages, reads, runTimers } = fixture();
  const url = origin + '/api/v1/filter/facets';
  const result = http.httpGetCached(url, 'fixture');
  reads[0].reply('previous account');
  await Promise.resolve(); // NetworkKit result is consumed by call()
  await Promise.resolve(); // httpGet() has checked the previous session
  store.replaceAccountSession('next');
  await assert.rejects(result, { code: -2 });
  runTimers();
  assert.equal(pages.cacheRead(url), undefined);
});
