import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle, CheckCircle2, ChevronDown, CircleX, Copy, Info, RefreshCw, Search, Trash2, Wrench,
} from 'lucide-react';
import { clearTaskLogsV1, fetchTaskLogsV1, reconcileTriageGhostsV1, type TaskLogEntry } from '@/api/averaV1';
import { GlassCapsule } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

const categories: Record<string, string> = {
  all: '全部', scrape: '刮削', triage: '收件箱', ingest: '自动入库', subtitle: '字幕', caretaker: '后台维护',
};
const actions: Record<string, string> = {
  manual_scrape: '手动刮削', detail_rescrape: '详情页重刮', triage_fix: '修正番号', triage_batch_retry: '批量重试',
  cluster_rescrape: '整组重刮', cluster_offline: '离线归档', reconcile: '修复历史空壳', auto_ingest: '自动入库',
  auto_subtitle: '自动匹配字幕', ingest_scrape: '入库刮削', caretaker_scrape: '后台刮削',
};
const statuses = { all: '全部', ok: '成功', error: '异常' };
const tones = {
  ok: { name: '成功', icon: CheckCircle2, color: 'text-emerald-300' },
  warn: { name: '需关注', icon: AlertTriangle, color: 'text-amber-300' },
  error: { name: '异常', icon: CircleX, color: 'text-rose-300' },
  info: { name: '说明', icon: Info, color: 'text-[var(--text-dim)]' },
};
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
});

