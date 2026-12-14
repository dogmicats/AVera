import { Store } from '../../common/Store';
import { Theme } from '../../common/Theme';
import { LibCard } from './HomeTypes';


/**
 * 首页「媒体库」一栏（2.5.5.4）：横向卡片，封面 = 自定义图 > 两张海报拼贴 > 首字。
 *
 * 换封面走**长按**（`bindContextMenu` + `ResponseType.LongPress`），单击仍是进库 ——
 * 同一张卡上再挂一个可点按钮，很容易点封面就误跳页面。
 */
@Component
export struct LibraryRow {
  @Prop cards: LibCard[] = [];
  onOpen: (id: number, name: string) => void = (id: number, name: string) => {};
  onPickCover: (card: LibCard) => void = (card: LibCard) => {};
  onMakeGif: (card: LibCard) => void = (card: LibCard) => {};
  onRestoreCover: (card: LibCard) => void = (card: LibCard) => {};

  /** 长按菜单（`bindContextMenu` 只认 CustomBuilder）。 */
  @Builder
  CardMenu(c: LibCard) {
    Menu() {
      MenuItem({ content: '换封面（从相册选）' })
        .onClick(() => {
          this.onPickCover(c);
        })
      MenuItem({ content: '用库里海报做动图' })
        .onClick(() => {
          this.onMakeGif(c);
        })
      if (c.cover.length > 0) {
        MenuItem({ content: '恢复默认封面' })
          .onClick(() => {
            this.onRestoreCover(c);
          })
      }
    }
  }

  /**
   * 点「⇄」弹出的菜单。长按在很多机型上不灵（List 滚动手势会抢），
   * 所以给一个**明确可点**的入口，长按留着当捷径。
   */
  private menuItems(c: LibCard): MenuElement[] {
    const items: MenuElement[] = [];
    items.push({
      value: '换封面（从相册选）',
      action: () => {
        this.onPickCover(c);
      }
    });
    items.push({
      value: '用库里海报做动图',
      action: () => {
        this.onMakeGif(c);
      }
    });
    if (c.cover.length > 0) {
      items.push({
        value: '恢复默认封面',
        action: () => {
          this.onRestoreCover(c);
        }
      });
    }
    return items;
  }

  /**
   * 一张库卡。
   *
   * 为什么单独抽成一个组件：`bindContextMenu` 的 CustomBuilder **要的是「方法引用」，
   * 不是「调用结果」**。以前写成 `.bindContextMenu(this.Menu(c), ...)`，
   * 等于把执行完的 void 传进去 —— 长按的震动和缩放照旧（系统手势识别了），
   * 但菜单里什么都没有（2.5.6.8 用户报的正是这个）。
   * 这里把 `c` 放进 `@Prop`，菜单 builder 就能是无参的 `this.CardMenu`。
   */
  @Builder
  Card(c: LibCard) {
    LibCardCell({
      card: c,
      onOpen: (id: number, name: string) => {
        this.onOpen(id, name);
      },
      onPickCover: (card: LibCard) => {
        this.onPickCover(card);
      },
      onMakeGif: (card: LibCard) => {
        this.onMakeGif(card);
      },
      onRestoreCover: (card: LibCard) => {
        this.onRestoreCover(card);
      }
    })
  }

  build() {
    Column({ space: 8 }) {
      Row() {
        Text('媒体库')
          .fontSize(17)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
        Blank()
      }
      .width('100%')
      .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })

      Scroll() {
        Row({ space: 10 }) {
          ForEach(this.cards, (c: LibCard) => {
            this.Card(c)
          }, (c: LibCard) => `lib-${c.id}-${c.cover}-${c.posters.length}`)
        }
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
      }
      .scrollable(ScrollDirection.Horizontal)
      .scrollBar(BarState.Off)
      // 2026-11-16：这一条横滑时不要被首页的「右滑进负一屏」抢走。
      // 行组件都在 onTouch 里写 rowTouchAt 表示「这一划归我」，这条库栏之前漏了，
      // 于是从它上面右滑会直接把负一屏带出来（其他行不会，就是这个原因）。
      .onTouch((ev: TouchEvent) => {
        if (ev.type === TouchType.Down || ev.type === TouchType.Move) {
          AppStorage.setOrCreate<number>('rowTouchAt', Date.now());
        }
      })
      .width('100%')
    }
    .width('100%')
    .margin({ bottom: 13 })
  }
}

/**
 * 一张库卡（2.5.5.4）。
 *
 * 单独抽成组件的原因见上面 `LibraryRow.Card` 的注释：长按菜单要的 CustomBuilder
 * 必须是无参方法引用，数据只能从 `@Prop` 里读。
 */
@Component
export struct LibCardCell {
  @Prop card: LibCard = { id: 0, name: '', count: 0, cover: '', posters: [] };
  onOpen: (id: number, name: string) => void = (id: number, name: string) => {};
  onPickCover: (card: LibCard) => void = (card: LibCard) => {};
  onMakeGif: (card: LibCard) => void = (card: LibCard) => {};
  onRestoreCover: (card: LibCard) => void = (card: LibCard) => {};

