import { SiteRulesPanel } from '@/components/admin/SiteRulesPanel';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { transport } from '@/adapters/transport';
import { Bell, Check, ChevronDown, ChevronUp, ExternalLink, RefreshCw, CheckCheck } from 'lucide-react';

export interface Series {
  key: string;
  title: string;
  source: string;
  site_origin?: string;
  source_name: string;
  reported: number;
  complete: boolean;
  reference: boolean;
  rank: number;
  page_url: string;
  episodes: { number: number; page_url: string }[];
  following: boolean;
  checking: boolean;
  new_numbers: number[];
  warning: string;
  checked_at: string;
  revision: number;
  status: string;
  disabled?: boolean;
  notice?: string;
  same_title?: string[];
}

interface Props {
  item: Series;
  expanded: boolean;
  busy: boolean;
  pending: boolean;
  canFetch: boolean;
  repair?: boolean;
  alternatives: Series[];
  active: boolean;
  onExpand: () => void;
  onFollow: () => void;
  onCheck: () => void;
  onSeen: () => void;
}

function safeUrl(raw: string, source: string, originHint?: string) {
  // New servers bind every generated URL to the selected site. Keep the old allow-list for older servers.
  if (originHint !== undefined) {
    if (!originHint || originHint.length > 261 ||
        !/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/.test(originHint) ||
        /\.(?:local|lan|home|internal|localhost|onion|arpa)$/.test(originHint) ||
        !raw?.startsWith(originHint + '/')) return '';
    const path = raw.slice(originHint.length);
    return /^\/[a-zA-Z0-9._~/-]{1,420}$/.test(path) && !path.includes('//') &&
      !path.split('/').some(part => part === '..' || part === '.') ? raw : '';
  }
  if (source === 'ai') {
    return /^https:\/\/www\.ysttv\.com\/duanju\/[1-9]\d*-[\w-]+\/(?:[1-9]\d*\/)?$/.test(raw) ? raw : '';
  }
  const origin = source === 'recent' ? 'https://hongguopian.com'
    : source === 'net' ? 'https://appnetflav.com' : source === 'happ' ? 'https://apphongguo.com' : '';
  return origin && raw.startsWith(origin) &&
    /^\/vod\/(?:detail\/id\/[1-9]\d*|play\/id\/[1-9]\d*\/sid\/1\/nid\/[1-9]\d*)\.html$/.test(raw.slice(origin.length)) ? raw : '';
}

function when(stamp: string) {
  const value = new Date(stamp);
  return Number.isFinite(+value) ? value.toLocaleString('zh-CN', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }) : '';
}

