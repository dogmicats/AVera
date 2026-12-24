import { setPageFullScreen } from '../common/PageFullscreen';
import { Theme } from '../common/Theme';
import { FavoritesTab } from './FavoritesTab';

@Entry
@Component
struct FavoritesPage {
  @State refreshTick: number = 0;

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
    this.refreshTick++;
  }

  build() {
    Column() {
      FavoritesTab({ refreshKey: this.refreshTick, showBack: true })
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
