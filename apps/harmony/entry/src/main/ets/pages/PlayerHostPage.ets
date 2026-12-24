import { router } from '@kit.ArkUI';
import { httpGet, httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { PlayerParams } from '../common/Types';
import { PlayerView } from '../view/PlayerView';

interface HostStoryPage {
  title?: string;
  text?: string;
  start_ms?: number;
}

/**
 * Emby 模式播放页（薄壳 + 外层宿主只读伴读/字幕翻译扩展入口，严守 PlayerView 播放内核冻结区）。
 */
@Entry
@ComponentV2
struct PlayerHostPage {
  @Local ready: boolean = false;
  @Local mid: number = 0;
  @Local num: string = '';
  @Local ttl: string = '';
  @Local fkey: string = '';
  @Local fname: string = '';
  @Local pos: number = 0;
  @Local mode: string = 'landscape';
  @Local curMode: string = 'landscape';
  @Local exitSig: number = 0;
  @Local companionOpen: boolean = false;
  @Local companionLoading: boolean = false;
  @Local companionTitle: string = '';
  @Local companionPages: HostStoryPage[] = [];
  @Local companionError: string = '';
  @Local translateBusy: boolean = false;
  @Local hostToast: string = '';

  aboutToAppear(): void {
    const params = router.getParams() as PlayerParams;
    if (params !== undefined && params !== null) {
      this.mid = params.id === undefined || params.id === null ? 0 : Number(params.id);
      this.num = params.number === undefined || params.number === null ? '' : String(params.number);
      this.ttl = params.title === undefined || params.title === null ? '' : String(params.title);
      this.fkey = params.fileKey === undefined || params.fileKey === null ? '' : String(params.fileKey);
      this.fname = params.fileName === undefined || params.fileName === null ? ''
        : String(params.fileName);
      const p: number = params.position === undefined || params.position === null
        ? 0 : Number(params.position);
      this.pos = p > 5 ? p : 0;
    }
    this.mode = 'landscape';
    this.curMode = this.mode;
    this.ready = true;
  }

  onBackPress(): boolean {
    if (this.companionOpen) {
      this.companionOpen = false;
      return true;
    }
    if (this.curMode !== 'portrait') {
      this.exitSig = this.exitSig + 1;
      return true;
    }
    return false;
  }

  private flashHostToast(msg: string): void {
    this.hostToast = msg;
    setTimeout(() => {
      if (this.hostToast === msg) { this.hostToast = ''; }
    }, 3000);
  }

  private async openCompanion(): Promise<void> {
    if (this.mid <= 0) { return; }
    this.companionOpen = true;
    if (this.companionPages.length > 0 && !this.companionLoading) { return; }
    this.companionLoading = true;
    this.companionError = '';
    try {
      const raw: string = await httpGet(
        `${Store.I.user}/api/user/story/${this.mid}?style=ultimate&auto=1&read_only=1&voices=1`,
        Store.I.token
      );
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const st: string = typeof obj['story_title'] === 'string' ? (obj['story_title'] as string).trim() : '';
      this.companionTitle = st.length > 0 ? st : (this.ttl.length > 0 ? this.ttl : '同屏伴读小说');
      const arr: Object[] = Array.isArray(obj['pages']) ? (obj['pages'] as Object[]) : [];
      const out: HostStoryPage[] = [];
      for (let i: number = 0; i < arr.length; i++) {
        if (arr[i] !== null && typeof arr[i] === 'object') {
          out.push(arr[i] as HostStoryPage);
        }
      }
      this.companionPages = out;
      if (out.length === 0) {
        this.companionError = '该片暂未生成轻小说，请先在详情页或故事书架执笔生成';
      }
    } catch (_err) {
      this.companionError = '读取伴读内容失败，请检查网络连接后重试';
    } finally {
      this.companionLoading = false;
    }
  }

  private async triggerVerifiedTranslation(mode: string): Promise<void> {
    if (this.mid <= 0 || this.translateBusy) { return; }
    this.translateBusy = true;
    try {
      const statusRaw: string = await httpGet(
        `${Store.I.user}/api/v1/subtitles/translation/${this.mid}`,
        Store.I.token
      );
      const statusObj: Record<string, Object> = JSON.parse(statusRaw) as Record<string, Object>;
      if (statusObj['can_translate'] === false) {
        const why: string = typeof statusObj['reason'] === 'string' ? (statusObj['reason'] as string) : '当前无翻译权限或未配置 AI 模型';
        this.flashHostToast(why);
        return;
      }
      const tracks: Object[] = Array.isArray(statusObj['source_tracks'])
        ? (statusObj['source_tracks'] as Object[])
        : (Array.isArray(statusObj['tracks']) ? (statusObj['tracks'] as Object[]) : []);
      let verifiedSid: string = typeof statusObj['recommended_sid'] === 'string' ? (statusObj['recommended_sid'] as string) : '';
      let revision: string = typeof statusObj['revision'] === 'string' ? (statusObj['revision'] as string) : '';
      if (verifiedSid.length === 0 && tracks.length > 0 && typeof tracks[0] === 'object' && tracks[0] !== null) {
        const t0: Record<string, Object> = tracks[0] as Record<string, Object>;
        verifiedSid = typeof t0['sid'] === 'string' ? (t0['sid'] as string)
          : (typeof t0['id'] === 'string' ? (t0['id'] as string) : '');
        if (revision.length === 0 && typeof t0['revision'] === 'string') {
          revision = t0['revision'] as string;
        }
      }
      if (verifiedSid.length === 0) {
        this.flashHostToast('未检测到可核验的外语源字幕轨，暂无法发起 AI 翻译');
        return;
      }
      const body: Record<string, Object> = { 'source_sid': verifiedSid, 'mode': mode };
      if (revision.length > 0) { body['revision'] = revision; }
      const resRaw: string = await httpPost(
        `${Store.I.user}/api/v1/subtitles/translation/${this.mid}`,
        Store.I.token,
        JSON.stringify(body)
      );
      const resObj: Record<string, Object> = JSON.parse(resRaw) as Record<string, Object>;
      if (resObj['ok'] === false) {
        this.flashHostToast(typeof resObj['error'] === 'string' ? (resObj['error'] as string) : '字幕翻译提交未受理');
      } else {
        this.flashHostToast(mode === 'bilingual' ? '双语字幕翻译已受理，完成后可在字幕面板启用' : '中文字幕翻译已受理，完成后可在字幕面板启用');
      }
    } catch (_err) {
      this.flashHostToast('核验或提交字幕翻译失败，请检查模型配置与网络');
    } finally {
      this.translateBusy = false;
    }
  }

  build() {
    Stack({ alignContent: Alignment.TopEnd }) {
      if (this.ready) {
        PlayerView({
          metaIdParam: this.mid,
          numberParam: this.num,
          titleParam: this.ttl,
          keyParam: this.fkey,
          nameParam: this.fname,
          posParam: this.pos,
          modeParam: this.mode,
          autoplay: true,
          pageHost: true,
          exitSignal: this.exitSig,
          onModeChange: (m: string) => {
            this.curMode = m;
          },
          onExited: () => {
            if (this.curMode !== 'portrait') {
              this.exitSig = this.exitSig + 1;
              return;
            }
            router.back();
          }
        })
      }

      // 外层宿主极简浮窗入口（不修改 PlayerView 冻结内核与播控条）
      if (this.ready && this.mid > 0 && !this.companionOpen) {
        Row({ space: 6 }) {
          Text('伴读')
            .fontSize(11)
            .fontColor('#E6BC7B')
            .padding({ left: 9, right: 9, top: 4, bottom: 4 })
            .backgroundColor('#88100D18')
            .borderRadius(12)
            .border({ width: 0.6, color: '#55E6BC7B' })
            .onClick(() => { this.openCompanion(); })
          Text(this.translateBusy ? '核验中…' : 'AI 译字幕')
            .fontSize(11)
            .fontColor('#FFFFFF')
            .padding({ left: 9, right: 9, top: 4, bottom: 4 })
            .backgroundColor('#88100D18')
            .borderRadius(12)
            .border({ width: 0.6, color: '#44FFFFFF' })
            .onClick(() => { this.triggerVerifiedTranslation('zh'); })
        }
        .margin({ top: 14, right: 16 })
      }

      if (this.hostToast.length > 0) {
        Text(this.hostToast)
          .fontSize(12)
          .fontColor('#FFFFFF')
          .padding({ left: 12, right: 12, top: 7, bottom: 7 })
          .backgroundColor('#CC181422')
          .borderRadius(12)
          .margin({ top: 52, right: 16 })
      }

      if (this.companionOpen) {
        Column({ space: 10 }) {
          Row() {
            Text(this.companionTitle.length > 0 ? this.companionTitle : '同屏伴读小说')
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor('#FAF6EE')
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
            Text('关闭')
              .fontSize(12)
              .fontColor('#E6BC7B')
              .padding({ left: 8, right: 4, top: 4, bottom: 4 })
              .onClick(() => { this.companionOpen = false; })
          }
          .width('100%')

          if (this.companionLoading) {
            Column() {
              LoadingProgress().width(24).height(24).color('#E6BC7B')
            }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
          } else if (this.companionError.length > 0) {
            Text(this.companionError)
              .fontSize(12.5)
              .fontColor('#B8B2C2')
              .padding(12)
          } else {
            Scroll() {
              Column({ space: 12 }) {
                ForEach(this.companionPages, (pg: HostStoryPage, idx: number) => {
                  Column({ space: 6 }) {
                    Text(`第 ${idx + 1} 幕 · ${pg.title || ''}`)
                      .fontSize(13.5)
                      .fontWeight(FontWeight.Bold)
                      .fontColor('#E6BC7B')
                      .width('100%')
                    Text(pg.text || '')
                      .fontSize(12.5)
                      .fontColor('#EDE7DB')
                      .lineHeight(20)
                      .width('100%')
                  }
                  .width('100%')
                  .padding(10)
                  .backgroundColor('#18FFFFFF')
                  .borderRadius(10)
                }, (_pg: HostStoryPage, idx: number) => `hsp-${idx}`)
              }
            }
            .layoutWeight(1)
            .width('100%')
          }
        }
        .width('42%')
        .height('100%')
        .padding({ left: 14, right: 14, top: 14, bottom: 14 })
        .backgroundColor('#EB12101A')
        .border({ width: { left: 0.75 }, color: '#44E6BC7B' })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor('#000000')
  }
}
