import { promptAction, router } from '@kit.ArkUI';
import { pasteboard } from '@kit.BasicServicesKit';
import {
  ApiClient, CaretakerDigest, CaretakerIncident, CaretakerJob, CaretakerRun
} from '../common/ApiClient';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Theme } from '../common/Theme';
import { GlassBack, GlassCapsule, PageTitle } from '../view/GlassKit';
import { SettingsAmbientGlow, SettingsRowDivider, SettingsSectionTitle } from '../view/SettingsKit';

/**
 * 自治管家次级详情与处理页（DESIGN_CARETAKER_ECOSYSTEM.md §1）。
 *
 * - 汇总战报与待处理入口（一键跳转刮削收件箱）；
 * - 全部定时守护任务：启停开关、执行窗口离散胶囊（立即/夜间/手动）、立即巡检；
 * - 存疑事件卡：人话原因 + 影响范围 + 建议解法 + 一键复制脱敏诊断包；
 * - 最近巡检记录时间线。
 */
@Entry
@Component
struct CaretakerPage {
  @State digest: CaretakerDigest | undefined = undefined;
  @State loading: boolean = true;
  @State errMsg: string = '';
  @State runningJobId: string = '';
  @StorageProp('amaneTopInset') topInset: number = 30;
  private navStack: NavPathStack = new NavPathStack();

  aboutToAppear(): void {
    this.load();
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
  }

  private async load(): Promise<void> {
    this.loading = true;
    this.errMsg = '';
    try {
      this.digest = await ApiClient.getCaretakerDigest();
    } catch (_err) {
      this.errMsg = '无法读取自治管家数据，请确认已登录并连接 AVera 服务端';
    }
    this.loading = false;
  }

  private toast(msg: string): void {
    try {
      promptAction.showToast({ message: msg, duration: 2000 });
    } catch (_ignored) {
      // ignore
    }
  }

  private async runJob(job: CaretakerJob): Promise<void> {
    if (this.runningJobId.length > 0) {
      return;
    }
    this.runningJobId = job.job_id;
    try {
      await ApiClient.runCaretakerJob(job.job_id);
      this.toast(`${job.name} 已执行巡检`);
      await this.load();
    } catch (_err) {
      this.toast(`执行 ${job.name} 失败（需要管理员权限）`);
    }
    this.runningJobId = '';
  }

  private async updateJob(job: CaretakerJob, enabled: boolean, mode: string): Promise<void> {
    try {
      await ApiClient.updateCaretakerJob(job.job_id, enabled, mode);
      this.toast(`已更新 ${job.name}`);
      await this.load();
    } catch (_err) {
      this.toast('更新任务配置失败（需要管理员权限）');
    }
  }

