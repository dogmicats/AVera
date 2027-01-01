// An image wall must not fill the HTTP/1.1 per-origin connection pool.
// Keep native caching/decoding, signed URLs, and the original load/error events.
type Slot = {
  node: HTMLImageElement;
  src: string;
  proxy: boolean;
  eager: boolean;
  ready: boolean;
  started: boolean;
  release: () => void;
};
const waiting = new Map<HTMLImageElement, Slot>();
let active = 0;
let proxies = 0;
let queued = false;
let observer: IntersectionObserver | undefined;

function requestDrain() {
  if (queued) return;
  queued = true;
  queueMicrotask(() => {
    queued = false;
    // Eager previews take precedence over the scroll margin.
    for (const priority of [true, false]) {
      for (const [node, item] of waiting) {
        if (active >= 4) return;
        if (item.eager !== priority || !item.ready || (item.proxy && proxies >= 2)) continue;
        waiting.delete(node);
        observer?.unobserve(node);
        item.started = true;
        active++;
        if (item.proxy) proxies++;
        node.addEventListener('load', item.release);
        node.addEventListener('error', item.release);
        node.src = item.src;
      }
    }
  });
}

export function scheduleImage(node: HTMLImageElement, src: string, eager: boolean): () => void {
  const native = () => {
    node.src = src;
    return () => node.removeAttribute('src');
  };
  if (typeof window === 'undefined' || typeof IntersectionObserver === 'undefined') return native();
  let url: URL;
  try { url = new URL(src, window.location.href); } catch { return native(); }
  if (!/^https?:$/.test(url.protocol) || url.origin !== window.location.origin) return native();
  // Chapter art can run an on-demand frame extraction or fall back to a remote
  // still. Share the slow-source limit instead of blocking ordinary posters.
  const slow = url.pathname === '/api/v1/media/proxy' || /^\/api\/user\/chapters\/\d+\/(?:thumb|frame)\//.test(url.pathname);
  const item: Slot = { node, src, proxy: slow, eager, ready: eager,
    started: false, release: () => {
      if (!item.started) return;
      item.started = false;
      node.removeEventListener('load', item.release);
      node.removeEventListener('error', item.release);
      active--;
      if (item.proxy) proxies--;
      requestDrain();
    } };
  waiting.set(node, item);
  if (!eager) {
    observer ??= new IntersectionObserver(entries => {
      for (const entry of entries) {
        const slot = waiting.get(entry.target as HTMLImageElement);
        if (slot && !slot.eager) slot.ready = entry.isIntersecting;
      }
      requestDrain();
    }, { rootMargin: '400px' });
    observer.observe(node);
  } else requestDrain();
  return () => {
    waiting.delete(node);
    observer?.unobserve(node);
    item.release();
    node.removeAttribute('src');
  };
}
