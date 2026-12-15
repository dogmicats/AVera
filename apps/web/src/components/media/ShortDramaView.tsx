import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bookmark,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  Flame,
  Layers,
  Lock,
  Plus,
  RefreshCw,
  Rss,
  Search,
  SlidersHorizontal,
  Trash2,
  X,
} from 'lucide-react';
import { DramaCatalog } from './DramaCatalog';
import { DramaPoster, LocalEpisodes, normalizeInventory, type DramaInventory } from './DramaLibrary';
import { transport } from '@/adapters/transport';
import { useMemoryAccess } from '@/components/PersonalMemory';

export interface ShortDramaFeed {
  id: number;
  name: string;
  mode: 'feed' | 'paste' | 'index';
  count: number;
  updated_at: string;
  warning: string;
}

export interface ShortDramaEpisode {
  id: number;
  label: string;
  title: string;
  sources: string[];
  kind: 'magnet' | 'ed2k' | 'page';
  size_text: string;
  saved: boolean;
  page_url: string;
}

export interface ShortDramaItem {
  key: string;
  title: string;
  following: boolean;
  rank: number;
  ranked: boolean;
  rank_source: string;
  episode_count: number;
  sources: string[];
  episodes: ShortDramaEpisode[];
  poster_url?: string;
  library?: DramaInventory;
  new_numbers?: number[];
}

export interface ShortDramaState {
  catalog_available?: boolean;
  feed_tools?: boolean;
  feed_undo?: { id: number; receipt: string };
  feed_preview?: { id: number; host: string; count: number; overlap: number; previous: number; titles: string[]; receipt: string };
  can_fetch: boolean;
  feeds: ShortDramaFeed[];
  items: ShortDramaItem[];
  message: string;
}

interface ShortDramaViewProps {
  browse?: boolean;
  isAdmin?: boolean;
}

type BusyAction =
  | null
  | { type: 'sniff' }
  | { type: 'import' }
  | { type: 'follow'; key: string }
  | { type: 'keep'; id: number }
  | { type: 'feed'; id: number }
  | { type: 'remove'; id: number };

const MODE_LABELS: Record<ShortDramaFeed['mode'], string> = {
  feed: '公开源',
  paste: '粘贴列表',
  index: '索引源',
};

const KIND_LABELS: Record<ShortDramaEpisode['kind'], string> = {
  magnet: '磁力',
  ed2k: '电驴',
  page: '目录',
};

function sanitizeTextNotice(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  const cleaned = raw
    .replace(/[\u0000-\u001F\u007F]+/g, ' ')
    .replace(/https?:\/\/\S+/gi, '外部来源')
    .replace(/[a-z0-9._%+-]+:[^@\s]+@/gi, '')
    .trim();
  return cleaned;
}

