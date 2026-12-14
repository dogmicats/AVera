import { CalDay } from '../../view/HeatCalendar';

export const ST_LOADING: string = 'loading';
export const ST_OK: string = 'ok';
/** 服务端说「还在积累」（`ok:false`）或数据为 0。 */
export const ST_EMPTY: string = 'empty';
/** 端点不存在 / 网络失败：老服务端还没这组接口。 */
export const ST_OFF: string = 'off';

export const TREND_WEEKS: number = 12;
export const TREND_H: number = 120;
export const TOP_LIMIT: number = 10;

/** 服务端口径版本：≥2 才认 `from` / `to` / `scope`（1.4.0 是第一版）。 */
export const MIN_STATS_VER_FILTER: number = 2;

/** 跳演员作品页的参数（与 `SearchPage` 里那份同形，别跨页 import）。 */
/** 观影日历（2.6.1.25）：一天一格，只有看过的日子才回来。 */
export interface CalendarData {
  days: CalDay[];
  from: string;
  to: string;
  window: number;
  active_days: number;
  best: CalDay | null;
  max_streak: number;
}

export interface CalendarRes {
  ok: boolean;
  confidence: string;
  reason?: string;
  data: CalendarData;
}

export interface ActorNav {
  id: number;
  name: string;
}

/** 跳分类影片墙的参数。 */
export interface FacetNav {
  kind: string;
  id: number;
  name: string;
}

/** 跳详情页的参数（`pages/DetailPage` 只认 `id`）。 */
export interface FilmNav {
  id: number;
}

export interface OverviewData {
  films: number;
  finished: number;
  seconds: number;
  days: number;
  /** 当前连续天数（只在这两天有记录时才非 0）。 */
  streak: number;
  /** 最长连续天数。 */
  longest_streak: number;
  samples: number;
  suspicious: number;
  dropped: number;
  from: string;
  to: string;
  /** 不受筛选影响的可用范围（「你的数据从哪到哪」）。1.4.1 起才有。 */
  available_from: string;
  available_to: string;
  /** 两个口径各多少条采样：测试版切口径时用来显示「测试数据 36 条」。 */
  scope_samples: ScopeSamples;
}

export interface ScopeSamples {
  real: number;
  test: number;
}

/** 服务端回显的本次筛选（null 表示没限制）。 */
export interface StatsRange {
  from: string;
  to: string;
}

export interface OverviewRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  /** 有 `range` 字段 = 服务端认 from/to/scope（口径版本 ≥ 2）。 */
  range?: StatsRange;
  scope?: string;
  data: OverviewData;
}

export interface TrendWeek {
  week: string;
  from: string;
  to: string;
  films: number;
  finished: number;
  /** 完成率 0–1（服务端算好的，客户端不再除）。 */
  rate: number;
  seconds: number;
  hours: number;
}

export interface TrendData {
  weeks: TrendWeek[];
  weeks_count: number;
  films: number;
}

export interface TrendRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: TrendData;
}

export interface WhenData {
  /** 每个小时看了多少**秒**（不是部数）。 */
  hours: number[];
  hours_samples: number[];
  weekdays: number[];
  weekday_samples: number[];
  peak_hour: number;
  peak_weekday: number;
  unknown_samples: number;
}

export interface WhenRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: WhenData;
}

export interface HeatData {
  mid: number;
  /** 已按峰值归一到 0–1，客户端直接当强度用。 */
  buckets: number[];
  secs: number[];
  total_secs: number;
  peak_bucket: number;
  /** 一个桶占多少百分比（20 桶 → 5.0）。 */
  bucket_pct: number;
}

export interface HeatRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: HeatData;
}

export interface TopItem {
  id: number;
  name: string;
  films: number;
  seconds: number;
  hours: number;
}

export interface TopData {
  kind: string;
  items: TopItem[];
  films: number;
}

export interface TopRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: TopData;
}

/** 热力条上「挑一部」的候选：来自现成的观看记录接口，不新增服务端依赖。 */
export interface HeatPick {
  id: number;
  label: string;
}

export interface HistoryLite {
  id: number;
  number: string;
  title: string;
}

export interface HistoryRes {
  items: HistoryLite[];
}

/** 制片商没有 id（服务端 `nid = 0`），点的时候现查一次拿 id 再跳。 */
export interface FacetItem {
  id: number;
  name: string;
}

export interface FacetListRes {
  items: FacetItem[];
}

/** 偏好榜 / 热度条上的胶囊。 */
export interface PickChip {
  id: number;
  label: string;
  picked: boolean;
}

