export interface MediaPalette {
  dominant: string;
  secondary: string;
  muted_bg: string;
  glow: string;
  on_dominant?: string;
}

export interface MediaItem {
  collection_kind?: 'drama' | 'creator' | 'unfiled';
  collection_id?: string;
  folder_hint?: string;
  creator_suggestion?: { id: number; name: string } | null;
  collection_size?: number;
  collection_name?: string;
  series_title?: string;
  file_fact?: FileMeasurement | null;
  first_source_at?: string;
  latest_source_at?: string;
  metadata_updated_at?: string;
  metadata_origin?: { via: string; title_source: string; sites: string[]; label: string };
  display_title?: string;
  match_reasons?: string[];
  ai_reason?: string;
  cover_hint?: {
    creator: string;
    title: string;
    group: string;
    detail: string;
    variant: number;
    cloud: boolean;
  };
  local_hint?: { filename: string; folder: string; seconds: number; size: number };
  id: number;
  canonical_key?: string;
  number: string;
  title: string;
  original_title?: string;
  plot?: string;
  actors?: string[];
  actor_details?: Array<{ id: number; name: string; avatar?: string; gender?: string; age?: number | null }>;
  tags?: string[];
  studio?: string;
  publisher?: string;
  series?: string;
  series_episode_count?: number;
  series_gaps?: number[];
  series_numbers?: string[];
  episode_group_key?: string;
  compilation_count?: number;
  series_watched_count?: number;
  series_episodes?: unknown[];
  director?: string;
  release?: string;
  release_date?: string;
  runtime?: number;
  runtime_sec?: number;
  content_type?: string;
  score?: number;
  poster?: string;
  fanart?: string;
  live_cover?: string;
  live_cover_wide?: string;
  updated_at?: string;
  position?: number;
  finished?: boolean;
  resume_file_key?: string;
  resume_status?: 'matched' | 'unassigned' | 'unmatched';
  resume_label?: string;
  resume_versions?: { file_key: string; position: number; duration: number; finished: boolean }[];
  duration?: number;
  marks?: string[];
  my_rating?: number;
  rated_at?: string;
  fanart_ratio?: number;
  reason_kind?: string;
  reason_text?: string;
  reason?: string;
  versions?: number;
  source_count?: number;
  has_metadata?: boolean;
  is_online?: boolean;
  palette?: MediaPalette;
  watch_later?: boolean;
  favorite?: boolean;
  collection_ids?: number[];
  has_chapters?: boolean;
  has_story?: boolean;
  urls?: {
    poster?: string;
    fanart?: string;
    thumb?: string;
    play_direct?: string;
    play_remux?: string;
  };
}

export interface FileMeasurement {
  preview_ref?: string;
  origin?: string; bitrate?: number; played_fields?: string[]; conflict?: boolean;
  source_id: number; label: string; online: boolean; library: string; bytes: number | null;
  seconds: number | null; parts: number; resolution?: string; measured?: boolean; evidence?: string;
  codec?: string; format?: string; added_at?: string; missing?: boolean;
  group_parts?: number; group_bytes?: number | null; group_seconds?: number | null;
}
export interface MediaSourceItem {
  observation_key?: string;
  file_fact?: FileMeasurement;
  id: number;
  library_key: string;
  file_path?: string;
  filename?: string;
  desktop_smb_path?: string;
  file_size: number;
  duration_sec?: number;
  resolution?: string;
  codec?: string;
  is_online: number;
  is_strm?: boolean | number;
  is_cloud_mount?: boolean | number;
  has_external_sub?: number;
  version_tags?: string[];
  play_direct?: string;
  play_remux?: string;
  play_transcode?: string;
  source_title?: string;
  part_number?: number;
  part_group?: number;
  part_count?: number;
}

export interface AuthUser {
  id?: number;
  user_id?: number;
  username: string;
  role: 'admin' | 'viewer' | string;
  display_name?: string;
  avatar_url?: string;
  is_disabled?: boolean;
  hidden_on_login?: boolean;
  allowed_library_ids?: string[] | null;
  can_download?: boolean;
  can_use_ai?: boolean;
  ai_daily_budget_usd?: number | null;
  can_cast?: boolean;
  can_edit_meta?: boolean;
  max_concurrent_sessions?: number;
  auth_mode?: string;
  csrf_token?: string;
  local_scope?: string;
}

