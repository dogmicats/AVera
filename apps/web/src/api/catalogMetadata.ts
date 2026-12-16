import { transport } from '@/adapters/transport';
import type { MediaItem } from '@/types/amane';

export function describeOrigin(item: MediaItem) {
  const origin = item.metadata_origin;
  if (!origin) return '来源未记录';
  const source = origin.title_source;
  const rest = origin.sites.filter(s => s !== source);
  return [
    origin.via,
    source ? `原标题来自 ${source}` : '',
    rest.length ? `${source ? '其他资料' : '资料来源'}来自 ${rest.join('、')}` : '',
  ].filter(Boolean).join(' · ') || origin.label || '来源未记录';
}

export function removeCatalogMetadata(id: number, revision: string) {
  return transport.request<{ ok: boolean; undo_key?: string }>(
    `/api/v1/catalog/${id}/remove-metadata`, {
      method: 'POST', body: JSON.stringify({ revision, confirm: true }),
    },
  );
}

export function restoreCatalogMetadata(id: number, undoKey: string) {
  return transport.request<{ ok: boolean }>(
    `/api/v1/catalog/${id}/remove-metadata/undo`, {
      method: 'POST', body: JSON.stringify({ undo_key: undoKey }),
    },
  );
}
