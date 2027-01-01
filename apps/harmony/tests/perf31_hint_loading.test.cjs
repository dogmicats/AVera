'use strict';

// Run the shipped ArkTS methods with fake transport and disk boundaries. Actual
// ArkUI image delivery and cookie handling still require device verification.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../../web/node_modules/typescript');

const base = 'https://fixture.invalid';
const read = name => fs.readFileSync(path.join(__dirname, '../entry/src/main/ets', name + '.ets'), 'utf8');

function compile(source, result, mocks) {
  const js = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  return new Function(...Object.keys(mocks), js + '\nreturn ' + result)(...Object.values(mocks));
}

function methods(input, names, mocks) {
  const body = names.map(name => {
    const found = input.match(new RegExp('^  (?:private )?(?:async )?' + name + '\\([^]*?\\n  \\}', 'm'));
    assert.ok(found, 'missing method ' + name);
    return found[0];
  }).join('\n');
  return compile('class Page {\n' + body + '\n}', 'new Page()', mocks);
}

function declaration(file, name, mocks) {
  const found = read(file).match(new RegExp('^(?:export )?((?:async )?(?:function|class) ' + name + '\\b[^]*?\\n\\})', 'm'));
  assert.ok(found, 'missing declaration ' + name);
  return compile(found[1], name, mocks);
}

function fixture() {
  let epoch = 1;
  const requests = [];
  const Store = { I: {
    user: base, ready: true, token: 'fixture',
    captureSession: () => ({ accountEpoch: epoch, userId: epoch, serverId: 'test', tokenHash: String(epoch) }),
    isSessionCurrent: session => session.accountEpoch === epoch,
  } };
  const send = method => (url, token, body) => new Promise((resolve, reject) => {
    requests.push({ method, url, body, authorized: token === Store.I.token,
      reply: data => resolve(JSON.stringify(data)), fail: () => reject(new Error('offline')) });
  });
  return {
    requests, switchAccount() { epoch++; Store.I.token = 'fixture-' + epoch; },
    mocks: { Store, pageSession: () => String(epoch), AppConfig: { ENABLE_INGEST: true },
      httpGet: send('GET'), httpPost: send('POST') },
  };
}

for (const [file, probe] of [['VisualChannelsPage', 'probeVisionOnboarding'], ['SearchPage', 'probeVisionOnboard']]) {
  test(file + ' reads only onboarding data and keeps the existing dismiss action', async () => {
    const { requests, mocks } = fixture();
    const input = read('pages/' + file);
    assert.equal(input.split('this.' + probe + '();').length - 1, 1, 'one entry probe per page');
    const names = [probe, 'dismissVisionOnboard'];
    if (input.includes('private pageSessionSig(')) names.push('pageSessionSig');
    const page = methods(input, names, mocks);
    page.alive = true;
    const load = page[probe]();
    assert.equal(requests.length, 1);
    const first = requests[0];
    assert.equal(first.method, 'GET');
    assert.equal(first.url, base + '/api/user/vision/engine?onboarding_only=1');
    assert.ok(first.authorized);
    first.reply({ need_onboarding: true, hardware: { best_tier_label: 'test-tier' }, free_mb: 1234 });
    await load;
    assert.equal(page.veNeedOnboard, true);
    assert.equal(page.veTierLabel, 'test-tier');
    if (file === 'VisualChannelsPage') assert.equal(page.veFreeMb, 1234);
    const dismiss = page.dismissVisionOnboard();
    assert.equal(page.veNeedOnboard, false);
    assert.equal(requests.length, 2);
    assert.equal(requests[1].method, 'POST');
    assert.equal(requests[1].url, base + '/api/user/vision/engine/onboard-dismiss');
    assert.ok(requests[1].authorized);
    requests[1].reply({ ok: true });
    await dismiss;
  });
}

test('library group chips keep counts and pin state without asking for signed previews', async () => {
  const { mocks, requests } = fixture();
  const fetch = declaration('common/SmartGroupsApi', 'fetchSmartGroups', mocks);
  const groups = fetch();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, base + '/api/v1/groups?include_previews=false');
  assert.ok(requests[0].authorized);
  const items = [{ group_key: 'group', name: 'Fixture', pinned: false, item_count: 17 }];
  requests[0].reply({ items });
  assert.deepEqual(await groups, items);
});

test('gallery sizes protected images without disk backfill and caches only sized legacy images', () => {
  const disk = [];
  const store = methods(read('common/Store'), ['imgPlain', 'img'], {
    imgCacheUrl: url => { disk.push(url); return url; },
  });
  store.user = base;
  const thumb = declaration('pages/VisualChannelsPage', 'galleryThumb', { Store: { I: store } });
  const image = '/api/v1/gallery/images/73/' + 'a'.repeat(32) + '?v=1';
  assert.equal(thumb(image, 360), base + image + '&w=360');
  assert.equal(thumb(base + image, 240), base + image + '&w=240');
  assert.equal(thumb(image + '&w=480', 240), base + image + '&w=480');
  assert.equal(thumb('', 360), '');
  assert.deepEqual(disk, []);
  const legacy = '/img?sig=fixture';
  assert.equal(thumb(legacy, 240), base + legacy + '&w=240');
  assert.equal(thumb(legacy + '&w=480', 240), base + legacy + '&w=480');
  assert.deepEqual(disk, [base + legacy + '&w=240', base + legacy + '&w=480']);
});

test('concurrent triage callers join only within a session and stale replies cannot replace new libraries', async () => {
  const { mocks, requests, switchAccount } = fixture();
  const api = declaration('ext/ingest/IngestTriage', 'IngestTriageApi', mocks);
  const first = api.loadTriageLibs(), joined = api.loadTriageLibs();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, base + '/api/user/ingest/triage/config');
  switchAccount();
  const current = api.loadTriageLibs();
  assert.equal(requests.length, 2);
  requests[1].reply({ enabled: true, triage_libs: [8] });
  assert.deepEqual(await current, [8]);
  requests[0].reply({ enabled: true, triage_libs: [7] });
  assert.deepEqual(await Promise.all([first, joined]), [[], []]);
  assert.equal(api.isTriageLib([7]), false);
  assert.equal(api.isTriageLib([8]), true);
  assert.deepEqual(await api.loadTriageLibs(), [8]);
  assert.equal(requests.length, 2);
  switchAccount();
  assert.equal(api.isTriageLib([8]), false);
  const next = api.loadTriageLibs(), shared = api.loadTriageLibs();
  assert.equal(requests.length, 3);
  requests[2].reply({ enabled: true, triage_libs: [9] });
  assert.deepEqual(await Promise.all([next, shared]), [[9], [9]]);
  assert.equal(api.isTriageLib([8]), false);
  assert.equal(api.isTriageLib([9]), true);
});

test('disabled triage does no work and a failed shared lookup permits a retry', async () => {
  const { mocks, requests } = fixture();
  const api = declaration('ext/ingest/IngestTriage', 'IngestTriageApi', mocks);
  mocks.AppConfig.ENABLE_INGEST = false;
  assert.deepEqual(await api.loadTriageLibs(), []);
  assert.equal(requests.length, 0);
  mocks.AppConfig.ENABLE_INGEST = true;
  const first = api.loadTriageLibs(), joined = api.loadTriageLibs();
  assert.equal(requests.length, 1);
  requests[0].fail();
  await Promise.all([first, joined]);
  const retry = api.loadTriageLibs();
  assert.equal(requests.length, 2);
  requests[1].reply({ enabled: true, triage_libs: [5] });
  assert.deepEqual(await retry, [5]);
});
