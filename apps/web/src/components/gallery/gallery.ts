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

export const FALLBACK_TERM_LABELS: Record<string, string> = {
  // scene
  home: '居家',
  bedroom: '卧室',
  'living-room': '客厅',
  kitchen: '厨房',
  hall: '玄关',
  balcony: '阳台',
  study: '书房',
  stairs: '楼梯',
  sofa: '沙发',
  window: '窗边',
  bedside: '床边',
  bathroom: '浴室',
  bathtub: '浴缸',
  shower: '淋浴间',
  spring: '温泉',
  sauna: '桑拿',
  changing: '更衣室',
  hotel: '酒店',
  'love-hotel': '情趣酒店',
  ryokan: '日式旅馆',
  lodging: '民宿',
  washitsu: '和室',
  tatami: '榻榻米',
  office: '办公室',
  desk: '办公桌',
  meeting: '会议室',
  lobby: '前台',
  warehouse: '仓库',
  clinic: '诊室',
  ward: '病房',
  'massage-room': '按摩房',
  studio: '摄影棚',
  gym: '健身房',
  bar: '酒吧',
  restaurant: '餐厅',
  convenience: '便利店',
  fitting: '试衣间',
  karaoke: 'KTV',
  stage: '舞台',
  car: '车内',
  elevator: '电梯',
  parking: '停车场',
  train: '列车',
  station: '车站',
  street: '街头',
  park: '公园',
  sea: '海边',
  pool: '泳池',
  forest: '树林',
  grass: '草地',
  terrace: '露台',
  basement: '地下室',
  'closed-room': '密室',
  'effects-set': '特摄布景',
  'fantasy': '幻想场景',
  outdoors: '户外',
  effects: '特摄',
  backlight: '逆光',
  'rainy-night': '雨夜',
  'warm-light': '暖光',
  daylight: '日光',
  dusk: '黄昏',
  haze: '朦胧',
  film: '胶片',
  neon: '霓虹',
  retro: '复古',
  'cold-light': '冷光',
  cinematic: '电影感',
  'red-light': '红光',
  'blue-light': '蓝光',
  dim: '昏暗',
  mono: '黑白',
  contrast: '强反差',

  // outfit
  't-shirt': 'T恤',
  shirt: '衬衫',
  'white-shirt': '白衬衫',
  camisole: '吊带',
  knit: '针织衫',
  sweater: '毛衣',
  dress: '连衣裙',
  'loose-shirt': '宽松衬衫',
  miniskirt: '短裙',
  'pencil-skirt': '包臀裙',
  pleated: '百褶裙',
  shorts: '短裤',
  jeans: '牛仔裤',
  tights: '紧身裤',
  uniform: '制服',
  ol: 'OL装',
  suit: '西装',
  nurse: '护士服',
  'cabin-crew': '空乘制服',
  police: '警服',
  maid: '女仆装',
  bunny: '兔女郎',
  qipao: '旗袍',
  kimono: '和服',
  yukata: '浴衣',
  wedding: '婚纱',
  gown: '礼服',
  cosplay: 'Cosplay',
  swimsuit: '泳装',
  bikini: '比基尼',
  'one-piece': '连体泳衣',
  yoga: '瑜伽服',
  'sports-top': '运动背心',
  leggings: '健身裤',
  pajamas: '睡衣',
  nightdress: '睡裙',
  bathrobe: '浴袍',
  apron: '围裙',
  towel: '浴巾',
  bra: '文胸',
  'lace-lingerie': '蕾丝内衣',
  lingerie: '情趣内衣',
  corset: '束身衣',
  sheer: '透视装',
  hosiery: '丝袜',
  'black-stockings': '黑丝',
  'nude-stockings': '肉丝',
  'white-stockings': '白丝',
  fishnets: '网袜',
  pantyhose: '连裤袜',
  garter: '吊带袜',
  'knee-high': '过膝袜',
  socks: '短袜',
  heels: '高跟鞋',
  stiletto: '细高跟',
  boots: '长靴',
  'ankle-boots': '短靴',
  barefoot: '赤足',
  trainers: '运动鞋',
  leather: '皮革',
  latex: '乳胶',
  patent: '漆皮',
  lace: '蕾丝',
  gauze: '薄纱',
  satin: '缎面',
  battlesuit: '战斗服',
  catsuit: '紧身战衣',
  warrior: '女战士造型',
  armor: '机甲',
  mask: '面罩',
  'long-gloves': '长手套',
  glasses: '眼镜',
  sunglasses: '墨镜',
  collar: '项圈',
  tie: '领带',
  choker: '颈带',
  gloves: '手套',
  earrings: '耳饰',
  'red-heels': '红色高跟鞋',
  'blue-swimsuit': '蓝色泳装',

  // look
  'long-hair': '长发',
  'short-hair': '短发',
  'medium-hair': '中长发',
  'straight-hair': '直发',
  'curly-hair': '卷发',
  ponytail: '马尾',
  updo: '盘发',
  pigtails: '双马尾',
  bangs: '刘海',
  'black-hair': '黑发',
  'brown-hair': '棕发',
  blonde: '金发',
  'silver-hair': '银发',
  'dyed-hair': '彩发',
  'light-makeup': '淡妆',
  'heavy-makeup': '浓妆',
  'red-lips': '红唇',
  smokey: '烟熏妆',
  slim: '纤细',
  tall: '高挑',
  petite: '娇小',
  full: '丰满',
  curves: '肉感',
  athletic: '健美',
  bust: '巨乳',
  waist: '纤腰',
  'long-legs': '长腿',
  hips: '美臀',
  abs: '腹肌',
  tan: '晒痕',
  tattoo: '纹身',
  piercing: '穿孔',
  cultured: '知性',
  gentle: '温柔',
  cool: '冷艳',
  sweet: '甜美',
  mature: '成熟',
  bold: '强势',
  confident: '御姐',
  gyaru: '辣妹',
  neighbor: '邻家',
  pure: '清纯',
  dignified: '端庄',
  sexy: '性感',

  // state
  'wet-hair': '湿发',
  wet: '湿身',
  sweat: '汗湿',
  oil: '油光',
  clothed: '着衣',
  'half-off': '半脱',
  'partly-dressed': '半裸',
  bare: '全裸',
  messy: '衣衫不整',
  unbuttoned: '敞开',
  lifted: '掀起',
  slipped: '滑落',
  ripped: '破损',
  obscured: '半遮',
  'towel-cover': '浴巾遮挡',
  'sheet-cover': '被褥遮挡',
  'see-through': '透视',
  'bare-makeup': '素颜感',
  smudged: '妆花',
  'messy-hair': '凌乱发型',

  // action
  kiss: '接吻',
  'deep-kiss': '深吻',
  cuddle: '贴身拥吻',
  caress: '爱抚',
  tease: '挑逗',
  massage: '按摩',
  alone: '单人',
  pair: '双人',
  crowd: '多人',
  threesome: '3P',
  group: '群交',
  women: '女女',
  self: '自慰',
  hand: '手交',
  oral: '口交',
  chest: '乳交',
  foot: '足交',
  'sixty-nine': '69',
  missionary: '正常位',
  riding: '骑乘位',
  behind: '后入',
  lying: '卧床缠绵',
  standing: '站立',
  seated: '坐姿',
  toys: '玩具',
  massager: '按摩棒',
  blindfold: '眼罩',
  handcuffs: '手铐',
  rope: '绳缚',
  bound: '束缚',
  shiatsu: '油压',
  feet: '恋足',
  role: '角色扮演',
  'maid-service': '女仆侍奉',
  dominant: '主导',
  submissive: '服从',
  bdsm: 'BDSM',

  // angle & collections
  pov: '第一视角',
  third: '第三视角',
  mirror: '镜中',
  selfie: '自拍视角',
  close: '近景',
  'half-body': '半身',
  'full-body': '全身',
  wide: '远景',
  overhead: '俯拍',
  upwards: '仰拍',
  'eye-level': '平视',
  side: '侧面',
  back: '背面',
  top: '顶视',
  expression: '表情特写',
  detail: '局部特写',
  'leg-detail': '腿部特写',
  'foot-detail': '足部特写',
  'chest-detail': '胸部特写',
  'hip-detail': '臀部特写',
  landscape: '横屏',
  portrait: '竖屏',
  'two-shot': '双人同框',
  'group-shot': '多人同框',
  fixed: '固定机位',
  handheld: '手持拍摄',
  tracking: '跟拍',
  'long-take': '长镜头',
  'mirror-selfie': '镜前自拍',
  'all-stills': '全部剧照',
  'without-theme': '未归类剧照',

  // legacy alias fallbacks
  fishnet: '网袜',
  'school-uniform': '制服',
  sailor: '水手服',
  'school-swimsuit': '泳装',
  cheongsam: '旗袍',
  bodysuit: '紧身衣',
  leotard: '连体衣',
  sportswear: '运动装',
  'office-lady': 'OL装',
  'mini-skirt': '短裙',
  tears: '泪眼',
  blush: '红晕',
  ahegao: '陶醉神态',
  classroom: '教室',
  outdoor: '户外',
  'hot-spring': '温泉',
};

