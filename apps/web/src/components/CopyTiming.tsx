import type { CopyTimingInfo } from '../api/localCopies';

const STAGES: ReadonlyArray<readonly [keyof CopyTimingInfo, string]> = [
  ['prepare_ms', '准备取回'],
  ['receiving_ms', '网盘取回（含等待）'],
  ['verifying_ms', '原件校验'],
  ['transferring_ms', '传送写盘'],
  ['checking_ms', '本地检查'],
  ['indexing_ms', '入库'],
  ['waiting_review_ms', '等待进度恢复'],
  ['readback_ms', '其中 · 逐块回读核对'],
  ['probe_ms', '其中 · 媒体信息与首尾播放'],
  ['index_probe_ms', '其中 · 恢复后检查播放'],
  ['rename_ms', '其中 · 文件落位'],
  ['fingerprint_ms', '其中 · 片源指纹'],
  ['db_wait_ms', '其中 · 等待片库写入'],
  ['db_write_ms', '其中 · 登记副本'],
  ['recheck_ms', '其中 · 权限与来源复核（跨阶段）'],
];

const isValidMs = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v) && v >= 0;
const isPositive = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0;

function formatDuration(ms: number): string {
  if (ms < 1000) return '<1秒';
  const sec = Math.round(ms / 1000);
  if (sec < 60) return `${sec}秒`;
  const min = Math.floor(sec / 60);
  const remSec = sec % 60;
  if (min < 60) return remSec > 0 ? `${min}分${remSec}秒` : `${min}分`;
  const hr = Math.floor(min / 60);
  const remMin = min % 60;
  return remMin > 0 ? `${hr}时${remMin}分` : `${hr}时`;
}

function formatSpeed(bytes: number, ms: number): string | null {
  const mibPerSec = (bytes * 1000) / (1048576 * ms);
  if (!Number.isFinite(mibPerSec) || mibPerSec <= 0) return null;
  if (mibPerSec < 0.01) return '<0.01 MiB/s';
  return `${mibPerSec < 1 ? mibPerSec.toFixed(2) : mibPerSec.toFixed(1)} MiB/s`;
}

export function CopyTiming({ timing }: { timing?: CopyTimingInfo }) {
  if (!timing) return null;
  const elapsed = isValidMs(timing.elapsed_ms) ? formatDuration(timing.elapsed_ms) : null;
  const rows: Array<{ label: string; value: string }> = [];
  for (const [key, label] of STAGES) {
    const val = timing[key];
    if (isValidMs(val)) rows.push({ label, value: formatDuration(val) });
  }
  const speed = isPositive(timing.observed_bytes) && isPositive(timing.observed_ms)
    ? formatSpeed(timing.observed_bytes, timing.observed_ms)
    : null;
  if (speed) rows.push({ label: '有进度记录时的均速', value: timing.estimated ? `约 ${speed}` : speed });
  if (!elapsed && rows.length === 0) return null;
  if (elapsed && rows.length === 0) rows.push({ label: '总耗时', value: elapsed });

  const notes: string[] = [];
  if (isPositive(timing.gaps)) notes.push('进度中断的时间未计入均速');
  if (timing.estimated) notes.push('速度按进度估算');

  return (
    <details className="mt-1.5 min-w-0 text-xs text-[var(--text-dim)]">
      <summary className="cursor-pointer select-none leading-5 hover:text-[var(--ink)]">
        {elapsed ? `本次耗时 · ${elapsed}` : '本次耗时'}
      </summary>
      <dl className="mt-1 space-y-1 pl-3">
        {rows.map((row) => (
          <div key={row.label} className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <dt className="text-[var(--text-dim)]">{row.label}</dt>
            <dd className="m-0 text-[var(--ink)] tabular-nums">{row.value}</dd>
          </div>
        ))}
      </dl>
      {notes.length > 0 && <p className="mt-1 pl-3 text-[var(--text-dim)]">{notes.join('。')}</p>}
    </details>
  );
}
