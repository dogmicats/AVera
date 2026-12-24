import { router } from '@kit.ArkUI';
import { httpGet, httpPost, HttpError } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { DetailParams } from '../common/Types';

interface SniffItem { uri: string; title: string; label: string; size_text: string; source: string; }
interface SniffLibBody { limit: number; }
interface SniffDiscBody { name: string; limit: number; }
interface ClueBody { title: string; uri: string; }
interface LibCreator {
  id: number;
  name: string;
  creator_kind: string;
  item_count: number;
  platform: string;
  bio: string;
  style_tags: string[];
  signature_works: string[];
  aliases: string[];
  handles: string[];
  profile_label: string;
  previews: string[];
}
const WORKS_PAGE_LIMIT: number = 120;

interface CreatorWork {
  id: number;
  canonical_key: string;
  number: string;
  title: string;
  poster: string;
  fanart: string;
  imageUrls: string[];
  group: string;
  detail: string;
  cloud: string;
  subNumber: string;
}
interface LibDetailResult {
  creator: LibCreator;
  works: CreatorWork[];
  rawCount: number;
  total: number;
  hasTotal: boolean;
  offset: number;
  limit: number;
  hasMore: boolean;
}
interface DiscoverCreator {
  key: string;
  canonical_name: string;
  display_name: string;
  platform: string;
  raw_platform: string;
  previews: string[];
  aliases: string[];
  handles: string[];
  kind: string;
  subscribed: boolean;
  owned_count: number;
  trend_badge: string;
  source_kind: string;
  source_label: string;
  bio: string;
  style_tags: string[];
  signature_works: string[];
}
interface CreatorProfileView {
  name: string;
  canonicalName: string;
  statusLabel: string;
  sourceLabel: string;
  platform: string;
  kind: string;
  styleTags: string[];
  signatureWorks: string[];
  aliases: string[];
  handles: string[];
  bio: string;
}
interface SubLibBody { subscribed: boolean; }
interface SubDiscBody { canonical_name: string; display_name: string; kind: string; platform: string; subscribed: boolean; }

