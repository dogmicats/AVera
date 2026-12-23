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
    <div className="flex flex-wrap items-center justify-between gap-2.5 text-xs sm:text-sm">
      <div className="flex flex-wrap items-center gap-2 min-w-0">
        <span className="font-semibold text-[var(--ink)]">
          {lane.name.replace(/\s*[（(]OpenList[)）]/gi, '').trim()}
        </span>
        {(() => {
          const busyN = typeof lane.busy === 'number' ? lane.busy : 0;
          const waitN = typeof lane.waiting === 'number' ? lane.waiting : 0;
          const quotaN = typeof lane.waiting_quota === 'number' ? lane.waiting_quota : 0;
          if (busyN > 0 || waitN > 0) {
            return (
              <span className="text-[var(--text-dim)] tabular-nums">
                正在下 <strong className="text-[var(--text-primary)]">{busyN}</strong> · 排队{' '}
                <strong className="text-[var(--text-primary)]">{waitN}</strong>
                {quotaN > 0 ? <span className="ml-1.5 text-[var(--gold)]">· {quotaN} 个等额度</span> : null}
              </span>
            );
          }
          if (quotaN > 0) {
            return (
              <span className="text-[var(--gold)] tabular-nums">
                等待额度恢复（{quotaN}）
              </span>
            );
          }
          return <span className="text-[var(--text-faint)]">当前空闲</span>;
        })()}
        {stalledCount > 0 && (
          <button
            type="button"
            disabled={busy}
            onClick={onPickStalled}
            className="inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors disabled:opacity-50"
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
            <span>{stalledCount} 个卡在 0%</span>
          </button>
        )}
      </div>

      {!lane.unsupported && (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={saving || busy || (!lane.enabled && !lane.available)}
            title="超过 1 小时仍卡在 0% 且后面有排队时，自动取消让后面的先下"
            onClick={() => void toggleAutoSkip(!lane.enabled, lane.backup)}
            className="inline-flex min-h-[30px] items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors disabled:opacity-50"
            style={
              lane.enabled
                ? {
                    borderColor: 'color-mix(in srgb, var(--gold) 50%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 14%, transparent)',
                    color: 'var(--gold)',
                  }
                : {
                    borderColor: 'var(--stroke)',
                    backgroundColor: 'var(--soft)',
                    color: 'var(--text-dim)',
                  }
            }
          >
            <Zap className="h-3.5 w-3.5" />
            <span>
              {saving
                ? '保存中…'
                : lane.halted
                  ? '自动跳过已暂停'
                  : lane.enabled
                    ? '卡死自动跳过：已开启'
                    : '开启卡死自动跳过'}
            </span>
          </button>
          {lane.enabled && (
            <button
              type="button"
              disabled={saving || busy}
              title="卡死跳过后，如果配置了备用网盘则自动改投备用盘"
              onClick={() => void toggleAutoSkip(true, !lane.backup)}
              className="inline-flex min-h-[30px] items-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs text-[var(--text-dim)] hover:text-[var(--ink)] disabled:opacity-50"
            >
              {lane.backup ? '跳过后转备用盘：开' : '跳过后转备用盘：关'}
            </button>
          )}
          {error && <span className="text-xs text-[var(--danger)]">{error}</span>}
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
      className="space-y-2 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] px-4 py-3"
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