export interface PublicLoginUser {
  id: number;
  username: string;
  display_name: string;
  avatar_url: string;
}

export interface AdminUserRecord {
  id: number;
  username: string;
  role: 'admin' | 'viewer' | string;
  display_name: string;
  avatar_url: string;
  is_disabled: boolean;
  hidden_on_login: boolean;
  allowed_library_ids: string[] | null;
  can_download: boolean;
  can_use_ai: boolean;
  ai_daily_budget_usd: number | null;
  can_cast: boolean;
  can_edit_meta: boolean;
  max_concurrent_sessions: number;
  active_sessions: number;
  created_at?: string;
  updated_at?: string;
}

export interface AuthSecuritySettings {
  hide_users_on_wan: boolean;
  hide_all_public_users: boolean;
  session_limit_policy: 'evict_oldest' | 'reject';
}

export type CardTitleField =
  | 'number'
  | 'title'
  | 'original_title'
  | 'actors'
  | 'year'
  | 'release_date'
  | 'studio'
  | 'series';

export interface CloudUserPreferences {
  theme_key: string;
  theme?: string;
  card_title_fields: CardTitleField[];
  grid_columns: number;
  still_columns: number;
  home_modules?: string[];
  [k: string]: unknown;
}

export interface MediaFile {
  file_fact?: FileMeasurement;
  id: number;
  is_online?: number | boolean;
  path: string;
  size: number;
  duration: number;
  definition: string;
  mosaic: string;
  has_subtitle_in_name: boolean;
  has_external_subtitle: boolean;
  library_id: number;
  source_title?: string;
  part_number?: number;
  part_group?: number;
  part_count?: number;
}

export interface StreamItem {
  key: string;
  file_id: number;
  name: string;
  size: number;
  duration: number;
  definition: string;
  has_subtitle: boolean;
  library: string;
  content_type: string;
  available: boolean;
  detail: string;
  source_title?: string;
  part_number?: number;
  part_group?: number;
  part_count?: number;
}

export interface CommentItem {
  id: number;
  body: string;
  created_at: string;
  updated_at: string;
  mine?: boolean;
}

export interface AnnotationItem {
  id: number;
  metadata_id: number;
  canonical_key?: string;
  file_key?: string;
  legacy_file_key?: string;
  file_label?: string;
  version_status?: 'matched' | 'unassigned' | 'unmatched';
  t_ms?: number;
  time_sec: number;
  body?: string;
  text: string;
  created_at?: string;
  number?: string;
  title?: string;
}

export interface AnnotationFileGroup {
  file_key: string;
  name: string;
  version_status?: 'matched' | 'unassigned' | 'unmatched';
  count: number;
}

export interface AnnotationsBundle {
  items: AnnotationItem[];
  unassigned_items: AnnotationItem[];
  files: AnnotationFileGroup[];
  requested_file_key: string;
}

export interface MetaOverrideFields {
  title?: string;
  plot?: string;
  studio?: string;
  publisher?: string;
  series?: string;
  release?: string;
  tags?: string[];
  actors?: string[];
}

export interface ActorDetail {
  id: number;
  name: string;
  gender?: string;
  age?: number | null;
  avatar?: string;
}

export interface ItemDetail extends MediaItem {
  plot_review?: {reason: string; original: string};
  removal_revision?: string;
  needs_scrape?: boolean;
  suggested_number?: string;
  triage_reason?: string;
  favorite: boolean;
  position: number;
  duration: number;
  finished: boolean;
  actor_details?: ActorDetail[];
  files: MediaFile[];
  sources?: MediaSourceItem[];
  marks: string[];
  stills: string[];
  still_terms?: Array<Array<{ id: string; name: string; group?: string }>>;
  stills_pending?: boolean;
  still_ratios?: number[];
  still_likes?: string[];
  watch_later?: boolean;
  comments: CommentItem[];
  my_rating?: number;
  rated_at?: string;
  collection_ids?: number[];
  frame_cover?: string;
  my_stills?: string[];
  poster_is_custom?: boolean;
  overridden?: boolean;
  locked_fields?: string[];
  palette?: MediaPalette;
  has_chapters?: boolean;
  chapter_count?: number;
  has_story?: boolean;
  story_styles?: string[];
  plot_summary?: string;
  plot_tags?: string[];
  trailers?: string[];
}

