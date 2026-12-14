import { ItemDetail } from '../../common/Types';

export interface StreamChoiceResult {
  item_id: number;
  file_key: string;
  updated_at: string;
}

/** 剧照查看器入参（pages/ImageViewerPage）。 */
export interface StillParams {
  urls: string[];
  index: number;
  title: string;
}

export function emptyDetail(): ItemDetail {
  const d: ItemDetail = {
    id: 0, number: '', title: '', plot: '', actors: [], tags: [], studio: '', series: '',
    release: '', runtime: 0, content_type: '', score: 0, poster: '', fanart: '',
    favorite: false, position: 0, duration: 0, finished: false, files: [], marks: [], stills: [],
    still_ratios: [], still_likes: [], comments: [], ingest: []
  };
  return d;
}

/**
 * 详情页预热节流（2.6.1.84）：`metaId → 上次预热时刻`。
 * 模块级，页面来回进出不会重置；同一部片 10 分钟内只热一次。
 */
export const WARM_AT: Map<number, number> = new Map();

/** 服务端 pending_pick 的决策行。 */
export interface PickRow {
  decision: string;
}

/** 点「要 / 不要」时提交的 body。 */
export interface PendingDecide {
  number: string;
  decision: string;
  target: string;
  metadata_id: number;
  source: string;
}