export function SeriesRow({ item, expanded, busy, pending, canFetch, repair, alternatives, active, onExpand, onFollow, onCheck, onSeen }: Props) {
  const isRef = item.reference;
  const unreadSet = new Set(isRef ? [] : item.new_numbers);
  const episodes = isRef ? [] : item.episodes.map((ep) => ({ number: ep.number, url: safeUrl(ep.page_url, item.source, item.site_origin) })).filter((ep) => ep.url);
  const siteUrl = !isRef ? safeUrl(item.page_url, item.source, item.site_origin) : '';
  const warn = item.warning;
  const matches = alternatives.map(other => ({ ...other, url: safeUrl(other.page_url, other.source, other.site_origin) }))
    .filter(other => other.url && !other.disabled && other.source !== item.source);
  const writeDisabled = busy || pending;
  const btn = 'min-h-9 px-3 rounded-full border text-[11px] inline-flex items-center gap-1 shrink-0 cursor-pointer disabled:opacity-50 transition-colors';
  const subBtn = 'min-h-9 px-2 rounded-full border text-[11px] inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 transition-colors';

  return (
    <article data-testid="drama-series" aria-busy={pending} className={`rounded-xl border px-3 py-2.5 flex flex-col gap-2 min-w-0 transition-colors ${unreadSet.size > 0 ? 'border-[var(--stroke-hi)] bg-white/[0.05]' : 'border-[var(--stroke)] bg-white/[0.03]'}`}>
      <div className="flex flex-wrap items-start justify-between gap-2 min-w-0">
        <div className="min-w-[min(100%,180px)] flex-1">
          <div className="flex flex-wrap items-baseline gap-1.5 min-w-0">
            {item.rank > 0 && <span className="text-[11px] font-semibold text-[var(--ink)] shrink-0">#{item.rank}</span>}
            <h3 className="text-sm min-w-0 max-w-full font-semibold text-white leading-snug [overflow-wrap:anywhere]">{item.title}</h3>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-dim)] min-w-0">
            <span className="px-2 py-0.5 rounded-full bg-white/[0.04] border border-[var(--stroke)] max-w-[130px] truncate">{item.source_name || item.source}</span>
            {isRef && <span className="px-2 py-0.5 rounded-full bg-white/[0.05] border border-[var(--stroke)] text-white/75">仅榜单参考</span>}
            {item.status && <span className="break-words">{item.status}</span>}
            {expanded && unreadSet.size > 0 && <span className="px-1.5 py-0.5 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] font-semibold shrink-0">新到 {unreadSet.size} 集</span>}
          </div>
        </div>
        {!isRef && (
          <div className="flex flex-wrap items-center gap-1.5">
            <button type="button" onClick={onExpand} disabled={busy && !expanded} aria-expanded={expanded} className={`${btn} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.12] text-white/85`}>
              {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
              {expanded ? '收起' : item.disabled ? '查看记录' : '查看分集'}
            </button>
            <button type="button" disabled={busy || ((!active || item.disabled) && !item.following)} title={item.following ? '取消追更' : '追更这部剧'} onClick={onFollow} className={`${btn} ${item.following ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold' : 'bg-white/[0.05] hover:bg-white/[0.12] border-[var(--stroke)] text-white/80'}`}>
              {pending && !expanded ? <RefreshCw className="w-3 h-3 animate-spin" /> : item.following ? <Check className="w-3 h-3" /> : <Bell className="w-3 h-3" />}
              {item.following ? '取消追更' : '追更'}
            </button>
          </div>
        )}
      </div>
      {unreadSet.size > 0 && !expanded && <p className="text-xs text-[var(--ink)]">
        新到第 {item.new_numbers.slice(0, 8).join('、')} 集{unreadSet.size > 8 ? ' 等' : ''}
      </p>}
      {warn && <p className="text-[11px] text-[var(--gold)] leading-snug break-words">{warn}</p>}
      {item.notice && !pending && !warn && <p role="status" className="text-xs text-[var(--ink)]">{item.notice}</p>}
      {!isRef && expanded && (
        <div className="pt-2 border-t border-[var(--stroke)] flex flex-col gap-2 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px] text-[var(--text-dim)]">
            <span className="truncate">{item.checked_at ? `上次核对 ${when(item.checked_at)}` : '分集在原站打开'}</span>
            <div className="flex flex-wrap items-center gap-1.5">
              {unreadSet.size > 0 && <button type="button" disabled={writeDisabled} onClick={onSeen} className={`${subBtn} border-[var(--stroke-hi)] bg-[var(--soft)] text-[var(--ink)]`}><CheckCheck className="w-3 h-3" />标记这次已读</button>}
              {canFetch && !item.disabled && <button type="button" disabled={writeDisabled} onClick={onCheck} className={`${subBtn} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.12] text-white/80`}><RefreshCw className={`w-3 h-3 ${pending ? 'animate-spin' : ''}`} />{pending ? '核对中' : repair ? '重新找链接' : '重新核对'}</button>}
              {siteUrl && <a href={siteUrl} target="_blank" rel="noopener noreferrer" className={`${subBtn} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.12] text-white/75`}>原站<ExternalLink className="w-3 h-3" /></a>}
            </div>
          </div>
          {item.disabled ? <p className="text-xs text-[var(--text-dim)]">{item.episodes.length
            ? `上次列出 ${item.episodes.length} 集，已停用旧链接。` : '没有可用的旧链接。'}</p> : episodes.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {episodes.map((ep) => <a key={`${ep.number}-${ep.url}`} href={ep.url} target="_blank" rel="noopener noreferrer" className={`min-h-9 px-3 rounded-lg border text-xs inline-flex items-center gap-1 transition-colors ${unreadSet.has(ep.number) ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold' : 'bg-white/[0.04] hover:bg-white/[0.12] border-[var(--stroke)] text-white/85'}`}>第{ep.number}集{unreadSet.has(ep.number) && <span className="text-[10px]">新</span>}</a>)}
            </div>
          ) : <p className="text-xs text-[var(--text-dim)]">{pending ? '正在核对最新分集…' : !active ? '已暂停站外核对' : !canFetch ? (item.following ? '服务器将定时核对你追的剧。' : '追更后由服务器定时核对，也可以到原站选集。') : '暂无可直达的公开分集'}</p>}
          {matches.length > 0 && <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-dim)]">
            <span>其他来源有同名剧，请核对版本</span>
            {matches.map(other => <a key={other.key} href={other.url} target="_blank" rel="noopener noreferrer"
              className={`${subBtn} border-[var(--stroke)] text-white/80 hover:bg-white/[0.12]`}>
              {other.source_name}<ExternalLink className="w-3 h-3" /></a>)}
          </div>}
        </div>
      )}
    </article>
  );
}

