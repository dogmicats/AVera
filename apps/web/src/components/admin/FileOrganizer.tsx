import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Archive, ArrowRight, Check, ChevronDown, FolderOpen, RotateCcw } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchOrganizerLedger, fetchOrganizerPolicies, rollbackOrganizerBatch, saveOrganizerPolicy } from '@/api/averaV1';

type Options = {
  library_key: string; library_name: string; root_path: string; eligible: boolean; enabled: boolean;
  mode: string; target_root: string; metadata_dir: string; preset: string; template: string;
  update_mode: string; conflict_policy: string; auto_on_tier0: boolean; cleanup_empty_dirs: boolean;
  write_nfo: boolean; write_images: boolean; thumb: boolean; stills: boolean; avatars: boolean; subtitle_copy: boolean;
  updated_at: string;
};
type Row = {
  source_id: number; canonical_key: string; action: string; src_path: string; dst_path: string;
  reason: string; files: Array<{ path: string; kind: string; replace: boolean }>;
};
type Plan = {
  token: string; can_execute: boolean; block_reasons: string[]; summary: Record<string, number>;
  items: Row[]; more: boolean; offset: number;
};
type Outcome = { ok: boolean; executed: number; failed: number; remaining: number;
  results: Array<{ source_id: number; status: string; reason?: string; note?: string }> };
const actions: Record<string, string> = {
  keep: '保持原样', rename: '只改文件名', move: '移动归档', hardlink: '同盘硬链接（省空间）',
  copy: '复制归档', symlink: '快捷方式（软链接）', metadata: '仅写资料', already_organized: '无需改动',
  conflict: '有冲突', skipped: '跳过',
};
const attachmentFields = [
  ['write_nfo', '影片资料 NFO'], ['write_images', '海报和背景图'], ['thumb', '缩略图'],
  ['stills', '剧照'], ['avatars', '演员头像'], ['subtitle_copy', '附带字幕副本'],
] as const;
const input = 'min-w-0 w-full rounded-xl px-3 py-2 bg-[var(--bg-root)] text-sm text-[var(--text-primary)] border border-[var(--stroke)]';
const btn = 'rounded-full px-4 py-2 border border-[var(--stroke)] text-sm cursor-pointer hover:bg-[var(--soft)] disabled:opacity-45 disabled:cursor-not-allowed';
const primary = 'rounded-full px-4 py-2 text-sm bg-[var(--accent)] text-[var(--on-accent)] font-semibold cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed';
const selectable = (row: Row) => row.files.length > 0;
const section = 'glass-card rounded-2xl p-4 space-y-3 min-w-0';
const muted = 'text-xs text-[var(--text-dim)] leading-relaxed';
const PAGE = 30;

function displayPath(raw: string, root: string) {
  const path = raw.replaceAll('\\', '/');
  const prefix = root.replaceAll('\\', '/').replace(/\/$/, '') + '/';
  return path.startsWith(prefix) ? path.slice(prefix.length) : raw;
}

