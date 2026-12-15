import { useEffect, useState } from 'react';

interface Candidate { mid: number; liveUrl: string }

const BEAT_MS = 4400;

// The static still always remains under the one-play preview. Mount only the
// previews that are on screen, and give an isolated clip a rest before replay.
export function useActorMotion(stills: Candidate[], enabled: boolean) {
  const [wall, setWall] = useState<HTMLDivElement | null>(null);
  const [active, setActive] = useState<Set<number>>(() => new Set());

  useEffect(() => {
    if (!wall || !enabled || !stills.some(s => s.liveUrl) || typeof IntersectionObserver === 'undefined') {
      setActive(prev => prev.size ? new Set() : prev);
      return;
    }
    const narrow = window.matchMedia('(max-width: 767px)');
    const visible = new Map<number, Element>();
    const playing = new Map<number, number>();
    let timer = 0;
    let cursor = 0;
    let stopped = false;

    const display = () => setActive(new Set(playing.keys()));
    const clear = () => {
      window.clearTimeout(timer);
      timer = 0;
      playing.clear();
      display();
    };
    function advance() {
      timer = 0;
      if (stopped) return;
      if (document.hidden || !visible.size) return clear();
      const now = performance.now();
      const finished = new Set<number>();
      playing.forEach((until, i) => {
        if (until <= now || !visible.has(i)) {
          playing.delete(i);
          finished.add(i);
        }
      });
      const slots = narrow.matches || stills.length < 4 ? 1 : 2;
      const other = Array.from(playing.keys())[0];
      if (playing.size < slots) {
        for (let n = 0; n < stills.length; n++) {
          const i = (cursor + n) % stills.length;
          const el = visible.get(i);
          if (!el || playing.has(i) || finished.has(i)) continue;
          if (other !== undefined) {
            if (stills[other].liveUrl === stills[i].liveUrl || (stills[i].mid && stills[other].mid === stills[i].mid)) continue;
            const a = el.getBoundingClientRect();
            const b = visible.get(other)!.getBoundingClientRect();
            if (Math.abs(a.left - b.left) < a.width * 1.5 && Math.abs(a.top - b.top) < Math.max(a.height, b.height) * 1.25) continue;
          }
          cursor = (i + 1) % stills.length;
          playing.set(i, now + BEAT_MS * 2 - 80);
          break;
        }
      }
      display();
      timer = window.setTimeout(advance, playing.size ? BEAT_MS : 1350);
    }
    const restart = () => {
      clear();
      if (!document.hidden && visible.size) advance();
    };
    const observer = new IntersectionObserver(entries => {
      if (stopped) return;
      for (const e of entries) {
        const i = Number(e.target.getAttribute('data-still'));
        if (e.isIntersecting && e.intersectionRatio >= 0.35) visible.set(i, e.target);
        else visible.delete(i);
      }
      if (!visible.size) clear();
      else if (!timer || Array.from(playing.keys()).some(i => !visible.has(i))) {
        window.clearTimeout(timer);
        advance();
      }
    }, { threshold: [0, 0.35], rootMargin: '-60px 0px -76px 0px' });
    wall.querySelectorAll('[data-still]').forEach(el => {
      if (stills[Number(el.getAttribute('data-still'))]?.liveUrl) observer.observe(el);
    });
    narrow.addEventListener?.('change', restart);
    document.addEventListener('visibilitychange', restart);
    return () => {
      stopped = true;
      observer.disconnect();
      window.clearTimeout(timer);
      narrow.removeEventListener?.('change', restart);
      document.removeEventListener('visibilitychange', restart);
    };
  }, [enabled, stills, wall]);

  return { setWall, active };
}

// Reusing the same one-play image URL can leave Chromium's decoder on the
// last frame even after remounting. Give each visible turn its own decoder,
// while retaining the versioned response in the browser's private cache.
export function useStillReplay(src?: string, broken?: (src: string) => void) {
  const [frame, setFrame] = useState({ original: '', url: '' });
  useEffect(() => {
    if (!src) {
      setFrame(prev => prev.original ? { original: '', url: '' } : prev);
      return;
    }
    const request = new AbortController();
    let temporary = '';
    const start = async () => {
      let url = src;
      try {
        const response = await fetch(src, { signal: request.signal });
        if (!response.ok && (response.status === 404 || response.status === 410)) {
          if (!request.signal.aborted) broken?.(src);
          return;
        }
        if (response.ok && response.headers.get('content-type')?.startsWith('image/')) {
          const data = await response.blob();
          if (request.signal.aborted) return;
          temporary = URL.createObjectURL(data);
          url = temporary;
        }
      } catch {
        // An older cross-origin server may allow an image but not a fetch.
      }
      if (!request.signal.aborted) setFrame({ original: src, url });
    };
    void start();
    return () => {
      request.abort();
      if (temporary) URL.revokeObjectURL(temporary);
    };
  }, [src, broken]);
  return src && frame.original === src ? frame.url : '';
}
