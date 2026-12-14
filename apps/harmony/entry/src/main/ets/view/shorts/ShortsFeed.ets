import { BusinessError } from '@kit.BasicServicesKit';
import { httpGet } from '../../common/Http';
import { PoolParams } from '../../common/PoolParams';
import { Store } from '../../common/Store';

export interface ShortItem {
  meta_id: number;
  file_id: number;
  start: number;
  dur: number;
  cover: string;
  /** 首帧还没抽出来时（cover 404）的退路：影片海报。老服务端可能没有这个字段，用 ?? '' 兜。 */
  poster?: string;
  score: number;
  skin: number;
  number: string;
  title: string;
  runtime: number;
  /** 右侧栏：女优名（metadata.actors 的第一位，2.6.2.16）。 */
  actor?: string;
  /** 右侧栏头像；查不到就是空串，客户端画首字圆形兜底。 */
  actor_img?: string;
  /** 演员 id（点头像跳演员详情用；0/缺省 = 不跳）。 */
  actor_id?: number;
}

export interface ShortsResp {
  ok: boolean;
  items: ShortItem[];
  pending: number;
  reason?: string;
}

/**
 * 刷一刷的**预取缓存**（2.6.2.15 复原 2.6.1.82 的「进来不该有加载态」）。
 *
 * 为什么需要它：负一屏现在是「跟手叠层」，`ShortsView` 只在拖动时才挂载。
 * 以前它是常驻页（App 启动就存在，Swiper 第 0 页），数据早就备好了，所以进来看不到
 * 「正在取片段」；改成叠层后每次进来才发请求，**首次会话必等一次冷计算**
 * （服务端要扫候选，实测 5732ms）→ 加载态又固定出现了。
 *
 * 这里在 App 启动时就把 `/api/user/shorts` 拉一次放进模块缓存：
 *   - 进负一屏直接用缓存铺首屏，**不发请求、不闪加载态**；
 *   - 缓存超过 `SHORTS_CACHE_TTL` 就在后台静默换新，仍然先给旧的（不阻塞）。
 */
export let SHORTS_CACHE: ShortItem[] = [];
export let SHORTS_CACHE_AT: number = 0;        // 毫秒时间戳
export let SHORTS_CACHE_PENDING: number = 0;
export let SHORTS_CACHE_ERR: string = '';
let SHORTS_INFLIGHT: Promise<void> | undefined = undefined;
/**
 * 这份缓存对应的「候选池条件串」（`plib=..&ptag=..` 或 `pool=all`）。
 * 用户在设置里改了范围，条件串一变就当作无缓存 —— 否则会拿旧范围的片段继续刷。
 */
export let SHORTS_CACHE_KEY: string = '';

/** 清缓存（设置页改条件后调用：下一次进负一屏立即按新范围取）。 */
export function resetShortsCache(): void {
  SHORTS_CACHE = [];
  SHORTS_CACHE_AT = 0;
  SHORTS_CACHE_PENDING = 0;
  SHORTS_CACHE_ERR = '';
  SHORTS_CACHE_KEY = '';
}

/** 缓存多久算旧（到点后台换新；旧数据仍先给，保证首屏零等待）。 */
export const SHORTS_CACHE_TTL: number = 120000;

/**
 * 预取 / 取新。幂等：同一时刻只有一个请求在飞，进页面时 `await` 它即可复用。
 * 错误不外抛（避免组件里多一层 try），错误文案存在 `SHORTS_CACHE_ERR`。
 */
export function prefetchShorts(): Promise<void> {
  if (SHORTS_INFLIGHT !== undefined) {
    return SHORTS_INFLIGHT;
  }
  // 条件变了（用户在设置里改了刷一刷的范围）→ 旧缓存作废，立即按新范围取
  const key: string = PoolParams.shortsQuery();
  if (key !== SHORTS_CACHE_KEY) {
    resetShortsCache();
  }
  if (SHORTS_CACHE.length > 0 && Date.now() - SHORTS_CACHE_AT < SHORTS_CACHE_TTL) {
    return Promise.resolve();
  }
  if (!Store.I.ready) {
    return Promise.resolve();
  }
  const task: Promise<void> = doFetchShorts();
  SHORTS_INFLIGHT = task;
  task.then(() => {
    SHORTS_INFLIGHT = undefined;
  }, () => {
    SHORTS_INFLIGHT = undefined;
  });
  return task;
}

async function doFetchShorts(): Promise<void> {
  try {
    // 候选范围（2026-11-14）：跟首页大图共用同一套条件拼法，见 `common/PoolParams.ets`。
    // 开关关掉时这里是 `pool=all`，行为与旧版完全一致。
    const key: string = PoolParams.shortsQuery();
    const text: string = await httpGet(
      `${Store.I.user}/api/user/shorts?limit=20&${key}`, Store.I.token);
    const data: ShortsResp = JSON.parse(text) as ShortsResp;
    const list: ShortItem[] = data.items === undefined || data.items === null ? [] : data.items;
    const pending: number = data.pending === undefined || data.pending === null ? 0 : data.pending;
    SHORTS_CACHE_PENDING = pending;
    SHORTS_CACHE_AT = Date.now();
    SHORTS_CACHE_KEY = key;
    if (list.length > 0) {
      SHORTS_CACHE = list;
      SHORTS_CACHE_ERR = '';
      console.info(`[amane] shorts prefetch ok n=${list.length} pending=${pending}`);
      return;
    }
    // 空结果也记一条：省得每次进来都重打一遍冷查询
    SHORTS_CACHE_ERR = data.reason !== undefined && data.reason.length > 0
      ? data.reason
      : (pending > 0 ? '素材正在准备，稍等一会儿再刷' : '还没有可刷的片段');
  } catch (err) {
    const e = err as BusinessError;
    const code: number = e.code === undefined || e.code === null ? -1 : Number(e.code);
    const msg: string = e.message === undefined || e.message === null ? '' : `${e.message}`;
    const brief: string = msg.length > 60 ? msg.substring(0, 60) : msg;
    SHORTS_CACHE_ERR = brief.length > 0 ? `取不到片段（${code} · ${brief}）` : `取不到片段（${code}）`;
    SHORTS_CACHE_AT = Date.now();
    console.error(`[amane] shorts prefetch: ${code} ${msg}`);
  }
}


export function setShortsCacheItems(items: ShortItem[]): void { SHORTS_CACHE = items; SHORTS_CACHE_AT = Date.now(); }
