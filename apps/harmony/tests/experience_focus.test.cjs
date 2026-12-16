// Exercise the shipped ArkTS implementation with deterministic page lifecycle events.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const ts = require('../../web/node_modules/typescript');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const code = ts.transpileModule(
  readFileSync(join(__dirname, '../entry/src/main/ets/common/ExperienceFocus.ets'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } }
).outputText;
const flush = () => new Promise(resolve => setImmediate(resolve));
function pending() {
  const result = {};
  result.wait = new Promise((ok, fail) => Object.assign(result, {ok, fail}));
  return result;
}
function screen() {
  const posts = [], gets = [], timers = new Map();
  const exports = {};
  let seq = 0;
  vm.runInNewContext(code, {
    exports,
    setTimeout(fn, duration) { timers.set(++seq, {fn, duration}); return seq; },
    clearTimeout(id) { timers.delete(id); },
    require(path) {
      assert.equal(path, './Http');
      return {
        HttpError: class extends Error {},
        httpPost(_url, _token, body) {
          const op = pending();
          posts.push({...op, body: JSON.parse(body)});
          return op.wait;
        },
        httpGet() {
          const op = pending();
          gets.push(op);
          return op.wait;
        }
      };
    }
  });
  const service = exports.ExperienceFocus;
  const session = {baseUrl: 'https://preview.invalid', token: '', ready: true, loggedIn: true, accountKey: 'first'};
  service.bindSessionProvider(() => ({...session}));
  function tick(duration) {
    for (const [id, job] of [...timers]) if (job.duration === duration && timers.delete(id)) job.fn();
  }
  return {service, session, posts, gets, tick, timers};
}

test('visible items are coalesced and a mounted player resumes its priority after foreground', async () => {
  const {service, tick, posts, timers} = screen();
  service.setHomeHero('home', 5, true);
  service.setCardVisible(service.nextCardKey(), 8, true);
  service.setCardVisible(service.nextCardKey(), 5, true);
  tick(450);
  assert.deepEqual(posts[0].body.visible_ids, [5, 8]);
  posts[0].ok('{}');
  await flush();
  service.enterPlayer('play', 8);
  tick(120);
  const before = posts[1];
  assert.equal(before.body.playing, true);
  assert.deepEqual(before.body.visible_ids, []);
  service.onBackground();
  assert.equal(timers.size, 0);
  assert.equal(posts.length, 3);
  const clear = posts[2];
  assert.deepEqual(clear.body, {
    view_id: before.body.view_id, sequence: before.body.sequence + 1,
    visible_ids: [], nearby_ids: [], playing: false,
  });
  service.onBackground();
  tick(18000);
  assert.equal(posts.length, 3);
  service.onForeground();
  tick(120);
  assert.equal(posts.length, 4);
  assert.deepEqual(posts[3].body, {...before.body, sequence: clear.body.sequence + 1});
  // The response from the previous foreground must not unlock another pending request.
  before.ok('{}');
  await flush();
  service.leavePlayer('play');
  tick(120);
  tick(450);
  assert.equal(posts.length, 4);
  clear.ok('{}');
  await flush();
  tick(450);
  assert.equal(posts.length, 4);
  posts[3].ok('{}');
  await flush();
  tick(120);
  tick(450);
  assert.equal(posts.length, 5);
  assert.deepEqual(posts[4].body, {
    view_id: before.body.view_id, sequence: posts[3].body.sequence + 1,
    visible_ids: [5, 8], nearby_ids: [], playing: false,
  });
});

test('switch before the first debounce drops the old screen and in-flight capabilities', async () => {
  const {service, session, posts, gets, tick} = screen();
  service.setHomeHero('home', 1, true);
  const first = service.fetchCapabilities(1);
  session.accountKey = 'second';
  service.syncSession();
  tick(450);
  assert.equal(posts.length, 0);
  gets[0].ok(JSON.stringify({story: true, cached_story_styles: ['past']}));
  const old = await first;
  assert.equal(old.story, false);
  assert.deepEqual([...old.cached_story_styles], []);
  service.setHomeHero('home', 2, true);
  tick(450);
  assert.deepEqual(posts[0].body.visible_ids, [2]);
  const fresh = service.fetchCapabilities(1);
  const same = service.fetchCapabilities(1);
  assert.equal(gets.length, 2);
  gets[1].ok(JSON.stringify({story: false, cached_story_styles: ['ready', 'ready']}));
  assert.deepEqual([...(await fresh).cached_story_styles], ['ready']);
  assert.deepEqual([...(await same).cached_story_styles], ['ready']);
});

test('a screen going empty during the first request releases its work promptly', async () => {
  const {service, posts, tick, timers} = screen();
  service.setHomeHero('home', 8, true);
  tick(450);
  service.removeHomeHero('home');
  posts[0].ok('{}');
  await flush();
  tick(450);
  assert.deepEqual(posts[1].body.visible_ids, []);
  assert.equal(posts[1].body.view_id, posts[0].body.view_id);
  posts[1].ok('{}');
  await flush();
  assert.equal(timers.size, 0);
});

test('invalidating capabilities while an old request is pending cannot repopulate the cache', async () => {
  const {service, gets} = screen();
  const before = service.fetchCapabilities(2);
  service.invalidateCapabilities(2);
  const fresh = service.fetchCapabilities(2);
  assert.equal(gets.length, 2);
  gets[1].ok(JSON.stringify({story: false}));
  assert.equal((await fresh).story, false);
  gets[0].ok(JSON.stringify({story: true}));
  assert.equal((await before).story, false);
  assert.equal((await service.fetchCapabilities(2)).story, false);
  assert.equal(gets.length, 2);
});
