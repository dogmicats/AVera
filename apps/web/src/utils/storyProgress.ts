/**
 * Local per-account reading progress tracker for Story Mode / Bookshelf.
 * Keeps up to 200 most recently opened books so the "正在案头翻读" banner
 * and bookshelf sorting ("最近翻阅" / "阅读进度") reflect real reading state.
 */

export interface StoryReadingProgress {
  id: number;
  chapterIdx: number; // 0-based active chapter index
  totalChapters: number;
  percent: number; // 0..100
  updatedAt: number; // epoch ms
  storyTitle?: string;
  epigraph?: string;
  number?: string;
  title?: string;
  poster?: string;
}

const STORAGE_PREFIX = 'avera.story.reading_progress.';
const MAX_STORED_BOOKS = 200;

function storageKey(account: string): string {
  return `${STORAGE_PREFIX}${account || 'guest'}`;
}

export function readAllStoryProgress(account: string): Record<number, StoryReadingProgress> {
  if (typeof window === 'undefined') return {};
  try {
    const raw = window.localStorage.getItem(storageKey(account));
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (!parsed || typeof parsed !== 'object') return {};
    const out: Record<number, StoryReadingProgress> = {};
    for (const [k, v] of Object.entries(parsed)) {
      const id = Number(k);
      if (!Number.isFinite(id) || id <= 0 || !v || typeof v !== 'object') continue;
      const obj = v as Record<string, unknown>;
      const totalChapters = Math.max(1, Number(obj.totalChapters || 1));
      const chapterIdx = Math.max(0, Math.min(totalChapters - 1, Number(obj.chapterIdx || 0)));
      const percent = Math.max(0, Math.min(100, Number(obj.percent ?? Math.round(((chapterIdx + 1) / totalChapters) * 100))));
      out[id] = {
        id,
        chapterIdx,
        totalChapters,
        percent,
        updatedAt: Number(obj.updatedAt || 0),
        storyTitle: typeof obj.storyTitle === 'string' ? obj.storyTitle : undefined,
        epigraph: typeof obj.epigraph === 'string' ? obj.epigraph : undefined,
        number: typeof obj.number === 'string' ? obj.number : undefined,
        title: typeof obj.title === 'string' ? obj.title : undefined,
        poster: typeof obj.poster === 'string' ? obj.poster : undefined,
      };
    }
    return out;
  } catch {
    return {};
  }
}

export function saveStoryProgress(
  account: string,
  entry: Omit<StoryReadingProgress, 'percent' | 'updatedAt'> & { percent?: number; updatedAt?: number },
): void {
  if (typeof window === 'undefined' || !entry.id || entry.id <= 0) return;
  try {
    const all = readAllStoryProgress(account);
    const totalChapters = Math.max(1, Number(entry.totalChapters || 1));
    const chapterIdx = Math.max(0, Math.min(totalChapters - 1, Number(entry.chapterIdx || 0)));
    const percent =
      typeof entry.percent === 'number'
        ? Math.max(0, Math.min(100, Math.round(entry.percent)))
        : Math.max(1, Math.min(100, Math.round(((chapterIdx + 1) / totalChapters) * 100)));
    const prev = all[entry.id];
    all[entry.id] = {
      ...prev,
      ...entry,
      id: entry.id,
      chapterIdx,
      totalChapters,
      percent,
      updatedAt: entry.updatedAt ?? Date.now(),
    };
    const sorted = Object.values(all)
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .slice(0, MAX_STORED_BOOKS);
    const compact: Record<string, StoryReadingProgress> = {};
    for (const item of sorted) compact[String(item.id)] = item;
    window.localStorage.setItem(storageKey(account), JSON.stringify(compact));
  } catch {
    // Ignore quota or privacy-mode storage errors
  }
}

export function getLatestStoryProgress(account: string): StoryReadingProgress | null {
  const all = Object.values(readAllStoryProgress(account));
  if (!all.length) return null;
  all.sort((a, b) => b.updatedAt - a.updatedAt);
  return all[0] ?? null;
}

export function formatReadingStatus(
  prog: StoryReadingProgress | undefined,
  totalChapters?: number,
): { label: string; shortLabel: string; state: 'reading' | 'done' | 'unread' } {
  if (!prog) {
    return { label: '未读', shortLabel: '未读', state: 'unread' };
  }
  const total = Math.max(1, totalChapters || prog.totalChapters || 1);
  const cur = Math.min(total, prog.chapterIdx + 1);
  if (prog.percent >= 98 || (total > 1 && cur >= total)) {
    return { label: '已读完', shortLabel: '已读完', state: 'done' };
  }
  return {
    label: `读到第 ${cur} 幕 · ${prog.percent}%`,
    shortLabel: `${prog.percent}%`,
    state: 'reading',
  };
}
