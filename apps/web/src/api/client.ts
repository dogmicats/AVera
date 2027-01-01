import { transport } from '@/adapters/transport';
import type {
  ActorDetail,
  ActorItem,
  AiConfigData,
  AnalyzedFilmItem,
  AnnotationFileGroup,
  AnnotationItem,
  AnnotationsBundle,
  BrowseResult,
  CalendarDay,
  ChaptersPayload,
  ClientConfig,
  CollectionItem,
  FacetItem,
  HighlightsPayload,
  HomeData,
  ItemDetail,
  LlmUsageResp,
  MediaItem,
  MetaOverrideFields,
  PlotTagItem,
  PlotTagMediaResp,
  PreviewMeta,
  RadarResponse,
  SearchAliasItem,
  ShortsItem,
  SmartSearchResponse,
  StatsOverview,
  StillItem,
  StorageReport,
  StoryScriptResp,
  ChapterVoice,
  VoiceChoice,
  StreamItem,
  SubtitleAutoTask,
  SubtitleItem,
  SubtitleSearchResult,
  TasteResponse,
  TierData,
  VisualChannel,
  WardrobeStill,
  WardrobeTag,
} from '@/types/amane';
import {
  DEMO_ACTORS,
  DEMO_AI_CONFIG,
  DEMO_COLLECTIONS,
  DEMO_FACETS,
  DEMO_HOME,
  DEMO_ITEMS,
  DEMO_LLM_USAGE,
  DEMO_PLOT_TAGS,
  DEMO_RADAR,
  DEMO_SHORTS,
  DEMO_STATS,
  DEMO_STILLS,
  DEMO_STORAGE,
  DEMO_TASTE,
  DEMO_VISUAL_CHANNELS,
  DEMO_WARDROBE,
  getDemoActorDetail,
  getDemoCalendar,
  getDemoChapters,
  getDemoDetail,
  getDemoHighlights,
  getDemoSmartSearch,
  getDemoStory,
} from './demoData';

const demo = () => transport.isDemoMode();

export async function fetchClientConfig(): Promise<ClientConfig> {
  if (demo()) {
    return {
      version: '3.0.0-preview',
      image_token: '',
      playback_source: 'nas.local',
      libraries: DEMO_HOME.libraries,
    };
  }
  const cfg = await transport.request<ClientConfig>('/api/user/config');
  transport.applyClientConfig(cfg);
  return cfg;
}

export interface HeroPoolFilter {
  plib?: number[];
  pstate?: '' | 'unwatched' | 'watched' | 'fav' | 'rated';
  pyear_from?: number;
  pyear_to?: number;
  ptag?: string;
  pactor?: string;
  pmin_score?: number;
}

export type HomeStage = 'first';

export interface FetchHomeOptions {
  stage?: HomeStage;
  signal?: AbortSignal;
}

export type HomeResponseData = HomeData & {
  partial?: boolean;
};

export async function fetchHome(
  fresh = false,
  pool?: HeroPoolFilter,
  dailyBatch = 0,
  dailyMode: HomeData['daily_mode'] = 'all',
  options?: FetchHomeOptions,
): Promise<HomeResponseData> {
  if (demo()) return DEMO_HOME;
  const sp = new URLSearchParams();
  if (fresh) sp.set('fresh', '1');
  if (options?.stage === 'first') sp.set('stage', 'first');
  if (dailyBatch > 0) sp.set('daily_batch', String(dailyBatch));
  if (dailyMode && dailyMode !== 'all') sp.set('daily_mode', dailyMode);
  if (pool?.plib?.length) sp.set('plib', pool.plib.join(','));
  if (pool?.pstate) sp.set('pstate', pool.pstate);
  if (pool?.pyear_from) sp.set('pyear_from', String(pool.pyear_from));
  if (pool?.pyear_to) sp.set('pyear_to', String(pool.pyear_to));
  if (pool?.ptag?.trim()) sp.set('ptag', pool.ptag.trim());
  if (pool?.pactor?.trim()) sp.set('pactor', pool.pactor.trim());
  if (pool?.pmin_score && pool.pmin_score > 0) sp.set('pmin_score', String(pool.pmin_score));
  const qs = sp.toString();
  const raw = await transport.request<Record<string, unknown>>(
    `/api/user/home${qs ? `?${qs}` : ''}`,
    options?.signal ? { signal: options.signal } : undefined,
  );
  const cont = (raw.continue ?? raw.continue_watching ?? []) as MediaItem[];
  const rec = (raw.recommend ?? raw.daily ?? []) as MediaItem[];
  const hero = (raw.hero ?? []) as MediaItem[];
  const banners = (raw.banners ?? []) as MediaItem[];
  const mapRows = (rawList: Array<Record<string, unknown>>) =>
    rawList.map((r, idx) => ({
      kind: String(r.kind || 'library'),
      id: String(r.id || r.group_key || r.content_type || r.library_key || r.library_id || `row-${idx}`),
      title: String(r.title || r.name || '片库'),
      library_id: typeof r.library_id === 'number' ? r.library_id : undefined,
      content_type: typeof r.content_type === 'string' ? r.content_type : undefined,
      group_key: typeof r.group_key === 'string' ? r.group_key : undefined,
      count: typeof r.count === 'number' ? r.count : undefined,
      items: (Array.isArray(r.items) ? r.items : []) as MediaItem[],
    }));
  const rawRows = (raw.rows ?? []) as Array<Record<string, unknown>>;
  const rows = mapRows(rawRows);
  const rawCatRows = (raw.category_rows ?? []) as Array<Record<string, unknown>>;
  const categoryRows = mapRows(rawCatRows);
  const libraries = (Array.isArray(raw.libraries) ? raw.libraries : []) as HomeData['libraries'];
  const contentCategories = (
    Array.isArray(raw.content_categories) ? raw.content_categories : []
  ) as HomeData['content_categories'];
  return {
    hero,
    continue: cont,
    recommend: rec,
    daily_decks: (Array.isArray(raw.daily_decks) ? raw.daily_decks : []) as HomeData['daily_decks'],
    daily_mode: (typeof raw.daily_mode === 'string' ? raw.daily_mode : dailyMode || 'all') as HomeData['daily_mode'],
    banners,
    rows,
    category_rows: categoryRows,
    libraries,
    content_categories: contentCategories,
    latest: Array.isArray(raw.latest) ? raw.latest : [],
    is_empty_setup: raw.is_empty_setup === true,
    generated_at: String(raw.generated_at || ''),
    home_date: typeof raw.home_date === 'string' ? raw.home_date : undefined,
    ...(raw.partial === true ? { partial: true } : {}),
  };
}

export interface BrowseQueryParams {
  contentType?: string;
  seriesCollapse?: boolean;
  unfiled?: boolean;
  episodeGroup?: string;
  prefixExact?: boolean;
  groupKey?: string;
  actorIds?: number[];
  limit?: number;
  offset?: number;
  q?: string;
  qmode?: 'and' | 'or';
  sort?: string;
  order?: 'asc' | 'desc';
  randomSeed?: string;
  libraryIds?: number[];
  marks?: string[];
  minRating?: number;
  minScore?: number;
  yearFrom?: string;
  yearTo?: string;
  prefix?: string;
  studio?: string;
  series?: string;
  director?: string;
  tagNames?: string[];
  state?: '' | 'unwatched' | 'unfinished' | 'watched' | 'fav' | 'rated';
  collectionId?: number;
  watchLater?: boolean;
  multiVersion?: boolean;
  onlineOnly?: boolean;
  facetKind?: string;
  facetName?: string;
  castAgeMin?: number;
  castAgeMax?: number;
  castAgeGender?: 'female' | 'male';
  femaleN?: number[];
  femaleMin?: number;
  maleN?: number[];
  maleMin?: number;
  excludeDirector?: string;
  excludeActorIds?: number[];
  excludeTagNames?: string[];
  stock?: '' | 'all' | 'owned' | 'missing' | 'online' | 'offline' | 'local' | 'no_local' | 'remote' | 'strm' | 'mixed';
  sub?: '' | 'zh' | 'any' | 'none';
  durationBucket?: '' | 'short' | 'medium' | 'feature' | 'long' | 'epic' | 'under_30m' | '30_90m' | '90_150m' | 'over_150m';
  visualTerms?: string[];
  visualMode?: 'and' | 'or';
  excludeVisualTerms?: string[];
  plotTags?: string[];
  plotMode?: 'and' | 'or';
  excludePlotTags?: string[];
  hasStory?: boolean;
  hasChapters?: boolean;
  hasVisual?: boolean;
  satisfied?: boolean;
  minSatisfaction?: number;
  hasPicks?: boolean;
  excludeStudio?: string;
  excludeSeries?: string;
  myRatingNone?: boolean;
  singleVersion?: boolean;
  criteria?: Record<string, string>;
}

/** 严格对齐 amane-user/core/filters.py 与各扩展 browse_where 钩子的真实参数名 */
export async function fetchBrowse(params: BrowseQueryParams, options?: { signal?: AbortSignal }): Promise<BrowseResult> {
  if (demo()) {
    let list = [...DEMO_ITEMS];
    if (params.q?.trim()) {
      const kw = params.q.trim().toLowerCase();
      list = list.filter(
        (m) =>
          m.number.toLowerCase().includes(kw) ||
          m.title.toLowerCase().includes(kw) ||
          (m.tags || []).some((t) => t.toLowerCase().includes(kw)) ||
          (m.actors || []).some((a) => a.toLowerCase().includes(kw)) ||
          (m.studio || '').toLowerCase().includes(kw) ||
          (m.series || '').toLowerCase().includes(kw),
      );
    }
    if (params.facetName) {
      const fn = params.facetName.toLowerCase();
      list = list.filter(
        (m) =>
          (m.tags || []).some((t) => t.toLowerCase() === fn) ||
          (m.studio || '').toLowerCase() === fn ||
          (m.series || '').toLowerCase() === fn ||
          (m.actors || []).some((a) => a.toLowerCase().includes(fn)),
      );
    }
    if (params.minRating && params.minRating > 0) {
      list = list.filter((m) => (m.my_rating || 0) >= params.minRating!);
    }
    if (params.marks && params.marks.length > 0) {
      list = list.filter((m) => params.marks!.every((mk) => (m.marks || []).includes(mk)));
    }
    if (params.watchLater) list = list.filter((m) => m.watch_later);
    if (params.multiVersion) list = list.filter((m) => (m.versions || 1) >= 2);
    if (params.sort === 'score') {
      list.sort((a, b) => ((b.score || 0) - (a.score || 0)) * (params.order === 'asc' ? -1 : 1));
    } else if (params.sort === 'release') {
      list.sort((a, b) => (b.release || '').localeCompare(a.release || '') * (params.order === 'asc' ? -1 : 1));
    }
    return { items: list, total: list.length, offset: params.offset || 0, limit: params.limit || 48 };
  }

  return transport.request<BrowseResult>(`/api/user/browse?${browseParams(params)}`, { signal: options?.signal });
}

