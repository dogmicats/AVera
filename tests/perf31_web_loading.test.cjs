'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const ts = require('../apps/web/node_modules/typescript');

function harness(request = () => { throw new Error('unexpected recovery'); }) {
  const input = fs.readFileSync(path.join(__dirname, '../apps/web/src/pages/RadarPage.tsx'), 'utf8');
  const component = input.slice(input.indexOf('const RADAR_COVER_FAIL_TTL_MS'), input.indexOf('const canChoose ='));
  let state, scope = 'local';
  const useState = init => {
    if (!state) state = init();
    return [state, update => { state = typeof update === 'function' ? update(state) : update; }];
  };
  const js = ts.transpileModule(component, { fileName: 'Card.tsx',
    compilerOptions: { target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React } }).outputText;
  const refs = [], effects = [];
  let refIndex, effectIndex;
  const effect = (work, keys) => {
    const index = effectIndex++;
    const prev = effects[index];
    if (prev && prev.keys.length === keys.length && prev.keys.every((v, i) => v === keys[i])) return;
    prev?.cleanup?.();
    effects[index] = { keys, cleanup: work() };
  };
  const React = { useRef: init => refs[refIndex++] ??= { current: init }, createElement: (type, props, ...children) => ({ type, props, children }) };
  const render = new Function('useState', 'React', 'transport', 'useEffect', 'useApp', 'getAccountSessionKey',
    'isReviewArtworkPath', 'ReviewArtwork', 'QueuedImage', js + '\nreturn RadarCover')(
    useState, React, { request, resolveMediaUrl: url => url }, effect, () => ({ authUser: {} }), () => scope,
    s => s.startsWith('/api/v1/pool/art/'), 'private', 'img');
  const view = (item, full = false, onRetry) => {
    refIndex = effectIndex = 0;
    const tree = render({ item, full, onRetry });
    const [placeholder, frame] = tree.children;
    return { retry: placeholder?.children?.find(x => x?.type === 'button')?.props?.onClick, message: placeholder?.children?.[0], image: frame?.children[0].props, key: frame?.props.key };
  };
  view.remount = (next = scope) => {
    effects.forEach(e => e.cleanup?.());
    refs.length = effects.length = 0;
    state = undefined;
    scope = next;
  };
  return view;
}

test('Radar keeps the exact signed URL, tries all unique work images, then retries just once', () => {
  const view = harness();
  const item = { number: 'A', cover: '/primary?sig=fake', cover_alternatives: ['/thumb', '/thumb'],
    stills: ['', '/thumb', '/first', '/second', '/third'] };
  const first = view(item);
  for (const src of [item.cover, '/thumb', '/first', '/second', '/third']) {
    const { image } = view(item);
    assert.equal(image.src, src);
    assert.equal(image.loading, 'lazy');
    image.onError();
    image.onError();
  }
  const retry = view(item, true);
  assert.equal(retry.image.loading, 'eager');
  assert.equal(retry.image.src, item.cover);
  assert.notEqual(retry.key, first.key);
  retry.image.onLoad({ currentTarget: { naturalWidth: 0 } });
  assert.equal(view(item).message, '图片暂时无法加载');
  const other = { number: 'B', cover: item.cover };
  assert.equal(view(other).image.src, item.cover);
  retry.image.onError();
  assert.equal(view(other).image.src, item.cover);
  assert.equal(view({ number: 'C' }).message, '暂无封面');
});

test('Radar recovery after exhausting existing art cannot replace another item or load an external path', async () => {
  const requests = [];
  const view = harness((path, opts) => new Promise(resolve => requests.push({ resolve, opts, path })));
  const item = { number: 'A', cover: '/primary', actor_name: 'fixture' };
  const recover = () => {
    view(item).image.onError();
    view(item).image.onError();
    assert.equal(view(item).message, '封面加载中…');
  };
  recover();
  assert.equal(requests[0].path, '/api/user/radar/cover-recovery');
  const res = { ok: true, cover_alternatives: ['https://other.invalid/', '/api/v1/media/proxy?b=sample'] };
  const other = { ...item, number: 'B' };
  view(other);
  assert.ok(requests[0].opts.signal.aborted);
  requests[0].resolve(res);
  await Promise.resolve();
  assert.equal(view(other).image.src, item.cover);
  recover();
  requests[1].resolve(res);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(view(item).image.src, res.cover_alternatives[1]);
  view(item).image.onError();
  assert.equal(view(item).message, '图片暂时无法加载');
  assert.equal(requests.length, 2);
});

