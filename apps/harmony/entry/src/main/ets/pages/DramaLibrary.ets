import { router } from '@kit.ArkUI';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';

export type DramaLibraryState = 'ready' | 'unconfigured' | 'ambiguous' | 'pending';

export interface DramaLibraryVersion {
  item_id: number;
  canonical_key: string;
  source_id: number;
  file_key: string;
  label: string;
  online: boolean;
}

export interface DramaLibraryEpisode {
  number: number;
  season: number;
  label: string;
  listed: boolean;
  versions: DramaLibraryVersion[];
}

export interface DramaLibraryInfo {
  state: DramaLibraryState;
  summary: string;
  missing: string;
  note: string;
  episodes: DramaLibraryEpisode[];
}

export interface DramaDetailParams {
  id: number;
  fileKey: string;
  autoplay: boolean;
  position: number;
}

export interface DramaEpisodeStats {
  totalListed: number;
  localCount: number;
  onlineCount: number;
  offlineCount: number;
  missingCount: number;
}

export function safeDramaText(raw: Object | undefined | null, maxLen: number = 200): string {
  if (typeof raw !== 'string') {
    return '';
  }
  const cleaned: string = (raw as string)
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, '')
    .replace(/https?:\/\/\S+/gi, '外部来源')
    .replace(/magnet:\S+/gi, '磁力线索')
    .replace(/ed2k:\S+/gi, '电驴线索')
    .replace(/[a-z0-9._%+-]+:[^@\s]+@/gi, '')
    .replace(/\r\n?/g, '\n')
    .trim();
  if (maxLen > 0 && cleaned.length > maxLen) {
    return cleaned.substring(0, maxLen).trim();
  }
  return cleaned;
}

export function safeInt(raw: Object | undefined | null): number {
  if (typeof raw === 'number' && isFinite(raw)) {
    return Math.trunc(raw);
  }
  if (typeof raw === 'string') {
    const n: number = Number(raw);
    return isFinite(n) ? Math.trunc(n) : 0;
  }
  return 0;
}