export function browseParams(params: BrowseQueryParams): URLSearchParams {
  const sp = new URLSearchParams();
  sp.set('limit', String(params.limit ?? 48));
  sp.set('offset', String(params.offset ?? 0));
  for (const [key, value] of Object.entries(params.criteria ?? {})) {
    if (value && /^(stock|has_metadata|has_cover|has_stills|has_plot|has_cast|has_tags|has_episode|has_trailer|orientation|duration_bucket|sub|non_standard|file_(?:(?:min|max)_(?:bytes|seconds)|(?:size|duration)_known))$/.test(key)) sp.set(key, value);
  }
  if (params.q?.trim()) sp.set('q', params.q.trim());
  if (params.qmode && params.qmode !== 'and') sp.set('qmode', params.qmode);
  if (params.contentType) sp.set('content_type', params.contentType);
  if (params.prefixExact) sp.set('prefix_exact', '1');
  if (params.episodeGroup) sp.set('episode_group_key', params.episodeGroup);
  if (params.unfiled) sp.set('unfiled', '1');
  if (params.seriesCollapse) sp.set('series_collapse', '1');
  if (params.groupKey?.trim()) sp.set('group_key', params.groupKey.trim());
  if (params.sort) sp.set('sort', params.sort);
  if (params.order) sp.set('order', params.order);
  if (params.randomSeed?.trim()) sp.set('random_seed', params.randomSeed.trim());

  // core/filters.py: 单库 library_id，多库 AND 为 libs=1,2
  if (params.libraryIds && params.libraryIds.length === 1) {
    sp.set('library_id', String(params.libraryIds[0]));
  } else if (params.libraryIds && params.libraryIds.length > 1) {
    sp.set('libs', params.libraryIds.join(','));
  }

  // Use server-computed marks. The legacy ctype filter conflicts with content channels.
  if (params.marks && params.marks.length > 0) {
    sp.set('marks', params.marks.join(','));
  }

  // ratings 扩展钩子: myrating=4|5
  if (params.minRating && params.minRating > 0) sp.set('myrating', String(params.minRating));
  else if (params.myRatingNone) sp.set('myrating', 'none');
  if (params.singleVersion) sp.set('multi', '0');
  if (params.excludeDirector?.trim()) sp.set('exclude_director', params.excludeDirector.trim());
  if (params.excludeStudio?.trim()) sp.set('exclude_studio', params.excludeStudio.trim());
  if (params.excludeSeries?.trim()) sp.set('exclude_series', params.excludeSeries.trim());
  if (params.excludeActorIds && params.excludeActorIds.length > 0) sp.set('exclude_actor_id', params.excludeActorIds.join(','));
  if (params.excludeTagNames && params.excludeTagNames.length > 0) sp.set('exclude_tag_names', params.excludeTagNames.join(','));
  if (params.stock && params.stock !== 'all') sp.set('stock', params.stock);
  if (params.sub) sp.set('sub', params.sub);
  if (params.durationBucket) sp.set('duration_bucket', params.durationBucket);
  if (params.visualTerms && params.visualTerms.length > 0) {
    sp.set('visual_terms', params.visualTerms.join(','));
    if (params.visualMode && params.visualMode !== 'and') sp.set('visual_mode', params.visualMode);
  }
  if (params.excludeVisualTerms && params.excludeVisualTerms.length > 0) {
    sp.set('exclude_visual_terms', params.excludeVisualTerms.join(','));
  }
  if (params.plotTags && params.plotTags.length > 0) {
    sp.set('plot_tags', params.plotTags.join(','));
    if (params.plotMode && params.plotMode !== 'and') sp.set('plot_mode', params.plotMode);
  }
  if (params.excludePlotTags && params.excludePlotTags.length > 0) {
    sp.set('exclude_plot_tags', params.excludePlotTags.join(','));
  }
  if (params.hasStory) sp.set('has_story', '1');
  if (params.hasChapters) sp.set('has_chapters', '1');
  if (params.hasVisual) sp.set('has_visual', '1');
  if (params.minSatisfaction && params.minSatisfaction > 0) sp.set('min_satisfaction', String(params.minSatisfaction));
  else if (params.satisfied) sp.set('satisfied', '1');
  if (params.hasPicks) sp.set('has_picks', '1');
  if (params.minScore && params.minScore > 0) sp.set('min_score', String(params.minScore));
  if (params.yearFrom) sp.set('year_from', params.yearFrom);
  if (params.yearTo) sp.set('year_to', params.yearTo);
  if (params.prefix?.trim()) sp.set('prefix', params.prefix.trim().toUpperCase());
  if (params.studio?.trim()) sp.set('studio', params.studio.trim());
  if (params.series?.trim()) sp.set('series', params.series.trim());
  if (params.director?.trim()) sp.set('director', params.director.trim());
  if (params.tagNames && params.tagNames.length > 0) sp.set('tag_names', params.tagNames.join(','));
  if (params.actorIds && params.actorIds.length > 0) sp.set('actor_id', params.actorIds.join(','));
  if (params.state) sp.set('state', params.state);
  // collections 扩展钩子: collection=<id>
  if (params.collectionId && params.collectionId > 0) sp.set('collection', String(params.collectionId));
  // watch_later 扩展钩子: watchlater=1
  if (params.watchLater) sp.set('watchlater', '1');
  if (params.multiVersion) sp.set('multi', '1');
  if (params.onlineOnly) sp.set('online_only', '1');
  if (params.facetKind && params.facetName) {
    sp.set('facet_kind', params.facetKind);
    sp.set('facet_name', params.facetName);
  }
  if (params.castAgeMin) sp.set('cast_age_min', String(params.castAgeMin));
  if (params.castAgeMax) sp.set('cast_age_max', String(params.castAgeMax));
  if (params.castAgeGender) sp.set('cast_age_gender', params.castAgeGender);
  if (params.femaleN && params.femaleN.length > 0) sp.set('female_n', params.femaleN.join(','));
  if (params.femaleMin && params.femaleMin > 0) sp.set('female_min', String(params.femaleMin));
  if (params.maleN && params.maleN.length > 0) sp.set('male_n', params.maleN.join(','));
  if (params.maleMin && params.maleMin > 0) sp.set('male_min', String(params.maleMin));

  return sp;
}

export interface CastFindParams {
  actorIds?: number[];
  femaleN?: number[];
  maleN?: number[];
  limit?: number;
  offset?: number;
}

export async function fetchCastFind(params: CastFindParams): Promise<BrowseResult> {
  if (demo()) {
    let list = [...DEMO_ITEMS];
    if (params.femaleN?.includes(2)) {
      list = list.filter((m) => (m.actors?.length || 1) >= 2);
    }
    return { items: list, total: list.length, offset: 0, limit: 48 };
  }
  const sp = new URLSearchParams();
  sp.set('limit', String(params.limit ?? 48));
  sp.set('offset', String(params.offset ?? 0));
  for (const aid of params.actorIds ?? []) sp.append('actor_id', String(aid));
  if (params.femaleN?.length) sp.set('female_n', params.femaleN.join(','));
  if (params.maleN?.length) sp.set('male_n', params.maleN.join(','));
  return transport.request<BrowseResult>(`/api/user/cast/find?${sp.toString()}`);
}

export async function fetchItemDetail(id: number, signal?: AbortSignal): Promise<ItemDetail> {
  if (demo()) return getDemoDetail(id);
  return transport.request<ItemDetail>(`/api/user/item/${id}`, signal ? { signal } : undefined);
}

export async function fetchItemSimilar(id: number): Promise<MediaItem[]> {
  if (demo()) return DEMO_ITEMS.filter((i) => i.id !== id).slice(0, 6);
  const res = await transport.request<{ items?: MediaItem[] }>(`/api/user/item/${id}/similar`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchItemStreams(id: number): Promise<StreamItem[]> {
  if (demo()) {
    return getDemoDetail(id).files.map((f) => ({
      key: `f${f.id}`,
      file_id: f.id,
      name: f.path.split('/').pop() || `${id}.mp4`,
      size: f.size,
      duration: f.duration,
      definition: f.definition,
      has_subtitle: f.has_external_subtitle,
      library: f.library_id === 2 ? '本地 4K' : '云端库',
      content_type: f.path.endsWith('.mkv') ? 'video/x-matroska' : 'video/mp4',
      available: f.path.endsWith('.mp4'),
      detail: f.mosaic,
    }));
  }
  const source = encodeURIComponent(transport.getRuntimeMeta().playbackSource || 'nas.local');
  const res = await transport.request<{ items?: StreamItem[] }>(`/api/user/streams/${source}/${id}`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function toggleFavorite(id: number, nextOn: boolean): Promise<void> {
  if (demo()) return;
  if (nextOn) {
    await transport.request(`/api/user/favorites/${id}`, { method: 'PUT', body: '{}' });
  } else {
    await transport.request(`/api/user/favorites/${id}`, { method: 'DELETE' });
  }
}

export async function toggleWatchLater(id: number, nextOn: boolean): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/watch_later/${id}`, {
    method: nextOn ? 'POST' : 'DELETE',
    body: nextOn ? '{}' : undefined,
  });
}

/** 对齐 ratings/server_ext.py: PUT /api/user/ratings/{id} body = { score } */
export async function setMyRating(id: number, score: number, previousScore?: number): Promise<void> {
  if (demo()) return;
  if (score <= 0) {
    const baseline = previousScore == null ? '' : `?previous_score=${previousScore}`;
    await transport.request(`/api/user/ratings/${id}${baseline}`, { method: 'DELETE' });
  } else {
    await transport.request(`/api/user/ratings/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ score, previous_score: previousScore }),
    });
  }
}

export interface ReportHistoryOptions {
  fileKey?: string;
  keepalive?: boolean;
  clientTsMs?: number;
}

export async function reportHistory(
  metadataId: number,
  position: number,
  duration: number,
  finished = false,
  options?: ReportHistoryOptions,
): Promise<boolean> {
  if (demo()) return false;
  const nowMs =
    typeof options?.clientTsMs === 'number' && Number.isFinite(options.clientTsMs)
      ? Math.floor(options.clientTsMs)
      : Date.now();
  const now = new Date(nowMs);
  const localDate = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  const safePosition = Number.isFinite(position) ? Math.max(0, Math.floor(position)) : 0;
  const safeDuration = Number.isFinite(duration) ? Math.max(0, Math.floor(duration)) : 0;
  const fileKey = options?.fileKey?.trim();
  const payload: Record<string, unknown> = {
    metadata_id: metadataId,
    position: safePosition,
    duration: safeDuration,
    finished,
    client_ts: Math.floor(nowMs / 1000),
    client_ts_ms: nowMs,
    local_date: localDate,
    local_hour: now.getHours(),
  };
  if (fileKey) {
    payload.file_key = fileKey;
  }
  try {
    await transport.request('/api/user/history', {
      method: 'POST',
      body: JSON.stringify(payload),
      ...(options?.keepalive ? { keepalive: true } : {}),
    });
    return true;
  } catch {
    // Progress reporting must never interrupt playback.
    return false;
  }
}

export async function postItemComment(id: number, body: string, clientId?: string): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/item/${id}/comment`, {
    method: 'POST',
    body: JSON.stringify({ body, client_id: clientId }),
  });
}

export async function updateItemComment(itemId: number, commentId: number, body: string, previousBody?: string): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/item/${itemId}/comment/${commentId}`, {
    method: 'PUT',
    body: JSON.stringify({ body, previous_body: previousBody }),
  });
}

export async function deleteItemComment(itemId: number, commentId: number, previousBody?: string): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/item/${itemId}/comment/${commentId}`, {
    method: 'DELETE',
    body: previousBody == null ? undefined : JSON.stringify({ previous_body: previousBody }),
  });
}

export async function deleteHighlightSnap(itemId: number, ms: number, sourceId?: number): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/highlights/${itemId}/snap/${Math.floor(ms)}${sourceId ? `?source_id=${sourceId}` : ""}`, {
    method: 'DELETE',
  });
}

export async function fetchStreamChoice(itemId: number): Promise<string> {
  if (demo()) return '';
  try {
    const res = await transport.request<{
      file_key?: string;
      key?: string;
      data?: { file_key?: string; key?: string };
    }>(`/api/user/stream-choice?item_id=${itemId}`);
    return String(res.file_key ?? res.key ?? res.data?.file_key ?? res.data?.key ?? '');
  } catch {
    return '';
  }
}

export async function saveStreamChoice(itemId: number, key: string): Promise<void> {
  if (demo() || !key) return;
  try {
    await transport.request('/api/user/stream-choice', {
      method: 'PUT',
      body: JSON.stringify({ item_id: itemId, file_key: key, key }),
    });
  } catch {
    // non-fatal
  }
}

export interface CompatCastLinkData {
  mid: number;
  number: string;
  title: string;
  source: string;
  key: string;
  token: string;
  expires_at: string;
  url: string;
  cover_url: string;
  subtitles_url: string;
  hint?: string;
}

export async function createCompatCastLink(
  mid: number,
  key = '',
  hours = 12,
  regenerate = false,
): Promise<CompatCastLinkData> {
  const res = await transport.request<{ ok?: boolean; data?: CompatCastLinkData }>('/api/user/cast/link', {
    method: 'POST',
    body: JSON.stringify({ mid, key, hours, regenerate }),
  });
  if (!res.data) throw new Error('未能生成投屏直链');
  return res.data;
}

function normalizeAnnotation(raw: Record<string, unknown>, fallbackMetaId = 0): AnnotationItem {
  const rawMs = typeof raw.t_ms === 'number' ? raw.t_ms : Number(raw.t_ms);
  const rawSec = typeof raw.time_sec === 'number' ? raw.time_sec : Number(raw.time_sec);
  const tMs = Number.isFinite(rawMs) ? rawMs : Number.isFinite(rawSec) ? Math.round(rawSec * 1000) : 0;
  const timeSec = Number.isFinite(rawSec) ? rawSec : Math.round((tMs / 1000) * 1000) / 1000;
  const text = String(raw.text ?? raw.body ?? '');
  const fk = String(raw.file_key ?? '');
  const rawStatus = String(raw.version_status ?? '');
  const versionStatus: AnnotationItem['version_status'] =
    rawStatus === 'matched' || rawStatus === 'unassigned' || rawStatus === 'unmatched'
      ? rawStatus
      : fk
        ? 'matched'
        : 'unassigned';
  return {
    id: Number(raw.id || 0),
    metadata_id: Number(raw.metadata_id || raw.item_id || fallbackMetaId || 0),
    canonical_key: raw.canonical_key ? String(raw.canonical_key) : undefined,
    file_key: fk,
    legacy_file_key: raw.legacy_file_key ? String(raw.legacy_file_key) : '',
    file_label: raw.file_label ? String(raw.file_label) : fk || '历史未分版本',
    version_status: versionStatus,
    t_ms: tMs,
    time_sec: timeSec,
    body: text,
    text,
    created_at: raw.created_at ? String(raw.created_at) : undefined,
    number: raw.number ? String(raw.number) : undefined,
    title: raw.title ? String(raw.title) : undefined,
  };
}

export async function fetchAnnotationsBundle(
  id: number,
  fileKey = '',
  signal?: AbortSignal,
): Promise<AnnotationsBundle> {
  if (demo()) {
    const items: AnnotationItem[] = [
      { id: 1, metadata_id: id, file_key: fileKey || 'f1', file_label: '版本 1', version_status: 'matched', t_ms: 920000, time_sec: 920, body: '暖灯咖啡馆对手戏光线极佳', text: '暖灯咖啡馆对手戏光线极佳', created_at: '2026-12-01' },
      { id: 2, metadata_id: id, file_key: fileKey || 'f1', file_label: '版本 1', version_status: 'matched', t_ms: 2280000, time_sec: 2280, body: '转折点神台词', text: '转折点神台词', created_at: '2026-12-02' },
    ];
    return { items, unassigned_items: [], files: [], requested_file_key: fileKey };
  }
  const qs = fileKey ? `?file=${encodeURIComponent(fileKey)}` : '';
  const res = await transport.request<{
    items?: Record<string, unknown>[];
    unassigned_items?: Record<string, unknown>[];
    files?: AnnotationFileGroup[];
    requested_file_key?: string;
  }>(`/api/user/annotations/${id}${qs}`, signal ? { signal } : undefined);
  return {
    items: Array.isArray(res.items) ? res.items.map((r) => normalizeAnnotation(r, id)) : [],
    unassigned_items: Array.isArray(res.unassigned_items) ? res.unassigned_items.map((r) => normalizeAnnotation(r, id)) : [],
    files: Array.isArray(res.files) ? res.files : [],
    requested_file_key: typeof res.requested_file_key === 'string' ? res.requested_file_key : fileKey,
  };
}

