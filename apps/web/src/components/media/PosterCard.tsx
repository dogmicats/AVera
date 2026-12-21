import { formatTime } from '@/adapters/player';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Star } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { ensureItemLiveCover } from '@/api/client';
import { observePosterCardFocus } from '@/api/firstRun';
import { useApp } from '@/state/appStore';
import { CardArtwork, getArtworkAccountScope } from '@/components/media/CardArtwork';
import { LibraryCoverHint, normalizeCoverHint } from '@/components/media/LibraryCoverHint';
import { DEFAULT_CARD_TITLE_FIELDS, formatDisplayTitle, MarkBadges } from '@/components/media/MarkBadges';
import { FileFacts, hasFileFactsDisplay } from '@/components/FileFacts';
import { QuickActions } from './QuickActions';
import type { MediaItem } from '@/types/amane';

// Session cache for on-demand Living Cover URLs (null = cloud/unavailable, never re-asked)
const liveCoverCache = new Map<string, string | null>();
const EMPTY_URLS: string[] = [];

function rememberLiveCover(key: string, value: string | null) {
  liveCoverCache.delete(key);
  liveCoverCache.set(key, value);
  if (liveCoverCache.size > 512) {
    const oldest = liveCoverCache.keys().next();
    if (!oldest.done) liveCoverCache.delete(oldest.value);
  }
}
let liveCoverInflightCount = 0;

function formatSize(bytes: number) {
  return bytes >= 2 ** 30 ? (bytes / 2 ** 30).toFixed(1) + ' GB' : Math.max(1, Math.round(bytes / 2 ** 20)) + ' MB';
}

interface PosterCardProps {
  dramaSeries?: boolean;
  item: MediaItem;
  list?: MediaItem[];
  variant?: 'poster' | 'landscape' | 'compact';
  showReason?: boolean;
  showFileFacts?: boolean;
  fileFactsSort?: string;
  onQuickFav?: (item: MediaItem) => void;
}

