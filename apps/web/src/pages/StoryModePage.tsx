import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useNavigationType, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  Film,
  List,
  Pause,
  Play,
  RefreshCw,
  X,
} from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { formatMs } from '@/adapters/player';
import { exportStoryText, fetchItemDetail, fetchStoryScript, swapStoryDrafts, switchChapterVoice } from '@/api/client';
import { getArtworkAccountScope } from '@/components/media/CardArtwork';
import { STORY_STYLE_OPTIONS, ChapterVoicePicker } from '@/components/StoryReadings';
import { invalidateExperienceCapabilities, useExperienceCapabilities } from '@/api/firstRun';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, GlassIconButton, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';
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
  const [inView, setInView] = useState(false);
  const [clipLoaded, setClipLoaded] = useState(false);
  const [clipFailed, setClipFailed] = useState(false);
  const [paused, setPaused] = useState(false);
  const [settled, setSettled] = useState(false);
  const [woken, setWoken] = useState(false);
  const [playNonce, setPlayNonce] = useState(0);

  useEffect(() => {
    setClipLoaded(false);
    setClipFailed(false);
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
      onClick={onOpenLightbox}
      className={`relative aspect-video overflow-hidden bg-white/10 cursor-zoom-in group ${className}`}
    >
      <img
        src={transport.resolveMediaUrl(staticUrl)}
        alt=""
        loading={eager ? 'eager' : 'lazy'}
        decoding="async"
        className="w-full h-full object-cover"
      />
      {shouldMountClip && clipUrl ? (
        <img
          key={`${frameKey}-${playNonce}`}
          src={transport.resolveMediaUrl(clipUrl)}
          alt=""
          decoding="async"
          onLoad={() => setClipLoaded(true)}
          onError={() => {
            setClipFailed(true);
            onReleaseMotion(frameKey);
          }}
          className={`absolute inset-0 w-full h-full object-cover transition-opacity duration-300 ${clipLoaded ? 'opacity-100' : 'opacity-0'}`}
        />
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
  const { openLightbox, closeLightbox, pushToast, authUser } = useApp();
  const account = getArtworkAccountScope(authUser);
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
  const [clipsEnabled, setClipsEnabled] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem(PREF_STORY_CLIPS);
      if (saved === '0') return false;
      if (saved === '1') return true;
    } catch {
      // ignore
    }
    if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      return false;
    }
    return true;
  });
  const [activeMotionKey, setActiveMotionKey] = useState<string | null>(null);
  const claimMotion = useCallback((key: string) => {
    setActiveMotionKey((cur) => (cur === key ? cur : key));
  }, []);
  const releaseMotion = useCallback((key: string) => {
    setActiveMotionKey((cur) => (cur === key ? null : cur));
  }, []);
  const toggleClips = () => {
    setClipsEnabled((prev) => {
      const next = !prev;
      if (!next) setActiveMotionKey(null);
      try {
        localStorage.setItem(PREF_STORY_CLIPS, next ? '1' : '0');
      } catch {
        // ignore
      }
      return next;
    });
  };
  const [curIdx, setCurIdx] = useState(0);
  const [styleMenuOpen, setStyleMenuOpen] = useState(false);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [tocOpen, setTocOpen] = useState(false);
  const [confirmRegen, setConfirmRegen] = useState(false);

  const styleMenuRef = useRef<HTMLDivElement | null>(null);
  const [headerEl, readingHeader] = useState<HTMLElement | null>(null);
  const [readingTop, setReadingTop] = useState(96);
  useLayoutEffect(() => {
    if (!headerEl) return;
    const measure = () => setReadingTop(headerEl.offsetHeight + 14);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(headerEl);
    return () => observer.disconnect();
  }, [headerEl]);
  const exportMenuRef = useRef<HTMLDivElement | null>(null);
  const exportingRef = useRef(false);
  const exportSeqRef = useRef(0);
  const exportScopeRef = useRef('');
  const regenTimerRef = useRef<number | null>(null);

  const isDemo = transport.isDemoMode();
  const deniedCode = (e: unknown) => e instanceof TransportError && [401, 403, 404].includes(e.status) ? e.status : 0;
  const { data: expCap, hasLoaded: capReady, error: capError, isFetchedAfterMount: capChecked, isFetching: capFetching, refetch: refetchCap } = useExperienceCapabilities(metaId);
  const capVerified = isDemo ? capReady : (capReady && capChecked && !capError);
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
    enabled: metaId > 0 && (isDemo || capVerified),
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
    enabled: canFetchStory && !deniedCode(detailError),
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const deniedStatus = isDemo ? 0 : (deniedCode(capError) || deniedCode(detailError) || deniedCode(storyError));
  const capUnverified = metaId > 0 && !isDemo && !deniedStatus && Boolean(capError);
  const capPending = metaId > 0 && !isDemo && ((!capChecked && capFetching) || (!deniedStatus && !capError && (!capReady || !capChecked)));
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
      return fetchStoryScript(id, st, true, false, {
        revision: story?.active_revision,
        onProgress: makeProgressHandler(capturedScope),
      }).finally(() => {
        if (activeScopeRef.current === capturedScope) clearLiveProgress();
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
    onError: () =>
      pushToast(
        expCap.can_configure ? '重新生成失败，请检查模型配置后重试' : '重新生成失败，请稍后重试',
        'danger',
      ),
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
    };
  }, [account, metaId]);
  const isFetching = loadingStory || regenerate.isPending || swap.isPending || switching > 0;
  const changeVoice = async (page: StoryPage, target: VoiceChoice, write: boolean) => {
    if (activeSwitch.current || isFetching || !story?.voice_revision || !page.voice || previous) return;
    const controller = new AbortController();
    activeSwitch.current = controller;
    setSwitching(page.voice.position);
    setConfirmRegen(false);
    setExportMenuOpen(false);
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

  // 点击空白处自动收起文风与导出菜单
  useEffect(() => {
    if (!styleMenuOpen && !exportMenuOpen) return;
    const onDown = (ev: PointerEvent) => {
      if (styleMenuOpen && styleMenuRef.current && !styleMenuRef.current.contains(ev.target as Node)) {
        setStyleMenuOpen(false);
      }
      if (exportMenuOpen && exportMenuRef.current && !exportMenuRef.current.contains(ev.target as Node)) {
        setExportMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onDown, true);
    return () => document.removeEventListener('pointerdown', onDown, true);
  }, [styleMenuOpen, exportMenuOpen]);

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
      if (document.querySelector('dialog[open]')) return;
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
  }, [isBookMode, pages.length]);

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
    setStyleMenuOpen(false);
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
    setExportMenuOpen(false);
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
    setExportMenuOpen(false);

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
  const fallbackImg = detail?.fanart || detail?.poster || '';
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

  return (
    <div className="min-h-screen relative pb-20">
      <AmbientBackdrop dominant={detail?.palette?.dominant} secondary={detail?.palette?.secondary} />

      {/* 顶部进度条 + 标题 + 文风菜单（1:1 对齐 StoryModePage.ets） */}
      <header ref={readingHeader} className="sticky top-0 z-30 glass-bar bg-[var(--bg-root)]/95 backdrop-blur-xl border-b border-[var(--stroke)]">
        {pages.length > 0 ? (
          <div className="flex gap-1 px-4 pt-1.5">
            {pages.map((pg, i) => (
              <button
                key={pg.idx}
                type="button"
                onClick={() => jumpToChapter(i)}
                title={`第 ${i + 1} 章：${pg.title}`}
                aria-label={`跳到第 ${i + 1} 章：${pg.title}`}
                style={{ flexGrow: chapterWeight(pg), flexBasis: 0 }}
                className="min-w-[8px] py-2 cursor-pointer group touch-manipulation"
              >
                <div
                  className="rounded-full transition-all"
                  style={{
                    height: i === curIdx ? 3.5 : 2.5,
                    backgroundColor: i <= curIdx ? 'var(--accent)' : 'rgba(255,255,255,0.2)',
                  }}
                />
              </button>
            ))}
          </div>
        ) : null}

        <div className="px-4 md:px-8 py-2.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <GlassIconButton round onClick={() => navigate(-1)} title="返回">
              <ArrowLeft className="w-4 h-4" />
            </GlassIconButton>
            <div className="min-w-0 text-left">
              <div className="text-sm font-bold text-white truncate">
                {displayTitle}
              </div>
              <div className="text-[11px] text-white/65 tabular-nums">
                {pages.length === 0
                  ? (detail?.number || '视觉小说')
                  : isBookMode
                    ? isStreamingDraft && liveCounts.total > pages.length
                      ? `第 ${curIdx + 1}/${liveCounts.total} 章（已写 ${pages.length} 章）${detail?.number ? ` · ${detail.number}` : ''}`
                      : `第 ${curIdx + 1}/${Math.max(1, pages.length)} 章${detail?.number ? ` · ${detail.number}` : ''}`
                    : `${detail?.number ? `${detail.number} · ` : ''}${plotOnly ? `仅剧情 ${pages.length} 幕` : `${pages.length} 幕`}`}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 min-w-0">
            {/* 文风选择器（无生成能力时仅限已缓存风格，避免误触发生成） */}
            {showStoryActions && visibleStyleOptions.length > 0 ? (
              visibleStyleOptions.length > 1 ? (
                <div ref={styleMenuRef} className="relative">
                  <GlassCapsule size="sm" active={styleMenuOpen} disabled={switching > 0} edgeLight onClick={() => setStyleMenuOpen((v) => !v)}>
                    {activeStyleMeta.shortLabel} <ChevronDown className="w-3.5 h-3.5" />
                  </GlassCapsule>
                  {styleMenuOpen ? (
                    <div className="fixed lg:absolute inset-x-3 lg:inset-x-auto lg:right-0 mt-2 lg:w-80 rounded-2xl bg-[var(--bg-root)] backdrop-blur-xl border border-[var(--stroke-hi)] edge-light p-2 shadow-2xl z-50 space-y-1 max-h-[65dvh] overflow-y-auto">
                      {visibleStyleOptions.map((opt) => {
                        const active = opt.id === effectiveStyle;
                        const cached = cachedStyles.includes(opt.id);
                        return (
                          <button
                            key={opt.id}
                            type="button"
                            onClick={() => pickStyle(opt.id)}
                            className={[
                              'w-full px-3 py-2.5 rounded-xl text-left transition-colors cursor-pointer flex items-start justify-between gap-2',
                              active ? 'bg-[rgba(var(--accent-rgb),0.22)] border border-[rgba(var(--ink-rgb),0.45)]' : 'hover:bg-white/[0.06]',
                            ].join(' ')}
                          >
                            <div className="min-w-0">
                              <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                                {opt.label}
                                {cached ? <span className="text-[10px] text-emerald-300">已保存</span> : null}
                              </div>
                              <div className="text-[10px] text-[var(--text-dim)] mt-0.5">{opt.desc}</div>
                            </div>
                            {!cached && !active && <span className="shrink-0 text-xs text-[var(--ink)]">写这一版</span>}
                          </button>
                        );
                      })}
                      {canGenerateStory && visibleStyleOptions.some((opt) => !cachedStyles.includes(opt.id)) && (
                        <p className="text-xs text-[var(--text-dim)] px-3 py-2 leading-5">
                          写新版本会使用模型额度。长篇分段续写，用量较多。速览更快。已有版本继续保留。
                        </p>
                      )}
                    </div>
                  ) : null}
                </div>
              ) : (
                <span className="px-2.5 py-1 rounded-full text-xs bg-white/[0.06] border border-[var(--stroke)] text-white/85">
                  {activeStyleMeta.shortLabel}
                </span>
              )
            ) : null}

            {pages.length > 0 ? (
              !isBookMode ? (
                <GlassCapsule size="sm" active={plotOnly} onClick={() => setPlotOnly((v) => !v)}>
                  只看剧情幕
                </GlassCapsule>
              ) : (
                <GlassCapsule size="sm" onClick={() => setTocOpen(true)}>
                  <List className="w-3.5 h-3.5" /> 目录
                </GlassCapsule>
              )
            ) : null}

            {pages.length > 0 && hasStoryClips && !isStreamingDraft ? (
              <GlassCapsule
                size="sm"
                active={clipsEnabled}
                onClick={toggleClips}
                title="单屏仅播放当前焦点动图（播两轮后定格），其余静帧可点「动一下」随时唤醒"
              >
                <Film className="w-3.5 h-3.5" /> {clipsEnabled ? '动图开' : '动图关'}
              </GlassCapsule>
            ) : null}

            {(story?.previous_revision || previous) && (
              <GlassCapsule size="sm" disabled={isFetching} active={previous} onClick={() => {
                setAutoPreferCached(false);
                setResumeJob('');
                setPrevious((value) => !value);
                setPlotOnly(false);
              }}>
                {previous ? '回到当前稿' : '读上一稿'}
              </GlassCapsule>
            )}

            {canGenerateStory && !previous ? (
              <GlassCapsule size="sm" active={confirmRegen} onClick={handleRegenClick} disabled={isFetching}>
                <RefreshCw className={`w-3.5 h-3.5 ${regenerate.isPending ? 'animate-spin' : ''}`} />
                {confirmRegen ? '再点确认重写' : '重写'}
              </GlassCapsule>
            ) : null}

            {pages.length > 0 && !isStreamingDraft ? (
              <div ref={exportMenuRef} className="relative">
                <GlassCapsule
                  size="sm"
                  active={exportMenuOpen}
                  disabled={switching > 0 || isExporting}
                  onClick={() => {
                    if (!isExporting) setExportMenuOpen((v) => !v);
                  }}
                >
                  {isExporting ? (
                    <>
                      <RefreshCw className="w-3.5 h-3.5 animate-spin shrink-0" /> 导出中…
                    </>
                  ) : (
                    <>
                      <Download className="w-3.5 h-3.5 shrink-0" /> 导出
                    </>
                  )}
                </GlassCapsule>
                {exportMenuOpen && !isExporting ? (
                  <div className="fixed sm:absolute inset-x-3 sm:inset-x-auto sm:right-0 ml-auto sm:ml-0 max-w-xs sm:max-w-none mt-2 sm:w-52 rounded-2xl bg-[var(--bg-raised)] backdrop-blur-xl border border-[var(--stroke-hi)] edge-light p-1.5 shadow-2xl z-50 space-y-1">
                    {([
                      { fmt: 'html', label: '图文离线网页 (.html)' },
                      { fmt: 'md', label: 'Markdown (.md)' },
                      { fmt: 'txt', label: '纯文本 (.txt)' },
                    ] as const).map((o) => (
                      <button
                        key={o.fmt}
                        type="button"
                        disabled={isExporting}
                        onClick={() => void handleExport(o.fmt)}
                        className="w-full px-3 py-2.5 rounded-xl text-left text-xs text-white/90 hover:bg-white/[0.08] cursor-pointer whitespace-nowrap disabled:opacity-50 disabled:cursor-not-allowed"
                      >
                        {o.label}
                      </button>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        </div>
      </header>

      {regenerate.isPending && (
        <div role="status" className="relative z-10 mx-auto max-w-3xl px-5 pt-5">
          <div className="rounded-2xl border border-[rgba(var(--ink-rgb),0.28)] bg-white/[0.05] px-4 py-3 text-xs text-white/80 flex flex-wrap items-center justify-between gap-2.5">
            <span className="inline-flex items-center gap-2">
              <RefreshCw className="w-3.5 h-3.5 text-[var(--ink)] animate-spin shrink-0" />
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
        <div role="status" className="relative z-10 mx-auto max-w-3xl px-5 pt-5">
          <div className="rounded-2xl border border-[rgba(var(--ink-rgb),0.28)] bg-white/[0.05] px-4 py-3 text-xs text-white/80 flex items-center gap-2.5">
            <RefreshCw className="w-3.5 h-3.5 text-[var(--ink)] animate-spin shrink-0" />
            <span>
              {liveCounts.total > 0 && liveCounts.written >= liveCounts.total
                ? '全书初稿已就绪，正在做最终润色，完成后自动更新…'
                : `边写边读 · 已完稿 ${pages.length}${liveCounts.total > 0 ? ` / ${liveCounts.total}` : ''} 章，后续章节会自动续接`}
            </span>
          </div>
        </div>
      )}

      {previous && story?.previous && (
        <div className="relative z-10 mx-auto max-w-3xl px-5 pt-5">
          <div className="rounded-2xl bg-[var(--card-hi)] p-4 flex flex-wrap gap-3 items-center justify-between text-sm">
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
        <div className="relative z-10 max-w-3xl mx-auto px-5 pt-5">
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
        <div className="relative z-10 max-w-3xl mx-auto px-5 pt-4 text-xs text-white/65">约 {totalWords} 字 {cacheBadge}</div>
      )}
      {/* 正文内容 */}
      {metaId > 0 && !capReady ? (
        <div className="relative z-10 max-w-3xl mx-auto px-5 pt-10 space-y-6">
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
        <div className="relative z-10 max-w-3xl mx-auto px-5 pt-10 space-y-6">
          <div className="rounded-2xl border border-white/10 bg-white/[0.04] px-5 py-4 text-xs text-white/75 flex items-center gap-3">
            <RefreshCw className="w-4 h-4 text-[var(--ink)] animate-spin shrink-0" />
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
        /* 按连续章节阅读交织叙事和新写的单一视角。 */
        <div className="relative z-10 max-w-3xl mx-auto px-5 pt-8 space-y-10">
          {/* 卷首扉页 */}
          <section className="space-y-4 pb-6 border-b border-white/12">
            {fallbackImg ? (
              <div className="relative aspect-video rounded-2xl overflow-hidden bg-white/10 shadow-2xl">
                <img src={transport.resolveMediaUrl(fallbackImg)} alt={displayTitle} className="w-full h-full object-cover" />
                <div
                  className="absolute inset-x-0 bottom-0 h-[58%]"
                  style={{ background: 'linear-gradient(180deg, rgba(11,11,16,0) 0%, rgba(11,11,16,0.82) 100%)' }}
                />
                <div className="absolute bottom-3.5 left-4 flex items-center gap-2">
                  <span className="px-2 py-0.5 rounded-lg text-[10px] font-bold tracking-wider text-[var(--ink)] bg-[#101018]/70 border border-[rgba(var(--ink-rgb),0.45)]">
                    {displayStory?.novelized === false ? '原始章节' : activeStyleMeta.label}
                  </span>
                  {detail?.number ? <span className="text-[11px] text-white/80 tabular-nums">{detail.number}</span> : null}
                </div>
              </div>
            ) : null}

            <h1 className="text-2xl md:text-3xl font-bold text-[#F7F3EB] leading-snug">{displayTitle}</h1>

            <div className="flex items-center justify-between gap-2 text-xs text-[#A8A298] tabular-nums">
              <span className="flex flex-wrap items-center gap-2">
                {isStreamingDraft && liveCounts.total > pages.length
                  ? `已写 ${pages.length} / ${liveCounts.total} 章`
                  : `共 ${pages.length} 章`} · 约 {totalWords} 字 {cacheBadge}
              </span>
            </div>

            {displayStory?.epigraph ? (
              <div className="flex items-stretch gap-3 p-3.5 rounded-xl bg-white/[0.06]">
                <div className="w-[2.5px] rounded-full bg-[var(--ink)]/75 shrink-0" />
                <p className="text-[13.5px] italic text-[#D8D1C5] leading-relaxed">{displayStory.epigraph}</p>
              </div>
            ) : null}
          </section>

          {/* 完整章节正文流 */}
          {pages.map((pg, idx) => {
            const frames = pageFrames(pg);
            const paras = narrationLines(pg.narration);
            const mobileBeats = interleaveFramesAndParagraphs(frames, paras);
            const pov = povBadge(pg.pov);
            const quote = pg.inline_dialogue ? '' : cleanQuote(pg.quote);
            return (
              <article id={`story-ch-${idx}`} key={pg.idx} className="space-y-4" style={{ scrollMarginTop: readingTop }}>
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="font-bold tracking-wider text-[var(--ink)] tabular-nums">
                    第 {fmtSceneNum(idx + 1)} 章
                  </span>
                  <button
                    type="button"
                    onClick={() => navigate(`/play/${metaId}?t=${Math.floor(pg.start_ms / 1000)}`)}
                    title={`从第 ${idx + 1} 章 ${formatMs(pg.start_ms)} 开始播放`}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-white/[0.07] hover:bg-[var(--accent)] hover:text-[var(--on-accent)] text-[#D5CFC4] tabular-nums transition-colors cursor-pointer touch-manipulation"
                  >
                    <Play className="w-2.5 h-2.5 fill-current" />
                    {formatMs(pg.start_ms)}
                  </button>
                  {voicePicker(pg) ?? (pov ? (
                    <span className={`px-2 py-0.5 rounded-md text-[10px] font-medium ${pov.cls}`}>{pov.text}</span>
                  ) : null)}
                  {pg.kind === 'nsfw' && !pg.inline_dialogue ? (
                    <span className="px-1.5 py-0.5 rounded-md text-[10px] text-[#FFD1E3] bg-[#FF4F8B]/20">高潮</span>
                  ) : null}
                </div>

                <h2 className="text-xl font-bold text-[#FAF6EE] leading-snug">{pg.title}</h2>

                {/* 手机端：一图 + 一文交错排版，避免下滑只剩大段纯文字 */}
                <div className="md:hidden space-y-4">
                  {mobileBeats.map((beat, bIdx) => {
                    const fIdx = beat.frameIdx ?? bIdx;
                    const ms = beat.frameUrl ? parseFrameMs(beat.frameUrl, pg.start_ms) : pg.start_ms;
                    return (
                    <div key={`${pg.idx}-mbeat-${bIdx}`} className="space-y-3">
                      {beat.frameUrl ? (
                        <StoryHeroFrame
                          frameKey={`mb-${pg.idx}-${fIdx}`}
                          staticUrl={beat.frameUrl}
                          clipUrl={frameClipOf(pg, fIdx)}
                          autoPlay={fIdx === 0 && Boolean(pg.clip)}
                          clipsEnabled={clipsEnabled}
                          activeMotionKey={activeMotionKey}
                          onClaimMotion={claimMotion}
                          onReleaseMotion={releaseMotion}
                          caption={fIdx === 0 ? quote : ''}
                          compact={fIdx > 0}
                          eager={idx === 0 && fIdx === 0}
                          timestampMs={ms}
                          className="rounded-xl border border-white/15"
                          onOpenLightbox={() => openFrameLightbox(pg, fIdx)}
                          onJumpPlay={() =>
                            navigate(`/play/${metaId}?t=${Math.floor(ms / 1000)}`)
                          }
                        />
                      ) : null}
                      {beat.paragraphs.length > 0 ? (
                        <div className="space-y-3">
                          {beat.paragraphs.map((para, pi) => (
                            <p key={pi} className="text-[15.5px] text-[#ECE7DF] leading-[1.9] tracking-[0.02em]">
                              {para}
                            </p>
                          ))}
                        </div>
                      ) : null}
                    </div>
                    );
                  })}
                </div>

                {/* 桌面端：主插画 + 两幅辅帧 + 正文书卷排版（全帧支持单屏独奏与一键唤醒） */}
                <div className="hidden md:block space-y-4">
                  {frames.length > 0 ? (
                    <div className="space-y-2">
                      <StoryHeroFrame
                        frameKey={`dk-${pg.idx}-0`}
                        staticUrl={frames[0]}
                        clipUrl={frameClipOf(pg, 0)}
                        autoPlay={Boolean(pg.clip)}
                        clipsEnabled={clipsEnabled}
                        activeMotionKey={activeMotionKey}
                        onClaimMotion={claimMotion}
                        onReleaseMotion={releaseMotion}
                        caption={quote}
                        eager={idx === 0}
                        timestampMs={parseFrameMs(frames[0], pg.start_ms)}
                        className="rounded-xl border border-white/15"
                        onOpenLightbox={() => openFrameLightbox(pg, 0)}
                        onJumpPlay={() =>
                          navigate(`/play/${metaId}?t=${Math.floor(parseFrameMs(frames[0], pg.start_ms) / 1000)}`)
                        }
                      />
                      {frames.length > 1 ? (
                        <div className="grid grid-cols-2 gap-2">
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
                                className="rounded-xl border border-white/15"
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

                  {/* 暖象牙色自然段落 */}
                  <div className="space-y-3.5 pt-1">
                    {paras.map((para, pi) => (
                      <p key={pi} className="text-[15.5px] text-[#ECE7DF] leading-[1.9] tracking-[0.02em]">
                        {para}
                      </p>
                    ))}
                  </div>
                </div>

                {/* 章末原声台词 */}
                {quote ? (
                  <div
                    className={[
                      'flex items-stretch gap-3 px-3.5 py-2.5 rounded-xl',
                      pg.kind === 'nsfw' ? 'bg-[#FF4F8B]/12' : 'bg-white/[0.06]',
                    ].join(' ')}
                  >
                    <div
                      className="w-[2.5px] rounded-full shrink-0"
                      style={{ backgroundColor: pg.kind === 'nsfw' ? '#FF6A9E' : 'var(--accent)' }}
                    />
                    <p className="text-[13.5px] italic text-[#F5EFE6] leading-relaxed">「{quote}」</p>
                  </div>
                ) : null}

                {idx < pages.length - 1 ? (
                  <div className="text-center text-white/35 tracking-[0.6em] text-sm pt-4">···</div>
                ) : null}
              </article>
            );
          })}

          {/* 书末收束 / 边写边读续写提示 */}
          {isStreamingDraft ? (
            <div className="pt-4 pb-8">
              <div className="rounded-2xl border border-white/10 bg-white/[0.04] px-5 py-4 text-center space-y-1.5">
                <div className="inline-flex items-center justify-center gap-2 text-xs text-white/80">
                  <RefreshCw className="w-3.5 h-3.5 text-[var(--ink)] animate-spin" />
                  {liveCounts.total > 0 && pages.length >= liveCounts.total
                    ? '全书已写完，正在进行最终润色与保存…'
                    : `正在续写第 ${pages.length + 1} 章${liveCounts.total > 0 ? `（共 ${liveCounts.total} 章）` : ''}…`}
                </div>
                <p className="text-[11px] text-white/45">无需刷新，后续章节写完会自动衔接在下方</p>
              </div>
            </div>
          ) : (
            <div className="pt-6 pb-8 text-center space-y-4">
              <div className="text-xs tracking-[0.35em] text-white/50">— 全 篇 终 —</div>
              <PrimaryCta size="lg" onClick={() => navigate(`/play/${metaId}`)} className="w-full max-w-sm justify-center">
                <Play className="w-4 h-4 fill-current" /> 进入正片
              </PrimaryCta>
            </div>
          )}
        </div>
      ) : activePage ? (
        /* === 模式 B：其余 5 种经典分幕文风（轻小说 / 女主 / 男主 / 速览 / 官能） === */
        (() => {
          const frames = pageFrames(activePage);
          const quote = activePage.inline_dialogue ? '' : cleanQuote(activePage.quote);
          const narrationCls =
            effectiveStyle === 'erotica'
              ? 'text-[#FFEDF2] tracking-[0.02em]'
              : effectiveStyle === 'diary_male'
                ? 'text-[#EAF2FF] italic tracking-[0.025em]'
                : isFirstPerson
                  ? 'text-[#F7ECE6] italic tracking-[0.025em]'
                  : 'text-[#ECE7DF]';
          const quoteBarColor =
            effectiveStyle === 'erotica'
              ? '#FF5E99'
              : effectiveStyle === 'diary_male'
                ? '#8EC5FF'
                : isFirstPerson
                  ? '#F3B89A'
                  : 'var(--accent)';
          const boxBg = effectiveStyle === 'noir' ? '#09090D' : '#101018';

          const sceneParas = narrationLines(activePage.narration);
          const sceneMobileBeats = interleaveFramesAndParagraphs(frames, sceneParas);
          return (
            <div className="relative z-10 max-w-4xl mx-auto px-4 sm:px-5 pt-5 sm:pt-6 space-y-5">
              {/* 桌面端：3 帧电影分镜条横向并排（单屏独奏 + 任意帧一键唤醒） */}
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
                        className="rounded-2xl border border-[rgba(var(--ink-rgb),0.28)] shadow-xl"
                        onOpenLightbox={() => openFrameLightbox(activePage, fIdx)}
                        onJumpPlay={() => navigate(`/play/${metaId}?t=${Math.floor(ms / 1000)}`)}
                      />
                    );
                  })}
                </div>
              ) : null}

              {/* 两段式暗色叙事框（手机端一图+一文交错，桌面端保持上方分镜条+下方叙事框） */}
              <div
                className="rounded-3xl p-4 sm:p-6 space-y-4 border border-[rgba(var(--ink-rgb),0.28)] shadow-2xl"
                style={{ backgroundColor: boxBg }}
              >
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold tracking-wider text-[var(--ink)] bg-[rgba(var(--accent-rgb),0.22)] tabular-nums">
                    SCENE {fmtSceneNum(curIdx + 1)} / {fmtSceneNum(pages.length)}
                  </span>
                  <button
                    type="button"
                    onClick={() => navigate(`/play/${metaId}?t=${Math.floor(activePage.start_ms / 1000)}`)}
                    title={`从本幕 ${formatMs(activePage.start_ms)} 开始播放`}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-white/[0.08] hover:bg-[var(--accent)] hover:text-[var(--on-accent)] text-[11px] text-white/90 tabular-nums transition-colors cursor-pointer touch-manipulation"
                  >
                    <Play className="w-2.5 h-2.5 fill-current" /> {formatMs(activePage.start_ms)}
                  </button>
                  {activePage.kind === 'nsfw' ? (
                    <span className="px-2 py-0.5 rounded-md text-[10px] text-[#FFD1E3] bg-[#FF4F8B]/22">高潮</span>
                  ) : activePage.spoiler ? (
                    <span className="px-2 py-0.5 rounded-md text-[10px] text-[var(--gold)] bg-[#FFD06B]/16">终章</span>
                  ) : null}
                  <span className="font-semibold text-white">{activePage.title}</span>
                  {voicePicker(activePage)}
                  {activePage.context ? (
                    <span className="text-[11px] text-white/55 ml-auto truncate">{activePage.context}</span>
                  ) : null}
                </div>

                {/* 手机端：一图 + 一文交错呈现（全帧支持单屏独奏与一键唤醒） */}
                <div className="md:hidden space-y-4">
                  {sceneMobileBeats.map((beat, bIdx) => {
                    const fIdx = beat.frameIdx ?? bIdx;
                    const ms = beat.frameUrl ? parseFrameMs(beat.frameUrl, activePage.start_ms) : activePage.start_ms;
                    return (
                      <div key={`${activePage.idx}-smbeat-${bIdx}`} className="space-y-3">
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
                            className="rounded-2xl border border-[rgba(var(--ink-rgb),0.28)] shadow-lg"
                            onOpenLightbox={() => openFrameLightbox(activePage, fIdx)}
                            onJumpPlay={() => navigate(`/play/${metaId}?t=${Math.floor(ms / 1000)}`)}
                          />
                        ) : null}
                        {beat.paragraphs.length > 0 ? (
                          <div className={effectiveStyle === 'noir' ? 'space-y-2' : 'space-y-3'}>
                            {beat.paragraphs.map((ln, li) => (
                              <p
                                key={li}
                                className={
                                  effectiveStyle === 'noir'
                                    ? 'text-[15px] text-white/92 leading-7 tracking-[0.04em]'
                                    : `text-[15px] leading-8 ${narrationCls}`
                                }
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

                {/* 桌面端段 1：按文风差异化排版的叙事段落 */}
                {effectiveStyle === 'noir' ? (
                  <div className="hidden md:block space-y-2">
                    {sceneParas.map((ln, li) => (
                      <p key={li} className="text-[15px] text-white/92 leading-7 tracking-[0.04em]">
                        {ln}
                      </p>
                    ))}
                  </div>
                ) : (
                  <div className="hidden md:block space-y-3">
                    {sceneParas.map((ln, li) => (
                      <p key={li} className={`text-[15px] leading-8 ${narrationCls}`}>
                        {ln}
                      </p>
                    ))}
                  </div>
                )}

                {/* 段 2：点睛原声台词 */}
                {quote ? (
                  <div
                    className="flex items-stretch gap-3 px-3.5 py-2.5 rounded-xl"
                    style={{
                      backgroundColor: effectiveStyle === 'erotica' ? 'rgba(255,79,139,0.14)' : 'rgba(var(--accent-rgb),0.12)',
                    }}
                  >
                    <div className="w-[3px] rounded-full shrink-0" style={{ backgroundColor: quoteBarColor }} />
                    <p className="text-[14px] font-medium text-white leading-relaxed">「{quote}」</p>
                  </div>
                ) : null}

                {/* 底部翻幕控制或末幕进入正片 */}
                <div className="flex items-center justify-between gap-3 pt-2 border-t border-white/10">
                  <GlassCapsule size="sm" disabled={curIdx === 0} onClick={() => jumpToChapter(Math.max(0, curIdx - 1))}>
                    <ChevronLeft className="w-4 h-4" /> 上一幕
                  </GlassCapsule>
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
            </div>
          );
        })()
      ) : null}

      {/* 章节目录抽屉 */}
      {tocOpen ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setTocOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md max-h-[75vh] rounded-3xl glass-bar edge-light p-5 flex flex-col gap-3 shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-white">章节目录（共 {pages.length} 章）</h3>
              <button type="button" onClick={() => setTocOpen(false)} className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="overflow-y-auto space-y-1.5 pr-1">
              {pages.map((pg, idx) => (
                <button
                  key={pg.idx}
                  type="button"
                  onClick={() => jumpToChapter(idx)}
                  className={[
                    'w-full px-3.5 py-2.5 rounded-xl text-left text-xs flex items-center justify-between gap-2 cursor-pointer transition-colors',
                    idx === curIdx
                      ? 'bg-[rgba(var(--accent-rgb),0.2)] border border-[rgba(var(--ink-rgb),0.5)] text-white'
                      : 'bg-white/[0.04] hover:bg-white/[0.08] text-white/85',
                  ].join(' ')}
                >
                  <span className="truncate">
                    <span className="text-[var(--ink)] font-mono mr-2">{fmtSceneNum(idx + 1)}</span>
                    {pg.title}
                  </span>
                  {povBadge(pg.pov) && <span className="text-xs text-[var(--text-dim)] ml-auto shrink-0">{povBadge(pg.pov)?.text}</span>}
                  <span className="text-[10px] text-[var(--text-faint)] tabular-nums shrink-0">{formatMs(pg.start_ms)}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};
