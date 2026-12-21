import { useState } from 'react';
import type { RadarCoverage, RadarFollow } from '@/types/amane';
import type { RadarSubscription } from '@/api/averaV1';

const sources: Record<string, string> = {
  avbase: 'AVBase', javdb: 'JavDB', javbus: 'JavBus', r18dev_local: 'R18 本地', plugin: '扩展来源',
};
const outcomes: Record<string, string> = {
  no_match: '未匹配到演员', pending: '已保存进度', checked: '本轮未返回可计数作品', not_ready: '索引未就绪', deferred: '主来源翻页结束后再查',
  standby: '备用，未调用', no_link: '未关联演员页，未调用',
};
const reasons: Record<string, string> = {
  identity: '姓名无法唯一匹配，已跳过，请核对演员别名', timeout: '连接超时，稍后再查', limited: '来源暂时限流',
  unavailable: '本次未取得结果', changed: '页面内容有变化', login: '需核对登录或验证',
  cooldown: '暂缓访问，稍后再查', interrupted: '后续页中断，保留已读内容',
};
type Meta = {
  coverage?: RadarCoverage | null;
  status: string;
  lastAttempt: string | null;
  lastSources: string[];
};
type Actor = { name: string; follow: RadarFollow; subscription?: RadarSubscription; meta: Meta };
function contributing(meta: Meta) {
  const live = !meta.coverage?.legacy && meta.coverage?.counts;
  return new Set(live ? Object.keys(live).filter(k => live[k] > 0) :
    meta.lastSources.flatMap(s => s.toLowerCase().split(',').map(x => x.trim())).filter(Boolean));
}
export function checkpoint(meta: Meta) {
  const c = meta.coverage;
  return !!c && (c.phase === 'continuing' || (c.legacy && Object.keys(c.next_pages).length > 0));
}
export function progressText(c: RadarCoverage) {
  return Object.entries(c.next_pages).map(([k, n]) => (sources[k] || k) + ' 续查第 ' + n + ' 页').join(' · ');
}

export function CoverageLine({ data: c }: { data?: RadarCoverage | null }) {
  if (!c) return null;
  const counts = Object.entries(c.counts ?? {}).map(([k, v]) => (sources[k] || k) + ' ' + v +
    (c.exclusive?.[k] ? '（仅此源 ' + c.exclusive[k] + '）' : ''));
  const other = Object.entries(c.statuses ?? {}).filter(([k]) => !c.problems?.[k] && !c.counts?.[k]);
  return <div className="text-xs leading-5 text-[var(--text-dim)] [overflow-wrap:anywhere]">
    {c.next_pages.avbase && c.scanned != null && <div>AVBase 已读 {c.scanned}{c.expected ? ' / ' + c.expected : ''} 条原始记录，含无编号条目</div>}
    {c.legacy ? <div>旧进度可续查，其他来源待核实。</div> :
      <>{c.incremental && <div>增量核对 · AVBase 首页编号和总数未变，未重查旧页。</div>}
        {c.incremental_sources?.length ? <div>{c.incremental_sources.map(k => sources[k]).join('、')} 已核对首页更新</div> : null}
        {counts.length > 0 && <div>本轮各来源可能重合 · {counts.join(' · ')}</div>}
        {c.unique != null && <div className="flex flex-wrap gap-x-2">
          <span>去重 {c.unique} 部</span><span>已有 {c.owned ?? 0}</span>
          <span>范围外或已排除 {c.filtered ?? 0}</span><span>折叠 {c.folded ?? 0}</span>
          <span>符合条件 {c.eligible ?? 0}</span>
        </div>}
        {other.length > 0 && <details>
          <summary className="cursor-pointer">其他来源（{other.length}）</summary>
          {other.map(([k, v]) => <div key={k}>{sources[k]} · {outcomes[v]}</div>)}
        </details>}
        {Object.entries(c.problems ?? {}).map(([k, v]) =>
          <div className="text-[var(--gold)]" key={k}>{sources[k] || k} · {reasons[v]}</div>)}</>}
  </div>;
}

