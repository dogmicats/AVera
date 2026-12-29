import { useChapterJump } from '@/components/PersonalMemory';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  ChevronLeft,
  ChevronRight,
  Layers as TonightIcon,
  Film,
  Heart,
  Image as ImageIcon,
  Keyboard,
  Play,
  Plus,
  QrCode,
  RefreshCw,
  Search,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Star,
  Trash2,
  Users,
  WandSparkles,
  Wifi,
  X,
} from 'lucide-react';
import { isTauriRuntime, transport } from '@/adapters/transport';
import type { DiscoveredServer } from '@/adapters/desktop';
import { formatMs } from '@/adapters/player';
import {
  EXTERNAL_HARNESS_OPTIONS,
  handoffToExternalHarness,
  loadExternalHarnessConfig,
  saveExternalHarnessConfig,
  type ExternalHarnessConfig,
  type ExternalHarnessId,
} from '@/adapters/harness';
import { formatDisplayTitle, MarkBadges } from '@/components/media/MarkBadges';
import {
  DEFAULT_SHORTCUTS,
  formatShortcutLabel,
  recordShortcutFromEvent,
  SHORTCUT_META,
  type ShortcutAction,
} from '@/design/shortcuts';
import { setSearchOverlayBusy } from '@/api/warmRoutes';
import {
  addSearchAlias,
  createCollection,
  deleteSearchHistory,
  fetchBrowse,
  fetchChapters,
  fetchCollections,
  fetchItemDetail,
  fetchSearchExpand,
  fetchSearchHistory,
  fetchSearchRecommendations,
  fetchSearchSuggest,
  recordSearchHistory,
  runSmartSearch,
  setItemCollections,
  toggleFavorite,
  type SearchExpandNearRow,
  type SearchSuggestItem,
} from '@/api/client';
import { fetchPublicUsers, quickAddNumbersV1 } from '@/api/averaV1';
import { useExperienceCapabilities } from '@/api/firstRun';
import { useTonight } from '@/components/Tonight';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { LightboxModal } from './LightboxModal';
import { MiniPlayerBar } from './MiniPlayerBar';
import { ServerPathGuide, useServerEnvironment } from '@/components/admin/ServerPathGuide';
import type { MediaItem, PublicLoginUser, SmartSearchResponse } from '@/types/amane';

function PrivacyScreen({ restore }: { restore: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const restoredRef = useRef(false);
  const handleRestore = () => {
    if (restoredRef.current) return;
    restoredRef.current = true;
    restore();
  };
  React.useLayoutEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog
      ref={ref}
      onDoubleClick={handleRestore}
      onCancel={(e) => {
        e.preventDefault();
        handleRestore();
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          handleRestore();
        }
      }}
      aria-label="隐私保护"
      className="fixed inset-0 m-0 p-0 border-0 max-w-none max-h-none w-full h-full bg-[var(--bg-root)] flex items-center justify-center select-none"
    >
      <div className="text-center space-y-2 opacity-0 hover:opacity-50 transition-opacity p-8">
        <div className="text-xs text-[var(--text-faint)]">媒体已静音暂停</div>
        <div className="text-[11px] text-[var(--text-faint)]">按 Esc 或双击任意处恢复</div>
      </div>
    </dialog>
  );
}

export const GlobalOverlays: React.FC<{ searchOpen: boolean }> = ({ searchOpen }) => {
  const { toasts, bossMode, toggleBossMode } = useApp();

  if (bossMode) return <PrivacyScreen restore={toggleBossMode} />;

  return (
    <>
      <SmartSearchModal searchOpen={searchOpen} />
      <QuickLookModal />
      <LightboxModal />
      <MiniPlayerBar />
      <QuickTagModal />
      <ConnectServerModal />
      <ShortcutsModal />

      {/* Toast 提示栈（限制最多 3 条，圆角矩形防移动端长文案变形） */}
      <div className="fixed bottom-20 md:bottom-6 right-3 md:right-6 max-w-[min(24rem,calc(100vw-1.5rem))] z-[90] flex flex-col gap-2 pointer-events-none">
        {toasts.slice(-3).map((t) => (
          <div
            key={t.id}
            className={[
              'px-4 py-2.5 rounded-2xl glass-bar edge-light text-[13px] font-medium shadow-2xl flex items-center justify-between gap-2',
              t.tone === 'danger'
                ? 'text-[var(--danger)]'
                : t.tone === 'accent'
                  ? 'text-[var(--ink)] edge-light-accent'
                  : 'text-white',
            ].join(' ')}
          >
            <span className="leading-snug">{t.text}</span>
            {t.action && (
              <button type="button" className="pointer-events-auto shrink-0 ml-2 cursor-pointer text-[var(--ink)] font-semibold underline underline-offset-4"
                onClick={t.action.run}>{t.action.label}</button>
            )}
          </div>
        ))}
      </div>
    </>
  );
};

/* =========================================================================
 * Ctrl/Cmd + F 全库搜索。关键词与描述都能本地完成，仅「用 AI 细读」使用配置的模型。
 * ========================================================================= */
const SEARCH_KINDS: Array<{ key: SearchSuggestItem['kind']; label: string }> = [
  { key: 'film', label: '影片' },
  { key: 'actor', label: '演员' },
  { key: 'tag', label: '标签' },
  { key: 'series', label: '系列' },
  { key: 'studio', label: '片商' },
  { key: 'director', label: '导演' },
];
const SEARCH_SCOPE_KEY = 'avera_search_scope_v1';

function searchKindLabel(kind: string): string {
  return SEARCH_KINDS.find((k) => k.key === kind)?.label || '影片';
}

type SearchMode = 'words' | 'any' | 'spoken' | 'ai';
const searchPage = 36;

type KeywordSnapshot = {
  query: string;
  scopeKey: string;
  scopeHasFilm: boolean;
  mode: 'words' | 'any';
  offset: number;
  result: SmartSearchResponse;
  entityHits: SearchSuggestItem[];
  nearRows: SearchExpandNearRow[];
};

type InFlightSearch = {
  seq: number;
  mode: SearchMode;
  query: string;
  start: number;
  dropsKey: string;
  scopeKey: string;
};

