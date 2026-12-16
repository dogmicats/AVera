import { Tonight } from '../common/Tonight';
import { MediaItem } from '../common/Types';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { Motion } from '../common/Motion';
import { scoreText } from '../common/Util';
import { formatDisplayTitle, FormattedCardTitle, parseTitleFields } from '../common/CardTitle';
import { metadataOriginBadge } from '../common/Safe';
import { rateLabel, rateColor } from '../ext/ratings/RatingStars';
import { MarkBadges } from './MarkBadges';
import { ExperienceFocus } from '../common/ExperienceFocus';

/**
 * 首屏错落入场（2.6.1.18）：**模块级**计数器，不需要调用方传 index。
 *
 * 一批卡片在同一帧里连续 `aboutToAppear`，按出现顺序每张差 18ms，最多推到 240ms；
 * 两批之间有 140ms 以上的空档就重置。超过 520ms 才出现的卡片（滚动补进来的）
 * 直接显示、不播动画 —— 否则一边滑一边有卡片在闪，比没有动画更糟。
 *
 * 为什么不用 `ForEach` 的 index：`PosterCard` 被十几个页面复用，
 * 每处都改签名风险远大于收益，这里自己排一下就够了。
 */
let batchSeq: number = 0;
let batchAt: number = 0;

/**
 * 海报卡：宽 116 固定，右上角评分，底部进度条（有播放进度时）。
 * 普通成员（非 @State）：内容由父组件的 ForEach 负责重建。
 */
@Component
export struct PosterCard {
  item: MediaItem = {
    id: 0, number: '', title: '', plot: '', actors: [], tags: [], studio: '', series: '',
    release: '', runtime: 0, content_type: '', score: 0, poster: '', fanart: '',
    updated_at: '', position: 0, duration: 0
  };
  @StorageProp('averaTonightEpoch') tonightEpoch: number = 0;
  allowTonight: boolean = true;
  showAvailability: boolean = true;
  onHold?: () => void;
  private held: boolean = false;

  private selectedTonight(): boolean {
    return this.allowTonight && this.tonightEpoch >= 0 && Tonight.contains(this.item.id);
  }

  cardWidth: number = Theme.POSTER_W;
  showNumber: boolean = true;
  /** 自适应宽度（网格里用）：宽 100%，海报按 0.704 竖版比例撑高。 */
  fluid: boolean = false;
  showTitle: boolean = true;
  /** 第三行显示发行日期（媒体库网格用，信息密度和原来一致）。 */
  showDate: boolean = false;
  /** 仅「我的评分」页开启：本人评分徽标补充个人星级（如「4星 常看」）。 */
  showMyStars: boolean = false;
  onTap: () => void = () => {};
  /** 入场动画是否已经播过（见文件头的「首屏错落入场」）。 */
  @State private shown: boolean = false;
  /** 按下态（缩放反馈）。 */
  @State private press: boolean = false;
  @State private imgErrKey: string = '';
  @StorageProp('amaneFx') private fx: number = 2;
  @StorageProp('averaCardTitleFields') private titleFieldsRaw: string = 'number,title,actors';
  @StorageProp('averaCardTitleSep') private titleSep: string = ' · ';
  private revealTimer: number = -1;
  /** 海报框在屏幕上的实时位置（vp），点击进详情页时交给 Motion 做一镜到底。 */
  private rectX: number = 0;
  private rectY: number = 0;
  private rectW: number = 0;
  private rectH: number = 0;
  private focusKey: string = '';

  aboutToAppear(): void {
    this.focusKey = ExperienceFocus.nextCardKey();
    const now: number = Date.now();
    if (this.fx <= 0 || now - batchAt > 140) {
      batchSeq = 0;
      batchAt = now;
    }
    if (this.fx <= 0 || now - batchAt > 520) {
      this.shown = true;
      return;
    }
    const delay: number = Math.min(240, batchSeq * 18);
    batchSeq++;
    if (delay === 0) {
      this.shown = true;
      return;
    }
    this.revealTimer = setTimeout(() => {
      this.revealTimer = -1;
      this.shown = true;
    }, delay);
  }

  aboutToDisappear(): void {
    if (this.focusKey.length > 0) {
      ExperienceFocus.removeCard(this.focusKey);
      this.focusKey = '';
    }
    if (this.revealTimer >= 0) {
      clearTimeout(this.revealTimer);
      this.revealTimer = -1;
    }
  }

  private preferredTitle(): string {
    const dt: string = this.trimTxt(this.item.display_title);
    return dt.length > 0 ? dt : this.trimTxt(this.item.title);
  }