  private async copyDiagnostics(inc: CaretakerIncident): Promise<void> {
    try {
      const jsonText: string = await ApiClient.getCaretakerIncidentDiagnostics(inc.id);
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, jsonText);
      await pasteboard.getSystemPasteboard().setData(data);
      this.toast('已复制脱敏诊断包，可直接交给 AI 或提 Issue');
    } catch (_err) {
      this.toast('复制诊断包失败（需管理员权限）');
    }
  }

  private scheduleLabel(mode: string): string {
    if (mode === 'immediate') {
      return '实时';
    }
    if (mode === 'night_only') {
      return '夜间';
    }
    return '手动';
  }

  private stateLabel(state: string): string {
    if (state === 'healthy' || state === 'ok') {
      return '正常';
    }
    if (state === 'degraded' || state === 'warning') {
      return '降级';
    }
    if (state === 'breached' || state === 'failed' || state === 'error') {
      return '超时';
    }
    if (state === 'running') {
      return '运行中';
    }
    return '待命';
  }

  private stateColor(state: string): string {
    if (state === 'healthy' || state === 'ok') {
      return '#8EE6B4';
    }
    if (state === 'degraded' || state === 'warning') {
      return Theme.GOLD;
    }
    if (state === 'breached' || state === 'failed' || state === 'error') {
      return Theme.DANGER;
    }
    return Theme.TEXT_DIM;
  }

  private barH(): number {
    return this.topInset + 46;
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 10 }) {
        GlassBack({
          mat: true,
          onTap: () => {
            router.back();
          }
        })
        PageTitle({ text: '自治管家', fs: 18 })
        Blank()
        GlassCapsule({
          label: '用户管理',
          mat: true,
          onTap: () => {
            router.pushUrl({ url: 'pages/UserAdminPage' });
          }
        })
        GlassCapsule({
          label: this.loading ? '刷新中' : '刷新',
          mat: true,
          onTap: () => {
            this.load();
          }
        })
      }
      .height(46)
      .alignItems(VerticalAlign.Center)
      .width('100%')
      .padding({ left: 8, right: Theme.PAGE_PAD })
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.topInset })
  }

  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: this.barH()
    };
  }

  @Builder
  SummaryCard(d: CaretakerDigest) {
    Column({ space: 12 }) {
      Row({ space: 10 }) {
        Column({ space: 2 }) {
          Text(`${d.healthy_jobs} / ${d.total_jobs}`)
            .fontSize(26)
            .fontWeight(FontWeight.Bold)
            .fontColor(Theme.TEXT)
            .fontFeature('"tnum" 1')
          Text('守护任务正常')
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
        }
        .alignItems(HorizontalAlign.Start)

        Blank()

        Row({ space: 6 }) {
          Text(`告警 ${d.open_incidents_count}`)
            .fontSize(11)
            .fontWeight(FontWeight.Medium)
            .fontColor(d.open_incidents_count > 0 ? Theme.DANGER : '#8EE6B4')
            .maxLines(1)
            .padding({ left: 9, right: 9, top: 4, bottom: 4 })
            .backgroundColor(d.open_incidents_count > 0 ? '#24FF5A5A' : '#1E45B075')
            .borderRadius(Theme.R_PILL)
          Text(`刮削存疑 ${d.open_triage_count}`)
            .fontSize(11)
            .fontWeight(FontWeight.Medium)
            .fontColor(d.open_triage_count > 0 ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .maxLines(1)
            .padding({ left: 9, right: 9, top: 4, bottom: 4 })
            .backgroundColor(d.open_triage_count > 0 ? Theme.ACCENT : '#18FFFFFF')
            .borderRadius(Theme.R_PILL)
            .onClick(() => {
              router.pushUrl({ url: 'pages/TriageInboxPage' });
            })
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      Text(d.headline)
        .fontSize(13)
        .lineHeight(19)
        .fontColor(Theme.TEXT_DIM)
        .width('100%')
    }
    .width('100%')
    .padding(16)
    .backgroundColor(Theme.CARD)
    .linearGradient({
      angle: 135,
      colors: [[Theme.accentAlpha(0.16), 0.0], ['#00000000', 0.65]]
    })
    .border({ width: 0.75, color: Theme.inkAlpha(0.36) })
    .borderRadius(18)
    .clip(true)
  }

  @Builder
  IncidentCard(inc: CaretakerIncident) {
    Column({ space: 8 }) {
      Row({ space: 8 }) {
        Text(inc.severity.toUpperCase())
          .fontSize(10)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.DANGER)
          .padding({ left: 7, right: 7, top: 2, bottom: 2 })
          .backgroundColor('#24FF5A5A')
          .borderRadius(Theme.R_PILL)
        Text(inc.job_id)
          .fontSize(12)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .layoutWeight(1)
        Text(inc.created_at.substring(0, 16))
          .fontSize(10)
          .fontColor(Theme.TEXT_FAINT)
          .fontFeature('"tnum" 1')
      }
      .width('100%')

      Text(inc.reason_human)
        .fontSize(13)
        .fontWeight(FontWeight.Medium)
        .fontColor(Theme.TEXT)
        .width('100%')

      if (inc.impact_scope.length > 0) {
        Text(`影响范围：${inc.impact_scope}`)
          .fontSize(11.5)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      }

      if (inc.actionable_fixes.length > 0) {
        Column({ space: 4 }) {
          ForEach(inc.actionable_fixes, (fix: string, idx: number) => {
            Text(`• ${fix}`)
              .fontSize(11.5)
              .fontColor(Theme.ACCENT_INK)
              .width('100%')
          }, (fix: string, idx: number) => `fix-${inc.id}-${idx}-${fix}`)
        }
        .width('100%')
      }

      Row({ space: 8 }) {
        Button('复制脱敏诊断包')
          .height(32)
          .padding({ left: 12, right: 12 })
          .backgroundColor(Theme.CARD_HI)
          .border({ width: 0.75, color: Theme.STROKE_HI })
          .borderRadius(Theme.R_PILL)
          .fontSize(11.5)
          .fontColor(Theme.TEXT)
          .onClick(() => {
            this.copyDiagnostics(inc);
          })
      }
      .width('100%')
    }
    .width('100%')
    .padding(14)
    .backgroundColor(Theme.CARD)
    .border({ width: 0.75, color: '#38FF5A5A' })
    .borderRadius(16)
  }

  @Builder
  JobCard(job: CaretakerJob) {
    Column({ space: 10 }) {
      Row({ space: 10 }) {
        Column({ space: 3 }) {
          Row({ space: 6 }) {
            Text(job.name)
              .fontSize(14)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.TEXT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
            Text(this.stateLabel(job.state))
              .fontSize(10)
              .fontColor(this.stateColor(job.state))
              .maxLines(1)
              .padding({ left: 6, right: 6, top: 2, bottom: 2 })
              .backgroundColor('#14FFFFFF')
              .borderRadius(Theme.R_PILL)
          }
          Text(job.last_summary.length > 0 ? job.last_summary : `SLA ${job.sla_minutes} 分钟 · 等待首次执行`)
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)

        Toggle({ type: ToggleType.Switch, isOn: job.enabled })
          .selectedColor(Theme.ACCENT)
          .onChange((on: boolean) => {
            if (on !== job.enabled) {
              this.updateJob(job, on, job.schedule_mode);
            }
          })
      }
      .width('100%')

      if (job.last_error.length > 0) {
        Text(job.last_error)
          .fontSize(11)
          .fontColor(Theme.DANGER)
          .width('100%')
      }

      Row({ space: 6 }) {
        ForEach(['immediate', 'night_only', 'manual'], (mode: string) => {
          Text(this.scheduleLabel(mode))
            .fontSize(11)
            .fontWeight(job.schedule_mode === mode ? FontWeight.Medium : FontWeight.Normal)
            .fontColor(job.schedule_mode === mode ? Theme.ACCENT_INK : Theme.TEXT_DIM)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(job.schedule_mode === mode ? Theme.accentAlpha(0.22) : Theme.CARD_HI)
            .border({
              width: 0.75,
              color: job.schedule_mode === mode ? Theme.inkAlpha(0.48) : Theme.STROKE
            })
            .borderRadius(Theme.R_PILL)
            .onClick(() => {
              if (job.schedule_mode !== mode) {
                this.updateJob(job, job.enabled, mode);
              }
            })
        }, (mode: string) => `jm-${job.job_id}-${mode}-${job.schedule_mode === mode ? 1 : 0}`)

        Blank()

        Button(this.runningJobId === job.job_id ? '巡检中…' : '立即巡检')
          .height(30)
          .padding({ left: 12, right: 12 })
          .backgroundColor(Color.Transparent)
          .linearGradient(Theme.ctaGradient())
          .fontColor(Theme.ON_ACCENT)
          .fontSize(11.5)
          .fontWeight(FontWeight.Medium)
          .borderRadius(Theme.R_PILL)
          .enabled(this.runningJobId.length === 0)
          .onClick(() => {
            this.runJob(job);
          })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)
    }
    .width('100%')
    .padding(14)
    .backgroundColor(Theme.CARD)
    .border({ width: 0.75, color: Theme.STROKE })
    .borderRadius(16)
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Scroll() {
          Column({ space: 14 }) {
            Column().height(this.barH() + 6)

            if (this.errMsg.length > 0) {
              Text(this.errMsg)
                .fontSize(12.5)
                .fontColor(Theme.DANGER)
                .width('100%')
                .padding(14)
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: '#38FF5A5A' })
                .borderRadius(16)
            } else if (this.loading && this.digest === undefined) {
              Text('正在加载自治管家战报…')
                .fontSize(13)
                .fontColor(Theme.TEXT_DIM)
                .padding({ top: 40 })
            } else if (this.digest !== undefined) {
              this.SummaryCard(this.digest)

              if (this.digest.open_incidents.length > 0) {
                Column({ space: 8 }) {
                  SettingsSectionTitle({
                    title: '待处理告警',
                    hint: `${this.digest.open_incidents.length} 项`,
                    hintColor: Theme.DANGER
                  })
                  ForEach(this.digest.open_incidents, (inc: CaretakerIncident) => {
                    this.IncidentCard(inc)
                  }, (inc: CaretakerIncident) => `inc-${inc.id}-${inc.status}`)
                }
                .width('100%')
              }

              Column({ space: 8 }) {
                SettingsSectionTitle({ title: '自治守护服务', hint: `${this.digest.jobs.length} 项` })
                ForEach(this.digest.jobs, (job: CaretakerJob) => {
                  this.JobCard(job)
                }, (job: CaretakerJob) => `job-${job.job_id}-${job.enabled ? 1 : 0}-${job.schedule_mode}-${job.state}-${this.runningJobId === job.job_id ? 1 : 0}`)
              }
              .width('100%')

              if (this.digest.recent_runs.length > 0) {
                Column({ space: 8 }) {
                  SettingsSectionTitle({ title: '最近执行记录' })
                  Column() {
                    ForEach(this.digest.recent_runs, (r: CaretakerRun, idx: number) => {
                      Column() {
                        if (idx > 0) {
                          SettingsRowDivider({ indent: 14 })
                        }
                        Row({ space: 10 }) {
                          Column({ space: 2 }) {
                            Text(`${r.job_id} · ${r.status}`)
                              .fontSize(12.5)
                              .fontWeight(FontWeight.Medium)
                              .fontColor(this.stateColor(r.status))
                            Text(r.summary || '已完成')
                              .fontSize(11.5)
                              .fontColor(Theme.TEXT_DIM)
                              .maxLines(2)
                              .textOverflow({ overflow: TextOverflow.Ellipsis })
                          }
                          .alignItems(HorizontalAlign.Start)
                          .layoutWeight(1)
                          Text(r.finished_at.length >= 16 ? r.finished_at.substring(5, 16) : r.started_at.substring(5, 16))
                            .fontSize(10)
                            .fontColor(Theme.TEXT_FAINT)
                            .fontFeature('"tnum" 1')
                        }
                        .width('100%')
                        .padding({ left: 14, right: 14, top: 10, bottom: 10 })
                      }
                    }, (r: CaretakerRun) => `run-${r.id}-${r.status}`)
                  }
                  .width('100%')
                  .backgroundColor(Theme.CARD)
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(16)
                  .clip(true)
                }
                .width('100%')
              }
            }
          }
          .width('100%')
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() })
        }
        .width('100%')
        .height('100%')
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
      }
      .width('100%')
      .height('100%')
      .backgroundColor(Theme.BG)
    }
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
    .mode(NavigationMode.Stack)
    .hideBackButton(true)
    .hideToolBar(true)
    .title(this.titleConfig(), { barStyle: BarStyle.STACK })
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
