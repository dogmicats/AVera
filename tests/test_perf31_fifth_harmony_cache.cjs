'use strict';
// Native cache modules with isolated, synchronous filesystem and clock boundaries.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../apps/web/node_modules/typescript');

function moduleFor(name, io, timers, stringify = JSON.stringify) {
  const source = fs.readFileSync(path.join(__dirname, '../apps/harmony/entry/src/main/ets/common', name + '.ets'), 'utf8');
  const compiled = ts.transpileModule(source, {
    fileName: name + '.ts',
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const result = {};
  new Function('exports', 'require', 'setTimeout', 'JSON', 'console', compiled)(
    result, key => key === '@kit.CoreFileKit' ? { fileIo: io } : {},
    work => timers.push(work), { parse: JSON.parse, stringify }, { info() {}, error() {} });
  return result;
}

function restore(count, cannotList = false) {
  const dir = '/fixture/img-cache';
  const items = Array.from({ length: count }, (_, i) => ({
    k: 'https://fixture.invalid/' + i, f: 'img-' + i, n: i + 1, at: i,
  }));
  const present = items.slice(1).map(item => item.f);
  const stats = { list: 0, files: 0 };
  const jobs = [];
  const io = {
    readTextSync: () => JSON.stringify({ items, cap: 500000000 }),
    listFileSync(p) {
      assert.equal(p, dir);
      stats.list++;
      if (cannotList) throw new Error('unavailable');
      return ['index.json', ...present];
    },
    accessSync(p) {
      if (p === dir || p === dir + '/index.json') return true;
      stats.files++;
      return present.includes(path.basename(p));
    },
  };
  const cache = moduleFor('ImgCache', io, jobs);
  cache.imgCacheInit({ filesDir: '/fixture' });
  cache.imgCacheInit({ filesDir: '/fixture' });
  assert.equal(cache.imgCacheCount(), count - 1);
  assert.equal(cache.imgCacheBytes(), count * (count + 1) / 2 - 1);
  assert.equal(cache.imgCacheUrl(items[1].k), 'file://' + dir + '/img-1');
  assert.equal(cache.imgCacheFetched(), 0);
  assert.equal(jobs.length, 1); // schedule stale index repair once
  return stats;
}

test('First frame uses one directory read for a large index, with exact fallback', () => {
  assert.deepEqual(restore(8192), { list: 1, files: 0 });
  assert.deepEqual(restore(63), { list: 0, files: 63 });
  assert.deepEqual(restore(64, true), { list: 1, files: 64 });
});

test('Only current immutable page snapshots serialize and write after rendering', () => {
  const jobs = [], encoded = [], writes = [];
  const io = {
    OpenMode: {}, openSync: key => ({ fd: key }), closeSync() {},
    writeSync: (key, text) => writes.push([key, JSON.parse(text)]),
    accessSync: key => key === '/fixture/page-cache',
    listFileSync: () => [],
  };
  const page = moduleFor('PageCache', io, jobs, value => {
    encoded.push(value.body);
    return JSON.stringify(value);
  });
  const flush = () => jobs.splice(0).forEach(run => run());
  page.cacheInit({ filesDir: '/fixture' });
  page.bindPageSession('owner');
  page.cachePut('home', 'superseded');
  page.cachePut('home', 'full', 9000);
  page.cachePut('boot', 'full', 10000);
  page.cachePut('gone', 'deleted');
  page.cacheDrop('gone');
  assert.equal(page.cacheRead('home'), 'full');
  assert.equal(encoded.length, 0);
  flush();
  assert.deepEqual(encoded, ['full', 'full']);
  assert.deepEqual(writes.map(([, e]) => [e.session, e.body, e.ttl]),
    [['owner', 'full', 9000], ['owner', 'full', 10000]]);
  page.cachePut('boot', 'old login');
  page.bindPageSession('next', true);
  assert.equal(page.cacheReadStale('boot'), undefined);
  page.cachePut('boot', 'current');
  flush();
  assert.deepEqual(encoded, ['full', 'full', 'current']);
  assert.equal(writes.at(-1)[1].session, 'next');
});
