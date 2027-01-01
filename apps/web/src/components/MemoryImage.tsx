import { type ImgHTMLAttributes, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Film } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { scheduleImage } from '@/adapters/imageQueue';

export function QueuedImage({ src, loading, ...rest }: ImgHTMLAttributes<HTMLImageElement>) {
  const imgRef = useRef<HTMLImageElement>(null);
  const eager = loading === 'eager';
  useLayoutEffect(() => {
    const img = imgRef.current;
    if (!img) return;
    if (typeof src !== 'string' || !src) {
      img.removeAttribute('src');
      return;
    }
    return scheduleImage(img, src, eager);
  }, [src, eager]);
  return <img ref={imgRef} loading={loading} {...rest} />;
}

const HIGHLIGHT_ART_RE = /^\/api\/user\/highlights\/(live|pick)\/\d+\/\d+\.(webp|jpg)(?:\?v=\d+)?$/;
const POOL_ART_RE = /^\/api\/v1\/pool\/art\/\d+\/[0-9a-f]{32}$/;
const SAFE_INLINE_DATA_URL_RE = /^data:image\/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/;

function safeInlineImageUrl(raw?: unknown): string {
  return typeof raw === 'string' && SAFE_INLINE_DATA_URL_RE.test(raw) ? raw : '';
}

function isSafeRelativeMediaPath(raw: string): boolean {
  return raw.startsWith('/') && !raw.startsWith('//') && !/[\r\n\s\\]/.test(raw);
}

function isSameConfiguredServerUrl(raw: string, serverBase?: string): boolean {
  const base = typeof serverBase === 'string' ? serverBase.trim().replace(/\/+$/, '') : '';
  if (!base || !/^https?:\/\//i.test(base)) return false;
  if (!raw.startsWith(`${base}/`) || /[\r\n\s\\]/.test(raw)) return false;
  return !raw.slice(base.length).startsWith('/api/v1/pool/art/');
}

export function isReviewArtworkPath(path?: string | null): boolean {
  return typeof path === 'string' && POOL_ART_RE.test(path.trim());
}

/** 仅对本人私密资料图保留原始相对路径供灯箱与 ReviewArtwork 使用，其余路径沿用原媒体解析。 */
export function reviewArtworkUrl(path?: string | null): string {
  const clean = typeof path === 'string' ? path.trim() : '';
  if (!clean) return '';
  if (POOL_ART_RE.test(clean)) return clean;
  return transport.resolveMediaUrl(clean);
}

type Props = Omit<ImgHTMLAttributes<HTMLImageElement>, 'src'> & { url: string };

// An authenticated image is private even when another viewer shares the file.
// Web uses the existing HttpOnly cookie. The desktop bridge returns JSON in memory.
export function MemoryImage({ url, alt, className, ...props }: Props) {
  const { authUser, transportCfg, bossMode } = useApp();
  const scope = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const cleanUrl = typeof url === 'string' ? url.trim() : '';
  const highlight = HIGHLIGHT_ART_RE.test(cleanUrl);
  const poolArt = POOL_ART_RE.test(cleanUrl);
  const personal = highlight || poolArt;
  const inline = personal && transportCfg.mode === 'direct';
  const allowed = !bossMode && (!personal || Boolean(scope));
  const [failed, setFailed] = useState('');
  const [visible, setVisible] = useState(false);
  const target = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!inline || visible || !target.current) return;
    if (!window.IntersectionObserver) { setVisible(true); return; }
    const watcher = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) { setVisible(true); watcher.disconnect(); }
    }, { rootMargin: '200px' });
    watcher.observe(target.current);
    return () => watcher.disconnect();
  }, [inline, visible]);
  const { data } = useQuery({
    queryKey: ['private-picture', scope, cleanUrl],
    queryFn: ({ signal }) => transport.request<{ url: string }>(cleanUrl + (cleanUrl.includes('?') ? '&' : '?') + 'inline=true', { signal }),
    enabled: inline && allowed && visible, gcTime: 0, retry: false,
  });
  const inlineSrc = poolArt ? safeInlineImageUrl(data?.url) : (typeof data?.url === 'string' ? data.url : '');
  const src = !allowed || !cleanUrl ? '' : inline ? inlineSrc : transport.resolveMediaUrl(cleanUrl);
  if (!src || failed === src) return (
    <span ref={target} className={`${className ?? ''} inline-flex items-center justify-center text-[var(--text-dim)]`} aria-label={alt}>
      <Film aria-hidden className="h-5 w-5" />
    </span>
  );
  return <img {...props} alt={alt ?? ''} className={className} src={src} onError={() => setFailed(src)} />;
}