function normalizeLocalPosterUrl(raw: unknown): string | undefined {
  if (typeof raw !== 'string') return undefined;
  const trimmed = raw.trim();
  if (!trimmed || !/^\/(?!\/)[^\s"'<>]+$/.test(trimmed)) return undefined;
  return trimmed;
}

function normalizePositiveNumbers(raw: unknown): number[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const nums = raw
    .map((entry) => Math.floor(Number(entry)))
    .filter((num) => Number.isFinite(num) && num > 0);
  return nums.length > 0 ? nums : undefined;
}

function formatUpdatedAt(raw: string): string {
  const trimmed = (raw || '').trim();
  if (!trimmed) return '';
  const parsed = new Date(trimmed);
  if (Number.isNaN(parsed.getTime())) {
    return sanitizeTextNotice(trimmed).slice(0, 24);
  }
  const mm = String(parsed.getMonth() + 1).padStart(2, '0');
  const dd = String(parsed.getDate()).padStart(2, '0');
  const hh = String(parsed.getHours()).padStart(2, '0');
  const min = String(parsed.getMinutes()).padStart(2, '0');
  return `${mm}-${dd} ${hh}:${min}`;
}

function normalizeFeedMode(raw: unknown): ShortDramaFeed['mode'] {
  if (raw === 'feed' || raw === 'paste' || raw === 'index') return raw;
  return 'paste';
}

function normalizeEpisodeKind(raw: unknown): ShortDramaEpisode['kind'] {
  if (raw === 'magnet' || raw === 'ed2k' || raw === 'page') return raw;
  return 'page';
}

function normalizeStringList(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((entry) => (typeof entry === 'string' ? sanitizeTextNotice(entry) : ''))
    .filter(Boolean);
}

function normalizeState(raw: unknown): ShortDramaState {
  const obj = (raw && typeof raw === 'object' ? raw : {}) as Partial<ShortDramaState>;
  const feeds: ShortDramaFeed[] = Array.isArray(obj.feeds)
    ? obj.feeds
        .filter((f): f is ShortDramaFeed => Boolean(f && typeof f === 'object'))
        .map((f) => ({
          id: Number(f.id) || 0,
          name: sanitizeTextNotice(f.name) || '未命名来源',
          mode: normalizeFeedMode(f.mode),
          count: Math.max(0, Number(f.count) || 0),
          updated_at: typeof f.updated_at === 'string' ? f.updated_at : '',
          warning: sanitizeTextNotice(f.warning),
        }))
    : [];

  const items: ShortDramaItem[] = Array.isArray(obj.items)
    ? obj.items
        .filter((it): it is ShortDramaItem => Boolean(it && typeof it === 'object'))
        .map((it, idx) => ({
          key: typeof it.key === 'string' && it.key.trim() ? it.key : `drama-${idx}`,
          title: sanitizeTextNotice(it.title) || '未命名剧目',
          following: Boolean(it.following),
          rank: Math.max(0, Number(it.rank) || 0),
          ranked: Boolean(it.ranked),
          rank_source: sanitizeTextNotice(it.rank_source),
          episode_count: Math.max(0, Number(it.episode_count) || 0),
          sources: normalizeStringList(it.sources),
          episodes: Array.isArray(it.episodes)
            ? it.episodes
                .filter((ep): ep is ShortDramaEpisode => Boolean(ep && typeof ep === 'object'))
                .map((ep) => ({
                  id: Number(ep.id) || 0,
                  label: sanitizeTextNotice(ep.label) || '分集',
                  title: sanitizeTextNotice(ep.title),
                  sources: normalizeStringList(ep.sources),
                  kind: normalizeEpisodeKind(ep.kind),
                  size_text: sanitizeTextNotice(ep.size_text),
                  saved: Boolean(ep.saved),
                  page_url: '',
                }))
            : [],
          poster_url: normalizeLocalPosterUrl(it.poster_url),
          library: normalizeInventory(it.library) ?? undefined,
          new_numbers: normalizePositiveNumbers(it.new_numbers),
        }))
    : [];

  return {
    catalog_available: obj.catalog_available === true,
    feed_tools: obj.feed_tools === true,
    feed_preview: obj.feed_preview && /^[0-9a-f]{32}$/.test(obj.feed_preview.receipt) ? {
      id: Number(obj.feed_preview.id), receipt: obj.feed_preview.receipt,
      host: sanitizeTextNotice(obj.feed_preview.host), count: Number(obj.feed_preview.count) || 0,
      previous: Number(obj.feed_preview.previous) || 0, overlap: Number(obj.feed_preview.overlap) || 0,
      titles: normalizeStringList(obj.feed_preview.titles).slice(0, 3),
    } : undefined,
    feed_undo: obj.feed_undo && /^[0-9a-f]{32}$/.test(obj.feed_undo.receipt) ?
      { id: Number(obj.feed_undo.id), receipt: obj.feed_undo.receipt } : undefined,
    can_fetch: Boolean(obj.can_fetch),
    feeds,
    items,
    message: sanitizeTextNotice(obj.message),
  };
}

function FeedRepair({ id, current, busy, send }: {
  id: number; current: ShortDramaState; busy: boolean;
  send: (payload: Record<string, unknown>, success?: (next: ShortDramaState) => void) => void;
}) {
  const [edit, setEdit] = useState(false);
  const [address, setAddress] = useState('');
  const [proof, setProof] = useState('');
  const preview = proof && current.feed_preview?.id === id && proof === current.feed_preview.receipt
    ? current.feed_preview : undefined;
  const undo = current.feed_undo?.id === id && current.feed_undo;
  const button = 'inline-flex items-center min-h-9 px-3 rounded-full text-xs text-[var(--text-primary)] border border-[var(--stroke)] hover:bg-[var(--soft)] disabled:opacity-50';
  const close = () => { setEdit(false); setAddress(''); setProof(''); };
  return <div className="space-y-2 pt-1.5 text-xs text-[var(--text-secondary)]">
    <div className="flex flex-wrap gap-2 items-center">
      {!edit && <button type="button" disabled={busy} className={button} onClick={() => send({ action: 'retry' })}>重试此来源</button>}
      <button type="button" disabled={busy} className={button} onClick={() => edit ? close() : setEdit(true)}>
        {edit ? '取消换址' : '更换地址'}
      </button>
      {!edit && undo && <>
        <button type="button" disabled={busy} className={button} onClick={() => send({ action: 'undo', receipt: undo.receipt })}>
          撤回换址
        </button>
        <span>10 分钟内可撤回，请先不要刷新。</span>
      </>}
    </div>
    {edit && <form className="space-y-2" onSubmit={e => {
      e.preventDefault();
      if (!busy && address.trim()) send({ action: 'preview', address: address.trim() },
        next => setProof(next.feed_preview?.receipt || ''));
    }}>
      <div className="flex flex-wrap gap-2">
        <input type="url" required className="flex-1 min-h-10 min-w-0 rounded-xl border border-[var(--stroke)] bg-transparent px-3"
          spellCheck={false} maxLength={1800} value={address} aria-label="新榜单地址" placeholder="新榜单的 HTTPS 地址"
          autoComplete="off" disabled={busy} onChange={e => { setAddress(e.target.value); setProof(''); }} />
        <button type="submit" className={button} disabled={busy || !address.trim()}>试读榜单</button>
      </div>
      {preview && <div className="space-y-1.5 leading-relaxed">
        <p className="break-all">{preview.host} · 读到 {preview.count} 条。原来的 {preview.previous} 部中，有 {preview.overlap} 部同名。</p>
        <p className="break-words">{preview.titles.join('、')}</p>
        <p className={preview.overlap ? '' : 'text-[var(--gold)]'}>替换这份榜单，保留你的追更和已留存内容。请核对是否为原站。</p>
        <button type="button" className={button + ' bg-[var(--soft)]'} disabled={busy}
          onClick={() => send({ action: 'replace', receipt: preview.receipt }, close)}>确认替换</button>
      </div>}
    </form>}
  </div>;
}

function isAbortError(err: unknown): boolean {
  return Boolean(err && typeof err === 'object' && (err as { name?: unknown }).name === 'AbortError');
}

function toSafeChineseError(err: unknown, fallback: string): string {
  const status =
    err && typeof err === 'object' && typeof (err as { status?: unknown }).status === 'number'
      ? (err as { status: number }).status
      : undefined;

  if (status === 401) return '登录状态已失效，请重新登录后再试';
  if (status === 403) return '当前账号暂不支持执行该操作';
  if (status === 409 && err instanceof Error && /^[\u4e00-\u9fff][^<>\n]{1,130}$/.test(err.message)) {
    return sanitizeTextNotice(err.message) || fallback;
  }
  if (status === 404) return '热门短剧服务暂未开启，请稍后再试';
  if (status === 408 || status === 504) return '连接超时，已保留现有列表，请稍后重试';
  if (status === 413) return '粘贴内容过长，请精简后再试';
  if (status === 400 || status === 422) return '提交内容格式不正确，请检查后再试';
  if (status === 429) return '操作过于频繁，请稍等片刻再试';
  if (status !== undefined && status >= 500) return '服务暂时繁忙，请稍后重试';
  return fallback;
}

export const ShortDramaView: React.FC<ShortDramaViewProps> = (props) => {
  const { scope } = useMemoryAccess();
  return <ScopedShortDrama key={scope} {...props} />;
};

const ScopedShortDrama: React.FC<ShortDramaViewProps> = ({ isAdmin = false, browse }) => {
  const { enabled, scope } = useMemoryAccess();

  const [state, setState] = useState<ShortDramaState | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState<BusyAction>(null);
  const [errorText, setErrorText] = useState('');
  const [errorCanRetrySniff, setErrorCanRetrySniff] = useState(false);
  const [feedbackText, setFeedbackText] = useState('');

  const [searchQuery, setSearchQuery] = useState('');
  const [onlyFollowing, setOnlyFollowing] = useState(false);
  const [expandedKeys, setExpandedKeys] = useState<Record<string, boolean>>({});

  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [sourceName, setSourceName] = useState('');
  const [sourceContent, setSourceContent] = useState('');
  const [confirmRemoveId, setConfirmRemoveId] = useState<number | null>(null);

  const epochRef = useRef(0);
  const latestSeqRef = useRef(0);
  const appliedSeqRef = useRef(0);
  const activeControllersRef = useRef<Set<AbortController>>(new Set());
  const getControllerRef = useRef<AbortController | null>(null);

  const abortAllRequests = useCallback(() => {
    getControllerRef.current = null;
    for (const ctrl of activeControllersRef.current) {
      try {
        ctrl.abort();
      } catch {
        // ignore abort errors
      }
    }
    activeControllersRef.current.clear();
  }, []);

  const resetLocalState = useCallback(() => {
    setState(null);
    setLoading(false);
    setBusyAction(null);
    setErrorText('');
    setErrorCanRetrySniff(false);
    setFeedbackText('');
    setSearchQuery('');
    setOnlyFollowing(false);
    setExpandedKeys({});
    setSourcesOpen(false);
    setSourceName('');
    setSourceContent('');
    setConfirmRemoveId(null);
  }, []);

  const fetchState = useCallback(async () => {
    if (!enabled) return;

    if (getControllerRef.current) {
      try {
        getControllerRef.current.abort();
      } catch {
        // ignore
      }
      activeControllersRef.current.delete(getControllerRef.current);
    }

    const controller = new AbortController();
    getControllerRef.current = controller;
    activeControllersRef.current.add(controller);

    const epoch = epochRef.current;
    const seq = ++latestSeqRef.current;

    setLoading(true);
    setErrorText('');
    setErrorCanRetrySniff(false);

    try {
      const raw = await transport.request<ShortDramaState>('/api/v1/short-dramas', {
        method: 'GET',
        signal: controller.signal,
      });

      if (epoch !== epochRef.current || seq !== latestSeqRef.current) {
        return;
      }

      appliedSeqRef.current = seq;
      const next = normalizeState(raw);
      setState(next);
      setFeedbackText(next.message);
      setErrorText('');
    } catch (err) {
      if (isAbortError(err) || epoch !== epochRef.current || seq !== latestSeqRef.current) {
        return;
      }
      setErrorText(toSafeChineseError(err, '加载热门短剧失败，请稍后重试'));
    } finally {
      activeControllersRef.current.delete(controller);
      if (getControllerRef.current === controller) {
        getControllerRef.current = null;
      }
      if (epoch === epochRef.current && seq === latestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [enabled]);

  useEffect(() => {
    epochRef.current += 1;
    latestSeqRef.current = 0;
    appliedSeqRef.current = 0;
    abortAllRequests();
    resetLocalState();

    if (enabled) {
      void fetchState();
    }

    return () => {
      epochRef.current += 1;
      abortAllRequests();
    };
  }, [enabled, scope, abortAllRequests, resetLocalState, fetchState]);

  const runPost = useCallback(
    async (
      path: string,
      payload: Record<string, unknown>,
      action: Exclude<BusyAction, null>,
      fallbackError: string,
      onSuccess?: (next: ShortDramaState) => void,
    ) => {
      if (!enabled) return;

      if (getControllerRef.current) {
        try {
          getControllerRef.current.abort();
        } catch {
          // ignore
        }
        activeControllersRef.current.delete(getControllerRef.current);
        getControllerRef.current = null;
        setLoading(false);
      }

      const controller = new AbortController();
      activeControllersRef.current.add(controller);

      const epoch = epochRef.current;
      const seq = ++latestSeqRef.current;

      setBusyAction(action);
      setErrorText('');
      setErrorCanRetrySniff(false);

      try {
        const raw = await transport.request<ShortDramaState>(path, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
          signal: controller.signal,
        });

        if (epoch !== epochRef.current || seq < appliedSeqRef.current) {
          return;
        }

        appliedSeqRef.current = seq;
        const next = normalizeState(raw);
        setState(next);
        setFeedbackText(next.message);
        setErrorText('');
        setErrorCanRetrySniff(false);
        onSuccess?.(next);
      } catch (err) {
        if (isAbortError(err) || epoch !== epochRef.current || seq < appliedSeqRef.current) {
          return;
        }
        setErrorText(toSafeChineseError(err, fallbackError));
        setErrorCanRetrySniff(action.type === 'sniff');
      } finally {
        activeControllersRef.current.delete(controller);
        if (epoch === epochRef.current && seq === latestSeqRef.current) {
          setBusyAction(null);
        }
      }
    },
    [enabled],
  );

  const handleSniff = () => {
    if (!state?.can_fetch || busyAction !== null) return;
    void runPost(
      '/api/v1/short-dramas/sniff',
      {},
      { type: 'sniff' },
      '嗅探更新失败，已保留现有结果，请稍后重试',
    );
  };

  const handleImport = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedContent = sourceContent.trim();
    if (!trimmedContent || busyAction !== null) return;
    const trimmedName = sourceName.trim();

    void runPost(
      '/api/v1/short-dramas/import',
      { name: trimmedName, content: trimmedContent },
      { type: 'import' },
      '添加来源失败，请检查内容后重试',
      (next) => {
        setSourceName('');
        setSourceContent('');
        setConfirmRemoveId(null);
        if (next.items.length > 0) {
          setSourcesOpen(false);
        }
      },
    );
  };

  const handleToggleFollow = (item: ShortDramaItem) => {
    if (busyAction !== null) return;
    void runPost(
      '/api/v1/short-dramas/follow',
      { key: item.key, enabled: !item.following },
      { type: 'follow', key: item.key },
      '更新关注状态失败，请稍后重试',
    );
  };

  const handleKeepEpisode = (ep: ShortDramaEpisode) => {
    if (ep.kind === 'page' || ep.saved || busyAction !== null) return;
    void runPost(
      '/api/v1/short-dramas/keep',
      { id: ep.id },
      { type: 'keep', id: ep.id },
      '留存到订阅池失败，请稍后重试',
    );
  };

  const handleRemoveFeed = (feedId: number) => {
    if (busyAction !== null) return;
    void runPost(
      '/api/v1/short-dramas/remove',
      { id: feedId },
      { type: 'remove', id: feedId },
      '移除来源失败，请稍后重试',
      () => {
        setConfirmRemoveId(null);
      },
    );
  };

  const toggleExpand = (key: string) => {
    setExpandedKeys((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const feeds = state?.feeds ?? [];
  const items = state?.items ?? [];
  const canFetch = Boolean(state?.can_fetch);
  const hasItems = items.length > 0;
  const hasFeeds = feeds.length > 0;

  const warningFeeds = useMemo(() => feeds.filter((f) => Boolean(f.warning)), [feeds]);
  const followingCount = useMemo(() => items.filter((it) => it.following).length, [items]);

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return items.filter((item) => {
      if (onlyFollowing && !item.following) return false;
      if (!q) return true;
      if (item.title.toLowerCase().includes(q)) return true;
      if (item.sources.some((s) => s.toLowerCase().includes(q))) return true;
      if (item.library?.summary.toLowerCase().includes(q)) return true;
      if (item.library?.missing.toLowerCase().includes(q)) return true;
      if (item.library?.episodes.some((ep) => ep.label.toLowerCase().includes(q))) return true;
      return item.episodes.some(
        (ep) =>
          ep.label.toLowerCase().includes(q) ||
          ep.title.toLowerCase().includes(q) ||
          ep.sources.some((s) => s.toLowerCase().includes(q)),
      );
    });
  }, [items, onlyFollowing, searchQuery]);

  if (!enabled) {
    return (
      <section
        data-testid="short-drama-locked"
        className="rounded-3xl glass-card edge-light p-6 sm:p-8 text-center space-y-2.5"
      >
        <div className="w-11 h-11 mx-auto rounded-2xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)]">
          <Lock className="w-5 h-5" />
        </div>
        <h2 className="text-base font-bold text-white">热门短剧专区已暂停显示</h2>
        <p className="text-xs text-[var(--text-dim)] max-w-md mx-auto leading-relaxed">
          当前处于锁屏或未登录状态，所有旧请求与本地浏览状态已清除。解锁或登录后将重新加载。
        </p>
      </section>
    );
  }

  const isSniffing = busyAction?.type === 'sniff';
  const isImporting = busyAction?.type === 'import';
  const showSourcePanelDirectly = Boolean(state && !hasFeeds && !hasItems);
  const showSourcePanel = showSourcePanelDirectly || sourcesOpen;

  const renderSourceManager = (standaloneEmpty: boolean) => (
    <section
      data-testid="short-drama-source-panel"
      className="rounded-3xl glass-card edge-light p-4 sm:p-5 space-y-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="w-7 h-7 rounded-xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)] shrink-0">
              <Rss className="w-3.5 h-3.5" />
            </span>
            <h2 className="text-sm sm:text-base font-bold text-white">
              {standaloneEmpty
                ? '添加来源，开始发现热门短剧'
                : isAdmin
                  ? '来源管理与公开源导入'
                  : '来源管理与列表粘贴'}
            </h2>
          </div>
          <p className="text-xs text-[var(--text-dim)] leading-relaxed">
            {isAdmin
              ? '公开榜单地址每行一个，或直接粘贴剧名和链接。请勿填写登录信息。'
              : '每行粘贴一组剧名和链接，也可粘贴 RSS 或 JSON 内容。'}
          </p>
        </div>

        {!standaloneEmpty ? (
          <button
            type="button"
            onClick={() => setSourcesOpen(false)}
            aria-label="收起来源管理"
            className="p-1.5 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-[var(--stroke)] text-[var(--text-dim)] hover:text-white cursor-pointer transition-colors shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        ) : null}
      </div>

      <form onSubmit={handleImport} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5">
          <div className="sm:col-span-4 space-y-1">
            <label htmlFor="short-drama-source-name" className="block text-[11px] text-[var(--text-dim)]">
              来源名称（可选）
            </label>
            <input
              id="short-drama-source-name"
              type="text"
              value={sourceName}
              onChange={(e) => setSourceName(e.target.value)}
              autoComplete="off"
              spellCheck={false}
              placeholder="如：周末追更单"
              disabled={isImporting}
              className="w-full h-9 px-3 rounded-xl bg-white/[0.05] border border-[var(--stroke)] focus:border-[var(--stroke-hi)] focus:outline-none text-xs text-white placeholder:text-[var(--text-faint)] disabled:opacity-50"
            />
          </div>
          <div className="sm:col-span-8 flex items-end justify-end">
            <span className="text-[11px] text-[var(--text-faint)]">
              提交成功后会自动清空输入框，已添加来源仅展示名称
            </span>
          </div>
        </div>

        <div className="space-y-1">
          <label htmlFor="short-drama-source-content" className="block text-[11px] text-[var(--text-dim)]">
            {isAdmin ? '公开源地址或剧目列表内容' : '剧目列表文本或 RSS / JSON 内容'}
          </label>
          <textarea
            id="short-drama-source-content"
            rows={4}
            value={sourceContent}
            onChange={(e) => setSourceContent(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            disabled={isImporting}
            placeholder={
              isAdmin
                ? '每行粘贴一个公开 RSS / JSON 地址，或直接粘贴剧名 + 链接、RSS / JSON 文本…'
                : '粘贴剧目列表文本（如：剧名 + 链接），或公开 RSS / JSON 文本…'
            }
            className="w-full px-3 py-2.5 rounded-xl bg-white/[0.05] border border-[var(--stroke)] focus:border-[var(--stroke-hi)] focus:outline-none text-xs text-white placeholder:text-[var(--text-faint)] leading-relaxed resize-y disabled:opacity-50"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
          <span className="text-[11px] text-[var(--text-dim)]">
            {isAdmin ? '最多 6 份来源。同名摘录会替换原列表。' : '移除来源不会影响已留在订阅池中的分集'}
          </span>
          <button
            type="submit"
            disabled={busyAction !== null || !sourceContent.trim()}
            className="h-9 px-4 rounded-full cta-gem text-xs font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed transition-opacity"
          >
            {isImporting ? (
              <RefreshCw className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Plus className="w-3.5 h-3.5" />
            )}
            {isImporting ? '正在添加…' : '添加来源'}
          </button>
        </div>
      </form>

      {hasFeeds ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold text-white">已添加来源（{feeds.length}）</div>
            <div className="text-[11px] text-[var(--text-faint)]">移除来源不影响已留存订阅</div>
          </div>

          <div className="space-y-2">
            {feeds.map((feed) => {
              const isConfirming = confirmRemoveId === feed.id;
              const isRemoving = busyAction?.type === 'remove' && busyAction.id === feed.id;
              const updatedText = formatUpdatedAt(feed.updated_at);

              return (
                <div
                  key={feed.id}
                  className="rounded-2xl bg-white/[0.03] border border-[var(--stroke)] px-3 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
                >
                  <div className="flex-1 min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs font-semibold text-white truncate max-w-full">
                        {feed.name}
                      </span>
                      <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] font-medium shrink-0">
                        {MODE_LABELS[feed.mode]}
                      </span>
                      <span className="text-[11px] text-[var(--text-dim)] tabular-nums shrink-0">
                        {feed.count} 条
                      </span>
                      {updatedText ? (
                        <span className="text-[11px] text-[var(--text-faint)] tabular-nums shrink-0">
                          更新 {updatedText}
                        </span>
                      ) : null}
                    </div>
                    {feed.warning ? (
                      <p className="text-[11px] text-[var(--gold)] flex items-start gap-1 leading-snug">
                        <AlertTriangle className="w-3 h-3 shrink-0 mt-0.5" />
                        <span className="break-words">{feed.warning}</span>
                      </p>
                    ) : null}
                    {canFetch && state?.feed_tools && feed.mode === 'feed' && !isConfirming &&
                      <FeedRepair id={feed.id} current={state} busy={busyAction !== null || loading}
                        send={(payload, success) => void runPost('/api/v1/short-dramas/feed', { id: feed.id, ...payload },
                          { type: 'feed', id: feed.id }, '未收到确认，请刷新后核对这份来源。', success)} />}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {isConfirming ? (
                      <>
                        <span className="text-[11px] text-[var(--text-dim)] mr-1">
                          确认移除？不影响已留存订阅
                        </span>
                        <button
                          type="button"
                          disabled={busyAction !== null}
                          onClick={() => handleRemoveFeed(feed.id)}
                          className="h-7 px-2.5 rounded-full text-[11px] font-semibold text-white cursor-pointer disabled:opacity-50 inline-flex items-center gap-1"
                          style={{
                            backgroundColor: 'color-mix(in srgb, var(--danger) 28%, transparent)',
                            border: '1px solid color-mix(in srgb, var(--danger) 55%, transparent)',
                          }}
                        >
                          {isRemoving ? <RefreshCw className="w-3 h-3 animate-spin" /> : null}
                          确认移除
                        </button>
                        <button
                          type="button"
                          disabled={busyAction !== null}
                          onClick={() => setConfirmRemoveId(null)}
                          className="h-7 px-2.5 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-[var(--stroke)] text-[11px] text-white/85 cursor-pointer"
                        >
                          取消
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => setConfirmRemoveId(feed.id)}
                        className="h-7 px-2.5 rounded-full bg-white/[0.05] hover:bg-white/[0.10] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)] hover:text-[var(--danger)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-45 transition-colors"
                      >
                        <Trash2 className="w-3 h-3" /> 移除
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}
    </section>
  );

  if (!state && !errorText) return <p role="status" className="text-sm text-[var(--text-dim)]">正在读取短剧…</p>;
  const library = (
    <div className="space-y-4" data-testid="short-drama-view">
      {/* 顶部轻控制台：概览 + 嗅探更新 + 折叠式来源管理 */}
      <section className="rounded-3xl glass-card edge-light p-4 sm:p-5 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] font-semibold inline-flex items-center gap-1">
                <Clapperboard className="w-3 h-3" /> 多源短剧嗅探
              </span>
              {state ? (
                <span className="text-xs text-[var(--text-dim)] tabular-nums">
                  {hasFeeds ? `${feeds.length} 个来源` : '未配置来源'}
                  {hasItems ? ` · ${items.length} 部剧目` : ''}
                  {followingCount > 0 ? ` · ${followingCount} 部关注` : ''}
                </span>
              ) : loading ? (
                <span className="text-xs text-[var(--text-dim)]">正在读取短剧列表…</span>
              ) : null}
            </div>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              展开查看本地分集。关注后优先显示，选中的线索才会留进订阅池。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              data-testid="short-drama-sniff-btn"
              disabled={!canFetch || busyAction !== null || loading}
              onClick={handleSniff}
              title={canFetch ? '同时拉取已配置的公开来源' : '拉取公开榜单需要管理员权限'}
              className="min-h-9 px-4 py-1.5 rounded-full cta-gem text-xs font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed transition-opacity"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isSniffing ? 'animate-spin' : ''}`} />
              {isSniffing ? '嗅探更新中…' : '嗅探更新'}
            </button>

            {!showSourcePanelDirectly ? (
              <button
                type="button"
                data-testid="short-drama-sources-toggle"
                aria-expanded={sourcesOpen}
                onClick={() => setSourcesOpen((open) => !open)}
                className="min-h-9 px-3.5 py-1.5 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-[var(--stroke)] text-xs text-white/90 inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors"
              >
                <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink)]" />
                <span>来源管理</span>
                {hasFeeds ? (
                  <span className="px-1.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] tabular-nums">
                    {feeds.length}
                  </span>
                ) : null}
                {sourcesOpen ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
              </button>
            ) : null}
          </div>
        </div>

        {state && !canFetch && hasFeeds ? (
          <div className="text-[11px] text-[var(--text-faint)]">
            你可以粘贴剧目列表。直接拉取站外榜单需要管理员权限。
          </div>
        ) : null}
      </section>

      {/* 操作反馈消息 */}
      {feedbackText ? (
        <div
          role="status"
          className="rounded-2xl px-3.5 py-2.5 border border-[var(--stroke-hi)] bg-[var(--soft)] flex items-start justify-between gap-2.5 text-xs text-white"
        >
          <div className="flex items-start gap-2 min-w-0">
            <CheckCircle2 className="w-4 h-4 text-[var(--ink)] shrink-0 mt-0.5" />
            <span className="leading-relaxed break-words">{feedbackText}</span>
          </div>
          <button
            type="button"
            onClick={() => setFeedbackText('')}
            aria-label="关闭提示"
            className="p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      ) : null}

      {/* 部分源异常提示（保留旧结果） */}
      {warningFeeds.length > 0 ? (
        <div
          role="alert"
          className="rounded-2xl px-3.5 py-2.5 flex items-start justify-between gap-3 text-xs"
          style={{
            backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
            border: '1px solid color-mix(in srgb, var(--gold) 34%, transparent)',
          }}
        >
          <div className="flex items-start gap-2 min-w-0 text-[var(--gold)]">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            <div className="space-y-0.5 min-w-0">
              <div className="font-semibold">
                部分来源更新异常，已保留现有列表与本地剧集（{warningFeeds.length} 个来源）
              </div>
              <div className="text-[11px] text-white/80 space-y-0.5">
                {warningFeeds.slice(0, 3).map((wf) => (
                  <div key={wf.id} className="break-words">
                    {wf.name}：{wf.warning}
                  </div>
                ))}
                {warningFeeds.length > 3 ? (
                  <div>另有 {warningFeeds.length - 3} 个来源异常，可在来源管理中查看。</div>
                ) : null}
              </div>
            </div>
          </div>
          {canFetch ? (
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={handleSniff}
              className="h-7 px-3 rounded-full bg-white/[0.08] hover:bg-white/[0.15] border border-[var(--stroke)] text-[11px] text-white shrink-0 cursor-pointer disabled:opacity-45"
            >
              重试嗅探
            </button>
          ) : null}
        </div>
      ) : null}

      {/* 请求错误条（保留旧结果并支持重试） */}
      {errorText && state ? (
        <div
          role="alert"
          className="rounded-2xl px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 text-xs"
          style={{
            backgroundColor: 'color-mix(in srgb, var(--danger) 14%, transparent)',
            border: '1px solid color-mix(in srgb, var(--danger) 38%, transparent)',
          }}
        >
          <div className="flex items-center gap-2 text-white min-w-0">
            <AlertTriangle className="w-4 h-4 text-[var(--danger)] shrink-0" />
            <span className="break-words">{errorText}</span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => {
                if (errorCanRetrySniff && canFetch) {
                  handleSniff();
                } else {
                  void fetchState();
                }
              }}
              className="h-7 px-3 rounded-full bg-white/[0.08] hover:bg-white/[0.16] border border-[var(--stroke)] text-[11px] text-white cursor-pointer disabled:opacity-45"
            >
              {errorCanRetrySniff && canFetch ? '重试嗅探' : '重新加载'}
            </button>
            <button
              type="button"
              onClick={() => {
                setErrorText('');
                setErrorCanRetrySniff(false);
              }}
              aria-label="关闭错误提示"
              className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      ) : null}

      {/* 来源管理面板：空时直接引导，有内容时按需展开 */}
      {showSourcePanel ? renderSourceManager(showSourcePanelDirectly) : null}

      {/* 首次加载中 */}
      {loading && !state ? (
        <section role="status" className="rounded-3xl glass-card edge-light p-8 text-center space-y-2.5">
          <RefreshCw className="w-5 h-5 mx-auto text-[var(--ink)] animate-spin" />
          <div className="text-sm font-semibold text-white">正在加载热门短剧…</div>
          <div className="text-xs text-[var(--text-dim)]">不会自动联网嗅探，只读取已保存的短剧列表</div>
        </section>
      ) : null}

      {/* 首次加载失败（无旧结果） */}
      {!loading && !state && errorText ? (
        <section role="alert" className="rounded-3xl glass-card edge-light p-8 text-center space-y-3">
          <div className="w-11 h-11 mx-auto rounded-2xl bg-white/[0.06] border border-[var(--stroke)] flex items-center justify-center text-[var(--danger)]">
            <AlertTriangle className="w-5 h-5" />
          </div>
          <div className="space-y-1">
            <h2 className="text-sm sm:text-base font-bold text-white">暂时没能打开热门短剧</h2>
            <p className="text-xs text-[var(--text-dim)] max-w-md mx-auto">{errorText}</p>
          </div>
          <button
            type="button"
            onClick={() => void fetchState()}
            className="h-9 px-4 rounded-full cta-gem text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5" /> 重新加载
          </button>
        </section>
      ) : null}

      {/* 已配置来源但暂无剧目 */}
      {state && hasFeeds && !hasItems ? (
        <section className="rounded-3xl glass-card edge-light p-7 sm:p-8 text-center space-y-3">
          <div className="w-11 h-11 mx-auto rounded-2xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)]">
            <Clapperboard className="w-5 h-5" />
          </div>
          <div className="space-y-1">
            <h2 className="text-sm sm:text-base font-bold text-white">还没有拿到剧目内容</h2>
            <p className="text-xs text-[var(--text-dim)] max-w-md mx-auto leading-relaxed">
              {canFetch
                ? '来源已经就绪，点击「嗅探更新」即可同时拉取最新短剧列表，或继续添加更多来源。'
                : '当前来源里还没有解析出剧目，可以打开来源管理粘贴新的剧目列表。'}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
            {canFetch ? (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleSniff}
                className="h-9 px-4 rounded-full cta-gem text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isSniffing ? 'animate-spin' : ''}`} />
                {isSniffing ? '嗅探更新中…' : '立即嗅探更新'}
              </button>
            ) : null}
            <button
              type="button"
              onClick={() => setSourcesOpen(true)}
              className="h-9 px-4 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-[var(--stroke)] text-xs text-white/90 inline-flex items-center gap-1.5 cursor-pointer"
            >
              <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink)]" /> 管理或补充来源
            </button>
          </div>
        </section>
      ) : null}

      {/* 有剧目内容：轻搜索 + 只看关注 + 剧目分组卡片 */}
      {hasItems ? (
        <div className="space-y-3.5">
          {/* 轻搜索与关注筛选条 */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
            <div className="relative flex-1 min-w-0">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="search"
                aria-label="搜索短剧、分集或来源"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                autoComplete="off"
                spellCheck={false}
                placeholder="搜剧名、分集或来源…"
                className="w-full min-h-9 py-1.5 pl-8 pr-8 rounded-full bg-white/[0.05] border border-[var(--stroke)] focus:border-[var(--stroke-hi)] focus:outline-none text-xs text-white placeholder:text-[var(--text-faint)]"
              />
              {searchQuery ? (
                <button
                  type="button"
                  onClick={() => setSearchQuery('')}
                  aria-label="清空搜索"
                  className="p-1 text-[var(--text-dim)] hover:text-white absolute right-2 top-1/2 -translate-y-1/2 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center justify-between sm:justify-end gap-2 shrink-0">
              <button
                type="button"
                aria-pressed={onlyFollowing}
                onClick={() => setOnlyFollowing((v) => !v)}
                className={`min-h-9 px-3.5 py-1.5 rounded-full border text-xs inline-flex items-center gap-1.5 cursor-pointer transition-colors ${
                  onlyFollowing
                    ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold'
                    : 'bg-white/[0.05] hover:bg-white/[0.10] border-[var(--stroke)] text-white/85'
                }`}
              >
                <Bookmark className={`w-3.5 h-3.5 ${onlyFollowing ? 'fill-current' : ''}`} />
                <span>只看关注</span>
                <span className="text-[11px] opacity-80 tabular-nums">{followingCount}</span>
              </button>

              <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
                {filteredItems.length} / {items.length} 部
              </span>
            </div>
          </div>

          {filteredItems.length === 0 ? (
            <section className="rounded-3xl glass-card border border-[var(--stroke)] p-6 text-center space-y-2.5">
              <div className="text-sm font-semibold text-white">
                {onlyFollowing && followingCount === 0
                  ? '还没有关注的短剧'
                  : '没有找到符合条件的短剧'}
              </div>
              <p className="text-xs text-[var(--text-dim)]">
                {onlyFollowing && followingCount === 0
                  ? '在剧目卡片右上角点击「关注」，下次嗅探会优先展示你追的剧。'
                  : '试试换个关键词，或关闭「只看关注」查看全部剧目。'}
              </p>
              <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
                {searchQuery ? (
                  <button
                    type="button"
                    onClick={() => setSearchQuery('')}
                    className="min-h-8 px-3.5 py-1 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-[var(--stroke)] text-xs text-white cursor-pointer"
                  >
                    清空搜索
                  </button>
                ) : null}
                {onlyFollowing ? (
                  <button
                    type="button"
                    onClick={() => setOnlyFollowing(false)}
                    className="min-h-8 px-3.5 py-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-xs text-[var(--ink)] font-semibold cursor-pointer"
                  >
                    查看全部剧目
                  </button>
                ) : null}
              </div>
            </section>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3.5 items-start">
              {filteredItems.map((item, idx) => {
                const isExpanded = Boolean(expandedKeys[item.key]);
                const isFollowingBusy = busyAction?.type === 'follow' && busyAction.key === item.key;
                const nonPageEpisodes = item.episodes.filter((ep) => ep.kind !== 'page');
                const savedCount = nonPageEpisodes.filter((ep) => ep.saved).length;
                const hasNonPageEpisodes = nonPageEpisodes.length > 0;
                const inv = item.library;
                const isLibraryReady = inv?.state === 'ready';
                const localEpisodeCount = inv
                  ? inv.episodes.filter((ep) => ep.versions.length > 0).length
                  : 0;
                const librarySummary = inv
                  ? inv.summary ||
                    (inv.state === 'ready'
                      ? localEpisodeCount > 0
                        ? `本地 ${localEpisodeCount} 集`
                        : '本地暂未收录'
                      : inv.state === 'unconfigured'
                        ? '尚未添加短剧目录'
                        : inv.state === 'ambiguous'
                          ? '同名待确认'
                          : '本地核对中')
                  : '';
                const libraryMissing = isLibraryReady ? inv.missing : '';
                const newNoticeCount = item.new_numbers?.length ?? 0;
                const libraryHasEpisodes = Boolean(inv && inv.episodes.length > 0);
                const visibleSourceEpisodes = libraryHasEpisodes ? nonPageEpisodes : item.episodes;
                const sourceProgressText =
                  item.episode_count > 0
                    ? hasNonPageEpisodes
                      ? `更新至 ${item.episode_count} 集 · ${nonPageEpisodes.length} 条线索`
                      : `更新至 ${item.episode_count} 集`
                    : item.episodes.length > 0
                      ? `${item.episodes.length} 条线索`
                      : '';
                const hasPersonalStrip = Boolean(librarySummary || libraryMissing || newNoticeCount > 0 || savedCount > 0);
                const panelId = `short-drama-panel-${idx}`;

                return (
                  <article
                    key={item.key}
                    data-testid="short-drama-card"
                    className={`rounded-3xl glass-card overflow-hidden transition-colors ${
                      isExpanded ? 'border-[var(--stroke-hi)]' : 'border-[var(--stroke)]'
                    }`}
                  >
                    {/* 剧目摘要区：封面 + 剧名与关注 + 独立的来源状态/本地个人状态 */}
                    <div className="p-3.5 sm:p-4 space-y-3">
                      <div className="flex items-start gap-3 sm:gap-3.5">
                        <div
                          onClick={() => toggleExpand(item.key)}
                          className="shrink-0 cursor-pointer"
                        >
                          <DramaPoster
                            url={item.poster_url}
                            title={item.title}
                            className="w-16 sm:w-20 aspect-[2/3] rounded-2xl shrink-0"
                          />
                        </div>

                        <div className="flex-1 min-w-0 space-y-2">
                          {/* 剧名 + 个人关注操作 */}
                          <div className="flex items-start justify-between gap-2">
                            <h3 className="min-w-0 flex-1 text-[15px] sm:text-base font-bold text-white leading-snug break-words">
                              <button
                                type="button"
                                aria-expanded={isExpanded}
                                aria-controls={panelId}
                                onClick={() => toggleExpand(item.key)}
                                className="text-left hover:text-[var(--ink)] transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)] rounded-md"
                              >
                                {item.title}
                              </button>
                            </h3>

                            <button
                              type="button"
                              disabled={busyAction !== null}
                              aria-pressed={item.following}
                              title="关注后下次嗅探优先看"
                              onClick={() => handleToggleFollow(item)}
                              className={`min-h-8 px-2.5 py-1 rounded-full border text-[11px] inline-flex items-center gap-1 shrink-0 cursor-pointer disabled:opacity-50 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)] ${
                                item.following
                                  ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold'
                                  : 'bg-white/[0.05] hover:bg-white/[0.12] border-[var(--stroke)] text-white/80'
                              }`}
                            >
                              {isFollowingBusy ? (
                                <RefreshCw className="w-3 h-3 animate-spin" />
                              ) : (
                                <Bookmark className={`w-3 h-3 ${item.following ? 'fill-current' : ''}`} />
                              )}
                              {item.following ? '已关注' : '关注'}
                            </button>
                          </div>

                          {/* 来源状态组：榜位、更新集数 */}
                          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                            {item.ranked && item.rank > 0 ? (
                              <span
                                className="px-2 py-0.5 rounded-full text-[11px] font-semibold tabular-nums inline-flex items-center gap-1 border"
                                style={
                                  item.rank <= 3
                                    ? {
                                        backgroundColor: 'color-mix(in srgb, var(--gold) 16%, transparent)',
                                        borderColor: 'color-mix(in srgb, var(--gold) 38%, transparent)',
                                        color: 'var(--gold)',
                                      }
                                    : {
                                        backgroundColor: 'var(--soft)',
                                        borderColor: 'var(--stroke)',
                                        color: 'var(--ink)',
                                      }
                                }
                              >
                                <Flame className="w-3 h-3 shrink-0" />
                                <span className="max-w-[7.5rem] truncate">{item.rank_source || '来源榜'}</span> #{item.rank}
                              </span>
                            ) : (
                              <span className="px-2 py-0.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)] tabular-nums inline-flex items-center gap-1">
                                <Layers className="w-3 h-3 text-[var(--ink)] shrink-0" />
                                {item.sources.length > 1
                                  ? `${item.sources.length} 个来源汇总`
                                  : '当前列表'}
                              </span>
                            )}

                            {item.ranked && item.sources.length > 1 ? (
                              <span className="px-2 py-0.5 rounded-full bg-white/[0.05] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)] tabular-nums">
                                {item.sources.length} 个来源
                              </span>
                            ) : null}

                            {sourceProgressText ? (
                              <span className="px-2 py-0.5 rounded-full bg-white/[0.05] border border-[var(--stroke)] text-[11px] text-white/90 tabular-nums">
                                {sourceProgressText}
                              </span>
                            ) : null}
                          </div>

                          {/* 本地与个人状态组（与来源状态视觉独立） */}
                          {hasPersonalStrip ? (
                            <div className="rounded-2xl bg-white/[0.03] border border-[var(--stroke)] px-2.5 py-2 flex flex-wrap items-center gap-1.5">
                              {librarySummary ? (
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[11px] font-medium border ${
                                    isLibraryReady
                                      ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)]'
                                      : inv?.state === 'ambiguous'
                                        ? ''
                                        : 'bg-white/[0.05] border-[var(--stroke)] text-[var(--text-dim)]'
                                  }`}
                                  style={
                                    inv?.state === 'ambiguous'
                                      ? {
                                          backgroundColor: 'color-mix(in srgb, var(--gold) 14%, transparent)',
                                          borderColor: 'color-mix(in srgb, var(--gold) 36%, transparent)',
                                          color: 'var(--gold)',
                                        }
                                      : undefined
                                  }
                                >
                                  {librarySummary}
                                </span>
                              ) : null}

                              {libraryMissing ? (
                                <span
                                  className="px-2 py-0.5 rounded-full text-[11px] font-medium border break-words"
                                  style={{
                                    backgroundColor: 'color-mix(in srgb, var(--gold) 14%, transparent)',
                                    borderColor: 'color-mix(in srgb, var(--gold) 36%, transparent)',
                                    color: 'var(--gold)',
                                  }}
                                >
                                  {libraryMissing}
                                </span>
                              ) : null}

                              {newNoticeCount > 0 ? (
                                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] text-[11px] font-semibold tabular-nums">
                                  新集提醒 · {newNoticeCount} 集
                                </span>
                              ) : null}

                              {savedCount > 0 ? (
                                <span className="px-2 py-0.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-white/85 text-[11px] font-medium tabular-nums">
                                  {savedCount} 条已留订阅池
                                </span>
                              ) : null}
                            </div>
                          ) : null}
                        </div>
                      </div>

                      {/* 来源标签 + 展开分集入口 */}
                      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--stroke)]">
                        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                          {item.sources.slice(0, 3).map((src) => (
                            <span
                              key={src}
                              className="px-2 py-0.5 rounded-full bg-white/[0.04] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)] max-w-[140px] truncate"
                            >
                              {src}
                            </span>
                          ))}
                          {item.sources.length > 3 ? (
                            <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
                              +{item.sources.length - 3}
                            </span>
                          ) : null}
                        </div>

                        <button
                          type="button"
                          aria-expanded={isExpanded}
                          aria-controls={panelId}
                          onClick={() => toggleExpand(item.key)}
                          className="min-h-8 px-2.5 py-1 rounded-full bg-white/[0.04] hover:bg-white/[0.10] border border-[var(--stroke)] text-[11px] font-medium text-[var(--ink)] inline-flex items-center gap-1 shrink-0 cursor-pointer transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
                        >
                          {isExpanded ? '收起分集' : inv ? '查看分集与本地' : '查看分集'}
                          {isExpanded ? (
                            <ChevronUp className="w-3.5 h-3.5" />
                          ) : (
                            <ChevronDown className="w-3.5 h-3.5" />
                          )}
                        </button>
                      </div>
                    </div>

                    {/* 展开的分集与本地状态（不重复渲染两份分集，无外站跳转） */}
                    {isExpanded ? (
                      <div
                        id={panelId}
                        className="border-t border-[var(--stroke)] bg-black/25 px-3.5 py-3 space-y-3"
                      >
                        {inv ? (
                          <LocalEpisodes library={inv} newNumbers={item.new_numbers} />
                        ) : null}

                        {visibleSourceEpisodes.length > 0 ? (
                          <div className={inv ? 'border-t border-[var(--stroke)] pt-2.5 space-y-2' : 'space-y-2'}>
                            {inv ? (
                              <div className="text-[11px] font-semibold text-[var(--text-dim)]">
                                {libraryHasEpisodes
                                  ? `可留存线索（${visibleSourceEpisodes.length}）`
                                  : `来源条目（${visibleSourceEpisodes.length}）`}
                              </div>
                            ) : null}

                            <div className="space-y-2">
                              {visibleSourceEpisodes.map((ep, epIdx) => {
                                const isKeeping = busyAction?.type === 'keep' && busyAction.id === ep.id;
                                const showEpTitle = Boolean(ep.title && ep.title !== ep.label);

                                return (
                                  <div
                                    key={`${ep.id}-${epIdx}`}
                                    className="rounded-2xl bg-white/[0.03] border border-[var(--stroke)] p-2.5 sm:p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
                                  >
                                    <div className="min-w-0 space-y-1">
                                      <div className="flex flex-wrap items-center gap-1.5">
                                        <span className="px-2 py-0.5 rounded-lg bg-[var(--soft)] text-[var(--ink)] text-[11px] font-mono font-semibold shrink-0">
                                          {ep.label}
                                        </span>
                                        {ep.kind !== 'page' ? (
                                          <span className="px-1.5 py-0.5 rounded bg-white/[0.06] text-[10px] text-[var(--text-dim)] shrink-0">
                                            {KIND_LABELS[ep.kind]}
                                          </span>
                                        ) : null}
                                        {ep.size_text ? (
                                          <span className="text-[11px] text-[var(--text-faint)] tabular-nums shrink-0">
                                            {ep.size_text}
                                          </span>
                                        ) : null}
                                      </div>

                                      {showEpTitle ? (
                                        <div className="text-xs text-white/90 leading-snug break-words">
                                          {ep.title}
                                        </div>
                                      ) : null}

                                      {ep.sources.length > 0 ? (
                                        <div className="flex flex-wrap items-center gap-1 text-[11px] text-[var(--text-faint)]">
                                          <span>来源：</span>
                                          <span>{ep.sources.join(' · ')}</span>
                                        </div>
                                      ) : null}
                                    </div>

                                    {ep.kind !== 'page' ? (
                                      <div className="flex items-center justify-end shrink-0">
                                        {ep.saved ? (
                                          <span className="min-h-8 px-3 py-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[11px] font-semibold text-[var(--ink)] inline-flex items-center gap-1">
                                            <Check className="w-3.5 h-3.5" /> 已在订阅池
                                          </span>
                                        ) : (
                                          <button
                                            type="button"
                                            disabled={busyAction !== null}
                                            onClick={() => handleKeepEpisode(ep)}
                                            className="min-h-8 px-3 py-1 rounded-full cta-gem text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer disabled:opacity-45 transition-opacity"
                                          >
                                            {isKeeping ? (
                                              <RefreshCw className="w-3 h-3 animate-spin" />
                                            ) : (
                                              <Plus className="w-3.5 h-3.5" />
                                            )}
                                            {isKeeping ? '留存中…' : '留在订阅池'}
                                          </button>
                                        )}
                                      </div>
                                    ) : null}
                                  </div>
                                );
                              })}
                            </div>

                            {hasNonPageEpisodes ? (
                              <p className="text-[11px] text-[var(--text-faint)] pt-0.5">
                                仅点选「留在订阅池」的分集才会保留在订阅池里，不会自动下载。
                              </p>
                            ) : null}
                          </div>
                        ) : !inv ? (
                          <div className="py-3 text-center text-xs text-[var(--text-dim)]">
                            当前来源暂未列出具体分集
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </article>
                );
              })}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
  return state?.catalog_available ? (
    <DramaCatalog scope={scope} browse={Boolean(browse)} admin={canFetch} own={state.feeds.length}>
      {library}
    </DramaCatalog>
  ) : library;
};
