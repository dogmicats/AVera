import { HomeData, MediaItem } from '../../common/Types';
import { Reason, ReasonPack } from '../../common/Reason';

export interface LibCard {
  id: number;
  name: string;
  count: number;
  /** 用户换过的封面；空串 = 用 posters 拼贴。 */
  cover: string;
  posters: string[];
}

export function emptyHome(): HomeData {
  const data: HomeData = {
    hero: [], continue: [], recommend: [], banners: [], rows: [], libraries: [], generated_at: ''
  };
  return data;
}

/** 理由还没算出来 / 关掉时，副标题退回原来那句，行头也不出现「推荐理由」。 */
export function emptyReasons(): ReasonPack {
  return { headline: Reason.DEFAULT_SUBTITLE, topic: '', lines: [], count: 0 };
}

/**
 * 首页预热节流（2.6.1.85）：`metaId → 上次预热时刻`。
 *
 * 首页那张大图是「最短路径」的播放入口（点一下「立即播放」就开流），没有详情页那段
 * 「用户要看两秒」的缓冲。在这里先替它把服务端首块热起来，点下去才会快。
 * 同一部片 10 分钟内只热一次，别让来回刷首页把网盘回源拉爆。
 */
export const HOME_WARM_AT: Map<number, number> = new Map();

/**
 * 首页的一行（2.5.2 起首页由数据驱动）。
 *
 * `kind` 决定用哪个组件渲染：`cast` 是甄选入口卡、`banner` 是横幅行、
 * 其余（`continue` / `row`）都是普通的横向海报行。`key` 同时是偏好里的键名，
 * 一旦发布不要再改（改了用户存的顺序就对不上了）。
 */
export interface HomeSection {
  key: string;
  kind: string;
  title: string;
  subtitle: string;
  libraryId: number;
  /** 自定义分组键（当 kind==='group' 时有效）。 */
  groupKey?: string;
  /** `more` 按钮去哪：`history` 走观看记录，`group` 走自定义分组，`library` 走这个媒体库。 */
  moreKind: string;
  items: MediaItem[];
}
