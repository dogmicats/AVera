import { http } from '@kit.NetworkKit';
import { image } from '@kit.ImageKit';
import { Store, AccountSession } from './Store';
import { pageSession, onPageSessionChange } from './PageCache';

// A gallery URL is an identity, not an access grant. Only the current app
// origin and the exact server-generated image route may receive credentials.
const PRIVATE_PREFIX: string = '/api/v1/gallery/images/';
const PRIVATE_PATH: RegExp = /^\/api\/v1\/gallery\/images\/[1-9][0-9]{0,15}\/[0-9a-f]{32}\?v=[0-9]{1,10}(?:&w=([1-9][0-9]{0,3}))?$/;
const MAX_REQUESTS: number = 4;
// A 36-person wall can supply three thumbnails each, plus the ten-item
// discovery strip. Only visible cells subscribe, even on expanded screens.
const MAX_IMAGES: number = 128;
const jobs: Set<GalleryJob> = new Set();
const pending: Map<string, GalleryJob> = new Map();
let fetching: number = 0;

export interface GalleryPreviewItem {
  id?: string;
  term?: string;
  name?: string;
  count?: number;
  cover?: string;
  covers?: string[];
  image?: string;
}

interface GalleryPhotoRef { url?: string; }
interface GallerySelection { groups?: string[][]; }
interface GalleryTheme {
  id?: string;
  name?: string;
  query?: GallerySelection;
  photos?: GalleryPhotoRef[];
}
interface GallerySection { cards?: GalleryTheme[]; }
interface GalleryBrowse {
  sections?: GallerySection[];
  terms?: GalleryPreviewItem[];
  cards?: GalleryPreviewItem[];
  groups?: GalleryPreviewItem[];
}

/** Terms are the search dictionary. Only the ordered wall carries selected
 * photos and the real single-term query. 'works' is not a photo count. */
export function galleryOutfitCards(raw: string): GalleryPreviewItem[] {
  const data = JSON.parse(raw) as GalleryBrowse;
  const terms: GalleryPreviewItem[] = Array.isArray(data.terms) ? data.terms : [];
  if (!Array.isArray(data.sections)) {
    const old: GalleryPreviewItem[] = terms.length > 0 ? terms :
      (Array.isArray(data.cards) && data.cards.length > 0 ? data.cards :
        (Array.isArray(data.groups) ? data.groups : []));
    return old.slice(0, 10);
  }
  const counts: Map<string, number> = new Map();
  for (const entry of terms) {
    if (entry && entry.id && typeof entry.count === 'number') { counts.set(entry.id, entry.count); }
  }
  const result: GalleryPreviewItem[] = [];
  for (const section of data.sections) {
    if (!section || !Array.isArray(section.cards)) { continue; }
    for (const card of section.cards) {
      if (!card || !card.query) { continue; }
      const groups = card.query.groups;
      if (!Array.isArray(groups) || groups.length !== 1 || !Array.isArray(groups[0]) ||
        groups[0].length !== 1 || typeof groups[0][0] !== 'string' || !groups[0][0]) { continue; }
      const term: string = groups[0][0];
      const photo = Array.isArray(card.photos) ? card.photos[0] : undefined;
      const item: GalleryPreviewItem = { id: card.id, term: term, name: card.name, count: counts.get(term),
        cover: photo && typeof photo.url === 'string' ? photo.url : '' };
      result.push(item);
      if (result.length === 10) { return result; }
    }
  }
  return result;
}

function baseUrl(): string {
  return Store.I.user.replace(/\/+$/, '');
}

export function isPrivateGallery(src: string): boolean {
  return src.indexOf(PRIVATE_PREFIX) >= 0;
}