export function resolveTermName(termMap: ReadonlyMap<string, Term>, termId: string): string {
  return termMap.get(termId)?.name ?? FALLBACK_TERM_LABELS[termId] ?? termId;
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

export function isAbortError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const rec = err as { name?: unknown };
  return rec.name === 'AbortError';
}

export function isRetryableGalleryError(err: unknown): boolean {
  if (isAbortError(err) || isPermissionError(err)) return false;
  if (!err || typeof err !== 'object') return false;
  const rec = err as { status?: unknown; code?: unknown; message?: unknown };
  const status = typeof rec.status === 'number' ? rec.status : typeof rec.code === 'number' ? rec.code : 0;
  if (status === 409 || status === 408 || status === 503 || status === 504) {
    return true;
  }
  const msg = typeof rec.message === 'string' ? rec.message.toLowerCase() : '';
  return (
    msg.includes('409') ||
    msg.includes('conflict') ||
    msg.includes('timeout') ||
    msg.includes('timed out') ||
    msg.includes('network') ||
    msg.includes('failed to fetch')
  );
}

export function browseGallery(req: BrowseRequest, signal?: AbortSignal): Promise<BrowseResponse> {
  return transport.request<BrowseResponse>('/api/v1/gallery/browse', {
    method: 'POST',
    body: JSON.stringify(req),
    ...(signal ? { signal } : {}),
  });
}

export function fetchGalleryActors(req: GalleryActorsRequest, signal?: AbortSignal): Promise<GalleryActorsResponse> {
  return transport.request<GalleryActorsResponse>('/api/v1/gallery/actors', {
    method: 'POST',
    body: JSON.stringify(req),
    ...(signal ? { signal } : {}),
  });
}

export function manageGallery(req: ManageRequest): Promise<ManageResponse> {
  return transport.request<ManageResponse>('/api/v1/gallery/manage', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}
