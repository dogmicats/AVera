import { LibraryStats, MediaItem } from './Types';
import { Store } from './Store';
import {
  BatchCtx, DEFAULT_SUBTITLE, PREF_ON, PREF_PACK, ReasonLine, ReasonPack, SavedPack, SeenEntry
} from './reason/ReasonTypes';
import { loadSeen, readStreak, saveSeen, ymdStr } from './reason/ReasonUtils';
import { chooseFor, makeCtx, makeHeadline, makeTopic } from './reason/ReasonEngine';

export { ReasonLine, ReasonPack };

export class Reason {
  static readonly DEFAULT_SUBTITLE: string = DEFAULT_SUBTITLE;

  static enabled(): boolean {
    return Store.I.prefString(PREF_ON, '1') !== '0';
  }

  static setEnabled(on: boolean): void {
    Store.I.prefSetString(PREF_ON, on ? '1' : '0');
  }

  /**
   * 生成整批理由。同一天、同一批 id 反复调用结果一致（本地记忆只按天推进）。
   * `stats` 为 undefined 时（老服务端）全库族整体跳过，其余理由不受影响。
   */
  static build(items: MediaItem[], recent: MediaItem[], stats: LibraryStats | undefined): ReasonPack {
    const today: Date = new Date();
    const seed: string = ymdStr(today);
    const seen: SeenEntry[] = loadSeen();
    const streak: number = readStreak(seed);
    const ctx: BatchCtx = makeCtx(items, recent, today, seen, streak, stats);
    const picks: string[] = chooseFor(items, ctx);
    const lines: ReasonLine[] = [];
    let count: number = 0;
    for (let i = 0; i < items.length; i++) {
      // 服务端理由优先（2026-11-15）：每日推荐现在是「先定理由再挑片」，
      // 每部自带一句 reason_text（如「你给《X》5 星 · 同演员 A」）。
      // 客户端这套是按「这 12 部里最高分 / 同系列」事后凑的，只能当兜底。
      const srv: string = items[i].reason_text === undefined ? '' : `${items[i].reason_text}`;
      let raw: string = picks[i];
      if (srv.length > 0) {
        raw = srv;
      }
      const bar: number = raw.indexOf('｜');
      const main: string = bar >= 0 ? raw.substring(0, bar) : raw;
      const extra: string = bar >= 0 ? raw.substring(bar + 1) : '';
      if (main.length > 0) {
        count++;
      }
      if (extra.length > 0) {
        count++;
      }
      lines.push({
        id: items[i].id,
        number: items[i].number,
        title: items[i].title.length > 0 ? items[i].title : items[i].number,
        reason: main,
        extra: extra
      });
    }
    // 先生成、再写记忆：这样「上次翻到」永远指上一个不同的日子，不会把自己算进去
    saveSeen(seen, seed, items);
    // 当天快照：详情页按 id 查，不必改十几个跳转入口的传参
    Reason.savePack(seed, lines);
    const pack: ReasonPack = {
      headline: makeHeadline(items, ctx), topic: '', lines: lines, count: count
    };
    pack.topic = makeTopic(pack, ctx);
    return pack;
  }

  /** 当天 pack 落到偏好里；只存 id + 文案，不存整份 home 数据。 */
  private static savePack(day: string, lines: ReasonLine[]): void {
    const slim: ReasonLine[] = [];
    for (let i = 0; i < lines.length; i++) {
      const l: ReasonLine = lines[i];
      slim.push({ id: l.id, number: l.number, title: l.title, reason: l.reason, extra: l.extra });
    }
    const data: SavedPack = { day: day, lines: slim };
    try {
      Store.I.prefSetString(PREF_PACK, JSON.stringify(data));
    } catch (err) {
      console.info('[amane] reason pack save failed');
    }
  }

  /**
   * 当天已保存的整批理由（2.6.1.32）。
   *
   * 为什么不给「理由页」直接再调一次 `build()`：`build` 里会 `saveSeen()` 写「上次翻到」，
   * 再跑一遍等于把首页刚生成的那次记成"上一次"，同一天同一批的文案会跟着变 —— 用户看到的
   * 就是"退回来看，句子换了"。所以这里只读快照，跨天 / 开关关掉一律返回空。
   */
  static today(): ReasonLine[] {
    if (!Reason.enabled()) {
      return [];
    }
    const raw: string = Store.I.prefString(PREF_PACK, '');
    if (raw.length === 0) {
      return [];
    }
    try {
      const data: SavedPack = JSON.parse(raw) as SavedPack;
      if (data === undefined || data === null || data.day !== ymdStr(new Date())) {
        return [];
      }
      return data.lines === undefined || data.lines === null ? [] : data.lines;
    } catch (err) {
      console.info('[amane] reason today parse failed');
      return [];
    }
  }

  /**
   * 这部片今天上了推荐位才有理由。跨天、开关关掉、老快照一律返回 undefined。
   * 详情页在 load() 里调它，所以从收藏 / 搜索 / 演员页进来也能看到。
   */
  static forId(id: number): ReasonLine | undefined {
    if (!Reason.enabled() || id <= 0) {
      return undefined;
    }
    const raw: string = Store.I.prefString(PREF_PACK, '');
    if (raw.length === 0) {
      return undefined;
    }
    try {
      const data: SavedPack = JSON.parse(raw) as SavedPack;
      if (data === undefined || data === null || data.day !== ymdStr(new Date())) {
        return undefined;
      }
      const lines: ReasonLine[] = data.lines === undefined || data.lines === null ? [] : data.lines;
      for (let i = 0; i < lines.length; i++) {
        const l: ReasonLine = lines[i];
        if (l !== undefined && l !== null && l.id === id && l.reason.length > 0) {
          return l;
        }
      }
    } catch (err) {
      console.info('[amane] reason pack parse failed');
    }
    return undefined;
  }
}
