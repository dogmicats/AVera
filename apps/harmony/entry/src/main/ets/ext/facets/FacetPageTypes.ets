export const PAGE_SIZE: number = 30;

/** 服务端 pending_pick 表的决策行（由 capabilities.plugins 动态启用，零硬编码标签名）。 */
export interface PickState {
  decision: string;
  target: string;
  state: string;
}

/** 点「要 / 不要」时提交的 body。 */
export interface DecideBody {
  number: string;
  decision: string;
  target: string;
  metadata_id: number;
  source: string;
}

export interface TagStat {
  id: number;
  name: string;
  count: number;
  ratio: number;
}

/**
 * 公开扩展 facets：某个分类（标签 / 系列 / 制片商 / 我的标签）下的影片墙。
 *
 * 这轮补上「筛选 + 排序」：排序支持发行时间 / 番号 / 评分 / 时长，
 * 筛选支持有字幕、无码/破解/流出、4K —— 和影片库同一套口径，全部下推给上游。
 * 系列页额外把前四张海报拼成四宫格放进标题栏，系列一眼能认出来
 * （详情页的系列卡用的是同一套四宫格视觉）。
 */
export interface FacetLogo {
  id: number;
  name: string;
  url: string;
}