export function FileOrganizer({ work = '', exportOnly = false }: { work?: string; exportOnly?: boolean }) {
  const [libs, setLibs] = useState<Options[]>([]);
  const [draft, setDraft] = useState<Options>();
  const [dirty, setDirty] = useState(false);
  const [only, setOnly] = useState(exportOnly);
  const [key, setKey] = useState(work);
  const [folder, setFolder] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [plan, setPlan] = useState<Plan>();
  const [checked, setChecked] = useState<number[]>([]);
  const [tab, setTab] = useState('all');
  const [ledger, setLedger] = useState<Array<Record<string,unknown>>>([]);
  const reset = () => { setPlan(undefined); setChecked([]); setTab('all'); };
  const choose = (lib: Options) => {
    setDraft(lib.updated_at ? lib : { ...lib, mode: 'keep' });
    setDirty(false); reset(); setNotice(''); setFolder('');
  };
  const load = useCallback(async () => {
    setBusy(true);
    try {
      const [policies, batches] = await Promise.all([fetchOrganizerPolicies(), fetchOrganizerLedger()]);
      const rows = policies.filter(p => p.provider === 'local') as Options[];
      setLibs(rows); setLedger(batches);
      if (rows.length) choose(rows.find(r => r.eligible) ?? rows[0]);
      else setNotice('先在片源目录添加本地文件夹。');
    } catch (e) { setNotice(e instanceof Error ? e.message : '读取失败，请重试。'); }
    finally { setBusy(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const patch = (values: Partial<Options>) => {
    if (!draft) return;
    setDraft({ ...draft, ...values }); setDirty(true); setNotice(''); reset();
  };
  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setNotice('');
    try { await action(); }
    catch (e) {
      reset(); setNotice((e instanceof Error ? e.message : '操作未完成。') + ' 请核对历史批次并重新预览。');
      try { setLedger(await fetchOrganizerLedger()); } catch { setNotice(old => old + ' 暂时无法刷新历史。'); }
    } finally { setBusy(false); }
  };
  const save = async () => {
    if (!draft) return;
    if (draft.auto_on_tier0 && draft.enabled &&
        !window.confirm('允许新片刮削达标后按此规则自动整理？已有资料不会自动覆盖。')) return;
    const res = await saveOrganizerPolicy(draft.library_key, draft);
    const saved = { ...draft, ...res.policy as Partial<Options> };
    setLibs(rows => rows.map(l => l.library_key === draft.library_key ? saved : l));
    setDraft(saved); setDirty(false); reset();
    setNotice('策略已保存。手动批次请先预览。');
  };
  const args = (offset: number) => ({ library_key: draft?.library_key, limit: PAGE, offset,
    canonical_keys: key.trim() ? [key.trim()] : [], folder: folder.trim(), metadata_only: only });
  const preview = async (offset: number) => {
    reset();
    const res = await transport.request<Plan>('/api/v1/organizer/preview', { method: 'POST', body: JSON.stringify({ ...args(offset), draft: dirty || !draft?.updated_at ? draft : undefined }) });
    setPlan({ ...res, offset });
  };
  const selected = plan?.items.filter(r => checked.includes(r.source_id)) ?? [];
  const replaceCount = selected.flatMap(r => r.files).filter(f => f.replace).length;
  const execute = async () => {
    if (!plan || !draft || !selected.length) return;
    if (!window.confirm(`仅执行已勾选的 ${selected.length} 项？${replaceCount ? '其中 ' + replaceCount + ' 份旧资料将先备份再更新。' : ''}`)) return;
    const force = draft.update_mode === 'force' && replaceCount > 0;
    if (force && !window.confirm('强制重建会替换旧资料，包括手工编辑的字段。确定继续？')) return;
    const data = { ...args(plan.offset), token: plan.token, source_ids: checked, confirm_replace: force };
    reset();
    const out = await transport.request<Outcome>('/api/v1/organizer/execute', {
      method: 'POST', timeoutMs: 120000, body: JSON.stringify(data),
    });
    setNotice([out.ok ? `已完成 ${out.executed} 项。` :
      `已完成 ${out.executed} 项，失败 ${out.failed} 项，另有 ${out.remaining} 项未处理。`,
      ...new Set(out.results.map(r => r.reason || r.note).filter(Boolean))].join(' '));
    setLedger(await fetchOrganizerLedger());
  };
  const undo = async (id: string) => {
    if (!window.confirm('按批次恢复原位置和资料？发现后来被修改的文件将停止。')) return;
    reset();
    const res = await rollbackOrganizerBatch(id);
    setLedger(await fetchOrganizerLedger());
    setNotice(`已恢复 ${String(res.restored)} 项。`);
  };
  const filtered = plan?.items.filter(r => tab === 'all' || (tab === 'ready' ? selectable(r) :
    tab === 'missing' ? r.files.some(f => !f.replace && ['image','nfo'].includes(f.kind)) : r.action === tab)) ?? [];
  const toggle = (id: number) => setChecked(old => old.includes(id) ? old.filter(i => i !== id) : [...old, id]);
  return <div className="space-y-4 min-w-0 text-[var(--text-primary)]" aria-busy={busy}>
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="text-xl font-semibold flex items-center gap-2"><Archive className="w-5 h-5 text-[var(--ink)]" />文件整理</h2>
        <p className={muted}>默认保留原件。整理目录和保存影片资料可以分开选择。</p></div>
      <Link to="/admin?tab=sources" className="text-sm text-[var(--ink)]">片源目录与写回权限 →</Link>
    </header>
    {!draft && !busy && <button className={btn} onClick={() => void load()}>重新读取</button>}
    {draft && <fieldset disabled={busy} className="min-w-0 space-y-4">
      <section className={section}>
        <div className="grid gap-3 md:grid-cols-3">
          <label className="min-w-0 space-y-1"><span className={muted}>本地文件夹</span>
            <select className={input} value={draft.library_key} onChange={e => choose(libs.find(l => l.library_key === e.target.value)!)}>
              {libs.map(l => <option key={l.library_key} value={l.library_key}>{l.library_name}</option>)}
            </select></label>
          <label className="space-y-1"><span className={muted}>限定子目录</span>
            <input className={input} value={folder} placeholder="留空查看整个库" onChange={e => { setFolder(e.target.value); reset(); }} /></label>
          <label className="space-y-1"><span className={muted}>限定作品</span>
            <input className={input} value={key} placeholder="作品编号，可留空" onChange={e => { setKey(e.target.value); reset(); }} /></label>
        </div>
        <p className={muted + ' break-all'}>{draft.root_path}</p>
        {!draft.eligible && <p className="text-sm text-[var(--ink)]">此目录只允许预览。请先核对片源目录中的只读和写回设置。</p>}
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={draft.enabled}
          disabled={!draft.eligible && !draft.enabled} onChange={e => patch({ enabled: e.target.checked })} />启用此库的整理策略</label>
      </section>
      <div className="grid gap-4 xl:grid-cols-2">
        <section className={section}>
          <h3 className="font-semibold">影片与文件夹</h3>
          <div className="flex flex-wrap gap-2">{['keep','rename','move','hardlink','copy',...(draft.mode === 'symlink' ? ['symlink'] : [])].map(mode =>
            <button key={mode} aria-pressed={draft.mode === mode} className={btn + ' aria-pressed:bg-[var(--soft)] aria-pressed:text-[var(--ink)]'}
              onClick={() => patch({mode})}>{actions[mode]}</button>)}</div>
          <p className={muted}>{draft.mode === 'keep' ? '不改变视频位置和名称，可单独补充资料。' :
            draft.mode === 'hardlink' ? '仅限同一文件系统，保留原路径，两处共享相同文件内容。' :
            draft.mode === 'copy' ? '保留原件，副本会额外占用存储空间。' : '同步处理同名字幕，保留版本与分集后缀。'}</p>
          {draft.mode === 'keep' && !draft.metadata_dir && <div className="rounded-xl bg-[var(--bg-root)] p-3 text-xs space-y-2">
            <div className="text-[var(--text-dim)]">同目录示例</div>
            <div className="font-mono break-all">影片名称.mp4</div>
            {(draft.write_nfo || only) && <div className="text-[var(--ink)]">+ 影片名称.nfo</div>}
            {draft.write_images && <div className="text-[var(--ink)]">+ 影片名称-poster.jpg · 影片名称-fanart.jpg</div>}
            {draft.stills && <div className="text-[var(--ink)]">+ 影片名称-extrafanart/</div>}
          </div>}
          {draft.mode !== 'keep' && <>
            <label className={muted}>命名规则<select className={input} value={draft.preset} onChange={e => patch({ preset: e.target.value })}>
              <option value="flat_number">番号 / 番号</option><option value="actor_hierarchy">演员 / 番号 / 番号</option>
              <option value="studio_year">厂牌 / 年份 / 番号与片名 / 番号</option><option value="by_month">年份 / 月份 / 番号与演员片名</option>
              <option value="custom">自定义模板</option></select></label>
            {draft.preset === 'custom' && <div className="space-y-2">
              <input aria-label="命名模板" value={draft.template} onChange={e => patch({ template: e.target.value })} className={input}/>
              <div className="flex flex-wrap gap-1">{Object.entries({number:'番号',title:'片名',actor_dir:'演员',studio:'厂牌',year:'年',month:'月',release_date:'发行日',version_suffix:'版本',disc_part:'分集'}).map(([field,label]) =>
                <button className="px-2 py-1 text-xs rounded-lg bg-[var(--soft)]" key={field} onClick={() => patch({template:draft.template + '{'+field+'}'})}>+ {label}</button>)}</div>
            </div>}
            {draft.mode !== 'rename' && <label className={muted}>归档到库内子目录<input className={input} value={draft.target_root} placeholder="默认使用片库根目录" onChange={e => patch({target_root:e.target.value})}/></label>}
          </>}
        </section>
        <section className={section}>
          <h3 className="font-semibold">随片保存资料</h3>
          <div className="grid grid-cols-2 gap-3">{attachmentFields.map(([k,label]) =>
            <label key={k} className="flex gap-2 text-sm items-center"><input type="checkbox" checked={draft[k]}
              onChange={e => patch({[k]:e.target.checked})}/>{label}</label>)}</div>
          <label className={muted}>资料目录<input value={draft.metadata_dir} className={input} placeholder="留空放在影片旁，或指定库内相对路径"
            onChange={e => patch({metadata_dir:e.target.value})}/></label>
          {draft.subtitle_copy && !draft.metadata_dir && <p className={muted}>外挂字幕已在影片旁边。单独导出副本时请填写资料目录。</p>}
          <label className={muted}>已有资料<select value={draft.update_mode} className={input} onChange={e => patch({update_mode:e.target.value})}>
            <option value="missing">只补缺失，保留已有文件</option><option value="managed">更新 AVera 创建且未被修改的资料</option>
            <option value="merge">合并 NFO，只补缺失字段</option><option value="force">强制重新生成，需二次确认</option>
          </select></label>
        </section>
      </div>
      <details className={section}><summary className="flex items-center gap-2 cursor-pointer text-sm"><ChevronDown size={16}/>高级策略</summary>
        <select aria-label="重名处理" className={input} value={draft.conflict_policy} onChange={e => patch({ conflict_policy:e.target.value })}>
          <option value="skip">重名时跳过</option><option value="dedupe_suffix">追加防重名后缀</option><option value="quality_compare">保留并提示比较画质</option>
        </select>
        <label className="block text-sm"><input type="checkbox" checked={draft.cleanup_empty_dirs} onChange={e => patch({cleanup_empty_dirs:e.target.checked})}/> 移动后移除空目录</label>
        <label className="block text-sm"><input type="checkbox" checked={draft.auto_on_tier0} onChange={e => patch({auto_on_tier0:e.target.checked})}/> 新片资料达标后自动整理，不自动替换旧资料</label>
      </details>
      <div className="flex items-center flex-wrap gap-3">
        <button className={btn} disabled={!dirty} onClick={() => void run(save)}>保存策略</button>
        <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={only} onChange={e => { setOnly(e.target.checked); reset(); }}/>本次只导出资料（含 NFO）</label>
        <button className={primary} onClick={() => void run(() => preview(0))}>预览改动</button>
        {dirty && <span className={muted}>可以先预览，保存后才能执行</span>}
        {draft.enabled && draft.auto_on_tier0 && <span className="text-xs text-[var(--ink)]">新片自动整理已选中</span>}
      </div>
      {only && <p className={muted}>本次忽略搬迁和改名规则。资料写到{draft.metadata_dir || '原片所在目录'}，不移动原件。</p>}
      {plan && <section className={section}>
        <h3 className="font-semibold">改动清单 · 本页 {plan.items.length} 项</h3>
        <p className={muted}>以下位置相对于所选片库。翻页、切换筛选或修改规则会清空选择。</p>
        {plan.block_reasons.map(t => <p key={t} className="text-sm text-[var(--ink)]">{t}</p>)}
        <div className="flex flex-wrap gap-2">{Object.entries({all:'全部', ready:'可执行',missing:'待补资料',conflict:'冲突',already_organized:'无需改动',skipped:'已跳过'}).map(([id,label]) =>
          <button key={id} aria-pressed={tab===id} className={btn+' aria-pressed:bg-[var(--soft)] aria-pressed:text-[var(--ink)]'} onClick={() => { setTab(id); setChecked([]); }}>
            {label} {plan.summary[id] ?? ''}</button>)}</div>
        {filtered.length===0 && <p className={muted}>此范围没有匹配的片源，请检查目录或调整筛选。</p>}
        {filtered.map(row => <article key={row.source_id} className="border-t border-[var(--stroke)] pt-3 space-y-1 text-sm break-all">
          <label className="flex flex-wrap items-center gap-2 font-medium">
            <input type="checkbox" disabled={!plan.can_execute || !selectable(row)} checked={checked.includes(row.source_id)} onChange={() => toggle(row.source_id)}/>
            {row.canonical_key} <span className="text-[var(--ink)]">{actions[row.action] || row.action}</span>
          </label>
          <p className={muted} title={row.src_path}>原位置 · {displayPath(row.src_path, draft.root_path)}</p>
          {row.dst_path && row.dst_path !== row.src_path && <p title={row.dst_path}><ArrowRight size={13} className="inline"/> {displayPath(row.dst_path, draft.root_path)}</p>}
          {row.files.filter(f => f.kind!=='video').map(f => <p key={f.path} title={f.path} className="text-xs leading-relaxed">
            <span className="text-[var(--ink)]">{f.replace ? '备份后更新' : f.kind === 'subtitle' ? '字幕' : f.kind === 'companion' ? '原有附件' : '新增'}</span> · {displayPath(f.path, draft.root_path)}
          </p>)}
          <p className={muted}>{row.reason}</p>
        </article>)}
        <div className="flex flex-wrap items-center gap-2">
          <button className={btn} disabled={!plan.can_execute} onClick={() => setChecked(filtered.filter(selectable).map(r=>r.source_id))}>选中本页可执行项</button>
          <button className={primary} disabled={!selected.length || !plan.can_execute} onClick={() => void run(execute)}><Check size={14} className="inline"/> 确认执行 {selected.length} 项</button>
          {plan.offset>0 && <button className={btn} onClick={() => void run(()=>preview(plan.offset-PAGE))}>上一页</button>}
          {plan.more && <button className={btn} onClick={() => void run(()=>preview(plan.offset+PAGE))}>下一页</button>}
        </div>
      </section>}
    </fieldset>}
    <div role="status" className="text-sm break-words text-[var(--ink)]">{busy ? '正在核对文件和批次，请稍候…' : notice}</div>
    <section className={section}>
      <h3 className="font-semibold flex items-center gap-2"><FolderOpen size={17}/>最近整理批次</h3>
      {!ledger.length && <p className={muted}>尚无记录。执行后可以在这里检查和恢复。</p>}
      {ledger.map(row => <div key={String(row.batch_id)} className="flex flex-wrap justify-between gap-2 text-xs items-center border-t border-[var(--stroke)] pt-3">
        <span className="break-all">{String(row.library_key)} · {new Date(String(row.executed_at)).toLocaleString()} · 成功 {Number(row.applied_n)} · 失败 {Number(row.failed_n)} · 恢复 {Number(row.rolled_back_n)}</span>
        {(Number(row.pending_n)>0 || Number(row.applied_n)>0) && <button disabled={busy} className={btn} onClick={() => void run(()=>undo(String(row.batch_id)))}>
          <RotateCcw size={14} className="inline"/> {Number(row.pending_n)>0 ? '恢复中断批次' : '撤销本批'}</button>}
      </div>)}
    </section>
  </div>;
}
