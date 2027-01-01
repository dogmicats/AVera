'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../apps/web/node_modules/typescript');
const read = name => fs.readFileSync(path.join(__dirname, '../apps/web/src/', name), 'utf8');

function make() {
  const code = ts.transpileModule(read('adapters/radarRetry.ts'), {
    compilerOptions: {target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.CommonJS},
  }).outputText;
  const pending=new Map(), seen=[], failed=[];
  const scheduleImage=(img,src,eager)=>{
    assert.equal(eager,true);
    assert.ok(!pending.has(src));
    pending.set(src,img);
    seen.push(src);
    assert.ok(pending.size<=2);
    return ()=>pending.delete(src);
  };
  const mod={};
  new Function('exports','require','Image',code)(mod,()=>({scheduleImage}),class {});
  const paths=Array.from({length:11},(_,i)=>'/api/v1/media/proxy?sig=test'+i);
  const ac=new AbortController();
  function run(recover,urls=paths) {
    return mod.retryRadarSources(urls,x=>x,ac.signal,recover,x=>failed.push(x));
  }
  return {run,ac,paths,pending,seen,failed};
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));

test('eleven failures use six rounds, reserve slots, run recovery immediately and stop',async()=>{
  const {run,paths,pending,seen,failed}=make();
  let calls=0;
  const result=run(async()=>{calls++;return [paths[0],'https://example.invalid/art','/api/v1/pool/art/2/x']});
  await tick();
  assert.equal(calls,1);
  for(let i=0;i<6;i++){
    assert.equal(pending.size,i===5?1:2);
    for(const img of [...pending.values()])img.onerror();
    await tick();
  }
  assert.equal(await result,undefined);
  assert.deepEqual(seen,paths);
  assert.deepEqual(failed,paths);
  assert.equal(pending.size,0);
});
test('a working signed fallback stops outstanding failures and late recovery',async()=>{
  const {run,paths,pending,seen,failed}=make();
  let finish;
  const result=run(()=>new Promise(r=>{finish=r}));
  await tick();
  const good=pending.get(paths[1]);
  good.naturalWidth=14;
  good.onload();
  assert.equal(await result,paths[1]);
  finish(['/api/v1/media/proxy?sig=another']);
  await tick();
  assert.equal(pending.size,0);
  assert.deepEqual(seen,paths.slice(0,2));
  assert.deepEqual(failed,[]);
});
test('end of old list still waits for recovered alternative, zero width does not count',async()=>{
  const {run,paths,pending,seen}=make();
  let finish;
  const result=run(()=>new Promise(r=>{finish=r}),[paths[0],paths[0]]);
  pending.get(paths[0]).onload();
  await tick();
  finish([paths[1]]);
  await tick();
  pending.get(paths[1]).naturalWidth=16;
  pending.get(paths[1]).onload();
  assert.equal(await result,paths[1]);
  assert.equal(seen.length,2);
});
test('unmount cancels both reads and never poisons new session',async()=>{
  const {run,ac,pending,failed}=make();
  const result=run(async()=>[]);
  ac.abort();
  assert.equal(await result,undefined);
  assert.equal(pending.size,0);
  assert.deepEqual(failed,[]);
});

test('mine has no subordinate fan-out until main results, direct tab and failure never wait',()=>{
  const src=read('pages/MinePage.tsx');
  function expr(name,args){
    const code=src.split('const '+name+' = ')[1].split(';')[0];
    return new Function(...args,'return '+code);
  }
  const stats=expr('favoritesSettled',['route','favorites']);
  const counts=expr('secondaryReady',['active','movies']);
  for(const [sub,query,ready] of [['movies',{},false],['stills',{},true],['movies',{data:{}},true],
    ['movies',{isError:true},true],['movies',{isPaused:true},true]]) {
    assert.equal(Boolean(stats({tab:'favorites',sub},query)),ready);
    assert.equal(Boolean(counts(sub,query)),ready);
  }
  assert.ok(stats({tab:'stats'},{}));
  assert.match(src,/enabled: !transport.isDemoMode\(\) && secondaryReady/);
  assert.equal(src.match(/useFavoriteFacets\('\w+', secondaryReady\)/g).length,3);
});