function LogRow({ entry, open, toggle }: { entry: TaskLogEntry; open: boolean; toggle: () => void }) {
  const { pushToast } = useApp();
  const date = new Date(entry.created_at);
  const category = categories[entry.category] ?? entry.category;
  const name = actions[entry.action] ?? entry.action;
  const tone = tones[entry.status];
  const copy = async () => {
    const lines = [
      [entry.created_at, category, name, entry.target, tone.name, entry.duration_ms + ' ms'].join(' · '),
      entry.summary, ...entry.steps.map(s => `[${tones[s.status].name}] ${s.step}  ${s.detail}`),
    ];
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      pushToast('已复制任务详情', 'accent');
    } catch {
      pushToast('浏览器未允许复制，请选中详情手动复制', 'info');
    }
  };
  return (
    <article className={open ? 'bg-white/[0.035]' : 'hover:bg-white/[0.025]'}>
      <div className="flex items-center gap-3 px-3 md:px-4">
        <button type="button" aria-expanded={open} onClick={toggle}
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 py-3.5 text-left">
          <span className={`size-2 shrink-0 rounded-full bg-current ${tone.color}`} title={tone.name}>
            <span className="sr-only">{tone.name}</span>
          </span>
          <span className="grid min-w-0 flex-1 items-center gap-x-3 gap-y-1 text-xs md:grid-cols-[auto_minmax(7rem,0.5fr)_1fr_auto]">
            <span className="flex items-center gap-2 text-[var(--text-dim)]">
              <span className="rounded-md bg-white/[0.07] px-2 py-1 text-white">{category}</span>
              <time dateTime={entry.created_at} title={entry.created_at} className="tabular-nums">
                {Number.isNaN(date.getTime()) ? entry.created_at : dateFormat.format(date)}
              </time>
            </span>
            <span className="truncate font-mono text-sm text-white" title={entry.target}>{entry.target || name}</span>
            <span className="truncate text-[var(--text-dim)]" title={entry.summary}>{entry.summary}</span>
            <span className="tabular-nums text-[var(--text-dim)]">{entry.duration_ms} ms</span>
          </span>
          <ChevronDown className={`size-4 shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} />
        </button>
        {entry.item_id > 0 && <Link className="shrink-0 text-xs text-[var(--ink)] hover:underline"
          to={`/item/${entry.item_id}`}>查看影片</Link>}
      </div>
      {open && (
        <div className="mx-3 mb-3 rounded-2xl bg-black/20 p-4 text-xs md:mx-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 break-words">
              <strong className={tone.color}>{tone.name}</strong> · {name} · {entry.target}
              <p className="mt-1 leading-relaxed text-[var(--text-dim)]">{entry.summary}</p>
            </div>
            <GlassCapsule size="sm" onClick={() => void copy()}><Copy className="size-3.5" />复制详情</GlassCapsule>
          </div>
          <ol className="mt-3 space-y-2 border-t border-white/10 pt-3">
            {entry.steps.map((step, index) => {
              const { icon: Icon, color, name: label } = tones[step.status];
              return (
                <li key={index} className="grid grid-cols-[1rem_1fr] gap-x-2 leading-5 sm:grid-cols-[1rem_7rem_1fr]">
                  <Icon aria-label={label} className={`mt-0.5 size-4 ${color}`} />
                  <span className="break-words font-medium">{step.step}</span>
                  <span className="col-start-2 whitespace-pre-wrap break-words text-[var(--text-dim)] sm:col-start-3">{step.detail}</span>
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </article>
  );
}

function Filter({ label, values, selected, choose }: {
  label: string; values: Record<string, string>; selected: string; choose: (key: string) => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-1">
      {Object.entries(values).map(([key, text]) => (
        <GlassCapsule key={key} size="sm" active={selected === key} aria-pressed={selected === key}
          onClick={() => choose(key)}>{text}</GlassCapsule>
      ))}
    </div>
  );
}

export function TaskLogsPanel() {
  const { pushToast } = useApp();
  const qc = useQueryClient();
  const [category, setCategory] = useState('all');
  const [status, setStatus] = useState('all');
  const [search, setSearch] = useState('');
  const [q, setQ] = useState('');
  const [confirm, setConfirm] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  useEffect(() => {
    const timer = window.setTimeout(() => setQ(search.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => { setExpanded({}); setConfirm(false); }, [category, status, q]);

  const logs = useQuery({
    queryKey: ['task-logs', category, status, q],
    queryFn: () => fetchTaskLogsV1({ category, status, q, limit: 80 }),
    staleTime: 0,
    refetchInterval: 15000,
  });
  const items = logs.data?.items ?? [];
  const counts = logs.data?.counts;
  const initial = items.find(it => it.status === 'error') ?? (items.length <= 3 ? items[0] : undefined);
  const operation = useMutation({
    mutationFn: async (kind: 'repair' | 'clear') => {
      if (kind === 'repair') {
        const result = await reconcileTriageGhostsV1();
        return `已修复 ${result.repaired_files} 个文件，清理 ${result.removed_orphans} 个空壳`;
      }
      const result = await clearTaskLogsV1();
      return `已清空 ${result.cleared} 条日志，后台任务记录已保留`;
    },
    onSuccess: (message, kind) => {
      pushToast(message, 'accent');
      const keys = kind === 'repair' ? ['home', 'browse', 'item', 'v1-ingest-pipeline-status'] : [];
      for (const key of ['task-logs', ...keys]) void qc.invalidateQueries({ queryKey: [key] });
      setExpanded({});
    },
    onError: (_, kind) => pushToast(kind === 'clear' ? '清空失败，请刷新后重试' : '修复未完成，请刷新后重试', 'danger'),
    onSettled: () => setConfirm(false),
  });

  return (
    <section className="glass-card space-y-4 p-4 md:p-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="font-semibold">任务日志</h2>
          {counts && <span aria-live="polite" className="rounded-full bg-white/[0.06] px-3 py-1 text-xs tabular-nums">
            最近 {counts.all} 条 · 成功 {counts.ok} · 需关注 {counts.all - counts.ok - counts.error} · 异常 {counts.error}
          </span>}
        </div>
        <div className="flex flex-wrap gap-2">
          <GlassCapsule size="sm" disabled={operation.isPending} onClick={() => operation.mutate('repair')}>
            <Wrench className="size-3.5" />{operation.isPending && operation.variables === 'repair' ? '修复中…' : '修复历史空壳'}
          </GlassCapsule>
          <GlassCapsule size="sm" disabled={logs.isFetching} onClick={() => void logs.refetch()}>
            <RefreshCw className={`size-3.5 ${logs.isFetching ? 'animate-spin' : ''}`} />刷新
          </GlassCapsule>
          <GlassCapsule size="sm" disabled={operation.isPending} onClick={() => setConfirm(!confirm)}>
            <Trash2 className="size-3.5" />{confirm ? '取消' : '清空日志'}
          </GlassCapsule>
        </div>
      </header>
      {confirm && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-rose-400/10 p-3 text-xs text-rose-200">
          清空所有刮削、纠错和修复日志？此操作不可撤销，自动入库、字幕、后台维护原始记录会保留。
          <GlassCapsule size="sm" disabled={operation.isPending} onClick={() => operation.mutate('clear')}>确认清空</GlassCapsule>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Filter label="类别" values={categories} selected={category} choose={setCategory} />
        <Filter label="状态" values={statuses} selected={status} choose={setStatus} />
        <label className="flex min-w-0 basis-60 flex-1 items-center gap-2 rounded-full border border-[var(--stroke-hi)] bg-black/20 px-3 py-2 focus-within:border-[var(--ink)]">
          <Search className="size-4 shrink-0 text-[var(--text-dim)]" />
          <input type="search" aria-label="搜索任务日志" value={search} onChange={e => setSearch(e.target.value)}
            placeholder="搜索番号、文件名或日志内容…" className="min-w-0 flex-1 bg-transparent text-xs outline-none" />
        </label>
      </div>
      {logs.isError && <p role="alert" className="text-sm text-rose-300">日志读取失败，请检查管理员权限和连接后刷新。</p>}
      {logs.isPending ? <p className="p-6 text-center text-sm">正在读取日志…</p> : !items.length && !logs.isError ? (
        <p className="p-8 text-center text-sm text-[var(--text-dim)]">
          {category === 'all' && status === 'all' && !q ? '暂无任务日志，运行一次刮削后可在这里查看详情。' : '没有匹配的日志，请调整筛选条件。'}
        </p>
      ) : (
        <div className="divide-y divide-white/[0.07] overflow-hidden rounded-2xl border border-white/[0.08]">
          {items.map(entry => {
            const open = expanded[entry.uid] ?? initial?.uid === entry.uid;
            return <LogRow key={entry.uid} entry={entry} open={open}
              toggle={() => setExpanded(prev => ({ ...prev, [entry.uid]: !open }))} />;
          })}
        </div>
      )}
    </section>
  );
}