export interface LibraryInfo {
  key?: string;
  content_type_counts?: Record<string, number>;
  is_cloud_mount?: boolean;
  default_content_type?: string;
  disambiguator?: string;
  id: number;
  name: string;
  count: number;
  cover?: string;
  has_custom_cover?: boolean;
  posters?: string[];
}

export interface HomeContentCategory {
  key: string;
  label: string;
  count: number;
  cover?: string;
  has_custom_cover?: boolean;
  posters?: string[];
}

export interface HomeRow {
  kind: string;
  id: string;
  title: string;
  library_id?: number;
  content_type?: string;
  group_key?: string;
  count?: number;
  items: MediaItem[];
}

export type DailyMode = 'all' | 'plot' | 'visual' | 'explore';

export interface DailyDeckItem extends MediaItem {
  deck_reason?: string;
}

export interface DailyDeck {
  id: string;
  kind: string;
  badge?: string;
  title: string;
  subtitle?: string;
  formula_tags?: string[];
  save_mode?: 'dynamic' | 'snapshot' | 'auto';
  save_rules?: Record<string, unknown>;
  count: number;
  covers?: string[];
  items: DailyDeckItem[];
}

export interface HomeData {
  latest?: MediaItem[];
  is_empty_setup?: boolean;
  hero: MediaItem[];
  continue: MediaItem[];
  recommend: MediaItem[];
  daily_decks?: DailyDeck[];
  daily_mode?: DailyMode;
  banners: MediaItem[];
  rows: HomeRow[];
  category_rows?: HomeRow[];
  libraries: LibraryInfo[];
  content_categories?: HomeContentCategory[];
  generated_at: string;
  home_date?: string;
}

export interface BrowseResult {
  items: MediaItem[];
  total: number;
  offset: number;
  limit: number;
  sort?: string;
  order?: string;
}

export interface ClientConfig {
  content_types?: Array<{ key: string; label: string; count: number }>;
  owned_counts?: Record<string, number>;
  hidden_metadata_count?: number;
  version: string;
  image_token: string;
  playback_source: string;
  libraries: LibraryInfo[];
  public_amane_url?: string;
  generated_at?: string;
}

export interface ServerCapabilities {
  version: string;
  setup_required?: boolean;
  extensions: string[];
  role: 'admin' | 'viewer';
  supportsCookieAuth: boolean;
  supportsSignedMedia: boolean;
  supportsRemux: boolean;
  trailersEnabled?: boolean;
  publicAmaneUrl?: string;
  features?: Record<string, unknown> & { trailers?: { enabled?: boolean } };
  plugins?: {
    slots?: string[];
    loaded_count?: number;
    total_count?: number;
    actions?: Array<{
      plugin_id: string;
      id: string;
      label: string;
      placement?: string;
      requires_admin?: boolean;
    }>;
  };
  storage?: {
    db_dir?: string;
    assets_dir?: string;
    decoupled?: boolean;
    default_legacy_dir?: string;
    default_legacy_user_dir?: string;
  };
}

export interface MediaChapter {
  idx: number;
  start_ms: number;
  end_ms: number;
  kind: 'plot' | 'nsfw' | string;
  title: string;
  detail: string;
  quote_line?: number;
  quote_ms?: number;
  quote_text?: string;
  spoiler?: boolean;
  thumb_ms?: number;
  thumb?: string;
}

export interface PlotTagItem {
  id: number;
  name: string;
  category?: string;
  status?: string;
  count?: number;
  sample_mid?: number;
  featured_mid?: number;
  featured_chapter_idx?: number;
  featured_start_ms?: number;
  hook_quote?: string;
  cover?: string;
  covers?: string[];
}

export interface ChaptersPayload {
  ok: boolean;
  metadata_id: number;
  status: string;
  summary: string;
  source?: string;
  error?: string;
  tags: PlotTagItem[];
  chapters: MediaChapter[];
  llm_configured?: boolean;
  paused?: boolean;
}

export interface PlotTagSceneItem {
  metadata_id: number;
  number: string;
  title: string;
  actors?: string[];
  studio?: string;
  score?: number;
  poster?: string;
  fanart?: string;
  chapter_idx: number;
  chapter_title: string;
  start_ms: number;
  end_ms: number;
  kind: string;
  quote_text?: string;
  detail?: string;
  thumb?: string;
  is_pinned?: boolean;
}

