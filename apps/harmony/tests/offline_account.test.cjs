'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../../web/node_modules/typescript');

const COMMON_DIR = path.join(__dirname, '../entry/src/main/ets/common');
const prefs = new Map();
const files = new Map();
const dirs = new Set();
const appMap = new Map();
let uuidSeq = 0;

const hasDir = (d) => dirs.has(d) || [...files.keys()].some((k) => k.startsWith(`${d}/`));
const fileIo = {
  accessSync: (p) => files.has(p) || hasDir(p),
  statSync: (p) => (files.has(p) ? { size: files.get(p), isDirectory: () => false }
    : hasDir(p) ? { size: 0, isDirectory: () => true } : (() => { throw new Error(`ENOENT:${p}`); })()),
  mkdirSync: (d) => { dirs.add(d); },
  listFileSync: (d) => [...files.keys()]
    .filter((k) => k.startsWith(`${d}/`) && !k.slice(d.length + 1).includes('/'))
    .map((k) => k.slice(d.length + 1)),
  unlinkSync: (p) => { if (!files.delete(p)) throw new Error(`ENOENT:${p}`); },
};
const AppStorage = { setOrCreate: (k, v) => appMap.set(k, v), get: (k) => appMap.get(k) };

const storeExports = {};
const downloaderExports = {};
const noop = () => {};
const mocks = {
  './Store': storeExports,
  './Downloader': downloaderExports,
  '@kit.CoreFileKit': { fileIo },
  '@kit.ArkTS': { util: { generateRandomUUID: () => `uuid-${++uuidSeq}` } },
  './ExperienceFocus': {
    ExperienceFocus: { bindSessionProvider: noop, resetSession: noop, syncSession: noop, onSessionReady: noop },
  },
  './PageCache': { bindPageSession: noop },
  './Tonight': { Tonight: { reset: noop } },
  './AppConfig': { AppConfig: { DEFAULT_AMANE: '', DEFAULT_USER: '', DEFAULT_TOKEN: '', DEFAULT_WAN: '' } },
};

function loadEts(name, target) {
  const src = fs.readFileSync(path.join(COMMON_DIR, `${name}.ets`), 'utf8');
  const js = ts.transpileModule(src, {
    fileName: `${name}.ts`,
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const req = (id) => (Object.prototype.hasOwnProperty.call(mocks, id) ? mocks[id] : {});
  new Function('exports', 'module', 'require', 'AppStorage', js)(target, { exports: target }, req, AppStorage);
  return target;
}

const { Store } = loadEts('Store', storeExports);
const { Downloader } = loadEts('Downloader', downloaderExports);

Object.assign(Store.I, {
  prefString: (k, def = '') => (prefs.has(k) ? prefs.get(k) : def),
  prefSetString: (k, v) => { prefs.set(k, String(v)); },
  ensureVaultReady: async () => {},
  resolveSignedPlayUrl: async () => '',
  serverId: 'srv-synth-01',
  lanUser: 'http://synth.local',
  user: 'http://synth.local',
});

function signIn(tok, uid, uname, scope) {
  Store.I.replaceAccountSession(tok);
  Store.I.applyMe({
    user_id: uid, username: uname, display_name: uname, avatar_url: '', role: 'viewer',
    can_download: true, can_use_ai: false, ai_daily_budget_usd: null, can_cast: false,
    can_edit_meta: false, max_concurrent_sessions: 1, allowed_library_ids: null, local_scope: scope,
  });
}

test('离线缓存按账号严格隔离、忽略无归属旧任务且旧绑定失效', () => {
  prefs.set('offline_tasks', JSON.stringify([{
    mid: 99, key: 'legacy', source: 'synth', number: 'OLD-01', name: 'Legacy',
    path: '/sandbox/offline/OLD-01_legacy.mp4', total: 1024, done: 1024, status: 'done', taskId: '', updated: 1, order: 1, lastOpen: 0,
  }]));
  Downloader.init({ filesDir: '/sandbox' });

  signIn('tok-synth-a', 1, 'acct-a', 'scope-a');
  assert.equal(Downloader.list().length, 0);
  const dirA = Downloader.dir();
  const fileA = `${dirA}/SYN-01_k1.mp4`;
  fileIo.mkdirSync(dirA, true);
  files.set(fileA, 2048);
  Downloader.upsert({
    mid: 101, key: 'k1', source: 'synth', number: 'SYN-01', name: 'Item A',
    path: fileA, total: 2048, done: 2048, status: 'done', taskId: '', updated: 2, order: 1, lastOpen: 0,
  });
  assert.deepEqual([Downloader.list().length, Downloader.localPathOf(101, 'k1')], [1, fileA]);
  const bindA = Downloader.bindCurrent();
  assert.equal(Downloader.isBindAlive(bindA), true);

  signIn('tok-synth-b', 2, 'acct-b', 'scope-b');
  assert.notEqual(Downloader.dir(), dirA);
  assert.deepEqual([Downloader.isBindAlive(bindA), Downloader.list().length, Downloader.localPathOf(101, 'k1')], [false, 0, '']);
  Downloader.remove(101, 'k1');
  assert.equal(files.has(fileA), true);

  signIn('tok-synth-a', 1, 'acct-a', 'scope-a');
  assert.deepEqual([Downloader.list().length, Downloader.localPathOf(101, 'k1'), Downloader.isBindAlive(bindA)], [1, fileA, false]);

  Store.I.replaceAccountSession('');
  assert.deepEqual([Downloader.dir(), Downloader.list().length, Downloader.localPathOf(101, 'k1'), files.has(fileA)], ['', 0, '', true]);
});
