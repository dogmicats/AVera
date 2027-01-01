import { scheduleImage } from './imageQueue';

// Only the explicit retry of an exhausted public preview enters this path.
// The global image queue still owns the two slow-source slots, even while
// checking signed alternatives supplied by the user's configured server.
export async function retryRadarSources(
  urls: string[], resolve: (path: string) => string, signal: AbortSignal,
  recover: () => Promise<string[]>, failed: (path: string) => void,
): Promise<string | undefined> {
  if (signal.aborted) return;
  const candidates: Array<[string, string]> = [];
  const seen = new Set<string>();
  function append(paths: string[]) {
    for (const path of paths) {
      if (!/^\/api\/v1\/media\/proxy\?[^\s\\#]+$/.test(path)) continue;
      const src = resolve(path);
      if (!src || seen.has(src)) continue;
      seen.add(src);
      candidates.push([path, src]);
    }
  }
  append(urls);
  const stop = new AbortController();
  const cancel = () => stop.abort();
  signal.addEventListener('abort', cancel, { once: true });
  // A fresh server-side lookup may yield different signed art. Start it
  // alongside the probes; never postpone it until the last 404.
  const extras = Promise.resolve().then(() => stop.signal.aborted ? [] : recover())
    .then(paths => { if (!stop.signal.aborted) append(paths); })
    .catch(() => { /* The original signed images remain eligible. */ });
  function probe(src: string) {
    return new Promise<boolean>(done => {
      const node = new Image();
      let release: (() => void) | undefined;
      const abort = () => finish(false);
      function finish(ok: boolean) {
        node.onload = node.onerror = null;
        stop.signal.removeEventListener('abort', abort);
        release?.();
        done(ok);
      }
      node.onload = () => finish(node.naturalWidth > 0);
      node.onerror = abort;
      stop.signal.addEventListener('abort', abort, { once: true });
      release = scheduleImage(node, src, true);
    });
  }

  let index = 0;
  async function worker() {
    while (!stop.signal.aborted && index < candidates.length) {
      const [path, src] = candidates[index++];
      const ok = await probe(src);
      if (stop.signal.aborted) return;
      if (ok) {
        cancel();
        return path;
      }
      failed(path);
    }
  }
  try {
    for (const round of [0, 1]) {
      if (round) await extras;
      if (signal.aborted) return;
      const [first, second] = await Promise.all([worker(), worker()]);
      if (first || second) return first || second;
    }
  } finally {
    cancel();
    signal.removeEventListener('abort', cancel);
  }
}
