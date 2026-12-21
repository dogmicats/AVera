import React, { useEffect, useMemo, useState } from 'react';
import { Check, Loader2, Pause, Puzzle, RefreshCw } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { runPluginAction } from '@/api/averaV1';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

export interface PluginBatchRow {
  id: string | number;
  number: string;
  title?: string;
  size_bytes?: number;
  size_text?: string;
  status_label?: string;
  selectable?: boolean;
  selected_default?: boolean;
  badges?: string[];
}

export interface PluginBatchJob {
  running?: boolean;
  total?: number;
  done?: number;
  ok_count?: number;
  skipped?: number;
  failed?: number;
  current_number?: string;
  message?: string;
  recent_log?: string[];
}

interface PluginBatchPreview {
  ok?: boolean;
  error?: string;
  summary?: string;
  message?: string;
  target_label?: string;
  free_gb?: number;
  confirm_label?: string;
  execute_action?: string;
  items?: PluginBatchRow[];
  active_job?: PluginBatchJob | null;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 GB';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  return `${Math.round(bytes / 1024 ** 2)} MB`;
}

export const ActorPluginBatchModal: React.FC<{
  pluginId: string;
  actionId: string;
  title: string;
  actorId: number;
  actorName: string;
  onClose: () => void;
  onCompleted?: () => void;
}> = ({ pluginId, actionId, title, actorId, actorName, onClose, onCompleted }) => {
  const { pushToast } = useApp();
  const navigate = useNavigate();
  const [localSave, setLocalSave] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [data, setData] = useState<PluginBatchPreview | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [job, setJob] = useState<PluginBatchJob | null>(null);

  const loadPreview = async () => {
    setLoading(true);
    try {
      const raw = (await runPluginAction(pluginId, actionId, {
        mode: 'preview',
        actor_id: actorId,
        actor_name: actorName,
      })) as Record<string, unknown>;
      const res = ((raw.result as PluginBatchPreview | undefined) || (raw as PluginBatchPreview));
      setLocalSave(raw.local_save === true);
      setData(res);
      setJob(res.active_job ?? null);
      const initSel = new Set<string>();
      for (const row of res.items || []) {
        if (row.selectable !== false && row.selected_default) {
          initSel.add(String(row.id));
        }
      }
      setSelected(initSel);
    } catch (e) {
      setData({ ok: false, error: e instanceof Error ? e.message : '加载插件预览失败' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadPreview();
  }, [pluginId, actionId, actorId]);

  useEffect(() => {
    if (!job?.running) return;
    const timer = window.setInterval(async () => {
      try {
        const raw = (await runPluginAction(pluginId, actionId, {
          mode: 'status',
          actor_id: actorId,
          actor_name: actorName,
        })) as Record<string, unknown>;
        const res = ((raw.result as PluginBatchPreview | undefined) || (raw as PluginBatchPreview));
        if (raw.ok === false || res.ok === false) {
          window.clearInterval(timer);
          pushToast('进度暂时无法核对，请刷新列表，勿重复提交。', 'info');
          return;
        }
        const nextJob = res.active_job || (res as unknown as PluginBatchJob);
        setJob(nextJob);
        if (!nextJob?.running) {
          window.clearInterval(timer);
          onCompleted?.();
          void loadPreview();
        }
      } catch {
        window.clearInterval(timer);
        pushToast('进度暂时无法核对，请刷新列表，勿重复提交。', 'info');
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [job?.running, pluginId, actionId, actorId]);

  const items = data?.items || [];
  const selectableItems = useMemo(() => items.filter((r) => r.selectable !== false), [items]);
  const selectedBytes = useMemo(
    () => items.reduce((acc, r) => (selected.has(String(r.id)) ? acc + Number(r.size_bytes || 0) : acc), 0),
    [items, selected],
  );

  const toggleRow = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleExecute = async () => {
    if (selected.size === 0 || submitting) return;
    setSubmitting(true);
    try {
      const execId = data?.execute_action || actionId;
      const raw = (await runPluginAction(pluginId, execId, {
        mode: 'execute',
        actor_id: actorId,
        actor_name: actorName,
        item_ids: Array.from(selected),
      })) as Record<string, unknown>;
      const res = ((raw.result as PluginBatchPreview | undefined) || (raw as PluginBatchPreview));
      if (raw.local_save === true) setLocalSave(true);
      if (raw.ok === false || res.ok === false) {
        pushToast(res.error || res.message || '执行失败', 'danger');
      } else {
        pushToast(res.message || `已开始处理 ${selected.size} 部作品`, 'accent');
        if (res.active_job) {
          setJob(res.active_job);
        } else {
          onCompleted?.();
          await loadPreview();
        }
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '执行失败', 'danger');
    } finally {
      setSubmitting(false);
    }
  };

  const handleStop = async () => {
    try {
      const raw = await runPluginAction(pluginId, actionId, { mode: 'stop', actor_id: actorId });
      const result = (raw.result ?? raw) as PluginBatchPreview;
      if (raw.ok === false || result.ok !== true) {
        pushToast(result.error || '停止请求未确认，请刷新列表核对。', 'danger');
        return;
      }
      pushToast('已请求停止当前任务', 'info');
    } catch {
      pushToast('停止请求未确认，请刷新列表核对。', 'danger');
    }
  };

  const pct = job && job.total ? Math.min(100, Math.round(((job.done || 0) / job.total) * 100)) : 0;

  return (
    <GalleryDialog
      title={`${title} · ${actorName}`}
      onClose={onClose}
      tools={
        <GlassCapsule size="sm" disabled={loading} onClick={() => void loadPreview()}>
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> 刷新列表
        </GlassCapsule>
      }
    >
      <div className="space-y-4">
        {loading ? (
          <div className="py-12 flex items-center justify-center gap-2 text-sm text-[var(--text-dim)]">
            <Loader2 className="w-4 h-4 animate-spin text-[var(--ink)]" /> 正在扫描 {actorName} 的可处理影片…
          </div>
        ) : data?.ok === false ? (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 p-4 text-sm text-rose-200">
            {data.error || data.message || '无法加载候选列表'}
          </div>
        ) : (
          <>
            {(data?.summary || data?.target_label) && (
              <div className="rounded-xl bg-white/[0.04] border border-white/10 px-3.5 py-2.5 text-xs text-[var(--text-dim)] flex flex-wrap items-center justify-between gap-2">
                <span>{data.summary || `共找到 ${items.length} 部候选影片`}</span>
                <div className="flex items-center gap-3 tabular-nums">
                  {data.target_label && <span className="text-white/85">目标：{data.target_label}</span>}
                  {typeof data.free_gb === 'number' && (
                    <span className="text-emerald-300">可用空间 {data.free_gb.toFixed(1)} GB</span>
                  )}
                </div>
              </div>
            )}

            {localSave && (
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
                <span>可在本地保存中查看批次、逐笔暂停或取消。</span>
                <GlassCapsule size="sm" onClick={() => { onClose(); navigate('/admin?tab=copies'); }}>
                  管理本地保存
                </GlassCapsule>
              </div>
            )}
            {job && (job.running || (job.done ?? 0) > 0) && (
              <div className="rounded-xl bg-black/30 border border-[var(--accent)]/35 p-3 space-y-2 text-xs">
                <div className="flex items-center justify-between text-white tabular-nums">
                  <span className="flex items-center gap-1.5">
                    {job.running ? <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--ink)]" /> : <Puzzle className="w-3.5 h-3.5 text-emerald-300" />}
                    {localSave && job.running ? '本地保存队列处理中' : job.running ? `正在处理 ${job.current_number || '…'}` : job.message || '处理已完成'}
                  </span>
                  <span>
                    {job.done ?? 0}/{job.total ?? 0} ({pct}%)
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                  <div className="h-full bg-[var(--accent)] transition-all duration-300" style={{ width: `${pct}%` }} />
                </div>
                <div className="flex items-center justify-between text-[11px] text-[var(--text-dim)] tabular-nums">
                  <div className="flex items-center gap-3">
                    <span className="text-emerald-300">成功 {job.ok_count ?? 0}</span>
                    {(job.skipped ?? 0) > 0 && <span>跳过 {job.skipped}</span>}
                    {(job.failed ?? 0) > 0 && <span className="text-rose-300">失败 {job.failed}</span>}
                  </div>
                  {job.running && !localSave && (
                    <button type="button" onClick={() => void handleStop()} className="inline-flex items-center gap-1 text-rose-300 hover:text-rose-200 cursor-pointer">
                      <Pause className="w-3 h-3" /> 停止
                    </button>
                  )}
                </div>
                {!!job.recent_log?.length && (
                  <div className="pt-1.5 border-t border-white/10 space-y-0.5 text-[10px] text-[var(--text-dim)] max-h-24 overflow-y-auto">
                    {job.recent_log.slice(-6).map((l, i) => (
                      <div key={i} className="truncate">{l}</div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {items.length === 0 ? (
              <div className="py-10 text-center text-sm text-[var(--text-dim)]">
                {data?.message || '当前演员暂无符合条件的候选影片'}
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2">
                    <GlassCapsule
                      size="sm"
                      disabled={selectableItems.length === 0 || Boolean(job?.running)}
                      onClick={() => setSelected(new Set(selectableItems.map((r) => String(r.id))))}
                    >
                      全选可选（{selectableItems.length}）
                    </GlassCapsule>
                    <GlassCapsule size="sm" disabled={selected.size === 0 || Boolean(job?.running)} onClick={() => setSelected(new Set())}>
                      清空
                    </GlassCapsule>
                  </div>
                  <span className="text-[var(--text-dim)] tabular-nums">
                    已选 <strong className="text-white">{selected.size}</strong> 部 · 合计{' '}
                    <strong className="text-[var(--ink)]">{formatBytes(selectedBytes)}</strong>
                  </span>
                </div>

                <div className="max-h-[48vh] overflow-y-auto space-y-1.5 pr-1">
                  {items.map((row) => {
                    const key = String(row.id);
                    const disabled = row.selectable === false || Boolean(job?.running);
                    const checked = selected.has(key);
                    return (
                      <button
                        key={key}
                        type="button"
                        disabled={disabled}
                        onClick={() => toggleRow(key)}
                        className={`w-full flex items-center gap-3 rounded-xl px-3 py-2 text-left border transition-colors ${
                          disabled
                            ? 'bg-white/[0.02] border-white/[0.05] opacity-55 cursor-not-allowed'
                            : checked
                              ? 'bg-[var(--accent)]/15 border-[var(--accent)]/60 cursor-pointer'
                              : 'bg-white/[0.03] border-white/10 hover:bg-white/[0.06] cursor-pointer'
                        }`}
                      >
                        <span
                          className={`w-4 h-4 rounded flex items-center justify-center shrink-0 border ${
                            checked ? 'bg-[var(--accent)] border-[var(--accent)] text-white' : 'border-white/30'
                          }`}
                        >
                          {checked && <Check className="w-3 h-3" />}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-semibold text-white shrink-0">{row.number}</span>
                            {!!row.badges?.length &&
                              row.badges.slice(0, 3).map((b) => (
                                <span key={b} className="text-[10px] px-1.5 py-0.5 rounded bg-white/10 text-[var(--text-secondary)]">
                                  {b}
                                </span>
                              ))}
                            {row.status_label && (
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-white/[0.06] text-[var(--text-dim)]">
                                {row.status_label}
                              </span>
                            )}
                          </div>
                          {row.title && <div className="text-[11px] text-[var(--text-dim)] truncate mt-0.5">{row.title}</div>}
                        </div>
                        <span className="text-xs text-[var(--text-dim)] tabular-nums shrink-0">
                          {row.size_text || (row.size_bytes ? formatBytes(row.size_bytes) : '')}
                        </span>
                      </button>
                    );
                  })}
                </div>

                <div className="flex items-center justify-end gap-2 pt-2 border-t border-white/10">
                  <GlassCapsule size="sm" onClick={onClose}>关闭</GlassCapsule>
                  <PrimaryCta
                    size="sm"
                    disabled={selected.size === 0 || submitting || Boolean(job?.running)}
                    onClick={() => void handleExecute()}
                  >
                    {submitting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                    {data?.confirm_label || '开始处理'}（{selected.size} 部 · {formatBytes(selectedBytes)}）
                  </PrimaryCta>
                </div>
              </>
            )}
          </>
        )}
      </div>
    </GalleryDialog>
  );
};
