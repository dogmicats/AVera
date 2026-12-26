import {
  CommentItem, CoverHint, DailyDeck, HistoryItem, HomeData, HomeRow, IngestTask, ItemDetail, LibraryInfo, LibraryStats,
  SourceLabel, MediaFile, MediaItem, MediaPalette, MetadataOrigin, ResumeVersion, StatKV,
  PosterRef, StreamItem, StreamList, SuggestItem, SuggestResult, SuggestTotals, emptySuggestTotals,
  SearchHistoryItem, SearchHistoryList
} from './Types';
import { groupKeyOf, partGroupKeys, partNoOf } from './Parts';

/**
 * 服务端字段有可能是 null / 缺失（scratch 数据、老条目），
 * 而 ArkTS 里 `null.length` 会抛未捕获异常直接把应用打崩。
 * 所有进入 UI 的数据都先过这里，缺什么补什么。
 */

function str(value: string): string {
  return value === undefined || value === null ? '' : value;
}

function num(value: number): number {
  if (value === undefined || value === null) {
    return 0;
  }
  const n: number = Number(value);
  return isFinite(n) ? n : 0;
}

function safePositiveNum(value: number | undefined): number {
  if (value === undefined || value === null) {
    return 0;
  }
  const t: string = typeof value;
  if (t !== 'number' && t !== 'string') {
    return 0;
  }
  const n: number = Number(value);
  return isFinite(n) && n > 0 ? n : 0;
}

function secondsToMinutes(sec: number): number {
  if (!isFinite(sec) || sec <= 0) {
    return 0;
  }
  const m: number = Math.round(sec / 60);
  return m > 0 ? m : 1;
}

function hasNonEmptyStr(value: string | undefined): boolean {
  if (value === undefined || value === null || typeof value !== 'string') {
    return false;
  }
  return value.trim().length > 0;
}

function optStr(value: string | undefined): string | undefined {
  if (value === undefined || value === null || typeof value !== 'string') {
    return undefined;
  }
  const trimmed: string = value.trim();
  return trimmed.length > 0 ? trimmed : undefined;
}

function isPrivateOriginPath(value: string): boolean {
  if (value.indexOf('://') >= 0 || value.indexOf('\\') >= 0) {
    return true;
  }
  if (/^[a-zA-Z]:[\\/]/.test(value) || /^(\/|~\/|\.\.?\/)/.test(value)) {
    return true;
  }
  if (/^www\./i.test(value) || /[a-zA-Z0-9-]+\.[a-zA-Z]{2,}\/[^\s]+/.test(value)) {
    return true;
  }
  if (/(?:^|[\s(])(?:[a-zA-Z0-9._-]+\/){2,}[a-zA-Z0-9._-]+/.test(value)) {
    return true;
  }
  if (/\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:\/|$)/.test(value)) {
    return true;
  }
  return false;
}

function safeOriginText(value: string | undefined): string | undefined {
  const trimmed: string | undefined = optStr(value);
  if (trimmed === undefined || isPrivateOriginPath(trimmed)) {
    return undefined;
  }
  return trimmed;
}

function safeMetadataOrigin(raw: MetadataOrigin | undefined): MetadataOrigin | undefined {
  if (raw === undefined || raw === null || typeof raw !== 'object') {
    return undefined;
  }
  const via: string | undefined = safeOriginText(raw.via);
  const titleSource: string | undefined = safeOriginText(raw.title_source);
  const label: string | undefined = safeOriginText(raw.label);
  const sites: string[] = [];
  if (Array.isArray(raw.sites)) {
    for (let i = 0; i < raw.sites.length; i++) {
      const s: string | undefined = safeOriginText(raw.sites[i]);
      if (s !== undefined && sites.indexOf(s) < 0) {
        sites.push(s);
      }
    }
  }
  if (via === undefined && titleSource === undefined && label === undefined && sites.length === 0) {
    return undefined;
  }
  const out: MetadataOrigin = {};
  if (via !== undefined) {
    out.via = via;
  }
  if (titleSource !== undefined) {
    out.title_source = titleSource;
  }
  if (sites.length > 0) {
    out.sites = sites;
  }
  if (label !== undefined) {
    out.label = label;
  }
  return out;
}

export function itemDisplayTitle(
  displayTitle: string | undefined,
  title: string,
  number: string
): string {
  const dt: string | undefined = optStr(displayTitle);
  if (dt !== undefined) {
    return dt;
  }
  const t: string = str(title).trim();
  if (t.length > 0) {
    return t;
  }
  return str(number).trim();
}

function mapOriginVia(via: string | undefined): string {
  const v: string | undefined = safeOriginText(via);
  if (v === undefined) {
    return '';
  }
  const lower: string = v.toLowerCase();
  if (lower === 'unknown' || lower === 'none') {
    return '';
  }
  if (lower === 'scrape' || lower === 'scraper' || lower === 'metadata_scrape') {
    return '网络刮削';
  }
  if (lower === 'nfo' || lower === 'local_nfo') {
    return '本地 NFO';
  }
  if (lower === 'legacy' || lower === 'legacy_amane' || lower === 'migrate' || lower === 'migration') {
    return '旧版迁移';
  }
  if (lower === 'manual' || lower === 'user' || lower === 'edit') {
    return '手动录入';
  }
  if (lower === 'import' || lower === 'batch_import') {
    return '外部导入';
  }
  if (lower === 'scan' || lower === 'file_scan' || lower === 'library_scan') {
    return '片库扫描';
  }
  if (lower === 'discovery' || lower === 'discover') {
    return '发现收录';
  }
  if (lower === 'wishlist' || lower === 'pending' || lower === 'want') {
    return '待下载清单';
  }
  if (lower === 'subscribe' || lower === 'subscription') {
    return '订阅收录';
  }
  return v;
}

