'use strict';

// Run the actual page methods with independently resolvable requests. The ArkUI
// layout and native image pipeline still require a HarmonyOS device.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../../web/node_modules/typescript');

function readPage(name, methods, mocks) {
  const input = fs.readFileSync(path.join(__dirname, '../entry/src/main/ets/', name + '.ets'), 'utf8');
  const body = methods.split(' ').map(name => {
    const m = input.match(new RegExp('^  (?:private )?(?:async )?' + name + '\\([^]*?\\n  \\}', 'm'));
    assert.ok(m, 'missing method ' + name);
    return m[0];
  }).join('\n');
  const source = ts.transpileModule('class Page {\n' + body + '\n}', {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  return new Function(...Object.keys(mocks), source + '\nreturn new Page()')(...Object.values(mocks));
}

const tick = () => new Promise(resolve => setImmediate(resolve));
const emptyHome = () => ({ hero: [], rows: [], continue: [], libraries: [], banners: [], recommend: [] });
function fixture() {
  const requests = [], writes = [], cards = [];
  const state = { epoch: 1, filter: 'pyear_from=2020' };
  const request = (url, token, body, timeout) => new Promise((resolve, reject) => {
    requests.push({ url, body, timeout, send: data => resolve(JSON.stringify(data)), fail: () => reject(new Error('offline')) });
  });
  const mocks = {
    Store: { I: { ready: true, user: 'https://fixture.invalid', token: 'fake-token', captureSession: () => ({ accountEpoch: state.epoch }) } },
    pageSession: () => String(state.epoch), PoolParams: { query: () => state.filter },
    cacheRead: () => undefined, cachedBody: () => undefined, cacheReadStale: () => undefined,
    cachePut: (key, value) => writes.push([key, JSON.parse(value)]), HOME_BOOT_CACHE_KEY: 'boot',
    httpGet: request, httpPost: request, safeItems: list => list, safeDailyDecks: list => list,
    safeHome: wire => ({ ...emptyHome(), ...wire }), emptyHome, emptyReasons: () => ({}),
    console: { error() {}, info() {} },
  };
  return { requests, writes, cards, state, mocks };
}

function homeFixture() {
  const f = fixture();
  const page = readPage('pages/HomeTab',
    'homeScopeSig homeUrl homeStageFirstUrl isCurrentHomeReq hasHomeContent resetHomeStateForScopeSwitch parseHome applyFullHome hydrateBootCache load pullRefresh silentRefresh switchDailyCurate', f.mocks);
  Object.assign(page, {
    alive: true, home: emptyHome(), homeReqSeq: 0, homePartial: false, lastLoadAt: 0, lastSilentAt: 0, lastScopeSig: '',
    dailyCurateSeq: 0, lastDailyApplied: 0, bootSession: '', syncHeroItems() {}, refreshReasons() {}, buildLibCards() {},
    syncCard() { f.cards.push(this.home.hero[0]?.id); }, buildSections() {}, warmHero() {}, syncHomeHeroFocus() {},
  });
  return { ...f, page };
}

test('Native home paints the partial response without persisting it, then publishes only the complete reply', async () => {
  const { requests, page, writes, cards } = homeFixture();
  const loaded = page.load();
  assert.match(requests[0].url, /\?pyear_from=2020&stage=first$/);
  requests[0].send({ partial: true, hero: [{ id: 1 }] });
  await tick();
  assert.equal(page.home.hero[0].id, 1);
  assert.equal(page.loading, false);
  assert.equal(page.fullLoading, true);
  assert.equal(cards.length + writes.length, 0);
  assert.match(requests[1].url, /\?pyear_from=2020$/);
  requests[1].send({ hero: [{ id: 2 }] });
  await loaded;
  assert.equal(page.fullLoading, false);
  assert.deepEqual(cards, [2]);
  assert.deepEqual(writes.map(([_, body]) => body.hero[0].id), [2, 2]);
  assert.ok(!page.lastScopeSig.includes('fake-token'));
});

test('Legacy complete replies use one call, and a partial failure preserves the preview for a full retry', async () => {
  const old = homeFixture();
  const done = old.page.load();
  old.requests[0].send({ hero: [{ id: 9 }] });
  await done;
  assert.equal(old.requests.length, 1);
  assert.deepEqual(old.cards, [9]);

  const { page, requests, cards, writes } = homeFixture();
  const initial = page.load();
  requests[0].send({ partial: true, hero: [{ id: 6 }] });
  await tick();
  requests[1].fail();
  await initial;
  assert.equal(cards.length + writes.length, 0);
  assert.ok(page.fullLoadError && !page.loading && !page.fullLoading);
  assert.equal(page.home.hero[0].id, 6);
  const retried = page.load(true);
  assert.doesNotMatch(requests[2].url, /stage=/);
  requests[2].send({ hero: [{ id: 7 }] });
  await retried;
  assert.deepEqual(cards, [7]);
  assert.equal(page.fullLoadError, '');
});

test('A partial response with no displayable data never masquerades as an empty or complete home', async () => {
  const { page, requests, cards, writes } = homeFixture();
  const loaded = page.load();
  requests[0].send({ partial: true, hero: [] });
  await tick();
  assert.equal(page.loading, true);
  requests[1].send({ partial: true, hero: [] });
  await loaded;
  assert.ok(page.error && !page.loading);
  assert.equal(cards.length + writes.length, 0);
});

test('A new account, changed pool filter and pull refresh each fence out older responses', async () => {
  const { page, requests, cards, state } = homeFixture();
  const a = page.load();
  state.epoch++;
  const b = page.load();
  state.filter = 'ptag=x';
  const c = page.load();
  const d = page.pullRefresh();
  assert.match(requests[3].url, /\?ptag=x$/);
  requests[3].send({ hero: [{ id: 8 }] });
  requests[2].send({ hero: [{ id: 7 }] });
  requests[1].fail();
  requests[0].send({ hero: [{ id: 6 }] });
  await Promise.all([a, b, c, d]);
  assert.deepEqual(cards, [8]);
  assert.equal(page.home.hero[0].id, 8);
  assert.ok(!page.pulling && !page.error);
});

test('My content starts both independent counts and drops stale accounts and late errors', async () => {
  const jobs = [];
  let epoch = 1;
  const page = readPage('pages/MyContentPage', 'load loadTierCount aboutToDisappear', {
    Store: { I: { captureSession: () => epoch, isSessionCurrent: s => s === epoch } },
    httpGet: url => new Promise((resolve, reject) => jobs.push({ url, reply: data => resolve(JSON.stringify(data)), reject })),
    console: { info() {}, error() {} }
  });
  Object.assign(page, { statsSeq: 0, stats: {}, tierCount: -1 });
  const first = page.load();
  assert.equal(jobs.length, 2);
  assert.match(jobs[0].url, /tier\/snapshots\?limit=1/);
  assert.match(jobs[1].url, /user\/stats/);
  jobs[0].reply({ data: { total: 7 } });
  await tick();
  assert.equal(page.tierCount, 7);
  jobs[1].reply({ favorites: 9 });
  await first;
  const late = page.load();
  epoch++;
  jobs[2].reject(new Error('offline'));
  jobs[3].reply({ favorites: 10 });
  await late;
  assert.deepEqual([page.tierCount, page.stats.favorites], [7, 9]);
  const failed = page.load();
  jobs[4].reject(new Error('offline'));
  jobs[5].reply({ favorites: 0 });
  await failed;
  assert.deepEqual([page.tierCount, page.stats.favorites], [-1, 0]);
});

test('A slow silent refresh is shared across resumes and cannot block manual replacement', async () => {
  const { page, requests } = homeFixture();
  const silent = page.silentRefresh();
  page.lastSilentAt = 0;
  await page.silentRefresh();
  assert.equal(requests.length, 1);
  const manual = page.pullRefresh();
  assert.equal(requests.length, 2);
  requests[1].send({ hero: [{ id: 90 }] });
  requests[0].send({ hero: [{ id: 10 }] });
  await Promise.all([manual, silent]);
  assert.equal(page.home.hero[0].id, 90);
  assert.equal(page.silentFlight, 0);
});

test('An earlier silent refresh cannot replace a new recommendation batch', async () => {
  const { page, requests } = homeFixture();
  const silent = page.silentRefresh();
  const daily = page.switchDailyCurate('plot', 3);
  requests[1].send({ decks: [{ id: 'B' }], recommend: [{ id: 12 }] });
  await daily;
  requests[0].send({ hero: [{ id: 1 }], recommend: [{ id: 2 }] });
  await silent;
  assert.equal(page.home.recommend[0].id, 12);
  assert.equal(page.home.daily_decks[0].id, 'B');
});

test('Native library rejects old filters, pages and errors before publishing to UI or cache', async () => {
  const { requests, writes, mocks, state } = fixture();
  const grid = readPage('view/BrowseGrid', 'reload load loadMore browseSessionSig isBrowseCurrent reportHead pullDown', mocks);
  Object.assign(grid, { alive: true, listGen: 0, moreSeq: 0, keyword: 'a', buildUrl(n) { return this.keyword + n; } });
  grid.reload();
  grid.keyword = 'b';
  grid.reload();
  requests[1].send({ items: [{ id: 2 }], total: 5 });
  await tick();
  grid.loadMore();
  assert.equal(requests[2].url, 'b1');
  const latest = grid.pullDown();
  requests[0].fail();
  requests[2].send({ items: [{ id: 99 }], total: 5 });
  await tick();
  assert.ok(grid.loading && grid.pulling && !grid.error);
  requests[3].send({ items: [{ id: 5 }], total: 5 });
  await latest;
  grid.loadMore();
  state.epoch++;
  requests[4].send({ items: [{ id: 9 }], total: 5 });
  await tick();
  assert.deepEqual(grid.items, [{ id: 5 }]);
  assert.deepEqual(writes.map(([k, v]) => [k, v.items[0].id]), [['b0', 2], ['b0', 5]]);
});

function galleryFixture() {
  const f = fixture();
  const gallery = readPage('pages/VisualChannelsPage',
    'pageSessionSig loadLookbookCards loadLookbookActors loadChannels openChannel findSimilarByRef', f.mocks);
  Object.assign(gallery, { alive: true, lbView: 'outfit', lbCardsReqSeq: 0, lbActorsReqSeq: 0,
    channelsReqSeq: 0, stillsReqSeq: 0, lbSort: 'works', flash() {} });
  return { ...f, gallery };
}

test('Native gallery handles sections, photo URLs and real query terms independently of legacy channels', async () => {
  const { gallery, requests } = galleryFixture();
  const channels = gallery.loadChannels();
  const browsed = gallery.loadLookbookCards('outfit');
  const card = { id: 'pick-opaque', works: 5, photos: [{ url: '/photo' }], query: { groups: [['coat']] } };
  requests[1].send({ sections: [{ cards: [card] }] });
  await browsed;
  assert.equal(gallery.loading, true);
  assert.equal(gallery.lbCards[0].cover, '/photo');
  assert.equal(gallery.lbCards[0].count, 5);
  gallery.lbTermId = gallery.lbCards[0].term;
  const actors = gallery.loadLookbookActors(gallery.lbTermId, 'works');
  assert.deepEqual(JSON.parse(requests[2].body).query.groups, [['coat']]);
  requests[2].send({ ok: true, items: [{ name: 'fixture', works: 3, photo_count: 7 }] });
  await actors;
  assert.equal(gallery.lbActors[0].film_count, 3);
  requests[0].send({ ok: false, items: [] });
  await channels;
  assert.ok(gallery.channelsError && !gallery.loading);
});

test('Gallery distinguishes malformed data, network errors and valid empty lists, and fences late responses', async () => {
  const { gallery, requests } = galleryFixture();
  const old = gallery.loadLookbookCards('outfit');
  gallery.lbView = 'look';
  const current = gallery.loadLookbookCards('look');
  requests[1].send({ ok: false });
  await current;
  requests[0].send({ cards: [{ term: 'old' }] });
  await old;
  assert.ok(gallery.lbError && !gallery.lbLoading);
  assert.deepEqual(gallery.lbCards, []);
  const valid = gallery.loadLookbookCards('look');
  requests[2].send({ sections: [] });
  await valid;
  assert.equal(gallery.lbError, '');
  const channel = gallery.openChannel({ id: 2 });
  const similar = gallery.findSimilarByRef('image', '/synthetic', 2, '');
  requests[3].send({ items: [{ still_key: 'ignored' }] });
  await channel;
  assert.equal(gallery.stillsLoading, true);
  requests[4].fail();
  await similar;
  assert.ok(gallery.stillsError && !gallery.stillsLoading);
  assert.deepEqual(gallery.stills, []);
});

test('Native gallery starts only the requested presentation and probes onboarding once', () => {
  const ets = fs.readFileSync(path.join(__dirname, '../entry/src/main/ets/pages/VisualChannelsPage.ets'), 'utf8');
  const source = ets.slice(ets.indexOf('struct VisualChannelsPage {'));
  const pageMethods = ['aboutToAppear', 'onPageShow'].map(name =>
    source.match(new RegExp('^  ' + name + '\\([^]*?\\n  \\}', 'm'))[0]).join('\n');
  const js = ts.transpileModule('class Page {\n' + pageMethods + '\n}', {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  function start(params) {
    const called = [];
    const page = new Function('router', 'setPageFullScreen', 'getContext', js + '\nreturn new Page()')(
      { getParams: () => params }, () => {}, () => null);
    Object.assign(page, { galleryTimer: 1, initChannelId: 0, galleryMode: 'lookbook', lbTermId: '',
      loadLookbookCards() { called.push('wall'); }, loadLookbookActors() { called.push('actors'); },
      loadChannels() { called.push('channels'); }, openChannel(ch) { called.push(ch.id); },
      findSimilarByRef() { called.push('similar'); }, probeVisionOnboarding() { called.push('probe'); } });
    page.aboutToAppear(); page.onPageShow();
    return called;
  }
  assert.deepEqual(start({}), ['wall', 'probe']);
  assert.deepEqual(start({ termId: 't' }), ['actors', 'probe']);
  const back = readPage('pages/VisualChannelsPage', 'onBackPress ensureLookbookCardsLoaded', {});
  let pulls = 0;
  Object.assign(back, { galleryMode: 'lookbook', lbTermId: 't', lbActorsReqSeq: 1, lbLoading: false, lbError: '',
    lbCards: [], lbView: 'outfit', loadLookbookCards(view) { assert.equal(view, 'outfit'); this.lbLoading = true; pulls++; } });
  assert.equal(back.onBackPress(), true);
  back.ensureLookbookCardsLoaded();
  assert.equal(pulls, 1);
  assert.equal(back.lbTermId, '');
  back.lbLoading = false;
  back.lbCards = [{}];
  back.ensureLookbookCardsLoaded();
  assert.equal(pulls, 1);
  assert.deepEqual(start({ manage: true }), ['channels', 'probe']);
  assert.deepEqual(start({ channelId: 9 }), [9, 'channels', 'probe']);
  assert.deepEqual(start({ similarKey: 'item' }), ['similar', 'probe']);
});

test('Native radar resolves signed URLs, advances once per failure and ignores superseded sessions', () => {
  let current = true;
  const page = readPage('pages/RadarPage', 'imgUrl sourceCovers coverCandidates pickCover markCoverFailed coverFailCb coverErrCb', {
    Store: { I: { imgPlain: raw => 'https://fixture.invalid' + raw, isSessionCurrent: () => current } },
  });
  Object.assign(page, { boundSession: {}, failedCovers: [], failedIndex: new Set(), attemptedSources: new Map(), pageActive: true });
  const item = { cover: '/primary?sig=fake', cover_alternatives: ['/thumb', '/thumb'], stills: ['/still'] };
  for (const raw of ['/primary?sig=fake', '/thumb', '/still']) {
    const url = page.pickCover(item);
    assert.equal(url, 'https://fixture.invalid' + raw);
    const callback = page.coverErrCb(url);
    callback(); callback();
  }
  assert.equal(page.failedCovers.length, 3);
  for (let i = 0; i < 300; ++i) page.markCoverFailed('other-' + i);
  assert.equal(page.pickCover(item), '');
  const old = page.coverErrCb('https://fixture.invalid/next');
  current = false;
  old();
  assert.equal(page.pickCover({ cover: '/next' }), 'https://fixture.invalid/next');
});

test('A malformed optional home preview can recover through the original full path', async () => {
  const { page, requests } = homeFixture();
  const done = page.load();
  requests[0].send(null);
  await tick();
  assert.equal(requests.length, 2);
  assert.doesNotMatch(requests[1].url, /stage=/);
  requests[1].send({ hero: [{ id: 25 }] });
  await done;
  assert.equal(page.home.hero[0].id, 25);
  assert.equal(page.error, '');
});

test('A denied preview or lost connection does not replay requests', async () => {
  for (const code of [-1, -2, 401, 403]) {
    const f = fixture();
    let calls = 0;
    f.mocks.httpGet = async () => { calls++; throw Object.assign(new Error('rejected'), { code }); };
    const page = readPage('pages/HomeTab', 'homeScopeSig homeUrl homeStageFirstUrl isCurrentHomeReq hasHomeContent load', f.mocks);
    Object.assign(page, { alive: true, home: emptyHome(), homeReqSeq: 0, homePartial: false, lastLoadAt: 0,
      lastScopeSig: '', bootSession: '' });
    await page.load();
    assert.equal(calls, 1);
    assert.ok(page.error);
  }
});

test('Consecutive watchers share one first-page read; account, pull refresh and random reads never coalesce', async () => {
  const { requests, writes, mocks, state } = fixture();
  const page = readPage('view/BrowseGrid', 'reload load loadMore browseSessionSig isBrowseCurrent reportHead pullDown', mocks);
  Object.assign(page, { alive: true, listGen: 0, moreSeq: 0, sort: 'recent', keyword: 'same',
    buildUrl(n) { return 'https://fixture.invalid/browse?sort=' + this.sort + '&offset=' + n; } });
  page.reload(); page.reload();
  assert.equal(requests.length, 1);
  state.epoch++;
  page.reload();
  assert.equal(requests.length, 2);
  const refresh = page.pullDown();
  assert.equal(requests.length, 3);
  requests[0].send({ items: [{ id: 1 }] });
  requests[1].send({ items: [{ id: 2 }] });
  requests[2].send({ items: [{ id: 3 }] });
  await refresh;
  await tick();
  assert.deepEqual(page.items, [{ id: 3 }]);
  assert.equal(writes.length, 1);
  page.reload(); page.reload();
  assert.equal(requests.length, 4);
  requests[3].fail();
  await tick();
  assert.ok(page.error);
  page.reload();
  assert.equal(requests.length, 5);
  page.sort = 'random';
  page.reload(); page.reload();
  assert.equal(requests.length, 7);
  for (let i = 4; i < 7; ++i) requests[i].send({ items: [{ id: i }] });
  await tick();
  assert.deepEqual(page.items, [{ id: 6 }]);
});

test('Disk image backfill is bounded and never queues cached or in-flight URLs twice', async () => {
  const src = fs.readFileSync(path.join(__dirname, '../entry/src/main/ets/common/ImgCache.ets'), 'utf8');
  const logic = src.slice(src.indexOf('function prefetch('), src.indexOf('function isImageMagic('));
  const max = Number(src.match(/MAX_PARALLEL: number = (\d+)/)[1]);
  const size = Number(src.match(/MAX_QUEUE: number = (\d+)/)[1]);
  const js = ts.transpileModule(logic, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
  const queue = [], pending = new Set(), byKey = new Map([['cached', {}]]), timers = [], active = [];
  const schedule = fn => timers.push(fn);
  const download = url => new Promise(resolve => active.push({ url, resolve }));
  const prefetch = new Function('queue','pending','byKey','setTimeout','download','MAX_PARALLEL','MAX_QUEUE',
    'let inited=true, dir="fixture", running=0, pumpTimer=-1, pageReads=0, imageEpoch=0;\n' + js + '\nreturn prefetch')(
      queue, pending, byKey, schedule, download, max, size);
  prefetch('cached');
  assert.equal(timers.length, 0);
  for (let i = 0; i < 200; ++i) prefetch(String(i));
  assert.equal(queue.length, 96);
  assert.equal(pending.size, 96);
  assert.equal(timers.length, 1);
  timers.shift()();
  assert.equal(active.length, 2);
  prefetch(active[0].url);
  assert.equal(queue.length, 94);
  byKey.set(queue[0], {});
  active.shift().resolve();
  await tick();
  assert.equal(active.length, 2);
  assert.equal(pending.size, 94);
});

test('Radar rejects out of order catalogue and recovery responses after account switch', async () => {
  const calls = [];
  let generation = 1;
  const request = (url, token, body) => new Promise(resolve => calls.push({ url, body, send: value => resolve(JSON.stringify(value)) }));
  const page = readPage('pages/RadarPage', 'openCatalogue fetchCatalogue closeCatalogue sourceCovers coverCandidates pickCover imgUrl coverKey coverFailCb coverErrCb markCoverFailed recoverCover', {
    Store: { I: { user: 'https://fixture.invalid', imgPlain: raw => raw, captureSession: () => generation, isSessionCurrent: s => s === generation } },
    httpGet: request, httpPost: request,
  });
  Object.assign(page, { pageActive: true, boundSession: 1, catalogueSeq: 0, coverRecoveryGen: 0, coverRecoveryRev: 0,
    coverTrials: new Map(), recovering: new Map(), recoveredCovers: new Map(), coverRecoveryTried: [], failedCovers: [], failedIndex: new Set(), attemptedSources: new Map() });
  const first = page.openCatalogue('first');
  const last = page.openCatalogue('last');
  calls[0].send({items: [1]});
  await first;
  assert.equal(page.catalogueLoading, true);
  assert.deepEqual(page.catalogueItems, []);
  calls[1].send({items: [2]});
  await last;
  assert.equal(page.catalogueLoading, false);
  assert.deepEqual(page.catalogueItems, [2]);
  const item = { number: 'A', actor_name: 'fixture', cover: '/initial', stills: ['/sample'] };
  page.coverErrCb('/initial', item)();
  assert.equal(calls.length, 2);
  const failed = page.coverErrCb('/sample', item);
  failed(); failed();
  assert.equal(calls.length, 3);
  const res = { ok: true, cover_alternatives: ['https://other.invalid/', '/api/v1/media/proxy?b=signed'] };
  calls[2].send(res);
  await tick();
  assert.equal(page.pickCover(item), res.cover_alternatives[1]);
  const other = { number: 'B', actor_name: 'fixture', cover: '/second' };
  page.coverErrCb('/second', other)();
  generation++;
  calls[3].send(res);
  await tick();
  assert.equal(page.pickCover(other), '');
});

test('Radar catalogue paginates all matching entries and survives an append retry and close', async () => {
  const calls = [];
  const page = readPage('pages/RadarPage', 'openCatalogue fetchCatalogue closeCatalogue', {
    Store: { I: { user: 'https://fixture.invalid', captureSession: () => 1, isSessionCurrent: s => s === 1 } },
    httpGet: url => new Promise((resolve, reject) => calls.push({
      offset: Number(new URL(url).searchParams.get('offset')), reject,
      reply: items => resolve(JSON.stringify({ items, total: 201, matched: 137 })),
    })),
  });
  Object.assign(page, { pageActive: true, catalogueSeq: 0 });
  const items = Array.from({ length: 137 }, (_, i) => ({ number: 'fixture-' + i }));
  const first = page.openCatalogue('fixture', 'missing');
  calls[0].reply(items.slice(0, 40));
  await first;
  assert.equal(page.catalogueHasMore, true);
  const failed = page.fetchCatalogue(true);
  await page.fetchCatalogue(true);
  assert.equal(calls.length, 2);
  calls[1].reject(new Error('offline'));
  await failed;
  assert.equal(page.catalogueItems.length, 40);
  assert.ok(page.catalogueError);
  for (const offset of [40, 80, 120]) {
    const more = page.fetchCatalogue(true);
    assert.equal(calls.at(-1).offset, offset);
    calls.at(-1).reply(items.slice(offset, offset + 40));
    await more;
  }
  await page.fetchCatalogue(true);
  assert.equal(calls.length, 5);
  assert.deepEqual(page.catalogueItems, items);
  assert.equal(page.catalogueHasMore, false);
  const closed = page.openCatalogue('fixture', 'all');
  page.closeCatalogue();
  calls.at(-1).reply(items.slice(0, 40));
  await closed;
  assert.deepEqual(page.catalogueItems, []);
  assert.equal(page.showCatalogue, false);
});

test('Radar preview excludes the current cover, duplicate URL spellings and failed stills across reopen', () => {
  const base = 'https://fixture.invalid';
  const page = readPage('pages/RadarPage', 'pickStills workDate imgUrl sourceCovers coverCandidates pickCover markCoverFailed coverFailCb coverErrCb', {
    Store: { I: { imgPlain: raw => raw.startsWith('/') ? base + raw : raw, isSessionCurrent: s => s === 1 } },
  });
  Object.assign(page, { pageActive: true, boundSession: 1, failedCovers: [], failedIndex: new Set(), attemptedSources: new Map() });
  const item = { cover: '/image', stills: ['', '/image', base + '/image', '/still', '/other', '/still'] };
  assert.deepEqual(page.pickStills(item), [base + '/still', base + '/other']);
  page.coverErrCb(base + '/still')();
  assert.deepEqual(page.pickStills(item), [base + '/other']);
  page.coverFailCb()(base + '/image');
  assert.equal(page.pickCover(item), base + '/other');
  assert.deepEqual(page.pickStills(item), []);
  assert.deepEqual(page.pickStills({ cover: '' }), []);
  assert.equal(page.workDate({ released: '2024-03-11' }), '2024-03-11');
  assert.equal(page.workDate({ release_date: '2024-03-10' }), '2024-03-10');
});

test('Actor works discard slow earlier results, late append errors and obsolete identities', async () => {
  for (const detail of [true, false]) {
    const requests = [];
    let epoch = 1;
    const method = detail ? 'loadWorks' : 'load';
    const page = readPage('ext/actors/' + (detail ? 'ActorDetailPage' : 'ActorWorksPage'), 'isWorksValid ' + method + ' loadMore', {
      Store: { I: { captureSession: () => epoch, isSessionCurrent: id => id === epoch } },
      WORK_PAGE: 10, safeActorMediaList: x => x, safeCastFindList: x => x,
      httpGet: url => new Promise((resolve, reject) => requests.push({ url, send: id => resolve(JSON.stringify({items: [id], total: 12})), reject })),
    });
    Object.assign(page, { worksSeq: 0, worksRequest: 0, works: [], destroyed: false, actorId: 5, loading: true,
      buildUrl: offset => '/test/' + offset, chunk: x => x });
    const before = page[method](0, false);
    const now = page[method](0, false);
    requests[0].send(1);
    await before;
    assert.deepEqual(page.works, []);
    requests[1].send(2);
    await now;
    assert.deepEqual(page.works, [2]);
    page.loading = false;
    page.loadMore();
    const replacement = page[method](0, false);
    requests[3].send(3);
    await replacement;
    page.loadMore();
    requests[2].reject(new Error('late response'));
    await tick();
    assert.equal(page.loadingMore, true);
    epoch++;
    requests[4].send(4);
    await tick();
    assert.deepEqual(page.works, [3]);
  }
});

function shelfFixture() {
  const calls = [], timers = [], toasts = [];
  const state = { scope: 'A' };
  const request = (...args) => new Promise((resolve, reject) => {
    calls.push({ args, succeed: resolve, fail: () => reject(new Error('offline')) });
  });
  const page = readPage('pages/AnalyzedFilmsPage', 'reload loadMore scheduleSearch aboutToDisappear', {
    fetchAnalyzedFilmsEx: request, fetchPlotTags: request, PAGE_SIZE: 40,
    setTimeout(fn, wait) { timers.push({ fn, wait }); return timers.length - 1; },
    clearTimeout(i) { timers[i].cleared = true; },
  });
  Object.assign(page, {
    tab: 'books', query: '', items: [{ id: 11 }], total: 3,
    sort: 'recent', mood: '', reqSeq: 0, hasMore: true, loading: false, loadingMore: false,
    searchTimer: -1, toastTimer: -1, currentScopePrefix: () => state.scope,
    showToast(message) { toasts.push(message); }, tropeList: [],
  });
  return { page, calls, timers, state, toasts };
}

test('Shelf first page supersedes a stuck append; old replies never unlock a new append', async () => {
  const { page, calls, toasts } = shelfFixture();
  const old = page.loadMore();
  page.sort = 'popular';
  const first = page.reload();
  calls[1].succeed({ items: [{ id: 21 }], total: 3 });
  await first;
  const fresh = page.loadMore();
  assert.deepEqual(calls[2].args, [40, 1, '', 'books', 'popular', '']);
  calls[0].fail();
  await old;
  assert.deepEqual(toasts, []);
  assert.equal(page.loadingMore, true);
  await page.loadMore();
  assert.equal(calls.length, 3);
  calls[2].succeed({ items: [{ id: 22 }, { id: 23 }], total: 3 });
  await fresh;
  assert.deepEqual(page.items.map(item => item.id), [21, 22, 23]);
  assert.equal(page.hasMore, false);
});

test('Shelf uses a pending search once even if a sort or tab change reloads immediately', async () => {
  const { page, calls, timers } = shelfFixture();
  const stale = page.loadMore();
  page.scheduleSearch('prior');
  page.scheduleSearch('latest');
  page.scheduleSearch('latest');
  assert.equal(timers.length, 2);
  assert.equal(timers[1].wait, 320);
  calls[0].succeed({ items: [{ id: 31 }], total: 7 });
  await stale;
  await page.loadMore();
  assert.equal(calls.length, 1);
  assert.deepEqual(page.items, [{ id: 11 }]);
  page.tab = 'tropes';
  const active = page.reload();
  assert.ok(timers.every(t => t.cleared));
  timers.forEach(t => t.fn());
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1].args, [true, 120, 'latest']);
  calls[1].succeed([{ tag: 'new' }]);
  await active;
  await page.loadMore();
  assert.deepEqual(page.tropeList, [{ tag: 'new' }]);
  assert.equal(calls.length, 2);
});

test('Shelf ignores previous owner responses, runs a standalone search and cancels on exit', async () => {
  const { page, calls, state, timers } = shelfFixture();
  page.tab = 'tropes';
  const active = page.reload();
  state.scope = 'B';
  calls[0].succeed([{ tag: 'old' }]);
  await active;
  assert.deepEqual(page.tropeList, []);
  page.tab = 'unwritten';
  page.mood = 'quiet';
  page.scheduleSearch('value');
  timers[0].fn();
  assert.deepEqual(calls[1].args, [40, 0, 'value', 'unwritten', 'recent', 'quiet']);
  calls[1].succeed({ items: [{ id: 12 }], total: 1 });
  await tick();
  assert.deepEqual(page.items, [{ id: 12 }]);
  page.scheduleSearch('');
  page.aboutToDisappear();
  timers[1].fn();
  assert.equal(calls.length, 2);
});
