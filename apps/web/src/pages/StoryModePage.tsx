import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useNavigationType, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Film,
  List,
  MoreHorizontal,
  Pause,
  Play,
  RefreshCw,
} from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { formatMs } from '@/adapters/player';
import { exportStoryText, fetchItemDetail, fetchStoryScript, swapStoryDrafts, switchChapterVoice } from '@/api/client';
import { getArtworkAccountScope } from '@/components/media/CardArtwork';
import { STORY_STYLE_OPTIONS, ChapterVoicePicker } from '@/components/StoryReadings';
import { ReaderMoreMenu, ReaderSettingsPopover, ReaderTocDrawer } from '@/components/StoryReaderChrome';
import { invalidateExperienceCapabilities, useExperienceCapabilities } from '@/api/firstRun';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';
import {
  LINE_HEIGHT_VALUES,
  READER_THEMES,
  loadReaderPrefs,
  saveReaderPrefs,
  toChineseChapterNum,
  type ReaderPrefs,
} from '@/utils/readerPrefs';
import { saveStoryProgress } from '@/utils/storyProgress';
import type { StoryPage, StoryScriptResp, VoiceChoice } from '@/types/amane';

const PREF_STORY_STYLE = 'avera.story.preferred_style';
const PREF_STORY_CLIPS = 'avera.story.animated_clips';
const STORY_CLIP_SETTLE_MS = 5400;

interface StoryHeroFrameProps {
  frameKey: string;
  staticUrl: string;
  clipUrl?: string;
  autoPlay?: boolean;
  clipsEnabled: boolean;
  activeMotionKey: string | null;
  onClaimMotion: (key: string) => void;
  onReleaseMotion: (key: string) => void;
  caption?: string;
  compact?: boolean;
  eager?: boolean;
  timestampMs: number;
  className?: string;
  onOpenLightbox: () => void;
  onJumpPlay: () => void;
}

const StoryHeroFrame: React.FC<StoryHeroFrameProps> = ({
  frameKey,
  staticUrl,
  clipUrl,
  autoPlay = false,
  clipsEnabled,
  activeMotionKey,
  onClaimMotion,
  onReleaseMotion,
  caption = '',
  compact = false,
  eager = false,
  timestampMs,
  className = '',
  onOpenLightbox,
  onJumpPlay,
}) => {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const [staticFailed, setStaticFailed] = useState(false);
  const [inView, setInView] = useState(false);
  const [clipLoaded, setClipLoaded] = useState(false);
  const [clipFailed, setClipFailed] = useState(false);
  const [useWebpFallback, setUseWebpFallback] = useState(false);
  const [paused, setPaused] = useState(false);
  const [settled, setSettled] = useState(false);
  const [woken, setWoken] = useState(false);
  const [playNonce, setPlayNonce] = useState(0);

  useEffect(() => {
    setStaticFailed(false);
  }, [staticUrl, frameKey]);

  useEffect(() => {
    setClipLoaded(false);
    setClipFailed(false);
    setUseWebpFallback(false);
    setPaused(false);
    setSettled(false);
    setWoken(false);
    setPlayNonce(0);
  }, [clipUrl, frameKey]);

  // 居中阅读焦点独奏：仅自动精选帧进入阅读中心带时主动接管，滑离后释放并复位定格态
  useEffect(() => {
    if (!clipUrl || !clipsEnabled) {
      setInView(false);
      onReleaseMotion(frameKey);
      return;
    }
    const el = boxRef.current;
    if (!el || typeof IntersectionObserver === 'undefined') {
      setInView(true);
      return () => onReleaseMotion(frameKey);
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        const entry = entries[entries.length - 1];
        const visible = entry.isIntersecting && entry.intersectionRatio >= (autoPlay ? 0.35 : 0.1);
        setInView(visible);
        if (!visible) {
          setSettled(false);
          setWoken(false);
          onReleaseMotion(frameKey);
        }
      },
      { rootMargin: autoPlay ? '-18% 0px -22% 0px' : '40px 0px', threshold: autoPlay ? 0.35 : 0.1 },
    );
    io.observe(el);
    return () => {
      io.disconnect();
      onReleaseMotion(frameKey);
    };
  }, [clipUrl, clipsEnabled, autoPlay, frameKey, onReleaseMotion]);

  useEffect(() => {
    if (clipsEnabled && autoPlay && inView && !paused && !clipFailed) onClaimMotion(frameKey);
  }, [clipsEnabled, autoPlay, inView, paused, clipFailed, frameKey, onClaimMotion]);

  const isStageOwner = activeMotionKey === frameKey;
  const shouldMountClip = Boolean(
    clipUrl &&
      clipsEnabled &&
      isStageOwner &&
      inView &&
      !clipFailed &&
      !paused &&
      !settled &&
      (autoPlay || woken),
  );

  // 播放约两轮（5.4 秒）后优雅定格回高清静帧，不打扰读长段落；点重播随时再活
  useEffect(() => {
    if (!shouldMountClip) {
      setClipLoaded(false);
      return;
    }
    if (!clipLoaded) return;
    const timer = window.setTimeout(() => {
      setSettled(true);
    }, STORY_CLIP_SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [shouldMountClip, clipLoaded, playNonce]);

  const isPlaying = shouldMountClip && clipLoaded;
  const isWaking = shouldMountClip && !clipLoaded;
  const cleanCaption = caption.trim();

  const handleWakeOrToggle = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!clipUrl) return;
    if (isPlaying || isWaking) {
      setPaused(true);
      onReleaseMotion(frameKey);
      return;
    }
    setClipFailed(false);
    setPaused(false);
    setSettled(false);
    setWoken(true);
    setPlayNonce((n) => n + 1);
    onClaimMotion(frameKey);
  };

  return (
    <div
      ref={boxRef}
      onClick={staticFailed ? undefined : onOpenLightbox}
      className={`relative aspect-video overflow-hidden bg-white/10 ${staticFailed ? 'cursor-default' : 'cursor-zoom-in'} group ${className}`}
    >
      {staticUrl && !staticFailed ? (
        <img
          src={transport.resolveMediaUrl(staticUrl)}
          alt=""
          loading={eager ? 'eager' : 'lazy'}
          decoding="async"
          onLoad={(e) => {
            if (e.currentTarget.naturalWidth === 0) setStaticFailed(true);
          }}
          onError={() => setStaticFailed(true)}
          className="w-full h-full object-cover"
        />
      ) : (
        <div className="w-full h-full flex items-center justify-center bg-gradient-to-br from-white/[0.07] via-white/[0.03] to-transparent text-white/30">
          <Film className="w-6 h-6" />
        </div>
      )}
      {shouldMountClip && clipUrl ? (
        useWebpFallback ? (
          <img
            key={`img-${frameKey}-${playNonce}`}
            src={transport.resolveMediaUrl(clipUrl)}
            alt=""
            decoding="async"
            onLoad={(e) => {
              if (e.currentTarget.naturalWidth === 0) {
                setClipFailed(true);
                onReleaseMotion(frameKey);
              } else {
                setClipLoaded(true);
              }
            }}
            onError={() => {
              setClipFailed(true);
              onReleaseMotion(frameKey);
            }}
            className={`absolute inset-0 w-full h-full object-cover transition-opacity duration-300 ${clipLoaded ? 'opacity-100' : 'opacity-0'}`}
          />
        ) : (
          <video
            key={`vid-${frameKey}-${playNonce}`}
            src={transport.resolveMediaUrl(clipUrl)}
            muted
            playsInline
            autoPlay
            loop
            preload="auto"
            onLoadedData={() => setClipLoaded(true)}
            onCanPlay={() => setClipLoaded(true)}
            onError={() => {
              // Transparent fallback if server returned legacy WebP instead of MP4
              setUseWebpFallback(true);
            }}
            className={`absolute inset-0 w-full h-full object-cover transition-opacity duration-300 ${clipLoaded ? 'opacity-100' : 'opacity-0'}`}
          />
        )
      ) : null}

      {/* 动图播放时的视觉小说轻台词字幕 */}
      {isPlaying && cleanCaption && !compact ? (
        <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-[var(--bg-root)]/90 via-[var(--bg-root)]/45 to-transparent pt-10 pb-11 px-4 transition-opacity duration-300">
          <p className="text-center text-[13px] sm:text-[14px] text-[var(--text-primary)] drop-shadow-md leading-snug line-clamp-2">
            「{cleanCaption}」
          </p>
        </div>
      ) : null}

      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onJumpPlay();
        }}
        className={`absolute ${compact ? 'bottom-2 left-2 px-1.5 py-0.5 text-[10px] rounded-md' : 'bottom-2.5 left-2.5 px-2 py-1 text-[11px] rounded-lg'} bg-[var(--bg-root)]/80 text-white/90 inline-flex items-center gap-1 hover:bg-[var(--accent)] hover:text-[var(--on-accent)] cursor-pointer transition-colors tabular-nums touch-manipulation`}
      >
        <Play className="w-2.5 h-2.5 fill-current" />
        {formatMs(timestampMs)}
      </button>

      {clipUrl && clipsEnabled && !clipFailed ? (
        <button
          type="button"
          onClick={handleWakeOrToggle}
          title={isPlaying ? '定格回静帧' : isWaking ? '正在生成短动图' : settled || paused ? '重播短动图' : '唤醒这一幕短动图'}
          className={`absolute ${compact ? 'bottom-2 right-2 px-1.5 py-0.5 text-[10px] rounded-md' : 'bottom-2.5 right-2.5 px-2 py-1 text-[10.5px] rounded-lg'} bg-[var(--bg-root)]/78 border border-white/15 text-white/88 inline-flex items-center gap-1 hover:bg-[var(--bg-root)]/95 hover:border-[rgba(var(--ink-rgb),0.45)] cursor-pointer transition-colors touch-manipulation`}
        >
          {isWaking ? (
            <>
              <RefreshCw className="w-2.5 h-2.5 animate-spin" />
              {compact ? '…' : '唤醒中'}
            </>
          ) : isPlaying ? (
            <>
              <Pause className="w-2.5 h-2.5 fill-current" />
              动图
            </>
          ) : settled || paused ? (
            <>
              <Play className="w-2.5 h-2.5 fill-current" />
              重播
            </>
          ) : (
            <>
              <Film className="w-2.5 h-2.5" />
              {compact ? '动' : '动一下'}
            </>
          )}
        </button>
      ) : null}
    </div>
  );
};

function cleanQuote(raw?: string): string {
  let s = (raw || '').trim();
  if (!s) return '';
  const lines = s.split(/[\r\n|]+/).map((l) => l.trim()).filter(Boolean);
  if (lines.length > 1) {
    const picked = lines.find((ln) => ln.length >= 5 && ln.length <= 34);
    s = picked || lines[0];
  }
  const openChars = '「『“"\'‘《【';
  const closeChars = '」』”"\'’》】';
  let guard = 0;
  while (s.length > 0 && guard < 8) {
    guard += 1;
    let changed = false;
    if (s.length > 0 && openChars.includes(s[0])) {
      s = s.slice(1).trim();
      changed = true;
    }
    if (s.length > 0 && closeChars.includes(s[s.length - 1])) {
      s = s.slice(0, -1).trim();
      changed = true;
    }
    if (!changed) break;
  }
  return s.length > 42 ? s.slice(0, 42).trim() : s;
}

function narrationLines(raw?: string): string[] {
  return (raw || '')
    .split(/\n+/)
    .map((l) => l.trim())
    .filter(Boolean);
}

interface StoryInterleavedBeat {
  frameUrl?: string;
  frameIdx?: number;
  paragraphs: string[];
}

function splitLongTextIntoChunks(text: string, targetParts: number): string[] {
  const clean = text.trim();
  if (!clean || targetParts <= 1) return clean ? [clean] : [];
  const sentences = clean.match(/[^。！？!?…\n]+[。！？!?…]*/g)?.map((s) => s.trim()).filter(Boolean) || [];
  if (sentences.length < targetParts) return [clean];
  const chunks: string[] = [];
  const totalLen = clean.length;
  let cur = '';
  let usedParts = 0;
  for (let i = 0; i < sentences.length; i += 1) {
    const s = sentences[i];
    const remainingParts = targetParts - usedParts;
    const remainingSentences = sentences.length - i;
    if (remainingParts > 1 && cur.length >= totalLen / targetParts && remainingSentences >= remainingParts) {
      chunks.push(cur);
      cur = s;
      usedParts += 1;
    } else {
      cur += s;
    }
  }
  if (cur) chunks.push(cur);
  return chunks.length > 0 ? chunks : [clean];
}

function interleaveFramesAndParagraphs(frames: string[], paragraphs: string[]): StoryInterleavedBeat[] {
  if (frames.length === 0) {
    return paragraphs.length > 0 ? [{ paragraphs }] : [];
  }
  if (frames.length === 1) {
    return [{ frameUrl: frames[0], frameIdx: 0, paragraphs }];
  }
  let blocks = paragraphs;
  if (blocks.length > 0 && blocks.length < frames.length) {
    const expanded: string[] = [];
    const perParaTarget = Math.ceil(frames.length / blocks.length);
    for (let i = 0; i < blocks.length; i += 1) {
      const remainingAfter = blocks.length - i - 1;
      if (expanded.length + remainingAfter < frames.length) {
        expanded.push(...splitLongTextIntoChunks(blocks[i], perParaTarget));
      } else {
        expanded.push(blocks[i]);
      }
    }
    if (expanded.length >= blocks.length) blocks = expanded;
  }
  const beats: StoryInterleavedBeat[] = [];
  const count = frames.length;
  for (let i = 0; i < count; i += 1) {
    const start = Math.floor((i * blocks.length) / count);
    const end = Math.floor(((i + 1) * blocks.length) / count);
    beats.push({
      frameUrl: frames[i],
      frameIdx: i,
      paragraphs: blocks.slice(start, end),
    });
  }
  return beats;
}

function pageFrames(pg: StoryPage): string[] {
  const arr = Array.isArray(pg.frames) && pg.frames.length > 0 ? pg.frames : pg.thumb ? [pg.thumb] : [];
  return arr.filter(Boolean).slice(0, 3);
}

function parseFrameMs(url: string, fallbackMs: number): number {
  const qm = url.match(/[?&]t=(\d+)/i);
  if (qm) {
    const v = Number(qm[1]);
    if (Number.isFinite(v) && v >= 0) return v;
  }
  const m = url.match(/\/(\d{3,8})\.jpg/i);
  if (m) {
    const v = Number(m[1]);
    if (Number.isFinite(v) && v >= 0) return v;
  }
  return fallbackMs;
}

function hasEmbeddedStoryImage(html: string): boolean {
  return html.slice(0, 250).includes('<meta name="avera-images" content="embedded">')
    && html.includes('src="data:image/jpeg;base64,/9j/');
}

function chapterWeight(pg: StoryPage): number {
  const durSec = Math.max(0, Math.round(((pg.end_ms || 0) - (pg.start_ms || 0)) / 1000));
  return Math.max(45, Math.min(3600, durSec || 120));
}

