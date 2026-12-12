import React, { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  ArrowRightLeft,
  CheckCircle2,
  ClipboardCopy,
  Play,
  RefreshCw,
  ShieldCheck,
  Users,
} from 'lucide-react';
import {
  fetchCaretakerDigest,
  fetchIncidentDiagnostics,
  mergeCaretakerActors,
  runCaretakerJob,
  runMigrationDryRun,
  runMigrationExecute,
  runMigrationIncremental,
  updateCaretakerJob,
  type MigrationResult,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

const TABLE_LABELS: Record<string, string> = {
  favorites: '收藏影片',
  history: '观看进度',
  watch_later: '稍后再看',
  user_ratings: '个人评分',
  user_comments: '我的影评',
  annotations: '时间轴亮点',
  collections: '自建片单',
  collection_items: '片单关联条目',
  meta_override: '手工修改锁定',
  subtitle_owned: '外挂字幕记录',
  media_palettes: '动态氛围色卡',
  media_chapters: '已拆解剧情章节',
  story_scripts: '轻小说脚本',
  pending_pick: '待选与忽略清单',
  translations_backfill: '已翻译缓存',
};

export const MigrationWizardPanel: React.FC = () => {
  const { capabilities, pushToast } = useApp();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [legacyDir, setLegacyDir] = useState(capabilities?.storage?.default_legacy_dir || '');
  const [legacyUserDir, setLegacyUserDir] = useState(capabilities?.storage?.default_legacy_user_dir || '');
  const [translationsDb, setTranslationsDb] = useState('');
  const [linkMode, setLinkMode] = useState<'copy' | 'hardlink'>('copy');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<MigrationResult | null>(null);
  const [errMsg, setErrMsg] = useState('');

  useEffect(() => {
    if (!legacyDir && capabilities?.storage?.default_legacy_dir) {
      setLegacyDir(capabilities.storage.default_legacy_dir);
    }
    if (!legacyUserDir && capabilities?.storage?.default_legacy_user_dir) {
      setLegacyUserDir(capabilities.storage.default_legacy_user_dir);
    }
  }, [capabilities, legacyDir, legacyUserDir]);

  const execute = async (kind: 'dry' | 'run' | 'inc') => {
    if (!legacyDir.trim()) {
      setErrMsg('请填写旧版 Amane 数据目录路径（只读读取，绝不改动旧库）');
      return;
    }
    setBusy(true);
    setErrMsg('');
    try {
      const payload = {
        legacy_dir: legacyDir.trim(),
        legacy_user_dir: legacyUserDir.trim(),
        translations_db_path: translationsDb.trim(),
        link_mode: linkMode,
      };
      const res =
        kind === 'dry'
          ? await runMigrationDryRun(payload)
          : kind === 'run'
            ? await runMigrationExecute(payload)
            : await runMigrationIncremental(payload);
      setResult(res);
      if (kind === 'dry') {
        setStep(2);
        pushToast('干跑体检完成，请核对下方数据对账后进入第 2 步执行迁移', 'accent');
      } else if (kind === 'run') {
        setStep(3);
        pushToast('旧版 Amane 全量无痛迁移已完成！', 'accent');
      } else {
        pushToast('增量追平完成（幂等去重，旧数据零损失）', 'accent');
      }
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : '迁移执行失败');
    } finally {
      setBusy(false);
    }
  };

  const counts = (result?.tables || result?.summary || {}) as Record<string, unknown>;

  return (
    <div className="space-y-6">
      <div className="glass-card p-6 space-y-5">
        <SectionHeader
          title="旧版 Amane 三步无痛迁移向导"
          subtitle="全程只读旧版数据库与媒体目录（含多库转正、手工封面、外挂字幕、AI 章节与翻译缓存），支持随时增量追平"
        />

        {/* 三步进度条 */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {[
            { n: 1, title: '1. 干跑体检（零写入）', desc: '只读核对旧库影片数、收藏、进度、字幕与 AI 章节' },
            { n: 2, title: '2. 一键全量迁移', desc: '幂等转入 AVera 双库，自动隔离资产与原片只读挂载' },
            { n: 3, title: '3. 随时增量追平', desc: '并行验收期间旧服有新观看记录？随时一键追平' },
          ].map((s) => {
            const active = step === s.n;
            const done = step > s.n;
            return (
              <div
                key={s.n}
                className={[
                  'p-4 rounded-2xl border transition-colors',
                  active
                    ? 'bg-[rgba(var(--accent-rgb),0.18)] border-[rgba(var(--ink-rgb),0.55)] edge-light edge-light-accent'
                    : done
                      ? 'bg-emerald-500/10 border-emerald-400/35'
                      : 'bg-white/[0.03] border-[var(--stroke)]',
                ].join(' ')}
              >
                <div className="flex items-center gap-2 text-xs font-bold text-white">
                  {done ? <CheckCircle2 className="w-4 h-4 text-emerald-400" /> : null}
                  <span>{s.title}</span>
                </div>
                <p className="text-[11px] text-[var(--text-dim)] mt-1 leading-relaxed">{s.desc}</p>
              </div>
            );
          })}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
          <div>
            <label className="block text-[var(--text-dim)] mb-1">旧版 amane 数据目录（含 amane.db）</label>
            <input
              value={legacyDir}
              onChange={(e) => setLegacyDir(e.target.value)}
              placeholder="/legacy-amane/data 或 F:\...\amane\data"
              className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--ink)]"
            />
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">旧版 amane-user 数据目录（含 user.db）</label>
            <input
              value={legacyUserDir}
              onChange={(e) => setLegacyUserDir(e.target.value)}
              placeholder="/legacy-amane-user/data（留空自动探测）"
              className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--ink)]"
            />
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">可选 translations.db 翻译缓存路径</label>
            <input
              value={translationsDb}
              onChange={(e) => setTranslationsDb(e.target.value)}
              placeholder="可选：留空则自动在旧目录查找"
              className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--ink)]"
            />
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">派生图片/字幕迁移方式</label>
            <div className="flex gap-2 pt-1">
              <GlassCapsule size="sm" active={linkMode === 'copy'} onClick={() => setLinkMode('copy')}>
                安全复制 (copy)
              </GlassCapsule>
              <GlassCapsule size="sm" active={linkMode === 'hardlink'} onClick={() => setLinkMode('hardlink')}>
                同卷硬链 (hardlink)
              </GlassCapsule>
            </div>
          </div>
        </div>

        {errMsg ? (
          <div className="p-3 rounded-xl bg-[rgba(255,90,90,0.12)] border border-[rgba(255,90,90,0.3)] text-xs text-[var(--danger)]">
            {errMsg}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center gap-2.5">
          {step === 1 ? (
            <PrimaryCta size="sm" disabled={busy} onClick={() => void execute('dry')}>
              <ShieldCheck className="w-3.5 h-3.5" /> {busy ? '体检中…' : '第 1 步：干跑体检（零写入）'}
            </PrimaryCta>
          ) : (
            <GlassCapsule size="sm" disabled={busy} onClick={() => void execute('dry')}>
              重新干跑体检
            </GlassCapsule>
          )}
          {step === 2 ? (
            <PrimaryCta size="sm" disabled={busy} onClick={() => void execute('run')}>
              <ArrowRightLeft className="w-3.5 h-3.5" /> {busy ? '迁移中…' : '第 2 步：确认执行全量迁移'}
            </PrimaryCta>
          ) : (
            <GlassCapsule size="sm" disabled={busy} onClick={() => void execute('run')}>
              执行全量迁移
            </GlassCapsule>
          )}
          <GlassCapsule size="sm" disabled={busy} onClick={() => void execute('inc')}>
            <RefreshCw className="w-3.5 h-3.5" /> 第 3 步：增量追平最新进度
          </GlassCapsule>
        </div>

        {result ? (
          <div className="pt-4 border-t border-[var(--stroke)] space-y-3">
            <div className="text-xs font-semibold text-[var(--ink)]">
              {result.dry_run ? '干跑预检对账单（未写入正式库）' : '迁移结果对账单'}
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 gap-2.5">
              {Object.entries(counts).map(([k, v]) => (
                <div key={k} className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                  <div className="text-[11px] text-[var(--text-faint)] truncate">{TABLE_LABELS[k] || k}</div>
                  <div className="text-lg font-bold text-white mt-0.5 tabular-nums">{String(v)}</div>
                </div>
              ))}
            </div>
            {Array.isArray(result.warnings) && result.warnings.length > 0 ? (
              <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-400/30 text-xs text-amber-200 space-y-1">
                {result.warnings.map((w, i) => (
                  <div key={i}>• {w}</div>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
};

export const CaretakerPanel: React.FC = () => {
  const qc = useQueryClient();
  const { pushToast } = useApp();
  const [runningJob, setRunningJob] = useState('');
  const [diagModal, setDiagModal] = useState<{ title: string; json: string } | null>(null);
  const [mergeSrc, setMergeSrc] = useState('');
  const [mergeDst, setMergeDst] = useState('');

  const { data: digest, refetch, isLoading } = useQuery({
    queryKey: ['v1-caretaker-digest'],
    queryFn: fetchCaretakerDigest,
  });

  const handleRun = async (jobId: string, name: string) => {
    setRunningJob(jobId);
    try {
      const res = await runCaretakerJob(jobId);
      pushToast(`管家任务「${name}」已完成：${String(res.summary || '成功')}`, 'accent');
      await refetch();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : `任务 ${name} 执行失败`, 'danger');
    } finally {
      setRunningJob('');
    }
  };

  const openDiagnostics = async (id: number, title: string) => {
    try {
      const d = await fetchIncidentDiagnostics(id);
      setDiagModal({ title, json: JSON.stringify(d, null, 2) });
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '拉取脱敏诊断包失败', 'danger');
    }
  };

  const jobs = digest?.jobs ?? [];
  const incidents = digest?.open_incidents ?? [];

  return (
    <div className="space-y-6">
      {/* 一级战报卡 */}
      <div className="glass-card p-6 flex flex-wrap items-center justify-between gap-4 border-[var(--stroke-hi)]">
        <div className="space-y-1">
          <div className="inline-flex items-center gap-2 text-xs font-semibold text-[var(--ink)]">
            <Activity className="w-4 h-4" /> 片库自治管家 · 实时健康战报
          </div>
          <div className="text-lg font-bold text-white">
            {isLoading ? '正在拉取管家战报…' : digest?.headline || '系统运行平稳，全部定时任务正常'}
          </div>
          <div className="text-xs text-[var(--text-dim)]">
            已纳管 {jobs.length} 项自治任务 · 当前待处理异常 {incidents.length} 条
          </div>
        </div>
        <GlassCapsule size="sm" onClick={() => void refetch()}>
          <RefreshCw className="w-3.5 h-3.5" /> 刷新战报
        </GlassCapsule>
      </div>

      {/* 异常事件四元组（人话原因 + 影响范围 + 一键解法 + 脱敏 MCP 诊断交接） */}
      {incidents.length > 0 ? (
        <div className="glass-card p-6 space-y-4 border-amber-400/35">
          <SectionHeader
            title="待处理异常与 SLA 看门狗告警"
            badge={`${incidents.length} 条`}
            subtitle="遵循可行动异常原则：每条均附人话原因、影响范围、一键解法与脱敏 MCP 交接包"
          />
          <div className="space-y-3">
            {incidents.map((inc) => (
              <div key={inc.id} className="p-4 rounded-2xl bg-[rgba(255,90,90,0.08)] border border-[rgba(255,90,90,0.28)] space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-sm font-bold text-white">
                    <AlertTriangle className="w-4 h-4 text-[var(--danger)]" />
                    <span>{inc.title}</span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/10 text-[var(--text-dim)]">
                      {inc.job_id}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <GlassCapsule size="sm" onClick={() => void handleRun(inc.job_id, inc.title)}>
                      <Play className="w-3 h-3" /> 立即重试
                    </GlassCapsule>
                    <GlassCapsule size="sm" onClick={() => void openDiagnostics(inc.id, inc.title)}>
                      <ClipboardCopy className="w-3 h-3" /> 脱敏 MCP 诊断包
                    </GlassCapsule>
                  </div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">人话原因</div>
                    <div className="text-white/90 mt-0.5">{inc.reason || '任务超时或上游不可达'}</div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">影响范围</div>
                    <div className="text-white/90 mt-0.5">{inc.impact || '仅影响该后台例行维护，不影响正常观影'}</div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">推荐解法</div>
                    <div className="text-[var(--ink)] mt-0.5">{inc.fix_hint || '检查代理通道或点击右侧「立即重试」'}</div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* 7 大内置真执行自治任务 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader title="自治管家任务队列" subtitle="支持独立启停、查看上次执行摘要与手动一键触发" />
        {jobs.length === 0 ? (
          <EmptyGlassState title="暂无自治任务记录" />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {jobs.map((j) => {
              const on = Boolean(j.enabled);
              const isRed = j.status === 'red' || j.status === 'error' || j.status === 'overdue';
              return (
                <div key={j.job_id} className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span
                          className={`w-2 h-2 rounded-full ${
                            isRed ? 'bg-[var(--danger)]' : on ? 'bg-emerald-400' : 'bg-zinc-500'
                          }`}
                        />
                        <span className="text-sm font-semibold text-white">{j.name}</span>
                      </div>
                      <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
                        SLA: {j.sla_minutes} 分钟 · 调度：{j.schedule_mode}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <GlassCapsule
                        size="sm"
                        active={on}
                        onClick={async () => {
                          await updateCaretakerJob(j.job_id, { enabled: !on });
                          pushToast(`${j.name} 已${on ? '暂停' : '启用'}`, 'accent');
                          void qc.invalidateQueries({ queryKey: ['v1-caretaker-digest'] });
                        }}
                      >
                        {on ? '已启用' : '已停用'}
                      </GlassCapsule>
                      <PrimaryCta
                        size="sm"
                        disabled={runningJob === j.job_id}
                        onClick={() => void handleRun(j.job_id, j.name)}
                      >
                        <Play className="w-3 h-3 fill-current" /> {runningJob === j.job_id ? '运行中' : '立即执行'}
                      </PrimaryCta>
                    </div>
                  </div>
                  {j.last_summary ? (
                    <div className="text-xs text-[var(--text-dim)] bg-black/25 px-3 py-2 rounded-xl">
                      {j.last_summary}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 异名演员无损归并 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="异名演员无损归并"
          subtitle="将曾用名/日汉异名演员全部作品、收藏与关系无损归并到规范主名"
        />
        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          <input
            value={mergeSrc}
            onChange={(e) => setMergeSrc(e.target.value)}
            placeholder="源异名（如：河北彩花）"
            className="px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-56"
          />
          <span className="text-[var(--text-faint)]">→ 归并至 →</span>
          <input
            value={mergeDst}
            onChange={(e) => setMergeDst(e.target.value)}
            placeholder="目标主名（如：河北彩伽）"
            className="px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-56"
          />
          <PrimaryCta
            size="sm"
            disabled={!mergeSrc.trim() || !mergeDst.trim()}
            onClick={async () => {
              try {
                const res = await mergeCaretakerActors(mergeSrc.trim(), mergeDst.trim());
                pushToast(`归并完成：更新 ${String(res.updated_items ?? 0)} 部作品`, 'accent');
                setMergeSrc('');
                setMergeDst('');
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '演员归并失败', 'danger');
              }
            }}
          >
            <Users className="w-3.5 h-3.5" /> 执行无损归并
          </PrimaryCta>
        </div>
      </div>

      {diagModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setDiagModal(null)}
        >
          <div
            className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="text-sm font-bold text-white">脱敏 MCP 诊断交接包 · {diagModal.title}</div>
              <GlassCapsule
                size="sm"
                onClick={() => {
                  void navigator.clipboard?.writeText(diagModal.json);
                  pushToast('已复制脱敏诊断包，可直接粘贴给 AI 助手排障', 'accent');
                }}
              >
                <ClipboardCopy className="w-3.5 h-3.5" /> 复制 JSON
              </GlassCapsule>
            </div>
            <pre className="p-4 rounded-xl bg-black/50 text-[11px] text-[var(--text-dim)] max-h-[55vh] overflow-auto">
              {diagModal.json}
            </pre>
          </div>
        </div>
      ) : null}
    </div>
  );
};
