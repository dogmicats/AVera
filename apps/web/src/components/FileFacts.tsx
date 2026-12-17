import React from 'react';
import type { MediaItem } from '@/types/amane';

export interface FileFactsInfo {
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
  return Boolean(carrier.file_fact || getSortDateMeta(carrier, sort));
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
  if (!fact && !sortDate) return null;

  const sizeKnown = fact ? isPosNum(fact.bytes) : false;
  const durationKnown = fact ? isPosNum(fact.seconds) : false;
  const sizeText = fact ? formatFileBytes(fact.bytes) : '';
  const durationText = fact ? formatFileDuration(fact.seconds) : '';
  const multiPart = Boolean(fact && fact.parts > 1);
  const offlineReading = Boolean(fact && fact.online === false);
  const dateText = sortDate ? formatShortDate(sortDate.raw) : '';

  const tooltipParts: string[] = [];
  if (fact?.label) tooltipParts.push(`版本：${fact.label}`);
  if (fact) {
    tooltipParts.push(`大小：${sizeText}`);
    tooltipParts.push(`时长：${durationText}`);
  }
  if (multiPart && fact) tooltipParts.push(`多段：共 ${fact.parts} 段合计`);
  if (offlineReading) tooltipParts.push('状态：离线旧读数');
  if (fact && fact.measured === false) tooltipParts.push('实测：未实测');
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
          <span className={sort === 'file_duration' && durationKnown ? 'text-[var(--ink)] font-medium' : durationKnown ? 'text-[var(--text-dim)]' : 'text-[var(--text-faint)]'}>
            {durationText}
          </span>
          {(compact ? fact.form : fact.label) ? (
            <span className="px-1 py-0.5 rounded bg-[var(--soft)] text-[10px] text-[var(--ink)] truncate max-w-28">
              {compact ? fact.form : fact.label}
            </span>
          ) : null}
          {multiPart ? (
            <span className="px-1 rounded bg-[var(--soft)] text-[9.5px] text-[var(--text-dim)]">
              {fact.parts}段合计
            </span>
          ) : null}
          {offlineReading ? (
            <span className="text-[var(--gold)]">离线旧读数</span>
          ) : null}
        </>
      ) : null}
      {sortDate ? (
        <span className={dateText === '未知' ? 'text-[var(--text-faint)]' : 'text-[var(--ink)]'}>
          {sortDate.shortLabel} {dateText}
        </span>
      ) : null}
    </div>
  );
};