function localPath(src: string): string {
  const base: string = baseUrl();
  if (!/^https?:\/\/[^\/@?#\s\\]+(?:\/[^?#\s\\]*)?$/.test(base) || /[\s\\#]/.test(src)) { return ''; }
  const rel: string = src.startsWith(base + '/') ? src.substring(base.length) : src;
  const m: RegExpMatchArray | null = rel.match(PRIVATE_PATH);
  return m !== null && (!m[1] || Number(m[1]) <= 1920) ? rel : '';
}

export function galleryPreview(raw: string, width: number): string {
  if (!raw) { return ''; }
  if (isPrivateGallery(raw)) {
    const rel: string = localPath(raw);
    if (!rel) { return ''; }
    const resize: boolean = rel.indexOf('&w=') < 0 && width > 0 && width <= 1920;
    return baseUrl() + rel + (resize ? '&w=' + Math.floor(width) : '');
  }
  const rel: string = raw.startsWith(baseUrl() + '/') ? raw.substring(baseUrl().length) : raw;
  if (rel.startsWith('/img?') && !/[?&]w=/.test(rel) && width > 0) {
    return Store.I.img(raw + (raw.endsWith('?') ? '' : '&') + 'w=' + width);
  }
  return Store.I.img(raw);
}

type Deliver = (map: image.PixelMap | undefined) => void;

class GalleryJob {
  readonly owner: AccountSession = Store.I.captureSession();
  readonly session: string = pageSession();
  readonly base: string = baseUrl();
  readonly listeners: Set<Deliver> = new Set();
  readonly path: string;
  request?: http.HttpRequest;
  picture?: image.PixelMap;
  started: boolean = false;
  busy: boolean = false;

  constructor(path: string) {
    this.path = path;
  }

  current(): boolean {
    return jobs.has(this) && this.session === pageSession() &&
      Store.I.isSessionCurrent(this.owner) && Store.I.ready && baseUrl() === this.base && Store.I.token.length > 0;
  }

  publish(map: image.PixelMap | undefined): void {
    this.listeners.forEach((deliver: Deliver) => {
      try { deliver(map); } catch (_ignored) { /* view detached */ }
    });
  }

  releaseSlot(): void {
    if (this.busy) {
      this.busy = false;
      fetching--;
    }
  }

  dispose(): void {
    jobs.delete(this);
    if (pending.get(this.path) === this) { pending.delete(this.path); }
    this.listeners.clear();
    const request = this.request;
    this.request = undefined;
    if (request !== undefined) {
      try { request.destroy(); } catch (_err) { /* already stopped */ }
      // Native cancellation may suppress the final callback.
      this.releaseSlot();
    }
    if (this.picture !== undefined) {
      this.picture.release().catch(() => {});
      this.picture = undefined;
    }
  }

  async fetch(): Promise<void> {
    let source: image.ImageSource | undefined = undefined;
    try {
      if (!this.current()) { return; }
      const req: http.HttpRequest = http.createHttp();
      this.request = req;
      const headers: Record<string, string> = {};
      headers['Authorization'] = `Bearer ${Store.I.token}`;
      const response = await req.request(this.base + this.path, {
        method: http.RequestMethod.GET, header: headers, maxRedirects: 0, usingCache: false,
        connectTimeout: 8000, readTimeout: 25000, maxLimit: 5 * 1024 * 1024,
        expectDataType: http.HttpDataType.ARRAY_BUFFER
      });
      if (!this.current() || response.responseCode !== 200 || !(response.result instanceof ArrayBuffer)) { return; }
      this.request = undefined;
      req.destroy();
      source = image.createImageSource(response.result as ArrayBuffer);
      const info: image.ImageInfo = await source.getImageInfo();
      if (!this.current() || info.size.width < 1 || info.size.height < 1) { return; }
      const scale: number = Math.min(1, 960 / Math.max(info.size.width, info.size.height));
      const map: image.PixelMap = await source.createPixelMap({
        desiredSize: { width: Math.max(1, Math.round(info.size.width * scale)),
          height: Math.max(1, Math.round(info.size.height * scale)) }
      });
      if (!this.current()) { map.release().catch(() => {}); return; }
      this.picture = map;
    } catch (_err) {
      // A denied or broken image never falls back to a public request.
    } finally {
      if (source !== undefined) { source.release().catch(() => {}); }
      const request = this.request;
      this.request = undefined;
      if (request !== undefined) {
        try { request.destroy(); } catch (_err) { /* already stopped */ }
      }
      // Only join live transfers. A later appearance must revalidate access.
      if (pending.get(this.path) === this) { pending.delete(this.path); }
      if (this.current()) { this.publish(this.picture); }
      if (this.picture === undefined) { this.dispose(); }
    }
  }
}

function pump(): void {
  jobs.forEach((job: GalleryJob) => {
    if (job.started || fetching >= MAX_REQUESTS) { return; }
    job.started = true;
    job.busy = true;
    fetching++;
    job.fetch().finally(() => {
      job.releaseSlot();
      pump();
    });
  });
}

// Visible components own these references. No completed-entry TTL and no
// disk write. A switch invalidates even images that are already displayed.
onPageSessionChange(() => {
  jobs.forEach((job: GalleryJob) => {
    job.publish(undefined);
    job.dispose();
  });
});

export class GalleryRequest {
  private job?: GalleryJob;
  private deliver?: Deliver;

  start(src: string, publish: Deliver): void {
    this.cancel();
    const path: string = localPath(src);
    if (!path || !Store.I.ready || !Store.I.token) { publish(undefined); return; }
    let job = pending.get(path);
    if (job !== undefined && !job.current()) {
      job.dispose();
      job = undefined;
    }
    if (job === undefined) {
      if (jobs.size >= MAX_IMAGES) { publish(undefined); return; }
      job = new GalleryJob(path);
      jobs.add(job);
      pending.set(path, job);
    }
    this.job = job;
    const deliver: Deliver = (map: image.PixelMap | undefined) => { publish(map); };
    this.deliver = deliver;
    job.listeners.add(deliver);
    pump();
  }

  cancel(): void {
    const job = this.job;
    if (job !== undefined && this.deliver !== undefined) {
      job.listeners.delete(this.deliver);
      if (job.listeners.size === 0) { job.dispose(); pump(); }
    }
    this.job = undefined;
    this.deliver = undefined;
  }
}