export async function fetchAnnotations(
  id: number,
  fileKey = '',
  signal?: AbortSignal,
): Promise<AnnotationItem[]> {
  const bundle = await fetchAnnotationsBundle(id, fileKey, signal);
  return bundle.items;
}

export async function createAnnotation(
  metadataId: number,
  timeSec: number,
  text: string,
  fileKey = '',
): Promise<AnnotationItem | void> {
  if (demo()) return;
  const cleanSec = Math.max(0, Number(timeSec) || 0);
  const cleanMs = Math.round(cleanSec * 1000);
  const res = await transport.request<Record<string, unknown>>(`/api/user/annotations/${metadataId}`, {
    method: 'POST',
    body: JSON.stringify({
      body: text,
      text,
      t: cleanSec,
      time_sec: cleanSec,
      t_ms: cleanMs,
      file_key: fileKey,
    }),
  });
  return res && res.id ? normalizeAnnotation(res, metadataId) : undefined;
}

export async function assignAnnotationVersion(
  metadataId: number,
  annId: number,
  fileKey: string,
): Promise<AnnotationItem | void> {
  if (demo()) return;
  const res = await transport.request<Record<string, unknown>>(`/api/user/annotations/${metadataId}/${annId}`, {
    method: 'PATCH',
    body: JSON.stringify({ file_key: fileKey }),
  });
  return res && res.id ? normalizeAnnotation(res, metadataId) : undefined;
}

export async function deleteAnnotation(metadataId: number, annId: number): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/annotations/${metadataId}/${annId}`, { method: 'DELETE' });
}

export async function saveMetaOverride(id: number, fields: MetaOverrideFields): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/meta_override/${id}`, {
    method: 'PUT',
    body: JSON.stringify({ fields }),
  });
}

export async function clearMetaOverride(id: number): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/meta_override/clear', {
    method: 'POST',
    body: JSON.stringify({ id }),
  });
}

export async function fetchChapters(id: number): Promise<ChaptersPayload> {
  if (demo()) return getDemoChapters(id);
  return transport.request<ChaptersPayload>(`/api/user/chapters/${id}`);
}

export async function triggerChapterAnalyze(id: number, force = false): Promise<ChaptersPayload> {
  if (demo()) return getDemoChapters(id);
  return transport.request<ChaptersPayload>('/api/user/chapters/analyze', {
    method: 'POST',
    body: JSON.stringify({ metadata_id: id, force }),
    timeoutMs: 60000,
  });
}

export async function fetchAnalyzedFilms(q = '', limit = 30): Promise<AnalyzedFilmItem[]> {
  if (demo()) {
    return DEMO_ITEMS.slice(0, 4).map((m) => ({
      metadata_id: m.id,
      number: m.number,
      title: m.title,
      poster: m.poster,
      summary: m.plot,
      chapter_count: 5,
      has_story: Boolean(m.has_story),
      tags: ['久别重逢', '雨夜独处'],
      updated_at: '2026-12-08',
    }));
  }
  const sp = new URLSearchParams({ limit: String(limit), offset: '0' });
  if (q.trim()) sp.set('q', q.trim());
  const res = await transport.request<{ items?: AnalyzedFilmItem[] }>(`/api/user/chapters/analyzed?${sp.toString()}`);
  return Array.isArray(res.items) ? res.items : [];
}

export interface ChaptersBackfillEstimate {
  ok?: boolean;
  eligible_total: number;
  done_total: number;
  pending_total: number;
  batch_count: number;
  est_tokens: number;
  est_cny: number;
  active_plot_tags: number;
  candidate_plot_tags: number;
  excluded_unowned?: number;
  no_sub_cooldown?: number;
  policy?: { warm_mode: 'on_demand' | 'new_only' | 'backfill'; offpeak_only: boolean };
}

export interface ChaptersBackfillStatus {
  ok?: boolean;
  running: boolean;
  already_running?: boolean;
  total: number;
  done: number;
  ok_count: number;
  skipped: number;
  errors: number;
  current_number?: string;
  current_stage?: string;
  last_error?: string;
  recent_log?: string[];
  policy?: { warm_mode: 'on_demand' | 'new_only' | 'backfill'; offpeak_only: boolean };
}

export async function fetchChaptersBackfillEstimate(limit = 20): Promise<ChaptersBackfillEstimate> {
  if (demo()) {
    return {
      ok: true,
      eligible_total: 120,
      done_total: 80,
      pending_total: 40,
      batch_count: Math.min(limit, 40),
      est_tokens: Math.min(limit, 40) * 1600,
      est_cny: Number((Math.min(limit, 40) * 0.002).toFixed(3)),
      active_plot_tags: 42,
      candidate_plot_tags: 3,
      policy: { warm_mode: 'on_demand', offpeak_only: false },
    };
  }
  return transport.request(`/api/user/chapters/backfill/estimate?limit=${limit}`);
}

export async function fetchChaptersBackfillStatus(): Promise<ChaptersBackfillStatus> {
  if (demo()) {
    return { ok: true, running: false, total: 0, done: 0, ok_count: 0, skipped: 0, errors: 0, recent_log: [] };
  }
  return transport.request('/api/user/chapters/backfill/status');
}

export async function saveChaptersPolicy(payload: {
  warm_mode?: 'on_demand' | 'new_only' | 'backfill';
  offpeak_only?: boolean;
}): Promise<{ ok?: boolean; warm_mode: 'on_demand' | 'new_only' | 'backfill'; offpeak_only: boolean; triggered?: boolean }> {
  if (demo()) return { ok: true, warm_mode: payload.warm_mode || 'on_demand', offpeak_only: Boolean(payload.offpeak_only), triggered: false };
  return transport.request('/api/user/chapters/policy', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function startChaptersBackfill(limit = 20): Promise<ChaptersBackfillStatus> {
  if (demo()) return { ok: true, running: false, total: limit, done: 0, ok_count: 0, skipped: 0, errors: 0, recent_log: [] };
  return transport.request('/api/user/chapters/backfill/start', {
    method: 'POST',
    body: JSON.stringify({ limit }),
  });
}

export async function stopChaptersBackfill(): Promise<ChaptersBackfillStatus | void> {
  if (demo()) return;
  return transport.request('/api/user/chapters/backfill/stop', { method: 'POST', body: '{}' });
}

export async function fetchStoryScript(
  id: number,
  style = 'ultimate',
  regen = false,
  autoPreferCached = false,
  opts: {
    previous?: boolean; readOnly?: boolean; revision?: string; resumeJob?: string;
    onProgress?: (written: number, total: number, draft?: StoryScriptResp) => void; signal?: AbortSignal;
  } = {},
): Promise<StoryScriptResp> {
  if (demo()) return getDemoStory(id, style);
  const qs = new URLSearchParams({
    style, regen: regen ? '1' : '0', auto: autoPreferCached ? '1' : '0',
    voices: '1', previous: opts.previous ? '1' : '0', read_only: opts.readOnly ? '1' : '0',
    revision: opts.revision || '', deferred: '1',
  });
  const read = (query: URLSearchParams) =>
    transport.request<StoryScriptResp>(`/api/user/story/${id}?${query}`, { timeoutMs: 90000, cache: 'no-store' });
  if (opts.resumeJob) {
    if (regen || opts.previous) throw new Error('从写作记录只能打开原稿');
    qs.set('resume_job', opts.resumeJob);
    qs.set('read_only', '1');
  }
  let ticket = opts.resumeJob;
  let response = await read(qs);
  while (response.pending) {
    ticket = response.job_id;
    if (!response.job_id) throw new Error('未取得写作进度');
    opts.onProgress?.(
      response.written || 0,
      response.total || 0,
      Array.isArray(response.pages) && response.pages.length > 0 ? response : undefined,
    );
    await new Promise((resolve) => window.setTimeout(resolve, 2400));
    if (opts.signal?.aborted) throw new DOMException('已离开阅读页', 'AbortError');
    response = await read(opts.resumeJob ? qs : new URLSearchParams({ wait_for: response.job_id, read_only: '1', voices: '1' }));
  }
  return ticket ? { ...response, job_id: ticket } : response;
}

/**
 * Trigger background story writing for an unwritten film without navigating away.
 * Calls the deferred story endpoint once so the server starts writing in the background
 * and registers it in "写作记录".
 */
export async function startStoryWriting(
  id: number,
  preferredStyle?: string,
): Promise<{ ok: boolean; pending: boolean; jobId: string; alreadyReady: boolean; error?: string }> {
  if (demo()) return { ok: true, pending: true, jobId: `demo-${id}`, alreadyReady: false };
  let style = preferredStyle || '';
  if (!style) {
    try {
      style = window.localStorage.getItem('avera.story.preferred_style') || 'ultimate';
    } catch {
      style = 'ultimate';
    }
  }
  const qs = new URLSearchParams({
    style,
    regen: '0',
    auto: '0',
    voices: '1',
    previous: '0',
    read_only: '0',
    revision: '',
    deferred: '1',
  });
  const res = await transport.request<StoryScriptResp>(`/api/user/story/${id}?${qs}`, {
    timeoutMs: 30000,
    cache: 'no-store',
  });
  if (res.pending) {
    return { ok: true, pending: true, jobId: String(res.job_id || ''), alreadyReady: false };
  }
  if (res.ok && Array.isArray(res.pages) && res.pages.length > 0 && res.novelized !== false) {
    return { ok: true, pending: false, jobId: '', alreadyReady: true };
  }
  return {
    ok: false,
    pending: false,
    jobId: '',
    alreadyReady: false,
    error: res.error || res.warning || '未能启动后台写作，请检查 AI 模型配置后重试。',
  };
}

type VoiceStatus = { ok: boolean; job_id?: string; pending?: boolean; detail?: string };

export async function switchChapterVoice(
  id: number,
  story: StoryScriptResp,
  chapter: ChapterVoice,
  pov: VoiceChoice,
  write: boolean,
  signal: AbortSignal,
): Promise<StoryScriptResp> {
  const url = `/api/user/story/${id}/voice`;
  let status = await transport.request<VoiceStatus>(url, {
    method: 'POST',
    body: JSON.stringify({
      style: story.style, revision: story.active_revision, voice_revision: story.voice_revision,
      position: chapter.position, pov, write,
    }),
  });
  // Never repeat the POST, even if the reader navigated away during a paid request.
  while (status.pending) {
    if (!status.job_id) throw new Error('没有取得写作进度。稍后重新打开查看即可。');
    await new Promise((resolve) => window.setTimeout(resolve, 1200));
    signal.throwIfAborted();
    status = await transport.request<VoiceStatus>(`${url}?wait_for=${encodeURIComponent(status.job_id)}`, { cache: 'no-store' });
  }
  if (!status.ok) throw new Error(status.detail || '未能切换这一章，原文仍在。');
  signal.throwIfAborted();
  const fresh = await fetchStoryScript(id, story.style, false, false, { readOnly: true, signal });
  if (!fresh.ok || fresh.active_revision !== story.active_revision ||
      fresh.pages[chapter.position - 1]?.voice?.selected !== pov) {
    throw new Error('这章的选择有变化，请重新打开查看。');
  }
  return fresh;
}

export async function swapStoryDrafts(id: number, story: StoryScriptResp): Promise<void> {
  await transport.request(`/api/user/story/${id}/swap`, {
    method: 'POST',
    body: JSON.stringify({
      style: story.style, active_revision: story.active_revision, previous_revision: story.previous_revision,
    }),
  });
}

export async function exportStoryText(
  id: number,
  style = 'ultimate',
  format: 'html' | 'md' | 'txt' = 'html',
  plotOnly = false,
  previous = false,
  revision = '',
  voiceRevision = '',
): Promise<string> {
  if (demo()) return '';
  const qs = `?style=${encodeURIComponent(style)}&format=${encodeURIComponent(format)}&plot_only=${plotOnly ? 1 : 0}&previous=${previous ? 1 : 0}&revision=${encodeURIComponent(revision)}&voice_revision=${encodeURIComponent(voiceRevision)}`;
  const res = await transport.request<string>(`/api/user/story/${id}/export${qs}${format === 'html' ? '&illustrated=1' : ''}`, { timeoutMs: 30000 });
  return typeof res === 'string' ? res : '';
}

export async function fetchHighlights(id: number): Promise<HighlightsPayload> {
  if (demo()) return getDemoHighlights(id);
  return transport.request<HighlightsPayload>(`/api/user/highlights/${id}`);
}

export async function snapHighlightFrame(id: number, ms: number, sourceId = 0): Promise<void> {
  if (demo()) return;
  const result = await transport.request<{ok?: boolean; reason?: string}>(`/api/user/highlights/${id}/snap`, {
    method: 'POST',
    body: JSON.stringify({ ms: Math.floor(ms), source_id: sourceId }),
  });
  if (result?.ok === false) throw new Error(result.reason || '此片源暂时无法截帧');
}

export async function fetchHighlightPicks(): Promise<HighlightsPayload['items']> {
  if (demo()) {
    return DEMO_ITEMS.slice(0, 4).flatMap((m) => getDemoHighlights(m.id).items.filter((h) => h.picked));
  }
  const res = await transport.request<{ items?: HighlightsPayload['items'] }>('/api/user/highlights/picks');
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchPreviewMeta(id: number, sourceId = 0): Promise<PreviewMeta> {
  if (demo()) return { ok: false, reason: '离线预览使用高光截帧擦洗' };
  return transport.request<PreviewMeta>(`/api/user/preview/${id}${sourceId ? "?source_id=" + sourceId : ""}`);
}

/** 对齐 subtitles/server_ext.py: GET /api/user/subtitles?item_id=<id> */
export async function fetchSubtitles(itemId: number, sourceId = 0): Promise<SubtitleItem[]> {
  if (demo()) {
    return [
      { id: 'demo-zh', label: '简体中文 · 自动匹配 (98分)', lang: 'zh', source: 'local', format: 'srt', selected: true },
      { id: 'demo-bi', label: '中日双语 · 字幕库', lang: 'zh-ja', source: 'online', format: 'ass', selected: false },
    ];
  }
  const res = await transport.request<{
    items?: SubtitleItem[];
    local?: SubtitleItem[];
    cached?: SubtitleItem[];
    choice?: { subtitle_id?: string; disabled?: boolean };
  }>(`/api/user/subtitles?item_id=${itemId}${sourceId > 0 ? `&source_id=${sourceId}` : ''}`);
  if (Array.isArray(res.items)) {
    return res.items.filter((s) => !s.analysis_only).map((s) => ({ ...s, label: s.label || s.name || s.id }));
  }
  const locals = (res.local ?? []).map((s) => ({
    ...s,
    id: s.id || `local:${s.name || ''}`,
    source: 'local',
    label: s.label || s.name || s.id,
  }));
  const cached = (res.cached ?? []).map((s) => ({
    ...s,
    source: s.source || 'cache',
    label: s.label || s.name || s.id,
  }));
  return [...locals, ...cached].filter((s) => !s.analysis_only).map((s) => ({ ...s, selected: !res.choice?.disabled && res.choice?.subtitle_id === s.id }));
}

export async function loadLocalSubtitle(itemId: number, name: string, sourceId = 0): Promise<string> {
  if (demo()) return '';
  const params = new URLSearchParams({ item_id: String(itemId), name });
  if (sourceId > 0) params.set('source_id', String(sourceId));
  const res = await transport.request<{ id?: string; data?: { id?: string } }>('/api/user/subtitles/local?' + params.toString());
  return String(res.id ?? res.data?.id ?? '');
}

export async function fetchSubtitleText(subId: string, explicitUrl?: string): Promise<string> {
  if (demo()) return '';
  const path = explicitUrl || `/api/user/subtitle/${encodeURIComponent(subId)}`;
  const res = await transport.request<string>(path, { timeoutMs: 15000 });
  return typeof res === 'string' ? res : '';
}

export async function saveSubtitleChoice(itemId: number, subId: string): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/subtitles/choice', {
    method: 'PUT',
    body: JSON.stringify({ item_id: itemId, subtitle_id: subId, disabled: !subId?.trim() }),
  });
}

