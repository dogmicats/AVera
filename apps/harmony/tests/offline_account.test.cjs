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
const createdAgents = [];
let agentSeq = 0;

function makeAgent(config) {
  const listeners = new Map();
  const agent = {
    tid: `agent-${++agentSeq}`,
    config,
    started: false,
    paused: false,
    on: (ev, cb) => {
      if (!listeners.has(ev)) {
        listeners.set(ev, []);
      }
      listeners.get(ev).push(cb);
    },
    start: async () => {
      agent.started = true;
    },
    pause: async () => {
      agent.paused = true;
    },
    emit: (ev, payload) => {
      const cbs = listeners.get(ev) || [];
      for (const cb of cbs) {
        cb(payload);
      }
    },
  };
  createdAgents.push(agent);
  return agent;
}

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
let routeChanges = 0;
const mocks = {
  './ImgCache': { imgCacheRouteChanged: () => { routeChanges++; } },
  './Store': storeExports,
  './Downloader': downloaderExports,
  './Http': { httpGet: async () => '{"cached":[]}' },
  '@kit.BasicServicesKit': {
    request: {
      agent: {
        Action: { DOWNLOAD: 0 },
        Network: { ANY: 0 },
        Mode: { BACKGROUND: 0 },
        create: async (_ctx, config) => makeAgent(config),
      },
    },
  },
  '@kit.CoreFileKit': { fileIo },
  '@kit.NetworkKit': {
    connection: {
      NetBearType: { BEARER_WIFI: 1, BEARER_ETHERNET: 3 },
      getDefaultNet: async () => ({ netId: 1 }),
      getNetCapabilities: async () => ({ bearerTypes: [1] }),
    },
  },
  '@kit.ArkUI': { promptAction: { showToast: noop } },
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
  const previousRoute = routeChanges;
  Store.I.replaceAccountSession(tok);
  assert.ok(routeChanges > previousRoute, '切换账号时应通知图片缓存丢弃旧路由');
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

function resetDownloaderEnv() {
  Store.I.replaceAccountSession('');
  Downloader.syncScope();
  prefs.clear();
  files.clear();
  dirs.clear();
  appMap.clear();
  Downloader.live.clear();
  Downloader.tasks = [];
  Downloader.loaded = false;
  Downloader.scope = '';
  Downloader.pumping = false;
  Downloader.pumpAgain = false;
  Downloader.lastPersist = 0;
  Downloader.netState = -1;
  Downloader.seq = 1;
  Downloader.watchers = [];
  createdAgents.length = 0;
  agentSeq = 0;
  uuidSeq = 0;
  Store.I.resolveSignedPlayUrl = async (mid, key) => `http://synth.local/play/${mid}/${key}`;
  Downloader.init({ filesDir: '/sandbox' });
}

test('B14: 同账号同 key 未完移除再排队后旧 agent 迟到事件不污染新任务且新任务可完成播放', async () => {
  resetDownloaderEnv();
  signIn('tok-synth-b14-1', 11, 'acct-b14-1', 'scope-b14-1');

  assert.equal(await Downloader.enqueue(201, 'hd', 'synth', 'B14-01', 'B14 First'), '');
  assert.equal(createdAgents.length, 1);
  const agent1 = createdAgents[0];
  assert.equal(agent1.started, true);
  const t1 = Downloader.find(201, 'hd');
  assert.equal(t1.status, 'run');
  assert.equal(t1.taskId, agent1.tid);

  files.set(agent1.config.saveas, 1024);
  Downloader.lastPersist = 0;
  agent1.emit('progress', { processed: 1024, sizes: [4096] });
  assert.deepEqual([t1.status, t1.done, t1.total], ['run', 1024, 4096]);

  Downloader.remove(201, 'hd');
  assert.equal(Downloader.find(201, 'hd'), undefined);
  assert.equal(files.has(agent1.config.saveas), false);

  assert.equal(await Downloader.enqueue(201, 'hd', 'synth', 'B14-01', 'B14 Second'), '');
  assert.equal(createdAgents.length, 2);
  const agent2 = createdAgents[1];
  assert.equal(agent2.started, true);
  assert.notEqual(agent2.config.saveas, agent1.config.saveas);
  const t2 = Downloader.find(201, 'hd');
  assert.notEqual(t2, t1);
  assert.deepEqual([t2.status, t2.taskId], ['run', agent2.tid]);

  files.set(agent2.config.saveas, 512);
  Downloader.lastPersist = 0;
  agent2.emit('progress', { processed: 512, sizes: [8192] });
  assert.deepEqual([t2.status, t2.done, t2.total], ['run', 512, 8192]);

  // 旧 agent 迟到的 progress / failed / completed 均不得污染新任务或误删新文件
  Downloader.lastPersist = 0;
  agent1.emit('progress', { processed: 3072, sizes: [4096] });
  agent1.emit('failed');
  files.set(agent1.config.saveas, 4096);
  agent1.emit('completed');

  assert.equal(Downloader.find(201, 'hd'), t2);
  assert.deepEqual([t2.status, t2.done, t2.total, t2.path, t2.taskId], ['run', 512, 8192, '', agent2.tid]);
  assert.equal(files.get(agent2.config.saveas), 512);
  assert.equal(Downloader.localPathOf(201, 'hd'), '');

  // 新任务真实完成后可离线播放，且旧 agent 再次迟到也不影响已完成状态与文件
  files.set(agent2.config.saveas, 8192);
  agent2.emit('completed');
  assert.deepEqual([t2.status, t2.path, t2.done, t2.total, t2.taskId], ['done', agent2.config.saveas, 8192, 8192, '']);
  assert.equal(Downloader.localPathOf(201, 'hd'), agent2.config.saveas);
  assert.equal(files.get(agent2.config.saveas), 8192);

  Downloader.lastPersist = 0;
  agent1.emit('progress', { processed: 256, sizes: [4096] });
  agent1.emit('failed');
  agent1.emit('completed');
  assert.deepEqual([t2.status, t2.path, t2.done, t2.total], ['done', agent2.config.saveas, 8192, 8192]);
  assert.equal(Downloader.localPathOf(201, 'hd'), agent2.config.saveas);
  assert.equal(files.get(agent2.config.saveas), 8192);
  await Promise.resolve();
});

test('B14: 下载中残片在重新登录或 reconcile 后短于或长于已知大小不会恢复 done', async () => {
  resetDownloaderEnv();
  signIn('tok-synth-b14-2', 21, 'acct-b14-2', 'scope-b14-2');

  assert.equal(await Downloader.enqueue(301, 'hd', 'synth', 'B14-02S', 'Partial Short'), '');
  assert.equal(await Downloader.enqueue(302, 'hd', 'synth', 'B14-02L', 'Partial Long'), '');
  assert.equal(createdAgents.length, 2);
  const [agentShort, agentLong] = createdAgents;

  Downloader.lastPersist = 0;
  agentShort.emit('progress', { processed: 1024, sizes: [4096] });
  Downloader.lastPersist = 0;
  agentLong.emit('progress', { processed: 2048, sizes: [4096] });

  files.set(agentShort.config.saveas, 2048);
  files.set(agentLong.config.saveas, 6144);

  // 退出并重新登录同一账号，触发 load + reconcile
  Store.I.replaceAccountSession('');
  Downloader.syncScope();
  signIn('tok-synth-b14-2-re', 21, 'acct-b14-2', 'scope-b14-2');
  Downloader.syncScope();

  const tShort = Downloader.find(301, 'hd');
  const tLong = Downloader.find(302, 'hd');
  assert.deepEqual([tShort.status, tShort.path, tShort.total, Downloader.localPathOf(301, 'hd')], ['pause', '', 4096, '']);
  assert.deepEqual([tLong.status, tLong.path, tLong.total, Downloader.localPathOf(302, 'hd')], ['pause', '', 4096, '']);

  // 再次显式 reconcile 与重登前旧 agent 迟到 completed 均不得误恢复 done
  Downloader.reconcile();
  agentShort.emit('completed');
  agentLong.emit('completed');
  assert.deepEqual([tShort.status, tShort.path, Downloader.localPathOf(301, 'hd')], ['pause', '', '']);
  assert.deepEqual([tLong.status, tLong.path, Downloader.localPathOf(302, 'hd')], ['pause', '', '']);

  // 对照：仅当文件长度精确等于已知大小时，reconcile 才会恢复 done
  files.set(agentShort.config.saveas, 4096);
  Downloader.reconcile();
  assert.deepEqual([tShort.status, tShort.path, tShort.done, Downloader.localPathOf(301, 'hd')], ['done', agentShort.config.saveas, 4096, agentShort.config.saveas]);
  assert.deepEqual([tLong.status, tLong.path, Downloader.localPathOf(302, 'hd')], ['pause', '', '']);
  await Promise.resolve();
});

test('B14: 未知长度保留当前 agent 可信 completed，已知长度却截断的 completed 不可播放', async () => {
  resetDownloaderEnv();
  signIn('tok-synth-b14-3', 31, 'acct-b14-3', 'scope-b14-3');

  // 未知长度（sizes 无有效正值）时，当前 agent 的 completed 且盘上文件非空应可播放
  assert.equal(await Downloader.enqueue(303, 'hd', 'synth', 'B14-03', 'Unknown Length'), '');
  const agentUnknown = createdAgents[0];
  Downloader.lastPersist = 0;
  agentUnknown.emit('progress', { processed: 1500, sizes: [-1] });
  const tUnknown = Downloader.find(303, 'hd');
  assert.deepEqual([tUnknown.status, tUnknown.total, tUnknown.done], ['run', 0, 1500]);

  files.set(agentUnknown.config.saveas, 3328);
  agentUnknown.emit('completed');
  assert.deepEqual(
    [tUnknown.status, tUnknown.path, tUnknown.done, tUnknown.total, tUnknown.taskId],
    ['done', agentUnknown.config.saveas, 3328, 3328, '']
  );
  assert.equal(Downloader.localPathOf(303, 'hd'), agentUnknown.config.saveas);
  Downloader.reconcile();
  assert.equal(Downloader.localPathOf(303, 'hd'), agentUnknown.config.saveas);

  // 已知长度但盘上文件截断时，completed 必须降级为 fail 且不可播放
  assert.equal(await Downloader.enqueue(304, 'hd', 'synth', 'B14-04', 'Truncated File'), '');
  const agentTrunc = createdAgents[1];
  Downloader.lastPersist = 0;
  agentTrunc.emit('progress', { processed: 2048, sizes: [4096] });
  const tTrunc = Downloader.find(304, 'hd');
  assert.deepEqual([tTrunc.status, tTrunc.total, tTrunc.done], ['run', 4096, 2048]);

  files.set(agentTrunc.config.saveas, 2048);
  agentTrunc.emit('completed');
  assert.deepEqual([tTrunc.status, tTrunc.path, tTrunc.done, tTrunc.taskId], ['fail', '', 0, '']);
  assert.equal(Downloader.localPathOf(304, 'hd'), '');
  Downloader.reconcile();
  assert.deepEqual([Downloader.find(304, 'hd').status, Downloader.localPathOf(304, 'hd')], ['fail', '']);
  await Promise.resolve();
});