export const PosterCard: React.FC<PosterCardProps> = ({
  item,
  list,
  dramaSeries = false,
  variant = 'poster',
  showReason = false,
  showFileFacts = false,
  fileFactsSort,
  onQuickFav,
}) => {
  const navigate = useNavigate();
  const app = useApp();
  const { setHoverContext, prefs, cardTitleFields, authUser } = app;
  const onlyInfo = item.source_count === 0;
  const privacyMasked = app.bossMode;
  const coverHint = privacyMasked ? null : normalizeCoverHint(item.cover_hint, Boolean(showFileFacts && item.file_fact));

  const accountScope = getArtworkAccountScope(authUser);
  const liveVariant: 'poster' | 'wide' = variant === 'landscape' ? 'wide' : 'poster';
  const scopeKey = `${accountScope}:${item.id}:${variant}`;
  const cacheKey = `${accountScope}:${item.id}:${liveVariant}`;
  const serverLiveRaw = liveVariant === 'wide' ? item.live_cover_wide || item.live_cover : item.live_cover;
  const serverLiveUrl = serverLiveRaw?.trim() ? transport.resolveMediaUrl(serverLiveRaw.trim()) : '';

  const [hovered, setHovered] = useState(false);
  const [liveActiveKey, setLiveActiveKey] = useState('');
  const [liveLoadingKey, setLiveLoadingKey] = useState('');
  const [fetchedLive, setFetchedLive] = useState<{ key: string; url: string }>({ key: '', url: '' });
  const [failedLive, setFailedLive] = useState<{ key: string; urls: string[] }>({ key: '', urls: EMPTY_URLS });
  const [exhaustedSig, setExhaustedSig] = useState('');
  const cardRef = useRef<HTMLDivElement | null>(null);
  const hoverTimerRef = useRef<number | null>(null);
  const hoveredRef = useRef(false);
  const hoverTokenRef = useRef(0);
  const activeRef = useRef({ key: cacheKey, account: accountScope });
  activeRef.current = { key: cacheKey, account: accountScope };
  const clearHoverTimer = useCallback(() => {
    if (hoverTimerRef.current) { window.clearTimeout(hoverTimerRef.current); hoverTimerRef.current = null; }
  }, []);

  const failedLiveUrls = failedLive.key === cacheKey ? failedLive.urls : EMPTY_URLS;
  const rawLiveUrl = serverLiveUrl || (fetchedLive.key === cacheKey ? fetchedLive.url : '') || liveCoverCache.get(cacheKey) || '';
  const liveUrl = rawLiveUrl && !failedLiveUrls.includes(rawLiveUrl) ? rawLiveUrl : '';
  const liveActive = hovered && liveActiveKey === cacheKey && Boolean(liveUrl);
  const liveLoading = hovered && liveLoadingKey === cacheKey;

  const staticSources = variant === 'landscape' ? [item.fanart, item.poster] : [item.poster, item.fanart];
  const artworkSig = `${scopeKey}|${staticSources[0] || ''}|${staticSources[1] || ''}`;
  const hasStaticArt = Boolean((staticSources[0]?.trim() || staticSources[1]?.trim()) && exhaustedSig !== artworkSig);
  const hasArtwork = Boolean(liveActive || hasStaticArt);

  useEffect(() => {
    if (serverLiveUrl) rememberLiveCover(cacheKey, serverLiveUrl);
    clearHoverTimer();
    hoverTokenRef.current += 1;
    return () => { clearHoverTimer(); hoverTokenRef.current += 1; };
  }, [cacheKey, clearHoverTimer, serverLiveUrl]);

  useEffect(() => {
    const el = cardRef.current;
    if (!el || !item.id) return;
    return observePosterCardFocus(el, item.id);
  }, [item.id]);

  const handleLiveError = useCallback((url: string) => {
    if (liveCoverCache.get(cacheKey) === url) liveCoverCache.delete(cacheKey);
    setFailedLive((prev) => {
      const urls = prev.key === cacheKey ? prev.urls : EMPTY_URLS;
      return urls.includes(url) ? prev : { key: cacheKey, urls: [...urls, url] };
    });
    setLiveActiveKey((prev) => (prev === cacheKey ? '' : prev));
  }, [cacheKey]);

  const handleMouseEnter = useCallback(() => {
    setHovered(true);
    hoveredRef.current = true;
    setHoverContext(item, list);
    if (!prefs.hoverScrub || item.is_online === false || item.source_count === 0) return;

    clearHoverTimer();
    const reqToken = ++hoverTokenRef.current;
    const reqCacheKey = cacheKey;
    const reqAccount = accountScope;

    // 悬停 320ms 呈现防砍头动图：已有缓存立即播，未预热的本地片源按需静默生成（网盘自动跳过）
    hoverTimerRef.current = window.setTimeout(async () => {
      hoverTimerRef.current = null;
      if (!hoveredRef.current || hoverTokenRef.current !== reqToken || activeRef.current.key !== reqCacheKey) return;
      const existing = rawLiveUrl || liveCoverCache.get(reqCacheKey);
      if (existing) {
        if (failedLiveUrls.includes(existing)) return;
        setFetchedLive({ key: reqCacheKey, url: existing });
        setLiveActiveKey(reqCacheKey);
        return;
      }
      if (liveCoverCache.get(reqCacheKey) === null) return;
      if (liveCoverInflightCount >= 1) return;

      liveCoverInflightCount += 1;
      setLiveLoadingKey(reqCacheKey);
      try {
        const res = await ensureItemLiveCover(item.id, liveVariant);
        if (res.ok && res.url) {
          const resolved = transport.resolveMediaUrl(res.url);
          if (activeRef.current.account === reqAccount) rememberLiveCover(reqCacheKey, resolved);
          if (activeRef.current.key === reqCacheKey && hoverTokenRef.current === reqToken) {
            setFetchedLive({ key: reqCacheKey, url: resolved });
            if (hoveredRef.current) setLiveActiveKey(reqCacheKey);
          }
        } else if (!res.busy && activeRef.current.account === reqAccount) {
          rememberLiveCover(reqCacheKey, null);
        }
      } catch {
        // A temporary connection error must not suppress later hovers for this session.
      } finally {
        liveCoverInflightCount = Math.max(0, liveCoverInflightCount - 1);
        if (activeRef.current.key === reqCacheKey && hoverTokenRef.current === reqToken) setLiveLoadingKey('');
      }
    }, 320);
  }, [accountScope, cacheKey, clearHoverTimer, failedLiveUrls, item, list, liveVariant, prefs.hoverScrub, rawLiveUrl, setHoverContext]);

  const handleMouseLeave = useCallback(() => {
    setHovered(false);
    hoveredRef.current = false;
    hoverTokenRef.current += 1;
    setLiveActiveKey('');
    setLiveLoadingKey('');
    setHoverContext(null);
    clearHoverTimer();
  }, [clearHoverTimer, setHoverContext]);
  const progress =
    item.duration && item.duration > 0 && item.position && item.position > 0
      ? Math.min(100, Math.round((item.position / item.duration) * 100))
      : 0;

  const aspectClass =
    variant === 'landscape' ? 'aspect-video' : variant === 'compact' ? 'aspect-[3/4]' : 'aspect-[116/164]';
  // A missing poster already prints its identifying facts. Only suppress exact
  // duplicates in the default template, leaving custom captions and real art alone.
  const isDefaultTemplate =
    cardTitleFields.length === DEFAULT_CARD_TITLE_FIELDS.length &&
    cardTitleFields.every((field, i) => field === DEFAULT_CARD_TITLE_FIELDS[i]);
  const fullTitle = formatDisplayTitle(item, cardTitleFields);
  const dedupCover = coverHint && !hasStaticArt && isDefaultTemplate ? coverHint : null;
  const displayed = dedupCover
    ? [dedupCover.title, dedupCover.group, ...(dedupCover.creator || '').split('、')]
    : [];
  const technicalNumber = item.content_type === 'cn_selfie' &&
    (item.number === item.canonical_key || /^(?:local|file|nonstd|path|sha\d*)[:_-]/i.test(item.number || ''));
  const inCover = (value?: string) => !!value && displayed.includes(value.trim());
  const cleanTitle = formatDisplayTitle(item, ['title'], true);
  // 默认模板下番号已在封面左下角、演员已在副标题行，主标题只呈现干净片名避免三重重复；自定义模板保持原样输出
  const collection = item.collection_kind || (dramaSeries && item.series_episode_count ? 'drama' : undefined);
  if (collection) {
    const title = privacyMasked ? '已隐藏' : item.collection_name || item.series_title || item.series || '剧集';
    const dest = collection === 'unfiled' ? '/library?ct=cn_selfie&view=unfiled' :
      collection === 'creator' ? '/library?ct=cn_selfie&creator=' + item.collection_id : '/library/dramas/item-' + item.id;
    const meta = collection === 'drama' ? (item.series_episode_count ? item.series_episode_count + ' 集' : item.collection_size + ' 个文件') :
      item.collection_size + (collection === 'creator' ? ' 部作品' : ' 部 · 未归属、多人或待核实');
    return <button type="button" data-item-id={item.id} onClick={() => navigate(dest)}
      className="group w-full text-left cursor-pointer min-w-0">
      <div className={aspectClass + ' relative overflow-hidden rounded-[var(--r-img)] border border-[var(--stroke)] bg-[var(--card)] group-hover:border-[var(--ink)]'}>
        <CardArtwork scopeKey={scopeKey} sources={privacyMasked || collection === 'unfiled' ? [] : staticSources}
          loading="lazy" imgClassName="object-top" fallback={
            <div className="absolute inset-0 bg-gradient-to-br from-[var(--soft)] to-[var(--card)] px-4 flex flex-col justify-center gap-2">
              <span className="text-xs text-[var(--ink)]">{collection === 'creator' ? '创作者' : collection === 'drama' ? '短剧' : '片库'}</span>
              <span className="line-clamp-3 break-all font-semibold text-[var(--text-primary)]">{title}</span>
            </div>} />
      </div>
      <div className="truncate mt-2 text-[13px] text-[var(--text-primary)]">{title}</div>
      <div className="text-xs mt-1 text-[var(--text-dim)]">{meta}</div>
    </button>;
  }
  const belowTitle = dedupCover
    ? (inCover(cleanTitle) || cleanTitle === item.number ? '' : cleanTitle)
    : isDefaultTemplate
      ? cleanTitle
      : fullTitle;
  const rawYear = (item.release_date || item.release || '').slice(0, 4);
  const belowYear = dedupCover?.detail?.split(' · ').some(value => value.slice(0, 4) === rawYear) ? '' : rawYear;
  const names = item.actors?.length ? item.actors : item.studio ? [item.studio] : [];
  const extraNames = dedupCover ? names.filter(name => !inCover(name)) : names;
  const hasFileReading = Boolean(showFileFacts && item.file_fact);
  const belowSub = extraNames.slice(0, 2).join(' · ') || (dedupCover ? '' :
    hasArtwork && item.local_hint ? [
      item.local_hint.filename,
      !hasFileReading && item.local_hint.seconds > 0 ? formatTime(item.local_hint.seconds) : '',
      item.local_hint.folder,
    ].filter(Boolean).join(' · ') : '—');
  const hasFacts = Boolean(showFileFacts && !privacyMasked && hasFileFactsDisplay(item, fileFactsSort));

  return (
    <div
      ref={cardRef}
      data-item-id={item.id}
      title={dedupCover ? fullTitle : undefined} aria-label={dedupCover ? fullTitle : undefined}
      className="group relative flex flex-col cursor-pointer select-none"
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onClick={() => navigate(dramaSeries ? `/library/dramas/item-${item.id}` : `/item/${item.id}`)}
    >
      <div
        className={[
          'relative w-full overflow-hidden rounded-[var(--r-img)] bg-[var(--card)] border border-[var(--stroke)]',
          'transition-all duration-200 group-hover:border-[rgba(var(--ink-rgb),0.45)] group-hover:-translate-y-0.5',
          'group-hover:shadow-[0_12px_32px_rgba(0,0,0,0.52)]',
          aspectClass,
        ].join(' ')}
      >
        <CardArtwork
          scopeKey={scopeKey}
          sources={staticSources}
          liveSrc={liveActive ? liveUrl : ''}
          loading="lazy"
          imgClassName={`transition-transform duration-500 group-hover:scale-[1.03] ${variant === 'landscape' ? 'object-[50%_18%]' : 'object-top'}`}
          fallback={coverHint ? (
            <LibraryCoverHint hint={coverHint} layout={variant} />
          ) : !privacyMasked && item.local_hint ? (
            <div className="w-full h-full flex flex-col items-center justify-center gap-2 px-3 text-center text-xs text-[var(--text-dim)]">
              <span className="max-w-full truncate text-[var(--text-faint)]">{item.local_hint.folder}</span>
              <span className="line-clamp-2 break-all font-semibold text-[var(--text-primary)]">{item.local_hint.filename}</span>
              {(!showFileFacts || !item.file_fact) && <span className="tabular-nums">
                {[
                  item.local_hint.seconds > 0 ? formatTime(item.local_hint.seconds) : '',
                  item.local_hint.size > 0 ? formatSize(item.local_hint.size) : '',
                ].filter(Boolean).join(' · ')}
              </span>}
            </div>
          ) : undefined}
          onLiveError={handleLiveError}
          onExhausted={() => setExhaustedSig(artworkSig)}
        />

        {/* 底部渐隐暗角 */}
        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-20 bg-gradient-to-t from-black/85 via-black/35 to-transparent" />

        {/* 左上角统一 Marks 徽标（严格只消费服务端 compute_marks，零前端私推） */}
        <div className={`absolute top-2 left-2 z-10 flex flex-wrap items-center gap-1 max-w-[calc(100%-1rem)] ${hovered ? "pr-16" : ""}`}>
          <MarkBadges
            marks={item.marks}
            hasChapters={Boolean(item.has_chapters)}
            isOffline={!onlyInfo && item.is_online === false}
            size="xs"
            max={3}
          />
          {liveUrl && !hovered ? (
            <span
              title="悬停播放动态预览"
              className="px-1.5 py-0.5 rounded-md bg-black/60 backdrop-blur-sm border border-white/15 text-[9px] font-semibold tracking-wider text-white/85"
            >
              LIVE
            </span>
          ) : null}
          {hovered && liveLoading ? (
            <span className="px-1.5 py-0.5 rounded-md bg-black/70 text-[9px] text-[var(--ink)] inline-flex items-center gap-1">
              <span className="w-1.5 h-1.5 rounded-full bg-[var(--accent)] animate-pulse" />
              动图
            </span>
          ) : null}
        </div>

        <QuickActions key={scopeKey} item={item} list={list} hovered={hovered} onQuickFav={onQuickFav} />

        {onlyInfo && !privacyMasked && (
          <span title={item.metadata_origin?.label} className="absolute left-2 right-auto max-w-[calc(100%-1rem)] bottom-8 truncate px-2 py-1 rounded-full text-[11px] font-semibold bg-[var(--bg-root)]/90 border border-[var(--stroke-hi)] text-[var(--gold)]">
            仅资料 · {item.metadata_origin?.label || '来源未记录'}
          </span>
        )}

        {/* 左下角番号 + 右下角评分 */}
        <div className="absolute inset-x-2 bottom-2 flex items-center justify-between gap-2 z-10">
          <span className="text-[11px] font-bold tracking-wide text-white pill-shadow-text truncate tabular-nums">
            {technicalNumber || inCover(item.number) ? '' : item.number}
          </span>
          {(item.my_rating || 0) > 0 ? (
            <span className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-[var(--gold)] pill-shadow-text tabular-nums">
              <Star className="w-3 h-3 fill-current" />
              {item.my_rating}
            </span>
          ) : (item.score || 0) > 0 ? (
            <span className="text-[11px] font-semibold text-white/85 pill-shadow-text tabular-nums">
              {item.score?.toFixed(1)}
            </span>
          ) : null}
        </div>

        {/* 观看进度条 */}
        {progress > 0 ? (
          <div className="absolute inset-x-0 bottom-0 h-1 bg-black/55 z-20">
            <div
              className="h-full rounded-r-full"
              style={{
                width: `${progress}%`,
                background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
              }}
            />
          </div>
        ) : null}
      </div>

      {/* 标题与副信息（统一由 /api/v1/user/preferences card_title_fields 模板实时渲染） */}
      <div className={(belowTitle || belowSub || belowYear || hasFacts || (showReason && item.reason_text)) ? 'mt-2 px-0.5 space-y-0.5' : 'px-0.5'}>
        {belowTitle ? (
          <div title={fullTitle} className='text-[13px] font-medium text-[var(--text-primary)] line-clamp-2 leading-snug group-hover:text-[var(--ink)] transition-colors'>
            {belowTitle}
          </div>
        ) : null}
        {(belowSub || belowYear) ? (
          <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
            <span className="truncate">{belowSub}</span>
            {belowYear ? (
              <span className="shrink-0 tabular-nums text-[var(--text-faint)]">{belowYear}</span>
            ) : null}
          </div>
        ) : null}
        {showFileFacts && !privacyMasked ? (
          <FileFacts item={item} sort={fileFactsSort} compact />
        ) : null}
        {showReason && item.reason_text ? (
          <div className="mt-1 pl-2 border-l-2 border-[var(--gold)] text-[11px] text-[var(--gold)]/95 line-clamp-2 leading-snug">
            {item.reason_text}
          </div>
        ) : null}
      </div>
    </div>
  );
};