export async function deleteOwnedSubtitle(itemId: number, subId: string): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/subtitles/owned?item_id=${itemId}&sid=${encodeURIComponent(subId)}`, {
    method: 'DELETE',
  });
}

export async function searchOnlineSubtitlesWithMeta(
  itemId: number,
  q = '',
): Promise<{
  items: SubtitleSearchResult[];
  errors: Array<{ provider: string; error: string; captcha?: boolean }>;
  providers: string[];
}> {
  if (demo()) {
    return {
      items: [
        {
          provider: 'subtitlecat',
          name: `${q || 'AMN-301'}.zh-CN.srt`,
          lang: 'zh',
          score: 96,
          score_kind: 'full',
          reasons: ['番号匹配', '中文字幕', '贯穿全片（9/10 时间段有字幕）'],
          ref: 'demo1',
        },
        {
          provider: 'javzimu',
          name: `${q || 'AMN-301'} [中文字幕精校].ass`,
          lang: 'zh',
          score: 92,
          score_kind: 'full',
          reasons: ['番号匹配', '中文字幕', '解码正常'],
          ref: 'demo2',
        },
      ],
      errors: [],
      providers: ['xunlei', 'javzimu', 'avsubtitles'],
    };
  }
  const sp = new URLSearchParams({ item_id: String(itemId) });
  if (q.trim()) sp.set('q', q.trim());
  const res = await transport.request<{
    items?: SubtitleSearchResult[];
    errors?: Array<{ provider: string; error: string; captcha?: boolean }>;
    providers?: string[];
  }>(`/api/user/subtitles/search?${sp.toString()}`, {
    timeoutMs: 30000,
  });
  return {
    items: Array.isArray(res.items) ? res.items : [],
    errors: Array.isArray(res.errors) ? res.errors : [],
    providers: Array.isArray(res.providers) ? res.providers : [],
  };
}

export async function searchOnlineSubtitles(itemId: number, q = ''): Promise<SubtitleSearchResult[]> {
  const res = await searchOnlineSubtitlesWithMeta(itemId, q);
  return res.items;
}

type SubtitleRank = { score?: number; score_kind?: string };

export function compareSubtitleScores(a: SubtitleRank, b: SubtitleRank) {
  return Number(b.score_kind === 'full') - Number(a.score_kind === 'full')
    || (b.score ?? 0) - (a.score ?? 0);
}

export async function scoreOnlineSubtitles(
  itemId: number,
  items: SubtitleSearchResult[],
): Promise<
  Record<
    string,
    {
      score: number;
      meta?: number;
      content?: number;
      score_kind?: string;
      reasons?: string[];
      detail?: Record<string, unknown>;
    }
  >
> {
  if (demo() || items.length === 0) return {};
  const res = await transport.request<{
    scores?: Record<
      string,
      {
        score: number;
        meta?: number;
        content?: number;
        score_kind?: string;
        reasons?: string[];
        detail?: Record<string, unknown>;
      }
    >;
  }>('/api/user/subtitles/score', {
    method: 'POST',
    body: JSON.stringify({ item_id: itemId, items: items.slice(0, 14) }),
    timeoutMs: 40000,
  });
  return res.scores || {};
}

export async function saveOnlineSubtitle(itemId: number, sub: SubtitleSearchResult): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/subtitles/save', {
    method: 'POST',
    body: JSON.stringify({
      item_id: itemId,
      provider: sub.provider,
      lang: sub.lang || 'zh',
      name: sub.name,
      ref: sub.ref,
    }),
  });
}

export async function importSubtitleUrl(itemId: number, url: string): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/subtitles/url', {
    method: 'POST',
    body: JSON.stringify({ item_id: itemId, url }),
  });
}

export async function triggerAutoSubtitle(itemId?: number): Promise<{ task_id?: string }> {
  if (demo()) return { task_id: 'demo-task' };
  return transport.request('/api/user/subtitles/auto', {
    method: 'POST',
    body: JSON.stringify(itemId ? { item_id: itemId } : { mode: 'missing' }),
  });
}

export async function fetchSubtitleAutoTasks(): Promise<SubtitleAutoTask[]> {
  if (demo()) {
    return [
      { id: 't-101', status: 'done', total: 24, done: 24, matched: 19, failed: 5, created_at: '2026-12-09 09:10' },
    ];
  }
  const res = await transport.request<{ items?: SubtitleAutoTask[] }>('/api/user/subtitles/auto/tasks');
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchActors(params: {
  q?: string;
  gender?: string;
  favorite?: boolean;
  sort?: string;
  order?: 'asc' | 'desc';
  rating?: string;
  contentType?: string;
  hasImage?: boolean;
  hasPerson?: boolean;
  birthdayMin?: string;
  birthdayMax?: string;
  heightMin?: number;
  heightMax?: number;
  bustMin?: number;
  bustMax?: number;
  cupMin?: string;
  cupMax?: string;
  birthplace?: string;
  groupKey?: string;
  limit?: number;
  offset?: number;
}, options?: { signal?: AbortSignal }): Promise<{ items: ActorItem[]; total: number }> {
  if (demo()) {
    let list = [...DEMO_ACTORS];
    if (params.q?.trim()) {
      const kw = params.q.trim().toLowerCase();
      list = list.filter((a) => a.name.toLowerCase().includes(kw));
    }
    if (params.favorite) list = list.filter((a) => a.favorite);
    return { items: list, total: list.length };
  }
  const sp = new URLSearchParams();
  sp.set('limit', String(params.limit ?? 60));
  sp.set('offset', String(params.offset ?? 0));
  if (params.q?.trim()) sp.set('q', params.q.trim());
  if (params.gender && params.gender !== 'all') sp.set('gender', params.gender);
  if (params.contentType && params.contentType !== 'all') sp.set('content_type', params.contentType);
  if (params.favorite) sp.set('favorite', '1');
  if (params.sort) sp.set('sort', params.sort);
  if (params.order) sp.set('order', params.order);
  if (params.rating) sp.set('rating', params.rating);
  if (params.hasImage !== undefined) sp.set('has_image', params.hasImage ? '1' : '0');
  if (params.hasPerson !== undefined) sp.set('has_person', params.hasPerson ? '1' : '0');
  if (params.birthdayMin) sp.set('birthday_min', params.birthdayMin);
  if (params.birthdayMax) sp.set('birthday_max', params.birthdayMax);
  if (params.heightMin) sp.set('height_min', String(params.heightMin));
  if (params.heightMax) sp.set('height_max', String(params.heightMax));
  if (params.bustMin) sp.set('bust_min', String(params.bustMin));
  if (params.bustMax) sp.set('bust_max', String(params.bustMax));
  if (params.cupMin) sp.set('cup_min', params.cupMin);
  if (params.cupMax) sp.set('cup_max', params.cupMax);
  if (params.birthplace?.trim()) sp.set('birthplace', params.birthplace.trim());
  if (params.groupKey?.trim()) sp.set('group_key', params.groupKey.trim());
  const res = await transport.request<{ items?: ActorItem[]; total?: number }>(`/api/user/actors?${sp.toString()}`, { signal: options?.signal });
  return { items: Array.isArray(res.items) ? res.items : [], total: res.total ?? 0 };
}

export async function fetchActorDetail(id: number, options?: { signal?: AbortSignal }): Promise<ActorDetail> {
  if (demo()) return getDemoActorDetail(id);
  const data = await transport.request<ActorDetail>(`/api/user/actors/${id}`, { signal: options?.signal });
  return { ...data, favorite: data.favorite ?? data.isFavorite };
}

export async function toggleActorFavorite(id: number, favorite = true): Promise<{ favorite?: boolean }> {
  if (demo()) return { favorite: true };
  return transport.request(`/api/user/actors/${id}/favorite`, { method: 'POST', body: JSON.stringify({ favorite }) });
}

export async function setActorRating(id: number, stars: number): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/facets/actor/${id}/rating`, {
    method: 'POST',
    body: JSON.stringify({ stars: Math.max(0, Math.min(5, Math.floor(stars))) }),
  });
}

export interface ActorSeriesItem {
  id: number;
  name: string;
  count: number;
  poster?: string;
}

export async function fetchActorSeries(id: number, limit = 24): Promise<ActorSeriesItem[]> {
  if (demo()) return [];
  const res = await transport.request<{ items?: ActorSeriesItem[] }>(`/api/user/actors/${id}/series?limit=${limit}`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchActorMedia(id: number): Promise<MediaItem[]> {
  if (demo()) {
    const actor = DEMO_ACTORS.find((a) => a.id === id);
    return DEMO_ITEMS.filter((m) => !actor || (m.actors || []).includes(actor.name));
  }
  const res = await transport.request<{ items?: MediaItem[] }>(`/api/user/actors/${id}/media?limit=80`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchActorMediaPage(
  id: number,
  params: {
    offset?: number;
    limit?: number;
    sort?: string;
    order?: 'asc' | 'desc';
    q?: string;
    marks?: string[];
    minRating?: number;
    coActorId?: number;
    signal?: AbortSignal;
  } = {},
): Promise<{ items: MediaItem[]; total: number; offset: number }> {
  if (demo()) {
    const all = await fetchActorMedia(id);
    return { items: all, total: all.length, offset: 0 };
  }
  const sp = new URLSearchParams();
  sp.set('limit', String(params.limit ?? 36));
  sp.set('offset', String(params.offset ?? 0));
  if (params.sort) sp.set('sort_by', params.sort);
  if (params.order) sp.set('order', params.order);
  if (params.q?.trim()) sp.set('q', params.q.trim());
  if (params.marks?.length) sp.set('marks', params.marks.join(','));
  if (params.minRating && params.minRating > 0) sp.set('myrating', String(params.minRating));
  if (params.coActorId && params.coActorId > 0) sp.set('co_actor_id', String(params.coActorId));
  const res = await transport.request<{ items?: MediaItem[]; total?: number; offset?: number }>(
    `/api/user/actors/${id}/media?${sp.toString()}`,
    params.signal ? { signal: params.signal } : undefined,
  );
  return {
    items: Array.isArray(res.items) ? res.items : [],
    total: Number(res.total ?? (res.items?.length || 0)),
    offset: Number(res.offset ?? params.offset ?? 0),
  };
}

export async function uploadCoverAny(kind: string, key: string, file: File): Promise<void> {
  if (demo()) return;
  const data = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(new Error('无法读取封面图片'));
    reader.readAsDataURL(file);
  });
  const ext = file.name.split('.').pop()?.toLowerCase() || 'jpg';
  await transport.request(`/api/user/cover-any/${encodeURIComponent(kind)}/${encodeURIComponent(key)}`, {
    method: 'POST',
    body: JSON.stringify({ data, ext }),
  });
}

export async function buildFacetCoverGif(kind: string, key: string): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/facet-gif/${encodeURIComponent(kind)}/${encodeURIComponent(key)}`, {
    method: 'POST',
    body: JSON.stringify({ count: 6, duration: 900, width: 320 }),
    timeoutMs: 45000,
  });
}

export async function deleteCoverAny(kind: string, key: string): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/cover-any/${encodeURIComponent(kind)}/${encodeURIComponent(key)}`, {
    method: 'DELETE',
  });
}

function normalizeOutfit(outfit: WardrobeTag) {
  // 旧版只给作品列表，保留它的作品总数（items 可能只含前几部）。
  let stills: WardrobeStill[] = outfit.stills ?? (outfit.items || []).map(item => ({
    still_key: String(item.id), metadata_id: item.id, url: item.still_url || item.poster || '',
    number: item.number || '', title: item.title || '',
  }));
  const cover = outfit.cover || stills[0]?.portrait_url || stills[0]?.url || outfit.preview_urls?.[0] || outfit.sample_url;
  const filmCount = new Set(stills.map(s => s.metadata_id).filter(id => id > 0)).size;
  if (!stills.length && cover) {
    stills = (outfit.preview_urls?.length ? outfit.preview_urls : [cover]).map(url => ({
      still_key: url, metadata_id: 0, url, number: '', title: outfit.name,
    }));
  }
  return { ...outfit, cover, stills, film_count: outfit.film_count ??
    (!outfit.stills && filmCount ? Math.max(filmCount, outfit.count) : filmCount) };
}

