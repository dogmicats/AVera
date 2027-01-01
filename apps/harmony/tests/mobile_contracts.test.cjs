'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../../web/node_modules/typescript');

const COMMON_DIR = path.join(__dirname, '../entry/src/main/ets/common');
const BASE = 'http://synth.local';
const appMap = new Map();
let storageWrites = 0;
let sessionVer = 1;
let calls = [];
let router = () => { throw new Error('unhandled'); };

class HttpError extends Error {
  constructor(code, msg = '') { super(msg || `HTTP ${code}`); this.code = code; }
}
const AppStorage = {
  setOrCreate: (k, v) => { storageWrites++; appMap.set(k, v); },
  get: (k) => appMap.get(k),
};
const storeI = {
  user: BASE, token: '', ready: true,
  captureSession: () => ({ accountEpoch: sessionVer }),
  isSessionCurrent: (s) => s.accountEpoch === sessionVer,
};
const dispatch = async (method, url, token, body) => {
  assert.equal(token, '');
  if (method === 'PUT' || method === 'POST') assert.equal(typeof body, 'string');
  calls.push({ method, url, body });
  return router(method, url, body);
};
const mocks = {
  './Store': { Store: { I: storeI } },
  './Http': {
    HttpError, httpGet: (u, t) => dispatch('GET', u, t), httpGetFresh: (u, t) => dispatch('GET', u, t),
    httpPut: (u, t, b) => dispatch('PUT', u, t, b), httpPost: (u, t, b) => dispatch('POST', u, t, b),
    httpDelete: (u, t) => dispatch('DELETE', u, t), httpGetBytes: async () => new ArrayBuffer(0),
  },
  './AppConfig': { AppConfig: { APP_VERSION: '1.0.0', CHANNEL: 'local' } },
  './PageCache': { pageSession: () => 'ps-synth' },
  './Safe': { safeItems: (x) => (Array.isArray(x) ? x : []) },
};

