import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
  Feather,
  RefreshCw,
  Search,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchClientConfig, startStoryWriting } from '@/api/client';
import { fetchAnalyzedFilmsV1 } from '@/api/averaV1';
import { getArtworkAccountScope } from '@/components/media/CardArtwork';
import { channelLabel, ContentChannels } from '@/components/media/ContentChannels';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule } from '@/components/ui/GlassKit';
import {
  formatReadingStatus,
  getLatestStoryProgress,
  readAllStoryProgress,
  type StoryReadingProgress,
} from '@/utils/storyProgress';

export type BookshelfSort = 'recent_read' | 'newest' | 'progress' | 'chapters' | 'random';
export type DraftMood = '' | 'dialogue' | 'long' | 'recent' | 'favorite';

export interface ShelfBookRecord {
  id: number;
  canonicalKey: string;
  number: string;
  originalTitle: string;
  bookTitle: string;
  actors: string[];
  epigraph: string;
  hookQuote: string;
  summary: string;
  chapterCount: number;
  hasStory: boolean;
  poster: string;
  fanart: string;
  storyUpdatedAt: string;
  updatedAt: string;
  isFavorite: boolean;
}

const BOOKSHELF_PAGE_SIZE = 24;
const DRAFT_PAGE_SIZE = 18;

const SORT_LABELS: Record<BookshelfSort, string> = {
  recent_read: '最近翻阅',
  newest: '最新成书',
  progress: '阅读进度',
  chapters: '篇幅长短',
  random: '随缘乱序',
};

const MOOD_ITEMS: Array<{ key: Exclude<DraftMood, ''>; title: string; subtitle: string }> = [
  { key: 'dialogue', title: '高台词密度', subtitle: '对白最丰富' },
  { key: 'long', title: '长篇多幕剧', subtitle: '10 幕以上' },
  { key: 'recent', title: '最近刚拆解', subtitle: '近期新入库' },
  { key: 'favorite', title: '我收藏的片', subtitle: '尚未成书' },
];