function cleanText(raw: Object | undefined | null): string {
  if (typeof raw !== 'string') { return ''; }
  return (raw as string).replace(/https?:\/\/\S+/gi, '外部来源').replace(/magnet:\S+/gi, '磁力线索').replace(/ed2k:\S+/gi, '电驴线索').replace(/[a-z0-9._%+-]+:[^@\s]+@/gi, '').trim();
}
function safeInt(raw: Object | undefined | null): number {
  if (typeof raw === 'number' && isFinite(raw)) { return Math.trunc(raw); }
  if (typeof raw === 'string') { const n: number = Number(raw); return isFinite(n) ? Math.trunc(n) : 0; }
  return 0;
}
function strList(raw: Object | undefined | null, clean: boolean): string[] {
  if (!Array.isArray(raw)) { return []; }
  const src: Object[] = raw as Object[];
  const out: string[] = [];
  for (let i: number = 0; i < src.length; i++) {
    if (typeof src[i] !== 'string') { continue; }
    const v: string = clean ? cleanText(src[i]) : (src[i] as string).trim();
    if (v.length > 0 && out.indexOf(v) < 0) { out.push(v); }
  }
  return out;
}
function originOf(url: string): string {
  const s: string = url.trim().toLowerCase();
  const idx: number = s.indexOf('://');
  if (idx <= 0) { return ''; }
  const scheme: string = s.substring(0, idx);
  if (scheme !== 'http' && scheme !== 'https') { return ''; }
  const rest: string = s.substring(idx + 3);
  let end: number = rest.length;
  const cuts: number[] = [rest.indexOf('/'), rest.indexOf('?'), rest.indexOf('#')];
  for (let i: number = 0; i < cuts.length; i++) { if (cuts[i] >= 0 && cuts[i] < end) { end = cuts[i]; } }
  const host: string = rest.substring(0, end);
  return host.length > 0 ? `${scheme}://${host}` : '';
}
function safeMediaUrl(raw: string): string {
  const s: string = raw.trim();
  if (s.length === 0 || s.startsWith('//') || s.indexOf('\\') >= 0) { return ''; }
  if (s.startsWith('/api/')) { return Store.I.user.length > 0 ? Store.I.img(s) : ''; }
  const target: string = originOf(s);
  if (target.length === 0 || !s.substring(target.length).startsWith('/api/')) { return ''; }
  const bases: string[] = [Store.I.user, Store.I.amane, Store.I.lanUser, Store.I.lanAmane, Store.I.wanUser, Store.I.wanAmane];
  for (let i: number = 0; i < bases.length; i++) { if (originOf(bases[i]) === target) { return Store.I.img(s); } }
  return '';
}
function collectSafeUrls(raw: string[]): string[] {
  const out: string[] = [];
  for (let i: number = 0; i < raw.length; i++) {
    const u: string = safeMediaUrl(raw[i]);
    if (u.length > 0 && out.indexOf(u) < 0) { out.push(u); }
  }
  return out;
}
function collectLibPreviews(it: Record<string, Object>, fallback: string[] | undefined): string[] {
  if (it['preview_images'] !== undefined) {
    return collectSafeUrls(strList(it['preview_images'], false));
  }
  if (fallback !== undefined && it['preview_posters'] === undefined && it['avatar_url'] === undefined) {
    return fallback;
  }
  const raw: string[] = strList(it['preview_posters'], false);
  if (typeof it['avatar_url'] === 'string' && (it['avatar_url'] as string).trim().length > 0) {
    raw.push((it['avatar_url'] as string).trim());
  }
  return collectSafeUrls(raw);
}
function collectDiscoverPreviews(it: Record<string, Object>): string[] {
  if (it['preview_images'] !== undefined) {
    return collectSafeUrls(strList(it['preview_images'], false));
  }
  const raw: string[] = [];
  if (typeof it['avatar_url'] === 'string' && (it['avatar_url'] as string).trim().length > 0) {
    raw.push((it['avatar_url'] as string).trim());
  }
  return collectSafeUrls(raw);
}
function resolveLibProfileLabel(it: Record<string, Object>, fallback: string): string {
  const label: string = cleanText(it['profile_label']);
  if (label.length > 0) { return label; }
  const sourceKind: string = cleanText(it['source_kind']).toLowerCase();
  if (sourceKind === 'curated') { return '内置资料'; }
  return fallback;
}
function resolveDiscoverSourceLabel(it: Record<string, Object>, trendBadge: string): string {
  const sourceKind: string = cleanText(it['source_kind']).toLowerCase();
  const profileLabel: string = cleanText(it['profile_label']);
  const explicit: string = cleanText(it['source_label'])
    || cleanText(it['source_name'])
    || cleanText(it['chart_name'])
    || cleanText(it['plugin_name']);
  if (sourceKind === 'curated') { return '内置资料'; }
  if (sourceKind === 'plugin') {
    if (profileLabel.length > 0) { return profileLabel; }
    if (explicit.length > 0) { return explicit; }
    if (trendBadge.length > 0) { return trendBadge; }
    return '外部榜单';
  }
  if (profileLabel.length > 0) { return profileLabel; }
  if (explicit.length > 0) { return explicit; }
  return trendBadge;
}
function jsonObj(rawText: string): Record<string, Object> {
  const parsed: Object = JSON.parse(rawText) as Object;
  if (parsed !== undefined && parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed)) {
    return parsed as Record<string, Object>;
  }
  return {};
}
function jsonArrayFromObj(obj: Record<string, Object>, key: string): Object[] {
  return Array.isArray(obj[key]) ? (obj[key] as Object[]) : [];
}
function parseLibCreatorObj(it: Record<string, Object>, fallback: LibCreator | undefined): LibCreator | undefined {
  const id: number = it['id'] !== undefined ? Math.max(0, safeInt(it['id'])) : (fallback !== undefined ? fallback.id : 0);
  if (id <= 0) { return undefined; }
  const rawName: string = cleanText(it['name']);
  const name: string = rawName.length > 0 ? rawName : (fallback !== undefined ? fallback.name : `创作者 #${id}`);
  const rawKind: string = cleanText(it['creator_kind']);
  const kind: string = rawKind.length > 0 ? rawKind : (fallback !== undefined ? fallback.creator_kind : '');
  const itemCount: number = it['item_count'] !== undefined ? Math.max(0, safeInt(it['item_count'])) : (fallback !== undefined ? fallback.item_count : 0);
  const dispPlatform: string = cleanText(it['display_platform']);
  const rawPlatform: string = cleanText(it['platform']);
  const platform: string = dispPlatform.length > 0 ? dispPlatform : (rawPlatform.length > 0 ? rawPlatform : (fallback !== undefined ? fallback.platform : ''));
  const dispBio: string = cleanText(it['display_bio']);
  const rawBio: string = cleanText(it['bio']);
  const bio: string = dispBio.length > 0 ? dispBio : (rawBio.length > 0 ? rawBio : (fallback !== undefined ? fallback.bio : ''));
  const styleTags: string[] = it['style_tags'] !== undefined
    ? strList(it['style_tags'], true)
    : (it['tags'] !== undefined ? strList(it['tags'], true) : (fallback !== undefined ? fallback.style_tags : []));
  const sigWorks: string[] = it['signature_works'] !== undefined
    ? strList(it['signature_works'], true)
    : (fallback !== undefined ? fallback.signature_works : []);
  const aliases: string[] = it['aliases'] !== undefined
    ? strList(it['aliases'], true)
    : (fallback !== undefined ? fallback.aliases : []);
  const handles: string[] = it['handles'] !== undefined
    ? strList(it['handles'], true)
    : (fallback !== undefined ? fallback.handles : []);
  const profileLabel: string = resolveLibProfileLabel(it, fallback !== undefined ? fallback.profile_label : '');
  const previews: string[] = collectLibPreviews(it, fallback !== undefined ? fallback.previews : undefined);
  return {
    id: id,
    name: name,
    creator_kind: kind,
    item_count: itemCount,
    platform: platform,
    bio: bio,
    style_tags: styleTags,
    signature_works: sigWorks,
    aliases: aliases,
    handles: handles,
    profile_label: profileLabel,
    previews: previews
  };
}
function parseLibCreators(rawText: string): LibCreator[] {
  const list: Object[] = jsonArrayFromObj(jsonObj(rawText), 'items');
  const out: LibCreator[] = [];
  for (let i: number = 0; i < list.length; i++) {
    const rawItem: Object = list[i];
    if (rawItem === undefined || rawItem === null || typeof rawItem !== 'object' || Array.isArray(rawItem)) { continue; }
    const parsed: LibCreator | undefined = parseLibCreatorObj(rawItem as Record<string, Object>, undefined);
    if (parsed !== undefined) { out.push(parsed); }
  }
  return out;
}
function safeWorkImageUrl(raw: Object | undefined | null): string {
  if (typeof raw !== 'string') { return ''; }
  const s: string = (raw as string).trim();
  if (s.length === 0) { return ''; }
  const qIdx: number = s.indexOf('?');
  const hIdx: number = s.indexOf('#');
  let cut: number = s.length;
  if (qIdx >= 0 && qIdx < cut) { cut = qIdx; }
  if (hIdx >= 0 && hIdx < cut) { cut = hIdx; }
  const cleanPath: string = s.substring(0, cut).toLowerCase();
  if (/\.(mp4|mkv|avi|mov|wmv|flv|ts|m4v|webm|m3u8)$/i.test(cleanPath) || cleanPath.endsWith('/stream') || cleanPath.endsWith('/play')) {
    return '';
  }
  return safeMediaUrl(s);
}
function parseBoolFlag(raw: Object | undefined | null): boolean {
  if (typeof raw === 'boolean') { return raw as boolean; }
  return false;
}
function parseCloudHint(raw: Object | undefined | null): string {
  if (typeof raw === 'boolean') { return (raw as boolean) ? '云端' : ''; }
  if (typeof raw === 'string') {
    const cleaned: string = cleanText(raw);
    const low: string = cleaned.toLowerCase();
    if (low === 'true' || low === '1' || low === 'yes') { return '云端'; }
    if (low === 'false' || low === '0' || low === 'no') { return ''; }
    return cleaned;
  }
  return '';
}
function normToken(raw: string): string {
  return raw.toLowerCase().replace(/[\s\-_.:/\\()\[\]【】·•,，。]+/g, '');
}
function isTechnicalCode(raw: string, canonicalKey: string): boolean {
  const s: string = raw.trim();
  if (s.length === 0) { return true; }
  const low: string = s.toLowerCase();
  const ck: string = canonicalKey.trim().toLowerCase();
  if (ck.length > 0 && low === ck) {
    if (s.indexOf(':') >= 0 || s.indexOf('/') >= 0 || s.indexOf('\\') >= 0 || s.indexOf('_') >= 0 || /^[a-z]+-[0-9a-f]{6,}$/i.test(s)) {
      return true;
    }
  }
  if (/^(local|file|path|hash|md5|sha1|sha256|uid|uuid|item|media|work|vid|video|cloud|pan|alist|domestic|raw|tmp|auto|gen|unk|unknown|dir|folder|manual|import|scan|avera|amane)[\-_:\s#][0-9a-z\-_.]+$/i.test(s)) {
    return true;
  }
  if (/^(unknown|none|null|untitled|unnumbered|no[-_\s]?code|no[-_\s]?num(ber)?)$/i.test(s)) { return true; }
  if (/^(dom|cn)[-_][0-9a-f]{6,}$/i.test(s)) { return true; }
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s)) { return true; }
  if (/^[0-9a-f]{12,}$/i.test(s)) { return true; }
  if (/^\d{8,}$/.test(s)) { return true; }
  if (/^[a-z0-9_-]{24,}$/i.test(s)) { return true; }
  if (s.indexOf('::') >= 0 || /^[a-z][a-z0-9_-]*:[0-9a-z_./-]+$/i.test(s)) { return true; }
  if (/\.(mp4|mkv|avi|mov|wmv|flv|ts|m4v|webm|rmvb|iso)$/i.test(s)) { return true; }
  return false;
}
function pickWorkTitle(rawTitle: string, hintTitle: string, num: string, canonicalKey: string, hintCreator: string, hintGroup: string): string {
  const normNum: string = normToken(num);
  const normCreator: string = normToken(hintCreator);
  const hintOk: boolean = hintTitle.length > 0
    && !isTechnicalCode(hintTitle, canonicalKey)
    && (normCreator.length === 0 || normToken(hintTitle) !== normCreator);
  const rawOk: boolean = rawTitle.length > 0
    && !isTechnicalCode(rawTitle, canonicalKey)
    && (normNum.length === 0 || normToken(rawTitle) !== normNum);
  if (rawOk && !hintOk) { return rawTitle; }
  if (hintOk && !rawOk) { return hintTitle; }
  if (rawOk && hintOk) {
    if (hintTitle.endsWith('...') || hintTitle.endsWith('…')) { return rawTitle; }
    return hintTitle;
  }
  if (rawTitle.length > 0 && !isTechnicalCode(rawTitle, canonicalKey)) { return rawTitle; }
  if (hintTitle.length > 0) { return hintTitle; }
  if (rawTitle.length > 0) { return rawTitle; }
  if (hintGroup.length > 0) { return hintGroup; }
  if (num.length > 0 && !isTechnicalCode(num, canonicalKey)) { return num; }
  return '未命名作品';
}
function resolveSubNumber(num: string, id: number, canonicalKey: string, title: string, group: string, detail: string): string {
  if (num.length === 0) { return ''; }
  if (isTechnicalCode(num, canonicalKey)) { return ''; }
  if (id > 0 && (num === `${id}` || num === `#${id}`)) { return ''; }
  const normNum: string = normToken(num);
  if (normNum.length === 0) { return ''; }
  if (normToken(title).indexOf(normNum) >= 0) { return ''; }
  if (group.length > 0 && normToken(group).indexOf(normNum) >= 0) { return ''; }
  if (detail.length > 0 && normToken(detail).indexOf(normNum) >= 0) { return ''; }
  return num;
}
function workIdentityKey(w: CreatorWork): string {
  if (w.id > 0) { return `id:${w.id}`; }
  if (w.canonical_key.length > 0) { return `ck:${w.canonical_key}`; }
  return `fb:${w.title}\n${w.number}\n${w.group}\n${w.detail}`;
}
function parseWorksFromObj(obj: Record<string, Object>, creatorName: string): CreatorWork[] {
  const list: Object[] = jsonArrayFromObj(obj, 'works');
  const out: CreatorWork[] = [];
  const seen: Set<string> = new Set<string>();
  const normCreatorName: string = normToken(creatorName);
  for (let i: number = 0; i < list.length; i++) {
    const rawWork: Object = list[i];
    if (rawWork === undefined || rawWork === null || typeof rawWork !== 'object' || Array.isArray(rawWork)) { continue; }
    const w = rawWork as Record<string, Object>;
    const id: number = Math.max(0, safeInt(w['id']));
    const canonicalKey: string = typeof w['canonical_key'] === 'string' ? (w['canonical_key'] as string).trim() : '';
    const num: string = cleanText(w['number']);
    const rawTitle: string = cleanText(w['title']);
    const poster: string = safeWorkImageUrl(w['poster']);
    const fanart: string = safeWorkImageUrl(w['fanart']);
    const imageUrls: string[] = [];
    if (poster.length > 0) { imageUrls.push(poster); }
    if (fanart.length > 0 && imageUrls.indexOf(fanart) < 0) { imageUrls.push(fanart); }
    const rawHint: Object | undefined = w['cover_hint'];
    let hintTitle: string = '';
    let hintCreator: string = '';
    let hintGroup: string = '';
    let hintDetail: string = '';
    let cloudLabel: string = '';
    if (rawHint !== undefined && rawHint !== null && typeof rawHint === 'object' && !Array.isArray(rawHint)) {
      const hint = rawHint as Record<string, Object>;
      hintTitle = cleanText(hint['title']);
      hintCreator = cleanText(hint['creator']);
      hintGroup = cleanText(hint['group']);
      hintDetail = cleanText(hint['detail']);
      cloudLabel = parseCloudHint(hint['cloud']);
    }
    const displayTitle: string = pickWorkTitle(rawTitle, hintTitle, num, canonicalKey, hintCreator, hintGroup);
    const normDispTitle: string = normToken(displayTitle);
    const group: string = (hintGroup.length > 0 && normToken(hintGroup) !== normDispTitle) ? hintGroup : '';
    const normGrp: string = normToken(group);
    const detailParts: string[] = [];
    if (hintDetail.length > 0) {
      const normDet: string = normToken(hintDetail);
      if (normDet !== normDispTitle && (normGrp.length === 0 || normDet !== normGrp)) {
        detailParts.push(hintDetail);
      }
    }
    if (hintCreator.length > 0) {
      const normHC: string = normToken(hintCreator);
      if (normHC.length > 0
        && normHC !== normCreatorName
        && normDispTitle.indexOf(normHC) < 0
        && (normGrp.length === 0 || normGrp.indexOf(normHC) < 0)
        && (hintDetail.length === 0 || normToken(hintDetail).indexOf(normHC) < 0)) {
        detailParts.push(hintCreator);
      }
    }
    const detail: string = detailParts.join(' · ');
    const subNumber: string = resolveSubNumber(num, id, canonicalKey, displayTitle, group, detail);
    const item: CreatorWork = {
      id: id,
      canonical_key: canonicalKey,
      number: num,
      title: displayTitle,
      poster: poster,
      fanart: fanart,
      imageUrls: imageUrls,
      group: group,
      detail: detail,
      cloud: cloudLabel,
      subNumber: subNumber
    };
    const key: string = workIdentityKey(item);
    if (!seen.has(key)) {
      seen.add(key);
      out.push(item);
    }
  }
  return out;
}
function parseLibDetail(rawText: string, fallback: LibCreator, reqOffset: number): LibDetailResult {
  const obj: Record<string, Object> = jsonObj(rawText);
  const rawCreator: Object | undefined = obj['creator'];
  let creator: LibCreator = fallback;
  if (rawCreator !== undefined && rawCreator !== null && typeof rawCreator === 'object' && !Array.isArray(rawCreator)) {
    const parsed: LibCreator | undefined = parseLibCreatorObj(rawCreator as Record<string, Object>, fallback);
    if (parsed !== undefined) { creator = parsed; }
  }
  const rawCount: number = jsonArrayFromObj(obj, 'works').length;
  const works: CreatorWork[] = parseWorksFromObj(obj, creator.name);
  const hasTotal: boolean = obj['total'] !== undefined && obj['total'] !== null;
  const total: number = hasTotal ? Math.max(0, safeInt(obj['total'])) : 0;
  const offset: number = (obj['offset'] !== undefined && obj['offset'] !== null) ? Math.max(0, safeInt(obj['offset'])) : reqOffset;
  const limit: number = (obj['limit'] !== undefined && obj['limit'] !== null) ? Math.max(0, safeInt(obj['limit'])) : WORKS_PAGE_LIMIT;
  const hasMore: boolean = parseBoolFlag(obj['has_more']) && rawCount > 0;
  return {
    creator: creator,
    works: works,
    rawCount: rawCount,
    total: total,
    hasTotal: hasTotal,
    offset: offset,
    limit: limit,
    hasMore: hasMore
  };
}
function parseDiscover(rawText: string): DiscoverCreator[] {
  const list: Object[] = jsonArrayFromObj(jsonObj(rawText), 'items');
  const out: DiscoverCreator[] = [];
  for (let i: number = 0; i < list.length; i++) {
    const rawItem: Object = list[i];
    if (rawItem === undefined || rawItem === null || typeof rawItem !== 'object' || Array.isArray(rawItem)) { continue; }
    const it = rawItem as Record<string, Object>;
    if (safeInt(it['owned_count']) > 0) { continue; }
    const cname: string = cleanText(it['canonical_name']);
    const dname: string = cleanText(it['display_name']);
    const name: string = dname.length > 0 ? dname : cname;
    if (name.length === 0) { continue; }
    const rawPlatform: string = cleanText(it['platform']);
    const dispPlatform: string = cleanText(it['display_platform']);
    const platform: string = dispPlatform.length > 0 ? dispPlatform : rawPlatform;
    const dispBio: string = cleanText(it['display_bio']);
    const rawBio: string = cleanText(it['bio']);
    const bio: string = dispBio.length > 0 ? dispBio : rawBio;
    const trendBadge: string = cleanText(it['trend_badge']);
    const sourceKind: string = cleanText(it['source_kind']).toLowerCase();
    const styleTags: string[] = it['style_tags'] !== undefined ? strList(it['style_tags'], true) : strList(it['tags'], true);
    const kind: string = cleanText(it['kind']) || cleanText(it['creator_kind']);
    out.push({
      key: cname.length > 0 ? cname : name,
      canonical_name: cname.length > 0 ? cname : name,
      display_name: name,
      platform: platform,
      raw_platform: rawPlatform.length > 0 ? rawPlatform : platform,
      previews: collectDiscoverPreviews(it),
      aliases: strList(it['aliases'], true),
      handles: strList(it['handles'], true),
      kind: kind,
      subscribed: Boolean(it['subscribed']),
      owned_count: 0,
      trend_badge: trendBadge,
      source_kind: sourceKind,
      source_label: resolveDiscoverSourceLabel(it, trendBadge),
      bio: bio,
      style_tags: styleTags,
      signature_works: strList(it['signature_works'], true)
    });
  }
  return out;
}
function parseSniff(rawText: string): SniffItem[] {
  const list: Object[] = jsonArrayFromObj(jsonObj(rawText), 'items');
  const out: SniffItem[] = [];
  for (let i: number = 0; i < list.length; i++) {
    const it = list[i] as Record<string, Object>;
    if (it === undefined || it === null) { continue; }
    const title: string = cleanText(it['title']); const label: string = cleanText(it['label']);
    out.push({ uri: typeof it['uri'] === 'string' ? (it['uri'] as string).trim() : '', title: title.length > 0 ? title : (label.length > 0 ? label : '未命名资源'), label: label, size_text: cleanText(it['size_text']), source: cleanText(it['source']) });
  }
  return out;
}
function safeError(err: Object, fallback: string): string {
  if (err instanceof HttpError) {
    if (err.code === 401) { return '登录状态已失效，请重新登录后再试。'; }
    if (err.code === 403) { return '当前账号暂无该操作权限。'; }
    if (err.code === 404) { return '当前服务端暂未开启该接口。'; }
    if (err.code === 408 || err.code === 504) { return '请求超时，请稍后重试。'; }
    if (err.code === 429) { return '操作过于频繁，请稍后再试。'; }
    if (err.code >= 500) { return '服务暂时繁忙，请稍后重试。'; }
  }
  return fallback;
}

