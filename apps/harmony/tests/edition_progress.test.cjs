// Execute the actual pure ArkTS adapters with the repository's existing TypeScript toolchain.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const ts = require('../../web/node_modules/typescript');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

function adapter(name) {
  const source = readFileSync(join(__dirname, '../entry/src/main/ets/common', name + '.ets'), 'utf8');
  const exports = {};
  vm.runInNewContext(ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 }
  }).outputText, { exports, require(path) {
    assert.ok(path === './Types' || path === './Parts');
    return adapter(path.slice(2));
  } });
  return exports;
}

const safe = adapter('Safe');
const plan = adapter('EditionProgress');
function mockDetail(extra = {}) {
  return safe.safeDetail({
    id: 7, number: 'DEMO-7', runtime: 120, canonical_key: 'DEMO-7',
    files: [{ id: 11, path: '/media/editA.mp4' }, { id: 22, path: 'F:\\演示\\editB.mp4' }],
    resume_status: 'matched', resume_file_key: 'f22', position: 41.5, duration: 130,
    resume_versions: [
      { file_key: 'f11', position: 18.25, duration: 120, label: 'A' },
      { file_key: 'f22', position: 41.5, duration: 130, label: 'B' }
    ], ...extra,
  });
}
const none = () => false;

test('runtime seconds are converted once; old clients without metadata use minutes', () => {
  const d = mockDetail();
  assert.equal(d.runtime, 2);
  assert.equal(safe.safeDetail(d).runtime, 2);
  assert.equal(safe.safeItem({runtime: 120}).runtime, 120);
  assert.equal(safe.safeItem({runtime: 120, runtime_sec: 120}).runtime, 2);
});

test('history targets its edition over a saved default; selecting here overrides both', () => {
  const d = mockDetail();
  const last = plan.resolveDetailPrimaryPlan(d, 'f11', none);
  assert.equal(last.fileKey, 'f22');
  assert.equal(last.fileName, 'editB.mp4');
  assert.equal(last.position, 41.5);
  assert.equal(plan.resolveDetailPrimaryPlan(d, 'f11', none, true).position, 18.25);
  assert.equal(plan.resolveAutoplayPlan(d, 'f11', '', 0, '', none).position, 0);
  assert.equal(plan.resolveAutoplayPlan(d, 'f11', '', 12.625, '', none).position, 12.625);
  assert.equal(plan.resolveAutoplayPlan(d, '', '', -1, 'f11', none).position, 41.5);
});

test('an unavailable edition never silently plays another or borrows its position', () => {
  const d = mockDetail({ files: [{id: 11, path: 'A'}, {id: 22, path: 'B', is_online: false}] });
  assert.equal(plan.resolveDetailPrimaryPlan(d, 'f11', none).needPicker, true);
  assert.equal(plan.resolveDetailPrimaryPlan(d, '', k => k === 'f22').position, 41.5);
  assert.equal(plan.resolveSwitchTargetPosition(d, 'f11', 45), 18.25);
  assert.equal(plan.resolveSwitchTargetPosition(undefined, 'f22', 11), 11);
  assert.equal(plan.resolveSwitchTargetPosition(d, 'f33', 0), 0);
  const missing = mockDetail({ resume_status: 'unmatched', resume_file_key: 'f33' });
  assert.equal(plan.resolveDetailPrimaryPlan(missing, 'f11', none).needPicker, true);
});

test('unassigned history can only resume on a sole edition; explicit zero beats stale progress', () => {
  const old = { resume_versions: [], resume_status: '', resume_file_key: '', position: 36 };
  assert.equal(plan.resolveDetailPrimaryPlan(mockDetail(old), 'f22', none).needPicker, true);
  const solo = mockDetail({ ...old, files: [{id: 11, path: 'A'}] });
  assert.equal(plan.resolveDetailPrimaryPlan(solo, '', none).position, 36);
  const reset = mockDetail({resume_versions: [{file_key: 'f22', position: 0, duration: 130}]});
  assert.equal(plan.resolveSwitchTargetPosition(reset, 'f22', 28), 0);
  assert.equal(plan.resolveEditionPosition(reset, 'f22').source, 'version');
  assert.equal(plan.normalizeResumePos(Infinity), 0);
});

test('actor previews leave views for stills and play each visible work only once', () => {
  const { spacedStillMotion } = adapter('StillMotion');
  const picks = (urls, keys = urls) => [...spacedStillMotion(urls, keys)];
  assert.deepEqual(picks([]), []);
  assert.deepEqual(picks(['a', 'b', 'c']), ['', 'b', '']);
  assert.deepEqual(picks(['a', '', '']), ['a', '', '']);
  assert.deepEqual(picks(['a', 'b', 'c', 'd', 'e']), ['', 'b', '', '', 'e']);
  assert.deepEqual(picks(['a', 'b', 'c', 'd', 'e'], ['1', '2', '3', '4', '2']), ['', 'b', '', 'd', '']);
  assert.deepEqual(picks(['a', 'b', 'c', 'd'], ['1', '2', '3', '2']), ['', 'b', '', '']);
  assert.deepEqual(picks(['a', '', '', 'b']), ['a', '', '', 'b']);
});
