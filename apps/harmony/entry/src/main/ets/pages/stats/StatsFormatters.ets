import { OverviewData } from './StatsTypes';

export function ymd(d: Date): string {
  const m: number = d.getMonth() + 1;
  const day: number = d.getDate();
  return `${d.getFullYear()}-${m < 10 ? '0' : ''}${m}-${day < 10 ? '0' : ''}${day}`;
}

/** `YYYY-MM-DD` → `Date`（解析失败给今天，别把页面搞崩）。 */
export function parseYmd(raw: string): Date {
  const parts: string[] = raw.split('-');
  if (parts.length !== 3) {
    return new Date();
  }
  const y: number = Number(parts[0]);
  const m: number = Number(parts[1]);
  const d: number = Number(parts[2]);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) {
    return new Date();
  }
  return new Date(y, m - 1, d);
}

export function num(v: number): number {
  if (v === undefined || v === null) {
    return 0;
  }
  const n: number = Number(v);
  return Number.isFinite(n) ? n : 0;
}

export function str(v: string): string {
  if (v === undefined || v === null) {
    return '';
  }
  return `${v}`;
}

export function nums(v: number[]): number[] {
  const out: number[] = [];
  if (v === undefined || v === null) {
    return out;
  }
  for (let i = 0; i < v.length; i++) {
    out.push(num(v[i]));
  }
  return out;
}

/** 秒 → 「6 小时 12 分」；不足 1 小时给分钟。 */
export function fmtDur(sec: number): string {
  const s: number = num(sec);
  if (s <= 0) {
    return '0 分钟';
  }
  if (s >= 3600) {
    const hh: number = Math.floor(s / 3600);
    const mm: number = Math.round((s - hh * 3600) / 60);
    return mm > 0 ? `${hh} 小时 ${mm} 分` : `${hh} 小时`;
  }
  return `${Math.max(1, Math.round(s / 60))} 分钟`;
}

/** 概览格子里的大数字：小时给一位小数，分钟取整。 */
export function bigNum(sec: number): string {
  const s: number = num(sec);
  if (s >= 3600) {
    return (s / 3600).toFixed(1);
  }
  return `${Math.max(0, Math.round(s / 60))}`;
}

export function bigUnit(sec: number): string {
  return num(sec) >= 3600 ? '小时' : '分钟';
}

/** `2026-08-24` → `8/24`；认不出来就原样回。 */
export function mdOf(date: string): string {
  const s: string = str(date);
  const parts: string[] = s.split('-');
  if (parts.length !== 3) {
    return s;
  }
  const m: number = Number(parts[1]);
  const d: number = Number(parts[2]);
  if (!Number.isFinite(m) || !Number.isFinite(d)) {
    return s;
  }
  return `${m}/${d}`;
}

export function maxOf(list: number[]): number {
  let max: number = 0;
  for (let i = 0; i < list.length; i++) {
    if (list[i] > max) {
      max = list[i];
    }
  }
  return max;
}

export function emptyOverview(): OverviewData {
  const d: OverviewData = {
    films: 0, finished: 0, seconds: 0, days: 0, streak: 0, longest_streak: 0,
    samples: 0, suspicious: -1, dropped: -1, from: '', to: '',
    available_from: '', available_to: '',
    scope_samples: { real: 0, test: 0 }
  };
  return d;
}