export interface PlotTagTopActor {
  actor_id: number;
  name: string;
  avatar?: string;
  count: number;
  cover?: string;
}

export interface ActorPlotTagItem {
  id: number;
  tag: string;
  name: string;
  count: number;
  hook_quote?: string;
}

export interface PlotTagMediaResp {
  ok: boolean;
  tag: PlotTagItem;
  scenes?: PlotTagSceneItem[];
  top_actors?: PlotTagTopActor[];
  items: MediaItem[];
  total: number;
  page?: number;
  page_size?: number;
}

export interface StoryReading {
  style: string;
  previous: boolean;
  passages: Array<{
    number: number;
    title: string;
    pov?: string;
    narration: string;
    quote?: string;
    start_ms: number;
    end_ms: number;
  }>;
}

export type Narrator = 'female' | 'male' | 'third';
export type VoiceChoice = Narrator | 'original';

export interface ChapterVoice {
  position: number;
  origin: Narrator | '';
  selected: VoiceChoice;
  saved: Narrator[];
}

export interface StoryPage {
  voice?: ChapterVoice;
  readings?: StoryReading[];
  inline_dialogue?: boolean;
  idx: number;
  start_ms: number;
  end_ms?: number;
  kind?: string;
  spoiler?: boolean;
  pov?: string;
  tone?: string;
  epigraph?: string;
  title: string;
  context?: string;
  narration: string;
  quote?: string;
  thumb?: string;
  frames?: string[];
  frame_clips?: string[];
  clip?: string;
  clip_ms?: number;
}

export type StoryScriptResp = StoryResponse;

export interface StoryResponse {
  resume_chapter?: number;
  pending?: boolean;
  job_id?: string;
  total?: number;
  written?: number;
  warning?: string;
  error?: string;
  reading?: 'book' | 'slides' | '';
  previous?: boolean;
  active_revision?: string;
  previous_revision?: string;
  voice_revision?: string;
  rewrite_failed?: boolean;
  can_swap?: boolean;
  ok: boolean;
  metadata_id: number;
  style: string;
  story_title?: string;
  epigraph?: string;
  word_count?: number;
  cached?: boolean;
  novelized?: boolean;
  available_styles?: string[];
  pages: StoryPage[];
}

export interface ActorItem {
  id: number;
  name: string;
  image?: string;
  avatar?: string;
  live_portrait?: string;
  count?: number;
  media_count?: number;
  gender?: string;
  favorite?: boolean;
  isFavorite?: boolean;
  myRating?: number;
  aliases?: string[];
  cup?: string;
  birthday?: string;
  height?: number;
  posters?: Array<{ id: number; url: string }>;
}

export interface ActorDetail extends ActorItem {
  avatars?: string[];
  live_portrait_source?: string;
  can_generate_live_portrait?: boolean;
  tagline?: string;
  overview?: string;
  birthplace?: string;
  bust?: string | number;
  waist?: string | number;
  hip?: string | number;
  bio?: string;
  measurements?: string;
  debut?: string;
  stills?: string[];
  radar_followed?: boolean;
  sns?: Array<{ platform: string; label?: string; url: string; handle?: string; verified?: number }>;
}

export interface ContrastPair {
  id: string;
  front: string;
  back: string;
  ratio?: number;
  back_ratio?: number;
  front_source?: string;
  metadata_id: number;
  number: string;
  title: string;
}

export interface WardrobeStill {
  still_key: string;
  url: string;
  portrait_url?: string;
  metadata_id: number;
  number: string;
  title: string;
  score?: number;
}

export type WardrobeDimensionKey = 'outfit' | 'look' | 'state';

export interface WardrobeTag {
  key?: string;
  film_count?: number;
  stills?: WardrobeStill[];
  cover?: string;
  preview_urls?: string[];
  items?: Array<{ id: number; still_url?: string; number?: string; title?: string; poster?: string }>;
  name: string;
  count: number;
  group?: WardrobeDimensionKey;
  term_id?: string;
  term_ids?: string[];
  category?: string;
  sample_url?: string;
  ratio?: number;
}

export interface WardrobePeer {
  actor_id: number;
  name: string;
  avatar?: string;
  film_count: number;
  still_count: number;
  cover?: string;
  sample_item_id?: number;
  sample_number?: string;
  sample_title?: string;
}

