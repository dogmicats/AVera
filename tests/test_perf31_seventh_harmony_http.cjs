'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../apps/web/node_modules/typescript');
const origin = 'https://fixture.invalid';
function setup() {
  let session = 'fixture', clock = 1000, reset;
  const calls = [];
  const mocks = {
    './PageCache': { pageSession: () => session, cacheClear: () => {}, onPageSessionChange: cb => { reset = cb; } },
    './ImgCache': { imgCacheBeginPageRead: () => 1, imgCacheEndPageRead: () => {} },
    '@kit.NetworkKit': { http: { RequestMethod: { GET: 'GET', POST: 'POST', PUT: 'PUT' },
      HttpDataType: { STRING: 1 }, createHttp: () => ({
        request: (url, opts) => new Promise(resolve => calls.push({ url, opts,
          done: (result = 'ok', responseCode = 200) => resolve({ result, responseCode }) })),
        destroy() {}
      }) } }
  };
  const src = fs.readFileSync(path.join(__dirname, '../apps/harmony/entry/src/main/ets/common/Http.ets'), 'utf8');
  const out = ts.transpileModule(src, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } });
  const api = {};
  new Function('exports', 'require', 'Date', out.outputText)(api, key => mocks[key] || {}, { now: () => clock });
  return { api, calls, next: () => { session += 'x'; reset(); }, advance: () => { clock += 500; } };
}

test('Simultaneous native opens share only an exact, still running read, including a wall POST', async () => {
  const { api, calls } = setup();
  const open = () => [
    ...['/api/user/home?stage=first', '/api/user/actors/1', '/api/user/actors/1/media?offset=0',
      '/api/user/plot-tags?featured=1&limit=120', '/api/user/plot-tags/5/media?page=1',
      '/api/v1/filter/facets'].map(route => api.httpGet(origin + route, 'a')),
    api.httpPost(origin + '/api/v1/gallery/browse', 'a', '{"view":"outfit","limit":36}', 15000)
  ];
  const first = open(), second = open();
  assert.equal(calls.length, 7);
  calls.forEach((job, i) => {
    assert.equal(job.opts.priority, 2);
    assert.equal(job.opts.readTimeout, i === 6 ? 15000 : 25000);
    assert.equal(job.opts.usingCache, false);
    job.done(String(i));
  });
  assert.deepEqual(await Promise.all(first), await Promise.all(second));
  const after = open();
  assert.equal(calls.length, 14);
  calls.slice(7).forEach(job => job.done());
  await Promise.all(after);
});

test('Profile and shelf rapid opens share only identical queries, and UI counts outrank optional image copies', async () => {
  const { api, calls } = setup();
  const routes = ['/api/user/stats', '/api/user/tier/snapshots?limit=1',
    '/api/v1/ai/analyzed?limit=36&offset=0&story_only=1', '/api/v1/ai/analyzed?limit=36&offset=36&story_only=1',
    '/api/v1/ai/analyzed?limit=36&offset=0&exclude_story=1', '/api/user/ai/config'];
  const pending = routes.concat(routes).map(path => api.httpGet(origin + path, 'a'));
  assert.equal(calls.length, routes.length);
  calls.forEach((job, i) => {
    if (i < routes.length - 1) assert.equal(job.opts.priority, 2);
    job.done(String(i));
  });
  const values = await Promise.all(pending);
  assert.deepEqual(values.slice(0, routes.length), values.slice(routes.length));
});

test('Exceptions fan out, retries and different users are independent, stale completion cannot erase replacement', async () => {
  const { api, calls, next, advance } = setup();
  const get = (token = 'a') => api.httpGet(origin + '/api/user/actors/1', token);
  const errors = Promise.allSettled([get(), get()]);
  calls[0].done('denied', 403);
  assert.deepEqual((await errors).map(v => v.reason.code), [403, 403]);
  const old = Promise.allSettled([get(), get('b')]);
  next();
  const live = get();
  assert.equal(calls.length, 4);
  calls[1].done(); calls[2].done();
  assert.deepEqual((await old).map(v => v.reason.code), [-2, -2]);
  const dup = get();
  assert.equal(calls.length, 4);
  advance();
  const replacement = get();
  calls[3].done('old');
  assert.deepEqual(await Promise.all([live, dup]), ['old', 'old']);
  const current = get();
  assert.equal(calls.length, 5);
  calls[4].done('new');
  assert.deepEqual(await Promise.all([replacement, current]), ['new', 'new']);
});

test('Writes fence reads on both sides, full and forced refresh bypass, parameters and timeouts stay independent', async () => {
  const { api, calls } = setup();
  const read = () => api.httpGet(origin + '/api/user/actors/1', 'a');
  const a = read(), write = api.httpPost(origin + '/api/user/actors/1/favorite', 'a', '{}'), b = read();
  assert.equal(calls.length, 3);
  calls[1].done(); await write;
  const c = read();
  api.dropPageCache();
  const others = [a,b,c,read(),api.httpGet(origin + '/api/user/actors/1', 'a', 15000)];
  for (const route of ['/api/user/home', '/api/user/home?fresh=1&stage=first', '/api/user/actors/1/media?sort=random']) {
    others.push(api.httpGet(origin + route, 'a'), api.httpGet(origin + route, 'a'));
  }
  for (const n of [12,36]) others.push(api.httpPost(origin + '/api/v1/gallery/browse', 'a', JSON.stringify({ limit: n })));
  assert.equal(calls.length, others.length + 1);
  calls.forEach(job => job.done());
  await Promise.all(others);
});
