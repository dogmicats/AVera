import React from 'react';
import { TransportError } from '@/adapters/transport';
import { AlertTriangle, ArrowRight, Search, X } from 'lucide-react';
import type { PluginDescriptor } from '@/api/averaV1';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

export const SMALL_PLUGIN_THRESHOLD = 6;
const MAX_INLINE_PURPOSE_BADGES = 3;

export interface PluginPurposeOption {
  id: string;
  label: string;
}

export type PluginViewItem = PluginDescriptor;

export type PluginStatusFilter = 'all' | 'error' | 'enabled' | 'disabled';
export type PluginSourceFilter = 'all' | 'local' | 'builtin';

export interface PluginFilterState {
  query: string;
  purpose: string;
  status: PluginStatusFilter;
  source: PluginSourceFilter;
}

const LEGACY_SLOT_LABELS: Record<string, string> = {
  sources: '来源',
  scrapers: '刮削',
  enrichers: '补全',
  actions: '操作',
  automations: '自动任务',
  themes_widgets: '外观',
};

const DOWNLOAD_SEARCH_KEYWORDS = [
  '下载',
  'download',
  '115',
  'pikpak',
  '网盘',
  '离线',
  '转存',
  '接收脚本',
  '磁力',
  'magnet',
  'ed2k',
];

const DOWNLOAD_PREFIX_TARGETS: Array<{ word: string; minLen: number }> = [
  { word: 'download', minLen: 4 },
  { word: 'pikpak', minLen: 3 },
  { word: 'magnet', minLen: 4 },
];

