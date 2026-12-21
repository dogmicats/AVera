import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { transport } from '@/adapters/transport';

const names: Record<string, string> = { avbase: 'AVBase', javdb: 'JavDB', javbus: 'JavBus', r18dev_local: 'R18 本地', plugin: '其他来源', library: '仅片库', alert: '仅旧提醒' };
const views: Record<string, string> = {
  all: '全部编号', history: '历史缺片候选', recent: '近期候选', upcoming: '即将发行', owned: '已收普通作品',
  folded: '合集与特殊版本', review: '待核对', undated: '日期待核', ignored: '已排除或暂缓',
};
const states: Record<string, string> = {
  checked: '本轮已查', not_ready: '尚未安装', deferred: '稍后再查', standby: '待命', no_link: '未关联',
  no_match: '未匹配演员', pending: '待续查', partial: '部分结果', unavailable: '未完成',
  login: '需登录', cooldown: '冷却中', changed: '分页变化', identity: '同名待核', interrupted: '中断',
  timeout: '超时', limited: '限流',
};
type Catalogue = {
  total: number; in_inventory: number; released_regular: number; matched: number; baseline: string; phase: string; mode: string;
  pages: Record<string, number>; counts: Record<string, number>;
  sites: Record<string, {count: number; unique: number; latest: string; version: string; behind: boolean; status?: string; problem?: string}>;
  items: {number: string; title: string; state: string; sources: string[]; released: string; owned: boolean}[];
};
const step = 24;
export function RadarCatalogue({name, owner, stamp, busy, onCheck}: {
  name: string; owner: string; stamp?: string | null; busy: boolean; onCheck: () => void;
}) {
  const [open, expand] = useState(false);
  const [view, select] = useState('all');
  const [site, filter] = useState('');
  const [term, type] = useState('');
  const [q, search] = useState('');
  const [offset, move] = useState(0);
  const [copied, mark] = useState('');
  const params = new URLSearchParams({name, view, site, q, offset: String(offset), limit: String(step)});
  const {data, isError, refetch} = useQuery({
    queryKey: ['radar-catalogue', owner, name, stamp, busy, view, site, q, offset],
    queryFn: () => transport.request<Catalogue>('/api/v1/radar/catalogue?' + params),
    retry: false, staleTime: 15000, gcTime: 60000,
  });
  const chip = 'rounded-full border border-[var(--stroke)] px-3 py-1 disabled:opacity-50 aria-pressed:bg-[var(--card)] aria-pressed:border-[var(--accent)] aria-pressed:text-[var(--accent)]';
  const progress = !data?.total ? '尚未建立' : data.phase === 'pending' ? '等待首次核对' :
    data.phase === 'backfill' ? '旧进度已保留，后续将补查前段' : data.phase === 'continuing' ? '自动续查中' :
    data.phase === 'incomplete' ? '部分来源待核' : '按已查来源统计';
  const count = (key: string) => data?.counts[key] ?? 0;
  return <section aria-label="作品目录" className="min-w-0 scroll-mt-20 rounded-2xl bg-[var(--card)] border border-[var(--stroke)] p-4 text-sm space-y-3">
    <div className="flex flex-wrap items-center gap-2">
      <strong>作品目录</strong>
      {data && <span>{data.total} 个编号 · {progress}</span>}
      {isError ? <button className={chip} onClick={() => void refetch()}>读取失败，重试</button>
        : !data ? <span>正在核对已收作品…</span>
        : data.total === 0 ? <button className={chip} disabled={busy} onClick={onCheck}>核对这位演员</button>
        : <button className={chip + ' ml-auto'} aria-expanded={open} onClick={() => expand(!open)}>{open ? '收起目录' : '展开目录'}</button>}
    </div>
    {data && (!data.total ? <p>下次查到作品后自动建立目录。历史作品不会因浏览而进入下载队列。</p> : <>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <span>有片源 <strong>{data.in_inventory}</strong> 个编号</span>
        <span>已发行普通作品估计进度 <strong className="whitespace-nowrap">{count('owned')} / {data.released_regular || '待核'}</strong></span>
      </div>
      {!open && <div className="flex flex-wrap gap-2">
        {['history', 'recent', 'upcoming', 'review'].map(k => <button key={k} className={chip}
          aria-pressed={open && view === k} onClick={() => {select(k); move(0); filter(''); search(''); type(''); expand(true);}}>
          {views[k]} {count(k)}</button>)}
      </div>}
      <p className="text-[var(--text-dim)]">{data.mode === 'new_only' ? '仅提醒新作' : '追更含往期作品'} · {data.baseline || '日期待核'} 前发行的作品可在历史候选中核对。进度仅统计已收普通作品及历史、近期候选，随来源补齐变化。</p>
      {open && <>
        <div className="grid gap-2 md:grid-cols-2">
          {Object.entries(data.sites).sort(([a], [b]) => Object.keys(names).indexOf(a) - Object.keys(names).indexOf(b)).map(([k, s]) => <button className="rounded-xl border border-[var(--stroke)] p-3 text-left aria-pressed:bg-[var(--card)] aria-pressed:border-[var(--accent)] aria-pressed:text-[var(--accent)]"
            key={k} aria-pressed={site === k} onClick={() => {filter(site === k ? '' : k); move(0);}}>
            <strong>{names[k]} · {s.count} 个编号 · 独有 {s.unique}</strong>
            <div>{k === 'library' || k === 'alert' ? '尚未匹配外部目录' : states[s.problem || s.status || ''] || '历史记录'}{data.pages[k] ? ' · 待查第 ' + data.pages[k] + ' 页' : ''}
              {s.version && ' · 资料包 ' + s.version}{s.latest && ' · 最晚发行 ' + s.latest}</div>
            {s.behind && <span className="text-[var(--accent)]">该来源暂未覆盖追更起点后的作品</span>}
          </button>)}
        </div>
        <p>点击来源筛选累计记录。独有指其他外部来源尚未提供该编号。候选仍需核对别名和版本，浏览不会发起下载。</p>
        <div className="flex flex-wrap gap-2">
          {Object.keys(views).map(k => <button key={k} className={chip} aria-pressed={view === k}
            onClick={() => {select(k); move(0);}}>{views[k]} {k === 'all' ? data.total : count(k)}</button>)}
        </div>
        <form className="flex flex-wrap gap-2" onSubmit={e => {e.preventDefault(); search(term.trim()); move(0);}}>
          <input aria-label="搜索作品目录" maxLength={120} value={term} onChange={e => type(e.target.value)}
            className="min-w-0 flex-1 rounded-xl border border-[var(--stroke)] bg-transparent px-3" placeholder="编号或片名" />
          <button className={chip}>搜索目录</button>
          <button type="button" className={chip} onClick={() => {select('all'); move(0); filter(''); search(''); type('');}}>重置</button>
        </form>
        <p className="break-all" aria-live="polite">{names[site] || '全部来源'} · {views[view]} · {data.matched} 个匹配{q && ' · ' + q}</p>
        {data.items.map(row => <div key={row.number} className="flex flex-wrap items-center gap-2 border-t border-[var(--stroke)] pt-2">
          <div className="min-w-0 flex-1 break-words">
            <strong>{row.number}</strong> · {row.released || '日期待核'} · {views[row.state]}
            {row.owned && row.state !== 'owned' && ' · 有片源'}
            {row.title !== row.number && <div>{row.title}</div>}
            <div className="text-[var(--text-dim)]">{row.sources.map(k => names[k]).join(' · ')}</div>
          </div>
          <button className={chip} onClick={async () => {
            try { await navigator.clipboard.writeText(row.number); mark(row.number); }
            catch { mark('!' + row.number); }
          }}>{copied === row.number ? '已复制' : copied === '!' + row.number ? '请选中编号复制' : '复制编号'}</button>
        </div>)}
        {!data.items.length && <p>没有匹配的记录，可重置筛选。</p>}
        {(offset > 0 || data.matched > step) && <div className="flex flex-wrap items-center gap-3">
          <button className={chip} disabled={!offset} onClick={() => move(offset - step)}>上一页</button>
          第 {offset / step + 1} 页
          <button className={chip} disabled={offset + step >= data.matched} onClick={() => move(offset + step)}>下一页</button>
        </div>}
      </>}
    </>)}
  </section>;
}