export function safeDramaPosterUrl(raw: Object | undefined | null): string {
  if (typeof raw !== 'string' || Store.I.user.length === 0) {
    return '';
  }
  const path: string = (raw as string).trim();
  if (path.length > 2048 || /[\\\s<>"'#]/.test(path) ||
    !/^\/api\/v1\/media\/(asset|thumb\/[1-9]\d*)\?/.test(path) ||
    !/[?&]sig=[^&]+/.test(path) || !/[?&]exp=\d+/.test(path)) {
    return '';
  }
  return Store.I.img(path);
}

function normalizeLibraryState(raw: Object | undefined | null): DramaLibraryState | undefined {
  if (raw === 'ready' || raw === 'unconfigured' || raw === 'ambiguous' || raw === 'pending') {
    return raw as DramaLibraryState;
  }
  return undefined;
}

export function resolveVersionFileKey(version: DramaLibraryVersion): string {
  return version.source_id > 0 && version.file_key === `f${version.source_id}` ? version.file_key : '';
}

export function parseDramaLibrary(raw: Object | undefined | null): DramaLibraryInfo | undefined {
  if (raw === undefined || raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
    return undefined;
  }
  const obj: Record<string, Object> = raw as Record<string, Object>;
  const state: DramaLibraryState | undefined = normalizeLibraryState(obj['state']);
  if (state === undefined) {
    return undefined;
  }
  const summary: string = safeDramaText(obj['summary'], 100);
  const missing: string = state === 'ready' ? safeDramaText(obj['missing'], 160) : '';
  const note: string = safeDramaText(obj['note'], 280);
  const episodes: DramaLibraryEpisode[] = [];
  const rawEps: Object | undefined = obj['episodes'];
  if (Array.isArray(rawEps)) {
    const epList: Object[] = rawEps as Object[];
    for (let i: number = 0; i < epList.length; i++) {
      const epRaw: Object = epList[i];
      if (epRaw === undefined || epRaw === null || typeof epRaw !== 'object' || Array.isArray(epRaw)) {
        continue;
      }
      const ep: Record<string, Object> = epRaw as Record<string, Object>;
      const num: number = safeInt(ep['number']);
      if (num <= 0) {
        continue;
      }
      const season: number = Math.max(0, safeInt(ep['season']));
      const rawLabel: string = safeDramaText(ep['label'], 64);
      const label: string = rawLabel.length > 0
        ? rawLabel
        : (season > 0 ? `第 ${season} 季 第 ${num} 集` : `第 ${num} 集`);
      const listed: boolean = ep['listed'] === true;
      const versions: DramaLibraryVersion[] = [];
      const rawVers: Object | undefined = ep['versions'];
      if (Array.isArray(rawVers)) {
        const verList: Object[] = rawVers as Object[];
        for (let j: number = 0; j < verList.length; j++) {
          const vRaw: Object = verList[j];
          if (vRaw === undefined || vRaw === null || typeof vRaw !== 'object' || Array.isArray(vRaw)) {
            continue;
          }
          const v: Record<string, Object> = vRaw as Record<string, Object>;
          const itemId: number = Math.max(0, safeInt(v['item_id']));
          const sourceId: number = Math.max(0, safeInt(v['source_id']));
          const fileKey: string = typeof v['file_key'] === 'string' ? (v['file_key'] as string).trim() : '';
          if (itemId <= 0) {
            continue;
          }
          const candidate: DramaLibraryVersion = {
            item_id: itemId,
            canonical_key: typeof v['canonical_key'] === 'string' ? (v['canonical_key'] as string).trim() : '',
            source_id: sourceId,
            file_key: fileKey,
            label: safeDramaText(v['label'], 64),
            online: v['online'] === true
          };
          if (resolveVersionFileKey(candidate).length > 0) {
            versions.push(candidate);
          }
        }
      }
      episodes.push({
        number: num,
        season: season,
        label: label,
        listed: listed,
        versions: versions
      });
    }
  }
  return {
    state: state,
    summary: summary,
    missing: missing,
    note: note,
    episodes: episodes
  };
}

export function computeLibraryStats(library: DramaLibraryInfo | undefined): DramaEpisodeStats {
  if (library === undefined) {
    return { totalListed: 0, localCount: 0, onlineCount: 0, offlineCount: 0, missingCount: 0 };
  }
  let totalListed: number = 0;
  let localCount: number = 0;
  let onlineCount: number = 0;
  let offlineCount: number = 0;
  let missingCount: number = 0;
  for (let i: number = 0; i < library.episodes.length; i++) {
    const ep: DramaLibraryEpisode = library.episodes[i];
    if (ep.listed) {
      totalListed++;
    }
    if (ep.versions.length > 0) {
      localCount++;
      let hasOnline: boolean = false;
      for (let j: number = 0; j < ep.versions.length; j++) {
        if (ep.versions[j].online) {
          hasOnline = true;
          break;
        }
      }
      if (hasOnline) {
        onlineCount++;
      } else {
        offlineCount++;
      }
    } else if (library.state === 'ready' && ep.listed) {
      missingCount++;
    }
  }
  return {
    totalListed: totalListed,
    localCount: localCount,
    onlineCount: onlineCount,
    offlineCount: offlineCount,
    missingCount: missingCount
  };
}

export function libraryFingerprint(library: DramaLibraryInfo | undefined): string {
  if (library === undefined) {
    return 'none';
  }
  const st: DramaEpisodeStats = computeLibraryStats(library);
  let verCount: number = 0;
  let verHash: number = 0;
  for (let i: number = 0; i < library.episodes.length; i++) {
    const ep: DramaLibraryEpisode = library.episodes[i];
    verHash = (verHash * 31 + ep.season * 17 + ep.number + (ep.listed ? 1 : 0)) % 1000000007;
    for (let j: number = 0; j < ep.versions.length; j++) {
      const v: DramaLibraryVersion = ep.versions[j];
      verCount++;
      verHash = (verHash * 31 + v.item_id + v.source_id * 7 + (v.online ? 3 : 1) + v.label.length) % 1000000007;
    }
  }
  return `${library.state}|${library.summary}|${library.missing}|${library.note}|${library.episodes.length}|${st.localCount}|${st.onlineCount}|${st.missingCount}|${verCount}|${verHash}`;
}

export function openDramaVersion(version: DramaLibraryVersion): boolean {
  if (version.item_id <= 0) {
    return false;
  }
  const fileKey: string = resolveVersionFileKey(version);
  if (fileKey.length === 0) {
    return false;
  }
  const params: DramaDetailParams = {
    id: version.item_id,
    fileKey: fileKey,
    autoplay: version.online === true,
    position: 0
  };
  router.pushUrl({ url: 'pages/DetailPage', params: params });
  return true;
}

@Component
export struct DramaPoster {
  @Prop @Watch('onUrlChange') url: string = '';
  @Prop title: string = '';
  @Prop rank: number = 0;
  @Prop posterWidth: number = 72;
  @Prop posterHeight: number = 102;
  @State private failed: boolean = false;
  private lastUrl: string = '';

  aboutToAppear(): void {
    this.lastUrl = this.url;
    this.failed = this.url.length === 0;
  }

  private onUrlChange(): void {
    if (this.url !== this.lastUrl) {
      this.lastUrl = this.url;
      this.failed = this.url.length === 0;
    }
  }

  build() {
    Stack({ alignContent: Alignment.TopStart }) {
      if (!this.failed && this.url.length > 0) {
        Image(this.url)
          .width('100%')
          .height('100%')
          .objectFit(ImageFit.Cover)
          .onComplete((ev) => {
            if (ev !== undefined && ev !== null && ev.loadingStatus === 1 && ev.width <= 0) {
              this.failed = true;
            }
          })
          .onError(() => {
            this.failed = true;
          })
      } else {
        Column({ space: 6 }) {
          Row()
            .width(18)
            .height(2.5)
            .borderRadius(2)
            .backgroundColor(Theme.ACCENT_INK)
            .opacity(0.75)
          Text(this.title.length > 0 ? this.title : '短剧')
            .fontSize(12)
            .fontWeight(FontWeight.Bold)
            .fontColor(Theme.TEXT)
            .lineHeight(16.5)
            .maxLines(3)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }
        .width('100%')
        .height('100%')
        .padding({ left: 8, right: 8, top: this.rank > 0 ? 24 : 10, bottom: 10 })
        .justifyContent(FlexAlign.End)
        .alignItems(HorizontalAlign.Start)
        .linearGradient({
          angle: 145,
          colors: [[Theme.accentAlpha(0.18), 0.0], [Theme.CARD_HI, 0.56], [Theme.CARD, 1.0]]
        })
      }

      if (this.rank > 0) {
        Text(`#${this.rank}`)
          .fontSize(10)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.rank <= 3 ? Theme.GOLD : Theme.TEXT)
          .padding({ left: 6, right: 6, top: 2, bottom: 2 })
          .margin({ left: 5, top: 5 })
          .backgroundColor(Theme.alphaOf(Theme.BG, 0.80))
          .border({ width: 0.6, color: this.rank <= 3 ? Theme.alphaOf(Theme.GOLD, 0.45) : Theme.STROKE_HI })
          .borderRadius(Theme.R_PILL)
          .maxLines(1)
          .hitTestBehavior(HitTestMode.None)
      }
    }
    .width(this.posterWidth)
    .height(this.posterHeight)
    .borderRadius(Theme.R_IMG)
    .backgroundColor(Theme.CARD_HI)
    .border({ width: 0.6, color: Theme.STROKE })
    .clip(true)
    .flexShrink(0)
  }
}

