import { useEffect, useId } from 'react';
import { Link } from 'react-router-dom';
import { Cloud, HardDrive, X } from 'lucide-react';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import type { AuthUser } from '@/types/amane';
import type { TransportConfig } from '@/adapters/transport';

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

const CLOUD_GUIDE_STORAGE_PREFIX = 'avera.ui.hint.cw.v1.';
const seenCloudGuideInMemory = new Set<string>();

function hashChunk(input: string, seed: number): string {
  let h = seed >>> 0;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  h ^= h >>> 16;
  h = Math.imul(h, 0x85ebca6b);
  h ^= h >>> 13;
  h = Math.imul(h, 0xc2b2ae35);
  h ^= h >>> 16;
  return (h >>> 0).toString(16).padStart(8, '0');
}

export function getCloudWaitingGuideScope(
  authUser: AuthUser | null | undefined,
  transportCfg: TransportConfig,
): string {
  if (!authUser) return '';
  const raw = `cw-v1|${transportCfg.mode}|${getAccountSessionKey(authUser, transportCfg)}|${transportCfg.serverBase}`;
  return `${hashChunk(raw, 0x811c9dc5)}${hashChunk(raw, 0x9e3779b1)}${hashChunk(raw, 0x243f6a88)}`;
}

export function hasSeenCloudWaitingGuide(opaqueScope: string): boolean {
  if (!opaqueScope) return true;
  if (seenCloudGuideInMemory.has(opaqueScope)) return true;
  try {
    if (typeof window !== 'undefined' && window.localStorage.getItem(CLOUD_GUIDE_STORAGE_PREFIX + opaqueScope) === '1') {
      seenCloudGuideInMemory.add(opaqueScope);
      return true;
    }
  } catch {
    // Ignore restricted storage; in-memory deduplication still applies.
  }
  return false;
}

function markCloudWaitingGuideSeen(opaqueScope: string): void {
  if (!opaqueScope) return;
  seenCloudGuideInMemory.add(opaqueScope);
  try {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(CLOUD_GUIDE_STORAGE_PREFIX + opaqueScope, '1');
    }
  } catch {
    // Ignore restricted storage; in-memory set already recorded this session.
  }
}

export function CloudWaitingGuide({
  scopeId,
  onDismiss,
  onGoSources,
  showSourcesEntry = false,
}: {
  scopeId: string;
  onDismiss: () => void;
  onGoSources?: () => void;
  showSourcesEntry?: boolean;
}) {
  const { authUser, transportCfg, bossMode } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const currentScope = getCloudWaitingGuideScope(authUser, transportCfg);
  const visible = Boolean(scopeId) && scopeId === currentScope && !bossMode;

  useEffect(() => {
    if (!visible) return;
    markCloudWaitingGuideSeen(scopeId);
  }, [visible, scopeId]);

  if (!visible) return null;

  return (
    <div
      role="status"
      aria-label="网盘目录首次指引"
      className="rounded-xl border border-[var(--stroke-hi)] bg-[var(--soft)] p-3 text-xs space-y-2"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-[var(--ink)] min-w-0">
          <Cloud className="w-3.5 h-3.5 shrink-0 text-[var(--gold)]" />
          <span className="break-words">网盘目录已添加，暂未自动扫描</span>
        </div>
        <button
          type="button"
          aria-label="关闭首次指引"
          onClick={onDismiss}
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] text-[var(--text-dim)] hover:text-white cursor-pointer"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
      <div className="space-y-1 text-[11px] leading-relaxed text-[var(--text-dim)] break-words">
        <p>需要入库时，请到「片源」展开该目录并手动点击「立即扫描」，入库后即可直接播放。已有网盘影片无需另接云下载工具。</p>
        <p>需要本地副本时，在影片详情的「文件」中存到运行 AVera 的电脑或 NAS，可在下载中心的「保存到本地」查看进度。</p>
      </div>
      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        {showSourcesEntry && isAdmin ? (
          onGoSources ? (
            <button
              type="button"
              onClick={onGoSources}
              className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink)] cursor-pointer"
            >
              <span>前往片源</span>
            </button>
          ) : (
            <Link
              to="/admin?tab=sources"
              className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink)]"
            >
              <span>前往片源</span>
            </Link>
          )
        ) : null}
        {isAdmin ? (
          <Link
            to="/downloads?tab=local"
            className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--gold)]"
          >
            <HardDrive className="w-3.5 h-3.5 shrink-0" />
            <span>下载中心 · 保存到本地</span>
          </Link>
        ) : null}
        <button
          type="button"
          onClick={onDismiss}
          className="inline-flex min-h-[32px] items-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer"
        >
          知道了
        </button>
      </div>
    </div>
  );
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