  private titleSourceItem(): MediaItem {
    const dt: string = this.trimTxt(this.item.display_title);
    if (dt.length === 0 || dt === this.item.title) {
      return this.item;
    }
    const copy: MediaItem = {
      id: this.item.id,
      number: this.item.number,
      title: dt,
      original_title: this.item.original_title,
      plot: this.item.plot,
      actors: this.item.actors,
      tags: this.item.tags,
      studio: this.item.studio,
      series: this.item.series,
      release: this.item.release,
      runtime: this.item.runtime,
      content_type: this.item.content_type,
      score: this.item.score,
      poster: this.item.poster,
      fanart: this.item.fanart,
      updated_at: this.item.updated_at,
      position: this.item.position,
      duration: this.item.duration
    };
    return copy;
  }

  private availabilityBadge(): string {
    if (this.item.source_count === 0) {
      const label: string = metadataOriginBadge(this.item.metadata_origin);
      return label.length > 0 ? label : '只有资料';
    }
    return '离线';
  }

  private formattedTitle(): FormattedCardTitle {
    return formatDisplayTitle(this.titleSourceItem(), parseTitleFields(this.titleFieldsRaw), this.titleSep);
  }

  private itemMarks(): string[] {
    if (this.item.marks === undefined || this.item.marks === null) {
      return [];
    }
    return this.item.marks;
  }

  /** 我打的分（0 = 没打过）。老服务端不返回该字段，safeItem 已兜成 0。 */
  private myRating(): number {
    const v: number = this.item.my_rating === undefined ? 0 : this.item.my_rating;
    return v > 0 ? Math.min(5, Math.trunc(v)) : 0;
  }

  private ratio(): number {
    if (this.item.duration > 0 && this.item.position > 0) {
      return Math.min(100, Math.max(1, this.item.position / this.item.duration * 100));
    }
    return 0;
  }

  private trimTxt(v?: string): string {
    return typeof v === 'string' ? v.trim() : '';
  }

  private coverSrc(): string {
    const poster: string = this.trimTxt(this.item.poster);
    return poster.length === 0 && this.item.cover_hint ? this.trimTxt(this.item.fanart) : poster;
  }

  private coverKey(): string {
    return `${this.item.id}|${this.coverSrc()}`;
  }

  private useTextCover(): boolean {
    return !!this.item.cover_hint && (this.coverSrc().length === 0 || this.imgErrKey === this.coverKey());
  }

  private isCompact(): boolean {
    return !this.fluid && this.cardWidth <= 104;
  }

  private hintVar(): number {
    return this.item.cover_hint?.variant ?? 0;
  }

  private simpleCaption(): boolean {
    return this.useTextCover() && this.showTitle && this.titleFieldsRaw === 'number,title,actors';
  }

  private hintSub(): string {
    const creator: string = this.trimTxt(this.item.cover_hint?.creator);
    const group: string = this.trimTxt(this.item.cover_hint?.group);
    if (this.simpleCaption()) {
      return creator;
    }
    return creator.length > 0 && group.length > 0 && creator !== group && !this.isCompact()
      ? `${creator} · ${group}` : (creator.length > 0 ? creator : group);
  }

  private primaryCaption(): string {
    if (!this.simpleCaption()) {
      const preferred: string = this.preferredTitle();
      return this.showNumber ? this.formattedTitle().primary
        : (preferred.length > 0 ? preferred : this.formattedTitle().primary);
    }
    const code: string = this.showNumber ? this.trimTxt(this.item.number) : '';
    const group: string = this.trimTxt(this.item.cover_hint?.group);
    const title: string = this.trimTxt(this.item.cover_hint?.title);
    const creator: string = this.trimTxt(this.item.cover_hint?.creator);
    const parts: string[] = [];
    if (code.length > 0 && code !== title && code !== creator) {
      parts.push(code);
    }
    if (group.length > 0 && group !== title && group !== creator && group !== code) {
      parts.push(group);
    }
    return parts.length > 0 ? parts.join(' · ') : ' ';
  }

  private secondaryCaption(): string {
    if (!this.simpleCaption()) {
      const secondary: string = this.showNumber ? this.formattedTitle().secondary : '';
      return secondary.length > 0 ? secondary : ' ';
    }
    const detail: string = this.trimTxt(this.item.cover_hint?.detail);
    if (this.item.cover_hint?.cloud) {
      return detail.length > 0 ? `网盘 · ${detail}` : '网盘';
    }
    return detail.length > 0 ? detail : ' ';
  }