@Component
export struct DramaLibraryBadges {
  @Prop state: string = '';
  @Prop summary: string = '';
  @Prop missing: string = '';
  @Prop localCount: number = 0;
  @Prop onlineCount: number = 0;
  @Prop offlineCount: number = 0;
  @Prop missingCount: number = 0;

  private summaryLabel(): string {
    if (this.summary.length > 0) {
      return this.summary;
    }
    if (this.state === 'ready') {
      return this.localCount > 0 ? `本地 ${this.localCount} 集` : '本地未收录';
    }
    if (this.state === 'unconfigured') {
      return '尚未添加短剧目录';
    }
    if (this.state === 'ambiguous') {
      return '同名待确认';
    }
    if (this.state === 'pending') {
      return '本地核对中';
    }
    return '';
  }

  private missingLabel(): string {
    if (this.state !== 'ready') {
      return '';
    }
    if (this.missing.length > 0) {
      return this.missing;
    }
    if (this.missingCount > 0) {
      return `本地缺 ${this.missingCount} 集`;
    }
    return '';
  }

  build() {
    if (this.state.length > 0) {
      Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
        if (this.summaryLabel().length > 0) {
          Text(this.summaryLabel())
            .fontSize(11)
            .fontWeight(this.state === 'ready' && this.localCount > 0 ? FontWeight.Medium : FontWeight.Normal)
            .fontColor(this.state === 'ready' && this.localCount > 0 ? Theme.TEXT : Theme.TEXT_DIM)
            .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 })
            .backgroundColor(Theme.CARD_HI)
            .border({
              width: 0.6,
              color: this.state === 'ready' && this.localCount > 0 ? Theme.STROKE_HI : Theme.STROKE
            })
            .borderRadius(Theme.R_PILL)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .constraintSize({ maxWidth: '100%' })
            .margin({ right: 6, bottom: 4 })
        }