function mapOriginTitleSource(src: string | undefined): string {
  const v: string | undefined = safeOriginText(src);
  if (v === undefined) {
    return '';
  }
  const lower: string = v.toLowerCase();
  if (lower === 'unknown' || lower === 'none') {
    return '';
  }
  if (lower === 'scrape' || lower === 'scraper' || lower === 'site' || lower === 'metadata') {
    return '刮削站点';
  }
  if (lower === 'nfo' || lower === 'local_nfo') {
    return 'NFO';
  }
  if (lower === 'manual' || lower === 'override' || lower === 'user') {
    return '手动编辑';
  }
  if (lower === 'filename' || lower === 'file') {
    return '文件名';
  }
  if (lower === 'number' || lower === 'code' || lower === 'canonical_key') {
    return '番号';
  }
  if (lower === 'legacy' || lower === 'legacy_amane') {
    return '旧版记录';
  }
  return v;
}

function hasOriginFragment(parts: string[], needle: string): boolean {
  const target: string = needle.trim().toLowerCase();
  if (target.length === 0) {
    return true;
  }
  for (let i = 0; i < parts.length; i++) {
    if (parts[i].toLowerCase().indexOf(target) >= 0) {
      return true;
    }
  }
  return false;
}

export function metadataOriginBadge(origin: MetadataOrigin | undefined): string {
  if (origin === undefined || origin === null) {
    return '';
  }
  const label: string | undefined = safeOriginText(origin.label);
  return label !== undefined ? label : '';
}

export function metadataOriginSummary(origin: MetadataOrigin | undefined): string {
  if (origin === undefined || origin === null) {
    return '';
  }
  const parts: string[] = [];
  const label: string = metadataOriginBadge(origin);
  if (label.length > 0) {
    parts.push(label);
  }
  const via: string = mapOriginVia(origin.via);
  if (via.length > 0 && !hasOriginFragment(parts, via) &&
    !(via === '网络刮削' && hasOriginFragment(parts, '刮削'))) {
    parts.push(via);
  }
  if (Array.isArray(origin.sites) && origin.sites.length > 0) {
    const freshSites: string[] = [];
    for (let i = 0; i < origin.sites.length; i++) {
      const s: string | undefined = safeOriginText(origin.sites[i]);
      if (s !== undefined && !hasOriginFragment(parts, s) && freshSites.indexOf(s) < 0) {
        freshSites.push(s);
      }
    }
    if (freshSites.length > 0) {
      parts.push(`站点：${freshSites.join('、')}`);
    }
  }
  const titleSource: string = mapOriginTitleSource(origin.title_source);
  if (titleSource.length > 0 && !hasOriginFragment(parts, titleSource)) {
    parts.push(`标题来自 ${titleSource}`);
  }
  return parts.join(' · ');
}

function optPosInt(value: number | undefined): number | undefined {
  const n: number = safePositiveNum(value);
  return n > 0 && n === Math.trunc(n) ? n : undefined;
}

function copySourceLabel(dst: SourceLabel, src: SourceLabel): void {
  dst.source_title = optStr(src.source_title);
  dst.part_number = optPosInt(src.part_number);
  dst.part_group = optPosInt(src.part_group);
  dst.part_count = optPosInt(src.part_count);
}

// 仅旧服务未判定时使用原有分段识别。新服务未成组也有明确回执。
function legacyPartLabels(items: SourceLabel[], paths: string[]): void {
  if (items.length < 2 || items.some((x: SourceLabel) => x.source_title !== undefined || x.part_number !== undefined)) {
    return;
  }
  const keys: string[] = partGroupKeys(paths);
  for (let i = 0; i < paths.length; i++) {
    const group: number = keys.indexOf(groupKeyOf(paths[i]));
    const part: number = partNoOf(paths[i]);
    if (group >= 0 && part > 0) {
      items[i].part_number = part;
      items[i].part_group = group + 1;
      items[i].legacyPart = true;
    }
  }
}

export function legacyPartOrder(a: SourceLabel, b: SourceLabel): number {
  return a.legacyPart && b.legacyPart ? (a.part_number ?? 0) - (b.part_number ?? 0) : 0;
}

/**
 * 归一化片长为分钟：
 * 1) 优先读明确为秒的 runtime_sec；
 * 2) 其次 raw.canonical_key 非空时按 AVera 口径将 runtime 视为秒；
 * 3) 否则按旧 Amane 口径将 runtime 视为分钟。
 * 输出对象不回写 runtime_sec / canonical_key，确保二次传入 safeItem / safeDetail 不会重复除 60。
 */
function safeRuntimeMinutes(
  runtimeSec: number | undefined,
  runtime: number,
  canonicalKey: string | undefined
): number {
  const sec: number = safePositiveNum(runtimeSec);
  if (sec > 0) {
    return secondsToMinutes(sec);
  }
  const raw: number = safePositiveNum(runtime);
  if (raw <= 0) {
    return 0;
  }
  if (hasNonEmptyStr(canonicalKey)) {
    return secondsToMinutes(raw);
  }
  return raw;
}

function strList(value: string[]): string[] {
  if (value === undefined || value === null || !Array.isArray(value)) {
    return [];
  }
  const out: string[] = [];
  for (let i = 0; i < value.length; i++) {
    if (typeof value[i] === 'string') {
      out.push(value[i]);
    }
  }
  return out;
}

