'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../apps/web/node_modules/typescript');
const src = fs.readFileSync(path.join(__dirname, '../apps/harmony/entry/src/main/ets/pages/RadarPage.ets'), 'utf8');
const methods = 'sourceCovers coverCandidates imgUrl pickCover coverKey coverFailCb coverErrCb recoverCover markCoverFailed replaceCoverItems reconcileCovers spareCover coverOkCb coverBusy retryCover';
const body = methods.split(' ').map(name => src.match(new RegExp('^  private (?:async )?' + name + '\\([^]*?\\n  \\}', 'm'))[0]).join('\n');
const code = ts.transpileModule('class Page {\n' + body + '\n}', { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
const next = () => new Promise(resolve => setImmediate(resolve));
const link = i => '/api/v1/media/proxy?b=test&exp=' + i + '&sig=sample-' + i;
const item = i => ({ number: 'fixture', actor_name: 'sample', cover: link(i), stills: [] });
function fixture() {
  const calls = [];
  const httpPost = (url, token, body) => new Promise(done => calls.push({ body,
    reply: (...links) => done(JSON.stringify({ ok: true, cover_alternatives: links })) }));
  const store = { I: { imgPlain: s => s, isSessionCurrent: session => session === 1, user: 'https://fixture.invalid' } };
  const page = new Function('Store', 'httpPost', code + '\nreturn new Page()')(store, httpPost);
  Object.assign(page, { items: [], noiseItems: [], failedCovers: [], boundSession: 1, pageActive: true,
    coverTrials: new Map(), recovering: new Map(), activeCoverVersions: new Set(), nextCoverRevision: 0, failedIndex: new Set(), attemptedSources: new Map(),
    coverRecoveryTried: [], coverRecoveryGen: 0, recoveredCovers: new Map(), coverRecoveryRev: 0 });
  const refresh = (it, noise = []) => { page.replaceCoverItems([it], noise); page.reconcileCovers(); };
  return { calls, page, refresh };
}

test('Same signatures survive polling, renewed cover retries exactly once, late response cannot satisfy new generation', async () => {
  const { page, calls, refresh } = fixture();
  const old = item(1);
  refresh(old);
  page.previewItem = old;
  const fail = page.coverErrCb(old.cover, old);
  fail(); fail();
  assert.equal(calls.length, 1);
  const same = item(1);
  refresh(same);
  assert.equal(same.coverRevision, old.coverRevision);
  assert.equal(page.pickCover(same), '');
  page.coverErrCb(same.cover, same)();
  assert.equal(calls.length, 1);
  const current = item(2);
  refresh(current);
  assert.notEqual(old.coverRevision, current.coverRevision);
  assert.equal(page.previewItem.cover, current.cover);
  assert.equal(page.pickCover(current), link(2));
  fail();
  assert.equal(page.failedIndex.size, 0);
  page.coverErrCb(current.cover, current)();
  assert.equal(calls.length, 2);
  calls[0].reply(link(101));
  await next();
  assert.equal(page.pickCover(current), '');
  calls[1].reply(current.cover, 'https://untrusted.invalid/', link(102));
  await next();
  assert.equal(page.pickCover(current), link(102));
  page.coverErrCb(link(102), current)();
  assert.equal(page.pickCover(current), '');
  assert.equal(calls.length, 2);
  const changed = { ...item(2), stills: [link(3)] };
  refresh(changed);
  assert.equal(page.pickCover(changed), link(3));
  assert.notEqual(current.coverRevision, changed.coverRevision);
  page.coverErrCb(link(3), changed)();
  assert.equal(calls.length, 3);
  calls[2].reply();
  await next();
  assert.equal(page.pickCover(changed), '');
  assert.equal((src.match(/r[in]-[^$]*.*\$\{it\.coverRevision\}/g) || []).length, 2);
});

test('Large all-broken wall uses constant-time membership, without dropping old failures or leaking detached sources', () => {
  const { page } = fixture();
  const wall = Array.from({ length: 1186 }, (_, i) => ({ ...item(i), number: 'item-' + i }));
  page.replaceCoverItems(wall.slice(0, 980), wall.slice(980));
  for (const i of wall) page.markCoverFailed(i.cover);
  assert.equal(page.failedIndex.size, wall.length);
  let checks = 0;
  const has = page.failedIndex.has.bind(page.failedIndex);
  page.failedIndex.has = url => { ++checks; return has(url); };
  page.failedCovers.indexOf = () => assert.fail('scanned the whole failure list');
  for (const i of wall) assert.equal(page.pickCover(i), '');
  assert.equal(checks, wall.length);
  page.replaceCoverItems([], wall.slice(0, 1));
  page.reconcileCovers();
  assert.deepEqual(page.failedCovers, [link(0)]);
  assert.deepEqual([...page.failedIndex], [link(0)]);
});

test('Recovery stays bounded when old transfers finish after eviction and re-entry', async () => {
  const { page, calls } = fixture();
  const wall = Array.from({ length: 129 }, (_, i) => ({ ...item(i), number: 'work-' + i }));
  page.replaceCoverItems(wall, []);
  for (const record of wall) page.coverErrCb(record.cover, record)();
  assert.equal(calls.length, 129);
  assert.equal(page.attemptedSources.size, 128);
  page.coverErrCb(wall[0].cover, wall[0])();
  assert.equal(calls.length, 130);
  assert.equal(page.coverRecoveryTried.length, 128);
  calls[0].reply(link(400));
  await next();
  assert.equal(page.pickCover(wall[0]), '');
  calls[129].reply(link(401));
  for (const call of calls.slice(1, 129)) call.reply();
  await next();
  assert.equal(page.pickCover(wall[0]), link(401));
  page.replaceCoverItems([], []);
  page.reconcileCovers();
  assert.equal(page.failedIndex.size + page.recoveredCovers.size + page.attemptedSources.size, 0);
});

test('A good cover needs only one image; after primary failure a distinct spare can win', async () => {
  const { page, calls, refresh } = fixture();
  const card = { ...item(1), stills: [link(1), link(2), link(2), link(3), link(4)] };
  refresh(card);
  const ok = page.coverOkCb(card), fail = page.coverFailCb(card);
  assert.equal(page.pickCover(card), link(1));
  assert.equal(page.spareCover(card), '');
  fail(link(1));
  assert.equal(page.pickCover(card), link(2));
  assert.equal(page.spareCover(card), link(3));
  ok(link(3));
  fail(link(2));
  assert.equal(page.pickCover(card), link(3));
  assert.equal(page.spareCover(card), '');
  assert.equal(calls.length, 0);
  const changed = { ...item(5), stills: [link(6)] };
  refresh(changed);
  assert.equal(page.coverTrials.size, 0);
  ok(link(2)); fail(link(5));
  assert.equal(page.pickCover(changed), link(5));
});

test('Explicit retry overlaps one recovery with all eleven original sources in bounded pairs', async () => {
  const { page, calls, refresh } = fixture();
  const card = { ...item(0), stills: Array.from({length: 10}, (_,i) => link(i+1)) };
  const other = { ...card, number: 'other' };
  refresh(card, [other]);
  const fail = page.coverFailCb(card);
  const oldOk = page.coverOkCb(card);
  for (let i = 0; i < 11; ++i) fail(link(i));
  assert.equal(page.coverBusy(card), true);
  page.retryCover(card);
  assert.equal(calls.length, 1);
  calls[0].reply(); await next();
  assert.equal(page.coverBusy(card), false);
  page.retryCover(card);
  page.retryCover(card);
  assert.equal(calls.length, 2);
  assert.equal(page.coverBusy(card), true);
  fail(link(0)); oldOk(link(1));
  assert.equal(page.pickCover(card), link(0));
  assert.equal(page.pickCover(other), '');
  const steps = [];
  const currentFail = page.coverFailCb(card);
  while (page.pickCover(card) && steps.length < 8) {
    const pair = [page.pickCover(card), page.spareCover(card)].filter(Boolean);
    steps.push(pair);
    pair.forEach(currentFail);
  }
  assert.deepEqual(steps.flat(), Array.from({length: 11}, (_,i) => link(i)));
  assert.equal(steps.length, 6);
  assert.equal(page.pickCover(card), '');
  assert.equal(calls.length, 2);
  calls[1].reply(link(12));
  await next();
  assert.equal(page.pickCover(card), link(12));
  assert.equal(page.coverBusy(card), false);
});

test('A second retry, a renewed signature and a page exit discard previous recovery and callbacks', async () => {
  const { page, calls, refresh } = fixture();
  const card = item(1);
  refresh(card);
  page.coverFailCb(card)(link(1));
  calls[0].reply();
  await next();
  page.retryCover(card);
  const current = page.coverFailCb(card);
  current(link(1));
  const newer = item(2);
  refresh(newer);
  assert.equal(page.coverBusy(newer), false);
  page.coverFailCb(newer)(link(2));
  assert.equal(calls.length, 3);
  calls[1].reply(link(3));
  await next();
  assert.equal(page.coverBusy(newer), true);
  assert.equal(page.pickCover(newer), '');
  page.pageActive = false;
  calls[2].reply(link(4));
  current(link(2));
  await next();
  assert.equal(page.coverBusy(newer), false);
  assert.equal(page.pickCover(newer), '');
  page.retryCover(newer);
  assert.equal(calls.length, 3);
});

test('Decoder waits for a real image and ignores failures after the source changed or left view', () => {
  const component = src.match(/struct RadarCoverImage \{([^]*?)\n  build\(\)/)[1].replace(/@Prop |@State /g, '');
  const compiled = ts.transpileModule('class Cover {\n' + component + '\n}', { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
  const cover = new Function(compiled + '\nreturn new Cover()')();
  const seen = [];
  Object.assign(cover, { src: link(0), spare: link(1), mounted: true,
    onOk: url => seen.push(['ok',url]), onFail: url => seen.push(['error',url]) });
  const first = cover.okCb(link(0)), second = cover.okCb(link(1));
  first({loadingStatus:0,width:100,height:50});
  first();
  assert.deepEqual(seen, []);
  const decode = {loadingStatus:1,width:100,height:50};
  second(decode);
  first({...decode,width:0});
  assert.deepEqual(seen, [['ok',link(1)],['error',link(0)]]);
  const oldError = cover.errCb(link(0));
  cover.src = link(3);
  oldError(); first(decode);
  cover.mounted = false;
  second(decode);
  cover.mounted = true;
  cover.gen++;
  second(decode);
  const currentError = cover.errCb(link(3));
  cover.aboutToDisappear();
  currentError();
  assert.equal(seen.length,2);
  assert.equal((src.match(/RadarCoverImage\(\{ src: this\.pickCover/g) || []).length,2);
  assert.equal((src.match(/onComplete\(this\.okCb/g) || []).length,2);
});

test('Fresh alternatives preempt broken URLs but all explicit retry sources remain available', async () => {
  const { page, calls, refresh } = fixture();
  const card = { ...item(0), stills: [link(1),link(2)] };
  refresh(card);
  const fail = page.coverFailCb(card);
  [link(0),link(1),link(2)].forEach(fail);
  calls[0].reply(link(3));
  await next();
  fail(link(3));
  page.retryCover(card);
  calls[1].reply('https://bad.invalid/1',link(4));
  await next();
  assert.equal(page.pickCover(card),link(4));
  const retryFail = page.coverFailCb(card);
  retryFail(link(4));
  for (let i=0; i<4; i++) {
    assert.equal(page.pickCover(card),link(i));
    retryFail(link(i));
  }
  assert.equal(page.pickCover(card),'');
  assert.equal(calls.length,2);
});
