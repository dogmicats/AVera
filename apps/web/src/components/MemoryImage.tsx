import { type ImgHTMLAttributes, useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Film } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';

type Props = Omit<ImgHTMLAttributes<HTMLImageElement>, 'src'> & { url: string };

// An authenticated image is private even when another viewer shares the file.
// Web uses the existing HttpOnly cookie. The desktop bridge returns JSON in memory.
export function MemoryImage({ url, alt, className, ...props }: Props) {
  const { authUser, transportCfg, bossMode } = useApp();
  const scope = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const personal = /^\/api\/user\/highlights\/(live|pick)\/\d+\/\d+\.(webp|jpg)(?:\?v=\d+)?$/.test(url);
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
    queryKey: ['private-picture', scope, url],
    queryFn: ({ signal }) => transport.request<{ url: string }>(url + (url.includes('?') ? '&' : '?') + 'inline=true', { signal }),
    enabled: inline && allowed && visible, gcTime: 0, retry: false,
  });
  const src = !allowed || !url ? '' : inline ? data?.url : transport.resolveMediaUrl(url);
  if (!src || failed === src) return (
    <span ref={target} className={`${className ?? ''} inline-flex items-center justify-center text-[var(--text-dim)]`} aria-label={alt}>
      <Film aria-hidden className="h-5 w-5" />
    </span>
  );
  return <img {...props} alt={alt ?? ''} className={className} src={src} onError={() => setFailed(src)} />;
}
