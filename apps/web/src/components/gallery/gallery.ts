import { transport } from '@/adapters/transport';

export type GalleryView =
  | 'featured'
  | 'mine'
  | 'scene'
  | 'outfit'
  | 'look'
  | 'state'
  | 'action'
  | 'angle';

export interface Selection {
  groups: string[][];
  exclude: string[];
  refs: string[];
  text: string;
  actor?: string;
  exclude_actor?: string;
}

export interface Term {
  id: string;
  name: string;
  group: string;
  count: number;
  person?: boolean;
  markable?: boolean;
  aliases?: string[];
}

export interface PhotoMark {
  id: string;
  subject: number;
}

export interface Photo {
  id: string;
  metadata_id: number;
  url: string;
  number: string;
  title: string;
  tags: string[];
  resolved_terms?: Array<{ id: string; name: string; group?: string }>;
  marks?: PhotoMark[];
  liked: boolean;
  solo_actor?: string;
}

export interface Card {
  id: string;
  name: string;
  works: number;
  photos: Photo[];
  query: Selection;
  pinned: boolean;
  fresh: boolean;
  personal: boolean;
  hidden: boolean;
  message?: string;
}

export interface BrowseTab {
  id: string;
  name: string;
}

export interface BrowseSection {
  id: string;
  title: string;
  cards: Card[];
}

export interface BrowseSuggestionGroup {
  title: string;
  terms: Term[];
}

export interface GalleryPreferences {
  personalized: boolean;
  paused: boolean;
  recent: boolean;
}

export interface BrowseRequest {
  view: GalleryView;
  query: Selection;
  focus?: string;
  offset: number;
  limit: number;
  incognito: boolean;
  seed?: number;
}

export interface BrowseResponse {
  can_review?: boolean;
  coverage?: { works: number; themed: number; unthemed: number } | null;
  revision: string;
  tabs: BrowseTab[];
  terms: Term[];
  sections: BrowseSection[];
  photos: Photo[];
  references?: Photo[];
  total: number;
  works: number;
  more: boolean;
  suggestions: BrowseSuggestionGroup[];
  message: string;
  preferences: GalleryPreferences;
  reduced: Term[];
  edited: string[];
  suggested_name: string;
}

export type ManageOp =
  | 'save'
  | 'label'
  | 'rename'
  | 'delete'
  | 'hide'
  | 'pin'
  | 'positive'
  | 'negative'
  | 'undo'
  | 'reset'
  | 'reduce'
  | 'like'
  | 'mark'
  | 'visit'
  | 'personalized'
  | 'paused'
  | 'recent'
  | 'clear_recent'
  | 'clear_preferences';

export interface ManageRequest {
  op: ManageOp;
  term?: string;
  photo?: string;
  subject?: number;
  card?: string;
  name?: string;
  query?: Selection;
  event?: string;
  value?: boolean;
  incognito: boolean;
}

export interface ManageResponse {
  ok: true;
  message: string;
  id?: string;
}

export interface ActiveCardMeta {
  id: string;
  name: string;
  personal: boolean;
  pinned: boolean;
  hidden: boolean;
}

export interface ExplorerSnapshot {
  density?: 'large' | 'auto' | 'compact';
  view: GalleryView;
  query: Selection;
  focus?: string;
  loadedCount: number;
  scrollY: number;
  anchor?: { id: string; top: number };
  revision?: string;
  overviewScrollY: number;
  mode: 'overview' | 'results';
  resultView?: 'actors' | 'photos';
  actorSort?: GalleryActorSort;
  activeCard: ActiveCardMeta | null;
  editingChannelId: string | null;
}

export interface FeedbackDiff {
  termId: string;
  kind: 'positive' | 'negative';
  addedCount: number;
  removedCount: number;
  message: string;
}

export interface VisualExplorerProps {
  session: string;
  entry: string;
  restore: boolean;
  columns: number;
  incognito: boolean;
  initialView?: GalleryView;
  initialResultView?: 'actors' | 'photos';
  initialTerms?: string[];
  initialLabel?: string;
  onDetail: (metadataId: number) => void;
  onActor?: (actorId: number) => void;
  onViewer: (photos: Photo[], index: number) => void;
  onSimilar: (url: string) => void;
  onLegacy: () => void;
  onSavedStills: () => void;
  onClearDeepLink?: () => void;
}

export const MAX_REFS = 5;
export const MAX_SUBJECT = 12;
export const PAGE_SIZE = 36;

export const EMPTY_SELECTION: Selection = {
  groups: [],
  exclude: [],
  refs: [],
  text: '',
};

const GALLERY_VIEWS: ReadonlySet<string> = new Set<GalleryView>([
  'featured',
  'mine',
  'scene',
  'outfit',
  'look',
  'state',
  'action',
  'angle',
]);

