import { Theme } from './Theme';
import { AveraTokens } from './ThemeTokens';

/**
 * 四层光学描边（EdgeLight）：100% 源自 `AveraTokens` 参数，全端像素级一致。
 *   ① 顶边 18%→0 竖直柔光
 *   ② 4vp 内衬微光（8%）
 *   ③ 内侧 2vp 暗断面（rgba(0,0,0,0.20)）
 *   ④ 外圈 1vp 头发丝亮边（30%）
 */
@Component
export struct EdgeLight {
  @Prop radius: number = AveraTokens.R_CAPSULE;
  @Prop tint: string = '#FFFFFF';
  @Prop level: number = 1;
  @Prop sheen: number = AveraTokens.EDGE_SHEEN;
  @Prop ring: number = AveraTokens.EDGE_RING;
  @Prop bloom: number = AveraTokens.EDGE_BLOOM;
  @Prop bloomW: number = AveraTokens.EDGE_BLOOM_W;

  build() {
    Stack() {
      // ① 上沿柔光
      Column()
        .width('100%')
        .height('100%')
        .borderRadius(this.radius)
        .linearGradient({
          angle: 180,
          colors: [
            [Theme.alphaOf(this.tint, this.sheen * this.level), 0],
            [Theme.alphaOf(this.tint, this.sheen * 0.32 * this.level), 0.16],
            [Theme.alphaOf(this.tint, 0), 0.46],
            [Theme.alphaOf(this.tint, 0), 1]
          ]
        })

      // ② 内衬光
      Column()
        .width('100%')
        .height('100%')
        .borderRadius(this.radius)
        .border({ width: this.bloomW, color: Theme.alphaOf(this.tint, this.bloom * this.level) })

      // ③ 紧贴亮边内侧的暗断面
      Column()
        .width('100%')
        .height('100%')
        .borderRadius(this.radius)
        .border({ width: AveraTokens.EDGE_DARK_W, color: Theme.alphaOf('#000000', AveraTokens.EDGE_DARK * this.level) })

      // ④ 外圈头发丝亮边
      Column()
        .width('100%')
        .height('100%')
        .borderRadius(this.radius)
        .border({ width: AveraTokens.EDGE_RING_W, color: Theme.alphaOf(this.tint, this.ring * this.level) })
    }
    .width('100%')
    .height('100%')
    .hitTestBehavior(HitTestMode.None)
  }
}
