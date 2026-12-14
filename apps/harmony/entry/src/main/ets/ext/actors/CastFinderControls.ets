import { Theme } from '../../common/Theme';
import { ChipOption } from '../../common/BrowseOptions';


/**
 * 抽屉里的一组筛选 —— 与媒体库 `ChipGroup` 同一种设计语言。
 *
 * 2026-11-17 用户第二轮：「设计语言一体化，现在像狗皮膏药一样无序拼贴」。
 * 上一版把每组都套成一张 CARD 底 + 圆角的灰卡片，8 张硬堆在一起 —— 每组都是
 * 一个视觉方块，看着就是拼贴。媒体库那套成熟抽屉（ListSheets.ChipGroup）恰恰
 * **不套卡片**：统一在抽屉底色上，靠「小标题 + 内容 + 细分隔」分区。
 *
 * 于是本组件不再画自己的背景/圆角，只保留：
 *  - 同一条标题基线（小标题 + 右侧已选摘要 + 可选动作胶囊）；
 *  - 内容；
 *  - 组间一条极细分隔线（除末组 by padding 收口外，靠 divider 属性）。
 * 所有内容 Builder（Picked / CountSection / …）一行都不用改，只换这层壳。
 */
@Component
export struct SheetSection {
  @Prop title: string = '';
  /** 标题右侧的状态文案（「不指定」「已选 2 个库」之类）；空串 = 不显示。 */
  @Prop value: string = '';
  /** 有生效条件时状态文案用主题色，肉眼能扫出「哪几组设过了」。 */
  @Prop active: boolean = false;
  /** 右上角的动作胶囊（「+ 添加」）；空串 = 不显示。 */
  @Prop actionLabel: string = '';
  /** 末组不画分隔线，避免抽屉底部悬一条线。 */
  @Prop divider: boolean = true;
  onAction: () => void = () => {};
  @BuilderParam content: () => void;

  build() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        Text(this.title)
          .fontSize(12)
          .fontWeight(FontWeight.Medium)
          .fontColor(this.active ? Theme.ACCENT : Theme.TEXT)
        if (this.value.length > 0) {
          Text(this.value)
            .fontSize(10)
            .fontColor(this.active ? Theme.ACCENT : Theme.TEXT_FAINT)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .layoutWeight(1)
        } else {
          Blank()
        }
        if (this.actionLabel.length > 0) {
          Text(this.actionLabel)
            .fontSize(11)
            .fontColor(this.actionLabel.startsWith('+') ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .padding({ left: 10, right: 10, top: 4, bottom: 4 })
            .backgroundColor(this.actionLabel.startsWith('+') ? Theme.ACCENT : Theme.CARD_HI)
            .borderRadius(Theme.R_PILL)
            .onClick(() => {
              this.onAction();
            })
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      this.content()
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
    .padding({ top: 10, bottom: 10 })
    .border(this.divider ? { width: { bottom: 1 }, color: Theme.STROKE } : { width: 0 })
  }
}

/**
 * 一个大段头（「找谁 / 按什么条件 / 我的偏好」）。
 *
 * 扁平化后组与组之间只靠细线分，8 组平铺还是看不出层次；用三个 uppercase 风格
 * 的小段头把它们归成三段，视线才有落点。段头本身不可点，纯视觉锚。
 */
@Component
export struct SectionHead {
  @Prop index: string = '01';
  @Prop label: string = '';

  build() {
    Row({ space: 8 }) {
      Text(this.index)
        .fontSize(10)
        .fontColor(Theme.ACCENT)
        .fontWeight(FontWeight.Medium)
      Text(this.label)
        .fontSize(11)
        .fontColor(Theme.TEXT_DIM)
        .letterSpacing(0.8)
    }
    .width('100%')
    .margin({ top: 6, bottom: 2 })
  }
}

/**
 * 一行 chip：可选小标题 + 自动换行。
 *
 * 尺寸与媒体库 `ChipGroup` 对齐（12vp 字 / 12×7 内边距 / 圆角 14 / 8 间距），
 * 之前这里是 11vp + 圆角 11 + 6 间距，同一个抽屉里两种 chip 混着出现，就是「大小不一致」。
 */
@Component
export struct PickChips {
  @Prop title: string = '';
  options: ChipOption[] = [];
  @Prop current: string = '';
  onPick: (key: string) => void = () => {};

