import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, Check, ChevronDown, ChevronUp, RefreshCw, ShieldCheck, Gauge, FileVideo, ListChecks, LockKeyhole, HelpCircle } from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export type CloudReadLevel = 'off' | 'manual' | 'auto';
export type CloudReadAction = 'probe' | 'cover' | 'subtitle';
export type CloudWashMode = 'off' | 'preview' | 'auto';
export type CloudOldPolicy = 'keep' | 'prefer' | 'archive' | 'recycle';
export type CloudWashItemAction = 'approve' | 'archive' | 'recycle' | 'restore' | 'recheck' | 'none';

export interface CloudPermissionPolicy {
  probe: CloudReadLevel;
  cover: CloudReadLevel;
  subtitle: CloudReadLevel;
  nfo: boolean;
  images: boolean;
  move: boolean;
  interval: number;
  per_mib: number;
  daily_mib: number;
  daily_files: number;
  group: string;
  wash: CloudWashMode;
  old: CloudOldPolicy;
}

export interface CloudPermissionUsage {
  bytes: number;
  attempts: number;
  remaining: number;
}

export interface CloudPermissionsPayload {
  revision: string;
  policy: CloudPermissionPolicy;
  writable: boolean;
  legacy_cover: boolean;
  usage: CloudPermissionUsage;
  status: string;
}

export interface CloudSourceItem {
  id: number;
  name: string;
  size: number;
  revision: string;
  actions: string[];
}

interface CloudSourcesResponse {
  items: CloudSourceItem[];
}

export interface CloudWashItem {
  id: number;
  version: string;
  label: string;
  detail: string;
  action: CloudWashItemAction;
}

interface CloudWashResponse {
  items: CloudWashItem[];
  next_cursor?: string;
}

interface ActionMessageResponse {
  message: string;
}

export interface CloudPermissionsProps {
  libraryKey: string;
  libraryName?: string;
  baseDirty?: boolean;
  baseSyncKey?: string;
}

interface LimitInputState {
  interval: string;
  per_mib: string;
  daily_mib: string;
  daily_files: string;
}

interface PendingFullRead {
  sourceId: number;
  sourceName: string;
  sourceSize: number;
  sourceRevision: string;
  consent: string;
  action: CloudReadAction;
}

interface PendingWashConfirm {
  id: number;
  version: string;
  label: string;
  action: Exclude<CloudWashItemAction, 'none'>;
}

type QuotaPreset = 'conservative' | 'balanced' | 'custom';

const READ_LEVELS = new Set<CloudReadLevel>(['off', 'manual', 'auto']);
const WASH_MODES = new Set<CloudWashMode>(['off', 'preview', 'auto']);
const OLD_POLICIES = new Set<CloudOldPolicy>(['keep', 'prefer', 'archive', 'recycle']);
const WASH_ITEM_ACTIONS = new Set<CloudWashItemAction>(['approve', 'archive', 'recycle', 'restore', 'recheck', 'none']);
const GROUP_PATTERN = /^[A-Za-z0-9_-]{0,32}$/;

const READ_LEVEL_OPTIONS: ReadonlyArray<{ value: CloudReadLevel; label: string }> = [
  { value: 'off', label: '关闭' },
  { value: 'manual', label: '手动' },
  { value: 'auto', label: '自动' },
];

const READ_CAPABILITY_ROWS: ReadonlyArray<{
  key: CloudReadAction;
  label: string;
  hint: string;
  buttonLabel: string;
}> = [
  { key: 'probe', label: '媒体探测', hint: '时长、分辨率、编码与字幕轨', buttonLabel: '探测信息' },
  { key: 'cover', label: '抽帧封面', hint: '补齐缺失的封面', buttonLabel: '抽取封面' },
  { key: 'subtitle', label: '内封字幕', hint: '提取首条文字字幕，需完整读取', buttonLabel: '提取字幕' },
];

const WASH_MODE_OPTIONS: ReadonlyArray<{ value: CloudWashMode; label: string; hint: string }> = [
  { value: 'off', label: '关闭', hint: '不处理新版' },
  { value: 'preview', label: '预览', hint: '确认后再整理新版' },
  { value: 'auto', label: '自动', hint: '自动整理新入库的版本' },
];

const OLD_POLICY_OPTIONS: ReadonlyArray<{ value: CloudOldPolicy; label: string; needsMove?: boolean }> = [
  { value: 'keep', label: '保留旧版' },
  { value: 'prefer', label: '优先新版' },
  { value: 'archive', label: '归档旧版', needsMove: true },
  { value: 'recycle', label: '回收旧版', needsMove: true },
];

const WRITE_OPTIONS = [
  { key: 'nfo', label: '写入 NFO' },
  { key: 'images', label: '写入图片' },
  { key: 'move', label: '移动与重命名' },
] as const;

const DISCLOSURE_CLS = 'flex items-center gap-2 w-full min-h-10 text-left text-[var(--text-primary)] cursor-pointer disabled:opacity-50';
const QUOTA_PRESETS: Record<
  Exclude<QuotaPreset, 'custom'>,
  { label: string; interval: number; per_mib: number; daily_mib: number; daily_files: number }
> = {
  conservative: { label: '保守', interval: 45, per_mib: 8, daily_mib: 256, daily_files: 30 },
  balanced: { label: '均衡', interval: 15, per_mib: 32, daily_mib: 1024, daily_files: 100 },
};

const WASH_ACTION_LABEL: Record<Exclude<CloudWashItemAction, 'none'>, string> = {
  approve: '确认整理新版',
  archive: '确认归档旧版',
  recycle: '确认回收旧版',
  restore: '恢复旧版',
  recheck: '核对旧版位置（不移动文件）',
};

const INPUT_CLS =
  'min-w-0 w-full px-2.5 py-1.5 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] text-[var(--text-primary)] text-xs focus:outline-none focus:border-[var(--accent)] disabled:opacity-50';

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function isNonNegativeFinite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

function isValidPolicy(value: unknown): value is CloudPermissionPolicy {
  if (!isRecord(value)) return false;
  return (
    typeof value.probe === 'string' &&
    READ_LEVELS.has(value.probe as CloudReadLevel) &&
    typeof value.cover === 'string' &&
    READ_LEVELS.has(value.cover as CloudReadLevel) &&
    typeof value.subtitle === 'string' &&
    READ_LEVELS.has(value.subtitle as CloudReadLevel) &&
    typeof value.nfo === 'boolean' &&
    typeof value.images === 'boolean' &&
    typeof value.move === 'boolean' &&
    isNonNegativeFinite(value.interval) &&
    isNonNegativeFinite(value.per_mib) &&
    isNonNegativeFinite(value.daily_mib) &&
    isNonNegativeFinite(value.daily_files) &&
    typeof value.group === 'string' &&
    typeof value.wash === 'string' &&
    WASH_MODES.has(value.wash as CloudWashMode) &&
    typeof value.old === 'string' &&
    OLD_POLICIES.has(value.old as CloudOldPolicy)
  );
}

function isValidPayload(value: unknown): value is CloudPermissionsPayload {
  if (!isRecord(value)) return false;
  if (
    typeof value.revision !== 'string' ||
    typeof value.writable !== 'boolean' ||
    typeof value.legacy_cover !== 'boolean' ||
    typeof value.status !== 'string'
  ) {
    return false;
  }
  if (!isValidPolicy(value.policy)) return false;
  if (!isRecord(value.usage)) return false;
  return (
    isNonNegativeFinite(value.usage.bytes) &&
    isNonNegativeFinite(value.usage.attempts) &&
    isNonNegativeFinite(value.usage.remaining)
  );
}

function isValidSourcesResponse(value: unknown): value is CloudSourcesResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) return false;
  return value.items.every(
    (item) =>
      isRecord(item) &&
      typeof item.id === 'number' &&
      Number.isFinite(item.id) &&
      typeof item.name === 'string' &&
      isNonNegativeFinite(item.size) &&
      typeof item.revision === 'string' &&
      Array.isArray(item.actions) &&
      item.actions.every((act) => typeof act === 'string'),
  );
}

function isValidWashResponse(value: unknown): value is CloudWashResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) return false;
  return value.items.every(
    (item) =>
      isRecord(item) &&
      typeof item.id === 'number' &&
      Number.isFinite(item.id) &&
      typeof item.version === 'string' &&
      typeof item.label === 'string' &&
      typeof item.detail === 'string' &&
      typeof item.action === 'string' &&
      WASH_ITEM_ACTIONS.has(item.action as CloudWashItemAction),
  );
}

function extractDetailFromObject(obj: unknown): string {
  if (!isRecord(obj)) return '';
  if (typeof obj.detail === 'string' && obj.detail.trim()) return obj.detail.trim();
  if (typeof obj.message === 'string' && obj.message.trim()) return obj.message.trim();
  if (typeof obj.error === 'string' && obj.error.trim()) return obj.error.trim();
  return '';
}

