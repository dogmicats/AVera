import { useState } from 'react';
import { performVisionAction, type VisionAction, type VisionStatus } from '@/api/visionEngine';

interface Props {
  status?: VisionStatus;
  refresh: () => Promise<unknown>;
}

export function VisionEngine({ status, refresh }: Props) {
  const [confirm, setConfirm] = useState<'install' | 'uninstall' | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  if (!status?.hardware) return null;

  const dl = status.download;
  const size = Math.ceil((dl?.bytes_total || 0) / 1048576);
  const existing = status.model_source === 'existing';
  const isRunning = status.backfilling || status.backfill?.running;
  const action = async (command: VisionAction) => {
    if (busy) return;
    setBusy(true);
    setConfirm(null);
    setMessage('');
    try {
      const after = await performVisionAction(command);
      if (after.ok === false) setMessage(after.error || '操作未完成，请重试。');
      else if (command === 'uninstall') setMessage('已移除模型。剧照和已经分析的内容都在。');
      else if (command === 'stop-download') setMessage(after.download?.downloading ? '正在停止下载…' : '下载已停止');
      await refresh();
    } catch {
      setMessage('暂时无法连接服务器，请刷新状态后重试。');
    } finally {
      setBusy(false);
    }
  };
  const pct = Math.max(0, Math.min(100, dl?.pct ?? 0));
  const note = status.ready
    ? [existing ? '沿用已有模型，只读使用' : '已安装 SigLIP 2',
       status.cpu_faster ? '实测 CPU 更快，已自动切换' : (status.loaded ? '已载入' : '按需载入')].join(' · ')
    : status.reason;
  const control = 'rounded-full px-3 py-1.5 text-xs border border-[var(--stroke)] text-[var(--ink)] hover:border-[var(--ink)] disabled:opacity-50';
  return (
    <div className="rounded-2xl border border-[var(--stroke)] px-3 py-3 text-xs leading-relaxed space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-[var(--ink)] font-semibold">
          {status.external_configured ? '优先使用已连接的视觉服务' : status.ready ? '本地语义找图' : '轻量找图'}
        </span>
        <span className="text-[var(--text-dim)]">{status.external_configured && '本地备用 · '}{status.active_tier_label}</span>
      </div>
      {note && <p className="text-[var(--text-dim)]">{note}</p>}
      {dl?.downloading ? (
        <div className="flex flex-wrap items-center gap-2">
          <progress className="flex-1 min-w-16 accent-[var(--accent)]" value={pct} max={100} />
          <span role="status">下载中 {pct}%</span>
          <button type="button" className={control} disabled={busy} onClick={() => action('stop-download')}>取消下载</button>
        </div>
      ) : confirm ? (
        <div className="space-y-2">
          <p>{confirm === 'install'
            ? `在运行 AVera 的设备上下载约 ${size} MB。完成后可用文字找画面，不需要大模型密钥。已有剧照可分批补齐。`
            : `仅移除 AVera 下载的模型，释放约 ${status.model_mb} MB。保留剧照和索引，可继续轻量找图。`}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={control} disabled={busy || (confirm === 'uninstall' && isRunning)}
              onClick={() => action(confirm)}>{confirm === 'install' ? '确认下载' : '确认移除'}</button>
            <button type="button" className={control} onClick={() => setConfirm(null)}>取消</button>
          </div>
        </div>
      ) : !status.files_ready && !!status.hardware.tiers?.length ? (
        <button type="button" className={control} disabled={busy} onClick={() => setConfirm('install')}>
          {dl?.error ? '重新下载' : '启用本地语义找图'} · {size} MB
        </button>
      ) : status.model_source === 'managed' ? (
        <button type="button" className={control} disabled={busy || isRunning} onClick={() => setConfirm('uninstall')}>
          {isRunning ? '暂停补齐后可移除模型' : '移除本地模型'}
        </button>
      ) : null}
      {(message || dl?.error) && <p role="status" className="text-[var(--ink)]">{message || dl?.error}</p>}
    </div>
  );
}
