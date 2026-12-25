const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.resolve(__dirname, '../../web/node_modules/typescript'));

function loadTs(relPath) {
  const full = path.resolve(__dirname, '..', relPath);
  const src = fs.readFileSync(full, 'utf8');
  const out = ts.transpileModule(src, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
    },
    fileName: full,
  }).outputText;
  const mod = { exports: {} };
  const ctx = vm.createContext({
    module: mod,
    exports: mod.exports,
    require: (spec) => {
      if (spec.endsWith('Types') || spec.endsWith('Types.ets')) return {};
      if (spec.includes('MediaUrl')) return { normUrl: (s) => String(s || '') };
      return {};
    },
    console,
  });
  vm.runInContext(out, ctx, { filename: full });
  return mod.exports;
}

test('Safe.ets preserves category_rows, group_key, story metadata, and history display fields', () => {
  const safe = loadTs('entry/src/main/ets/common/Safe.ets');

  const home = safe.safeHome({
    hero: [],
    continue: [],
    recommend: [],
    banners: [],
    rows: [{ kind: 'lib', id: '1', title: 'R1', library_id: 1, group_key: 'g1', name: 'Row1', count: 1, items: [{ id: 1, number: 'ABC-001', title: 'T1' }] }],
    category_rows: [{ kind: 'group', id: 'g_pin', title: 'Pinned', library_id: 0, group_key: 'pinned_key', name: 'Pinned', count: 1, items: [{ id: 2, number: 'ABC-002', title: 'T2' }] }],
    libraries: [{ id: 1, key: 'lib_a', name: 'Lib A', count: 5, cover: '/c.webp' }],
    generated_at: '2026-12-25T00:00:00Z',
  });
  assert.equal(home.rows[0].group_key, 'g1');
  assert.equal(home.category_rows.length, 1);
  assert.equal(home.category_rows[0].group_key, 'pinned_key');
  assert.equal(home.libraries[0].key, 'lib_a');

  const detail = safe.safeDetail({
    id: 9,
    number: 'XYZ-009',
    title: 'Translated',
    original_title: 'Original JP',
    display_title: 'XYZ-009 Translated',
    has_chapters: true,
    chapter_count: 6,
    has_story: true,
    story_styles: ['sweet', 'noir'],
    plot_summary: 'Plot text',
    plot_tags: ['tagA', 'tagB'],
  });
  assert.equal(detail.has_story, true);
  assert.equal(detail.chapter_count, 6);
  assert.deepEqual(Array.from(detail.story_styles), ['sweet', 'noir']);
  assert.equal(detail.plot_summary, 'Plot text');
  assert.deepEqual(Array.from(detail.plot_tags), ['tagA', 'tagB']);
  assert.equal(detail.original_title, 'Original JP');

  const hist = safe.safeHistory([{
    id: 9,
    number: 'XYZ-009',
    title: 'Translated',
    original_title: 'Original JP',
    display_title: 'XYZ-009 Translated',
    actors: ['Actor A'],
    release: '2026-01-01',
    studio: 'Studio S',
    series: 'Series X',
    poster: '/p.webp',
    fanart: '/f.webp',
    position: 120,
    duration: 3600,
    played_at: '2026-12-25T00:00:00Z',
    finished: false,
    marks: ['中字'],
  }]);
  assert.equal(hist[0].original_title, 'Original JP');
  assert.deepEqual(Array.from(hist[0].actors), ['Actor A']);
  assert.equal(hist[0].studio, 'Studio S');
  assert.equal(hist[0].series, 'Series X');
});