function safeCoverHint(raw: CoverHint | undefined): CoverHint | undefined {
  if (raw === undefined || raw === null || typeof raw !== 'object') {
    return undefined;
  }
  const title: string = typeof raw.title === 'string' ? raw.title.trim() : '';
  const creator: string = typeof raw.creator === 'string' ? raw.creator.trim() : '';
  const group: string = typeof raw.group === 'string' ? raw.group.trim() : '';
  if (title.length === 0 && creator.length === 0 && group.length === 0) {
    return undefined;
  }
  const variant: number = typeof raw.variant === 'number' ? Math.trunc(num(raw.variant)) : 0;
  return {
    title: title, creator: creator, group: group,
    detail: typeof raw.detail === 'string' ? raw.detail.trim() : '',
    variant: ((variant % 6) + 6) % 6, cloud: raw.cloud === true
  };
}

export function safeItem(raw: MediaItem): MediaItem {
  const item: MediaItem = {
    id: 0, number: '', title: '', plot: '', actors: [], tags: [], studio: '', series: '',
    release: '', runtime: 0, content_type: '', score: 0, poster: '', fanart: '',
    live_cover_wide: '', updated_at: '', position: 0, duration: 0
  };
  if (raw === undefined || raw === null) {
    return item;
  }
  item.id = Math.trunc(num(raw.id));
  item.number = str(raw.number);
  item.title = str(raw.title);
  item.original_title = raw.original_title === undefined || raw.original_title === null ? '' : str(raw.original_title);
  item.plot = str(raw.plot);
  item.actors = strList(raw.actors);
  item.tags = strList(raw.tags);
  item.studio = str(raw.studio);
  item.series = str(raw.series);
  item.release = str(raw.release);
  item.runtime = safeRuntimeMinutes(raw.runtime_sec, raw.runtime, raw.canonical_key);
  item.content_type = str(raw.content_type);
  item.score = num(raw.score);
  item.poster = str(raw.poster);
  item.display_title = optStr(raw.display_title);
  item.metadata_origin = safeMetadataOrigin(raw.metadata_origin);
  item.cover_hint = safeCoverHint(raw.cover_hint);
  if (typeof raw.source_count === 'number' && Number.isInteger(raw.source_count) && raw.source_count >= 0) {
    item.source_count = raw.source_count;
    if (raw.source_count === 0) {
      item.is_online = false;
    } else if (typeof raw.is_online === 'boolean') {
      item.is_online = raw.is_online;
    }
    // The generic image placeholder is a play icon. A known unavailable title is a
    // reference card. Keep any existing artwork, including the secondary image.
    if (item.is_online === false && !item.cover_hint) {
      item.cover_hint = {
        creator: '', title: itemDisplayTitle(item.display_title, item.title, item.number), group: '', detail: '',
        variant: item.id % 6, cloud: false
      };
    }
  }
  item.fanart = str(raw.fanart);
  const rawLiveWide: string | undefined = raw.live_cover_wide;
  item.live_cover_wide = rawLiveWide !== undefined && rawLiveWide !== null &&
    typeof rawLiveWide === 'string' ? rawLiveWide.trim() : '';
  item.updated_at = str(raw.updated_at);
  item.position = num(raw.position);
  item.duration = num(raw.duration);
  // 服务端已经算好「无码/破解/流出/中字」，这里必须原样带过来，
  // 否则卡片拿到了数据也不显示（之前收藏页就没标签）。
  item.marks = Array.isArray(raw.marks) ? raw.marks : [];
  // 公开扩展 ratings：列表卡右下角「我的评价」标签用，丢了海报上就不显示
  item.my_rating = Math.trunc(num(raw.my_rating === undefined || raw.my_rating === null
    ? 0 : raw.my_rating));
  // 横幅按真实比例定宽，这个字段必须接住（marks 就踩过一次）
  item.fanart_ratio = num(raw.fanart_ratio === undefined || raw.fanart_ratio === null
    ? 0 : raw.fanart_ratio);
  // 2.5.7.7：文件个数（多版本属性）。老服务端没有 → 0，界面上不显示「N 个版本」。
  item.versions = Math.trunc(num(raw.versions === undefined || raw.versions === null
    ? 0 : raw.versions));
  // 每日推荐理由（2026-11-15）：服务端现在是「先定理由再挑片」，字段丢了就会退回
  // 客户端那套事后凑的说法（fanart_ratio / marks 都因为这个白名单漏过）。
  item.reason_kind = raw.reason_kind === undefined || raw.reason_kind === null
    ? '' : `${raw.reason_kind}`;
  item.reason_text = raw.reason_text === undefined || raw.reason_text === null
    ? '' : `${raw.reason_text}`;
  return item;
}

export function safeItems(list: MediaItem[]): MediaItem[] {
  if (list === undefined || list === null || !Array.isArray(list)) {
    return [];
  }
  const out: MediaItem[] = [];
  for (let i = 0; i < list.length; i++) {
    out.push(safeItem(list[i]));
  }
  return out;
}

export function safeFile(raw: MediaFile): MediaFile {
  const file: MediaFile = {
    id: 0, path: '', size: 0, duration: 0, definition: '', mosaic: '',
    has_subtitle_in_name: false, has_external_subtitle: false, library_id: 0, is_online: true
  };
  if (raw === undefined || raw === null) {
    return file;
  }
  file.id = Math.trunc(num(raw.id));
  file.path = str(raw.path);
  file.size = num(raw.size);
  const dur: number = num(raw.duration);
  file.duration = dur > 0 ? dur : 0;
  file.definition = str(raw.definition);
  file.mosaic = str(raw.mosaic);
  file.has_subtitle_in_name = Number(raw.has_subtitle_in_name) === 1;
  file.has_external_subtitle = Number(raw.has_external_subtitle) === 1;
  file.library_id = Math.trunc(num(raw.library_id));
  if (raw.is_online === undefined || raw.is_online === null) {
    file.is_online = true;
  } else {
    file.is_online = raw.is_online === true || Number(raw.is_online) !== 0;
  }
  copySourceLabel(file, raw);
  return file;
}

