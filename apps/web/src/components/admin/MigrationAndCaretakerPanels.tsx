import React, { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  ClipboardCopy,
  HardDrive,
  PauseCircle,
  Play,
  RefreshCw,
  Sparkles,
  Users,
} from 'lucide-react';
import {
  cancelMediaSlim,
  fetchCaretakerDigest,
  fetchIncidentDiagnostics,
  fetchMediaSlimProgress,
  mergeCaretakerActors,
  runCaretakerJob,
  startMediaSlim,
  updateCaretakerJob,
  type MediaSlimProgress,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import {
  EXTERNAL_HARNESS_OPTIONS,
  handoffToExternalHarness,
  loadExternalHarnessConfig,
  saveExternalHarnessConfig,
  type ExternalHarnessConfig,
  type ExternalHarnessId,
} from '@/adapters/harness';
import { copyToClipboard } from '@/utils/clipboard';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
export { MigrationWizardPanel } from '@/components/admin/MigrationWizardPanel';

export const MediaSlimmerCard: React.FC = () => {
  const { pushToast } = useApp();
  const [prog, setProg] = useState<MediaSlimProgress | null>(null);
  const [busy, setBusy] = useState(false);

  const poll = async () => {
    try {
      const p = await fetchMediaSlimProgress();
      setProg(p);
      return p;
    } catch {
      return null;
    }
  };

  useEffect(() => {
    void poll();
  }, []);

  useEffect(() => {
    if (!prog?.running) return;
    const id = window.setInterval(() => {
      void poll();
    }, 1800);
    return () => window.clearInterval(id);
  }, [prog?.running]);

  const pct = Math.max(0, Math.min(100, Number(prog?.percent || 0)));
  const savedGb =
    typeof prog?.saved_gb === 'number'
      ? prog.saved_gb
      : typeof prog?.saved_bytes === 'number'
        ? prog.saved_bytes / (1024 * 1024 * 1024)
        : 0;

  return (
    <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-white flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 剧照与缓存无损瘦身（WebP 轻量压缩）
          </div>
          <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
            清理孤儿/重复图并将老旧大体积 JPG 转为高清 WebP，不影响全部剧照与向量检索
          </div>
        </div>
        <div className="flex items-center gap-2">
          {prog?.running ? (
            <GlassCapsule
              size="sm"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await cancelMediaSlim();
                  pushToast('已发送安全暂停信号，正在收尾当前文件', 'info');
                  await poll();
                } finally {
                  setBusy(false);
                }
              }}
            >
              <PauseCircle className="w-3.5 h-3.5" /> 安全暂停
            </GlassCapsule>
          ) : (
            <PrimaryCta
              size="sm"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await startMediaSlim();
                  if (r.progress) setProg(r.progress);
                  else await poll();
                  pushToast('后台无损瘦身已启动（刷新页面不会中断）', 'accent');
                } catch (e) {
                  pushToast(e instanceof Error ? e.message : '启动瘦身失败', 'danger');
                } finally {
                  setBusy(false);
                }
              }}
            >
              <HardDrive className="w-3.5 h-3.5" /> 开始无损瘦身
            </PrimaryCta>
          )}
        </div>
      </div>

      {prog && (prog.running || prog.status === 'done' || prog.status === 'cancelled' || (prog.converted || 0) > 0) ? (
        <div className="space-y-1.5 text-[11px]">
          <div className="flex items-center justify-between text-[var(--text-dim)]">
            <span>{prog.phase_label || (prog.running ? '正在压缩剧照…' : prog.status === 'done' ? '瘦身已完成' : '已安全暂停')}</span>
            <span className="tabular-nums text-white font-semibold">
              {pct.toFixed(0)}% · 已省 {savedGb.toFixed(2)} GB
            </span>
          </div>
          <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
            <div
              className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--ink)] transition-all duration-300"
              style={{ width: `${pct}%` }}
            />
          </div>
          <div className="text-[10px] text-[var(--text-faint)] flex flex-wrap gap-3 tabular-nums">
            <span>已扫：{prog.scanned ?? 0}{prog.total ? ` / ${prog.total}` : ''}</span>
            <span>转 WebP：{prog.converted ?? 0} 张</span>
            <span>清孤儿/重复：{prog.removed_orphans ?? 0} 张</span>
          </div>
        </div>
      ) : null}
    </div>
  );
};