export function isGalleryView(id: string): id is GalleryView {
  return GALLERY_VIEWS.has(id);
}

export function cloneSelection(sel: Selection): Selection {
  const out: Selection = {
    groups: sel.groups.map((g) => [...g]),
    exclude: [...sel.exclude],
    refs: [...sel.refs],
    text: sel.text,
  };
  if (sel.actor) out.actor = sel.actor;
  if (sel.exclude_actor) out.exclude_actor = sel.exclude_actor;
  return out;
}

export function normalizeSelection(sel: Selection): Selection {
  const seenGroupKeys = new Set<string>();
  const groups: string[][] = [];
  for (const rawGroup of sel.groups) {
    const deduped: string[] = [];
    const seenInGroup = new Set<string>();
    for (const rawId of rawGroup) {
      const id = rawId.trim();
      if (!id || seenInGroup.has(id)) continue;
      seenInGroup.add(id);
      deduped.push(id);
    }
    if (deduped.length === 0) continue;
    const key = [...deduped].sort().join('\u0001');
    if (seenGroupKeys.has(key)) continue;
    seenGroupKeys.add(key);
    groups.push(deduped);
  }

  const exclude: string[] = [];
  const seenExclude = new Set<string>();
  for (const rawId of sel.exclude) {
    const id = rawId.trim();
    if (!id || seenExclude.has(id)) continue;
    seenExclude.add(id);
    exclude.push(id);
  }

  const refs: string[] = [];
  const seenRefs = new Set<string>();
  for (const rawRef of sel.refs) {
    const id = rawRef.trim();
    if (!id || seenRefs.has(id)) continue;
    seenRefs.add(id);
    refs.push(id);
    if (refs.length >= MAX_REFS) break;
  }

  const actor = (sel.actor ?? '').trim();
  const excludeActor = (sel.exclude_actor ?? '').trim();
  const out: Selection = {
    groups,
    exclude,
    refs,
    text: sel.text.trim(),
  };
  if (actor) out.actor = actor;
  if (excludeActor) out.exclude_actor = excludeActor;
  return out;
}

export function hasSelection(sel: Selection): boolean {
  return (
    sel.groups.length > 0 ||
    sel.exclude.length > 0 ||
    sel.refs.length > 0 ||
    sel.text.trim().length > 0 ||
    Boolean((sel.actor ?? '').trim()) ||
    Boolean((sel.exclude_actor ?? '').trim())
  );
}

export function selectionKey(sel: Selection): string {
  const norm = normalizeSelection(sel);
  return JSON.stringify(norm);
}

export function isTermIncluded(sel: Selection, termId: string): boolean {
  return sel.groups.some((g) => g.includes(termId));
}

export function isTermExcluded(sel: Selection, termId: string): boolean {
  return sel.exclude.includes(termId);
}

export function findConflicts(sel: Selection): string[] {
  if (sel.exclude.length === 0 || sel.groups.length === 0) return [];
  const included = new Set<string>();
  for (const g of sel.groups) {
    for (const id of g) included.add(id);
  }
  return sel.exclude.filter((id) => included.has(id));
}

export function resolveConflictKeepInclude(sel: Selection, termId: string): Selection {
  return normalizeSelection({
    ...cloneSelection(sel),
    exclude: sel.exclude.filter((id) => id !== termId),
  });
}

export function resolveConflictKeepExclude(sel: Selection, termId: string): Selection {
  return normalizeSelection({
    ...cloneSelection(sel),
    groups: sel.groups.map((g) => g.filter((id) => id !== termId)).filter((g) => g.length > 0),
  });
}

export function addTermAnd(sel: Selection, termId: string): Selection {
  const id = termId.trim();
  if (!id) return sel;
  const next = cloneSelection(sel);
  if (!next.groups.some((g) => g.length === 1 && g[0] === id)) {
    next.groups.push([id]);
  }
  return normalizeSelection(next);
}

export function toggleStandaloneTerm(sel: Selection, termId: string): Selection {
  const id = termId.trim();
  if (!id) return sel;
  const standaloneIdx = sel.groups.findIndex((g) => g.length === 1 && g[0] === id);
  if (standaloneIdx >= 0) {
    return removeGroup(sel, standaloneIdx);
  }
  return addTermAnd(sel, id);
}

export function addTermOr(sel: Selection, groupIndex: number, termId: string): Selection {
  const id = termId.trim();
  if (!id || groupIndex < 0 || groupIndex >= sel.groups.length) return sel;
  const next = cloneSelection(sel);
  if (!next.groups[groupIndex].includes(id)) {
    next.groups[groupIndex].push(id);
  }
  return normalizeSelection(next);
}

