import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Copy,
  ExternalLink,
  Film,
  Image as ImageIcon,
  Lock,
  RefreshCw,
  Search,
  Shield,
  User,
  X,
} from 'lucide-react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { transport } from '@/adapters/transport';
import {
  fetchRadarShelfDetail,
  fetchRadarShelfList,
  isRadarShelfSection,
  RADAR_SHELF_DEFAULT_LIMIT,
  RADAR_SHELF_MAX_QUERY_LEN,
  RADAR_SHELF_ROUTE,
  radarShelfItemRoute,
  refreshRadarShelfItem,
  resolveShelfImageUrl,
  type RadarShelfCounts,
  type RadarShelfItem,
  type RadarShelfMatch,
  type RadarShelfRefreshStatus,
  type RadarShelfSection,
} from '@/api/radarShelf';
import { LibraryMatch, LinkFinder } from '@/components/SourceFinder';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { copyToClipboard } from '@/utils/clipboard';

interface ShelfViewSnapshot {
  section: RadarShelfSection;
  input: string;
  query: string;
  page: number;
  scrollY: number;
}

const shelfViewCache = new Map<string, ShelfViewSnapshot>();

const SECTION_META: ReadonlyArray<{
  key: RadarShelfSection;
  label: string;
  emptyTitle: string;
  emptyDesc: string;
}> = [
  {
    key: 'missing',
    label: '待入库',
    emptyTitle: '暂无待入库资料',
    emptyDesc: '追更命中的未入库番号会整理在这里。',
  },
  {
    key: 'wanted',
    label: '想看',
    emptyTitle: '暂无想看资料',
    emptyDesc: '在追更雷达标记为想看的未入库番号会集中显示在这里。',
  },
  {
    key: 'folded',
    label: '合集',
    emptyTitle: '暂无合集资料',
    emptyDesc: '追更命中的合集与精选条目会归类在这里。',
  },
  {
    key: 'owned',
    label: '已有片源',
    emptyTitle: '暂无已有片源记录',
    emptyDesc: '片库已有本地或网盘记录的订阅番号会同步出现在这里。',
  },
];

const INITIAL_STILLS_COUNT = 8;

const MATCH_KIND_LABELS: Record<string, string> = {
  actor: '订阅演员',
  studio: '订阅片商',
  series: '订阅系列',
  director: '订阅导演',
  keyword: '订阅关键词',
  anime: '订阅动画',
  creator: '订阅创作者',
};

function formatMatchKind(kind: string): string {
  const key = kind.trim().toLowerCase();
  return MATCH_KIND_LABELS[key] || kind || '订阅规则';
}

function formatMatchSummary(match: RadarShelfMatch): string {
  const label = formatMatchKind(match.kind);
  return match.target_value ? `${label} · ${match.target_value}` : label;
}

function formatRuntime(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '';
  const mins = Math.max(1, Math.round(sec / 60));
  return `${mins} 分钟`;
}

function canSniffShelfNumber(code: string): boolean {
  const trimmed = code.trim();
  return Boolean(trimmed && !trimmed.startsWith('NONSTD-') && !/[/?#]/.test(trimmed));
}

interface ClassifiedError {
  kind: 'auth' | 'forbidden' | 'not_found' | 'timeout' | 'network';
  title: string;
  desc: string;
}

function classifyShelfError(err: unknown, context: 'list' | 'detail'): ClassifiedError {
  let status: number | null = null;
  if (err && typeof err === 'object') {
    const rec = err as Record<string, unknown>;
    const raw =
      rec.status ??
      rec.statusCode ??
      (rec.response && typeof rec.response === 'object'
        ? (rec.response as Record<string, unknown>).status
        : undefined);
    if (typeof raw === 'number' && Number.isFinite(raw)) {
      status = raw;
    }
  }
  const message = err instanceof Error ? err.message : '';
  if (status === null && message) {
    const matched = message.match(/\b(401|403|404|408|429|500|502|503|504)\b/);
    if (matched) status = Number(matched[1]);
  }
  if (status === 401) {
    return {
      kind: 'auth',
      title: '登录状态已失效',
      desc: '请重新登录后再查看订阅资料。',
    };
  }
  if (status === 403) {
    return {
      kind: 'forbidden',
      title: '暂无访问权限',
      desc: '当前账号没有查看此订阅资料的权限，如需开通请联系管理员。',
    };
  }
  if (status === 404 && context === 'detail') {
    return {
      kind: 'not_found',
      title: '未找到该番号的订阅资料',
      desc: '该记录可能尚未进入订阅资料库，或已被清理。',
    };
  }
  if (
    status === 408 ||
    status === 504 ||
    (err instanceof Error && (err.name === 'AbortError' || /timeout|timed out|超时/i.test(message)))
  ) {
    return {
      kind: 'timeout',
      title: '网络响应较慢',
      desc: '服务器暂时未及时返回数据，请稍后点击重试。',
    };
  }
  return {
    kind: 'network',
    title: context === 'detail' ? '资料加载失败' : '订阅资料加载失败',
    desc: '当前网络不稳定或服务暂时不可用，请稍后重试。',
  };
}

function getScrollContainer(el: HTMLElement | null): HTMLElement | Window {
  let cur = el?.parentElement ?? null;
  while (cur) {
    const style = window.getComputedStyle(cur);
    if (/(auto|scroll)/.test(style.overflowY) && cur.scrollHeight > cur.clientHeight + 2) {
      return cur;
    }
    cur = cur.parentElement;
  }
  return window;
}

function readScrollTop(target: HTMLElement | Window): number {
  return target === window ? window.scrollY : (target as HTMLElement).scrollTop;
}

function writeScrollTop(target: HTMLElement | Window, top: number): void {
  const safeTop = Math.max(0, Math.floor(top));
  if (target === window) {
    window.scrollTo({ top: safeTop, behavior: 'auto' });
  } else {
    (target as HTMLElement).scrollTop = safeTop;
  }
}

function buildPageNumbers(currentPage: number, totalPages: number): Array<number | 'ellipsis'> {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, i) => i);
  }
  const pages: Array<number | 'ellipsis'> = [0];
  const start = Math.max(1, currentPage - 1);
  const end = Math.min(totalPages - 2, currentPage + 1);
  if (start > 1) pages.push('ellipsis');
  for (let p = start; p <= end; p += 1) {
    pages.push(p);
  }
  if (end < totalPages - 2) pages.push('ellipsis');
  pages.push(totalPages - 1);
  return pages;
}

