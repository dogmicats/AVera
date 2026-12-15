import { transport } from '@/adapters/transport';
import type { FileCandidate } from '@/api/averaV1';

export const RADAR_SHELF_ROUTE = '/radar/shelf';
export const RADAR_SHELF_API_BASE = '/api/v1/radar/shelf';
export const RADAR_SHELF_DEFAULT_LIMIT = 30;
export const RADAR_SHELF_MAX_LIMIT = 60;
export const RADAR_SHELF_MAX_QUERY_LEN = 120;

// Keep the entry points aligned with server/domains/radar_shelf.py:number_key.
const SHELF_NUMBER = /^(?:[A-Z]{2,9}-\d{2,6}|\d{3}[A-Z]{2,6}-?\d{2,6}|FC2-PPV-\d{5,9}|(?:1PONDO|CARIB|PACO|10MUSUME)-\d{6}-\d{2,4}|\d{6}[-_]\d{2,4})$/;
const OTHER_CHANNEL = /^(?:WSC|BGM|CR|LEGACY|LOCAL|TEMP|WEST)-/;

export function isShelfNumber(raw: string): boolean {
  const number = raw.trim().toUpperCase().replace(/^([A-Z]{2,8})([0-9]{2,5})$/, '$1-$2');
  return SHELF_NUMBER.test(number) && !OTHER_CHANNEL.test(number);
}

export type RadarShelfSection = 'missing' | 'folded' | 'wanted' | 'owned';

export type RadarShelfRefreshStatus = 'empty' | 'offline' | 'ok' | 'partial' | 'arrived';

export interface RadarShelfCounts {
  missing: number;
  wanted: number;
  folded: number;
  owned: number;
}

export interface RadarShelfMatch {
  kind: string;
  target_value: string;
}

export interface RadarShelfItem {
  number: string;
  title: string;
  studio: string;
  series: string;
  director: string;
  release_date: string;
  cover: string;
  radar_key: string;
  runtime_sec: number;
  item_id: number;
  actors: string[];
  tags: string[];
  matches: RadarShelfMatch[];
  owned: boolean;
  wanted: boolean;
  folded: boolean;
  enriched: boolean;
}

export interface RadarShelfDetail extends RadarShelfItem {
  plot: string;
  original_title: string;
  publisher: string;
  stills: string[];
  sources: string[];
}

export interface RadarShelfListParams {
  section?: RadarShelfSection;
  q?: string;
  offset?: number;
  limit?: number;
}

export interface RadarShelfListResponse {
  items: RadarShelfItem[];
  counts: RadarShelfCounts;
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
}

export interface RadarShelfRefreshResponse {
  status: RadarShelfRefreshStatus;
  item: RadarShelfDetail | null;
}

export interface RadarShelfFilesResponse {
  target: string;
  items: FileCandidate[];
  more: boolean;
  assigned: FileCandidate[];
}

export interface RadarShelfAssignResponse {
  ok: true;
  item_id: number;
  old_item_id: number;
}

const VALID_SECTIONS = new Set<RadarShelfSection>(['missing', 'folded', 'wanted', 'owned']);

export function isRadarShelfSection(value: string | null | undefined): value is RadarShelfSection {
  return Boolean(value && VALID_SECTIONS.has(value as RadarShelfSection));
}

export function radarShelfItemRoute(number: string): string {
  return `${RADAR_SHELF_ROUTE}?number=${encodeURIComponent(number)}`;
}

export function radarShelfListPath(params: RadarShelfListParams = {}): string {
  const sp = new URLSearchParams();
  const section: RadarShelfSection = isRadarShelfSection(params.section) ? params.section : 'missing';
  sp.set('section', section);
  const q = (params.q || '').trim().slice(0, RADAR_SHELF_MAX_QUERY_LEN);
  if (q) sp.set('q', q);
  const offset = Math.max(0, Math.floor(Number(params.offset) || 0));
  if (offset > 0) sp.set('offset', String(offset));
  const rawLimit = Number(params.limit) || RADAR_SHELF_DEFAULT_LIMIT;
  const limit = Math.min(RADAR_SHELF_MAX_LIMIT, Math.max(1, Math.floor(rawLimit)));
  sp.set('limit', String(limit));
  return `${RADAR_SHELF_API_BASE}?${sp.toString()}`;
}

export function radarShelfDetailPath(number: string): string {
  return `${RADAR_SHELF_API_BASE}/${encodeURIComponent(number)}`;
}

export function radarShelfRefreshPath(number: string): string {
  return `${RADAR_SHELF_API_BASE}/${encodeURIComponent(number)}/refresh`;
}

export function radarShelfFilesPath(number: string, q?: string, offset?: number): string {
  const base = `${RADAR_SHELF_API_BASE}/${encodeURIComponent(number)}/files`;
  if (q === undefined && offset === undefined) return base;
  const sp = new URLSearchParams({ q: q || '', offset: String(Math.max(0, Math.floor(Number(offset) || 0))) });
  return `${base}?${sp.toString()}`;
}