@Component
struct CreatorCollageStage {
  @Prop @Watch('onUrlsChange') urls: string[] = [];
  @Prop title: string = '';
  @Prop subline: string = '';
  @Prop badge: string = '';
  @Prop subBadge: string = '';
  @Prop tags: string[] = [];
  @Prop summary: string = '';
  @State private visible: string[] = [];
  private failed: string[] = [];
  private lastKey: string = '';

  aboutToAppear(): void { this.lastKey = this.urls.join('\n'); this.failed = []; this.recompute(); }
  private onUrlsChange(): void {
    const key: string = this.urls.join('\n');
    if (key !== this.lastKey) { this.lastKey = key; this.failed = []; this.recompute(); }
  }
  private recompute(): void {
    const out: string[] = [];
    for (let i: number = 0; i < this.urls.length && out.length < 3; i++) {
      const u: string = this.urls[i];
      if (u.length > 0 && this.failed.indexOf(u) < 0) { out.push(u); }
    }
    this.visible = out;
  }
  private markFailed(u: string): void {
    if (u.length === 0 || this.failed.indexOf(u) >= 0) { return; }
    this.failed.push(u);
    this.recompute();
  }

  @Builder
  TileImg(url: string) {
    Image(url).width('100%').height('100%').objectFit(ImageFit.Cover)
      .onComplete((ev) => { if (ev !== undefined && ev !== null && ev.loadingStatus === 1 && ev.width <= 0) { this.markFailed(url); } })
      .onError(() => { this.markFailed(url); })
  }

  build() {
    Stack({ alignContent: Alignment.BottomStart }) {
      if (this.visible.length >= 3) {
        Row({ space: 2 }) {
          Column() { this.TileImg(this.visible[0]) }.layoutWeight(7).height('100%').clip(true)
          Column({ space: 2 }) {
            Column() { this.TileImg(this.visible[1]) }.width('100%').layoutWeight(1).clip(true)
            Column() { this.TileImg(this.visible[2]) }.width('100%').layoutWeight(1).clip(true)
          }.layoutWeight(5).height('100%')
        }.width('100%').height('100%')
      } else if (this.visible.length === 2) {
        Row({ space: 2 }) {
          Column() { this.TileImg(this.visible[0]) }.layoutWeight(1).height('100%').clip(true)
          Column() { this.TileImg(this.visible[1]) }.layoutWeight(1).height('100%').clip(true)
        }.width('100%').height('100%')
      } else if (this.visible.length === 1) {
        this.TileImg(this.visible[0])
      } else {
        Column({ space: 6 }) {
          if (this.tags.length > 0) {
            Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Start, alignItems: ItemAlign.Center }) {
              ForEach(this.tags.slice(0, 3), (tag: string, idx: number) => {
                Text(tag)
                  .fontSize(10.5).fontColor(Theme.ACCENT_INK)
                  .padding({ left: 7, right: 7, top: 2.5, bottom: 2.5 })
                  .margin({ right: 5, bottom: 4 })
                  .backgroundColor(Theme.accentAlpha(0.16))
                  .border({ width: 0.6, color: Theme.inkAlpha(0.35) }).borderRadius(Theme.R_PILL)
                  .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                  .constraintSize({ maxWidth: '100%' })
              }, (tag: string, idx: number) => `st-${idx}-${tag}`)
            }.width('100%')
          }
          if (this.summary.length > 0) {
            Text(this.summary)
              .fontSize(11.5).fontColor(Theme.TEXT_DIM).lineHeight(16)
              .maxLines(this.tags.length > 0 ? 1 : 2).textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')
          } else if (this.tags.length === 0) {
            Text('暂无图片资料').fontSize(11.5).fontColor(Theme.TEXT_FAINT)
          }
        }.width('100%').height('100%').padding({ left: 12, right: 12, top: 38, bottom: 52 })
          .justifyContent(FlexAlign.Center).alignItems(HorizontalAlign.Start)
          .linearGradient({ angle: 135, colors: [[Theme.accentAlpha(0.18), 0.0], [Theme.CARD_HI, 0.72], [Theme.CARD, 1.0]] })
      }
      if (this.visible.length > 0) {
        Column().width('100%').height('100%').hitTestBehavior(HitTestMode.None).linearGradient({
          angle: 180, colors: [[Theme.alphaOf(Theme.BG, 0.0), 0.32], [Theme.alphaOf(Theme.BG, 0.52), 0.70], [Theme.alphaOf(Theme.BG, 0.90), 1.0]]
        })
      }
      if (this.badge.length > 0 || this.subBadge.length > 0) {
        Row({ space: 6 }) {
          if (this.badge.length > 0) {
            Text(this.badge).fontSize(10.5).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
              .padding({ left: 8, right: 8, top: 3, bottom: 3 }).backgroundColor(Theme.alphaOf(Theme.BG, 0.72))
              .border({ width: 0.6, color: Theme.STROKE_HI }).borderRadius(Theme.R_PILL)
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
              .constraintSize({ maxWidth: this.subBadge.length > 0 ? '64%' : '100%' })
          }
          if (this.subBadge.length > 0) {
            Text(this.subBadge).fontSize(10.5).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT_INK)
              .padding({ left: 8, right: 8, top: 3, bottom: 3 }).backgroundColor(Theme.accentAlpha(0.24))
              .border({ width: 0.6, color: Theme.inkAlpha(0.45) }).borderRadius(Theme.R_PILL)
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).flexShrink(0)
          }
        }.width('100%').height('100%').padding(10).alignItems(VerticalAlign.Top).hitTestBehavior(HitTestMode.None)
      }
      Column({ space: 2 }) {
        Text(this.title).fontSize(15).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        if (this.subline.length > 0) { Text(this.subline).fontSize(11).fontColor(Theme.TEXT_DIM).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }) }
      }.width('100%').padding({ left: 12, right: 12, bottom: 10 }).alignItems(HorizontalAlign.Start).hitTestBehavior(HitTestMode.None)
    }.width('100%').aspectRatio(1.6).backgroundColor(Theme.CARD_HI).clip(true)
  }
}