function fmtSceneNum(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

function povBadge(pov?: string): { text: string; cls: string } | null {
  if (pov === 'female') {
    return { text: '女主视角', cls: 'text-[#F4B2CF] bg-[#FF5E99]/18' };
  }
  if (pov === 'male') {
    return { text: '男主视角', cls: 'text-[#A6D4FF] bg-[#48A8FF]/16' };
  }
  if (pov === 'third') return { text: '第三人称', cls: 'text-[var(--text-dim)] bg-[var(--card-hi)]' };
  return null;
}

export const StoryModePage: React.FC = () => {
  const { id } = useParams();
  const [params] = useSearchParams();
  const ticket = params.has('writing') ? (params.get('writing') || 'invalid') : '';
  const { authUser } = useApp();
  return <StoryReader key={JSON.stringify([id, ticket, getArtworkAccountScope(authUser)])} ticket={ticket} />;
};

const StoryReader: React.FC<{ticket: string}> = ({ticket}) => {
  const [resumeJob, setResumeJob] = useState(ticket);
  const { id } = useParams();
  const metaId = Number(id || 0);
  const navigate = useNavigate();
  const location = useLocation();
  const navType = useNavigationType();
  const {
    openLightbox,
    closeLightbox,
    pushToast,
    authUser,
    bossMode,
    lightbox,
    quickLookItem,
    tagModalItem,
    shortcutsOpen,
    connectModalOpen,
  } = useApp();
  const account = getArtworkAccountScope(authUser);
  const [failedThumbUrls, setFailedThumbUrls] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    setFailedThumbUrls(new Set());
  }, [metaId]);
  const markThumbFailed = useCallback((url: string) => {
    if (!url) return;
    setFailedThumbUrls((prev) => (prev.has(url) ? prev : new Set(prev).add(url)));
  }, []);
  const [previous, setPrevious] = useState(false);
  const [confirmSwap, setConfirmSwap] = useState(false);
  const [progress, setProgress] = useState('');
  const [liveDraft, setLiveDraft] = useState<StoryScriptResp | null>(null);
  const [liveCounts, setLiveCounts] = useState<{ written: number; total: number }>({ written: 0, total: 0 });
  const [previewNewDraft, setPreviewNewDraft] = useState(false);
  const clearLiveProgress = () => {
    setProgress('');
    setLiveDraft(null);
    setLiveCounts({ written: 0, total: 0 });
    setPreviewNewDraft(false);
  };

  const [style, setStyle] = useState<string>(() => {
    try {
      const saved = localStorage.getItem(PREF_STORY_STYLE);
      if (saved && STORY_STYLE_OPTIONS.some((o) => o.id === saved)) return saved;
    } catch {
      // ignore
    }
    return 'ultimate';
  });
  const queryClient = useQueryClient();
  const [autoPreferCached, setAutoPreferCached] = useState(true);
  const [plotOnly, setPlotOnly] = useState(false);
  const [activeMotionKey, setActiveMotionKey] = useState<string | null>(null);
  const [mobileFrameMap, setMobileFrameMap] = useState<Record<number, number>>({});
  const claimMotion = useCallback((key: string) => {
    setActiveMotionKey((cur) => (cur === key ? cur : key));
  }, []);
  const releaseMotion = useCallback((key: string) => {
    setActiveMotionKey((cur) => (cur === key ? null : cur));
  }, []);
  const [curIdx, setCurIdx] = useState(0);
  const [readerPrefs, setReaderPrefs] = useState<ReaderPrefs>(() => {
    const base = loadReaderPrefs();
    // Respect legacy clips preference if user previously turned clips off
    try {
      const legacy = localStorage.getItem(PREF_STORY_CLIPS);
      if (legacy === '0') return { ...base, clipMode: 'off' };
    } catch { /* ignore */ }
    if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      return { ...base, clipMode: 'off' };
    }
    return base;
  });
  const updateReaderPrefs = useCallback((patch: Partial<ReaderPrefs>) => {
    setReaderPrefs((prev) => {
      const next = { ...prev, ...patch };
      saveReaderPrefs(next);
      if (patch.clipMode !== undefined) {
        if (patch.clipMode === 'off') setActiveMotionKey(null);
        try {
          localStorage.setItem(PREF_STORY_CLIPS, patch.clipMode === 'off' ? '0' : '1');
        } catch { /* ignore */ }
      }
      return next;
    });
  }, []);
  const clipsEnabled = readerPrefs.clipMode !== 'off' && !bossMode;
  const readerTheme = READER_THEMES[readerPrefs.theme];
  const [aaOpen, setAaOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [tocOpen, setTocOpen] = useState(false);
  const [confirmRegen, setConfirmRegen] = useState(false);

  const regenAbortRef = useRef<AbortController | null>(null);
  const aaMenuRef = useRef<HTMLDivElement | null>(null);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);
  const [headerEl, readingHeader] = useState<HTMLElement | null>(null);
  const [readingTop, setReadingTop] = useState(84);
  useLayoutEffect(() => {
    if (!headerEl) return;
    const measure = () => setReadingTop(headerEl.offsetHeight + 16);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(headerEl);
    return () => observer.disconnect();
  }, [headerEl]);
  const exportingRef = useRef(false);
  const exportSeqRef = useRef(0);
  const exportScopeRef = useRef('');
  const regenTimerRef = useRef<number | null>(null);

  const isDemo = transport.isDemoMode();
  const deniedCode = (e: unknown) => e instanceof TransportError && [401, 403, 404].includes(e.status) ? e.status : 0;
  const { data: expCap, hasLoaded: capReady, error: capError, isFetchedAfterMount: capChecked, isFetching: capFetching, refetch: refetchCap } = useExperienceCapabilities(metaId, { refetchOnMount: 'always' });
  const capVerified = isDemo ? capReady : (capReady && !capError && (capChecked || !capFetching));
  const canGenerateStory = isDemo || Boolean(expCap.story);
  const rawCachedStyles = expCap.cached_story_styles;
  const hasCachedForRead = rawCachedStyles.length > 0;
  const effectiveStyle = canGenerateStory
    ? style
    : rawCachedStyles.includes(style)
      ? style
      : (rawCachedStyles[0] || style);
  const canFetchStory = metaId > 0 && capVerified && (Boolean(resumeJob) || canGenerateStory || hasCachedForRead);

  const scope = ['story', account, metaId] as const;
  const isFirstPerson = effectiveStyle === 'diary_female' || effectiveStyle === 'diary_male';

  const { data: detail, error: detailError } = useQuery({
    queryKey: ['item', account, metaId],
    queryFn: () => fetchItemDetail(metaId),
    enabled: metaId > 0 && (isDemo || capVerified) && !bossMode,
    retry: (n, e) => !deniedCode(e) && n < 1,
  });

  useEffect(() => {
    if (!canGenerateStory && capReady && rawCachedStyles.length > 0 && !rawCachedStyles.includes(style)) {
      setStyle(rawCachedStyles[0]);
    }
  }, [canGenerateStory, capReady, rawCachedStyles, style]);

  const capLockScope = `${account}|${metaId}`;
  const capLockRef = useRef({ scope: '', style: '' });
  if (capError) capLockRef.current = { scope: capLockScope, style: '' };
  const activeScope = `${metaId}|${effectiveStyle}|${previous ? 1 : 0}|${resumeJob}`;
  const activeScopeRef = useRef(activeScope);
  activeScopeRef.current = activeScope;
  const prevScopeRef = useRef(activeScope);
  const makeProgressHandler = (capturedScope: string, signal?: AbortSignal) =>
    (written: number, total: number, draft?: StoryScriptResp) => {
      if (signal?.aborted || activeScopeRef.current !== capturedScope) return;
      setLiveCounts({ written, total });
      if (draft && Array.isArray(draft.pages) && draft.pages.length > 0) {
        setLiveDraft(draft);
      }
      setProgress(!total ? '准备素材…' : !written ? `正在安排 ${total} 章的讲述者和情节…`
        : written < total ? `已写 ${written} / ${total} 章，正在接着写…` : '全书初稿已写完，正在润色收尾…');
    };

  const storyKey = resumeJob ? [...scope, 'receipt', resumeJob] : [...scope, effectiveStyle, autoPreferCached, previous];
  const { data: story, isLoading, isError, error: storyError, isFetching: loadingStory } = useQuery({
    queryKey: storyKey,
    queryFn: ({ signal }) => {
      const capturedScope = activeScope;
      return fetchStoryScript(metaId, effectiveStyle, false, autoPreferCached, {
        resumeJob, previous: resumeJob ? false : previous, readOnly: (capLockRef.current.scope === capLockScope && capLockRef.current.style !== effectiveStyle) || Boolean(resumeJob) || !canGenerateStory || previous || rawCachedStyles.includes(effectiveStyle) || (autoPreferCached && hasCachedForRead),
        signal, onProgress: makeProgressHandler(capturedScope, signal),
      }).finally(() => {
        if (!signal?.aborted && activeScopeRef.current === capturedScope) clearLiveProgress();
      });
    },
    enabled: canFetchStory && !deniedCode(detailError) && !bossMode,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const deniedStatus = isDemo ? 0 : (deniedCode(capError) || deniedCode(detailError) || deniedCode(storyError));
  const capUnverified = metaId > 0 && !isDemo && !deniedStatus && Boolean(capError);
  const capPending = metaId > 0 && !isDemo && !deniedStatus && !capError && (!capReady || (!capChecked && capFetching));
  useEffect(() => {
    if (deniedStatus || capUnverified || capPending) closeLightbox();
  }, [deniedStatus, capUnverified, capPending, closeLightbox]);
  useEffect(() => {
    if (progress) void queryClient.invalidateQueries({ queryKey: ['writing-recent'] });
  }, [progress, queryClient]);

  const acknowledged = useRef('');
  useEffect(() => {
    const job = story?.job_id;
    if (!job || acknowledged.current === job) return;
    if (resumeJob && story.style) {
      setStyle(story.style);
      setPrevious(Boolean(story.previous));
      setAutoPreferCached(false);
    }
    const viewed = () => {
      if (document.hidden || acknowledged.current === job) return;
      acknowledged.current = job;
      void transport.request(`/api/user/writing/${encodeURIComponent(job)}/seen`, {
        method: 'POST', body: '{}', cache: 'no-store',
      }).then(() => queryClient.invalidateQueries({queryKey:['writing-recent']})).catch(() => {});
    };
    viewed();
    document.addEventListener('visibilitychange', viewed);
    return () => document.removeEventListener('visibilitychange', viewed);
  }, [story, resumeJob, queryClient]);
  useEffect(() => {
    if (autoPreferCached && story?.style && STORY_STYLE_OPTIONS.some((o) => o.id === story.style) && story.style !== style) {
      setStyle(story.style);
    }
    if (story?.novelized && !story.cached) invalidateExperienceCapabilities(queryClient);
  }, [autoPreferCached, story, style, queryClient]);

  const swap = useMutation({
    mutationFn: () => swapStoryDrafts(metaId, story!),
    onSuccess: () => {
      setResumeJob('');
      setPrevious(false);
      setConfirmSwap(false);
      queryClient.removeQueries({ queryKey: scope, type: 'inactive' });
      void queryClient.invalidateQueries({ queryKey: scope });
      pushToast('已换回这一稿，另一稿也保留着', 'accent');
    },
    onError: () => {
      setConfirmSwap(false);
      pushToast('这两稿可能已有变化，请重新打开对照', 'danger');
    },
  });

  const regenerate = useMutation({
    mutationFn: ({ id, style: st }: { id: number; style: string }) => {
      const capturedScope = activeScope;
      regenAbortRef.current?.abort();
      const controller = new AbortController();
      regenAbortRef.current = controller;
      return fetchStoryScript(id, st, true, false, {
        revision: story?.active_revision,
        signal: controller.signal,
        onProgress: makeProgressHandler(capturedScope, controller.signal),
      }).finally(() => {
        if (regenAbortRef.current === controller) regenAbortRef.current = null;
        if (!controller.signal.aborted && activeScopeRef.current === capturedScope) clearLiveProgress();
      });
    },
    retry: false,
    onSuccess: (data, args) => {
      if (!data.ok) {
        pushToast(data.error || '没有写完，旧稿仍可阅读', 'danger');
        return;
      }
      if (metaId !== args.id || effectiveStyle !== args.style) return;
      setResumeJob('');
      setAutoPreferCached(false);
      queryClient.removeQueries({ queryKey: scope, type: 'inactive' });
      queryClient.setQueryData([...scope, args.style, false, false], data);
      queryClient.setQueryData([...scope, args.style, true, false], data);
      if (!data.rewrite_failed && data.novelized) pushToast('新稿已保存，可以对照上一稿', 'accent');
    },
    onError: (err) => {
      if (err instanceof Error && err.name === 'AbortError') return;
      pushToast(
        expCap.can_configure ? '重新生成失败，请检查模型配置后重试' : '重新生成失败，请稍后重试',
        'danger',
      );
    },
  });
  const isStreamingDraft = Boolean(
    liveDraft && liveDraft.pages.length > 0 && ((!story?.pages?.length) || (regenerate.isPending && previewNewDraft)),
  );
  const displayStory = isStreamingDraft ? liveDraft : story;
  const isBookMode = displayStory?.reading === 'book' || effectiveStyle === 'ultimate';
  const [switching, setSwitching] = useState(0);
  const activeSwitch = useRef<AbortController | null>(null);
  useEffect(() => {
    setSwitching(0);
    return () => {
      activeSwitch.current?.abort();
      activeSwitch.current = null;
      regenAbortRef.current?.abort();
      regenAbortRef.current = null;
    };
  }, [account, metaId]);

  useEffect(() => {
    if (!bossMode) return;
    setTocOpen(false);
    setAaOpen(false);
    setMoreOpen(false);
    setActiveMotionKey(null);
    activeSwitch.current?.abort();
    activeSwitch.current = null;
    regenAbortRef.current?.abort();
    regenAbortRef.current = null;
    void queryClient.cancelQueries({ queryKey: ['story', account, metaId] });
  }, [bossMode, queryClient, account, metaId]);

  useEffect(() => {
    if (!(tocOpen || aaOpen || moreOpen) || bossMode || Boolean(lightbox)) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      setTocOpen(false);
      setAaOpen(false);
      setMoreOpen(false);
    };
    window.addEventListener('keydown', onEsc, true);
    return () => window.removeEventListener('keydown', onEsc, true);
  }, [tocOpen, aaOpen, moreOpen, bossMode, lightbox]);
  const isFetching = loadingStory || regenerate.isPending || swap.isPending || switching > 0;
  const changeVoice = async (page: StoryPage, target: VoiceChoice, write: boolean) => {
    if (activeSwitch.current || isFetching || !story?.voice_revision || !page.voice || previous) return;
    const controller = new AbortController();
    activeSwitch.current = controller;
    setSwitching(page.voice.position);
    setConfirmRegen(false);
    setAaOpen(false);
    setMoreOpen(false);
    try {
      const fresh = await switchChapterVoice(metaId, story, page.voice, target, write, controller.signal);
      if (controller.signal.aborted) return;
      queryClient.removeQueries({ queryKey: scope, type: 'inactive' });
      queryClient.setQueryData(storyKey, fresh);
      if (write) pushToast(`第 ${page.voice.position} 章已换好视角，原文仍保留`, 'accent');
    } catch (e) {
      if (controller.signal.aborted) return;
      const known = e instanceof TransportError && [400, 403, 404, 409, 429].includes(e.status);
      const reason = e instanceof TransportError && !known ? '暂时没有收到结果。稍后重新打开小说查看，不会自动重写。'
        : e instanceof Error && /[\u4e00-\u9fff]/.test(e.message) ? e.message : '这次没能切换，原文仍保留。';
      pushToast(reason, 'danger');
      if (known && e.status === 409) {
        const current = await fetchStoryScript(metaId, story.style, false, false, { readOnly: true }).catch(() => null);
        if (current?.ok && !controller.signal.aborted) queryClient.setQueryData(storyKey, current);
      }
    } finally {
      if (activeSwitch.current === controller) {
        activeSwitch.current = null;
        setSwitching(0);
      }
    }
  };
  const voicePicker = (page: StoryPage) => !isStreamingDraft && !previous && story?.voice_revision && page.voice &&
    (canGenerateStory || page.voice.saved.length > 0) ? (
      <ChapterVoicePicker key={page.voice.position} page={page} canWrite={canGenerateStory}
        disabled={isFetching} busy={switching === page.voice.position}
        onChoose={(target, write) => void changeVoice(page, target, write)} />
    ) : null;
  const cacheBadge = isStreamingDraft ? (
    <span className="rounded-full px-2 py-0.5 text-[10px] bg-[rgba(var(--accent-rgb),0.18)] text-[var(--ink)]">边写边读</span>
  ) : story?.cached === true && story.novelized !== false ? (
    <span className="rounded-full px-2 py-0.5 text-[10px] bg-emerald-400/10 text-emerald-200">已保存</span>
  ) : null;

  const allPages = displayStory?.pages ?? [];
  const hasStoryClips = useMemo(
    () => allPages.some((p) => Boolean(p.clip) || Boolean(p.frame_clips?.some(Boolean))),
    [allPages],
  );
  const frameClipOf = (pg: StoryPage, frameIdx: number): string | undefined => {
    if (isStreamingDraft) return undefined;
    const list = pg.frame_clips;
    if (Array.isArray(list) && list[frameIdx]) return list[frameIdx];
    if (frameIdx === 0 && pg.clip) return pg.clip;
    return undefined;
  };
  const pages = useMemo(() => {
    if (!plotOnly) return allPages;
    const filtered = allPages.filter((p) => p.kind === 'plot');
    return filtered.length > 0 ? filtered : allPages;
  }, [allPages, plotOnly]);

  const readerShown = !capPending && !deniedStatus && !capUnverified;
  const posKey = useMemo(() => ['story-pos', account, metaId, previous ? 1 : 0, effectiveStyle, location.key] as const, [account, metaId, previous, effectiveStyle, location.key]);
  const popHandledKeyRef = useRef('');
  const restoringRef = useRef(false);
  const jumpedReceipt = useRef('');
  const queryChJumpedRef = useRef('');
  useEffect(() => {
    const chParam = Number(new URLSearchParams(location.search).get('ch') || 0);
    if (!readerShown || resumeJob || !chParam || chParam <= 1 || chParam > pages.length) return;
    const jumpKey = `${metaId}:${chParam}`;
    if (queryChJumpedRef.current === jumpKey) return;
    queryChJumpedRef.current = jumpKey;
    restoringRef.current = true;
    let f2 = 0;
    const frame = requestAnimationFrame(() => {
      setCurIdx(chParam - 1);
      if (isBookMode) document.getElementById(`story-ch-${chParam - 1}`)?.scrollIntoView({ block: 'start' });
      f2 = requestAnimationFrame(() => { restoringRef.current = false; });
    });
    return () => { cancelAnimationFrame(frame); cancelAnimationFrame(f2); restoringRef.current = false; };
  }, [readerShown, resumeJob, pages.length, location.search, metaId, isBookMode]);
  useEffect(() => {
    if (!readerShown || metaId <= 0 || pages.length === 0 || isStreamingDraft) return;
    saveStoryProgress(account, {
      id: metaId,
      chapterIdx: curIdx,
      totalChapters: pages.length,
      storyTitle: displayStory?.story_title || undefined,
      epigraph: displayStory?.epigraph || undefined,
      number: detail?.number || undefined,
      title: detail?.title || undefined,
      poster: detail?.poster || detail?.fanart || undefined,
    });
  }, [readerShown, metaId, pages.length, isStreamingDraft, account, curIdx, displayStory?.story_title, displayStory?.epigraph, detail?.number, detail?.title, detail?.poster, detail?.fanart]);
  useEffect(() => {
    const position = story?.resume_chapter ?? 0;
    if (!readerShown || !resumeJob || !position || position > pages.length || jumpedReceipt.current === resumeJob) return;
    restoringRef.current = true;
    let f2 = 0;
    const frame = requestAnimationFrame(() => {
      jumpedReceipt.current = resumeJob;
      setCurIdx(position - 1);
      document.getElementById(`story-ch-${position - 1}`)?.scrollIntoView({ block: 'start' });
      f2 = requestAnimationFrame(() => { restoringRef.current = false; });
    });
    return () => { cancelAnimationFrame(frame); cancelAnimationFrame(f2); restoringRef.current = false; };
  }, [readerShown, pages.length, story?.resume_chapter, resumeJob]);
  useEffect(() => {
    if (!readerShown || navType !== 'POP' || resumeJob || pages.length === 0 || popHandledKeyRef.current === location.key) return;
    const saved = queryClient.getQueryData<number>(posKey);
    if (typeof saved !== 'number' || saved <= 0 || saved >= pages.length) {
      if (!(autoPreferCached && story?.style && story.style !== effectiveStyle)) popHandledKeyRef.current = location.key;
      return;
    }
    restoringRef.current = true;
    let f2 = 0;
    const frame = requestAnimationFrame(() => {
      popHandledKeyRef.current = location.key;
      setCurIdx(saved);
      if (isBookMode) document.getElementById(`story-ch-${saved}`)?.scrollIntoView({ block: 'start' });
      f2 = requestAnimationFrame(() => { restoringRef.current = false; });
    });
    return () => { cancelAnimationFrame(frame); cancelAnimationFrame(f2); restoringRef.current = false; };
  }, [readerShown, navType, resumeJob, pages.length, location.key, posKey, queryClient, isBookMode, autoPreferCached, story?.style, effectiveStyle]);
  useEffect(() => {
    if (deniedStatus) { queryClient.removeQueries({ queryKey: ['story-pos', account, metaId] }); return; }
    if (!readerShown || resumeJob || pages.length === 0 || restoringRef.current || (navType === 'POP' && popHandledKeyRef.current !== location.key)) return;
    queryClient.setQueryData(posKey, curIdx);
  }, [deniedStatus, readerShown, resumeJob, pages.length, navType, location.key, posKey, curIdx, queryClient, account, metaId]);

  // 逐章连续阅读时，跟随当前可见正文。
  useEffect(() => {
    if (!readerShown || !isBookMode || pages.length <= 1) return;
    const els = pages.map((_, idx) => document.getElementById(`story-ch-${idx}`)).filter((el): el is HTMLElement => Boolean(el));
    if (els.length === 0) return;
    const io = new IntersectionObserver(
      (entries) => {
        const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible.length > 0) {
          const idxStr = visible[0].target.id.replace('story-ch-', '');
          const n = Number(idxStr);
          if (!restoringRef.current && Number.isFinite(n) && n >= 0) setCurIdx(n);
        }
      },
      { rootMargin: '-18% 0px -65% 0px', threshold: 0.01 },
    );
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [readerShown, isBookMode, pages]);

  // 点击空白处自动收起 Aa 排版面板与更多菜单
  useEffect(() => {
    if (!aaOpen && !moreOpen) return;
    const onDown = (ev: PointerEvent) => {
      if (aaOpen && aaMenuRef.current && !aaMenuRef.current.contains(ev.target as Node)) {
        setAaOpen(false);
      }
      if (moreOpen && moreMenuRef.current && !moreMenuRef.current.contains(ev.target as Node)) {
        setMoreOpen(false);
      }
    };
    document.addEventListener('pointerdown', onDown, true);
    return () => document.removeEventListener('pointerdown', onDown, true);
  }, [aaOpen, moreOpen]);

  // 切文风或筛选重置到第一幕
  useEffect(() => {
    setCurIdx(0);
    setConfirmRegen(false);
    setConfirmSwap(false);
  }, [style, plotOnly, metaId, previous]);

  useEffect(() => {
    if (prevScopeRef.current !== activeScope) {
      prevScopeRef.current = activeScope;
      clearLiveProgress();
    }
  }, [activeScope]);

  // 分幕模式下支持键盘 ← / → 翻幕
  useEffect(() => {
    if (isBookMode || pages.length <= 1) return;
    const onKey = (e: KeyboardEvent) => {
      if (
        bossMode ||
        tocOpen ||
        aaOpen ||
        moreOpen ||
        Boolean(lightbox) ||
        Boolean(quickLookItem) ||
        Boolean(tagModalItem) ||
        shortcutsOpen ||
        connectModalOpen
      ) {
        return;
      }
      if (document.querySelector('dialog[open]')) return;
      const target = e.target;
      if (
        target instanceof HTMLElement &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.key === 'ArrowRight') {
        e.preventDefault();
        setCurIdx((i) => Math.min(pages.length - 1, i + 1));
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        setCurIdx((i) => Math.max(0, i - 1));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [
    isBookMode,
    pages.length,
    bossMode,
    tocOpen,
    aaOpen,
    moreOpen,
    lightbox,
    quickLookItem,
    tagModalItem,
    shortcutsOpen,
    connectModalOpen,
  ]);

  useEffect(() => {
    return () => {
      if (regenTimerRef.current) window.clearTimeout(regenTimerRef.current);
    };
  }, []);

  const cachedStyles = useMemo(() => {
    const set = new Set<string>(rawCachedStyles);
    for (const s of story?.available_styles || []) {
      if (s) set.add(s);
    }
    return Array.from(set);
  }, [rawCachedStyles, story?.available_styles]);

  const visibleStyleOptions = useMemo(() => {
    if (canGenerateStory) return STORY_STYLE_OPTIONS;
    const known = STORY_STYLE_OPTIONS.filter((opt) => cachedStyles.includes(opt.id));
    const extras = cachedStyles
      .filter((id) => !STORY_STYLE_OPTIONS.some((opt) => opt.id === id))
      .map((id) => ({ id, label: id, shortLabel: id, desc: '已缓存版本' }));
    return [...known, ...extras];
  }, [canGenerateStory, cachedStyles]);

  const pickStyle = (next: string) => {
    if ((!canGenerateStory && !cachedStyles.includes(next)) || isFetching) return;
    popHandledKeyRef.current = location.key;
    if (capLockRef.current.scope === capLockScope) {
      capLockRef.current = { scope: capLockScope, style: next };
      if (next === effectiveStyle && !autoPreferCached && !previous && !resumeJob) {
        void queryClient.invalidateQueries({ queryKey: [...scope, next], refetchType: 'active' });
      } else {
        queryClient.removeQueries({ queryKey: [...scope, next], type: 'inactive' });
      }
    } else if (next !== effectiveStyle) {
      queryClient.removeQueries({ queryKey: [...scope, next], type: 'inactive' });
    }
    setResumeJob('');
    setPrevious(false);
    setPlotOnly(false);
    setAutoPreferCached(false);
    setStyle(next);
    setMoreOpen(false);
    try {
      localStorage.setItem(PREF_STORY_STYLE, next);
    } catch {
      // ignore
    }
  };

  const handleRegenClick = () => {
    if (!canGenerateStory || isFetching || previous) return;
    if (!confirmRegen) {
      setConfirmRegen(true);
      pushToast(story?.previous_revision ? '重写会使用模型额度，成功后只保留新稿和当前稿' : '重写会使用模型额度，当前稿会保留', 'accent');
      if (regenTimerRef.current) window.clearTimeout(regenTimerRef.current);
      regenTimerRef.current = window.setTimeout(() => setConfirmRegen(false), 6500);
      return;
    }
    setConfirmRegen(false);
    regenerate.mutate({ id: metaId, style: effectiveStyle });
    pushToast('正在写新稿，可以继续读这一版', 'accent');
  };

  const displayTitle = useMemo(() => {
    if (displayStory?.story_title?.trim()) return displayStory.story_title.trim();
    let s = (detail?.title || '').trim();
    const num = (detail?.number || '').trim();
    if (num && s.toUpperCase().startsWith(num.toUpperCase())) {
      s = s.slice(num.length).replace(/^[\s\-·:：/|]+/, '').trim();
    }
    return s || '视觉小说';
  }, [displayStory?.story_title, detail?.title, detail?.number]);

  const totalWords = useMemo(() => {
    if (!isStreamingDraft && displayStory?.word_count && displayStory.word_count > 0) return displayStory.word_count;
    return pages.reduce((acc, p) => acc + (p.narration || '').replace(/\s+/g, '').length, 0);
  }, [isStreamingDraft, displayStory?.word_count, pages]);

  const openFrameLightbox = (pg: StoryPage, frameIdx: number) => {
    const frames = pageFrames(pg);
    if (frames.length === 0) return;
    openLightbox(
      frames.map((u) => {
        const ms = parseFrameMs(u, pg.start_ms);
        return {
          url: u,
          title: `${pg.title} · ${formatMs(ms)}`,
          subtitle: detail?.number || '',
          metadataId: metaId,
          timestampSec: Math.floor(ms / 1000),
        };
      }),
      frameIdx,
    );
  };

  const jumpToChapter = (idx: number) => {
    setTocOpen(false);
    setCurIdx(idx);
    if (isBookMode) {
      const scrollToTarget = () => {
        const el = document.getElementById(`story-ch-${idx}`);
        if (!el) return;
        const rect = el.getBoundingClientRect();
        const targetTop = Math.max(0, Math.round(rect.top + window.scrollY - readingTop));
        window.scrollTo({ top: targetTop, behavior: 'smooth' });
      };
      // Wait for fixed TOC overlay teardown before scrolling so mobile browsers never drop the scroll.
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(scrollToTarget);
      });
    } else {
      window.requestAnimationFrame(() => {
        window.scrollTo({ top: 0, behavior: 'smooth' });
      });
    }
  };

  const exportRevision = previous ? story?.previous_revision : story?.active_revision;
  const exportScopeKey = story
    ? `${account}|${metaId}|${effectiveStyle}|${story.style}|${previous ? 'prev' : 'curr'}|${plotOnly ? 'plot' : 'all'}|${exportRevision ?? ''}|${story.voice_revision ?? ''}`
    : '';
  const exportStoryRef = useRef<typeof story | undefined>(story);
  exportScopeRef.current = exportScopeKey;
  exportStoryRef.current = story;

  useEffect(() => {
    exportScopeRef.current = exportScopeKey;
    exportStoryRef.current = story;
    exportSeqRef.current += 1;
    exportingRef.current = false;
    setIsExporting(false);
    setMoreOpen(false);
    return () => {
      exportSeqRef.current += 1;
      exportingRef.current = false;
      exportScopeRef.current = '';
      exportStoryRef.current = undefined;
    };
  }, [exportScopeKey, story]);

  const handleExport = async (fmt: 'html' | 'md' | 'txt') => {
    if (!story || pages.length === 0 || !exportScopeKey || exportingRef.current || switching > 0) return;
    const startedScope = exportScopeKey;
    const reqId = ++exportSeqRef.current;
    const targetMetaId = metaId;
    const targetStory = story;
    const targetPlotOnly = plotOnly;
    const targetPrevious = previous;
    const targetRevision = exportRevision;
    const targetPages = pages;
    const targetTitle = displayTitle;
    const targetNumber = detail?.number;
    const isStale = () =>
      exportSeqRef.current !== reqId ||
      exportScopeRef.current !== startedScope ||
      exportStoryRef.current !== targetStory;

    exportingRef.current = true;
    setIsExporting(true);
    setMoreOpen(false);

    const ext = fmt;
    const mime =
      fmt === 'md'
        ? 'text/markdown;charset=utf-8'
        : fmt === 'txt'
          ? 'text/plain;charset=utf-8'
          : 'text/html;charset=utf-8';
    let content = '';
    try {
      try {
        const raw = await exportStoryText(
          targetMetaId,
          targetStory.style,
          fmt,
          targetPlotOnly,
          targetPrevious,
          targetRevision,
          targetStory.voice_revision,
        );
        if (isStale()) return;
        content = typeof raw === 'string' ? raw : '';
      } catch (error) {
        if (isStale()) return;
        if (error instanceof TransportError && [401, 403, 404, 409].includes(error.status)) {
          pushToast('稿件或权限已经变化，请重新打开后再导出。', 'danger');
          return;
        }
        if (fmt === 'html') {
          if (error instanceof TransportError && error.status === 422) {
            pushToast('还没有可用插图。等阅读页显示图片后再导出，或选择纯文本。', 'danger');
            return;
          }
          const isTimeout =
            (error instanceof TransportError && (error.status === 408 || error.status === 504)) ||
            (error instanceof Error &&
              (error.name === 'AbortError' || error.name === 'TimeoutError' || /timeout|timed out/i.test(error.message)));
          pushToast(isTimeout ? '导出图文网页超时，请稍后重试。' : '导出图文网页失败，请稍后重试。', 'danger');
          return;
        }
        // Markdown / 纯文本保留本地离线兜底
      }

      if (isStale()) return;

      if (fmt === 'html') {
        if (!hasEmbeddedStoryImage(content)) {
          pushToast('导出文件里没有插图，已取消下载。请检查服务端版本，或选择纯文本。', 'danger');
          return;
        }
      } else if (!content.trim()) {
        const heading = (p: StoryPage) => p.title + (povBadge(p.pov) ? ` · ${povBadge(p.pov)?.text}` : '');
        if (fmt === 'md') {
          content = `# ${targetTitle}\n\n${targetStory.epigraph ? `> ${targetStory.epigraph}\n\n` : ''}${targetPages
            .map((p, i) => `## 第 ${fmtSceneNum(i + 1)} 章 · ${heading(p)}\n\n${p.narration || ''}${!p.inline_dialogue && cleanQuote(p.quote) ? `\n\n> 「${cleanQuote(p.quote)}」` : ''}`)
            .join('\n\n')}`;
        } else {
          content = `${targetTitle}\n\n${targetStory.epigraph ? `题记：${targetStory.epigraph}\n\n` : ''}${targetPages
            .map((p, i) => `【第 ${fmtSceneNum(i + 1)} 章】${heading(p)}\n${p.narration || ''}${!p.inline_dialogue && cleanQuote(p.quote) ? `\n「${cleanQuote(p.quote)}」` : ''}`)
            .join('\n\n')}`;
        }
      }

      if (isStale()) return;

      const blob = new Blob([content], { type: mime });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${targetNumber || targetMetaId}-${targetStory.style}${targetPrevious ? '-上一稿' : ''}.${ext}`;
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
      pushToast(fmt === 'html' ? '已导出图文离线网页' : `已导出 ${fmt.toUpperCase()} 文件`, 'accent');
    } finally {
      if (exportSeqRef.current === reqId) {
        exportingRef.current = false;
        setIsExporting(false);
      }
    }
  };

  const activeStyleMeta =
    visibleStyleOptions.find((s) => s.id === effectiveStyle) ||
    STORY_STYLE_OPTIONS.find((s) => s.id === effectiveStyle) ||
    STORY_STYLE_OPTIONS[0];
  const activePage = pages[Math.min(curIdx, Math.max(0, pages.length - 1))];
  const [failedHeroSrcs, setFailedHeroSrcs] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    setFailedHeroSrcs(new Set());
  }, [metaId, detail?.fanart, detail?.poster]);
  const firstChapterFrame = useMemo(() => {
    for (const pg of pages) {
      const f = pageFrames(pg)[0];
      if (f) return f;
    }
    return '';
  }, [pages]);
  const fallbackImg = useMemo(() => {
    for (const cand of [detail?.fanart, detail?.poster, firstChapterFrame]) {
      const u = (cand || '').trim();
      if (u && !failedHeroSrcs.has(u)) return u;
    }
    return '';
  }, [detail?.fanart, detail?.poster, firstChapterFrame, failedHeroSrcs]);
  const showStoryActions = canGenerateStory || hasCachedForRead || pages.length > 0;
  if (capPending) {
    return (
      <div className="min-h-screen relative pb-20">
        <div className="relative z-10 max-w-3xl mx-auto px-5 pt-16 space-y-6">
          <SkeletonBlock className="h-64 rounded-3xl" />
          <SkeletonBlock className="h-44 rounded-3xl" />
        </div>
      </div>
    );
  }
  if (deniedStatus || capUnverified) {
    const isDenied = Boolean(deniedStatus);
    return (
      <div className="min-h-screen relative pb-20">
        <div className="relative z-10 max-w-xl mx-auto px-5 pt-16">
          <EmptyGlassState
            title={!isDenied ? '暂未核实访问权限' : deniedStatus === 404 ? '当前影片不可用' : '暂无访问权限'}
            desc={!isDenied
              ? '权限核验服务暂时不可用，请重试读取权限后再查看，不会自动触发生成。'
              : deniedStatus === 404 ? '该影片可能已移除或当前账号不可访问，请返回片库。' : '当前账号无权查看该影片的视觉小说，请返回片库。'}
            action={
              <div className="flex flex-wrap items-center justify-center gap-2">
                {!isDenied && (
                  <GlassCapsule size="sm" disabled={capFetching} onClick={() => void refetchCap()}>
                    {capFetching ? '正在核验…' : '重试读取权限'}
                  </GlassCapsule>
                )}
                <PrimaryCta size="sm" onClick={() => navigate('/library')}>返回片库</PrimaryCta>
              </div>
            }
          />
        </div>
      </div>
    );
  }

  const estMinutes = Math.max(1, Math.round(totalWords / 480));
  const readPct = pages.length > 0 ? Math.round(((curIdx + 1) / pages.length) * 100) : 0;
  const isCinemaLayout = isBookMode && readerPrefs.layout === 'cinema';
  const isMagazineLayout = isBookMode && readerPrefs.layout === 'magazine';
  const colMaxWidth = isCinemaLayout
    ? readerPrefs.width === 'wide'
      ? 'max-w-[1460px]'
      : 'max-w-[1200px]'
    : isMagazineLayout
      ? readerPrefs.width === 'wide'
        ? 'max-w-[1240px]'
        : 'max-w-[980px]'
      : readerPrefs.width === 'wide'
        ? 'max-w-[1060px]'
        : 'max-w-[820px]';
  const headerInnerWidth = isCinemaLayout ? 'max-w-[1460px]' : 'max-w-6xl';
  const proseFontCls = readerPrefs.font === 'serif' ? 'reader-prose-serif' : 'reader-prose-sans';
  const proseIndentCls = readerPrefs.indent ? 'reader-indent' : '';
  const proseStyle: React.CSSProperties = {
    fontSize: `${readerPrefs.fontSize}px`,
    lineHeight: LINE_HEIGHT_VALUES[readerPrefs.lineHeight],
    color: readerTheme.bodyColor,
  };
  const plateShadowCls = readerTheme.isLight ? 'reader-plate-light' : 'reader-plate';

  return (
    <div
      className="min-h-screen w-full overflow-x-clip relative pb-24 transition-colors duration-300"
      style={{ backgroundColor: readerTheme.pageBg, color: readerTheme.bodyColor }}
      data-testid="story-reader-surface"
    >
      {!readerTheme.isLight ? (
        <AmbientBackdrop dominant={detail?.palette?.dominant} secondary={detail?.palette?.secondary} />
      ) : null}

      {/* 顶部极简书房栏：纤细章节进度线 + 返回与书名 + 目录 / Aa / 更多 ⋯（告别胶囊堆砌） */}
      <header
        ref={readingHeader}
        className="sticky top-0 z-30 transition-colors duration-300"
        style={{ borderBottom: `1px solid ${readerTheme.border}` }}
      >
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 -z-10 backdrop-blur-xl transition-colors duration-300"
          style={{ backgroundColor: readerTheme.headerBg }}
        />
        {pages.length > 0 ? (
          <div className="flex gap-[3px] px-3 sm:px-6 pt-1">
            {pages.map((pg, i) => (
              <button
                key={pg.idx}
                type="button"
                onClick={() => jumpToChapter(i)}
                title={`第 ${i + 1} 章：${pg.title}`}
                aria-label={`跳到第 ${i + 1} 章：${pg.title}`}
                style={{ flexGrow: chapterWeight(pg), flexBasis: 0 }}
                className="min-w-[6px] py-1.5 cursor-pointer group touch-manipulation"
              >
                <div
                  className="rounded-full transition-all duration-300"
                  style={{
                    height: i === curIdx ? 3 : 2,
                    backgroundColor: i <= curIdx ? readerTheme.accentColor : readerTheme.border,
                  }}
                />
              </button>
            ))}
          </div>
        ) : null}

        <div className={`${headerInnerWidth} mx-auto px-4 sm:px-7 py-2 flex items-center justify-between gap-3`}>
          {/* 左侧：返回 + 衬线书名 + 章节进度 */}
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => navigate(-1)}
              title="返回"
              aria-label="返回"
              className="w-8 h-8 rounded-full flex items-center justify-center shrink-0 cursor-pointer transition-colors"
              style={{ backgroundColor: readerTheme.surfaceBg, color: readerTheme.titleColor }}
            >
              <ArrowLeft className="w-4 h-4" />
            </button>
            <div className="min-w-0 text-left">
              <div
                className="book-serif text-[14px] sm:text-[15px] font-semibold truncate leading-tight"
                style={{ color: readerTheme.titleColor }}
              >
                {displayTitle}
              </div>
              <div
                className="text-[11px] tabular-nums flex items-center gap-1.5 truncate mt-0.5"
                style={{ color: readerTheme.mutedColor }}
              >
                {pages.length === 0 ? (
                  <span>{detail?.number || '视觉小说'}</span>
                ) : isBookMode ? (
                  <>
                    <span>
                      {isStreamingDraft && liveCounts.total > pages.length
                        ? `第 ${curIdx + 1}/${liveCounts.total} 章（已写 ${pages.length} 章）`
                        : `第 ${curIdx + 1}/${Math.max(1, pages.length)} 章 · ${readPct}%`}
                    </span>
                    <span className="hidden sm:inline opacity-65">· {activeStyleMeta.shortLabel}</span>
                  </>
                ) : (
                  <span>
                    {`${detail?.number ? `${detail.number} · ` : ''}${plotOnly ? `仅剧情 ${pages.length} 幕` : `${pages.length} 幕`}`}
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* 右侧：克制 3 入口（目录 · Aa 排版 · 更多 ⋯） */}
          <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
            {pages.length > 0 && !isBookMode ? (
              <button
                type="button"
                onClick={() => setPlotOnly((v) => !v)}
                className="px-2.5 py-1.5 rounded-lg text-xs cursor-pointer transition-colors"
                style={{
                  backgroundColor: plotOnly ? readerTheme.surfaceHover : 'transparent',
                  color: plotOnly ? readerTheme.accentColor : readerTheme.mutedColor,
                }}
              >
                {plotOnly ? '全部幕' : '只看剧情'}
              </button>
            ) : null}

            {pages.length > 0 ? (
              <button
                type="button"
                onClick={() => {
                  setAaOpen(false);
                  setMoreOpen(false);
                  setTocOpen(true);
                }}
                title="章节目录"
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium cursor-pointer transition-colors"
                style={{ color: readerTheme.titleColor }}
              >
                <List className="w-4 h-4" />
                <span className="hidden sm:inline">目录</span>
              </button>
            ) : null}

            {/* Aa 阅读排版开关 */}
            <div ref={aaMenuRef} className="relative">
              <button
                type="button"
                onClick={() => {
                  setMoreOpen(false);
                  setAaOpen((v) => !v);
                }}
                title="字体与纸张设置"
                aria-label="字体与纸张设置"
                data-testid="reader-aa-btn"
                className="px-2.5 py-1.5 rounded-lg book-serif text-[14px] font-semibold cursor-pointer transition-colors"
                style={{
                  backgroundColor: aaOpen ? readerTheme.surfaceHover : 'transparent',
                  color: aaOpen ? readerTheme.accentColor : readerTheme.titleColor,
                }}
              >
                Aa
              </button>
              {aaOpen ? (
                <ReaderSettingsPopover
                  prefs={readerPrefs}
                  theme={readerTheme}
                  hasClips={hasStoryClips && !isStreamingDraft}
                  isBookMode={isBookMode}
                  onChange={updateReaderPrefs}
                  onClose={() => setAaOpen(false)}
                />
              ) : null}
            </div>

            {/* 书房更多 ⋯（文风 / 对比上一稿 / 重写 / 导出 / 原片） */}
            {showStoryActions ? (
              <div ref={moreMenuRef} className="relative">
                <button
                  type="button"
                  onClick={() => {
                    setAaOpen(false);
                    setMoreOpen((v) => !v);
                  }}
                  title="文风、导出与更多"
                  aria-label="文风、导出与更多"
                  data-testid="reader-more-btn"
                  className="w-8 h-8 rounded-lg flex items-center justify-center cursor-pointer transition-colors"
                  style={{
                    backgroundColor: moreOpen ? readerTheme.surfaceHover : 'transparent',
                    color: moreOpen ? readerTheme.accentColor : readerTheme.titleColor,
                  }}
                >
                  <MoreHorizontal className="w-4 h-4" />
                </button>
                {moreOpen ? (
                  <ReaderMoreMenu
                    theme={readerTheme}
                    visibleStyleOptions={visibleStyleOptions}
                    effectiveStyle={effectiveStyle}
                    cachedStyles={cachedStyles}
                    canGenerateStory={canGenerateStory}
                    hasPrevious={Boolean(story?.previous_revision || previous)}
                    previous={previous}
                    confirmRegen={confirmRegen}
                    isFetching={isFetching}
                    isExporting={isExporting}
                    canExport={pages.length > 0 && !isStreamingDraft}
                    switching={switching}
                    metaId={metaId}
                    onPickStyle={pickStyle}
                    onTogglePrevious={() => {
                      setAutoPreferCached(false);
                      setResumeJob('');
                      setPrevious((value) => !value);
                      setPlotOnly(false);
                    }}
                    onRegenClick={handleRegenClick}
                    onExport={(fmt) => void handleExport(fmt)}
                    onOpenDetail={() => navigate(`/item/${metaId}`)}
                    onOpenPlay={() => navigate(`/play/${metaId}`)}
                    onOpenBookshelf={() => navigate('/discover?tab=analyzed')}
                    onClose={() => setMoreOpen(false)}
                  />
                ) : null}
              </div>
            ) : null}
          </div>
        </div>
      </header>

      {regenerate.isPending && (
        <div role="status" className={`relative z-10 mx-auto ${colMaxWidth} px-5 pt-5`}>
          <div
            className="rounded-2xl px-4 py-3 text-xs flex flex-wrap items-center justify-between gap-2.5"
            style={{ backgroundColor: readerTheme.surfaceBg, border: `1px solid ${readerTheme.border}`, color: readerTheme.bodyColor }}
          >
            <span className="inline-flex items-center gap-2">
              <RefreshCw className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: readerTheme.accentColor }} />
              {progress ? `${progress} 可离开，稍后从「写作记录」回来。` : '正在提交写作请求…'}
            </span>
            {liveDraft && liveDraft.pages.length > 0 ? (
              <GlassCapsule size="sm" active={previewNewDraft} onClick={() => setPreviewNewDraft((v) => !v)}>
                {previewNewDraft ? '回到当前稿' : `先读新稿前 ${liveDraft.pages.length} 章`}
              </GlassCapsule>
            ) : null}
          </div>
        </div>
      )}

      {isStreamingDraft && !regenerate.isPending && (
        <div role="status" className={`relative z-10 mx-auto ${colMaxWidth} px-5 pt-5`}>
          <div
            className="rounded-2xl px-4 py-3 text-xs flex items-center gap-2.5"
            style={{ backgroundColor: readerTheme.surfaceBg, border: `1px solid ${readerTheme.border}`, color: readerTheme.bodyColor }}
          >
            <RefreshCw className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: readerTheme.accentColor }} />
            <span>
              {liveCounts.total > 0 && liveCounts.written >= liveCounts.total
                ? '全书初稿已就绪，正在做最终润色，完成后自动更新…'
                : `边写边读 · 已完稿 ${pages.length}${liveCounts.total > 0 ? ` / ${liveCounts.total}` : ''} 章，后续章节会自动续接`}
            </span>
          </div>
        </div>
      )}

      {previous && story?.previous && (
        <div className={`relative z-10 mx-auto ${colMaxWidth} px-5 pt-5`}>
          <div
            className="rounded-2xl p-4 flex flex-wrap gap-3 items-center justify-between text-sm"
            style={{ backgroundColor: readerTheme.surfaceBg, border: `1px solid ${readerTheme.border}`, color: readerTheme.titleColor }}
          >
            <span>{confirmSwap ? '片库会优先打开这一稿。另一稿仍可阅读。' : '正在读上一稿，当前稿仍然保留。'}</span>
            {story.can_swap && (
              <GlassCapsule size="sm" active={confirmSwap} disabled={swap.isPending}
                onClick={() => confirmSwap ? swap.mutate() : setConfirmSwap(true)}>
                {confirmSwap ? '确认换回' : '换回这一稿'}
              </GlassCapsule>
            )}
          </div>
        </div>
      )}
      {!isStreamingDraft && story && (story.novelized === false || story.warning) && (
        <div className={`relative z-10 ${colMaxWidth} mx-auto px-5 pt-5`}>
          <aside role="alert" className="rounded-2xl border border-amber-400/30 bg-amber-400/10 text-amber-200 p-4 space-y-3 text-sm">
            <p>
              {story.warning ||
                (canGenerateStory
                  ? '本次未能生成视觉小说，当前显示原始章节。可切换模型后重新生成。'
                  : '当前显示已保存的章节内容。')}
            </p>
            {(expCap.can_configure || canGenerateStory) ? (
              <div className="flex flex-wrap gap-2">
                {expCap.can_configure ? (
                  <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=ai')}>查看模型设置</GlassCapsule>
                ) : null}
                {canGenerateStory ? (
                  <GlassCapsule size="sm" active={confirmRegen} disabled={isFetching} onClick={handleRegenClick}>
                    {regenerate.isPending ? '生成中…' : confirmRegen ? '再点确认重写' : '重新生成'}
                  </GlassCapsule>
                ) : null}
              </div>
            ) : null}
          </aside>
        </div>
      )}
      {!isBookMode && cacheBadge && (
        <div className={`relative z-10 ${colMaxWidth} mx-auto px-5 pt-4 text-xs`} style={{ color: readerTheme.mutedColor }}>
          约 {totalWords.toLocaleString()} 字 {cacheBadge}
        </div>
      )}
      {/* 正文内容 */}
      {metaId > 0 && !capReady ? (
        <div className={`relative z-10 ${colMaxWidth} mx-auto px-5 pt-10 space-y-6`}>
          <SkeletonBlock className="h-64 rounded-3xl" />
          <SkeletonBlock className="h-44 rounded-3xl" />
        </div>
      ) : capReady && !canFetchStory ? (
        <div className="relative z-10 max-w-xl mx-auto px-5 pt-16">
          <EmptyGlassState
            title="暂无可阅读的视觉小说"
            desc={
              expCap.can_configure
                ? '当前影片尚未缓存视觉小说，且暂未启用视觉小说生成。可返回原影片继续观看，或前往 AI 设置配置模型。'
                : '当前影片暂无已生成的视觉小说，可返回原影片继续观看。'
            }
            action={
              <div className="flex flex-wrap items-center justify-center gap-2">
                {metaId > 0 ? (
                  <>
                    <PrimaryCta size="sm" onClick={() => navigate(`/item/${metaId}`)}>
                      返回影片详情
                    </PrimaryCta>
                    <GlassCapsule size="sm" onClick={() => navigate(`/play/${metaId}`)}>
                      <Play className="w-3.5 h-3.5 fill-current" /> 播放原片
                    </GlassCapsule>
                  </>
                ) : (
                  <PrimaryCta size="sm" onClick={() => navigate(-1)}>
                    返回上一页
                  </PrimaryCta>
                )}
                {expCap.can_configure ? (
                  <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=ai')}>
                    前往 AI 设置
                  </GlassCapsule>
                ) : null}
              </div>
            }
          />
        </div>
      ) : isLoading && !isStreamingDraft ? (
        <div className={`relative z-10 ${colMaxWidth} mx-auto px-5 pt-10 space-y-6`}>
          <div
            className="rounded-2xl px-5 py-4 text-xs flex items-center gap-3"
            style={{ backgroundColor: readerTheme.surfaceBg, border: `1px solid ${readerTheme.border}`, color: readerTheme.bodyColor }}
          >
            <RefreshCw className="w-4 h-4 animate-spin shrink-0" style={{ color: readerTheme.accentColor }} />
            <span>
              {progress ? `${progress} 可关闭页面，稍后从「写作记录」找回。` : !canGenerateStory
                ? '正在加载已缓存的视觉小说…'
                : cachedStyles.includes(effectiveStyle)
                  ? '正在打开已保存的小说…'
                  : effectiveStyle !== 'noir'
                  ? '正在安排人物视角，按章节写作…'
                  : '正在加载视觉轻小说章节…'}
            </span>
          </div>
          <SkeletonBlock className="h-64 rounded-3xl" />
          <SkeletonBlock className="h-44 rounded-3xl" />
        </div>
      ) : pages.length === 0 ? (
        <div className="relative z-10 max-w-xl mx-auto px-5 pt-16">
          <EmptyGlassState
            title="暂无可用的视觉小说章节"
            desc={
              story?.error || (isError
                ? '这次没能打开故事。请确认连接后再试，已保存的稿件会保留。'
                : canGenerateStory
                  ? '请先在影片详情页完成剧情章节拆解'
                  : '当前影片暂无可阅读的视觉小说，可返回原影片继续观看。')
            }
            action={
              metaId > 0 ? (
                <div className="flex flex-wrap items-center justify-center gap-2">
                  <PrimaryCta size="sm" onClick={() => navigate(`/item/${metaId}?tab=chapters`)}>
                    去拆解剧情章节
                  </PrimaryCta>
                  <GlassCapsule size="sm" onClick={() => navigate(`/play/${metaId}`)}>
                    <Play className="w-3.5 h-3.5 fill-current" /> 播放原片
                  </GlassCapsule>
                </div>
              ) : undefined
            }
          />
        </div>
      ) : isBookMode ? (
        /* === 模式 A：精装书卷沉浸连续阅读（与暗金书腰书架浑然一体） === */
        <main className={`relative z-10 ${colMaxWidth} mx-auto px-5 sm:px-7 pt-8 sm:pt-12 space-y-14 sm:space-y-16`}>
          {/* 精装卷首扉页 */}
          <section
            className="text-center space-y-6 pb-12"
            style={{ borderBottom: `1px solid ${readerTheme.border}` }}
          >
            {fallbackImg ? (
              <div
                className={`relative max-w-[880px] mx-auto aspect-[16/9] rounded-2xl overflow-hidden ${plateShadowCls}`}
                style={{ border: `1px solid ${readerTheme.border}` }}
              >
                <img
                  src={transport.resolveMediaUrl(fallbackImg)}
                  onLoad={(e) => {
                    if (e.currentTarget.naturalWidth === 0) {
                      setFailedHeroSrcs((prev) => (prev.has(fallbackImg) ? prev : new Set(prev).add(fallbackImg)));
                    }
                  }}
                  onError={() =>
                    setFailedHeroSrcs((prev) => (prev.has(fallbackImg) ? prev : new Set(prev).add(fallbackImg)))
                  }
                  alt={displayTitle}
                  className="w-full h-full object-cover object-[50%_20%]"
                />
                <div
                  className="pointer-events-none absolute inset-0"
                  style={{
                    background: readerTheme.isLight
                      ? 'linear-gradient(180deg, rgba(0,0,0,0) 70%, rgba(25,18,12,0.18) 100%)'
                      : 'linear-gradient(180deg, rgba(11,9,15,0) 65%, rgba(11,9,15,0.45) 100%)',
                  }}
                />
              </div>
            ) : null}

            <div className="space-y-4 pt-2">
              {/* 极淡文风与原片落款 */}
              <div
                className="text-[11px] tracking-[0.16em] flex items-center justify-center gap-2 flex-wrap"
                style={{ color: readerTheme.goldColor }}
              >
                <span>{displayStory?.novelized === false ? '原始章节' : activeStyleMeta.label}</span>
                {detail?.number ? (
                  <>
                    <span style={{ color: readerTheme.faintColor }}>·</span>
                    <span className="font-mono tracking-[0.06em]" style={{ color: readerTheme.mutedColor }}>
                      原片 {detail.number}
                    </span>
                  </>
                ) : null}
              </div>

              {/* 衬线大书名 */}
              <h1
                className="book-serif text-2xl sm:text-[34px] font-semibold leading-[1.35] tracking-[0.02em] px-2"
                style={{ color: readerTheme.titleColor }}
              >
                《{displayTitle}》
              </h1>

              {/* 暗金细分割短线 */}
              <div
                className="w-12 h-[1px] mx-auto"
                style={{ backgroundColor: readerTheme.goldColor, opacity: 0.55 }}
              />

              {/* 卷首题记 */}
              {displayStory?.epigraph ? (
                <p
                  className="book-serif italic text-[14.5px] sm:text-[15.5px] leading-[1.85] max-w-lg mx-auto px-2"
                  style={{ color: readerTheme.mutedColor }}
                >
                  “{displayStory.epigraph}”
                </p>
              ) : null}

              {/* 字数、时长与原片静默入口 */}
              <div
                className="pt-1 flex flex-wrap items-center justify-center gap-x-4 gap-y-1.5 text-[11.5px] tabular-nums"
                style={{ color: readerTheme.faintColor }}
              >
                <span>
                  {isStreamingDraft && liveCounts.total > pages.length
                    ? `已写 ${pages.length} / ${liveCounts.total} 章`
                    : `共 ${pages.length} 章`}
                </span>
                <span>约 {totalWords.toLocaleString()} 字</span>
                <span>预计 {estMinutes} 分钟</span>
                {metaId > 0 ? (
                  <>
                    <span>·</span>
                    <button
                      type="button"
                      onClick={() => navigate(`/item/${metaId}`)}
                      className="cursor-pointer hover:underline"
                      style={{ color: readerTheme.mutedColor }}
                    >
                      查看原片
                    </button>
                    <button
                      type="button"
                      onClick={() => navigate(`/play/${metaId}`)}
                      className="cursor-pointer hover:underline"
                      style={{ color: readerTheme.accentColor }}
                    >
                      跳转正片
                    </button>
                  </>
                ) : null}
              </div>
            </div>
          </section>

          {/* 完整章节正文流（剧场对开 OR 杂志环绕/顶图画廊） */}
          {isCinemaLayout ? (
            (() => {
              const stageIdx = Math.min(Math.max(0, curIdx), Math.max(0, pages.length - 1));
              const stagePage = pages[stageIdx] || pages[0];
              const stageFrames = stagePage ? pageFrames(stagePage) : [];
              const stageSubIdx = stagePage
                ? Math.min(Math.max(0, mobileFrameMap[stagePage.idx] ?? 0), Math.max(0, stageFrames.length - 1))
                : 0;
              const stageFrameUrl = stageFrames[stageSubIdx] || stageFrames[0] || '';
              const stageFrameMs = stagePage
                ? stageFrameUrl
                  ? parseFrameMs(stageFrameUrl, stagePage.start_ms)
                  : stagePage.start_ms
                : 0;
              const stageQuote = stagePage && !stagePage.inline_dialogue ? cleanQuote(stagePage.quote) : '';
              const stageAutoPlay = Boolean(
                stagePage &&
                  (readerPrefs.clipMode === 'chapter'
                    ? Boolean(frameClipOf(stagePage, stageSubIdx))
                    : readerPrefs.clipMode === 'curated'
                      ? stageSubIdx === 0 && Boolean(stagePage.clip)
                      : false),
              );

              return (
                <div className="lg:grid lg:grid-cols-12 lg:gap-10 xl:gap-14 lg:items-start">
                  {/* 左侧粘性视觉剧场（桌面 lg+ 专属） */}
                  {stagePage ? (
                    <aside
                      aria-label="当前章节视觉剧场"
                      className="hidden lg:block lg:col-span-7 sticky"
                      style={{ top: readingTop + 20 }}
                    >
                      <div className="relative">
                        {/* 柔和氛围背光 */}
                        <div
                          aria-hidden="true"
                          className="pointer-events-none absolute -inset-4 rounded-3xl blur-3xl opacity-35 transition-opacity duration-500"
                          style={{
                            background: readerTheme.isLight
                              ? `radial-gradient(circle at 50% 40%, ${readerTheme.goldColor}26, transparent 70%)`
                              : `radial-gradient(circle at 50% 40%, ${readerTheme.accentColor}38, transparent 72%)`,
                          }}
                        />

                        <div
                          className="relative rounded-3xl p-4 xl:p-5 space-y-4 shadow-2xl transition-colors duration-300"
                          style={{
                            backgroundColor: readerTheme.surfaceBg,
                            border: `1px solid ${readerTheme.border}`,
                          }}
                        >
                          {stageFrameUrl ? (
                            <StoryHeroFrame
                              frameKey={`cinema-${stagePage.idx}-${stageSubIdx}`}
                              staticUrl={stageFrameUrl}
                              clipUrl={frameClipOf(stagePage, stageSubIdx)}
                              autoPlay={stageAutoPlay}
                              clipsEnabled={clipsEnabled}
                              activeMotionKey={activeMotionKey}
                              onClaimMotion={claimMotion}
                              onReleaseMotion={releaseMotion}
                              caption={stageSubIdx === 0 ? stageQuote : ''}
                              eager
                              timestampMs={stageFrameMs}
                              className={`rounded-2xl shadow-2xl ${plateShadowCls}`}
                              onOpenLightbox={() => openFrameLightbox(stagePage, stageSubIdx)}
                              onJumpPlay={() =>
                                navigate(`/play/${metaId}?t=${Math.floor(stageFrameMs / 1000)}`)
                              }
                            />
                          ) : (
                            <div
                              className="aspect-video rounded-2xl flex items-center justify-center"
                              style={{ backgroundColor: readerTheme.surfaceHover, color: readerTheme.faintColor }}
                            >
                              <Film className="w-8 h-8" />
                            </div>
                          )}

                          {/* 剧场下方典雅铭牌 */}
                          <div className="space-y-3 px-1">
                            <div className="flex items-start justify-between gap-3">
                              <div className="min-w-0 space-y-1">
                                <div
                                  className="book-serif text-xs tracking-[0.18em]"
                                  style={{ color: readerTheme.goldColor }}
                                >
                                  第 {toChineseChapterNum(stageIdx + 1)} 章 · 共 {pages.length} 章
                                </div>
                                <h3
                                  className="book-serif text-base xl:text-lg font-semibold leading-snug line-clamp-2"
                                  style={{ color: readerTheme.titleColor }}
                                >
                                  {stagePage.title}
                                </h3>
                              </div>

                              <button
                                type="button"
                                onClick={() =>
                                  navigate(`/play/${metaId}?t=${Math.floor(stageFrameMs / 1000)}`)
                                }
                                className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium cursor-pointer transition-all hover:brightness-110 tabular-nums"
                                style={{
                                  backgroundColor: readerTheme.isLight
                                    ? 'rgba(168, 59, 100, 0.12)'
                                    : 'rgba(217, 83, 130, 0.22)',
                                  color: readerTheme.accentColor,
                                  border: `1px solid ${readerTheme.accentColor}44`,
                                }}
                              >
                                <Play className="w-3 h-3 fill-current" />
                                跳至 {formatMs(stageFrameMs)} 播放
                              </button>
                            </div>

                            {stageQuote ? (
                              <p
                                className="book-serif italic text-[13.5px] leading-relaxed px-3 py-2 rounded-xl"
                                style={{
                                  backgroundColor: readerTheme.quoteBg,
                                  color: readerTheme.titleColor,
                                  borderLeft: `2px solid ${readerTheme.goldColor}`,
                                }}
                              >
                                「{stageQuote}」
                              </p>
                            ) : null}

                            {/* 3-帧胶片切换条 */}
                            {stageFrames.length > 1 ? (
                              <div className="grid grid-cols-3 gap-2.5 pt-0.5">
                                {stageFrames.slice(0, 3).map((fUrl, fi) => {
                                  const fMs = parseFrameMs(fUrl, stagePage.start_ms);
                                  const sel = fi === stageSubIdx;
                                  return (
                                    <button
                                      key={`${stagePage.idx}-cth-${fi}`}
                                      type="button"
                                      onClick={() =>
                                        setMobileFrameMap((prev) => ({ ...prev, [stagePage.idx]: fi }))
                                      }
                                      className="relative aspect-[16/10] rounded-xl overflow-hidden cursor-pointer transition-all"
                                      style={{
                                        opacity: sel ? 1 : 0.56,
                                        border: sel
                                          ? `2px solid ${readerTheme.goldColor}`
                                          : `1px solid ${readerTheme.border}`,
                                      }}
                                    >
                                      {!failedThumbUrls.has(fUrl) ? (
                                        <img
                                          src={transport.resolveMediaUrl(fUrl)}
                                          alt=""
                                          loading="lazy"
                                          decoding="async"
                                          onLoad={(e) => {
                                            if (e.currentTarget.naturalWidth === 0) markThumbFailed(fUrl);
                                          }}
                                          onError={() => markThumbFailed(fUrl)}
                                          className="w-full h-full object-cover"
                                        />
                                      ) : (
                                        <div className="w-full h-full bg-white/[0.06] flex items-center justify-center text-white/30">
                                          <Film className="w-3.5 h-3.5" />
                                        </div>
                                      )}
                                      <span className="absolute bottom-1 left-1.5 px-1.5 py-0.5 rounded bg-black/65 text-[10px] font-mono text-white/90 tabular-nums">
                                        {formatMs(fMs)}
                                      </span>
                                    </button>
                                  );
                                })}
                              </div>
                            ) : null}

                            {/* 快捷上下章切镜 */}
                            <div
                              className="flex items-center justify-between gap-2 pt-2.5"
                              style={{ borderTop: `1px solid ${readerTheme.border}` }}
                            >
                              <button
                                type="button"
                                disabled={stageIdx <= 0}
                                onClick={() => jumpToChapter(Math.max(0, stageIdx - 1))}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-full text-xs font-medium disabled:opacity-35 cursor-pointer transition-colors"
                                style={{
                                  backgroundColor: readerTheme.surfaceHover,
                                  color: readerTheme.titleColor,
                                }}
                              >
                                <ChevronLeft className="w-3.5 h-3.5" /> 上一章
                              </button>
                              <span
                                className="text-[11px] tabular-nums"
                                style={{ color: readerTheme.faintColor }}
                              >
                                {stageIdx + 1} / {pages.length}
                              </span>
                              <button
                                type="button"
                                disabled={stageIdx >= pages.length - 1}
                                onClick={() => jumpToChapter(Math.min(pages.length - 1, stageIdx + 1))}
                                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-full text-xs font-medium disabled:opacity-35 cursor-pointer transition-colors"
                                style={{
                                  backgroundColor: readerTheme.surfaceHover,
                                  color: readerTheme.titleColor,
                                }}
                              >
                                下一章 <ChevronRight className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>
                        </div>
                      </div>
                    </aside>
                  ) : null}

                  {/* 右侧精排正文流（< lg 自动退化为干净单栏插图 + 正文） */}
                  <div className="lg:col-span-5 space-y-14">
                    {pages.map((pg, idx) => {
                      const frames = pageFrames(pg);
                      const paras = narrationLines(pg.narration);
                      const pov = povBadge(pg.pov);
                      const quote = pg.inline_dialogue ? '' : cleanQuote(pg.quote);
                      const isActiveChapter = idx === stageIdx;
                      const autoPlayLead =
                        readerPrefs.clipMode === 'chapter'
                          ? Boolean(frameClipOf(pg, 0))
                          : readerPrefs.clipMode === 'curated'
                            ? Boolean(pg.clip)
                            : false;
                      const activeSubIdx = Math.min(
                        Math.max(0, mobileFrameMap[pg.idx] ?? 0),
                        Math.max(0, frames.length - 1),
                      );
                      const activeFrameUrl = frames[activeSubIdx] || frames[0] || '';
                      const activeFrameMs = activeFrameUrl ? parseFrameMs(activeFrameUrl, pg.start_ms) : pg.start_ms;

                      return (
                        <article
                          id={`story-ch-${idx}`}
                          key={pg.idx}
                          onClick={() => setCurIdx(idx)}
                          className="space-y-5 rounded-2xl transition-all duration-300 lg:pl-5 lg:border-l-2"
                          style={{
                            scrollMarginTop: readingTop,
                            borderLeftColor: isActiveChapter ? readerTheme.goldColor : readerTheme.border,
                          }}
                        >
                          <header
                            className="space-y-2 pt-1 pb-3.5 cursor-pointer"
                            style={{ borderBottom: `1px solid ${readerTheme.border}` }}
                          >
                            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
                              <span
                                className="book-serif text-xs tracking-[0.2em] shrink-0 whitespace-nowrap transition-opacity"
                                style={{
                                  color: isActiveChapter ? readerTheme.accentColor : readerTheme.goldColor,
                                  fontWeight: isActiveChapter ? 600 : 400,
                                }}
                              >
                                第 {toChineseChapterNum(idx + 1)} 章
                              </span>
                              <div className="flex items-center gap-3 text-[11.5px]">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    navigate(`/play/${metaId}?t=${Math.floor(pg.start_ms / 1000)}`);
                                  }}
                                  title={`从第 ${idx + 1} 章 ${formatMs(pg.start_ms)} 开始播放`}
                                  className="inline-flex items-center gap-1 tabular-nums cursor-pointer transition-opacity opacity-70 hover:opacity-100 touch-manipulation"
                                  style={{ color: readerTheme.mutedColor }}
                                >
                                  <Play className="w-2.5 h-2.5 fill-current" style={{ color: readerTheme.accentColor }} />
                                  <span>{formatMs(pg.start_ms)}</span>
                                </button>
                                {voicePicker(pg) ?? (pov ? (
                                  <span className="text-[11px]" style={{ color: readerTheme.faintColor }}>
                                    {pov.text}
                                  </span>
                                ) : null)}
                                {pg.kind === 'nsfw' && !pg.inline_dialogue ? (
                                  <span className="text-[11px] font-medium" style={{ color: readerTheme.accentColor }}>
                                    · 高潮
                                  </span>
                                ) : null}
                              </div>
                            </div>

                            <h2
                              className={`${proseFontCls} text-xl sm:text-[23px] font-semibold leading-[1.42] tracking-[0.015em]`}
                              style={{ color: readerTheme.titleColor }}
                            >
                              {pg.title}
                            </h2>
                          </header>

                          {/* 移动端与平板（< lg）：精炼单画框 + 胶片切帧条 */}
                          <div className="lg:hidden space-y-4">
                            {activeFrameUrl ? (
                              <figure className="space-y-2">
                                <StoryHeroFrame
                                  frameKey={`cm-mb-${pg.idx}-${activeSubIdx}`}
                                  staticUrl={activeFrameUrl}
                                  clipUrl={frameClipOf(pg, activeSubIdx)}
                                  autoPlay={activeSubIdx === 0 && autoPlayLead}
                                  clipsEnabled={clipsEnabled}
                                  activeMotionKey={activeMotionKey}
                                  onClaimMotion={claimMotion}
                                  onReleaseMotion={releaseMotion}
                                  caption={activeSubIdx === 0 ? quote : ''}
                                  compact
                                  eager={idx === 0 && activeSubIdx === 0}
                                  timestampMs={activeFrameMs}
                                  className={`rounded-xl ${plateShadowCls}`}
                                  onOpenLightbox={() => openFrameLightbox(pg, activeSubIdx)}
                                  onJumpPlay={() =>
                                    navigate(`/play/${metaId}?t=${Math.floor(activeFrameMs / 1000)}`)
                                  }
                                />
                                {frames.length > 1 ? (
                                  <div className="grid grid-cols-3 gap-2">
                                    {frames.slice(0, 3).map((fUrl, fi) => {
                                      const fMs = parseFrameMs(fUrl, pg.start_ms);
                                      const sel = fi === activeSubIdx;
                                      return (
                                        <button
                                          key={`${pg.idx}-cmth-${fi}`}
                                          type="button"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            setMobileFrameMap((prev) => ({ ...prev, [pg.idx]: fi }));
                                          }}
                                          className="relative aspect-[16/10] rounded-lg overflow-hidden cursor-pointer transition-all"
                                          style={{
                                            opacity: sel ? 1 : 0.55,
                                            border: sel
                                              ? `1.5px solid ${readerTheme.goldColor}`
                                              : `1px solid ${readerTheme.border}`,
                                          }}
                                        >
                                          {!failedThumbUrls.has(fUrl) ? (
                                            <img
                                              src={transport.resolveMediaUrl(fUrl)}
                                              alt=""
                                              loading="lazy"
                                              decoding="async"
                                              onLoad={(e) => {
                                                if (e.currentTarget.naturalWidth === 0) markThumbFailed(fUrl);
                                              }}
                                              onError={() => markThumbFailed(fUrl)}
                                              className="w-full h-full object-cover"
                                            />
                                          ) : (
                                            <div className="w-full h-full bg-white/[0.06] flex items-center justify-center text-white/30">
                                              <Film className="w-3.5 h-3.5" />
                                            </div>
                                          )}
                                          <span className="absolute bottom-1 left-1.5 text-[9.5px] font-mono text-white/90 drop-shadow">
                                            {formatMs(fMs)}
                                          </span>
                                        </button>
                                      );
                                    })}
                                  </div>
                                ) : null}
                              </figure>
                            ) : null}
                          </div>

                          {/* 正文段落 */}
                          <div className="space-y-4">
                            {paras.map((para, pi) => (
                              <p
                                key={pi}
                                className={`${proseFontCls} ${proseIndentCls} tracking-[0.025em]`}
                                style={proseStyle}
                              >
                                {para}
                              </p>
                            ))}
                          </div>

                          {/* 章末原声摘录 */}
                          {quote ? (
                            <blockquote
                              className="flex items-stretch gap-3.5 px-4 py-3 rounded-xl"
                              style={{ backgroundColor: readerTheme.quoteBg }}
                            >
                              <div
                                className="w-[2px] rounded-full shrink-0"
                                style={{
                                  backgroundColor:
                                    pg.kind === 'nsfw' ? readerTheme.accentColor : readerTheme.goldColor,
                                }}
                              />
                              <p
                                className="book-serif italic text-[14.5px] leading-relaxed"
                                style={{ color: readerTheme.titleColor }}
                              >
                                「{quote}」
                              </p>
                            </blockquote>
                          ) : null}

                          {idx < pages.length - 1 ? (
                            <div
                              className="flex items-center justify-center gap-4 pt-6 select-none"
                              style={{ color: readerTheme.faintColor }}
                            >
                              <span className="w-10 h-[1px]" style={{ backgroundColor: readerTheme.border }} />
                              <span className="text-[11px] tracking-[0.4em]">❖</span>
                              <span className="w-10 h-[1px]" style={{ backgroundColor: readerTheme.border }} />
                            </div>
                          ) : null}
                        </article>
                      );
                    })}
                  </div>
                </div>
              );
            })()
          ) : (
            pages.map((pg, idx) => {
            const frames = pageFrames(pg);
            const paras = narrationLines(pg.narration);
            const pov = povBadge(pg.pov);
            const quote = pg.inline_dialogue ? '' : cleanQuote(pg.quote);
            const useMagazineDesktop = readerPrefs.layout === 'magazine';
            const totalChars = paras.reduce((s, p) => s + p.length, 0);
            const autoPlayLead =
              readerPrefs.clipMode === 'chapter'
                ? Boolean(frameClipOf(pg, 0))
                : readerPrefs.clipMode === 'curated'
                  ? Boolean(pg.clip)
                  : false;

            // Smart magazine float placement: alternate right -> left -> right only when prose is long enough to wrap cleanly
            const showFloat1 = frames.length >= 2 && paras.length >= 3 && totalChars >= 220;
            const showFloat2 = frames.length >= 3 && paras.length >= 5 && totalChars >= 400;
            const float1BeforePara = showFloat1 ? Math.max(2, Math.floor(paras.length * 0.45)) : -1;
            const float2BeforePara = showFloat2 ? Math.max(float1BeforePara + 2, Math.floor(paras.length * 0.78)) : -1;

            // Active frame index for compact single-plate switcher (mobile & short-chapter fallback)
            const activeSubIdx = Math.min(Math.max(0, mobileFrameMap[pg.idx] ?? 0), Math.max(0, frames.length - 1));
            const activeFrameUrl = frames[activeSubIdx] || frames[0] || '';
            const activeFrameMs = activeFrameUrl ? parseFrameMs(activeFrameUrl, pg.start_ms) : pg.start_ms;

            return (
              <article
                id={`story-ch-${idx}`}
                key={pg.idx}
                className="space-y-6"
                style={{ scrollMarginTop: readingTop }}
              >
                {/* 典雅章首：中文序章 + 衬线章标题 + 静默时间戳与视角切换 */}
                <header
                  className="space-y-2.5 pt-2 pb-4"
                  style={{ borderBottom: `1px solid ${readerTheme.border}` }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
                    <span
                      className="book-serif text-xs tracking-[0.2em] shrink-0 whitespace-nowrap"
                      style={{ color: readerTheme.goldColor }}
                    >
                      第 {toChineseChapterNum(idx + 1)} 章
                    </span>
                    <div className="flex items-center gap-3 text-[11.5px]">
                      <button
                        type="button"
                        onClick={() => navigate(`/play/${metaId}?t=${Math.floor(pg.start_ms / 1000)}`)}
                        title={`从第 ${idx + 1} 章 ${formatMs(pg.start_ms)} 开始播放`}
                        className="inline-flex items-center gap-1 tabular-nums cursor-pointer transition-opacity opacity-70 hover:opacity-100 touch-manipulation"
                        style={{ color: readerTheme.mutedColor }}
                      >
                        <Play className="w-2.5 h-2.5 fill-current" style={{ color: readerTheme.accentColor }} />
                        <span>{formatMs(pg.start_ms)}</span>
                      </button>
                      {voicePicker(pg) ?? (pov ? (
                        <span className="text-[11px]" style={{ color: readerTheme.faintColor }}>
                          {pov.text}
                        </span>
                      ) : null)}
                      {pg.kind === 'nsfw' && !pg.inline_dialogue ? (
                        <span className="text-[11px] font-medium" style={{ color: readerTheme.accentColor }}>
                          · 高潮
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <h2
                    className={`${proseFontCls} text-xl sm:text-[26px] font-semibold leading-[1.4] tracking-[0.015em]`}
                    style={{ color: readerTheme.titleColor }}
                  >
                    {pg.title}
                  </h2>
                </header>

                {/* 手机端（< md）：精炼单画框 + 极简胶片切帧条 + 流畅纯正文（彻底告别满屏大图堆叠） */}
                <div className="md:hidden space-y-5">
                  {activeFrameUrl ? (
                    <figure className="space-y-2">
                      <StoryHeroFrame
                        frameKey={`mb-${pg.idx}-${activeSubIdx}`}
                        staticUrl={activeFrameUrl}
                        clipUrl={frameClipOf(pg, activeSubIdx)}
                        autoPlay={activeSubIdx === 0 && autoPlayLead}
                        clipsEnabled={clipsEnabled}
                        activeMotionKey={activeMotionKey}
                        onClaimMotion={claimMotion}
                        onReleaseMotion={releaseMotion}
                        caption={activeSubIdx === 0 ? quote : ''}
                        compact
                        eager={idx === 0 && activeSubIdx === 0}
                        timestampMs={activeFrameMs}
                        className={`rounded-xl ${plateShadowCls}`}
                        onOpenLightbox={() => openFrameLightbox(pg, activeSubIdx)}
                        onJumpPlay={() =>
                          navigate(`/play/${metaId}?t=${Math.floor(activeFrameMs / 1000)}`)
                        }
                      />
                      {frames.length > 1 ? (
                        <div className="grid grid-cols-3 gap-2">
                          {frames.slice(0, 3).map((fUrl, fi) => {
                            const fMs = parseFrameMs(fUrl, pg.start_ms);
                            const sel = fi === activeSubIdx;
                            return (
                              <button
                                key={`${pg.idx}-mth-${fi}`}
                                type="button"
                                onClick={() => setMobileFrameMap((prev) => ({ ...prev, [pg.idx]: fi }))}
                                className="relative aspect-[16/10] rounded-lg overflow-hidden cursor-pointer transition-all"
                                style={{
                                  opacity: sel ? 1 : 0.55,
                                  border: sel
                                    ? `1.5px solid ${readerTheme.goldColor}`
                                    : `1px solid ${readerTheme.border}`,
                                }}
                              >
                                {!failedThumbUrls.has(fUrl) ? (
                                  <img
                                    src={transport.resolveMediaUrl(fUrl)}
                                    alt=""
                                    loading="lazy"
                                    onLoad={(e) => {
                                      if (e.currentTarget.naturalWidth === 0) markThumbFailed(fUrl);
                                    }}
                                    onError={() => markThumbFailed(fUrl)}
                                    className="w-full h-full object-cover"
                                  />
                                ) : (
                                  <div className="w-full h-full bg-white/[0.06] flex items-center justify-center text-white/30">
                                    <Film className="w-3.5 h-3.5" />
                                  </div>
                                )}
                                <span className="absolute bottom-1 left-1.5 text-[9.5px] font-mono text-white/90 drop-shadow">
                                  {formatMs(fMs)}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      ) : null}
                    </figure>
                  ) : null}

                  <div className="space-y-4">
                    {paras.map((para, pi) => (
                      <p
                        key={pi}
                        className={`${proseFontCls} ${proseIndentCls} tracking-[0.025em]`}
                        style={proseStyle}
                      >
                        {para}
                      </p>
                    ))}
                  </div>
                </div>

                {/* 桌面端方案 B：独立文艺杂志（辅图缩小左右浮排，正文自然环绕，彻底告别论坛一图一段） */}
                {useMagazineDesktop ? (
                  <div className="hidden md:block flow-root">
                    {/* 右浮主插画卡（~42% 宽，配暗金细线图注；短章节自动附极简小切帧条防浮排碰撞） */}
                    {activeFrameUrl ? (
                      <figure className="float-right w-[42%] max-w-[440px] ml-9 mb-5 mt-1 space-y-2.5">
                        <StoryHeroFrame
                          frameKey={`mg-${pg.idx}-${showFloat1 ? 0 : activeSubIdx}`}
                          staticUrl={showFloat1 ? frames[0] : activeFrameUrl}
                          clipUrl={frameClipOf(pg, showFloat1 ? 0 : activeSubIdx)}
                          autoPlay={(showFloat1 || activeSubIdx === 0) && autoPlayLead}
                          clipsEnabled={clipsEnabled}
                          activeMotionKey={activeMotionKey}
                          onClaimMotion={claimMotion}
                          onReleaseMotion={releaseMotion}
                          caption=""
                          compact
                          eager={idx === 0}
                          timestampMs={showFloat1 ? parseFrameMs(frames[0], pg.start_ms) : activeFrameMs}
                          className={`rounded-xl ${plateShadowCls}`}
                          onOpenLightbox={() => openFrameLightbox(pg, showFloat1 ? 0 : activeSubIdx)}
                          onJumpPlay={() =>
                            navigate(
                              `/play/${metaId}?t=${Math.floor(
                                (showFloat1 ? parseFrameMs(frames[0], pg.start_ms) : activeFrameMs) / 1000,
                              )}`,
                            )
                          }
                        />
                        <figcaption
                          className="flex items-baseline justify-between gap-2 pb-2 text-[11px]"
                          style={{
                            color: readerTheme.faintColor,
                            borderBottom: `1px solid ${readerTheme.goldColor}33`,
                          }}
                        >
                          <span
                            className="book-serif italic truncate"
                            style={{ color: readerTheme.mutedColor }}
                          >
                            {quote ? `「${quote}」` : `Fig. 01 · ${pg.title}`}
                          </span>
                          <span className="font-mono shrink-0 tabular-nums">
                            {formatMs(showFloat1 ? parseFrameMs(frames[0], pg.start_ms) : activeFrameMs)}
                          </span>
                        </figcaption>

                        {/* 若本章文字较短不适合多图浮排，其余 2 帧收成极小胶片点，零拥挤 */}
                        {!showFloat1 && frames.length > 1 ? (
                          <div className="grid grid-cols-3 gap-1.5 pt-0.5">
                            {frames.slice(0, 3).map((fUrl, fi) => {
                              const sel = fi === activeSubIdx;
                              return (
                                <button
                                  key={`${pg.idx}-smf-${fi}`}
                                  type="button"
                                  onClick={() => setMobileFrameMap((prev) => ({ ...prev, [pg.idx]: fi }))}
                                  className="relative aspect-[16/10] rounded-md overflow-hidden cursor-pointer transition-opacity"
                                  style={{
                                    opacity: sel ? 1 : 0.48,
                                    border: sel
                                      ? `1.5px solid ${readerTheme.goldColor}`
                                      : `1px solid ${readerTheme.border}`,
                                  }}
                                >
                                  {!failedThumbUrls.has(fUrl) ? (
                                    <img
                                      src={transport.resolveMediaUrl(fUrl)}
                                      alt=""
                                      loading="lazy"
                                      onLoad={(e) => {
                                        if (e.currentTarget.naturalWidth === 0) markThumbFailed(fUrl);
                                      }}
                                      onError={() => markThumbFailed(fUrl)}
                                      className="w-full h-full object-cover"
                                    />
                                  ) : (
                                    <div className="w-full h-full bg-white/[0.06] flex items-center justify-center text-white/30">
                                      <Film className="w-3 h-3" />
                                    </div>
                                  )}
                                </button>
                              );
                            })}
                          </div>
                        ) : null}
                      </figure>
                    ) : null}

                    {/* 流畅环绕正文 + 按段落节奏交替穿插左浮/右浮精致辅图 */}
                    {paras.map((para, pi) => {
                      const f1Ms = showFloat1 && pi === float1BeforePara ? parseFrameMs(frames[1], pg.start_ms) : 0;
                      const f2Ms = showFloat2 && pi === float2BeforePara ? parseFrameMs(frames[2], pg.start_ms) : 0;
                      return (
                        <React.Fragment key={`${pg.idx}-mp-${pi}`}>
                          {showFloat1 && pi === float1BeforePara ? (
                            <>
                              <div className="clear-both h-1" />
                              <figure className="float-left w-[40%] max-w-[400px] mr-9 mt-1 mb-5 space-y-2">
                              <StoryHeroFrame
                                frameKey={`mg-${pg.idx}-1`}
                                staticUrl={frames[1]}
                                clipUrl={frameClipOf(pg, 1)}
                                autoPlay={false}
                                clipsEnabled={clipsEnabled}
                                activeMotionKey={activeMotionKey}
                                onClaimMotion={claimMotion}
                                onReleaseMotion={releaseMotion}
                                compact
                                timestampMs={f1Ms}
                                className={`rounded-xl ${plateShadowCls}`}
                                onOpenLightbox={() => openFrameLightbox(pg, 1)}
                                onJumpPlay={() => navigate(`/play/${metaId}?t=${Math.floor(f1Ms / 1000)}`)}
                              />
                              <figcaption
                                className="flex items-center justify-between gap-2 pb-2 text-[11px]"
                                style={{
                                  color: readerTheme.faintColor,
                                  borderBottom: `1px solid ${readerTheme.goldColor}2B`,
                                }}
                              >
                                <span>Fig. 02 · 分镜</span>
                                <span className="font-mono tabular-nums">{formatMs(f1Ms)}</span>
                              </figcaption>
                            </figure>
                            </>
                          ) : null}

                          {showFloat2 && pi === float2BeforePara ? (
                            <>
                              <div className="clear-both h-1" />
                              <figure className="float-right w-[39%] max-w-[380px] ml-9 mt-1 mb-5 space-y-2">
                              <StoryHeroFrame
                                frameKey={`mg-${pg.idx}-2`}
                                staticUrl={frames[2]}
                                clipUrl={frameClipOf(pg, 2)}
                                autoPlay={false}
                                clipsEnabled={clipsEnabled}
                                activeMotionKey={activeMotionKey}
                                onClaimMotion={claimMotion}
                                onReleaseMotion={releaseMotion}
                                compact
                                timestampMs={f2Ms}
                                className={`rounded-xl ${plateShadowCls}`}
                                onOpenLightbox={() => openFrameLightbox(pg, 2)}
                                onJumpPlay={() => navigate(`/play/${metaId}?t=${Math.floor(f2Ms / 1000)}`)}
                              />
                              <figcaption
                                className="flex items-center justify-between gap-2 pb-2 text-[11px]"
                                style={{
                                  color: readerTheme.faintColor,
                                  borderBottom: `1px solid ${readerTheme.goldColor}2B`,
                                }}
                              >
                                <span>Fig. 03 · 尾韵</span>
                                <span className="font-mono tabular-nums">{formatMs(f2Ms)}</span>
                              </figcaption>
                            </figure>
                            </>
                          ) : null}

                          <p
                            className={`${proseFontCls} ${proseIndentCls} tracking-[0.025em] mb-4.5`}
                            style={proseStyle}
                          >
                            {para}
                          </p>
                        </React.Fragment>
                      );
                    })}
                  </div>
                ) : (
                  /* 桌面端可选：经典顶图画廊模式（通过 Aa 面板随时切换） */
                  <div className="hidden md:block space-y-6">
                    {frames.length > 0 ? (
                      <div className="space-y-2.5">
                        <StoryHeroFrame
                          frameKey={`dk-${pg.idx}-0`}
                          staticUrl={frames[0]}
                          clipUrl={frameClipOf(pg, 0)}
                          autoPlay={autoPlayLead}
                          clipsEnabled={clipsEnabled}
                          activeMotionKey={activeMotionKey}
                          onClaimMotion={claimMotion}
                          onReleaseMotion={releaseMotion}
                          caption={quote}
                          eager={idx === 0}
                          timestampMs={parseFrameMs(frames[0], pg.start_ms)}
                          className={`rounded-2xl ${plateShadowCls}`}
                          onOpenLightbox={() => openFrameLightbox(pg, 0)}
                          onJumpPlay={() =>
                            navigate(`/play/${metaId}?t=${Math.floor(parseFrameMs(frames[0], pg.start_ms) / 1000)}`)
                          }
                        />
                        {frames.length > 1 ? (
                          <div className="grid grid-cols-2 gap-2.5">
                            {frames.slice(1).map((subUrl, subIdx) => {
                              const sMs = parseFrameMs(subUrl, pg.start_ms);
                              return (
                                <StoryHeroFrame
                                  key={`${pg.idx}-sub-${subIdx}`}
                                  frameKey={`dk-${pg.idx}-${subIdx + 1}`}
                                  staticUrl={subUrl}
                                  clipUrl={frameClipOf(pg, subIdx + 1)}
                                  autoPlay={false}
                                  clipsEnabled={clipsEnabled}
                                  activeMotionKey={activeMotionKey}
                                  onClaimMotion={claimMotion}
                                  onReleaseMotion={releaseMotion}
                                  compact
                                  eager={idx === 0}
                                  timestampMs={sMs}
                                  className={`rounded-2xl ${plateShadowCls}`}
                                  onOpenLightbox={() => openFrameLightbox(pg, subIdx + 1)}
                                  onJumpPlay={() =>
                                    navigate(`/play/${metaId}?t=${Math.floor(sMs / 1000)}`)
                                  }
                                />
                              );
                            })}
                          </div>
                        ) : null}
                      </div>
                    ) : null}

                    <div className="space-y-4 pt-1">
                      {paras.map((para, pi) => (
                        <p
                          key={pi}
                          className={`${proseFontCls} ${proseIndentCls} tracking-[0.025em]`}
                          style={proseStyle}
                        >
                          {para}
                        </p>
                      ))}
                    </div>
                  </div>
                )}

                {/* 章末原声摘录（典雅暗金竖线引文块） */}
                {quote ? (
                  <blockquote
                    className="flex items-stretch gap-3.5 px-4 py-3 rounded-xl"
                    style={{ backgroundColor: readerTheme.quoteBg }}
                  >
                    <div
                      className="w-[2px] rounded-full shrink-0"
                      style={{ backgroundColor: pg.kind === 'nsfw' ? readerTheme.accentColor : readerTheme.goldColor }}
                    />
                    <p
                      className="book-serif italic text-[14.5px] leading-relaxed"
                      style={{ color: readerTheme.titleColor }}
                    >
                      「{quote}」
                    </p>
                  </blockquote>
                ) : null}

                {/* 章间优雅分隔符 */}
                {idx < pages.length - 1 ? (
                  <div
                    className="flex items-center justify-center gap-4 pt-8 select-none"
                    style={{ color: readerTheme.faintColor }}
                  >
                    <span className="w-10 h-[1px]" style={{ backgroundColor: readerTheme.border }} />
                    <span className="text-[11px] tracking-[0.4em]">❖</span>
                    <span className="w-10 h-[1px]" style={{ backgroundColor: readerTheme.border }} />
                  </div>
                ) : null}
              </article>
            );
          })
          )}

          {/* 书末跋页 / 边写边读续写提示 */}
          {isStreamingDraft ? (
            <div className="pt-6 pb-10">
              <div
                className="rounded-2xl px-5 py-5 text-center space-y-1.5"
                style={{ backgroundColor: readerTheme.surfaceBg, border: `1px solid ${readerTheme.border}` }}
              >
                <div className="inline-flex items-center justify-center gap-2 text-xs" style={{ color: readerTheme.titleColor }}>
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" style={{ color: readerTheme.accentColor }} />
                  {liveCounts.total > 0 && pages.length >= liveCounts.total
                    ? '全书已写完，正在进行最终润色与保存…'
                    : `正在续写第 ${pages.length + 1} 章${liveCounts.total > 0 ? `（共 ${liveCounts.total} 章）` : ''}…`}
                </div>
                <p className="text-[11px]" style={{ color: readerTheme.faintColor }}>
                  无需刷新，后续章节写完会自动衔接在下方
                </p>
              </div>
            </div>
          ) : (
            <footer
              className="pt-12 pb-10 text-center space-y-6"
              style={{ borderTop: `1px solid ${readerTheme.border}` }}
            >
              <div className="space-y-2">
                <div
                  className="book-serif text-xs tracking-[0.45em]"
                  style={{ color: readerTheme.goldColor }}
                >
                  — 全 篇 终 —
                </div>
                <div className="text-xs tabular-nums" style={{ color: readerTheme.faintColor }}>
                  《{displayTitle}》 · 共 {pages.length} 章 · 约 {totalWords.toLocaleString()} 字
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-center gap-3 pt-1">
                {metaId > 0 ? (
                  <button
                    type="button"
                    onClick={() => navigate(`/play/${metaId}`)}
                    className="inline-flex items-center gap-2 px-6 py-2.5 rounded-full bg-[var(--accent)] hover:brightness-110 text-[var(--on-accent)] text-xs font-semibold cursor-pointer shadow-lg transition-all"
                  >
                    <Play className="w-3.5 h-3.5 fill-current" /> 播放原片
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => navigate('/discover?tab=analyzed')}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-full text-xs font-medium cursor-pointer transition-colors"
                  style={{
                    backgroundColor: readerTheme.surfaceBg,
                    border: `1px solid ${readerTheme.border}`,
                    color: readerTheme.titleColor,
                  }}
                >
                  <BookOpen className="w-3.5 h-3.5" style={{ color: readerTheme.goldColor }} />
                  返回故事书架
                </button>
              </div>

              {metaId > 0 ? (
                <div>
                  <button
                    type="button"
                    onClick={() => navigate(`/item/${metaId}`)}
                    className="text-xs cursor-pointer hover:underline"
                    style={{ color: readerTheme.faintColor }}
                  >
                    查看原片详情 →
                  </button>
                </div>
              ) : null}
            </footer>
          )}
        </main>
      ) : activePage ? (
        /* === 模式 B：其余 5 种经典分幕文风（同步适配 4 套纸张主题与 Aa 排版） === */
        (() => {
          const frames = pageFrames(activePage);
          const quote = activePage.inline_dialogue ? '' : cleanQuote(activePage.quote);
          const sceneParas = narrationLines(activePage.narration);
          const sceneMobileBeats = interleaveFramesAndParagraphs(frames, sceneParas);
          return (
            <main className={`relative z-10 ${colMaxWidth} mx-auto px-4 sm:px-6 pt-6 sm:pt-8 space-y-6`}>
              {/* 桌面端分镜条 */}
              {frames.length > 0 ? (
                <div className={`hidden md:grid gap-3 ${frames.length === 1 ? 'grid-cols-1' : frames.length === 2 ? 'grid-cols-2' : 'grid-cols-3'}`}>
                  {frames.map((fUrl, fIdx) => {
                    const ms = parseFrameMs(fUrl, activePage.start_ms);
                    return (
                      <StoryHeroFrame
                        key={`${activePage.idx}-fr-${fIdx}`}
                        frameKey={`sl-dk-${activePage.idx}-${fIdx}`}
                        staticUrl={fUrl}
                        clipUrl={frameClipOf(activePage, fIdx)}
                        autoPlay={fIdx === 0 && Boolean(activePage.clip)}
                        clipsEnabled={clipsEnabled}
                        activeMotionKey={activeMotionKey}
                        onClaimMotion={claimMotion}
                        onReleaseMotion={releaseMotion}
                        caption={fIdx === 0 ? quote : ''}
                        compact={fIdx > 0}
                        eager
                        timestampMs={ms}
                        className={`rounded-2xl ${plateShadowCls}`}
                        onOpenLightbox={() => openFrameLightbox(activePage, fIdx)}
                        onJumpPlay={() => navigate(`/play/${metaId}?t=${Math.floor(ms / 1000)}`)}
                      />
                    );
                  })}
                </div>
              ) : null}

              {/* 书页分幕正文 */}
              <div
                className="rounded-3xl p-5 sm:p-8 space-y-5 transition-colors"
                style={{
                  backgroundColor: readerTheme.surfaceBg,
                  border: `1px solid ${readerTheme.border}`,
                }}
              >
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="book-serif tracking-[0.14em]" style={{ color: readerTheme.goldColor }}>
                      第 {toChineseChapterNum(curIdx + 1)} 幕 · 共 {pages.length} 幕
                    </span>
                    <div className="flex items-center gap-3">
                      <button
                        type="button"
                        onClick={() => navigate(`/play/${metaId}?t=${Math.floor(activePage.start_ms / 1000)}`)}
                        title={`从本幕 ${formatMs(activePage.start_ms)} 开始播放`}
                        className="inline-flex items-center gap-1 text-[11.5px] tabular-nums cursor-pointer opacity-75 hover:opacity-100 touch-manipulation"
                        style={{ color: readerTheme.mutedColor }}
                      >
                        <Play className="w-2.5 h-2.5 fill-current" style={{ color: readerTheme.accentColor }} />
                        {formatMs(activePage.start_ms)}
                      </button>
                      {voicePicker(activePage)}
                    </div>
                  </div>
                  <h2
                    className={`${proseFontCls} text-xl sm:text-2xl font-semibold leading-snug`}
                    style={{ color: readerTheme.titleColor }}
                  >
                    {activePage.title}
                  </h2>
                  {activePage.context ? (
                    <div className="text-xs" style={{ color: readerTheme.faintColor }}>{activePage.context}</div>
                  ) : null}
                </div>

                {/* 手机端：一图 + 一文交错呈现 */}
                <div className="md:hidden space-y-5">
                  {sceneMobileBeats.map((beat, bIdx) => {
                    const fIdx = beat.frameIdx ?? bIdx;
                    const ms = beat.frameUrl ? parseFrameMs(beat.frameUrl, activePage.start_ms) : activePage.start_ms;
                    return (
                      <div key={`${activePage.idx}-smbeat-${bIdx}`} className="space-y-4">
                        {beat.frameUrl ? (
                          <StoryHeroFrame
                            frameKey={`sl-mb-${activePage.idx}-${fIdx}`}
                            staticUrl={beat.frameUrl}
                            clipUrl={frameClipOf(activePage, fIdx)}
                            autoPlay={fIdx === 0 && Boolean(activePage.clip)}
                            clipsEnabled={clipsEnabled}
                            activeMotionKey={activeMotionKey}
                            onClaimMotion={claimMotion}
                            onReleaseMotion={releaseMotion}
                            caption={fIdx === 0 ? quote : ''}
                            compact={fIdx > 0}
                            eager={fIdx === 0}
                            timestampMs={ms}
                            className={`rounded-2xl ${plateShadowCls}`}
                            onOpenLightbox={() => openFrameLightbox(activePage, fIdx)}
                            onJumpPlay={() => navigate(`/play/${metaId}?t=${Math.floor(ms / 1000)}`)}
                          />
                        ) : null}
                        {beat.paragraphs.length > 0 ? (
                          <div className="space-y-3.5">
                            {beat.paragraphs.map((ln, li) => (
                              <p
                                key={li}
                                className={`${proseFontCls} ${effectiveStyle !== 'noir' ? proseIndentCls : ''} ${isFirstPerson ? 'italic' : ''}`}
                                style={proseStyle}
                              >
                                {ln}
                              </p>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>

                {/* 桌面端叙事段落 */}
                <div className="hidden md:block space-y-4">
                  {sceneParas.map((ln, li) => (
                    <p
                      key={li}
                      className={`${proseFontCls} ${effectiveStyle !== 'noir' ? proseIndentCls : ''} ${isFirstPerson ? 'italic' : ''}`}
                      style={proseStyle}
                    >
                      {ln}
                    </p>
                  ))}
                </div>

                {/* 点睛原声台词 */}
                {quote ? (
                  <blockquote
                    className="flex items-stretch gap-3.5 px-4 py-3 rounded-xl"
                    style={{ backgroundColor: readerTheme.quoteBg }}
                  >
                    <div
                      className="w-[2px] rounded-full shrink-0"
                      style={{ backgroundColor: readerTheme.accentColor }}
                    />
                    <p className="book-serif italic text-[14.5px] leading-relaxed" style={{ color: readerTheme.titleColor }}>
                      「{quote}」
                    </p>
                  </blockquote>
                ) : null}

                {/* 底部翻幕控制 */}
                <div
                  className="flex items-center justify-between gap-3 pt-4"
                  style={{ borderTop: `1px solid ${readerTheme.border}` }}
                >
                  <button
                    type="button"
                    disabled={curIdx === 0}
                    onClick={() => jumpToChapter(Math.max(0, curIdx - 1))}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full text-xs font-medium disabled:opacity-35 cursor-pointer transition-colors"
                    style={{ backgroundColor: readerTheme.surfaceHover, color: readerTheme.titleColor }}
                  >
                    <ChevronLeft className="w-4 h-4" /> 上一幕
                  </button>
                  {curIdx === pages.length - 1 ? (
                    <PrimaryCta size="md" onClick={() => navigate(`/play/${metaId}`)}>
                      <Play className="w-4 h-4 fill-current" /> 进入正片
                    </PrimaryCta>
                  ) : (
                    <PrimaryCta size="sm" onClick={() => jumpToChapter(Math.min(pages.length - 1, curIdx + 1))}>
                      下一幕 <ChevronRight className="w-4 h-4" />
                    </PrimaryCta>
                  )}
                </div>
              </div>
            </main>
          );
        })()
      ) : null}

      {/* 右侧滑出书房目录抽屉 */}
      <ReaderTocDrawer
        open={tocOpen}
        theme={readerTheme}
        title={displayTitle}
        number={detail?.number}
        pages={pages}
        curIdx={curIdx}
        povLabel={(p) => povBadge(p)?.text || ''}
        onJump={jumpToChapter}
        onClose={() => setTocOpen(false)}
      />
    </div>
  );
};
