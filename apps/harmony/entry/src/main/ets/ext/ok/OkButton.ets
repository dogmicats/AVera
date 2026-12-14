import { httpDelete, httpPut } from '../../common/Http';
import { Store } from '../../common/Store';
import { Theme } from '../../common/Theme';

/**
 * 私有扩展 ok_rating：「归档」。
 *
 * 「归档」介于收藏与无所谓之间：标了之后网盘那份留在原位置，
 * NAS 上的 worker 会择机删掉本地副本腾空间。实现是私有的
 * （public 通道以空壳 stub 顶替，ENABLE_OK=false 时调用点整体编译掉）。
 *
 * 2.6.1.22 起有两种形态，由 `strip` 决定：
 * - `strip=false`：主按钮行里的圆钮（58×42）；
 * - `strip=true` ：推荐理由下面的一条横条，**带一行说明**。用户 17:33 的原话是
 *   「反正归档是我的 self 功能，顺便写一下这是干嘛的以防我忘记了」——
 *   这个动作一年用不了几次，光写「归档」两个字确实没人记得它做了什么。
 */
@Component
export struct OkButton {
  @Prop metaId: number = 0;
  @Prop ok: boolean = false;
  /** true = 横条形态（带解释），false = 圆钮。 */
  @Prop strip: boolean = false;
  /** 切换成功后回调新状态，由父页面更新 detail 并弹 toast。 */
  onToggle: (ok: boolean) => void = () => {};

  private busy: boolean = false;

  private async toggle(): Promise<void> {
    if (this.busy || this.metaId <= 0) {
      return;
    }
    this.busy = true;
    try {
      const next: boolean = !this.ok;
      if (this.ok) {
        await httpDelete(`${Store.I.user}/api/user/ok/${this.metaId}`, Store.I.token);
      } else {
        await httpPut(`${Store.I.user}/api/user/ok/${this.metaId}`, Store.I.token, '{}');
      }
      this.onToggle(next);
    } catch (err) {
      console.error(`[amane] ok toggle: ${JSON.stringify(err)}`);
    }
    this.busy = false;
  }

  /** 圆钮形态（主按钮行里）。 */
  @Builder
  Round() {
    Column({ space: 2 }) {
      SymbolGlyph(this.ok ? $r('sys.symbol.checkmark') : $r('sys.symbol.layer'))
        .fontSize(14)
        .fontColor([this.ok ? Theme.GOLD : Theme.TEXT])
      Text(this.ok ? '已归档' : '归档')
        .fontSize(9)
        .fontColor(this.ok ? Theme.GOLD : Theme.TEXT_FAINT)
    }
    .width(58)
    .height(42)
    .justifyContent(FlexAlign.Center)
    .backgroundColor(Theme.CARD)
    .borderRadius(21)
    .onClick(() => {
      this.toggle();
    })
  }

  /** 横条形态（推荐理由下方）：标题 + 一句「这是在干嘛」。 */
  @Builder
  Strip() {
    Column({ space: 5 }) {
      Row({ space: 6 }) {
        SymbolGlyph(this.ok ? $r('sys.symbol.checkmark') : $r('sys.symbol.layer'))
          .fontSize(13)
          .fontColor([this.ok ? Theme.GOLD : Theme.TEXT_DIM])
        Text(this.ok ? '已标：归档' : '归档')
          .fontSize(12)
          .fontColor(this.ok ? Theme.GOLD : Theme.TEXT_DIM)
        Blank()
        Text(this.ok ? '点一下取消' : '标一下')
          .fontSize(10)
          .fontColor(Theme.TEXT_FAINT)
      }
      .width('100%')

      Text('标了之后：网盘那份留在原处不动，NAS 上会择机删掉本地副本腾空间。')
        .fontSize(10)
        .fontColor(Theme.TEXT_FAINT)
        .lineHeight(15)
        .width('100%')
    }
    .alignItems(HorizontalAlign.Start)
    .width('100%')
    .padding({ left: 12, right: 12, top: 9, bottom: 10 })
    .backgroundColor(this.ok ? Theme.ACCENT_SOFT : Theme.CARD)
    .borderRadius(12)
    .onClick(() => {
      this.toggle();
    })
  }

  build() {
    Column() {
      if (this.strip) {
        this.Strip()
      } else {
        this.Round()
      }
    }
    .width(this.strip ? '100%' : 58)
    .alignItems(HorizontalAlign.Start)
  }
}
