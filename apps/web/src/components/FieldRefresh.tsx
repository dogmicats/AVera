import { useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchScraperSourcesHealth } from '@/api/averaV1';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { transport } from '@/adapters/transport';

const labels: Record<string, string> = {
  plot: '剧情简介', poster: '竖版海报', fanart: '横版封面', title: '片名', original_title: '原片名',
  actors: '演员', tags: '标签', studio: '片商', series: '系列', publisher: '发行方', director: '导演',
  release_date: '发行日期', runtime_sec: '时长', extrafanart: '剧照', trailer_urls: '预告片',
};
type Line = {field: string; current: string; candidate: string; source: string; reason: string; samples?: string[]};
type Preview = {preview_id: string; lines: Line[]; incomplete: boolean};
type Report = {checked: number; next: number; items: {id: number; number: string; issues: Record<string,string>; locked: string[]}[]};
const button = 'rounded-full border border-[var(--stroke-hi)] px-3 py-2 text-sm hover:bg-white/10 disabled:opacity-50';
const primary = button + ' bg-[var(--ink)] font-semibold text-white';
const toggle = (list: string[], k: string) => list.includes(k) ? list.filter(x => x !== k) : [...list, k];

function Value({field, value}: {field: string; value: string}) {
  if (!value) return <span className="text-[var(--text-dim)]">暂无</span>;
  if (field === 'poster' || field === 'fanart')
    return <img className="mt-1 max-h-48 max-w-full rounded-lg object-contain" src={value.startsWith('/') ? transport.buildApiUrl(value) : value} alt={labels[field]} />;
  return <p className="max-h-52 overflow-auto break-words whitespace-pre-wrap">{value}{field === 'runtime_sec' ? ' 秒' : ''}</p>;
}

export function FieldRefresh({id, number, initial, close}: {id: number; number: string; initial: string; close: () => void}) {
  const qc = useQueryClient();
  const [selected, select] = useState(initial.split(',').filter(k => Object.hasOwn(labels, k)));
  const [specific, setSpecific] = useState(false);
  const [source, setSource] = useState('');
  const [link, setLink] = useState('');
  const health = useQuery({queryKey:['field-preview-sources', id], queryFn:fetchScraperSourcesHealth, enabled:specific});
  const options = (health.data?.sources_meta ?? []) as {source_id:string; label:string; enabled:boolean}[];
  const [accepted, accept] = useState<string[]>([]);
  const [saved, save] = useState('');
  const [undo, setUndo] = useState<{undo_id: string; changed: string[]} | null>(null);
  const url = '/api/v1/items/' + id + '/scrape-';
  const preview = useMutation({
    mutationKey: ['item-rescrape', id],
    mutationFn: () => transport.request<Preview>(url + 'preview', {
      method: 'POST', body: JSON.stringify({fields: selected, ...(specific ? {source, detail_url:link.trim()} : {})}), timeoutMs: 90000,
    }),
    onSuccess: data => accept(data.lines.filter(l => !l.reason).map(l => l.field)),
  });
  const data = preview.data;
  const apply = useMutation({
    mutationKey: ['item-rescrape', id],
    mutationFn: (restore: boolean) => transport.request<{changed: string[]; undo_id: string}>(url + 'apply', {
      method: 'POST', body: JSON.stringify(restore ? {fields: undo?.changed, preview_id: undo?.undo_id} : {fields: accepted, preview_id: data?.preview_id}),
    }),
    onSuccess: (result, restore) => {
      setUndo(result.undo_id ? result : null);
      save((restore ? '已恢复' : '已更新') + result.changed.map(k => labels[k]).join('、') + '，其他资料已保留。');
      preview.reset();
      for (const key of ['item','home','browse','library','v1-catalog'])
        void qc.invalidateQueries({queryKey: key === 'item' ? [key, id] : [key]});
    },
  });
  const busy = preview.isPending || apply.isPending;
  const reset = () => { preview.reset(); apply.reset(); setUndo(null); save(''); };
  return <div className="space-y-3 text-sm">
    <p className="text-[var(--text-dim)]">{number} · 按作品从已启用来源获取候选，仅更新确认项。手动修改及锁定项会保留。</p>
    {!data && <details open={specific} onToggle={e => setSpecific(e.currentTarget.open)}>
      <summary className="cursor-pointer text-[var(--ink)]">指定来源或片商网址</summary>
      <select className="mt-2 max-w-full bg-[var(--card)] p-2" aria-label="指定来源" disabled={busy}
        value={source} onChange={e => {setSource(e.target.value); reset();}}>
        <option value="">自动选择</option>
        {options.filter(s => s.enabled).map(s => <option key={s.source_id} value={s.source_id}>{s.label}</option>)}
      </select>
      <input type="url" className="mt-2 w-full rounded-xl bg-black/20 p-2" value={link} disabled={busy}
        aria-label="片商详情页网址" placeholder="可选，粘贴本片的片商官网详情页网址"
        onChange={e => {setLink(e.target.value); reset();}} />
      {health.isError && <p role="alert">读取来源失败，请重试或使用自动选择。</p>}
    </details>}
    {!data && <div className="flex flex-wrap gap-2">{Object.entries(labels).map(([k,name]) =>
      <label key={k} className={button + (selected.includes(k) ? ' bg-white/10' : '')}>
        <input type="checkbox" className="mr-2 accent-[var(--ink)]" checked={selected.includes(k)} disabled={busy}
          onChange={() => {reset(); select(toggle(selected,k));}} />{name}
      </label>)}</div>}
    {data?.incomplete && <p role="status">部分来源未能核实，只列出本次可用的资料。</p>}
    {data?.lines.map(l => <div key={l.field} className="space-y-2 rounded-xl bg-black/20 p-3">
      <label className="flex flex-wrap items-center gap-2 font-semibold">
        <input type="checkbox" className="accent-[var(--ink)]" disabled={busy || !!l.reason}
          checked={accepted.includes(l.field)} onChange={() => accept(toggle(accepted,l.field))} />
        {labels[l.field]}{l.source && <span className="text-xs text-[var(--text-dim)]">{l.source}</span>}
      </label>
      {l.reason ? <p className="text-[var(--text-dim)]">{l.reason}</p> :
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="min-w-0"><span className="text-xs text-[var(--text-dim)]">当前</span><Value field={l.field} value={l.current}/></div>
          <div className="min-w-0"><span className="text-xs text-[var(--ink)]">新资料</span><Value field={l.field} value={l.candidate}/>
            {l.samples && <div className="flex gap-1 overflow-auto">{l.samples.map(src => <img className="h-20" key={src} alt="剧照" src={transport.buildApiUrl(src)} />)}</div>}
          </div>
        </div>}
    </div>)}
    {saved && <p role="status" className="text-[var(--ink)]">{saved}</p>}
    {undo && <button type="button" className={button} disabled={busy || apply.isError} onClick={() => apply.mutate(true)}>撤销本次更新（5 分钟内）</button>}
    {(preview.error || apply.error) && <p role="alert">{(preview.error || apply.error)?.message} 请重新预览。</p>}
    <div className="flex flex-wrap gap-2">
      {!data ? <button type="button" className={primary} disabled={busy || !selected.length} onClick={() => {reset(); preview.mutate();}}>
        {busy ? '正在查找…' : '预览所选资料'}</button> : <>
        {data.preview_id && <button type="button" className={primary} disabled={busy || !accepted.length || apply.isError} onClick={() => apply.mutate(false)}>
          {busy ? '正在保存…' : '确认更新 ' + accepted.length + ' 项'}</button>}
        <button type="button" className={button} disabled={busy} onClick={reset}>返回选择</button>
      </>}
      <button type="button" className={button} disabled={busy} onClick={close}>关闭</button>
    </div>
  </div>;
}

