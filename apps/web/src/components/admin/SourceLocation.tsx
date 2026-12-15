import { useId } from 'react';

export type StorageLocationMode = 'auto' | 'local' | 'cloud';

const STORAGE_LOCATION_OPTIONS = [
  { value: 'auto', label: '自动判断' },
  { value: 'local', label: '本机或 NAS 硬盘' },
  { value: 'cloud', label: '网盘映射' },
] as const;

const hints: Record<StorageLocationMode, string> = {
  auto: '影片和 .strm 可以放在一起。网盘若映射成普通盘符或文件夹，请选「网盘映射」。',
  local: '添加后查找本地影片。浏览 .strm 时只读本地资料，不连接远端视频。',
  cloud: '添加时先不扫描。需要时在「片源」点开这个目录，选「立即扫描」。',
};

// Omission lets the server check registered parent mounts even for a pasted path.
export function resolveLocalAddPolicy(mode: StorageLocationMode, isCloudHint = false) {
  if (mode === 'local') return { is_cloud_mount: false, initial_scan: true };
  if (mode === 'cloud' || isCloudHint) return { is_cloud_mount: true };
  return { initial_scan: true };
}

export function classifyCreateReceipt(
  created: { is_cloud_mount?: unknown; initial_scan_started?: boolean } | null | undefined,
  requestedCloud?: boolean,
) {
  const remote = created?.is_cloud_mount ?? requestedCloud;
  if (remote === true || remote === 1) return 'cloud_waiting';
  return created?.initial_scan_started === true ? 'discovering' : 'added_idle';
}

export function SourceLocation({ mode, onChange, disabled }: {
  mode: StorageLocationMode;
  onChange: (value: StorageLocationMode) => void;
  disabled: boolean;
}) {
  const name = useId();
  return (
    <fieldset className="space-y-1.5 min-w-0" disabled={disabled}>
      <legend className="text-xs text-[var(--text-dim)]">文件夹在哪里</legend>
      <div className="flex flex-wrap gap-1.5">
        {STORAGE_LOCATION_OPTIONS.map((opt) => (
          <label key={opt.value} className="flex-auto cursor-pointer">
            <input type="radio" name={name} className="sr-only peer" checked={mode === opt.value}
              onChange={() => onChange(opt.value)} />
            <span className="block text-center rounded-xl border border-[var(--stroke)] px-2 py-2 text-xs text-[var(--text-dim)] transition-colors peer-checked:bg-[var(--soft)] peer-checked:border-[var(--accent)] peer-checked:text-white peer-focus-visible:outline peer-focus-visible:outline-[var(--accent)] peer-disabled:opacity-50">
              {opt.label}
            </span>
          </label>
        ))}
      </div>
      <p className="text-xs leading-relaxed text-[var(--text-dim)] break-words">{hints[mode]}</p>
    </fieldset>
  );
}