function dedupeStrings(values: unknown[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of values) {
    if (typeof raw !== 'string') continue;
    const trimmed = raw.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

export function normalizePurposeOptions(raw: unknown): PluginPurposeOption[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: PluginPurposeOption[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const id = String((item as { id?: unknown }).id ?? '').trim();
    const label = String((item as { label?: unknown }).label ?? '').trim();
    if (!id || !label || seen.has(id)) continue;
    seen.add(id);
    out.push({ id, label });
  }
  return out;
}

export function getPluginAuthor(p: PluginViewItem): string {
  const direct = (p as { author?: unknown }).author;
  const manifestAuthor = (p.manifest as Record<string, unknown> | undefined)?.author;
  const raw = direct ?? manifestAuthor;
  if (typeof raw === 'string') return raw.trim();
  if (raw && typeof raw === 'object' && 'name' in raw && typeof (raw as { name?: unknown }).name === 'string') {
    return String((raw as { name: string }).name).trim();
  }
  return '';
}

export function isLocalPlugin(p: PluginViewItem): boolean {
  const st = String(p.source_type || '').trim().toLowerCase();
  return st === 'local' || st === 'user' || st === 'custom' || st === 'external';
}

export function isPluginError(p: PluginViewItem): boolean {
  const status = String(p.status || '').trim().toLowerCase();
  if (p.error && String(p.error).trim().length > 0) return true;
  if (status === 'error' || status === 'failed') return true;
  if (p.enabled && status && status !== 'loaded') return true;
  return false;
}

export function getEffectivePurposes(p: PluginViewItem): string[] {
  if (Array.isArray(p.purposes) && p.purposes.length > 0) {
    return dedupeStrings(p.purposes);
  }
  if (Array.isArray(p.purpose_override) && p.purpose_override.length > 0) {
    return dedupeStrings(p.purpose_override);
  }
  if (Array.isArray(p.auto_purposes) && p.auto_purposes.length > 0) {
    return dedupeStrings(p.auto_purposes);
  }
  const slot = String(p.slot || '').trim();
  return slot ? [slot] : [];
}

export function getOrderedPurposes(p: PluginViewItem, purposeOptions: PluginPurposeOption[]): string[] {
  const ids = getEffectivePurposes(p);
  if (purposeOptions.length === 0) return ids;
  const orderIndex = new Map<string, number>();
  purposeOptions.forEach((opt, idx) => orderIndex.set(opt.id, idx));
  return [...ids].sort((a, b) => {
    const ia = orderIndex.has(a) ? (orderIndex.get(a) as number) : Number.MAX_SAFE_INTEGER;
    const ib = orderIndex.has(b) ? (orderIndex.get(b) as number) : Number.MAX_SAFE_INTEGER;
    return ia - ib;
  });
}

export function getPurposeLabel(
  id: string,
  purposeLabelMap: Map<string, string>,
  allowLegacySlotFallback: boolean,
): string {
  const mapped = purposeLabelMap.get(id);
  if (mapped) return mapped;
  if (allowLegacySlotFallback && LEGACY_SLOT_LABELS[id]) {
    return LEGACY_SLOT_LABELS[id];
  }
  return id;
}

export function hasManualPurposeOverride(p: PluginViewItem): boolean {
  return Array.isArray(p.purpose_override) && p.purpose_override.some((v) => typeof v === 'string' && v.trim().length > 0);
}

export function buildPluginSearchHaystack(
  p: PluginViewItem,
  purposeLabelMap: Map<string, string>,
  allowLegacySlotFallback: boolean,
): string {
  const purposes = getEffectivePurposes(p);
  const purposeLabels = purposes.map((id) => getPurposeLabel(id, purposeLabelMap, allowLegacySlotFallback));
  const parts = [
    p.name,
    p.description,
    getPluginAuthor(p),
    p.id,
    p.plugin_id,
    ...purposeLabels,
  ];
  return parts
    .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    .join(' ')
    .toLowerCase();
}

export function matchesPluginQuery(
  p: PluginViewItem,
  query: string,
  purposeLabelMap: Map<string, string>,
  allowLegacySlotFallback: boolean,
): boolean {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return true;
  const haystack = buildPluginSearchHaystack(p, purposeLabelMap, allowLegacySlotFallback);
  return tokens.every((tok) => haystack.includes(tok));
}

export function shouldShowDownloadHint(
  query: string,
  purposeFilter: string,
  purposeLabelMap: Map<string, string>,
  allowLegacySlotFallback: boolean,
  downloadBridge?: PluginViewItem,
): boolean {
  const normalizedQuery = query.trim().toLowerCase();
  if (normalizedQuery) {
    const tokens = normalizedQuery.split(/\s+/).filter(Boolean);
    const keywordMatched = tokens.some(
      (tok) =>
        DOWNLOAD_SEARCH_KEYWORDS.some((kw) => tok.includes(kw)) ||
        DOWNLOAD_PREFIX_TARGETS.some(({ word, minLen }) => tok.length >= minLen && word.startsWith(tok)),
    );
    if (keywordMatched) return true;
    if (downloadBridge && matchesPluginQuery(downloadBridge, normalizedQuery, purposeLabelMap, allowLegacySlotFallback)) {
      return true;
    }
  }
  if (purposeFilter) {
    if (downloadBridge && getEffectivePurposes(downloadBridge).includes(purposeFilter)) {
      return true;
    }
    const label = purposeLabelMap.get(purposeFilter) || '';
    if (label.includes('下载')) return true;
  }
  return false;
}

export function filterPlugins(
  items: PluginViewItem[],
  filters: PluginFilterState,
  purposeLabelMap: Map<string, string>,
  allowLegacySlotFallback: boolean,
): PluginViewItem[] {
  const filtered = items.filter((p) => {
    if (filters.purpose) {
      const purposes = getEffectivePurposes(p);
      if (!purposes.includes(filters.purpose)) return false;
    }
    if (filters.status === 'error' && !isPluginError(p)) return false;
    if (filters.status === 'enabled' && !p.enabled) return false;
    if (filters.status === 'disabled' && p.enabled) return false;
    if (filters.source === 'local' && !isLocalPlugin(p)) return false;
    if (filters.source === 'builtin' && isLocalPlugin(p)) return false;
    if (filters.query.trim() && !matchesPluginQuery(p, filters.query, purposeLabelMap, allowLegacySlotFallback)) {
      return false;
    }
    return true;
  });

  return filtered;
}

export interface PluginFacets {
  total: number;
  errorCount: number;
  enabledCount: number;
  disabledCount: number;
  localCount: number;
  builtinCount: number;
  purposeOptions: Array<PluginPurposeOption & { count: number }>;
  purposeLabelMap: Map<string, string>;
}

export function computePluginFacets(
  items: PluginViewItem[],
  backendPurposeOptions: PluginPurposeOption[],
  selectedPurpose: string,
): PluginFacets {
  let errorCount = 0;
  let enabledCount = 0;
  let disabledCount = 0;
  let localCount = 0;
  let builtinCount = 0;
  const purposeCounts = new Map<string, number>();
  const discoveredOrder: string[] = [];

  for (const p of items) {
    if (isPluginError(p)) errorCount += 1;
    if (p.enabled) enabledCount += 1;
    else disabledCount += 1;
    if (isLocalPlugin(p)) localCount += 1;
    else builtinCount += 1;

    for (const pid of getEffectivePurposes(p)) {
      if (!purposeCounts.has(pid)) discoveredOrder.push(pid);
      purposeCounts.set(pid, (purposeCounts.get(pid) ?? 0) + 1);
    }
  }

  const purposeLabelMap = new Map<string, string>();
  const options: Array<PluginPurposeOption & { count: number }> = [];

  if (backendPurposeOptions.length > 0) {
    const known = new Set<string>();
    for (const opt of backendPurposeOptions) {
      purposeLabelMap.set(opt.id, opt.label);
      known.add(opt.id);
      const count = purposeCounts.get(opt.id) ?? 0;
      if (count > 0 || opt.id === selectedPurpose) {
        options.push({ ...opt, count });
      }
    }
    for (const pid of discoveredOrder) {
      if (known.has(pid)) continue;
      const count = purposeCounts.get(pid) ?? 0;
      if (count > 0 || pid === selectedPurpose) {
        options.push({ id: pid, label: pid, count });
      }
    }
  } else {
    for (const pid of discoveredOrder) {
      const label = LEGACY_SLOT_LABELS[pid] || pid;
      purposeLabelMap.set(pid, label);
      options.push({ id: pid, label, count: purposeCounts.get(pid) ?? 0 });
    }
    if (selectedPurpose && !purposeLabelMap.has(selectedPurpose)) {
      const label = LEGACY_SLOT_LABELS[selectedPurpose] || selectedPurpose;
      purposeLabelMap.set(selectedPurpose, label);
      options.push({ id: selectedPurpose, label, count: 0 });
    }
  }

  return {
    total: items.length,
    errorCount,
    enabledCount,
    disabledCount,
    localCount,
    builtinCount,
    purposeOptions: options,
    purposeLabelMap,
  };
}

export function formatPurposeSaveError(error: unknown): string {
  if (error instanceof TransportError && [401, 403].includes(error.status)) {
    return '需要管理员权限才能调整用途。';
  }
  if (error instanceof TransportError && error.status === 404) return '插件已变化，请刷新列表。';
  return '暂时无法保存用途，选择已保留。请检查连接后重试。';
}

const selectControlClass =
  'w-full sm:w-auto min-w-0 px-2.5 py-2 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke)] text-xs text-[var(--text-primary)] focus:outline-none focus:border-[var(--ink)] cursor-pointer';

export const PluginFilterBar: React.FC<{
  filters: PluginFilterState;
  facets: PluginFacets;
  filteredCount: number;
  hasActiveFilter: boolean;
  onChange: (patch: Partial<PluginFilterState>) => void;
  onClear: () => void;
}> = ({ filters, facets, filteredCount, hasActiveFilter, onChange, onClear }) => {
  return (
    <div role="search" aria-label="筛选插件" className="space-y-2.5">
      <div className="flex flex-col sm:flex-row gap-2 min-w-0">
        <div className="relative flex-1 min-w-0">
          <Search
            aria-hidden="true"
            className="w-3.5 h-3.5 text-[var(--text-faint)] pointer-events-none absolute left-3 top-1/2 -translate-y-1/2"
          />
          <input
            type="search"
            aria-label="搜索插件"
            value={filters.query}
            onChange={(e) => onChange({ query: e.target.value })}
            placeholder="搜索名称、说明、作者、ID 或用途…"
            className="w-full min-w-0 pl-8 pr-8 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
          />
          {filters.query ? (
            <button
              type="button"
              aria-label="清空搜索词"
              onClick={() => onChange({ query: '' })}
              className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded-md text-[var(--text-faint)] hover:text-white cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          ) : null}
        </div>

        <div className="grid grid-cols-2 gap-2 sm:flex sm:shrink-0 min-w-0">
          <select
            aria-label="按插件状态筛选"
            value={filters.status}
            onChange={(e) => onChange({ status: e.target.value as PluginStatusFilter })}
            className={selectControlClass}
          >
            <option value="all" className="bg-[var(--bg-raised)] text-[var(--text-primary)]">
              全部状态（{facets.total}）
            </option>
            <option value="error" className="bg-[var(--bg-raised)] text-[var(--text-primary)]">
              异常（{facets.errorCount}）
            </option>
            <option value="enabled" className="bg-[var(--bg-raised)] text-[var(--text-primary)]">
              已启用（{facets.enabledCount}）
            </option>
            <option value="disabled" className="bg-[var(--bg-raised)] text-[var(--text-primary)]">
              已停用（{facets.disabledCount}）
            </option>
          </select>

          <select
            aria-label="按插件来源筛选"
            value={filters.source}
            onChange={(e) => onChange({ source: e.target.value as PluginSourceFilter })}
            className={selectControlClass}
          >
            <option value="all" className="bg-[var(--bg-raised)] text-[var(--text-primary)]">
              全部来源
            </option>
            <option value="local" className="bg-[var(--bg-raised)] text-[var(--text-primary)]">
              自装（{facets.localCount}）
            </option>
            <option value="builtin" className="bg-[var(--bg-raised)] text-[var(--text-primary)]">
              内置（{facets.builtinCount}）
            </option>
          </select>
        </div>
      </div>

      {facets.purposeOptions.length > 1 || filters.purpose ? (
        <div role="group" aria-label="按用途筛选" className="flex flex-nowrap sm:flex-wrap items-center gap-1.5 min-w-0 overflow-x-auto sm:overflow-visible overscroll-x-contain scroll-px-2 py-0.5 pr-4 sm:py-0 sm:pr-0 sm:scroll-px-0">
          <button
            type="button"
            aria-pressed={filters.purpose === ''}
            onClick={() => onChange({ purpose: '' })}
            className={`shrink-0 whitespace-nowrap select-none sm:shrink sm:whitespace-normal px-2.5 py-1.5 sm:py-1 rounded-full border text-xs transition-colors cursor-pointer ${
              filters.purpose === ''
                ? 'border-[var(--accent)] bg-[var(--soft)] text-[var(--ink)]'
                : 'border-[var(--stroke)] text-[var(--text-dim)] hover:bg-[var(--hover)] hover:text-white'
            }`}
          >
            全部用途
          </button>
          {facets.purposeOptions.map((opt) => {
            const active = filters.purpose === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                aria-pressed={active}
                onClick={() => onChange({ purpose: active ? '' : opt.id })}
                className={`shrink-0 whitespace-nowrap select-none sm:shrink sm:max-w-full sm:whitespace-normal sm:break-words px-2.5 py-1.5 sm:py-1 rounded-full border text-xs transition-colors cursor-pointer ${
                  active
                    ? 'border-[var(--accent)] bg-[var(--soft)] text-[var(--ink)]'
                    : 'border-[var(--stroke)] text-[var(--text-dim)] hover:bg-[var(--hover)] hover:text-white'
                }`}
              >
                {opt.label}
                <span className="ml-1 text-[10px] opacity-75 tabular-nums">{opt.count}</span>
              </button>
            );
          })}
        </div>
      ) : null}

      {facets.errorCount > 0 || hasActiveFilter ? (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            {facets.errorCount > 0 ? (
              <button
                type="button"
                aria-pressed={filters.status === 'error'}
                onClick={() => onChange({ status: filters.status === 'error' ? 'all' : 'error' })}
                className="inline-flex items-center gap-1.5 text-[var(--danger)] hover:underline cursor-pointer"
              >
                <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                <span>
                  {filters.status === 'error'
                    ? `正在筛选异常 · 显示全部状态`
                    : `${facets.errorCount} 款插件异常 · 仅看异常`}
                </span>
              </button>
            ) : null}
            {hasActiveFilter ? (
              <span role="status" className="text-[var(--text-dim)] tabular-nums">
                匹配 {filteredCount} / {facets.total} 款
              </span>
            ) : null}
          </div>
          {hasActiveFilter ? (
            <button
              type="button"
              onClick={onClear}
              className="text-xs text-[var(--ink)] hover:underline cursor-pointer shrink-0"
            >
              清空筛选
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};

export const DownloadToolsHint: React.FC<{
  onOpenDownloads: () => void;
}> = ({ onOpenDownloads }) => (
  <div
    role="note"
    aria-label="下载工具页面提示"
    className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs"
  >
    <span className="text-[var(--text-dim)] min-w-0">
      在下载中心管理任务与目录。自建脚本收在「下载服务」的更多方式里。
    </span>
    <button
      type="button"
      onClick={onOpenDownloads}
      className="inline-flex items-center gap-1 font-medium text-[var(--ink)] hover:underline cursor-pointer shrink-0"
    >
      前往下载服务
      <ArrowRight className="w-3.5 h-3.5" />
    </button>
  </div>
);

export const PluginEmptyState: React.FC<{
  onClear: () => void;
}> = ({ onClear }) => (
  <div
    role="status"
    className="rounded-2xl border border-dashed border-[var(--stroke)] bg-white/[0.02] px-4 py-6 text-center space-y-2.5"
  >
    <p className="text-sm font-medium text-white">没有找到匹配的插件</p>
    <p className="text-xs text-[var(--text-dim)]">
      可尝试更换关键词，或清空当前用途、状态与来源筛选条件。
    </p>
    <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
      <GlassCapsule size="sm" onClick={onClear}>
        清空筛选
      </GlassCapsule>
    </div>
  </div>
);

export const PluginPurposeBadges: React.FC<{
  purposes: string[];
  activePurpose: string;
  purposeLabelMap: Map<string, string>;
  allowLegacySlotFallback: boolean;
}> = ({ purposes, activePurpose, purposeLabelMap, allowLegacySlotFallback }) => {
  if (purposes.length === 0) return null;

  let visible = purposes.slice(0, MAX_INLINE_PURPOSE_BADGES);
  if (purposes.length > MAX_INLINE_PURPOSE_BADGES && activePurpose && purposes.includes(activePurpose) && !visible.includes(activePurpose)) {
    visible = [activePurpose, ...purposes.filter((id) => id !== activePurpose).slice(0, MAX_INLINE_PURPOSE_BADGES - 1)];
  }
  const hidden = purposes.filter((id) => !visible.includes(id));

  return (
    <>
      {visible.map((pid) => {
        const label = getPurposeLabel(pid, purposeLabelMap, allowLegacySlotFallback);
        return (
          <span
            key={pid}
            className="px-2 py-0.5 rounded-full text-[10px] bg-[var(--soft)] text-[var(--ink)]"
          >
            {label}
          </span>
        );
      })}
      {hidden.length > 0 ? (
        <span
          title={hidden.map((pid) => getPurposeLabel(pid, purposeLabelMap, allowLegacySlotFallback)).join('、')}
          aria-label={`其余 ${hidden.length} 项用途：${hidden
            .map((pid) => getPurposeLabel(pid, purposeLabelMap, allowLegacySlotFallback))
            .join('、')}`}
          className="px-1.5 py-0.5 rounded-full text-[10px] bg-white/10 text-[var(--text-dim)]"
        >
          +{hidden.length}
        </span>
      ) : null}
    </>
  );
};

export const PluginPurposeEditor: React.FC<{
  plugin: PluginViewItem;
  options: PluginPurposeOption[];
  selected: string[];
  purposeLabelMap: Map<string, string>;
  saving: boolean;
  error: string;
  onToggleOption: (purposeId: string) => void;
  onSave: () => void;
  onResetAuto: () => void;
  onCancel: () => void;
}> = ({
  plugin,
  options,
  selected,
  purposeLabelMap,
  saving,
  error,
  onToggleOption,
  onSave,
  onResetAuto,
  onCancel,
}) => {
  const autoLabels = (Array.isArray(plugin.auto_purposes) ? plugin.auto_purposes : [])
    .map((id) => purposeLabelMap.get(id) || id)
    .filter(Boolean);
  const manualOverride = hasManualPurposeOverride(plugin);

  return (
    <fieldset
      disabled={saving}
      aria-label={`调整 ${plugin.name} 的用途分类`}
      className="pt-3 border-t border-[var(--stroke)] space-y-2.5 text-xs min-w-0"
    >
      <legend className="sr-only">调整 {plugin.name} 的用途分类</legend>
      <div className="space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="font-medium text-white">调整显示用途</span>
          <span className="text-[11px] text-[var(--text-faint)]">
            {manualOverride ? '当前为手动归类' : '当前为自动识别'}
          </span>
        </div>
        <p className="text-[11px] text-[var(--text-dim)]">
          所有管理员都能看到此分类。调整用途不会改变插件的开关和设置。
          {autoLabels.length > 0 ? ` 自动识别为${autoLabels.join('、')}。` : ''}
        </p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 min-w-0">
        {options.map((opt) => {
          const checked = selected.includes(opt.id);
          return (
            <label
              key={opt.id}
              className={`flex items-center gap-2 px-2.5 py-1.5 rounded-xl border cursor-pointer transition-colors min-w-0 ${
                checked
                  ? 'border-[var(--accent)] bg-[var(--soft)] text-[var(--ink)]'
                  : 'border-[var(--stroke)] bg-white/[0.03] text-[var(--text-dim)] hover:bg-[var(--hover)]'
              }`}
            >
              <input
                type="checkbox"
                checked={checked}
                onChange={() => onToggleOption(opt.id)}
                className="accent-[var(--accent)] shrink-0"
              />
              <span title={opt.label} className="truncate">{opt.label}</span>
            </label>
          );
        })}
      </div>

      {error ? (
        <p role="alert" className="text-xs text-[var(--danger)]">
          {error}
        </p>
      ) : selected.length === 0 ? (
        <p className="text-[11px] text-[var(--text-dim)]">
          请至少勾选 1 项用途，或直接点「恢复自动」。
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2 pt-0.5">
        <GlassCapsule size="sm" disabled={saving} onClick={onCancel}>
          取消
        </GlassCapsule>
        <GlassCapsule size="sm" disabled={saving} onClick={onResetAuto}>
          恢复自动
        </GlassCapsule>
        <PrimaryCta size="sm" disabled={saving || selected.length === 0} onClick={onSave}>
          {saving ? '保存中…' : '保存用途'}
        </PrimaryCta>
      </div>
    </fieldset>
  );
};
