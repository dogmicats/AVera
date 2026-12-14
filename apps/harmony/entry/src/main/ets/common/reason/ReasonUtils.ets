import { MediaItem, StatKV } from '../Types';
import { Store } from '../Store';
import {
  FESTIVALS, PREF_SEEN, PREF_STREAK, Rare, SEASONS, SeenEntry, TAG_SKIP, Ymd
} from './ReasonTypes';

export function pad2(n: number): string {
  return n < 10 ? `0${n}` : `${n}`;
}

export function ymdStr(d: Date): string {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

/** 宽松解析 YYYY-MM-DD / YYYY-MM-DDTHH:mm:ss…，取不到就返回 undefined。 */
export function parseYmd(s: string): Ymd | undefined {
  if (s.length < 10) {
    return undefined;
  }
  const y: number = Number(s.substring(0, 4));
  const m: number = Number(s.substring(5, 7));
  const d: number = Number(s.substring(8, 10));
  if (!isFinite(y) || !isFinite(m) || !isFinite(d) || y < 1900 || y > 2100 || m < 1 || m > 12 || d < 1 || d > 31) {
    return undefined;
  }
  return { y: Math.trunc(y), m: Math.trunc(m), d: Math.trunc(d) };
}

/** 只用年月日算天数差，避开时区和夏令时。 */
export function dayNumber(y: number, m: number, d: number): number {
  const yy: number = m <= 2 ? y - 1 : y;
  const era: number = Math.floor(yy / 400);
  const yoe: number = yy - era * 400;
  const mp: number = m + (m > 2 ? -3 : 9);
  const doy: number = Math.floor((153 * mp + 2) / 5) + d - 1;
  const doe: number = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
  return era * 146097 + doe;
}

export function daysFrom(y: Ymd, today: Date): number {
  return dayNumber(today.getFullYear(), today.getMonth() + 1, today.getDate()) - dayNumber(y.y, y.m, y.d);
}

export function hash32(s: string): number {
  let h: number = 2166136261 | 0;
  for (let i = 0; i < s.length; i++) {
    h = (h * 31 + s.charCodeAt(i)) | 0;
  }
  return h >>> 0;
}

/** 线性同余，乘法结果 < 2^53，double 可精确表示，不依赖 Math.imul。 */
export function makeRng(seed: number): () => number {
  let s: number = (seed | 0) >>> 0;
  return (): number => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

export function pickText(a: string[], r: () => number): string {
  return a.length === 0 ? '' : a[Math.floor(r() * a.length) % a.length];
}

export function festivalOf(m: number, d: number): string {
  const key: string = `${m}-${d}`;
  for (let i = 0; i < FESTIVALS.length; i++) {
    const parts: string[] = FESTIVALS[i].split(':');
    if (parts[0] === key) {
      return parts[1];
    }
  }
  return '';
}

export function seasonOf(m: number): string {
  if (m >= 3 && m <= 5) {
    return SEASONS[1];
  }
  if (m >= 6 && m <= 8) {
    return SEASONS[2];
  }
  if (m >= 9 && m <= 11) {
    return SEASONS[3];
  }
  return SEASONS[0];
}

export function phaseOf(h: number): string {
  if (h < 5) {
    return '凌晨';
  }
  if (h < 11) {
    return '早上';
  }
  if (h < 14) {
    return '午间';
  }
  if (h < 18) {
    return '下午';
  }
  if (h < 23) {
    return '夜里';
  }
  return '深夜';
}

export function decadeOf(y: number): string {
  return `${Math.floor(y / 10) * 10} 年代`;
}

export function prefixOf(number: string): string {
  const i: number = number.indexOf('-');
  return i > 0 ? number.substring(0, i) : (number.length > 3 ? number.substring(0, 3) : number);
}

export function shortTitle(t: string): string {
  return t.length > 12 ? `${t.substring(0, 12)}…` : t;
}

export function mapInc(m: Map<string, number>, k: string): void {
  if (k.length === 0) {
    return;
  }
  const v: number | undefined = m.get(k);
  m.set(k, v === undefined ? 1 : v + 1);
}

export function mapMax(m: Map<string, number>): number {
  let best: number = 0;
  const keys: string[] = Array.from(m.keys());
  for (let i = 0; i < keys.length; i++) {
    const v: number | undefined = m.get(keys[i]);
    if (v !== undefined && v > best) {
      best = v;
    }
  }
  return best;
}

/** 找出「这批里某个维度数量 >= 2」的键，返回次数最多的那个。 */
export function topShared(m: Map<string, number>): string {
  let key: string = '';
  let best: number = 1;
  const keys: string[] = Array.from(m.keys());
  for (let i = 0; i < keys.length; i++) {
    const v: number | undefined = m.get(keys[i]);
    if (v !== undefined && v > best) {
      best = v;
      key = keys[i];
    }
  }
  return key;
}

export function firstCommon(a: string[], m: Map<string, string>): string {
  for (let i = 0; i < a.length; i++) {
    const t: string | undefined = m.get(a[i]);
    if (t !== undefined) {
      return t;
    }
  }
  return '';
}

/** 命中的那个维度值（标签名 / 演员名），让理由说得出「都带什么」。 */
export function firstCommonKey(a: string[], m: Map<string, string>): string {
  for (let i = 0; i < a.length; i++) {
    if (m.has(a[i])) {
      return a[i];
    }
  }
  return '';
}

/** 服务端下发的 [{"k","n"}] 转成可按名字查的 Map。 */
export function kvMap(a: StatKV[]): Map<string, number> {
  const m: Map<string, number> = new Map<string, number>();
  if (a === undefined || a === null) {
    return m;
  }
  for (let i = 0; i < a.length; i++) {
    const kv: StatKV = a[i];
    if (kv !== undefined && kv !== null && kv.k.length > 0) {
      m.set(kv.k, kv.n);
    }
  }
  return m;
}

export function tagSafe(t: string): boolean {
  for (let i = 0; i < TAG_SKIP.length; i++) {
    if (t.indexOf(TAG_SKIP[i]) >= 0) {
      return false;
    }
  }
  return t.length > 0;
}

/** 这批卡涉及的全库计数里，挑最稀有（且能大方念出来）的一个。 */
export function rarestSafe(m: Map<string, number>): Rare {
  const out: Rare = { k: '', n: 0 };
  let best: number = 1000000;
  const keys: string[] = Array.from(m.keys());
  for (let i = 0; i < keys.length; i++) {
    const k: string = keys[i];
    if (!tagSafe(k)) {
      continue;
    }
    const v: number | undefined = m.get(k);
    if (v !== undefined && v > 0 && v < best) {
      best = v;
      out.k = k;
      out.n = v;
    }
  }
  return out;
}

/** 从某个分桶开始往高档累加，用来算「全库比它高/长的有多少部」。 */
export function sumFrom(bins: number[], from: number): number {
  let s: number = 0;
  const start: number = from < 0 ? 0 : from;
  for (let i = start; i < bins.length; i++) {
    s += bins[i];
  }
  return s;
}

export function ratingOf(item: MediaItem): number {
  if (item.my_rating !== undefined && item.my_rating !== null && item.my_rating > 0) {
    return Math.trunc(item.my_rating);
  }
  const marks: string[] = item.marks === undefined ? [] : item.marks;
  for (let i = 0; i < marks.length; i++) {
    if (marks[i].indexOf('★') === 0 && marks[i].length > 1) {
      const n: number = Number(marks[i].substring(1));
      if (isFinite(n) && n > 0) {
        return Math.trunc(n);
      }
    }
  }
  return 0;
}

export function seenCountOf(item: MediaItem): number {
  if (item.duration <= 0 && item.position <= 0) {
    return 0;
  }
  if (item.duration <= 0) {
    return 1;
  }
  return Math.min(100, Math.round((item.position * 100) / item.duration));
}

/** 读本地「上次翻到」映射：格式 id:YYYY-MM-DD;… 不用 JSON，省掉 Object.keys 的兼容问题。 */
export function loadSeen(): SeenEntry[] {
  const raw: string = Store.I.prefString(PREF_SEEN, '');
  const out: SeenEntry[] = [];
  if (raw.length === 0) {
    return out;
  }
  const parts: string[] = raw.split(';');
  for (let i = 0; i < parts.length; i++) {
    const kv: string[] = parts[i].split(':');
    if (kv.length === 2) {
      const id: number = Number(kv[0]);
      if (isFinite(id) && id > 0 && kv[1].length === 10) {
        out.push({ id: Math.trunc(id), day: kv[1] });
      }
    }
  }
  return out;
}

export function saveSeen(entries: SeenEntry[], today: string, items: MediaItem[]): void {
  const now: number = dayNumber(Number(today.substring(0, 4)), Number(today.substring(5, 7)),
    Number(today.substring(8, 10)));
  const keep: SeenEntry[] = [];
  const touched: Map<number, boolean> = new Map<number, boolean>();
  for (let i = 0; i < entries.length; i++) {
    const e: SeenEntry = entries[i];
    const dn: number = dayNumber(Number(e.day.substring(0, 4)), Number(e.day.substring(5, 7)),
      Number(e.day.substring(8, 10)));
    if (now - dn > 120 || now - dn < 0) {
      continue;
    }
    touched.set(e.id, true);
    keep.push(e);
  }
  for (let i = 0; i < items.length; i++) {
    const id: number = items[i].id;
    if (id <= 0) {
      continue;
    }
    let found: boolean = false;
    for (let j = 0; j < keep.length; j++) {
      if (keep[j].id === id) {
        keep[j] = { id: id, day: today };
        found = true;
        break;
      }
    }
    if (!found) {
      keep.push({ id: id, day: today });
    }
  }
  // 只留最近 240 条，避免偏好无限膨胀
  const trimmed: SeenEntry[] = keep.length > 240 ? keep.slice(keep.length - 240) : keep;
  const buf: string[] = [];
  for (let i = 0; i < trimmed.length; i++) {
    buf.push(`${trimmed[i].id}:${trimmed[i].day}`);
  }
  Store.I.prefSetString(PREF_SEEN, buf.join(';'));
}

/** 连续第几天翻牌：同一天重复调用不重复 +1。 */
export function readStreak(today: string): number {
  const raw: string = Store.I.prefString(PREF_STREAK, '');
  const parts: string[] = raw.split('|');
  if (parts.length !== 2) {
    Store.I.prefSetString(PREF_STREAK, `${today}|1`);
    return 1;
  }
  const last: string = parts[0];
  const n: number = Number(parts[1]);
  if (last === today) {
    return isFinite(n) && n > 0 ? Math.trunc(n) : 1;
  }
  const a: number = dayNumber(Number(last.substring(0, 4)), Number(last.substring(5, 7)),
    Number(last.substring(8, 10)));
  const b: number = dayNumber(Number(today.substring(0, 4)), Number(today.substring(5, 7)),
    Number(today.substring(8, 10)));
  const next: number = b - a === 1 && isFinite(n) ? Math.trunc(n) + 1 : 1;
  Store.I.prefSetString(PREF_STREAK, `${today}|${next}`);
  return next;
}