const SmartSearchModal: React.FC<{ searchOpen: boolean }> = ({ searchOpen }) => {
  const go = useNavigate();
  const navigate = (to: string) => go(to, { replace: true });
  const dialog = useRef<HTMLDivElement>(null);
  const qc = useQueryClient();
  const { pushToast, authUser } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const [quickAddBusy, setQuickAddBusy] = useState(false);
  const looksLikeFilmCode = (text: string) => /^[A-Za-z]{2,8}[-_ ]?\d{2,6}[A-Za-z]?$/.test(text.trim());
  const handleQuickAddNumber = async (rawCode: string) => {
    const code = rawCode.trim().toUpperCase();
    if (!code || quickAddBusy) return;
    setQuickAddBusy(true);
    try {
      const res = await quickAddNumbersV1({ number: code, scrape_now: true, add_wanted: false });
      const first = res.items?.[0];
      if (res.ok && first && first.item_id > 0) {
        void qc.invalidateQueries({ queryKey: ['browse'] });
        void qc.invalidateQueries({ queryKey: ['client-config'] });
        pushToast(
          first.status === 'existing' ? `${first.number} 已在片库中` : `已建档并刮削 ${first.number}`,
          'accent',
        );
        navigate(`/item/${first.item_id}`);
      } else {
        pushToast('建档未能完成，请检查番号格式或稍后重试', 'danger');
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '建档入库失败', 'danger');
    } finally {
      setQuickAddBusy(false);
    }
  };
  const { data: expCap } = useExperienceCapabilities(undefined, { enabled: searchOpen });
  const canAiSearch = Boolean(expCap?.search);
  const [query, setQuery] = useState('');
  const jumpChapter = useChapterJump(`${searchOpen}-${query}`, true);
  const [scope, setScope] = useState<Array<SearchSuggestItem['kind']>>(() => {
    try {
      const saved = localStorage.getItem(SEARCH_SCOPE_KEY);
      if (saved) {
        const parsed = saved.split(',').filter((k): k is SearchSuggestItem['kind'] => SEARCH_KINDS.some((x) => x.key === k));
        if (parsed.length > 0) return parsed;
      }
    } catch {
      // ignore
    }
    return SEARCH_KINDS.map((k) => k.key);
  });
  const scopeKey = [...scope].sort().join(',');
  const [dropChips, setDropChips] = useState<string[]>([]);
  const [activeTab, setActiveTab] = useState<'movies' | 'stills' | 'scenes'>('movies');
  const [harnessCfg, setHarnessCfg] = useState<ExternalHarnessConfig>(() => loadExternalHarnessConfig());
  const [harnessMenuOpen, setHarnessMenuOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [enrichingSmart, setEnrichingSmart] = useState(false);
  const [pendingMode, setPendingMode] = useState<SearchMode | null>(null);
  const [result, setResult] = useState<SmartSearchResponse | null>(null);
  const [resultScopeHasFilm, setResultScopeHasFilm] = useState(true);
  const [wand, setWand] = useState<'ai' | 'local' | null>(null);
  // A local toggle must stay local if the server's capabilities arrive late.
  const wandOn = wand !== null;
  const aiOn = wand === 'ai' && canAiSearch;
  const setWandOn = (on: boolean) => setWand(on ? (canAiSearch ? 'ai' : 'local') : null);
  const [mode, setMode] = useState<SearchMode>('words');
  const [offset, setOffset] = useState(0);
  const [failure, setFailure] = useState('');
  const resultIsSpoken = mode === 'spoken' || mode === 'ai';
  const resultIsAi = mode === 'ai';
  const inputRef = useRef<HTMLInputElement>(null);
  const resultsPane = useRef<HTMLDivElement>(null);
  const [entityHits, setEntityHits] = useState<SearchSuggestItem[]>([]);
  const [nearRows, setNearRows] = useState<SearchExpandNearRow[]>([]);
  const [nearMuted, setNearMuted] = useState('');
  const [sugs, setSugs] = useState<SearchSuggestItem[]>([]);
  const [sugTotals, setSugTotals] = useState<Record<string, number>>({});
  const [sugPinyin, setSugPinyin] = useState('');
  const [sugLoading, setSugLoading] = useState(false);
  const [sugError, setSugError] = useState('');
  const [confirmClearHist, setConfirmClearHist] = useState(false);
  const sugSeqRef = useRef(0);
  const searchSeqRef = useRef(0);
  const sugAbortRef = useRef<AbortController | null>(null);
  const searchAbortRef = useRef<AbortController | null>(null);
  const inFlightRef = useRef<InFlightSearch | null>(null);
  const keywordSnapshotRef = useRef<KeywordSnapshot | null>(null);
  const [smartExtras, setSmartExtras] = useState<MediaItem[]>([]);

  useEffect(() => {
    setSearchOverlayBusy(searchOpen || loading || sugLoading || enrichingSmart);
    return () => {
      setSearchOverlayBusy(false);
    };
  }, [searchOpen, loading, sugLoading, enrichingSmart]);

  const { data: recs = [] } = useQuery({
    queryKey: ['search-recs'],
    queryFn: fetchSearchRecommendations,
    enabled: searchOpen,
  });

  const { data: searchHistory = [], refetch: refetchHistory } = useQuery({
    queryKey: ['search-history'],
    queryFn: fetchSearchHistory,
    enabled: searchOpen,
  });

  const toggleScope = (key: SearchSuggestItem['kind']) => {
    setScope((prev) => {
      const has = prev.includes(key);
      if (has && prev.length <= 1) {
        pushToast('至少保留一项搜索范围', 'info');
        return prev;
      }
      const next = has ? prev.filter((k) => k !== key) : [...prev, key];
      try {
        localStorage.setItem(SEARCH_SCOPE_KEY, next.join(','));
      } catch {
        // ignore
      }
      return next;
    });
  };

  // 3.0.1 实时联想：输入停顿 220ms 自动拉取影片 / 演员 / 标签 / 系列 / 片商 / 导演联想
  useEffect(() => {
    if (!searchOpen) return;
    const trimmed = query.trim();
    if (!trimmed || result || wandOn || resultIsSpoken || loading) {
      sugAbortRef.current?.abort();
      sugAbortRef.current = null;
      setSugs([]);
      setSugTotals({});
      setSugLoading(false);
      setSugError('');
      return;
    }
    const timer = window.setTimeout(async () => {
      const seq = ++sugSeqRef.current;
      sugAbortRef.current?.abort();
      const ctrl = new AbortController();
      sugAbortRef.current = ctrl;
      setSugLoading(true);
      setSugError('');
      try {
        const res = await fetchSearchSuggest(trimmed, scope, 4, { signal: ctrl.signal });
        if (seq !== sugSeqRef.current || ctrl.signal.aborted) return;
        setSugs(res.items);
        setSugTotals(res.totals);
        setSugPinyin(res.q_pinyin || '');
      } catch (e) {
        if (seq !== sugSeqRef.current || ctrl.signal.aborted || (e instanceof DOMException && e.name === 'AbortError')) return;
        setSugs([]);
        setSugError(e instanceof Error ? e.message : '联想请求失败');
      } finally {
        if (seq === sugSeqRef.current) {
          if (sugAbortRef.current === ctrl) sugAbortRef.current = null;
          setSugLoading(false);
        }
      }
    }, 220);
    return () => {
      window.clearTimeout(timer);
      ++sugSeqRef.current;
      sugAbortRef.current?.abort();
      sugAbortRef.current = null;
    };
  }, [query, scope, searchOpen, result, wandOn, resultIsSpoken, loading]);

  const reset = (value: string) => {
    ++searchSeqRef.current;
    ++sugSeqRef.current;
    searchAbortRef.current?.abort();
    searchAbortRef.current = null;
    sugAbortRef.current?.abort();
    sugAbortRef.current = null;
    inFlightRef.current = null;
    keywordSnapshotRef.current = null;
    setQuery(value);
    setMode('words');
    setLoading(false);
    setEnrichingSmart(false);
    setPendingMode(null);
    setFailure('');
    setResult(null);
    setSmartExtras([]);
    setResultScopeHasFilm(scope.includes('film'));
    setSugs([]);
    setNearRows([]);
    setEntityHits([]);
    setDropChips([]);
    setOffset(0);
    setActiveTab('movies');
  };

  useEffect(() => {
    if (!searchOpen) {
      ++searchSeqRef.current;
      ++sugSeqRef.current;
      searchAbortRef.current?.abort();
      searchAbortRef.current = null;
      sugAbortRef.current?.abort();
      sugAbortRef.current = null;
      inFlightRef.current = null;
      keywordSnapshotRef.current = null;
      setLoading(false);
      setPendingMode(null);
      setWandOn(false);
      setMode('words');
      setResult(null);
      setSmartExtras([]);
      setResultScopeHasFilm(true);
      setEnrichingSmart(false);
      setFailure('');
      setDropChips([]);
      setOffset(0);
      setEntityHits([]);
      setNearRows([]);
      setActiveTab('movies');
    }
  }, [searchOpen]);

  const executeSearch = async (q: string, next: SearchMode, drops: string[] = [], start = 0) => {
    const trimmed = q.trim();
    if (!trimmed) { reset(''); return; }
    const effectiveNext: SearchMode = next === 'ai' && !canAiSearch ? 'spoken' : next;
    const reqScope = [...scope];
    const reqScopeKey = [...reqScope].sort().join(',');
    const reqScopeHasFilm = reqScope.includes('film');
    const dropsKey = drops.join(',');
    const inFlight = inFlightRef.current;
    if (
      inFlight &&
      inFlight.mode === effectiveNext &&
      inFlight.query === trimmed &&
      inFlight.start === start &&
      inFlight.dropsKey === dropsKey &&
      inFlight.scopeKey === reqScopeKey
    ) {
      return;
    }
    const hadPrevResult = Boolean(result);
    const prevMode = mode;
    const seq = ++searchSeqRef.current;
    ++sugSeqRef.current;
    searchAbortRef.current?.abort();
    sugAbortRef.current?.abort();
    sugAbortRef.current = null;
    const ctrl = new AbortController();
    searchAbortRef.current = ctrl;
    inFlightRef.current = { seq, mode: effectiveNext, query: trimmed, start, dropsKey, scopeKey: reqScopeKey };
    setLoading(true);
    setEnrichingSmart(false);
    setPendingMode(effectiveNext);
    setFailure('');
    setSugs([]);
    if (!start) {
      setSmartExtras([]);
    }
    if (!start && !drops.length && effectiveNext !== 'any' && !(effectiveNext === 'ai' && hadPrevResult)) {
      void recordSearchHistory(trimmed).then(() => refetchHistory()).catch(() => {});
    }
    try {
      const entities = reqScope.filter((k) => k !== 'film');
      const hits = !start && entities.length
        ? fetchSearchSuggest(trimmed, entities, 8, { signal: ctrl.signal }).then((r) => r.items).catch(() => [])
        : Promise.resolve([]);
      let response: SmartSearchResponse;
      let alreadyPainted = false;
      if (effectiveNext === 'ai' || (effectiveNext === 'spoken' && drops.length > 0)) {
        response = await runSmartSearch(trimmed, drops, effectiveNext === 'ai', { signal: ctrl.signal });
        if (seq !== searchSeqRef.current || ctrl.signal.aborted) return;
        if (!response.ok) throw new Error('search unavailable');
        if (effectiveNext === 'ai' && result && !response.parsed?.llm_decomposed &&
            response.notice && (response.movies.length === 0 || /未能|未就绪|太长/.test(response.notice))) {
          setFailure('这次 AI 没有补充匹配，已保留原结果。');
          return;
        }
      } else {
        // 两阶段无阻塞极速搜索：先立显片名/番号/演员结果与实体直达，后台静默补充剧情与剧照，不重排翻页且不重置滚动
        const browsePromise = reqScopeHasFilm
          ? fetchBrowse(
              { q: trimmed, qmode: effectiveNext === 'any' ? 'or' : 'and', limit: searchPage, offset: start },
              { signal: ctrl.signal },
            ).catch(() => null)
          : Promise.resolve({ items: [] as SmartSearchResponse['movies'], total: 0 });
        const wantSmart = !start && reqScopeHasFilm;
        const smartPromise = wantSmart
          ? runSmartSearch(trimmed, drops, false, { signal: ctrl.signal }).catch(() => null)
          : Promise.resolve(null);

        // Start filling secondary entity chips as soon as they arrive without waiting for smart search.
        if (!start) {
          setEntityHits([]);
          setNearRows([]);
          void hits.then((rows) => {
            if (seq !== searchSeqRef.current || ctrl.signal.aborted) return;
            setEntityHits(rows);
            if (keywordSnapshotRef.current && keywordSnapshotRef.current.query === trimmed && keywordSnapshotRef.current.scopeKey === reqScopeKey) {
              keywordSnapshotRef.current.entityHits = rows;
            }
          });
        }

        const page = await browsePromise;
        if (seq !== searchSeqRef.current || ctrl.signal.aborted) return;

        const baseMovies: SmartSearchResponse['movies'] = [...(page?.items ?? [])];
        const baseTotal = Math.max(page?.total ?? 0, baseMovies.length);
        const baseResponse: SmartSearchResponse = {
          ok: true,
          q: trimmed,
          total: baseTotal,
          movies: baseMovies,
          stills: [],
          scenes: [],
          chapters: [],
          chips: [],
        };

        if (wantSmart) {
          // Paint browse result immediately (including 0-hit staged status) so users never wait on smart search
          setMode(effectiveNext);
          setOffset(start);
          setDropChips(drops);
          setResultScopeHasFilm(reqScopeHasFilm);
          setResult(baseResponse);
          setActiveTab('movies');
          setLoading(false);
          setPendingMode(null);
          setEnrichingSmart(true);
          resultsPane.current?.scrollTo(0, 0);
          alreadyPainted = true;

          const smart = await smartPromise;
          if (seq !== searchSeqRef.current || ctrl.signal.aborted) return;
          setEnrichingSmart(false);
          if (!page && !smart) throw new Error('search unavailable');

          const smartById = new Map<number, MediaItem>();
          for (const m of smart?.movies ?? []) {
            if (!smartById.has(m.id)) smartById.set(m.id, m);
          }

          // Enrich reasons/chapters onto already-matched browse cards without disturbing page order.
          const enrichedBase: MediaItem[] = baseMovies.map((m) => {
            const sm = smartById.get(m.id);
            if (!sm) return m;
            const reasons = Array.from(new Set([...(m.match_reasons ?? []), ...(sm.match_reasons ?? [])]));
            return {
              ...m,
              ai_reason: m.ai_reason || sm.ai_reason,
              match_reasons: reasons.length ? reasons : m.match_reasons,
            };
          });
          const baseIds = new Set(enrichedBase.map((m) => m.id));
          const uniqueSmartExtras = (smart?.movies ?? []).filter((m) => !baseIds.has(m.id));

          // Preserve strict browse pagination when browse has multiple pages (> searchPage) so page 2 never duplicates page 1.
          // Only fold unique smart extras directly into result.movies when browse has 0 hits or fits within a single page.
          let mergedMovies: MediaItem[];
          let mergedTotal: number;
          let extraStrip: MediaItem[] = [];
          if (baseTotal === 0) {
            mergedMovies = uniqueSmartExtras;
            mergedTotal = Math.max(smart?.total ?? 0, uniqueSmartExtras.length);
          } else if (baseTotal <= searchPage) {
            mergedMovies = [...enrichedBase, ...uniqueSmartExtras];
            mergedTotal = mergedMovies.length;
          } else {
            mergedMovies = enrichedBase;
            mergedTotal = baseTotal;
            extraStrip = uniqueSmartExtras.filter(
              (m) =>
                Boolean((m as MediaItem & { matched_chapter?: unknown }).matched_chapter) ||
                Boolean(m.match_reasons?.some((r) => /剧照|章节|台词|剧情/.test(r))),
            );
          }
          setSmartExtras(extraStrip);

          response = {
            ok: true,
            q: trimmed,
            total: mergedTotal,
            movies: mergedMovies,
            stills: smart?.stills ?? [],
            scenes: smart?.scenes ?? smart?.chapters ?? [],
            chapters: smart?.chapters ?? [],
            chips: smart?.chips ?? smart?.parsed?.chip_objs ?? [],
            parsed: smart?.parsed,
            notice: mergedMovies.length === 0 ? smart?.notice : undefined,
          };
        } else {
          if (!page) throw new Error('search unavailable');
          response = baseResponse;
        }
      }
      if (seq !== searchSeqRef.current || ctrl.signal.aborted) return;
      setMode(effectiveNext);
      setOffset(start);
      setDropChips(drops);
      setResultScopeHasFilm(reqScopeHasFilm);
      setResult(response);
      if (!alreadyPainted) {
        resultsPane.current?.scrollTo(0, 0);
      }
      const hasStillsOrScenes = (response.stills?.length ?? 0) > 0 || (response.scenes?.length ?? 0) > 0;
      if (!alreadyPainted || response.movies.length === 0) {
        setActiveTab(
          hasStillsOrScenes
            ? (response.movies.length ? 'movies' : response.stills.length ? 'stills' : response.scenes?.length ? 'scenes' : 'movies')
            : 'movies',
        );
      }
      if (effectiveNext !== 'ai') {
        const snap: KeywordSnapshot = {
          query: trimmed,
          scopeKey: reqScopeKey,
          scopeHasFilm: reqScopeHasFilm,
          mode: effectiveNext === 'any' ? 'any' : 'words',
          offset: start,
          result: response,
          entityHits: [],
          nearRows: [],
        };
        keywordSnapshotRef.current = snap;
        if (start || !reqScopeHasFilm) {
          void hits.then((rows) => {
            if (seq !== searchSeqRef.current || ctrl.signal.aborted) return;
            setEntityHits(rows);
            if (keywordSnapshotRef.current === snap) snap.entityHits = rows;
          });
        }
        if (effectiveNext === 'words' && !start && reqScopeHasFilm && response.movies.length && !/\s/.test(trimmed) && nearMuted !== trimmed) {
          void fetchSearchExpand(trimmed, { signal: ctrl.signal }).then((rows) => {
            if (seq !== searchSeqRef.current || ctrl.signal.aborted) return;
            setNearRows(rows);
            if (keywordSnapshotRef.current === snap) snap.nearRows = rows;
          }).catch(() => {});
        }
      }
    } catch (err) {
      if (ctrl.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')) return;
      if (seq === searchSeqRef.current) {
        if (effectiveNext === 'ai') {
          setFailure(
            hadPrevResult
              ? (prevMode === 'words' || prevMode === 'any'
                ? '这次没能连接 AI，已保留原关键词结果。'
                : '这次没能连接 AI，已保留原有结果。')
              : '这次没能连接 AI，请检查连接后再试，也可关闭魔法棒改用本地搜索。',
          );
        } else {
          setFailure(
            hadPrevResult
              ? '暂时没有搜完，已保留原有结果。检查连接后再试一次。'
              : '暂时没有搜完。检查连接后再试一次。',
          );
        }
      }
    } finally {
      if (seq === searchSeqRef.current) {
        if (searchAbortRef.current === ctrl) searchAbortRef.current = null;
        setLoading(false);
        setEnrichingSmart(false);
        setPendingMode(null);
        inFlightRef.current = null;
      }
    }
  };

  const restoreKeywordOrClear = () => {
    ++searchSeqRef.current;
    searchAbortRef.current?.abort();
    searchAbortRef.current = null;
    inFlightRef.current = null;
    setLoading(false);
    setEnrichingSmart(false);
    setPendingMode(null);
    setFailure('');
    const trimmed = query.trim();
    const snap = keywordSnapshotRef.current;
    if (snap && snap.query === trimmed && snap.scopeKey === scopeKey) {
      setMode(snap.mode);
      setOffset(snap.offset);
      setDropChips([]);
      setResultScopeHasFilm(snap.scopeHasFilm);
      setResult(snap.result);
      setEntityHits(snap.entityHits);
      setNearRows(snap.nearRows);
      setActiveTab('movies');
      return true;
    }
    return false;
  };

  const toggleWand = () => {
    const nextOn = !wandOn;
    setFailure('');
    if (nextOn) {
      setWandOn(true);
      return;
    }
    setWandOn(false);
    if (restoreKeywordOrClear()) return;
    if (resultIsSpoken) {
      setMode('words');
      setOffset(0);
      setDropChips([]);
      setResult(null);
      setEntityHits([]);
      setNearRows([]);
      setActiveTab('movies');
    }
  };

  const runAiFromHint = () => {
    if (!canAiSearch || loading) return;
    setWandOn(true);
    void executeSearch(query, 'ai', [], 0);
  };

  const openSuggestItem = (it: SearchSuggestItem) => {
    if (it.kind === 'film' && it.id) {
      navigate(`/item/${it.id}`);
    } else if (it.kind === 'actor' && it.id) {
      navigate(`/actors/${it.id}`);
    } else if (it.name) {
      navigate(`/library?facetKind=${it.kind}&facetName=${encodeURIComponent(it.name)}`);
    }
  };

  useEffect(() => {
    if (!searchOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (!e.repeat) go(-1);
        return;
      }
      if (e.key !== 'Tab' || !dialog.current) return;
      const controls = Array.from(dialog.current.querySelectorAll<HTMLElement>(
        'button:enabled, input:enabled, a[href], select:enabled, textarea:enabled, [tabindex="0"]',
      )).filter(el => el.tabIndex >= 0 && el.getClientRects().length);
      const idx = controls.indexOf(document.activeElement as HTMLElement);
      if (idx < 0 || (e.shiftKey ? idx === 0 : idx === controls.length - 1)) {
        e.preventDefault();
        controls[e.shiftKey ? controls.length - 1 : 0]?.focus();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [searchOpen, go]);

  if (!searchOpen) return null;

  const chips = result?.chips ?? result?.parsed?.chip_objs ?? [];
  const scenes = result?.scenes ?? result?.chapters ?? [];
  const stillsCount = result?.stills?.length ?? 0;
  const resultUsedAi = Boolean(result?.ai_reranked || result?.parsed?.ai_reranked || result?.parsed?.llm_decomposed);
  const showMultiResultTabs = Boolean(result && (resultIsSpoken || stillsCount > 0 || scenes.length > 0));
  const showScenesTab = showMultiResultTabs && Boolean(expCap?.plot_split || scenes.length > 0);
  const total = result?.total ?? result?.movies.length ?? 0;
  const multipleWords = query.trim().split(/[\s，,、/]+/).filter(Boolean).length > 1;
  const effectiveTab = !showMultiResultTabs ? 'movies' : activeTab === 'scenes' && !showScenesTab ? 'movies' : activeTab;
  const only = result && total === 1 && result.movies.length === 1 ? result.movies[0] : undefined;
  const onlyScene = only && scenes.find((sc) => sc.metadata_id === only.id);
  const canQuickAddCurrentQuery = Boolean(
    isAdmin && !transport.isDemoMode() && looksLikeFilmCode(query),
  );
  const showFewResultsAiHint = Boolean(
    result &&
    canAiSearch &&
    mode === 'words' &&
    offset === 0 &&
    dropChips.length === 0 &&
    resultScopeHasFilm && !loading && !wandOn && !failure &&
    total >= 0 && total <= 3,
  );
  const fewResultsAction = showFewResultsAiHint ? (
    <div className="p-3 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
      <span>
        {total === 0
          ? '本地片名、剧情与剧照均未命中，可试试让 AI 按语义拓展查找'
          : `本地综合找到 ${total} 部，想让 AI 按语义进一步联想扩展？`}
      </span>
      <div className="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          type="button"
          disabled={loading}
          onClick={runAiFromHint}
          className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.45)] hover:brightness-110 font-medium cursor-pointer disabled:opacity-40"
        >
          <WandSparkles className="w-3.5 h-3.5" />
          {loading && pendingMode === 'ai' ? 'AI 找片中…' : 'AI 深度找片'}
        </button>
      </div>
    </div>
  ) : null;
  const offerAI = wandOn ? aiOn : canAiSearch;
  const wandAriaLabel = offerAI
    ? (wandOn ? '关闭 AI 深度找片，回到本地综合搜索' : '开启 AI 深度找片')
    : (wandOn ? '关闭扩展语义模式' : '开启扩展语义模式');
  const wandTooltip = offerAI
    ? (wandOn ? '已开启 AI 深度找片（由 AI 理解长句意境并附推荐理由）' : '开启 AI 深度找片（普通搜索已自动包含片名、剧情与剧照）')
    : '普通搜索已自动涵盖片名、剧情与剧照，无需额外开启';
  const groupedSugs = SEARCH_KINDS.map((k) => ({
    ...k,
    items: sugs.filter((s) => s.kind === k.key),
    total: sugTotals[k.key] ?? sugs.filter((s) => s.kind === k.key).length,
  })).filter((g) => g.items.length > 0);

  return (
    <div
      className="fixed inset-0 z-50 bg-black/74 backdrop-blur-md flex items-start justify-center pt-[6vh] px-3 sm:px-4"
      onClick={() => go(-1)}
    >
      <div
        ref={dialog} role="dialog" aria-modal="true" aria-label="全库搜索"
        className="w-full max-w-4xl max-h-[84vh] flex flex-col rounded-3xl bg-[#141016]/96 border border-[var(--stroke-hi)] edge-light overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 搜索输入栏 */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const submitMode: SearchMode = aiOn ? 'ai' : wandOn ? 'spoken' : 'words';
            void executeSearch(query, submitMode, [], 0);
          }}
          className="px-3.5 sm:px-5 py-3 sm:py-3.5 border-b border-[var(--stroke)] flex items-center gap-2 sm:gap-2.5"
        >
          <Search className="w-4 h-4 sm:w-5 sm:h-5 text-[var(--ink)] shrink-0" />
          <input
            ref={inputRef}
            autoFocus
            value={query}
            onChange={(e) => {
              reset(e.target.value);
            }}
            aria-label="全库搜索词"
            placeholder={
              wandOn
                ? (aiOn ? '描述想看的情节或画面，点搜索用 AI 查找…' : '描述想看的情节或画面（仅本地查找）…')
                : '演员、片名、番号、拼音…'
            }
            className="min-w-0 flex-1 bg-transparent text-[15px] text-white placeholder:text-[var(--text-faint)] focus:outline-none"
          />
          {query ? (
            <button
              type="button"
              onClick={() => {
                reset('');
                inputRef.current?.focus();
              }}
              aria-label="清空搜索词"
              className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
            >
              <X className="w-4 h-4" />
            </button>
          ) : null}
          <button
            type="button"
            aria-pressed={wandOn}
            aria-label={wandAriaLabel}
            title={wandTooltip}
            onClick={toggleWand}
            className={[
              'inline-flex items-center justify-center gap-1.5 h-8 px-2.5 rounded-full border text-xs font-medium transition-all cursor-pointer shrink-0',
              wandOn
                ? 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.55)] edge-light-accent'
                : 'bg-white/[0.05] text-[var(--text-dim)] border-[var(--stroke)] hover:text-white hover:bg-white/[0.1]',
            ].join(' ')}
          >
            <WandSparkles className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden sm:inline">{offerAI ? 'AI 找片' : '语义找片'}</span>
          </button>
          <PrimaryCta size="sm" type="submit" disabled={loading}>
            {loading && pendingMode === 'ai' ? '搜索中…' : '搜索'}
          </PrimaryCta>
          <button type="button" aria-label="关闭全库搜索" onClick={() => go(-1)}
            className="shrink-0 text-xs text-[var(--text-dim)] hover:text-white cursor-pointer py-2">关闭</button>
        </form>

        {/* 搜索范围芯片（对齐 3.0.1 ALL_KINDS）+ 白盒理解胶囊 / 三维结果 Tab + 高级筛选 */}
        <div className="px-4 sm:px-5 py-2.5 border-b border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 bg-black/25">
          {result ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {chips.length > 0 || dropChips.length > 0 ? (
                <>
                  <span className="text-[11px] text-[var(--text-faint)]">{resultUsedAi ? 'AI 深度找片' : '综合匹配'}</span>
                  {chips.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      disabled={loading}
                      title={c.alternatives?.length ? `同时查找 ${c.alternatives.join('、')}，点击移除这个条件` : '点击移除这个条件'}
                      onClick={() => {
                        const nextDrops = [...dropChips, c.id];
                        void executeSearch(query, 'spoken', nextDrops, 0);
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.35)] hover:brightness-110 cursor-pointer disabled:opacity-40"
                    >
                      <span className="max-w-52 truncate">{c.label}{c.alternatives?.[0] ? ` / ${c.alternatives[0]}` : ''}</span>
                      <X className="w-3 h-3" />
                    </button>
                  ))}
                  {dropChips.length > 0 ? (
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        void executeSearch(query, 'spoken', [], 0);
                      }}
                      className="text-[11px] text-[var(--text-dim)] hover:text-white underline ml-1 cursor-pointer disabled:opacity-40"
                    >
                      恢复全部条件
                    </button>
                  ) : null}
                </>
              ) : (
                <span className="text-[11px] text-[var(--text-dim)]">
                  {resultIsSpoken
                    ? `${resultUsedAi ? 'AI 深度找片' : '本地综合匹配'} · ${total} 部`
                    : !resultScopeHasFilm
                      ? `本地检索 · ${entityHits.length} 项实体`
                      : `${mode === 'any' ? '任一词符合' : '综合搜索'} · ${total} 部`}
                </span>
              )}
              {enrichingSmart ? (
                <span className="inline-flex items-center gap-1 text-[11px] text-[var(--ink)]">
                  <RefreshCw className="w-3 h-3 animate-spin" /> 正在补充剧情与剧照匹配…
                </span>
              ) : null}
              {aiOn && !resultIsAi ? (
                <span className="text-[11px] text-[var(--ink)]">· 已开启 AI，提交后用 AI 重查</span>
              ) : wandOn && !aiOn && !resultIsSpoken ? (
                <span className="text-[11px] text-[var(--ink)]">· 已开启本地按描述找，提交后重查</span>
              ) : null}
              {canAiSearch && !wandOn && mode === 'spoken' ? (
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => {
                    if (!restoreKeywordOrClear()) {
                      void executeSearch(query, 'words', [], 0);
                    }
                  }}
                  className="text-[11px] text-[var(--ink)] hover:underline ml-1 cursor-pointer disabled:opacity-40"
                >
                  回到关键词
                </button>
              ) : null}
            </div>
          ) : wandOn ? (
            <span className="text-xs text-[var(--text-dim)]">
              {aiOn
                ? '提交时才使用 AI，只发送搜索词。'
                : '可一起描述年份、演员、没看过、不要合集等条件。只在本地查找。'}
            </span>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-[var(--text-faint)] mr-0.5">范围：</span>
              {SEARCH_KINDS.map((k) => {
                const on = scope.includes(k.key);
                return (
                  <GlassCapsule key={k.key} size="sm" active={on} onClick={() => toggleScope(k.key)}>
                    {k.label}
                  </GlassCapsule>
                );
              })}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2 ml-auto">
            {result && !resultIsSpoken && resultScopeHasFilm && multipleWords ? (
              <button
                type="button"
                className="text-xs text-[var(--ink)] cursor-pointer disabled:opacity-40"
                disabled={loading}
                onClick={() => void executeSearch(query, mode === 'any' ? 'words' : 'any', [], 0)}
              >
                {mode === 'any' ? '改回全部符合' : '放宽为任一词符合'}
              </button>
            ) : null}
            {showMultiResultTabs && result ? (
              <div className="flex flex-wrap items-center gap-1">
                <GlassCapsule size="sm" active={effectiveTab === 'movies'} onClick={() => setActiveTab('movies')}>
                  <Film className="w-3.5 h-3.5" /> 影片 ({result.movies.length})
                </GlassCapsule>
                {stillsCount > 0 ? (
                  <GlassCapsule size="sm" active={effectiveTab === 'stills'} onClick={() => setActiveTab('stills')}>
                    <ImageIcon className="w-3.5 h-3.5" /> 剧照 ({stillsCount})
                  </GlassCapsule>
                ) : null}
                {showScenesTab && scenes.length > 0 ? (
                  <GlassCapsule size="sm" active={effectiveTab === 'scenes'} onClick={() => setActiveTab('scenes')}>
                    <Sparkles className="w-3.5 h-3.5" /> 桥段 ({scenes.length})
                  </GlassCapsule>
                ) : null}
              </div>
            ) : null}
            <button
              type="button"
              onClick={() => {
                navigate('/advanced-filter');
              }}
              className="inline-flex items-center gap-1 text-xs text-[var(--ink)] hover:underline cursor-pointer shrink-0"
            >
              <SlidersHorizontal className="w-3 h-3" /> 高级筛选
            </button>
          </div>
        </div>

        {result && !resultIsSpoken && resultScopeHasFilm && total > searchPage && (
          <div className="px-4 sm:px-5 py-2 flex gap-3 text-xs border-b border-[var(--stroke)]">
            <div className="flex gap-3 items-center ml-auto">
              <button type="button" disabled={!offset || loading} className="text-[var(--ink)] disabled:opacity-40 cursor-pointer"
                onClick={() => void executeSearch(query, mode, [], offset - searchPage)}>上一页</button>
              <span>{offset + 1}–{offset + result.movies.length} / {total}</span>
              <button type="button" disabled={offset + result.movies.length >= total || loading} className="text-[var(--ink)] disabled:opacity-40 cursor-pointer"
                onClick={() => void executeSearch(query, mode, [], offset + searchPage)}>下一页</button>
            </div>
          </div>
        )}
        {(failure || result?.notice || (loading && result)) && (
          <div
            role="status"
            className={[
              'px-4 sm:px-5 pt-2 text-xs',
              failure ? 'text-[var(--danger)]' : 'text-[var(--text-dim)]',
            ].join(' ')}
          >
            {loading && result
              ? (pendingMode === 'ai' ? '正在用 AI 查找，原有结果已保留…' : '正在更新结果…')
              : (failure || result?.notice)}
          </div>
        )}
        {result && !resultIsSpoken && nearRows.length > 0 ? (
          <div className="px-4 sm:px-5 py-2 border-b border-[var(--stroke)] space-y-1.5 text-xs">
            {nearRows.map((nr) => (
              <div key={`${nr.kind}-${nr.target}`} className="flex flex-wrap items-center justify-between gap-2 text-[var(--text-dim)]">
                <span>
                  库里还有 <strong className="text-white">「{nr.target}」</strong>（{nr.films} 部）没算进来，要一起算吗？
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={async () => {
                      await addSearchAlias(query.trim(), nr.target, nr.kind);
                      setNearRows([]);
                      pushToast(`已记住：「${query.trim()}」也包含「${nr.target}」`, 'accent');
                      void qc.invalidateQueries({ queryKey: ['search-aliases'] });
                      void executeSearch(query, 'words', [], 0);
                    }}
                    className="px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] hover:brightness-110 cursor-pointer"
                  >
                    一起算
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setNearMuted(query.trim());
                      setNearRows([]);
                    }}
                    className="px-2 py-0.5 rounded-full bg-white/[0.06] text-[var(--text-faint)] hover:text-white cursor-pointer"
                  >
                    不是
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : null}

        {/* 搜索主体：1) 输入中实时联想 2) 空态推荐+历史 3) 三维结果 */}
        <div ref={resultsPane} className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-5 space-y-5">
          {loading && !result ? (
            <div className="py-16 text-center text-sm text-[var(--text-dim)]">
              {pendingMode === 'ai' ? '正在用 AI 查找…' : '正在查找…'}
            </div>
          ) : !result && query.trim() && wandOn ? (
            <div className="py-8 text-center space-y-3">
              <div className="text-sm text-[var(--text-dim)]">
                {canAiSearch
                  ? '已开启 AI 搜索，按 Enter 或点击「搜索」用 AI 查找符合描述的影片、情节和画面。'
                  : '按 Enter 或点击「搜索」在本地查找符合描述的影片、情节和画面。'}
              </div>
              {canAiSearch ? (
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => void executeSearch(query, 'spoken', [], 0)}
                  className="text-xs text-[var(--ink)] hover:underline cursor-pointer disabled:opacity-40"
                >
                  或先仅本地按描述找（不消耗额度）
                </button>
              ) : null}
            </div>
          ) : !result && query.trim() ? (
            /* 3.0.1 输入即联想态 */
            <div className="space-y-4">
              {sugLoading ? (
                <div className="py-6 text-center text-xs text-[var(--text-dim)]">正在实时联想…</div>
              ) : sugError ? (
                <div className="py-6 text-center text-xs text-rose-300 space-y-2">
                  <div>{sugError}</div>
                  <GlassCapsule
                    size="sm"
                    onClick={() => {
                      const qNow = query;
                      setQuery('');
                      window.requestAnimationFrame(() => setQuery(qNow));
                    }}
                  >
                    重试联想
                  </GlassCapsule>
                </div>
              ) : groupedSugs.length > 0 ? (
                <>
                  {sugPinyin ? (
                    <div className="px-3 py-1.5 rounded-xl bg-[var(--soft)] text-[11px] text-[var(--ink)]">
                      拼音联想：{sugPinyin}
                    </div>
                  ) : null}
                  {groupedSugs.map((grp) => (
                    <div key={grp.key} className="space-y-2">
                      <div className="flex items-center justify-between text-[11px] text-[var(--text-faint)]">
                        <span className="font-semibold text-[var(--text-dim)]">
                          {grp.label}（共 {grp.total}）
                        </span>
                        {grp.key === 'film' && grp.total > grp.items.length ? (
                          <button
                            type="button"
                            onClick={() => void executeSearch(query, 'words', [], 0)}
                            className="text-[var(--ink)] hover:underline cursor-pointer"
                          >
                            点「搜索」查看全部结果 →
                          </button>
                        ) : null}
                      </div>
                      {grp.key === 'film' ? (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                          {grp.items.map((it, i) => (
                            <button
                              key={`film-${it.id || i}`}
                              type="button"
                              onClick={() => openSuggestItem(it)}
                              className="glass-card p-2.5 flex items-center gap-3 text-left hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-colors"
                            >
                              <div className="relative w-11 h-15 rounded-lg overflow-hidden bg-black/40 shrink-0 flex items-center justify-center">
                                <Film className="w-4 h-4 text-[var(--text-faint)]" />
                                {it.poster ? (
                                  <img
                                    src={transport.resolveMediaUrl(it.poster)}
                                    alt=""
                                    onError={(e) => {
                                      e.currentTarget.style.display = 'none';
                                    }}
                                    className="absolute inset-0 w-full h-full object-cover"
                                  />
                                ) : null}
                              </div>
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5">
                                  <span className="text-xs font-bold text-[var(--ink)] tabular-nums">{it.number || it.name}</span>
                                  {it.tier === 1 ? (
                                    <span className="px-1.5 py-0.2 rounded bg-emerald-500/15 text-emerald-300 text-[10px]">精确</span>
                                  ) : null}
                                </div>
                                <div className="text-xs text-white line-clamp-1 mt-0.5">{it.title || it.name}</div>
                              </div>
                            </button>
                          ))}
                        </div>
                      ) : (
                        <div className="flex flex-wrap gap-2">
                          {grp.items.map((it, i) => (
                            <button
                              key={`${grp.key}-${it.id || it.name || i}`}
                              type="button"
                              onClick={() => openSuggestItem(it)}
                              className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/[0.06] hover:bg-white/[0.13] border border-[var(--stroke)] text-xs text-white transition-colors cursor-pointer"
                            >
                              {grp.key === 'actor' ? <Users className="w-3.5 h-3.5 text-[var(--ink)]" /> : null}
                              <span>{it.name}</span>
                              {it.via_alias || it.alias ? (
                                <span className="px-1.5 py-0.2 rounded bg-white/10 text-[10px] text-[var(--gold)]">
                                  别名: {it.via_alias || it.alias}
                                </span>
                              ) : null}
                              {it.count ? <span className="text-[11px] text-[var(--text-faint)] tabular-nums">{it.count} 部</span> : null}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                  <div className="pt-2 border-t border-white/[0.06] flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
                    <span>
                      按 Enter 查看全部匹配
                    </span>
                    <div className="flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        onClick={() => {
                          navigate(`/library?q=${encodeURIComponent(query.trim())}`);
                        }}
                        className="text-white/80 hover:text-[var(--ink)] cursor-pointer"
                      >
                        在片库筛选全部 →
                      </button>
                      {canAiSearch ? (
                        <button
                          type="button"
                          onClick={() => void executeSearch(query, 'spoken', [], 0)}
                          className="text-white/80 hover:text-[var(--ink)] cursor-pointer"
                        >
                          本地按描述找
                        </button>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => void executeSearch(query, 'words', [], 0)}
                        className="text-[var(--ink)] hover:underline cursor-pointer"
                      >
                        搜「{query.trim()}」→
                      </button>
                    </div>
                  </div>
                </>
              ) : (
                <div className="py-10 text-center space-y-3">
                  <div className="text-xs text-[var(--text-dim)]">
                    {canQuickAddCurrentQuery
                      ? `库内暂未收录「${query.trim().toUpperCase()}」，可直接联网刮削建档入库。`
                      : '还没有直接匹配。点「搜索」查看全部结果，或本地搜剧情与剧照。'}
                  </div>
                  <div className="flex flex-wrap items-center justify-center gap-3">
                    {canQuickAddCurrentQuery ? (
                      <PrimaryCta
                        size="sm"
                        disabled={quickAddBusy}
                        onClick={() => void handleQuickAddNumber(query)}
                      >
                        <Plus className="w-3.5 h-3.5" />
                        {quickAddBusy ? '正在建档刮削…' : `一键刮削「${query.trim().toUpperCase()}」入库`}
                      </PrimaryCta>
                    ) : (
                      <PrimaryCta size="sm" onClick={() => void executeSearch(query, 'words', [], 0)}>
                        搜索「{query.trim()}」
                      </PrimaryCta>
                    )}
                    <button
                      type="button"
                      onClick={() => void executeSearch(query, 'spoken', [], 0)}
                      className="text-xs text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      本地搜剧情与剧照
                    </button>
                  </div>
                </div>
              )}
            </div>
          ) : !result ? (
            /* 空态：猜你想搜 + 服务端搜索历史（单删 + 二次确认清空） */
            <div className="py-4 space-y-6">
              <div className="space-y-2.5">
                <div className="text-xs font-semibold text-[var(--text-dim)]">
                  {aiOn ? '猜你想搜（点选填入，点搜索用 AI 搜索）' : '猜你想搜（点击即搜）'}
                </div>
                <div className="flex flex-wrap gap-2">
                  {(recs.length > 0 ? recs : ['2024年后 未看过 中字', '4K 破解', '暖光 剧情']).slice(0, 10).map((r) => (
                    <button
                      key={r}
                      type="button"
                      onClick={() => {
                        if (aiOn) {
                          reset(r);
                          inputRef.current?.focus();
                          return;
                        }
                        setQuery(r);
                        void executeSearch(r, wandOn ? 'spoken' : 'words', [], 0);
                      }}
                      className="px-3 py-1.5 rounded-full text-xs bg-white/[0.06] hover:bg-white/[0.14] border border-[var(--stroke)] text-white/90 transition-colors cursor-pointer"
                    >
                      {r}
                    </button>
                  ))}
                </div>
              </div>

              {searchHistory.length > 0 ? (
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-[var(--text-dim)]">最近搜索</span>
                    <button
                      type="button"
                      onClick={async () => {
                        if (!confirmClearHist) {
                          setConfirmClearHist(true);
                          window.setTimeout(() => setConfirmClearHist(false), 3000);
                          return;
                        }
                        await deleteSearchHistory('');
                        setConfirmClearHist(false);
                        await refetchHistory();
                      }}
                      className="inline-flex items-center gap-1 text-[11px] text-[var(--text-faint)] hover:text-rose-300 cursor-pointer"
                    >
                      <Trash2 className="w-3 h-3" /> {confirmClearHist ? '再点一次确认清空' : '清空历史'}
                    </button>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {searchHistory.slice(0, 12).map((h) => (
                      <div
                        key={h}
                        className="inline-flex items-center gap-1.5 pl-3 pr-2 py-1 rounded-full text-xs bg-white/[0.05] border border-[var(--stroke)] text-[var(--text-dim)] hover:text-white"
                      >
                        <button
                          type="button"
                          onClick={() => {
                            if (aiOn) {
                              reset(h);
                              inputRef.current?.focus();
                              return;
                            }
                            setQuery(h);
                            void executeSearch(h, wandOn ? 'spoken' : 'words', [], 0);
                          }}
                          className="cursor-pointer"
                        >
                          {h}
                        </button>
                        <button
                          type="button"
                          aria-label={`删除历史 ${h}`}
                          onClick={async () => {
                            await deleteSearchHistory(h);
                            await refetchHistory();
                          }}
                          className="text-[var(--text-faint)] hover:text-rose-300 cursor-pointer"
                        >
                          <X className="w-3 h-3" />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              <div className="p-3.5 rounded-2xl bg-white/[0.03] border border-white/[0.06] text-[11px] text-[var(--text-dim)] flex flex-wrap items-center justify-between gap-2">
                <span>
                  {wandOn
                    ? (aiOn
                      ? 'AI 搜索已开启，输入描述后按回车或点击「搜索」才会调用 AI。'
                      : '按描述在本地查找，年份、演员、没看过、不要合集，都可以一起说（仅本地匹配）。')
                    : '用空格分隔多个词，可组合演员、片名、系列和番号。'}
                </span>
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => {
                      navigate('/library');
                    }}
                    className="text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    或者前往片库按条件筛选 →
                  </button>
                </div>
              </div>
            </div>
          ) : (
            /* 完整搜索结果：顶部实体直达条 + 三维 Tab */
            <div className="space-y-4">
              {entityHits.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2 pb-3 border-b border-white/[0.06]">
                  <span className="text-[11px] text-[var(--text-faint)] shrink-0">直达实体：</span>
                  {entityHits.slice(0, 10).map((it, idx) => (
                    <button
                      key={`ent-${it.kind}-${it.id || it.name || idx}`}
                      type="button"
                      onClick={() => openSuggestItem(it)}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-white/[0.07] hover:bg-white/[0.15] border border-[var(--stroke)] text-white cursor-pointer"
                    >
                      <span className="text-[10px] text-[var(--ink)]">{searchKindLabel(it.kind)}</span>
                      <span>{it.name}</span>
                      {it.count ? <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{it.count}</span> : null}
                    </button>
                  ))}
                </div>
              ) : null}

              {effectiveTab === 'movies' ? (
                <>
                  {total >= 2 && fewResultsAction}
                  {only ? (
                    <div className="glass-card flex gap-3 sm:gap-6 items-center p-3 sm:p-4">
                      <button type="button" aria-label={`查看 ${only.number}${only.title}`}
                        onClick={() => { navigate(`/item/${only.id}`); }}
                        className="relative aspect-[116/164] w-[32%] max-w-44 shrink-0 rounded-xl overflow-hidden bg-black/30 cursor-pointer">
                        <span className="text-xs font-bold text-[var(--text-faint)]">{only.number}</span>
                        {(only.poster || only.fanart) && (
                          <img src={transport.resolveMediaUrl(only.poster || only.fanart)} alt=""
                            className="absolute inset-0 w-full h-full object-cover" onError={(e) => { e.currentTarget.hidden = true; }} />
                        )}
                        {Boolean(only.marks?.length) && <span className="absolute top-2 left-2"><MarkBadges marks={only.marks!} /></span>}
                      </button>
                      <div className="min-w-0 flex-1 py-1 space-y-2 sm:space-y-3">
                        <div className="text-xs font-semibold text-[var(--ink)] tabular-nums">{only.number}</div>
                        <button type="button" className="block cursor-pointer text-left text-sm sm:text-lg text-[var(--text-primary)] font-semibold line-clamp-4 hover:underline"
                          onClick={() => { navigate(`/item/${only.id}`); }}>
                          {only.title || only.number}
                        </button>
                        <div className="text-xs text-[var(--text-dim)] line-clamp-2">
                          {[(only.release || only.release_date)?.slice(0, 4), only.actors?.join('、'), only.series].filter(Boolean).join(' · ')}
                        </div>
                        {only.ai_reason ? (
                          <div className="px-2.5 py-1.5 rounded-xl bg-[rgba(var(--accent-rgb),0.14)] border border-[rgba(var(--ink-rgb),0.3)] text-[11px] sm:text-xs leading-relaxed text-[var(--ink)]">
                            <span className="font-semibold mr-1">AI 推荐：</span>{only.ai_reason}
                          </div>
                        ) : null}
                        {!!only.match_reasons?.length && (
                          <div className="text-[11px] sm:text-xs leading-relaxed text-[var(--text-dim)] break-words">
                            {only.match_reasons.join(' · ')}
                          </div>
                        )}
                        {onlyScene ? (
                          <button type="button" className="text-xs cursor-pointer text-[var(--text-primary)] hover:underline"
                            onClick={() => void jumpChapter(only.id, onlyScene.start_ms)}>
                            从 {formatMs(onlyScene.start_ms)} 看这段
                          </button>
                        ) : null}
                      </div>
                    </div>
                  ) : result.movies.length > 0 ? (
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3.5">
                      {result.movies.map((m) => (
                        <div
                          key={m.id}
                          onClick={() => {
                            navigate(`/item/${m.id}`);
                          }}
                          className="glass-card p-2 cursor-pointer group"
                        >
                          <div className="relative aspect-[116/164] rounded-lg overflow-hidden bg-black/40 mb-2 flex items-center justify-center">
                            <span className="text-xs font-bold text-[var(--text-faint)]">{m.number}</span>
                            {(m.poster || m.fanart) ? (
                              <img
                                src={transport.resolveMediaUrl(m.poster || m.fanart)}
                                alt=""
                                loading="lazy"
                                onError={(e) => {
                                  e.currentTarget.style.display = 'none';
                                }}
                                className="absolute inset-0 w-full h-full object-cover group-hover:scale-105 transition-transform duration-300"
                              />
                            ) : null}
                            {m.marks && m.marks.length > 0 ? (
                              <div className="absolute top-1.5 left-1.5 z-10">
                                <MarkBadges marks={m.marks} />
                              </div>
                            ) : null}
                          </div>
                          <div className="text-xs font-bold text-[var(--ink)] tabular-nums">{m.number}</div>
                          <div className="text-xs text-[var(--text-primary)] line-clamp-1">{m.title}</div>
                          {m.ai_reason ? (
                            <div className="mt-1 px-1.5 py-1 rounded-lg bg-[rgba(var(--accent-rgb),0.12)] border border-[rgba(var(--ink-rgb),0.24)] text-[10.5px] leading-snug text-[var(--ink)] line-clamp-2">
                              {m.ai_reason}
                            </div>
                          ) : null}
                          {!!m.match_reasons?.length && (
                            <div className="mt-1 text-[10.5px] leading-relaxed text-[var(--text-dim)] line-clamp-2">
                              {m.match_reasons.join(' · ')}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  ) : !resultIsSpoken && !resultScopeHasFilm ? (
                    <div className="py-10 text-center space-y-2">
                      <div className="text-sm text-white">
                        {entityHits.length > 0 ? '当前搜索范围未包含影片' : '当前所选范围内没有找到匹配项'}
                      </div>
                      <div className="text-xs text-[var(--text-dim)]">
                        {entityHits.length > 0
                          ? '可点击上方直达实体查看，或调整搜索范围包含「影片」'
                          : '可更换关键词，或调整搜索范围后再试'}
                      </div>
                    </div>
                  ) : enrichingSmart ? (
                    <div className="py-10 text-center space-y-2" role="status">
                      <div className="text-sm text-[var(--text-primary)]">片名和编号暂无匹配，正在查找剧情与剧照…</div>
                      <div className="text-xs text-[var(--text-dim)]">可继续修改搜索词或点击上方直达实体</div>
                    </div>
                  ) : (
                    <div className="py-10 text-center space-y-2">
                      <div className="text-sm text-white">
                        {resultUsedAi
                          ? 'AI 也没有找到完全匹配的影片'
                          : resultIsSpoken
                            ? '没有找到符合描述的影片'
                            : '没有找到完全匹配的影片'}
                      </div>
                      <div className="text-xs text-[var(--text-dim)]">
                        {chips.length > 0
                          ? '可以点掉上方的某一个条件再找'
                          : resultUsedAi
                            ? '可以换种更简短的描述，或关闭魔法棒改用关键词 /「高级筛选」'
                            : resultIsSpoken
                              ? (canAiSearch
                                ? '可以换种说法，或点亮魔法棒用 AI 搜索试试'
                                : '可以换种说法，或改用「高级筛选」精确组合条件')
                              : '可以尝试更换关键词，或改用「高级筛选」精确组合条件'}
                      </div>
                      {canQuickAddCurrentQuery ? (
                        <div className="pt-2">
                          <PrimaryCta
                            size="sm"
                            disabled={quickAddBusy}
                            onClick={() => void handleQuickAddNumber(query)}
                          >
                            <Plus className="w-3.5 h-3.5" />
                            {quickAddBusy ? '正在建档刮削…' : `库内暂无「${query.trim().toUpperCase()}」· 一键刮削入库`}
                          </PrimaryCta>
                        </div>
                      ) : null}
                      {!canAiSearch && !resultIsSpoken && resultScopeHasFilm ? (
                        <div className="pt-1">
                          <button
                            type="button"
                            disabled={loading}
                            onClick={() => {
                              setWandOn(true);
                              void executeSearch(query, 'spoken', [], 0);
                            }}
                            className="inline-flex items-center gap-1.5 text-xs text-[var(--ink)] hover:underline cursor-pointer disabled:opacity-40"
                          >
                            <WandSparkles className="w-3.5 h-3.5" /> 试试本地搜剧情与剧照
                          </button>
                        </div>
                      ) : null}
                    </div>
                  )}

                  {!offset && smartExtras.length > 0 ? (
                    <div className="pt-4 mt-4 border-t border-white/[0.06] space-y-2.5">
                      <div className="text-xs font-semibold text-[var(--text-dim)]">
                        剧情与剧照补充命中（{smartExtras.length}）
                      </div>
                      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3.5">
                        {smartExtras.map((m) => (
                          <div
                            key={`extra-${m.id}`}
                            onClick={() => {
                              navigate(`/item/${m.id}`);
                            }}
                            className="glass-card p-2 cursor-pointer group"
                          >
                            <div className="text-xs font-bold text-[var(--ink)] tabular-nums">{m.number}</div>
                            <div className="text-xs text-[var(--text-primary)] line-clamp-1">{m.title}</div>
                            {!!m.match_reasons?.length && (
                              <div className="mt-1 text-[10.5px] leading-relaxed text-[var(--text-dim)] line-clamp-2">
                                {m.match_reasons.join(' · ')}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : null}

                  {total < 2 && fewResultsAction}
                </>
              ) : effectiveTab === 'stills' ? (
                result.stills.length > 0 ? (
                  <div className="columns-2 sm:columns-3 gap-3 space-y-3">
                    {result.stills.map((s, idx) => (
                      <div
                        key={`${s.url}-${idx}`}
                        onClick={() => {
                          if (s.metadata_id > 0) {
                            navigate(`/item/${s.metadata_id}`);
                          }
                        }}
                        className="break-inside-avoid rounded-xl overflow-hidden border border-[var(--stroke)] cursor-pointer hover:border-[var(--ink)] transition-colors"
                      >
                        <img src={transport.resolveMediaUrl(s.url)} alt={s.number || ''} className="w-full block" />
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="py-12 text-center text-xs text-[var(--text-dim)]">当前查询暂无命中剧照</div>
                )
              ) : scenes.length > 0 ? (
                <div className="space-y-2.5">
                  {scenes.map((sc, idx) => (
                    <div
                      key={`${sc.metadata_id}-${sc.start_ms}-${idx}`}
                      onClick={() => {
                        void jumpChapter(sc.metadata_id, sc.start_ms);
                      }}
                      className="glass-card p-3 flex items-center gap-4 cursor-pointer"
                    >
                      <img
                        src={transport.resolveMediaUrl(sc.thumb || sc.poster)}
                        alt={sc.number}
                        className="w-32 aspect-video rounded-lg object-cover shrink-0 bg-black/50"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold text-[var(--ink)] tabular-nums">{sc.number}</span>
                          <span className="px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)] text-[10px] font-semibold tabular-nums">
                            {formatMs(sc.start_ms)}
                          </span>
                          <span className="text-xs font-semibold text-white truncate">{sc.chapter_title || sc.title}</span>
                        </div>
                        {sc.quote_text ? (
                          <p className="text-xs text-[var(--gold)] mt-1 line-clamp-1">{sc.quote_text}</p>
                        ) : null}
                        <p className="text-[11px] text-[var(--text-dim)] mt-0.5 line-clamp-1">{sc.title}</p>
                      </div>
                      <Play className="w-4 h-4 text-[var(--ink)] shrink-0" />
                    </div>
                  ))}
                </div>
              ) : (
                <div className="py-12 text-center text-xs text-[var(--text-dim)]">
                  {expCap?.can_configure
                    ? '当前查询暂无命中剧情桥段（可在管理工作台配置并开启剧情拆解）'
                    : '当前查询暂无命中剧情桥段'}
                </div>
              )}
            </div>
          )}
        </div>

        {/* 角落极克制「交给我的 AI 助手 ↗」外置 Harness 交接栏 */}
        <div className="px-4 sm:px-5 py-2.5 border-t border-[var(--stroke)] bg-black/30 flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <span className="text-[var(--text-faint)]">
            {wandOn
              ? (aiOn ? 'AI 搜索已开启 · 提交时才使用 AI' : '按描述在本地查找')
              : result && mode === 'spoken'
                ? '当前为本地按描述找结果 · 不调用 AI'
                : '点「搜索」查看全部结果'}
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            {harnessMenuOpen ? (
              <>
                <select
                  value={harnessCfg.preset}
                  onChange={(e) => {
                    const next: ExternalHarnessConfig = {
                      ...harnessCfg,
                      preset: e.target.value as ExternalHarnessId,
                    };
                    setHarnessCfg(next);
                    saveExternalHarnessConfig(next);
                  }}
                  className="px-2 py-1 rounded-lg bg-white/10 border border-[var(--stroke)] text-[11px] text-white focus:outline-none"
                >
                  {EXTERNAL_HARNESS_OPTIONS.map((opt) => (
                    <option key={opt.id} value={opt.id} className="bg-[var(--bg-raised)]">
                      {opt.label}
                    </option>
                  ))}
                </select>
                {harnessCfg.preset === 'custom' ? (
                  <input
                    value={harnessCfg.customUri}
                    onChange={(e) => {
                      const next = { ...harnessCfg, customUri: e.target.value };
                      setHarnessCfg(next);
                      saveExternalHarnessConfig(next);
                    }}
                    placeholder="如 myapp://"
                    className="w-28 px-2 py-1 rounded-lg bg-white/10 border border-[var(--stroke)] text-[11px] text-white focus:outline-none"
                  />
                ) : null}
                <button
                  type="button"
                  onClick={async () => {
                    const res = await handoffToExternalHarness(
                      {
                        title: query.trim() ? `检索与片库协助：${query.trim()}` : '片库整理与协助',
                        route: typeof window !== 'undefined' ? window.location.pathname + window.location.search : '',
                        query: query.trim(),
                      },
                      harnessCfg,
                    );
                    if (res.launched) {
                      pushToast(`已复制脱敏上下文并唤起 ${res.label}`, 'accent');
                    } else if (res.copied) {
                      pushToast('已复制脱敏上下文提示词，粘贴到你的 AI 助手即可继续', 'accent');
                    } else {
                      pushToast('复制失败，请检查浏览器剪贴板权限', 'danger');
                    }
                  }}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-white/[0.08] hover:bg-white/[0.14] border border-[var(--stroke)] text-[var(--ink)] font-medium transition-colors cursor-pointer"
                >
                  <Sparkles className="w-3 h-3" /> 复制 / 唤起 ↗
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={() => setHarnessMenuOpen(true)}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-[var(--text-faint)] hover:text-white transition-colors cursor-pointer"
              >
                <Sparkles className="w-3 h-3" /> 交给外部 AI 助手
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

/* =========================================================================
 * Eagle 空格键 QuickLook 悬浮预览（支持 ← / → 连翻，Space 秒关不丢滚动位置）
 * ========================================================================= */
const QuickLookModal: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { quickLookItem, quickLookList, closeQuickLook, stepQuickLook, pushToast, cardTitleFields } = useApp();

  const { data: detail } = useQuery({
    queryKey: ['item', quickLookItem?.id],
    queryFn: () => fetchItemDetail(quickLookItem!.id),
    enabled: Boolean(quickLookItem),
  });

  const { data: chapters } = useQuery({
    queryKey: ['chapters', quickLookItem?.id],
    queryFn: () => fetchChapters(quickLookItem!.id),
    enabled: Boolean(quickLookItem),
  });

  const { data: expCap } = useExperienceCapabilities(quickLookItem?.id, {
    enabled: Boolean(quickLookItem),
  });

  const jumpChapter = useChapterJump(String(quickLookItem?.id));
  const tonight = useTonight();
  if (!quickLookItem) return null;

  const merged = detail ?? quickLookItem;
  const findSource = merged.source_count === 0 || merged.is_online === false;
  const canShowStory = Boolean(merged.has_story || expCap.cached_story_styles.length > 0 || expCap.story);
  const imgUrl = transport.resolveMediaUrl(merged.fanart || merged.poster);
  const idx = quickLookList.findIndex((x) => x.id === quickLookItem.id);

  return (
    <div
      className="fixed inset-0 z-50 bg-black/78 backdrop-blur-md flex items-center justify-center p-4 md:p-8"
      onClick={closeQuickLook}
    >
      <div
        className="relative w-full max-w-4xl rounded-3xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] edge-light overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <AmbientBackdrop dominant={merged.palette?.dominant} secondary={merged.palette?.secondary} className="!absolute" />

        {/* 左右翻页 */}
        {quickLookList.length > 1 ? (
          <>
            <button
              type="button"
              aria-label="上一部"
              title="上一部 (←)"
              onClick={() => stepQuickLook(-1)}
              className="absolute left-3 top-1/2 -translate-y-1/2 z-20 w-9 h-9 rounded-full glass-capsule flex items-center justify-center cursor-pointer"
            >
              <ChevronLeft className="w-5 h-5" />
            </button>
            <button
              type="button"
              aria-label="下一部"
              title="下一部 (→)"
              onClick={() => stepQuickLook(1)}
              className="absolute right-3 top-1/2 -translate-y-1/2 z-20 w-9 h-9 rounded-full glass-capsule flex items-center justify-center cursor-pointer"
            >
              <ChevronRight className="w-5 h-5" />
            </button>
          </>
        ) : null}

        <div className="relative z-10 grid md:grid-cols-12">
          {/* 左侧大图 */}
          <div className="md:col-span-7 relative bg-black/50 min-h-[280px] max-h-[520px]">
            <img src={imgUrl} alt={merged.title} className="w-full h-full object-cover" />
            <div className="absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-[var(--bg-raised)] via-black/40 to-transparent" />
            <div className="absolute top-3 left-3 flex items-center gap-2">
              <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-black/65 backdrop-blur-md text-white border border-white/15">
                快速预览 · {idx >= 0 ? `${idx + 1}/${quickLookList.length}` : '当前影片'}
              </span>
            </div>
          </div>

          {/* 右侧元数据 + AI 章节快览 */}
          <div className="md:col-span-5 p-6 flex flex-col justify-between gap-4 max-h-[520px] overflow-y-auto">
            <div className="space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-xs font-bold tracking-wider text-[var(--ink)] tabular-nums">
                    {merged.number}
                  </div>
                  <h3 className="text-base font-bold text-white leading-snug mt-0.5">
                    {formatDisplayTitle(merged, cardTitleFields)}
                  </h3>
                </div>
                <button
                  type="button"
                  onClick={closeQuickLook}
                  className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <MarkBadges
                  marks={merged.marks}
                  hasChapters={Boolean(merged.has_chapters)}
                  isOffline={merged.is_online === false}
                  size="sm"
                />
                {merged.score ? (
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-white/10 text-[var(--gold)]">
                    <Star className="w-3 h-3 fill-current" /> {merged.score.toFixed(1)}
                  </span>
                ) : null}
              </div>

              {merged.plot ? (
                <p className="text-xs text-[var(--text-dim)] leading-relaxed line-clamp-4">{merged.plot}</p>
              ) : null}

              {chapters && chapters.chapters.length > 0 ? (
                <div className="space-y-1.5 pt-1">
                  <div className="text-[11px] font-semibold text-[var(--ink)] flex items-center gap-1">
                    <Sparkles className="w-3 h-3" /> AI 剧情章节（点击直达跳秒）
                  </div>
                  <div className="space-y-1">
                    {chapters.chapters.slice(0, 4).map((ch) => (
                      <button
                        key={ch.idx}
                        type="button"
                        onClick={() => {
                          void jumpChapter(merged.id, ch.start_ms, closeQuickLook);
                        }}
                        className="w-full px-2.5 py-1.5 rounded-xl bg-white/[0.05] hover:bg-white/[0.10] flex items-center justify-between gap-2 text-left text-xs cursor-pointer"
                      >
                        <span className="truncate text-white/90">{ch.title}</span>
                        <span className="text-[10px] text-[var(--ink)] tabular-nums shrink-0">
                          {formatMs(ch.start_ms)}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-[var(--stroke)]">
              <PrimaryCta
                size="sm"
                onClick={() => {
                  closeQuickLook();
                  navigate(findSource ? `/item/${merged.id}?tab=files` : `/play/${merged.id}`);
                }}
              >
                {findSource ? '找片源' : <><Play className="w-3.5 h-3.5 fill-current" /> 立即播放</>}
              </PrimaryCta>
              <GlassCapsule
                size="sm"
                onClick={() => {
                  closeQuickLook();
                  navigate(`/item/${merged.id}`);
                }}
              >
                详情页
              </GlassCapsule>
              {canShowStory ? (
                <GlassCapsule
                  size="sm"
                  onClick={() => {
                    closeQuickLook();
                    navigate(`/story/${merged.id}`);
                  }}
                >
                  <BookOpen className="w-3.5 h-3.5" /> 故事
                </GlassCapsule>
              ) : null}
              <GlassCapsule
                size="sm"
                active={Boolean(merged.favorite)}
                title={merged.favorite ? '取消收藏' : '加入收藏'}
                aria-label={merged.favorite ? '取消收藏' : '加入收藏'}
                onClick={async () => {
                  try {
                    await toggleFavorite(merged.id, !merged.favorite);
                    pushToast(merged.favorite ? '已取消收藏' : '已加入收藏 ♥', 'accent');
                    void qc.invalidateQueries();
                  } catch (err) {
                    pushToast(err instanceof Error ? err.message : '收藏更新失败，请稍后重试', 'danger');
                  }
                }}
              >
                <Heart className="w-3.5 h-3.5" />
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                active={tonight.has(merged.id)}
                title={tonight.has(merged.id) ? '移出今晚候选' : '加入今晚候选'}
                disabled={!tonight.available}
                onClick={() => tonight.toggle(merged.id)}
              >
                <TonightIcon className="size-3.5" />
              </GlassCapsule>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

/* =========================================================================
 * Stash T 键快捷归类 / 清单打标浮层
 * ========================================================================= */
const QuickTagModal: React.FC = () => {
  const qc = useQueryClient();
  const { tagModalItem, closeTagModal, pushToast } = useApp();
  const [selected, setSelected] = useState<number[]>([]);
  const [previous, setPrevious] = useState<number[] | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [saving, setSaving] = useState(false);
  const session = useRef(0);
  const [newName, setNewName] = useState('');

  const { data: collections = [], refetch } = useQuery({
    queryKey: ['collections'],
    queryFn: fetchCollections,
    enabled: Boolean(tagModalItem),
  });

  useEffect(() => {
    setPrevious(null);
    setSelected([]);
    setNewName('');
    setSaving(false);
    setUnavailable(false);
    if (!tagModalItem) return;
    const generation = ++session.current;
    const controller = new AbortController();
    const load = async () => {
      try {
        const { ids } = transport.isDemoMode()
          ? { ids: tagModalItem.collection_ids ?? [] }
          : await transport.request<{ ids: number[] }>(`/api/user/collections/of/${tagModalItem.id}`, { signal: controller.signal });
        if (!Array.isArray(ids)) throw new Error('missing collection selection');
        if (generation === session.current) { setPrevious(ids); setSelected(ids); }
      } catch {
        if (generation === session.current) setUnavailable(true);
      }
    };
    void load();
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeTagModal();
      }
    };
    window.addEventListener('keydown', onEsc);
    return () => {
      ++session.current;
      controller.abort();
      window.removeEventListener('keydown', onEsc);
    };
  }, [tagModalItem, closeTagModal]);

  if (!tagModalItem) return null;

  const toggleId = (id: number) =>
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  return (
    <div
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4"
      onClick={closeTagModal}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="归类到收藏夹"
        className="w-full max-w-md rounded-3xl glass-bar edge-light p-6 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <div>
            <div className="text-xs font-bold text-[var(--ink)]">{tagModalItem.number}</div>
            <h3 className="text-base font-bold text-white">归类到收藏夹</h3>
          </div>
          <button type="button" onClick={closeTagModal} className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-1.5 max-h-60 overflow-y-auto">
          {!previous && <p role="status" className="text-xs text-[var(--text-dim)]">
            {unavailable ? '没有读到原来的归类。请检查连接后重新打开，原清单不会改变。' : '正在读取已有清单…'}
          </p>}
          {previous && collections.map((c) => {
            const on = selected.includes(c.id);
            return (
              <button
                key={c.id}
                type="button"
                aria-pressed={on}
                disabled={saving}
                onClick={() => toggleId(c.id)}
                className={[
                  'w-full px-3.5 py-2.5 rounded-2xl flex items-center justify-between text-sm transition-colors cursor-pointer',
                  on
                    ? 'bg-[rgba(var(--accent-rgb),0.22)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.45)]'
                    : 'bg-white/[0.05] text-white/90 border border-transparent hover:bg-white/[0.09]',
                ].join(' ')}
              >
                <span>{c.name}</span>
                {on ? <Check className="w-4 h-4" /> : null}
              </button>
            );
          })}
        </div>

        <div className="flex gap-2">
          <input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="新建清单名称…"
            className="flex-1 px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-xs text-white focus:outline-none focus:border-[var(--ink)]"
          />
          <GlassCapsule
            size="sm"
            onClick={async () => {
              if (!newName.trim() || saving) return;
              const generation = session.current;
              try {
                const trimmed = newName.trim();
                await createCollection(trimmed);
                if (generation !== session.current) return;
                setNewName('');
                const refreshed = await refetch();
                const createdId = refreshed.data?.find((c) => c.name === trimmed)?.id;
                if (createdId) {
                  setSelected((prev) => (prev.includes(createdId) ? prev : [...prev, createdId]));
                }
              } catch {
                if (generation === session.current) pushToast('未能新建清单，请检查名称或连接后重试。', 'danger');
              }
            }}
          >
            <Plus className="w-3.5 h-3.5" /> 新建
          </GlassCapsule>
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <GlassCapsule size="sm" onClick={closeTagModal}>
            取消
          </GlassCapsule>
          <PrimaryCta
            size="sm"
            disabled={!previous || saving}
            onClick={async () => {
              if (!previous || saving) return;
              const generation = session.current;
              setSaving(true);
              try {
                await setItemCollections(tagModalItem.id, selected, previous);
                if (generation !== session.current) return;
                pushToast(`${tagModalItem.number} 清单已更新`, 'accent');
                void qc.invalidateQueries();
                closeTagModal();
              } catch {
                if (generation === session.current) pushToast('归类没有保存，请检查连接后重试。', 'danger');
              } finally {
                if (generation === session.current) setSaving(false);
              }
            }}
          >
            保存归类
          </PrimaryCta>
        </div>
      </div>
    </div>
  );
};

/* =========================================================================
 * AVera 登录门户（Emby 级极简两步流程 · 零工程黑话）
 * - Web：直达成员头像选人登录（可选手机扫码 / 手动输入隐藏账号）
 * - Desktop：未连服时先「选择服务器」（自动发现点选即下一步），连服后直达「成员头像登录」
 * ========================================================================= */
const ConnectServerModal: React.FC = () => {
  const {
    connectModalOpen,
    closeConnectModal,
    transportCfg,
    setupRequired,
    connectServer,
    loginWithPassword,
    setupInitialAdmin,
    completeQrLogin,
    enterDemoMode,
    connectionError,
    connecting,
    connected,
  } = useApp();

  const isDesktop = isTauriRuntime();
  const serverEnv = useServerEnvironment();
  const [step, setStep] = useState<'login' | 'server' | 'qr'>('login');
  const [username, setUsername] = useState('admin');
  const [password, setPassword] = useState('');
  const [serverBase, setServerBase] = useState(
    transportCfg.serverBase && transportCfg.serverBase !== '.'
      ? transportCfg.serverBase
      : 'http://127.0.0.1:8780',
  );
  const [wanBase, setWanBase] = useState(transportCfg.wanBase || '');
  const [serverId, setServerId] = useState(transportCfg.serverId || '');
  const [activeServerName, setActiveServerName] = useState('');
  const [manualAddrOpen, setManualAddrOpen] = useState(false);
  const [wanFieldOpen, setWanFieldOpen] = useState(Boolean(transportCfg.wanBase));
  const [pickingServerId, setPickingServerId] = useState('');

  const [lanServers, setLanServers] = useState<DiscoveredServer[]>([]);
  const [scanningLan, setScanningLan] = useState(false);
  const [lanScannedOnce, setLanScannedOnce] = useState(false);

  // Emby 级成员头像选择器状态
  const [publicUsers, setPublicUsers] = useState<PublicLoginUser[]>([]);
  const [publicUsersHiddenReason, setPublicUsersHiddenReason] = useState('');
  const [loadingUsers, setLoadingUsers] = useState(false);
  const [manualUserInput, setManualUserInput] = useState(false);
  const passwordInputRef = useRef<HTMLInputElement | null>(null);
  const usernameInputRef = useRef<HTMLInputElement | null>(null);
  const publicUsersReqIdRef = useRef(0);
  const loginInputDirtyRef = useRef(false);
  const markManualInput = (forceManual: boolean) => {
    loginInputDirtyRef.current = true;
    if (forceManual) setManualUserInput(true);
  };
  const resetLoginSession = useCallback((switchingServer = false) => {
    publicUsersReqIdRef.current += 1;
    loginInputDirtyRef.current = false;
    setPublicUsers((prev) => (prev.length ? [] : prev));
    setPublicUsersHiddenReason('');
    setLoadingUsers(false);
    setManualUserInput(false);
    if (switchingServer) setUsername('admin');
    setPassword('');
  }, []);
  const [qrCode, setQrCode] = useState('');
  const [qrStatus, setQrStatus] = useState<'idle' | 'pending' | 'approved' | 'expired' | 'error'>('idle');
  const [qrMsg, setQrMsg] = useState('');

  const loadPublicUsers = useCallback(async () => {
    const reqId = ++publicUsersReqIdRef.current;
    if (setupRequired || transport.isDemoMode()) {
      setPublicUsers([]);
      setPublicUsersHiddenReason('');
      setLoadingUsers(false);
      return;
    }
    setLoadingUsers(true);
    try {
      const res = await fetchPublicUsers();
      if (reqId !== publicUsersReqIdRef.current) return;
      // Password managers can populate the native fields without firing input.
      // Reconcile only the current form, before React replaces it with member cards.
      const account = usernameInputRef.current;
      const pass = passwordInputRef.current;
      if (account && (account.value !== account.defaultValue || pass?.value)) {
        loginInputDirtyRef.current = true;
        setUsername(account.value);
        if (pass) setPassword(pass.value);
        setManualUserInput(true);
      }
      setPublicUsers(res.items);
      setPublicUsersHiddenReason(res.hidden_reason);
      if (res.items.length === 0) {
        setManualUserInput(true);
      } else if (!loginInputDirtyRef.current) {
        setManualUserInput(false);
        setUsername((prev) =>
          res.items.some((u) => u.username === prev) ? prev : res.items[0].username,
        );
      }
    } catch {
      if (reqId !== publicUsersReqIdRef.current) return;
      setPublicUsers([]);
      setPublicUsersHiddenReason('');
    } finally {
      if (reqId === publicUsersReqIdRef.current) setLoadingUsers(false);
    }
  }, [setupRequired]);

  const runLanScan = useCallback(async (forceSubnet = false) => {
    setScanningLan(true);
    try {
      const found = await transport.discoverLanServers(forceSubnet);
      setLanServers(found);
      setLanScannedOnce(true);
      if (found.length === 0) {
        setManualAddrOpen(true);
      }
      const matched = found.find(
        (s) =>
          (serverId && s.server_id === serverId) ||
          s.url.replace(/\/+$/, '') === serverBase.replace(/\/+$/, ''),
      );
      if (matched?.server_name) setActiveServerName(matched.server_name);
    } catch {
      setLanScannedOnce(true);
      setManualAddrOpen(true);
    } finally {
      setScanningLan(false);
    }
  }, [serverBase, serverId]);

  useEffect(() => {
    const cleanBase =
      transportCfg.serverBase && transportCfg.serverBase !== '.'
        ? transportCfg.serverBase
        : 'http://127.0.0.1:8780';
    setServerBase(cleanBase);
    setWanBase(transportCfg.wanBase || '');
    setServerId(transportCfg.serverId || '');
    if (transportCfg.wanBase) setWanFieldOpen(true);
  }, [transportCfg]);

  useEffect(() => {
    resetLoginSession();
    if (!connectModalOpen) return;
    if (isDesktop) {
      void runLanScan(false);
      // 桌面端连不上服务器时自动进入「选择服务器」步骤，否则直达「登录账号」
      if (!connected && !setupRequired && connectionError) {
        setStep('server');
      } else {
        setStep('login');
      }
    } else {
      setStep('login');
    }
    if (!setupRequired) {
      void loadPublicUsers();
    }
    return () => { publicUsersReqIdRef.current += 1; };
  }, [connectModalOpen, isDesktop, setupRequired, loadPublicUsers, resetLoginSession]);

  const selectDiscoveredServer = async (srv: DiscoveredServer) => {
    if (pickingServerId) return;
    setPickingServerId(srv.server_id);
    try {
      // 严格遵守红线：点选局域网服务器绝不覆写用户手填的外网地址
      const nextWan = wanBase.trim() || srv.wan_url || '';
      setServerBase(srv.url);
      setServerId(srv.server_id);
      setActiveServerName(srv.server_name);
      if (!wanBase.trim() && srv.wan_url) setWanBase(srv.wan_url);
      transport.setConfig({
        mode: 'direct',
        serverBase: srv.url,
        wanBase: nextWan,
        serverId: srv.server_id,
      });
      resetLoginSession(true);
      const pending = publicUsersReqIdRef.current;
      const ok = await connectServer({
        mode: 'direct',
        serverBase: srv.url,
        wanBase: nextWan,
        serverId: srv.server_id,
      });
      if (!ok && pending === publicUsersReqIdRef.current) {
        setStep('login');
        void loadPublicUsers();
      }
    } finally {
      setPickingServerId('');
    }
  };

  const handleManualServerConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = serverBase.trim() || 'http://127.0.0.1:8780';
    const nextWan = wanBase.trim();
    setActiveServerName('');
    transport.setConfig({
      mode: 'direct',
      serverBase: cleaned,
      wanBase: nextWan,
      serverId: '',
    });
    resetLoginSession(true);
    const pending = publicUsersReqIdRef.current;
    const ok = await connectServer({
      mode: 'direct',
      serverBase: cleaned,
      wanBase: nextWan,
      serverId: '',
    });
    if (!ok && pending === publicUsersReqIdRef.current) {
      setStep('login');
      void loadPublicUsers();
    }
  };

  const startQrSession = async () => {
    setQrStatus('pending');
    setQrMsg('在手机端 AVera 扫码或输入上方 6 位短码即可登录');
    try {
      const res = await transport.createQrLogin();
      setQrCode(res.code || '');
    } catch (e) {
      setQrStatus('error');
      setQrMsg(e instanceof Error ? e.message : '暂时无法生成配对码，请检查服务器连接');
    }
  };

  useEffect(() => {
    if (!connectModalOpen || step !== 'qr') return;
    if (!qrCode) {
      void startQrSession();
      return;
    }
    let cancelled = false;
    const timer = window.setInterval(async () => {
      if (cancelled) return;
      try {
        const res = await transport.pollQrLogin(qrCode);
        if (cancelled) return;
        if (res.status === 'approved') {
          setQrStatus('approved');
          setQrMsg('手机端已确认，正在进入 AVera…');
          window.clearInterval(timer);
          await completeQrLogin(res.bearer_token || res.token);
        } else if (res.status === 'expired') {
          setQrStatus('expired');
          setQrMsg('配对码已过期，点下方按钮重新获取');
          window.clearInterval(timer);
        }
      } catch {
        // ignore transient poll errors
      }
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [connectModalOpen, step, qrCode, completeQrLogin]);

  if (!connectModalOpen) return null;

  const handlePasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || password.length < 6) return;
    if (isDesktop) {
      transport.setConfig({
        mode: 'direct',
        serverBase: serverBase.trim() || 'http://127.0.0.1:8780',
        wanBase: wanBase.trim(),
        serverId: serverId || undefined,
      });
    } else {
      transport.setConfig({ mode: 'proxy', serverBase: '.', wanBase: '', serverId: '' });
    }
    if (setupRequired) {
      await setupInitialAdmin(username.trim(), password);
    } else {
      await loginWithPassword(username.trim(), password);
    }
    setPassword('');
  };

  const selectedPublicUser = publicUsers.find((u) => u.username === username);
  const showAvatarPicker = !setupRequired && publicUsers.length > 0 && !manualUserInput;

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-md flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="登录与连接服务"
        data-testid="avera-login-modal"
        className="w-full max-w-[440px] rounded-3xl glass-bar edge-light p-6 sm:p-7 space-y-5 shadow-[0_28px_80px_rgba(0,0,0,0.75)]"
      >
        {/* 顶部品牌区：干净清爽，只有关闭按钮（已登录时）或返回上一步 */}
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <img
              src={isDesktop ? './app-icon.png' : './logo.png'}
              onError={(e) => {
                (e.currentTarget as HTMLImageElement).src = './app-icon.png';
              }}
              alt="AVera"
              className="w-11 h-11 rounded-2xl shadow-lg shrink-0"
            />
            <div>
              <h3 className="text-lg font-bold text-white leading-tight">
                {step === 'server'
                  ? '选择服务器'
                  : step === 'qr'
                    ? '手机扫码登录'
                    : setupRequired
                      ? '创建管理员账号'
                      : '欢迎回到 AVera'}
              </h3>
              <p className="text-xs text-[var(--text-dim)] mt-0.5">
                {step === 'server'
                  ? '点一下局域网中的服务器，或手动输入地址'
                  : step === 'qr'
                    ? '用已登录的手机端确认授权，免输密码'
                    : setupRequired
                      ? '首次使用，设置管理员用户名与密码'
                      : showAvatarPicker
                        ? '点选你的头像并输入密码即可进入'
                        : '输入你的账号与密码进入影音库'}
              </p>
            </div>
          </div>
          {connected ? (
            <button
              type="button"
              onClick={closeConnectModal}
              aria-label="关闭"
              className="p-1.5 rounded-full text-[var(--text-dim)] hover:text-white hover:bg-white/10 cursor-pointer transition-colors"
            >
              <X className="w-4 h-4" />
            </button>
          ) : null}
        </div>

        {/* =================================================================
         * Step 1：桌面端「选择服务器」（零术语，点选即连并自动进入登录）
         * ================================================================= */}
        {step === 'server' ? (
          <div className="space-y-4 text-xs" data-testid="login-step-server">
            {/* 自动发现的局域网服务器列表 */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold text-[var(--text-dim)] flex items-center gap-1.5">
                  <Wifi className={`w-3.5 h-3.5 text-[var(--ink)] ${scanningLan ? 'animate-pulse' : ''}`} />
                  {scanningLan ? '正在查找局域网中的服务器…' : '局域网中的服务器'}
                </span>
                <button
                  type="button"
                  disabled={scanningLan}
                  onClick={() => void runLanScan(false)}
                  className="text-[11px] text-[var(--ink)] hover:underline inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
                >
                  <RefreshCw className={`w-3 h-3 ${scanningLan ? 'animate-spin' : ''}`} /> 重新查找
                </button>
              </div>

              {lanServers.length > 0 ? (
                <div className="space-y-2 max-h-48 overflow-y-auto pr-0.5">
                  {lanServers.map((srv) => {
                    const isCurrent = serverBase.replace(/\/+$/, '') === srv.url.replace(/\/+$/, '');
                    const isPicking = pickingServerId === srv.server_id;
                    return (
                      <button
                        key={srv.server_id}
                        type="button"
                        disabled={Boolean(pickingServerId)}
                        onClick={() => void selectDiscoveredServer(srv)}
                        className={[
                          'w-full p-3.5 rounded-2xl border text-left flex items-center justify-between gap-3 transition-all cursor-pointer group disabled:opacity-60',
                          isCurrent
                            ? 'bg-[rgba(var(--accent-rgb),0.16)] border-[rgba(var(--ink-rgb),0.6)]'
                            : 'bg-white/[0.04] border-white/10 hover:bg-white/[0.08] hover:border-white/20',
                        ].join(' ')}
                      >
                        <div className="flex items-center gap-3 min-w-0">
                          <span className="w-9 h-9 rounded-xl bg-[var(--soft)] text-[var(--ink)] flex items-center justify-center shrink-0">
                            <Server className="w-4 h-4" />
                          </span>
                          <div className="min-w-0">
                            <div className="font-bold text-sm text-white truncate">{srv.server_name}</div>
                            <div className="text-[11px] text-[var(--text-dim)] font-mono truncate mt-0.5">{srv.url}</div>
                          </div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          {isPicking ? (
                            <span className="inline-flex items-center gap-1 text-[11px] text-[var(--ink)]">
                              <RefreshCw className="w-3.5 h-3.5 animate-spin" /> 连接中…
                            </span>
                          ) : (
                            <>
                              <span className="inline-flex items-center gap-1 text-[11px] text-emerald-300 tabular-nums">
                                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                                {srv.latency_ms}ms
                              </span>
                              <ArrowRight className="w-4 h-4 text-white/50 group-hover:text-white group-hover:translate-x-0.5 transition-all" />
                            </>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] text-center space-y-2">
                  <div className="text-[var(--text-dim)]">
                    {scanningLan
                      ? '正在搜索同一网络下的 AVera 服务器…'
                      : lanScannedOnce
                        ? '暂未自动发现服务器'
                        : '点击上方重新查找'}
                  </div>
                  {isDesktop && !scanningLan ? (
                    <button
                      type="button"
                      onClick={() => void runLanScan(true)}
                      className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      没找到？扩大范围再搜一次
                    </button>
                  ) : null}
                </div>
              )}

              {isDesktop && lanServers.length > 0 && !scanningLan ? (
                <div className="text-right">
                  <button
                    type="button"
                    onClick={() => void runLanScan(true)}
                    className="text-[11px] text-[var(--text-faint)] hover:text-white cursor-pointer"
                  >
                    不是这台？扩大范围查找
                  </button>
                </div>
              ) : null}
            </div>

            {/* 手动输入服务器地址（默认折叠，搜不到时自动展开） */}
            <div className="pt-2 border-t border-[var(--stroke)] space-y-3">
              <button
                type="button"
                onClick={() => setManualAddrOpen((v) => !v)}
                className="w-full flex items-center justify-between text-xs font-medium text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <span>手动输入服务器地址</span>
                <span className="text-[11px] text-[var(--ink)]">{manualAddrOpen ? '收起' : '展开'}</span>
              </button>

              {manualAddrOpen ? (
                <form onSubmit={(e) => void handleManualServerConnect(e)} className="space-y-3">
                  <div>
                    <label className="block text-[11px] text-[var(--text-dim)] mb-1">服务器地址</label>
                    <input
                      value={serverBase}
                      onChange={(e) => setServerBase(e.target.value)}
                      placeholder="例如 http://192.168.1.10:8780"
                      className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--ink)]"
                    />
                  </div>

                  {wanFieldOpen ? (
                    <div>
                      <label className="block text-[11px] text-[var(--text-dim)] mb-1">
                        外网备用地址（可选，出门在外自动切换）
                      </label>
                      <input
                        value={wanBase}
                        onChange={(e) => setWanBase(e.target.value)}
                        placeholder="https://avera.example.com"
                        className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--ink)]"
                      />
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setWanFieldOpen(true)}
                      className="text-[11px] text-[var(--text-faint)] hover:text-[var(--ink)] cursor-pointer"
                    >
                      + 添加外网备用地址（出门在外也能自动连回家）
                    </button>
                  )}

                  <PrimaryCta size="md" type="submit" disabled={connecting} className="w-full justify-center">
                    {connecting ? '正在连接…' : '连接服务器'}
                  </PrimaryCta>
                </form>
              ) : null}
            </div>

            <div className="flex items-center justify-between pt-2 border-t border-[var(--stroke)] text-[11px]">
              <button
                type="button"
                onClick={() => setStep('login')}
                className="text-[var(--text-dim)] hover:text-white inline-flex items-center gap-1 cursor-pointer"
              >
                <ArrowLeft className="w-3.5 h-3.5" /> 返回登录
              </button>
              <button
                type="button"
                onClick={enterDemoMode}
                className="text-[var(--text-faint)] hover:text-white cursor-pointer"
              >
                先离线预览界面
              </button>
            </div>
          </div>
        ) : step === 'qr' ? (
          /* =================================================================
           * Step 3：手机扫码 / 6位短码登录
           * ================================================================= */
          <div className="space-y-5 text-center py-1" data-testid="login-step-qr">
            <div className="p-6 rounded-2xl bg-white/[0.04] border border-[var(--stroke-hi)] flex flex-col items-center gap-3">
              <div className="text-[11px] font-semibold tracking-wider text-[var(--ink)] uppercase">6 位配对短码</div>
              <div className="text-3xl font-bold tracking-[0.3em] text-white font-mono">
                {qrCode || '------'}
              </div>
              <div className="text-xs text-[var(--text-dim)] leading-relaxed">
                {qrMsg || '在手机端 AVera 输入上方 6 位短码确认即可登录'}
              </div>
            </div>

            <div className="flex items-center justify-center gap-2">
              <GlassCapsule
                size="sm"
                onClick={() => {
                  setQrCode('');
                  void startQrSession();
                }}
              >
                <RefreshCw className="w-3.5 h-3.5" /> 刷新短码
              </GlassCapsule>
              {qrStatus === 'error' && isDesktop ? (
                <GlassCapsule size="sm" onClick={() => setStep('server')}>
                  切换服务器
                </GlassCapsule>
              ) : null}
            </div>

            <div className="pt-2 border-t border-[var(--stroke)] flex justify-center">
              <button
                type="button"
                onClick={() => setStep('login')}
                className="text-xs text-[var(--text-dim)] hover:text-white inline-flex items-center gap-1 cursor-pointer"
              >
                <ArrowLeft className="w-3.5 h-3.5" /> 返回账号密码登录
              </button>
            </div>
          </div>
        ) : (
          /* =================================================================
           * Step 2：登录账号（Emby 成员头像直选 + 密码，零多余干扰）
           * ================================================================= */
          <form onSubmit={(e) => void handlePasswordSubmit(e)} className="space-y-4 text-xs" data-testid="login-step-password">
            {/* 桌面端顶部极简当前服务器条（一眼知道连的是哪台，点一下切换） */}
            {isDesktop ? (
              <div className="px-3.5 py-2.5 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className={`w-2 h-2 rounded-full shrink-0 ${
                      connectionError ? 'bg-amber-400' : 'bg-emerald-400'
                    }`}
                  />
                  <span className="text-white font-medium truncate">
                    {activeServerName || serverBase.replace(/^https?:\/\//, '')}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setStep('server');
                    void runLanScan(false);
                  }}
                  className="text-[11px] text-[var(--ink)] hover:underline shrink-0 cursor-pointer"
                >
                  切换服务器
                </button>
              </div>
            ) : null}

            {setupRequired ? (
              <ServerPathGuide variant="setup_admin" env={serverEnv} compact />
            ) : null}

            {/* Emby 成员头像墙 OR 手动输入用户名 */}
            {showAvatarPicker ? (
              <div className="space-y-2.5">
                <div className="grid grid-cols-3 gap-2.5 max-h-44 overflow-y-auto pr-0.5">
                  {publicUsers.map((u) => {
                    const selected = username === u.username;
                    const label = u.display_name || u.username;
                    const initial = label.slice(0, 1).toUpperCase();
                    return (
                      <button
                        key={u.id}
                        type="button"
                        data-testid={`login-user-card-${u.username}`}
                        onClick={() => {
                          markManualInput(false);
                          setUsername(u.username);
                          window.setTimeout(() => passwordInputRef.current?.focus(), 20);
                        }}
                        className={[
                          'flex flex-col items-center gap-2 p-3 rounded-2xl border transition-all cursor-pointer',
                          selected
                            ? 'bg-[rgba(var(--accent-rgb),0.18)] border-[rgba(var(--ink-rgb),0.7)] shadow-lg'
                            : 'bg-white/[0.03] border-white/10 hover:bg-white/[0.07]',
                        ].join(' ')}
                      >
                        <div
                          className={[
                            'w-14 h-14 rounded-full overflow-hidden flex items-center justify-center text-lg font-bold border-2 transition-all',
                            selected
                              ? 'border-[var(--ink)] bg-[var(--accent)] text-[var(--on-accent)] scale-105'
                              : 'border-white/15 bg-white/[0.08] text-white',
                          ].join(' ')}
                        >
                          {u.avatar_url ? (
                            <img
                              src={transport.resolveMediaUrl(u.avatar_url)}
                              alt={label}
                              className="w-full h-full object-cover"
                            />
                          ) : (
                            <span>{initial}</span>
                          )}
                        </div>
                        <span className="text-xs font-semibold text-white truncate max-w-full">{label}</span>
                      </button>
                    );
                  })}
                </div>
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => {
                      markManualInput(true);
                      setUsername('');
                    }}
                    className="text-[11px] text-[var(--text-dim)] hover:text-[var(--ink)] cursor-pointer"
                  >
                    手动输入其他账号
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <label className="text-[var(--text-dim)]">用户名</label>
                  {!setupRequired && publicUsers.length > 0 ? (
                    <button
                      type="button"
                      onClick={() => {
                        loginInputDirtyRef.current = false;
                        setManualUserInput(false);
                        setUsername(publicUsers[0].username);
                      }}
                      className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      返回头像选择
                    </button>
                  ) : null}
                </div>
                {!setupRequired && publicUsersHiddenReason === 'wan_auto_hidden' ? (
                  <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/10 text-[11px] text-[var(--text-dim)]">
                    公网访问已自动隐藏成员列表，请手动输入账号登录。
                  </div>
                ) : !setupRequired && publicUsersHiddenReason === 'globally_hidden' ? (
                  <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/10 text-[11px] text-[var(--text-dim)]">
                    管理员已关闭头像选择，请手动输入账号。
                  </div>
                ) : loadingUsers ? (
                  <div className="text-[11px] text-[var(--text-faint)]">正在加载成员…</div>
                ) : null}
                <input
                  ref={usernameInputRef}
                  autoFocus
                  value={username}
                  onPointerDown={() => { if (!setupRequired) markManualInput(true); }}
                  onChange={(e) => { markManualInput(true); setUsername(e.target.value); }}
                  placeholder="admin"
                  className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--ink)]"
                />
              </div>
            )}

            {/* 密码框 */}
            <div>
              <label className="block text-[var(--text-dim)] mb-1.5">
                {showAvatarPicker
                  ? `密码 · ${selectedPublicUser?.display_name || username}`
                  : '密码（至少 6 位）'}
              </label>
              <input
                ref={passwordInputRef}
                type="password"
                onFocus={() => { if (!showAvatarPicker && !setupRequired) markManualInput(true); }}
                value={password}
                onChange={(e) => { markManualInput(!showAvatarPicker); setPassword(e.target.value); }}
                placeholder="请输入密码"
                className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--ink)]"
              />
            </div>

            {connectionError ? (
              <div className="p-3 rounded-xl bg-[rgba(255,90,90,0.12)] border border-[rgba(255,90,90,0.3)] text-xs text-[var(--danger)] flex items-center justify-between gap-2">
                <span>{connectionError}</span>
                {isDesktop ? (
                  <button
                    type="button"
                    onClick={() => setStep('server')}
                    className="underline shrink-0 text-white cursor-pointer"
                  >
                    切换服务器
                  </button>
                ) : null}
              </div>
            ) : null}

            {/* 唯一醒目主按钮 */}
            <PrimaryCta
              size="md"
              type="submit"
              disabled={connecting || !username.trim() || password.length < 6}
              className="w-full justify-center"
            >
              <ShieldCheck className="w-4 h-4" />
              {connecting ? '正在验证…' : setupRequired ? '创建管理员并进入' : '安全登录'}
            </PrimaryCta>

            {/* 底部极简次级操作行 */}
            <div className="flex items-center justify-between gap-2 pt-2 border-t border-[var(--stroke)] text-[11px]">
              {!setupRequired ? (
                <button
                  type="button"
                  onClick={() => {
                    setQrCode('');
                    setStep('qr');
                  }}
                  className="text-[var(--text-dim)] hover:text-white inline-flex items-center gap-1 cursor-pointer"
                >
                  <QrCode className="w-3.5 h-3.5 text-[var(--ink)]" /> 手机扫码登录
                </button>
              ) : (
                <span />
              )}
              <button
                type="button"
                onClick={enterDemoMode}
                className="text-[var(--text-faint)] hover:text-white cursor-pointer"
              >
                离线预览 UI
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
};

/* =========================================================================
 * 桌面效率快捷键设置与速查弹窗 (? / 顶栏键盘按钮)
 * 支持点击任意一行实时录制自定义快捷键（自动保存至本机偏好 + 一键恢复默认）
 * ========================================================================= */
const ShortcutsModal: React.FC = () => {
  const { shortcutsOpen, setShortcutsOpen, prefs, updatePrefs, pushToast } = useApp();
  const [recording, setRecording] = useState<ShortcutAction | null>(null);

  useEffect(() => {
    if (recording) {
      document.body.dataset.recordingShortcut = '1';
    } else {
      delete document.body.dataset.recordingShortcut;
    }
    return () => {
      delete document.body.dataset.recordingShortcut;
    };
  }, [recording]);

  useEffect(() => {
    if (!shortcutsOpen) {
      setRecording(null);
      return;
    }
    const onKey = (e: KeyboardEvent) => {
      if (recording) {
        e.preventDefault();
        e.stopPropagation();
        if (e.key === 'Escape') {
          setRecording(null);
          return;
        }
        const combo = recordShortcutFromEvent(e);
        if (!combo) return;
        const cur = prefs.shortcuts || DEFAULT_SHORTCUTS;
        const conflict = (Object.entries(cur) as Array<[ShortcutAction, string]>).find(
          ([act, val]) => act !== recording && val.toUpperCase() === combo.toUpperCase(),
        );
        updatePrefs({ shortcuts: { ...cur, [recording]: combo } });
        if (conflict) {
          const meta = SHORTCUT_META.find((m) => m.action === conflict[0]);
          pushToast(`已设为 ${formatShortcutLabel(combo)}（注意与「${meta?.label || conflict[0]}」键位相同）`, 'info');
        } else {
          pushToast(`快捷键已更新为 ${formatShortcutLabel(combo)}`, 'accent');
        }
        setRecording(null);
        return;
      }
      if (e.key === 'Escape') setShortcutsOpen(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [shortcutsOpen, recording, prefs.shortcuts, updatePrefs, pushToast, setShortcutsOpen]);

  if (!shortcutsOpen) return null;

  const sc = prefs.shortcuts || DEFAULT_SHORTCUTS;
  const fixedRows = [
    ['Alt + 1 / 2 / 3 / 4', '片库切换 瀑布流 / 等高行 / 海报墙 / 列表'],
    ['1 – 5', '悬停影片卡直接打 1–5 星评分'],
    ['Y / N / S（订阅池）', '极速滑卡审片：Y 想看 / N 永久忽略 / S 跳过'],
    ['S（播放页）', '播放中一键截高清帧加入亮点墙'],
  ];

  return (
    <div
      className="fixed inset-0 z-50 bg-black/72 backdrop-blur-sm flex items-center justify-center p-4"
      onClick={() => {
        setRecording(null);
        setShortcutsOpen(false);
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="快捷键设置与指南"
        className="w-full max-w-xl max-h-[85vh] overflow-y-auto rounded-3xl glass-bar edge-light p-6 space-y-5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-2 text-base font-bold text-white">
              <Keyboard className="w-5 h-5 text-[var(--ink)]" /> 快捷键设置与指南
            </div>
            <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
              点击右侧键位胶囊后直接按下新按键即可自定义（本机生效，默认 Ctrl F 搜索）
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <GlassCapsule
              size="sm"
              onClick={() => {
                setRecording(null);
                updatePrefs({ shortcuts: { ...DEFAULT_SHORTCUTS } });
                pushToast('已恢复默认快捷键（Ctrl F 搜索 / F9 老板键）', 'accent');
              }}
            >
              恢复默认
            </GlassCapsule>
            <button
              type="button"
              onClick={() => {
                setRecording(null);
                setShortcutsOpen(false);
              }}
              className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="divide-y divide-[var(--stroke)]">
          {SHORTCUT_META.map((item) => {
            const isRec = recording === item.action;
            return (
              <div key={item.action} className="py-2.5 flex items-center justify-between gap-4 text-xs">
                <div className="min-w-0">
                  <div className="font-semibold text-white">{item.label}</div>
                  <div className="text-[11px] text-[var(--text-faint)]">{item.desc}</div>
                </div>
                <button
                  type="button"
                  onClick={() => setRecording(isRec ? null : item.action)}
                  className={[
                    'px-3 py-1.5 rounded-xl font-mono text-xs shrink-0 transition-all cursor-pointer border',
                    isRec
                      ? 'bg-[var(--accent)] text-[var(--on-accent)] border-white/40 animate-pulse'
                      : 'bg-white/10 text-[var(--ink)] border-white/15 hover:border-[var(--ink)]',
                  ].join(' ')}
                >
                  {isRec ? '请按下新按键… (Esc取消)' : formatShortcutLabel(sc[item.action])}
                </button>
              </div>
            );
          })}
        </div>

        <div className="pt-3 border-t border-[var(--stroke)] space-y-1.5">
          <div className="text-[11px] font-semibold text-[var(--text-faint)]">内置固定快捷操作</div>
          {fixedRows.map(([k, desc]) => (
            <div key={k} className="py-1 flex items-center justify-between gap-4 text-[11px]">
              <kbd className="px-2 py-0.5 rounded bg-white/[0.06] text-white/80 font-mono shrink-0">{k}</kbd>
              <span className="text-[var(--text-dim)] text-right">{desc}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
