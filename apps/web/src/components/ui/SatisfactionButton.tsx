import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Flame, RotateCcw, Sparkles } from 'lucide-react';
import { fetchSatisfactionV1, recordSatisfactionV1, undoLatestSatisfactionV1 } from '@/api/averaV1';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import { GlassCapsule } from '@/components/ui/GlassKit';

const LABEL_MODE_KEY = 'avera.satisfaction.labelMode';

export type SatisfactionLabelMode = 'direct' | 'subtle';

export function readSatisfactionLabelMode(): SatisfactionLabelMode {
  try {
    return localStorage.getItem(LABEL_MODE_KEY) === 'subtle' ? 'subtle' : 'direct';
  } catch {
    return 'direct';
  }
}

export function writeSatisfactionLabelMode(mode: SatisfactionLabelMode): void {
  try {
    localStorage.setItem(LABEL_MODE_KEY, mode);
    window.dispatchEvent(new CustomEvent('avera:satisfaction-label-mode', { detail: mode }));
  } catch {
    // ignore storage failures in private windows
  }
}

export function useSatisfactionLabelMode(): [SatisfactionLabelMode, (next: SatisfactionLabelMode) => void] {
  const [mode, setMode] = useState<SatisfactionLabelMode>(() => readSatisfactionLabelMode());
  React.useEffect(() => {
    const onChange = (ev: Event) => {
      const detail = (ev as CustomEvent<SatisfactionLabelMode>).detail;
      if (detail === 'direct' || detail === 'subtle') setMode(detail);
      else setMode(readSatisfactionLabelMode());
    };
    window.addEventListener('avera:satisfaction-label-mode', onChange);
    return () => window.removeEventListener('avera:satisfaction-label-mode', onChange);
  }, []);
  const update = (next: SatisfactionLabelMode) => {
    setMode(next);
    writeSatisfactionLabelMode(next);
  };
  return [mode, update];
}

export const SatisfactionButton: React.FC<{
  canonicalKey: string;
  size?: 'sm' | 'md';
  positionSec?: number;
  durationSec?: number;
  sourceId?: number;
  showUndo?: boolean;
}> = ({ canonicalKey, size = 'md', positionSec = 0, durationSec = 0, sourceId = 0, showUndo = true }) => {
  const qc = useQueryClient();
  const { pushToast } = useApp();
  const [mode] = useSatisfactionLabelMode();
  const [busy, setBusy] = useState(false);
  const [pulse, setPulse] = useState(false);

  const label = mode === 'subtle' ? '心动高光' : '社保';

  const { data } = useQuery({
    queryKey: ['satisfaction', canonicalKey],
    queryFn: () => fetchSatisfactionV1(canonicalKey),
    enabled: Boolean(canonicalKey) && !transport.isDemoMode(),
    staleTime: 30_000,
  });

  if (!canonicalKey || transport.isDemoMode()) return null;

  const count = Number(data?.count || 0);

  const handleMark = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const res = await recordSatisfactionV1(canonicalKey, {
        position_sec: positionSec > 0 ? Math.round(positionSec) : 0,
        duration_sec: durationSec > 0 ? Math.round(durationSec) : 0,
        source_id: sourceId > 0 ? sourceId : 0,
      });
      qc.setQueryData(['satisfaction', canonicalKey], res);
      void qc.invalidateQueries({ queryKey: ['v1-stats-visual'] });
      void qc.invalidateQueries({ queryKey: ['v1-stats-satisfaction'] });
      setPulse(true);
      window.setTimeout(() => setPulse(false), 550);
      const posHint = positionSec >= 60 ? ` · ${Math.round(positionSec / 60)} 分钟` : '';
      pushToast(`${label} +1（累计 ${res.count} 次${posHint}）`, 'accent');
    } catch {
      pushToast(`${label}打卡失败`, 'danger');
    } finally {
      setBusy(false);
    }
  };

  const handleUndo = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (busy || count <= 0) return;
    setBusy(true);
    try {
      const res = await undoLatestSatisfactionV1(canonicalKey);
      qc.setQueryData(['satisfaction', canonicalKey], res);
      void qc.invalidateQueries({ queryKey: ['v1-stats-visual'] });
      void qc.invalidateQueries({ queryKey: ['v1-stats-satisfaction'] });
      pushToast(`已撤回最近一次${label}记录（剩余 ${res.count} 次）`, 'info');
    } catch {
      pushToast('撤回失败', 'danger');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="inline-flex items-center gap-1">
      <GlassCapsule
        size={size}
        active={count > 0}
        disabled={busy}
        onClick={() => void handleMark()}
        title={
          count > 0
            ? `已记录 ${count} 次${label}，再次点击累计 +1（完全自愿，可随时撤回）`
            : `点击记录一次${label}打卡（累计计次，计入个人战报统计）`
        }
        className={pulse ? 'scale-105 ring-2 ring-[rgba(var(--accent-rgb),0.55)] transition-transform' : ''}
      >
        {mode === 'subtle' ? (
          <Sparkles className={`${size === 'sm' ? 'w-3.5 h-3.5' : 'w-4 h-4'} ${count > 0 ? 'text-[var(--gold)]' : 'text-[var(--ink)]'}`} />
        ) : (
          <Flame className={`${size === 'sm' ? 'w-3.5 h-3.5' : 'w-4 h-4'} ${count > 0 ? 'text-rose-400 fill-rose-400/30' : 'text-[var(--ink)]'}`} />
        )}
        <span>{label}</span>
        {count > 0 ? (
          <span className="px-1.5 py-0.5 rounded-full bg-white/15 text-[10px] font-bold tabular-nums leading-none">
            ×{count}
          </span>
        ) : null}
      </GlassCapsule>
      {showUndo && count > 0 ? (
        <button
          type="button"
          disabled={busy}
          onClick={(e) => void handleUndo(e)}
          title={`撤回最近一次${label}记录`}
          aria-label={`撤回最近一次${label}记录`}
          className="p-1.5 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-[var(--stroke)] text-[var(--text-dim)] hover:text-white transition-colors cursor-pointer"
        >
          <RotateCcw className="w-3 h-3" />
        </button>
      ) : null}
    </div>
  );
};
