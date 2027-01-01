'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../apps/web/node_modules/typescript');
const tick = () => new Promise(resolve => setImmediate(resolve));
const source = path.resolve(__dirname, '../apps/harmony/entry/src/main/ets');
const origin = 'https://fixture.invalid:3788';
const picture = id => '/api/v1/gallery/images/' + id + '/' + 'a'.repeat(32) + '?v=1';

function fixture() {
  const fills = [], disk = [], maps = [], decode = [];
  const store = {
    user: origin, ready: true, token: 'session-only', epoch: 1,
    captureSession() { return store.epoch; },
    isSessionCurrent(epoch) { return epoch === store.epoch; },
    img(raw) { disk.push(raw); return raw; },
  };
  const modules = {
    './Store': { Store: { I: store } },
    '@kit.NetworkKit': { http: {
      RequestMethod: { GET: 'GET' }, HttpDataType: { ARRAY_BUFFER: 1 },
      createHttp() {
        const job = { destroyed: 0 };
        return { request(url, opts) {
          return new Promise((resolve, reject) => {
            Object.assign(job, { url, opts, reject, send: (code = 200) => resolve({
              responseCode: code, result: new ArrayBuffer(10),
            }) });
            fills.push(job);
          });
        }, destroy() { job.destroyed++; } };
      },
    } },
    '@kit.ImageKit': { image: { createImageSource() {
      return {
        getImageInfo: async () => ({ size: { width: 480, height: 300 } }),
        createPixelMap(opts) {
          return new Promise(resolve => decode.push(() => {
            const map = { opts, releases: 0, async release() { map.releases++; } };
            maps.push(map);
            resolve(map);
          }));
        },
        release: async () => {},
      };
    } } },
  };
  for (const name of ['PageCache', 'GalleryRequest']) {
    const file = fs.readFileSync(path.join(source, 'common/' + name + '.ets'), 'utf8');
    const code = ts.transpileModule(file, {
      fileName: name + '.ts',
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    }).outputText;
    const exports = {};
    new Function('exports', 'require', code)(exports, key => modules[key] || {});
    modules['./' + name] = exports;
  }
  const pages = modules['./PageCache'];
  pages.bindPageSession('first');
  return { api: modules['./GalleryRequest'], store, fills, disk, pages, maps, decode };
}

test('Protected previews request exact same-origin images only, forbid redirects, and never use disk backfill', async () => {
  const { api, fills, store, disk } = fixture();
  const ref = picture(3);
  const thumb = api.galleryPreview(ref, 480);
  assert.equal(thumb, origin + ref + '&w=480');
  assert.equal(api.galleryPreview(thumb, 360), thumb);
  assert.equal(disk.length, 0);
  const slot = new api.GalleryRequest();
  for (const invalid of ['https://other.invalid' + ref, 'https://fixture.invalid:3788.evil.invalid' + ref,
    '/not-gallery', '/' + ref, ref + '&extra=1', ref + '#x', ref + '&w=1921', ref + '&w=0',
    ref + '&w=3&w=4', ref.replace('?v=', '?w='), ref.replace('images/', 'images/../'), ref + '\n']) {
    slot.start(invalid, value => assert.equal(value, undefined));
  }
  store.ready = false;
  slot.start(thumb, () => {});
  store.ready = true;
  store.token = '';
  slot.start(thumb, () => {});
  assert.equal(fills.length, 0);
  store.token = 'session-only';
  slot.start(thumb, () => {});
  assert.equal(fills.length, 1);
  const { url, opts } = fills[0];
  assert.equal(url, thumb);
  assert.equal(opts.header.Authorization, 'Bearer session-only');
  assert.equal(opts.maxRedirects, 0);
  assert.equal(opts.usingCache, false);
  assert.equal(opts.readTimeout, 25000);
  assert.equal(opts.connectTimeout, 8000);
  fills[0].send(403);
  await tick();
  assert.equal(fills[0].destroyed, 1);
  assert.equal(fills.length, 1);
  assert.equal(disk.length, 0);
  assert.equal(api.galleryPreview('/img?x=legacy', 480), '/img?x=legacy&w=480');
  assert.deepEqual(disk, ['/img?x=legacy&w=480']);
});

test('Visible cells share a transfer and decoder, release on last detach, and never persist privileged photos', async () => {
  const { api, fills, decode, maps, disk, pages } = fixture();
  const cells = [new api.GalleryRequest(), new api.GalleryRequest(), new api.GalleryRequest()];
  const results = [];
  for (const cell of cells.slice(0, 2)) cell.start(picture(2), x => results.push(x));
  assert.equal(fills.length, 1);
  fills[0].send();
  await tick();
  assert.equal(decode.length, 1);
  decode.shift()();
  await tick();
  cells[2].start(picture(2), x => results.push(x));
  assert.equal(fills.length, 2); // Subsequent mounts must revalidate access.
  assert.deepEqual(results, [maps[0], maps[0]]);
  fills[1].send(403);
  await tick();
  assert.deepEqual(results, [maps[0], maps[0], undefined]);
  cells[0].cancel();
  assert.equal(maps[0].releases, 0);
  pages.bindPageSession('other');
  assert.deepEqual(results.slice(3), [undefined]);
  assert.equal(maps[0].releases, 1);
  cells[1].cancel();
  cells[2].cancel();
  assert.equal(maps[0].releases, 1);
  assert.deepEqual(disk, []);
});

