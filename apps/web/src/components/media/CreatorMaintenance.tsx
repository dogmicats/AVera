import { useState } from 'react';
import { transport } from '@/adapters/transport';
import { uploadCustomCover, type CreatorV1 } from '@/api/averaV1';

type Group = { corroborated: number; key: string; folder: string; library: string; hint: string; count: number; existing: number; protected: number; can_remember: boolean; revision: string };
type Preview = Group & { works: { id: number; title: string; file: string; size: number; canonical_key: string }[] };
type Summary = {
  groups: Group[];
  people: { id: number; name: string; handle: string }[];
  rules: { package: string; label: string; name: string }[];
  batches: { id: number; label: string; count: number; created_at: string }[];
  covers: { paused: boolean; busy: boolean; count: number; attempts: number; cap: number; missing: number; eligible: number; reasons: Record<string, number>; cooling: boolean };
};
const url = '/api/v1/creator-maintenance';
const button = 'rounded-full px-3 py-2 bg-[var(--soft)] text-[var(--ink)] disabled:opacity-45 cursor-pointer';
const field = 'rounded-xl p-2 min-w-0 bg-[var(--card)] border border-[var(--stroke)] text-white w-full';
const why: Record<string, string> = { locked: '人工锁定', cooldown: '网盘冷却', file_missing: '文件不可达', unavailable: '读取失败', unsupported: '片段无法解码', extract_failed: '取帧失败' };
const failure = (e: unknown) => e instanceof Error ? e.message : '操作未完成，请刷新后重试';

