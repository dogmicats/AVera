import { isTauriRuntime } from './transport';
import { desktopBridge, type NativeMpvInfo } from './desktop';

export type ExternalPlayerProtocol = 'mpv' | 'potplayer' | 'iina' | 'vlc' | 'infuse';

export interface PlayerCapabilities {
  engine: 'web-html5' | 'tauri-libmpv';
  nativeMkv: boolean;
  nativeAss: boolean;
  supportsPip: boolean;
  mpvVersion?: string;
}

let cachedMpvInfo: NativeMpvInfo | null = null;

export async function refreshNativeMpvInfo(): Promise<NativeMpvInfo | null> {
  if (!isTauriRuntime()) return null;
  cachedMpvInfo = await desktopBridge.getMpvInfo();
  return cachedMpvInfo;
}

export function getPlayerCapabilities(): PlayerCapabilities {
  if (isTauriRuntime() && cachedMpvInfo?.available !== false) {
    return {
      engine: 'tauri-libmpv',
      nativeMkv: true,
      nativeAss: true,
      supportsPip: true,
      mpvVersion: cachedMpvInfo?.version,
    };
  }
  return {
    engine: 'web-html5',
    nativeMkv: false,
    nativeAss: false,
    supportsPip: typeof document !== 'undefined' && 'pictureInPictureEnabled' in document,
  };
}

/** 检测路径或编码在纯 Web 浏览器中是否可能需要 Remux 或外部播放器逃生舱 */
export function mayNeedExternalPlayer(fileNameOrPath?: string): boolean {
  if (!fileNameOrPath) return false;
  const lower = fileNameOrPath.toLowerCase();
  return (
    lower.endsWith('.mkv') ||
    lower.endsWith('.wmv') ||
    lower.endsWith('.avi') ||
    lower.endsWith('.ts') ||
    lower.endsWith('.rmvb') ||
    lower.endsWith('.flv')
  );
}

/** 逃生舱：一键唤起本机 mpv / PotPlayer / IINA（桌面端走 Tauri 原生唤起，Web 走协议 URI） */
export function buildExternalPlayerUri(
  protocol: ExternalPlayerProtocol,
  absoluteStreamUrl: string,
): string {
  switch (protocol) {
    case 'mpv':
      return `mpv://play/${btoa(unescape(encodeURIComponent(absoluteStreamUrl)))}`;
    case 'potplayer':
      return `potplayer://${absoluteStreamUrl}`;
    case 'iina':
      return `iina://weblink?url=${encodeURIComponent(absoluteStreamUrl)}`;
    case 'vlc':
      return `vlc://${absoluteStreamUrl}`;
    case 'infuse':
      return `infuse://x-callback-url/play?url=${encodeURIComponent(absoluteStreamUrl)}`;
  }
}

export async function launchExternalPlayer(
  protocol: ExternalPlayerProtocol,
  targetUrlOrSmbPath: string,
): Promise<boolean> {
  if (isTauriRuntime() && (protocol === 'mpv' || protocol === 'potplayer' || protocol === 'iina')) {
    const ok = await desktopBridge.openExternalPlayer(protocol, targetUrlOrSmbPath);
    if (ok) return true;
  }
  const uri = buildExternalPlayerUri(protocol, targetUrlOrSmbPath);
  window.open(uri, '_self');
  return true;
}

const KANA_RE = /[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9f]/;
const HAN_RE = /[\u3400-\u9fff]/;

function styleBilingualCueText(rawText: string): string {
  const lines = rawText
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length < 2) return lines.join('\n');
  const first = lines[0];
  const rest = lines.slice(1).join('\n');
  const firstHasKana = KANA_RE.test(first);
  const restHasKana = KANA_RE.test(rest);
  const firstHasHan = HAN_RE.test(first);
  const restHasHan = HAN_RE.test(rest);
  const isZhFirstBilingual =
    (firstHasHan && !firstHasKana && restHasKana) ||
    (firstHasHan && !firstHasKana && /[A-Za-z]{3,}/.test(rest) && !restHasHan);
  const isOrigFirstBilingual =
    (firstHasKana && restHasHan && !restHasKana) ||
    (/[A-Za-z]{3,}/.test(first) && !firstHasHan && restHasHan && !restHasKana);
  if (isZhFirstBilingual) {
    return `<c.sub-zh>${first}</c>\n<c.sub-orig>${rest}</c>`;
  }
  if (isOrigFirstBilingual) {
    return `<c.sub-zh>${rest}</c>\n<c.sub-orig>${first}</c>`;
  }
  return lines.join('\n');
}

function formatVttCueBlocks(vttText: string): string {
  const blocks = vttText.split(/\n{2,}/);
  const out: string[] = [];
  for (const blk of blocks) {
    const trimmed = blk.trim();
    if (!trimmed) continue;
    if (trimmed.startsWith('WEBVTT') || trimmed.startsWith('NOTE') || trimmed.startsWith('STYLE')) {
      out.push(trimmed);
      continue;
    }
    const lines = trimmed.split('\n');
    const timeIdx = lines.findIndex((l) => l.includes('-->'));
    if (timeIdx < 0) {
      out.push(trimmed);
      continue;
    }
    const header = lines.slice(0, timeIdx + 1);
    const body = lines.slice(timeIdx + 1).join('\n');
    if (body.includes('<c.')) {
      out.push([...header, body].join('\n'));
    } else {
      out.push([...header, styleBilingualCueText(body)].join('\n'));
    }
  }
  return out.join('\n\n');
}

/**
 * 将 SRT / ASS / VTT 字幕内容统一转换为浏览器 <track> 可直接渲染的 WebVTT 文本（保留双语多行换行并标注主/次行层级）
 * 严格遵循规范 §5.3：ASS 按 [Events] Format 行动态解析列序，cue 之间保留空行
 */