function extractErrorDetail(err: unknown, fallback: string): string {
  if (isRecord(err)) {
    const direct = extractDetailFromObject(err);
    if (direct && !(err instanceof Error && direct === err.message)) return direct;
    for (const key of ['data', 'payload', 'body', 'response']) {
      const candidate = err[key];
      if (typeof candidate === 'string' && candidate.trim().startsWith('{')) {
        try {
          const parsed = JSON.parse(candidate);
          const nested = extractDetailFromObject(parsed);
          if (nested) return nested;
        } catch {
          // Ignore non-JSON bodies.
        }
      } else {
        const nested = extractDetailFromObject(candidate);
        if (nested) return nested;
      }
    }
  }
  if (err instanceof TransportError && err.message.trim()) {
    return err.message.trim();
  }
  if (err instanceof Error && err.message.trim()) {
    return err.message.trim();
  }
  return fallback;
}

function formatTrimmedNumber(value: number, digits: number): string {
  return Number(value.toFixed(digits)).toLocaleString();
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${Math.round(bytes).toLocaleString()} B`;
  const kib = bytes / 1024;
  if (kib < 1024) return `${formatTrimmedNumber(kib, 1)} KiB`;
  const mib = kib / 1024;
  if (mib < 1024) return `${formatTrimmedNumber(mib, 1)} MiB`;
  const gib = mib / 1024;
  if (gib < 1024) return `${formatTrimmedNumber(gib, 2)} GiB`;
  return `${formatTrimmedNumber(gib / 1024, 2)} TiB`;
}

function buildPolicyPayload(policy: CloudPermissionPolicy): CloudPermissionPolicy {
  return {
    probe: policy.probe,
    cover: policy.cover,
    subtitle: policy.subtitle,
    nfo: Boolean(policy.nfo),
    images: Boolean(policy.images),
    move: Boolean(policy.move),
    interval: Math.trunc(policy.interval),
    per_mib: Math.trunc(policy.per_mib),
    daily_mib: Math.trunc(policy.daily_mib),
    daily_files: Math.trunc(policy.daily_files),
    group: policy.group.trim(),
    wash: policy.wash,
    old: policy.old,
  };
}

function makeAllOffPolicy(base: CloudPermissionPolicy): CloudPermissionPolicy {
  return buildPolicyPayload({
    ...base,
    probe: 'off',
    cover: 'off',
    subtitle: 'off',
    nfo: false,
    images: false,
    move: false,
    wash: 'off',
    old: 'keep',
  });
}

function hasAnyEnabledPermission(policy: CloudPermissionPolicy): boolean {
  return (
    policy.probe !== 'off' ||
    policy.cover !== 'off' ||
    policy.subtitle !== 'off' ||
    policy.nfo ||
    policy.images ||
    policy.move ||
    policy.wash !== 'off' ||
    policy.old !== 'keep'
  );
}

function policiesEqual(a: CloudPermissionPolicy, b: CloudPermissionPolicy): boolean {
  const pa = buildPolicyPayload(a);
  const pb = buildPolicyPayload(b);
  return (
    pa.probe === pb.probe &&
    pa.cover === pb.cover &&
    pa.subtitle === pb.subtitle &&
    pa.nfo === pb.nfo &&
    pa.images === pb.images &&
    pa.move === pb.move &&
    pa.interval === pb.interval &&
    pa.per_mib === pb.per_mib &&
    pa.daily_mib === pb.daily_mib &&
    pa.daily_files === pb.daily_files &&
    pa.group === pb.group &&
    pa.wash === pb.wash &&
    pa.old === pb.old
  );
}

function policyToLimitInputs(policy: CloudPermissionPolicy): LimitInputState {
  return {
    interval: String(policy.interval),
    per_mib: String(policy.per_mib),
    daily_mib: String(policy.daily_mib),
    daily_files: String(policy.daily_files),
  };
}

function detectQuotaPreset(inputs: LimitInputState): QuotaPreset {
  const i = Number(inputs.interval.trim());
  const p = Number(inputs.per_mib.trim());
  const dm = Number(inputs.daily_mib.trim());
  const df = Number(inputs.daily_files.trim());
  if (
    inputs.interval.trim() !== '' &&
    inputs.per_mib.trim() !== '' &&
    inputs.daily_mib.trim() !== '' &&
    inputs.daily_files.trim() !== ''
  ) {
    if (
      i === QUOTA_PRESETS.conservative.interval &&
      p === QUOTA_PRESETS.conservative.per_mib &&
      dm === QUOTA_PRESETS.conservative.daily_mib &&
      df === QUOTA_PRESETS.conservative.daily_files
    ) {
      return 'conservative';
    }
    if (
      i === QUOTA_PRESETS.balanced.interval &&
      p === QUOTA_PRESETS.balanced.per_mib &&
      dm === QUOTA_PRESETS.balanced.daily_mib &&
      df === QUOTA_PRESETS.balanced.daily_files
    ) {
      return 'balanced';
    }
  }
  return 'custom';
}

function parseIntInRange(raw: string, min: number, max: number): number | null {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const num = Number(trimmed);
  if (!Number.isSafeInteger(num) || num < min || num > max) return null;
  return num;
}

function validateDraft(
  draft: CloudPermissionPolicy,
  limits: LimitInputState,
  writable: boolean,
): { error: string; policy: CloudPermissionPolicy | null } {
  const interval = parseIntInRange(limits.interval, 0, 86400);
  if (interval === null) {
    return { error: '请求间隔需为 0 至 86400 之间的整数（秒）。', policy: null };
  }
  const perMib = parseIntInRange(limits.per_mib, 1, 1024);
  if (perMib === null) {
    return { error: '单文件读取上限需为 1 至 1024 之间的整数（MiB）。', policy: null };
  }
  const dailyMib = parseIntInRange(limits.daily_mib, 1, 1048576);
  if (dailyMib === null) {
    return { error: '每日读取上限需为 1 至 1048576 之间的整数（MiB）。', policy: null };
  }
  const dailyFiles = parseIntInRange(limits.daily_files, 1, 10000);
  if (dailyFiles === null) {
    return { error: '每日文件上限需为 1 至 10000 之间的整数。', policy: null };
  }
  const trimmedGroup = draft.group.trim();
  if (!GROUP_PATTERN.test(trimmedGroup)) {
    return {
      error: '账户共享组仅支持 32 位以内的字母、数字、下划线或连字符，或留空使用共同默认组。',
      policy: null,
    };
  }
  if (!writable && (draft.nfo || draft.images || draft.move || draft.wash !== 'off' || draft.old !== 'keep')) {
    return {
      error: '当前片库尚未开启写回许可，请先关闭只读保护、勾选允许写回并保存基础设置，或先关闭写回项。',
      policy: null,
    };
  }
  if ((draft.old === 'archive' || draft.old === 'recycle') && !draft.move) {
    return {
      error: '归档或回收旧版需要同时开启「允许移动与重命名文件」。',
      policy: null,
    };
  }
  return {
    error: '',
    policy: buildPolicyPayload({
      ...draft,
      interval,
      per_mib: perMib,
      daily_mib: dailyMib,
      daily_files: dailyFiles,
      group: trimmedGroup,
    }),
  };
}

const CLOUD_HELP = [
  [
    '视频读取',
    '媒体探测（ffprobe）、抽帧封面和内封字幕可分别设为关闭、手动或自动。提取字幕会读取整片，首条字幕轨须为文字。',
  ],
  [
    '读取限额',
    '三项共用读取间隔、单次上限和近 24 小时额度。单片可临时放开单次上限，仍计入总额度。挂载预读可能增加下载量，触发网盘风控。',
  ],
  [
    '整理写回',
    '补写 NFO、补写图片、移动改名可单独授权。在「文件整理」设置规则，预览确认后执行，失败即停。只读库禁止写入。',
  ],
  [
    '洗版整理',
    '新版入库后可先预览或自动整理。可同时保留两版、优先播放新版，或授权移动后归档、回收旧版。移动旧版前会再次确认。',
  ],
] as const;

function CloudPermissionsHelp() {
  const [open, setOpen] = useState(false);
  const id = React.useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const tip = useRef<HTMLDivElement>(null);

  React.useLayoutEffect(() => {
    if (!open || !trigger.current || !tip.current) return;
    const anchor = trigger.current;
    const panel = tip.current;
    const position = () => {
      const rect = anchor.getBoundingClientRect();
      const above = rect.top;
      const below = window.innerHeight - rect.bottom;
      const up = below < panel.scrollHeight + 12 && above > below;
      panel.style.left = Math.max(12, Math.min(rect.left - 48, window.innerWidth - panel.offsetWidth - 12)) + 'px';
      panel.style.top = up ? 'auto' : rect.bottom + 'px';
      panel.style.bottom = up ? window.innerHeight - rect.top + 'px' : 'auto';
      panel.style.maxHeight = Math.max(0, (up ? above : below) - 12) + 'px';
    };
    const dismiss = (event: PointerEvent) => {
      if (!anchor.contains(event.target as Node) && !panel.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    position();
    window.addEventListener('resize', position);
    window.addEventListener('scroll', position, true);
    document.addEventListener('pointerdown', dismiss, true);
    document.addEventListener('keydown', escape);
    return () => {
      window.removeEventListener('resize', position);
      window.removeEventListener('scroll', position, true);
      document.removeEventListener('pointerdown', dismiss, true);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  return (
    <div
      className="relative"
      onPointerLeave={(e) => {
        if (e.pointerType === 'mouse') setOpen(false);
      }}
    >
      <button
        ref={trigger}
        type="button"
        aria-label="网盘高级权限说明"
        aria-describedby={open ? id : undefined}
        aria-expanded={open}
        onPointerEnter={(e) => {
          if (e.pointerType === 'mouse') setOpen(true);
        }}
        onFocus={(e) => {
          if (e.currentTarget.matches(':focus-visible')) setOpen(true);
        }}
        onBlur={() => setOpen(false)}
        onClick={() => setOpen((v) => !v)}
        className="grid size-7 cursor-help place-items-center rounded-full text-[var(--text-dim)] hover:text-[var(--ink)] aria-expanded:text-[var(--ink)] focus-visible:outline-[var(--accent)]"
      >
        <HelpCircle className="size-3.5" />
      </button>
      {open &&
        createPortal(
          <div
            ref={tip}
            id={id}
            role="tooltip"
            className="fixed z-[60] w-[22rem] max-w-[calc(100vw-1.5rem)] overflow-y-auto overscroll-contain rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-raised)] p-4 shadow-xl space-y-3"
          >
            {CLOUD_HELP.map(([heading, body]) => (
              <div key={heading} className="space-y-0.5 text-xs leading-relaxed">
                <div className="font-semibold text-[var(--text-primary)]">{heading}</div>
                <p className="text-[var(--text-dim)]">{body}</p>
              </div>
            ))}
          </div>,
          document.body,
        )}
    </div>
  );
}

export const CloudPermissions: React.FC<CloudPermissionsProps> = ({
  libraryKey,
  libraryName,
  baseDirty = false,
  baseSyncKey = '',
}) => {
  const app = useApp();
  const { pushToast } = app;
  const isDemo = Boolean(transport.isDemoMode?.());
  const isNonAdmin = Boolean(app.capabilities && app.capabilities.role && app.capabilities.role !== 'admin');
  const targetKey = libraryKey.trim();
  const accountSignature = app.authUser
    ? getAccountSessionKey(app.authUser, app.transportCfg)
    : JSON.stringify([app.transportCfg.mode, app.transportCfg.serverBase]);
  const scopeKey = `${accountSignature}::${targetKey}`;
  const basePath = targetKey ? `/api/v1/cloud-permissions/${encodeURIComponent(targetKey)}` : '';

  const [expanded, setExpanded] = useState(false);
  const [limitsExpanded, setLimitsExpanded] = useState(false);
  const [customPinned, setCustomPinned] = useState(false);

  const [serverData, setServerData] = useState<CloudPermissionsPayload | null>(null);
  const [draft, setDraft] = useState<CloudPermissionPolicy | null>(null);
  const [limitInputs, setLimitInputs] = useState<LimitInputState>({
    interval: '45',
    per_mib: '8',
    daily_mib: '256',
    daily_files: '30',
  });
  const [policyLoading, setPolicyLoading] = useState(false);
  const [policyError, setPolicyError] = useState('');

  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [saveConfirmOpen, setSaveConfirmOpen] = useState(false);
  const [saveConfirmChecked, setSaveConfirmChecked] = useState(false);

  const [sources, setSources] = useState<CloudSourceItem[]>([]);
  const [sourcesLoaded, setSourcesLoaded] = useState(false);
  const [sourcesLoading, setSourcesLoading] = useState(false);
  const [sourcesError, setSourcesError] = useState('');
  const [searchInput, setSearchInput] = useState('');
  const [appliedQuery, setAppliedQuery] = useState('');
  const [selectedSourceId, setSelectedSourceId] = useState<string>('');
  const [fullRead, setFullRead] = useState(false);
  const [pendingFullRead, setPendingFullRead] = useState<PendingFullRead | null>(null);
  const [fullReadChecked, setFullReadChecked] = useState(false);
  const [readBusy, setReadBusy] = useState<CloudReadAction | null>(null);
  const [readError, setReadError] = useState('');
  const [readMessage, setReadMessage] = useState('');

  const [washPages, setWashPages] = useState<string[]>(['']);
  const [washNext, setWashNext] = useState('');
  const [washItems, setWashItems] = useState<CloudWashItem[]>([]);
  const [washLoaded, setWashLoaded] = useState(false);
  const [washLoading, setWashLoading] = useState(false);
  const [washError, setWashError] = useState('');
  const [pendingWash, setPendingWash] = useState<PendingWashConfirm | null>(null);
  const [washConfirmChecked, setWashConfirmChecked] = useState(false);
  const [washBusyId, setWashBusyId] = useState<number | null>(null);
  const [washMessage, setWashMessage] = useState('');

  const mountedRef = useRef(false);
  const scopeRef = useRef(scopeKey);
  const policySeqRef = useRef(0);
  const sourcesSeqRef = useRef(0);
  const washSeqRef = useRef(0);
  const savingRef = useRef(false);
  const readBusyRef = useRef(false);
  const washBusyRef = useRef(false);
  const draftDirtyRef = useRef(false);
  const appliedQueryRef = useRef('');
  const lastBaseSyncKeyRef = useRef(baseSyncKey);
  const expandedRef = useRef(expanded);

  scopeRef.current = scopeKey;
  appliedQueryRef.current = appliedQuery;
  expandedRef.current = expanded;

  const validation = useMemo(() => {
    if (!draft || !serverData) return { error: '', policy: null };
    return validateDraft(draft, limitInputs, serverData.writable);
  }, [draft, limitInputs, serverData]);

  const policyDirty = useMemo(() => {
    if (!serverData || !draft) return false;
    if (!validation.policy) return true;
    return !policiesEqual(validation.policy, serverData.policy);
  }, [draft, serverData, validation.policy]);

  draftDirtyRef.current = policyDirty;

  const resetAllState = useCallback(() => {
    policySeqRef.current += 1;
    sourcesSeqRef.current += 1;
    washSeqRef.current += 1;
    savingRef.current = false;
    readBusyRef.current = false;
    washBusyRef.current = false;
    setExpanded(false);
    setLimitsExpanded(false);
    setCustomPinned(false);
    setServerData(null);
    setDraft(null);
    setLimitInputs({ interval: '45', per_mib: '8', daily_mib: '256', daily_files: '30' });
    setPolicyLoading(false);
    setPolicyError('');
    setSaving(false);
    setSaveError('');
    setSaveConfirmOpen(false);
    setSaveConfirmChecked(false);
    setSources([]);
    setSourcesLoaded(false);
    setSourcesLoading(false);
    setSourcesError('');
    setSearchInput('');
    setAppliedQuery('');
    setSelectedSourceId('');
    setFullRead(false);
    setPendingFullRead(null);
    setFullReadChecked(false);
    setReadBusy(null);
    setReadError('');
    setReadMessage('');
    setWashItems([]);
    setWashPages(['']);
    setWashNext('');
    setWashLoaded(false);
    setWashLoading(false);
    setWashError('');
    setPendingWash(null);
    setWashConfirmChecked(false);
    setWashBusyId(null);
    setWashMessage('');
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    resetAllState();
    return () => {
      mountedRef.current = false;
      policySeqRef.current += 1;
      sourcesSeqRef.current += 1;
      washSeqRef.current += 1;
    };
  }, [resetAllState, scopeKey]);

  const fetchSources = useCallback(
    async (query: string) => {
      if (!basePath || !mountedRef.current) return;
      const reqScope = scopeRef.current;
      const seq = ++sourcesSeqRef.current;
      const trimmed = query.trim();
      setSourcesLoading(true);
      setSourcesError('');
      try {
        const res = await transport.request<CloudSourcesResponse>(
          `${basePath}/sources?q=${encodeURIComponent(trimmed)}`,
          { method: 'GET' },
        );
        if (!mountedRef.current || seq !== sourcesSeqRef.current || reqScope !== scopeRef.current) {
          return;
        }
        if (!isValidSourcesResponse(res)) {
          throw new Error('返回的文件列表格式无效，请手动刷新。');
        }
        setSources(res.items);
        setSourcesLoaded(true);
        setAppliedQuery(trimmed);
        setFullRead(false);
        setPendingFullRead(null);
        setFullReadChecked(false);
        setSelectedSourceId((prev) => {
          if (res.items.length === 0) return '';
          if (prev && res.items.some((item) => String(item.id) === prev)) return prev;
          return String(res.items[0].id);
        });
      } catch (err) {
        if (!mountedRef.current || seq !== sourcesSeqRef.current || reqScope !== scopeRef.current) {
          return;
        }
        setSourcesError(extractErrorDetail(err, '暂时无法加载文件列表，请手动刷新重试。'));
      } finally {
        if (mountedRef.current && seq === sourcesSeqRef.current && reqScope === scopeRef.current) {
          setSourcesLoading(false);
        }
      }
    },
    [basePath],
  );

  const fetchWash = useCallback(
    async (pages: string[] = ['']) => {
      if (!basePath || !mountedRef.current) return;
      const reqScope = scopeRef.current;
      const seq = ++washSeqRef.current;
      setWashLoading(true);
      setWashError('');
      try {
        const cursor = pages[pages.length - 1];
        const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : '';
        const res = await transport.request<CloudWashResponse>(`${basePath}/wash${query}`, { method: 'GET' });
        if (!mountedRef.current || seq !== washSeqRef.current || reqScope !== scopeRef.current) {
          return;
        }
        if (!isValidWashResponse(res)) {
          throw new Error('返回的洗版待办格式无效，请手动刷新。');
        }
        setWashItems(res.items);
        setWashPages(pages);
        setWashNext(typeof res.next_cursor === 'string' ? res.next_cursor : '');
        setWashLoaded(true);
        setPendingWash((prev) => {
          if (!prev) return null;
          const stillSame = res.items.some(
            (item) => item.id === prev.id && item.version === prev.version && item.action === prev.action,
          );
          return stillSame ? prev : null;
        });
      } catch (err) {
        if (!mountedRef.current || seq !== washSeqRef.current || reqScope !== scopeRef.current) {
          return;
        }
        setWashError(extractErrorDetail(err, '暂时无法加载洗版待办，请手动刷新重试。'));
      } finally {
        if (mountedRef.current && seq === washSeqRef.current && reqScope === scopeRef.current) {
          setWashLoading(false);
        }
      }
    },
    [basePath],
  );

  const fetchPolicy = useCallback(
    async (opts?: { preserveDirtyDraft?: boolean; loadExtras?: boolean }) => {
      if (!basePath || !mountedRef.current) return;
      const reqScope = scopeRef.current;
      const seq = ++policySeqRef.current;
      setPolicyLoading(true);
      setPolicyError('');
      try {
        const res = await transport.request<CloudPermissionsPayload>(basePath, { method: 'GET' });
        if (!mountedRef.current || seq !== policySeqRef.current || reqScope !== scopeRef.current) {
          return;
        }
        if (!isValidPayload(res)) {
          throw new Error('返回的网盘高级权限格式无效，请手动刷新。');
        }
        const clean = buildPolicyPayload(res.policy);
        setServerData({ ...res, policy: clean });
        if (!opts?.preserveDirtyDraft || !draftDirtyRef.current) {
          setDraft(clean);
          setLimitInputs(policyToLimitInputs(clean));
          setCustomPinned(false);
          setSaveConfirmOpen(false);
          setSaveConfirmChecked(false);
          setSaveError('');
        }
        if (opts?.loadExtras) {
          void fetchSources(appliedQueryRef.current);
          void fetchWash();
        }
      } catch (err) {
        if (!mountedRef.current || seq !== policySeqRef.current || reqScope !== scopeRef.current) {
          return;
        }
        setPolicyError(extractErrorDetail(err, '暂时无法获取网盘高级权限，服务停用或异常期间可稍后重试。'));
      } finally {
        if (mountedRef.current && seq === policySeqRef.current && reqScope === scopeRef.current) {
          setPolicyLoading(false);
        }
      }
    },
    [basePath, fetchSources, fetchWash],
  );

  useEffect(() => {
    if (lastBaseSyncKeyRef.current === baseSyncKey) return;
    lastBaseSyncKeyRef.current = baseSyncKey;
    if (expandedRef.current && !savingRef.current && !readBusyRef.current && !washBusyRef.current) {
      void fetchPolicy({ preserveDirtyDraft: true });
    }
  }, [baseSyncKey, fetchPolicy]);

  const handleToggleExpand = () => {
    if (expanded) {
      setExpanded(false);
      setSaveConfirmOpen(false);
      setSaveConfirmChecked(false);
      setFullRead(false);
      setPendingFullRead(null);
      setFullReadChecked(false);
      setPendingWash(null);
      setWashConfirmChecked(false);
      return;
    }
    setExpanded(true);
    if (!serverData || policyError) {
      void fetchPolicy({ loadExtras: true });
    } else {
      if (!sourcesLoaded || sourcesError) void fetchSources(appliedQuery);
      if (!washLoaded || washError) void fetchWash();
    }
  };

  const updateDraft = (updater: (prev: CloudPermissionPolicy) => CloudPermissionPolicy) => {
    setDraft((prev) => (prev ? updater(prev) : prev));
    setSaveConfirmOpen(false);
    setSaveConfirmChecked(false);
    setSaveError('');
  };

  const applyPreset = (preset: QuotaPreset) => {
    setSaveConfirmOpen(false);
    setSaveConfirmChecked(false);
    setSaveError('');
    if (preset === 'custom') {
      setCustomPinned(true);
      setLimitsExpanded(true);
      return;
    }
    setCustomPinned(false);
    const values = QUOTA_PRESETS[preset];
    setLimitInputs({
      interval: String(values.interval),
      per_mib: String(values.per_mib),
      daily_mib: String(values.daily_mib),
      daily_files: String(values.daily_files),
    });
    setDraft((prev) =>
      prev
        ? {
            ...prev,
            interval: values.interval,
            per_mib: values.per_mib,
            daily_mib: values.daily_mib,
            daily_files: values.daily_files,
          }
        : prev,
    );
  };

  const handleLimitInputChange = (field: keyof LimitInputState, value: string) => {
    setCustomPinned(true);
    setSaveConfirmOpen(false);
    setSaveConfirmChecked(false);
    setSaveError('');
    setLimitInputs((prev) => ({ ...prev, [field]: value }));
    const parsed = Number(value.trim());
    if (value.trim() !== '' && Number.isInteger(parsed) && parsed >= 0) {
      setDraft((prev) => (prev ? { ...prev, [field]: parsed } : prev));
    }
  };

  const submitPolicy = async (policyToSave: CloudPermissionPolicy) => {
    if (!serverData || !basePath || savingRef.current) return;
    const reqScope = scopeRef.current;
    const seq = ++policySeqRef.current;
    savingRef.current = true;
    setSaving(true);
    setSaveError('');
    try {
      const payload = buildPolicyPayload(policyToSave);
      const res = await transport.request<CloudPermissionsPayload>(basePath, {
        method: 'PUT',
        body: JSON.stringify({
          revision: serverData.revision,
          policy: payload,
          acknowledge: true,
        }),
      });
      if (!mountedRef.current || seq !== policySeqRef.current || reqScope !== scopeRef.current) {
        return;
      }
      if (!isValidPayload(res)) {
        throw new Error('保存后返回的数据格式无效，请手动刷新核对最新状态。');
      }
      const clean = buildPolicyPayload(res.policy);
      setServerData({ ...res, policy: clean });
      setDraft(clean);
      setLimitInputs(policyToLimitInputs(clean));
      setCustomPinned(false);
      setSaveConfirmOpen(false);
      setSaveConfirmChecked(false);
      setSaveError('');
      pushToast(
        hasAnyEnabledPermission(clean) ? '已保存网盘高级权限设置' : '已全部关闭并撤回网盘高级权限',
        'accent',
      );
      void fetchSources(appliedQuery);
      void fetchWash();
    } catch (err) {
      if (!mountedRef.current || seq !== policySeqRef.current || reqScope !== scopeRef.current) {
        return;
      }
      setSaveConfirmOpen(false);
      setSaveConfirmChecked(false);
      setSaveError(extractErrorDetail(err, '保存网盘高级权限失败，请手动刷新确认最新状态后再试。'));
    } finally {
      if (reqScope === scopeRef.current) {
        savingRef.current = false;
      }
      if (mountedRef.current && seq === policySeqRef.current && reqScope === scopeRef.current) {
        setSaving(false);
      }
    }
  };

  const handleRequestSave = () => {
    if (!draft || !serverData || savingRef.current) return;
    if (!validation.policy) {
      setSaveError(validation.error || '请先修正限额或权限选项后再保存。');
      return;
    }
    setSaveError('');
    if (!hasAnyEnabledPermission(validation.policy)) {
      void submitPolicy(validation.policy);
      return;
    }
    setSaveConfirmChecked(false);
    setSaveConfirmOpen(true);
  };

  const handleConfirmSave = () => {
    if (!saveConfirmOpen || !saveConfirmChecked || !validation.policy || savingRef.current) return;
    void submitPolicy(validation.policy);
  };

  const handleRevokeAll = () => {
    if (!serverData || !draft || savingRef.current) return;
    const baseForLimits = validation.policy ?? serverData.policy;
    const allOff = makeAllOffPolicy(baseForLimits);
    setDraft(allOff);
    setLimitInputs(policyToLimitInputs(allOff));
    setSaveConfirmOpen(false);
    setSaveConfirmChecked(false);
    setSaveError('');
    if (hasAnyEnabledPermission(serverData.policy) || serverData.legacy_cover) {
      void submitPolicy(allOff);
    }
  };

  const selectedSource = useMemo(
    () => sources.find((item) => String(item.id) === selectedSourceId) ?? null,
    [selectedSourceId, sources],
  );

  const isSavedReadActionAllowed = (action: CloudReadAction): boolean => {
    if (!serverData || !selectedSource) return false;
    return serverData.policy[action] !== 'off' && selectedSource.actions.includes(action);
  };

  const executeSingleRead = async (
    source: CloudSourceItem,
    action: CloudReadAction,
    full: boolean,
    consent?: string,
  ) => {
    if (!basePath || readBusyRef.current) return;
    const reqScope = scopeRef.current;
    readBusyRef.current = true;
    setReadBusy(action);
    setReadError('');
    setReadMessage('');
    setPendingFullRead(null);
    setFullReadChecked(false);
    setFullRead(false);
    try {
      const res = await transport.request<ActionMessageResponse>(`${basePath}/read`, {
        timeoutMs: 600000,
        method: 'POST',
        body: JSON.stringify({
          source_id: source.id,
          revision: source.revision,
          action,
          full,
          consent,
        }),
      });
      if (!mountedRef.current || reqScope !== scopeRef.current) return;
      const msg =
        isRecord(res) && typeof res.message === 'string' && res.message.trim()
          ? res.message.trim()
          : '单文件读取已完成。';
      setReadMessage(msg);
      pushToast(msg, 'accent');
      void fetchPolicy({ preserveDirtyDraft: true });
      void fetchSources(appliedQuery);
    } catch (err) {
      if (!mountedRef.current || reqScope !== scopeRef.current) return;
      setReadError(extractErrorDetail(err, '单文件读取未完成，请手动刷新文件列表与状态后再试。'));
    } finally {
      if (reqScope === scopeRef.current) {
        readBusyRef.current = false;
      }
      if (mountedRef.current && reqScope === scopeRef.current) {
        setReadBusy(null);
      }
    }
  };

  const handleClickReadAction = async (action: CloudReadAction) => {
    if (!basePath || !selectedSource || !isSavedReadActionAllowed(action) || readBusyRef.current) return;
    setReadError('');
    setReadMessage('');
    if (fullRead) {
      setFullReadChecked(false);
      setPendingFullRead(null);
      const reqScope = scopeRef.current;
      readBusyRef.current = true;
      setReadBusy(action);
      try {
        const res = await transport.request<{ consent: string }>(`${basePath}/prepare`, {
          method: 'POST',
          body: JSON.stringify({ source_id: selectedSource.id, revision: selectedSource.revision, action }),
        });
        if (!mountedRef.current || reqScope !== scopeRef.current) return;
        if (!res?.consent) throw new Error('未能核对片源，请刷新。');
        setPendingFullRead({
          sourceId: selectedSource.id,
          sourceName: selectedSource.name,
          sourceSize: selectedSource.size,
          sourceRevision: selectedSource.revision,
          consent: res.consent,
          action,
        });
      } catch (err) {
        if (mountedRef.current && reqScope === scopeRef.current) {
          setReadError(extractErrorDetail(err, '未能核对片源，请刷新。'));
        }
      } finally {
        if (reqScope === scopeRef.current) {
          readBusyRef.current = false;
          if (mountedRef.current) setReadBusy(null);
        }
      }
      return;
    }
    void executeSingleRead(selectedSource, action, false);
  };

  const handleConfirmFullRead = () => {
    if (!pendingFullRead || !fullReadChecked || readBusyRef.current) return;
    const current = sources.find(
      (item) => item.id === pendingFullRead.sourceId && item.revision === pendingFullRead.sourceRevision,
    );
    if (!current) {
      setPendingFullRead(null);
      setFullReadChecked(false);
      setReadError('所选文件信息已变化，请刷新文件列表后重新确认。');
      return;
    }
    void executeSingleRead(current, pendingFullRead.action, true, pendingFullRead.consent);
  };

  const handleConfirmWash = async () => {
    if (!pendingWash || !washConfirmChecked || !basePath || washBusyRef.current) return;
    const reqScope = scopeRef.current;
    const target = pendingWash;
    washBusyRef.current = true;
    setWashBusyId(target.id);
    setWashError('');
    setWashMessage('');
    try {
      const res = await transport.request<ActionMessageResponse>(`${basePath}/wash`, {
        method: 'POST',
        body: JSON.stringify({
          id: target.id,
          version: target.version,
          action: target.action,
          confirm: true,
        }),
      });
      if (!mountedRef.current || reqScope !== scopeRef.current) return;
      const msg =
        isRecord(res) && typeof res.message === 'string' && res.message.trim()
          ? res.message.trim()
          : `已完成「${WASH_ACTION_LABEL[target.action]}」。`;
      setPendingWash(null);
      setWashConfirmChecked(false);
      setWashMessage(msg);
      pushToast(msg, 'accent');
      void fetchWash();
      void fetchPolicy({ preserveDirtyDraft: true });
    } catch (err) {
      if (!mountedRef.current || reqScope !== scopeRef.current) return;
      setPendingWash(null);
      setWashConfirmChecked(false);
      setWashError(extractErrorDetail(err, '洗版待办操作未完成，请手动刷新待办列表确认当前状态。'));
    } finally {
      if (reqScope === scopeRef.current) {
        washBusyRef.current = false;
      }
      if (mountedRef.current && reqScope === scopeRef.current) {
        setWashBusyId(null);
      }
    }
  };

  if (isDemo || app.bossMode || isNonAdmin || !targetKey) return null;

  const detectedPreset = detectQuotaPreset(limitInputs);
  const activePreset: QuotaPreset = customPinned ? 'custom' : detectedPreset;
  const presetLabel = activePreset === 'conservative' ? '保守' : activePreset === 'balanced' ? '均衡' : '自定义';
  const serverEnabled = serverData ? hasAnyEnabledPermission(serverData.policy) : false;
  const draftEnabled = draft ? hasAnyEnabledPermission(draft) : false;
  const displayLibName = libraryName?.trim() || '当前片库';
  const canRead = Boolean(serverData && READ_CAPABILITY_ROWS.some(({ key }) => serverData.policy[key] !== 'off'));
  const canReview = Boolean(
    serverData &&
    (serverData.policy.wash !== 'off' ||
      washItems.length ||
      washNext ||
      washError ||
      washMessage ||
      washPages.length > 1),
  );
  const stateLabel = policyDirty
    ? '未保存'
    : serverData?.legacy_cover
      ? '沿用旧版补图'
      : serverEnabled
        ? '已启用'
        : serverData
          ? '已关闭'
          : '';
  const quota = serverData?.usage;
  const dailyBytes = (serverData?.policy.daily_mib || 0) * 1024 * 1024;
  const hasUnsavedReadDiff = Boolean(
    serverData &&
    draft &&
    (serverData.policy.probe !== draft.probe ||
      serverData.policy.cover !== draft.cover ||
      serverData.policy.subtitle !== draft.subtitle),
  );

  return (
    <section className="border-t border-[var(--stroke)] pt-1 min-w-0" aria-label="网盘高级权限">
      <div className="relative flex items-center gap-1 text-xs">
        <button
          type="button"
          aria-expanded={expanded}
          onClick={handleToggleExpand}
          disabled={saving || readBusy !== null || washBusyId !== null}
          className="flex min-h-10 shrink-0 cursor-pointer items-center gap-2 text-[var(--text-primary)] after:absolute after:inset-0 disabled:opacity-50"
        >
          <ShieldCheck className="size-4 text-[var(--ink)] shrink-0" />
          <span className="font-medium">网盘高级权限</span>
        </button>
        <CloudPermissionsHelp />
        <span className={`ml-auto truncate text-[11px] ${policyDirty || serverEnabled ? 'text-[var(--ink)]' : 'text-[var(--text-dim)]'}`}>
          {stateLabel}
        </span>
        {expanded ? <ChevronUp className="size-3.5 shrink-0" /> : <ChevronDown className="size-3.5 shrink-0" />}
        {expanded && serverData && (
          <button
            type="button"
            aria-label="刷新状态"
            title="刷新状态"
            disabled={policyLoading || saving}
            className="relative inline-grid place-items-center size-8 text-[var(--text-dim)] hover:text-[var(--ink)] cursor-pointer"
            onClick={() => {
              void fetchPolicy({ preserveDirtyDraft: true });
              void fetchSources(appliedQuery);
              void fetchWash();
            }}
          >
            <RefreshCw className={`size-3.5 ${policyLoading ? 'animate-spin' : ''}`} />
          </button>
        )}
      </div>

      {expanded ? (
        <div className="min-w-0 text-xs">
          {baseDirty && (
            <p role="status" className="py-2 text-[var(--gold)]">
              请先保存上方的目录设置。
            </p>
          )}

          {policyLoading && !serverData ? (
            <div className="px-3 py-2.5 rounded-xl bg-[var(--card)] border border-[var(--stroke)] text-[var(--text-dim)]">
              正在读取网盘高级权限…
            </div>
          ) : null}

          {policyError ? (
            <div
              role="alert"
              className="px-3 py-2.5 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] flex flex-wrap items-center justify-between gap-2"
            >
              <div className="flex items-start gap-1.5 text-[var(--danger)] min-w-0 flex-1">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                <span className="min-w-0 break-words leading-relaxed">{policyError}</span>
              </div>
              <GlassCapsule
                size="sm"
                disabled={policyLoading || saving}
                className="shrink-0"
                onClick={() =>
                  void fetchPolicy({ preserveDirtyDraft: Boolean(serverData), loadExtras: !serverData })
                }
              >
                <RefreshCw className={`w-3 h-3 ${policyLoading ? 'animate-spin' : ''}`} />
                重试
              </GlassCapsule>
            </div>
          ) : null}

          {serverData && draft ? (
            <div className="min-w-0">
              {serverData.legacy_cover && (
                <p role="status" className="py-2 text-[var(--gold)]">
                  保存后将替代旧版自动补图设置。
                </p>
              )}
              {serverData.status && !readMessage && (
                <p role="status" className="pb-2 break-words text-[var(--text-dim)]">
                  {serverData.status}
                </p>
              )}
              <div className="pb-2 pt-1 min-w-0">
                <div className="space-y-1.5">
                  {READ_CAPABILITY_ROWS.map((row) => (
                    <div key={row.key} className="flex items-center justify-between gap-2 min-w-0">
                      <span
                        className="text-xs font-medium text-[var(--text-primary)] truncate min-w-0"
                        title={row.hint}
                      >
                        {row.label}
                      </span>
                      <div
                        className="inline-flex items-center rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] p-0.5 shrink-0"
                        role="group"
                        aria-label={row.label}
                      >
                        {READ_LEVEL_OPTIONS.map((opt) => {
                          const active = draft[row.key] === opt.value;
                          return (
                            <button
                              key={opt.value}
                              type="button"
                              aria-pressed={active}
                              disabled={saving}
                              onClick={() => updateDraft((prev) => ({ ...prev, [row.key]: opt.value }))}
                              className={`min-h-7 min-w-11 px-2 rounded-md text-xs leading-none whitespace-nowrap transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${
                                active
                                  ? opt.value === 'off'
                                    ? 'bg-[var(--card-hi)] text-[var(--text-primary)] font-medium'
                                    : 'bg-[var(--soft)] text-[var(--ink)] font-medium'
                                  : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                              }`}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
              <div className="border-t border-[var(--stroke)] py-2">
                {!serverData.writable ? (
                  <div className="flex items-center gap-2 min-h-9 text-[var(--text-dim)]">
                    <LockKeyhole className="size-3.5 shrink-0" />
                    <span>请先在目录设置中允许写回</span>
                  </div>
                ) : null}
                {WRITE_OPTIONS.map(({ key, label }) => {
                  const disabled = saving || (!serverData.writable && !draft[key]);
                  return (
                    <button
                      key={key}
                      type="button"
                      role="switch"
                      aria-checked={draft[key]}
                      disabled={disabled}
                      className="flex items-center justify-between gap-2 w-full min-h-9 text-left text-[var(--text-primary)] cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
                      onClick={() =>
                        updateDraft((prev) => ({
                          ...prev,
                          [key]: !prev[key],
                          old:
                            key === 'move' && prev.move && (prev.old === 'archive' || prev.old === 'recycle')
                              ? 'keep'
                              : prev.old,
                        }))
                      }
                    >
                      {label}
                      <span
                        aria-hidden="true"
                        className={`inline-flex h-5 w-9 shrink-0 items-center rounded-full p-[3px] transition-colors ${draft[key] ? 'bg-[var(--accent)]' : 'bg-[var(--stroke-hi)]'}`}
                      >
                        <span
                          className={`size-3.5 rounded-full transition-transform ${draft[key] ? 'translate-x-4 bg-[var(--bg-root)]' : 'bg-[var(--text-dim)]'}`}
                        />
                      </span>
                    </button>
                  );
                })}
              </div>
              {/* 新版本整理与旧版处理 */}
              <div className="py-2.5 border-t border-[var(--stroke)] space-y-1.5 min-w-0">
                <div className="flex items-center justify-between gap-2 min-w-0">
                  <span
                    className="text-xs font-medium text-[var(--text-primary)] truncate min-w-0"
                    title={WASH_MODE_OPTIONS.find((opt) => opt.value === draft.wash)?.hint}
                  >
                    洗版整理
                  </span>
                  <div
                    className="inline-flex items-center rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] p-0.5 shrink-0"
                    role="group"
                    aria-label="新版本整理方式"
                  >
                    {WASH_MODE_OPTIONS.map((opt) => {
                      const active = draft.wash === opt.value;
                      const disabled = saving || (opt.value !== 'off' && !serverData.writable);
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          aria-pressed={active}
                          disabled={disabled}
                          title={opt.hint}
                          onClick={() =>
                            updateDraft((prev) => ({
                              ...prev,
                              wash: opt.value,
                              old: opt.value === 'off' ? 'keep' : prev.old,
                            }))
                          }
                          className={`min-h-7 min-w-11 px-2 rounded-md text-xs leading-none whitespace-nowrap transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${
                            active
                              ? opt.value === 'off'
                                ? 'bg-[var(--card-hi)] text-[var(--text-primary)] font-medium'
                                : 'bg-[var(--soft)] text-[var(--ink)] font-medium'
                              : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                          }`}
                        >
                          {opt.label}
                        </button>
                      );
                    })}
                  </div>
                </div>
                {draft.wash !== 'off' && (
                  <label className="flex items-center justify-between gap-2 min-h-10">
                    <span className="text-[var(--text-primary)]">旧版处理</span>
                    <select
                      aria-label="旧版处理"
                      className={`${INPUT_CLS} max-w-36`}
                      value={draft.old}
                      disabled={saving || !serverData.writable}
                      onChange={(event) => {
                        const old = event.target.value as CloudOldPolicy;
                        updateDraft((prev) => ({ ...prev, old }));
                      }}
                    >
                      {OLD_POLICY_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value} disabled={Boolean(opt.needsMove && !draft.move)}>
                          {opt.label}
                          {opt.needsMove && !draft.move ? '（需移动权限）' : ''}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </div>

              <div className="border-t border-[var(--stroke)]">
                <button
                  type="button"
                  aria-expanded={limitsExpanded}
                  disabled={saving}
                  className={DISCLOSURE_CLS}
                  onClick={() => setLimitsExpanded((v) => !v)}
                >
                  <Gauge className="size-4 text-[var(--text-dim)] shrink-0" />
                  <span>读取限额</span>
                  <span className="ml-auto text-[var(--text-dim)] text-[11px] tabular-nums">
                    {presetLabel} · {limitInputs.per_mib || '—'} MiB/次
                  </span>
                  <ChevronDown
                    className={`size-3.5 shrink-0 transition-transform ${limitsExpanded ? 'rotate-180' : ''}`}
                  />
                </button>
                {quota && (canRead || quota.attempts > 0 || limitsExpanded) && (
                  <div className="space-y-1.5 pb-3 text-[11px] tabular-nums text-[var(--text-dim)]">
                    <div className="flex flex-wrap items-center justify-between gap-x-2">
                      <span>
                        近 24 小时 · {formatBytes(quota.bytes)} / {formatBytes(dailyBytes)}
                      </span>
                      <span>
                        {quota.attempts} / {serverData.policy.daily_files} 次
                      </span>
                    </div>
                    <div className="h-1 overflow-hidden rounded-full bg-[var(--stroke)]">
                      <div
                        className="h-full rounded-full bg-[var(--accent)]"
                        style={{ width: `${Math.min(100, (quota.bytes / dailyBytes) * 100)}%` }}
                      />
                    </div>
                    {limitsExpanded && (
                      <p>
                        剩余 {formatBytes(quota.remaining)} · {serverData.policy.group || '默认共享组'}
                      </p>
                    )}
                  </div>
                )}
                {limitsExpanded ? (
                  <div className="space-y-2.5 pt-2 border-t border-[var(--stroke)] min-w-0">
                    <div className="flex flex-wrap gap-1.5" role="group" aria-label="限额预设">
                      {(['conservative', 'balanced', 'custom'] as const).map((preset) => {
                        const active = activePreset === preset;
                        const label = preset === 'custom' ? '自定义' : QUOTA_PRESETS[preset].label;
                        return (
                          <button
                            key={preset}
                            type="button"
                            aria-pressed={active}
                            disabled={saving}
                            onClick={() => applyPreset(preset)}
                            className={`px-2.5 py-1 rounded-full border text-[11px] transition-colors cursor-pointer disabled:opacity-50 ${
                              active
                                ? 'bg-[var(--soft)] border-[var(--accent)] text-[var(--ink)] font-medium'
                                : 'bg-[var(--bg-root)] border-[var(--stroke)] text-[var(--text-dim)] hover:border-[var(--stroke-hi)]'
                            }`}
                          >
                            {label}
                          </button>
                        );
                      })}
                    </div>

                    <div className="grid grid-cols-2 gap-2.5">
                      <label className="space-y-1 min-w-0">
                        <span className="text-[11px] text-[var(--text-dim)]">间隔（秒）</span>
                        <input
                          type="number"
                          min={0}
                          max={86400}
                          step={1}
                          disabled={saving}
                          value={limitInputs.interval}
                          onChange={(e) => handleLimitInputChange('interval', e.target.value)}
                          className={INPUT_CLS}
                        />
                      </label>
                      <label className="space-y-1 min-w-0">
                        <span className="text-[11px] text-[var(--text-dim)]">单次（MiB）</span>
                        <input
                          type="number"
                          min={1}
                          max={1024}
                          step={1}
                          disabled={saving}
                          value={limitInputs.per_mib}
                          onChange={(e) => handleLimitInputChange('per_mib', e.target.value)}
                          className={INPUT_CLS}
                        />
                      </label>
                      <label className="space-y-1 min-w-0">
                        <span className="text-[11px] text-[var(--text-dim)]">日限（MiB）</span>
                        <input
                          type="number"
                          min={1}
                          max={1048576}
                          step={1}
                          disabled={saving}
                          value={limitInputs.daily_mib}
                          onChange={(e) => handleLimitInputChange('daily_mib', e.target.value)}
                          className={INPUT_CLS}
                        />
                      </label>
                      <label className="space-y-1 min-w-0">
                        <span className="text-[11px] text-[var(--text-dim)]">每日次数</span>
                        <input
                          type="number"
                          min={1}
                          max={10000}
                          step={1}
                          disabled={saving}
                          value={limitInputs.daily_files}
                          onChange={(e) => handleLimitInputChange('daily_files', e.target.value)}
                          className={INPUT_CLS}
                        />
                      </label>
                    </div>

                    <label className="block space-y-1 min-w-0">
                      <span className="text-[11px] text-[var(--text-dim)]">账号共享组</span>
                      <input
                        type="text"
                        maxLength={32}
                        disabled={saving}
                        value={draft.group}
                        placeholder="留空使用共同默认组"
                        onChange={(e) => updateDraft((prev) => ({ ...prev, group: e.target.value }))}
                        className={INPUT_CLS}
                      />
                    </label>
                    <p className="pb-2 text-[11px] leading-relaxed text-[var(--text-dim)]">
                      网盘预览单独授权。开启读取后，预览用量也计入本组。
                    </p>
                  </div>
                ) : null}
              </div>

              {/* 校验提示 / 保存错误 */}
              {validation.error ? (
                <div
                  role="alert"
                  className="px-3 py-2 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] flex items-start gap-1.5 text-[var(--danger)] leading-relaxed"
                >
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                  <span className="min-w-0 break-words">{validation.error}</span>
                </div>
              ) : null}

              {saveError ? (
                <div
                  role="alert"
                  className="px-3 py-2.5 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] space-y-2"
                >
                  <div className="flex items-start gap-1.5 text-[var(--danger)] leading-relaxed">
                    <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                    <span className="min-w-0 break-words">{saveError}</span>
                  </div>
                  <GlassCapsule
                    size="sm"
                    disabled={policyLoading || saving}
                    onClick={() => void fetchPolicy({ preserveDirtyDraft: false })}
                  >
                    <RefreshCw className={`w-3 h-3 ${policyLoading ? 'animate-spin' : ''}`} />
                    手动刷新
                  </GlassCapsule>
                </div>
              ) : null}

              {!saveConfirmOpen && (policyDirty || serverEnabled || serverData.legacy_cover) && (
                <div className="flex flex-wrap items-center gap-2 py-2">
                  {(policyDirty || serverData.legacy_cover) && (
                    <PrimaryCta
                      size="sm"
                      disabled={saving || !validation.policy || (!policyDirty && !serverData.legacy_cover)}
                      onClick={handleRequestSave}
                    >
                      {saving
                        ? '保存中…'
                        : draftEnabled
                          ? '保存权限'
                          : serverEnabled || serverData.legacy_cover
                            ? '关闭全部权限'
                            : '保存限额'}
                    </PrimaryCta>
                  )}
                  {serverEnabled && (!policyDirty || draftEnabled) ? (
                    <GlassCapsule size="sm" disabled={saving} onClick={handleRevokeAll}>
                      全部关闭
                    </GlassCapsule>
                  ) : null}

                  {policyDirty ? (
                    <GlassCapsule
                      size="sm"
                      disabled={saving}
                      onClick={() => {
                        setDraft(serverData.policy);
                        setLimitInputs(policyToLimitInputs(serverData.policy));
                        setCustomPinned(false);
                        setSaveConfirmOpen(false);
                        setSaveConfirmChecked(false);
                        setSaveError('');
                      }}
                    >
                      取消修改
                    </GlassCapsule>
                  ) : null}
                </div>
              )}

              {/* 显式风险确认区（开启任何权限前必须手动勾选） */}
              {saveConfirmOpen && validation.policy ? (
                <div
                  role="status"
                  className="rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-3 space-y-2.5 min-w-0"
                >
                  <div className="font-semibold text-[var(--text-primary)]">确认授权 · {displayLibName}</div>
                  <div className="space-y-1 text-xs text-[var(--text-dim)] leading-relaxed break-words">
                    <p>挂载预读可能让实际下载量高于统计值，并触发 115 等网盘的限速或账号风控。</p>
                    {draft.subtitle !== 'off' && <p>提取字幕需要完整读取视频和等量临时空间。</p>}
                    {draft.move && <p>整理时将一起移动同名字幕、NFO 和图片。</p>}
                    {(draft.nfo || draft.images || draft.move || draft.wash !== 'off') && (
                      <p>写回按「文件整理」中的规则执行。{draft.wash === 'auto' && '仅自动整理新入库的版本。'}</p>
                    )}
                    {(draft.old === 'archive' || draft.old === 'recycle') && (
                      <p>移动旧版前会再次确认，只移动视频。</p>
                    )}
                  </div>
                  <label className="flex items-start gap-2 text-[var(--text-primary)] leading-relaxed cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={saveConfirmChecked}
                      disabled={saving}
                      onChange={(e) => setSaveConfirmChecked(e.target.checked)}
                      className="mt-0.5 shrink-0 accent-[var(--accent)]"
                    />
                    <span className="min-w-0 break-words">我接受流量与网盘风控风险</span>
                  </label>
                  <div className="flex flex-wrap items-center gap-2">
                    <PrimaryCta size="sm" disabled={!saveConfirmChecked || saving} onClick={handleConfirmSave}>
                      <Check className="w-3.5 h-3.5" />
                      {saving ? '保存中…' : '确认并保存'}
                    </PrimaryCta>
                    <GlassCapsule
                      size="sm"
                      disabled={saving}
                      onClick={() => {
                        setSaveConfirmOpen(false);
                        setSaveConfirmChecked(false);
                      }}
                    >
                      取消
                    </GlassCapsule>
                  </div>
                </div>
              ) : null}

              {canRead && (
                <details className="group/read min-w-0 border-t border-[var(--stroke)]">
                  <summary className={`${DISCLOSURE_CLS} list-none [&::-webkit-details-marker]:hidden`}>
                    <FileVideo className="size-4 text-[var(--text-dim)]" />
                    单片读取
                    <ChevronDown className="ml-auto size-3.5 transition-transform group-open/read:rotate-180" />
                  </summary>
                  <div className="space-y-2 pb-3 min-w-0">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <GlassCapsule
                        size="sm"
                        aria-label="刷新列表"
                        title="刷新列表"
                        disabled={sourcesLoading || readBusy !== null}
                        onClick={() => void fetchSources(searchInput)}
                      >
                        <RefreshCw className={`w-3 h-3 ${sourcesLoading ? 'animate-spin' : ''}`} />
                      </GlassCapsule>
                      <input
                        type="text"
                        value={searchInput}
                        disabled={sourcesLoading || readBusy !== null}
                        aria-label="搜索文件"
                        placeholder="搜索文件名"
                        onChange={(e) => setSearchInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                            e.preventDefault();
                            void fetchSources(searchInput);
                          }
                        }}
                        className={`${INPUT_CLS} flex-1`}
                      />
                      <GlassCapsule
                        size="sm"
                        disabled={sourcesLoading || readBusy !== null}
                        className="shrink-0"
                        onClick={() => void fetchSources(searchInput)}
                      >
                        搜索
                      </GlassCapsule>
                    </div>

                    {sourcesError ? (
                      <div
                        role="alert"
                        className="px-2.5 py-2 rounded-lg bg-[var(--bg-raised)] border border-[var(--stroke-hi)] flex flex-wrap items-center justify-between gap-2"
                      >
                        <span className="text-[var(--danger)] min-w-0 flex-1 break-words">{sourcesError}</span>
                        <GlassCapsule
                          size="sm"
                          disabled={sourcesLoading}
                          onClick={() => void fetchSources(searchInput)}
                        >
                          手动刷新
                        </GlassCapsule>
                      </div>
                    ) : null}

                    {sources.length > 0 ? (
                      <div className="space-y-2 min-w-0">
                        <label className="block space-y-1 min-w-0">
                          <span className="sr-only">选择文件</span>
                          <select
                            value={selectedSourceId}
                            disabled={sourcesLoading || readBusy !== null}
                            onChange={(e) => {
                              setSelectedSourceId(e.target.value);
                              setFullRead(false);
                              setPendingFullRead(null);
                              setFullReadChecked(false);
                              setReadError('');
                              setReadMessage('');
                            }}
                            className={`${INPUT_CLS} truncate`}
                          >
                            {sources.map((item) => (
                              <option key={item.id} value={String(item.id)} className="bg-[var(--bg-raised)]">
                                {item.name}（{formatBytes(item.size)}）
                              </option>
                            ))}
                          </select>
                        </label>

                        {selectedSource ? (
                          <div className="space-y-2 min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {READ_CAPABILITY_ROWS.map((row) => {
                                const allowed = isSavedReadActionAllowed(row.key);
                                if (!allowed) return null;
                                const isRunning = readBusy === row.key;
                                return (
                                  <GlassCapsule
                                    key={row.key}
                                    size="sm"
                                    active={pendingFullRead?.action === row.key}
                                    disabled={!allowed || readBusy !== null}
                                    onClick={() => handleClickReadAction(row.key)}
                                  >
                                    {isRunning ? '执行中…' : row.buttonLabel}
                                  </GlassCapsule>
                                );
                              })}
                            </div>

                            {hasUnsavedReadDiff && <p className="text-[var(--gold)]">保存后读取权限才会更新。</p>}

                            <label className="flex items-start gap-2 text-[11px] text-[var(--text-primary)] leading-relaxed cursor-pointer select-none">
                              <input
                                type="checkbox"
                                checked={fullRead}
                                disabled={readBusy !== null}
                                onChange={(e) => {
                                  setFullRead(e.target.checked);
                                  setPendingFullRead(null);
                                  setFullReadChecked(false);
                                }}
                                className="mt-0.5 shrink-0 accent-[var(--accent)]"
                              />
                              <span className="min-w-0 break-words">仅本次允许完整读取</span>
                            </label>

                            {pendingFullRead ? (
                              <div
                                role="status"
                                className="rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-2.5 space-y-2 min-w-0"
                              >
                                <div className="font-semibold text-[var(--text-primary)]">
                                  完整读取 ·{' '}
                                  {READ_CAPABILITY_ROWS.find((r) => r.key === pendingFullRead.action)?.label}
                                </div>
                                <div className="text-[11px] text-[var(--text-dim)] leading-relaxed break-all tabular-nums">
                                  {pendingFullRead.sourceName} · {formatBytes(pendingFullRead.sourceSize)}
                                </div>
                                <p className="text-[11px] text-[var(--gold)] leading-relaxed break-words">
                                  本次解除 {serverData.policy.per_mib} MiB
                                  上限，仍计入日限。整片下载可能触发网盘风控。
                                </p>
                                <label className="flex items-start gap-2 text-[var(--text-primary)] leading-relaxed cursor-pointer select-none">
                                  <input
                                    type="checkbox"
                                    checked={fullReadChecked}
                                    disabled={readBusy !== null}
                                    onChange={(e) => setFullReadChecked(e.target.checked)}
                                    className="mt-0.5 shrink-0 accent-[var(--accent)]"
                                  />
                                  <span className="min-w-0 break-words">我接受本次完整读取的风险</span>
                                </label>
                                <div className="flex flex-wrap items-center gap-2">
                                  <PrimaryCta
                                    size="sm"
                                    disabled={!fullReadChecked || readBusy !== null}
                                    onClick={handleConfirmFullRead}
                                  >
                                    确认完整读取
                                  </PrimaryCta>
                                  <GlassCapsule
                                    size="sm"
                                    disabled={readBusy !== null}
                                    onClick={() => {
                                      setPendingFullRead(null);
                                      setFullReadChecked(false);
                                    }}
                                  >
                                    取消
                                  </GlassCapsule>
                                </div>
                              </div>
                            ) : null}
                          </div>
                        ) : null}
                      </div>
                    ) : sourcesLoaded && !sourcesLoading ? (
                      <p className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
                        {appliedQuery ? '未找到匹配的文件。' : '当前片库暂无可操作的文件记录。'}
                      </p>
                    ) : null}

                    {readMessage ? (
                      <div role="status" className="text-[11px] text-[var(--ink)] leading-relaxed break-words">
                        {readMessage}
                      </div>
                    ) : null}

                    {readError ? (
                      <div
                        role="alert"
                        className="px-2.5 py-2 rounded-lg bg-[var(--bg-raised)] border border-[var(--stroke-hi)] space-y-1.5"
                      >
                        <div className="flex items-start gap-1.5 text-[var(--danger)] leading-relaxed">
                          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                          <span className="min-w-0 break-words">{readError}</span>
                        </div>
                        <GlassCapsule
                          size="sm"
                          disabled={sourcesLoading || policyLoading}
                          onClick={() => {
                            void fetchPolicy({ preserveDirtyDraft: true });
                            void fetchSources(appliedQuery);
                          }}
                        >
                          <RefreshCw
                            className={`w-3 h-3 ${sourcesLoading || policyLoading ? 'animate-spin' : ''}`}
                          />
                          手动刷新
                        </GlassCapsule>
                      </div>
                    ) : null}
                  </div>
                </details>
              )}

              {canReview && (
                <details className="group/wash min-w-0 border-t border-[var(--stroke)]">
                  <summary className={`${DISCLOSURE_CLS} list-none [&::-webkit-details-marker]:hidden`}>
                    <ListChecks className="size-4 text-[var(--text-dim)]" />
                    洗版待办
                    <span className="ml-auto tabular-nums text-[var(--text-dim)]">
                      {washError ? '加载失败' : washItems.length + (washNext ? '+' : '')}
                    </span>
                    <ChevronDown className="size-3.5 transition-transform group-open/wash:rotate-180" />
                  </summary>
                  <div className="space-y-2 pb-3 min-w-0">
                    <div className="flex flex-wrap gap-2 items-center justify-between">
                      <GlassCapsule
                        size="sm"
                        disabled={washLoading || washBusyId !== null}
                        onClick={() => void fetchWash()}
                      >
                        <RefreshCw className={`w-3 h-3 ${washLoading ? 'animate-spin' : ''}`} />
                        刷新待办
                      </GlassCapsule>
                    </div>

                    {washPages.length > 1 || washNext ? (
                      <div className="flex flex-wrap items-center gap-2 text-[11px]">
                        <GlassCapsule
                          size="sm"
                          disabled={washLoading || washBusyId !== null || washPages.length < 2}
                          onClick={() => void fetchWash(washPages.slice(0, -1))}
                        >
                          上一页
                        </GlassCapsule>
                        <span>第 {washPages.length} 页</span>
                        <GlassCapsule
                          size="sm"
                          disabled={washLoading || washBusyId !== null || !washNext}
                          onClick={() => void fetchWash([...washPages, washNext])}
                        >
                          下一页
                        </GlassCapsule>
                      </div>
                    ) : null}

                    {washMessage ? (
                      <div role="status" className="text-[11px] text-[var(--ink)] leading-relaxed break-words">
                        {washMessage}
                      </div>
                    ) : null}

                    {washError ? (
                      <div
                        role="alert"
                        className="px-2.5 py-2 rounded-lg bg-[var(--bg-raised)] border border-[var(--stroke-hi)] space-y-1.5"
                      >
                        <div className="flex items-start gap-1.5 text-[var(--danger)] leading-relaxed">
                          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                          <span className="min-w-0 break-words">{washError}</span>
                        </div>
                        <GlassCapsule size="sm" disabled={washLoading} onClick={() => void fetchWash()}>
                          <RefreshCw className={`w-3 h-3 ${washLoading ? 'animate-spin' : ''}`} />
                          手动刷新
                        </GlassCapsule>
                      </div>
                    ) : null}

                    {washItems.length > 0 ? (
                      <div className="space-y-2 min-w-0">
                        {washItems.map((item) => {
                          const isConfirming =
                            pendingWash !== null &&
                            pendingWash.id === item.id &&
                            pendingWash.version === item.version &&
                            pendingWash.action === item.action;
                          const isBusyItem = washBusyId === item.id;
                          return (
                            <div
                              key={`${item.id}:${item.version}:${item.action}`}
                              className="rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] p-2.5 space-y-2 min-w-0"
                            >
                              <div className="flex flex-wrap items-start justify-between gap-2 min-w-0">
                                <div className="space-y-1 min-w-0 flex-1">
                                  <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                                    <span className="font-medium text-[var(--text-primary)] break-words">
                                      {item.label}
                                    </span>
                                  </div>
                                  {item.detail ? (
                                    <p className="text-[11px] text-[var(--text-dim)] leading-relaxed whitespace-pre-wrap break-words">
                                      {item.detail}
                                    </p>
                                  ) : null}
                                </div>

                                {item.action !== 'none' ? (
                                  <GlassCapsule
                                    size="sm"
                                    active={isConfirming}
                                    disabled={washBusyId !== null}
                                    className="shrink-0"
                                    onClick={() => {
                                      setWashError('');
                                      setWashMessage('');
                                      setWashConfirmChecked(false);
                                      setPendingWash({
                                        id: item.id,
                                        version: item.version,
                                        label: item.label,
                                        action: item.action as Exclude<CloudWashItemAction, 'none'>,
                                      });
                                    }}
                                  >
                                    {isBusyItem ? '处理中…' : WASH_ACTION_LABEL[item.action]}
                                  </GlassCapsule>
                                ) : null}
                              </div>

                              {isConfirming && pendingWash ? (
                                <div
                                  role="status"
                                  className="rounded-lg bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-2.5 space-y-2 min-w-0"
                                >
                                  <div className="font-medium text-[var(--text-primary)] break-words">
                                    {WASH_ACTION_LABEL[pendingWash.action]}
                                  </div>
                                  <label className="flex items-start gap-2 text-[11px] text-[var(--text-primary)] leading-relaxed cursor-pointer select-none">
                                    <input
                                      type="checkbox"
                                      checked={washConfirmChecked}
                                      disabled={washBusyId !== null}
                                      onChange={(e) => setWashConfirmChecked(e.target.checked)}
                                      className="mt-0.5 shrink-0 accent-[var(--accent)]"
                                    />
                                    <span className="min-w-0 break-words">我已核对文件与位置</span>
                                  </label>
                                  <div className="flex flex-wrap items-center gap-2">
                                    <PrimaryCta
                                      size="sm"
                                      disabled={!washConfirmChecked || washBusyId !== null}
                                      onClick={() => void handleConfirmWash()}
                                    >
                                      {isBusyItem ? '执行中…' : '确认执行'}
                                    </PrimaryCta>
                                    <GlassCapsule
                                      size="sm"
                                      disabled={washBusyId !== null}
                                      onClick={() => {
                                        setPendingWash(null);
                                        setWashConfirmChecked(false);
                                      }}
                                    >
                                      取消
                                    </GlassCapsule>
                                  </div>
                                </div>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    ) : washLoaded && !washLoading ? (
                      <p className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">暂无待办</p>
                    ) : null}
                  </div>
                </details>
              )}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
};