  @Builder
  CardMenu() {
    Menu() {
      MenuItem({ content: '换封面（从相册选）' })
        .onClick(() => {
          this.onPickCover(this.card);
        })
      MenuItem({ content: '用库里海报做动图' })
        .onClick(() => {
          this.onMakeGif(this.card);
        })
      if (this.card.cover.length > 0) {
        MenuItem({ content: '恢复默认封面' })
          .onClick(() => {
            this.onRestoreCover(this.card);
          })
      }
    }
  }

  private menuItems(): MenuElement[] {
    const items: MenuElement[] = [];
    items.push({
      value: '换封面（从相册选）',
      action: () => {
        this.onPickCover(this.card);
      }
    });
    items.push({
      value: '用库里海报做动图',
      action: () => {
        this.onMakeGif(this.card);
      }
    });
    if (this.card.cover.length > 0) {
      items.push({
        value: '恢复默认封面',
        action: () => {
          this.onRestoreCover(this.card);
        }
      });
    }
    return items;
  }

  /**
   * 封面视觉（不含 ⇄ 按钮）：原图与倒影共用同一份，保证镜像和本体一致。
   * 三种形态：用户自定义封面 > 两张库内海报拼贴 > 库名首字。
   */
  @Builder
  CoverArt() {
    if (this.card.cover.length > 0) {
      Image(Store.I.img(this.card.cover))
        .width('100%')
        .height('100%')
        .objectFit(ImageFit.Cover)
    } else if (this.card.posters.length > 0) {
      Row({ space: 1 }) {
        ForEach(this.card.posters, (p: string, i: number) => {
          Image(Store.I.img(p))
            .layoutWeight(1)
            .height('100%')
            .objectFit(ImageFit.Cover)
        }, (p: string, i: number) => `lp-${this.card.id}-${i}`)
      }
      .width('100%')
      .height('100%')
    } else {
      Column() {
        Text(this.card.name.substring(0, 1))
          .fontSize(26)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT_DIM)
      }
      .width('100%')
      .height('100%')
      .justifyContent(FlexAlign.Center)
      .backgroundColor(Theme.CARD_HI)
    }
  }

  build() {
    Column({ space: 5 }) {
      // 封面 + 倒影贴成一段（两者零间隙），整段再与下面的库名/部数保持 5 的距离
      Column() {
        Stack({ alignContent: Alignment.TopEnd }) {
          this.CoverArt()
          // 明确可点：点它出菜单（长按在很多机型上会被滚动手势抢掉）
          Stack() {
            SymbolGlyph($r('sys.symbol.swap'))
              .fontSize(11)
              .fontColor(['#F2FFFFFF'])
          }
          .width(22)
          .height(18)
          .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
          .backgroundColor('#8C000000')
          .border({ width: 0.5, color: '#33FFFFFF' })
          .borderRadius(7)
          .margin({ top: 5, right: 5 })
          .bindMenu(this.menuItems())
        }
        .width('100%')
        .height(84)
        .borderRadius(10)
        .clip(true)
        .backgroundColor(Theme.CARD_HI)
        .border({
          width: this.card.cover.length > 0 ? 1 : 0,
          color: Theme.accentAlpha(0.32)
        })

        // 镜像倒影（2026-11-17，用户参考 hosplayer）：取封面底部一段垂直翻转，
        // 再叠一层背景色渐变同时完成「压暗」和「淡出」。
        // scale 绕中心翻转不改变布局尺寸：84 高的镜像在 TopStart 的 30 高 Stack 里
        // 只露出顶部 30px，那正是封面底部 30px 的倒影。倒影不拦点击，点它等同点卡片进库。
        //
        // 暗部/收尾的坑：不要在 Stack 上挂 opacity —— 它会把渐变底部那层本该
        // 100% 不透明的背景色一起削薄，容器 clip 时还剩几十 % 的倒影被硬切断，
        // 看着像「戛然而止」。改为渐变自带 alpha：顶部即带背景色压暗，到底部
        // 82% 处已是纯背景色，clip 掉的那段和页面底色同色，自然看不出边界。
        Stack({ alignContent: Alignment.TopStart }) {
          Column() {
            this.CoverArt()
          }
          .width('100%')
          .height(84)
          .scale({ x: 1, y: -1 })

          Column()
            .width('100%')
            .height(30)
            .linearGradient({
              angle: 180,
              colors: [
                ['#800B0B0F', 0.0],
                ['#B30B0B0F', 0.40],
                ['#FF0B0B0F', 0.82],
                ['#FF0B0B0F', 1.0]
              ]
            })
        }
        .width('100%')
        .height(30)
        .clip(true)
      }
      .width('100%')

      Text(this.card.name)
        .fontSize(11)
        .fontColor(Theme.TEXT)
        .maxLines(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .width('100%')
      Text(`${this.card.count} 部`)
        .fontSize(9)
        .fontColor(Theme.TEXT_FAINT)
        .width('100%')
    }
    .width(148)
    .alignItems(HorizontalAlign.Start)
    .onClick(() => {
      this.onOpen(this.card.id, this.card.name);
    })
    // 传方法引用，不要传 `this.CardMenu()` —— 那是执行结果（void），菜单会是空的
    .bindContextMenu(this.CardMenu, ResponseType.LongPress)
  }
}