        if (this.state === 'ready' && this.localCount > 0 && this.onlineCount === 0 && this.offlineCount > 0) {
          Text('均离线')
            .fontSize(10.5)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 7, right: 7, top: 2.5, bottom: 2.5 })
            .backgroundColor(Theme.CARD_HI)
            .border({ width: 0.5, color: Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 4 })
        }

        if (this.missingLabel().length > 0) {
          Text(this.missingLabel())
            .fontSize(11)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.GOLD)
            .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 })
            .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.14))
            .border({ width: 0.6, color: Theme.alphaOf(Theme.GOLD, 0.38) })
            .borderRadius(Theme.R_PILL)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .constraintSize({ maxWidth: '100%' })
            .margin({ right: 6, bottom: 4 })
        }
      }
      .width('100%')
    }
  }
}

@Component
export struct DramaEpisodePanel {
  library: DramaLibraryInfo | undefined = undefined;
  legacyNumbers: number[] = [];
  newNumbers: number[] = [];
  @Prop sourceDisabled: boolean = false;
  @Prop emptyHint: string = '';
  onOpenVersion: (ver: DramaLibraryVersion) => void = () => {};

  @State private filterMode: string = 'all';
  @State private showAll: boolean = false;

  private readonly pageLimit: number = 24;

  private isNewEpisode(ep: DramaLibraryEpisode): boolean {
    if (!ep.listed || this.newNumbers.length === 0) {
      return false;
    }
    return this.newNumbers.indexOf(ep.number) >= 0;
  }

  private hasOnlineVersion(ep: DramaLibraryEpisode): boolean {
    for (let i: number = 0; i < ep.versions.length; i++) {
      if (ep.versions[i].online) {
        return true;
      }
    }
    return false;
  }

  private isMissingEpisode(ep: DramaLibraryEpisode): boolean {
    return this.library !== undefined && this.library.state === 'ready' && ep.listed && ep.versions.length === 0;
  }