function loadEts(name) {
  const src = fs.readFileSync(path.join(COMMON_DIR, `${name}.ets`), 'utf8');
  const js = ts.transpileModule(src, {
    fileName: `${name}.ts`,
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const target = {};
  const req = (id) => (Object.prototype.hasOwnProperty.call(mocks, id) ? mocks[id] : {});
  new Function('exports', 'module', 'require', 'AppStorage', js)(target, { exports: target }, req, AppStorage);
  return target;
}

const { Updater } = loadEts('Updater');
const ChaptersApi = loadEts('ChaptersApi');

test('Updater.upgradeStatus: paired 只读、403/503 不回退、404/405 回退旧 can_apply', async () => {
  calls = [];
  router = () => JSON.stringify({ current: '2.0.0', mode: 'paired', supported: true, can_apply: true, reason: 'readonly' });
  const paired = await Updater.upgradeStatus();
  assert.deepEqual([paired.mode, paired.supported, paired.canApply], ['avera', false, false]);
  assert.deepEqual(calls.map((c) => c.url), [`${BASE}/api/v1/update/server`]);

  for (const [code, mode] of [[403, 'forbidden'], [503, 'unknown']]) {
    calls = [];
    router = () => { throw new HttpError(code); };
    const st = await Updater.upgradeStatus();
    assert.deepEqual([st.mode, st.canApply, calls.map((c) => c.url)], [mode, false, [`${BASE}/api/v1/update/server`]]);
  }
  for (const code of [404, 405]) {
    calls = [];
    router = (_m, url) => (url.endsWith('/api/v1/update/server') ? (() => { throw new HttpError(code); })()
      : JSON.stringify({ supported: true, can_apply: true, persistent: true, current: '1.9.0', mode: 'inplace', enabled: true, state: 'idle' }));
    const fb = await Updater.upgradeStatus();
    assert.deepEqual([fb.supported, fb.canApply, fb.mode], [true, true, 'inplace']);
    assert.deepEqual(calls.map((c) => c.url), [`${BASE}/api/v1/update/server`, `${BASE}/api/user/upgrade/status`]);
  }
});

test('ChaptersApi: 新配置映射、暂停校验、混合账本、预估与切会话 0 写入', async () => {
  let srvCfg = {
    base_url: 'http://llm.synth.local/v1', model: 'synth-a', has_api_key: true, api_key_masked: 'sk-****',
    paused: false, pause_reason: '', daily_backfill_item_limit: 10, daily_backfill_token_limit: 50000,
    daily_light_token_limit: 12000, price_in_per_m: 0.5, price_out_per_m: 1.5, window_start_hour: 22, window_end_hour: 6,
  };
  let pauseMismatch = false;
  calls = [];
  router = (method, url, body) => {
    if (method === 'GET' && url === `${BASE}/api/user/ai/config`) return JSON.stringify({ ok: true, config: srvCfg, presets: [] });
    if (method === 'GET' && url === `${BASE}/api/v1/llm/profiles`) return JSON.stringify({ ok: true, items: [] });
    if (method === 'PUT' && url === `${BASE}/api/user/ai/config`) return JSON.stringify({ ok: true, config: (srvCfg = { ...srvCfg, ...JSON.parse(body) }) });
    if (method === 'POST' && url.startsWith(`${BASE}/api/v1/llm/pause?paused=`)) {
      const want = url.endsWith('paused=true');
      return JSON.stringify({ ok: true, paused: pauseMismatch ? !want : want });
    }
    if (method === 'GET' && url === `${BASE}/api/v1/llm/usage`) return JSON.stringify({
      ok: true, paused: false, circuit_tripped: false, in_time_window: true,
      today_light_pool: { calls: 1, items_count: 0, item_limit: 0, tok_in: 10, tok_out: 15, tok_total: 25, tokens: 25, token_limit: 12000, cost_usd: 0.01 },
      today_backfill_pool: { calls: 1, items_count: 1, item_limit: 10, tok_in: 20, tok_out: 20, tok_total: 40, tokens: 40, token_limit: 50000, cost_usd: 0.02 },
      by_task_type: [{ task_type: 'search', calls: 1, tok_in: 5, tok_out: 17, cost: 0.05 }],
    });
    if (method === 'GET' && url === `${BASE}/api/user/chapters/backfill/status`) return JSON.stringify({ ok: true, running: false });
    if (method === 'GET' && url === `${BASE}/api/user/chapters/backfill/estimate?limit=7`) return JSON.stringify({
      ok: true, candidate_films: 7, pending_total: 17, batch_count: 7, est_tokens: 11200, est_cny: 0.014, currency: 'CNY', daily_max_films: 10,
    });
    throw new Error(`unexpected ${method} ${url}`);
  };

  const cfg = await ChaptersApi.fetchAiConfig();
  assert.deepEqual([cfg.is_v1, cfg.llm_model, cfg.daily_light_token_limit], [true, 'synth-a', 12000]);
  const saved = await ChaptersApi.saveAiConfig({ llm_model: 'synth-b', daily_max_films: '25', daily_max_tokens: '80000' });
  assert.deepEqual(JSON.parse(calls.find((c) => c.method === 'PUT').body), { model: 'synth-b', daily_backfill_item_limit: 25, daily_backfill_token_limit: 80000 });
  assert.deepEqual([saved.daily_light_token_limit, saved.window_start_hour, saved.window_end_hour], [12000, 22, 6]);

  assert.deepEqual([await ChaptersApi.toggleLlmPause(true), await ChaptersApi.toggleLlmPause(false)], [true, false]);
  pauseMismatch = true;
  await assert.rejects(() => ChaptersApi.toggleLlmPause(true));

  const usage = await ChaptersApi.fetchLlmUsage();
  assert.deepEqual([usage.today.tokens, usage.by_task_all_time[0].key, usage.by_task_all_time[0].tokens], [65, 'search', 22]);
  assert.notEqual(usage.by_task_all_time[0].key, '0');

  const est = await ChaptersApi.estimateBackfill(7);
  assert.deepEqual([est.pending_total, est.batch_count, est.est_tokens, est.est_cny], [17, 7, 11200, 0.014]);
  assert.notEqual(est.currency, 'USD');
  assert.equal(est.est_cost_usd, undefined);

  calls = [];
  storageWrites = 0;
  const staleSave = ChaptersApi.saveAiConfig({ llm_model: 'stale-model' });
  sessionVer++;
  storeI.user = 'http://synth-b.local';
  await assert.rejects(staleSave, /登录状态已变化/);
  assert.deepEqual([calls.length, storageWrites], [0, 0]);
  storeI.user = BASE;
});

test('Status-only badge matches full config without profile snapshots, stale sessions or overriding a save', async () => {
  const badges = () => ['Known', 'Configured', 'Paused', 'Ready', 'Model'].map(k => appMap.get('amaneAi' + k));
  for (const config of [
    { base_url: 'https://example.invalid', has_api_key: true, model: 'v1', paused: true },
    { base_url: 'http://127.0.0.1:11434', has_api_key: false, model: 'local' },
    { base_url: '', model: '', llm_configured: false },
    { llm_model: 'legacy', llm_configured: true, paused: false },
  ]) {
    router = (_method, url) => url.endsWith('/llm/profiles')
      ? JSON.stringify({ ok: true, items: [{ name: 'active', active: true }] })
      : JSON.stringify({ ok: true, config });
    appMap.clear();
    const complete = await ChaptersApi.fetchAiConfig();
    if (complete.is_v1) assert.equal(complete.active_profile_name, 'active');
    const expected = badges();
    calls = []; appMap.clear();
    await ChaptersApi.refreshAiStatus();
    assert.deepEqual(badges(), expected);
    assert.deepEqual(calls.map(v => v.url), [BASE + '/api/user/ai/config']);
  }
  let send;
  router = () => new Promise(resolve => { send = resolve; });
  const older = ChaptersApi.refreshAiStatus();
  ChaptersApi.syncAiStatusStorage({ llm_configured: true, paused: false, llm_model: 'saved' });
  send(JSON.stringify({ ok: true, config: { model: 'stale' } }));
  await older;
  assert.deepEqual(badges(), [true, true, false, true, 'saved']);
  const switched = ChaptersApi.refreshAiStatus();
  ++sessionVer;
  send(JSON.stringify({ ok: true, config: { model: 'other-user' } }));
  await assert.rejects(switched, /登录状态已变化/);
  assert.equal(badges().at(-1), 'saved');
});