interface ShelfImageProps {
  src: string;
  alt: string;
  fallbackCode?: string;
  fallbackNote?: string;
  aspectClass?: string;
  imgClassName?: string;
  compactFallback?: boolean;
  onLoadSuccess?: () => void;
  onLoadError?: () => void;
}

function ShelfImage({
  src,
  alt,
  fallbackCode,
  fallbackNote,
  aspectClass = 'aspect-[3/4]',
  imgClassName = 'object-cover',
  compactFallback = false,
  onLoadSuccess,
  onLoadError,
}: ShelfImageProps) {
  const resolved = useMemo(() => resolveShelfImageUrl(src), [src]);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setLoaded(false);
    setFailed(false);
  }, [resolved]);

  const showFallback = !resolved || failed;

  return (
    <div className={`relative w-full overflow-hidden bg-[var(--card-hi)] ${aspectClass}`}>
      {!showFallback && !loaded && (
        <div aria-hidden="true" className="absolute inset-0 glass-shimmer" />
      )}
      {!showFallback ? (
        <img
          src={resolved}
          alt={alt}
          loading="lazy"
          decoding="async"
          onLoad={(e) => {
            if (e.currentTarget.naturalWidth === 0) {
              setFailed(true);
              onLoadError?.();
              return;
            }
            setLoaded(true);
            onLoadSuccess?.();
          }}
          onError={() => {
            setFailed(true);
            onLoadError?.();
          }}
          className={`w-full h-full transition-opacity duration-300 ${imgClassName} ${loaded ? 'opacity-100' : 'opacity-0'}`}
        />
      ) : (
        <div className="absolute inset-0 flex flex-col items-center justify-center text-center p-3 gap-1.5 bg-[var(--card-hi)]">
          <div className="w-9 h-9 rounded-xl bg-[var(--soft)] text-[var(--ink)] flex items-center justify-center shrink-0">
            {compactFallback ? <ImageIcon className="size-4" /> : <Film className="size-4" />}
          </div>
          {fallbackCode ? (
            <span className="text-xs font-semibold tracking-wide text-[var(--text-primary)] break-all line-clamp-2 px-1">
              {fallbackCode}
            </span>
          ) : null}
          <span className="text-[11px] text-[var(--text-dim)] line-clamp-1 px-1">
            {failed ? '图片暂不可用' : fallbackNote || '暂无封面'}
          </span>
        </div>
      )}
    </div>
  );
}

function ShelfCard({ item, onSelect }: { item: RadarShelfItem; onSelect: (number: string) => void }) {
  const trimmedTitle = item.title.trim();
  const trimmedNumber = item.number.trim();
  const hasDistinctTitle = Boolean(trimmedTitle && trimmedTitle !== trimmedNumber);
  const displayTitle = trimmedTitle || trimmedNumber || '未命名资料';
  const actorsText =
    item.actors.length > 0
      ? item.actors.length > 2
        ? `${item.actors.slice(0, 2).join(' / ')} 等 ${item.actors.length} 人`
        : item.actors.join(' / ')
      : '';
  const firstMatch = item.matches[0];
  const runtimeLabel = formatRuntime(item.runtime_sec);
  const hasStatusBadge = item.owned || item.wanted || item.folded;

  return (
    <button
      type="button"
      onClick={() => onSelect(item.number)}
      className="glass-card edge-light-subtle overflow-hidden text-left flex flex-col cursor-pointer select-none min-w-0 w-full transition-transform active:scale-[0.99] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
    >
      <div className="relative w-full">
        <ShelfImage
          src={item.cover}
          alt={displayTitle}
          fallbackNote="暂无封面"
          aspectClass="aspect-[3/4]"
        />
        {hasStatusBadge ? (
          <div className="absolute top-2 inset-x-2 flex flex-wrap justify-end gap-1 pointer-events-none">
            {item.owned ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.3)] backdrop-blur-sm">
                已有片源
              </span>
            ) : item.wanted ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.3)] backdrop-blur-sm">
                想看
              </span>
            ) : null}
            {item.folded ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-[var(--bg-root)]/80 text-[var(--text-dim)] border border-[var(--stroke)] backdrop-blur-sm">
                合集
              </span>
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="p-2.5 sm:p-3 flex flex-col gap-1 grow min-w-0">
        {hasDistinctTitle && trimmedNumber ? (
          <span className="text-[11px] font-semibold tracking-wide text-[var(--ink)] truncate">
            {trimmedNumber}
          </span>
        ) : null}

        <h3
          title={displayTitle}
          className="text-[13px] font-semibold leading-snug text-[var(--text-primary)] line-clamp-2 break-words [overflow-wrap:anywhere]"
        >
          {displayTitle}
        </h3>

        {actorsText ? (
          <p className="text-[11px] text-[var(--text-dim)] truncate" title={item.actors.join(' / ')}>
            {actorsText}
          </p>
        ) : firstMatch ? (
          <p className="text-[11px] text-[var(--text-dim)] truncate" title={formatMatchSummary(firstMatch)}>
            {formatMatchSummary(firstMatch)}
          </p>
        ) : null}

        {item.studio ? (
          <p className="text-[11px] text-[var(--text-dim)] truncate" title={item.studio}>
            {item.studio}
          </p>
        ) : null}

        {item.release_date || runtimeLabel ? (
          <div className="mt-auto pt-1 flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 text-[11px] text-[var(--text-dim)] tabular-nums min-w-0">
            {item.release_date ? (
              <span className="shrink-0 whitespace-nowrap">{item.release_date}</span>
            ) : (
              <span />
            )}
            {runtimeLabel ? (
              <span className="shrink-0 whitespace-nowrap">{runtimeLabel}</span>
            ) : null}
          </div>
        ) : null}
      </div>
    </button>
  );
}