  private newEpisodeCount(): number {
    if (this.library === undefined) {
      return 0;
    }
    let count: number = 0;
    for (let i: number = 0; i < this.library.episodes.length; i++) {
      if (this.isNewEpisode(this.library.episodes[i])) {
        count++;
      }
    }
    return count;
  }

  private filteredEpisodes(): DramaLibraryEpisode[] {
    if (this.library === undefined) {
      return [];
    }
    if (this.filterMode === 'all') {
      return this.library.episodes;
    }
    const out: DramaLibraryEpisode[] = [];
    for (let i: number = 0; i < this.library.episodes.length; i++) {
      const ep: DramaLibraryEpisode = this.library.episodes[i];
      if (this.filterMode === 'local' && ep.versions.length > 0) {
        out.push(ep);
      } else if (this.filterMode === 'missing' && this.isMissingEpisode(ep)) {
        out.push(ep);
      } else if (this.filterMode === 'new' && this.isNewEpisode(ep)) {
        out.push(ep);
      }
    }
    return out;
  }

  private visibleEpisodes(): DramaLibraryEpisode[] {
    const list: DramaLibraryEpisode[] = this.filteredEpisodes();
    if (this.showAll || list.length <= this.pageLimit) {
      return list;
    }
    return list.slice(0, this.pageLimit);
  }

  private visibleLegacyNumbers(): number[] {
    if (this.showAll || this.legacyNumbers.length <= this.pageLimit) {
      return this.legacyNumbers;
    }
    return this.legacyNumbers.slice(0, this.pageLimit);
  }

  private shouldShowFilterBar(stats: DramaEpisodeStats, total: number, newCount: number): boolean {
    if (total <= 8) {
      return false;
    }
    const hasLocalSubset: boolean = stats.localCount > 0 && stats.localCount < total;
    const hasMissingSubset: boolean = this.library !== undefined && this.library.state === 'ready' &&
      stats.missingCount > 0 && stats.missingCount < total;
    const hasNewSubset: boolean = newCount > 0 && newCount < total;
    return hasLocalSubset || hasMissingSubset || hasNewSubset;
  }

  private versionButtonLabel(ver: DramaLibraryVersion, idx: number, total: number): string {
    const tag: string = ver.label.length > 0 ? ver.label : (total > 1 ? `版本 ${idx + 1}` : '');
    if (ver.online) {
      return tag.length > 0 ? `播放 · ${tag}` : '播放';
    }
    return tag.length > 0 ? `离线详情 · ${tag}` : '离线看详情';
  }

