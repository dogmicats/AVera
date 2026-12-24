import { setPageFullScreen } from '../common/PageFullscreen';
import { Theme } from '../common/Theme';
import { FacetsTab } from '../ext/facets/FacetsTab';

@Entry
@Component
struct FacetsHubPage {
  @State refreshTick: number = 0;

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
    this.refreshTick++;
  }

  build() {
    Column() {
      FacetsTab({ refreshKey: this.refreshTick, showBack: true })
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