export type WardrobeDimensionKey = 'outfit' | 'look' | 'state' | 'scene' | 'angle';

export type NormalizedWardrobeItem = ReturnType<typeof normalizeOutfit>;

export interface ActorWardrobeBundle {
  outfits: NormalizedWardrobeItem[];
  dimensions: {
    outfit: NormalizedWardrobeItem[];
    look: NormalizedWardrobeItem[];
    state: NormalizedWardrobeItem[];
    scene: NormalizedWardrobeItem[];
    angle: NormalizedWardrobeItem[];
  };
}

export async function fetchActorWardrobeFull(id: number): Promise<ActorWardrobeBundle> {
  if (demo()) {
    const outfits = DEMO_WARDROBE.map(normalizeOutfit);
    return {
      outfits,
      dimensions: { outfit: outfits, look: [], state: [], scene: [], angle: [] },
    };
  }
  const res = await transport.request<{
    outfits?: WardrobeTag[];
    items?: WardrobeTag[];
    wardrobe?: WardrobeTag[];
    dimensions?: {
      outfit?: WardrobeTag[];
      look?: WardrobeTag[];
      state?: WardrobeTag[];
      scene?: WardrobeTag[];
      angle?: WardrobeTag[];
    };
  }>(`/api/user/actors/${id}/wardrobe`);
  const outfits = (res.outfits || res.items || res.wardrobe || []).map(normalizeOutfit);
  const dims = res.dimensions;
  return {
    outfits,
    dimensions: {
      outfit: Array.isArray(dims?.outfit) ? dims.outfit.map(normalizeOutfit) : outfits,
      look: Array.isArray(dims?.look) ? dims.look.map(normalizeOutfit) : [],
      state: Array.isArray(dims?.state) ? dims.state.map(normalizeOutfit) : [],
      scene: Array.isArray(dims?.scene) ? dims.scene.map(normalizeOutfit) : [],
      angle: Array.isArray(dims?.angle) ? dims.angle.map(normalizeOutfit) : [],
    },
  };
}

export async function fetchActorWardrobe(id: number) {
  const full = await fetchActorWardrobeFull(id);
  return full.outfits;
}

export async function fetchActorWardrobePeers(
  actorId: number,
  params: { group?: string; termIds?: string[]; name?: string; limit?: number },
): Promise<import('@/types/amane').WardrobePeersResp> {
  if (demo()) {
    return { ok: true, group: params.group || 'outfit', name: params.name || '', term_ids: params.termIds || [], total_actors: 0, actors: [] };
  }
  const sp = new URLSearchParams();
  if (params.group) sp.set('group', params.group);
  if (params.termIds?.length) sp.set('term_ids', params.termIds.join(','));
  if (params.name) sp.set('name', params.name);
  if (params.limit) sp.set('limit', String(params.limit));
  return transport.request<import('@/types/amane').WardrobePeersResp>(
    `/api/user/actors/${actorId}/wardrobe/peers?${sp.toString()}`,
  );
}

export async function fetchActorPlotTags(actorId: number, limit = 12): Promise<import('@/types/amane').ActorPlotTagItem[]> {
  if (demo()) return [];
  const res = await transport.request<{ items?: import('@/types/amane').ActorPlotTagItem[] }>(
    `/api/user/actors/${actorId}/plot-tags?limit=${limit}`,
  );
  return Array.isArray(res.items) ? res.items : [];
}

export async function autoFetchActorGallery(id: number, limit = 36) {
  const res = await transport.request<{ ok: boolean; added: number; note?: string }>(
    `/api/user/actors/${id}/gallery/fetch`, { method: 'POST', body: JSON.stringify({ limit }), timeoutMs: 120000 },
  );
  if (res.ok === false) throw new Error(res.note || '暂时无法补图，请检查写真来源');
  return res;
}

export async function generateActorLivePortrait(id: number, regenerate = false) {
  if (demo()) return { ok: false, error: '离线预览不支持生成动态肖像' };
  const res = await transport.request<{ ok: boolean; live_portrait?: string; source?: string; cached?: boolean; error?: string }>(
    `/api/user/actors/${id}/live-portrait`,
    { method: 'POST', body: JSON.stringify({ regenerate }), timeoutMs: 90000 },
  );
  if (!res.ok) throw new Error(res.error || '动态肖像生成失败，请稍后重试');
  return res;
}

export async function deleteActorLivePortrait(id: number) {
  if (demo()) return { ok: true, deleted: false };
  return transport.request<{ ok: boolean; deleted?: boolean; error?: string }>(
    `/api/user/actors/${id}/live-portrait`,
    { method: 'DELETE' },
  );
}

export async function ensureItemLiveCover(
  id: number,
  variant: 'poster' | 'wide' = 'poster',
  regenerate = false,
): Promise<{ ok: boolean; url?: string; cached?: boolean; reason?: string; busy?: boolean; error?: string }> {
  if (demo()) return { ok: false, reason: 'demo' };
  return transport.request(
    `/api/user/items/${id}/live-cover/ensure`,
    { method: 'POST', body: JSON.stringify({ variant, regenerate }), timeoutMs: 35000 },
  );
}

export async function exportClipGif(
  id: number,
  opts: { start_sec: number; duration_sec: number; height?: number; source_id?: number },
): Promise<{ ok: boolean; filename: string; url: string; download_url: string; size_bytes: number; duration_sec: number }> {
  if (demo()) throw new Error('离线预览模式不支持导出 GIF');
  return transport.request(
    `/api/user/clips/${id}/export-gif`,
    { method: 'POST', body: JSON.stringify(opts), timeoutMs: 75000 },
  );
}

export async function applyClipAction(
  id: number,
  opts: {
    target: 'item_cover' | 'actor_portrait' | 'highlight';
    start_sec: number;
    duration_sec?: number;
    actor_id?: number;
    source_id?: number;
  },
): Promise<{ ok: boolean; target: string; url?: string; wide_url?: string; live_clip?: string; actor_id?: number }> {
  if (demo()) throw new Error('离线预览模式不支持该操作');
  return transport.request(
    `/api/user/clips/${id}/apply`,
    { method: 'POST', body: JSON.stringify(opts), timeoutMs: 45000 },
  );
}

export interface GalleryPhoto {
  url: string;
  raw_url?: string;
  source?: string;
}

export async function fetchActorGalleryState(id: number): Promise<{ photos: GalleryPhoto[]; warming: boolean }> {
  if (demo()) return { photos: [], warming: false };
  const res = await transport.request<{ photos?: GalleryPhoto[]; items?: (string | GalleryPhoto)[]; warming?: boolean }>(
    `/api/user/actors/${id}/gallery`,
  );
  const photos = res.photos?.length
    ? res.photos
    : (res.items ?? []).map(item => typeof item === 'string' ? { url: item } : item);
  return { photos, warming: Boolean(res.warming) };
}

export async function fetchActorGallery(id: number): Promise<GalleryPhoto[]> {
  const { photos } = await fetchActorGalleryState(id);
  return photos;
}

export async function updateActorGallery(id: number, change: { add: string } | { upload: File } | { remove: string }) {
  const path = `/api/user/actors/${id}/gallery`;
  if ('remove' in change) {
    return transport.request(`${path}?url=${encodeURIComponent(change.remove)}`, { method: 'DELETE' });
  }
  if ('add' in change) {
    return transport.request(path, { method: 'POST', body: JSON.stringify({ url: change.add }) });
  }
  const file = change.upload;
  const data = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.onerror = () => reject(new Error('无法读取图片，请重新选择'));
    reader.readAsDataURL(file);
  });
  return transport.request(path + '/upload', {
    method: 'POST', body: JSON.stringify({ data, ext: file.name.split('.').pop()?.toLowerCase() }),
  });
}

export async function fetchActorSns(id: number): Promise<ActorDetail['sns']> {
  if (demo()) return getDemoActorDetail(id).sns;
  const res = await transport.request<{ links?: ActorDetail['sns']; items?: ActorDetail['sns']; sns?: ActorDetail['sns'] }>(
    `/api/user/actors/${id}/sns`,
  );
  return res.links || res.items || res.sns || [];
}