export function convertSubtitleToVtt(raw: string): string {
  const clean = raw.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim();
  if (clean.startsWith('WEBVTT')) return formatVttCueBlocks(clean);

  if (clean.includes('[Events]') && clean.includes('Dialogue:')) {
    const lines = clean.split('\n');
    const cues: string[] = ['WEBVTT', ''];
    let inEvents = false;
    let startIdx = 1;
    let endIdx = 2;
    let textIdx = 9;
    for (const line of lines) {
      const trimmed = line.trim();
      if (trimmed.startsWith('[')) {
        inEvents = trimmed.toLowerCase() === '[events]';
        continue;
      }
      if (inEvents && trimmed.startsWith('Format:')) {
        const cols = trimmed
          .slice('Format:'.length)
          .split(',')
          .map((c) => c.trim().toLowerCase());
        const si = cols.indexOf('start');
        const ei = cols.indexOf('end');
        const ti = cols.indexOf('text');
        if (si >= 0) startIdx = si;
        if (ei >= 0) endIdx = ei;
        if (ti >= 0) textIdx = ti;
        continue;
      }
      if (!trimmed.startsWith('Dialogue:')) continue;
      const body = trimmed.slice('Dialogue:'.length).trim();
      const parts = body.split(',');
      if (parts.length <= Math.max(startIdx, endIdx, textIdx)) continue;
      const start = normalizeAssTime(parts[startIdx].trim());
      const end = normalizeAssTime(parts[endIdx].trim());
      const text = parts
        .slice(textIdx)
        .join(',')
        .replace(/\{[^}]*\}/g, '')
        .replace(/\\N/g, '\n')
        .replace(/\\n/g, '\n')
        .trim();
      if (start && end && text) {
        cues.push(`${start} --> ${end}`);
        cues.push(styleBilingualCueText(text));
        cues.push('');
      }
    }
    return cues.join('\n');
  }

  const blocks = clean.split(/\n{2,}/);
  const cues: string[] = ['WEBVTT'];
  const srtTimeRe =
    /^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})(.*)$/;
  for (const blk of blocks) {
    if (!blk.trim()) continue;
    const lines = blk.replace(/^\n+|\n+$/g, '').split('\n');
    const timeIdx = lines.findIndex((l) => srtTimeRe.test(l));
    if (timeIdx < 0) continue;
    const m = lines[timeIdx].match(srtTimeRe);
    if (!m) continue;
    const start = `${m[1].padStart(2, '0')}:${m[2]}:${m[3]}.${m[4].padEnd(3, '0').slice(0, 3)}`;
    const end = `${m[5].padStart(2, '0')}:${m[6]}:${m[7]}.${m[8].padEnd(3, '0').slice(0, 3)}`;
    const trailing = m[9] || '';
    const headerLines =
      timeIdx === 1 && /^\d+$/.test(lines[0].trim())
        ? []
        : lines.slice(0, timeIdx).filter((l) => l.trim().length > 0);
    const bodyRaw = lines.slice(timeIdx + 1).join('\n').trim();
    if (!bodyRaw) continue;
    const styledBody = bodyRaw.includes('<c.') ? bodyRaw : styleBilingualCueText(bodyRaw);
    cues.push([...headerLines, `${start} --> ${end}${trailing}`, styledBody].join('\n'));
  }
  return cues.join('\n\n');
}

function parseVttMs(ts: string): number {
  const parts = ts.split(':');
  if (parts.length === 3) {
    const [h, m, s] = parts;
    return (Number(h) * 3600 + Number(m) * 60 + Number(s)) * 1000;
  }
  if (parts.length === 2) {
    const [m, s] = parts;
    return (Number(m) * 60 + Number(s)) * 1000;
  }
  return 0;
}

function formatVttMs(ms: number): string {
  const clamped = Math.max(0, Math.round(ms));
  const h = Math.floor(clamped / 3600000);
  const m = Math.floor((clamped % 3600000) / 60000);
  const s = Math.floor((clamped % 60000) / 1000);
  const rem = clamped % 1000;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}.${String(rem).padStart(3, '0')}`;
}

/** 字幕时间轴微调（±秒数偏移，实时作用于 WebVTT） */
export function shiftVttTimestamps(vtt: string, offsetSec: number): string {
  if (!offsetSec || Math.abs(offsetSec) < 0.01) return vtt;
  const deltaMs = offsetSec * 1000;
  return vtt.replace(
    /(\d{1,2}:\d{2}:\d{2}\.\d{3}|\d{2}:\d{2}\.\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}\.\d{3}|\d{2}:\d{2}\.\d{3})/g,
    (_, a: string, b: string) => `${formatVttMs(parseVttMs(a) + deltaMs)} --> ${formatVttMs(parseVttMs(b) + deltaMs)}`,
  );
}

function normalizeAssTime(t: string): string {
  const m = t.match(/^(\d+):(\d{2}):(\d{2})\.(\d{1,3})$/);
  if (!m) return '';
  const hh = m[1].padStart(2, '0');
  const mm = m[2];
  const ss = m[3];
  const ms = m[4].padEnd(3, '0').slice(0, 3);
  return `${hh}:${mm}:${ss}.${ms}`;
}

export function formatTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return '00:00';
  const s = Math.floor(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  const mm = String(m).padStart(2, '0');
  const ss = String(r).padStart(2, '0');
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function formatMs(ms: number): string {
  return formatTime(Math.max(0, ms) / 1000);
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(val >= 100 ? 0 : val >= 10 ? 1 : 2)} ${units[idx]}`;
}
