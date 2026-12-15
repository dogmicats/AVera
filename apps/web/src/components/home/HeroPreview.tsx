import React, { useEffect, useRef, useState } from 'react';
import { transport } from '@/adapters/transport';

type PreviewReply = { ok: boolean; reason?: string; url?: string };
export type StageStatus = 'loading' | 'playing' | 'still' | 'finished' | 'unavailable';

// Restrict automatic work to the currently visible recommendation. In particular,
// browsing farther down the home page must not keep generating new clips.
export function useOnStage() {
  const [el, stage] = useState<HTMLElement | null>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    let inView = false;
    const sync = () => setVisible(inView && !document.hidden);
    const observer = new IntersectionObserver(([entry]) => {
      inView = entry.isIntersecting && entry.intersectionRatio >= 0.15;
      sync();
    }, { threshold: [0, 0.15] });
    if (el) observer.observe(el);
    document.addEventListener('visibilitychange', sync);
    return () => {
      observer.disconnect();
      document.removeEventListener('visibilitychange', sync);
    };
  }, [el]);
  return { stage, visible };
}

export function HeroPreview({ itemId, fallback, active, canPrepare, onStatus }: {
  itemId: number;
  fallback: string;
  active: boolean;
  canPrepare: boolean;
  onStatus: (state: StageStatus) => void;
}) {
  const [clip, setClip] = useState('');
  const [tryImage, setTryImage] = useState(false);
  const [ready, setReady] = useState(false);
  const player = useRef<HTMLVideoElement>(null);
  const played = useRef(false);
  const tried = useRef(false);
  const state = useRef(onStatus);
  state.current = onStatus;

  useEffect(() => {
    if (!active || tried.current || clip || tryImage) return;
    if (!canPrepare || transport.isDemoMode() || !document.createElement('video').canPlayType('video/mp4')) {
      tried.current = true;
      setTryImage(true);
      if (!fallback) state.current('still');
      return;
    }
    let cancelled = false;
    let timer: number;
    async function prepare(attempt: number) {
      tried.current = true;
      state.current('loading');
      const result: PreviewReply = await transport.request<PreviewReply>(`/api/user/items/${itemId}/live-cover/ensure`, {
        method: 'POST', body: JSON.stringify({ variant: 'stage' }), timeoutMs: 32_000,
      }).catch(() => ({ ok: false }));
      if (cancelled) return;
      const url = result.ok && result.url ? transport.resolveMediaUrl(result.url) : '';
      if (url) setClip(url);
      else if (attempt === 0 && result.reason === 'busy') {
        timer = window.setTimeout(() => void prepare(1), 1600);
      } else {
        setTryImage(true);
        if (!fallback) state.current(result.reason === 'no_local' ? 'still' : 'unavailable');
      }
    }
    timer = window.setTimeout(() => void prepare(0), 220);
    return () => { cancelled = true; window.clearTimeout(timer); tried.current = false; };
  }, [active, canPrepare, itemId, fallback, clip, tryImage]);

  useEffect(() => {
    const el = player.current;
    if (!el || !clip) return;
    if (!active) { el.pause(); return; }
    if (played.current) return;
    let stopped = false;
    el.muted = true;
    void el.play().catch(() => {
      if (!stopped) {
        setReady(false);
        setTryImage(true);
        if (!fallback) state.current('unavailable');
      }
    });
    return () => { stopped = true; el.pause(); };
  }, [active, clip, fallback]);

  const className = `absolute inset-0 z-[3] size-full object-contain bg-[var(--bg-root)] pointer-events-none transition-opacity duration-500 ease-out motion-reduce:transition-none ${ready ? 'opacity-100' : 'opacity-0'}`;
  if (tryImage) {
    if (!fallback || !active) return null;
    return <img alt="" aria-hidden="true" className={className} src={fallback}
      onLoad={() => { setReady(true); state.current('playing'); }}
      onError={() => { setReady(false); state.current('unavailable'); }} />;
  }
  if (!clip) return null;
  return (
    <video ref={player} src={clip} muted playsInline preload="auto" disablePictureInPicture
      className={className} aria-hidden="true" data-testid="home-preview"
      onPlaying={() => { setReady(true); state.current('playing'); }}
      onEnded={() => { played.current = true; state.current('finished'); }}
      onError={() => {
        setReady(false);
        setTryImage(true);
        if (!fallback) state.current('unavailable');
      }}
    />
  );
}
