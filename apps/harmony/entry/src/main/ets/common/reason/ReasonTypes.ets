import { LibraryStats, MediaItem, StatKV } from '../Types';

export interface ReasonLine {
  id: number;
  number: string;
  title: string;
  /** 主理由；空串 = 这部今天没找到说法。 */
  reason: string;
  /** 偶尔追加的一句补充，多数时候为空。 */
  extra: string;
}

export interface ReasonPack {
  /** 行级副标题（替换原来那句「每天换一批 · 高清横幅」）。 */
  headline: string;
  /** 抽屉顶部的一句整体说明。 */
  topic: string;
  lines: ReasonLine[];
  /** 今天真的写出了几句（含补充句）。 */
  count: number;
}

export interface Cand {
  group: string;
  /** 事实 id：同一天、同一批里只允许出现一次，避免 12 张卡齐刷刷说「没看过」。 */
  fact: string;
  /** 句式 id（同事实的不同说法）。 */
  key: string;
  text: string;
}

export interface Ymd {
  y: number;
  m: number;
  d: number;
}

export interface SeenEntry {
  id: number;
  day: string;
}

/** 一批卡的统计快照：所有「这批里最…」都从这里取，不重复扫列表。 */
export interface BatchCtx {
  n: number;
  scores: number[];
  runtimes: number[];
  years: number[];
  maxScore: number;
  minScore: number;
  avgScore: number;
  maxRuntime: number;
  minRuntime: number;
  maxYear: number;
  minYear: number;
  unseen: number;
  rated: number;
  maxTags: number;
  maxActors: number;
  noMarks: number;
  tags: Map<string, number>;
  actors: Map<string, number>;
  series: Map<string, number>;
  studios: Map<string, number>;
  prefixes: Map<string, number>;
  recent: MediaItem[];
  /** 最近在看那批的集合，用来找「和正在看的…」关联。 */
  recentSeries: Map<string, string>;
  recentActors: Map<string, string>;
  recentTags: Map<string, string>;
  recentStudios: Map<string, string>;
  recentYears: Map<string, string>;
  recentTopScore: number;
  today: Date;
  seed: string;
  seen: Map<number, string>;
  streak: number;
  festival: string;
  season: string;
  weekday: string;
  phase: string;
  dayOfYear: number;
  daysLeft: number;
  /** 全库统计摘要；undefined = 老服务端 / 统计失败，library 族整体跳过。 */
  stats: LibraryStats | undefined;
  libTotal: number;
  libScored: number;
  libAvg: number;
  libMax: number;
  libWatched: number;
  libFav: number;
  libTagKinds: number;
  libActorKinds: number;
  libPrefixKinds: number;
  libMinYear: number;
  libMaxYear: number;
  libScoreBins: number[];
  libRuntimeBins: number[];
  libTags: Map<string, number>;
  libActors: Map<string, number>;
  libSeries: Map<string, number>;
  libStudios: Map<string, number>;
  libPrefixes: Map<string, number>;
  libYears: Map<string, number>;
}

export const PREF_ON: string = 'reason_enabled';
export const PREF_SEEN: string = 'reason_seen_v1';
export const PREF_STREAK: string = 'reason_streak_v1';
/** 当天理由快照：详情页按 id 查，任意入口进详情页都能看到。 */
export const PREF_PACK: string = 'reason_pack_v2';
export const DEFAULT_SUBTITLE: string = '每天换一批 · 高清横幅';
/** library = 全库级事实；whim = 天马行空 / 气氛组（明说不是事实）。 */
export const GROUPS: string[] =
  ['history', 'rank', 'batch', 'behavior', 'meta', 'mood', 'library', 'whim'];

/**
 * 这个库是成人影片库，标签里含露骨词。全库稀有标签探测器只挑能大方念出来的词：
 * 理由要有趣，但不拿露骨标签当噱头，也不复述到气氛组文案里。
 */
export const TAG_SKIP: string[] = [
  '乱', '伦', '凌', '辱', 'SM', '痴', '漢', '汉', '强', '姦', '奸', '調教', '调教',
  '中出', '乳交', '口交', '淫', '射', '縛', '缚', '折磨', '凌虐', '侵犯', '睡眠',
  'M女', 'S女', '肛', '潮', '膣', '姦', '痴女', 'レイプ', 'オーガズム', 'アクメ',
  '中亚', '其他癖好'
];

export interface SavedPack {
  day: string;
  lines: ReasonLine[];
}

export interface Rare {
  k: string;
  n: number;
}

export const WEEKDAYS: string[] = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
export const SEASONS: string[] = ['冬', '春', '夏', '秋'];

/** 公历节日（农历节气不硬猜，避免写错日子）。 */
export const FESTIVALS: string[] = [
  '1-1:元旦', '2-14:情人节', '3-8:今天', '4-1:愚人节', '5-1:劳动节',
  '6-1:儿童节', '8-15:今天', '10-1:国庆', '10-31:万圣夜',
  '11-11:双十一', '12-24:平安夜', '12-25:圣诞', '12-31:跨年夜'
];

