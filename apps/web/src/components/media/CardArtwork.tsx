import React, { useEffect, useRef, useState } from 'react';
import { Film, Play } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { isReviewArtworkPath, QueuedImage, ReviewArtwork, reviewArtworkUrl } from '@/components/MemoryImage';
import type { AuthUser } from '@/types/amane';

const EMPTY: string[] = [];
const FALLBACK_BG = { background: 'radial-gradient(ellipse at 50% 40%, rgba(var(--accent-rgb), 0.14), transparent 74%)' };

export const getArtworkAccountScope = (user?: AuthUser | null) => JSON.stringify([
  transport.getRuntimeMeta().activeBase, user?.id ?? user?.user_id, user?.username, user?.local_scope,
]);

interface CardArtworkProps {
  scopeKey: string;
  sources: Array<string | null | undefined>;
  liveSrc?: string;
  loading?: 'lazy' | 'eager';
  className?: string;
  imgClassName?: string;
  fallbackMode?: 'poster' | 'resume' | 'thumb';
  fallback?: React.ReactNode;
  onLiveError?: (url: string) => void;
  onExhausted?: () => void;
}

export const CardArtwork: React.FC<CardArtworkProps> = ({
  scopeKey, sources, liveSrc = '', loading, className = 'absolute inset-0',
  imgClassName = '', fallbackMode = 'poster', fallback, onLiveError, onExhausted,
}) => {
  const candidates: string[] = [];
  for (const raw of sources) {
    const url = reviewArtworkUrl(raw);
    if (url && !candidates.includes(url)) candidates.push(url);
  }
  const [failed, setFailed] = useState<{ scope: string; urls: string[] }>({ scope: scopeKey, urls: EMPTY });
  const [liveReady, setLiveReady] = useState<{ scope: string; url: string }>({ scope: '', url: '' });
  const liveRef = useRef<HTMLImageElement | null>(null);

  const failedUrls = failed.scope === scopeKey ? failed.urls : EMPTY;
  const activeSrc = candidates.find((u) => !failedUrls.includes(u)) || '';
  const activeLive = liveSrc && !failedUrls.includes(liveSrc) ? liveSrc : '';
  const showLive = Boolean(activeLive && liveReady.scope === scopeKey && liveReady.url === activeLive);

  useEffect(() => {
    const el = liveRef.current;
    if (activeLive && el?.complete && el.naturalWidth > 0) setLiveReady({ scope: scopeKey, url: activeLive });
  }, [activeLive, scopeKey]);

  const markFailed = (url: string) => setFailed((prev) => {
    const urls = prev.scope === scopeKey ? prev.urls : EMPTY;
    return !url || urls.includes(url) ? prev : { scope: scopeKey, urls: [...urls, url] };
  });

  const placeholder = fallback ?? (fallbackMode === 'resume' ? (
    <span className="w-11 h-11 rounded-full bg-[var(--soft)] border border-[var(--stroke)] text-[var(--text-dim)] flex items-center justify-center group-hover:opacity-0 transition-opacity">
      <Play className="w-4 h-4 fill-current translate-x-[1px]" aria-hidden="true" />
    </span>
  ) : fallbackMode === 'thumb' ? (
    <Film className="w-4 h-4 text-[var(--text-faint)]" strokeWidth={1.6} aria-hidden="true" />
  ) : (
    <span className="w-11 h-11 rounded-2xl bg-[var(--soft)] border border-[var(--stroke)] text-[var(--text-faint)] flex items-center justify-center">
      <Film className="w-5 h-5" strokeWidth={1.6} aria-hidden="true" />
    </span>
  ));

  const handleStaticFailed = (src: string) => {
    const next = failedUrls.includes(src) ? failedUrls : [...failedUrls, src];
    markFailed(src);
    if (!candidates.some((u) => !next.includes(u))) onExhausted?.();
  };

  return (
    <div className={`overflow-hidden bg-[var(--card)] ${className}`}>
      {activeSrc ? (
        isReviewArtworkPath(activeSrc) ? (
          <ReviewArtwork
            key={`${scopeKey}:${activeSrc}`}
            url={activeSrc}
            alt=""
            loading={loading}
            onUnavailable={() => handleStaticFailed(activeSrc)}
            className={`w-full h-full object-cover ${imgClassName}`}
          />
        ) : (
          <QueuedImage
            key={`${scopeKey}:${activeSrc}`} src={activeSrc} alt="" loading={loading}
            onError={() => handleStaticFailed(activeSrc)}
            className={`w-full h-full object-cover ${imgClassName}`}
          />
        )
      ) : (
        <div className="w-full h-full flex items-center justify-center" style={FALLBACK_BG}>{placeholder}</div>
      )}
      {activeLive ? (
        <img
          ref={liveRef} key={`${scopeKey}:live:${activeLive}`} src={activeLive} alt=""
          onLoad={() => setLiveReady({ scope: scopeKey, url: activeLive })}
          onError={() => { markFailed(activeLive); onLiveError?.(activeLive); }}
          className={`absolute inset-0 w-full h-full object-cover transition-opacity duration-200 ${imgClassName} ${showLive ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}
        />
      ) : null}
    </div>
  );
};