export async function bindActorSns(id: number, input: string) {
  const profile = /^https:\/\/(?:www\.)?(x\.com|twitter\.com|instagram\.com)\/@?([\w.]+)\/?(?:[?#].*)?$/i.exec(input.trim());
  const handle = profile?.[2] || '';
  const instagram = profile?.[1].toLowerCase() === 'instagram.com';
  if (!profile || !(instagram ? /^[\w.]{1,30}$/ : /^\w{1,15}$/).test(handle)
      || /^(search|explore|home|intent|i|accounts|reels|p|\.+)$/i.test(handle)) {
    throw new Error('请粘贴 X 或 Instagram 的 HTTPS 个人主页链接');
  }
  const platform = instagram ? 'instagram' : 'x';
  const url = `https://${profile[1].toLowerCase()}/${handle}`;
  const res = await transport.request<{ ok: boolean; error?: string }>(`/api/user/actors/${id}/sns`, {
    method: 'POST', body: JSON.stringify({ platform, url, handle: `@${handle}` }),
  });
  if (!res.ok) throw new Error(res.error || '未收到绑定确认，请检查权限和服务版本');
}

export async function fetchActorCoActors(id: number): Promise<ActorItem[]> {
  if (demo()) return DEMO_ACTORS.filter((a) => a.id !== id).slice(0, 4);
  const res = await transport.request<{ items?: ActorItem[] }>(`/api/user/actors/${id}/co-actors`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchFacetsPage(
  kind: string,
  q = '',
  opts: { sort?: string; order?: string; favorite?: boolean; groupKey?: string; limit?: number; offset?: number } = {},
): Promise<{ items: FacetItem[]; total: number; offset: number; limit: number; has_more: boolean }> {
  const lim = opts.limit ?? 120;
  const off = opts.offset ?? 0;
  if (demo()) {
    const list = DEMO_FACETS[kind] ?? DEMO_FACETS.tag;
    const filtered = q ? list.filter((f) => f.name.includes(q)) : list;
    const page = filtered.slice(off, off + lim);
    return { items: page, total: filtered.length, offset: off, limit: lim, has_more: off + page.length < filtered.length };
  }
  const sp = new URLSearchParams({
    limit: String(lim),
    offset: String(off),
    sort_by: opts.sort || 'count',
    order: opts.order || 'desc',
  });
  if (q.trim()) sp.set('search', q.trim());
  if (opts.favorite && kind !== 'user_tag') sp.set('favorite', 'true');
  if (opts.groupKey?.trim()) sp.set('group_key', opts.groupKey.trim());
  const res = await transport.request<{ items?: FacetItem[]; total?: number }>(`/api/user/facets/${kind}?${sp.toString()}`);
  const items = Array.isArray(res.items) ? res.items : [];
  const total = typeof res.total === 'number' ? res.total : off + items.length;
  return { items, total, offset: off, limit: lim, has_more: items.length >= lim && off + items.length < total };
}

export async function fetchFacets(
  kind: string,
  q = '',
  opts: { sort?: string; order?: string; favorite?: boolean; limit?: number; offset?: number } = {},
): Promise<FacetItem[]> {
  const page = await fetchFacetsPage(kind, q, opts);
  return page.items;
}

export async function toggleFacetFavorite(
  kind: string,
  facetId: number,
  favorite: boolean,
  name?: string,
): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/v1/facets/${encodeURIComponent(kind)}/${facetId}/favorite`, {
    method: 'POST',
    body: JSON.stringify({ favorite, ...(name ? { name } : {}) }),
  });
}

export type PlotTagSort = 'discover' | 'fresh' | 'hidden' | 'random' | 'popular';

export async function fetchPlotTagsPage(
  q = '',
  opts: { limit?: number; offset?: number; sort?: PlotTagSort; seed?: number; groupKey?: string } = {},
): Promise<{ items: PlotTagItem[]; total: number; offset: number; limit: number; has_more: boolean; sort: PlotTagSort; seed: number }> {
  const lim = opts.limit ?? 120;
  const off = opts.offset ?? 0;
  const sort: PlotTagSort = opts.sort ?? 'discover';
  const seed = opts.seed ?? 0;
  if (demo()) {
    const list = q ? DEMO_PLOT_TAGS.filter((t) => t.name.includes(q)) : DEMO_PLOT_TAGS;
    const page = list.slice(off, off + lim);
    return { items: page, total: list.length, offset: off, limit: lim, has_more: off + page.length < list.length, sort, seed };
  }
  const sp = new URLSearchParams({ limit: String(lim), offset: String(off), sort });
  if (seed > 0) sp.set('seed', String(seed));
  if (q.trim()) sp.set('q', q.trim());
  if (opts.groupKey?.trim()) sp.set('group_key', opts.groupKey.trim());
  const res = await transport.request<{ items?: PlotTagItem[]; total?: number; has_more?: boolean; sort?: PlotTagSort; seed?: number }>(
    `/api/user/plot-tags?${sp.toString()}`,
  );
  const items = Array.isArray(res.items) ? res.items : [];
  const total = typeof res.total === 'number' ? res.total : off + items.length;
  return {
    items,
    total,
    offset: off,
    limit: lim,
    has_more: typeof res.has_more === 'boolean' ? res.has_more : off + items.length < total,
    sort: res.sort ?? sort,
    seed: typeof res.seed === 'number' ? res.seed : seed,
  };
}

export async function fetchPlotTags(
  q = '',
  opts: { limit?: number; sort?: PlotTagSort; seed?: number } = {},
): Promise<PlotTagItem[]> {
  const page = await fetchPlotTagsPage(q, { limit: opts.limit ?? 120, offset: 0, sort: opts.sort, seed: opts.seed });
  return page.items;
}

export async function backfillPlotTagsZeroAi(
  tags?: string[],
): Promise<{ ok: boolean; tags_scanned: number; films_scanned: number; new_bindings: number; elapsed_ms: number; summary?: string }> {
  if (demo()) return { ok: true, tags_scanned: 0, films_scanned: 0, new_bindings: 0, elapsed_ms: 0 };
  return transport.request('/api/user/plot-tags/backfill-zero-ai', {
    method: 'POST',
    body: JSON.stringify(tags && tags.length > 0 ? { tags } : {}),
    timeoutMs: 60000,
  });
}

export async function addCustomPlotTag(
  name: string,
  aliases: string[] = [],
): Promise<{ ok: boolean; tag: string; new_bindings: number; summary?: string }> {
  if (demo()) return { ok: true, tag: name, new_bindings: 0 };
  return transport.request('/api/user/plot-tags/add', {
    method: 'POST',
    body: JSON.stringify({ name, aliases }),
    timeoutMs: 60000,
  });
}

export async function fetchPlotTagMedia(
  tagId: number,
  page = 1,
  opts: { tagName?: string; pinMid?: number; pinChapter?: number; groupKey?: string; actor?: string; signal?: AbortSignal } = {},
): Promise<PlotTagMediaResp> {
  if (demo()) {
    const tag = DEMO_PLOT_TAGS.find((t) => t.id === tagId) ?? DEMO_PLOT_TAGS[0];
    return {
      ok: true,
      tag,
      items: DEMO_ITEMS.slice(0, 4),
      total: 4,
      scenes: DEMO_ITEMS.slice(0, 3).map((m, idx) => ({
        metadata_id: m.id,
        number: m.number,
        title: m.title,
        poster: m.poster,
        fanart: m.fanart,
        chapter_idx: 2,
        chapter_title: '第二幕 · 情绪转折与高光对白',
        start_ms: 920_000,
        end_ms: 2_280_000,
        kind: 'plot',
        quote_text: tag.hook_quote,
        thumb: m.fanart,
        is_pinned: idx === 0,
      })),
    };
  }
  const sp = new URLSearchParams({ page: String(page), page_size: '40' });
  if (page === 1 && opts.pinMid && opts.pinMid > 0) {
    sp.set('pin_mid', String(opts.pinMid));
    if (opts.pinChapter && opts.pinChapter > 0) {
      sp.set('pin_chapter', String(opts.pinChapter));
    }
  }
  if (opts.tagName?.trim()) sp.set('tag_name', opts.tagName.trim());
  if (opts.groupKey?.trim()) sp.set('group_key', opts.groupKey.trim());
  if (opts.actor?.trim()) sp.set('actor', opts.actor.trim());
  const keySeg = tagId > 0 ? String(tagId) : encodeURIComponent(opts.tagName?.trim() || '0');
  return transport.request<PlotTagMediaResp>(`/api/user/plot-tags/${keySeg}/media?${sp.toString()}`, opts.signal ? { signal: opts.signal } : undefined);
}

export async function fetchVisualChannels(groupKey?: string): Promise<{ items: VisualChannel[]; indexed_movies?: number; warming?: boolean }> {
  if (demo()) return { items: DEMO_VISUAL_CHANNELS, indexed_movies: 420, warming: false };
  const qs = groupKey?.trim() ? `?group_key=${encodeURIComponent(groupKey.trim())}` : '';
  const res = await transport.request<{ items?: VisualChannel[]; indexed_movies?: number; warming?: boolean }>(
    `/api/user/visual-channels${qs}`,
  );
  return { items: Array.isArray(res.items) ? res.items : [], indexed_movies: res.indexed_movies, warming: res.warming };
}

export async function createVisualChannel(name: string, promptText: string, colorHint = '#D95382'): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/visual-channels', {
    method: 'POST',
    body: JSON.stringify({ name, prompt_text: promptText, color_hint: colorHint }),
  });
}

export async function deleteVisualChannel(channelId: number): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/visual-channels/${channelId}`, { method: 'DELETE' });
}

export async function fetchVisualChannelStills(channelId: number, groupKey?: string): Promise<StillItem[]> {
  if (demo()) return DEMO_STILLS;
  const sp = new URLSearchParams({ limit: '60' });
  if (groupKey?.trim()) sp.set('group_key', groupKey.trim());
  const res = await transport.request<{ items?: StillItem[] }>(`/api/user/visual-channels/${channelId}/stills?${sp.toString()}`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchStillsGacha(count = 36): Promise<StillItem[]> {
  if (demo()) return DEMO_STILLS;
  const res = await transport.request<{ items?: Array<StillItem & { id?: number; item_id?: number }> }>(`/api/user/stills?limit=${count}`);
  if (!Array.isArray(res.items)) return [];
  return res.items.map((x) => ({
    ...x,
    metadata_id: Number(x.metadata_id || x.id || x.item_id || 0),
  }));
}

export async function fetchSimilarStills(url: string, metadataId?: number): Promise<StillItem[]> {
  if (demo()) return DEMO_STILLS.slice(0, 8);
  const res = await transport.request<{ items?: StillItem[] }>('/api/user/stills/similar', {
    method: 'POST',
    body: JSON.stringify({ url, metadata_id: metadataId, limit: 24 }),
  });
  return Array.isArray(res.items) ? res.items : [];
}

export async function toggleLikeStill(url: string, metadataId: number, liked: boolean): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/stills/like', {
    method: 'POST',
    body: JSON.stringify({ url, metadata_id: metadataId, like: liked }),
  });
}

export interface SearchSuggestItem {
  kind: 'film' | 'actor' | 'director' | 'tag' | 'series' | 'studio';
  id?: number;
  name?: string;
  number?: string;
  title?: string;
  count?: number;
  films?: number;
  tier?: number;
  poster?: string;
  thumb?: string;
  avatar?: string;
  via_alias?: string;
  alias?: string;
}

export interface SearchSuggestResult {
  items: SearchSuggestItem[];
  totals: Record<string, number>;
  supported: string[];
  q_pinyin?: string;
}

export interface SearchExpandNearRow {
  kind: string;
  target: string;
  films: number;
  near?: string;
}

export async function runSmartSearch(
  q: string,
  dropChips: string[] = [],
  interpret = false,
  options?: { signal?: AbortSignal },
): Promise<SmartSearchResponse> {
  if (demo()) return getDemoSmartSearch(q);
  const raw = await transport.request<Record<string, unknown>>('/api/v1/search/smart', {
    method: 'POST',
    body: JSON.stringify({ q, limit: 36, drop_chips: dropChips, interpret }),
    timeoutMs: 35000,
    signal: options?.signal,
  });
  const rawMovies = (raw.movies ?? raw.films ?? []) as Array<Record<string, unknown>>;
  const ckToId = new Map<string, number>();
  const ckToNumber = new Map<string, string>();
  const extractedScenes: SmartSearchResponse['scenes'] = [];

  const movies: MediaItem[] = rawMovies.map((m) => {
    const id = Number(m.id ?? m.item_id ?? 0);
    const number = String(m.number || m.canonical_key || '');
    const ck = String(m.canonical_key || number || '');
    if (ck && id > 0) {
      ckToId.set(ck, id);
      ckToNumber.set(ck, number);
    }
    const urls = (m.urls as Record<string, string> | undefined) || {};
    const fallbackThumb = id > 0 ? `/api/v1/media/thumb/${id}?tier=thumb_sm&v=3` : '';
    const poster = String(m.poster || urls.poster || urls.thumb || urls.thumb_sm || m.thumb || fallbackThumb);
    const fanart = String(m.fanart || urls.fanart || poster || '');

    const mc = m.matched_chapter as Record<string, unknown> | null | undefined;
    if (mc && id > 0) {
      const jumpMs = Number(mc.jump_ms ?? mc.start_ms ?? 0);
      extractedScenes.push({
        metadata_id: id,
        number,
        title: String(m.title || number),
        chapter_title: String(mc.title || ''),
        quote_text: String(mc.quote_text || ''),
        start_ms: jumpMs,
        poster,
        thumb: poster,
      });
    }

    return {
      ...(m as unknown as MediaItem),
      id,
      number,
      title: String(m.title || number || ''),
      poster,
      fanart,
      ai_reason: typeof m.ai_reason === 'string' && m.ai_reason.trim() ? m.ai_reason.trim() : undefined,
    };
  });

  const rawStills = (raw.stills ?? []) as Array<Record<string, unknown>>;
  const stills: StillItem[] = rawStills.map((s) => {
    const ck = String(s.canonical_key || '');
    const mid = Number(s.metadata_id ?? s.item_id ?? s.id ?? (ck ? ckToId.get(ck) : 0) ?? 0);
    return {
      ...(s as unknown as StillItem),
      url: String(s.url || s.image || ''),
      metadata_id: mid,
      number: String(s.number || (ck ? ckToNumber.get(ck) : '') || ck || ''),
      title: String(s.title || ''),
    };
  });

  const rawScenes = (raw.scenes ?? raw.chapters ?? []) as NonNullable<SmartSearchResponse['scenes']>;
  const scenes = rawScenes.length > 0 ? rawScenes.map((sc) => ({
    ...sc, poster: sc.poster || movies.find((m) => m.id === sc.metadata_id)?.poster,
  })) : extractedScenes || [];
  const parsed = raw.parsed as SmartSearchResponse['parsed'] | undefined;
  const rawChips = (raw.chips ?? raw.parsed_chips ?? parsed?.chip_objs ?? []) as Array<
    string | { id?: string; kind?: string; label?: string; text?: string; negated?: boolean; alternatives?: string[] }
  >;
  const chips = rawChips.map((c, idx) =>
    typeof c === 'string'
      ? { id: c, kind: 'kw', label: c }
      : {
          id: c.id || c.label || c.text || `chip-${idx}`,
          kind: c.kind || 'kw',
          label: c.label || c.text || c.id || '',
          negated: Boolean(c.negated),
          alternatives: c.alternatives?.filter((v) => typeof v === 'string'),
        },
  );
  return {
    ok: Boolean(raw.ok ?? true),
    q: String(raw.q || q),
    total: Number(raw.total ?? movies.length),
    notice: typeof raw.notice === 'string' ? raw.notice : undefined,
    partial_count: Number(raw.partial_count || 0),
    ai_reranked: Boolean(raw.ai_reranked ?? parsed?.ai_reranked ?? false),
    parsed,
    chips,
    movies,
    stills,
    scenes,
    chapters: scenes,
    relaxed_reason: typeof raw.relaxed_reason === 'string' ? raw.relaxed_reason : undefined,
    followups: Array.isArray(raw.followups) ? (raw.followups as string[]) : undefined,
  };
}

export async function fetchSearchSuggest(
  q: string,
  types: string[] = ['film', 'actor', 'director', 'tag', 'series', 'studio'],
  per = 4,
  options?: { signal?: AbortSignal },
): Promise<SearchSuggestResult> {
  const trimmed = q.trim();
  if (!trimmed || demo()) {
    return { items: [], totals: {}, supported: types };
  }
  const runOnce = async (t: string[]) => {
    const sp = new URLSearchParams({ q: trimmed, types: t.join(','), per: String(per) });
    const raw = await transport.request<Record<string, unknown>>(`/api/v1/suggest?${sp.toString()}`, {
      timeoutMs: 8000,
      signal: options?.signal,
    });
    const rawItems = Array.isArray(raw.items) ? (raw.items as Array<Record<string, unknown>>) : [];
    const items: SearchSuggestItem[] = rawItems.map((it) => {
      const kind = String(it.kind || it.type || 'film') as SearchSuggestItem['kind'];
      const id = Number(it.id ?? it.item_id ?? it.metadata_id ?? 0) || undefined;
      const urls = (it.urls as Record<string, string> | undefined) || {};
      const poster = String(
        it.poster ||
          it.thumb ||
          urls.thumb_sm ||
          urls.thumb_md ||
          (kind === 'film' && id ? `/api/v1/media/thumb/${id}?tier=thumb_sm&v=3` : ''),
      );
      return {
        kind,
        id,
        name: String(it.name || it.label || it.title || ''),
        number: it.number ? String(it.number) : undefined,
        title: it.title ? String(it.title) : undefined,
        count: Number(it.count ?? it.films ?? 0) || undefined,
        films: Number(it.films ?? it.count ?? 0) || undefined,
        tier: Number(it.tier ?? 2),
        poster: poster || undefined,
        thumb: poster || undefined,
        avatar: it.avatar ? String(it.avatar) : undefined,
        via_alias: it.via_alias ? String(it.via_alias) : undefined,
        alias: it.alias ? String(it.alias) : undefined,
      };
    });
    return {
      items,
      totals: (raw.totals && typeof raw.totals === 'object' ? (raw.totals as Record<string, number>) : {}) || {},
      supported: Array.isArray(raw.supported) ? raw.supported.map(String) : t,
      q_pinyin: raw.q_pinyin ? String(raw.q_pinyin) : undefined,
    };
  };
  try {
    return await runOnce(types);
  } catch (err) {
    if (options?.signal?.aborted || (err instanceof DOMException && err.name === 'AbortError')) {
      throw err;
    }
    if (types.length > 1 && types.includes('film')) {
      return await runOnce(['film']);
    }
    throw new Error('联想服务暂不可用');
  }
}

export async function fetchSearchRecommendations(): Promise<string[]> {
  if (demo()) return ['雨夜剧情向高分中字', '温泉旅馆复古暖光', '办公室高冷反差', '星野葵 4K 代表作'];
  try {
    const res = await transport.request<{ items?: Array<string | { q?: string; query?: string; label?: string }> }>(
      '/api/v1/search/recommendations',
    );
    return (res.items || [])
      .map((x) => (typeof x === 'string' ? x : x.q || x.query || x.label || ''))
      .filter(Boolean);
  } catch {
    return ['2024年后 未看过 中字', '4K 破解', '暖光 剧情'];
  }
}

export async function fetchSearchHistory(): Promise<string[]> {
  if (demo()) return ['雨夜剧情', 'AMN-301', '温泉旅馆'];
  try {
    const res = await transport.request<{ items?: Array<string | { q?: string; query?: string }> }>('/api/v1/search/history');
    return (res.items || []).map((x) => (typeof x === 'string' ? x : x.q || x.query || '')).filter(Boolean);
  } catch {
    return [];
  }
}

export async function recordSearchHistory(q: string): Promise<void> {
  const trimmed = q.trim();
  if (!trimmed || demo()) return;
  try {
    await transport.request('/api/v1/search/history', {
      method: 'POST',
      body: JSON.stringify({ q: trimmed }),
    });
  } catch {
    // non-fatal
  }
}

export async function deleteSearchHistory(q = ''): Promise<void> {
  if (demo()) return;
  const suffix = q.trim() ? `?q=${encodeURIComponent(q.trim())}` : '';
  await transport.request(`/api/v1/search/history${suffix}`, { method: 'DELETE' });
}

export async function fetchSearchExpand(q: string, options?: { signal?: AbortSignal }): Promise<SearchExpandNearRow[]> {
  const trimmed = q.trim();
  if (!trimmed || demo()) return [];
  try {
    const res = await transport.request<{ missing?: Array<Record<string, unknown>> }>(
      `/api/v1/search/expand?q=${encodeURIComponent(trimmed)}`,
      { signal: options?.signal },
    );
    return (Array.isArray(res.missing) ? res.missing : [])
      .map((it) => ({
        kind: String(it.kind || 'tag'),
        target: String(it.target || ''),
        films: Number(it.films || 0),
        near: it.near ? String(it.near) : undefined,
      }))
      .filter((x) => x.target && x.films > 0)
      .slice(0, 2);
  } catch {
    return [];
  }
}

export async function fetchSearchAliases(): Promise<SearchAliasItem[]> {
  if (demo()) {
    return [
      { alias: '职场', target: '办公室', kind: 'tag', source: 'user' },
      { alias: '胶片', target: '暖光胶片', kind: 'tag', source: 'builtin' },
    ];
  }
  const res = await transport.request<{ items?: SearchAliasItem[] }>('/api/user/search/aliases');
  return Array.isArray(res.items) ? res.items : [];
}

export async function addSearchAlias(alias: string, target: string, kind = 'tag'): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/search/aliases', {
    method: 'POST',
    body: JSON.stringify({ alias, target, kind }),
  });
}