export const CaretakerPanel: React.FC = () => {
  const qc = useQueryClient();
  const { pushToast } = useApp();
  const [runningJob, setRunningJob] = useState('');
  const [diagModal, setDiagModal] = useState<{ title: string; json: string } | null>(null);
  const [harnessCfg, setHarnessCfg] = useState<ExternalHarnessConfig>(() => loadExternalHarnessConfig());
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
            title="有任务需要处理"
            badge={`${incidents.length} 条`}
            subtitle="每条先说明原因和影响，可按需重试或查看排障报告"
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
                      <ClipboardCopy className="w-3 h-3" /> 排障报告
                    </GlassCapsule>
                  </div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">原因</div>
                    <div className="text-white/90 mt-0.5">{inc.reason || '原因暂未确认'}</div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">影响范围</div>
                    <div className="text-white/90 mt-0.5">{inc.impact || '暂时无法确认影响范围'}</div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">处理建议</div>
                    <div className="text-[var(--ink)] mt-0.5">{inc.fix_hint || '可尝试「立即重试」，若仍未恢复可查看「排障报告」'}</div>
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
                        {j.schedule_label || (
                          j.schedule_mode === 'manual'
                            ? '仅手动触发'
                            : j.sla_minutes >= 1440
                              ? `每 ${Math.round(j.sla_minutes / 1440)} 天自动运行`
                              : j.sla_minutes >= 60
                                ? `每 ${Math.round(j.sla_minutes / 60)} 小时自动运行`
                                : `每 ${j.sla_minutes} 分钟自动运行`
                        )}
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
          title="合并同一演员的多个名字"
          subtitle="把演员的曾用名或不同译名合并到同一个名字下，作品、收藏与关系一并归拢"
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
            <Users className="w-3.5 h-3.5" /> 确认合并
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
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-sm font-bold text-white">排障报告（已隐藏隐私） · {diagModal.title}</div>
              <div className="flex flex-wrap items-center gap-1.5">
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const ok = await copyToClipboard(diagModal.json);
                    pushToast(ok ? '已复制排障报告（不含隐私信息），可直接发给 AI 助手排障' : '复制失败，请手动复制', ok ? 'accent' : 'danger');
                  }}
                >
                  <ClipboardCopy className="w-3.5 h-3.5" /> 复制报告
                </GlassCapsule>
              </div>
            </div>
            <pre className="p-4 rounded-xl bg-black/50 text-[11px] text-[var(--text-dim)] max-h-[55vh] overflow-auto">
              {diagModal.json}
            </pre>
            <details className="text-xs text-[var(--text-dim)] pt-1 border-t border-[var(--stroke)]">
              <summary className="cursor-pointer hover:text-white transition-colors">发送到本地开发工具（高级）</summary>
              <div className="mt-2.5 flex flex-wrap items-center gap-2">
                <select
                  value={harnessCfg.preset}
                  onChange={(e) => {
                    const next: ExternalHarnessConfig = {
                      ...harnessCfg,
                      preset: e.target.value as ExternalHarnessId,
                    };
                    setHarnessCfg(next);
                    saveExternalHarnessConfig(next);
                  }}
                  className="px-2.5 py-1.5 rounded-lg bg-white/10 border border-[var(--stroke)] text-xs text-white focus:outline-none"
                >
                  {EXTERNAL_HARNESS_OPTIONS.map((opt) => (
                    <option key={opt.id} value={opt.id} className="bg-[#161215]">
                      {opt.label}
                    </option>
                  ))}
                </select>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const res = await handoffToExternalHarness(
                      {
                        title: `排障交接：${diagModal.title}`,
                        route: typeof window !== 'undefined' ? window.location.pathname + window.location.search : '',
                        diagnosticJson: diagModal.json,
                      },
                      harnessCfg,
                    );
                    if (res.launched) {
                      pushToast(`已复制排障报告并打开 ${res.label}`, 'accent');
                    } else if (res.copied) {
                      pushToast('已复制排障报告，可直接粘贴给 AI 助手', 'accent');
                    } else {
                      pushToast('复制失败，请手动选中复制', 'danger');
                    }
                  }}
                >
                  <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 交给本地开发工具 ↗
                </GlassCapsule>
              </div>
            </details>
          </div>
        </div>
      ) : null}
    </div>
  );
};
