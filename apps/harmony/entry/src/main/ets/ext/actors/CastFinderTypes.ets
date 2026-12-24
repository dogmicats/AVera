import { CastMember, DirectorHit } from './ActorTypes';
import { ChipOption, VERSION_OPTIONS } from '../../common/BrowseOptions';
import { CTYPE_OPTIONS, SCORE_OPTIONS, YEAR_OPTIONS } from '../../view/BrowseGrid';

export const PAGE: number = 24;

/** 联想的候选（只取名字/片数/id，分类列表返回的一堆字段这里用不上）。 */
export interface FacetLite {
  id: number;
  name: string;
  count: number;
}

export interface VisualTermFacet {
  id: string;
  name: string;
  count: number;
}

export interface PlotTagFacet {
  name: string;
  count: number;
}

export interface FilterFacetCounts {
  has_story?: number;
  has_chapters?: number;
  has_visual?: number;
  no_local?: number;
  local?: number;
  satisfied?: number;
  has_picks?: number;
}

export interface FilterVisualGroups {
  outfit?: VisualTermFacet[];
  look?: VisualTermFacet[];
  state?: VisualTermFacet[];
  scene?: VisualTermFacet[];
}

export interface FilterFacetsResp {
  ok?: boolean;
  visual?: FilterVisualGroups;
  plot_tags?: PlotTagFacet[];
  counts?: FilterFacetCounts;
}

/**
 * 甄选条件的快照（2026-11-20 用户：「每次点进来都要重新选」；v2 新增视觉/剧情/片源/个人维度）。
 */
export interface CastCond {
  picked: CastMember[];
  excludedActors?: CastMember[];
  femaleN: number[];
  female5: boolean;
  maleN: number[];
  male5: boolean;
  castN: string;
  dirs: DirectorHit[];
  dirExclude: boolean;
  sortBy: string;
  order: string;
  fCtype: string;
  fMulti: string;
  fScore: string;
  fYear: string;
  fSeries: string;
  fStudio: string;
  tagPicks: FacetLite[];
  excludedTags?: string[];
  onlySub: boolean;
  mosaic: string;
  fMyRating: string;
  fCollection: string;
  fLib: string;
  fLibs: number[];
  fSearch: string;
  fStock?: string;
  fDuration?: string;
  fState?: string;
  fWatchLater?: boolean;
  hasStory?: boolean;
  hasChapters?: boolean;
  hasVisual?: boolean;
  satisfied?: boolean;
  minSatisfaction?: number;
  hasPicks?: boolean;
  visualTerms?: string[];
  excludeVisualTerms?: string[];
  visualMode?: string;
  plotTags?: string[];
  excludePlotTags?: string[];
  plotMode?: string;
  savedAt: number;
}

/** 偏好键：最后一次条件 / 最近几条历史。 */
export const PREF_COND_LAST: string = 'castCondLast';
export const PREF_COND_HIST: string = 'castCondHist';
export const COND_HIST_MAX: number = 6;

/** `/api/user/facets/{kind}` 的一条（只声明用得到的字段）。 */
export interface FacetRow {
  id: number;
  name: string;
  count: number;
}

export interface FacetPage {
  total: number;
  items: FacetRow[];
}

export const CTYPE_CHOICES: ChipOption[] = CTYPE_OPTIONS;
export const VERSION_CHOICES: ChipOption[] = VERSION_OPTIONS;
export const SCORE_CHOICES: ChipOption[] = SCORE_OPTIONS;
export const YEAR_CHOICES: ChipOption[] = YEAR_OPTIONS;

export const STOCK_CHOICES: ChipOption[] = [
  { key: '', label: '全部片源' },
  { key: 'no_local', label: '无本地片源（仅云端）' },
  { key: 'local', label: '有本地片源' },
  { key: 'mixed', label: '云端+本地双份' },
  { key: 'offline', label: '仅离线' }
];

export const DURATION_CHOICES: ChipOption[] = [
  { key: '', label: '不限' },
  { key: 'short', label: '短片 <30分' },
  { key: 'medium', label: '常规 30–90分' },
  { key: 'long', label: '长片 90–150分' },
  { key: 'epic', label: '超长 >150分' }
];

export const ADV_STATE_CHOICES: ChipOption[] = [
  { key: '', label: '不限' },
  { key: 'unwatched', label: '未看' },
  { key: 'watched', label: '已看' },
  { key: 'fav', label: '收藏' }
];

export const VISUAL_SUBTABS: ChipOption[] = [
  { key: 'outfit', label: '穿搭' },
  { key: 'look', label: '外观' },
  { key: 'state', label: '状态' },
  { key: 'scene', label: '场景' }
];

export const FACET_KINDS: ChipOption[] = [
  { key: 'tag', label: '标签' },
  { key: 'series', label: '系列' },
  { key: 'studio', label: '制片商' }
];

export const LIB_STRIP_H: number = 108;

/** 字幕：与「有字幕」参数（has_subtitle）对应。 */
export const SUB_CHOICES: ChipOption[] = [
  { key: '', label: '不限' },
  { key: '1', label: '有字幕' }
];

/** `/api/user/libraries` 的一条（字段与服务端 `libraries()` 对齐）。 */
export interface LibItem {
  id: number;
  name: string;
  count: number;
  cover: string;
}

export interface LibResp {
  items?: LibItem[];
}
