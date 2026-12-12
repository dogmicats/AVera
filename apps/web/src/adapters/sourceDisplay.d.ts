import type { MediaFile, MediaSourceItem } from '../types/amane';

export function filmSourceDisplay(
  source: MediaSourceItem | undefined,
  file: MediaFile | undefined,
  isAdmin: boolean,
): { label: string; copyPath: string };