export interface FetchRadarOptions {
  compact?: boolean;
  take?: number;
  signal?: AbortSignal;
}

export type RadarResponseWithTotal = RadarResponse & {
  items_total?: number;
};

export async function fetchRadar(
  tab = 'all',
  actorId = 0,
  collection = false,
  actorName = '',
  options?: FetchRadarOptions,
): Promise<RadarResponseWithTotal> {
  const sp = new URLSearchParams({ tab, include_picks: 'true' });
  const isSingleCollection = (actorId > 0 || Boolean(actorName)) && collection;
  if (isSingleCollection) sp.set('collection', 'true');
  if (actorName) sp.set('actor_name', actorName);
  if (actorId > 0) sp.set('actor_id', String(actorId));
  if (options?.compact !== false) sp.set('compact', '1');
  if (
    isSingleCollection &&
    typeof options?.take === 'number' &&
    Number.isFinite(options.take) &&
    options.take > 0
  ) {
    sp.set('take', String(Math.floor(options.take)));
  }
  const res: RadarResponseWithTotal & {
    regular_items?: RadarResponse['items'];
    folded_compilations?: RadarResponse['items'];
  } = demo() ? {
    ...DEMO_RADAR,
    noise_items: actorId && actorId !== 1 ? [] : [
      { number: 'BEST-901', title: '年度精选 12 小时合集', actor_id: 1, actor_name: '星野葵', noise_reason: '合集/精选', state: 'new' },
    ],
  } : await transport.request(
    `/api/user/radar?${sp.toString()}`,
    options?.signal ? { signal: options.signal } : undefined,
  );

  // noise_items 只含前 80 部，展开时沿用同一次响应中的完整合集和当前演员范围。
  if (res.folded_compilations && (res.noise_count ?? 0) > (res.noise_items?.length ?? 0)) {
    res.noise_items = res.folded_compilations.filter(it => actorName ? it.actor_name === actorName : !actorId || it.actor_id === actorId)
      .sort((a, b) => (b.release_date || '').localeCompare(a.release_date || '') || b.number.localeCompare(a.number));
  }
  // 旧兼容层把已入库也计入 all，并同时下发未分桶全集。新版直接采用服务端的精确计数。
  const counts = res.tab_counts;
  if (!counts || !('owned' in counts) || 'missing_new' in counts) return res;
  const missing = (res.regular_items ?? res.items)
    .filter(it => !it.owned && (!actorId || it.actor_id === actorId))
    .map(it => ({ ...it, bucket: it.bucket === 'new' ? 'missing_new' : it.bucket === 'missing' ? 'missing_old' : it.bucket }));
  const groups: Record<string, RadarResponse['items']> = {
    all: missing, upcoming: missing.filter(it => it.bucket === 'upcoming'),
    missing_new: missing.filter(it => it.bucket === 'missing_new'),
    missing_old: missing.filter(it => it.bucket === 'missing_old'),
    wanted: missing.filter(it => it.state === 'wanted'),
  };
  const groupItems = groups[tab] ?? missing;
  return {
    ...res, legacyBuckets: true, items: groupItems, items_total: groupItems.length,
    noise_count: res.noise_items?.length ?? res.noise_count,
    tab_counts: Object.fromEntries(Object.entries(groups).map(([key, items]) => [key, items.length])),
  };
}

export async function triggerRadarSync(actorId: number, mode: 'full' | 'incremental', names?: string[]) {
  const res = await transport.request<{
    ok: boolean; error?: string; actors_checked?: number; discovered?: number; enqueued_to_pool?: number;
  }>(names ? '/api/v1/radar/check-selected' : '/api/user/radar/sync', {
    method: 'POST', body: JSON.stringify(names ? { names } : { actor_id: actorId, mode }), timeoutMs: 120000,
  });
  if (res.ok === false) throw new Error(res.error || '同步启动失败，请检查雷达配置');
  return res;
}

export async function toggleRadarFollow(actorId: number, follow: boolean, name?: string): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/radar/follow', {
    method: 'POST',
    body: JSON.stringify({ actor_id: actorId, name, action: follow ? 'add' : 'remove' }),
  });
}

export async function chooseActorWork(actor: string, number: string, action: 'pick' | 'ignored' | 'wanted' | 'new') {
  return transport.request<{ ok: boolean }>('/api/user/radar/collection-choice', {
    method: 'POST', body: JSON.stringify({ actor, number, action }),
  });
}

export async function setRadarItemState(number: string, actorId: number, state: 'legit' | 'ignored' | 'new' | 'wanted' | 'promoted_regular'): Promise<void> {
  if (demo()) return;
  const res = await transport.request<{ ok: boolean; updated?: number; error?: string }>('/api/user/radar/state', {
    method: 'POST',
    body: JSON.stringify({ number, actor_id: actorId, state }),
  });
  if (res.ok === false || res.updated === 0) throw new Error(res.error || '条目未更新，请刷新雷达后重试');
}

export interface ShortsPoolFilter {
  mode?: 'highlights' | 'cn_clips';
  allow_cloud?: boolean;
  group_key?: string;
  content_type?: string;
  creator_id?: number;
  play_full?: boolean;
  max_dur_sec?: number;
  plib?: string[];
  pstate?: '' | 'unwatched' | 'fav' | 'watched';
  pactor?: string;
  ptag?: string;
  pyear_from?: string;
  pyear_to?: string;
  pmin_score?: number;
  dur?: number;
  seed?: number;
}

export async function fetchShorts(limit = 24, filter?: ShortsPoolFilter): Promise<ShortsItem[]> {
  if (demo()) return DEMO_SHORTS;
  const sp = new URLSearchParams({ limit: String(limit) });
  if (filter) {
    if (filter.mode && filter.mode !== 'highlights') sp.set('mode', filter.mode);
    if (filter.allow_cloud) sp.set('allow_cloud', 'true');
    if (filter.group_key?.trim()) sp.set('group_key', filter.group_key.trim());
    if (filter.content_type?.trim()) sp.set('content_type', filter.content_type.trim());
    if (filter.creator_id && filter.creator_id > 0) sp.set('creator_id', String(filter.creator_id));
    if (filter.play_full) sp.set('play_full', 'true');
    if (filter.max_dur_sec && filter.max_dur_sec > 0) sp.set('max_dur_sec', String(filter.max_dur_sec));
    if (filter.plib && filter.plib.length > 0) sp.set('plib', filter.plib.join(','));
    if (filter.pstate) sp.set('pstate', filter.pstate);
    if (filter.pactor?.trim()) sp.set('pactor', filter.pactor.trim());
    if (filter.ptag?.trim()) sp.set('ptag', filter.ptag.trim());
    if (filter.pyear_from && /^\d{4}$/.test(filter.pyear_from.trim())) sp.set('pyear_from', filter.pyear_from.trim());
    if (filter.pyear_to && /^\d{4}$/.test(filter.pyear_to.trim())) sp.set('pyear_to', filter.pyear_to.trim());
    if (filter.pmin_score && filter.pmin_score > 0) sp.set('pmin_score', String(filter.pmin_score));
    if (filter.dur && filter.dur >= 5) sp.set('dur', String(filter.dur));
    if (filter.seed && filter.seed > 0) sp.set('seed', String(filter.seed));
  }
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>(`/api/user/shorts?${sp.toString()}`);
  const list = Array.isArray(res.items) ? res.items : [];
  return list.map((it) => ({
    meta_id: Number(it.meta_id ?? it.item_id ?? it.id ?? 0),
    canonical_key: typeof it.canonical_key === 'string' ? it.canonical_key : undefined,
    file_id: typeof it.file_id === 'number' ? it.file_id : undefined,
    file_key: typeof it.file_key === 'string' ? it.file_key : undefined,
    number: String(it.number || it.canonical_key || ''),
    title: String(it.title || it.number || ''),
    chapter_title: typeof it.chapter_title === 'string' ? it.chapter_title : undefined,
    start: Number(it.start ?? it.start_sec ?? 0),
    dur: Number(it.dur ?? it.duration_sec ?? 25),
    runtime: typeof it.runtime === 'number' ? it.runtime : undefined,
    score: typeof it.score === 'number' ? it.score : undefined,
    poster: typeof it.poster === 'string' ? it.poster : undefined,
    thumb: typeof it.thumb === 'string' ? it.thumb : (typeof it.cover === 'string' ? it.cover : undefined),
    cover: typeof it.cover === 'string' ? it.cover : undefined,
    play_direct: typeof it.play_direct === 'string' ? it.play_direct : undefined,
    play_remux: typeof it.play_remux === 'string' ? it.play_remux : undefined,
    hardsub: Boolean(it.hardsub),
    wave_slot: String(it.wave_slot ?? 2),
    actor: typeof it.actor === 'string' ? it.actor : undefined,
    actor_img: typeof it.actor_img === 'string' ? it.actor_img : undefined,
    actor_id: typeof it.actor_id === 'number' ? it.actor_id : undefined,
    palette: it.palette as ShortsItem['palette'],
    cues: Array.isArray(it.cues) ? (it.cues as ShortsItem['cues']) : undefined,
    full_play: Boolean(it.full_play),
    content_type: typeof it.content_type === 'string' ? it.content_type : undefined,
  }));
}

export async function sendShortsFeedback(payload: {
  canonical_key: string;
  event: 'skip_fast' | 'complete' | 'like' | 'jump_full';
  watch_ms?: number;
  heat_level?: string;
}) {
  if (demo() || !payload.canonical_key) return 0;
  const level = Number(payload.heat_level);
  const { event, ...body } = payload;
  const result = await transport.request<{ feedback_id?: number }>('/api/v1/shorts/feedback', {
    method: 'POST',
    body: JSON.stringify({ ...body, action: event, heat_level: [1, 2, 3, 4].includes(level) ? level : 2 }),
  });
  return result.feedback_id || 0;
}

export async function withdrawShortLike(feedback_id: number, canonical_key: string) {
  if (demo()) return;
  await transport.request('/api/v1/shorts/feedback/withdraw', {
    method: 'POST', body: JSON.stringify({ feedback_id, canonical_key }),
  });
}

export async function fetchMinePage(
  kind: 'favorites' | 'history' | 'watch_later', offset: number,
  order: 'recent' | 'plays' = 'recent', q = '', unfinished = false,
): Promise<{ items: MediaItem[]; total: number }> {
  const limit = 120;
  if (demo()) {
    const data = kind === 'history' ? await fetchHistory(order) :
      kind === 'favorites' ? await fetchFavorites() : await fetchWatchLater();
    const list = data.filter(m => {
      const finished = m.finished ?? (!!m.duration && (m.position ?? 0) / m.duration >= 0.95);
      return !(unfinished && finished) &&
        [m.number, m.title, ...(m.actors ?? [])].some(s => String(s || '').toLowerCase().includes(q.toLowerCase()));
    });
    return { items: list.slice(offset, offset + limit), total: list.length };
  }
  if (kind === 'watch_later') return fetchBrowse({ watchLater: true, limit, offset });
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (kind === 'favorites') params.set('visible', '1');
  else {
    params.set('order', order);
    if (q) params.set('q', q);
    if (unfinished) params.set('unfinished', '1');
  }
  return transport.request(`/api/user/${kind}?${params}`);
}

