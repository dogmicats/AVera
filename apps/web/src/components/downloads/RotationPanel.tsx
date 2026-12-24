import { useState } from 'react';
import { RefreshCw, Zap } from 'lucide-react';
import { compareLinks, type Alternatives, type DownloadTask, changeRotation, type Schedule, type RotationLane } from '../../api/downloads';

function LaneStrip({
  lane,
  stalledCount,
  busy,
  active,
  onPickStalled,
  refresh,
}: {
  lane: RotationLane;
  stalledCount: number;
  busy: boolean;
  active: string | null;
  onPickStalled: () => void;
  refresh: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function toggleAutoSkip(enable: boolean, backup: boolean) {
    if (busy || saving) return;
    setSaving(true);
    setError('');
    try {
      await changeRotation(lane, enable, backup);
      refresh();
    } catch {
      setError('设置失败，请刷新后重试');
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
      <div className="flex flex-wrap items-center gap-2 min-w-0">
        {(() => {
          const busyN = typeof lane.busy === 'number' ? lane.busy : 0;
          const waitN = typeof lane.waiting === 'number' ? lane.waiting : 0;
          const quotaN = typeof lane.waiting_quota === 'number' ? lane.waiting_quota : 0;
          const dotColor =
            busyN > 0
              ? 'bg-emerald-400'
              : quotaN > 0
                ? 'bg-[var(--gold)]'
                : waitN > 0
                  ? 'bg-[var(--ink)]'
                  : 'bg-white/25';
          return (
            <div className="inline-flex items-center gap-2 rounded-full bg-white/[0.04] border border-white/[0.08] px-3 py-1">
              <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${dotColor}`} />
              <span className="font-semibold text-white">
                {lane.name.replace(/\s*[（(]OpenList[)）]/gi, '').trim()}
              </span>
              {busyN > 0 || waitN > 0 ? (
                <span className="text-[var(--text-dim)] tabular-nums">
                  {busyN} 下载{waitN > 0 ? ` · ${waitN} 排队` : ''}
                  {quotaN > 0 ? <span className="ml-1 text-[var(--gold)]">· {quotaN} 等额度</span> : null}
                </span>
              ) : quotaN > 0 ? (
                <span className="text-[var(--gold)] tabular-nums">等额度 {quotaN}</span>
              ) : (
                <span className="text-white/35">空闲</span>
              )}
            </div>
          );
        })()}
        {stalledCount > 0 && (
          <button
            type="button"
            disabled={busy}
            onClick={onPickStalled}
            className="inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors disabled:opacity-50 cursor-pointer"
            style={
              active === 'group-stalled'
                ? {
                    borderColor: 'var(--gold)',
                    backgroundColor: 'var(--gold)',
                    color: 'var(--bg-root)',
                  }
                : {
                    borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                    color: 'var(--gold)',
                  }
            }
          >
            <span>{stalledCount} 卡在 0%</span>
          </button>
        )}
      </div>

      {!lane.unsupported && (
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={saving || busy || (!lane.enabled && !lane.available)}
            title="超过 1 小时仍卡在 0% 且后面有排队时，自动取消让后面的先下"
            onClick={() => void toggleAutoSkip(!lane.enabled, lane.backup)}
            className="inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-medium transition-colors disabled:opacity-50 cursor-pointer"
            style={
              lane.enabled
                ? {
                    borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                    color: 'var(--gold)',
                  }
                : {
                    borderColor: 'rgba(255,255,255,0.08)',
                    backgroundColor: 'rgba(255,255,255,0.03)',
                    color: 'var(--text-dim)',
                  }
            }
          >
            <Zap className="h-3 w-3" />
            <span>
              {saving ? '保存中…' : lane.halted ? '自动跳过已暂停' : lane.enabled ? '卡死自动跳过' : '卡死跳过：关'}
            </span>
          </button>
          {lane.enabled && (
            <button
              type="button"
              disabled={saving || busy}
              title="卡死跳过后，如果配置了备用网盘则自动转入备用盘"
              onClick={() => void toggleAutoSkip(true, !lane.backup)}
              className="inline-flex h-7 items-center rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 text-[11px] text-[var(--text-dim)] hover:text-white disabled:opacity-50 cursor-pointer"
            >
              {lane.backup ? '跳过后转备用盘' : '仅跳过不转盘'}
            </button>
          )}
          {error && <span className="text-[11px] text-[var(--danger)]">{error}</span>}
        </div>
      )}
    </div>
  );
}

export function RotationPanel({
  schedule,
  active,
  onPick,
  clear,
  refresh,
  busy,
}: {
  schedule: Schedule;
  active: string | null;
  onPick: (key: string) => void;
  clear: () => void;
  refresh: () => void;
  busy: boolean;
}) {
  const counts = schedule.groups;
  const stalled = counts.stalled || 0;
  const quota = counts.quota || 0;
  const hasLanes = schedule.lanes.some((l) => !l.unsupported || l.busy != null);

  if (!hasLanes && !stalled && !quota && !active?.startsWith('group-')) {
    return null;
  }

  return (
    <section
      aria-label="下载通道状态"
      className="space-y-2 rounded-2xl border border-white/[0.07] bg-white/[0.025] px-3.5 py-2.5"
    >
      {schedule.lanes.map((lane) => (
        <LaneStrip
          key={lane.provider}
          lane={lane}
          stalledCount={stalled}
          busy={busy}
          active={active}
          onPickStalled={() => (active === 'group-stalled' ? clear() : onPick('group-stalled'))}
          refresh={refresh}
        />
      ))}
      {!schedule.lanes.length && stalled > 0 && (
        <div className="flex items-center justify-between gap-2 text-xs">
          <span className="text-[var(--gold)]">{stalled} 个任务长时间卡在 0%</span>
          <button
            type="button"
            disabled={busy}
            onClick={() => (active === 'group-stalled' ? clear() : onPick('group-stalled'))}
            className="text-[var(--gold)] underline underline-offset-2"
          >
            {active === 'group-stalled' ? '显示全部' : '只看卡住的'}
          </button>
        </div>
      )}
      {quota > 0 && (
        <p className="text-xs text-[var(--text-dim)]">
          另有 {quota} 个任务正在等待网盘配额恢复。
        </p>
      )}
    </section>
  );
}

export function AlternateLinks({ task, refresh }: { task: DownloadTask; refresh: () => void }) {
  const [result, setResult] = useState<Alternatives>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const check = async (choice = '') => {
    if (pending) return;
    setError('');
    setPending(true);
    try {
      const data = await compareLinks(task, choice);
      setResult(data);
      if (data.confirmed) refresh();
    } catch {
      setResult(undefined);
      setError('暂时查不到其他资源，请稍后重试');
    } finally {
      setPending(false);
    }
  };
  if (result?.confirmed) {
    return <p role="status" className="text-xs text-[var(--gold)]">已切换新资源，将重新开始下载。</p>;
  }
  return (
    <div className="space-y-2 text-xs">
      <button
        type="button"
        className="inline-flex items-center gap-1.5 font-medium text-[var(--gold)] hover:underline disabled:opacity-50"
        disabled={pending}
        onClick={() => void check()}
      >
        <RefreshCw className={`h-3.5 w-3.5 ${pending ? 'animate-spin' : ''}`} />
        <span>{pending ? '查找其他资源…' : '换源重下'}</span>
      </button>
      {error && <p role="alert" className="text-[var(--danger)]">{error}</p>}
      {result &&
        (result.items.length ? (
          <div className="space-y-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] p-2.5">
            <p className="text-[var(--text-dim)]">
              选一个其他资源重新下载（{result.service} → {result.folder}）：
            </p>
            {result.items.map((item) => (
              <button
                type="button"
                key={item.choice}
                disabled={pending}
                className="block w-full break-all rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 text-left text-[var(--ink)] hover:border-[var(--gold)]"
                onClick={() => void check(item.choice)}
              >
                使用：{item.name}
              </button>
            ))}
          </div>
        ) : (
          <p className="text-[var(--text-dim)]">暂未找到其他同版本资源。</p>
        ))}
    </div>
  );
}