export interface WardrobePeersResp {
  ok: boolean;
  group: WardrobeDimensionKey | string;
  name: string;
  term_ids: string[];
  total_actors: number;
  actors: WardrobePeer[];
  gallery_query?: { groups?: string[][] };
}

export interface VisualChannel {
  id: number;
  name: string;
  prompt_text?: string;
  color_hint?: string;
  is_builtin?: number;
  hidden?: number;
  count?: number;
  covers?: string[];
  cover?: string;
  tags?: string[];
}

export interface StillItem {
  url: string;
  metadata_id: number;
  number?: string;
  title?: string;
  ratio?: number;
  liked?: boolean;
  score?: number;
  actors?: string[];
}

export interface HighlightItem {
  file_id?: number;
  file_key?: string;
  file_label?: string;
  version_status?: string;
  revision?: string;
  t: number;
  ms: number;
  url: string;
  live_clip?: string;
  picked?: boolean;
  metadata_id?: number;
  number?: string;
  title?: string;
}

export interface HighlightsPayload {
  ok: boolean;
  id: number;
  file_id?: number;
  file_key?: string;
  duration?: number;
  items: HighlightItem[];
  pending?: number;
  reason?: string;
}

export interface PreviewMeta {
  ok: boolean;
  pending?: boolean;
  file_id?: number;
  url?: string;
  cols?: number;
  rows?: number;
  count?: number;
  w?: number;
  h?: number;
  interval?: number;
  duration?: number;
  reason?: string;
}

export interface ShortsItem {
  meta_id: number;
  canonical_key?: string;
  file_id?: number;
  file_key?: string;
  number: string;
  title: string;
  chapter_title?: string;
  start: number;
  dur: number;
  runtime?: number;
  score?: number;
  poster?: string;
  thumb?: string;
  cover?: string;
  play_direct?: string;
  play_remux?: string;
  hardsub?: boolean;
  wave_slot?: string;
  actor?: string;
  actor_img?: string;
  actor_id?: number;
  palette?: MediaPalette;
  cues?: Array<{ s: number; e: number; t: string }>;
  full_play?: boolean;
  content_type?: string;
  episode_label?: string;
  drama_key?: string;
  drama_title?: string;
  season?: number;
  episode_number?: number;
  finished?: boolean;
}

export interface RadarCoverage {
  phase?: 'continuing' | 'incomplete' | 'checked';
  legacy: boolean;
  next_pages: Record<string, number>;
  incremental?: boolean;
  incremental_sources?: string[];
  exclusive?: Record<string, number>;
  statuses?: Record<string, string>;
  scanned?: number;
  expected?: number;
  unique?: number;
  filtered?: number;
  owned?: number;
  eligible?: number;
  folded?: number;
  batches?: number;
  counts?: Record<string, number>;
  problems?: Record<string, string>;
}

export interface RadarFollow {
  coverage?: RadarCoverage | null;
  name?: string;
  actor_id: number;
  actor_name: string;
  avatar?: string;
  last_sync?: string;
  last_attempt?: string;
  last_status?: string;
  last_error?: string;
  last_fetched?: number;
  last_added?: number;
  last_sources?: string[] | string | null;
  owned_count: number;
  total_count: number;
  missing_count: number;
}

export interface RadarItemMatch {
  kind: string;
  target_value: string;
}

export interface RadarItem {
  edition_of?: string;
  base_owned?: boolean;
  collection?: boolean;
  pick_state?: string;
  pick_reason?: string;
  canonical_key?: string;
  runtime?: number;
  stills?: string[];
  id?: number;
  number: string;
  title: string;
  actor_id: number;
  actor_name?: string;
  kind?: string;
  matches?: RadarItemMatch[];
  release_date?: string;
  cover?: string;
  cover_alternatives?: string[];
  owned?: boolean;
  bucket?: string;
  state?: string;
  noise_reason?: string;
  provider?: string;
  metadata_id?: number;
}

export interface RadarResponse {
  collection?: { owned: number; total: number; baseline: string; review: number; folded: number };
  ok: boolean;
  syncing?: boolean;
  sync_state?: {
    running?: boolean;
    last_status?: string;
    last_error?: string;
    last_message?: string;
  };
  follows: RadarFollow[];
  tab_counts?: Record<string, number>;
  items: RadarItem[];
  legacyBuckets?: boolean;
  noise_items?: RadarItem[];
  noise_count?: number;
  providers?: Array<{
    provider: string;
    fail_count: number;
    in_cooldown: boolean;
    cooldown_mins: number;
    updated_at?: string;
    offline_ready?: boolean;
    cooldown_until?: number;
    last_error: string;
  }>;
}