export function resolveShelfImageUrl(url?: string | null): string {
  const trimmed = typeof url === 'string' ? url.trim() : '';
  if (!trimmed) return '';
  return transport.resolveMediaUrl(trimmed);
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asNumber(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((v): v is string => typeof v === 'string' && v.trim().length > 0);
}

function asMatches(value: unknown): RadarShelfMatch[] {
  if (!Array.isArray(value)) return [];
  const out: RadarShelfMatch[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== 'object') continue;
    const rec = entry as Record<string, unknown>;
    const kind = asString(rec.kind).trim();
    const target_value = asString(rec.target_value).trim();
    if (kind || target_value) {
      out.push({ kind, target_value });
    }
  }
  return out;
}

function normalizeShelfItem(raw: unknown): RadarShelfItem {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>;
  return {
    number: asString(r.number),
    title: asString(r.title),
    studio: asString(r.studio),
    series: asString(r.series),
    director: asString(r.director),
    release_date: asString(r.release_date),
    cover: asString(r.cover),
    radar_key: asString(r.radar_key),
    runtime_sec: asNumber(r.runtime_sec),
    item_id: asNumber(r.item_id),
    actors: asStringArray(r.actors),
    tags: asStringArray(r.tags),
    matches: asMatches(r.matches),
    owned: Boolean(r.owned),
    wanted: Boolean(r.wanted),
    folded: Boolean(r.folded),
    enriched: Boolean(r.enriched),
  };
}

function normalizeShelfDetail(raw: unknown): RadarShelfDetail {
  const base = normalizeShelfItem(raw);
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>;
  return {
    ...base,
    plot: asString(r.plot),
    original_title: asString(r.original_title),
    publisher: asString(r.publisher),
    stills: asStringArray(r.stills),
    sources: asStringArray(r.sources),
  };
}

export async function fetchRadarShelfList(params: RadarShelfListParams = {}): Promise<RadarShelfListResponse> {
  const raw = await transport.request<Record<string, unknown>>(radarShelfListPath(params));
  const rawItems = Array.isArray(raw?.items) ? raw.items : [];
  const rawCounts = (raw?.counts && typeof raw.counts === 'object' ? raw.counts : {}) as Record<string, unknown>;
  const items = rawItems.map(normalizeShelfItem);
  const offset = Math.max(0, Math.floor(Number(raw?.offset ?? params.offset) || 0));
  const limit = Math.min(
    RADAR_SHELF_MAX_LIMIT,
    Math.max(1, Math.floor(Number(raw?.limit ?? params.limit) || RADAR_SHELF_DEFAULT_LIMIT)),
  );
  const total = Math.max(0, Math.floor(Number(raw?.total ?? items.length) || 0));
  const has_more = typeof raw?.has_more === 'boolean' ? raw.has_more : offset + items.length < total;
  return {
    items,
    counts: {
      missing: Math.max(0, Math.floor(Number(rawCounts.missing) || 0)),
      wanted: Math.max(0, Math.floor(Number(rawCounts.wanted) || 0)),
      folded: Math.max(0, Math.floor(Number(rawCounts.folded) || 0)),
      owned: Math.max(0, Math.floor(Number(rawCounts.owned) || 0)),
    },
    total,
    offset,
    limit,
    has_more,
  };
}

export async function fetchRadarShelfDetail(number: string): Promise<RadarShelfDetail> {
  const raw = await transport.request<Record<string, unknown>>(radarShelfDetailPath(number));
  const payload = raw?.item && typeof raw.item === 'object' ? raw.item : raw;
  return normalizeShelfDetail(payload);
}

export async function refreshRadarShelfItem(number: string): Promise<RadarShelfRefreshResponse> {
  const raw = await transport.request<Record<string, unknown>>(radarShelfRefreshPath(number), {
    method: 'POST',
    body: '{}',
    timeoutMs: 60000,
  });
  const rawStatus = asString(raw?.status);
  const status: RadarShelfRefreshStatus =
    rawStatus === 'ok' || rawStatus === 'partial' || rawStatus === 'arrived' || rawStatus === 'offline' || rawStatus === 'empty'
      ? rawStatus
      : 'empty';
  const item = raw?.item && typeof raw.item === 'object' ? normalizeShelfDetail(raw.item) : null;
  return { status, item };
}

export function findRadarShelfFiles(number: string, q: string, offset: number): Promise<RadarShelfFilesResponse> {
  return transport.request<RadarShelfFilesResponse>(radarShelfFilesPath(number, q, offset));
}

export function assignRadarShelfFile(
  number: string,
  target: string,
  file: FileCandidate,
  undo: boolean,
): Promise<RadarShelfAssignResponse> {
  return transport.request<RadarShelfAssignResponse>(radarShelfFilesPath(number), {
    method: 'POST',
    body: JSON.stringify({ target, source_id: file.id, version: file.version, undo }),
  });
}