test('Same-origin opt-in transmits only numeric timing for a previous request; ordinary sessions stay quiet', async () => {
  const input = fs.readFileSync(path.join(__dirname, '../apps/web/src/adapters/transport.ts'), 'utf8');
  const fn = input.match(/^  async request<T>\([^]*?\n  \}/m)[0];
  const source = ts.transpileModule('class Transport {\n' + fn + '\n}', {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const location = new URL('https://fixture.invalid/app/');
  const window = { location, setTimeout, clearTimeout };
  let time = 100, size = 0;
  const performance = {
    now: () => time,
    setResourceTimingBufferSize: n => { size = n; },
    getEntriesByType: () => [{ name: location.origin + '/private', initiatorType: 'img', requestStart: time - 99, responseEnd: time - 91 }],
    getEntriesByName: () => [{ initiatorType: 'fetch', fetchStart: time - 98, nextHopProtocol: 'http/1.1',
      domainLookupStart: time - 97, domainLookupEnd: time - 94, connectStart: time - 93, connectEnd: time - 84,
      requestStart: time - 80, responseStart: time - 12, responseEnd: time - 3 }],
  };
  const calls = [];
  const fetch = async (url, options) => {
    calls.push(options);
    time += 100;
    return { ok: true, status: 200, url, json: async () => ({ ok: true }),
      headers: new Headers({ 'content-type': 'application/json', 'x-avera-sample': '1700000000000' }) };
  };
  const make = new Function('isTauriRuntime', 'fetch', 'window', 'performance', source + '\nreturn new Transport()');
  const adapter = make(() => false, fetch, window, performance);
  Object.assign(adapter, { measureQueue: [], cfg: { mode: 'proxy' }, buildApiUrl: path => new URL(path, location).href });
  const read = () => calls.at(-1).headers.get('X-AVera-Measure');
  await adapter.request('/api/user/item/22');
  assert.equal(read(), null);
  assert.equal(size, 0);
  location.search = '?averaMeasure=1';
  await adapter.request('/api/user/browse?q=private');
  assert.equal(read(), '1');
  assert.equal(calls.at(-1).priority, 'high');
  assert.equal(size, 4096);
  await adapter.request('https://other.invalid/');
  assert.equal(read(), null);
  await adapter.request('/api/user/browse', { method: 'POST', body: '{}' });
  assert.equal(read(), null);
  await adapter.request('/api/user/item/42');
  assert.equal(read(), '1;1700000000000,18,68,9,3');
  assert.equal(calls.at(-1).headers.get('X-AVera-Phases'), '1700000000000,1,3,1,9,4,1,1,0,0,0,1');
  location.search = '';
  await adapter.request('/api/user/home');
  assert.equal(read(), null);
  assert.equal(calls.at(-1).headers.get('X-AVera-Phases'), null);
});

test('Preview skips known failed art, retains deliberate retry and is isolated per login', async () => {
  let calls = 0;
  const view = harness(async () => { calls++; return { ok: true, cover_alternatives: [] }; });
  const item = { actor_name: 'fixture', number: 'A', cover: '/broken', stills: ['/also-broken'] };
  for (let i = 0; i < 3; i++) view(item).image.onError();
  assert.equal(view(item).message, '封面加载中…');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(view(item).message, '图片暂时无法加载');
  view.remount();
  const preview = view(item, true);
  assert.equal(preview.image, undefined);
  assert.equal(calls, 1);
  view.remount('other-login');
  assert.equal(view(item, true).image.src, item.cover);
  view.remount('local');
  view(item, true).retry({ stopPropagation() {} });
  assert.equal(view(item, true).image.src, item.cover);
});

test('Recovered cover remains reachable in a fresh preview and missing input only checks on open', async () => {
  let calls = 0;
  const extra = '/api/v1/media/proxy?b=alt';
  const view = harness(async () => { calls++; return { ok: true, cover_alternatives: [extra] }; });
  const item = { actor_name: 'fixture', number: 'A', cover: '/broken' };
  const flush = () => new Promise(resolve => setImmediate(resolve));
  view(item).image.onError();
  view(item).image.onError();
  view(item);
  await flush();
  assert.equal(view(item).image.src, extra);
  view.remount();
  assert.equal(view(item, true).message, '封面加载中…');
  await flush();
  assert.equal(view(item, true).image.src, extra);
  const missing = { actor_name: 'fixture', number: 'B' };
  view.remount();
  assert.equal(view(missing).message, '暂无封面');
  assert.equal(calls, 2);
  view.remount();
  view(missing, true);
  await flush();
  assert.equal(view(missing, true).image.src, extra);
});

test('Radar recovery limits outgoing work and cancels queued work before dispatch', async () => {
  const input = fs.readFileSync(path.join(__dirname, '../apps/web/src/pages/RadarPage.tsx'), 'utf8');
  const source = input.slice(input.indexOf('const RADAR_COVER_FAIL_TTL_MS'), input.indexOf('function findGoodRadarCoverIndex'));
  const js = ts.transpileModule(source, {compilerOptions: { target: ts.ScriptTarget.ES2022 }}).outputText;
  const jobs = [];
  const send = new Function('transport', js + '\nreturn requestRadarCoverRecovery')({
    request: path => new Promise(resolve => jobs.push({ path, resolve }))
  });
  const controls = Array.from({length:4}, () => new AbortController());
  const calls = controls.map((ac, i) => send(ac.signal, String(i)));
  assert.deepEqual(jobs.map(x => x.path), ['0', '1']);
  controls[2].abort();
  await assert.rejects(calls[2], {name:'AbortError'});
  jobs[0].resolve(0);
  assert.equal(await calls[0], 0);
  assert.deepEqual(jobs.map(x => x.path), ['0', '1', '3']);
  jobs[1].resolve(1); jobs[2].resolve(3);
  assert.deepEqual(await Promise.all([calls[1],calls[3]]), [1,3]);
});

test('Radar list remount skips dead art while a fresh signature or a fresh login can load', async () => {
  let calls = 0;
  const view = harness(async () => { calls++; return { ok: true, cover_alternatives: [] }; });
  const item = {number:'A', actor_name:'actor', cover:'/missing', stills:['/second']};
  view(item).image.onError();
  view.remount();
  assert.equal(view(item).image.src, '/second');
  view(item).image.onError();
  assert.equal(view(item).image.src, '/missing');
  view(item).image.onError();
  assert.equal(view(item).message, '封面加载中…');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(view(item).message, '图片暂时无法加载');
  view.remount();
  assert.equal(view(item).image, undefined);
  assert.equal(calls, 1);
  assert.equal(view({...item, cover:'/new-signature'}).image.src, '/new-signature');
  view.remount('fresh');
  assert.equal(view(item).image.src, '/missing');
});

test('Radar retries failed preview stills only after the public cover recovers', () => {
  const view = harness();
  const item = { number: 'A', cover: '/cover', stills: ['/second'] };
  let calls = 0;
  const preview = () => view(item, true, () => calls++);
  for (let i = 0; i < 2; i++) preview().image.onError();
  preview().retry({ stopPropagation() {} });
  assert.equal(calls, 0);
  preview().image.onError();
  assert.equal(calls, 0);
  preview().image.onLoad({ currentTarget: { naturalWidth: 20 } });
  preview().image.onLoad({ currentTarget: { naturalWidth: 20 } });
  assert.equal(calls, 1);
});