export function removeTermFromGroup(sel: Selection, groupIndex: number, termId: string): Selection {
  if (groupIndex < 0 || groupIndex >= sel.groups.length) return sel;
  const next = cloneSelection(sel);
  next.groups[groupIndex] = next.groups[groupIndex].filter((id) => id !== termId);
  if (next.groups[groupIndex].length === 0) {
    next.groups.splice(groupIndex, 1);
  }
  return normalizeSelection(next);
}

export function removeGroup(sel: Selection, groupIndex: number): Selection {
  if (groupIndex < 0 || groupIndex >= sel.groups.length) return sel;
  const next = cloneSelection(sel);
  next.groups.splice(groupIndex, 1);
  return normalizeSelection(next);
}

export function addExcludeTerm(sel: Selection, termId: string): Selection {
  const id = termId.trim();
  if (!id) return sel;
  const next = cloneSelection(sel);
  if (!next.exclude.includes(id)) {
    next.exclude.push(id);
  }
  return normalizeSelection(next);
}

export function removeExcludeTerm(sel: Selection, termId: string): Selection {
  const next = cloneSelection(sel);
  next.exclude = next.exclude.filter((id) => id !== termId);
  return normalizeSelection(next);
}

export function moveTermToExclude(sel: Selection, termId: string): Selection {
  const cleaned = resolveConflictKeepExclude(sel, termId);
  return addExcludeTerm(cleaned, termId);
}

export function addRefPhoto(sel: Selection, photoId: string): { next: Selection; limitReached: boolean } {
  const id = photoId.trim();
  if (!id) return { next: sel, limitReached: false };
  if (sel.refs.includes(id)) return { next: sel, limitReached: false };
  if (sel.refs.length >= MAX_REFS) return { next: sel, limitReached: true };
  const next = cloneSelection(sel);
  next.refs.push(id);
  return { next: normalizeSelection(next), limitReached: false };
}

export function removeRefPhoto(sel: Selection, photoId: string): Selection {
  const next = cloneSelection(sel);
  next.refs = next.refs.filter((id) => id !== photoId);
  return normalizeSelection(next);
}

export function setQueryText(sel: Selection, text: string): Selection {
  return normalizeSelection({
    ...cloneSelection(sel),
    text,
  });
}

export function getSingleActiveTermId(sel: Selection): string | null {
  if (sel.groups.length === 1 && sel.groups[0].length === 1) {
    return sel.groups[0][0];
  }
  return null;
}

export function listIncludedTermIds(sel: Selection): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const g of sel.groups) {
    for (const id of g) {
      if (seen.has(id)) continue;
      seen.add(id);
      out.push(id);
    }
  }
  return out;
}

export function computeFeedbackDiff(
  beforeIds: readonly string[],
  afterIds: readonly string[],
): { addedCount: number; removedCount: number } {
  const beforeSet = new Set(beforeIds);
  const afterSet = new Set(afterIds);
  let addedCount = 0;
  for (const id of afterSet) {
    if (!beforeSet.has(id)) addedCount += 1;
  }
  let removedCount = 0;
  for (const id of beforeSet) {
    if (!afterSet.has(id)) removedCount += 1;
  }
  return { addedCount, removedCount };
}

export function createVisitEventId(): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `v-${Date.now().toString(36)}-${rand}`;
}

const TERM_LABEL_FALLBACK: Record<string, string> = {
  'black-stockings': '黑丝',
  'white-stockings': '白丝',
  'fishnet': '渔网袜',
  'pantyhose': '丝袜',
  'garter': '吊带袜',
  'heels': '高跟鞋',
  'nurse': '护士装',
  'maid': '女仆装',
  'school-uniform': '水手服/校服',
  'sailor': '水手服',
  'swimsuit': '泳装',
  'bikini': '比基尼',
  'school-swimsuit': '死库水',
  'glasses': '眼镜',
  'kimono': '和服/浴衣',
  'yukata': '浴衣',
  'cheongsam': '旗袍',
  'lingerie': '情趣内衣',
  'bunny': '兔女郎',
  'bodysuit': '紧身衣',
  'leotard': '连体衣',
  'sportswear': '运动装',
  'gym': '运动装',
  'cosplay': 'Cosplay',
  'office-lady': '职场 OL',
  'suit': '西装',
  'white-shirt': '白衬衫',
  'sweater': '毛衣',
  'apron': '围裙',
  'bathrobe': '浴袍',
  'towel': '浴巾',
  'dress': '连衣裙',
  'mini-skirt': '短裙',
  'short-hair': '短发',
  'long-hair': '长发',
  'ponytail': '马尾',
  'pigtails': '双马尾',
  'updo': '盘发',
  'bangs': '齐刘海',
  'red-lips': '红唇',
  'wet-hair': '湿发',
  'sweat': '香汗',
  'tears': '泪眼',
  'blush': '红晕',
  'ahegao': '陶醉神态',
  'bedroom': '卧室',
  'bathroom': '浴室',
  'office': '办公室',
  'classroom': '教室',
  'outdoor': '户外',
  'hotel': '酒店',
  'hot-spring': '温泉',
};