  @Builder
  FilterChip(mode: string, label: string) {
    Text(label)
      .fontSize(11.5)
      .fontWeight(this.filterMode === mode ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(this.filterMode === mode ? Theme.ACCENT_INK : Theme.TEXT_DIM)
      .padding({ left: 10, right: 10, top: 5, bottom: 5 })
      .constraintSize({ minHeight: 34, maxWidth: '100%' })
      .textAlign(TextAlign.Center)
      .backgroundColor(this.filterMode === mode ? Theme.accentAlpha(0.18) : Theme.CARD_HI)
      .border({
        width: 0.6,
        color: this.filterMode === mode ? Theme.inkAlpha(0.45) : Theme.STROKE
      })
      .borderRadius(Theme.R_PILL)
      .margin({ right: 6, bottom: 6 })
      .onClick(() => {
        if (this.filterMode !== mode) {
          this.filterMode = mode;
          this.showAll = false;
        }
      })
  }

  @Builder
  EpisodeRow(ep: DramaLibraryEpisode) {
    Column({ space: 6 }) {
      Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
        Text(ep.label)
          .fontSize(13)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .lineHeight(18)
          .margin({ right: 6, bottom: 4 })

        if (ep.versions.length > 0) {
          Text(this.hasOnlineVersion(ep) ? (ep.listed ? '本地已收' : '仅本地有') : '本地离线')
            .fontSize(10.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.hasOnlineVersion(ep) ? Theme.TEXT : Theme.TEXT_DIM)
            .padding({ left: 7, right: 7, top: 2, bottom: 2 })
            .backgroundColor(Theme.CARD)
            .border({
              width: 0.6,
              color: this.hasOnlineVersion(ep) ? Theme.STROKE_HI : Theme.STROKE
            })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 4 })
        } else if (this.isMissingEpisode(ep)) {
          Text('本地缺')
            .fontSize(10.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.GOLD)
            .padding({ left: 7, right: 7, top: 2, bottom: 2 })
            .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.14))
            .border({ width: 0.6, color: Theme.alphaOf(Theme.GOLD, 0.38) })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 4 })
        } else if (ep.listed) {
          Text('资料站已列')
            .fontSize(10.5)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 7, right: 7, top: 2, bottom: 2 })
            .backgroundColor(Theme.CARD)
            .border({ width: 0.5, color: Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 4 })
        }

        if (this.isNewEpisode(ep)) {
          Text('新集提醒')
            .fontSize(10.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ACCENT_INK)
            .padding({ left: 7, right: 7, top: 2, bottom: 2 })
            .backgroundColor(Theme.accentAlpha(0.20))
            .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 4 })
        }
      }
      .width('100%')

      if (ep.versions.length > 0) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          ForEach(ep.versions, (ver: DramaLibraryVersion, vIdx: number) => {
            if (ver.online) {
              Text(this.versionButtonLabel(ver, vIdx, ep.versions.length))
                .fontSize(12)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ON_ACCENT)
                .padding({ left: 12, right: 12, top: 7, bottom: 7 })
                .constraintSize({ minHeight: 36, maxWidth: '100%' })
                .textAlign(TextAlign.Center)
                .linearGradient(Theme.ctaGradient())
                .borderRadius(Theme.R_PILL)
                .margin({ right: 6, bottom: 4 })
                .onClick(() => {
                  this.onOpenVersion(ver);
                })
            } else {
              Text(this.versionButtonLabel(ver, vIdx, ep.versions.length))
                .fontSize(12)
                .fontWeight(FontWeight.Normal)
                .fontColor(Theme.TEXT)
                .padding({ left: 12, right: 12, top: 7, bottom: 7 })
                .constraintSize({ minHeight: 36, maxWidth: '100%' })
                .textAlign(TextAlign.Center)
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: Theme.STROKE_HI })
                .borderRadius(Theme.R_PILL)
                .margin({ right: 6, bottom: 4 })
                .onClick(() => {
                  this.onOpenVersion(ver);
                })
            }
          }, (ver: DramaLibraryVersion, vIdx: number) => `v-${ep.season}-${ep.number}-${ver.item_id}-${ver.source_id}-${ver.online ? 1 : 0}-${vIdx}`)
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding({ left: 10, right: 10, top: 8, bottom: 6 })
    .backgroundColor(Theme.CARD_HI)
    .borderRadius(Theme.R_IMG)
    .border({
      width: 0.6,
      color: this.isNewEpisode(ep)
        ? Theme.inkAlpha(0.45)
        : (this.isMissingEpisode(ep) ? Theme.alphaOf(Theme.GOLD, 0.30) : Theme.STROKE)
    })
  }

  build() {
    Column({ space: 8 }) {
      if (this.library !== undefined && this.library.note.length > 0) {
        Text(this.library.note)
          .fontSize(12)
          .fontColor(Theme.TEXT_DIM)
          .lineHeight(18)
          .width('100%')
      }

      if (this.library !== undefined && this.library.episodes.length > 0) {
        if (this.shouldShowFilterBar(computeLibraryStats(this.library), this.library.episodes.length, this.newEpisodeCount())) {
          Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
            this.FilterChip('all', `全部 ${this.library.episodes.length}`)
            if (computeLibraryStats(this.library).localCount > 0) {
              this.FilterChip('local', `本地可看 ${computeLibraryStats(this.library).localCount}`)
            }
            if (this.library.state === 'ready' && computeLibraryStats(this.library).missingCount > 0) {
              this.FilterChip('missing', `本地缺 ${computeLibraryStats(this.library).missingCount}`)
            }
            if (this.newEpisodeCount() > 0) {
              this.FilterChip('new', `新提醒 ${this.newEpisodeCount()}`)
            }
          }
          .width('100%')
        }

        Column({ space: 6 }) {
          ForEach(this.visibleEpisodes(), (ep: DramaLibraryEpisode) => {
            this.EpisodeRow(ep)
          }, (ep: DramaLibraryEpisode) => `ep-${ep.season}-${ep.number}-${ep.listed ? 1 : 0}-${ep.versions.length}-${this.hasOnlineVersion(ep) ? 1 : 0}-${this.isNewEpisode(ep) ? 1 : 0}`)
        }
        .width('100%')

        if (!this.showAll && this.filteredEpisodes().length > this.pageLimit) {
          Text(`展开其余 ${this.filteredEpisodes().length - this.pageLimit} 集`)
            .fontSize(12)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ACCENT_INK)
            .textAlign(TextAlign.Center)
            .constraintSize({ minHeight: 38, maxWidth: '100%' })
            .padding({ left: 14, right: 14, top: 8, bottom: 8 })
            .backgroundColor(Theme.CARD_HI)
            .border({ width: 0.75, color: Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .width('100%')
            .onClick(() => {
              this.showAll = true;
            })
        }
      } else if (this.legacyNumbers.length > 0) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          ForEach(this.visibleLegacyNumbers(), (num: number) => {
            Text(this.newNumbers.indexOf(num) >= 0 ? `第 ${num} 集 · 提醒` : `第 ${num} 集`)
              .fontSize(12)
              .fontWeight(this.newNumbers.indexOf(num) >= 0 ? FontWeight.Medium : FontWeight.Normal)
              .fontColor(this.newNumbers.indexOf(num) >= 0 ? Theme.ACCENT_INK : Theme.TEXT_DIM)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .backgroundColor(this.newNumbers.indexOf(num) >= 0 ? Theme.accentAlpha(0.18) : Theme.CARD_HI)
              .border({
                width: 0.6,
                color: this.newNumbers.indexOf(num) >= 0 ? Theme.inkAlpha(0.45) : Theme.STROKE
              })
              .borderRadius(Theme.R_PILL)
              .margin({ right: 6, bottom: 6 })
          }, (num: number) => `legacy-${num}-${this.newNumbers.indexOf(num) >= 0 ? 1 : 0}`)
        }
        .width('100%')

        if (!this.showAll && this.legacyNumbers.length > this.pageLimit) {
          Text(`展开其余 ${this.legacyNumbers.length - this.pageLimit} 集`)
            .fontSize(12)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ACCENT_INK)
            .textAlign(TextAlign.Center)
            .constraintSize({ minHeight: 38, maxWidth: '100%' })
            .padding({ left: 14, right: 14, top: 8, bottom: 8 })
            .backgroundColor(Theme.CARD_HI)
            .border({ width: 0.75, color: Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .width('100%')
            .onClick(() => {
              this.showAll = true;
            })
        }
      } else if (this.emptyHint.length > 0) {
        Text(this.emptyHint)
          .fontSize(12)
          .fontColor(Theme.TEXT_DIM)
          .lineHeight(18)
          .width('100%')
      } else if (this.sourceDisabled) {
        Text('来源已停用，暂无可显示的分集记录。')
          .fontSize(12)
          .fontColor(Theme.TEXT_DIM)
          .lineHeight(18)
          .width('100%')
      }
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }
}
