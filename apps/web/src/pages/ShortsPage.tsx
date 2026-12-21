import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '@/state/appStore';
import { useLocation, useNavigationType, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Flame,
  Heart,
  Info,
  ListVideo,
  PanelRightClose,
  PanelRightOpen,
  Pause,
  Play,
  RefreshCw,
  Sparkles,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatTime } from '@/adapters/player';
import { fetchChapters, fetchShorts, sendShortsFeedback } from '@/api/client';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, GlassIconButton, PrimaryCta } from '@/components/ui/GlassKit';
import { LIKED_SHORTS_META_KEY, useScopedShortLikes, type LikedShortRecord } from '@/state/shortLikes';
import type { ShortsItem } from '@/types/amane';

export { LIKED_SHORTS_META_KEY, type LikedShortRecord };

function splitCueLines(text: string): { primary: string; secondary: string } {
  const lines = text
    .replace(/\r\n/g, '\n')
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length <= 1) return { primary: lines[0] || '', secondary: '' };
  return { primary: lines[0], secondary: lines.slice(1).join('\n') };
}

export const ShortsPage: React.FC = () => {
  const navigate = useNavigate();
  const { isLiked, toggleLikeShort, linkReceipt, scope } = useScopedShortLikes();
  const { pushToast } = useApp();
  const location = useLocation();
  const navigationType = useNavigationType();
  const cache = useQueryClient();
  const key = scope?.storageKey;
  const [saved] = useState(() => navigationType === 'POP'
    ? cache.getQueryData<{ batch: number; index: number }>(['reel-return', key, location.key]) : undefined);
  const [batchSeed, setBatchSeed] = useState(saved?.batch ?? 0);
  const [index, setIndex] = useState(saved?.index ?? 0);
  const [drawerOpen, setDrawerOpen] = useState(true);
  const advanced = useRef(false);
  const warned = useRef(false);
  const feedbackFailed = useCallback(() => {
    if (!warned.current) pushToast('推荐反馈未送达，仍可继续浏览。', 'info');
    warned.current = true;
  }, [pushToast]);
  const [muted, setMuted] = useState(true);
  const [paused, setPaused] = useState(false);
  const [clipElapsedSec, setClipElapsedSec] = useState(0);
  const [heartBurst, setHeartBurst] = useState(false);
  const [actorImgFailed, setActorImgFailed] = useState<Record<number, boolean>>({});

  const stageRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const enteredAtRef = useRef<number>(Date.now());
  const lastWheelAtRef = useRef<number>(0);
  const clickTimerRef = useRef<number | null>(null);
  const burstTimerRef = useRef<number | null>(null);

  const { data: items = [], isLoading, isFetching, isError, refetch } = useQuery({
    queryKey: ['shorts', key, location.key, batchSeed],
    staleTime: Infinity,
    queryFn: () => fetchShorts(24),
  });

  const current = items[index];

  // 桌面侧栏按需读取当前影片已有剧情分幕（不阻塞播放，零自动触发拆解）
  const { data: chaptersData } = useQuery({
    queryKey: ['shorts-chapters', current?.meta_id],
    enabled: Boolean(current?.meta_id && drawerOpen),
    staleTime: 5 * 60 * 1000,
    queryFn: () => fetchChapters(current!.meta_id),
  });

  React.useLayoutEffect(() => {
    if (current) cache.setQueryData(['reel-return', key, location.key], { batch: batchSeed, index });
    else if (items.length && index >= items.length) setIndex(0);
  }, [current, index, items.length, batchSeed, cache, key, location.key]);

  const reportSkipIfFast = useCallback(() => {
    if (!current) return;
    const ck = current.canonical_key || current.number;
    const watchMs = Math.max(0, Date.now() - enteredAtRef.current);
    if (ck && watchMs < 3000) {
      void sendShortsFeedback({
        canonical_key: ck,
        event: 'skip_fast',
        watch_ms: watchMs,
        heat_level: current.wave_slot || 'mid',
      }).catch(feedbackFailed);
    }
  }, [current, feedbackFailed]);

  const goNext = useCallback(
    (fromComplete = false) => {
      if (!items.length || advanced.current) return;
      advanced.current = true;
      if (!fromComplete) reportSkipIfFast();
      if (index + 1 < items.length) {
        setIndex((i) => i + 1);
      } else {
        setIndex(0);
        setBatchSeed((s) => s + 1);
      }
    },
    [index, items.length, reportSkipIfFast],
  );

  const goPrev = useCallback(() => {
    reportSkipIfFast();
    setIndex((i) => Math.max(0, i - 1));
  }, [reportSkipIfFast]);

  const jumpToFullMovie = useCallback(
    (targetSec?: number) => {
      if (!current) return;
      const ck = current.canonical_key || current.number;
      if (ck) {
        void sendShortsFeedback({
          canonical_key: ck,
          event: 'jump_full',
          watch_ms: Math.max(0, Date.now() - enteredAtRef.current),
          heat_level: current.wave_slot || 'mid',
        }).catch(feedbackFailed);
      }
      const seekAt = targetSec !== undefined ? targetSec : current.start + clipElapsedSec;
      const keyParam = current.file_key ? `&key=${encodeURIComponent(current.file_key)}` : '';
      navigate(`/play/${current.meta_id}?t=${seekAt.toFixed(3)}${keyParam}`);
    },
    [current, clipElapsedSec, feedbackFailed, navigate],
  );

  useEffect(() => {
    advanced.current = false;
    enteredAtRef.current = Date.now();
    setClipElapsedSec(0);
    setPaused(false);
  }, [current?.meta_id, current?.file_key, current?.start, batchSeed, index]);

  const togglePlayPause = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      void v.play().catch(() => {});
      setPaused(false);
    } else {
      v.pause();
      setPaused(true);
    }
  }, []);

  const seekRelative = useCallback(
    (deltaSec: number) => {
      if (!current) return;
      const durMax = Math.max(1, current.dur || 25);
      const nextRel = Math.max(0, Math.min(durMax - 0.5, clipElapsedSec + deltaSec));
      setClipElapsedSec(nextRel);
      if (videoRef.current) {
        videoRef.current.currentTime = current.start + nextRel;
      }
    },
    [current, clipElapsedSec],
  );

  const toggleLike = useCallback(
    (item: ShortsItem, forceLike = false) => {
      const { liked: nowLiked, changed, stamp } = toggleLikeShort(item, forceLike);
      if (changed && nowLiked) {
        const ck = item.canonical_key || item.number;
        if (ck) {
          void sendShortsFeedback({
            canonical_key: ck,
            event: 'like',
            watch_ms: Math.max(0, Date.now() - enteredAtRef.current),
            heat_level: item.wave_slot || 'mid',
          }).then((id) => { if (stamp) linkReceipt(item, stamp, id); })
            .catch(() => pushToast('已保存在本机，推荐反馈未送达。', 'info'));
        }
      }
    },
    [toggleLikeShort, linkReceipt, pushToast],
  );

  useEffect(() => {
    if (!current) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === 'ArrowDown' || e.key === 'j' || e.key === 'J') {
        e.preventDefault();
        goNext(false);
      } else if (e.key === 'ArrowUp' || e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        goPrev();
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        seekRelative(5);
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        seekRelative(-5);
      } else if (e.key === 'm' || e.key === 'M') {
        setMuted((v) => !v);
      } else if (e.key === 'l' || e.key === 'L') {
        toggleLike(current);
        setHeartBurst(true);
        if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
        burstTimerRef.current = window.setTimeout(() => setHeartBurst(false), 620);
      } else if (e.key === 'i' || e.key === 'I') {
        setDrawerOpen((o) => !o);
      } else if (e.key === 'Enter') {
        e.preventDefault();
        jumpToFullMovie();
      } else if (e.key === ' ') {
        e.preventDefault();
        togglePlayPause();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [goNext, goPrev, seekRelative, toggleLike, jumpToFullMovie, togglePlayPause, current]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v || !current || transport.isDemoMode()) return;
    const onLoaded = () => {
      if (current.start > 0) v.currentTime = current.start;
      void v.play().catch(() => {});
    };
    const onTime = () => {
      const rel = Math.max(0, v.currentTime - current.start);
      setClipElapsedSec(rel);
      if (!advanced.current && current.dur > 0 && v.currentTime >= current.start + current.dur) {
        const ck = current.canonical_key || current.number;
        if (ck) {
          void sendShortsFeedback({
            canonical_key: ck,
            event: 'complete',
            watch_ms: Math.round(current.dur * 1000),
            heat_level: current.wave_slot || 'mid',
          }).catch(feedbackFailed);
        }
        goNext(true);
      }
    };
    v.addEventListener('loadedmetadata', onLoaded);
    v.addEventListener('timeupdate', onTime);
    return () => {
      v.removeEventListener('loadedmetadata', onLoaded);
      v.removeEventListener('timeupdate', onTime);
    };
  }, [current, goNext, feedbackFailed]);

  const activeCueText = useMemo(() => {
    if (!current || current.hardsub || !current.cues || current.cues.length === 0) return '';
    const relMs = clipElapsedSec * 1000;
    const hit = current.cues.find((c) => relMs >= c.s && relMs <= c.e);
    return hit ? hit.t : '';
  }, [current, clipElapsedSec]);

  const activeCue = useMemo(() => splitCueLines(activeCueText), [activeCueText]);

  const touchStartYRef = useRef<number | null>(null);
  const [videoWaiting, setVideoWaiting] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);

  useEffect(() => {
    setVideoWaiting(false);
    setVideoFailed(false);
  }, [current?.meta_id, current?.start, batchSeed]);

  useEffect(() => {
    return () => {
      if (clickTimerRef.current) window.clearTimeout(clickTimerRef.current);
      if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
    };
  }, []);

  // 只在有片段时接管舞台滚动，空态和其他浮层仍使用自己的滚动。
  const hasClip = Boolean(current);
  useEffect(() => {
    if (!hasClip) return;
    const html = document.documentElement;
    const body = document.body;
    const previous = [html.style.overflow, body.style.overflow];
    html.style.overflow = body.style.overflow = 'hidden';
    window.scrollTo(0, 0);
    return () => {
      html.style.overflow = previous[0];
      body.style.overflow = previous[1];
    };
  }, [hasClip]);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage || !hasClip) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.defaultPrevented || !(e.target instanceof Element)) return;
      if (e.target.closest('[data-shorts-drawer="true"], [role="dialog"], nav, aside')) return;
      e.preventDefault();
      const now = Date.now();
      if (now - lastWheelAtRef.current < 420 || Math.abs(e.deltaY) < 28) return;
      lastWheelAtRef.current = now;
      if (e.deltaY > 0) goNext(false);
      else goPrev();
    };
    stage.addEventListener('wheel', onWheel, { passive: false });
    return () => stage.removeEventListener('wheel', onWheel);
  }, [hasClip, goNext, goPrev]);

  if (!isLoading && items.length === 0) {
    const btnCls = 'inline-flex items-center gap-1.5 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-4 py-2 text-sm text-inherit hover:bg-[var(--soft)] disabled:opacity-50 cursor-pointer';
    return (
      <div className="flex min-h-[60vh] flex-col items-center justify-center gap-4 px-4">
        <EmptyGlassState
          icon={<Flame className="w-6 h-6" />}
          title={isError ? '加载失败' : '暂时没得刷'}
          desc={isError ? '未能获取刷一刷内容，请重试或前往片库查看' : '当前暂无可刷的高光片段，可先前往片库查看'}
        />
        <div className="flex items-center gap-3">
          {isError && (
            <button type="button" className={btnCls} disabled={isFetching} onClick={() => { void refetch(); }}>
              <RefreshCw className={`w-4 h-4 ${isFetching ? 'animate-spin' : ''}`} />
              <span>{isFetching ? '重试中...' : '重试'}</span>
            </button>
          )}
          <button type="button" className={btnCls} onClick={() => { navigate('/library'); }}>
            <ExternalLink className="w-4 h-4" />
            <span>去片库</span>
          </button>
        </div>
      </div>
    );
  }

  const liked = current ? isLiked(current) : false;
  const posterUrl = transport.resolveMediaUrl(current?.cover || current?.thumb || current?.poster);
  const rawSignedStream = current
    ? current.play_direct || current.play_remux || transport.resolvePlayUrl(current.meta_id, current.file_key)
    : '';
  const streamUrl = current && !transport.isDemoMode() ? transport.resolveMediaUrl(rawSignedStream) : '';
  const durMax = Math.max(1, current?.dur || 25);
  const curProgress = Math.min(durMax, clipElapsedSec);
  const chapters = chaptersData?.status === 'ok' ? (chaptersData.chapters || []) : [];

  const handleCanvasClick = () => {
    if (!current) return;
    if (clickTimerRef.current) {
      window.clearTimeout(clickTimerRef.current);
      clickTimerRef.current = null;
      toggleLike(current, true);
      setHeartBurst(true);
      if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
      burstTimerRef.current = window.setTimeout(() => setHeartBurst(false), 680);
      return;
    }
    clickTimerRef.current = window.setTimeout(() => {
      clickTimerRef.current = null;
      togglePlayPause();
    }, 220);
  };

  const handleTouchStart: React.TouchEventHandler<HTMLDivElement> = (e) => {
    if (e.touches.length !== 1) return;
    touchStartYRef.current = e.touches[0].clientY;
  };

  const handleTouchEnd: React.TouchEventHandler<HTMLDivElement> = (e) => {
    if (touchStartYRef.current === null || e.changedTouches.length === 0) return;
    const dy = e.changedTouches[0].clientY - touchStartYRef.current;
    touchStartYRef.current = null;
    if (Math.abs(dy) < 48) return;
    if (dy < 0) goNext(false);
    else goPrev();
  };

  // 构建桌面伴随队列预览（当前项 + 后续 5 项，循环补齐）
  const upNextEntries = items.length > 1
    ? Array.from({ length: Math.min(6, items.length) }, (_, offset) => {
        const idx = (index + offset) % items.length;
        return { idx, item: items[idx], isCurrent: offset === 0 };
      })
    : [];

  return (
    <div
      ref={stageRef}
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
      className="relative h-[calc(100dvh-152px)] lg:h-[calc(100vh-88px)] min-h-[480px] w-full flex items-center justify-center lg:items-stretch lg:gap-3.5 touch-pan-x overscroll-none"
    >
      <AmbientBackdrop
        dominant={current?.palette?.dominant}
        secondary={current?.palette?.secondary}
      />

      {isLoading ? (
        <div className="w-full max-w-[440px] lg:max-w-none flex-1 h-full rounded-[24px] bg-white/[0.04] border border-[var(--stroke)] animate-pulse flex items-center justify-center text-xs text-[var(--text-dim)]">
          正在为你挑选高光片段…
        </div>
      ) : current ? (
        <>
          {/* 主沉浸视频舞台：移动端保持居中竖卡，桌面端直接铺满大画幅剧场 */}
          <div className="relative w-full max-w-[440px] lg:max-w-none lg:flex-1 min-w-0 h-full max-h-[780px] lg:max-h-none rounded-[26px] lg:rounded-[24px] overflow-hidden border border-[var(--stroke-hi)] shadow-[0_28px_80px_rgba(0,0,0,0.75)] bg-black select-none">
            {/* 模糊封面氛围底 */}
            {posterUrl ? (
              <img
                src={posterUrl}
                alt=""
                className="absolute inset-0 w-full h-full object-cover blur-3xl scale-125 opacity-45"
              />
            ) : null}

            {/* 媒体层（单击暂停/继续 · 双击爱心爆发） */}
            <div onClick={handleCanvasClick} className="relative z-10 w-full h-full cursor-pointer">
              {streamUrl && !videoFailed ? (
                <video
                  key={`${current.meta_id}-${current.start}-${batchSeed}`}
                  ref={videoRef}
                  src={streamUrl}
                  muted={muted}
                  playsInline
                  autoPlay
                  onWaiting={() => setVideoWaiting(true)}
                  onCanPlay={() => setVideoWaiting(false)}
                  onPlaying={() => setVideoWaiting(false)}
                  onError={() => {
                    setVideoWaiting(false);
                    setVideoFailed(true);
                  }}
                  className="w-full h-full object-contain"
                />
              ) : (
                <div className="w-full h-full flex flex-col items-center justify-center gap-3 p-6">
                  {posterUrl ? (
                    <img
                      src={posterUrl}
                      alt={current.title}
                      className="max-h-[78%] max-w-[92%] rounded-2xl shadow-2xl object-contain"
                    />
                  ) : null}
                  {videoFailed ? (
                    <div className="px-3.5 py-2 rounded-2xl bg-black/75 border border-white/15 text-xs text-white/90 flex items-center gap-3">
                      <span>当前片段暂不可播</span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          goNext(false);
                        }}
                        className="text-[var(--ink)] font-semibold hover:underline cursor-pointer"
                      >
                        切下一条 →
                      </button>
                    </div>
                  ) : null}
                </div>
              )}

              {videoWaiting && !videoFailed && !paused ? (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                  <div className="px-3.5 py-1.5 rounded-full bg-black/65 backdrop-blur-md border border-white/15 text-xs text-white/90">
                    缓冲中…
                  </div>
                </div>
              ) : null}

              {paused ? (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                  <div className="w-16 h-16 rounded-full bg-black/55 backdrop-blur-md border border-white/20 flex items-center justify-center">
                    <Play className="w-7 h-7 text-white fill-white ml-0.5" />
                  </div>
                </div>
              ) : null}

              {heartBurst ? (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center animate-ping">
                  <Heart className="w-20 h-20 fill-[var(--accent)] text-[var(--accent)] drop-shadow-[0_0_24px_rgba(217,83,130,0.85)]" />
                </div>
              ) : null}
            </div>

            {/* 顶部轻悬浮条 */}
            <div className="absolute top-3.5 inset-x-4 z-30 flex items-center justify-between gap-2 text-[11px] text-white/85">
              <div className="flex items-center gap-1.5 min-w-0">
                <span className="px-2.5 py-1 rounded-full bg-black/55 backdrop-blur-md border border-white/12 tabular-nums truncate">
                  {index + 1} / {items.length}
                  {current.chapter_title ? ` · ${current.chapter_title}` : ''}
                </span>
                {muted ? (
                  <button
                    type="button"
                    onClick={() => setMuted(false)}
                    className="px-2.5 py-1 rounded-full bg-black/65 hover:bg-black/80 backdrop-blur-md border border-white/20 text-white inline-flex items-center gap-1 cursor-pointer shrink-0"
                  >
                    <VolumeX className="w-3 h-3 text-[var(--ink)]" /> 点击开声
                  </button>
                ) : null}
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => {
                    setIndex(0);
                    setBatchSeed((s) => s + 1);
                  }}
                  className="px-2.5 py-1 rounded-full bg-black/55 hover:bg-black/75 backdrop-blur-md border border-white/12 inline-flex items-center gap-1 cursor-pointer"
                >
                  <RefreshCw className={`w-3 h-3 ${isFetching ? 'animate-spin' : ''}`} /> 换一批
                </button>
                <button
                  type="button"
                  onClick={() => setDrawerOpen((o) => !o)}
                  title={drawerOpen ? '收起挑片侧栏 (I)' : '展开挑片侧栏 (I)'}
                  className="hidden lg:inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-black/55 hover:bg-black/75 backdrop-blur-md border border-white/12 cursor-pointer"
                >
                  {drawerOpen ? <PanelRightClose className="w-3.5 h-3.5" /> : <PanelRightOpen className="w-3.5 h-3.5" />}
                  <span>{drawerOpen ? '纯净全屏' : '展开侧栏'}</span>
                </button>
              </div>
            </div>

            {/* 桌面端居中内嵌双语字幕（分主/次两行，绝不缩成一行） */}
            {activeCue.primary ? (
              <div
                className={[
                  'pointer-events-none absolute inset-x-6 z-30 flex justify-center',
                  drawerOpen ? 'hidden lg:flex lg:bottom-11' : 'hidden lg:flex lg:bottom-24',
                ].join(' ')}
              >
                <div className="max-w-2xl px-4 py-2 rounded-2xl bg-black/72 backdrop-blur-md border border-white/12 text-center shadow-lg">
                  <div className="text-sm font-semibold text-white leading-snug whitespace-pre-line">
                    {activeCue.primary}
                  </div>
                  {activeCue.secondary ? (
                    <div className="text-xs text-white/75 leading-snug mt-0.5 whitespace-pre-line">
                      {activeCue.secondary}
                    </div>
                  ) : null}
                </div>
              </div>
            ) : null}

            {/* 桌面端右侧极简贴边切条箭头（不遮挡视频核心区域） */}
            <div className="hidden lg:flex absolute right-3.5 top-1/2 -translate-y-1/2 z-30 flex-col items-center gap-2">
              <GlassIconButton round title="上一条 (↑)" disabled={index === 0} onClick={goPrev}>
                <ChevronUp className="w-4 h-4" />
              </GlassIconButton>
              <GlassIconButton round title="下一条 (↓)" onClick={() => goNext(false)}>
                <ChevronDown className="w-4 h-4" />
              </GlassIconButton>
            </div>

            {/* 桌面端展开侧栏时的底部极简进度条（干净无文字遮挡） */}
            {drawerOpen ? (
              <div className="hidden lg:flex absolute inset-x-0 bottom-0 z-30 px-4 pb-3 pt-8 bg-gradient-to-t from-black/80 via-black/30 to-transparent items-center gap-3">
                <button
                  type="button"
                  onClick={togglePlayPause}
                  className="text-white/90 hover:text-white cursor-pointer"
                  title={paused ? '继续 (Space)' : '暂停 (Space)'}
                >
                  {paused ? <Play className="w-4 h-4 fill-white" /> : <Pause className="w-4 h-4" />}
                </button>
                <span className="text-[11px] text-white/80 tabular-nums shrink-0">
                  {formatTime(current.start + curProgress)}
                </span>
                <input
                  type="range"
                  min={0}
                  max={durMax}
                  step={0.2}
                  value={curProgress}
                  aria-label="片段进度"
                  onChange={(e) => {
                    const nextRel = Number(e.target.value);
                    setClipElapsedSec(nextRel);
                    if (videoRef.current) videoRef.current.currentTime = current.start + nextRel;
                  }}
                  className="flex-1 h-1 accent-[var(--accent)] cursor-pointer"
                />
                <span className="text-[11px] text-white/65 tabular-nums shrink-0">
                  {Math.floor(curProgress)}s / {Math.floor(durMax)}s
                </span>
                <button
                  type="button"
                  onClick={() => setMuted((v) => !v)}
                  className="text-white/85 hover:text-white cursor-pointer"
                  title={muted ? '开声 (M)' : '静音 (M)'}
                >
                  {muted ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
                </button>
              </div>
            ) : null}

            {/* 移动端全套叠层 + 桌面收起侧栏时的精简底部条 */}
            <div className={drawerOpen ? 'lg:hidden' : ''}>
              <div className="pointer-events-none absolute inset-x-0 bottom-0 h-60 bg-gradient-to-t from-black/95 via-black/55 to-transparent z-20" />

              <div className="absolute left-4 right-16 bottom-5 z-30 space-y-2">
                {activeCue.primary ? (
                  <div className="lg:hidden px-3 py-1.5 rounded-xl bg-black/68 backdrop-blur-md border border-white/15 leading-snug">
                    <div className="text-xs font-medium text-[var(--gold)] whitespace-pre-line">{activeCue.primary}</div>
                    {activeCue.secondary ? (
                      <div className="text-[11px] text-white/75 mt-0.5 whitespace-pre-line">{activeCue.secondary}</div>
                    ) : null}
                  </div>
                ) : null}

                <div className="flex items-center gap-2">
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                    {current.number}
                  </span>
                  <span className="text-[11px] text-white/80 tabular-nums">
                    原片 {formatTime(current.start + curProgress)} · {Math.floor(curProgress)}s / {Math.floor(durMax)}s
                  </span>
                </div>

                <div className="text-sm font-semibold text-white line-clamp-2 pill-shadow-text">
                  {current.title}
                </div>

                <div className="py-1">
                  <input
                    type="range"
                    min={0}
                    max={durMax}
                    step={0.2}
                    value={curProgress}
                    aria-label="片段进度"
                    onChange={(e) => {
                      const nextRel = Number(e.target.value);
                      setClipElapsedSec(nextRel);
                      if (videoRef.current) videoRef.current.currentTime = current.start + nextRel;
                    }}
                    className="w-full h-1.5 accent-[var(--accent)] cursor-pointer"
                  />
                </div>

                <div className="flex items-center gap-2 pt-0.5">
                  <GlassCapsule size="sm" onClick={() => jumpToFullMovie()}>
                    <ExternalLink className="w-3 h-3" /> 接着看正片
                  </GlassCapsule>
                  <GlassCapsule size="sm" onClick={() => navigate(`/item/${current.meta_id}`)}>
                    详情页
                  </GlassCapsule>
                </div>
              </div>

              {/* 移动端 & 桌面纯全屏态右侧操作列 */}
              <div className="absolute right-3 bottom-6 z-30 flex flex-col items-center gap-3">
                {current.actor ? (
                  <button
                    type="button"
                    title={current.actor}
                    onClick={() => current.actor_id && navigate(`/actors/${current.actor_id}`)}
                    className="w-11 h-11 rounded-full overflow-hidden border-2 border-[var(--accent-2)] shadow-lg cursor-pointer bg-[#221A2B] flex items-center justify-center text-xs font-bold text-white"
                  >
                    {current.actor_img && !actorImgFailed[current.meta_id] ? (
                      <img
                        src={transport.resolveMediaUrl(current.actor_img)}
                        alt={current.actor}
                        onError={() => setActorImgFailed((prev) => ({ ...prev, [current.meta_id]: true }))}
                        className="w-full h-full object-cover object-top"
                      />
                    ) : (
                      <span>{current.actor.slice(0, 1)}</span>
                    )}
                  </button>
                ) : null}

                <GlassIconButton round active={liked} title="点赞升温 (L)" onClick={() => toggleLike(current)} className="!w-11 !h-11">
                  <Heart className={`w-5 h-5 ${liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                </GlassIconButton>

                <GlassIconButton round title={paused ? '继续 (Space)' : '暂停 (Space)'} onClick={togglePlayPause} className="!w-11 !h-11">
                  {paused ? <Play className="w-4 h-4" /> : <Pause className="w-4 h-4" />}
                </GlassIconButton>

                <GlassIconButton round title={muted ? '开启声音 (M)' : '静音 (M)'} onClick={() => setMuted((v) => !v)} className="!w-11 !h-11">
                  {muted ? <VolumeX className="w-5 h-5" /> : <Volume2 className="w-5 h-5" />}
                </GlassIconButton>

                <div className="flex flex-col gap-1.5 pt-1 lg:hidden">
                  <GlassIconButton round title="上一条 (↑)" disabled={index === 0} onClick={goPrev}>
                    <ChevronUp className="w-4 h-4" />
                  </GlassIconButton>
                  <GlassIconButton round title="下一条 (↓)" onClick={() => goNext(false)}>
                    <ChevronDown className="w-4 h-4" />
                  </GlassIconButton>
                </div>
              </div>
            </div>
          </div>

          {/* 桌面端右侧常驻可折叠「流式挑片工作台」抽屉（借鉴抖音/TikTok 网页端，彻底解放 16:9 画面视野） */}
          {drawerOpen ? (
            <aside
              data-shorts-drawer="true"
              className="hidden lg:flex flex-col w-[344px] xl:w-[376px] shrink-0 h-full rounded-[24px] glass-card border border-[var(--stroke)] overflow-hidden"
            >
              <div className="p-4 space-y-3.5 border-b border-white/[0.07]">
                <div className="flex items-center justify-between gap-2">
                  <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                    {current.number}
                  </span>
                  <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                    原片 {formatTime(current.start + curProgress)}
                  </span>
                </div>

                <h2 className="text-sm font-semibold text-white leading-snug line-clamp-3">
                  {current.title}
                </h2>

                {current.actor ? (
                  <button
                    type="button"
                    onClick={() => current.actor_id && navigate(`/actors/${current.actor_id}`)}
                    className="w-full flex items-center gap-2.5 p-2 rounded-2xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.06] transition-colors text-left cursor-pointer"
                  >
                    <div className="w-9 h-9 rounded-full overflow-hidden border border-[var(--accent-2)] bg-[#221A2B] flex items-center justify-center text-xs font-bold text-white shrink-0">
                      {current.actor_img && !actorImgFailed[current.meta_id] ? (
                        <img
                          src={transport.resolveMediaUrl(current.actor_img)}
                          alt={current.actor}
                          onError={() => setActorImgFailed((prev) => ({ ...prev, [current.meta_id]: true }))}
                          className="w-full h-full object-cover object-top"
                        />
                      ) : (
                        <span>{current.actor.slice(0, 1)}</span>
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="text-xs font-medium text-white truncate">{current.actor}</div>
                      <div className="text-[10px] text-[var(--text-dim)]">点击进入演员档案与更多作品</div>
                    </div>
                  </button>
                ) : null}

                {/* 主操作组 */}
                <div className="flex items-center gap-2">
                  <PrimaryCta size="sm" className="flex-1 justify-center" onClick={() => jumpToFullMovie()}>
                    <ExternalLink className="w-3.5 h-3.5" /> 接着看正片
                  </PrimaryCta>
                  <GlassIconButton
                    round
                    active={liked}
                    title="点赞升温 (L)"
                    onClick={() => toggleLike(current)}
                  >
                    <Heart className={`w-4 h-4 ${liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                  </GlassIconButton>
                  <GlassIconButton
                    round
                    title="影片详情"
                    onClick={() => navigate(`/item/${current.meta_id}`)}
                  >
                    <Info className="w-4 h-4" />
                  </GlassIconButton>
                </div>
              </div>

              {/* 中段可滚动区：AI 剧情分幕速跳 + 接下来待刷队列 */}
              <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain p-4 space-y-4">
                {chapters.length > 0 ? (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                      <span className="inline-flex items-center gap-1.5">
                        <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> AI 剧情分幕
                      </span>
                      <span className="text-[10px] text-[var(--text-dim)]">点任意幕直达正片</span>
                    </div>
                    <div className="space-y-1.5">
                      {chapters.slice(0, 8).map((ch, ci) => (
                        <button
                          key={`${ch.idx ?? ci}-${ch.start_ms}`}
                          type="button"
                          onClick={() => jumpToFullMovie((ch.start_ms || 0) / 1000)}
                          className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl bg-white/[0.035] hover:bg-white/[0.08] border border-white/[0.06] text-left transition-colors cursor-pointer"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="text-xs text-white/90 truncate">{ch.title || `第 ${ci + 1} 幕`}</div>
                            {ch.detail ? (
                              <div className="text-[10px] text-[var(--text-dim)] truncate mt-0.5">{ch.detail}</div>
                            ) : null}
                          </div>
                          <span className="text-[10px] font-mono text-[var(--ink)] tabular-nums shrink-0">
                            {formatTime((ch.start_ms || 0) / 1000)}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}

                {upNextEntries.length > 0 ? (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                      <span className="inline-flex items-center gap-1.5">
                        <ListVideo className="w-3.5 h-3.5 text-[var(--ink)]" /> 接下来
                      </span>
                      <span className="text-[10px] text-[var(--text-dim)] tabular-nums">
                        {index + 1} / {items.length}
                      </span>
                    </div>
                    <div className="space-y-1.5">
                      {upNextEntries.map(({ idx, item, isCurrent }) => {
                        const thumb = transport.resolveMediaUrl(item.thumb || item.cover || item.poster);
                        return (
                          <button
                            key={`${item.meta_id}-${item.start}-${idx}`}
                            type="button"
                            onClick={() => setIndex(idx)}
                            className={[
                              'w-full flex items-center gap-2.5 p-1.5 rounded-xl border text-left transition-colors cursor-pointer',
                              isCurrent
                                ? 'bg-[var(--soft)]/70 border-[var(--accent)]/60'
                                : 'bg-white/[0.025] hover:bg-white/[0.06] border-white/[0.05]',
                            ].join(' ')}
                          >
                            <div className="w-16 h-10 rounded-lg overflow-hidden bg-black/50 shrink-0 relative">
                              {thumb ? (
                                <img src={thumb} alt="" className="w-full h-full object-cover" />
                              ) : null}
                              {isCurrent ? (
                                <span className="absolute inset-0 bg-black/35 flex items-center justify-center text-[9px] font-bold text-white">
                                  正在刷
                                </span>
                              ) : null}
                            </div>
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center gap-1.5">
                                <span className="text-[10px] font-bold text-[var(--ink)] tabular-nums shrink-0">{item.number}</span>
                                {item.actor ? (
                                  <span className="text-[10px] text-[var(--text-dim)] truncate">{item.actor}</span>
                                ) : null}
                              </div>
                              <div className="text-[11px] text-white/85 truncate mt-0.5">
                                {item.chapter_title || item.title}
                              </div>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ) : null}
              </div>

              {/* 桌面快捷键轻提示 */}
              <div className="px-4 py-2.5 border-t border-white/[0.07] bg-black/20 text-[10px] text-[var(--text-dim)] flex flex-wrap gap-x-2.5 gap-y-1">
                <span>↑↓ 切条</span>
                <span>←→ 进退5s</span>
                <span>Space 暂停</span>
                <span>L 升温</span>
                <span>Enter 正片</span>
                <span>I 侧栏</span>
              </div>
            </aside>
          ) : null}
        </>
      ) : null}
    </div>
  );
};