interface Directory {
  items: Series[];
  supports_site_rules?: boolean;
  boards: { reference?: boolean; source: string; name: string; checked_at: string; checking: boolean; warning: string; count: number;
    retry?: '' | 'board' | 'more'; issue?: string; notice?: string }[];
  supports_repair?: boolean;
  active: boolean | null;
  more: boolean;
  pending: number;
  checking: boolean;
  can_fetch: boolean;
  unread: number;
  message: string;
}

interface CatalogProps {
  scope: string;
  admin: boolean;
  browse: boolean;
  own: number;
  children: ReactNode;
}

const tabs = { list: '站外新剧', following: '我的追更', charts: '黄果榜单', own: '我的来源' };
type Tab = keyof typeof tabs;

export function DramaCatalog({ scope, admin, browse, own, children }: CatalogProps) {
  const [params, setParams] = useSearchParams();
  const asked = params.get('series');
  const tab: Tab = asked && Object.hasOwn(tabs, asked) ? asked as Tab : 'list';
  const [data, setData] = useState<Directory>();
  const [expanded, setExpanded] = useState('');
  const [term, setTerm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [settings, setSettings] = useState(false);
  const [repairSite, setRepairSite] = useState('');
  const [explained, setExplained] = useState('');
  const qc = useQueryClient();
  const inflight = useRef<AbortController | null>(null);
  const writing = useRef(false);
  const initial = useRef(true);

  const request = useCallback(async (path = '', body: object = {}) => {
    if (writing.current) return;
    inflight.current?.abort();
    const ac = new AbortController();
    inflight.current = ac;
    writing.current = !!path;
    if (path) {
      setBusy(true);
      setMessage('');
    }
    setError('');
    try {
      const raw = await transport.request<Directory>(`/api/v1/short-dramas/catalog${path}`, {
        method: path ? 'POST' : 'GET',
        ...(path ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
        signal: ac.signal,
      });
      if (ac.signal.aborted) return;
      if (!Array.isArray(raw?.boards) || !Array.isArray(raw?.items)) throw new Error();
      setData(raw);
      if (path) setMessage(raw.message);
      void qc.invalidateQueries({ queryKey: ['discovery-updates', scope], refetchType: 'none' });
    } catch (e) {
      if (ac.signal.aborted) return;
      const status = (e as { status?: number })?.status;
      if (status === 401 || status === 403) setData(undefined);
      setError(status === 409 && e instanceof Error && /^[\u4e00-\u9fff][^<>\n]{1,130}$/.test(e.message)
        ? e.message : status === 401 ? '登录已失效，请重新登录。' : status === 403
          ? '当前账号无法执行此操作，请重新读取。' : '短剧目录暂时没有响应。可重试或先看「我的来源」。');
    } finally {
      if (inflight.current === ac) {
        inflight.current = null;
        writing.current = false;
        setBusy(false);
      }
    }
  }, [scope, qc]);

  useEffect(() => {
    // A direct link, restored page or ordinary login must not activate a server-wide setting.
    void request(admin && browse ? '/visit' : '');
    return () => {
      inflight.current?.abort();
      inflight.current = null;
      writing.current = false;
    };
  }, [request, admin, browse]);

  useEffect(() => {
    if (!data || busy || error || tab === 'own') return;
    if (initial.current) {
      initial.current = false;
      if (!browse && admin && data.active && !data.checking) {
        void request('/visit');
        return;
      }
    }
    // Only read the local server while a worker is busy or a member waits for a first check.
    const waiting = data.active && data.pending > 0;
    if (!data.checking && !waiting) return;
    const id = window.setTimeout(() => void request(), data.checking ? 1200 : 10000);
    return () => window.clearTimeout(id);
  }, [request, data, busy, error, tab, admin, browse]);

  useEffect(() => {
    if (!message) return;
    const id = window.setTimeout(() => setMessage(''), 5500);
    return () => window.clearTimeout(id);
  }, [message]);

  function show(next: Tab) {
    const updated = new URLSearchParams(params);
    updated.set('series', next);
    setParams(updated, { replace: true });
    setTerm('');
    setExplained('');
    setRepairSite('');
    setExpanded('');
    setSettings(false);
    setMessage('');
  }

  const enabled = data?.active === true;
  const manage = admin && data?.can_fetch;
  const follows = data?.items.filter(it => it.following).length ?? 0;
  const list = data?.items.filter(it => tab === 'charts' ? it.reference : tab === 'following' ? it.following : !it.reference) ?? [];
  const q = term.trim().toLocaleLowerCase();
  const visible = q ? list.filter(it => (it.title + ' ' + it.source_name).toLocaleLowerCase().includes(q)) : list;
  const boards = data?.boards.filter(it => (it.reference ?? ['charts', 'calendar'].includes(it.source)) === (tab === 'charts')) || [];
  const byKey = new Map(data?.items.map(it => [it.key, it]));
  const checking = boards.some(b => b.checking);
  const details = tab === 'charts' || (tab === 'list' && (settings || (enabled && !list.length && !checking)));
  const action = 'min-h-9 rounded-full px-3 border border-[var(--stroke)] hover:bg-white/[0.07] disabled:opacity-60 cursor-pointer';
  return (
    <section data-testid="drama-catalog" className="min-w-0 space-y-4 text-xs">
      <nav className="flex flex-wrap gap-2" aria-label="短剧来源">
        {(Object.keys(tabs) as Tab[]).map(t => (
          <button key={t} type="button" aria-pressed={tab === t} onClick={() => show(t)}
            className={`${action} ${tab === t ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold' : 'text-[var(--text-secondary)]'}`}>
            {tabs[t]}
            {t === 'own' && own > 0 && ` · ${own}`}
            {t === 'following' && follows > 0 && (data?.unread ? ` · ${data.unread} 部有新集` : ` · ${follows}`)}
          </button>
        ))}
      </nav>
      {tab === 'own' ? children : <>
        {error && <p role="alert" className="text-[var(--gold)]">{error} <button type="button" className={action} onClick={() => void request()}>重新读取</button></p>}
        {data ? <>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
            <h2 className="mr-auto text-base font-bold max-sm:w-full">
              {tab === 'charts' ? '黄果更新表与推荐榜' : tab === 'following' ? '我追的短剧' : '成人 AI 短剧'}
            </h2>
            {list.length > 0 && <input type="search" aria-label="筛选当前短剧" value={term} onChange={e => setTerm(e.target.value)}
              placeholder="找剧名、来源" maxLength={96} className="min-h-9 min-w-0 w-40 max-sm:w-24 max-sm:flex-1 max-w-full rounded-full bg-white/[0.05] border border-[var(--stroke)] px-3" />}
            {manage && enabled && <button type="button" className={action} disabled={busy || checking}
              onClick={() => void request('/refresh')}>查新</button>}
            {manage && <button type="button" className={action} aria-expanded={settings} onClick={() => { setRepairSite(''); setSettings(!settings); }}>站外设置</button>}
          </div>
          {(settings || !enabled) && <div className="space-y-2 rounded-xl border border-[var(--stroke)] p-3 text-[var(--text-secondary)]">
            <p>{data.active === null ? '还没有查询站外目录。' : !enabled ? '站外更新已暂停，已有记录仍可查看。' : ''}
              {manage ? '由服务器访问公开目录和选集页。只有追更的剧会定时核对，约每 4 小时一次。此开关影响全服，个人追更各自可见。' :
                '请管理员开启站外更新。'}</p>
            {manage && <button type="button" className={action} disabled={busy} onClick={() => {
              setSettings(false);
              void request('/setting', { enabled: !enabled });
            }}>{enabled ? '暂停全服站外更新' : data.active === null ? '查看站外新剧' : '恢复全服站外更新'}</button>}
          </div>}
          <div className="space-y-1.5 text-[var(--text-dim)] leading-relaxed">
            <p>{tab === 'charts' ? '黄果仅列推荐及更新进度，没有可核对的逐集入口。榜单排名不代表实时播放量。'
              : tab === 'following' ? '新集优先。补上的缺集也会提醒，标记已读不影响观看记录。'
              : '追更之后，新集会出现在个人动态。分集在原站打开。'}</p>
            {tab === 'list' && !details && list.length > 0 && <p>
              {boards.filter(b => b.count > 0).length} 个来源 · {boards.reduce((n, b) => n + b.count, 0)} 条
              {checking ? ' · 正在查新…' : ''}
            </p>}
            {details && <div className="flex flex-wrap gap-x-4 gap-y-1">
              {boards.map(b => <span key={b.source}>{b.name} · {b.count} 条 {b.checking ? ' · 查询中…' : b.checked_at && ` · ${when(b.checked_at)}`}</span>)}
            </div>}
            {(tab !== 'following' || settings) && boards.map(b => {
              if (!b.warning && !b.notice) return null;
              const open = explained === b.source;
              return <div key={b.source} data-testid="drama-source-status">
                <div className="flex items-center gap-2">
                  {b.issue && !b.checking ? <button type="button" aria-expanded={open}
                    className="inline-flex items-center gap-1.5 min-h-9 text-left text-[var(--text-secondary)] cursor-pointer hover:text-white"
                    onClick={() => setExplained(open ? '' : b.source)}>
                    <span className="size-1.5 shrink-0 rounded-full bg-[var(--gold)]" />
                    <span>{b.name} · {b.issue}</span>
                    {open ? <ChevronUp className="size-3 shrink-0" /> : <ChevronDown className="size-3 shrink-0" />}
                  </button> : <span role="status">{b.name} · {b.checking ? '正在核对…' : b.warning || b.notice}</span>}
                  {b.retry && enabled && manage && <button type="button" disabled={busy || b.checking}
                    className={`${action} shrink-0 text-white/90`} aria-label={`重试${b.name}${b.retry === 'more' ? '的较早一页' : ''}`}
                    onClick={() => void request('/retry', { source: b.source })}>
                    {b.retry === 'more' ? '重试这一页' : '重试此来源'}
                  </button>}
                </div>
                {b.issue && open && !b.checking && <div className="pl-3 pb-1 flex flex-wrap items-center gap-2">
                  <span>{b.warning}</span>
                  {manage && data.supports_site_rules && <button type="button" className={action}
                    aria-expanded={repairSite === b.source} onClick={() => setRepairSite(repairSite === b.source ? '' : b.source)}>
                    {repairSite === b.source ? '收起修复' : '修复站点'}
                  </button>}
                </div>}
              </div>;
            })}
            {tab === 'following' && data.pending > 0 && <p>还有 {data.pending} 部排队等候核对，可稍后回来查看。</p>}
            <div role="status" aria-live="polite" className="text-[var(--ink)]">{message}</div>
          </div>
          {manage && data.supports_site_rules && (settings || repairSite) &&
            <SiteRulesPanel compact focus={repairSite && 'drama.' + repairSite} onChanged={() => void request()}/>}
          {visible.length > 0 ? <div className="grid items-start gap-2.5 lg:grid-cols-2">
            {visible.map(it => <SeriesRow key={it.key} item={it} expanded={expanded === it.key} busy={busy}
              pending={it.checking} canFetch={!!manage && enabled} active={enabled} repair={data.supports_repair}
              alternatives={expanded === it.key ? (it.same_title ?? []).map(k => byKey.get(k)).filter((x): x is Series => !!x) : []}
              onExpand={() => {
                const opening = expanded !== it.key;
                setExpanded(opening ? it.key : '');
                if (opening && manage && enabled && !it.disabled && !it.checking) void request('/episodes', { key: it.key });
              }}
              onFollow={() => void request('/follow', { key: it.key, enabled: !it.following })}
              onCheck={() => void (data.supports_repair ? request('/repair', { key: it.key }) : request('/episodes', { key: it.key, refresh: true }))}
              onSeen={() => void request('/seen', { key: it.key, revision: it.revision })}
            />)}
          </div> : <div className="py-8 text-center text-sm text-[var(--text-secondary)]">
            {q ? '当前列表没有匹配的短剧' : tab === 'following' ? <>还没追剧。<button type="button" className={action} onClick={() => show('list')}>去挑一部</button></>
              : data.checking ? '正在读取公开目录，找到的剧会陆续出现…' : enabled ? '暂时没有可显示的剧目，稍后可再查。' : null}
          </div>}
          {tab === 'list' && data.more && manage && enabled && <div className="flex justify-center">
            <button type="button" disabled={busy || checking}
              className={action} onClick={() => void request('/more')}>
              {boards.some(b => b.checking) ? '正在查询…' : '再找一页较早的剧'}
            </button>
          </div>}
        </> : !error && <p role="status">正在读取短剧目录…</p>}
      </>}
    </section>
  );
}
