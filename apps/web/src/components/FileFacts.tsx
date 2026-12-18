import React from 'react';
import type { MediaFile, MediaItem, MediaSourceItem } from '@/types/amane';

export function factOrigin(value?: string) {
  return value === 'directory' ? '网盘提供' : value === 'sidecar' ? '随片资料'
    : value === 'emby' ? 'Emby 提供' : value === 'jellyfin' ? 'Jellyfin 提供' : '';
}

export interface FileFactsInfo {
  origin?: string;
  conflict?: boolean;
  evidence?: string;
  bytes: number | null;
  seconds: number | null;
  label: string;
  form?: string;
  parts: number;
  online: boolean;
  source_id: number;
  resolution?: string;
  library?: string;
  added_at?: string;
  measured?: boolean;
}

export interface MediaFileFactsFields {
  file_fact?: FileFactsInfo | null;
  catalog_length_sec?: number;
  first_source_at?: string | null;
  latest_source_at?: string | null;
  metadata_updated_at?: string | null;
}

type MediaWithFileFacts = MediaItem & MediaFileFactsFields;

const KIB = 1024;
const MIB = 1024 * 1024;
const GIB = 1024 * 1024 * 1024;

function isPosNum(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0;
}

export function formatFileBytes(bytes: number | null | undefined): string {
  if (!isPosNum(bytes)) return '大小未知';
  if (bytes >= GIB) return `${(bytes / GIB).toFixed(bytes >= 10 * GIB ? 1 : 2)} GiB`;
  if (bytes >= MIB) {
    const mib = bytes / MIB;
    return `${mib < 10 && !Number.isInteger(mib) ? Number(mib.toFixed(1)) : Math.round(mib)} MiB`;
  }
  if (bytes >= KIB) return `${Math.round(bytes / KIB)} KiB`;
  return `${Math.round(bytes)} B`;
}