@Component
struct CreatorWorkRow {
  @Prop @Watch('onUrlsChange') imageUrls: string[] = [];
  @Prop title: string = '';
  @Prop groupLabel: string = '';
  @Prop cloudLabel: string = '';
  @Prop detailText: string = '';
  @Prop subNumber: string = '';
  @State private activeUrl: string = '';
  private failed: string[] = [];
  private lastKey: string = '';

  aboutToAppear(): void { this.lastKey = this.imageUrls.join('\n'); this.failed = []; this.recompute(); }
  private onUrlsChange(): void {
    const key: string = this.imageUrls.join('\n');
    if (key !== this.lastKey) { this.lastKey = key; this.failed = []; this.recompute(); }
  }
  private recompute(): void {
    for (let i: number = 0; i < this.imageUrls.length; i++) {
      const u: string = this.imageUrls[i];
      if (u.length > 0 && this.failed.indexOf(u) < 0) { this.activeUrl = u; return; }
    }
    this.activeUrl = '';
  }
  private markFailed(u: string): void {
    if (u.length === 0 || this.failed.indexOf(u) >= 0) { return; }
    this.failed.push(u);
    this.recompute();
  }
  private metaLine(): string {
    if (this.detailText.length > 0 && this.subNumber.length > 0) { return `${this.detailText} · ${this.subNumber}`; }
    if (this.detailText.length > 0) { return this.detailText; }
    return this.subNumber;
  }

  @Builder
  ThumbImg(url: string) {
    Image(url)
      .width(72).height(50).objectFit(ImageFit.Cover)
      .borderRadius(Theme.R_IMG).backgroundColor(Theme.CARD)
      .border({ width: 0.5, color: Theme.STROKE }).flexShrink(0)
      .onComplete((ev) => { if (ev !== undefined && ev !== null && ev.loadingStatus === 1 && ev.width <= 0) { this.markFailed(url); } })
      .onError(() => { this.markFailed(url); })
  }

  build() {
    Row({ space: 10 }) {
      if (this.activeUrl.length > 0) {
        this.ThumbImg(this.activeUrl)
      }
      Column({ space: 3 }) {
        Text(this.title)
          .fontSize(12.5).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
          .lineHeight(17).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
        if (this.groupLabel.length > 0 || this.cloudLabel.length > 0) {
          Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Start, alignItems: ItemAlign.Center }) {
            if (this.groupLabel.length > 0) {
              Text(this.groupLabel)
                .fontSize(10.5).fontColor(Theme.ACCENT_INK)
                .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                .margin({ right: 5, bottom: 2 })
                .backgroundColor(Theme.accentAlpha(0.14))
                .border({ width: 0.5, color: Theme.inkAlpha(0.32) }).borderRadius(Theme.R_PILL)
                .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                .constraintSize({ maxWidth: '100%' })
            }
            if (this.cloudLabel.length > 0) {
              Text(this.cloudLabel)
                .fontSize(10.5).fontColor(Theme.GOLD)
                .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                .margin({ right: 5, bottom: 2 })
                .backgroundColor(Theme.CARD)
                .border({ width: 0.5, color: Theme.STROKE_HI }).borderRadius(Theme.R_PILL)
                .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                .constraintSize({ maxWidth: '100%' })
            }
          }.width('100%')
        }
        if (this.metaLine().length > 0) {
          Text(this.metaLine())
            .fontSize(this.detailText.length > 0 ? 11 : 10.5)
            .fontColor(this.detailText.length > 0 ? Theme.TEXT_DIM : Theme.TEXT_FAINT)
            .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
        }
      }.alignItems(HorizontalAlign.Start).layoutWeight(1)
      Text('›').fontSize(16).fontColor(Theme.TEXT_DIM).flexShrink(0)
    }.width('100%').padding({ left: 10, right: 10, top: 8, bottom: 8 }).alignItems(VerticalAlign.Center)
      .backgroundColor(Theme.CARD_HI).borderRadius(Theme.R_IMG).border({ width: 0.5, color: Theme.STROKE })
  }
}

