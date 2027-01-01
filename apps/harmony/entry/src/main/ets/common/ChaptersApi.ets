import { HttpError, httpDelete, httpGet, httpGetBytes, httpPost, httpPut } from './Http';
import { pageSession } from './PageCache';
import { AccountSession, Store } from './Store';
import { MediaItem, MediaPalette } from './Types';
import { safeItems } from './Safe';

export interface MediaChapter {
  idx: number;
  start_ms: number;
  end_ms: number;
  kind: string;       // 'plot' | 'nsfw'
  title: string;
  detail: string;
  quote_line: number;
  quote_ms: number;
  quote_text: string;
  spoiler: boolean;
  thumb_ms: number;
  thumb: string;
}

export interface PlotTagItem {
  id: number;
  name: string;
  tag?: string;
  isFavorite?: boolean;
  category?: string;
  status?: string;
  count?: number;
  film_count?: number;
  scene_count?: number;
  sample_mid?: number;
  hook_quote?: string;
  cover?: string;
  covers?: string[];
}

export interface ChaptersPayload {
  ok: boolean;
  metadata_id: number;
  status: string;     // 'none' | 'analyzing' | 'done' | 'no_sub' | 'no_plot' | 'too_long' | 'failed'
  summary: string;
  source: string;
  error: string;
  tags: PlotTagItem[];
  chapters: MediaChapter[];
  llm_configured: boolean;
  paused: boolean;
}

export interface PlotTagsListResp {
  ok: boolean;
  items: PlotTagItem[];
  total: number;
}

export interface PlotTagSceneItem {
  metadata_id: number;
  canonical_key?: string;
  number: string;
  title: string;
  actors: string[];
  studio: string;
  score: number;
  poster: string;
  fanart: string;
  chapter_idx: number;
  chapter_title: string;
  start_ms: number;
  end_ms: number;
  kind: string;
  quote_text: string;
  detail: string;
  thumb: string;
  match_score?: number;
}

export interface ChapterTargetResp {
  ok?: boolean;
  file_key?: string;
  metadata_id?: number;
  canonical_key?: string;
  reason?: string;
  message?: string;
}

export interface PlotTagMediaResp {
  ok: boolean;
  tag: PlotTagItem;
  scenes?: PlotTagSceneItem[];
  items: MediaItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface AiProviderPreset {
  name: string;
  base_url: string;
  models: string[];
  default_model: string;
  price_in_per_m?: number;
  price_out_per_m?: number;
}

export interface LlmProfileItem {
  id: number;
  name: string;
  base_url: string;
  api_key_set: boolean;
  api_key_hint: string;
  model: string;
  price_in: number;
  price_out: number;
  updated_at?: string;
  active?: boolean;
}

export interface AiConfigData {
  llm_base_url: string;
  llm_api_key_set: boolean;
  llm_api_key_hint: string;
  llm_model: string;
  llm_price_in: number;
  llm_price_out: number;
  daily_max_films: number;
  daily_max_tokens: number;
  warm_mode: string;
  backfill_offpeak_only?: boolean;
  paused: boolean;
  pause_reason: string;
  llm_configured: boolean;
  asr_base_url: string;
  asr_api_key_set: boolean;
  asr_api_key_hint: string;
  asr_model: string;
  ml_endpoint: string;
  radar_proxy: string;
  active_profile_id?: number;
  active_profile_name?: string;
  profiles?: LlmProfileItem[];
  is_v1?: boolean;
  presets?: AiProviderPreset[];
  daily_light_token_limit?: number;
  window_start_hour?: number;
  window_end_hour?: number;
}

export interface AiConfigResp {
  ok: boolean;
  config: AiConfigData;
}

export interface UsageBucket {
  films: number;
  calls?: number;
  tok_in?: number;
  tokens: number;
  tok_cached?: number;
  cost: number;
}

export interface UsagePricingInfo {
  price_in: number;
  price_out: number;
  eff_price_in?: number;
  eff_price_out?: number;
  model: string;
  note: string;
  cache_discount: number;
  supports_offpeak?: boolean;
  is_offpeak_now?: boolean;
}

export interface UsageFeatureBucket {
  key: string;
  label: string;
  calls: number;
  tokens: number;
  cost: number;
  share: number;
}

export interface AiPriceHintResp {
  ok: boolean;
  model?: string;
  price_in: number;
  price_out: number;
  note: string;
  currency?: string;
}

export interface RecalcCostResp {
  ok: boolean;
  updated_rows: number;
  total_cost: number;
  error?: string;
}

export interface LlmPoolUsage {
  calls: number;
  items_count: number;
  item_limit: number;
  tok_in: number;
  tok_out: number;
  tok_total: number;
  tokens: number;
  token_limit: number;
  cost_usd: number;
}

export interface UsageLimits {
  daily_max_films: number;
  daily_max_tokens: number;
}

export interface BackfillLogItem {
  number: string;
  status: string;
  detail: string;
}

export interface BackfillState {
  status: string;
  total: number;
  done: number;
  skipped: number;
  failed: number;
  updated_at?: string;
  running?: boolean;
  waiting_offpeak?: boolean;
  wait_note?: string;
  current_mid?: number;
  current_number?: string;
  current_stage?: string;
  last_status?: string;
  last_error?: string;
  recent_log?: BackfillLogItem[];
}

export interface BackfillStartResp {
  ok: boolean;
  status?: string;
  limit?: number;
  message?: string;
  error?: string;
  already_running?: boolean;
  running?: boolean;
  total?: number;
}

export interface UsageLogRow {
  id: number;
  metadata_id: number;
  number?: string;
  title?: string;
  model: string;
  tok_in: number;
  tok_out: number;
  tok_cached?: number;
  cost: number;
  status: string;
  feature?: string;
  feature_key?: string;
  feature_label?: string;
  note?: string;
  error: string;
  created_at: string;
}

export interface AnalyzedFilmItem {
  id?: number;
  metadata_id: number;
  number: string;
  title: string;
  story_title?: string;
  story_epigraph?: string;
  story_updated_at?: string;
  actors?: string[];
  poster: string;
  fanart: string;
  summary: string;
  chapter_count: number;
  has_story: boolean;
  tags: string[];
  updated_at: string;
}

export interface AnalyzedMoodCounts {
  dialogue: number;
  long: number;
  recent: number;
  favorite: number;
}

export interface AnalyzedFilmsResp {
  ok: boolean;
  total: number;
  story_total?: number;
  unwritten_total?: number;
  mood_counts?: AnalyzedMoodCounts;
  items: AnalyzedFilmItem[];
}

export interface LlmUsageResp {
  ok: boolean;
  is_v1?: boolean;
  currency?: string;
  pricing?: UsagePricingInfo;
  today: UsageBucket;
  month30: UsageBucket;
  all_time?: UsageBucket;
  by_feature_today?: UsageFeatureBucket[];
  by_feature_30d?: UsageFeatureBucket[];
  by_task_all_time?: UsageFeatureBucket[];
  limits: UsageLimits;
  paused: boolean;
  pause_reason: string;
  circuit_tripped?: boolean;
  trip_reason?: string;
  in_time_window?: boolean;
  today_light_pool?: LlmPoolUsage;
  today_backfill_pool?: LlmPoolUsage;
  analyzed_total: number;
  backfill: BackfillState;
  recent: UsageLogRow[];
}

export interface BackfillEstimateResp {
  ok: boolean;
  candidate_films: number;
  est_tokens: number;
  est_cost_usd: number;
  daily_max_films: number;
  pending_total?: number;
  batch_count?: number;
  est_cny?: number;
  currency?: string;
  error?: string;
  detail?: string;
}

export interface StoryModeParams {
  metaId: number;
  title: string;
  number: string;
  fanart: string;
  poster: string;
  palette?: MediaPalette;
}

export interface PlotTagPageParams {
  tagId?: number;
  tagName?: string;
}

export interface StoryPassage {
  number: number;
  title: string;
  narration: string;
  start_ms: number;
}

export interface StoryReading {
  style: string;
  previous: boolean;
  passages: StoryPassage[];
}

export interface ChapterVoice {
  position: number;
  origin: string;
  selected: string;
  saved: string[];
}

export interface StoryPage {
  voice?: ChapterVoice;
  idx: number;
  inline_dialogue?: boolean;
  readings?: StoryReading[];
  start_ms: number;
  end_ms?: number;
  kind?: string;
  spoiler?: boolean;
  pov?: string;       // 'third' | 'female' | 'male'
  tone?: string;
  epigraph?: string;
  title: string;
  context: string;
  narration: string;
  quote: string;
  thumb: string;
  frames?: string[];
  clip?: string;
  frame_clips?: string[];
}

export interface StoryScriptResp {
  voice_revision?: string;
  pending?: boolean;
  job_id?: string;
  total?: number;
  written?: number;
  ok: boolean;
  metadata_id: number;
  style: string;
  story_title?: string;
  epigraph?: string;
  word_count?: number;
  cached: boolean;
  novelized: boolean;
  available_styles?: string[];
  reading?: string;
  previous?: boolean;
  active_revision?: string;
  previous_revision?: string;
  can_swap?: boolean;
  warning?: string;
  error?: string;
  pages: StoryPage[];
}

// Narration choices belong to the current reader and a specific revision.
export async function fetchStoryScript(
  mid: number,
  style: string = 'ultimate',
  regen: boolean = false,
  autoPreferCached: boolean = false,
  previous: boolean = false,
  revision: string = '',
  readOnly: boolean = false,
  progress?: (done: number, total: number) => void
): Promise<StoryScriptResp> {
  const qs: string = `?style=${encodeURIComponent(style)}&regen=${regen ? 1 : 0}&auto=${autoPreferCached ? 1 : 0}`
    + `&voices=1&previous=${previous ? 1 : 0}&read_only=${readOnly ? 1 : 0}&revision=${encodeURIComponent(revision)}`;
  const session: AccountSession = Store.I.captureSession();
  const url: string = `${Store.I.user}/api/user/story/${mid}`;
  const raw: string = await httpGet(`${url}${qs}&deferred=1`, Store.I.token, 90000);
  let data = JSON.parse(raw) as StoryScriptResp;
  while (data.pending === true) {
    const ticket: string = data.job_id || '';
    if (!ticket) {
      throw new Error('未取得写作进度');
    }
    if (progress) {
      progress(data.written || 0, data.total || 0);
    }
    await new Promise<void>((resolve) => { setTimeout(() => resolve(), 2400); });
    if (!Store.I.isSessionCurrent(session)) {
      throw new Error('登录状态已变化');
    }
    const status: string = await httpGet(`${url}?wait_for=${encodeURIComponent(ticket)}&read_only=1&voices=1`, Store.I.token);
    data = JSON.parse(status) as StoryScriptResp;
  }
  if (!Array.isArray(data.pages)) {
    data.pages = [];
  }
  return data;
}

interface VoiceStatus {
  pending?: boolean;
  job_id?: string;
  ok: boolean;
  detail?: string;
}

export async function switchChapterVoice(mid: number, style: string, revision: string, stamp: string,
  voice: ChapterVoice, target: string, write: boolean): Promise<string> {
  const session: AccountSession = Store.I.captureSession();
  const url: string = `${Store.I.user}/api/user/story/${mid}/voice`;
  let data = JSON.parse(await httpPost(url, Store.I.token, JSON.stringify({
    style: style, revision: revision, voice_revision: stamp, position: voice.position, pov: target, write: write
  }))) as VoiceStatus;
  while (data.pending) {
    const ticket: string = data.job_id || '';
    if (!ticket) return '没有取得进度，请稍后打开小说查看。';
    await new Promise<void>((resolve) => { setTimeout(() => resolve(), 1200); });
    if (!Store.I.isSessionCurrent(session)) throw new Error('登录状态已变化');
    data = JSON.parse(await httpGet(`${url}?wait_for=${encodeURIComponent(ticket)}`, Store.I.token)) as VoiceStatus;
  }
  return data.ok ? '' : (data.detail || '未能切换，原文仍保留。');
}

export async function swapStoryDrafts(mid: number, style: string, current: string, previous: string): Promise<void> {
  await httpPost(`${Store.I.user}/api/user/story/${mid}/swap`, Store.I.token, JSON.stringify({
    style: style, active_revision: current, previous_revision: previous
  }));
}

export const STORY_EXPORT_IMAGES_MARKER: string = '<meta name="avera-images" content="embedded">';
export const STORY_EXPORT_NO_IMAGES_MSG: string = '暂时没有可用插图。可在阅读页等插图显示后重试，或选纯文字。';

export class StoryExportError extends Error {
  kind: string;       // 'session_changed' | 'no_images' | 'auth' | 'not_found' | 'server' | 'network' | 'incomplete' | 'io' | 'unknown'