export function formatFileDuration(seconds: number | null | undefined): string {
  if (!isPosNum(seconds)) return '时长未知';
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export function detailLength(
  sources: (MediaSourceItem | MediaFile)[], selectedId: number | null,
  metadataSeconds?: number, reportedCount?: number,
): string {
  const fallback = isPosNum(metadataSeconds) ? '资料标注 ' + formatFileDuration(metadataSeconds) : '';
  if (!sources.length) return fallback;
  const complete = reportedCount == null || reportedCount === sources.length;
  const offline = (s: MediaSourceItem | MediaFile) =>
    s.is_online === 0 || s.is_online === false || s.file_fact?.online === false || s.file_fact?.missing;
  const measured = (s: MediaSourceItem | MediaFile) => {
    const f = s.file_fact;
    if (!f || (f.source_id && f.source_id !== s.id) || f.evidence === 'reference') return false;
    const strm = f.format === 'STRM' || ('is_strm' in s && s.is_strm);
    return isPosNum(f.seconds) && (!strm || f.measured === true);
  };
  const first = sources[0];
  const total = first.file_fact?.group_seconds;
  // The server has already verified edition identity, numbering and format.
  // Never add separate rows or silently include an unseen version here.
  if (complete && sources.length > 1 && isPosNum(total) && sources.every(s =>
    measured(s) && s.file_fact?.group_parts === sources.length && s.file_fact.group_seconds === total)) {
    return (sources.some(offline) ? '离线记录 ' : '分段合计 ') + formatFileDuration(total);
  }
  const target = complete && sources.length === 1 ? first : sources.find(s => s.id === selectedId);
  if (!target) return fallback || '按版本看时长';
  if (target.file_fact?.evidence === 'reference') return '原片时长未知';
  if (!measured(target)) return target.part_number ? '按文件看时长' : fallback;
  const label = offline(target) ? '离线记录' : target.part_number ? '本段时长' : '文件时长';
  return label + ' ' + formatFileDuration(target.file_fact?.seconds);
}

function formatShortDate(iso?: string | null): string {
  const raw = (iso || '').trim();
  if (!raw) return '未知';
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) return raw;
  const parsed = new Date(raw);
  if (!Number.isNaN(parsed.getTime())) {
    const y = parsed.getFullYear();
    const m = String(parsed.getMonth() + 1).padStart(2, '0');
    const d = String(parsed.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }
  const match = raw.match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : '未知';
}

function getSortDateMeta(item: MediaWithFileFacts, sort?: string) {
  if (sort === 'latest_source') {
    return { shortLabel: '新增', fullLabel: '新增片源', raw: item.latest_source_at || '' };
  }
  if (sort === 'first_source') {
    return { shortLabel: '首入', fullLabel: '首次有文件', raw: item.first_source_at || '' };
  }
  if (sort === 'metadata_updated') {
    return { shortLabel: '资料', fullLabel: '资料更新', raw: item.metadata_updated_at || '' };
  }
  return null;
}

export function hasFileFactsDisplay(item: MediaItem, sort?: string): boolean {
  const carrier = item as MediaWithFileFacts;
  return Boolean(carrier.file_fact || sort === 'length' || getSortDateMeta(carrier, sort));
}

export interface FileFactsProps {
  item: MediaItem;
  sort?: string;
  compact?: boolean;
}

export const FileFacts: React.FC<FileFactsProps> = ({ item, sort, compact = false }) => {
  const carrier = item as MediaWithFileFacts;
  const fact = carrier.file_fact ?? null;
  const sortDate = getSortDateMeta(carrier, sort);
  const catalogTime = sort === 'length' && !isPosNum(fact?.seconds) && isPosNum(carrier.catalog_length_sec)
    ? '资料标注 ' + formatFileDuration(carrier.catalog_length_sec) : '';
  if (!fact && !sortDate && sort !== 'length') return null;

  const sizeKnown = fact ? isPosNum(fact.bytes) : false;
  const durationKnown = fact ? isPosNum(fact.seconds) : false;
  const sizeText = fact ? formatFileBytes(fact.bytes) : '';
  const durationText = catalogTime || formatFileDuration(fact?.seconds);
  const multiPart = Boolean(fact && fact.parts > 1);
  const offlineReading = Boolean(fact && fact.online === false);
  const dateText = sortDate ? formatShortDate(sortDate.raw) : '';

  const tooltipParts: string[] = [];
  if (catalogTime) tooltipParts.push('暂无文件实测片长，排序参考影片资料');
  if (fact?.label) tooltipParts.push(`版本：${fact.label}`);
  if (fact) {
    tooltipParts.push(`大小：${sizeText}`);
    tooltipParts.push(`时长：${durationText}`);
  }
  if (multiPart && fact) tooltipParts.push(`多段：共 ${fact.parts} 段合计`);
  if (offlineReading) tooltipParts.push('状态：离线旧读数');
  if (fact && fact.measured === false) tooltipParts.push('实测：未实测');
  if (fact?.origin) tooltipParts.push(fact.evidence === 'playback' ? '播放时识别' : factOrigin(fact.origin));
  if (fact?.resolution) tooltipParts.push(`分辨率：${fact.resolution}`);
  if (fact?.library) tooltipParts.push(`片库：${fact.library}`);
  if (fact?.added_at) tooltipParts.push(`片源入库：${formatShortDate(fact.added_at)}`);
  if (sortDate) tooltipParts.push(`${sortDate.fullLabel}：${dateText}`);

  return (
    <div
      title={tooltipParts.join(' · ')}
      className={[
        'flex flex-wrap items-center gap-x-1.5 gap-y-0.5 tabular-nums leading-tight',
        compact ? 'text-[10px] text-[var(--text-faint)]' : 'text-[11px] text-[var(--text-dim)] mt-0.5',
      ].join(' ')}
    >
      {fact ? (
        <>
          <span className={sort === 'file_size' && sizeKnown ? 'text-[var(--ink)] font-medium' : sizeKnown ? 'text-[var(--text-dim)]' : 'text-[var(--text-faint)]'}>
            {sizeText}
          </span>
          <span aria-hidden="true">·</span>
          <span className={(sort === 'file_duration' || sort === 'length') && durationKnown ? 'text-[var(--ink)] font-medium' : durationKnown ? 'text-[var(--text-dim)]' : 'text-[var(--text-faint)]'}>
            {durationText}
          </span>
          {(compact ? fact.form : fact.label) ? (
            <span className="px-1 py-0.5 rounded bg-[var(--soft)] text-[10px] text-[var(--ink)] truncate max-w-28">
              {compact ? fact.form : fact.label}
            </span>
          ) : null}
          {fact.origin && !compact && <span>{fact.conflict ? '参数待核实' :
            fact.evidence === 'playback' ? '播放时识别' : factOrigin(fact.origin)}</span>}
          {multiPart && !catalogTime ? (
            <span className="px-1 rounded bg-[var(--soft)] text-[9.5px] text-[var(--text-dim)]">
              {fact.parts}段合计
            </span>
          ) : null}
          {offlineReading ? (
            <span className="text-[var(--gold)]">离线旧读数</span>
          ) : null}
        </>
      ) : null}
      {!fact && sort === 'length' && <span>{durationText}</span>}
      {sortDate ? (
        <span className={dateText === '未知' ? 'text-[var(--text-faint)]' : 'text-[var(--ink)]'}>
          {sortDate.shortLabel} {dateText}
        </span>
      ) : null}
    </div>
  );
};
