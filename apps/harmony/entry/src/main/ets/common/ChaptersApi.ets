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
  profiles?: LlmProfileItem[];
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
  currency?: string;
  pricing?: UsagePricingInfo;
  today: UsageBucket;
  month30: UsageBucket;
  all_time?: UsageBucket;
  by_feature_today?: UsageFeatureBucket[];
  by_feature_30d?: UsageFeatureBucket[];
  limits: UsageLimits;
  paused: boolean;
  pause_reason: string;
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

export function syncAiStatusStorage(cfg: AiConfigData): void {
  const configured: boolean = cfg.llm_configured === true;
  const paused: boolean = cfg.paused === true;
  AppStorage.setOrCreate<boolean>('amaneAiKnown', true);
  AppStorage.setOrCreate<boolean>('amaneAiConfigured', configured);
  AppStorage.setOrCreate<boolean>('amaneAiPaused', paused);
  AppStorage.setOrCreate<boolean>('amaneAiReady', configured && !paused);
  AppStorage.setOrCreate<string>('amaneAiModel', cfg.llm_model !== undefined ? cfg.llm_model : '');
}

export async function fetchAiConfig(): Promise<AiConfigData> {
  const raw: string = await httpGet(`${Store.I.user}/api/user/ai/config`, Store.I.token);
  const data = JSON.parse(raw) as AiConfigResp;
  if (data.config !== undefined) {
    syncAiStatusStorage(data.config);
  }
  return data.config;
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

export async function saveAiConfig(patch: AiConfigPatch): Promise<AiConfigData> {
  const raw: string = await httpPut(`${Store.I.user}/api/user/ai/config`, Store.I.token, JSON.stringify(patch));
  const data = JSON.parse(raw) as AiConfigResp;
  if (data.config !== undefined) {
    syncAiStatusStorage(data.config);
  }
  return data.config;
}

export async function activateAiProfile(profileId: number): Promise<AiConfigData> {
  const raw: string = await httpPost(`${Store.I.user}/api/user/ai/profiles/${profileId}/activate`, Store.I.token, '{}');
  const data = JSON.parse(raw) as AiConfigResp;
  if (data.config !== undefined) {
    syncAiStatusStorage(data.config);
  }
  return data.config;
}

export async function deleteAiProfile(profileId: number): Promise<void> {
  await httpDelete(`${Store.I.user}/api/user/ai/profiles/${profileId}`, Store.I.token);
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
  models?: string[];
}

export interface AiModelsResp {
  ok: boolean;
  models: string[];
  error?: string;
}

export async function testAiConnection(req: AiTestReq): Promise<AiTestResp> {
  const raw: string = await httpPost(`${Store.I.user}/api/user/ai/test`, Store.I.token, JSON.stringify(req), 25000);
  return JSON.parse(raw) as AiTestResp;
}

export async function fetchAiModels(baseUrl: string, apiKey: string): Promise<AiModelsResp> {
  const req: AiTestReq = { llm_base_url: baseUrl, llm_api_key: apiKey, llm_model: '' };
  const raw: string = await httpPost(`${Store.I.user}/api/user/ai/models`, Store.I.token, JSON.stringify(req), 15000);
  const data = JSON.parse(raw) as AiModelsResp;
  if (!Array.isArray(data.models)) {
    data.models = [];
  }
  return data;
}

export async function fetchLlmUsage(): Promise<LlmUsageResp> {
  const raw: string = await httpGet(`${Store.I.user}/api/user/llm/usage`, Store.I.token);
  return JSON.parse(raw) as LlmUsageResp;
}

export async function fetchAiPriceHint(model: string, baseUrl: string = ''): Promise<AiPriceHintResp> {
  const qs: string = `?model=${encodeURIComponent(model)}&base_url=${encodeURIComponent(baseUrl)}`;
  const raw: string = await httpGet(`${Store.I.user}/api/user/ai/price-hint${qs}`, Store.I.token, 8000);
  return JSON.parse(raw) as AiPriceHintResp;
}

export async function recalculateLlmLedger(): Promise<RecalcCostResp> {
  const raw: string = await httpPost(`${Store.I.user}/api/user/llm/recalculate-cost`, Store.I.token, '{}', 15000);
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
  await httpPost(`${Store.I.user}/api/user/chapters/pause`, Store.I.token, JSON.stringify({ paused: paused }));
  AppStorage.setOrCreate<boolean>('amaneAiPaused', paused);
  const configured: boolean = AppStorage.get<boolean>('amaneAiConfigured') === true;
  AppStorage.setOrCreate<boolean>('amaneAiReady', configured && !paused);
  return paused;
}

export async function estimateBackfill(limit: number): Promise<BackfillEstimateResp> {
  const raw: string = await httpPost(`${Store.I.user}/api/user/chapters/backfill/estimate`,
    Store.I.token, JSON.stringify({ limit: limit }));
  return JSON.parse(raw) as BackfillEstimateResp;
}

export async function startBackfill(limit: number): Promise<string> {
  const raw: string = await httpPost(`${Store.I.user}/api/user/chapters/backfill/start`,
    Store.I.token, JSON.stringify({ limit: limit }));
  return raw;
}

export async function stopBackfill(): Promise<void> {
  await httpPost(`${Store.I.user}/api/user/chapters/backfill/stop`, Store.I.token, '{}');
}
