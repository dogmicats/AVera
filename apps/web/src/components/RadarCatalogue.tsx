import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { transport } from '@/adapters/transport';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { useApp } from '@/state/appStore';

const names: Record<string, string> = { avbase: 'AVBase', javdb: 'JavDB', javbus: 'JavBus', r18dev_local: 'R18 离线库', fanza: 'FANZA', javdatabase: 'JavDatabase', plugin: '其他来源', library: '本地片库', alert: '历史记录' };
const views: Record<string, string> = {
  all: '全部', upcoming: '待发布新作', recent: '近期新作', history: '旧作补全', owned: '已有',
  folded: '已过滤合集', review: '待核对', undated: '待定日期', ignored: '已忽略',
};
const states: Record<string, string> = {
  checked: '正常', not_ready: '未启用', deferred: '稍后', standby: '备用', no_link: '未关联',
  no_match: '未收录', pending: '同步中', partial: '部分结果', unavailable: '不可用',
  login: '需验证', cooldown: '跳过中', changed: '页面变化', identity: '同名待核', interrupted: '中断',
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
  const { bossMode } = useApp();
  const [open, expand] = useState(false);
  const [view, select] = useState('all');
  const [site, filter] = useState('');
  const [term, type] = useState('');
  const [q, search] = useState('');
  const [offset, move] = useState(0);
  const [copied, mark] = useState('');

  useEffect(() => {
    if (bossMode) expand(false);
  }, [bossMode]);

  const params = new URLSearchParams({name, view, site, q, offset: String(offset), limit: String(step)});
  const {data, isError, refetch} = useQuery({
    queryKey: ['radar-catalogue', owner, name, stamp, busy, view, site, q, offset],
    queryFn: () => transport.request<Catalogue>('/api/v1/radar/catalogue?' + params),
    enabled: !bossMode,
    retry: false, staleTime: 15000, gcTime: 60000,
  });
  const chip = 'cursor-pointer rounded-full border border-[var(--stroke)] px-2.5 py-1 text-xs transition-colors hover:border-[var(--stroke-hi)] disabled:cursor-not-allowed disabled:opacity-50 aria-pressed:bg-[var(--soft)] aria-pressed:border-[var(--accent)] aria-pressed:text-[var(--ink)]';
  const progress = !data?.total ? '尚未建立' : data.phase === 'pending' ? '等待首次核对' :
    data.phase === 'backfill' ? '旧进度已保留，后续将补查前段' : data.phase === 'continuing' ? '自动续查中' :
    data.phase === 'incomplete' ? '部分来源待核' : '按已查来源统计';
  const count = (key: string) => data?.counts[key] ?? 0;
  const resetFilters = () => { select('all'); move(0); filter(''); search(''); type(''); };
  const hasFilters = view !== 'all' || Boolean(site) || Boolean(q) || offset > 0;

  return (
    <section
      aria-label="作品目录"
      className="shrink-0 text-xs tabular-nums"
    >
      <button type="button" className={chip + ' min-h-8 cursor-pointer'}
        title={name + ' · ' + (isError ? '读取失败，点此重试' : progress)}
        disabled={!isError && (!data || (!data.total && busy))}
        aria-haspopup={data?.total ? 'dialog' : undefined}
        aria-expanded={data?.total ? open : undefined}
        onClick={() => {
          if (isError) void refetch();
          else if (data?.total) expand(true);
          else if (data && !busy) onCheck();
        }}>
        {isError ? '读取失败，重试' : !data ? '加载中…' : !data.total ? '更新这位演员' :
          <>全部作品 <span className="text-[var(--text-dim)]">{data.total}</span> <span aria-hidden="true">›</span></>}
      </button>

      {open && !bossMode && (
        <GalleryDialog
          title={`${name} · 作品目录`}
          onClose={() => expand(false)}
        >
          <div className="space-y-3 text-sm">
            {isError ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--danger)]/35 bg-[var(--danger)]/10 p-3 text-xs text-[var(--danger)]">
                <span>作品目录读取失败，请检查连接后重试。</span>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button type="button" className={chip} onClick={() => void refetch()}>重试</button>
                  {hasFilters && <button type="button" className={chip} onClick={resetFilters}>重置筛选</button>}
                </div>
              </div>
            ) : !data ? (
              <p className="py-4 text-xs text-[var(--text-dim)]">正在核对已收作品…</p>
            ) : !data.total ? (
              <div className="space-y-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/45 p-3 text-xs text-[var(--text-dim)]">
                <p>下次查到作品后自动建立目录。历史作品不会因浏览而进入下载队列。</p>
                <button type="button" className={chip} disabled={busy} onClick={onCheck}>核对这位演员</button>
              </div>
            ) : (
              <>
                <div className="space-y-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/45 p-3 text-xs">
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[var(--text-primary)] tabular-nums">
                    <span>片库已有 <strong>{data.in_inventory}</strong> 部</span>
                    <span>已收进度 <strong className="whitespace-nowrap">{count('owned')} / {data.released_regular || '—'}</strong></span>
                  </div>
                  <details>
                    <summary className="cursor-pointer py-1 text-[var(--text-dim)]">
                      {site ? '筛选来源 · ' + (names[site] || site) : '查看数据来源'}
                    </summary>
                    <p className="leading-5 text-[var(--text-dim)]">
                      {data.mode === 'new_only' ? '仅提醒新作' : '追更含往期作品'} · {data.baseline || '日期待核'} 前发行的作品可在历史候选中核对。进度仅统计已收普通作品及历史、近期候选，随来源补齐变化。
                    </p>
                    <div className="mt-2 grid gap-2 sm:grid-cols-2">
                      {Object.entries(data.sites)
                        .sort(([a], [b]) => {
                          const ia = Object.keys(names).indexOf(a);
                          const ib = Object.keys(names).indexOf(b);
                          return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib);
                        })
                        .map(([k, s]) => (
                          <button
                            type="button"
                            key={k}
                            aria-pressed={site === k}
                            onClick={() => { filter(site === k ? '' : k); move(0); }}
                            className="cursor-pointer rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/55 p-3 text-left text-xs transition-colors hover:border-[var(--stroke-hi)] aria-pressed:border-[var(--accent)] aria-pressed:bg-[var(--soft)]/60"
                          >
                            <strong className="text-sm text-[var(--text-primary)]">
                              {names[k] || k} · {s.count} 个编号 · 独有 {s.unique}
                            </strong>
                            <div className="mt-1 text-[var(--text-dim)]">
                              {k === 'library' || k === 'alert' ? '尚未匹配外部目录' : states[s.problem || s.status || ''] || '历史记录'}
                              {data.pages[k] ? ' · 待查第 ' + data.pages[k] + ' 页' : ''}
                              {s.version && ' · 资料包 ' + s.version}
                              {s.latest && ' · 最晚发行 ' + s.latest}
                            </div>
                            {s.behind && <div className="mt-1 text-[var(--accent)]">该来源暂未覆盖追更起点后的作品</div>}
                          </button>
                        ))}
                    </div>
                    <p className="text-xs text-[var(--text-dim)]">
                      点击来源筛选累计记录。独有指其他外部来源尚未提供该编号。候选仍需核对别名和版本，浏览不会发起下载。
                    </p>
                  </details>
                </div>

                <div className="flex flex-wrap gap-1.5" role="group" aria-label="目录分类筛选">
                  {Object.keys(views).map(k => (
                    <button
                      type="button"
                      key={k}
                      className={chip}
                      aria-pressed={view === k}
                      onClick={() => { select(k); move(0); }}
                    >
                      {views[k]} <span className="tabular-nums opacity-75">{k === 'all' ? data.total : count(k)}</span>
                    </button>
                  ))}
                </div>

                <form className="flex flex-wrap gap-2" onSubmit={e => { e.preventDefault(); search(term.trim()); move(0); }}>
                  <input
                    aria-label="搜索作品目录"
                    maxLength={120}
                    value={term}
                    onChange={e => type(e.target.value)}
                    className="min-w-0 flex-1 rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-root)]/60 px-3 py-1.5 text-xs sm:text-sm text-[var(--text-primary)]"
                    placeholder="编号或片名"
                  />
                  <button type="submit" className={chip}>搜索目录</button>
                  <button type="button" className={chip} onClick={resetFilters}>重置</button>
                </form>

                <p className="break-all text-xs text-[var(--text-dim)]" aria-live="polite">
                  {names[site] || site || '全部来源'} · {views[view]} · {data.matched} 个匹配{q && ' · ' + q}
                </p>

                <div className="space-y-2">
                  {data.items.map(row => (
                    <div key={row.number} className="flex flex-wrap items-center gap-2 border-t border-[var(--stroke)] pt-2 text-xs sm:text-sm">
                      <div className="min-w-0 flex-1 break-words">
                        <strong className="font-mono text-[var(--text-primary)]">{row.number}</strong>
                        <span className="text-[var(--text-dim)]">
                          {' · '}{row.released || '日期待核'}{' · '}{views[row.state] || row.state}
                          {row.owned && row.state !== 'owned' && ' · 有片源'}
                        </span>
                        {row.title !== row.number && (
                          <div className="mt-0.5 text-xs text-[var(--text-secondary)]">{row.title}</div>
                        )}
                        <div className="mt-0.5 text-xs text-[var(--text-dim)]">
                          {row.sources.map(k => names[k] || k).join(' · ')}
                        </div>
                      </div>
                      <button
                        type="button"
                        className={chip + ' shrink-0'}
                        onClick={async () => {
                          try { await navigator.clipboard.writeText(row.number); mark(row.number); }
                          catch { mark('!' + row.number); }
                        }}
                      >
                        {copied === row.number ? '已复制' : copied === '!' + row.number ? '请选中编号复制' : '复制编号'}
                      </button>
                    </div>
                  ))}
                  {!data.items.length && (
                    <p className="py-2 text-xs text-[var(--text-dim)]">没有匹配的记录，可重置筛选。</p>
                  )}
                </div>

                {(offset > 0 || data.matched > step) && (
                  <div className="flex flex-wrap items-center gap-3 border-t border-[var(--stroke)] pt-3 text-xs tabular-nums">
                    <button type="button" className={chip} disabled={!offset} onClick={() => move(offset - step)}>上一页</button>
                    <span>第 {offset / step + 1} 页</span>
                    <button type="button" className={chip} disabled={offset + step >= data.matched} onClick={() => move(offset + step)}>下一页</button>
                  </div>
                )}
              </>
            )}
          </div>
        </GalleryDialog>
      )}
    </section>
  );
}
