// Exercise the actual ArkTS selection and detail normalization. No UI runtime required.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const ts = require('../../web/node_modules/typescript');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

function adapter(name, changes = []) {
  const input = readFileSync(join(__dirname, '../entry/src/main/ets/common', name + '.ets'), 'utf8');
  const code = ts.transpileModule(input, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 }
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, {
    exports,
    require(path) {
      assert.ok(path === './Types' || path === './Parts');
      return adapter(path.slice(2));
    },
    AppStorage: {setOrCreate(key, v) {
      assert.equal(key, 'averaTonightEpoch');
      assert.ok(Number.isInteger(v)); // No names or selected IDs in global storage.
      changes.push(v);
    }},
  });
  return exports;
}

test('24 choices stay ordered through duplicates, capacity and late responses', () => {
  const changes = [];
  const {Tonight: queue, TonightToggleResult: result} = adapter('Tonight', changes);
  for (const invalid of [0, -1, NaN, 2.2]) assert.equal(queue.toggle(invalid), result.INVALID);
  const ids = Array.from({length: 24}, (_, i) => 24 - i);
  for (const id of ids) assert.equal(queue.toggle(id), result.ADDED);
  const rev = queue.revision();
  assert.equal(queue.toggle(25), result.FULL);
  assert.ok(queue.add(1));
  assert.equal(queue.revision(), rev);
  const list = queue.ids();
  list.pop();
  assert.deepEqual([...queue.ids()], ids);
  queue.remove(3);
  queue.add(3);
  const kept = new Set(ids.filter(x => x !== 3 && x !== 9));
  assert.equal(queue.removeMissing(ids, kept, rev), 1);
  assert.equal(queue.ids().at(-1), 3);
  assert.equal(queue.count(), 23);
  assert.deepEqual(changes, [...new Set(changes)].sort((a,b) => a - b));
});

test('Undo can only remove a selection owned by that swipe, even after switching accounts', () => {
  const {Tonight: queue} = adapter('Tonight');
  queue.add(10);
  const first = queue.revision();
  queue.undoAdd(10, 0); // duplicate swipe
  assert.ok(queue.contains(10));
  queue.remove(10);
  queue.add(10);
  queue.undoAdd(10, first);
  assert.ok(queue.contains(10));
  const prior = queue.revision();
  queue.reset();
  assert.ok(queue.isEmpty());
  queue.add(10);
  const added = queue.revision();
  queue.undoAdd(10, prior);
  assert.ok(queue.contains(10));
  const details = queue.detailsRevision();
  queue.detailChanged(11);
  assert.equal(queue.detailsRevision(), details);
  queue.detailChanged(10);
  assert.ok(queue.detailsRevision() > details);
  queue.undoAdd(10, added);
  assert.ok(queue.isEmpty());
});

test('Explicit lack of files differs from missing data and an offline source', () => {
  const {safeDetail, safeItem} = adapter('Safe');
  const film = {id:7, canonical_key:'QA-7', number:'', runtime:120, files:[]};
  assert.equal(safeDetail(film).source_count, -1);
  assert.equal(safeDetail({id:1, number:'legacy'}).source_count, undefined);
  const pending = safeDetail({...film,source_count:0});
  assert.equal(pending.source_count, 0);
  assert.equal(pending.lookup_code, 'QA-7');
  assert.equal(safeDetail(pending).runtime, 2);
  assert.equal(safeDetail(pending).lookup_code, 'QA-7');
  const remote = safeDetail({...film, source_count:1, files:[{id:91,is_online:false}]});
  assert.equal(remote.files[0].is_online, false);
  assert.equal(remote.source_count, 1);
  const base = {id:7, title:'Evening', number:'QA-7', runtime:120, canonical_key:'QA-7'};
  for (const invalid of [undefined, null, -1, '0', NaN, 0.5]) {
    const legacy = safeItem({...base, source_count:invalid, is_online:false});
    assert.equal(legacy.source_count, undefined);
    assert.equal(legacy.is_online, undefined);
    assert.equal(legacy.cover_hint, undefined);
  }
  const metadata = safeItem({...base, source_count:0, is_online:true});
  assert.equal(metadata.source_count, 0);
  assert.equal(metadata.is_online, false);
  assert.equal(metadata.cover_hint.title, base.title);
  assert.equal(safeItem(metadata).runtime, 2);
  const offline = safeItem({...base, source_count:2, is_online:false, poster:'/poster'});
  assert.equal(offline.is_online, false);
  assert.equal(offline.source_count, 2);
  assert.equal(offline.poster, '/poster');
  const online = safeItem({...base, source_count:1, is_online:true});
  assert.equal(online.is_online, true);
  assert.equal(online.cover_hint, undefined);
});