export async function fetchFavorites(): Promise<MediaItem[]> {
  if (demo()) return DEMO_ITEMS.filter((m) => m.favorite);
  const res = await transport.request<{ items?: MediaItem[] }>('/api/user/favorites?limit=120');
  return Array.isArray(res.items) ? res.items : [];
}

/** watch_later 接口仅返 ids，通过 browse?watchlater=1 获取完整影片卡 */
export async function fetchWatchLater(): Promise<MediaItem[]> {
  if (demo()) return DEMO_ITEMS.filter((m) => m.watch_later);
  const res = await fetchBrowse({ watchLater: true, limit: 120, offset: 0 });
  return res.items ?? [];
}

export async function fetchHistory(order: 'recent' | 'plays' = 'recent'): Promise<MediaItem[]> {
  if (demo()) return DEMO_ITEMS.filter((m) => (m.position || 0) > 0);
  const res = await transport.request<{ items?: MediaItem[] }>(`/api/user/history?limit=120&order=${order}`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function deleteHistoryItem(itemId: number): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/history/${itemId}`, { method: 'DELETE' });
}

export async function clearHistory(): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/history', { method: 'DELETE' });
}

export async function fetchCollections(): Promise<CollectionItem[]> {
  if (demo()) return DEMO_COLLECTIONS;
  const res = await transport.request<{ items?: CollectionItem[] }>('/api/user/collections');
  return (res.items ?? []).map((c) => ({ ...c, count: c.count ?? c.n ?? 0 }));
}

export async function createCollection(name: string): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/collections', {
    method: 'POST',
    body: JSON.stringify({ name }),
  });
}

export async function renameCollection(id: number, name: string): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/collections/${id}`, {
    method: 'PUT',
    body: JSON.stringify({ name }),
  });
}

export async function deleteCollection(id: number): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/collections/${id}`, { method: 'DELETE' });
}

/** 对齐 collections/server_ext.py: PUT /api/user/collections/of/{id} body = { ids } */
export async function setItemCollections(metadataId: number, ids: number[], previousIds?: number[]): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/collections/of/${metadataId}`, {
    method: 'PUT',
    body: JSON.stringify({ ids, previous_ids: previousIds }),
  });
}

export async function fetchTaste(): Promise<TasteResponse> {
  if (demo()) return DEMO_TASTE;
  return transport.request<TasteResponse>('/api/user/taste?limit=12');
}

export async function setDailyPreset(preset: string, exploreRatio?: number): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/daily', {
    method: 'PUT',
    body: JSON.stringify(exploreRatio !== undefined ? { preset, explore_ratio: exploreRatio } : { preset }),
  });
}

export async function fetchStatsOverview(): Promise<StatsOverview> {
  if (demo()) return DEMO_STATS;
  const [s1, s2] = await Promise.allSettled([
    transport.request<StatsOverview>('/api/user/stats'),
    transport.request<{ data?: StatsOverview } & StatsOverview>('/api/user/stats/overview'),
  ]);
  const v2 = s2.status === 'fulfilled' ? (s2.value.data ?? s2.value) : {};
  return {
    ...(s1.status === 'fulfilled' ? s1.value : {}),
    ...v2,
  };
}

export async function fetchStatsCalendar(): Promise<CalendarDay[]> {
  if (demo()) return getDemoCalendar();
  const res = await transport.request<{
    days?: CalendarDay[];
    items?: CalendarDay[];
    data?: { days?: CalendarDay[]; items?: CalendarDay[] } | CalendarDay[];
  }>('/api/user/stats/calendar');
  if (Array.isArray(res.days)) return res.days;
  if (Array.isArray(res.items)) return res.items;
  if (Array.isArray(res.data)) return res.data;
  return res.data?.days ?? res.data?.items ?? [];
}

export async function fetchTierCurrent(): Promise<{ ok: boolean; data?: TierData; reason?: string }> {
  if (demo()) {
    return {
      ok: true,
      data: {
        total: 6,
        created_at: '2026-12-09',
        rows: [
          { key: 'S', label: '夯 · 顶级', color: '#D95382', items: DEMO_ITEMS.slice(0, 2) },
          { key: 'A', label: '顶级耐看', color: '#D4913B', items: DEMO_ITEMS.slice(2, 4) },
          { key: 'B', label: '人上人', color: '#4E7AE6', items: DEMO_ITEMS.slice(4, 5) },
          { key: 'C', label: 'NPC 常规', color: '#45B075', items: DEMO_ITEMS.slice(5, 6) },
          { key: 'D', label: '拉完了', color: '#726E7B', items: [] },
        ],
      },
    };
  }
  return transport.request('/api/user/tier/current');
}

export async function regenerateTier(): Promise<{ ok: boolean; data?: TierData; reason?: string }> {
  if (demo()) return fetchTierCurrent();
  return transport.request('/api/user/tier/generate', {
    method: 'POST',
    body: JSON.stringify({ kinds: ['film'], rated_days: 0 }),
  });
}

export async function fetchAiConfig(): Promise<AiConfigData> {
  if (demo()) return DEMO_AI_CONFIG;
  const res = await transport.request<{ config?: AiConfigData }>('/api/user/ai/config');
  return res.config ?? DEMO_AI_CONFIG;
}

export async function saveAiConfig(patch: Record<string, unknown>): Promise<AiConfigData> {
  if (demo()) return DEMO_AI_CONFIG;
  const res = await transport.request<{ config?: AiConfigData }>('/api/user/ai/config', {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
  return res.config ?? DEMO_AI_CONFIG;
}

export async function activateAiProfile(profileId: number): Promise<void> {
  if (demo()) return;
  await transport.request(`/api/user/ai/profiles/${profileId}/activate`, { method: 'POST', body: '{}' });
}

export async function testAiConfig(payload: { llm_base_url: string; llm_api_key?: string; llm_model: string }) {
  if (demo()) return { ok: true, latency_ms: 420, reply: 'OK (Preview)' };
  return transport.request<{ ok: boolean; latency_ms?: number; reply?: string; error?: string }>('/api/user/ai/test', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 25000,
  });
}

export async function fetchLlmUsage(): Promise<LlmUsageResp> {
  if (demo()) return DEMO_LLM_USAGE;
  return transport.request<LlmUsageResp>('/api/user/llm/usage');
}

export async function toggleLlmPause(paused: boolean): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/chapters/pause', {
    method: 'POST',
    body: JSON.stringify({ paused }),
  });
}

export interface FetchStorageReportOptions {
  refresh?: boolean;
  background?: boolean;
  signal?: AbortSignal;
}

export interface StorageReportStatusFields {
  refreshing?: boolean;
  measured_at?: string | null;
  stale?: boolean;
  disk_total_mb?: number | null;
}

export type StorageReportWithStatus = StorageReport & StorageReportStatusFields;
export type BackgroundStorageReport = Omit<StorageReport, 'total_mb'> & StorageReportStatusFields & {
  total_mb: number | null;
};

export async function fetchStorageReport(forceRefresh?: boolean): Promise<StorageReportWithStatus>;
export async function fetchStorageReport(options: FetchStorageReportOptions): Promise<BackgroundStorageReport>;
export async function fetchStorageReport(
  arg: boolean | FetchStorageReportOptions = false,
): Promise<StorageReportWithStatus | BackgroundStorageReport> {
  if (demo()) return DEMO_STORAGE;
  const opts: FetchStorageReportOptions =
    typeof arg === 'boolean' ? { refresh: arg, background: false } : arg;
  const sp = new URLSearchParams();
  if (opts.background) sp.set('background', '1');
  if (opts.refresh) sp.set('refresh', '1');
  const qs = sp.toString();
  const raw = await transport.request<{
    ok?: boolean;
    total_mb?: number | null;
    free_mb?: number | null;
    free_gb?: number | null;
    disk_total_mb?: number | null;
    reclaimable_mb?: number | null;
    protected_mb?: number | null;
    refreshing?: boolean;
    measured_at?: string | null;
    stale?: boolean;
    blocks?: StorageReport['blocks'];
    kinds?: StorageReport['blocks'];
    db_breakdown?: StorageReport['db_breakdown'];
  }>(`/api/v1/storage${qs ? `?${qs}` : ''}`, opts.signal ? { signal: opts.signal } : undefined);
  const freeMb =
    raw.free_mb !== undefined && raw.free_mb !== null && Number.isFinite(Number(raw.free_mb))
      ? Number(raw.free_mb)
      : undefined;
  const freeGb =
    raw.free_gb !== undefined && raw.free_gb !== null && Number.isFinite(Number(raw.free_gb))
      ? Number(raw.free_gb)
      : freeMb !== undefined
        ? Math.round((freeMb / 1024) * 10) / 10
        : undefined;
  const diskTotalMb =
    raw.disk_total_mb === null
      ? null
      : raw.disk_total_mb !== undefined && Number.isFinite(Number(raw.disk_total_mb))
        ? Number(raw.disk_total_mb)
        : undefined;
  const reclaimableMb =
    raw.reclaimable_mb !== undefined && raw.reclaimable_mb !== null && Number.isFinite(Number(raw.reclaimable_mb))
      ? Number(raw.reclaimable_mb)
      : undefined;
  const protectedMb =
    raw.protected_mb !== undefined && raw.protected_mb !== null && Number.isFinite(Number(raw.protected_mb))
      ? Number(raw.protected_mb)
      : undefined;
  const measuredAt =
    raw.measured_at === null
      ? null
      : typeof raw.measured_at === 'string'
        ? raw.measured_at
        : undefined;
  const totalMb: number | null =
    raw.total_mb === null || (opts.background && raw.total_mb === undefined && measuredAt === null)
      ? (opts.background ? null : 0)
      : Number(raw.total_mb ?? 0);
  const base = {
    ok: Boolean(raw.ok ?? true),
    free_mb: freeMb,
    free_gb: freeGb,
    reclaimable_mb: reclaimableMb,
    protected_mb: protectedMb,
    blocks: raw.blocks ?? raw.kinds ?? [],
    db_breakdown: raw.db_breakdown,
    ...(typeof raw.refreshing === 'boolean' ? { refreshing: raw.refreshing } : {}),
    ...(measuredAt !== undefined ? { measured_at: measuredAt } : {}),
    ...(typeof raw.stale === 'boolean' ? { stale: raw.stale } : {}),
    ...(diskTotalMb !== undefined ? { disk_total_mb: diskTotalMb } : {}),
  };
  return {
    ...base,
    total_mb: totalMb,
  };
}

export async function cleanStorageBlock(
  key: string,
  days?: number,
): Promise<{ ok?: boolean; freed_mb?: number; kept?: number; removed?: number }> {
  if (demo()) return { ok: true, freed_mb: 128 };
  const payload: { key: string; days?: number } = { key };
  if (typeof days === 'number' && Number.isFinite(days) && days > 0) {
    payload.days = Math.floor(days);
  }
  return transport.request('/api/v1/storage/clean', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchVisionEngineStatus(): Promise<{
  ok?: boolean;
  enabled?: boolean;
  idle_warmup?: boolean;
  ready?: boolean;
  indexed_movies?: number;
  indexed_stills?: number;
  catalog_items_with_stills?: number;
  device?: string;
  model_installed?: boolean;
  backfilling?: boolean;
  backfill?: {
    running?: boolean;
    total?: number;
    done?: number;
    indexed?: number;
    skipped_cloud?: number;
    errors?: number;
    current_number?: string;
  };
}> {
  if (demo()) {
    return {
      ok: true,
      enabled: true,
      idle_warmup: true,
      ready: true,
      indexed_movies: 420,
      indexed_stills: 4820,
      catalog_items_with_stills: 500,
      device: 'CPU / ONNX',
      model_installed: true,
      backfilling: false,
      backfill: { running: false, total: 0, done: 0, indexed: 0, skipped_cloud: 0, errors: 0 },
    };
  }
  return transport.request('/api/user/vision/engine');
}

export async function toggleVisionEngine(enable: boolean): Promise<void> {
  if (demo()) return;
  await transport.request(enable ? '/api/user/vision/engine/enable' : '/api/user/vision/engine/disable', {
    method: 'POST',
    body: '{}',
  });
}

export async function updateVisionEngineSettings(payload: { enabled?: boolean; idle_warmup?: boolean }): Promise<void> {
  if (demo()) return;
  await transport.request('/api/user/vision/engine/settings', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function triggerVisionBackfill(stop = false, limit = 100): Promise<void> {
  if (demo()) return;
  await transport.request(stop ? '/api/user/vision/engine/backfill/stop' : '/api/user/vision/engine/backfill', {
    method: 'POST',
    body: stop ? '{}' : JSON.stringify({ limit }),
  });
}

export async function fetchSubtitleHealth(): Promise<{
  total?: number;
  with_sub?: number;
  missing?: number;
  queue_pending?: number;
}> {
  if (demo()) return { total: 4163, with_sub: 3420, missing: 743, queue_pending: 18 };
  return transport.request('/api/user/subtitles/health');
}

export async function fetchUpgradeStatus(): Promise<{
  version?: string;
  latest?: string;
  state?: string;
  note?: string;
}> {
  if (demo()) return { version: '1.0.1', latest: '1.0.1', state: 'idle', note: '已是最新版本' };
  const res = await transport.request<{
    server?: { version?: string; latest?: string };
    client?: { latest?: string };
    checked_at?: string;
  }>('/api/v1/update/manifest');
  return {
    version: res.server?.version || '1.0.1',
    latest: res.server?.latest || res.client?.latest || res.server?.version || '1.0.1',
    state: 'ok',
    note: res.checked_at ? `最近检查：${res.checked_at}` : '已对接统一版本清单',
  };
}

export async function exportBackupJson(): Promise<string> {
  if (demo()) {
    return JSON.stringify({ exported_at: new Date().toISOString(), mode: 'preview', items: DEMO_ITEMS.length }, null, 2);
  }
  const data = await transport.request<unknown>('/api/v1/backup/export');
  return typeof data === 'string' ? data : JSON.stringify(data, null, 2);
}