/** 「该隐藏的标签」候选（服务端 `stats/tag-hygiene`）。 */
export interface HygieneItem {
  id: number;
  name: string;
  films: number;
  coverage: number;
  reason: string;
}

export interface HygieneData {
  items: HygieneItem[];
  hidden: number;
}

export interface HygieneRes {
  ok: boolean;
  version: number;
  data: HygieneData;
}

export interface PurgeRes {
  ok: boolean;
  removed: number;
}

export interface TestDataRes {
  ok: boolean;
  films: number;
  samples: number;
  removed: number;
}

// ---- v2（2.5.3 延续）：弃片 / 吃灰 / 漏斗 / 评分冲突 ------------------------
// 字段以服务端 1.4.2 的实际实现为准（`stats_dropoff` 等五个路由），
// 契约回填在 `docs/TASKS/2.5.3-report-v2.md` §2。页面只渲染，口径全在服务端。

export interface DropItem {
  id: number;
  name: string;
  /** 打开过的部数（累计观看 ≥60s）。 */
  opened: number;
  dropped: number;
  /** 弃片率 0–1（服务端算好的）。 */
  rate: number;
}

export interface DropData {
  kind: string;
  items: DropItem[];
  /** 全部实体合计：打开多少部、弃了多少部。 */
  opened: number;
  dropped: number;
  cutoff: string;
  min_sample: number;
}

export interface DropRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: DropData;
}

export interface DropCurveData {
  /** 10 个桶：最后停在那一档的**部数**（直方图）。 */
  buckets: number[];
  /** 10 个桶：撑到这一档的**累计比例**（0–1），服务端说明「最后一项≈完成率」。 */
  reached: number[];
  films: number;
  avg_runtime_secs: number;
}

export interface DropCurveRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: DropCurveData;
}

export interface IdleFilm {
  id: number;
  number: string;
  title: string;
  /** 收藏时间（服务端只给这个，没有「放了几天」）。 */
  fav_at: string;
}

export interface IdleActor {
  id: number;
  name: string;
  /** 收藏了几部他的片（都没打开）。 */
  films: number;
}

export interface IdleStudio {
  name: string;
  films: number;
}

export interface IdleData {
  items: IdleFilm[];
  total: number;
  days: number;
  cold_actors: IdleActor[];
  cold_studios: IdleStudio[];
}

export interface IdleRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: IdleData;
}

export interface FunnelData {
  /** 窗口内新增的收藏数（三段的分母）。 */
  favorited: number;
  opened: number;
  finished: number;
  /** 打开 / 收藏。 */
  open_rate: number;
  /** 看完 / 打开。 */
  finish_rate: number;
  /** 看完 / 收藏 —— 漏斗总转化，页面标「收藏 → 看完」用这个。 */
  overall: number;
  days: number;
  cutoff: string;
}

export interface FunnelRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: FunnelData;
}

export interface ConflictFilm {
  id: number;
  score: number;
  /** 完成率 0–1（字段名是 ratio，不是 rate）。 */
  ratio: number;
  secs: number;
  number: string;
  title: string;
}

export interface RepeatFilm {
  id: number;
  /** 重看次数（字段名是 replays）。 */
  replays: number;
  secs: number;
  number: string;
  title: string;
}

export interface UpstreamCmp {
  count: number;
  /** 我（5 星）减上游大众分（同为 5 分制）的均值，正数=我给得更高。 */
  mean_diff: number;
  /** 比大众严的比例 0–1。 */
  harsh: number;
  /** 5 分制下差距 > 1 分的比例 0–1。 */
  gap: number;
}

export interface ConflictData {
  high_low: ConflictFilm[];
  repeats: RepeatFilm[];
  vs_upstream: UpstreamCmp;
  opened: number;
}

export interface ConflictRes {
  ok: boolean;
  version: number;
  confidence: string;
  reason: string;
  data: ConflictData;
}

// ---- 2.5.4 Tier 图：统计页那块卡片 -----------------------------------------
// 只读 `/tier/current`（服务端挑好的那张）+ 渲染前几张缩略图与各档人数。

export interface TierCurItem {
  id: number;
  kind: string;
  name: string;
  number: string;
  image: string;
  score: number;
}

export interface TierCurRow {
  score: number;
  title: string;
  items: TierCurItem[];
  more: number;
}

export interface TierCurData {
  id: number;
  created_at: string;
  total: number;
  tiers: TierCurRow[];
}

export interface TierCurRes {
  ok: boolean;
  version: number;
  reason: string;
  data: TierCurData;
}


/** `Date` → `YYYY-MM-DD`（按本地时区，别用 toISOString —— 那是 UTC，晚上会差一天）。 */