function safeResumeVersions(raw: ResumeVersion[] | undefined): ResumeVersion[] {
  const out: ResumeVersion[] = [];
  if (raw === undefined || raw === null || !Array.isArray(raw)) {
    return out;
  }
  for (let i = 0; i < raw.length; i++) {
    const v: ResumeVersion = raw[i];
    if (v === undefined || v === null) {
      continue;
    }
    const fk: string = str(v.file_key).trim();
    if (fk.length === 0) {
      continue;
    }
    const pos: number = num(v.position);
    const dur: number = num(v.duration);
    out.push({
      file_key: fk,
      position: pos > 0 ? pos : 0,
      duration: dur > 0 ? dur : 0,
      finished: v.finished === true,
      label: str(v.label)
    });
  }
  return out;
}

/** 入库队列条目：message 在库里允许为 NULL，status 也可能缺，全部兜底。 */
export function safeIngest(raw: IngestTask): IngestTask {
  const t: IngestTask = {
    id: 0, metadata_id: 0, src_lib: 0, dst_lib: 0, src_dir: '',
    status: '', message: '', attempts: 0, updated_at: '', number: '', title: '', poster: ''
  };
  if (raw === undefined || raw === null) {
    return t;
  }
  t.id = Math.trunc(num(raw.id));
  t.metadata_id = Math.trunc(num(raw.metadata_id));
  t.src_lib = Math.trunc(num(raw.src_lib));
  t.dst_lib = Math.trunc(num(raw.dst_lib));
  t.src_dir = str(raw.src_dir);
  t.status = str(raw.status);
  t.message = str(raw.message);
  t.attempts = Math.trunc(num(raw.attempts));
  t.updated_at = str(raw.updated_at);
  t.number = raw.number === undefined || raw.number === null ? '' : str(raw.number);
  t.title = raw.title === undefined || raw.title === null ? '' : str(raw.title);
  t.poster = raw.poster === undefined || raw.poster === null ? '' : str(raw.poster);
  return t;
}

export function safeIngestList(raw: IngestTask[]): IngestTask[] {
  if (raw === undefined || raw === null || !Array.isArray(raw)) {
    return [];
  }
  const out: IngestTask[] = [];
  for (let i = 0; i < raw.length; i++) {
    out.push(safeIngest(raw[i]));
  }
  return out;
}