export interface FacetItem {
  id: number;
  name: string;
  count: number;
  favorite?: boolean;
  is_favorite?: boolean;
  is_hidden?: boolean;
  cover?: string;
  logo?: string;
  prefixes?: string[];
  last_release?: string;
  posters?: Array<string | { id: number; url: string }>;
}

export interface SmartSearchChip {
  alternatives?: string[];
  id: string;
  kind: string;
  label: string;
  negated?: boolean;
}

export interface SmartSearchScene {
  metadata_id: number;
  number: string;
  title: string;
  poster?: string;
  thumb?: string;
  chapter_title?: string;
  start_ms: number;
  end_ms?: number;
  quote_text?: string;
  detail?: string;
  score?: number;
}

export interface SmartSearchResponse {
  total?: number;
  notice?: string;
  partial_count?: number;
  ok: boolean;
  q: string;
  parsed?: {
    llm_decomposed?: boolean;
    ai_reranked?: boolean;
    chip_objs?: SmartSearchChip[];
    summary?: string;
  };
  ai_reranked?: boolean;
  chips?: SmartSearchChip[];
  movies: MediaItem[];
  stills: StillItem[];
  scenes?: SmartSearchScene[];
  chapters?: SmartSearchScene[];
  relaxed_reason?: string;
  followups?: string[];
}

export interface SearchAliasItem {
  alias: string;
  target: string;
  kind?: string;
  source?: 'user' | 'builtin';
}

export interface TasteResponse {
  preset: string;
  explore_ratio?: number;
  presets: Array<{ key: string; label: string; desc: string }>;
  samples: {
    rated: number;
    favorites: number;
    watched: number;
    seeds: number;
  };
  actors: Array<{ name: string; count: number; ratio: number }>;
  tags: Array<{ name: string; count: number; ratio: number }>;
  series: Array<{ name: string; count: number; ratio: number }>;
  studios: Array<{ name: string; count: number; ratio: number }>;
  eras?: Array<{ name: string; count: number; ratio: number }>;
  plot_tags?: Array<{ name: string; count: number; ratio: number }>;
}

export interface StatsOverview {
  favorites?: number;
  history?: number;
  finished?: number;
  library_items?: number;
  total_seconds?: number;
  total_hours?: number;
  streak_days?: number;
  active_days?: number;
  avg_rating?: number;
}

export interface CalendarDay {
  date: string;
  count: number;
  seconds?: number;
}

export interface TierEntry {
  id: number;
  kind?: string;
  name?: string;
  number?: string;
  title?: string;
  poster?: string;
  score?: number;
}

export interface TierRow {
  key: string;
  label: string;
  color?: string;
  items: TierEntry[];
}

export interface TierData {
  id?: number;
  created_at?: string;
  total: number;
  rows: TierRow[];
}

export interface CollectionItem {
  id: number;
  name: string;
  n?: number;
  count?: number;
  created_at?: string;
  covers?: string[];
}

export interface SubtitleItem {
  id: string;
  label?: string;
  name?: string;
  lang?: string;
  source?: string;
  format?: string;
  url?: string;
  selected?: boolean;
  source_id?: number;
  playback_disabled?: boolean;
  analysis_only?: boolean;
}

export interface SubtitleSearchResult {
  provider: string;
  name: string;
  lang?: string;
  lang_tag?: string;
  score?: number;
  meta?: number;
  meta_score?: number;
  content?: number;
  score_kind?: 'meta' | 'full' | 'error' | string;
  reasons?: string[];
  detail?: Record<string, unknown>;
  ref: string;
  size?: number;
}

export interface SubtitleAutoTask {
  id: string;
  status: string;
  total?: number;
  done?: number;
  matched?: number;
  failed?: number;
  created_at?: string;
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
  radar_proxy?: string;
  active_profile_id?: number;
  profiles?: Array<{
    id: number;
    name: string;
    base_url: string;
    api_key_set: boolean;
    api_key_hint: string;
    model: string;
  }>;
}