export type ReviewArtworkProps = Omit<ImgHTMLAttributes<HTMLImageElement>, 'src'> & {
  url: string;
  onUnavailable?: () => void;
};

/** 本人资料图加载组件：严格匹配相对路径，按登录身份隔离缓存，滚入加载并在不可用时回调。 */
export function ReviewArtwork({ url, alt, className, loading, onUnavailable, onError, ...props }: ReviewArtworkProps) {
  const { authUser, transportCfg, bossMode } = useApp();
  const scope = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const cleanUrl = typeof url === 'string' ? url.trim() : '';
  const isPoolArt = POOL_ART_RE.test(cleanUrl);
  const inline = isPoolArt && transportCfg.mode === 'direct';
  const allowed = !bossMode && (!isPoolArt || Boolean(scope));
  const eager = loading === 'eager';
  const sig = `${scope}|${cleanUrl}`;

  const [visible, setVisible] = useState(() => !isPoolArt || eager);
  const [failedSig, setFailedSig] = useState('');
  const targetRef = useRef<HTMLSpanElement>(null);
  const notifiedSigRef = useRef('');
  const onUnavailableRef = useRef(onUnavailable);
  onUnavailableRef.current = onUnavailable;

  useEffect(() => {
    setVisible(!isPoolArt || eager);
  }, [sig, isPoolArt, eager]);

  useEffect(() => {
    if (!isPoolArt || !allowed || visible || !targetRef.current) return;
    if (typeof window === 'undefined' || !window.IntersectionObserver) {
      setVisible(true);
      return;
    }
    const watcher = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        setVisible(true);
        watcher.disconnect();
      }
    }, { rootMargin: '400px' });
    watcher.observe(targetRef.current);
    return () => watcher.disconnect();
  }, [isPoolArt, allowed, visible, sig]);

  const { data, isError, isFetched } = useQuery({
    queryKey: ['private-picture', scope, cleanUrl],
    queryFn: ({ signal }) => transport.request<{ url: string }>(`${cleanUrl}?inline=true`, { signal }),
    enabled: inline && allowed && visible,
    staleTime: 5 * 60 * 1000,
    gcTime: 0,
    retry: false,
  });

  const inlineSrc = safeInlineImageUrl(data?.url);
  const trustedNonPoolSrc = !isPoolArt && cleanUrl
    ? isSafeRelativeMediaPath(cleanUrl)
      ? transport.resolveMediaUrl(cleanUrl)
      : isSameConfiguredServerUrl(cleanUrl, transportCfg.serverBase)
        ? cleanUrl
        : ''
    : '';

  const inlineUnavailable = inline && allowed && visible && (isError || (isFetched && !inlineSrc));
  const untrusted = !isPoolArt && !trustedNonPoolSrc;
  const unavailable = !bossMode && (untrusted || (isPoolArt && !scope) || inlineUnavailable || failedSig === sig);

  useEffect(() => {
    if (!unavailable) return;
    if (notifiedSigRef.current === sig) return;
    notifiedSigRef.current = sig;
    onUnavailableRef.current?.();
  }, [unavailable, sig]);

  if (bossMode || unavailable) return null;

  if (isPoolArt && (!visible || (inline && !inlineSrc))) {
    return <span ref={targetRef} className={`${className ?? ''} block`} aria-hidden="true" />;
  }

  const src = isPoolArt ? (inline ? inlineSrc : transport.resolveMediaUrl(cleanUrl)) : trustedNonPoolSrc;
  if (!src) return null;

  return (
    <QueuedImage
      {...props}
      alt={alt ?? ''}
      loading={loading}
      decoding="async"
      className={className}
      src={src}
      onError={(e) => {
        setFailedSig(sig);
        onError?.(e);
      }}
    />
  );
}