export function safeDetail(raw: ItemDetail): ItemDetail {
  const d: ItemDetail = {
    id: 0, number: '', title: '', plot: '', actors: [], tags: [], studio: '', series: '',
    release: '', runtime: 0, content_type: '', score: 0, poster: '', fanart: '',
    live_cover_wide: '', favorite: false, position: 0, duration: 0, finished: false,
    resume_status: '', resume_label: '', resume_file_key: '', resume_versions: [],
    files: [], marks: [], stills: [],
    still_ratios: [], comments: [], ingest: [], ok: false
  };
  if (raw === undefined || raw === null) {
    return d;
  }
  d.id = Math.trunc(num(raw.id));
  d.number = str(raw.number);
  d.title = str(raw.title);
  d.plot = str(raw.plot);
  d.actors = strList(raw.actors);
  d.tags = strList(raw.tags);
  d.studio = str(raw.studio);
  d.series = str(raw.series);
  d.release = str(raw.release);
  d.runtime = safeRuntimeMinutes(raw.runtime_sec, raw.runtime, raw.canonical_key);
  d.content_type = str(raw.content_type);
  d.score = num(raw.score);
  d.poster = str(raw.poster);
  d.display_title = optStr(raw.display_title);
  d.metadata_origin = safeMetadataOrigin(raw.metadata_origin);
  d.removal_revision = optStr(raw.removal_revision);
  d.cover_hint = safeCoverHint(raw.cover_hint);
  d.fanart = str(raw.fanart);
  const rawLiveWide: string | undefined = raw.live_cover_wide;
  d.live_cover_wide = rawLiveWide !== undefined && rawLiveWide !== null &&
    typeof rawLiveWide === 'string' ? rawLiveWide.trim() : '';
  d.favorite = raw.favorite === true;
  d.position = num(raw.position);
  d.duration = num(raw.duration);
  d.finished = raw.finished === true;
  d.resume_status = raw.resume_status === undefined || raw.resume_status === null
    ? '' : str(raw.resume_status).trim();
  d.resume_label = raw.resume_label === undefined || raw.resume_label === null
    ? '' : str(raw.resume_label);
  d.resume_file_key = raw.resume_file_key === undefined || raw.resume_file_key === null
    ? '' : str(raw.resume_file_key).trim();
  d.resume_versions = safeResumeVersions(raw.resume_versions);

  const files: MediaFile[] = [];
  if (raw.files !== undefined && raw.files !== null && Array.isArray(raw.files)) {
    for (let i = 0; i < raw.files.length; i++) {
      files.push(safeFile(raw.files[i]));
    }
  }
  d.parts_resolved = raw.parts_resolved === true;
  if (!d.parts_resolved) {
    legacyPartLabels(files, files.map((f: MediaFile): string => f.path));
  }
  d.files = files;
  d.lookup_code = str(raw.lookup_code ?? '') || str(raw.canonical_key ?? '') || d.number;
  if (raw.source_count !== undefined && raw.source_count !== null && Number.isInteger(raw.source_count)) {
    d.source_count = raw.source_count;
  } else if (str(raw.canonical_key ?? '').length > 0 && files.length === 0) {
    d.source_count = -1;
  }
  d.marks = Array.isArray(raw.marks) ? raw.marks : [];

  const comments: CommentItem[] = [];
  if (raw.comments !== undefined && raw.comments !== null && Array.isArray(raw.comments)) {
    for (let i = 0; i < raw.comments.length; i++) {
      const c: CommentItem = raw.comments[i];
      if (c === undefined || c === null) {
        continue;
      }
      comments.push({
        id: Math.trunc(num(c.id)),
        body: str(c.body),
        created_at: str(c.created_at),
        updated_at: str(c.updated_at),
        // 我自己写的那条（服务端插在最前并打 mine）：漏了这个字段就高亮不出来
        mine: c.mine === true
      });
    }
  }
  d.comments = comments;

  const stills: string[] = [];
  if (raw.stills !== undefined && raw.stills !== null && Array.isArray(raw.stills)) {
    for (let i = 0; i < raw.stills.length; i++) {
      if (typeof raw.stills[i] === 'string' && raw.stills[i].length > 0) {
        stills.push(raw.stills[i]);
      }
    }
  }
  d.stills = stills;
  // 剧照宽高比：瀑布流靠它给每张图定高，丢了就只能一律按横图排（竖版会被砍头）
  const ratios: number[] = [];
  if (raw.still_ratios !== undefined && raw.still_ratios !== null && Array.isArray(raw.still_ratios)) {
    for (let i = 0; i < raw.still_ratios.length; i++) {
      const r: number = num(raw.still_ratios[i]);
      ratios.push(isFinite(r) && r > 0 ? r : 0);
    }
  }
  d.still_ratios = ratios;
  // 公开扩展 stills：喜欢过的剧照地址（服务端没装扩展时就是空数组）
  d.still_likes = strList(raw.still_likes === undefined ? [] : raw.still_likes);
  // 公开扩展 watch_later：稍后再看状态（没装扩展时恒为 false）
  d.watch_later = raw.watch_later === true;
  d.ingest = safeIngestList(raw.ingest);
  // 「归档」必须在这里接住，否则详情页永远拿不到（marks 就踩过一次）
  d.ok = raw.ok === true;
  // 扩展下发的字段走重建式白名单：不在这里显式接住，详情页会静默丢掉
  d.my_rating = Math.trunc(num(raw.my_rating === undefined ? 0 : raw.my_rating));
  const cids: number[] = [];
  if (raw.collection_ids !== undefined && raw.collection_ids !== null &&
      Array.isArray(raw.collection_ids)) {
    for (let i = 0; i < raw.collection_ids.length; i++) {
      const v: number = Math.trunc(num(raw.collection_ids[i]));
      if (v > 0) {
        cids.push(v);
      }
    }
  }
  d.collection_ids = cids;
  // 没刮削封面时用我截的关键帧兜底（老服务端没这字段就是空串）
  d.frame_cover = raw.frame_cover === undefined || raw.frame_cover === null
    ? '' : String(raw.frame_cover);
  // 我截的帧当剧照：老服务端没有这字段，兜成空数组
  const mine: string[] = [];
  const rawMine = raw.my_stills;
  if (rawMine !== undefined && rawMine !== null && Array.isArray(rawMine)) {
    for (let i = 0; i < rawMine.length; i++) {
      const u: string = String(rawMine[i]);
      if (u.length > 0) {
        mine.push(u);
      }
    }
  }
  d.my_stills = mine;
  // 覆盖层标记：老服务端没有这两个字段，一律按「没改过」处理
  d.poster_is_custom = raw.poster_is_custom === true;
  d.overridden = raw.overridden === true;
  d.has_chapters = raw.has_chapters === true;
  d.chapter_count = Math.trunc(num(raw.chapter_count === undefined ? 0 : raw.chapter_count));
  d.has_story = raw.has_story === true;
  d.story_styles = strList(raw.story_styles === undefined ? [] : raw.story_styles);
  d.plot_summary = raw.plot_summary === undefined || raw.plot_summary === null ? '' : str(raw.plot_summary);
  d.plot_tags = strList(raw.plot_tags === undefined ? [] : raw.plot_tags);
  if (raw.original_title !== undefined && raw.original_title !== null) {
    d.original_title = str(raw.original_title);
  }
  if (raw.display_title !== undefined && raw.display_title !== null) {
    d.display_title = str(raw.display_title);
  }
  // 3.0 动态氛围色盘
  const rawPal: MediaPalette | undefined = raw.palette;
  if (rawPal !== undefined && rawPal !== null && typeof rawPal.dominant === 'string' && rawPal.dominant.length === 7) {
    d.palette = {
      dominant: str(rawPal.dominant),
      secondary: str(rawPal.secondary),
      muted_bg: str(rawPal.muted_bg),
      glow: str(rawPal.glow),
      on_dominant: rawPal.on_dominant !== undefined && rawPal.on_dominant !== null ? str(rawPal.on_dominant) : '#0B0B0F'
    };
  }
  return d;
}

export function safeHistory(list: HistoryItem[]): HistoryItem[] {
  if (list === undefined || list === null || !Array.isArray(list)) {
    return [];
  }
  const out: HistoryItem[] = [];
  for (let i = 0; i < list.length; i++) {
    const raw: HistoryItem = list[i];
    if (raw === undefined || raw === null) {
      continue;
    }
    const item: HistoryItem = {
      id: Math.trunc(num(raw.id)),
      number: str(raw.number),
      title: str(raw.title),
      poster: str(raw.poster),
      fanart: str(raw.fanart),
      position: num(raw.position),
      duration: num(raw.duration),
      played_at: str(raw.played_at),
      finished: raw.finished === true,
      marks: Array.isArray(raw.marks) ? raw.marks : [],
      // 历史页要能按「我的评分 / 收藏夹」本地筛选、按我的评分排序
      my_rating: Math.trunc(num(raw.my_rating === undefined || raw.my_rating === null
        ? 0 : raw.my_rating)),
      collection_ids: Array.isArray(raw.collection_ids) ? raw.collection_ids : [],
      original_title: raw.original_title === undefined || raw.original_title === null ? '' : str(raw.original_title),
      display_title: raw.display_title !== undefined && raw.display_title !== null ? str(raw.display_title) : undefined,
      actors: Array.isArray(raw.actors) ? strList(raw.actors) : undefined,
      release: raw.release !== undefined && raw.release !== null ? str(raw.release) : undefined,
      studio: raw.studio !== undefined && raw.studio !== null ? str(raw.studio) : undefined,
      series: raw.series !== undefined && raw.series !== null ? str(raw.series) : undefined
    };
    out.push(item);
  }
  return out;
}