test('Only four concurrent transfers, early disposal unblocks queue and a stale decode cannot enter a different session', async () => {
  const { api, fills, decode, pages, maps } = fixture();
  const cells = [], deliveries = [];
  for (let i = 1; i <= 7; i++) {
    const cell = new api.GalleryRequest();
    cells.push(cell);
    cell.start(picture(i), value => { if (value) deliveries.push(value); });
  }
  assert.equal(fills.length, 4);
  cells[0].cancel();
  assert.equal(fills[0].destroyed, 1);
  assert.equal(fills.length, 5);
  fills[0].send();
  await tick();
  assert.equal(fills.length, 5);
  fills[1].send();
  await tick();
  assert.equal(decode.length, 1);
  pages.bindPageSession('other');
  assert.ok(fills.every(r => r.destroyed === 1));
  decode.shift()();
  await tick();
  assert.equal(maps[0].releases, 1);
  assert.deepEqual(deliveries, []);
  assert.equal(fills.length, 5); // obsolete queued jobs did not launch
  cells[1].start(picture(2), x => deliveries.push(x));
  fills.at(-1).send(302);
  await tick();
  assert.deepEqual(deliveries, [undefined]);
});

test('Discovery uses the ordered wall, routes by query not saved-card ID, and preserves legacy shape and counts', () => {
  const { api } = fixture();
  const terms = [{ id: 'other' }, { id: 'coat', count: 57 }];
  const cards = Array.from({ length: 12 }, (_, i) => ({
    id: 'pick-' + i, name: 'test-' + i, works: 9,
    photos: [{url: picture(i + 1)}], query: {groups: [[i ? 'term-' + i : 'coat']]},
  }));
  const load = data => api.galleryOutfitCards(JSON.stringify(data));
  const preview = load({ terms, sections: [{ cards: [null, {}, { query: { groups: [['a', 'b']] } }] },
    { cards: cards.slice(0, 6) }, { cards: cards.slice(6) }] });
  assert.equal(preview.length, 10);
  assert.equal(preview[0].term, 'coat');
  assert.equal(preview[0].count, 57);
  assert.equal(preview[1].count, undefined);
  assert.equal(preview[9].cover, picture(10));
  assert.deepEqual(load({ terms, sections: [] }), []);
  assert.deepEqual(load({ terms }), terms);
  assert.deepEqual(load({ cards: [{term: 'legacy'}] }), [{term: 'legacy'}]);
  assert.deepEqual(load({ groups: [{term: 'legacy'}] }), [{term: 'legacy'}]);
});

test('Native discovery forwards a real wall term and ignores responses after account switch', async () => {
  const { api, store, disk } = fixture();
  const file = fs.readFileSync(path.join(source, 'pages/DiscoverTab.ets'), 'utf8');
  const body = ['loadGallery', 'cardCoverOf'].map(method => {
    const result = file.match(new RegExp('^  private (?:async )?' + method + '\\([^]*?\\n  \\}', 'm'));
    assert.ok(result);
    return result[0];
  }).join('\n');
  const code = ts.transpileModule('class Page {\n' + body + '\n}', {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const calls = [];
  const page = new Function('Store', 'httpPost', 'galleryOutfitCards', 'galleryPreview', code + '\nreturn new Page()')(
    { I: store }, (url, token, raw, timeout) => new Promise(resolve => calls.push({
      url, body: JSON.parse(raw), timeout, send: data => resolve(JSON.stringify(data)),
    })), api.galleryOutfitCards, api.galleryPreview);
  const query = page.loadGallery();
  assert.deepEqual(calls[0].body, { view: 'outfit', limit: 12 });
  assert.equal(calls[0].timeout, 15000);
  calls[0].send({ terms: [{id: 'coat'}], sections: [{ cards: [
    { id: 'pick-1', name: 'test', photos: [{url: picture(1)}], query: {groups: [['coat']]} },
  ] }] });
  await query;
  assert.equal(page.galleryCards[0].term, 'coat');
  assert.equal(page.cardCoverOf(page.galleryCards[0]), origin + picture(1) + '&w=480');
  assert.deepEqual(disk, []);
  const old = page.loadGallery();
  store.epoch++;
  page.galleryCards = [];
  calls[1].send({cards:[{term:'stale'}]});
  await old;
  assert.deepEqual(page.galleryCards, []);
});