  constructor(kind: string, message: string) {
    super(message);
    this.kind = kind;
  }
}

export function hasEmbeddedImagesMarker(buf: ArrayBuffer): boolean {
  const markerLen: number = STORY_EXPORT_IMAGES_MARKER.length;
  if (!(buf instanceof ArrayBuffer) || buf.byteLength < markerLen) {
    return false;
  }
  const limit: number = Math.min(buf.byteLength, 250);
  const view: Uint8Array = new Uint8Array(buf, 0, limit);
  const maxStart: number = limit - markerLen;
  for (let i = 0; i <= maxStart; i++) {
    let matched: boolean = true;
    for (let j = 0; j < markerLen; j++) {
      if (view[i + j] !== STORY_EXPORT_IMAGES_MARKER.charCodeAt(j)) {
        matched = false;
        break;
      }
    }
    if (matched) {
      return true;
    }
  }
  return false;
}

export async function exportStoryFile(
  mid: number,
  style: string = 'light_novel',
  format: string = 'html',
  plotOnly: boolean = false,
  previous: boolean = false,
  revision: string = '',
  voiceRevision: string = '',
  illustrated: boolean = false
): Promise<ArrayBuffer> {
  if (mid <= 0) {
    throw new StoryExportError('not_found', '当前故事信息无效，请返回重试');
  }
  if (!Store.I.ready || Store.I.user.length === 0) {
    throw new StoryExportError('auth', '当前未连接服务器，请重新登录后重试');
  }
  const session: AccountSession = Store.I.captureSession();
  const startedPageSession: string = pageSession();
  const wantIllustrated: boolean = format === 'html' && illustrated;
  let qs: string = `?style=${encodeURIComponent(style)}&format=${encodeURIComponent(format)}&plot_only=${plotOnly ? 1 : 0}&previous=${previous ? 1 : 0}&revision=${encodeURIComponent(revision)}&voice_revision=${encodeURIComponent(voiceRevision)}`;
  if (wantIllustrated) {
    qs += '&illustrated=1';
  }
  let buf: ArrayBuffer;
  try {
    buf = await httpGetBytes(`${Store.I.user}/api/user/story/${mid}/export${qs}`, Store.I.token);
  } catch (error) {
    if (!Store.I.isSessionCurrent(session) || startedPageSession !== pageSession()) {
      throw new StoryExportError('session_changed', '账号已切换，请重新打开查看');
    }
    if (error instanceof HttpError) {
      if (error.code === -2) {
        throw new StoryExportError('session_changed', '账号已切换，请重新打开查看');
      }
      if (wantIllustrated && error.code === 422) {
        throw new StoryExportError('no_images', STORY_EXPORT_NO_IMAGES_MSG);
      }
      if (error.code === 401 || error.code === 403) {
        throw new StoryExportError('auth', '当前账号暂无导出权限，请重新登录后重试');
      }
      if (error.code === 404) {
        throw new StoryExportError('not_found', '当前故事暂不可导出，请刷新后重试');
      }
      if (error.code >= 500) {
        throw new StoryExportError('server', '服务端暂时无法完成导出，请稍后重试');
      }
      if (error.code < 0) {
        throw new StoryExportError('network', '网络连接异常，导出未完成，请稍后重试');
      }
    }
    throw new StoryExportError('unknown', '导出失败，请稍后重试');
  }
  if (!Store.I.isSessionCurrent(session) || startedPageSession !== pageSession()) {
    throw new StoryExportError('session_changed', '账号已切换，请重新打开查看');
  }
  if (!(buf instanceof ArrayBuffer) || buf.byteLength <= 0) {
    throw new StoryExportError('incomplete', '导出内容不完整，请稍后重试');
  }
  if (wantIllustrated && !hasEmbeddedImagesMarker(buf)) {
    throw new StoryExportError('no_images', STORY_EXPORT_NO_IMAGES_MSG);
  }
  return buf;
}

export function formatMs(ms: number): string {
  const sec: number = Math.max(0, Math.floor(ms / 1000));
  const h: number = Math.floor(sec / 3600);
  const m: number = Math.floor((sec % 3600) / 60);
  const s: number = sec % 60;
  const mm: string = m < 10 ? `0${m}` : `${m}`;
  const ss: string = s < 10 ? `0${s}` : `${s}`;
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function emptyChapters(mid: number = 0): ChaptersPayload {
  return {
    ok: false, metadata_id: mid, status: 'none', summary: '', source: '', error: '',
    tags: [], chapters: [], llm_configured: false, paused: false
  };
}

export async function fetchChapters(mid: number): Promise<ChaptersPayload> {
  if (mid <= 0 || !Store.I.ready) {
    return emptyChapters(mid);
  }
  const raw: string = await httpGet(`${Store.I.user}/api/user/chapters/${mid}`, Store.I.token);
  const parsed = JSON.parse(raw) as ChaptersPayload;
  if (!Array.isArray(parsed.chapters)) {
    parsed.chapters = [];
  }
  if (!Array.isArray(parsed.tags)) {
    parsed.tags = [];
  }
  return parsed;
}

export async function triggerChapterAnalyze(mid: number, force: boolean = false): Promise<ChaptersPayload> {
  const raw: string = await httpPost(`${Store.I.user}/api/user/chapters/analyze`, Store.I.token,
    JSON.stringify({ metadata_id: mid, force: force }));
  return JSON.parse(raw) as ChaptersPayload;
}

function cleanStr(v: string | undefined | null): string {
  return typeof v === 'string' ? v.trim() : '';
}

function cleanNum(v: number | undefined | null): number {
  if (v === undefined || v === null) {
    return 0;
  }
  const n: number = Number(v);
  return Number.isNaN(n) ? 0 : n;
}

export function collectPlotCovers(covers?: string[], fallbackCover?: string): string[] {
  const out: string[] = [];
  if (Array.isArray(covers)) {
    for (let i = 0; i < covers.length; i++) {
      const u: string = cleanStr(covers[i]);
      if (u.length > 0 && out.indexOf(u) < 0) {
        out.push(u);
      }
    }
  }
  const fb: string = cleanStr(fallbackCover);
  if (fb.length > 0 && out.indexOf(fb) < 0) {
    out.push(fb);
  }
  return out;
}

export function plotTagDisplayCount(t: PlotTagItem): number {
  const filmCnt: number = cleanNum(t.film_count);
  if (filmCnt > 0) {
    return filmCnt;
  }
  const cnt: number = cleanNum(t.count);
  if (cnt > 0) {
    return cnt;
  }
  const sceneCnt: number = cleanNum(t.scene_count);
  return sceneCnt > 0 ? sceneCnt : 0;
}

function normalizePlotTag(raw: PlotTagItem): PlotTagItem {
  const nameRaw: string = cleanStr(raw.name);
  const tagRaw: string = cleanStr(raw.tag);
  const covers: string[] = collectPlotCovers(raw.covers, raw.cover);
  const filmCnt: number = raw.film_count !== undefined && raw.film_count !== null ? cleanNum(raw.film_count) : -1;
  const sceneCnt: number = raw.scene_count !== undefined && raw.scene_count !== null ? cleanNum(raw.scene_count) : -1;
  const rawCnt: number = raw.count !== undefined && raw.count !== null ? cleanNum(raw.count) : -1;
  const effCnt: number = rawCnt >= 0 ? rawCnt : (filmCnt >= 0 ? filmCnt : (sceneCnt >= 0 ? sceneCnt : 0));
  const out: PlotTagItem = {
    id: cleanNum(raw.id),
    name: nameRaw.length > 0 ? nameRaw : tagRaw,
    tag: tagRaw.length > 0 ? tagRaw : nameRaw,
    category: raw.category,
    status: raw.status,
    count: effCnt,
    isFavorite: raw.isFavorite === true,
    film_count: filmCnt >= 0 ? filmCnt : undefined,
    scene_count: sceneCnt >= 0 ? sceneCnt : undefined,
    sample_mid: raw.sample_mid,
    hook_quote: cleanStr(raw.hook_quote),
    cover: covers.length > 0 ? covers[0] : '',
    covers: covers
  };
  return out;
}

function normalizePlotScene(raw: PlotTagSceneItem): PlotTagSceneItem {
  const actors: string[] = [];
  if (Array.isArray(raw.actors)) {
    for (let i = 0; i < raw.actors.length; i++) {
      const a: string = cleanStr(raw.actors[i]);
      if (a.length > 0) {
        actors.push(a);
      }
    }
  }
  const out: PlotTagSceneItem = {
    metadata_id: cleanNum(raw.metadata_id),
    canonical_key: cleanStr(raw.canonical_key),
    number: cleanStr(raw.number),
    title: cleanStr(raw.title),
    actors: actors,
    studio: cleanStr(raw.studio),
    score: cleanNum(raw.score),
    poster: cleanStr(raw.poster),
    fanart: cleanStr(raw.fanart),
    chapter_idx: cleanNum(raw.chapter_idx),
    chapter_title: cleanStr(raw.chapter_title),
    start_ms: cleanNum(raw.start_ms),
    end_ms: cleanNum(raw.end_ms),
    kind: cleanStr(raw.kind),
    quote_text: cleanStr(raw.quote_text),
    detail: cleanStr(raw.detail),
    thumb: cleanStr(raw.thumb),
    match_score: raw.match_score
  };
  return out;
}

export async function fetchPlotTags(featured: boolean = false, limit: number = 60, q: string = ''): Promise<PlotTagItem[]> {
  if (!Store.I.ready) {
    return [];
  }
  const qs: string = `?featured=${featured ? 1 : 0}&limit=${limit}` + (q.length > 0 ? `&q=${encodeURIComponent(q)}` : '');
  const raw: string = await httpGet(`${Store.I.user}/api/user/plot-tags${qs}`, Store.I.token);
  const data = JSON.parse(raw) as PlotTagsListResp;
  if (!Array.isArray(data.items)) {
    return [];
  }
  const out: PlotTagItem[] = [];
  for (let i = 0; i < data.items.length; i++) {
    const item: PlotTagItem = normalizePlotTag(data.items[i]);
    if (item.id > 0 && item.name.length > 0) {
      out.push(item);
    }
  }
  return out;
}

export async function fetchPlotTagMedia(tagId: number, page: number = 1, pageSize: number = 30): Promise<PlotTagMediaResp> {
  const raw: string = await httpGet(
    `${Store.I.user}/api/user/plot-tags/${tagId}/media?page=${page}&page_size=${pageSize}`, Store.I.token);
  const data = JSON.parse(raw) as PlotTagMediaResp;
  data.items = safeItems(data.items);
  const normScenes: PlotTagSceneItem[] = [];
  if (Array.isArray(data.scenes)) {
    for (let i = 0; i < data.scenes.length; i++) {
      normScenes.push(normalizePlotScene(data.scenes[i]));
    }
  }
  data.scenes = normScenes;
  if (data.tag !== undefined && data.tag !== null) {
    data.tag = normalizePlotTag(data.tag);
  }
  return data;
}

export async function fetchChapterTarget(mid: number): Promise<ChapterTargetResp> {
  if (mid <= 0 || !Store.I.ready) {
    const empty: ChapterTargetResp = { ok: false, file_key: '' };
    return empty;
  }
  const raw: string = await httpGet(`${Store.I.user}/api/v1/memories/${mid}/chapter-target`, Store.I.token, 10000);
  const data = JSON.parse(raw) as ChapterTargetResp;
  const out: ChapterTargetResp = {
    ok: data.ok === true,
    file_key: cleanStr(data.file_key),
    metadata_id: data.metadata_id,
    canonical_key: cleanStr(data.canonical_key),
    reason: cleanStr(data.reason),
    message: cleanStr(data.message)
  };
  return out;
}

interface ApiErrBase { ok?: boolean; error?: string; detail?: string; }
interface RawAiConfig {
  llm_base_url?: string; llm_model?: string; base_url?: string; model?: string;
  has_api_key?: boolean; api_key_masked?: string; paused?: boolean; pause_reason?: string;
  llm_configured?: boolean; daily_backfill_token_limit?: number; daily_backfill_item_limit?: number;
  daily_light_token_limit?: number; price_in_per_m?: number; price_out_per_m?: number;
  window_start_hour?: number; window_end_hour?: number;
}
interface RawAiConfigResp extends ApiErrBase { config?: RawAiConfig; presets?: AiProviderPreset[]; }
interface V1AiConfigPutBody {
  base_url?: string; model?: string; api_key?: string; price_in_per_m?: number; price_out_per_m?: number;
  daily_backfill_item_limit?: number; daily_backfill_token_limit?: number;
  window_start_hour?: number; window_end_hour?: number;
}
interface V1ProfileItemRaw { name?: string; base_url?: string; model?: string; has_api_key?: boolean; api_key_masked?: string; active?: boolean; }
interface V1ProfilesResp extends ApiErrBase { items?: V1ProfileItemRaw[]; }
interface V1ProfileCreateBody {
  name: string; base_url: string; model: string; api_key?: string;
  price_in_per_m?: number; price_out_per_m?: number; activate: boolean;
}
interface V1PauseResp extends ApiErrBase { paused?: boolean; }
interface V1DraftBody { base_url: string; model?: string; api_key?: string; }
interface V1DraftReq { draft: V1DraftBody; }
interface V1TestRespRaw extends ApiErrBase { latency_ms?: number; reply?: string; model?: string; models?: string[]; available_models?: string[]; }
interface V1TaskUsageRaw { task_type?: string; calls?: number; tok_in?: number; tok_out?: number; cost?: number; }
interface V1UsageRaw extends ApiErrBase {
  paused?: boolean; circuit_tripped?: boolean; trip_reason?: string; in_time_window?: boolean;
  today_light_pool?: LlmPoolUsage; today_backfill_pool?: LlmPoolUsage; by_task_type?: V1TaskUsageRaw[];
}
interface V1BackfillStatusRaw extends ApiErrBase {
  status?: string; running?: boolean; total?: number; done?: number; ok_count?: number; skipped?: number;
  errors?: number; failed?: number; current_number?: string; current_stage?: string; last_error?: string; recent_log?: BackfillLogItem[];
}

let _aiModeSession: AccountSession | undefined = undefined;
let _aiIsV1: boolean = false;
let _aiPresets: AiProviderPreset[] = [];
let _aiMaskedKey: string = '';

function isCurrentAiSession(): boolean { return _aiModeSession !== undefined && Store.I.isSessionCurrent(_aiModeSession); }
function assertAiSession(session: AccountSession): void {
  if (!Store.I.isSessionCurrent(session)) throw new Error('登录状态已变化');
}
function checkedAiMode(session: AccountSession, currentMode: boolean): boolean {
  assertAiSession(session);
  return currentMode;
}
function trimSlash(v: string): string { return cleanStr(v).replace(/\/+$/, ''); }
function isLocalBaseUrl(url: string): boolean {
  return /^https?:\/\/((localhost|127\.0\.0\.1|\[::1\]|ollama|host\.docker\.internal)(:\d+)?|(\[[^\[\]\/?#\s@]+\]|[^\[\]\/?#:\s@]+):11434)(\/|$)/i.test(url);
}
function errText(error?: string, detail?: string, fallback: string = '操作失败'): string {
  const e1: string = cleanStr(error);
  if (e1.length > 0) return e1;
  const e2: string = cleanStr(detail);
  return e2.length > 0 ? e2 : fallback;
}
function apiErrMsg(r: ApiErrBase, fallback: string): string {
  return errText(r.error, r.detail, fallback);
}
function parseNonNegNum(raw: string, label: string, integer: boolean): number {
  const s: string = cleanStr(raw);
  const n: number = s.length > 0 ? Number(s) : -1;
  if (!Number.isFinite(n) || n < 0) throw new Error(`${label}必须为非负数字`);
  return integer ? Math.floor(n) : n;
}
function sanitizeV1ApiKey(raw?: string): string {
  const k: string = cleanStr(raw);
  if (k === '__CLEAR__') throw new Error('当前服务端不支持清空已保存的 API Key');
  return (k.length === 0 || (isCurrentAiSession() && _aiMaskedKey.length > 0 && k === _aiMaskedKey)) ? '' : k;
}
function detectV1Config(raw: RawAiConfig, hasPresets: boolean): boolean {
  return raw.llm_base_url === undefined && raw.llm_model === undefined &&
    (raw.base_url !== undefined || raw.model !== undefined || raw.has_api_key !== undefined ||
      raw.daily_backfill_token_limit !== undefined || raw.price_in_per_m !== undefined || hasPresets);
}
function cleanPresets(raw?: AiProviderPreset[]): AiProviderPreset[] {
  const out: AiProviderPreset[] = [];
  if (!Array.isArray(raw)) return out;
  for (let i = 0; i < raw.length; i++) {
    const p: AiProviderPreset = raw[i];
    const models: string[] = [];
    if (Array.isArray(p.models)) {
      for (let j = 0; j < p.models.length; j++) {
        const m: string = cleanStr(p.models[j]);
        if (m.length > 0 && models.indexOf(m) < 0) models.push(m);
      }
    }
    const defM: string = cleanStr(p.default_model);
    if (defM.length > 0 && models.indexOf(defM) < 0) models.unshift(defM);
    out.push({ name: cleanStr(p.name), base_url: trimSlash(p.base_url), models: models, default_model: defM, price_in_per_m: p.price_in_per_m, price_out_per_m: p.price_out_per_m });
  }
  return out;
}
async function fetchV1Profiles(): Promise<LlmProfileItem[]> {
  const data = JSON.parse(await httpGet(`${Store.I.user}/api/v1/llm/profiles`, Store.I.token)) as V1ProfilesResp;
  if (data.ok === false || !Array.isArray(data.items)) throw new Error(apiErrMsg(data, '读取配置快照失败'));
  const out: LlmProfileItem[] = [];
  for (let i = 0; i < data.items.length; i++) {
    const it: V1ProfileItemRaw = data.items[i];
    const name: string = cleanStr(it.name);
    if (name.length === 0) continue;
    out.push({
      id: out.length + 1, name: name, base_url: cleanStr(it.base_url), api_key_set: it.has_api_key === true,
      api_key_hint: cleanStr(it.api_key_masked), model: cleanStr(it.model), price_in: 0, price_out: 0, active: it.active === true
    });
  }
  return out;
}
function buildV1ConfigData(
  raw: RawAiConfig,
  presets: AiProviderPreset[],
  profiles?: LlmProfileItem[],
  fallbackActiveName?: string
): AiConfigData {
  const baseUrl: string = cleanStr(raw.base_url);
  const model: string = cleanStr(raw.model);
  const hasKey: boolean = raw.has_api_key === true;
  let activeId: number | undefined = undefined;
  let activeName: string | undefined = fallbackActiveName;
  if (profiles !== undefined) {
    activeId = 0;
    activeName = '';
    for (let i = 0; i < profiles.length; i++) {
      if (profiles[i].active === true) { activeId = profiles[i].id; activeName = profiles[i].name; break; }
    }
  }
  const ws: number | undefined = raw.window_start_hour;
  const we: number | undefined = raw.window_end_hour;
  const configured: boolean = raw.llm_configured !== undefined
    ? raw.llm_configured === true
    : (baseUrl.length > 0 && model.length > 0 && (hasKey || isLocalBaseUrl(baseUrl)));
  return {
    llm_base_url: baseUrl, llm_api_key_set: hasKey, llm_api_key_hint: cleanStr(raw.api_key_masked),
    llm_model: model, llm_price_in: cleanNum(raw.price_in_per_m), llm_price_out: cleanNum(raw.price_out_per_m),
    daily_max_films: cleanNum(raw.daily_backfill_item_limit), daily_max_tokens: cleanNum(raw.daily_backfill_token_limit),
    daily_light_token_limit: raw.daily_light_token_limit !== undefined ? cleanNum(raw.daily_light_token_limit) : undefined,
    warm_mode: '', backfill_offpeak_only: ws === 1 && we === 7, window_start_hour: ws, window_end_hour: we,
    paused: raw.paused === true, pause_reason: cleanStr(raw.pause_reason),
    llm_configured: configured,
    asr_base_url: '', asr_api_key_set: false, asr_api_key_hint: '', asr_model: '', ml_endpoint: '', radar_proxy: '',
    active_profile_id: activeId, active_profile_name: activeName, profiles: profiles, is_v1: true, presets: presets
  };
}
async function ensureAiModeV1(session: AccountSession): Promise<boolean> {
  if (isCurrentAiSession()) return _aiIsV1;
  const raw: string = await httpGet(`${Store.I.user}/api/user/ai/config`, Store.I.token);
  assertAiSession(session);
  const data = JSON.parse(raw) as RawAiConfigResp;
  if (data.ok === false || data.config === undefined) throw new Error(apiErrMsg(data, '读取 AI 配置失败'));
  const isV1: boolean = detectV1Config(data.config, Array.isArray(data.presets));
  _aiModeSession = session;
  _aiIsV1 = isV1;
  _aiPresets = isV1 ? cleanPresets(data.presets) : [];
  _aiMaskedKey = isV1 ? cleanStr(data.config.api_key_masked) : '';
  return isV1;
}

let aiStatusRevision: number = 0;

export function syncAiStatusStorage(cfg: AiConfigData): void {
  aiStatusRevision++;
  const configured: boolean = cfg.llm_configured === true;
  const paused: boolean = cfg.paused === true;
  AppStorage.setOrCreate<boolean>('amaneAiKnown', true);
  AppStorage.setOrCreate<boolean>('amaneAiConfigured', configured);
  AppStorage.setOrCreate<boolean>('amaneAiPaused', paused);
  AppStorage.setOrCreate<boolean>('amaneAiReady', configured && !paused);
  AppStorage.setOrCreate<string>('amaneAiModel', cfg.llm_model !== undefined ? cfg.llm_model : '');
}

/** The profile and settings badges do not display profile snapshots.
 * Keep the editor's full read and its active profile selection independent. */
export async function refreshAiStatus(): Promise<void> {
  const session: AccountSession = Store.I.captureSession();
  const revision: number = ++aiStatusRevision;
  const raw: string = await httpGet(`${Store.I.user}/api/user/ai/config`, Store.I.token);
  assertAiSession(session);
  if (revision !== aiStatusRevision) { return; }
  const data = JSON.parse(raw) as RawAiConfigResp;
  if (data.ok === false || data.config === undefined) { throw new Error(apiErrMsg(data, '读取 AI 配置失败')); }
  if (detectV1Config(data.config, Array.isArray(data.presets))) {
    syncAiStatusStorage(buildV1ConfigData(data.config, []));
  } else {
    syncAiStatusStorage((JSON.parse(raw) as AiConfigResp).config);
  }
}

export async function fetchAiConfig(): Promise<AiConfigData> {
  const session: AccountSession = Store.I.captureSession();
  const raw: string = await httpGet(`${Store.I.user}/api/user/ai/config`, Store.I.token);
  assertAiSession(session);
  const data = JSON.parse(raw) as RawAiConfigResp;
  if (data.ok === false || data.config === undefined) throw new Error(apiErrMsg(data, '读取 AI 配置失败'));
  if (detectV1Config(data.config, Array.isArray(data.presets))) {
    const presets: AiProviderPreset[] = cleanPresets(data.presets);
    const profiles: LlmProfileItem[] = await fetchV1Profiles();
    assertAiSession(session);
    const cfg: AiConfigData = buildV1ConfigData(data.config, presets, profiles);
    _aiModeSession = session; _aiIsV1 = true; _aiPresets = presets; _aiMaskedKey = cfg.llm_api_key_hint;
    syncAiStatusStorage(cfg);
    return cfg;
  }
  const legacy = JSON.parse(raw) as AiConfigResp;
  legacy.config.is_v1 = false;
  _aiModeSession = session; _aiIsV1 = false; _aiPresets = []; _aiMaskedKey = '';
  syncAiStatusStorage(legacy.config);
  return legacy.config;
}

export interface AiConfigPatch {
  llm_base_url?: string;
  llm_api_key?: string;
  llm_model?: string;
  llm_price_in?: string;
  llm_price_out?: string;
  daily_max_films?: string;
  daily_max_tokens?: string;
  warm_mode?: string;
  backfill_offpeak_only?: boolean;
  asr_base_url?: string;
  asr_api_key?: string;
  asr_model?: string;
  ml_endpoint?: string;
  radar_proxy?: string;
  profile_id?: number;
  profile_name?: string;
  save_as_new?: boolean;
}

function verifyV1PutEcho(sent: V1AiConfigPutBody, echo: RawAiConfig): void {
  const bad: string[] = [];
  if (sent.base_url !== undefined && trimSlash(cleanStr(echo.base_url)) !== trimSlash(sent.base_url)) bad.push('接口地址');
  if (sent.model !== undefined && cleanStr(echo.model) !== sent.model) bad.push('模型名称');
  if (sent.api_key !== undefined && echo.has_api_key !== true) bad.push('API Key');
  if (sent.price_in_per_m !== undefined && Math.abs(cleanNum(echo.price_in_per_m) - sent.price_in_per_m) > 0.0001) bad.push('输入单价');
  if (sent.price_out_per_m !== undefined && Math.abs(cleanNum(echo.price_out_per_m) - sent.price_out_per_m) > 0.0001) bad.push('输出单价');
  if (sent.daily_backfill_item_limit !== undefined && cleanNum(echo.daily_backfill_item_limit) !== sent.daily_backfill_item_limit) bad.push('每日回填部数');
  if (sent.daily_backfill_token_limit !== undefined && cleanNum(echo.daily_backfill_token_limit) !== sent.daily_backfill_token_limit) bad.push('每日回填额度');
  if (sent.window_start_hour !== undefined && cleanNum(echo.window_start_hour) !== sent.window_start_hour) bad.push('开始时段');
  if (sent.window_end_hour !== undefined && cleanNum(echo.window_end_hour) !== sent.window_end_hour) bad.push('结束时段');
  if (bad.length > 0) throw new Error(`保存未生效：${bad.join('、')}`);
}

export async function saveAiConfig(patch: AiConfigPatch): Promise<AiConfigData> {
  const session: AccountSession = Store.I.captureSession();
  if (!checkedAiMode(session, await ensureAiModeV1(session))) {
    const raw: string = await httpPut(`${Store.I.user}/api/user/ai/config`, Store.I.token, JSON.stringify(patch));
    assertAiSession(session);
    const check = JSON.parse(raw) as RawAiConfigResp;
    if (check.ok === false || check.config === undefined) throw new Error(apiErrMsg(check, '保存失败'));
    const data = JSON.parse(raw) as AiConfigResp;
    data.config.is_v1 = false;
    syncAiStatusStorage(data.config);
    return data.config;
  }
  const keyToSend: string = patch.llm_api_key !== undefined ? sanitizeV1ApiKey(patch.llm_api_key) : '';
  if (patch.save_as_new === true) {
    const baseUrl: string = cleanStr(patch.llm_base_url);
    const model: string = cleanStr(patch.llm_model);
    const name: string = cleanStr(patch.profile_name).length > 0 ? cleanStr(patch.profile_name) : model;
    if (name.length === 0 || baseUrl.length === 0 || model.length === 0) throw new Error('请填写配置名称、Base URL 与模型名称');
    const pBody: V1ProfileCreateBody = { name: name, base_url: baseUrl, model: model, activate: true };
    if (keyToSend.length > 0) pBody.api_key = keyToSend;
    if (patch.llm_price_in !== undefined && cleanStr(patch.llm_price_in).length > 0) pBody.price_in_per_m = parseNonNegNum(patch.llm_price_in, '输入单价', false);
    if (patch.llm_price_out !== undefined && cleanStr(patch.llm_price_out).length > 0) pBody.price_out_per_m = parseNonNegNum(patch.llm_price_out, '输出单价', false);
    const res = JSON.parse(await httpPost(`${Store.I.user}/api/v1/llm/profiles`, Store.I.token, JSON.stringify(pBody))) as ApiErrBase;
    assertAiSession(session);
    if (res.ok !== true) throw new Error(apiErrMsg(res, '保存配置快照失败'));
    const rawCfg: string = await httpGet(`${Store.I.user}/api/user/ai/config`, Store.I.token);
    assertAiSession(session);
    const cfgResp = JSON.parse(rawCfg) as RawAiConfigResp;
    if (cfgResp.ok === false || cfgResp.config === undefined) throw new Error(apiErrMsg(cfgResp, '读取已保存配置失败'));
    const presets: AiProviderPreset[] = Array.isArray(cfgResp.presets) ? cleanPresets(cfgResp.presets) : (isCurrentAiSession() ? _aiPresets : []);
    let profiles: LlmProfileItem[] | undefined = undefined;
    try {
      profiles = await fetchV1Profiles();
    } catch (_e) {
      profiles = undefined;
    }
    assertAiSession(session);
    const cfg: AiConfigData = buildV1ConfigData(cfgResp.config, presets, profiles, name);
    if (trimSlash(cfg.llm_base_url) !== trimSlash(baseUrl) || cleanStr(cfg.llm_model) !== model || (keyToSend.length > 0 && !cfg.llm_api_key_set)) {
      throw new Error('配置快照已提交但未生效');
    }
    _aiModeSession = session; _aiIsV1 = true; _aiPresets = presets; _aiMaskedKey = cfg.llm_api_key_hint;
    syncAiStatusStorage(cfg);
    return cfg;
  }
  const body: V1AiConfigPutBody = {};
  let hasField: boolean = false;
  if (patch.llm_base_url !== undefined) { body.base_url = cleanStr(patch.llm_base_url); hasField = true; }
  if (patch.llm_model !== undefined) { body.model = cleanStr(patch.llm_model); hasField = true; }
  if (keyToSend.length > 0) { body.api_key = keyToSend; hasField = true; }
  if (patch.llm_price_in !== undefined && cleanStr(patch.llm_price_in).length > 0) { body.price_in_per_m = parseNonNegNum(patch.llm_price_in, '输入单价', false); hasField = true; }
  if (patch.llm_price_out !== undefined && cleanStr(patch.llm_price_out).length > 0) { body.price_out_per_m = parseNonNegNum(patch.llm_price_out, '输出单价', false); hasField = true; }
  if (patch.daily_max_films !== undefined) { body.daily_backfill_item_limit = parseNonNegNum(patch.daily_max_films, '每日上限（部）', true); hasField = true; }
  if (patch.daily_max_tokens !== undefined) { body.daily_backfill_token_limit = parseNonNegNum(patch.daily_max_tokens, '每日 Token 上限', true); hasField = true; }
  if (patch.backfill_offpeak_only !== undefined) {
    body.window_start_hour = patch.backfill_offpeak_only ? 1 : 0;
    body.window_end_hour = patch.backfill_offpeak_only ? 7 : 24;
    hasField = true;
  }
  if (!hasField) throw new Error('当前服务端不支持修改所选配置项');
  const data = JSON.parse(await httpPut(`${Store.I.user}/api/user/ai/config`, Store.I.token, JSON.stringify(body))) as RawAiConfigResp;
  assertAiSession(session);
  if (data.ok !== true || data.config === undefined) throw new Error(apiErrMsg(data, '保存配置失败'));
  verifyV1PutEcho(body, data.config);
  let profiles: LlmProfileItem[] | undefined = undefined;
  try {
    profiles = await fetchV1Profiles();
  } catch (_e) {
    profiles = undefined;
  }
  assertAiSession(session);
  const cfg: AiConfigData = buildV1ConfigData(data.config, isCurrentAiSession() ? _aiPresets : [], profiles);
  _aiMaskedKey = cfg.llm_api_key_hint;
  syncAiStatusStorage(cfg);
  return cfg;
}

export async function activateAiProfile(profileId: number, profileName: string = ''): Promise<AiConfigData> {
  const session: AccountSession = Store.I.captureSession();
  if (checkedAiMode(session, await ensureAiModeV1(session))) {
    const name: string = cleanStr(profileName);
    if (name.length === 0) throw new Error('缺少配置名称，无法切换');
    const res = JSON.parse(await httpPost(`${Store.I.user}/api/v1/llm/profiles/${encodeURIComponent(name)}/activate`, Store.I.token, '{}')) as ApiErrBase;
    assertAiSession(session);
    if (res.ok === false) throw new Error(apiErrMsg(res, '切换配置失败'));
    return await fetchAiConfig();
  }
  const raw: string = await httpPost(`${Store.I.user}/api/user/ai/profiles/${profileId}/activate`, Store.I.token, '{}');
  assertAiSession(session);
  const check = JSON.parse(raw) as RawAiConfigResp;
  if (check.ok === false || check.config === undefined) throw new Error(apiErrMsg(check, '切换配置失败'));
  const data = JSON.parse(raw) as AiConfigResp;
  data.config.is_v1 = false;
  syncAiStatusStorage(data.config);
  return data.config;
}

export async function deleteAiProfile(profileId: number, profileName: string = ''): Promise<void> {
  const session: AccountSession = Store.I.captureSession();
  if (checkedAiMode(session, await ensureAiModeV1(session))) {
    const name: string = cleanStr(profileName);
    if (name.length === 0) throw new Error('缺少配置名称，无法删除');
    const raw: string = await httpDelete(`${Store.I.user}/api/v1/llm/profiles/${encodeURIComponent(name)}`, Store.I.token);
    assertAiSession(session);
    if (raw.trim().length > 0) {
      const res = JSON.parse(raw) as ApiErrBase;
      if (res.ok === false) throw new Error(apiErrMsg(res, '删除配置失败'));
    }
    return;
  }
  await httpDelete(`${Store.I.user}/api/user/ai/profiles/${profileId}`, Store.I.token);
  assertAiSession(session);
}

export interface AiTestReq {
  llm_base_url: string;
  llm_api_key?: string;
  llm_model: string;
}

export interface AiTestResp {
  ok: boolean;
  latency_ms?: number;
  reply?: string;
  error?: string;
  model?: string;
  models?: string[];
}

export interface AiModelsResp {
  ok: boolean;
  models: string[];
  error?: string;
}

export async function testAiConnection(req: AiTestReq): Promise<AiTestResp> {
  const session: AccountSession = Store.I.captureSession();
  if (checkedAiMode(session, await ensureAiModeV1(session))) {
    const draft: V1DraftBody = { base_url: cleanStr(req.llm_base_url), model: cleanStr(req.llm_model) };
    const k: string = sanitizeV1ApiKey(req.llm_api_key);
    if (k.length > 0) draft.api_key = k;
    const payload: V1DraftReq = { draft: draft };
    const data = JSON.parse(await httpPost(`${Store.I.user}/api/user/ai/test-profile`, Store.I.token, JSON.stringify(payload), 25000)) as V1TestRespRaw;
    assertAiSession(session);
    return {
      ok: data.ok === true, latency_ms: data.latency_ms, model: data.model, reply: data.reply,
      error: data.ok === true ? undefined : apiErrMsg(data, '连接测试失败'),
      models: Array.isArray(data.available_models) ? data.available_models : (Array.isArray(data.models) ? data.models : [])
    };
  }
  const raw: string = await httpPost(`${Store.I.user}/api/user/ai/test`, Store.I.token, JSON.stringify(req), 25000);
  assertAiSession(session);
  return JSON.parse(raw) as AiTestResp;
}

export async function fetchAiModels(baseUrl: string, apiKey: string): Promise<AiModelsResp> {
  const session: AccountSession = Store.I.captureSession();
  if (checkedAiMode(session, await ensureAiModeV1(session))) {
    const draft: V1DraftBody = { base_url: cleanStr(baseUrl) };
    const k: string = sanitizeV1ApiKey(apiKey);
    if (k.length > 0) draft.api_key = k;
    const payload: V1DraftReq = { draft: draft };
    const data = JSON.parse(await httpPost(`${Store.I.user}/api/user/ai/models`, Store.I.token, JSON.stringify(payload), 15000)) as V1TestRespRaw;
    assertAiSession(session);
    return { ok: data.ok === true, models: Array.isArray(data.models) ? data.models : [], error: data.ok === true ? undefined : apiErrMsg(data, '拉取模型列表失败') };
  }
  const req: AiTestReq = { llm_base_url: baseUrl, llm_api_key: apiKey, llm_model: '' };
  const raw: string = await httpPost(`${Store.I.user}/api/user/ai/models`, Store.I.token, JSON.stringify(req), 15000);
  assertAiSession(session);
  const data = JSON.parse(raw) as AiModelsResp;
  if (!Array.isArray(data.models)) data.models = [];
  return data;
}

function normPool(p: LlmPoolUsage): LlmPoolUsage {
  const ti: number = cleanNum(p.tok_in);
  const to: number = cleanNum(p.tok_out);
  const tt: number = p.tok_total !== undefined ? cleanNum(p.tok_total) : (p.tokens !== undefined ? cleanNum(p.tokens) : ti + to);
  return {
    calls: cleanNum(p.calls), items_count: cleanNum(p.items_count), item_limit: cleanNum(p.item_limit),
    tok_in: ti, tok_out: to, tok_total: tt, tokens: p.tokens !== undefined ? cleanNum(p.tokens) : tt,
    token_limit: cleanNum(p.token_limit), cost_usd: cleanNum(p.cost_usd)
  };
}

function mapV1ByTask(byTask?: V1TaskUsageRaw[]): UsageFeatureBucket[] {
  const out: UsageFeatureBucket[] = [];
  if (!Array.isArray(byTask)) return out;
  let totalCost: number = 0;
  let totalTok: number = 0;
  for (let i = 0; i < byTask.length; i++) {
    const it: V1TaskUsageRaw = byTask[i];
    if (it === undefined || it === null) continue;
    const k: string = cleanStr(it.task_type);
    if (k.length === 0) continue;
    const tok: number = cleanNum(it.tok_in) + cleanNum(it.tok_out);
    const cost: number = cleanNum(it.cost);
    const calls: number = cleanNum(it.calls);
    if (calls <= 0 && tok <= 0 && cost <= 0) continue;
    const label: string = k === 'chapters' ? '剧情拆解' : (k === 'story' ? '轻小说' : (k === 'search' ? '智能搜索' : (k === 'search_rec' ? '推荐词' : ((k === 'sub_translate' || k === 'translate') ? '字幕翻译' : (k === 'backfill' ? '存量回填' : k)))));
    totalCost += cost; totalTok += tok;
    out.push({ key: k, label: label, calls: calls, tokens: tok, cost: cost, share: 0 });
  }
  for (let i = 0; i < out.length; i++) {
    out[i].share = totalCost > 0 ? out[i].cost / totalCost : (totalTok > 0 ? out[i].tokens / totalTok : 0);
  }
  return out;
}

async function fetchV1BackfillStatus(): Promise<BackfillState> {
  const bs = JSON.parse(await httpGet(`${Store.I.user}/api/user/chapters/backfill/status`, Store.I.token)) as V1BackfillStatusRaw;
  if (bs.ok === false) throw new Error(apiErrMsg(bs, '读取回填状态失败'));
  const running: boolean = bs.running === true;
  const total: number = cleanNum(bs.total);
  const okCnt: number = bs.ok_count !== undefined ? cleanNum(bs.ok_count) : cleanNum(bs.done);
  const skipped: number = cleanNum(bs.skipped);
  const failed: number = bs.errors !== undefined ? cleanNum(bs.errors) : cleanNum(bs.failed);
  const st: string = cleanStr(bs.status).length > 0 ? cleanStr(bs.status) : (running ? 'running' : (total > 0 && (okCnt + skipped + failed) >= total ? 'done' : 'idle'));
  return {
    status: st, running: running, total: total, done: okCnt, skipped: skipped, failed: failed,
    current_number: cleanStr(bs.current_number), current_stage: cleanStr(bs.current_stage),
    last_error: cleanStr(bs.last_error), recent_log: Array.isArray(bs.recent_log) ? bs.recent_log : []
  };
}

export async function fetchLlmUsage(): Promise<LlmUsageResp> {
  const session: AccountSession = Store.I.captureSession();
  if (checkedAiMode(session, await ensureAiModeV1(session))) {
    const u = JSON.parse(await httpGet(`${Store.I.user}/api/v1/llm/usage`, Store.I.token)) as V1UsageRaw;
    assertAiSession(session);
    if (u.ok === false) throw new Error(apiErrMsg(u, '读取用量失败'));
    if (u.today_light_pool === undefined || u.today_light_pool === null ||
      u.today_backfill_pool === undefined || u.today_backfill_pool === null) {
      throw new Error('读取用量失败：缺少今日额度数据');
    }
    const light: LlmPoolUsage = normPool(u.today_light_pool);
    const backfill: LlmPoolUsage = normPool(u.today_backfill_pool);
    const bf: BackfillState = await fetchV1BackfillStatus();
    assertAiSession(session);
    const tripReason: string = cleanStr(u.trip_reason);
    return {
      ok: true, is_v1: true, currency: 'USD',
      today: { films: backfill.items_count, calls: light.calls + backfill.calls, tok_in: light.tok_in + backfill.tok_in, tokens: light.tokens + backfill.tokens, cost: light.cost_usd + backfill.cost_usd },
      month30: { films: 0, calls: 0, tokens: 0, cost: 0 },
      by_task_all_time: mapV1ByTask(u.by_task_type),
      limits: { daily_max_films: backfill.item_limit, daily_max_tokens: backfill.token_limit },
      paused: u.paused === true, pause_reason: u.circuit_tripped === true && tripReason.length > 0 ? tripReason : '',
      circuit_tripped: u.circuit_tripped === true, trip_reason: tripReason, in_time_window: u.in_time_window,
      today_light_pool: light, today_backfill_pool: backfill, analyzed_total: 0,
      backfill: bf, recent: []
    };
  }
  const raw: string = await httpGet(`${Store.I.user}/api/user/llm/usage`, Store.I.token);
  assertAiSession(session);
  return JSON.parse(raw) as LlmUsageResp;
}

export async function fetchAiPriceHint(model: string, baseUrl: string = ''): Promise<AiPriceHintResp> {
  const session: AccountSession = Store.I.captureSession();
  if (checkedAiMode(session, await ensureAiModeV1(session))) {
    const targetUrl: string = trimSlash(baseUrl);
    const targetModel: string = cleanStr(model);
    if (isCurrentAiSession() && targetUrl.length > 0 && targetModel.length > 0) {
      for (let i = 0; i < _aiPresets.length; i++) {
        const p: AiProviderPreset = _aiPresets[i];
        if (trimSlash(p.base_url) === targetUrl && (p.default_model === targetModel || p.models.indexOf(targetModel) >= 0) &&
          p.price_in_per_m !== undefined && p.price_out_per_m !== undefined) {
          return { ok: true, model: targetModel, price_in: p.price_in_per_m, price_out: p.price_out_per_m, note: p.name.length > 0 ? p.name : '预设参考价', currency: 'USD' };
        }
      }
    }
    return { ok: false, model: targetModel, price_in: 0, price_out: 0, note: '当前服务与模型暂无预设参考价，请手动填写美元单价', currency: 'USD' };
  }
  const qs: string = `?model=${encodeURIComponent(model)}&base_url=${encodeURIComponent(baseUrl)}`;
  const raw: string = await httpGet(`${Store.I.user}/api/user/ai/price-hint${qs}`, Store.I.token, 8000);
  assertAiSession(session);
  return JSON.parse(raw) as AiPriceHintResp;
}

export async function recalculateLlmLedger(): Promise<RecalcCostResp> {
  const session: AccountSession = Store.I.captureSession();
  if (checkedAiMode(session, await ensureAiModeV1(session))) return { ok: false, updated_rows: 0, total_cost: 0, error: '当前服务端不支持重算历史价格' };
  const raw: string = await httpPost(`${Store.I.user}/api/user/llm/recalculate-cost`, Store.I.token, '{}', 15000);
  assertAiSession(session);
  return JSON.parse(raw) as RecalcCostResp;
}

export interface StoryStartResult {
  ok: boolean;
  pending: boolean;
  alreadyReady: boolean;
  error: string;
}

/** 选稿台原地启动执笔（不跳转，后台生成） */
export async function startStoryWritingInPlace(mid: number, style: string = 'ultimate'): Promise<StoryStartResult> {
  try {
    const qs: string = `?style=${encodeURIComponent(style)}&regen=0&auto=0&voices=1&previous=0&read_only=0&deferred=1`;
    const raw: string = await httpGet(`${Store.I.user}/api/user/story/${mid}${qs}`, Store.I.token, 30000);
    const data = JSON.parse(raw) as StoryScriptResp;
    if (data.pending === true) {
      return { ok: true, pending: true, alreadyReady: false, error: '' };
    }
    if (data.ok) {
      return { ok: true, pending: false, alreadyReady: true, error: '' };
    }
    return { ok: false, pending: false, alreadyReady: false, error: data.error || '执笔启动失败' };
  } catch (_err) {
    return { ok: false, pending: false, alreadyReady: false, error: '网络异常，请稍后再试' };
  }
}

export async function fetchAnalyzedFilmsEx(
  limit: number = 40,
  offset: number = 0,
  q: string = '',
  mode: string = 'books',
  sort: string = 'recent',
  mood: string = ''
): Promise<AnalyzedFilmsResp> {
  if (!Store.I.ready) {
    return { ok: true, total: 0, story_total: 0, unwritten_total: 0, items: [] };
  }
  let url: string = `${Store.I.user}/api/v1/ai/analyzed?limit=${limit}&offset=${offset}&include_counts=1`;
  if (q.trim().length > 0) {
    url += `&q=${encodeURIComponent(q.trim())}`;
  }
  if (mode === 'books') {
    url += '&story_only=1';
  } else if (mode === 'unwritten') {
    url += '&exclude_story=1';
  }
  if (sort.length > 0 && sort !== 'recent') {
    url += `&sort=${encodeURIComponent(sort)}`;
  }
  if (mood.length > 0) {
    url += `&mood=${encodeURIComponent(mood)}`;
  }
  const raw: string = await httpGet(url, Store.I.token);
  const data = JSON.parse(raw) as AnalyzedFilmsResp;
  if (!Array.isArray(data.items)) {
    data.items = [];
  }
  for (let i = 0; i < data.items.length; i++) {
    const it: AnalyzedFilmItem = data.items[i];
    if ((it.metadata_id === undefined || it.metadata_id <= 0) && it.id !== undefined && it.id > 0) {
      it.metadata_id = it.id;
    }
  }
  return data;
}

export async function fetchAnalyzedFilmsPage(
  limit: number = 40,
  offset: number = 0,
  q: string = '',
  storyOnly: boolean = false
): Promise<AnalyzedFilmsResp> {
  if (!Store.I.ready) {
    return { ok: true, total: 0, items: [] };
  }
  let url: string = `${Store.I.user}/api/user/chapters/analyzed?limit=${limit}&offset=${offset}`;
  if (q.trim().length > 0) {
    url += `&q=${encodeURIComponent(q.trim())}`;
  }
  if (storyOnly) {
    url += '&story_only=1';
  }
  const raw: string = await httpGet(url, Store.I.token);
  const data = JSON.parse(raw) as AnalyzedFilmsResp;
  if (!Array.isArray(data.items)) {
    data.items = [];
  }
  return data;
}

export async function fetchAnalyzedFilms(limit: number = 10): Promise<AnalyzedFilmItem[]> {
  const res: AnalyzedFilmsResp = await fetchAnalyzedFilmsPage(limit, 0);
  return res.items;
}

export async function toggleLlmPause(paused: boolean): Promise<boolean> {
  const session: AccountSession = Store.I.captureSession();
  let actualPaused: boolean = paused;
  if (checkedAiMode(session, await ensureAiModeV1(session))) {
    const res = JSON.parse(await httpPost(`${Store.I.user}/api/v1/llm/pause?paused=${paused ? 'true' : 'false'}`, Store.I.token, '{}')) as V1PauseResp;
    assertAiSession(session);
    if (res.ok !== true) throw new Error(apiErrMsg(res, '切换暂停状态失败'));
    actualPaused = res.paused !== undefined ? res.paused === true : paused;
    if (actualPaused !== paused) throw new Error('暂停状态未按预期更新');
  } else {
    const raw: string = await httpPost(`${Store.I.user}/api/user/chapters/pause`, Store.I.token, JSON.stringify({ paused: paused }));
    assertAiSession(session);
    if (raw.trim().length > 0) {
      const res = JSON.parse(raw) as ApiErrBase;
      if (res.ok === false) throw new Error(apiErrMsg(res, '切换暂停状态失败'));
    }
  }
  aiStatusRevision++;
  AppStorage.setOrCreate<boolean>('amaneAiPaused', actualPaused);
  const configured: boolean = AppStorage.get<boolean>('amaneAiConfigured') === true;
  AppStorage.setOrCreate<boolean>('amaneAiReady', configured && !actualPaused);
  return actualPaused;
}

export async function estimateBackfill(limit: number): Promise<BackfillEstimateResp> {
  const session: AccountSession = Store.I.captureSession();
  const v1: boolean = checkedAiMode(session, await ensureAiModeV1(session));
  const raw: string = v1
    ? await httpGet(`${Store.I.user}/api/user/chapters/backfill/estimate?limit=${limit}`, Store.I.token)
    : await httpPost(`${Store.I.user}/api/user/chapters/backfill/estimate`, Store.I.token, JSON.stringify({ limit: limit }));
  assertAiSession(session);
  const data = JSON.parse(raw) as BackfillEstimateResp;
  if (data.ok === false) throw new Error(errText(data.error, data.detail, '估算失败'));
  if (v1 && (data.pending_total === undefined || data.batch_count === undefined || data.est_cny === undefined)) {
    throw new Error(errText(data.error, data.detail, '预估结果不完整'));
  }
  return data;
}

export async function startBackfill(limit: number): Promise<string> {
  const raw: string = await httpPost(`${Store.I.user}/api/user/chapters/backfill/start`,
    Store.I.token, JSON.stringify({ limit: limit }));
  return raw;
}

export async function stopBackfill(): Promise<void> {
  await httpPost(`${Store.I.user}/api/user/chapters/backfill/stop`, Store.I.token, '{}');
}
