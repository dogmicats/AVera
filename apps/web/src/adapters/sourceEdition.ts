import type { MediaFile, MediaSourceItem, StreamItem } from '@/types/amane';
import type { CopySource } from '@/api/localCopies';

type Source = Pick<Partial<MediaSourceItem>, 'id' | 'part_number' | 'source_title' | 'part_group' | 'version_tags'>;
const KINDS = { link: '网盘链接', mounted: '挂载', local: '本地', provider: '外部库' };

export function sourceKindLabel(kind?: CopySource['kind']): string {
  return kind ? KINDS[kind] || '' : '';
}

// The server decides which files belong together. Join only by file identity,
// including when one of the detail and streams responses arrives later.
export function editionLabels(
  files: MediaFile[] = [], sources: Source[] = [], streams: StreamItem[] = [],
) {
  const names = new Map<number, string>();
  const parts = new Map<number, string>();
  const ids = new Set<number>();
  for (const entry of [...files, ...sources, ...streams]) {
    const id = 'file_id' in entry ? entry.file_id : entry.id;
    if (!id || !Number.isSafeInteger(id) || id < 1) continue;
    if ('key' in entry && entry.key && entry.key !== 'f' + id) continue;
    ids.add(id);
    if (typeof entry.source_title === 'string' && entry.source_title.trim()) names.set(id, entry.source_title.trim());
    if (entry.part_number && Number.isSafeInteger(entry.part_number) && entry.part_number > 0) {
      parts.set(id, (entry.part_group || 1) + ':' + entry.part_number);
    }
  }
  // Older servers use the visible file ID order in history, independently of
  // the order in which the streams are presented (size, availability).
  const rank = new Map([...ids].sort((a, b) => a - b).map((id, i) => [id, i + 1]));
  const lookup = (id?: number | null) => {
    const stableVersionNumber = id ? rank.get(id) ?? null : null;
    const title = id ? names.get(id) : undefined;
    const displayTitle = title || (stableVersionNumber ? '版本 ' + stableVersionNumber : '已选片源');
    return {
      displayTitle, stableVersionNumber, hasPartMeta: Boolean(title),
      isPart: Boolean(id && parts.has(id)),
    };
  };
  return { lookup, count: new Set(parts.values()).size };
}
