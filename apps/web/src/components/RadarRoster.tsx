import { useEffect, useState } from 'react';
import type { RadarCoverage, RadarFollow } from '@/types/amane';
import type { RadarSubscription } from '@/api/averaV1';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';

const sources: Record<string, string> = {
  avbase: 'AVBase', javdb: 'JavDB', javbus: 'JavBus', r18dev_local: 'R18 本地', fanza: 'FANZA 离线', javdatabase: 'JavDatabase', plugin: '扩展来源',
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

const control = 'rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-root)] px-3 py-1.5 min-w-0 text-xs sm:text-sm text-[var(--text-primary)]';
type RosterPanel = 'roster' | 'sources' | null;

export function RadarRoster({ actors, busy, demo, openActor, check }: {
  actors: Actor[]; busy: boolean; demo: boolean; openActor: (id: number, name: string) => void; check: (names: string[]) => void;
}) {
  const [panel, setPanel] = useState<RosterPanel>(null);
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState('全部');
  const [order, setOrder] = useState('默认顺序');
  const [chosen, setChosen] = useState<string[]>([]);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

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
  const groupValid = Object.hasOwn(filters, group);
  const activeGroup = groupValid ? group : '全部';

  useEffect(() => {
    if (!groupValid) {
      setGroup('全部');
      setChosen([]);
    }
  }, [groupValid]);

  if (!actors.length) return null;

  const pending = actors.filter(filters.待续查).length;
  const single = actors.filter(filters.仅单一来源).length;
  const focus = (key: string) => {
    setGroup(Object.hasOwn(filters, key) ? key : '全部');
    setPanel('roster');
    setQuery('');
    setChosen([]);
  };
  const narrow = (s: string) => s.normalize('NFKC').toLowerCase().replace(/\s+/g, '');
  const activeFilter = filters[activeGroup] ?? filters.全部;
  const rows = actors.filter(a => activeFilter(a) &&
    [a.name, ...(a.subscription?.aliases ?? [])].some(v => narrow(v).includes(narrow(query))));
  if (order === '缺片多的在前') rows.sort((a, b) => b.follow.missing_count - a.follow.missing_count);
  if (order === '按姓名') rows.sort((a, b) => a.name.localeCompare(b.name));
  if (order === '最近检查') rows.sort((a, b) => (b.meta.lastAttempt || '').localeCompare(a.meta.lastAttempt || ''));
  const selected = rows.filter(a => chosen.includes(a.name));
  const submit = (names: string[]) => {
    if (busy || demo || !names.length) return;
    check(names);
    setChosen([]);
  };
  const toggleDetail = (name: string) => {
    setExpanded(prev => ({ ...prev, [name]: !prev[name] }));
  };

  return (
    <section aria-label="追更名单" className="min-w-0 text-xs">
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          aria-haspopup="dialog"
          aria-expanded={panel === 'roster'}
          className="inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border border-[var(--stroke)] bg-[var(--card)]/70 px-3 py-1 font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--stroke-hi)] hover:text-[var(--ink)]"
          onClick={() => setPanel('roster')}
        >
          <span>演员名单</span>
          <span className="tabular-nums text-[var(--text-dim)]">{actors.length}</span>
        </button>
        <button
          type="button"
          aria-haspopup="dialog"
          aria-expanded={panel === 'sources'}
          className="inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-full border border-[var(--stroke)] bg-[var(--card)]/70 px-3 py-1 text-[var(--text-dim)] transition-colors hover:border-[var(--stroke-hi)] hover:text-[var(--ink)]"
          onClick={() => setPanel('sources')}
        >
          <span>来源覆盖</span>
        </button>
        {pending > 0 && (
          <button
            type="button"
            aria-haspopup="dialog"
            className="inline-flex min-h-8 cursor-pointer items-center gap-1 rounded-full border border-[var(--stroke-hi)] bg-[var(--soft)]/60 px-3 py-1 text-[var(--ink)] transition-colors hover:bg-[var(--soft)]"
            onClick={() => focus('待续查')}
          >
            <span className="tabular-nums">{pending} 位待续查</span>
            <span aria-hidden="true">›</span>
          </button>
        )}
      </div>

      {panel && (
        <GalleryDialog
          title={panel === 'sources' ? '来源覆盖' : '追更名单'}
          onClose={() => setPanel(null)}
          tools={
            <div
              role="tablist"
              aria-label="管理视图"
              className="inline-flex items-center gap-0.5 rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/60 p-0.5 text-xs"
            >
              <button
                type="button"
                role="tab"
                aria-selected={panel === 'roster'}
                onClick={() => setPanel('roster')}
                className={`cursor-pointer rounded-full px-2.5 py-1 transition-colors ${
                  panel === 'roster'
                    ? 'bg-[var(--soft)] font-semibold text-[var(--ink)]'
                    : 'text-[var(--text-dim)] hover:text-white'
                }`}
              >
                名单 <span className="tabular-nums opacity-75">{actors.length}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={panel === 'sources'}
                onClick={() => setPanel('sources')}
                className={`cursor-pointer rounded-full px-2.5 py-1 transition-colors ${
                  panel === 'sources'
                    ? 'bg-[var(--soft)] font-semibold text-[var(--ink)]'
                    : 'text-[var(--text-dim)] hover:text-white'
                }`}
              >
                来源覆盖
              </button>
            </div>
          }
        >
          {panel === 'sources' ? (
            <div className="space-y-3 text-sm">
              <p className="text-xs leading-5 text-[var(--text-dim)]">
                按每位演员最近一次核对统计。多站可以命中同一人，未出结果也可能是还没查过。点来源直达对应筛选名单。
              </p>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {Object.entries(sources).filter(([k]) => k !== 'plugin').map(([k, label]) => {
                  const missing = actors.filter(filters[label + ' 未出结果']).length;
                  const failed = actors.filter(a => a.meta.coverage?.problems?.[k]).length;
                  return (
                    <div key={k} className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/60 p-3">
                      <button
                        type="button"
                        className="w-full text-left enabled:cursor-pointer disabled:opacity-75"
                        disabled={!missing && !failed}
                        onClick={() => focus(label + (missing ? ' 未出结果' : ' 需核实'))}
                      >
                        <div className="flex items-baseline justify-between gap-2">
                          <strong className="text-sm text-[var(--text-primary)]">{label}</strong>
                          <span className="text-xs tabular-nums text-[var(--text-primary)]">
                            {actors.length - missing} / {actors.length} 位有结果
                          </span>
                        </div>
                        {missing > 0 && (
                          <div className="mt-1.5 text-xs text-[var(--ink)]">{missing} 位未出结果 ›</div>
                        )}
                      </button>
                      {failed > 0 && (
                        <button
                          type="button"
                          className="mt-1 block cursor-pointer py-0.5 text-xs text-[var(--gold)] hover:underline"
                          onClick={() => focus(label + ' 需核实')}
                        >
                          {failed} 位需核实 ›
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 pt-1 text-xs">
                {single > 0 && (
                  <button
                    type="button"
                    className="cursor-pointer py-1 text-[var(--ink)] hover:underline"
                    onClick={() => focus('仅单一来源')}
                  >
                    查看仅单一来源的 {single} 位演员 ›
                  </button>
                )}
                {pending > 0 && (
                  <button
                    type="button"
                    className="cursor-pointer py-1 text-[var(--ink)] hover:underline"
                    onClick={() => focus('待续查')}
                  >
                    查看待续查的 {pending} 位演员 ›
                  </button>
                )}
              </div>
              <p className="text-xs text-[var(--text-dim)]">
                “仅此源”指本轮其他来源未返回这部作品。增量检查只反映本轮读到的内容。
              </p>
            </div>
          ) : (
            <div className="space-y-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  aria-label="搜索追更名单"
                  type="search"
                  className={control + ' min-w-36 flex-1'}
                  value={query}
                  placeholder="演员名或别名"
                  onChange={e => { setQuery(e.target.value); setChosen([]); }}
                />
                <select
                  aria-label="筛选追更名单"
                  className={control}
                  value={activeGroup}
                  onChange={e => { setGroup(e.target.value); setChosen([]); }}
                >
                  {Object.keys(filters).map(k => <option key={k} value={k}>{k}</option>)}
                </select>
                <select
                  aria-label="排列追更名单"
                  className={control}
                  value={order}
                  onChange={e => setOrder(e.target.value)}
                >
                  {['默认顺序', '按姓名', '最近检查', '缺片多的在前'].map(k => <option key={k} value={k}>{k}</option>)}
                </select>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
                <p className="min-w-0 leading-5">
                  {rows.length} 位 · 只检查，不下载
                  {busy && <span className="ml-1.5 text-[var(--ink)]">正在检查…</span>}
                </p>
                {!demo && (
                  <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      className={control + ' cursor-pointer disabled:cursor-not-allowed disabled:opacity-50'}
                      disabled={!rows.length || busy}
                      onClick={() => setChosen(selected.length ? [] : rows.slice(0, 100).map(a => a.name))}
                    >
                      {selected.length ? '清空选择' : rows.length > 100 ? '选前 100 位' : '全选这 ' + rows.length + ' 位'}
                    </button>
                    <button
                      type="button"
                      disabled={!selected.length || busy}
                      className="cursor-pointer rounded-xl bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--ink)] disabled:cursor-not-allowed disabled:opacity-50 sm:text-sm"
                      onClick={() => submit(selected.map(a => a.subscription?.target_value || a.name))}
                    >
                      检查所选（{selected.length}）
                    </button>
                  </div>
                )}
              </div>

              {!rows.length ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/45 p-3 text-xs text-[var(--text-dim)]">
                  <span>没有匹配的演员，试试别名或切回全部。</span>
                  {(activeGroup !== '全部' || query) && (
                    <button
                      type="button"
                      className="cursor-pointer rounded-full border border-[var(--stroke-hi)] px-2.5 py-1 text-[var(--ink)] hover:bg-[var(--soft)]"
                      onClick={() => { setGroup('全部'); setQuery(''); setChosen([]); }}
                    >
                      切回全部
                    </button>
                  )}
                </div>
              ) : (
                <div className="space-y-1.5">
                  {rows.map(({ name, follow: f, subscription: sub, meta }) => {
                    const c = meta.coverage;
                    const isCheckpoint = checkpoint(meta);
                    const problemCount = Object.keys(c?.problems ?? {}).length;
                    const contribCount = contributing(meta).size;
                    const hasDetail = Boolean(
                      c || meta.lastSources.length > 0 || (sub?.mode === 'new_only' && sub.baseline_date),
                    );
                    const isExpanded = Boolean(expanded[name]);
                    const policyLabel = sub?.mode === 'new_only'
                      ? '仅追新作'
                      : sub?.mode === 'full_backfill'
                        ? '补齐历史'
                        : '按原设置';

                    return (
                      <article
                        key={name}
                        className="min-w-0 rounded-xl border border-[var(--stroke)]/80 bg-[var(--bg-root)]/55 px-3 py-2"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          {!demo && (
                            <input
                              type="checkbox"
                              aria-label={'选择 ' + name}
                              className="shrink-0 accent-[var(--accent)]"
                              checked={chosen.includes(name)}
                              disabled={busy || (selected.length >= 100 && !chosen.includes(name))}
                              onChange={e => setChosen(e.target.checked ? [...chosen, name] : chosen.filter(k => k !== name))}
                            />
                          )}
                          <button
                            type="button"
                            className="min-w-0 flex-1 truncate text-left text-sm font-medium text-[var(--ink)] enabled:cursor-pointer hover:underline disabled:text-[var(--text-primary)] disabled:no-underline"
                            title={name}
                            disabled={!f.actor_id && demo}
                            onClick={() => { openActor(f.actor_id, name); setPanel(null); setChosen([]); }}
                          >
                            {name} ›
                          </button>
                          <span className="shrink-0 text-xs tabular-nums text-[var(--text-dim)]">
                            在库 {f.owned_count} · 缺 {f.missing_count}
                          </span>
                        </div>

                        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--text-dim)]">
                          <span>{policyLabel}</span>
                          {isCheckpoint ? (
                            <span className="text-[var(--ink)]">· 待续查</span>
                          ) : problemCount > 0 ? (
                            <span className="text-[var(--gold)]">· {problemCount} 来源需核实</span>
                          ) : meta.status === 'error' ? (
                            <span className="text-[var(--danger)]">· 检查失败</span>
                          ) : meta.status === 'partial' ? (
                            <span className="text-[var(--gold)]">· 部分结果</span>
                          ) : meta.status === 'never' ? (
                            <span>· 未检查</span>
                          ) : contribCount > 0 ? (
                            <span>· {contribCount} 源有结果</span>
                          ) : null}

                          <div className="ml-auto flex shrink-0 items-center gap-2">
                            {!demo && (isCheckpoint || ['error', 'partial'].includes(meta.status)) && (
                              <button
                                type="button"
                                className="min-h-7 cursor-pointer text-xs font-medium text-[var(--ink)] hover:underline disabled:cursor-not-allowed disabled:opacity-50"
                                disabled={busy}
                                onClick={() => submit([sub?.target_value || name])}
                              >
                                {isCheckpoint ? '继续核对' : '仅重查此人'}
                              </button>
                            )}
                            {hasDetail && (
                              <button
                                type="button"
                                aria-expanded={isExpanded}
                                className="min-h-7 cursor-pointer text-xs text-[var(--text-dim)] hover:text-[var(--text-primary)]"
                                onClick={() => toggleDetail(name)}
                              >
                                {isExpanded ? '收起详情' : '详情'}
                              </button>
                            )}
                          </div>
                        </div>

                        {isExpanded && hasDetail && (
                          <div className="mt-2 space-y-1 border-t border-[var(--stroke)]/70 pt-2 text-xs text-[var(--text-dim)]">
                            {sub?.mode === 'new_only' && sub.baseline_date && (
                              <div>基准日 {sub.baseline_date}</div>
                            )}
                            {(!c || c.legacy) && meta.lastSources.length > 0 && (
                              <div>上次有结果：{meta.lastSources.map(k => sources[k] || k).join('、')}</div>
                            )}
                            {c && progressText(c) && (
                              <div className="text-[var(--text-primary)]">{progressText(c)}</div>
                            )}
                            <CoverageLine data={c} />
                          </div>
                        )}
                      </article>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </GalleryDialog>
      )}
    </section>
  );
}