/** Strip leading film code from original title so "SONE-248 · 雨夜独处" doesn't repeat the code. */
export function cleanOriginalTitle(rawTitle: string, number: string): string {
  let s = (rawTitle || '').trim();
  const num = (number || '').trim();
  if (num && s.toUpperCase().startsWith(num.toUpperCase())) {
    s = s.slice(num.length).replace(/^[\s\-·:：/|【\[]+/, '').trim();
  }
  return s;
}

export function normalizeShelfBook(it: Record<string, unknown>, fallbackHasStory = false): ShelfBookRecord {
  const id = Number(it.id || it.metadata_id || it.item_id || 0);
  const number = String(it.number || it.canonical_key || '').trim();
  const rawTitle = String(it.title || '').trim();
  const rawStoryTitle = String(it.story_title || '').trim();
  const cleanedOrig = cleanOriginalTitle(rawTitle, number);
  const bookTitle = rawStoryTitle || cleanedOrig || rawTitle || number || '未命名故事';
  const actors = Array.isArray(it.actors)
    ? it.actors.map((a) => String(a || '').trim()).filter(Boolean)
    : [];
  return {
    id,
    canonicalKey: String(it.canonical_key || id),
    number,
    originalTitle: cleanedOrig || rawTitle,
    bookTitle,
    actors,
    epigraph: String(it.story_epigraph || '').trim(),
    hookQuote: String(it.hook_quote || '').trim(),
    summary: String(it.summary || '').trim(),
    chapterCount: Number(it.chapter_count || 0),
    hasStory: Boolean(it.has_story || rawStoryTitle || fallbackHasStory),
    poster: String(it.poster || '').trim(),
    fanart: String(it.fanart || it.thumb || '').trim(),
    storyUpdatedAt: String(it.story_updated_at || '').trim(),
    updatedAt: String(it.updated_at || '').trim(),
    isFavorite: Boolean(it.is_favorite),
  };
}

/**
 * Shared Japanese Obi-band Hardcover Card (方案 B 暗金腰封精装，零 "VISUAL NOVEL" 冗余字样).
 * Used both on the Discover Hub bookshelf preview and inside the full Story Bookshelf view.
 */
export const ObiBookCard: React.FC<{
  book: ShelfBookRecord;
  progress?: StoryReadingProgress;
  failedCovers: ReadonlySet<string>;
  onCoverError: (url: string) => void;
  onOpenStory: (book: ShelfBookRecord) => void;
  onOpenDetail?: (book: ShelfBookRecord) => void;
  compact?: boolean;
}> = ({
  book,
  progress,
  failedCovers,
  onCoverError,
  onOpenStory,
  onOpenDetail,
  compact = false,
}) => {
  const cover =
    (book.poster && !failedCovers.has(book.poster) ? book.poster : '') ||
    (book.fanart && !failedCovers.has(book.fanart) ? book.fanart : '');
  const status = formatReadingStatus(progress, book.chapterCount);
  const showRibbon = status.state === 'reading' || status.state === 'done';
  const origLine =
    book.originalTitle && book.originalTitle !== book.bookTitle
      ? `${book.number} · ${book.originalTitle}`
      : book.number;

  return (
    <article
      onClick={() => onOpenStory(book)}
      className="group flex flex-col cursor-pointer select-none"
    >
      {/* 精装书本体：上方 72% 纯净画面，下方 28% 暗金纸质书腰 */}
      <div className="book-volume aspect-[2/3] w-full overflow-hidden bg-[#171320] border border-white/[0.11] group-hover:border-[#D4913B]/50">
        {cover ? (
          <img
            src={transport.resolveMediaUrl(cover)}
            onLoad={(e) => {
              if (e.currentTarget.naturalWidth === 0) onCoverError(cover);
            }}
            onError={() => onCoverError(cover)}
            alt={book.bookTitle}
            loading="lazy"
            className="absolute inset-0 w-full h-full object-cover object-[50%_18%] group-hover:scale-[1.03] transition-transform duration-500 motion-reduce:transform-none"
          />
        ) : (
          <div className="absolute inset-0 bg-gradient-to-br from-[#341D35] via-[#1C1428] to-[#110D18] flex items-center justify-center pb-16">
            <div className="w-20 h-20 rounded-full border border-[#D8A760]/18 bg-white/[0.02] flex items-center justify-center">
              <span className="book-serif text-xl tracking-[0.14em] text-[#E6BC7B]/35">
                {book.bookTitle.slice(0, 1)}
              </span>
            </div>
          </div>
        )}

        {/* 书脊立体折痕与自然光影 */}
        <div className="pointer-events-none absolute inset-0 book-spine-sheen" />
        <div className="pointer-events-none absolute inset-x-0 top-0 h-16 bg-gradient-to-b from-black/30 to-transparent" />

        {/* 丝带书签（仅在已读/在读时点亮，克制且有阅读反馈） */}
        {showRibbon ? (
          <div
            title={status.label}
            className={`pointer-events-none absolute top-0 right-3.5 w-2.5 h-7 shadow-md ${
              status.state === 'done'
                ? 'bg-gradient-to-b from-[#E7BC78] via-[#D4913B] to-[#9B6622]'
                : 'bg-gradient-to-b from-[#F07EA6] via-[#D95382] to-[#9D3058]'
            }`}
            style={{ clipPath: 'polygon(0 0, 100% 0, 100% 100%, 50% 78%, 0 100%)' }}
          />
        ) : null}

        {/* 悬停轻浮「原片详情」直达（绝不干扰平时封面美感） */}
        {onOpenDetail && book.id > 0 ? (
          <button
            type="button"
            title="查看原片详情"
            onClick={(e) => {
              e.stopPropagation();
              onOpenDetail(book);
            }}
            className="absolute top-3 left-3.5 z-10 px-2 py-0.5 rounded bg-black/68 backdrop-blur-md border border-white/15 text-[10px] text-white/85 hover:text-white opacity-0 group-hover:opacity-100 transition-opacity cursor-pointer"
          >
            原片
          </button>
        ) : null}

        {/* 日系暗金纸质书腰（环绕书封下部，无 VISUAL NOVEL 多余字样） */}
        <div
          className={`book-obi absolute inset-x-0 ${
            compact ? 'bottom-3 px-3.5 py-2.5 pl-4' : 'bottom-4 px-4 py-3 pl-5'
          }`}
        >
          <div className="flex items-center justify-between gap-2 text-[10px] tracking-[0.06em] text-[#D8A760]/85 mb-1">
            <span className="tabular-nums">
              {book.chapterCount > 0 ? `${book.chapterCount} 幕` : '图文小说'}
            </span>
            {status.state === 'reading' ? (
              <span className="text-[#F09BB7] tabular-nums">{status.shortLabel}</span>
            ) : status.state === 'done' ? (
              <span className="text-[#E6BC7B]">已读完</span>
            ) : null}
          </div>
          <div
            className={`book-serif font-semibold text-[#FAF6EE] leading-snug line-clamp-2 tracking-[0.01em] ${
              compact ? 'text-[13.5px]' : 'text-[15px] sm:text-[16px]'
            }`}
          >
            {book.bookTitle}
          </div>
          {status.state === 'reading' && progress ? (
            <div className="mt-2 h-[2px] w-full rounded-full bg-white/[0.1] overflow-hidden">
              <div
                className="h-full rounded-full bg-gradient-to-r from-[#D95382] to-[#E3A65B]"
                style={{ width: `${Math.max(6, Math.min(100, progress.percent))}%` }}
              />
            </div>
          ) : null}
        </div>
      </div>

      {/* 书外下方极淡落款：清晰区分「书名」与「原片番号 / 原片名」 */}
      <div className="mt-3 px-0.5 flex items-baseline justify-between gap-2 text-[11px] leading-tight">
        <div className="min-w-0 truncate text-white/42" title={origLine}>
          <span className="font-mono text-[#D289A4]/75">{book.number}</span>
          {book.originalTitle && book.originalTitle !== book.bookTitle ? (
            <span> · {book.originalTitle}</span>
          ) : null}
        </div>
        <span
          className={`shrink-0 tabular-nums text-[10.5px] ${
            status.state === 'reading'
              ? 'text-[#E7A2BA]'
              : status.state === 'done'
                ? 'text-[#D8A760]/80'
                : 'text-white/28'
          }`}
        >
          {compact ? status.shortLabel : status.label}
        </span>
      </div>
    </article>
  );
};

/* =========================================================================
 * 完整故事书架次级页（方案 B 暗金腰封画廊 + 方案 A 案头继续阅读条 + 选稿台未成书）
 * ========================================================================= */
const VALID_BOOKSHELF_SORTS = new Set<BookshelfSort>(['recent_read', 'newest', 'progress', 'chapters', 'random']);

function parseBookshelfTab(raw: string | null, defaultStoryOnly: boolean): 'written' | 'unwritten' {
  if (raw === 'written' || raw === 'unwritten') return raw;
  return defaultStoryOnly ? 'written' : 'unwritten';
}

function parseBookshelfSort(raw: string | null): BookshelfSort {
  return raw && VALID_BOOKSHELF_SORTS.has(raw as BookshelfSort) ? (raw as BookshelfSort) : 'recent_read';
}

function parseBookshelfPage(raw: string | null): number {
  const n = Number(raw || 0);
  return Number.isInteger(n) && n >= 0 ? n : 0;
}

export const StoryBookshelfPanel: React.FC<{ defaultStoryOnly?: boolean }> = ({
  defaultStoryOnly = true,
}) => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();
  const { authUser, pushToast, bossMode } = useApp();
  const account = getArtworkAccountScope(authUser);

  const [tab, setTab] = useState<'written' | 'unwritten'>(() =>
    parseBookshelfTab(searchParams.get('bs_tab'), defaultStoryOnly),
  );
  const [writingState, setWritingState] = useState<
    Record<number, { status: 'starting' | 'writing' | 'ready'; jobId?: string }>
  >({});

  const triggerWriteInPlace = async (draft: ShelfBookRecord, e?: React.MouseEvent) => {
    e?.stopPropagation();
    if (!draft.id) return;
    const cur = writingState[draft.id];
    if (cur?.status === 'starting' || cur?.status === 'writing') return;
    if (cur?.status === 'ready') {
      navigate(`/story/${draft.id}`);
      return;
    }
    setWritingState((prev) => ({ ...prev, [draft.id]: { status: 'starting' } }));
    try {
      const res = await startStoryWriting(draft.id);
      if (res.alreadyReady) {
        setWritingState((prev) => ({ ...prev, [draft.id]: { status: 'ready' } }));
        pushToast(`${draft.number} 已经写好，点击即可翻开阅读`, 'accent');
        void qc.invalidateQueries({ queryKey: ['v1-story-bookshelf'] });
        return;
      }
      if (res.ok) {
        setWritingState((prev) => ({ ...prev, [draft.id]: { status: 'writing', jobId: res.jobId } }));
        pushToast(`${draft.number} 已开始后台执笔，写好会自动摆上书架，可继续挑下一部`, 'accent');
        void qc.invalidateQueries({ queryKey: ['writing-recent'] });
        return;
      }
      setWritingState((prev) => {
        const next = { ...prev };
        delete next[draft.id];
        return next;
      });
      pushToast(res.error || '暂时无法开始执笔，请稍后重试', 'danger');
    } catch {
      setWritingState((prev) => {
        const next = { ...prev };
        delete next[draft.id];
        return next;
      });
      pushToast('启动后台写作失败，请检查网络连接或 AI 模型配置', 'danger');
    }
  };
  const [sort, setSort] = useState<BookshelfSort>(() => parseBookshelfSort(searchParams.get('bs_sort')));
  const [sortOpen, setSortOpen] = useState(false);
  const [shuffleSeed, setShuffleSeed] = useState<number>(() => Math.floor(Date.now() / 1000) % 99991 + 1);
  const [spotlightSeed, setSpotlightSeed] = useState<number>(() => Math.floor(Date.now() / 1000) % 88883 + 7);
  const [draftMood, setDraftMood] = useState<DraftMood>('');
  const [draftRandom, setDraftRandom] = useState(false);
  const [draftSeed, setDraftSeed] = useState<number>(() => Math.floor(Date.now() / 1000) % 77773 + 13);
  const [q, setQ] = useState(() => searchParams.get('bs_q') || '');
  const [contentType, setContentType] = useState(() => searchParams.get('bs_ct') || '');
  const [page, setPage] = useState(() => parseBookshelfPage(searchParams.get('bs_page')));
  const [failedCovers, setFailedCovers] = useState<ReadonlySet<string>>(new Set());

  const defaultTab: 'written' | 'unwritten' = defaultStoryOnly ? 'written' : 'unwritten';
  const serializeShelfState = (
    t: 'written' | 'unwritten',
    s: BookshelfSort,
    queryText: string,
    ct: string,
    pg: number,
  ) => JSON.stringify([t, s, queryText, ct, pg]);

  const lastSyncedShelfRef = useRef<string>(
    serializeShelfState(tab, sort, q, contentType, page),
  );

  // Sync URL -> state on external navigation (e.g. popstate while mounted)
  useEffect(() => {
    const urlTab = parseBookshelfTab(searchParams.get('bs_tab'), defaultStoryOnly);
    const urlSort = parseBookshelfSort(searchParams.get('bs_sort'));
    const urlQ = searchParams.get('bs_q') || '';
    const urlCt = searchParams.get('bs_ct') || '';
    const urlPage = parseBookshelfPage(searchParams.get('bs_page'));
    const urlKey = serializeShelfState(urlTab, urlSort, urlQ, urlCt, urlPage);
    if (urlKey === lastSyncedShelfRef.current) return;
    lastSyncedShelfRef.current = urlKey;
    setTab(urlTab);
    setSort(urlSort);
    setQ(urlQ);
    setContentType(urlCt);
    setPage(urlPage);
  }, [searchParams, defaultStoryOnly]);

  // Sync state -> URL (preserving unrelated params like tab=analyzed)
  useEffect(() => {
    const stateKey = serializeShelfState(tab, sort, q, contentType, page);
    if (stateKey === lastSyncedShelfRef.current) return;
    lastSyncedShelfRef.current = stateKey;
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (tab !== defaultTab) next.set('bs_tab', tab);
        else next.delete('bs_tab');
        if (sort !== 'recent_read') next.set('bs_sort', sort);
        else next.delete('bs_sort');
        if (q) next.set('bs_q', q);
        else next.delete('bs_q');
        if (contentType) next.set('bs_ct', contentType);
        else next.delete('bs_ct');
        if (page > 0) next.set('bs_page', String(page));
        else next.delete('bs_page');
        return next;
      },
      { replace: true },
    );
  }, [tab, sort, q, contentType, page, defaultTab, setSearchParams]);

  const markCoverFailed = (url: string) => {
    setFailedCovers((prev) => (prev.has(url) ? prev : new Set(prev).add(url)));
  };

  // Read local per-book reading progress on mount / account switch
  const progressMap = useMemo(() => readAllStoryProgress(account), [account]);
  const latestProgress = useMemo(() => getLatestStoryProgress(account), [account]);

  const { data: cfg } = useQuery({ queryKey: ['client-config'], queryFn: fetchClientConfig });

  const serverSort: 'recent' | 'chapters' | 'random' | 'dialogue' = useMemo(() => {
    if (tab === 'written') {
      if (sort === 'chapters') return 'chapters';
      if (sort === 'random') return 'random';
      return 'recent';
    }
    if (draftRandom) return 'random';
    if (draftMood === 'dialogue') return 'dialogue';
    if (draftMood === 'long') return 'chapters';
    return 'recent';
  }, [tab, sort, draftMood, draftRandom]);

  const pageSize = tab === 'written' ? BOOKSHELF_PAGE_SIZE : DRAFT_PAGE_SIZE;

  // Main bookshelf / manuscript query
  const { data, isLoading, isError, refetch, isPlaceholderData } = useQuery({
    queryKey: [
      'v1-story-bookshelf',
      account,
      tab,
      q.trim(),
      contentType,
      page,
      serverSort,
      tab === 'written' ? (sort === 'random' ? shuffleSeed : 0) : (draftRandom ? draftSeed : 0),
      tab === 'unwritten' ? draftMood : '',
    ],
    queryFn: () =>
      fetchAnalyzedFilmsV1({
        limit: pageSize,
        offset: page * pageSize,
        q,
        story_only: tab === 'written',
        exclude_story: tab === 'unwritten',
        content_type: contentType,
        sort: serverSort,
        mood: tab === 'unwritten' ? draftMood : '',
        seed:
          tab === 'written'
            ? sort === 'random'
              ? shuffleSeed
              : 0
            : draftRandom
              ? draftSeed
              : 0,
        include_counts: true,
      }),
    placeholderData: (previous) => previous,
    enabled: !transport.isDemoMode() && !bossMode,
  });

  // Curated "今日选稿推荐" spotlight (shown below the written gallery)
  const {
    data: spotlightRes,
    isFetching: spotlightFetching,
  } = useQuery({
    queryKey: ['v1-story-draft-spotlight', account, spotlightSeed],
    queryFn: () =>
      fetchAnalyzedFilmsV1({
        limit: 1,
        offset: 0,
        exclude_story: true,
        mood: 'dialogue',
        sort: 'random',
        seed: spotlightSeed,
        include_counts: true,
      }),
    enabled: tab === 'written' && !q.trim() && !transport.isDemoMode() && !bossMode,
    staleTime: 60_000,
    placeholderData: (prev) => prev,
  });

  // Auto-switch to unwritten desk if the library has 0 written stories on first open
  useEffect(() => {
    if (tab === 'written' && !q.trim() && !contentType && page === 0 && data && data.total === 0) {
      setTab('unwritten');
    }
  }, [tab, q, contentType, page, data]);

  // Close sort dropdown on outside click
  useEffect(() => {
    if (!sortOpen) return;
    const close = () => setSortOpen(false);
    window.addEventListener('click', close);
    return () => window.removeEventListener('click', close);
  }, [sortOpen]);

  const rawBooks = useMemo(
    () => (data?.items ?? []).map((it) => normalizeShelfBook(it, tab === 'written')),
    [data?.items, tab],
  );

  // Client-side reading-aware sorting for "最近翻阅" and "阅读进度"
  const books = useMemo(() => {
    if (tab !== 'written') return rawBooks;
    if (sort === 'recent_read') {
      return [...rawBooks].sort((a, b) => {
        const pa = progressMap[a.id]?.updatedAt ?? 0;
        const pb = progressMap[b.id]?.updatedAt ?? 0;
        if (pa !== pb) return pb - pa;
        return (b.storyUpdatedAt || b.updatedAt).localeCompare(a.storyUpdatedAt || a.updatedAt);
      });
    }
    if (sort === 'progress') {
      const rank = (id: number, ch: number) => {
        const st = formatReadingStatus(progressMap[id], ch).state;
        if (st === 'reading') return 0;
        if (st === 'unread') return 1;
        return 2;
      };
      return [...rawBooks].sort((a, b) => {
        const ra = rank(a.id, a.chapterCount);
        const rb = rank(b.id, b.chapterCount);
        if (ra !== rb) return ra - rb;
        const pa = progressMap[a.id]?.percent ?? 0;
        const pb = progressMap[b.id]?.percent ?? 0;
        if (ra === 0 && pa !== pb) return pb - pa;
        return (b.storyUpdatedAt || b.updatedAt).localeCompare(a.storyUpdatedAt || a.updatedAt);
      });
    }
    return rawBooks;
  }, [rawBooks, tab, sort, progressMap]);

  // Continue-reading banner data: real latest reading progress, or graceful fallback to newest book
  const continueBanner = useMemo(() => {
    if (tab !== 'written' || q.trim() || page > 0) return null;
    if (latestProgress) {
      const matched = books.find((b) => b.id === latestProgress.id);
      const totalCh = matched?.chapterCount || latestProgress.totalChapters || 1;
      const curCh = Math.min(totalCh, latestProgress.chapterIdx + 1);
      return {
        isResume: true,
        id: latestProgress.id,
        chapterJump: curCh,
        bookTitle: matched?.bookTitle || latestProgress.storyTitle || '继续阅读',
        number: matched?.number || latestProgress.number || '',
        chapterText: `第 ${curCh} / ${totalCh} 幕`,
        percent: latestProgress.percent,
        excerpt: matched?.epigraph || latestProgress.epigraph || matched?.hookQuote || matched?.summary || '',
        cover: matched?.poster || matched?.fanart || latestProgress.poster || '',
      };
    }
    const lead = books[0];
    if (!lead) return null;
    return {
      isResume: false,
      id: lead.id,
      chapterJump: 1,
      bookTitle: lead.bookTitle,
      number: lead.number,
      chapterText: lead.chapterCount > 0 ? `共 ${lead.chapterCount} 幕` : '最新成书',
      percent: 0,
      excerpt: lead.epigraph || lead.hookQuote || lead.summary || '',
      cover: lead.poster || lead.fanart || '',
    };
  }, [tab, q, page, latestProgress, books]);

  const spotlightDraft = useMemo(() => {
    const first = spotlightRes?.items?.[0];
    return first ? normalizeShelfBook(first, false) : null;
  }, [spotlightRes?.items]);

  const storyTotal = data?.story_total ?? (tab === 'written' ? data?.total : undefined);
  const unwrittenTotal =
    data?.unwritten_total ??
    spotlightRes?.unwritten_total ??
    (tab === 'unwritten' ? data?.total : undefined);
  const moodCounts = data?.mood_counts ?? spotlightRes?.mood_counts;

  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / pageSize));
  const channels = Object.entries(data?.type_counts ?? {}).map(([key, count]) => ({
    key,
    count,
    label: channelLabel(key, cfg?.content_types),
  }));

  const jumpToDraftMood = (m: DraftMood) => {
    setDraftMood(m);
    setDraftRandom(m === 'dialogue');
    setTab('unwritten');
    setPage(0);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const openBook = (book: ShelfBookRecord) => {
    if (!book.id) return;
    const prog = progressMap[book.id];
    const chQuery = prog && prog.chapterIdx > 0 ? `?ch=${prog.chapterIdx + 1}` : '';
    navigate(`/story/${book.id}${chQuery}`);
  };

  const paging =
    pages > 1 || page > 0 ? (
      <div className="flex items-center gap-4 text-xs tabular-nums text-[var(--text-dim)]">
        <button
          type="button"
          disabled={!page || isPlaceholderData}
          onClick={() => {
            setPage(page - 1);
            window.scrollTo({ top: 0, behavior: 'smooth' });
          }}
          className="hover:text-white disabled:opacity-35 cursor-pointer transition-colors"
        >
          ← 上一页
        </button>
        <span aria-live="polite" className="text-white/80">
          第 {page + 1} / {pages} 页
        </span>
        <button
          type="button"
          disabled={page + 1 >= pages || isPlaceholderData}
          onClick={() => {
            setPage(page + 1);
            window.scrollTo({ top: 0, behavior: 'smooth' });
          }}
          className="hover:text-white disabled:opacity-35 cursor-pointer transition-colors"
        >
          下一页 →
        </button>
      </div>
    ) : null;

  return (
    <div className="space-y-7 sm:space-y-8 pb-24 sm:pb-8" data-testid="story-bookshelf-panel">
      {/* 顶部书房导航：克制下划线分段 + 排序 + 搜书 */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.08] pb-3.5">
        <div className="flex items-center gap-7">
          <button
            type="button"
            onClick={() => {
              setTab('written');
              setPage(0);
            }}
            className={`relative pb-1.5 text-[15px] cursor-pointer transition-colors ${
              tab === 'written' ? 'text-white font-semibold' : 'text-[var(--text-dim)] hover:text-white/90'
            }`}
          >
            已成书
            {typeof storyTotal === 'number' ? (
              <span className="ml-2 text-xs font-mono text-[#E3A65B] tabular-nums">{storyTotal}</span>
            ) : null}
            {tab === 'written' ? (
              <span className="absolute inset-x-0 -bottom-[15px] h-[2px] rounded-full bg-[var(--accent)]" />
            ) : null}
          </button>

          <button
            type="button"
            onClick={() => {
              setTab('unwritten');
              setPage(0);
            }}
            className={`relative pb-1.5 text-[15px] cursor-pointer transition-colors ${
              tab === 'unwritten' ? 'text-white font-semibold' : 'text-[var(--text-dim)] hover:text-white/90'
            }`}
          >
            未成书 · 选稿台
            {typeof unwrittenTotal === 'number' ? (
              <span className="ml-2 text-xs font-mono text-white/45 tabular-nums">
                {unwrittenTotal.toLocaleString()}
              </span>
            ) : null}
            {tab === 'unwritten' ? (
              <span className="absolute inset-x-0 -bottom-[15px] h-[2px] rounded-full bg-[#D4913B]" />
            ) : null}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-3.5">
          {/* 排序控件（仅在「已成书」时展示，轻量下拉，零胶囊堆砌） */}
          {tab === 'written' ? (
            <div className="relative flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
              <button
                type="button"
                onClick={() => setSortOpen((v) => !v)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.09] text-xs text-white/85 cursor-pointer transition-colors"
              >
                <span className="text-white/45">排序</span>
                <span className="font-medium text-white">{SORT_LABELS[sort]}</span>
                <ChevronDown className="w-3.5 h-3.5 text-white/50" />
              </button>
              {sort === 'random' ? (
                <button
                  type="button"
                  title="重新打乱书架顺序"
                  onClick={() => setShuffleSeed((s) => ((s * 31 + 17) % 99991) + 1)}
                  className="inline-flex items-center gap-1 text-xs text-[var(--ink)] hover:text-white cursor-pointer transition-colors"
                >
                  <RefreshCw className="w-3.5 h-3.5" /> 换序
                </button>
              ) : null}
              {sortOpen ? (
                <div className="absolute right-0 top-full mt-2 w-40 rounded-xl bg-[#16121F]/98 backdrop-blur-xl border border-white/[0.12] shadow-2xl py-1.5 z-30">
                  {(Object.keys(SORT_LABELS) as BookshelfSort[]).map((k) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => {
                        setSort(k);
                        setPage(0);
                        setSortOpen(false);
                        if (k === 'random') setShuffleSeed((s) => ((s * 31 + 17) % 99991) + 1);
                      }}
                      className={`w-full px-3.5 py-2 text-left text-xs flex items-center justify-between cursor-pointer transition-colors ${
                        sort === k
                          ? 'text-[var(--ink)] bg-white/[0.06] font-semibold'
                          : 'text-white/75 hover:bg-white/[0.04] hover:text-white'
                      }`}
                    >
                      <span>{SORT_LABELS[k]}</span>
                      {sort === k ? <span className="w-1.5 h-1.5 rounded-full bg-[var(--accent)]" /> : null}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          ) : (
            <button
              type="button"
              onClick={() => {
                setDraftRandom(true);
                setDraftSeed((s) => ((s * 29 + 11) % 77773) + 1);
                setPage(0);
              }}
              className="inline-flex items-center gap-1.5 text-xs text-[#E3A65B] hover:text-white cursor-pointer transition-colors"
            >
              <RefreshCw className="w-3.5 h-3.5" /> 换一批灵感
            </button>
          )}

          {/* 搜索框 */}
          <div className="relative flex-1 sm:flex-none min-w-[140px]">
            <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setPage(0);
              }}
              placeholder={tab === 'written' ? '搜书名、番号…' : '搜未成书番号、片名…'}
              className="w-full sm:w-56 pl-8 pr-3 py-1.5 rounded-full bg-white/[0.04] border border-white/[0.1] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
            />
          </div>
        </div>
      </div>

      {/* =================================================================
       * 视图 A：已成书（案头继续阅读条 + 4 列大间距暗金腰封画廊 + 底部未成书选稿区）
       * ================================================================= */}
      {tab === 'written' ? (
        <div className="space-y-10">
          {/* 案头继续阅读条（融合方案 A 的沉浸续读体验） */}
          {continueBanner ? (
            <div
              onClick={() => navigate(`/story/${continueBanner.id}${continueBanner.chapterJump > 1 ? `?ch=${continueBanner.chapterJump}` : ''}`)}
              className="group relative rounded-2xl border border-[#D95382]/22 bg-gradient-to-r from-[#231524]/80 via-[#17121E]/90 to-[#15111B]/90 hover:border-[#D95382]/45 px-5 py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4 cursor-pointer transition-all shadow-[0_14px_34px_rgba(0,0,0,0.35)]"
            >
              <div className="flex items-center gap-4 min-w-0">
                {/* 迷你书本缩略图 */}
                <div className="relative w-12 h-[68px] shrink-0 rounded-r-md rounded-l-[2px] overflow-hidden bg-[#1D1728] border border-white/15 shadow-lg">
                  {continueBanner.cover && !failedCovers.has(continueBanner.cover) ? (
                    <img
                      src={transport.resolveMediaUrl(continueBanner.cover)}
                      onLoad={(e) => {
                        if (e.currentTarget.naturalWidth === 0) markCoverFailed(continueBanner.cover);
                      }}
                      onError={() => markCoverFailed(continueBanner.cover)}
                      alt=""
                      className="w-full h-full object-cover object-[50%_18%]"
                    />
                  ) : (
                    <div className="w-full h-full bg-gradient-to-br from-[#D95382]/35 to-[#171220]" />
                  )}
                  <div className="pointer-events-none absolute inset-0 book-spine-sheen" />
                </div>

                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px]">
                    <span className="text-[#F09BB7] font-medium">
                      {continueBanner.isResume
                        ? `正在案头翻读 · 进度 ${continueBanner.percent}%`
                        : '最新成书 · 案头推荐'}
                    </span>
                    <span className="text-white/45 font-mono">
                      原片 {continueBanner.number} · {continueBanner.chapterText}
                    </span>
                  </div>
                  <div className="book-serif text-lg sm:text-[19px] font-semibold text-[#FAF6EE] truncate">
                    《{continueBanner.bookTitle}》
                  </div>
                  {continueBanner.excerpt ? (
                    <p className="text-xs text-white/52 line-clamp-1 italic">
                      “{continueBanner.excerpt}”
                    </p>
                  ) : null}
                </div>
              </div>

              <div className="flex items-center gap-3 shrink-0 self-end sm:self-center">
                <span className="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-full bg-[var(--accent)] group-hover:brightness-110 text-[var(--on-accent)] text-xs font-semibold shadow-lg transition-all">
                  {continueBanner.isResume ? '继续翻开' : '翻开第一章'}
                  <ArrowRight className="w-3.5 h-3.5" />
                </span>
              </div>
            </div>
          ) : null}

          {channels.length > 1 ? (
            <ContentChannels
              channels={channels}
              value={contentType}
              total={contentType ? undefined : data?.total}
              onChange={(key) => {
                setContentType(key);
                setPage(0);
              }}
            />
          ) : null}

          {isError ? (
            <EmptyGlassState
              title="故事书架暂时无法加载"
              desc="请检查连接和访问权限后重试。"
              action={<GlassCapsule onClick={() => void refetch()}>重新加载</GlassCapsule>}
            />
          ) : isLoading && !books.length ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-x-7 sm:gap-x-9 lg:gap-x-11 gap-y-10">
              {Array.from({ length: 8 }).map((_, i) => (
                <div key={i} className="space-y-3">
                  <div className="aspect-[2/3] rounded-r-xl rounded-l-[3px] glass-shimmer" />
                  <div className="h-3 w-3/4 rounded bg-white/[0.06]" />
                </div>
              ))}
            </div>
          ) : books.length === 0 ? (
            <EmptyGlassState
              icon={<BookOpen className="w-6 h-6" />}
              title={q || contentType ? '没有找到匹配的已成书作品' : '书架上还没有写好的图文故事'}
              desc={
                q || contentType
                  ? '换个关键词试试，或切到「未成书 · 选稿台」挑一部来写。'
                  : '从下方「未成书 · 选稿台」挑一部台词丰富的作品执笔成书，写好后会自动摆上书架。'
              }
              action={
                <button
                  type="button"
                  onClick={() => {
                    setTab('unwritten');
                    setPage(0);
                  }}
                  className="text-xs text-[var(--ink)] hover:underline cursor-pointer"
                >
                  前往未成书 · 选稿台 →
                </button>
              }
            />
          ) : (
            <div
              className={`grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-x-4 sm:gap-x-9 lg:gap-x-11 gap-y-8 sm:gap-y-12 transition-opacity duration-200 ${
                isPlaceholderData ? 'opacity-65' : 'opacity-100'
              }`}
            >
              {books.map((book) => (
                <ObiBookCard
                  key={book.canonicalKey}
                  book={book}
                  progress={progressMap[book.id]}
                  failedCovers={failedCovers}
                  onCoverError={markCoverFailed}
                  onOpenStory={openBook}
                  onOpenDetail={(b) => navigate(`/item/${b.id}`)}
                />
              ))}
            </div>
          )}

          {paging ? <div className="flex justify-center pt-1">{paging}</div> : null}

          {/* 底部「未成书」编辑部选稿区：今日选稿推荐 + 按情绪盲抽（彻底告别 1 万部平铺片库） */}
          {!q.trim() && (spotlightDraft || (unwrittenTotal ?? 0) > 0) ? (
            <section className="grid grid-cols-1 lg:grid-cols-12 gap-5 pt-4 border-t border-white/[0.07]">
              {/* 左 7 列：今日选稿推荐 */}
              <div className="lg:col-span-7 rounded-2xl border border-[#D4913B]/20 bg-gradient-to-br from-[#1C1626]/90 via-[#15111D]/95 to-[#120F18] p-5 sm:p-6 flex flex-col justify-between gap-5">
                <div className="flex items-center justify-between gap-3">
                  <div className="text-xs text-[#E3A65B] font-medium">
                    今日选稿推荐
                    {spotlightDraft && spotlightDraft.chapterCount > 0 ? (
                      <span className="text-white/45 font-normal"> · 已拆解 {spotlightDraft.chapterCount} 幕</span>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    onClick={() => setSpotlightSeed((s) => ((s * 37 + 19) % 88883) + 1)}
                    className="inline-flex items-center gap-1.5 text-xs text-white/55 hover:text-white cursor-pointer transition-colors"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${spotlightFetching ? 'animate-spin' : ''}`} />
                    换一本待写
                  </button>
                </div>

                {spotlightDraft ? (
                  (() => {
                    const st = writingState[spotlightDraft.id];
                    const showQuote =
                      Boolean(spotlightDraft.hookQuote) &&
                      spotlightDraft.hookQuote !== spotlightDraft.summary;
                    return (
                      <div className="flex flex-row items-start gap-4 sm:gap-5">
                        {/* 暗哑「未成书」手稿封套（手机端紧凑左置，一屏完整呈现） */}
                        <div
                          onClick={() => navigate(`/item/${spotlightDraft.id}`)}
                          className="relative w-20 sm:w-28 aspect-[2/3] shrink-0 rounded-r-lg rounded-l-[2px] overflow-hidden border border-white/12 bg-[#16131F] cursor-pointer group shadow-xl"
                        >
                          {(spotlightDraft.poster || spotlightDraft.fanart) &&
                          !failedCovers.has(spotlightDraft.poster || spotlightDraft.fanart) ? (
                            <img
                              src={transport.resolveMediaUrl(spotlightDraft.poster || spotlightDraft.fanart)}
                              onLoad={(e) => {
                                if (e.currentTarget.naturalWidth === 0) {
                                  markCoverFailed(spotlightDraft.poster || spotlightDraft.fanart);
                                }
                              }}
                              onError={() => markCoverFailed(spotlightDraft.poster || spotlightDraft.fanart)}
                              alt=""
                              className="w-full h-full object-cover object-[50%_20%] opacity-60 group-hover:opacity-80 transition-opacity"
                            />
                          ) : null}
                          <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/35 to-black/25 flex items-center justify-center">
                            <span className="book-serif px-2.5 py-1 rounded border border-[#E3A65B]/45 bg-black/55 text-[11px] tracking-[0.18em] text-[#E6BC7B]">
                              未成书
                            </span>
                          </div>
                        </div>

                        <div className="min-w-0 flex-1 space-y-2.5">
                          {/* 番号 · 演员 · 章数 */}
                          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs">
                            <span className="font-mono text-[#D289A4]">{spotlightDraft.number}</span>
                            {spotlightDraft.actors.length > 0 ? (
                              <span className="text-white/85 font-medium truncate">
                                {spotlightDraft.actors.slice(0, 3).join(' · ')}
                              </span>
                            ) : null}
                            {spotlightDraft.chapterCount > 0 ? (
                              <span className="text-[#E3A65B]/85 tabular-nums">
                                · {spotlightDraft.chapterCount} 章剧情
                              </span>
                            ) : null}
                          </div>

                          {/* 拆解剧情简介（核心判断信息） */}
                          <p className="text-[13.5px] sm:text-sm text-[#FAF6EE] leading-relaxed line-clamp-2">
                            {spotlightDraft.summary || spotlightDraft.originalTitle}
                          </p>

                          {/* 原声台词钩子 */}
                          {showQuote ? (
                            <blockquote className="border-l-2 border-[#D4913B]/55 pl-2.5 book-serif italic text-xs text-white/65 line-clamp-1">
                              「{spotlightDraft.hookQuote}」
                            </blockquote>
                          ) : null}

                          <div className="flex flex-wrap items-center gap-4 pt-1">
                            <button
                              type="button"
                              disabled={st?.status === 'starting' || st?.status === 'writing'}
                              onClick={(e) => void triggerWriteInPlace(spotlightDraft, e)}
                              className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-full text-xs font-semibold cursor-pointer shadow-md transition-all ${
                                st?.status === 'writing'
                                  ? 'bg-[#D4913B]/20 text-[#F1D3A2] border border-[#D4913B]/45 cursor-default'
                                  : st?.status === 'ready'
                                    ? 'bg-emerald-500/20 text-emerald-200 border border-emerald-400/40'
                                    : 'bg-[var(--accent)] hover:brightness-110 text-[var(--on-accent)]'
                              }`}
                            >
                              {st?.status === 'starting' || st?.status === 'writing' ? (
                                <>
                                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                                  {st.status === 'starting' ? '正在提交…' : '已开始执笔'}
                                </>
                              ) : st?.status === 'ready' ? (
                                <>
                                  <Check className="w-3.5 h-3.5" />
                                  翻开阅读
                                </>
                              ) : (
                                <>
                                  <Feather className="w-3.5 h-3.5" />
                                  立即执笔成书
                                </>
                              )}
                            </button>
                            <button
                              type="button"
                              onClick={() => navigate(`/item/${spotlightDraft.id}`)}
                              className="text-xs text-white/60 hover:text-white cursor-pointer transition-colors"
                            >
                              先看 {spotlightDraft.chapterCount || ''} 幕分镜 →
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })()
                ) : (
                  <div className="text-xs text-white/45 py-6">片库已拆解作品都会自动出现在选稿台里。</div>
                )}
              </div>

              {/* 右 5 列：按情绪盲抽「未成书」 */}
              <div className="lg:col-span-5 rounded-2xl border border-white/[0.08] bg-white/[0.02] p-5 sm:p-6 flex flex-col justify-between gap-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-white">按情绪盲抽「未成书」</h3>
                  <button
                    type="button"
                    onClick={() => jumpToDraftMood('')}
                    className="text-xs text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    按条件筛选全部 →
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  {MOOD_ITEMS.map((m) => {
                    const cnt = moodCounts?.[m.key];
                    return (
                      <button
                        key={m.key}
                        type="button"
                        onClick={() => jumpToDraftMood(m.key)}
                        className="group text-left rounded-xl border border-white/[0.08] bg-white/[0.025] hover:bg-white/[0.06] hover:border-[#D4913B]/45 px-4 py-3.5 cursor-pointer transition-all space-y-1"
                      >
                        <div className="text-[13px] font-semibold text-white group-hover:text-[#F1D8B0] transition-colors">
                          {m.title}
                        </div>
                        <div className="text-[11px] text-white/45 tabular-nums">
                          {m.subtitle}
                          {typeof cnt === 'number' ? ` · ${cnt.toLocaleString()} 部` : ''}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            </section>
          ) : null}
        </div>
      ) : (
        /* =================================================================
         * 视图 B：未成书 · 选稿台（按情绪挑手稿，台词金句卡片 + 一键执笔成书）
         * ================================================================= */
        <div className="space-y-6">
          {/* 情绪盲抽筛选行（极简文字分段，零厚重胶囊墙） */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-5 text-xs">
              <button
                type="button"
                onClick={() => {
                  setDraftMood('');
                  setDraftRandom(false);
                  setPage(0);
                }}
                className={`cursor-pointer transition-colors ${
                  draftMood === '' ? 'text-white font-semibold' : 'text-[var(--text-dim)] hover:text-white'
                }`}
              >
                全部待写
                {typeof unwrittenTotal === 'number' ? (
                  <span className="ml-1 text-white/40 font-mono tabular-nums">{unwrittenTotal.toLocaleString()}</span>
                ) : null}
              </button>
              {MOOD_ITEMS.map((m) => {
                const cnt = moodCounts?.[m.key];
                const active = draftMood === m.key;
                return (
                  <button
                    key={m.key}
                    type="button"
                    onClick={() => {
                      setDraftMood(m.key);
                      setDraftRandom(m.key === 'dialogue');
                      setPage(0);
                    }}
                    className={`cursor-pointer transition-colors ${
                      active ? 'text-[#E6BC7B] font-semibold' : 'text-[var(--text-dim)] hover:text-white'
                    }`}
                  >
                    {m.title}
                    {typeof cnt === 'number' ? (
                      <span className="ml-1 text-white/35 font-mono tabular-nums">{cnt.toLocaleString()}</span>
                    ) : null}
                  </button>
                );
              })}
            </div>
            {paging}
          </div>

          {channels.length > 1 ? (
            <ContentChannels
              channels={channels}
              value={contentType}
              total={contentType ? undefined : data?.total}
              onChange={(key) => {
                setContentType(key);
                setPage(0);
              }}
            />
          ) : null}

          {isError ? (
            <EmptyGlassState
              title="选稿台暂时无法加载"
              action={<GlassCapsule onClick={() => void refetch()}>重新加载</GlassCapsule>}
            />
          ) : isLoading && !books.length ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="h-36 rounded-2xl glass-shimmer" />
              ))}
            </div>
          ) : books.length === 0 ? (
            <EmptyGlassState
              icon={<Feather className="w-6 h-6" />}
              title="这个题材下暂时没有未成书的手稿"
              desc="换一个情绪维度，或清空搜索词看看。"
              action={
                draftMood || q || contentType ? (
                  <button
                    type="button"
                    onClick={() => {
                      setDraftMood('');
                      setQ('');
                      setContentType('');
                      setPage(0);
                    }}
                    className="text-xs text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    查看全部待写作品 →
                  </button>
                ) : undefined
              }
            />
          ) : (
            <div
              className={`grid grid-cols-1 md:grid-cols-2 gap-4 transition-opacity duration-200 ${
                isPlaceholderData ? 'opacity-65' : 'opacity-100'
              }`}
            >
              {books.map((draft) => {
                const art =
                  (draft.poster && !failedCovers.has(draft.poster) ? draft.poster : '') ||
                  (draft.fanart && !failedCovers.has(draft.fanart) ? draft.fanart : '');
                const st = writingState[draft.id];
                const hasSummary = Boolean(draft.summary);
                const showQuote =
                  Boolean(draft.hookQuote) &&
                  draft.hookQuote !== draft.summary &&
                  draft.hookQuote !== draft.originalTitle;

                return (
                  <article
                    key={draft.canonicalKey}
                    className={`group rounded-2xl border p-4 sm:p-5 flex items-stretch gap-4 transition-all ${
                      st?.status === 'writing'
                        ? 'border-[#D4913B]/40 bg-[#1B1522]/75'
                        : 'border-white/[0.08] hover:border-[#D4913B]/40 bg-white/[0.02] hover:bg-white/[0.035]'
                    }`}
                  >
                    {/* 左侧未成书手稿封面（点击看原片详情） */}
                    <div
                      onClick={() => navigate(`/item/${draft.id}`)}
                      title="查看原片详情与分镜"
                      className="relative w-22 sm:w-24 aspect-[2/3] shrink-0 rounded-r-lg rounded-l-[2px] overflow-hidden bg-[#181421] border border-white/10 cursor-pointer"
                    >
                      {art ? (
                        <img
                          src={transport.resolveMediaUrl(art)}
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0) markCoverFailed(art);
                          }}
                          onError={() => markCoverFailed(art)}
                          alt=""
                          loading="lazy"
                          className="w-full h-full object-cover object-[50%_20%] opacity-85 group-hover:scale-105 transition-transform duration-500"
                        />
                      ) : (
                        <div className="w-full h-full bg-gradient-to-br from-[#2B1F36] to-[#13101A]" />
                      )}
                      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent" />
                      <span className="absolute bottom-1.5 left-2 text-[10px] font-mono text-[#E6BC7B] tabular-nums">
                        {draft.chapterCount} 章
                      </span>
                    </div>

                    {/* 右侧清晰四层审稿信息：演员+番号+章数 / 拆解剧情简介 / 原声钩子 / 原地执笔 */}
                    <div className="min-w-0 flex-1 flex flex-col justify-between gap-2.5">
                      <div className="space-y-2">
                        {/* 1. 番号 · 女优/演员 · 章数与收藏标记 */}
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <div className="min-w-0 flex items-center gap-2 truncate">
                            <span className="font-mono text-[#D289A4] shrink-0">{draft.number}</span>
                            {draft.actors.length > 0 ? (
                              <span className="text-white/90 font-medium truncate">
                                {draft.actors.slice(0, 3).join(' · ')}
                              </span>
                            ) : null}
                          </div>
                          <div className="shrink-0 flex items-center gap-2 text-[11px] tabular-nums">
                            {draft.isFavorite ? (
                              <span className="text-[#E3A65B]">已收藏</span>
                            ) : null}
                            <span className="text-white/45">{draft.chapterCount} 幕</span>
                          </div>
                        </div>

                        {/* 2. 拆解总结的剧情简介（主判断依据） */}
                        <p className="text-[13.5px] text-[#FAF6EE] leading-[1.6] line-clamp-2">
                          {hasSummary ? draft.summary : draft.originalTitle}
                        </p>

                        {/* 3. 一句原声台词钩子（极淡暗金竖线，不喧宾夺主） */}
                        {showQuote ? (
                          <div className="border-l-2 border-[#D4913B]/45 pl-2.5 book-serif italic text-[12px] text-white/58 line-clamp-1">
                            「{draft.hookQuote}」
                          </div>
                        ) : null}
                      </div>

                      {/* 4. 底部操作栏：原片入口 + 原地触发后台执笔（绝不强行跳走） */}
                      <div className="flex items-center justify-between gap-3 pt-1.5 border-t border-white/[0.05]">
                        <button
                          type="button"
                          onClick={() => navigate(`/item/${draft.id}`)}
                          className="min-w-0 text-left text-[11px] text-white/42 hover:text-white/85 truncate cursor-pointer transition-colors"
                          title={draft.originalTitle}
                        >
                          查看原片{hasSummary && draft.originalTitle ? ` · ${draft.originalTitle}` : ''}
                        </button>

                        <button
                          type="button"
                          disabled={st?.status === 'starting' || st?.status === 'writing'}
                          onClick={(e) => void triggerWriteInPlace(draft, e)}
                          className={`shrink-0 inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-medium cursor-pointer transition-all ${
                            st?.status === 'writing'
                              ? 'bg-[#D4913B]/18 text-[#F1D3A2] border border-[#D4913B]/40 cursor-default'
                              : st?.status === 'ready'
                                ? 'bg-emerald-500/18 text-emerald-200 border border-emerald-400/40'
                                : 'bg-[rgba(var(--accent-rgb),0.16)] hover:bg-[var(--accent)] text-[var(--ink)] hover:text-[var(--on-accent)] border border-[rgba(var(--ink-rgb),0.3)]'
                          }`}
                        >
                          {st?.status === 'starting' || st?.status === 'writing' ? (
                            <>
                              <RefreshCw className="w-3 h-3 animate-spin" />
                              {st.status === 'starting' ? '提交中…' : '正在执笔中'}
                            </>
                          ) : st?.status === 'ready' ? (
                            <>
                              <Check className="w-3 h-3" />
                              翻开阅读
                            </>
                          ) : (
                            <>
                              <Feather className="w-3 h-3" />
                              执笔成书
                            </>
                          )}
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}

          {paging ? <div className="flex justify-center pt-2">{paging}</div> : null}
        </div>
      )}
    </div>
  );
};