export interface LlmUsageResp {
  ok: boolean;
  currency?: string;
  today: { films: number; calls?: number; tokens: number; cost: number };
  month30: { films: number; calls?: number; tokens: number; cost: number };
  all_time?: { films: number; calls?: number; tokens: number; cost: number };
  limits: { daily_max_films: number; daily_max_tokens: number };
  paused: boolean;
  pause_reason?: string;
  analyzed_total: number;
  backfill?: {
    status: string;
    total: number;
    done: number;
    skipped: number;
    failed: number;
    running?: boolean;
    current_number?: string;
  };
  recent?: Array<{
    id: number;
    number?: string;
    model: string;
    tok_in: number;
    tok_out: number;
    cost: number;
    status: string;
    feature_label?: string;
    created_at: string;
  }>;
}

export interface AnalyzedFilmItem {
  metadata_id: number;
  number: string;
  title: string;
  poster?: string;
  summary?: string;
  chapter_count: number;
  has_story: boolean;
  tags: string[];
  updated_at?: string;
}

export interface StorageBlock {
  key: string;
  label: string;
  desc?: string;
  used_mb: number;
  files?: number;
  limit_mb?: number | null;
  budget_mb?: number;
  cleanable?: boolean;
  risk_level?: 'safe' | 'low' | 'protected' | string;
  origin?: string;
  clean_consequence?: string;
  clean_label?: string;
  status?: 'ok' | 'near' | 'over' | string;
}

export interface StorageDbTableStat {
  name: string;
  label: string;
  used_mb: number;
  rows?: number;
}

export interface StorageDbBreakdown {
  catalog?: { total_mb: number; tables: StorageDbTableStat[] };
  user?: { total_mb: number; tables: StorageDbTableStat[] };
}

export interface StorageReport {
  ok: boolean;
  total_mb: number;
  free_mb?: number;
  free_gb?: number;
  reclaimable_mb?: number;
  protected_mb?: number;
  blocks: StorageBlock[];
  db_breakdown?: StorageDbBreakdown;
}

export interface SavedView {
  ownerScope?: string;
  contentType?: string;
  id: string;
  name: string;
  libraryIds: number[];
  sort: string;
  order: 'asc' | 'desc';
  marks: string[];
  minRating: number;
  colorMood: string;
  q: string;
  collectionId?: number;
  facetKind?: string;
  facetName?: string;
  watchState?: '' | 'unwatched' | 'watched' | 'fav' | 'rated';
  watchLater?: boolean;
  multiOnly?: boolean;
  onlineOnly?: boolean;
  criteria?: Record<string, string>;
  groupKey?: string;
  qmode?: 'and' | 'or';
  yearFrom?: string;
  yearTo?: string;
  prefix?: string;
  minScore?: number;
  studio?: string;
  publisher?: string;
  series?: string;
  director?: string;
  tagNames?: string[];
  ageBand?: string;
  femaleN?: number[];
  femaleMin?: number;
  maleN?: number[];
  maleMin?: number;
}

export type LayoutMode = 'masonry' | 'justified' | 'grid' | 'list';

export interface SubtitleStylePrefs {
  fontSize: number; // 14..32 px
  bgOpacity: number; // 0 | 0.45 | 0.78
  bottomOffset: number; // 6..26 %
  color: string;
}

export interface LocalUserPrefs {
  ambientGlow: boolean;
  hoverScrub: boolean;
  defaultExternalPlayer: 'mpv' | 'potplayer' | 'iina' | 'vlc' | 'infuse';
  seekStep?: number;
  subStyle: SubtitleStylePrefs;
  shortcuts: {
    search: string;
    bossKey: string;
    toggleRail: string;
    quickLook: string;
    favorite: string;
    watchLater: string;
    tagModal: string;
    shortcutsHelp: string;
  };
}

export interface LightboxImage {
  stillIndex?: number;
  fileKey?: string;
  momentMs?: number;
  picked?: boolean;
  revision?: string;
  url: string;
  title?: string;
  subtitle?: string;
  metadataId?: number;
  timestampSec?: number;
  liked?: boolean;
  galleryTerms?: Array<{ id: string; name: string; group?: string }>;
}

export interface MiniPlayerState {
  metaId: number;
  number: string;
  title: string;
  poster?: string;
  fileKey?: string;
  currentTime: number;
  duration: number;
  streamUrl: string;
  muted?: boolean;
  volume?: number;
  playbackRate?: number;
  paused?: boolean;
}
