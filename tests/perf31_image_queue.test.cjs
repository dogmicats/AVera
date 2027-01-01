'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('../apps/web/node_modules/typescript');

test('image scheduling leaves two HTTP/1 slots free, prioritizes eager, cancels old walls and skips hidden cards', async () => {
  const js = ts.transpileModule(fs.readFileSync('apps/web/src/adapters/imageQueue.ts', 'utf8'),
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
  let notify;
  class Observer {
    constructor(fn) { notify = fn; }
    observe() {}
    unobserve() {}
  }
  const { scheduleImage } = new Function('window', 'IntersectionObserver', 'exports', js + '; return exports;')(
    { location: new URL('https://local.invalid/') }, Observer, {});
  class Picture extends EventTarget {
    removeAttribute(name) { delete this[name]; }
  }
  const pics = Array.from({ length: 11 }, () => new Picture());
  const cancel = pics.map((p, i) => scheduleImage(p, i < 4 ? '/api/v1/media/proxy?b=' + i : '/img/' + i, i === 10));
  notify(pics.slice(0, 9).map(target => ({ target, isIntersecting: true })));
  await Promise.resolve();
  assert.deepEqual(pics.flatMap((p,i) => p.src ? [i] : []), [0,1,4,10]);
  cancel[2]();
  cancel[4]();
  pics[0].dispatchEvent(new Event('error'));
  pics[0].dispatchEvent(new Event('load'));
  await Promise.resolve();
  assert.deepEqual(pics.flatMap((p,i) => p.src ? [i] : []), [0,1,3,5,10]);
  cancel.forEach(fn => fn());
  await Promise.resolve();
  assert.ok(pics.every(p => !p.src));
  const frames = pics.slice(0, 5).map((node, i) => scheduleImage(node, '/api/user/chapters/9/thumb/' + i, true));
  const poster = scheduleImage(pics[10], '/img/poster', true);
  await Promise.resolve();
  assert.deepEqual(pics.flatMap((p,i) => p.src ? [i] : []), [0,1,10]);
  frames.forEach(fn => fn());
  poster();
  const direct = scheduleImage(pics[0], 'data:image/webp;base64,FAKE', false);
  assert.match(pics[0].src, /^data:/);
  direct();
});