export function resolveTermName(termMap: ReadonlyMap<string, Term>, termId: string): string {
  return termMap.get(termId)?.name ?? TERM_LABEL_FALLBACK[termId] ?? termId;
}

export function canMarkTerm(term: Term): boolean {
  return term.markable !== false;
}

export function matchesTermSearch(term: Term, rawNeedle: string): boolean {
  const needle = rawNeedle.trim().toLowerCase();
  if (!needle) return true;
  if (
    term.name.toLowerCase().includes(needle) ||
    term.group.toLowerCase().includes(needle) ||
    term.id.toLowerCase().includes(needle)
  ) {
    return true;
  }
  return Boolean(term.aliases?.some((alias) => alias.toLowerCase().includes(needle)));
}

export function listPhotoSubjects(marks?: readonly PhotoMark[]): number[] {
  const set = new Set<number>();
  if (marks) {
    for (const m of marks) {
      if (Number.isInteger(m.subject) && m.subject >= 1 && m.subject <= MAX_SUBJECT) {
        set.add(m.subject);
      }
    }
  }
  return [...set].sort((a, b) => a - b);
}

export function nextAvailableSubject(existing: readonly number[]): number | null {
  const used = new Set(existing);
  for (let i = 1; i <= MAX_SUBJECT; i += 1) {
    if (!used.has(i)) return i;
  }
  return null;
}

export function subjectLabel(subject: number): string {
  return subject === 0 ? '场景' : `人物 ${subject}`;
}

export function listFeedbackCandidates(photo: Photo, query: Selection): string[] {
  const excluded = new Set(query.exclude);
  const photoTagSet = new Set(photo.tags.filter((id) => !excluded.has(id)));
  if (photoTagSet.size === 0) return [];
  const out: string[] = [];
  const seen = new Set<string>();
  for (const id of listIncludedTermIds(query)) {
    if (photoTagSet.has(id) && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  for (const id of photo.tags) {
    if (photoTagSet.has(id) && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  return out;
}

export function isPermissionError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const rec = err as { status?: unknown; code?: unknown; message?: unknown };
  if (rec.status === 401 || rec.status === 403 || rec.code === 401 || rec.code === 403) {
    return true;
  }
  const msg = typeof rec.message === 'string' ? rec.message.toLowerCase() : '';
  return (
    msg.includes('401') ||
    msg.includes('403') ||
    msg.includes('unauthorized') ||
    msg.includes('forbidden') ||
    msg.includes('无权') ||
    msg.includes('权限')
  );
}

export function formatSelectionParts(
  sel: Selection,
  termMap: ReadonlyMap<string, Term>,
): string[] {
  const parts: string[] = [];
  for (const g of sel.groups) {
    if (g.length === 1) {
      parts.push(resolveTermName(termMap, g[0]));
    } else if (g.length > 1) {
      parts.push(g.map((id) => resolveTermName(termMap, id)).join(' 或 '));
    }
  }
  for (const id of sel.exclude) {
    parts.push(`排除：${resolveTermName(termMap, id)}`);
  }
  if (sel.refs.length > 0) {
    parts.push(`参考图 ${sel.refs.length} 张`);
  }
  if (sel.text.trim()) {
    parts.push(`描述：${sel.text.trim()}`);
  }
  if (sel.actor?.trim()) {
    parts.push(`演员：${sel.actor.trim()}`);
  }
  if (sel.exclude_actor?.trim()) {
    parts.push(`换人（不含 ${sel.exclude_actor.trim()}）`);
  }
  return parts;
}

export type GalleryActorSort = 'works' | 'favorite' | 'fresh';

export interface GalleryActorCard {
  actor_id: number;
  name: string;
  avatar?: string;
  works: number;
  photo_count: number;
  watched_works?: number;
  covers: string[];
  photos?: Photo[];
}

export interface GalleryActorsRequest {
  query: Selection;
  sort?: GalleryActorSort;
  offset?: number;
  limit?: number;
  incognito?: boolean;
}

export interface GalleryActorsResponse {
  ok: boolean;
  sort: GalleryActorSort;
  total_actors: number;
  unattributed_photos: number;
  items: GalleryActorCard[];
  has_more: boolean;
}

export function browseGallery(req: BrowseRequest): Promise<BrowseResponse> {
  return transport.request<BrowseResponse>('/api/v1/gallery/browse', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}

export function fetchGalleryActors(req: GalleryActorsRequest): Promise<GalleryActorsResponse> {
  return transport.request<GalleryActorsResponse>('/api/v1/gallery/actors', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}

export function manageGallery(req: ManageRequest): Promise<ManageResponse> {
  return transport.request<ManageResponse>('/api/v1/gallery/manage', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}