  @Builder
  private textCover() {
    Column({ space: this.isCompact() ? 4 : 5 }) {
      Row().width(this.isCompact() ? 18 : 24).height(3).borderRadius(1.5).backgroundColor(this.hintVar() % 2 === 0 ? Theme.ACCENT : Theme.ACCENT2)
      if (this.hintSub().length > 0) {
        Text(this.hintSub()).fontSize(this.isCompact() ? 9 : 10).fontColor(Theme.ACCENT_INK).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
      }
      if (this.trimTxt(this.item.cover_hint?.title).length > 0) {
        Text(this.trimTxt(this.item.cover_hint?.title)).fontSize(this.isCompact() ? 11 : 12).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT).maxLines(3).lineHeight(this.isCompact() ? 15 : 16).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
      }
      if (!this.isCompact() && !this.simpleCaption() && this.trimTxt(this.item.cover_hint?.detail).length > 0) {
        Text(this.trimTxt(this.item.cover_hint?.detail)).fontSize(10).fontColor(Theme.TEXT_DIM).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
      }
    }
    .width('100%').layoutWeight(1).justifyContent(FlexAlign.End).alignItems(HorizontalAlign.Start).backgroundColor(Theme.CARD).clip(true)
    .padding({ top: this.isCompact() ? 22 : 24, bottom: this.isCompact() ? 10 : 12, left: this.isCompact() ? 7 : 9, right: this.isCompact() ? 7 : 9 })
    .border({ width: 0.5, color: this.item.cover_hint?.cloud ? Theme.ACCENT2 : Theme.CARD_HI })
    .linearGradient({
      angle: 135 + this.hintVar() * 30,
      colors: [
        [this.hintVar() % 2 === 0 ? Theme.ACCENT_SOFT : Theme.CARD, 0],
        [this.hintVar() % 2 === 0 ? Theme.CARD : Theme.ACCENT_SOFT, 1]
      ]
    })
  }

  build() {
    Column() {
      Stack({ alignContent: Alignment.TopEnd }) {
        // 内层只放「图片 + 底部进度条」：图片自己有确定高度（aspectRatio / 固定高），
        // 进度条贴在底边对齐，不再用 height('100%') 的浮层。
        // 之前那层 100% 高的 Column 在 Grid 里没有确定父高，会把整个单元格撑到
        // 一屏高——带播放记录的影片出现在中间时，元素就「乱飞」（网格行高被它顶开）。
        Stack({ alignContent: Alignment.BottomStart }) {
          if (this.useTextCover()) {
            if (this.fluid) {
              Column() { this.textCover() }.width('100%').aspectRatio(0.704).clip(true)
            } else {
              Column() { this.textCover() }.width(this.cardWidth).height(this.cardWidth * 1.42).clip(true)
            }
          } else if (this.fluid) {
            Image(Store.I.img(this.coverSrc()))
              .width('100%')
              .aspectRatio(0.704)
              .objectFit(ImageFit.Cover)
              .backgroundColor(Theme.CARD)
              .alt($r('app.media.placeholder'))
              .onError(() => { if (this.item.cover_hint) { this.imgErrKey = this.coverKey(); } })
          } else {
            Image(Store.I.img(this.coverSrc()))
              .width(this.cardWidth)
              .height(this.cardWidth * 1.42)
              .objectFit(ImageFit.Cover)
              .backgroundColor(Theme.CARD)
              .alt($r('app.media.placeholder'))
              .onError(() => { if (this.item.cover_hint) { this.imgErrKey = this.coverKey(); } })
          }

          if (this.ratio() > 0) {
            Column()
              .width('100%')
              .height(22)
              .linearGradient({
                angle: 180,
                colors: [['#00000000', 0], ['#99000000', 1]]
              })
              .hitTestBehavior(HitTestMode.None)
            Progress({ value: this.ratio(), total: 100, type: ProgressType.Linear })
              .width('100%')
              .height(3)
              .color(Theme.ACCENT)
              .backgroundColor('#4DFFFFFF')
          }
        }
        .width(this.fluid ? '100%' : this.cardWidth)
        .borderRadius(Theme.R_IMG)
        // 1px 描边：深色底上海报边缘会和背景糊在一起，加一道极淡的白边才有"卡片感"
        .border({ width: this.selectedTonight() ? 2 : 1, color: this.selectedTonight() ? Theme.ACCENT : Theme.STROKE })
        .clip(true)
        .onAreaChange((_old: Area, cur: Area) => {
          this.rectX = Number(cur.globalPosition.x) || 0;
          this.rectY = Number(cur.globalPosition.y) || 0;
          this.rectW = Number(cur.width) || 0;
          this.rectH = Number(cur.height) || 0;
        })

        // 右上角竖排两行：上行是标记 + 刮削评分，下行是「我的评价」。
        // 左下单放不下（会被圆角吃掉），右上角是唯一稳妥的位置。
        if (scoreText(this.item.score).length > 0 || this.itemMarks().length > 0 ||
          this.myRating() > 0) {
          Column({ space: 3 }) {
            if (scoreText(this.item.score).length > 0 || this.itemMarks().length > 0) {
              Row({ space: 3 }) {
                if (this.itemMarks().length > 0) {
                  MarkBadges({ marks: this.itemMarks(), max: 2, badgeSize: 8, fill: 'dark' })
                }
                if (scoreText(this.item.score).length > 0) {
                  Row({ space: 2 }) {
                    SymbolGlyph($r('sys.symbol.star_fill'))
                      .fontSize(9)
                      .fontColor([Theme.GOLD])
                    Text(scoreText(this.item.score))
                      .fontSize(10)
                      .fontColor(Theme.GOLD)
                      .fontWeight(FontWeight.Medium)
                      .fontFeature('"tnum" 1')
                  }
                  .alignItems(VerticalAlign.Center)
                  .padding({ left: 5, right: 5, top: 2, bottom: 2 })
                  .backgroundColor('#BF0B0B0F')
                  .border({ width: 0.5, color: '#26FFFFFF' })
                  .borderRadius(6)
                }
              }
            }
            // 我的评价：刮削评分下面那一行，字用星级配色，一眼能分出「谁给的」
            if (this.myRating() > 0) {
              Text(this.showMyStars ? `${this.myRating()}星 ${rateLabel(this.myRating())}` : rateLabel(this.myRating()))
                .maxLines(this.showMyStars ? 1 : undefined)
                .textOverflow(this.showMyStars ? { overflow: TextOverflow.Ellipsis } : undefined)
                .fontSize(9)
                .fontColor(rateColor(this.myRating()))
                .fontWeight(FontWeight.Medium)
                .padding({ left: 5, right: 5, top: 2, bottom: 2 })
                .backgroundColor('#BF0B0B0F')
                .border({ width: 0.5, color: '#26FFFFFF' })
                .borderRadius(6)
            }
          }
          .alignItems(HorizontalAlign.End)
          .margin(6)
        }

      }
      .width(this.fluid ? '100%' : this.cardWidth)
      .borderRadius(Theme.RADIUS)

      Row({ space: 4 }) {
        if (this.showAvailability && this.item.is_online === false) {
          Text(this.availabilityBadge())
            .fontSize(10).fontWeight(FontWeight.Medium).fontColor(Theme.GOLD).maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .constraintSize({ maxWidth: '60%' })
        }
        Text(this.primaryCaption())
          .fontSize(12)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)
      }
      .width(this.fluid ? '100%' : this.cardWidth)
      .margin({ top: 6 })

      if (this.showTitle) {
        Text(this.secondaryCaption())
          .fontSize(10.5)
          .fontColor(Theme.TEXT_DIM)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width(this.fluid ? '100%' : this.cardWidth)
          .margin({ top: 2 })
      }
      if (this.showDate && this.item.release.length >= 4 &&
        (!this.simpleCaption() || !this.secondaryCaption().includes(this.item.release.substring(0, 10)))) {
        Text(this.item.release.substring(0, 10))
          .fontSize(9.5)
          .fontColor(Theme.TEXT_FAINT)
          .fontFeature('"tnum" 1')
          .maxLines(1)
          .width(this.fluid ? '100%' : this.cardWidth)
          .margin({ top: 2 })
      }
    }
    .width(this.fluid ? '100%' : this.cardWidth)
    .alignItems(HorizontalAlign.Start)
    .opacity(this.shown ? 1 : 0)
    .translate({ y: this.shown ? 0 : 10 })
    // 按压缩放（2026-11-14）：手指下去缩到 0.97，抬手回弹 —— 比"点完变色"更像实体按键
    .scale({ x: this.press ? 0.96 : 1, y: this.press ? 0.96 : 1 })
    .animation({ curve: Motion.springTap() })
    .onTouch((e: TouchEvent) => {
      if (e.type === TouchType.Down) {
        this.held = false;
        this.press = true;
      } else if (e.type === TouchType.Up || e.type === TouchType.Cancel) {
        this.press = false;
      }
    })
    .gesture(LongPressGesture({ repeat: false, duration: 380 }).onAction(() => {
      if (this.onHold) {
        this.held = true;
        this.onHold();
      } else if (this.allowTonight && Store.I.token.length > 0 && this.item.id > 0) {
        this.held = true;
        Tonight.toggleWithFeedback(this.item.id, this.getUIContext());
      }
    }))
    .onClick(() => {
      if (this.held) { this.held = false; return; }
      Motion.markCover(this.item.id, this.item.poster, this.rectX, this.rectY,
        this.rectW, this.rectH, Theme.R_IMG);
      this.onTap();
    })
    .onVisibleAreaChange([0.0, 0.15], (isExpanding: boolean, currentRatio: number) => {
      if (this.focusKey.length === 0) {
        return;
      }
      const visible: boolean = isExpanding ? currentRatio > 0 : currentRatio >= 0.15;
      ExperienceFocus.setCardVisible(this.focusKey, this.item.id, visible);
    })
  }
}