export function CreatorMaintenance({ changed }: { changed: () => void }) {
  const [data, setData] = useState<Summary>();
  const [preview, setPreview] = useState<Preview>();
  const [ids, select] = useState<number[]>([]);
  const [target, choose] = useState('');
  const [name, setName] = useState('');
  const [filter, search] = useState('');
  const [remember, setRule] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, say] = useState('');
  const person = data?.people.find(p => String(p.id) === target);
  const label = person?.name ?? (target === 'new' ? name.trim() : '');
  const covers = data?.covers;
  const all = !!preview && ids.length === preview.works.length;
  const load = async () => setData(await transport.request<Summary>(url));
  async function run(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true); say('');
    try { await action(); } catch (e) { say(failure(e)); } finally { setBusy(false); }
  }
  function open(key: string) {
    void run(async () => {
      const p = await transport.request<Preview>(url+'/packages/'+key);
      setPreview(p); select([]); setRule(false); choose(''); setName(''); search('');
    });
  }
  async function addImage(key: string, file: File) {
    if (file.size > 8 * 1024 * 1024 || !['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) throw new Error('请选择 8 MB 内的 JPG、PNG 或 WebP 图片');
    const source = await createImageBitmap(file);
    const scale = Math.min(1, 1280 / Math.max(source.width, source.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(source.width * scale);
    canvas.height = Math.round(source.height * scale);
    const context = canvas.getContext('2d');
    if (!context) { source.close(); throw new Error('此设备无法处理图片'); }
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    source.close();
    await uploadCustomCover(key, canvas.toDataURL('image/jpeg', 0.88), true);
    changed(); say('已保存个人封面，原文件保持不变');
  }
  function update(path: string, body?: object) {
    void run(async () => {
      const result = await transport.request<{ count?: number }>(url+path, {
        method: path.startsWith('/rules/') ? 'DELETE' : 'POST', body: body ? JSON.stringify(body) : undefined,
      });
      setPreview(undefined); changed();
      say(result.count ? (path === '/claim' ? '已归入 ' : '已撤销 ') + result.count + ' 部' : '设置已更新');
      try { await load(); } catch { setData(undefined); say('操作已保存，请刷新查看最新结果'); }
    });
  }
  return <details className="glass-card my-3 p-3 text-sm min-w-0" onToggle={e => {
    if (e.currentTarget.open && !data) void run(load);
  }}>
    <summary className="cursor-pointer font-semibold text-[var(--ink)]">整理创作者 · 认领作品与补图</summary>
    {status && <p role="status" className="mt-2 text-[var(--gold)] break-words">{status}</p>}
    <fieldset disabled={busy} className="min-w-0 mt-3 space-y-3">
      <button className={button} onClick={() => void run(async () => { setPreview(undefined); await load(); })}>{busy ? '请稍候…' : '刷新整理进度'}</button>
      {covers && <div className="space-y-1">
        <p>全库云盘补图 · {covers.paused ? '已暂停' : covers.busy ? '正在让出播放或传输带宽' : covers.cooling ? '冷却中' : covers.attempts >= covers.cap ? '今日额度已用完' : '空闲时自动补图'}</p>
        <p>缺图 {covers.missing} 部 · 可处理 {covers.eligible} 部 · 今日补齐 {covers.count} 部 · 尝试 {covers.attempts}/{covers.cap}</p>
        <p className="text-xs text-[var(--text-dim)]">{Object.entries(covers.reasons).map(([k,v]) => (why[k] ?? '暂缓') + ' ' + v + ' 个文件').join(' · ')} 暂缓的作品可在详情页自选封面。</p>
        <button className={button} onClick={() => update('/covers/'+(covers.paused ? 'resume' : 'pause'))}>{covers.paused ? '恢复自动补图' : '暂停自动补图'}</button>
      </div>}
      {data && !preview && <>
        <h3>可认领 {data.groups.reduce((n,g) => n+g.count,0)} 部 · {data.groups.length} 个目录</h3>
        <p className="text-xs text-[var(--text-dim)]">目录名仅供参考。已有归属、人工锁定和跨目录的作品会跳过。</p>
        <div className="max-h-72 overflow-auto space-y-2">
          {data.groups.map(g => <button key={g.key} className="block text-left w-full rounded-xl bg-[var(--soft)] p-3 break-all" onClick={() => open(g.key)}>
            <strong className="text-[var(--ink)]">预览 {g.count} 部 › </strong>{g.library} / {g.folder}
            {g.hint && <span className="block text-xs">待核实名称 · {g.hint}</span>}
          </button>)}
        </div>
      </>}
      {preview && <div className="space-y-3 break-all">
        <button className={button} onClick={() => setPreview(undefined)}>返回目录</button>
        <p>{preview.library} / {preview.folder} · 已归属 {preview.existing} · 受保护 {preview.protected}</p>
        {preview.hint && <div>目录提到「{preview.hint}」 · {preview.corroborated} 部文件名也包含这个名称
          <button className={button} onClick={() => { choose('new'); setName(preview.hint); }}>用作新档案草稿</button>
        </div>}
        <button className={button} onClick={() => { select(ids.length ? [] : preview.works.slice(0,1000).map(w => w.id)); setRule(false); }}>
          {ids.length ? '取消选择' : preview.count > 1000 ? '选择前 1000 部' : '全选本目录'}
        </button>
        <div className="max-h-64 overflow-auto divide-y divide-[var(--stroke)]">
          {preview.works.map(w => <div key={w.id} className="flex gap-2 flex-wrap justify-between items-center py-2">
            <label className="min-w-0 cursor-pointer">
            <input type="checkbox" checked={ids.includes(w.id)} disabled={!ids.includes(w.id) && ids.length >= 1000} onChange={e => {
              select(e.target.checked ? [...ids,w.id] : ids.filter(id => id !== w.id)); setRule(false);
            }}/> {w.file} · {w.title} · {Math.round(w.size/1048576)} MB
            </label>
            <label className={button}>补个人封面
              <input className="sr-only" type="file" accept="image/jpeg,image/png,image/webp" aria-label={'补个人封面 '+w.id}
                onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void run(() => addImage(w.canonical_key,f)); }}/>
            </label>
          </div>)}
        </div>
        <input className={field} placeholder="筛选已有档案或账号" value={filter} onChange={e => { search(e.target.value); choose(''); }}/>
        <select className={field} aria-label="归入档案" value={target} onChange={e => choose(e.target.value)}>
          <option value="">选择已有档案</option><option value="new">新建创作者</option>
          {data?.people.filter(p => (p.name+' '+p.handle).toLowerCase().includes(filter.toLowerCase())).map(p =>
            <option key={p.id} value={p.id}>{p.name} {p.handle} · #{p.id}</option>)}
        </select>
        {target === 'new' && <input className={field} value={name} maxLength={80} placeholder="填写核实后的名称" onChange={e => setName(e.target.value)}/>}
        {preview.can_remember && all && <label className="block"><input type="checkbox" checked={remember} onChange={e => setRule(e.target.checked)}/> 今后扫描也归入此人，仅限这个目录，不含子目录</label>}
        <button className={button} disabled={!label || !ids.length} onClick={() => update('/claim', {
          package: preview.key, revision: preview.revision, ids, name: label, creator_id: person?.id ?? 0, remember,
        })}>确认归入{label && '「'+label+'」'} · {ids.length} 部</button>
      </div>}
      {!!data?.batches.length && <details><summary>最近认领 · 保留 30 批</summary>
        <p>撤销将恢复这批作品原有归属并停止对应规则。保留新建档案和后来加入的作品。</p>
        {data.batches.map(b => <div key={b.id} className="break-all py-1">{b.label} · {b.created_at} · {b.count} 部 <button className={button} onClick={() => update('/undo/'+b.id)}>撤销本批</button></div>)}
      </details>}
      {!!data?.rules.length && <details><summary>自动归入的目录 · {data.rules.length}</summary>
        {data.rules.map(r => <div key={r.package} className="break-all py-1">{r.label} → {r.name} <button className={button} onClick={() => update('/rules/'+r.package)}>停止自动归入</button></div>)}
      </details>}
    </fieldset>
  </details>;
}

export function CreatorEditor({ creator, changed }: { creator: CreatorV1 & { auto_match_enabled?: boolean }; changed: () => void }) {
  const initial = { name: creator.name, aliases: (creator.aliases ?? []).join('，'), social_handle: creator.social_handle ?? '', platform: creator.platform ?? '', bio: creator.bio ?? '' };
  const [draft, set] = useState(initial);
  const [automatic, toggle] = useState(creator.auto_match_enabled ?? true);
  const [status, say] = useState('');
  const [busy, wait] = useState(false);
  const fields = { name: '名称', aliases: '别名（逗号分隔）', social_handle: '账号', platform: '平台', bio: '简介' };
  async function save() {
    const patch: Record<string, unknown> = {};
    for (const k of Object.keys(fields) as Array<keyof typeof fields>) {
      if (draft[k] !== initial[k]) patch[k] = k === 'aliases' ? draft[k].split(/[,，]/).map(t => t.trim()).filter(Boolean) : draft[k].trim();
    }
    if (automatic !== (creator.auto_match_enabled ?? true)) patch.auto_match_enabled = automatic;
    if (!Object.keys(patch).length) return say('没有变化');
    wait(true);
    try {
      await transport.request('/api/v1/creators/'+creator.id, { method: 'PATCH', body: JSON.stringify({ ...patch, retroactive_claim: false }) });
      changed(); say('已保存，不追溯认领旧作品');
    } catch (e) { say(failure(e)); } finally { wait(false); }
  }
  return <details className="glass-card p-3 text-sm">
    <summary className="cursor-pointer">维护创作者资料</summary>
    <fieldset disabled={busy} className="space-y-2 mt-2 min-w-0">
      {(Object.keys(fields) as Array<keyof typeof fields>).map(k => <label key={k} className="block">{fields[k]}
        <input className={field} value={draft[k]} onChange={e => set({ ...draft, [k]: e.target.value })}/></label>)}
      <label className="block"><input type="checkbox" checked={automatic} onChange={e => toggle(e.target.checked)}/> 允许以后自动匹配</label>
      <button className={button} disabled={!draft.name.trim()} onClick={() => void save()}>保存并锁定改动的资料</button>
      <span role="status"> {status}</span>
    </fieldset>
  </details>;
}