@Entry
@Component
struct CreatorsPage {
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserName') @Watch('onAccountChange') userName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') userRole: string = '';
  @StorageProp('averaIsAdmin') @Watch('onAccountChange') storageAdmin: boolean = false;
  @State activeTab: string = 'library';
  @State loggedOut: boolean = false;
  @State isAdmin: boolean = false;
  @State libItems: LibCreator[] = [];
  @State libLoading: boolean = false;
  @State libError: string = '';
  @State libLoaded: boolean = false;
  @State libTotal: number = 0;
  @State discTotal: number = 0;
  @State libOffset: number = 0;
  @State discOffset: number = 0;
  @State refreshed: number = 0;
  @State subscribedIds: number[] = [];
  @State expandedLibId: number = -1;
  @State expandedLibDetail: LibCreator | undefined = undefined;
  @State worksList: CreatorWork[] = [];
  @State worksLoading: boolean = false;
  @State worksLoadingMore: boolean = false;
  @State worksError: string = '';
  @State worksMoreError: string = '';
  @State worksTotal: number = 0;
  @State worksOffset: number = 0;
  @State worksHasMore: boolean = false;
  @State discItems: DiscoverCreator[] = [];
  @State subscribedDiscKeys: string[] = [];
  @State discLoading: boolean = false;
  @State discError: string = '';
  @State discLoaded: boolean = false;
  @State feedItems: Record<string, Object>[] = [];
  @State feedLoading: boolean = false;
  @State feedLoaded: boolean = false;
  @State feedTotal: number = 0;
  @State feedOffset: number = 0;
  @State feedScope: string = 'all';
  @State feedLength: string = 'all';
  @State expandedDiscKey: string = '';
  @State busyKey: string = '';
  @State sniffOpen: boolean = false;
  @State sniffTitle: string = '';
  @State sniffLoading: boolean = false;
  @State sniffError: string = '';
  @State sniffNote: string = '';
  @State sniffItems: SniffItem[] = [];
  @State clueBusyUris: string[] = [];
  @State clueDoneUris: string[] = [];
  @State feedbackText: string = '';

  private alive: boolean = true;
  private epoch: number = 0;
  private tabEpoch: number = 0;
  private libSeq: number = 0;
  private discSeq: number = 0;
  private feedSeq: number = 0;
  private worksSeq: number = 0;
  private sniffSeq: number = 0;
  private adminSeq: number = 0;
  private boundSession: AccountSession = Store.I.captureSession();

  aboutToAppear(): void { this.alive = true; this.resetForSession(); }
  onPageShow(): void { if (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession()) { this.resetForSession(); } }
  aboutToDisappear(): void { this.alive = false; this.epoch++; }
  private hasSession(): boolean { return Store.I.ready && Store.I.user.length > 0 && Store.I.token.trim().length > 0; }
  private onAccountChange(): void { if (this.alive && (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession())) { this.resetForSession(); } }
  private reqAlive(e: number, s: AccountSession): boolean { return this.alive && e === this.epoch && Store.I.isSessionCurrent(s) && this.hasSession(); }
  private worksReqAlive(e: number, t: number, s: AccountSession, creatorId: number, seq: number): boolean {
    return this.reqAlive(e, s) && t === this.tabEpoch && this.activeTab === 'library' && this.expandedLibId === creatorId && seq === this.worksSeq;
  }
  private resetWorksState(collapse: boolean): void {
    this.worksSeq++;
    if (collapse) { this.expandedLibId = -1; this.expandedLibDetail = undefined; }
    this.worksList = []; this.worksLoading = false; this.worksLoadingMore = false;
    this.worksError = ''; this.worksMoreError = '';
    this.worksTotal = 0; this.worksOffset = 0; this.worksHasMore = false;
  }

  private resetForSession(): void {
    this.epoch++; this.tabEpoch++; this.boundSession = Store.I.captureSession();
    this.libTotal = 0; this.discTotal = 0; this.libOffset = 0; this.discOffset = 0;
    this.isAdmin = false; this.libItems = []; this.libLoading = false; this.libError = ''; this.libLoaded = false;
    this.subscribedIds = []; this.resetWorksState(true);
    this.discItems = []; this.subscribedDiscKeys = []; this.discLoading = false; this.discError = ''; this.discLoaded = false;
    this.feedItems = []; this.feedLoading = false; this.feedLoaded = false; this.feedOffset = 0; this.feedTotal = 0; this.feedSeq++;
    this.closeSniff();
    this.expandedDiscKey = ''; this.busyKey = ''; this.feedbackText = '';
    if (!this.hasSession()) { this.loggedOut = true; return; }
    this.loggedOut = false;
    this.confirmAdmin();
    this.loadTab(this.activeTab);
  }
  private switchTab(next: string): void {
    if (this.activeTab === next) { return; }
    this.closeSniff();
    const pendingInitialWorks: boolean = this.worksLoading && this.worksList.length === 0;
    this.activeTab = next; this.tabEpoch++; this.feedbackText = '';
    this.libLoading = false; this.discLoading = false; this.worksLoading = false; this.worksLoadingMore = false;
    if (pendingInitialWorks) { this.resetWorksState(true); }
    if ((next === 'library' && !this.libLoaded) || (next === 'discover' && !this.discLoaded)
      || (next === 'feed' && !this.feedLoaded)) { this.loadTab(next); }
  }
  private closeSniff(): void {
    this.sniffSeq++; this.sniffOpen = false; this.sniffTitle = ''; this.sniffLoading = false;
    this.sniffError = ''; this.sniffNote = ''; this.sniffItems = []; this.clueBusyUris = []; this.clueDoneUris = [];
  }
  private async confirmAdmin(): Promise<void> {
    const e: number = this.epoch; const s: AccountSession = this.boundSession; const seq: number = ++this.adminSeq;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/auth/me`, Store.I.token);
      if (!this.reqAlive(e, s) || seq !== this.adminSeq) { return; }
      const obj: Record<string, Object> = jsonObj(raw);
      const role: string = typeof obj['role'] === 'string' ? (obj['role'] as string).trim().toLowerCase() : '';
      this.isAdmin = role === 'admin';
      if (this.isAdmin) { this.loadSubscriptions(); }
    } catch (_err) { if (this.reqAlive(e, s) && seq === this.adminSeq) { this.isAdmin = false; } }
  }
  private async loadSubscriptions(): Promise<void> {
    const e: number = this.epoch; const s: AccountSession = this.boundSession;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/creators/subscriptions`, Store.I.token);
      if (!this.reqAlive(e, s) || !this.isAdmin) { return; }
      const obj: Record<string, Object> = jsonObj(raw);
      const ids: number[] = [];
      if (Array.isArray(obj['creator_ids'])) {
        const arr: Object[] = obj['creator_ids'] as Object[];
        for (let i: number = 0; i < arr.length; i++) { const n: number = safeInt(arr[i]); if (n > 0 && ids.indexOf(n) < 0) { ids.push(n); } }
      }
      this.subscribedIds = ids;
    } catch (_err) {}
  }
  private async loadCnFeed(append: boolean = false): Promise<void> {
    if (!this.hasSession()) { return; }
    const e: number = this.epoch;
    const s: AccountSession = this.boundSession;
    const seq: number = ++this.feedSeq;
    this.feedLoading = true;
    const offset: number = append ? this.feedOffset : 0;
    try {
      const url: string = `${Store.I.user}/api/v1/creators/cn-feed?scope=${this.feedScope}&length=${this.feedLength}&sort=latest&limit=36&offset=${offset}`;
      const raw: string = await httpGet(url, Store.I.token);
      if (!this.reqAlive(e, s) || seq !== this.feedSeq) { return; }
      const obj: Record<string, Object> = jsonObj(raw);
      const arr: Object[] = Array.isArray(obj['items']) ? (obj['items'] as Object[]) : [];
      const parsed: Record<string, Object>[] = [];
      for (let i: number = 0; i < arr.length; i++) {
        if (arr[i] !== undefined && arr[i] !== null && typeof arr[i] === 'object') {
          parsed.push(arr[i] as Record<string, Object>);
        }
      }
      this.feedItems = append ? this.feedItems.concat(parsed) : parsed;
      this.feedOffset = offset + parsed.length;
      this.feedTotal = Math.max(this.feedOffset, safeInt(obj['total']));
      this.feedLoaded = true;
    } catch (_err) {
      if (this.reqAlive(e, s) && seq === this.feedSeq) {
        this.feedbackText = '加载国产/网黄动态流失败，请稍后重试';
      }
    } finally {
      if (this.reqAlive(e, s) && seq === this.feedSeq) {
        this.feedLoading = false;
      }
    }
  }

  private async loadTab(tab: string, append: boolean = false): Promise<void> {
    if (tab === 'feed') {
      await this.loadCnFeed(append);
      return;
    }
    if (!this.hasSession()) { return; }
    const e: number = this.epoch; const t: number = this.tabEpoch; const s: AccountSession = this.boundSession;
    const isLib: boolean = tab === 'library';
    const seq: number = isLib ? ++this.libSeq : ++this.discSeq;
    if (isLib) { this.libLoading = true; this.libError = ''; } else { this.discLoading = true; this.discError = ''; }
    const offset: number = append ? (isLib ? this.libOffset : this.discOffset) : 0;
    const path: string = (isLib ? '/api/v1/creators?owned_only=true&limit=48' : '/api/v1/creators/discover?scope=unowned&limit=36') + `&offset=${offset}`;
    try {
      const raw: string = await httpGet(`${Store.I.user}${path}`, Store.I.token);
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== (isLib ? this.libSeq : this.discSeq)) { return; }
      const payload: Record<string, Object> = jsonObj(raw);
      const count: number = Array.isArray(payload['items']) ? (payload['items'] as Object[]).length : 0;
      const total: number = count === 0 ? offset : Math.max(offset + count, safeInt(payload['total']));
      if (!append) { this.refreshed++; }
      this.feedbackText = '';
      if (isLib) {
        const page: LibCreator[] = parseLibCreators(raw);
        const listed: Set<number> = new Set(this.libItems.map((c: LibCreator) => c.id));
        this.libItems = append ? this.libItems.concat(page.filter((c: LibCreator) => !listed.has(c.id))) : page;
        if (!append && this.expandedLibId > 0) {
          const stillExists: boolean = page.some((c: LibCreator) => c.id === this.expandedLibId);
          if (!stillExists) {
            this.resetWorksState(true);
          } else {
            this.expandedLibDetail = undefined;
          }
        }
        this.libTotal = total; this.libOffset = offset + count; this.libLoaded = true;
      } else {
        const page: DiscoverCreator[] = parseDiscover(raw);
        const listed: Set<string> = new Set(this.discItems.map((c: DiscoverCreator) => c.key));
        this.discItems = append ? this.discItems.concat(page.filter((c: DiscoverCreator) => !listed.has(c.key))) : page;
        if (!append && this.expandedDiscKey.length > 0) {
          const stillExists: boolean = page.some((c: DiscoverCreator) => c.key === this.expandedDiscKey);
          if (!stillExists) { this.expandedDiscKey = ''; }
        }
        const subs: string[] = append ? this.subscribedDiscKeys.slice() : [];
        for (let i: number = 0; i < page.length; i++) {
          if (page[i].subscribed && subs.indexOf(page[i].key) < 0) { subs.push(page[i].key); }
        }
        this.subscribedDiscKeys = subs;
        this.discTotal = total; this.discOffset = offset + count; this.discLoaded = true;
      }
    } catch (err) {
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== (isLib ? this.libSeq : this.discSeq)) { return; }
      const msg: string = safeError(err as Object, isLib ? '片库创作者加载失败，请稍后重试。' : '未收录创作者加载失败，请稍后重试。');
      if (isLib) { this.libError = msg; if (this.libItems.length > 0) { this.feedbackText = msg; } }
      else { this.discError = msg; if (this.discItems.length > 0) { this.feedbackText = msg; } }
    } finally {
      if (this.reqAlive(e, s) && t === this.tabEpoch && seq === (isLib ? this.libSeq : this.discSeq)) {
        if (isLib) { this.libLoading = false; } else { this.discLoading = false; }
      }
    }
  }
  private async toggleLibExpand(item: LibCreator): Promise<void> {
    if (this.expandedLibId === item.id) {
      this.resetWorksState(true); return;
    }
    this.resetWorksState(false);
    this.expandedLibId = item.id; this.expandedLibDetail = undefined;
    await this.fetchCreatorWorks(item, false);
  }
  private async fetchCreatorWorks(item: LibCreator, append: boolean): Promise<void> {
    if (!this.hasSession()) { return; }
    if (append) {
      if (this.expandedLibId !== item.id || this.worksLoading || this.worksLoadingMore || !this.worksHasMore) { return; }
    } else if (this.expandedLibId !== item.id || this.worksLoading) {
      return;
    }
    const e: number = this.epoch;
    const t: number = this.tabEpoch;
    const s: AccountSession = this.boundSession;
    const creatorId: number = item.id;
    const seq: number = ++this.worksSeq;
    const offset: number = append ? this.worksOffset : 0;
    if (append) {
      this.worksLoadingMore = true;
      this.worksMoreError = '';
    } else {
      this.worksLoading = true;
      this.worksError = '';
      this.worksMoreError = '';
    }
    try {
      const url: string = `${Store.I.user}/api/v1/creators/${creatorId}?owned_only=true&limit=${WORKS_PAGE_LIMIT}&offset=${offset}`;
      const raw: string = await httpGet(url, Store.I.token);
      if (!this.worksReqAlive(e, t, s, creatorId, seq)) { return; }
      const fallbackCreator: LibCreator = append ? this.activeLibProfile(item) : item;
      const detail: LibDetailResult = parseLibDetail(raw, fallbackCreator, offset);
      this.expandedLibDetail = detail.creator;
      if (append) {
        const seen: Set<string> = new Set<string>();
        for (let i: number = 0; i < this.worksList.length; i++) {
          seen.add(workIdentityKey(this.worksList[i]));
        }
        const added: CreatorWork[] = [];
        for (let i: number = 0; i < detail.works.length; i++) {
          const k: string = workIdentityKey(detail.works[i]);
          if (!seen.has(k)) {
            seen.add(k);
            added.push(detail.works[i]);
          }
        }
        if (added.length > 0) {
          this.worksList = this.worksList.concat(added);
        }
      } else {
        this.worksList = detail.works;
      }
      const nextOffset: number = detail.offset + detail.rawCount;
      this.worksOffset = nextOffset;
      this.worksTotal = detail.hasTotal ? Math.max(this.worksList.length, detail.total) : this.worksList.length;
      this.worksHasMore = detail.hasMore && (!append || nextOffset > offset);
    } catch (err) {
      if (!this.worksReqAlive(e, t, s, creatorId, seq)) { return; }
      const msg: string = safeError(err as Object, append ? '加载更多作品失败，请稍后重试。' : '作品列表加载失败，请稍后重试。');
      if (append) {
        this.worksMoreError = msg;
      } else {
        this.worksError = msg;
      }
    } finally {
      if (this.worksReqAlive(e, t, s, creatorId, seq)) {
        if (append) { this.worksLoadingMore = false; } else { this.worksLoading = false; }
      }
    }
  }
  private openWork(work: CreatorWork): void {
    if (work.id <= 0) { return; }
    const params: DetailParams = { id: work.id };
    router.pushUrl({ url: 'pages/DetailPage', params: params });
  }
  private isLibSub(id: number): boolean { return this.isAdmin && this.subscribedIds.indexOf(id) >= 0; }
  private isDiscSub(key: string): boolean { return this.isAdmin && this.subscribedDiscKeys.indexOf(key) >= 0; }
  private async postSub(key: string, path: string, bodyJson: string, nextSub: boolean, label: string, apply: (ok: boolean) => void): Promise<void> {
    if (!this.isAdmin || !this.hasSession() || this.busyKey.length > 0) { return; }
    const e: number = this.epoch; const s: AccountSession = this.boundSession;
    this.busyKey = key;
    try {
      const raw: string = await httpPost(`${Store.I.user}${path}`, Store.I.token, bodyJson);
      if (!this.reqAlive(e, s)) { return; }
      const obj: Record<string, Object> = jsonObj(raw);
      const okSub: boolean = obj['subscribed'] !== undefined ? Boolean(obj['subscribed']) : nextSub;
      apply(okSub);
      this.feedbackText = okSub ? `已追更「${label}」` : `已取消追更「${label}」`;
    } catch (err) {
      if (this.reqAlive(e, s)) { this.feedbackText = safeError(err as Object, '追更操作失败，请稍后重试。'); }
    } finally { if (this.reqAlive(e, s) && this.busyKey === key) { this.busyKey = ''; } }
  }
  private async runSniff(title: string, path: string, bodyJson: string): Promise<void> {
    if (!this.isAdmin || !this.hasSession()) { return; }
    const e: number = this.epoch; const t: number = this.tabEpoch; const s: AccountSession = this.boundSession; const seq: number = ++this.sniffSeq;
    this.sniffOpen = true; this.sniffTitle = title; this.sniffLoading = true;
    this.sniffError = ''; this.sniffNote = ''; this.sniffItems = []; this.clueBusyUris = []; this.clueDoneUris = [];
    try {
      const raw: string = await httpPost(`${Store.I.user}${path}`, Store.I.token, bodyJson, 45000);
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.sniffSeq) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      this.sniffItems = parseSniff(raw);
      this.sniffNote = cleanText(obj['note'] ?? obj['message']);
    } catch (err) {
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.sniffSeq) { return; }
      this.sniffError = safeError(err as Object, '嗅探请求失败，请稍后重试。');
    } finally { if (this.reqAlive(e, s) && t === this.tabEpoch && seq === this.sniffSeq) { this.sniffLoading = false; } }
  }
  private async keepClue(item: SniffItem): Promise<void> {
    if (!this.isAdmin || item.uri.length === 0 || this.clueBusyUris.indexOf(item.uri) >= 0 || this.clueDoneUris.indexOf(item.uri) >= 0) { return; }
    const e: number = this.epoch; const s: AccountSession = this.boundSession; const seq: number = this.sniffSeq;
    this.clueBusyUris = this.clueBusyUris.concat([item.uri]);
    try {
      const body: ClueBody = { title: item.title, uri: item.uri };
      const raw: string = await httpPost(`${Store.I.user}/api/v1/pool/clues`, Store.I.token, JSON.stringify(body));
      if (!this.reqAlive(e, s) || seq !== this.sniffSeq) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const msg: string = cleanText(obj['message']);
      this.clueDoneUris = this.clueDoneUris.concat([item.uri]);
      this.feedbackText = msg.length > 0 ? msg : '已保留线索';
    } catch (err) {
      if (this.reqAlive(e, s) && seq === this.sniffSeq) { this.feedbackText = safeError(err as Object, '保留线索失败，请稍后重试。'); }
    } finally { if (this.reqAlive(e, s) && seq === this.sniffSeq) { this.clueBusyUris = this.clueBusyUris.filter((u: string) => u !== item.uri); } }
  }
  private activeLibProfile(item: LibCreator): LibCreator {
    if (this.expandedLibDetail !== undefined && this.expandedLibDetail.id === item.id) { return this.expandedLibDetail; }
    return item;
  }
  private stageSummary(bio: string, signatureWorks: string[], aliases: string[]): string {
    if (bio.length > 0) { return bio; }
    if (signatureWorks.length > 0) { return `代表作：${signatureWorks.slice(0, 2).join(' / ')}`; }
    if (aliases.length > 0) { return `别名：${aliases.slice(0, 2).join(' / ')}`; }
    return '';
  }
  private libSubline(item: LibCreator): string {
    const parts: string[] = [];
    if (item.platform.length > 0) { parts.push(item.platform); }
    if (item.signature_works.length > 0) {
      parts.push(item.signature_works[0]);
    } else if (item.style_tags.length > 0) {
      parts.push(item.style_tags.slice(0, 2).join(' · '));
    }
    return parts.join(' · ');
  }
  private discSubline(item: DiscoverCreator): string {
    const parts: string[] = [];
    if (item.platform.length > 0) { parts.push(item.platform); }
    if (item.handles.length > 0) {
      parts.push(item.handles[0]);
    } else if (item.signature_works.length > 0) {
      parts.push(item.signature_works[0]);
    } else if (item.style_tags.length > 0) {
      parts.push(item.style_tags.slice(0, 2).join(' · '));
    }
    return parts.join(' · ');
  }
  private libProfileView(item: LibCreator): CreatorProfileView {
    return {
      name: item.name,
      canonicalName: '',
      statusLabel: '',
      sourceLabel: item.profile_label,
      platform: item.platform,
      kind: item.creator_kind,
      styleTags: item.style_tags,
      signatureWorks: item.signature_works,
      aliases: item.aliases,
      handles: item.handles,
      bio: item.bio
    };
  }
  private discProfileView(item: DiscoverCreator): CreatorProfileView {
    return {
      name: item.display_name,
      canonicalName: item.canonical_name,
      statusLabel: '未收录',
      sourceLabel: item.source_label,
      platform: item.platform,
      kind: item.kind,
      styleTags: item.style_tags,
      signatureWorks: item.signature_works,
      aliases: item.aliases,
      handles: item.handles,
      bio: item.bio
    };
  }
  private hasProfileContent(info: CreatorProfileView): boolean {
    return info.statusLabel.length > 0
      || info.sourceLabel.length > 0
      || info.platform.length > 0
      || info.kind.length > 0
      || info.styleTags.length > 0
      || info.signatureWorks.length > 0
      || info.aliases.length > 0
      || info.handles.length > 0
      || info.bio.length > 0
      || (info.canonicalName.length > 0 && info.canonicalName !== info.name)
      || info.name.length > 14;
  }
  private hasProfileDetails(info: CreatorProfileView): boolean {
    return info.platform.length > 0
      || info.kind.length > 0
      || info.styleTags.length > 0
      || info.signatureWorks.length > 0
      || info.aliases.length > 0
      || info.handles.length > 0
      || info.bio.length > 0
      || (info.canonicalName.length > 0 && info.canonicalName !== info.name);
  }
  private subtitleText(): string {
    if (this.activeTab === 'library') { return this.libLoaded ? `片库 ${this.libTotal} 位` : '片库创作者与作品'; }
    return this.discLoaded ? `未收录 ${this.discTotal} 位` : '未收录创作者资料';
  }
  private worksHeaderText(): string {
    if (this.worksList.length === 0) { return '片库作品'; }
    if (this.worksHasMore && this.worksTotal > this.worksList.length) {
      return `片库作品 (${this.worksList.length}/${this.worksTotal})`;
    }
    return `片库作品 (${this.worksList.length})`;
  }

  @Builder
  More(tab: string, busy: boolean) {
    Text(busy ? '加载中…' : '加载更多')
      .fontSize(13).fontColor(Theme.ACCENT_INK).width('100%').height(44).textAlign(TextAlign.Center)
      .onClick(() => { if (!busy) { this.loadTab(tab, true); } })
  }

  @Builder
  StateBox(msg: string, sub: string, isErr: boolean, tab: string) {
    Column({ space: 8 }) {
      Text(msg).fontSize(13.5).fontWeight(FontWeight.Medium).fontColor(isErr ? Theme.DANGER : Theme.TEXT).textAlign(TextAlign.Center)
      if (sub.length > 0) { Text(sub).fontSize(12).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center).lineHeight(18) }
      if (isErr) {
        Text('重试').fontSize(13).fontColor(Theme.ON_ACCENT).padding({ left: 18, right: 18, top: 8, bottom: 8 })
          .borderRadius(Theme.R_PILL).linearGradient(Theme.ctaGradient()).onClick(() => { this.loadTab(tab); })
      }
    }.width('100%').layoutWeight(1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD }).justifyContent(FlexAlign.Center)
  }

  @Builder
  ProfileBlock(info: CreatorProfileView, showEmptyFallback: boolean) {
    Column({ space: 6 }) {
      if (info.statusLabel.length > 0 || info.sourceLabel.length > 0 || info.platform.length > 0 || info.kind.length > 0) {
        Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Start, alignItems: ItemAlign.Center }) {
          if (info.statusLabel.length > 0) {
            Text(info.statusLabel).fontSize(11).fontWeight(FontWeight.Medium).fontColor(Theme.GOLD)
              .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 }).margin({ right: 6, bottom: 4 })
              .backgroundColor(Theme.CARD_HI).border({ width: 0.6, color: Theme.STROKE_HI }).borderRadius(Theme.R_PILL)
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: '100%' })
          }
          if (info.sourceLabel.length > 0) {
            Text(`资料出处：${info.sourceLabel}`).fontSize(11).fontColor(Theme.TEXT_DIM)
              .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 }).margin({ right: 6, bottom: 4 })
              .backgroundColor(Theme.CARD_HI).border({ width: 0.6, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: '100%' })
          }
          if (info.platform.length > 0) {
            Text(info.platform).fontSize(11.5).fontColor(Theme.TEXT_DIM).margin({ right: 6, bottom: 4 })
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: '100%' })
          }
          if (info.kind.length > 0 && info.kind !== info.platform) {
            Text(info.kind).fontSize(11.5).fontColor(Theme.TEXT_FAINT).margin({ right: 6, bottom: 4 })
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: '100%' })
          }
        }.width('100%')
      }
      if (info.name.length > 14) {
        Text(info.name).fontSize(12.5).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT).width('100%').lineHeight(18)
      }
      if (info.canonicalName.length > 0 && info.canonicalName !== info.name) {
        Text(`规范名：${info.canonicalName}`).fontSize(11.5).fontColor(Theme.TEXT_DIM).width('100%').lineHeight(17)
      }
      if (info.styleTags.length > 0) {
        Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Start, alignItems: ItemAlign.Center }) {
          ForEach(info.styleTags, (tag: string, idx: number) => {
            Text(tag).fontSize(11).fontColor(Theme.ACCENT_INK)
              .padding({ left: 8, right: 8, top: 3, bottom: 3 }).margin({ right: 6, bottom: 4 })
              .backgroundColor(Theme.accentAlpha(0.14)).border({ width: 0.6, color: Theme.inkAlpha(0.35) }).borderRadius(Theme.R_PILL)
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: '100%' })
          }, (tag: string, idx: number) => `tag-${idx}-${tag}`)
        }.width('100%')
      }
      if (info.bio.length > 0) {
        Text(info.bio).fontSize(12).fontColor(Theme.TEXT_DIM).width('100%').lineHeight(18)
      }
      if (info.signatureWorks.length > 0) {
        Column({ space: 3 }) {
          Text('代表作（资料）').fontSize(11).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT_FAINT)
          Text(info.signatureWorks.join(' / ')).fontSize(12).fontColor(Theme.TEXT_DIM).width('100%').lineHeight(18)
        }.width('100%').alignItems(HorizontalAlign.Start)
      }
      if (info.aliases.length > 0) {
        Text(`别名：${info.aliases.join(' / ')}`).fontSize(11.5).fontColor(Theme.TEXT_FAINT).width('100%').lineHeight(17)
      }
      if (info.handles.length > 0) {
        Text(`账号：${info.handles.join(' · ')}`).fontSize(11.5).fontColor(Theme.TEXT_FAINT).width('100%').lineHeight(17)
      }
      if (showEmptyFallback && !this.hasProfileDetails(info)) {
        Text('暂无更多文字资料').fontSize(12).fontColor(Theme.TEXT_FAINT)
      }
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  @Builder
  LibCard(item: LibCreator) {
    Column() {
      CreatorCollageStage({
        urls: item.previews,
        title: item.name,
        subline: this.libSubline(item),
        badge: `${item.item_count} 部`,
        subBadge: this.isLibSub(item.id) ? '追更中' : '',
        tags: item.style_tags,
        summary: this.stageSummary(item.bio, item.signature_works, item.aliases)
      }).onClick(() => { this.toggleLibExpand(item); })
      Row({ space: 8 }) {
        Text(this.expandedLibId === item.id ? '收起作品 ▴' : '查看作品 ▾')
          .fontSize(12).fontColor(Theme.ACCENT_INK).padding({ top: 4, bottom: 4 }).maxLines(1)
          .onClick(() => { this.toggleLibExpand(item); })
        if (item.item_count > 0) {
          Text('刷短片')
            .fontSize(11.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ON_ACCENT)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.ACCENT)
            .borderRadius(Theme.R_PILL)
            .maxLines(1)
            .onClick(() => {
              router.pushUrl({
                url: 'pages/ShortsPage',
                params: { mode: 'cn_clips', creatorId: item.id, creatorName: item.name }
              });
            })
        }
        Blank()
        if (this.isAdmin) {
          if (['cn_studio', 'western_star', 'western_performer', '3d_artist', 'comic_creator', 'fc2_seller'].indexOf(item.creator_kind) >= 0) {
          Text('嗅探').fontSize(11.5).fontColor(Theme.TEXT).padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD_HI).border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
            .onClick(() => { const b: SniffLibBody = { limit: 20 }; this.runSniff(item.name, `/api/v1/creators/${item.id}/sniff`, JSON.stringify(b)); })
          }
          Text(this.isLibSub(item.id) ? '已追更' : '追更').fontSize(11.5).fontColor(this.isLibSub(item.id) ? Theme.ACCENT_INK : Theme.TEXT)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 }).backgroundColor(this.isLibSub(item.id) ? Theme.accentAlpha(0.20) : Theme.CARD_HI)
            .border({ width: 0.75, color: this.isLibSub(item.id) ? Theme.inkAlpha(0.48) : Theme.STROKE }).borderRadius(Theme.R_PILL)
            .maxLines(1).opacity(this.busyKey === `ls-${item.id}` ? 0.5 : 1)
            .onClick(() => {
              const nextSub: boolean = !this.isLibSub(item.id);
              const b: SubLibBody = { subscribed: nextSub };
              this.postSub(`ls-${item.id}`, `/api/v1/creators/${item.id}/subscribe`, JSON.stringify(b), nextSub, item.name, (ok: boolean) => {
                const next: number[] = this.subscribedIds.filter((v: number) => v !== item.id);
                if (ok) { next.push(item.id); }
                this.subscribedIds = next;
              });
            })
        }
      }.width('100%').padding({ left: 12, right: 12, top: 10, bottom: 10 }).alignItems(VerticalAlign.Center)
      if (this.expandedLibId === item.id) {
        Column({ space: 8 }) {
          Divider().color(Theme.STROKE).strokeWidth(0.5)
          if (this.hasProfileContent(this.libProfileView(this.activeLibProfile(item)))) {
            this.ProfileBlock(this.libProfileView(this.activeLibProfile(item)), false)
            Divider().color(Theme.STROKE).strokeWidth(0.5)
          }
          Text(this.worksHeaderText())
            .fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT_DIM)
          if (this.worksLoading && this.worksList.length === 0) { Text('正在加载作品…').fontSize(12).fontColor(Theme.TEXT_FAINT) }
          else if (this.worksError.length > 0 && this.worksList.length === 0) {
            Row({ space: 8 }) {
              Text(this.worksError).fontSize(12).fontColor(Theme.DANGER).layoutWeight(1)
              Text('重试').fontSize(11.5).fontColor(Theme.ACCENT_INK)
                .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                .backgroundColor(Theme.accentAlpha(0.16))
                .border({ width: 0.6, color: Theme.inkAlpha(0.38) }).borderRadius(Theme.R_PILL)
                .onClick(() => { this.fetchCreatorWorks(item, false); })
            }.width('100%').alignItems(VerticalAlign.Center)
          }
          else if (this.worksList.length === 0) { Text('名下暂无可见作品').fontSize(12).fontColor(Theme.TEXT_FAINT) }
          else {
            ForEach(this.worksList, (w: CreatorWork, idx: number) => {
              CreatorWorkRow({
                imageUrls: w.imageUrls,
                title: w.title,
                groupLabel: w.group,
                cloudLabel: w.cloud,
                detailText: w.detail,
                subNumber: w.subNumber
              }).onClick(() => { this.openWork(w); })
            }, (w: CreatorWork, idx: number) => w.id > 0 ? `w-${this.expandedLibId}-id-${w.id}` : `w-${this.expandedLibId}-i-${idx}-${w.canonical_key}`)
            if (this.worksMoreError.length > 0) {
              Text(this.worksMoreError).fontSize(11.5).fontColor(Theme.DANGER).width('100%')
            }
            if (this.worksHasMore) {
              Text(this.worksLoadingMore ? '加载中…' : (this.worksMoreError.length > 0 ? '重试加载更多' : '加载更多'))
                .fontSize(12.5).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT_INK)
                .width('100%').padding({ top: 9, bottom: 9 }).textAlign(TextAlign.Center)
                .backgroundColor(Theme.accentAlpha(0.14))
                .border({ width: 0.6, color: Theme.inkAlpha(0.36) }).borderRadius(Theme.R_IMG)
                .opacity(this.worksLoadingMore ? 0.6 : 1)
                .onClick(() => {
                  if (!this.worksLoadingMore && !this.worksLoading) {
                    this.fetchCreatorWorks(item, true);
                  }
                })
            }
          }
        }.width('100%').padding({ left: 12, right: 12, bottom: 12 }).alignItems(HorizontalAlign.Start)
      }
    }.width('100%').backgroundColor(Theme.CARD).borderRadius(Theme.R_CARD).border({ width: 0.75, color: Theme.STROKE }).clip(true)
  }

  @Builder
  DiscoverCard(item: DiscoverCreator) {
    Column() {
      CreatorCollageStage({
        urls: item.previews,
        title: item.display_name,
        subline: this.discSubline(item),
        badge: item.source_label,
        subBadge: this.isDiscSub(item.key) ? '追更中' : '未收录',
        tags: item.style_tags,
        summary: this.stageSummary(item.bio, item.signature_works, item.aliases)
      }).onClick(() => { this.expandedDiscKey = this.expandedDiscKey === item.key ? '' : item.key; })
      Row({ space: 8 }) {
        Text(this.expandedDiscKey === item.key ? '收起资料 ▴' : '查看资料 ▾')
          .fontSize(12).fontColor(Theme.ACCENT_INK).padding({ top: 4, bottom: 4 }).maxLines(1)
          .onClick(() => { this.expandedDiscKey = this.expandedDiscKey === item.key ? '' : item.key; })
        Blank()
        if (this.isAdmin) {
          if (item.kind === 'cn_studio') {
          Text('嗅探').fontSize(11.5).fontColor(Theme.TEXT).padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD_HI).border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
            .onClick(() => { const b: SniffDiscBody = { name: item.canonical_name, limit: 20 }; this.runSniff(item.display_name, '/api/v1/creators/discover/sniff', JSON.stringify(b)); })
          }
          Text(this.isDiscSub(item.key) ? '已追更' : '追更').fontSize(11.5).fontColor(this.isDiscSub(item.key) ? Theme.ACCENT_INK : Theme.TEXT)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 }).backgroundColor(this.isDiscSub(item.key) ? Theme.accentAlpha(0.20) : Theme.CARD_HI)
            .border({ width: 0.75, color: this.isDiscSub(item.key) ? Theme.inkAlpha(0.48) : Theme.STROKE }).borderRadius(Theme.R_PILL)
            .maxLines(1).opacity(this.busyKey === `ds-${item.key}` ? 0.5 : 1)
            .onClick(() => {
              const nextSub: boolean = !this.isDiscSub(item.key);
              const b: SubDiscBody = { canonical_name: item.canonical_name, display_name: item.display_name, kind: item.kind, platform: item.raw_platform, subscribed: nextSub };
              this.postSub(`ds-${item.key}`, '/api/v1/creators/discover/subscribe', JSON.stringify(b), nextSub, item.display_name, (ok: boolean) => {
                const next: string[] = this.subscribedDiscKeys.filter((k: string) => k !== item.key);
                if (ok) { next.push(item.key); }
                this.subscribedDiscKeys = next;
              });
            })
        }
      }.width('100%').padding({ left: 12, right: 12, top: 10, bottom: 10 }).alignItems(VerticalAlign.Center)
      if (this.expandedDiscKey === item.key) {
        Column({ space: 8 }) {
          Divider().color(Theme.STROKE).strokeWidth(0.5)
          this.ProfileBlock(this.discProfileView(item), true)
        }.width('100%').padding({ left: 12, right: 12, bottom: 12 }).alignItems(HorizontalAlign.Start)
      }
    }.width('100%').backgroundColor(Theme.CARD).borderRadius(Theme.R_CARD).border({ width: 0.75, color: Theme.STROKE }).clip(true)
  }

  @Builder
  SniffOverlay() {
    Column() {
      Column({ space: 10 }) {
        Row() {
          Text(`资源嗅探 · ${this.sniffTitle}`).fontSize(15).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
            .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
          Text('关闭').fontSize(12).fontColor(Theme.TEXT_DIM).padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD_HI).borderRadius(Theme.R_PILL).border({ width: 0.6, color: Theme.STROKE }).onClick(() => { this.closeSniff(); })
        }.width('100%')
        if (this.sniffLoading) { Text('正在跨源嗅探资源…').fontSize(12.5).fontColor(Theme.TEXT_DIM).padding({ top: 18, bottom: 18 }) }
        else if (this.sniffError.length > 0) { Text(this.sniffError).fontSize(12.5).fontColor(Theme.DANGER).padding({ top: 8, bottom: 8 }) }
        else if (this.sniffItems.length === 0) { Text(this.sniffNote.length > 0 ? this.sniffNote : '暂未嗅探到可用资源线索').fontSize(12.5).fontColor(Theme.TEXT_DIM).padding({ top: 14, bottom: 14 }) }
        else {
          Scroll() {
            Column({ space: 8 }) {
              ForEach(this.sniffItems, (si: SniffItem, idx: number) => {
                Row({ space: 8 }) {
                  Column({ space: 3 }) {
                    Text(si.title).fontSize(12.5).fontColor(Theme.TEXT).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
                    Text(`${si.source.length > 0 ? si.source : '公开源'}${si.size_text.length > 0 ? ` · ${si.size_text}` : ''}`)
                      .fontSize(11).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                  }.alignItems(HorizontalAlign.Start).layoutWeight(1)
                  if (si.uri.length > 0) {
                    Text(this.clueDoneUris.indexOf(si.uri) >= 0 ? '已留存' : (this.clueBusyUris.indexOf(si.uri) >= 0 ? '保存中…' : '留存线索'))
                      .fontSize(11.5).fontColor(this.clueDoneUris.indexOf(si.uri) >= 0 ? Theme.TEXT_DIM : Theme.ACCENT_INK)
                      .padding({ left: 10, right: 10, top: 6, bottom: 6 }).backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.42) }).borderRadius(Theme.R_PILL).onClick(() => { this.keepClue(si); })
                  }
                }.width('100%').padding(10).backgroundColor(Theme.CARD_HI).borderRadius(Theme.R_IMG).border({ width: 0.5, color: Theme.STROKE })
              }, (si: SniffItem, idx: number) => `sn-${idx}-${si.title}`)
            }
          }.constraintSize({ maxHeight: 360 })
        }
      }.width('100%').padding(14).backgroundColor(Theme.BG_RAISED).borderRadius(Theme.R_CARD).border({ width: 0.75, color: Theme.STROKE_HI })
    }.width('100%').height('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD }).justifyContent(FlexAlign.Center).backgroundColor(Theme.alphaOf(Theme.BG, 0.78))
  }

  @Builder
  TabPill(label: string, tab: string) {
    Text(label).fontSize(13).fontWeight(this.activeTab === tab ? FontWeight.Bold : FontWeight.Medium)
      .fontColor(this.activeTab === tab ? Theme.ACCENT_INK : Theme.TEXT_DIM).padding({ left: 16, right: 16, top: 7, bottom: 7 })
      .backgroundColor(this.activeTab === tab ? Theme.accentAlpha(0.22) : Theme.CARD)
      .border({ width: 0.75, color: this.activeTab === tab ? Theme.inkAlpha(0.48) : Theme.STROKE })
      .borderRadius(Theme.R_PILL).maxLines(1).onClick(() => { this.switchTab(tab); })
  }

  build() {
    Stack() {
      Column() {
        Row({ space: 10 }) {
          Row() { Text('‹').fontSize(22).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT) }
            .width(36).height(36).borderRadius(18).justifyContent(FlexAlign.Center)
            .backgroundColor(Theme.CARD).border({ width: 0.75, color: Theme.STROKE }).onClick(() => { router.back(); })
          Column({ space: 2 }) {
            Text('国产/网黄').fontSize(Theme.T_TITLE).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT).maxLines(1)
            Text(this.subtitleText()).fontSize(Theme.T_META).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          }.alignItems(HorizontalAlign.Start).layoutWeight(1)
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: this.topInset + 8, bottom: 8 })
        Row({ space: 8 }) {
          this.TabPill('片库', 'library')
          this.TabPill('最新片源', 'feed')
          this.TabPill('未收录', 'discover')
          Blank()
          Text('刷新').fontSize(12).fontColor(Theme.TEXT_DIM).padding({ left: 10, right: 10, top: 6, bottom: 6 })
            .backgroundColor(Theme.CARD).border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL).maxLines(1)
            .onClick(() => { this.loadTab(this.activeTab); })
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 10 }).alignItems(VerticalAlign.Center)
        if (this.feedbackText.length > 0) {
          Row({ space: 8 }) {
            Text(this.feedbackText).fontSize(12).fontColor(Theme.ACCENT_INK).layoutWeight(1)
            Text('✕').fontSize(12).fontColor(Theme.TEXT_FAINT).onClick(() => { this.feedbackText = ''; })
          }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
        }
        if (this.loggedOut) {
          this.StateBox('请先登录账号', '登录或切换有效账号后将自动读取国产/网黄列表。', false, 'library')
        } else if (this.activeTab === 'library') {
          if (this.libLoading && this.libItems.length === 0) { this.StateBox('正在加载片库博主…', '', false, 'library') }
          else if (this.libError.length > 0 && this.libItems.length === 0) { this.StateBox(this.libError, '', true, 'library') }
          else if (this.libItems.length === 0) { this.StateBox('片库暂无国产/网黄', '当前账号可见片源中暂无关联博主，可切换至「未收录」浏览热门资料。', false, 'library') }
          else {
            List({ space: 12 }) {
              ForEach(this.libItems, (item: LibCreator) => { ListItem() { this.LibCard(item) } }, (item: LibCreator) => `lib-${item.id}-${this.refreshed}`)
              if (this.libOffset < this.libTotal) { ListItem() { this.More('library', this.libLoading) } }
            }.width('100%').layoutWeight(1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() }).scrollBar(BarState.Off)
          }
        } else if (this.activeTab === 'feed') {
          Column({ space: 8 }) {
            Row({ space: 6 }) {
              ForEach(['all', 'unassigned', 'assigned'], (sc: string) => {
                Text(sc === 'all' ? '全部' : (sc === 'unassigned' ? '待归属' : '已归属'))
                  .fontSize(11.5)
                  .fontColor(this.feedScope === sc ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                  .backgroundColor(this.feedScope === sc ? Theme.ACCENT : Theme.CARD)
                  .borderRadius(10)
                  .onClick(() => {
                    if (this.feedScope !== sc) {
                      this.feedScope = sc;
                      this.loadCnFeed(false);
                    }
                  })
              }, (sc: string) => `fsc-${sc}-${this.feedScope}`)
              Blank()
              ForEach(['all', 'long', 'short'], (ln: string) => {
                Text(ln === 'all' ? '不限时长' : (ln === 'long' ? '长片' : '短片'))
                  .fontSize(11.5)
                  .fontColor(this.feedLength === ln ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                  .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                  .backgroundColor(this.feedLength === ln ? Theme.accentAlpha(0.18) : Theme.CARD)
                  .borderRadius(10)
                  .onClick(() => {
                    if (this.feedLength !== ln) {
                      this.feedLength = ln;
                      this.loadCnFeed(false);
                    }
                  })
              }, (ln: string) => `fln-${ln}-${this.feedLength}`)
            }
            .width('100%')
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })

            if (this.feedLoading && this.feedItems.length === 0) {
              this.StateBox('正在加载国产/网黄片源…', '', false, 'feed')
            } else if (this.feedItems.length === 0) {
              this.StateBox('暂无符合条件的片源', '可切换归属或时长筛选查看。', false, 'feed')
            } else {
              List({ space: 10 }) {
                ForEach(this.feedItems, (fi: Record<string, Object>) => {
                  ListItem() {
                    Row({ space: 10 }) {
                      if (typeof fi['poster'] === 'string' && (fi['poster'] as string).length > 0) {
                        Image(Store.I.img(fi['poster'] as string))
                          .width(92).height(58).objectFit(ImageFit.Cover).borderRadius(8).backgroundColor(Theme.BG_RAISED)
                      }
                      Column({ space: 3 }) {
                        Text(typeof fi['title'] === 'string' ? (fi['title'] as string) : '未命名影片')
                          .fontSize(13).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
                          .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
                        Text(`${typeof fi['resolution'] === 'string' && (fi['resolution'] as string).length > 0 ? (fi['resolution'] as string) + ' · ' : ''}${fi['has_creator'] === true ? '已归属博主' : '待归属'}`)
                          .fontSize(11).fontColor(fi['has_creator'] === true ? Theme.ACCENT_INK : Theme.TEXT_FAINT)
                      }.alignItems(HorizontalAlign.Start).layoutWeight(1)
                    }
                    .width('100%').padding(10).backgroundColor(Theme.CARD).borderRadius(12)
                    .border({ width: 0.75, color: Theme.STROKE })
                    .onClick(() => {
                      const mid: number = safeInt(fi['id']);
                      if (mid > 0) {
                        const dp: DetailParams = { id: mid };
                        router.pushUrl({ url: 'pages/DetailPage', params: dp });
                      }
                    })
                  }
                }, (fi: Record<string, Object>, idx: number) => `cnf-${safeInt(fi['id'])}-${idx}`)
                if (this.feedOffset < this.feedTotal) {
                  ListItem() { this.More('feed', this.feedLoading) }
                }
              }
              .width('100%').layoutWeight(1)
              .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() })
              .scrollBar(BarState.Off)
            }
          }.width('100%').layoutWeight(1)
        } else {
          if (this.discLoading && this.discItems.length === 0) { this.StateBox('正在加载未收录创作者…', '', false, 'discover') }
          else if (this.discError.length > 0 && this.discItems.length === 0) { this.StateBox(this.discError, '', true, 'discover') }
          else if (this.discItems.length === 0) { this.StateBox('暂时没有新的创作者', '请稍后刷新查看最新资料。', false, 'discover') }
          else {
            List({ space: 12 }) {
              ForEach(this.discItems, (item: DiscoverCreator) => { ListItem() { this.DiscoverCard(item) } }, (item: DiscoverCreator) => `${item.key}-${this.refreshed}`)
              if (this.discOffset < this.discTotal) { ListItem() { this.More('discover', this.discLoading) } }
            }.width('100%').layoutWeight(1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() }).scrollBar(BarState.Off)
          }
        }
      }.width('100%').height('100%')
      if (this.sniffOpen && this.isAdmin) { this.SniffOverlay() }
    }.width('100%').height('100%').backgroundColor(Theme.BG).expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