const control = 'rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-root)] px-3 py-2 min-w-0 text-sm';
export function RadarRoster({ actors, busy, demo, openActor, check }: {
  actors: Actor[]; busy: boolean; demo: boolean; openActor: (id: number) => void; check: (names: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [overview, setOverview] = useState(false);
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState('全部');
  const [order, setOrder] = useState('默认顺序');
  const [chosen, setChosen] = useState<string[]>([]);
  if (!actors.length) return null;
  const filters: Record<string, (a: Actor) => boolean> = {
    全部: () => true,
    待续查: a => checkpoint(a.meta),
    需核实: a => Boolean(Object.keys(a.meta.coverage?.problems ?? {}).length) ||
      (!checkpoint(a.meta) && ['partial', 'error'].includes(a.meta.status)),
    仅单一来源: a => contributing(a.meta).size === 1,
    多个来源有结果: a => contributing(a.meta).size > 1,
    暂无来源结果: a => !contributing(a.meta).size,
    有缺片: a => a.follow.missing_count > 0,
    仅追新作: a => a.subscription?.mode === 'new_only',
    补齐历史: a => a.subscription?.mode === 'full_backfill',
  };
  for (const [key, label] of Object.entries(sources)) {
    filters[label + ' 未出结果'] = a => !contributing(a.meta).has(key);
    if (actors.some(a => a.meta.coverage?.problems?.[key])) {
      filters[label + ' 需核实'] = a => Boolean(a.meta.coverage?.problems?.[key]);
    }
  }
  const pending = actors.filter(filters.待续查).length;
  const single = actors.filter(filters.仅单一来源).length;
  const focus = (key: string) => {setGroup(key); setOpen(true); setQuery(''); setChosen([]);};
  const narrow = (s: string) => s.normalize('NFKC').toLowerCase().replace(/\s+/g, '');
  const rows = actors.filter(a => filters[group](a) &&
    [a.name, ...(a.subscription?.aliases ?? [])].some(v => narrow(v).includes(narrow(query))));
  if (order === '缺片多的在前') rows.sort((a,b) => b.follow.missing_count - a.follow.missing_count);
  if (order === '按姓名') rows.sort((a,b) => a.name.localeCompare(b.name));
  if (order === '最近检查') rows.sort((a,b) => (b.meta.lastAttempt || '').localeCompare(a.meta.lastAttempt || ''));
  const selected = rows.filter(a => chosen.includes(a.name));
  const submit = (names: string[]) => { check(names); setChosen([]); };
  return <section aria-label="追更名单" className="min-w-0 text-sm">
    <div className="flex flex-wrap gap-3 items-center">
      <button className="font-medium text-[var(--ink)] cursor-pointer py-1" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? '收起名单' : '查找与管理演员'} {open ? '⌃' : '⌄'}
      </button>
      <button className="cursor-pointer text-[var(--ink)] py-1" aria-expanded={overview}
        onClick={() => setOverview(!overview)}>来源覆盖{single ? ' · ' + single + ' 位仅单一来源' : ''} {overview ? '⌃' : '⌄'}</button>
      {pending > 0 && <button className="text-[var(--text-dim)] cursor-pointer" onClick={() => {
        setOpen(true); setGroup('待续查'); setQuery(''); setChosen([]);
      }}>{pending} 位已保存进度 · 查看续查位置 ›</button>}
    </div>
    {overview && <div className="p-3 mt-2 space-y-2 rounded-2xl border border-[var(--stroke)] bg-[var(--card)]">
      <p className="text-xs leading-5 text-[var(--text-dim)]">
        按每位演员最近一次核对统计。多站可以命中同一人，未出结果也可能是还没查过。点来源可查看对应名单。
      </p>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        {Object.entries(sources).filter(([k]) => k !== 'plugin').map(([k, label]) => {
          const missing = actors.filter(filters[label + ' 未出结果']).length;
          const failed = actors.filter(a => a.meta.coverage?.problems?.[k]).length;
          return <div key={k} className="p-3 rounded-xl bg-[var(--bg-root)]/70">
            <button className="text-left w-full cursor-pointer" disabled={!missing && !failed}
              onClick={() => focus(label + (missing ? ' 未出结果' : ' 需核实'))}>
              <strong>{label}</strong>
              <div className="my-1 text-[var(--text-primary)] tabular-nums">{actors.length - missing} / {actors.length} 位有结果</div>
              {missing > 0 && <div className="text-xs text-[var(--ink)]">{missing} 位未出结果 ›</div>}
            </button>
            {failed > 0 && <button className="text-xs text-[var(--gold)] py-1 cursor-pointer"
              onClick={() => focus(label + ' 需核实')}>{failed} 位需核实 ›</button>}
          </div>;
        })}
      </div>
      {single > 0 && <button className="text-[var(--ink)] text-xs cursor-pointer py-1" onClick={() => focus('仅单一来源')}>
        查看仅单一来源的 {single} 位演员 ›
      </button>}
      <p className="text-xs text-[var(--text-dim)]">“仅此源”指本轮其他来源未返回这部作品。增量检查只反映本轮读到的内容。</p>
    </div>}
    {open && <div className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-3 space-y-3 mt-2">
      <div className="flex flex-wrap items-center gap-2">
        <input aria-label="搜索追更名单" type="search" className={control + ' grow'} value={query} placeholder="演员名或别名"
          onChange={e => {setQuery(e.target.value); setChosen([]);}}/>
        <select aria-label="筛选追更名单" className={control} value={group} onChange={e => {setGroup(e.target.value); setChosen([]);}}>
          {Object.keys(filters).map(k => <option key={k}>{k}</option>)}
        </select>
        <select aria-label="排列追更名单" className={control} value={order} onChange={e => setOrder(e.target.value)}>
          {['默认顺序','按姓名','最近检查','缺片多的在前'].map(k => <option key={k}>{k}</option>)}
        </select>
        {!demo && <><button className={control} disabled={!rows.length || busy}
          onClick={() => setChosen(selected.length ? [] : rows.slice(0,100).map(a => a.name))}>
          {selected.length ? '清空选择' : rows.length > 100 ? '选前 100 位' : '全选这 ' + rows.length + ' 位'}
        </button>
        <button disabled={!selected.length || busy} className="rounded-xl py-2 px-3 bg-[var(--soft)] text-[var(--ink)] disabled:opacity-50"
          onClick={() => submit(selected.map(a => a.subscription?.target_value || a.name))}>
          检查所选（{selected.length}）
        </button></>}
      </div>
      <p className="text-xs text-[var(--text-dim)]">{rows.length} 位 · 按原范围核对，不发起下载。缺片按作品去重，来源条数含重复。</p>
      <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3 max-h-[46vh] overflow-y-auto">
        {!rows.length && <p className="text-sm p-3">没有匹配的演员，试试别名或切回全部。</p>}
        {rows.map(({ name, follow: f, subscription: sub, meta }) => {
          const c = meta.coverage;
          return <article key={name} className="min-w-0 space-y-1 rounded-xl p-3 bg-[var(--bg-root)]/60">
            <div className="flex items-center gap-2">
              {!demo && <input type="checkbox" aria-label={'选择 ' + name} checked={chosen.includes(name)}
                disabled={busy || (selected.length >= 100 && !chosen.includes(name))}
                onChange={e => setChosen(e.target.checked ? [...chosen,name] : chosen.filter(k => k !== name))}/>}
              <button className="min-w-0 text-left font-medium break-all text-[var(--ink)]" disabled={!f.actor_id}
                onClick={() => { openActor(f.actor_id); setOpen(false); setChosen([]); }}>{name}{f.actor_id ? ' ›' : ''}</button>
              <span className="text-xs shrink-0 ml-auto">在库 {f.owned_count} · 已知缺 {f.missing_count}</span>
            </div>
            <div className="text-xs text-[var(--text-dim)]">
              {sub?.mode === 'new_only' ? '仅追新作' + (sub.baseline_date ? ' · 基准日 ' + sub.baseline_date : '') :
                sub?.mode === 'full_backfill' ? '补齐历史' : '按原设置检查'}
              {(!c || c.legacy) && meta.lastSources.length > 0 && ' · 上次有结果 ' + meta.lastSources.map(k => sources[k] || k).join('、')}
            </div>
            {c && progressText(c) && <div className="text-sm">{progressText(c)}</div>}
            <CoverageLine data={c}/>
            {!demo && (checkpoint(meta) || ['error','partial'].includes(meta.status)) &&
              <button className="text-xs text-[var(--ink)] py-1" disabled={busy}
                onClick={() => submit([sub?.target_value || name])}>{checkpoint(meta) ? '继续核对' : '仅重查此人'}</button>}
          </article>;
        })}
      </div>
    </div>}
  </section>;
}
