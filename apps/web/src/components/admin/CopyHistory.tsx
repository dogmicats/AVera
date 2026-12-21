import { useRef, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { transport } from '@/adapters/transport';
import { sanitizeCopyMessage } from '../LocalCopies';

type Entry = {
  position: number; state: string; intake: string; title: string; label?: string; method?: string;
  reason: string; status: string; item_id?: number; previous?: {at: string; reason: string};
};
type Batch = {
  id: number; created_at: string; target: string; total: number; intake: Record<string, number>;
  outcomes: Record<string, number>; items: Entry[]; older?: number; newer?: number; offset?: number; page_size: number;
};
const button = 'rounded-full border border-[var(--stroke-hi)] px-3 py-1.5 hover:text-[var(--ink)] disabled:opacity-40';
const active = (b: Batch) => ['queued','planned','copying','checking','indexing'].reduce((sum,k) => sum+(b.outcomes[k] || 0),0);

export function CopyHistory({scope}: {scope: string}) {
  return <CopyHistoryView key={scope} scope={scope} />;
}
function CopyHistoryView({scope}: {scope: string}) {
  const [view, setView] = useState({id: 0, offset: 0, rev: 0});
  const activeRef = useRef(view);
  const pinnedRef = useRef<{rev: number; id: number} | null>(null);
  const {id, offset, rev} = view;
  const result = useQuery({
    queryKey: ['local-copies','manage',scope,'batches',id,offset,rev],
    queryFn: async ({signal}) => {
      const batchId = id || (pinnedRef.current?.rev === rev ? pinnedRef.current.id : 0);
      const data = await transport.request<{batch: Batch|null}>('/api/v1/local-copies/batch-history?batch_id=' + batchId + '&offset=' + offset);
      if (!id && !batchId && data.batch && !signal.aborted && activeRef.current.id === 0 && activeRef.current.rev === rev && pinnedRef.current?.rev !== rev) pinnedRef.current = {rev, id: data.batch.id};
      return data;
    },
    placeholderData: keepPreviousData,
    refetchInterval: q => q.state.data?.batch && active(q.state.data.batch) ? 6000 : false,
    retry: false, gcTime: 0,
  });
  const b = result.data?.batch;
  const jump = (key=0,start=0) => {
    const next = {id: key, offset: start, rev: key ? activeRef.current.rev : activeRef.current.rev + 1};
    activeRef.current = next;
    if (!key) pinnedRef.current = null;
    setView(next);
  };
  if (result.isError) return <button className={button} onClick={() => void result.refetch()}>未能读取批次记录，点此重试</button>;
  if (result.isPending) return <p role="status">正在核对本地保存记录…</p>;
  if (!b) return <p className="text-[var(--text-dim)]">暂无批次记录。此前的保存请在下方「全部任务」按番号查找。</p>;
  const s = b.outcomes;
  return <section aria-label="批次记录" className="rounded-2xl border border-[var(--stroke)] p-3 space-y-3">
    <div className="flex flex-wrap gap-2 items-center">
      <strong className="text-sm">第 {b.id} 批 · {new Date(b.created_at).toLocaleString()}</strong>
      <span className="text-[var(--text-dim)] break-all">{sanitizeCopyMessage(b.target,'本地库')} · 共 {b.total} 项</span>
      <div className="ml-auto flex flex-wrap gap-2">
        <button className={button} disabled={!b.older} onClick={() => jump(b.older)}>上一批</button>
        <button className={button} disabled={!b.newer} onClick={() => jump(b.newer)}>下一批</button>
        <button className={button} onClick={() => jump()}>最新批次</button>
      </div>
    </div>
    <div className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
      <strong className="text-[var(--ink)]">已就绪 {s.ready || 0}</strong><span>进行中 {active(b)}</span>
      <span className="text-[var(--gold)]">待核对 {(s.review||0)+(s.missing||0)}</span>
      <span>已暂停 {s.paused||0}</span><span>失败 {s.failed||0}</span>
      <span>已取消 {s.cancelled||0}</span><span>未加入 {s.rejected||0}</span>
      {!!s.removed && <span>记录已移除 {s.removed}</span>}
    </div>
    <p className="text-[var(--text-dim)]">提交时新增 {b.intake.submitted||0} 项，沿用已有任务 {b.intake.existing||0} 项。下方显示当前结果。</p>
    <div className="max-h-80 overflow-auto divide-y divide-[var(--stroke)]">
      {b.items.map(row => <div key={row.position} className="flex flex-wrap items-center gap-2 py-3">
        <span className={row.state === 'ready' ? 'text-[var(--ink)]' : 'text-[var(--gold)]'}>{row.status}</span>
        <div className="min-w-0 grow basis-48 space-y-1 break-words">
          <strong>{row.position}. {sanitizeCopyMessage(row.title,'所选影片')}</strong>
          <div className="text-[var(--text-dim)]">{row.intake === 'existing' && '沿用原任务 · '}{row.method} {sanitizeCopyMessage(row.label || '','')}</div>
          {row.reason && <div>{sanitizeCopyMessage(row.reason,'请核对原任务')}</div>}
          {row.previous && <div className="text-[var(--text-dim)]">上次中断 · {new Date(row.previous.at).toLocaleString()} · {row.previous.reason}{row.state === 'ready' && '（已恢复）'}</div>}
        </div>
        {row.item_id && <Link to={'/item/' + row.item_id + '?tab=files'} className={button}>查看影片</Link>}
      </div>)}
    </div>
    {b.total > b.page_size && <div className="flex items-center gap-2">
      <button className={button} disabled={result.isPlaceholderData || !(b.offset ?? offset)} onClick={() => jump(b.id,Math.max(0,(b.offset ?? offset)-b.page_size))}>上一页</button>
      {(b.offset ?? offset)+1}–{(b.offset ?? offset)+b.items.length} / {b.total}
      <button className={button} disabled={result.isPlaceholderData || (b.offset ?? offset)+b.page_size>=b.total} onClick={() => jump(b.id,(b.offset ?? offset)+b.page_size)}>下一页</button>
    </div>}
  </section>;
}