/** 统计键白名单：键名、数量都逐条兜底，避免 null 把首页打崩。 */
function safeStatKVs(value: StatKV[]): StatKV[] {
  const out: StatKV[] = [];
  if (value === undefined || value === null || !Array.isArray(value)) {
    return out;
  }
  for (let i = 0; i < value.length && out.length < 160; i++) {
    const src: StatKV = value[i];
    if (src === undefined || src === null) {
      continue;
    }
    const k: string = str(src.k);
    if (k.length > 0) {
      out.push({ k: k, n: Math.trunc(num(src.n)) });
    }
  }
  return out;
}

/** 定长分桶：缺的补 0，多的截断，客户端累加时不会越界。 */
function safeBins(value: number[], size: number): number[] {
  const out: number[] = [];
  for (let i = 0; i < size; i++) {
    let n: number = 0;
    if (value !== undefined && value !== null && Array.isArray(value) && i < value.length) {
      n = Math.trunc(num(value[i]));
    }
    out.push(n > 0 ? n : 0);
  }
  return out;
}

/**
 * 全库统计摘要（2.5.7.21）。重建式白名单：服务端多给的字段不在这里补就会静默丢掉。
 * total<=0 一律返回 undefined —— 老服务端 / 统计失败时，理由引擎跳过全库族。
 */
export function safeLibraryStats(raw: LibraryStats | undefined): LibraryStats | undefined {
  if (raw === undefined || raw === null) {
    return undefined;
  }
  const src: LibraryStats = raw;
  if (Math.trunc(num(src.total)) <= 0) {
    return undefined;
  }
  const s: LibraryStats = {
    total: Math.trunc(num(src.total)),
    scored: Math.trunc(num(src.scored)),
    avg_score: num(src.avg_score),
    max_score: num(src.max_score),
    min_year: Math.trunc(num(src.min_year)),
    max_year: Math.trunc(num(src.max_year)),
    watched: Math.trunc(num(src.watched)),
    favorites: Math.trunc(num(src.favorites)),
    tag_kinds: Math.trunc(num(src.tag_kinds)),
    actor_kinds: Math.trunc(num(src.actor_kinds)),
    prefix_kinds: Math.trunc(num(src.prefix_kinds)),
    score_bins: safeBins(src.score_bins, 21),
    runtime_bins: safeBins(src.runtime_bins, 12),
    tags: safeStatKVs(src.tags),
    actors: safeStatKVs(src.actors),
    series: safeStatKVs(src.series),
    studios: safeStatKVs(src.studios),
    prefixes: safeStatKVs(src.prefixes),
    years: safeStatKVs(src.years)
  };
  return s;
}

export function safeDailyDecks(raw: DailyDeck[] | undefined): DailyDeck[] {
  const out: DailyDeck[] = [];
  if (raw === undefined || raw === null || !Array.isArray(raw)) {
    return out;
  }
  for (let i = 0; i < raw.length; i++) {
    const src: DailyDeck = raw[i];
    if (src === undefined || src === null) {
      continue;
    }
    const items: MediaItem[] = safeItems(src.items);
    if (items.length === 0) {
      continue;
    }
    const covers: string[] = [];
    if (src.covers !== undefined && src.covers !== null && Array.isArray(src.covers)) {
      for (let j = 0; j < src.covers.length; j++) {
        const c: string = str(src.covers[j]);
        if (c.length > 0) {
          covers.push(c);
        }
      }
    }
    const tags: string[] = [];
    if (src.formula_tags !== undefined && src.formula_tags !== null && Array.isArray(src.formula_tags)) {
      for (let j = 0; j < src.formula_tags.length; j++) {
        const t: string = str(src.formula_tags[j]);
        if (t.length > 0) {
          tags.push(t);
        }
      }
    }
    const rules: Record<string, Object> = (src.save_rules !== undefined && src.save_rules !== null)
      ? src.save_rules : {};
    const deck: DailyDeck = {
      id: str(src.id),
      kind: str(src.kind),
      badge: str(src.badge),
      title: str(src.title),
      subtitle: str(src.subtitle),
      formula_tags: tags,
      save_mode: str(src.save_mode),
      save_rules: rules,
      count: Math.max(items.length, Math.trunc(num(src.count))),
      covers: covers,
      items: items
    };
    out.push(deck);
  }
  return out;
}