interface RefreshFeedback {
  status: RadarShelfRefreshStatus | 'error';
  message: string;
}

function describeRefreshResult(status: RadarShelfRefreshStatus): string {
  switch (status) {
    case 'arrived':
      return '片库已找到对应片源，可点击查看片库版本。';
    case 'ok':
      return '已按番号补全资料。';
    case 'partial':
      return '已补回部分字段，原有资料已保留。';
    case 'empty':
      return '资料站暂未查到更多信息，原有资料保持不变。';
    case 'offline':
      return '资料站当前离线或超时，原有资料保持不变。';
  }
}

function RadarShelfDetailView({
  number,
  scope,
  isAdmin,
  fromShelfList,
  onBackToList,
}: {
  number: string;
  scope: string;
  isAdmin: boolean;
  fromShelfList: boolean;
  onBackToList: () => void;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { bossMode, openLightbox, pushToast } = useApp();
  const [coverReady, setCoverReady] = useState(false);
  const [coverFailed, setCoverFailed] = useState(false);
  const [plotExpanded, setPlotExpanded] = useState(false);
  const [showAllStills, setShowAllStills] = useState(false);
  const [refreshFeedback, setRefreshFeedback] = useState<RefreshFeedback | null>(null);

  const detailQuery = useQuery({
    queryKey: ['radar-shelf-detail', scope, number],
    queryFn: () => fetchRadarShelfDetail(number),
    enabled: Boolean(number) && !bossMode,
    retry: false,
    staleTime: 0,
  });

  const active = useRef(false);
  useLayoutEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, [scope, number]);

  const refreshMut = useMutation({
    mutationFn: (targetNumber: string) => refreshRadarShelfItem(targetNumber),
    onSuccess: (res, requestedNumber) => {
      if (!active.current) return;
      const msg = describeRefreshResult(res.status);
      setRefreshFeedback({ status: res.status, message: msg });
      // The service returns the entire, freshly authorized card, including prior details
      // on partial or offline results. Never re-add a removed source from a stale copy.
      if (res.item?.number === requestedNumber) {
        qc.setQueryData(['radar-shelf-detail', scope, requestedNumber], res.item);
        void qc.invalidateQueries({ queryKey: ['radar-shelf-list', scope] });
      }
      if (res.status === 'ok' || res.status === 'arrived') pushToast(msg, 'accent');
      else pushToast(msg);
    },
    onError: (err) => {
      if (!active.current) return;
      const classified = classifyShelfError(err, 'detail');
      if (['not_found', 'auth', 'forbidden'].includes(classified.kind)) {
        void qc.invalidateQueries({ queryKey: ['radar-shelf-list', scope] });
        void detailQuery.refetch();
        return;
      }
      const msg =
        classified.kind === 'timeout'
            ? '补资料请求超时，原有资料已保留，可稍后再试。'
            : '补资料未能完成，原有资料已保留，请稍后重试。';
      setRefreshFeedback({ status: 'error', message: msg });
      pushToast(msg);
    },
  });

  const detail = detailQuery.data;
  const resolvedCover = useMemo(() => resolveShelfImageUrl(detail?.cover), [detail?.cover]);
  const stillEntries = useMemo(() => {
    if (!detail?.stills.length) return [];
    return detail.stills
      .map((raw) => ({ raw, url: resolveShelfImageUrl(raw) }))
      .filter((entry) => Boolean(entry.url));
  }, [detail?.stills]);

  useEffect(() => {
    setCoverReady(false);
    setCoverFailed(false);
  }, [resolvedCover]);

  const handleCopyNumber = useCallback(
    async (value: string) => {
      if (!value) return;
      if (await copyToClipboard(value)) {
        pushToast('已复制番号', 'accent');
      } else {
        const { showManualCopyDialog } = await import('@/components/ui/ConfirmDialog');
        await showManualCopyDialog(value);
      }
    },
    [pushToast],
  );

  const openStillsLightbox = useCallback(
    (index: number) => {
      if (!detail || !stillEntries.length) return;
      openLightbox(
        stillEntries.map((entry) => ({ url: entry.url, title: detail.number })),
        index,
      );
    },
    [detail, openLightbox, stillEntries],
  );

  const openCoverLightbox = useCallback(() => {
    if (!detail || !resolvedCover || !coverReady) return;
    openLightbox([{ url: resolvedCover, title: detail.number }], 0);
  }, [coverReady, detail, openLightbox, resolvedCover]);

  if (detailQuery.isPending) {
    return (
      <div className="space-y-4">
        {!fromShelfList ? (
          <div className="flex items-center justify-between gap-2">
            <GlassCapsule size="sm" onClick={onBackToList}>
              全部订阅资料
            </GlassCapsule>
          </div>
        ) : null}
        <div className="glass-card p-3.5 sm:p-5">
          <div className="flex items-start gap-3.5 md:grid md:grid-cols-[210px_1fr] md:gap-6">
            <SkeletonBlock className="w-[108px] sm:w-[144px] md:w-full shrink-0 aspect-[3/4]" />
            <div className="space-y-3 flex-1 min-w-0">
              <SkeletonBlock className="h-5 w-28" />
              <SkeletonBlock className="h-7 w-4/5" />
              <SkeletonBlock className="h-4 w-full" />
              <SkeletonBlock className="h-4 w-5/6" />
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 pt-2">
                <SkeletonBlock className="h-9" />
                <SkeletonBlock className="h-9" />
                <SkeletonBlock className="h-9" />
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (detailQuery.isError || !detail) {
    const classified = classifyShelfError(detailQuery.error, 'detail');
    const canRetry = classified.kind !== 'not_found' && classified.kind !== 'forbidden';
    return (
      <div className="space-y-4">
        {!fromShelfList ? (
          <div className="flex items-center justify-between gap-2">
            <GlassCapsule size="sm" onClick={onBackToList}>
              全部订阅资料
            </GlassCapsule>
          </div>
        ) : null}
        <EmptyGlassState
          icon={classified.kind === 'forbidden' ? <Lock className="size-5" /> : <AlertCircle className="size-5" />}
          title={classified.title}
          desc={classified.desc}
          action={
            canRetry || !fromShelfList ? (
              <div className="flex flex-wrap items-center justify-center gap-2">
                {canRetry ? (
                  <PrimaryCta size="sm" onClick={() => void detailQuery.refetch()}>
                    重新加载
                  </PrimaryCta>
                ) : null}
                {!fromShelfList ? (
                  <GlassCapsule size="sm" onClick={onBackToList}>
                    全部订阅资料
                  </GlassCapsule>
                ) : null}
              </div>
            ) : undefined
          }
        />
      </div>
    );
  }

  const trimmedTitle = detail.title.trim();
  const trimmedNumber = detail.number.trim();
  const hasDistinctTitle = Boolean(trimmedTitle && trimmedTitle !== trimmedNumber);
  const displayTitle = trimmedTitle || trimmedNumber;
  const runtimeLabel = formatRuntime(detail.runtime_sec);
  const sniffCode = detail.number.trim();
  const canSniff = canSniffShelfNumber(sniffCode);
  const hasCatalogItem = detail.item_id > 0;
  const isUnowned = !detail.owned;
  const showLinkFinder = isUnowned && canSniff;
  const showPoster = Boolean(resolvedCover) && !coverFailed;
  const trimmedPlot = detail.plot.trim();
  const isLongPlot = trimmedPlot.length > 160 || trimmedPlot.split(/\r?\n/).length > 4;
  const visibleStills = showAllStills ? stillEntries : stillEntries.slice(0, INITIAL_STILLS_COUNT);
  const hiddenStillsCount = Math.max(0, stillEntries.length - visibleStills.length);

  const facts: Array<{ label: string; value: string }> = [
    detail.release_date ? { label: '发行日期', value: detail.release_date } : null,
    runtimeLabel ? { label: '片长', value: runtimeLabel } : null,
    detail.studio ? { label: '片商', value: detail.studio } : null,
    detail.publisher ? { label: '发行商', value: detail.publisher } : null,
    detail.series ? { label: '系列', value: detail.series } : null,
    detail.director ? { label: '导演', value: detail.director } : null,
    detail.sources.length > 0 ? { label: '资料来源', value: detail.sources.join(' · ') } : null,
  ].filter((entry): entry is NonNullable<typeof entry> => entry !== null);

  return (
    <div className="space-y-3.5 sm:space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {!fromShelfList ? (
          <GlassCapsule size="sm" onClick={onBackToList}>
            全部订阅资料
          </GlassCapsule>
        ) : null}
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <span
            className={
              detail.owned
                ? 'px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.28)]'
                : 'px-2.5 py-0.5 rounded-full bg-[var(--card-hi)] text-[var(--text-dim)] border border-[var(--stroke)]'
            }
          >
            {detail.owned ? '已有片源' : '待入库'}
          </span>
          {detail.wanted ? (
            <span className="px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.28)]">
              想看
            </span>
          ) : null}
          {detail.folded ? (
            <span className="px-2.5 py-0.5 rounded-full bg-[var(--card-hi)] text-[var(--text-dim)] border border-[var(--stroke)]">
              合集
            </span>
          ) : null}
          {!showPoster ? (
            <span className="px-2.5 py-0.5 rounded-full bg-[var(--card-hi)] text-[var(--text-dim)] border border-[var(--stroke)]">
              {coverFailed ? '封面暂不可用' : '暂无封面'}
            </span>
          ) : null}
        </div>
      </div>

      {/* Hero: Content-first Cover, Title, Facts, Plot, Actors & Matches */}
      <section className="glass-card edge-light-subtle p-3.5 sm:p-5">
        <div
          className={
            showPoster
              ? 'space-y-3.5 md:space-y-0 md:grid md:grid-cols-[210px_1fr] lg:grid-cols-[236px_1fr] md:grid-rows-[auto_1fr] md:gap-x-6 md:gap-y-3.5 md:items-start'
              : 'space-y-3.5'
          }
        >
          {showPoster ? (
            <div className="flex items-start gap-3.5 md:contents">
              <div className="w-[108px] sm:w-[144px] md:w-full shrink-0 md:col-start-1 md:row-span-2">
                <div className="relative w-full rounded-xl sm:rounded-2xl overflow-hidden border border-[var(--stroke)]">
                  <ShelfImage
                    src={detail.cover}
                    alt={displayTitle}
                    fallbackNote="暂无封面"
                    aspectClass="aspect-[3/4]"
                    onLoadSuccess={() => setCoverReady(true)}
                    onLoadError={() => setCoverFailed(true)}
                  />
                  {coverReady && resolvedCover ? (
                    <button
                      type="button"
                      onClick={openCoverLightbox}
                      className="absolute inset-0 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--ink)]"
                      aria-label={`查看大图 ${detail.number}`}
                    />
                  ) : null}
                </div>
              </div>

              <div className="min-w-0 flex-1 space-y-1.5 md:col-start-2 md:row-start-1">
                {hasDistinctTitle && trimmedNumber ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="px-2 py-0.5 rounded-full text-xs font-semibold tracking-wide bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.26)]">
                      {trimmedNumber}
                    </span>
                  </div>
                ) : null}
                <h1 className="text-base sm:text-xl lg:text-2xl font-bold tracking-tight text-[var(--text-primary)] leading-snug break-words [overflow-wrap:anywhere]">
                  {displayTitle}
                </h1>
                {detail.original_title && detail.original_title.trim() !== displayTitle ? (
                  <p className="text-xs text-[var(--text-dim)] break-words [overflow-wrap:anywhere] leading-relaxed">
                    原题：{detail.original_title}
                  </p>
                ) : null}
              </div>
            </div>
          ) : (
            <div className="min-w-0 space-y-1.5">
              {hasDistinctTitle && trimmedNumber ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="px-2 py-0.5 rounded-full text-xs font-semibold tracking-wide bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.26)]">
                    {trimmedNumber}
                  </span>
                </div>
              ) : null}
              <h1 className="text-lg sm:text-xl lg:text-2xl font-bold tracking-tight text-[var(--text-primary)] leading-snug break-words [overflow-wrap:anywhere]">
                {displayTitle}
              </h1>
              {detail.original_title && detail.original_title.trim() !== displayTitle ? (
                <p className="text-xs text-[var(--text-dim)] break-words [overflow-wrap:anywhere] leading-relaxed">
                  原题：{detail.original_title}
                </p>
              ) : null}
            </div>
          )}

          <div className={`min-w-0 space-y-3.5 ${showPoster ? 'md:col-start-2 md:row-start-2' : ''}`}>
            {facts.length > 0 ? (
              <dl className="grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-2 text-xs py-2.5 border-y border-[var(--stroke)]">
                {facts.map((fact) => (
                  <div key={fact.label} className="min-w-0">
                    <dt className="text-[11px] text-[var(--text-dim)]">{fact.label}</dt>
                    <dd className="text-[var(--text-primary)] font-medium break-words [overflow-wrap:anywhere] mt-0.5 tabular-nums">
                      {fact.value}
                    </dd>
                  </div>
                ))}
              </dl>
            ) : null}

            {trimmedPlot ? (
              <div className="space-y-1">
                <h2 className="text-xs font-semibold text-[var(--text-dim)]">剧情简介</h2>
                <p
                  className={`text-[13px] sm:text-sm leading-relaxed text-[var(--text-primary)] whitespace-pre-line break-words [overflow-wrap:anywhere] ${
                    isLongPlot && !plotExpanded ? 'line-clamp-4' : ''
                  }`}
                >
                  {trimmedPlot}
                </p>
                {isLongPlot ? (
                  <button
                    type="button"
                    onClick={() => setPlotExpanded((prev) => !prev)}
                    className="text-xs text-[var(--ink)] cursor-pointer hover:underline"
                  >
                    {plotExpanded ? '收起简介' : '展开全文'}
                  </button>
                ) : null}
              </div>
            ) : null}

            {detail.actors.length > 0 || detail.matches.length > 0 || detail.tags.length > 0 ? (
              <div className="space-y-2 pt-0.5">
                {detail.actors.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] font-medium text-[var(--text-dim)] mr-0.5 shrink-0">主演</span>
                    {detail.actors.map((actor) => (
                      <span
                        key={actor}
                        className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs bg-[var(--card-hi)] text-[var(--text-primary)] border border-[var(--stroke)]"
                      >
                        <User className="size-3 text-[var(--ink)]" />
                        {actor}
                      </span>
                    ))}
                  </div>
                ) : null}

                {detail.matches.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] font-medium text-[var(--text-dim)] mr-0.5 shrink-0">追更命中</span>
                    {detail.matches.map((match, idx) => (
                      <span
                        key={`${match.kind}:${match.target_value}:${idx}`}
                        className="px-2.5 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.22)]"
                      >
                        {formatMatchSummary(match)}
                      </span>
                    ))}
                  </div>
                ) : null}

                {detail.tags.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] font-medium text-[var(--text-dim)] mr-0.5 shrink-0">标签</span>
                    {detail.tags.map((tag) => (
                      <span
                        key={tag}
                        className="px-2.5 py-0.5 rounded-full text-[11px] bg-[var(--card-hi)] text-[var(--text-dim)] border border-[var(--stroke)]"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        </div>
      </section>

      {/* Stills Gallery */}
      {stillEntries.length > 0 ? (
        <section className="glass-card edge-light-subtle p-3.5 sm:p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              剧照 <span className="text-xs font-normal text-[var(--text-dim)] tabular-nums">{stillEntries.length}</span>
            </h2>
            {stillEntries.length > INITIAL_STILLS_COUNT ? (
              <button
                type="button"
                onClick={() => setShowAllStills((prev) => !prev)}
                className="text-xs text-[var(--ink)] cursor-pointer hover:underline"
              >
                {showAllStills ? '收起剧照' : `展开全部 ${stillEntries.length} 张`}
              </button>
            ) : null}
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2 sm:gap-3">
            {visibleStills.map((entry, idx) => (
              <button
                key={`${entry.raw}-${idx}`}
                type="button"
                onClick={() => openStillsLightbox(idx)}
                className="rounded-xl overflow-hidden border border-[var(--stroke)] bg-[var(--card-hi)] cursor-pointer text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)] active:scale-[0.99] transition-transform"
                aria-label={`查看剧照 ${idx + 1}`}
              >
                <ShelfImage
                  src={entry.raw}
                  alt={`${detail.number} 剧照 ${idx + 1}`}
                  aspectClass="aspect-[16/10]"
                  compactFallback
                  fallbackNote="剧照暂不可用"
                />
              </button>
            ))}
          </div>
          {hiddenStillsCount > 0 ? (
            <div className="flex justify-center pt-0.5">
              <GlassCapsule size="sm" onClick={() => setShowAllStills(true)}>
                展开其余 {hiddenStillsCount} 张剧照
              </GlassCapsule>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* Compact Source & Actions Zone */}
      <section className="glass-card edge-light-subtle p-3.5 sm:p-4 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">来源与操作</h2>
            <span className="text-[11px] text-[var(--text-dim)]">
              {detail.owned
                ? hasCatalogItem
                  ? '片库已有记录，不保证当前在线'
                  : '已标记有片源，暂未关联片库条目'
                : hasCatalogItem
                  ? '片库已有条目，尚未到片'
                  : '暂无可用片源'}
            </span>
          </div>
          <button
            type="button"
            onClick={() => navigate('/radar')}
            className="text-xs text-[var(--ink)] cursor-pointer hover:underline shrink-0"
          >
            追更雷达
          </button>
        </div>

        <div className="space-y-2.5 text-xs text-[var(--text-dim)]">
          {showLinkFinder ? (
            <LinkFinder key={`${scope}:${sniffCode}`} code={sniffCode} scope={scope} />
          ) : null}

          {hasCatalogItem || !showLinkFinder || isAdmin ? (
            <div className="flex flex-wrap items-center gap-2">
              {detail.owned && hasCatalogItem ? (
                <PrimaryCta size="sm" onClick={() => navigate(`/item/${detail.item_id}`)}>
                  <ExternalLink className="size-3.5" />
                  查看片库版本
                </PrimaryCta>
              ) : null}

              {isUnowned && hasCatalogItem ? (
                <PrimaryCta size="sm" onClick={() => navigate(`/item/${detail.item_id}`)}>
                  <ExternalLink className="size-3.5" />
                  前往片库详情指定文件
                </PrimaryCta>
              ) : null}

              {!showLinkFinder ? (
                <GlassCapsule size="sm" onClick={() => void handleCopyNumber(detail.number)}>
                  <Copy className="size-3.5" />
                  复制番号
                </GlassCapsule>
              ) : null}

              {isAdmin ? (
                <>
                  <GlassCapsule
                    size="sm"
                    disabled={refreshMut.isPending || detailQuery.isFetching}
                    onClick={() => {
                      setRefreshFeedback(null);
                      refreshMut.mutate(detail.number);
                    }}
                  >
                    <RefreshCw className={`size-3.5 ${refreshMut.isPending ? 'animate-spin' : ''}`} />
                    {refreshMut.isPending ? '正在补资料…' : '按番号补资料'}
                  </GlassCapsule>
                  <span className="text-[11px] text-[var(--text-dim)]">
                    使用番号查询已配置资料站
                  </span>
                </>
              ) : null}
            </div>
          ) : null}

          {isUnowned && !hasCatalogItem && isAdmin ? (
            <LibraryMatch
              key={`${scope}:${detail.number}`}
              shelf={{ number: detail.number, title: detail.title }}
              scope={scope}
            />
          ) : null}

          {refreshFeedback ? (
            <p
              role="status"
              className="text-xs px-3 py-2 rounded-xl bg-[var(--card-hi)] border border-[var(--stroke)] text-[var(--text-primary)]"
            >
              {refreshFeedback.message}
            </p>
          ) : null}
        </div>
      </section>
    </div>
  );
}

function RadarShelfWorkspace({ scope, isAdmin }: { scope: string; isAdmin: boolean }) {
  const { bossMode } = useApp();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const rootRef = useRef<HTMLDivElement | null>(null);

  const activeNumber = (searchParams.get('number') || '').trim();
  const isDetail = Boolean(activeNumber);

  const initialSnapshot = useMemo<ShelfViewSnapshot>(() => {
    const cached = shelfViewCache.get(scope);
    const paramSection = searchParams.get('section');
    const paramQ = searchParams.get('q');
    const paramPage = Number(searchParams.get('page'));
    const section: RadarShelfSection = isRadarShelfSection(paramSection)
      ? paramSection
      : cached?.section || 'missing';
    const query =
      paramQ !== null
        ? paramQ.trim().slice(0, RADAR_SHELF_MAX_QUERY_LEN)
        : cached?.query || '';
    const input = paramQ !== null ? query : cached?.input ?? query;
    const page =
      Number.isFinite(paramPage) && paramPage > 0
        ? Math.floor(paramPage) - 1
        : cached?.page || 0;
    return {
      section,
      input,
      query,
      page,
      scrollY: cached?.scrollY || 0,
    };
    // Initialized per account workspace mount (key={scope}).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope]);

  const [section, setSection] = useState<RadarShelfSection>(initialSnapshot.section);
  const [input, setInput] = useState<string>(initialSnapshot.input);
  const [query, setQuery] = useState<string>(initialSnapshot.query);
  const [page, setPage] = useState<number>(initialSnapshot.page);

  const pendingScrollRestoreRef = useRef<number | null>(
    !isDetail && initialSnapshot.scrollY > 0 ? initialSnapshot.scrollY : null,
  );
  const prevIsDetailRef = useRef<boolean>(isDetail);

  // Persist current list filters & input for this account scope
  useEffect(() => {
    const prev = shelfViewCache.get(scope);
    shelfViewCache.set(scope, {
      section,
      input,
      query,
      page,
      scrollY: prev?.scrollY || 0,
    });
  }, [scope, section, input, query, page]);

  // Passively track scroll position while browsing list
  useEffect(() => {
    if (isDetail) return;
    const container = getScrollContainer(rootRef.current);
    const onScroll = () => {
      if (pendingScrollRestoreRef.current !== null) return;
      const prev = shelfViewCache.get(scope);
      shelfViewCache.set(scope, {
        section: prev?.section || section,
        input: prev?.input ?? input,
        query: prev?.query ?? query,
        page: prev?.page ?? page,
        scrollY: readScrollTop(container),
      });
    };
    container.addEventListener('scroll', onScroll, { passive: true });
    return () => container.removeEventListener('scroll', onScroll);
  }, [isDetail, scope, section, input, query, page]);

  // Handle list <-> detail scroll transitions
  useLayoutEffect(() => {
    const wasDetail = prevIsDetailRef.current;
    prevIsDetailRef.current = isDetail;
    const container = getScrollContainer(rootRef.current);
    if (isDetail) {
      writeScrollTop(container, 0);
      return;
    }
    if (wasDetail) {
      const saved = shelfViewCache.get(scope)?.scrollY || 0;
      pendingScrollRestoreRef.current = saved;
    }
  }, [isDetail, activeNumber, scope]);

  const offset = page * RADAR_SHELF_DEFAULT_LIMIT;

  const listQuery = useQuery({
    queryKey: ['radar-shelf-list', scope, section, query, page, RADAR_SHELF_DEFAULT_LIMIT],
    queryFn: () =>
      fetchRadarShelfList({
        section,
        q: query,
        offset,
        limit: RADAR_SHELF_DEFAULT_LIMIT,
      }),
    enabled: !isDetail && !bossMode,
    staleTime: 0,
    retry: false,
  });

  // Restore saved scroll position once list items are mounted
  useEffect(() => {
    if (isDetail) return;
    if (pendingScrollRestoreRef.current === null) return;
    if (listQuery.isPending) return;
    const targetY = pendingScrollRestoreRef.current;
    pendingScrollRestoreRef.current = null;
    const rafId = window.requestAnimationFrame(() => {
      const container = getScrollContainer(rootRef.current);
      writeScrollTop(container, targetY);
    });
    return () => window.cancelAnimationFrame(rafId);
  }, [isDetail, listQuery.isPending, listQuery.data]);

  const scrollListToTop = useCallback(() => {
    const container = getScrollContainer(rootRef.current);
    writeScrollTop(container, 0);
    const prev = shelfViewCache.get(scope);
    if (prev) {
      shelfViewCache.set(scope, { ...prev, scrollY: 0 });
    }
  }, [scope]);

  const handleSelectSection = useCallback(
    (next: RadarShelfSection) => {
      if (next === section) return;
      setSection(next);
      setPage(0);
      scrollListToTop();
    },
    [scrollListToTop, section],
  );

  const handleSubmitSearch = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      const nextQ = input.trim().slice(0, RADAR_SHELF_MAX_QUERY_LEN);
      setQuery(nextQ);
      setPage(0);
      scrollListToTop();
    },
    [input, scrollListToTop],
  );

  const handleClearSearch = useCallback(() => {
    setInput('');
    setQuery('');
    setPage(0);
    scrollListToTop();
  }, [scrollListToTop]);

  const handleChangePage = useCallback(
    (nextPage: number) => {
      const clamped = Math.max(0, nextPage);
      if (clamped === page) return;
      setPage(clamped);
      scrollListToTop();
    },
    [page, scrollListToTop],
  );

  const handleOpenDetail = useCallback(
    (number: string) => {
      const trimmed = number.trim();
      if (!trimmed) return;
      const container = getScrollContainer(rootRef.current);
      shelfViewCache.set(scope, {
        section,
        input,
        query,
        page,
        scrollY: readScrollTop(container),
      });
      navigate(radarShelfItemRoute(trimmed), { state: { fromShelfList: true } });
    },
    [input, navigate, page, query, scope, section],
  );

  const fromShelfList = Boolean((location.state as { fromShelfList?: boolean } | null)?.fromShelfList);

  const handleBackToList = useCallback(() => {
    if (fromShelfList) {
      navigate(-1);
    } else {
      navigate(RADAR_SHELF_ROUTE);
    }
  }, [fromShelfList, navigate]);

  const counts: RadarShelfCounts | undefined = listQuery.data?.counts;
  const total = listQuery.data?.total ?? 0;
  const limit = listQuery.data?.limit || RADAR_SHELF_DEFAULT_LIMIT;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const pageNumbers = useMemo(() => buildPageNumbers(page, totalPages), [page, totalPages]);
  const activeSectionMeta = SECTION_META.find((s) => s.key === section) || SECTION_META[0];

  // Clamp page if data shrank below current page (e.g. after assigning file and returning)
  useEffect(() => {
    if (!isDetail && listQuery.data && page > 0 && offset >= listQuery.data.total && listQuery.data.total > 0) {
      const lastPage = Math.max(0, Math.ceil(listQuery.data.total / limit) - 1);
      if (lastPage !== page) setPage(lastPage);
    }
  }, [isDetail, limit, listQuery.data, offset, page]);

  return (
    <div ref={rootRef} className="relative z-10 w-full max-w-[1440px] mx-auto px-3 sm:px-5 lg:px-6 py-4 sm:py-6">
      {isDetail ? (
        <RadarShelfDetailView
          key={`${scope}:${activeNumber}`}
          number={activeNumber}
          scope={scope}
          isAdmin={isAdmin}
          fromShelfList={fromShelfList}
          onBackToList={handleBackToList}
        />
      ) : (
        <div className="space-y-4">
          <SectionHeader
            title="订阅资料"
            badge={
              listQuery.isFetching && !listQuery.isPending
                ? '更新中…'
                : listQuery.data
                  ? `${total} 条`
                  : undefined
            }
          />

          {/* Compact Filter & Search Bar */}
          <div className="glass-card edge-light-subtle p-3 sm:p-4 space-y-2.5">
            <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-2.5 sm:gap-3">
              <div
                className="grid grid-cols-2 sm:flex sm:flex-wrap items-center gap-2"
                role="tablist"
                aria-label="订阅资料分组"
              >
                {SECTION_META.map((tab) => {
                  const countVal = counts ? counts[tab.key] : undefined;
                  return (
                    <GlassCapsule
                      key={tab.key}
                      size="md"
                      edgeLight
                      active={section === tab.key}
                      role="tab"
                      aria-selected={section === tab.key}
                      onClick={() => handleSelectSection(tab.key)}
                      className="w-full sm:w-auto min-h-10 sm:min-h-9 whitespace-nowrap"
                    >
                      <span className="w-full sm:w-auto flex items-center justify-between sm:justify-center gap-1.5">
                        <span>{tab.label}</span>
                        {countVal !== undefined ? (
                          <span className="tabular-nums text-xs opacity-80 shrink-0">{countVal}</span>
                        ) : null}
                      </span>
                    </GlassCapsule>
                  );
                })}
              </div>

              <form
                onSubmit={handleSubmitSearch}
                className="flex items-center gap-2 w-full lg:w-auto lg:min-w-[300px] lg:max-w-[400px]"
              >
                <div className="relative flex-1 min-w-0">
                  <Search className="size-4 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    type="text"
                    inputMode="search"
                    enterKeyHint="search"
                    aria-label="搜索订阅资料"
                    placeholder="搜番号、片名、主演或片商"
                    maxLength={RADAR_SHELF_MAX_QUERY_LEN}
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape' && (input || query)) {
                        e.preventDefault();
                        handleClearSearch();
                      }
                    }}
                    className="w-full min-h-10 sm:min-h-9 pl-9 pr-9 py-2 sm:py-1.5 rounded-full text-[13px] border border-[var(--stroke)] bg-[var(--bg-root)] text-[var(--text-primary)] placeholder:text-[var(--text-dim)] focus:outline-none focus:border-[var(--ink)]"
                  />
                  {input || query ? (
                    <button
                      type="button"
                      aria-label="清空搜索"
                      onClick={handleClearSearch}
                      className="absolute right-1.5 top-1/2 -translate-y-1/2 w-7 h-7 rounded-full flex items-center justify-center text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      <X className="size-3.5" />
                    </button>
                  ) : null}
                </div>
                <GlassCapsule size="md" type="submit" className="min-h-10 sm:min-h-9 shrink-0">
                  搜索
                </GlassCapsule>
              </form>
            </div>

            {section === 'owned' ? (
              <p className="text-[11px] text-[var(--text-dim)]">
                片库已有本地或网盘记录，不保证当前在线可播。
              </p>
            ) : null}
          </div>

          {/* Grid / Skeleton / Error / Empty */}
          {listQuery.isPending ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3 sm:gap-4">
              {Array.from({ length: 12 }, (_, idx) => (
                <div key={idx} className="glass-card overflow-hidden">
                  <SkeletonBlock className="aspect-[3/4] rounded-none" />
                  <div className="p-3 space-y-2">
                    <SkeletonBlock className="h-4 w-4/5" />
                    <SkeletonBlock className="h-3 w-3/5" />
                  </div>
                </div>
              ))}
            </div>
          ) : listQuery.isError ? (
            (() => {
              const classified = classifyShelfError(listQuery.error, 'list');
              return (
                <EmptyGlassState
                  icon={
                    classified.kind === 'forbidden' ? (
                      <Lock className="size-5" />
                    ) : (
                      <AlertCircle className="size-5" />
                    )
                  }
                  title={classified.title}
                  desc={classified.desc}
                  action={
                    classified.kind !== 'forbidden' ? (
                      <PrimaryCta size="sm" onClick={() => void listQuery.refetch()}>
                        重试
                      </PrimaryCta>
                    ) : undefined
                  }
                />
              );
            })()
          ) : !listQuery.data || listQuery.data.items.length === 0 ? (
            <EmptyGlassState
              icon={<Film className="size-5" />}
              title={query ? '未找到匹配的订阅资料' : activeSectionMeta.emptyTitle}
              desc={
                query
                  ? '可尝试更短的番号前缀、演员名或切换到其他分组查看。'
                  : activeSectionMeta.emptyDesc
              }
              action={
                query ? (
                  <GlassCapsule size="sm" onClick={handleClearSearch}>
                    清空搜索
                  </GlassCapsule>
                ) : (
                  <GlassCapsule size="sm" onClick={() => navigate('/radar')}>
                    前往追更雷达
                  </GlassCapsule>
                )
              }
            />
          ) : (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3 sm:gap-4">
                {listQuery.data.items.map((item) => (
                  <ShelfCard
                    key={item.radar_key || item.number}
                    item={item}
                    onSelect={handleOpenDetail}
                  />
                ))}
              </div>

              {/* Pagination */}
              {(totalPages > 1 || page > 0 || listQuery.data.has_more) && (
                <nav
                  aria-label="订阅资料分页"
                  className="glass-card p-3 flex flex-wrap items-center justify-between gap-3"
                >
                  <span className="text-xs text-[var(--text-dim)] tabular-nums">
                    第 {page + 1} / {totalPages} 页 · 共 {total} 条
                  </span>
                  <div className="flex items-center gap-1.5 sm:gap-2">
                    <GlassCapsule
                      size="sm"
                      disabled={page <= 0 || listQuery.isFetching}
                      onClick={() => handleChangePage(page - 1)}
                    >
                      <ChevronLeft className="size-3.5" />
                      上一页
                    </GlassCapsule>

                    <div className="hidden sm:flex items-center gap-1">
                      {pageNumbers.map((entry, idx) =>
                        entry === 'ellipsis' ? (
                          <span
                            key={`e-${idx}`}
                            className="px-1.5 text-xs text-[var(--text-dim)] select-none"
                          >
                            …
                          </span>
                        ) : (
                          <GlassCapsule
                            key={entry}
                            size="sm"
                            active={entry === page}
                            disabled={listQuery.isFetching}
                            onClick={() => handleChangePage(entry)}
                            className="min-w-8 tabular-nums"
                          >
                            {entry + 1}
                          </GlassCapsule>
                        ),
                      )}
                    </div>

                    <GlassCapsule
                      size="sm"
                      disabled={(!listQuery.data.has_more && page + 1 >= totalPages) || listQuery.isFetching}
                      onClick={() => handleChangePage(page + 1)}
                    >
                      下一页
                      <ChevronRight className="size-3.5" />
                    </GlassCapsule>
                  </div>
                </nav>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function RadarShelf() {
  const { authUser, bossMode, transportCfg } = useApp();
  const isDemo = transport.isDemoMode();
  const scope = authUser ? getAccountSessionKey(authUser, transportCfg) : '';

  // Clear cached shelf state on logout or when switching to a different account
  useEffect(() => {
    if (!scope) {
      shelfViewCache.clear();
      return;
    }
    for (const key of Array.from(shelfViewCache.keys())) {
      if (key !== scope) {
        shelfViewCache.delete(key);
      }
    }
  }, [scope]);

  return (
    <div className="relative min-h-[60vh]">
      <AmbientBackdrop />
      {isDemo ? (
        <div className="relative z-10 max-w-2xl mx-auto px-4 py-8">
          <EmptyGlassState
            icon={<Film className="size-5" />}
            title="演示模式暂不支持订阅资料"
            desc="连接真实服务并登录后即可浏览追更订阅资料与未入库线索。"
          />
        </div>
      ) : !authUser ? (
        <div className="relative z-10 max-w-2xl mx-auto px-4 py-8">
          <EmptyGlassState
            icon={<Lock className="size-5" />}
            title="请先登录查看订阅资料"
            desc="订阅资料按当前账号隔离展示，登录后可查看待入库、想看与合集线索。"
          />
        </div>
      ) : bossMode ? (
        <div className="relative z-10 max-w-2xl mx-auto px-4 py-8">
          <EmptyGlassState
            icon={<Shield className="size-5" />}
            title="隐私遮罩已开启"
            desc="已隐藏订阅资料与详情内容，关闭老板键后自动恢复。"
          />
        </div>
      ) : (
        <RadarShelfWorkspace key={scope} scope={scope} isAdmin={authUser.role === 'admin'} />
      )}
    </div>
  );
}