  build() {
    Column({ space: 8 }) {
      if (this.title.length > 0) {
        Text(this.title)
          .fontSize(11)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }
      Flex({ wrap: FlexWrap.Wrap }) {
        ForEach(this.options, (opt: ChipOption) => {
          Text(opt.label)
            .fontSize(12)
            .fontColor(this.current === opt.key ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .padding({ left: 12, right: 12, top: 7, bottom: 7 })
            .backgroundColor(this.current === opt.key ? Theme.ACCENT : Theme.CARD_HI)
            .borderRadius(14)
            .margin({ right: 8, bottom: 8 })
            .onClick(() => {
              this.onPick(opt.key);
            })
        }, (opt: ChipOption) => `pchip-${this.title}-${opt.key}-${this.current === opt.key ? 1 : 0}`)
      }
      .width('100%')
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }
}

/**
 * 人数选择条。
 *
 * 形状就是语义，别再靠颜色区分（颜色已经被「选中/未选中」占了）：
 *  - **方形 = 多选**：「1女 / 2女 / 3女 / 4女」可以同时勾，表示「这几个数量里的任意一个」；
 *  - **圆形 = 单选**：「≥5女」是一个阈值，勾上会自动清空前面的方形多选。
 * 菜单也不再一个数量列一个 chip（以前 ≥1/≥2/≥3/≥5/=2/=3 七个挤成两行，还是看不全）。
 */
@Component
export struct CountPicker {
  @Prop label: string = '女';
  @Prop unit: string = '女';
  /** 多选从几开始：女是 1（0 个女演员没有意义），男是 0（单人片很常见）。 */
  @Prop floor: number = 1;
  @Prop multi: number[] = [];
  @Prop radioOn: boolean = false;
  onToggle: (v: number) => void = () => {};
  onRadio: () => void = () => {};
  onClear: () => void = () => {};

  private has(v: number): boolean {
    return this.multi.indexOf(v) >= 0;
  }

  private list(): number[] {
    const out: number[] = [];
    for (let i = this.floor; i <= 4; i++) {
      out.push(i);
    }
    return out;
  }

  build() {
    // 整行必须放得进一屏：chip 里只放数字（行首已有「女演员 / 男演员」），
    // 否则「0男 … 4男 + ≥5男」六个 chip 一定会折行，最后那个圆形单选掉到下一行
    // 看起来就像「≥5」是个孤立的选项。
    Flex({ wrap: FlexWrap.Wrap }) {
      Text(this.label)
        .fontSize(11)
        .fontColor(Theme.TEXT_FAINT)
        .margin({ right: 8, bottom: 8 })

      Text(`不限`)
        .fontSize(12)
        .fontColor(this.multi.length === 0 && !this.radioOn ? Theme.ON_ACCENT : Theme.TEXT_DIM)
        .padding({ left: 11, right: 11, top: 6, bottom: 6 })
        .backgroundColor(this.multi.length === 0 && !this.radioOn ? Theme.ACCENT : Theme.CARD_HI)
        .borderRadius(14)
        .margin({ right: 6, bottom: 8 })
        .onClick(() => {
          this.onClear();
        })

      // 方形多选
      ForEach(this.list(), (v: number) => {
        Row({ space: 3 }) {
          Stack() {
            if (this.has(v)) {
              Text('✓')
                .fontSize(7)
                .fontColor(Theme.ON_ACCENT)
            }
          }
          .width(10)
          .height(10)
          .borderRadius(2)
          .border({ width: 1, color: this.has(v) ? Theme.ON_ACCENT : Theme.TEXT_FAINT })

          Text(`${v}`)
            .fontSize(12)
            .fontColor(this.has(v) ? Theme.ON_ACCENT : Theme.TEXT_DIM)
        }
        .padding({ left: 8, right: 9, top: 6, bottom: 6 })
        .backgroundColor(this.has(v) ? Theme.ACCENT : Theme.CARD_HI)
        .borderRadius(8)
        .margin({ right: 6, bottom: 8 })
        .onClick(() => {
          this.onToggle(v);
        })
      }, (v: number) => `cp-${this.unit}-${v}-${this.has(v) ? 1 : 0}`)

      // 圆形单选：≥5
      Row({ space: 3 }) {
        Stack() {
          if (this.radioOn) {
            Column()
              .width(4)
              .height(4)
              .borderRadius(2)
              .backgroundColor(Theme.ON_ACCENT)
          }
        }
        .width(10)
        .height(10)
        .borderRadius(5)
        .border({ width: 1, color: this.radioOn ? Theme.ON_ACCENT : Theme.TEXT_FAINT })

        Text(`≥5`)
          .fontSize(12)
          .fontColor(this.radioOn ? Theme.ON_ACCENT : Theme.TEXT_DIM)
      }
      .padding({ left: 8, right: 11, top: 6, bottom: 6 })
      .backgroundColor(this.radioOn ? Theme.ACCENT : Theme.CARD_HI)
      .borderRadius(14)
      .margin({ right: 6, bottom: 8 })
      .onClick(() => {
        this.onRadio();
      })
    }
    .width('100%')
  }
}

/** 把 min2 / eq2 这类标识解析成 [min, max]。 */export function band(minKey: string): number[] {
  const out: number[] = [0, 99];
  if (minKey.length < 3) {
    return out;
  }
  const n: number = Number(minKey.startsWith('eq') ? minKey.substring(2) : minKey.substring(3));
  if (!isFinite(n)) {
    return out;
  }
  if (minKey.startsWith('eq')) {
    out[0] = n;
    out[1] = n;
  } else {
    out[0] = n;
  }
  return out;
}

/**
 * 公开扩展 actors：共演筛选。
 *
 * 两个诉求合在一页：
 *  1. **具体人**：选若干男/女演员，找他们同时出演的片子（上游 actor_id 多值是 AND）；
 *  2. **抽象条件**：「有 N 个女演员」「至少 N 个男演员」这类，上游没有，
 *     走扩展的 /api/user/cast/find 直接对只读库做聚合（女/男/总数三个区间）。
 *
 * 结果卡片直接带阵容统计与头像，不用点进去才知道谁演了谁。
 */