export function safeHome(raw: HomeData): HomeData {  const home: HomeData = { hero: [], continue: [], recommend: [], daily_decks: [], daily_mode: 'all', banners: [], rows: [], libraries: [], generated_at: '' };
  if (raw === undefined || raw === null) {
    return home;
  }
  home.hero = safeItems(raw.hero);
  home.continue = safeItems(raw.continue);
  home.recommend = safeItems(raw.recommend);
  home.daily_decks = safeDailyDecks(raw.daily_decks);
  home.daily_mode = raw.daily_mode !== undefined && raw.daily_mode !== null && raw.daily_mode.length > 0 ? raw.daily_mode : 'all';
  home.banners = safeItems(raw.banners === undefined || raw.banners === null ? [] : raw.banners);
  home.generated_at = str(raw.generated_at);

  const rows: HomeRow[] = [];
  if (raw.rows !== undefined && raw.rows !== null && Array.isArray(raw.rows)) {
    for (let i = 0; i < raw.rows.length; i++) {
      const src: HomeRow = raw.rows[i];
      if (src === undefined || src === null) {
        continue;
      }
      const row: HomeRow = {
        kind: str(src.kind), id: str(src.id), title: str(src.title),
        library_id: Math.trunc(num(src.library_id)), count: Math.trunc(num(src.count)),
        group_key: src.group_key !== undefined && src.group_key !== null ? str(src.group_key) : undefined,
        name: src.name !== undefined && src.name !== null ? str(src.name) : undefined,
        items: safeItems(src.items)
      };
      if (row.items.length > 0) {
        rows.push(row);
      }
    }
  }
  home.rows = rows;

  const categoryRows: HomeRow[] = [];
  if (raw.category_rows !== undefined && raw.category_rows !== null && Array.isArray(raw.category_rows)) {
    for (let i = 0; i < raw.category_rows.length; i++) {
      const src: HomeRow = raw.category_rows[i];
      if (src === undefined || src === null) {
        continue;
      }
      const crow: HomeRow = {
        kind: str(src.kind), id: str(src.id), title: str(src.title),
        library_id: Math.trunc(num(src.library_id)), count: Math.trunc(num(src.count)),
        group_key: src.group_key !== undefined && src.group_key !== null ? str(src.group_key) : undefined,
        name: src.name !== undefined && src.name !== null ? str(src.name) : undefined,
        items: safeItems(src.items)
      };
      if (crow.items.length > 0) {
        categoryRows.push(crow);
      }
    }
  }
  home.category_rows = categoryRows;

  const libs: LibraryInfo[] = [];
  if (raw.libraries !== undefined && raw.libraries !== null && Array.isArray(raw.libraries)) {
    for (let i = 0; i < raw.libraries.length; i++) {
      const src: LibraryInfo = raw.libraries[i];
      if (src === undefined || src === null) {
        continue;
      }
      const lib: LibraryInfo = {
        id: Math.trunc(num(src.id)),
        key: src.key !== undefined && src.key !== null ? str(src.key) : undefined,
        name: str(src.name),
        count: Math.trunc(num(src.count)),
        cover: src.cover === undefined || src.cover === null ? '' : str(src.cover)
      };
      libs.push(lib);
    }
  }
  home.libraries = libs;
  const stats: LibraryStats | undefined = safeLibraryStats(raw.library_stats);
  if (stats !== undefined) {
    home.library_stats = stats;
  }
  return home;
}

export function safeSuggest(raw: SuggestResult): SuggestItem[] {
  const out: SuggestItem[] = [];
  if (raw === undefined || raw === null || !Array.isArray(raw.items)) {
    return out;
  }
  for (let i = 0; i < raw.items.length; i++) {
    const m = raw.items[i];
    if (m === undefined || m === null) {
      continue;
    }
    const id: number = Math.trunc(Number(m.id)) || 0;
    if (id <= 0) {
      continue;
    }
    // 老服务端不发 type：那是影片，别当成空类型在 UI 里消失
    const type: string = str(m.type).length > 0 ? str(m.type) : 'film';
    out.push({
      type: type,
      id: id,
      number: str(m.number),
      title: str(m.title),
      poster: str(m.poster),
      release: str(m.release),
      name: str(m.name),
      count: Math.trunc(num(m.count)),
      image: str(m.image),
      gender: str(m.gender),
      alias: str(m.alias),
      tier: Math.trunc(Number(m.tier)) || 0
    });
  }
  return out;
}

/** 联想结果的完整解析：带 supported / totals，并判断服务端是否认识 types 参数。 */
export function safeSuggestResult(raw: SuggestResult): SuggestResult {
  const out: SuggestResult = {
    items: [], q: '', types: [], supported: [], totals: emptySuggestTotals(), legacy: true
  };
  if (raw === undefined || raw === null) {
    return out;
  }
  out.items = safeSuggest(raw);
  out.q = str(raw.q);
  out.types = strList(raw.types);
  // supported 缺席 = 老服务端把 types 当陌生参数丢了，只可能回影片
  if (Array.isArray(raw.supported)) {
    out.supported = strList(raw.supported);
    out.legacy = false;
  }
  if (raw.totals !== undefined && raw.totals !== null) {
    const t: SuggestTotals = emptySuggestTotals();
    t.actor = Math.trunc(num(raw.totals.actor));
    t.director = Math.trunc(num(raw.totals.director));
    t.tag = Math.trunc(num(raw.totals.tag));
    t.series = Math.trunc(num(raw.totals.series));
    t.studio = Math.trunc(num(raw.totals.studio));
    out.totals = t;
  }
  return out;
}

/** 搜索历史：空关键词的条目直接丢掉（服务端不该写进来，客户端也别画出一颗空胶囊）。 */
export function safeSearchHistory(raw: SearchHistoryList): SearchHistoryItem[] {
  const out: SearchHistoryItem[] = [];
  if (raw === undefined || raw === null || !Array.isArray(raw.items)) {
    return out;
  }
  for (let i = 0; i < raw.items.length; i++) {
    const it = raw.items[i];
    if (it === undefined || it === null) {
      continue;
    }
    const q: string = str(it.q).trim();
    if (q.length === 0) {
      continue;
    }
    out.push({ q: q, hits: Math.trunc(num(it.hits)), usedAt: str(it.usedAt) });
  }
  return out;
}