export function ScrapeHealth() {
  const check = useMutation({
    mutationFn: (after: number) => transport.request<Report>('/api/v1/scraper/quality-check?after=' + after),
  });
  const report = check.data;
  return <section className="glass-card space-y-3 p-4 text-sm">
    <div className="flex flex-wrap items-center gap-3">
      <h3 className="font-semibold">历史资料体检</h3>
      <p className="flex-1 min-w-40 text-[var(--text-dim)]">检查低清封面、可疑剧情和订阅番号差异。不会自动改片或下载。</p>
      <button className={button} disabled={check.isPending} onClick={() => check.mutate(0)}>{check.isPending ? '检查中…' : '检查历史资料'}</button>
    </div>
    {check.error && <p role="alert">检查未完成，请稍后重试。</p>}
    {report && <>
      <p role="status">本页检查 {report.checked} 部，{report.items.length} 部建议核对。{!report.next && '已到最后一页。'}</p>
      <div className="max-h-80 overflow-auto">{report.items.map(r => {
        const fields = Object.keys(r.issues).filter(k => k !== 'number' && !r.locked.includes(k)).join(',');
        return <div key={r.id} className="flex flex-wrap items-center gap-2 border-t border-[var(--stroke)] py-3">
          <strong>{r.number}</strong>
          <span className="flex-1 min-w-40 text-[var(--text-dim)]">{Object.entries(r.issues).map(([k,v]) =>
            (labels[k] || '番号') + ' · ' + v + (r.locked.includes(k) ? '（已锁定）' : '')).join(' / ')}</span>
          <Link className={button} to={'/item/' + r.id + (fields ? '?repair=' + fields : '')}>{fields ? '选择修正项' : '查看影片'}</Link>
        </div>;
      })}</div>
      {!!report.next && <button className={button} onClick={() => check.mutate(report.next)}>检查下一页</button>}
    </>}
  </section>;
}