export function safeStreams(raw: StreamList): StreamItem[] {
  const out: StreamItem[] = [];
  if (raw === undefined || raw === null || !Array.isArray(raw.items)) {
    return out;
  }
  for (let i = 0; i < raw.items.length; i++) {
    const s: StreamItem = raw.items[i];
    if (s === undefined || s === null) {
      continue;
    }
    const dur: number = num(s.duration);
    const item: StreamItem = {
      key: str(s.key),
      file_id: Math.trunc(num(s.file_id)),
      name: str(s.name),
      size: Math.trunc(num(s.size)),
      duration: dur > 0 ? dur : 0,
      definition: str(s.definition),
      has_subtitle: s.has_subtitle === true,
      library: str(s.library),
      content_type: str(s.content_type),
      available: s.available === true,
      detail: str(s.detail),
      url: s.url === undefined || s.url === null ? '' : str(s.url),
      remux_url: s.remux_url === undefined || s.remux_url === null ? '' : str(s.remux_url)
    };
    copySourceLabel(item, s);
    out.push(item);
  }
  if (!raw.parts_resolved) {
    legacyPartLabels(out, out.map((it: StreamItem): string => it.name));
  }
  return out;
}

/**
 * 可点击海报列表（分类列表的 `posterItems`、演员收藏的 `posters`）。
 * 缺 id 或缺地址的条目直接丢掉 —— 点了没反应比少一张图更难受。
 */
export function safePosterRefs(raw: PosterRef[]): PosterRef[] {
  const out: PosterRef[] = [];
  if (!Array.isArray(raw)) {
    return out;
  }
  for (let i = 0; i < raw.length; i++) {
    const p = raw[i];
    if (p === undefined || p === null) {
      continue;
    }
    const id: number = Math.trunc(num(p.id));
    const url: string = str(p.url);
    if (id > 0 && url.length > 0) {
      out.push({ id: id, url: url });
    }
  }
  return out;
}

export function isPartNumber(value: number | undefined): boolean {
  return optPosInt(value) !== undefined;
}

export function isFilePart(file: MediaFile): boolean {
  return isPartNumber(file.part_number);
}

/** 仅按来源 id 或 f<id> 键严格对应，绝不按列表下标或文件名猜测。 */
export function matchStreamFile(files: MediaFile[], stream: StreamItem): MediaFile | undefined {
  const key: string = stream.key.trim();
  const fid: number = Math.trunc(num(stream.file_id));
  for (let i = 0; i < files.length; i++) {
    const id: number = Math.trunc(num(files[i].id));
    if (id <= 0) {
      continue;
    }
    if (key.length > 0 ? `f${id}` === key : (fid > 0 && id === fid)) {
      return files[i];
    }
  }
  return undefined;
}

export function isStreamPart(stream: StreamItem, matchedFile?: MediaFile): boolean {
  if (isPartNumber(stream.part_number)) {
    return true;
  }
  return matchedFile !== undefined && isPartNumber(matchedFile.part_number);
}

export function sourcePartTitle(
  sourceTitle: string | undefined,
  partNumber: number | undefined,
  partGroup: number | undefined
): string {
  const title: string | undefined = optStr(sourceTitle);
  if (title !== undefined) {
    return title;
  }
  const pn: number | undefined = optPosInt(partNumber);
  if (pn !== undefined) {
    const pg: number | undefined = optPosInt(partGroup);
    if (pg !== undefined && pg > 1) {
      return `第 ${pg} 组 · 第 ${pn} 段`;
    }
    return `第 ${pn} 段`;
  }
  return '';
}

export function fileSourceTitle(file: MediaFile): string {
  return sourcePartTitle(file.source_title, file.part_number, file.part_group);
}

export function streamSourceTitle(stream: StreamItem, matchedFile?: MediaFile): string {
  const st: string | undefined = optStr(stream.source_title) !== undefined
    ? stream.source_title : (matchedFile !== undefined ? matchedFile.source_title : undefined);
  const pn: number | undefined = optPosInt(stream.part_number) !== undefined
    ? stream.part_number : (matchedFile !== undefined ? matchedFile.part_number : undefined);
  const pg: number | undefined = optPosInt(stream.part_group) !== undefined
    ? stream.part_group : (matchedFile !== undefined ? matchedFile.part_group : undefined);
  return sourcePartTitle(st, pn, pg);
}

/** 构造播放器顶栏/回看展示名：有服务端安全展示名时前置段号与画质，无则保留原文件名。 */
export function formatSourcePlayLabel(sourceTitle: string, definition: string, rawName: string): string {
  const title: string = sourceTitle.trim();
  const def: string = definition.trim();
  const raw: string = rawName.trim();
  if (title.length === 0) {
    return raw;
  }
  if (raw === title || raw.startsWith(`${title} · `)) {
    return raw;
  }
  const parts: string[] = [title];
  if (def.length > 0) {
    parts.push(def);
  }
  if (raw.length > 0) {
    parts.push(raw);
  }
  return parts.join(' · ');
}

/** 仅统计本次实际可见的段号，不把份数或最大段号当成总集数。 */
export function summarizeParts(rows: SourceLabel[]): string {
  if (!rows.length) {
    return '';
  }
  const groups: Set<number> = new Set<number>();
  const numbers: Set<number> = new Set<number>();
  for (let i = 0; i < rows.length; i++) {
    groups.add(rows[i].part_group ?? 1);
    numbers.add(rows[i].part_number ?? 0);
  }
  if (groups.size > 1) {
    return `分段 · ${groups.size} 组 · ${rows.length} 份`;
  }
  const extra: string = rows.length > numbers.size ? ` · ${rows.length} 份` : '';
  return `分段 · ${numbers.size} 段${extra}`;
}

export function summarizeStreams(rows: StreamItem[], files: MediaFile[]): string {
  const labels: SourceLabel[] = rows.map((it: StreamItem): SourceLabel =>
    isPartNumber(it.part_number) ? it : (matchStreamFile(files, it) ?? it));
  return summarizeParts(labels);
}
