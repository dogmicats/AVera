import { linkProtocol, resolveDefaultDownloadRoute } from '@/components/downloads/defaultRoute';
import { RadarCatalogue } from '@/components/RadarCatalogue';
import { RadarDownload } from '@/components/downloads/RadarDownload';
import { SaveResource } from '@/components/downloads/SaveResource';
import {
  changeDownload,
  downloadChoices,
  previewDownloads,
  selectDownload,
  transfersChanged,
  type DownloadChoices,
  type DownloadTask,
} from '@/api/downloads';
import { PoolHandoff, describeResource } from '@/components/PoolHandoff';
import {
  PoolReviewAutoToggle,
  PoolReviewCardDetails,
  PoolReviewCover,
  PoolReviewDialog,
  PoolReviewEnableConfirmBanner,
  cleanPoolCardTitle,
  formatPoolReleaseDate,
  usePoolReviewController,
  type PoolItemsResponseWithReview,
  type PoolReviewItem,
} from '@/components/PoolReview';
import { SiteRepairLink } from '@/components/SiteRepairLink';
import type { SniffSource } from '@/api/averaV1';
import React, { useEffect, useState } from 'react';
import { useLocation, useNavigate, useNavigationType, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronUp,
  ClipboardCopy,
  Download,
  GalleryHorizontalEnd,
  LayoutGrid,
  Layers,
  Magnet,
  Plus,
  Radar as RadarIcon,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  X,
  Zap,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { HorizontalScrollRail } from '@/components/ui/HorizontalScrollRail';
import type { RadarFollow, RadarItem, RadarItemMatch, RadarResponse } from '@/types/amane';
import { RadarRoster, checkpoint, progressText, CoverageLine } from '@/components/RadarRoster';
import { fetchRadar, chooseActorWork, setRadarItemState, toggleRadarFollow, triggerRadarSync } from '@/api/client';
import { isShelfNumber } from '@/api/radarShelf';
import {
  createRadarSubscription,
  deleteRadarSubscription,
  fetchRadarSubscriptions,
  importPoolBatch,
  type CreatableRadarKind,
  type RadarSubscription,
  type RadarSyncStatus,
  type RadarKind,
  createOrUpdatePoolChannel,
  dispatchReadyWantedPool,
  fetchPoolChannels,
  fetchPoolItems,
  listReceivingTools,
  fetchPoolTombstones,
  pasteLinksForItem,
  recheckWantedPool,
  restoreTombstone,
  retryPoolDelivery,
  setPoolTarget,
  sniffLinksForItem,
  sniffPoolItem,
  syncPoolIntakeFeed,
  updatePoolChannel,
  type PoolChannelConfig,
  type PoolItem,
  type WaitTarget,
  type WaitTargetEdition,
} from '@/api/averaV1';
import { MarkBadges } from '@/components/media/MarkBadges';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { isReviewArtworkPath, QueuedImage, ReviewArtwork } from '@/components/MemoryImage';
import { retryRadarSources } from '@/adapters/radarRetry';
import { copyToClipboard } from '@/utils/clipboard';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  GlassIconButton,
  PrimaryCta,
  SectionHeader,
} from '@/components/ui/GlassKit';
import { ArrivalsEntry } from '@/components/Arrivals';
import { SubscriptionReviewEntries } from '@/components/plugins/SubscriptionReviewEntries';
import { WorkSources, type PoolIntakeFeed, type PoolIntakeResponse } from '@/components/WorkSources';
import {
  FeedSyncStatus,
  describeSourceHealth,
  formatFeedScheduleLabel,
  formatHealthClock,
  formatHealthRelativeTime,
  formatSyncResultToast,
  isFeedLegacyStale,
  normalizeSourceHealth,
  sanitizeHealthText,
  sanitizeSourceLabel,
  selectFocusedIntakeFeed,
} from '@/components/FeedSyncStatus';

type MainMode = 'radar' | 'pool' | 'manage' | 'tombstones';
type PoolView = 'cards' | 'swipe';
type PoolDecision = 'want' | 'tombstone' | 'defer' | 'cancel' | 'undo' | 'revert' | 'promote';
type PoolLink = NonNullable<PoolItem['links']>[number] & {
  badges?: string[];
  marks?: string[];
  version_key?: string;
  version_label?: string;
  protocol?: string;
  quality_score?: number;
};

interface PoolSummaryCounts {
  review: number;
  recent: number;
  wanted: number;
  issues: number;
}

const VALID_POOL_STATES = new Set(['', 'review', 'recent', 'history', 'wanted', 'deferred', 'fulfilled', 'needs_review', 'new', 'upgrade_available', 'folded_compilation']);
function parsePoolStateParam(raw: string | null): string | undefined {
  if (raw == null) return undefined;
  const clean = raw.trim();
  if (!clean || clean === 'all') return '';
  return VALID_POOL_STATES.has(clean) ? clean : undefined;
}

async function postPoolDecisionV1(
  itemId: number,
  decision: PoolDecision,
  revision?: string,
  autoDownload?: boolean,
): Promise<Record<string, unknown>> {
  const payload: Record<string, unknown> = { decision };
  if (revision) payload.revision = revision;
  if (autoDownload !== undefined) payload.auto_download = autoDownload;
  return transport.request(`/api/v1/pool/items/${itemId}/decide`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

async function postPoolBatchDecideV1(payload: {
  item_ids: number[];
  decision: 'want' | 'tombstone' | 'defer';
  trigger_action?: string;
  revisions?: Record<number, string>;
}): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/pool/items/batch-decide', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

function extractBatchFailedIds(result: Record<string, unknown>, requested: number[]): number[] {
  const allowed = new Set(requested);
  const found = new Set<number>();
  const addId = (raw: unknown) => {
    const n = Number(raw);
    if (Number.isSafeInteger(n) && allowed.has(n)) found.add(n);
  };
  for (const field of ['failed_ids', 'failed_item_ids'] as const) {
    const arr = result[field];
    if (Array.isArray(arr)) arr.forEach(addId);
  }
  if (Array.isArray(result.errors)) {
    for (const err of result.errors) {
      if (err && typeof err === 'object') {
        const rec = err as Record<string, unknown>;
        addId(rec.item_id ?? rec.id);
      }
    }
  }
  if (Array.isArray(result.results)) {
    for (const row of result.results) {
      if (row && typeof row === 'object') {
        const rec = row as Record<string, unknown>;
        if (rec.ok === false || rec.failed === true || Boolean(rec.error) || rec.status === 'failed' || rec.status === 'conflict') {
          addId(rec.item_id ?? rec.id);
        }
      }
    }
  }
  return Array.from(found);
}

// 部分来源将链接和版本对比放在导入时的原始资料中；补资料字段通过交叉类型接入。
type ReviewItem = PoolReviewItem<PoolItem> & {
  payload?: {
    poster_url?: string;
    links?: string[];
    compare?: { current_label?: string; incoming_label?: string };
  };
};

function historicalDecision(item: ReviewItem) {
  return ['queued', 'verify', 'uncertain', 'ignored'].includes(item.work?.stage ?? '');
}

const kindLabels: Record<RadarKind, string> = {
  actor: '演员',
  studio: '厂牌',
  series: '系列',
  director: '导演',
  keyword: '关键词',
  anime: '动画系列',
  creator: '国产/网黄',
};
const CREATABLE_KINDS: CreatableRadarKind[] = ['actor', 'studio', 'series', 'director', 'keyword', 'anime'];
const KIND_PLACEHOLDERS: Record<CreatableRadarKind, string> = {
  actor: '输入演员名称',
  studio: '输入厂牌全名',
  series: '输入系列全名',
  director: '输入导演全名',
  keyword: '输入标题关键词',
  anime: '输入动画系列全名',
};
const KIND_HINTS: Record<CreatableRadarKind, string> = {
  actor: '仅保存关注，不会立即检查；如需结果可手动更新。',
  studio: '同名厂牌可能不唯一，建议填全名；仅保存订阅，不会立即检查。',
  series: '同名系列可能不唯一，建议填全名；仅保存订阅，不会立即检查。',
  director: '同名导演可能不唯一，建议填全名；仅保存订阅，不会立即检查。',
  keyword: '关键词仅匹配作品标题；仅保存订阅，不会立即检查。',
  anime: '按动画系列全名匹配单集；仅保存订阅，不会立即检查。',
};
const FULL_NAME_KINDS = new Set<string>(['studio', 'series', 'director', 'anime']);
const NON_JAV_RADAR_KINDS = new Set<string>(['anime', 'creator']);
const inputClass = 'rounded-xl border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-[var(--text-primary)]';

function kindLabel(kind?: string): string {
  if (!kind) return '订阅';
  return Object.hasOwn(kindLabels, kind) ? kindLabels[kind as RadarKind] : kind;
}

function parseSources(raw?: string[] | string | null): string[] {
  if (Array.isArray(raw)) return raw.map(s => String(s || '').trim()).filter(Boolean);
  if (typeof raw === 'string') return raw.split(/[,，]/).map(s => s.trim()).filter(Boolean);
  return [];
}

function formatSyncTime(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const now = Date.now();
  const diffMin = Math.floor((now - d.getTime()) / 60000);
  if (diffMin >= -5 && diffMin < 1) return '刚刚';
  if (diffMin >= 1 && diffMin < 60) return `${diffMin} 分钟前`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr >= 1 && diffHr < 24) return `${diffHr} 小时前`;
  const pad = (n: number) => String(n).padStart(2, '0');
  const sameYear = d.getFullYear() === new Date(now).getFullYear();
  return sameYear
    ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
    : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function pickLatestIso(values: Array<string | null | undefined>): string | null {
  return values.reduce<string | null>((latest, iso) => {
    if (!iso) return latest;
    if (!latest) return iso;
    const tNew = Date.parse(iso);
    const tCur = Date.parse(latest);
    if (Number.isNaN(tNew)) return latest;
    return Number.isNaN(tCur) || tNew > tCur ? iso : latest;
  }, null);
}

function isUnconfiguredCreatorError(kind: string, error: string): boolean {
  if (kind !== 'creator' || !error) return false;
  return /未配置|未启用|无可用.*来源|没有.*来源|未安装|no.*source|not.*config|unconfigured|provider.*missing|plugin/i.test(error);
}

interface ResolvedSubStatus {
  coverage?: RadarFollow['coverage'];
  status: RadarSyncStatus | 'partial';
  lastSync: string | null;
  lastAttempt: string | null;
  lastError: string;
  lastFetched: number | null;
  lastAdded: number | null;
  lastSources: string[];
  unconfiguredCreator: boolean;
}

function resolveSubStatus(kind: string, sub?: RadarSubscription, follow?: RadarFollow): ResolvedSubStatus {
  const subSt = sub?.last_status;
  const folSt = follow?.last_status;
  const preferFollow = subSt !== 'ok' && subSt !== 'error' && (folSt === 'ok' || folSt === 'error');
  const lastSync = preferFollow
    ? (follow?.last_sync || sub?.last_sync || null)
    : (sub?.last_sync || follow?.last_sync || null);
  const lastAttempt = preferFollow
    ? (follow?.last_attempt || sub?.last_attempt || null)
    : (sub?.last_attempt || follow?.last_attempt || null);
  const rawErr = subSt === 'error'
    ? (sub?.last_error || follow?.last_error || '')
    : (follow?.last_error || sub?.last_error || '');
  let rawStatus: RadarSyncStatus;
  if (subSt === 'ok') rawStatus = 'ok';
  else if (subSt === 'error') rawStatus = 'error';
  else if (folSt === 'ok') rawStatus = 'ok';
  else if (folSt === 'error') rawStatus = 'error';
  else if (rawErr) rawStatus = 'error';
  else if (subSt === 'never' || folSt === 'never') rawStatus = 'never';
  else if (lastSync) rawStatus = 'ok';
  else rawStatus = 'never';

  const primaryFetched = preferFollow ? follow?.last_fetched : sub?.last_fetched;
  const fallbackFetched = preferFollow ? sub?.last_fetched : follow?.last_fetched;
  const lastFetched = typeof primaryFetched === 'number'
    ? primaryFetched
    : typeof fallbackFetched === 'number'
      ? fallbackFetched
      : null;
  const primaryAdded = preferFollow ? follow?.last_added : sub?.last_added;
  const fallbackAdded = preferFollow ? sub?.last_added : follow?.last_added;
  const lastAdded = typeof primaryAdded === 'number'
    ? primaryAdded
    : typeof fallbackAdded === 'number'
      ? fallbackAdded
      : null;
  const lastSources = parseSources(preferFollow
    ? (follow?.last_sources ?? sub?.last_sources)
    : (sub?.last_sources ?? follow?.last_sources));

  // 最近一轮报错但已有抓回/入池数量，视为部分结果而非全败；恢复 ok 后不再展示过期错误。
  const status: RadarSyncStatus | 'partial' =
    rawStatus === 'error' && ((lastFetched ?? 0) > 0 || (lastAdded ?? 0) > 0)
      ? 'partial'
      : rawStatus;
  const lastError = status === 'error' || status === 'partial' ? String(rawErr || '').trim() : '';
  return {
    status,
    coverage: sub?.coverage ?? follow?.coverage,
    lastSync,
    lastAttempt,
    lastError,
    lastFetched,
    lastAdded,
    lastSources,
    unconfiguredCreator: (status === 'error' || status === 'partial') && isUnconfiguredCreatorError(kind, lastError),
  };
}

function formatErrorWithHint(kind: string, error: string, unconfiguredCreator: boolean, partial = false): string {
  if (unconfiguredCreator) return error || '未配置创作者来源，请先在来源或插件设置中启用';
  const base = error || (partial ? '部分来源未返回完整结果' : '来源暂不可用，请稍后重试');
  if (FULL_NAME_KINDS.has(kind) && !/全名|完整名称|同名/.test(base)) {
    return `${base}（同名项可能不唯一，请检查${kindLabel(kind)}全名）`;
  }
  if (kind === 'keyword' && !/标题/.test(base)) {
    return `${base}（当前关键词仅匹配标题）`;
  }
  return base;
}

function normalizeMatches(item: RadarItem): RadarItemMatch[] {
  const out: RadarItemMatch[] = [];
  const seen = new Set<string>();
  const add = (kind: string, target: string) => {
    const k = String(kind || '').trim();
    const t = String(target || '').trim();
    if (!k || !t) return;
    const sig = `${k.toLowerCase()}:${t.toLowerCase()}`;
    if (seen.has(sig)) return;
    seen.add(sig);
    out.push({ kind: k, target_value: t });
  };
  if (Array.isArray(item.matches)) {
    for (const m of item.matches) {
      if (m && typeof m === 'object') add(m.kind, m.target_value);
    }
  }
  if (out.length === 0 && item.kind && item.kind !== 'actor' && item.actor_name) {
    add(item.kind, item.actor_name);
  }
  return out;
}

function dedupeRadarItems(items: RadarItem[]): RadarItem[] {
  const byKey = new Map<string, RadarItem>();
  for (const item of items) {
    const key = String(item.canonical_key || item.number || item.id || '').trim().toUpperCase();
    if (!key) continue;
    const incomingMatches = normalizeMatches(item);
    const existing = byKey.get(key);
    if (!existing) {
      byKey.set(key, incomingMatches.length ? { ...item, matches: incomingMatches } : item);
      continue;
    }
    const mergedMatches: RadarItemMatch[] = [];
    const seen = new Set<string>();
    const pushMatch = (m: RadarItemMatch) => {
      const sig = `${m.kind.toLowerCase()}:${m.target_value.toLowerCase()}`;
      if (!seen.has(sig)) {
        seen.add(sig);
        mergedMatches.push(m);
      }
    };
    const existingMatches = normalizeMatches(existing);
    for (const m of existingMatches) pushMatch(m);
    if (!existingMatches.length && existing.actor_name && (!existing.kind || existing.kind === 'actor')) {
      pushMatch({ kind: 'actor', target_value: existing.actor_name });
    }
    for (const m of incomingMatches) pushMatch(m);
    if (!incomingMatches.length && item.actor_name && (!item.kind || item.kind === 'actor')) {
      pushMatch({ kind: 'actor', target_value: item.actor_name });
    }
    const existingIsActor = !existing.kind || existing.kind === 'actor';
    const incomingIsActor = !item.kind || item.kind === 'actor';
    byKey.set(key, {
      ...existing,
      canonical_key: existing.canonical_key || item.canonical_key,
      cover: existing.cover || item.cover,
      title: existing.title || item.title,
      release_date: existing.release_date || item.release_date,
      runtime: (existing.runtime && existing.runtime > 0) ? existing.runtime : item.runtime,
      stills: (existing.stills?.length ?? 0) >= (item.stills?.length ?? 0) ? existing.stills : item.stills,
      owned: Boolean(existing.owned || item.owned),
      metadata_id: existing.metadata_id || item.metadata_id,
      state: existing.state === 'wanted' || item.state === 'wanted' ? 'wanted' : (existing.state || item.state),
      actor_id: existing.actor_id > 0 ? existing.actor_id : item.actor_id,
      actor_name: (existingIsActor && existing.actor_name)
        ? existing.actor_name
        : (incomingIsActor && item.actor_name)
          ? item.actor_name
          : '',
      matches: mergedMatches.length ? mergedMatches : existing.matches,
    });
  }
  return Array.from(byKey.values());
}

function getItemAttribution(item: RadarItem): {
  actorLabel: string;
  hitBadges: RadarItemMatch[];
} {
  const matches = normalizeMatches(item);
  if (matches.length === 0) {
    const isActorKind = !item.kind || item.kind === 'actor';
    return {
      actorLabel: isActorKind ? String(item.actor_name || '').trim() : '',
      hitBadges: [],
    };
  }
  const actorMatches = matches.filter(m => m.kind === 'actor');
  const nonActorMatches = matches.filter(m => m.kind !== 'actor');
  if (nonActorMatches.length === 0 && actorMatches.length === 1) {
    return {
      actorLabel: actorMatches[0].target_value,
      hitBadges: [],
    };
  }
  // 非演员命中绝不作为演员名展示；多因命中以标签清晰呈现全部命中维度。
  return {
    actorLabel: actorMatches.map(m => m.target_value).join(' / '),
    hitBadges: matches,
  };
}

interface TrackedEntry {
  key: string;
  kind: RadarKind;
  label: string;
  actorId: number;
  knownCount?: number;
  ownedCount?: number;
  meta: ResolvedSubStatus;
}

function radarError(err: unknown) {
  if (err instanceof Error && /[\u4e00-\u9fff]/.test(err.message)) return err.message;
  return '请检查服务连接与账号权限后重试';
}

const CHANNEL_LABELS: Record<string, string> = {
  actor_radar: '雷达发现',
  userscript: '油猴导入',
  rss: 'RSS 订阅', rss_forum: 'RSS 订阅', '@history': '历史批量', userscript_import: '浏览器导入',
  javdb_watchlist: 'JavDB 想看',
  manual_mcp: '手动添加',
};
const FALLBACK_CHANNELS: PoolChannelConfig[] = Object.entries(CHANNEL_LABELS).filter(([key]) => !['rss', 'userscript', '@history'].includes(key)).map(([channel, name]) => ({
  channel, name, is_builtin: true, enabled: true, dispatch_mode: 'manual_review',
}));

const isFeedChannel = (channel: string) => channel.startsWith('@feed.');

function channelLabel(channel: string, name?: string) {
  if (isFeedChannel(channel)) {
    return name && name !== channel && !isFeedChannel(name) ? name : '订阅来源';
  }
  if (Object.hasOwn(CHANNEL_LABELS, channel)) return CHANNEL_LABELS[channel];
  if (name && name !== channel) return name;
  return channel?.startsWith('custom:') ? channel.slice(7) : '其他来源';
}

function summarizeDefaultDownloadRoute(choices: DownloadChoices | undefined): { ready: boolean; summary: string } {
  if (!choices) return { ready: false, summary: '' };
  if (choices.restricted) {
    const mag = choices.selection?.routes?.magnet;
    const ed = choices.selection?.routes?.ed2k;
    const magOk = Boolean(mag?.available && mag.provider);
    const edOk = Boolean(ed?.available && ed.provider);
    if (!magOk && !edOk) return { ready: false, summary: '' };
    if (magOk && edOk && mag!.provider === ed!.provider && (mag!.folder || '') === (ed!.folder || '')) {
      const name = mag!.name || mag!.provider;
      const folder = mag!.folder || mag!.label || '默认目录';
      return { ready: true, summary: `${name} · ${folder}` };
    }
    const parts: string[] = [];
    if (magOk) parts.push(`磁力 → ${mag!.name || mag!.provider}${mag!.folder ? `（${mag!.folder}）` : ''}`);
    if (edOk) parts.push(`ED2K → ${ed!.name || ed!.provider}${ed!.folder ? `（${ed!.folder}）` : ''}`);
    return { ready: true, summary: parts.join(' · ') };
  }
  const magId = choices.routes?.magnet;
  const edId = choices.routes?.ed2k;
  const magSvc = magId ? choices.services.find(s => s.id === magId) : undefined;
  const edSvc = edId ? choices.services.find(s => s.id === edId) : undefined;
  if (magSvc || edSvc) {
    if (magSvc && edSvc && magSvc.id === edSvc.id) {
      return { ready: true, summary: `${magSvc.name} · 默认目录` };
    }
    const parts: string[] = [];
    if (magSvc) parts.push(`磁力 → ${magSvc.name}`);
    if (edSvc) parts.push(`ED2K → ${edSvc.name}`);
    return { ready: true, summary: parts.join(' · ') };
  }
  if (choices.services.length === 1) {
    return { ready: true, summary: `${choices.services[0].name} · 默认目录` };
  }
  return { ready: false, summary: '' };
}

function pickBestRoutableLink(links: PoolLink[], choices: DownloadChoices | undefined): PoolLink | null {
  if (!links.length) return null;
  const routable = links.find(l => resolveDefaultDownloadRoute(choices, l.uri) !== null);
  return routable ?? links[0];
}

interface QuickVersionOption {
  key: string;
  label: string;
  link: PoolLink;
  protocolLabel: string;
}

function inferLinkVersion(link: PoolLink): { key: string; label: string } {
  if (typeof link.version_key === 'string' && typeof link.version_label === 'string' && link.version_label) {
    return { key: link.version_key, label: link.version_label };
  }
  const rawBadges = Array.isArray(link.marks) && link.marks.length
    ? link.marks
    : Array.isArray(link.badges)
      ? link.badges.filter(b => !['ED2K', 'Magnet', 'MAGNET'].includes(b))
      : [];
  if (rawBadges.length) {
    const clean = Array.from(new Set(rawBadges));
    return { key: clean.join('|'), label: clean.join(' · ') };
  }
  const name = describeResource(link).toUpperCase();
  const marks: string[] = [];
  if (/流出|LEAKED/.test(name)) marks.push('流出');
  else if (/LTX|RESTORED/.test(name)) marks.push('LTX');
  else if (/(?:^|[-_.\s\[])UC(?=$|[-_.\s\]])|破解/.test(name)) marks.push('破解');
  else if (/(?:^|[-_.\s\[])U(?=$|[-_.\s\]])|无码/.test(name)) marks.push('无码');
  if (/(?:^|[-_.\s\[])(C|UC|CHS|CHT|SUB)(?=$|[-_.\s\]])|中字|中文|字幕/.test(name)) marks.push('中字');
  if (/4K|2160P/.test(name)) marks.push('4K');
  else if (/1080P/.test(name)) marks.push('1080P');
  return marks.length ? { key: marks.join('|'), label: marks.join(' · ') } : { key: '', label: '普通版' };
}

function groupDistinctRoutableVersions(
  links: PoolLink[],
  choices: DownloadChoices | undefined,
): QuickVersionOption[] {
  const routable = links.filter(l => resolveDefaultDownloadRoute(choices, l.uri) !== null);
  const byVersion = new Map<string, QuickVersionOption>();
  for (const link of routable) {
    const ver = inferLinkVersion(link);
    if (!byVersion.has(ver.key)) {
      byVersion.set(ver.key, {
        key: ver.key,
        label: ver.label,
        link,
        protocolLabel: linkProtocol(link.uri) === 'ed2k' ? 'ED2K' : '磁力',
      });
    }
  }
  return Array.from(byVersion.values());
}

function readQuickDownloadPref(authKey: string): boolean {
  try {
    const raw = window.localStorage.getItem(`avera:pool:quick_dl:${authKey}`);
    if (raw === '0') return false;
    return true;
  } catch {
    return true;
  }
}

function readPreferEdition(authKey: string): WaitTargetEdition {
  try {
    const raw = window.localStorage.getItem(`avera:pool:prefer_edition:${authKey}`);
    if (raw === 'cracked' || raw === 'ltx' || raw === 'uncensored') return raw;
    return '';
  } catch {
    return '';
  }
}

const EDITION_TIER: Record<WaitTargetEdition, number> = {
  '': 0,
  cracked: 1,
  ltx: 2,
  uncensored: 3,
};

const EDITION_LABELS: Record<WaitTargetEdition, string> = {
  '': '版本不限',
  cracked: '破解版',
  ltx: 'LTX/流出',
  uncensored: '无码流出',
};

function linkEditionTier(link: PoolLink): number {
  const tokens: string[] = [];
  if (Array.isArray(link.marks)) tokens.push(...link.marks);
  if (Array.isArray(link.badges)) tokens.push(...link.badges);
  if (link.version_label) tokens.push(link.version_label);
  tokens.push(describeResource(link));
  const joined = tokens.join(' ').toUpperCase();
  if (/流出|LEAKED|无码|UNCENSORED|(?:^|[-_.\s\[])U(?=$|[-_.\s\]])/.test(joined)) return 3;
  if (/LTX|RESTORED/.test(joined)) return 2;
  if (/破解|(?:^|[-_.\s\[])UC(?=$|[-_.\s\]])/.test(joined)) return 1;
  return 0;
}

function marksEditionTier(marks?: string[]): number {
  if (!marks?.length) return 0;
  let best = 0;
  for (const m of marks) {
    const u = String(m || '').toUpperCase();
    if (/流出|无码|LEAKED|UNCENSORED/.test(u)) best = Math.max(best, 3);
    else if (/LTX|RESTORED/.test(u)) best = Math.max(best, 2);
    else if (/破解|UC/.test(u)) best = Math.max(best, 1);
  }
  return best;
}

function linkMatchesEdition(link: PoolLink, minEdition: WaitTargetEdition): boolean {
  if (!minEdition) return true;
  return linkEditionTier(link) >= EDITION_TIER[minEdition];
}

function effectiveMinEdition(item: ReviewItem, preferEdition: WaitTargetEdition): WaitTargetEdition {
  const wt = item.wait_target?.min_edition;
  if (wt === 'cracked' || wt === 'ltx' || wt === 'uncensored') return wt;
  return preferEdition;
}

type CardResourceState = 'ready' | 'edition_missing' | 'upcoming' | 'searched_empty' | 'unsearched';

function resolveCardResourceInfo(
  item: ReviewItem,
  loadedLinks: PoolLink[],
  targetEdition: WaitTargetEdition,
  sniffedEmpty: boolean,
): {
  state: CardResourceState;
  totalCount: number;
  matchingCount: number;
  crackedCount: number;
  matchingLinks: PoolLink[];
} {
  const totalCount = loadedLinks.length > 0 ? loadedLinks.length : (item.work?.resource_count ?? 0);
  const matchingLinks = targetEdition
    ? loadedLinks.filter(l => linkMatchesEdition(l, targetEdition))
    : loadedLinks;
  const crackedCount = loadedLinks.length > 0
    ? loadedLinks.filter(l => linkEditionTier(l) >= 1).length
    : (item.work?.cracked_resource_count ?? 0);

  let matchingCount = 0;
  if (loadedLinks.length > 0) {
    matchingCount = matchingLinks.length;
  } else if (totalCount > 0) {
    if (!targetEdition) {
      matchingCount = totalCount;
    } else if (targetEdition === 'cracked') {
      matchingCount = crackedCount;
    } else if (item.wait_target?.min_edition === targetEdition && typeof item.work?.matching_resource_count === 'number') {
      matchingCount = item.work.matching_resource_count;
    } else {
      matchingCount = marksEditionTier(item.work?.available_marks) >= EDITION_TIER[targetEdition] ? 1 : 0;
    }
  }

  if (totalCount > 0 && matchingCount > 0) {
    return { state: 'ready', totalCount, matchingCount, crackedCount, matchingLinks };
  }
  if (totalCount > 0 && matchingCount === 0 && targetEdition) {
    return { state: 'edition_missing', totalCount, matchingCount: 0, crackedCount, matchingLinks: [] };
  }
  const relDate = (item.release_date || '').trim();
  const todayIso = new Date().toISOString().slice(0, 10);
  if (item.work?.resource_state === 'upcoming' || (/^\d{4}-\d{2}-\d{2}$/.test(relDate) && relDate > todayIso)) {
    return { state: 'upcoming', totalCount: 0, matchingCount: 0, crackedCount: 0, matchingLinks: [] };
  }
  if (sniffedEmpty || item.work?.resource_state === 'searched_empty' || Boolean(item.work?.sniffed_at)) {
    return { state: 'searched_empty', totalCount: 0, matchingCount: 0, crackedCount: 0, matchingLinks: [] };
  }
  return { state: 'unsearched', totalCount: 0, matchingCount: 0, crackedCount: 0, matchingLinks: [] };
}

const POOL_FILTERS = [
  { key: 'review', label: '待挑选' },
  { key: 'wanted', label: '想看' },
  { key: 'deferred', label: '稍后决定' },
  { key: 'fulfilled', label: '已拥有' },
  { key: '', label: '全部' },
];

const STATE_LABELS: Record<string, string> = {
  new: '待挑选', pending: '待挑选', review: '待挑选', upgrade_available: '待挑选',
  recent: '订阅更新', history: '往期补齐', needs_review: '待核对',
  wanted: '想看', deferred: '稍后决定', tombstoned: '已跳过',
  folded_compilation: '已折叠合集',
  owned_sufficient: '已拥有', fulfilled: '已拥有',
};

const MIN_RES_OPTIONS: ReadonlyArray<[WaitTarget['min_resolution'], string]> = [[0, '画质不限'], [720, '至少720p'], [1080, '至少1080p'], [2160, '至少4K']];
const MIN_EDITION_OPTIONS: ReadonlyArray<[WaitTargetEdition, string]> = [
  ['', '版本不限'],
  ['cracked', '破解及以上'],
  ['ltx', 'LTX/流出'],
  ['uncensored', '无码流出'],
];
const canEditWaitTarget = (it: PoolItem) => !['tombstoned', 'ignored', 'deferred', 'folded_compilation'].includes(it.state);
const normalizeWaitTarget = (t?: WaitTarget | null): WaitTarget => ({
  require_local: Boolean(t?.require_local),
  min_resolution: t?.min_resolution === 720 || t?.min_resolution === 1080 || t?.min_resolution === 2160 ? t.min_resolution : 0,
  subtitled: Boolean(t?.subtitled),
  min_edition: t?.min_edition === 'cracked' || t?.min_edition === 'ltx' || t?.min_edition === 'uncensored' ? t.min_edition : '',
});
const hasAnyWaitTargetRule = (t?: WaitTarget | null) => Boolean(
  t && (t.require_local || t.min_resolution > 0 || t.subtitled || (t.min_edition && t.min_edition.length > 0)),
);
const formatWaitTarget = (t?: WaitTarget | null) => t ? [
  t.min_edition === 'uncensored' ? '无码流出' : t.min_edition === 'ltx' ? 'LTX/流出' : t.min_edition === 'cracked' ? '破解版' : '',
  t.require_local ? '本地' : '',
  t.min_resolution === 2160 ? '4K+' : t.min_resolution === 1080 ? '1080p+' : t.min_resolution === 720 ? '720p+' : '',
  t.subtitled ? '中字' : '',
].filter(Boolean).join('·') : '';

function getPoolStatusTags(it: PoolItem): Array<[string, string]> {
  const tags: Array<[string, string]> = [];
  const hasTarget = Boolean(formatWaitTarget(it.wait_target));
  const targetOffline = hasTarget && Boolean(it.target_met) && it.target_online === false;
  const ownedOffline = Boolean(it.owned) && (it.is_online === false || (Boolean(it.wait_target?.require_local) && Boolean(it.has_local) && it.local_online === false));
  const isOffline = targetOffline || ownedOffline;
  const cloudOnly = it.cloud_only === true && !isOffline;
  if (hasTarget) {
    if (it.target_met && !targetOffline) tags.push(['目标版已到', 'bg-[var(--soft)] text-[var(--ink)]']);
    else if (isOffline) tags.push(['已拥有但暂离线', 'bg-[var(--gold)]/15 text-[var(--gold)]']);
    if (!it.target_met && it.wait_target?.require_local && !it.has_local) tags.push(['本地未到', 'bg-[var(--stroke)] text-[var(--text-primary)]']);
    if (cloudOnly) tags.push(['只有云端', 'bg-[var(--stroke)] text-[var(--text-dim)]']);
  } else {
    if (ownedOffline) tags.push(['已拥有但暂离线', 'bg-[var(--gold)]/15 text-[var(--gold)]']);
    else if (cloudOnly) tags.push(['只有云端', 'bg-[var(--stroke)] text-[var(--text-dim)]']);
  }
  return tags;
}

const RAW_URI_RE = /(?:magnet:|ed2k:|https?:\/\/|ftp:\/\/|thunder:\/\/|urn:btih:|xt=urn:btih:)\S*/gi;
const stripRawUri = (s: unknown) => String(s || '').replace(RAW_URI_RE, '').replace(/\s+/g, ' ').trim();
const formatOrigin = (raw: string, chs: PoolChannelConfig[]) => {
  const v = stripRawUri(raw);
  if (!v) return '';
  if (isFeedChannel(v)) return '订阅来源';
  if (Object.hasOwn(CHANNEL_LABELS, v)) return CHANNEL_LABELS[v];
  const name = chs.find(c => c.channel === v)?.name;
  return name && name !== v ? name : v.startsWith('custom:') ? v.slice(7) : v === 'creator_clue' || v === 'creator_sniff' ? '创作者线索' : v;
};
const safeClueNotes = (notes?: string[]) => Array.from(new Set((notes ?? []).map(stripRawUri).filter(Boolean)));

function ignoredReason(reason: unknown) {
  const value = String(reason || '').trim();
  if (value === 'user_batch') return '批量忽略';
  if (value === 'mcp_tombstone') return '助手代为忽略';
  if (value === 'unsubscribed') return '已取消追更';
  if (!value || value === 'user_skipped' || value === 'user_ignored') return '手动忽略';
  return /^[a-z]+(_[a-z]+)+$/i.test(value) ? '已忽略' : value;
}

const COLLECTION_TABS = [
  { key: 'all', label: '全部缺片' },
  { key: 'upcoming', label: '待发布新作' },
  { key: 'missing_new', label: '近期新作' },
  { key: 'missing_old', label: '旧作补全' },
  { key: 'wanted', label: '想看' },
];
const RADAR_TABS = [
  { key: 'all', label: '全部缺片' },
  { key: 'upcoming', label: '待发布新作' },
  { key: 'missing_new', label: '近期新作' },
  { key: 'missing_old', label: '旧作补全' },
  { key: 'wanted', label: '想看' },
];

type RadarProviderStatus = NonNullable<RadarResponse['providers']>[number] & {
  provider: string;
  updated_at?: string | null;
  cooldown_until?: number | null;
  offline_ready?: boolean | null;
};

type ProviderDisplayKind = 'cooling' | 'retryable' | 'ok' | 'untested' | 'legacy_idle';

interface ResolvedProviderStatus {
  id: string;
  label: string;
  kind: ProviderDisplayKind;
  cooldownText: string;
  cooldownExpired: boolean;
  updatedAt: string | null;
  updatedTimeText: string;
  lastError: string;
  offlineReady: boolean;
}

const PROVIDER_LABELS: Record<string, string> = {
  r18dev: 'R18.dev',
  'r18.dev': 'R18.dev',
  r18_dev: 'R18.dev',
  r18: 'R18.dev',
  javdb: 'JavDB',
  javbus: 'JavBus',
  javlibrary: 'JavLibrary',
  javlib: 'JavLibrary',
  avbase: 'AVBase',
  dmm: 'DMM',
  fanza: 'FANZA',
  mgstage: 'MGStage',
  javtrailers: 'JavTrailers',
  jav321: 'Jav321',
  javmenu: 'JavMenu',
  missav: 'MissAV',
  sukebei: 'Sukebei',
  tmdb: 'TMDB',
  bangumi: 'Bangumi',
  anilist: 'AniList',
  fc2: 'FC2',
  fc2ppvdb: 'FC2PPVDB',
  theporndb: 'ThePornDB',
  tpdb: 'ThePornDB',
};

function providerLabel(id?: string | null): string {
  const raw = String(id || '').trim();
  if (!raw) return '未知来源';
  const key = raw.toLowerCase();
  if (Object.hasOwn(PROVIDER_LABELS, key)) return PROVIDER_LABELS[key];
  return raw.replace(/[_-]+/g, ' ');
}

function parseValidIso(iso?: string | null): string | null {
  if (typeof iso !== 'string') return null;
  const trimmed = iso.trim();
  if (!trimmed || Number.isNaN(Date.parse(trimmed))) return null;
  return trimmed;
}

function formatCooldownRemaining(remainingSec: number | null, fallbackMins?: number | null): string {
  if (remainingSec != null && Number.isFinite(remainingSec)) {
    if (remainingSec < 60) return '不足 1 分钟';
    const mins = Math.ceil(remainingSec / 60);
    if (mins < 60) return `${mins} 分钟`;
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    return remMins > 0 ? `${hours} 小时 ${remMins} 分钟` : `${hours} 小时`;
  }
  if (typeof fallbackMins === 'number' && Number.isFinite(fallbackMins) && fallbackMins >= 1) {
    const mins = Math.ceil(fallbackMins);
    if (mins < 60) return `${mins} 分钟`;
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    return remMins > 0 ? `${hours} 小时 ${remMins} 分钟` : `${hours} 小时`;
  }
  return '不足 1 分钟';
}

const PROVIDER_KIND_ORDER: Record<ProviderDisplayKind, number> = {
  cooling: 0,
  retryable: 1,
  ok: 2,
  untested: 3,
  legacy_idle: 4,
};

function resolveProviderStatuses(
  providers: RadarProviderStatus[],
  hasAnyPriorSync: boolean,
  nowMs: number,
): ResolvedProviderStatus[] {
  const nowSec = nowMs / 1000;
  const hasExtendedSchema = providers.some(
    p => Object.hasOwn(p, 'updated_at') || Object.hasOwn(p, 'cooldown_until') || Object.hasOwn(p, 'offline_ready'),
  );
  return providers.map((p, idx) => {
    const rawProvider = String(p.provider || '').trim();
    const id = rawProvider || `provider-${idx}`;
    const failCount = typeof p.fail_count === 'number' && Number.isFinite(p.fail_count) ? p.fail_count : 0;
    const lastError = typeof p.last_error === 'string' ? p.last_error.trim() : '';
    const updatedAt = parseValidIso(p.updated_at);
    const updatedTimeText = updatedAt ? formatSyncTime(updatedAt) : '';
    const cooldownUntil = typeof p.cooldown_until === 'number' && Number.isFinite(p.cooldown_until) && p.cooldown_until > 0
      ? p.cooldown_until
      : null;
    const remainingSec = cooldownUntil != null ? cooldownUntil - nowSec : null;
    const isCooling = remainingSec != null ? remainingSec > 0 : Boolean(p.in_cooldown);
    const hasFailureRecord = failCount > 0 || Boolean(lastError);
    const cooldownExpired = !isCooling && cooldownUntil != null && remainingSec != null && remainingSec <= 0 && (hasFailureRecord || Boolean(p.in_cooldown));
    const offlineReady = p.offline_ready === true;

    let kind: ProviderDisplayKind;
    if (isCooling) kind = 'cooling';
    else if (hasFailureRecord || cooldownExpired) kind = 'retryable';
    else if (updatedAt) kind = 'ok';
    else if (hasExtendedSchema || !hasAnyPriorSync) kind = 'untested';
    else kind = 'legacy_idle';

    return {
      id,
      label: providerLabel(p.provider),
      kind,
      cooldownText: isCooling ? formatCooldownRemaining(remainingSec, p.cooldown_mins) : '',
      cooldownExpired,
      updatedAt,
      updatedTimeText,
      lastError: (kind === 'cooling' || kind === 'retryable') ? lastError : '',
      offlineReady,
    };
  }).sort((a, b) => PROVIDER_KIND_ORDER[a.kind] - PROVIDER_KIND_ORDER[b.kind]);
}

function StatusBanner({ data, selected, selectedMeta, entries, syncing, syncLabel, syncTargetActorId, demoMode, isAdmin = true, resetKey, onRetry, onContinue }: {
  data?: RadarResponse;
  selected?: RadarFollow;
  selectedMeta?: ResolvedSubStatus;
  entries: TrackedEntry[];
  syncing: boolean;
  syncLabel?: string;
  syncTargetActorId: number | null;
  demoMode: boolean;
  isAdmin?: boolean;
  resetKey: string;
  onRetry: (targetActorId: number) => void;
  onContinue: (name: string) => void;
}) {
  const navigate = useNavigate();
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [showAllFailed, setShowAllFailed] = useState(false);
  const [showAllPartial, setShowAllPartial] = useState(false);
  const [showAllOk, setShowAllOk] = useState(false);

  useEffect(() => {
    setDetailsOpen(false);
    setShowAllFailed(false);
    setShowAllPartial(false);
    setShowAllOk(false);
  }, [resetKey]);

  const state = data?.sync_state;
  const isScopeSyncing = syncing && (
    syncTargetActorId === null || syncTargetActorId === 0 || (selected != null && selected.actor_id === syncTargetActorId)
  );
  const syncingBar = syncing && (
    <div role="status" className="flex min-w-0 flex-1 items-center gap-2 rounded-xl bg-[var(--soft)] border border-[var(--stroke-hi)] px-3.5 py-2 text-xs text-[var(--ink)]">
      <RefreshCw className="size-3.5 animate-spin shrink-0" />
      <span className="min-w-0 truncate">
        {state?.last_message || (syncTargetActorId && syncTargetActorId > 0 && syncLabel
          ? `正在检查「${syncLabel}」（仅此演员）并与片库比对…`
          : syncLabel
            ? `正在检查「${syncLabel}」并与片库比对…`
            : '正在检查全部追更订阅并与片库比对…')}
      </span>
    </div>
  );
  if (isScopeSyncing) return syncingBar;
  if (!data && entries.length === 0) return syncingBar || null;

  const matchedScopedEntries = selected
    ? entries.filter(e => e.kind === 'actor' && e.actorId === selected.actor_id)
    : entries;
  const scopedEntries: TrackedEntry[] = selected && matchedScopedEntries.length === 0 && selectedMeta
    ? [{
      key: `actor:${selected.actor_name.toLowerCase()}`,
      kind: 'actor',
      label: selected.actor_name,
      actorId: selected.actor_id,
      knownCount: selected.total_count,
      ownedCount: selected.owned_count,
      meta: selectedMeta,
    }]
    : matchedScopedEntries;
  const okEntries = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'ok');
  const continuingEntries = scopedEntries.filter(e => checkpoint(e.meta));
  const partialEntries = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'partial');
  const failedEntries = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'error');
  const neverEntries = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'never');
  const latestAttemptIso = pickLatestIso(scopedEntries.map(e => e.meta.lastAttempt || e.meta.lastSync));

  const allProviders: RadarProviderStatus[] = data?.providers ?? [];
  const hasAnyPriorSync = entries.some(e => e.meta.status !== 'never') || Boolean(state?.last_status || state?.last_error);
  const resolvedProviders = resolveProviderStatuses(allProviders, hasAnyPriorSync, Date.now());
  const coolingProviders = resolvedProviders.filter(p => p.kind === 'cooling');
  const retryableProviders = resolvedProviders.filter(p => p.kind === 'retryable');
  const okProviders = resolvedProviders.filter(p => p.kind === 'ok');
  const untestedProviders = resolvedProviders.filter(p => p.kind === 'untested');
  const legacyIdleProviders = resolvedProviders.filter(p => p.kind === 'legacy_idle');
  const coolingWithOffline = coolingProviders.filter(p => p.offlineReady).length;
  const anyCooldownExpired = retryableProviders.some(p => p.cooldownExpired);
  const providerSummaryParts = [
    coolingProviders.length ? `${coolingProviders.length} 冷却中` : '',
    retryableProviders.length ? `${retryableProviders.length} 可重试` : '',
    okProviders.length ? `${okProviders.length} 上次成功` : '',
    untestedProviders.length ? `${untestedProviders.length} 尚未检查` : '',
    legacyIdleProviders.length ? `${legacyIdleProviders.length} 暂无失败记录` : '',
  ].filter(Boolean);
  const hasPartialResults = partialEntries.length > 0;
  const hasPersonalFailure = failedEntries.length > 0;
  const hasFallbackGlobalError = !hasPersonalFailure && !hasPartialResults && !continuingEntries.length && okEntries.length === 0 && Boolean(state?.last_status === 'error' || state?.last_error);
  const hasIssues = hasPersonalFailure || hasFallbackGlobalError || hasPartialResults || coolingProviders.length > 0;
  const showRepairLinks = hasIssues;
  const hasDetails = showRepairLinks || scopedEntries.length > 0 || resolvedProviders.length > 0;
  const hasUnconfiguredCreator = failedEntries.some(e => e.meta.unconfiguredCreator) || partialEntries.some(e => e.meta.unconfiguredCreator);
  const visibleFailed = showAllFailed ? failedEntries : failedEntries.slice(0, 5);
  const visiblePartial = showAllPartial ? partialEntries : partialEntries.slice(0, 5);
  const visibleOk = showAllOk ? okEntries : okEntries.slice(0, 5);

  const stateSummaryParts = [
    failedEntries.length ? `${failedEntries.length} 项失败` : '',
    partialEntries.length ? `${partialEntries.length} 项部分结果` : '',
    continuingEntries.length ? `${continuingEntries.length} 项待续查` : '',
    okEntries.length ? `${okEntries.length} 项已核对` : '',
    neverEntries.length ? `${neverEntries.length} 项未检查` : '',
  ].filter(Boolean);
  const selectedOkTime = selectedMeta ? formatSyncTime(selectedMeta.lastAttempt || selectedMeta.lastSync) : '';
  const selectedAttemptTime = selectedMeta ? formatSyncTime(selectedMeta.lastAttempt) : '';
  const selectedProgress = selectedMeta && checkpoint(selectedMeta) && selectedMeta.coverage
    ? progressText(selectedMeta.coverage)
    : '';
  const coolingNote = coolingProviders.length > 0 ? `${coolingProviders.length} 源冷却中` : '';

  const barTone = hasPersonalFailure || hasFallbackGlobalError
    ? 'border-[var(--danger)]/35 bg-[var(--danger)]/10'
    : hasPartialResults
      ? 'border-[var(--gold)]/35 bg-[var(--gold)]/10'
      : coolingProviders.length > 0
        ? 'border-[var(--stroke-hi)] bg-[var(--card)]/75'
        : 'border-[var(--stroke)] bg-[var(--card)]/55';
  const toggleTone = hasPersonalFailure || hasFallbackGlobalError
    ? 'border-[var(--danger)]/35 bg-[var(--bg-root)]/55 text-[var(--danger)]'
    : hasPartialResults
      ? 'border-[var(--gold)]/35 bg-[var(--bg-root)]/55 text-[var(--gold)]'
      : 'border-[var(--stroke-hi)] bg-[var(--bg-root)]/45 text-[var(--ink)]';

  const summaryTooltip = selected
    ? [
      selected.actor_name,
      selectedMeta && checkpoint(selectedMeta)
        ? `已保存进度${selectedProgress ? ` · ${selectedProgress}` : ''}`
        : selectedMeta?.status === 'error'
          ? `最近检查失败${selectedAttemptTime ? `（${selectedAttemptTime}）` : ''}`
          : selectedMeta?.status === 'partial'
            ? `部分结果${selectedAttemptTime ? `（${selectedAttemptTime}）` : ''}${selectedMeta.lastFetched != null ? ` · 返回 ${selectedMeta.lastFetched} 条` : ''}`
            : selectedMeta?.status === 'never'
              ? '尚未检查'
              : `上次检查 ${selectedOkTime || '已完成'}`,
      coolingNote,
    ].filter(Boolean).join(' · ')
    : [
      stateSummaryParts.length > 0 ? stateSummaryParts.join(' · ') : '暂无追更订阅',
      latestAttemptIso ? `最近检查 ${formatSyncTime(latestAttemptIso)}` : '',
      coolingNote,
      hasFallbackGlobalError ? (state?.last_error || state?.last_message || '数据源暂不可用') : '',
    ].filter(Boolean).join(' · ');

  return (
    <div className="contents">
      {syncingBar}
      <div className={`flex min-w-0 flex-1 items-center justify-between gap-2 rounded-xl text-xs tabular-nums ${hasIssues ? `${barTone} border px-3 py-1.5` : 'px-1 py-0.5'}`}>
        <p className="min-w-0 flex-1 truncate leading-5 text-[var(--text-dim)]" title={summaryTooltip}>
          {selected ? (
            <>
              <strong className="text-[var(--text-primary)]">{selected.actor_name}</strong>
              {selectedMeta?.status === 'never' ? ' · 尚未更新'
                : selectedMeta?.lastAdded ? ` · 新发现 ${selectedMeta.lastAdded} 部`
                : selectedOkTime ? ` · 更新于 ${selectedOkTime}` : ''}
            </>
          ) : (
            hasFallbackGlobalError ? '暂未能连接追更源' : (
              <>
                {hasPersonalFailure ? (
                  <span className="text-[var(--danger)] font-medium mr-1.5">{failedEntries.length} 位演员检查失败 ·</span>
                ) : hasPartialResults ? (
                  <span className="text-[var(--gold)] font-medium mr-1.5">{partialEntries.length} 位演员部分来源未返回 ·</span>
                ) : null}
                {latestAttemptIso ? `最近更新 ${formatSyncTime(latestAttemptIso)}` : '点击右上角更新追更清单'}
              </>
            )
          )}
        </p>
        {hasDetails && (
          <button
            type="button"
            aria-expanded={detailsOpen}
            className="inline-flex min-h-7 shrink-0 cursor-pointer items-center gap-1 rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2.5 py-1 font-medium text-[var(--text-dim)] transition-colors hover:text-[var(--ink)]"
            onClick={() => setDetailsOpen(v => !v)}
          >
            {detailsOpen ? '收起' : '来源状态'}
            <ChevronDown className={`size-3.5 transition-transform ${detailsOpen ? 'rotate-180' : ''}`} />
          </button>
        )}
      </div>

      {detailsOpen && hasDetails && (
        <div
          role={hasPersonalFailure || hasFallbackGlobalError ? 'alert' : 'region'}
          aria-label="追更检查详情与修复"
          className="w-full min-w-0 space-y-3 rounded-2xl border border-[var(--stroke-hi)] bg-[var(--card)]/85 p-3.5 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--stroke)] pb-2.5">
            <span className="font-medium text-[var(--text-primary)]">
              {selected ? `${selected.actor_name} · ` : ''}{hasIssues ? '检查详情与修复' : '检查详情'}
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              {!demoMode && (
                <GlassCapsule size="sm" disabled={syncing} onClick={() => onRetry(selected?.actor_id || 0)}>
                  <RefreshCw className="size-3" /> {selected ? '仅更新此演员' : '增量更新全部'}
                </GlassCapsule>
              )}
              {!demoMode && showRepairLinks && <SiteRepairLink group="追更查缺" />}
              {hasUnconfiguredCreator && (
                <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=plugins')}>配置创作者来源 ›</GlassCapsule>
              )}
              {showRepairLinks && isAdmin && (
                <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=scraper')}>检查连接设置 ›</GlassCapsule>
              )}
            </div>
          </div>

          {(hasPersonalFailure || hasFallbackGlobalError) && (
            <div className="space-y-1.5 rounded-xl border border-[var(--danger)]/30 bg-[var(--danger)]/10 p-2.5 text-[var(--danger)]">
              <div className="flex items-center gap-1.5 font-medium">
                <AlertCircle className="size-3.5 shrink-0" />
                <span>
                  {hasPersonalFailure
                    ? (selected ? `${selected.actor_name} 最近检查失败` : `检查失败（${failedEntries.length} 项）`)
                    : (state?.last_error || state?.last_message || '数据源暂不可用，请稍后重试')}
                </span>
              </div>
              {hasPersonalFailure && (
                <ul className="space-y-1.5">
                  {visibleFailed.map(entry => (
                    <li key={entry.key} className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-xl bg-[var(--bg-root)]/50 px-3 py-1.5">
                      <span className="min-w-0 break-words">
                        <strong className="font-medium text-[var(--text-primary)]">{kindLabel(entry.kind)} · {entry.label}</strong>
                        <span className="mx-1.5 text-[var(--text-dim)]">·</span>
                        <span className="text-[var(--text-dim)]">
                          {entry.meta.lastAttempt ? `本轮 ${formatSyncTime(entry.meta.lastAttempt)} · ` : ''}
                          {entry.meta.lastSync ? `上次完整成功 ${formatSyncTime(entry.meta.lastSync)}` : '从未完整成功'}
                          {entry.meta.lastSources.length > 0 ? ` · 有结果来源：${entry.meta.lastSources.join('、')}` : ''}
                        </span>
                        <span className="mx-1.5 text-[var(--text-dim)]">·</span>
                        <span>{formatErrorWithHint(entry.kind, entry.meta.lastError, entry.meta.unconfiguredCreator)}</span>
                      </span>
                      <span className="flex shrink-0 items-center gap-2">
                        {entry.kind === 'actor' && entry.actorId > 0 && !selected && !demoMode && (
                          <button type="button" disabled={syncing} className="min-h-7 cursor-pointer text-[var(--ink)] hover:underline disabled:opacity-50"
                            onClick={() => onRetry(entry.actorId)}>
                            仅更新此演员
                          </button>
                        )}
                        {entry.meta.unconfiguredCreator && (
                          <button type="button" className="min-h-7 cursor-pointer text-[var(--ink)] hover:underline"
                            onClick={() => navigate('/admin?tab=plugins')}>
                            去配置
                          </button>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {failedEntries.length > 5 && (
                <button type="button" className="cursor-pointer text-[var(--text-primary)]/85 hover:underline"
                  onClick={() => setShowAllFailed(v => !v)}>
                  {showAllFailed ? '收起其余失败项' : `展开其余 ${failedEntries.length - 5} 项失败`}
                </button>
              )}
            </div>
          )}

          {continuingEntries.length > 0 && <div className="space-y-2">
            <p>待续查 · 已保留查到的作品，下次按原范围继续。无需重新添加演员。</p>
            {continuingEntries.map(e => <div key={e.key} className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--bg-root)]/50 p-3">
              <div><strong>{e.label}</strong> · {progressText(e.meta.coverage!)}
                <CoverageLine data={e.meta.coverage} /></div>
              {!demoMode && <GlassCapsule size="sm" disabled={syncing} onClick={() => onContinue(e.label)}>继续核对</GlassCapsule>}
            </div>)}
          </div>}
          {hasPartialResults && (
            <div className="space-y-1.5 rounded-xl border border-[var(--gold)]/35 bg-[var(--gold)]/10 p-2.5 text-[var(--gold)]">
              <div className="flex items-center gap-1.5 font-medium">
                <AlertCircle className="size-3.5 shrink-0" />
                <span>
                  {selected
                    ? `${selected.actor_name} 本轮仅获得部分结果（已获取条目仍可浏览）`
                    : `部分结果（${partialEntries.length} 项 · 已获取条目仍可浏览）`}
                </span>
              </div>
              <ul className="space-y-1.5">
                {visiblePartial.map(entry => (
                  <li key={entry.key} className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-xl bg-[var(--bg-root)]/50 px-3 py-1.5">
                    <span className="min-w-0 break-words">
                      <strong className="font-medium text-[var(--text-primary)]">{kindLabel(entry.kind)} · {entry.label}</strong>
                      <span className="mx-1.5 text-[var(--text-dim)]">·</span>
                      <span className="text-[var(--text-dim)]">
                        {entry.meta.lastAttempt ? `本轮 ${formatSyncTime(entry.meta.lastAttempt)}` : '本轮部分结果'}
                        {` · 本轮返回 ${entry.meta.lastFetched ?? 0} 条，新增待审 ${entry.meta.lastAdded ?? 0} 部`}
                        {entry.meta.lastSources.length > 0 ? ` · 有结果来源：${entry.meta.lastSources.join('、')}` : ''}
                        {entry.meta.lastSync ? ` · 上次完整成功 ${formatSyncTime(entry.meta.lastSync)}` : ' · 尚未完整成功'}
                      </span>
                      <span className="mx-1.5 text-[var(--text-dim)]">·</span>
                      <span>{entry.meta.coverage?.phase === 'incomplete' ? entry.meta.lastError :
                        formatErrorWithHint(entry.kind, entry.meta.lastError, entry.meta.unconfiguredCreator, true)}</span>
                    </span>
                    {entry.kind === 'actor' && entry.actorId > 0 && !selected && !demoMode && (
                      <button type="button" disabled={syncing} className="min-h-7 shrink-0 cursor-pointer text-[var(--ink)] hover:underline disabled:opacity-50"
                        onClick={() => onRetry(entry.actorId)}>
                        仅更新此演员
                      </button>
                    )}
                  </li>
                ))}
              </ul>
              {partialEntries.length > 5 && (
                <button type="button" className="cursor-pointer text-[var(--text-primary)]/85 hover:underline"
                  onClick={() => setShowAllPartial(v => !v)}>
                  {showAllPartial ? '收起其余部分结果' : `展开其余 ${partialEntries.length - 5} 项部分结果`}
                </button>
              )}
            </div>
          )}

          {okEntries.length > 0 && (
            <div className="space-y-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/40 p-2.5 text-[var(--text-dim)]">
              <div className="font-medium text-[var(--text-primary)]">已完成（{okEntries.length} 项）</div>
              <ul className="space-y-1">
                {visibleOk.map(entry => {
                  const okTime = formatSyncTime(entry.meta.lastAttempt || entry.meta.lastSync);
                  const isActor = entry.kind === 'actor';
                  const hasKnown = (entry.knownCount ?? 0) > 0;
                  const hasOwned = (entry.ownedCount ?? 0) > 0;
                  const countText = isActor
                    ? (hasKnown ? `在库 ${entry.ownedCount ?? 0} 部` : hasOwned ? `在库 ${entry.ownedCount} 部` : '已知 0 部')
                    : '';
                  const fetchedText = (entry.meta.lastFetched != null || entry.meta.lastAdded != null)
                    ? (entry.meta.lastFetched === 0 && (entry.meta.lastAdded ?? 0) === 0
                      ? (isActor ? (hasKnown || hasOwned ? '本轮无新增' : '本轮未查到作品') : '查到 0 条')
                      : `本轮返回 ${entry.meta.lastFetched ?? 0} 条，新增待审 ${entry.meta.lastAdded ?? 0} 部`)
                    : '';
                  return (
                    <li key={entry.key} className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-lg bg-[var(--card)]/55 px-2.5 py-1.5">
                      <span className="min-w-0 break-words">
                        <strong className="font-medium text-[var(--text-primary)]">{kindLabel(entry.kind)} · {entry.label}</strong>
                        {countText ? ` · ${countText}` : ''}
                        {okTime ? ` · 上次 ${okTime}` : ''}
                        {fetchedText ? ` · ${fetchedText}` : ''}
                        {entry.meta.coverage?.incremental && <span> · 仅核对更新</span>}
                        {entry.meta.lastSources.length > 0 ? ` · 有结果来源：${entry.meta.lastSources.join('、')}` : ''}
                      </span>
                    </li>
                  );
                })}
              </ul>
              {okEntries.length > 5 && (
                <button type="button" className="cursor-pointer text-[var(--ink)] hover:underline"
                  onClick={() => setShowAllOk(v => !v)}>
                  {showAllOk ? '收起其余已完成项' : `展开其余 ${okEntries.length - 5} 项`}
                </button>
              )}
            </div>
          )}

          {neverEntries.length > 0 && (
            <div className="space-y-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/40 p-2.5 text-[var(--text-dim)]">
              <div className="font-medium text-[var(--text-primary)]">未检查（{neverEntries.length} 项）</div>
              <div className="flex flex-wrap items-center gap-1.5">
                {neverEntries.map(entry => (
                  <span key={entry.key} className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-[var(--stroke)] bg-[var(--card)]/65 px-2.5 py-1">
                    <span className="truncate text-[var(--text-primary)]">{kindLabel(entry.kind)} · {entry.label}</span>
                    {entry.kind === 'actor' && entry.actorId > 0 && !selected && !demoMode && (
                      <button type="button" disabled={syncing} className="shrink-0 cursor-pointer text-[var(--ink)] hover:underline disabled:opacity-50"
                        onClick={() => onRetry(entry.actorId)}>
                        仅更新此演员
                      </button>
                    )}
                  </span>
                ))}
              </div>
            </div>
          )}

          {resolvedProviders.length > 0 && (
            <div className="space-y-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/40 p-2.5 text-[var(--text-dim)]">
              <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
                <span className="font-medium text-[var(--text-primary)]">
                  全部演员的站点记录{providerSummaryParts.length > 0 ? `（${providerSummaryParts.join(' · ')}）` : ''}
                </span>
                <span className="text-[11px] text-[var(--text-dim)]">
                  仅反映最近一次检查记录，不代表当前实时网络
                </span>
              </div>
              <ul className="space-y-1.5">
                {resolvedProviders.map(p => {
                  const statusBadge = p.kind === 'cooling'
                    ? `冷却中 · ${p.cooldownText}后可重试`
                    : p.kind === 'retryable'
                      ? (p.cooldownExpired ? '冷却已过 · 可重试' : '上次检查未完成 · 可重试')
                      : p.kind === 'ok'
                        ? '上次成功'
                        : p.kind === 'untested'
                          ? '尚未检查'
                          : '暂无失败记录';
                  const badgeTone = p.kind === 'cooling'
                    ? 'bg-[var(--gold)]/15 text-[var(--gold)]'
                    : p.kind === 'retryable'
                      ? 'border border-[var(--stroke-hi)] bg-[var(--bg-root)]/55 text-[var(--text-primary)]'
                      : p.kind === 'ok'
                        ? 'bg-[var(--soft)] text-[var(--ink)]'
                        : 'bg-[var(--stroke)] text-[var(--text-dim)]';
                  const timeLabel = p.updatedTimeText
                    ? (p.kind === 'cooling' || p.kind === 'retryable'
                      ? `发生于 ${p.updatedTimeText}`
                      : `上次 ${p.updatedTimeText}`)
                    : (p.kind === 'retryable' ? '历史记录（未记时间）' : '');
                  return (
                    <li key={p.id} className="space-y-1 rounded-lg bg-[var(--card)]/65 px-2.5 py-2">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <span className="font-medium text-[var(--text-primary)]">{p.label}</span>
                        <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${badgeTone}`}>
                          {statusBadge}
                        </span>
                        {p.offlineReady && (
                          <span className="inline-flex items-center rounded-full bg-[var(--soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink)]">
                            {p.kind === 'cooling' || p.kind === 'retryable' ? '本地索引仍可查' : '本地索引可用'}
                          </span>
                        )}
                        {timeLabel && (
                          <span className="text-[11px] text-[var(--text-dim)] sm:ml-auto" title={p.updatedAt || undefined}>
                            {timeLabel}
                          </span>
                        )}
                      </div>
                      {p.offlineReady && (p.kind === 'cooling' || p.kind === 'retryable') && (
                        <p className="text-[11px] leading-4 text-[var(--ink)]">
                          {p.kind === 'cooling'
                            ? '网络补查暂受冷却限制，但本机索引仍可正常查询。'
                            : '上次网络补查受阻，但本机索引仍可正常查询。'}
                        </p>
                      )}
                      {p.lastError && (
                        <p className="min-w-0 break-words text-[11px] leading-4 text-[var(--text-dim)]">
                          上次记录：{p.lastError}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ul>
              {(retryableProviders.length > 0 || coolingProviders.length > 0 || (untestedProviders.length === resolvedProviders.length && !demoMode)) && (
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-[var(--stroke)] pt-2 text-[11px] text-[var(--text-dim)]">
                  <span className="min-w-0 break-words">
                    {retryableProviders.length > 0
                      ? (coolingProviders.length > 0
                        ? '可重试来源可立即复查，冷却中来源请待倒计时后再试。'
                        : anyCooldownExpired
                          ? '历史失败的冷却已过，现在可直接重新检查。'
                          : '上次未完成的来源当前未在冷却，现在可直接重新检查。')
                      : coolingProviders.length > 0
                        ? (coolingWithOffline === coolingProviders.length
                          ? '当前网络补查处于冷却期，本机索引仍可照常使用。'
                          : '请待冷却结束后再重新检查。')
                        : '尚无检查记录，可随时手动触发一次检查。'}
                  </span>
                  <span className="flex shrink-0 flex-wrap items-center gap-2.5">
                    {!demoMode && (retryableProviders.length > 0 || untestedProviders.length === resolvedProviders.length) && (
                      <button
                        type="button"
                        disabled={syncing}
                        className="min-h-7 cursor-pointer font-medium text-[var(--ink)] hover:underline disabled:opacity-50"
                        onClick={() => onRetry(selected?.actor_id || 0)}
                      >
                        {selected ? '仅更新此演员' : '增量更新全部'}
                      </button>
                    )}
                    {isAdmin && (retryableProviders.length > 0 || coolingProviders.length > 0) && (
                      <button
                        type="button"
                        className="min-h-7 cursor-pointer text-[var(--ink)] hover:underline"
                        onClick={() => navigate('/admin?tab=scraper')}
                      >
                        检查连接设置 ›
                      </button>
                    )}
                  </span>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
const RADAR_COVER_FAIL_TTL_MS = 30_000, RADAR_COVER_FAIL_MAX = 64, radarCoverFailedCache = new Map<string, Map<string, number>>();
let radarRecoveryActive = 0; const radarRecoveryQueue: Array<() => void> = [];
const drainRadarRecovery = () => { while (radarRecoveryActive < 2 && radarRecoveryQueue.length) radarRecoveryQueue.shift()?.(); };
function requestRadarCoverRecovery<T>(signal: AbortSignal, ...args: Parameters<typeof transport.request>): Promise<T> {
  const abortErr = () => Object.assign(new Error('Aborted'), { name: 'AbortError' });
  if (signal.aborted) return Promise.reject(abortErr());
  return new Promise<T>((resolve, reject) => {
    let settled = false;
    const release = () => { radarRecoveryActive -= 1; drainRadarRecovery(); };
    const onAbort = () => {
      if (settled) return;
      settled = true; const idx = radarRecoveryQueue.indexOf(run); if (idx >= 0) radarRecoveryQueue.splice(idx, 1); reject(abortErr());
    };
    const run = () => {
      if (settled || signal.aborted) { if (!settled) onAbort(); return; }
      settled = true; signal.removeEventListener('abort', onAbort); radarRecoveryActive += 1;
      try { transport.request<T>(...args).then(v => { release(); resolve(v); }, e => { release(); reject(e); }); }
      catch (err) { release(); reject(err); }
    };
    if (radarRecoveryActive < 2) { run(); return; }
    signal.addEventListener('abort', onAbort, { once: true }); radarRecoveryQueue.push(run);
  });
}
function findGoodRadarCoverIndex(list: string[], from: number, scope: string, itemKey: string) {
  const entry = scope ? radarCoverFailedCache.get(itemKey) : undefined, now = Date.now();
  if (entry) { for (const [u, exp] of entry) if (exp <= now) entry.delete(u); if (!entry.size) radarCoverFailedCache.delete(itemKey); }
  for (let i = from; i < list.length; i += 1) if (!entry?.has(list[i])) return i;
  return -1;
}
function rememberRadarCoverFailure(scope: string, itemKey: string, url: string) {
  if (!scope || !url) return;
  const now = Date.now(), entry = radarCoverFailedCache.get(itemKey) ?? new Map<string, number>();
  for (const [u, exp] of entry) if (exp <= now) entry.delete(u);
  entry.set(url, now + RADAR_COVER_FAIL_TTL_MS); radarCoverFailedCache.delete(itemKey); radarCoverFailedCache.set(itemKey, entry);
  while (radarCoverFailedCache.size > RADAR_COVER_FAIL_MAX) { const k = radarCoverFailedCache.keys().next().value; if (k === undefined) break; radarCoverFailedCache.delete(k); }
}
function radarImageIdentity(item: RadarItem, scope: string) {
  const urls = Array.from(new Set(
    [item.cover, ...(item.cover_alternatives ?? []), ...(item.stills ?? [])].filter((src): src is string => Boolean(src))
  ));
  const urlsKey = urls.join('\n'), itemKey = `${scope}\n${item.id ?? ''}\n${item.canonical_key ?? item.number}\n${item.actor_id}\n${item.actor_name ?? ''}\n${urlsKey}`;
  return { urls, urlsKey, itemKey };
}

const RADAR_PUBLIC_PROXY_RE = /^\/api\/v1\/media\/proxy\?[^\s\\#]+$/;
function fetchRadarCoverAlternatives(signal: AbortSignal, actor: string, number: string, urlsKey: string, proxyOnly = false): Promise<string[]> {
  return requestRadarCoverRecovery<{ ok?: boolean; cover_alternatives?: string[] }>(signal, '/api/user/radar/cover-recovery', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actor, number }), signal,
  }).then(res => {
    if (signal.aborted) return [];
    const seen = new Set(urlsKey ? urlsKey.split('\n').flatMap(u => [u, transport.resolveMediaUrl(u)]) : []), extra: string[] = [];
    for (const raw of res?.ok && Array.isArray(res.cover_alternatives) ? res.cover_alternatives : []) {
      const s = typeof raw === 'string' ? raw.trim() : '', r = s ? transport.resolveMediaUrl(s) : '';
      if ((proxyOnly ? RADAR_PUBLIC_PROXY_RE.test(s) : isReviewArtworkPath(s) || RADAR_PUBLIC_PROXY_RE.test(s)) && !seen.has(s) && !seen.has(r)) {
        seen.add(s); seen.add(r); extra.push(s);
      }
    }
    return extra;
  });
}
function RadarCover({ item, full = false, onRetry }: { item: RadarItem; full?: boolean; onRetry?: () => void }) {
  const { authUser, transportCfg, bossMode } = useApp();
  const scope = authUser && !bossMode ? getAccountSessionKey(authUser, transportCfg) : '';
  const { urls, urlsKey, itemKey } = radarImageIdentity(item, scope);
  const actor = item.actor_name?.trim() ?? '', number = item.number?.trim() ?? '';
  const canRecover = Boolean(scope && actor && number && (urls.length || full));
  const init = (skipCache = false) => {
    // On a card with no working primary URL a recovered alternative may still be good.
    // Only suppress the recovery itself if it actually ran out of alternatives.
    const checked = !skipCache && (radarCoverFailedCache.get(itemKey)?.get('!exhausted') ?? 0) > Date.now();
    // An interrupted single-image recovery still gets its normal card retry.
    const skipFailed = full || urls.length > 1 || checked;
    const first = !skipCache && skipFailed && urls.length ? findGoodRadarCoverIndex(urls, 0, scope, itemKey) : 0;
    const needsLookup = first < 0 || !urls.length;
    const request = canRecover && needsLookup && !checked;
    return {
      key: itemKey, index: Math.max(0, first), retried: false, extra: [] as string[],
      recovery: (request ? 'loading' : 'idle') as 'idle' | 'loading' | 'done',
      exhausted: needsLookup && !request && Boolean(urls.length || canRecover), retrying: false,
    };
  };
  const [state, setState] = useState(() => init());
  if (state.key !== itemKey) setState(init());
  const active = state.key === itemKey ? state : init();
  const genRef = React.useRef(0);
  useEffect(() => {
    const gen = ++genRef.current;
    if (active.exhausted && active.recovery === 'done') rememberRadarCoverFailure(scope, itemKey, '!exhausted');
    if (active.recovery !== 'loading' || active.retrying || !canRecover) return;
    const ac = new AbortController();
    fetchRadarCoverAlternatives(ac.signal, actor, number, urlsKey).then(extra => {
      if (ac.signal.aborted || genRef.current !== gen) return;
      const firstExtra = findGoodRadarCoverIndex(extra, 0, scope, itemKey);
      setState(prev => prev.key !== itemKey || prev.recovery !== 'loading' || prev.retrying ? prev : firstExtra >= 0 ? { ...prev, recovery: 'done', extra, index: firstExtra } : { ...prev, recovery: 'done', exhausted: true });
    }).catch(() => { if (!ac.signal.aborted && genRef.current === gen) setState(prev => prev.key !== itemKey || prev.recovery !== 'loading' || prev.retrying ? prev : { ...prev, recovery: 'done', exhausted: true }); });
    return () => { genRef.current += 1; ac.abort(); };
  }, [active.recovery, active.exhausted, active.retrying, itemKey, urlsKey, actor, number, canRecover, full, scope]);
  const url = active.exhausted || active.recovery === 'loading' ? undefined : active.recovery === 'done' ? active.extra[active.index] : urls[active.retried ? 0 : active.index];
  const deferRetryKeyRef = React.useRef<string | null>(null);
  useEffect(() => {
    if (active.exhausted) deferRetryKeyRef.current = null;
  }, [active.exhausted]);
  const retryAcRef = React.useRef<AbortController | null>(null);
  useEffect(() => () => { retryAcRef.current?.abort(); retryAcRef.current = null; }, [itemKey, urlsKey, full, scope]);
  const retryCover = () => {
    if (retryAcRef.current || active.recovery === 'loading') return;
    const hasPrivate = urls.some(isReviewArtworkPath) || (item.stills ?? []).some(u => Boolean(u) && isReviewArtworkPath(u));
    if (scope) radarCoverFailedCache.delete(itemKey);
    deferRetryKeyRef.current = hasPrivate ? null : itemKey;
    if (!hasPrivate && full && canRecover && urls.length > 1 && urls.every(u => RADAR_PUBLIC_PROXY_RE.test(u))) {
      const ac = new AbortController();
      retryAcRef.current = ac;
      setState({ key: itemKey, index: 0, retried: false, extra: [], recovery: 'loading', exhausted: false, retrying: true });
      const finish = (found?: string) => {
        if (ac.signal.aborted || retryAcRef.current !== ac) return;
        retryAcRef.current = null;
        setState(prev => prev.key !== itemKey || !prev.retrying ? prev : found
          ? { ...prev, recovery: 'done', extra: [found], index: 0, exhausted: false, retrying: false }
          : { ...prev, recovery: 'done', extra: [], index: 0, exhausted: true, retrying: false });
      };
      retryRadarSources(urls, s => transport.resolveMediaUrl(s), ac.signal,
        () => fetchRadarCoverAlternatives(ac.signal, actor, number, urlsKey, true).catch(() => []),
        u => { if (!ac.signal.aborted && retryAcRef.current === ac) rememberRadarCoverFailure(scope, itemKey, u); },
      ).then(finish, () => finish());
      return;
    }
    setState(init(true));
    if (hasPrivate) onRetry?.();
  };
  const markFailed = () => {
    if (url && (active.recovery === 'done' || active.retried || full || urls.length > 1)) rememberRadarCoverFailure(scope, itemKey, url);
    setState(prev => {
      if (prev.key !== itemKey || prev.exhausted || prev.recovery === 'loading' || prev.index !== active.index || prev.retried !== active.retried || prev.recovery !== active.recovery) return prev;
      const nextOf = (list: string[]) => findGoodRadarCoverIndex(list, prev.index + 1, scope, itemKey);
      if (prev.recovery === 'done') { const next = nextOf(prev.extra); return next >= 0 ? { ...prev, index: next } : { ...prev, exhausted: true }; }
      if (prev.retried) return canRecover ? { ...prev, recovery: 'loading' } : { ...prev, exhausted: true };
      const next = nextOf(urls);
      return next >= 0 ? { ...prev, index: next } : full ? (canRecover ? { ...prev, recovery: 'loading' } : { ...prev, exhausted: true }) : { ...prev, index: 0, retried: true };
    });
  };
  return (
    <span className={`relative grid place-items-center overflow-hidden bg-[var(--bg-root)]/65 ${full ? 'rounded-2xl' : 'aspect-[16/9]'}`}>
      {!url && <span className="flex flex-col items-center gap-2 px-3 py-10 text-xs text-[var(--text-dim)]">
        {active.recovery === 'loading' ? '封面加载中…' : active.exhausted && urls.length ? '图片暂时无法加载' : '暂无封面'}
        {full && active.recovery !== 'loading' && active.exhausted && urls.length > 0 && <span className="text-center text-[11px] opacity-80">原图和备用图均不可用</span>}
        {full && active.exhausted && (urls.length > 0 || canRecover) && <button type="button" onClick={e => { e.stopPropagation(); retryCover(); }} className="cursor-pointer rounded-lg border border-current/25 bg-[var(--bg-root)] px-3 py-1 text-xs text-[var(--text-dim)] hover:opacity-80">重新加载图片</button>}
      </span>}
      {/* 换图时整体替换容器，图片被外部包装后也无需从原父级移除 img。 */}
      {url && <span key={`${itemKey}#${url}#${active.retried ? 1 : 0}`} className="contents">
        {isReviewArtworkPath(url) ? <ReviewArtwork url={url} alt={item.number} loading={full ? 'eager' : 'lazy'} onUnavailable={markFailed}
          className={full ? 'col-start-1 row-start-1 w-full max-h-[46dvh] object-contain' :
            'absolute inset-0 size-full object-cover transition-transform duration-500 group-hover:scale-[1.035]'} /> :
        <QueuedImage src={transport.resolveMediaUrl(url)} alt={item.number}
        loading={full ? 'eager' : 'lazy'}
        onLoad={e => {
          if (e.currentTarget.naturalWidth === 0) { markFailed(); return; }
          const failed = radarCoverFailedCache.get(itemKey);
          failed?.delete(url);
          failed?.delete('!exhausted');
          if (deferRetryKeyRef.current === itemKey) { deferRetryKeyRef.current = null; onRetry?.(); }
        }}
        onError={markFailed}
        className={full ? 'col-start-1 row-start-1 w-full max-h-[46dvh] object-contain' :
          'absolute inset-0 size-full object-cover transition-transform duration-500 group-hover:scale-[1.035]'} />}</span>}
    </span>
  );
}

const canChoose = (item: RadarItem) => item.collection && item.bucket !== 'upcoming'
  && ['new', 'pending', 'unlisted', 'wanted'].includes(item.pick_state ?? '');
type RadarAction = 'pick' | 'wanted' | 'new' | 'ignored' | 'legit';
const fromPicks = (it: RadarItem) => it.state !== 'wanted' &&
  ['wanted', 'queued', 'verify'].includes(it.pick_state || '');
const viewWish = (it: RadarItem) => '/library/picks?state=wanted&key=' + encodeURIComponent(it.canonical_key || it.number);

// 只重建展示网格。版本选择、查询与写操作均留在边界外。
class RadarGridBoundary extends React.Component<{ children: React.ReactNode }> {
  state = { failed: false, retried: false };

  static getDerivedStateFromError(error: unknown) {
    if (!(error instanceof DOMException && error.name === 'NotFoundError'
      && /removeChild|insertBefore/.test(error.message))) throw error;
    return { failed: true };
  }

  componentDidCatch() {
    if (!this.state.retried) this.setState({ failed: false, retried: true });
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="flex flex-wrap items-center gap-3 p-4 text-sm">
        <span>卡片显示受到干扰，当前筛选和版本选择已保留。若反复出现，请暂停网页翻译或扩展后重试。</span>
        <GlassCapsule onClick={() => this.setState({ failed: false })}>重新显示卡片</GlassCapsule>
      </div>
    );
  }
}

export function CinemaGrid({ items, noise = false, busy, preview, change, copy }: {
  items: RadarItem[];
  noise?: boolean;
  busy: boolean;
  preview: (item: RadarItem) => void;
  change: (item: RadarItem, action: RadarAction) => void;
  copy: (value: string) => void;
}) {
  const navigate = useNavigate();
  const [editions, setEditions] = useState<Record<string, string>>({});
  const groups = new Map<string, RadarItem[]>();
  for (const item of items) {
    const code = item.edition_of || item.canonical_key || item.number;
    const key = JSON.stringify([item.actor_name ?? item.actor_id, item.bucket, code || item.id]);
    const group = groups.get(key) ?? [];
    group.push(item);
    groups.set(key, group);
  }
  return (
    <RadarGridBoundary>
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
      {[...groups].map(([cardKey, versions]) => {
        const it = versions.find(v => v.number === editions[cardKey]) ??
          versions.find(v => v.state === 'wanted' || fromPicks(v)) ??
          versions.find(v => !v.edition_of) ?? versions[0];
        const wanted = it.state === 'wanted' || fromPicks(it);
        const pickLabels: Record<string,string> = {
          queued: '下载中', verify: '核对中', ignored: '已跳过',
          wanted: '已在想看',
        };
        const pickLabel = it.pick_state ? pickLabels[it.pick_state] : '';
        const { actorLabel, hitBadges } = getItemAttribution(it);
        const [badge, color] = it.pick_state === 'uncertain' ? ['待核对', 'bg-[var(--gold)] text-[var(--bg-root)]'] : noise ? [it.noise_reason || '合集 / VR', 'bg-[var(--gold)] text-[var(--bg-root)]']
          : it.bucket === 'upcoming' ? ['待发布新作', 'bg-[var(--soft)] text-[var(--ink)]']
          : it.bucket === 'missing_new' ? ['近期新作', 'bg-[var(--accent)] text-[var(--on-accent)]']
          : [it.owned ? '已有' : '旧作补全', 'bg-[var(--bg-root)]/75'];
        const metaText = [
          hitBadges.length === 0 ? actorLabel : '',
          it.runtime && it.runtime > 0 ? `${it.runtime} 分钟` : '',
        ].filter(Boolean).join(' · ');
        const allMatchesTitle = hitBadges.map(m => `${kindLabel(m.kind)} · ${m.target_value}`).join(' / ');
        return (
          <article key={cardKey} className={`glass-card flex flex-col overflow-hidden ${wanted ? 'ring-1 ring-[var(--ink)]' : ''}`}>
            <button aria-haspopup="dialog" className="group w-full flex-1 text-left cursor-pointer" onClick={() => preview(it)}>
              <span className="block relative">
                <RadarCover key={it.number} item={it} />
                <span className={`absolute top-3 left-3 max-w-[75%] truncate rounded-full px-2.5 py-1 text-xs font-semibold shadow-lg backdrop-blur-md ${color}`}>{badge}</span>
                {wanted && <span className="absolute top-3 right-3 text-[var(--ink)] rounded-full bg-[var(--bg-root)]/75 px-2">♥</span>}
                <span className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-[var(--bg-root)]/90 to-transparent pt-10 p-3 flex items-end justify-between gap-2 tabular-nums">
                  <strong className="truncate tracking-wide">{it.number}</strong>
                  <span className="text-xs text-[var(--text-primary)]/85 shrink-0">{it.release_date}</span>
                </span>
              </span>
              <span className="block px-3 pt-3">
                <span className="line-clamp-2 break-words min-h-10 text-sm font-semibold leading-5 group-hover:text-[var(--ink)]">{it.title || it.number}</span>
                {pickLabel && !noise && <span className="mt-1 block break-words text-xs text-[var(--ink)]">
                  {pickLabel}{it.pick_reason ? ' · ' + it.pick_reason : ''}
                </span>}
                {hitBadges.length > 0 && (
                  <span className="mt-2 flex flex-wrap gap-1" title={allMatchesTitle}>
                    {hitBadges.slice(0, 2).map(m => (
                      <span key={`${m.kind}:${m.target_value}`}
                        className={`max-w-full truncate rounded-full px-2 py-0.5 text-[11px] ${
                          m.kind === 'actor'
                            ? 'bg-[var(--soft)] text-[var(--ink)]'
                            : 'bg-[var(--stroke)] text-[var(--text-dim)]'
                        }`}>
                        {kindLabel(m.kind)} · {m.target_value}
                      </span>
                    ))}
                    {hitBadges.length > 2 && (
                      <span className="rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[11px] text-[var(--text-dim)] tabular-nums">
                        +{hitBadges.length - 2} 项
                      </span>
                    )}
                  </span>
                )}
                {(metaText || !!it.stills?.length || hitBadges.length === 0) && (
                  <span className="mt-2 flex gap-2 min-h-4 text-xs text-[var(--text-dim)]">
                    <span className="truncate">{metaText}</span>
                    {!!it.stills?.length && <span className="shrink-0 ml-auto">{it.stills.length} 图</span>}
                  </span>
                )}
              </span>
            </button>
            {it.base_owned && <span className="px-3 pt-2 text-xs text-[var(--gold)]">普通版 {it.edition_of} 已收录</span>}
            {versions.length > 1 && <label className="mx-3 mt-2 flex flex-col gap-1 text-xs">
              <span className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5"><span className="shrink-0 text-[var(--text-dim)]">{versions.length} 个版本</span><span className="min-w-0 break-all font-medium text-[var(--text-primary)]">当前：{it.number} · {it.edition_of ? '附赠版' : '普通版'}</span></span>
              <select aria-label="切换作品版本" value={it.number} disabled={busy}
                className="w-full min-w-0 rounded-lg bg-[var(--card)] p-2"
                onChange={e => setEditions({...editions, [cardKey]:e.target.value})}>
                {versions.map(v => <option key={v.number} value={v.number}>
                  {v.number} · {v.edition_of ? '附赠版' : '普通版'}{v.state === 'wanted' ? ' · 已想看' : ''}
                </option>)}
              </select>
            </label>}
            <div className="flex flex-wrap gap-1.5 p-3">
              {canChoose(it) && <GlassCapsule size="sm" active disabled={busy} className="min-w-0 max-w-full"
                aria-label={`挑选 ${it.number}`} onClick={() => change(it, 'pick')}><span className="block truncate">{versions.length > 1 ? `挑选 ${it.number}` : '挑选'}</span></GlassCapsule>}
              <GlassCapsule size="sm" className="min-w-[5.5rem] flex-1" active={wanted} disabled={busy || it.pick_state === 'uncertain'}
                onClick={() => !noise && fromPicks(it) ? navigate(viewWish(it)) : change(it, noise ? 'legit' : wanted ? 'new' : 'wanted')}>
                {noise ? '标为正片' : fromPicks(it) ? '查看想看' : wanted ? '♥ 想看' : '♡ 想看'}
              </GlassCapsule>
              <GlassCapsule size="sm" onClick={() => copy(it.number)}>复制</GlassCapsule>
              <GlassCapsule size="sm" disabled={busy || ['queued', 'verify'].includes(it.pick_state ?? '')} aria-label={`忽略 ${it.number}`} title="忽略" onClick={() => change(it, 'ignored')}>✕</GlassCapsule>
            </div>
          </article>
        );
      })}
    </div>
    </RadarGridBoundary>
  );
}

interface PoolViewSnapshot {
  mode: MainMode;
  facetKey: string;
  channel: string;
  stateFilter: string;
  poolSearch: string;
  query: string;
  offset: number;
  poolView: PoolView;
  reviewedIds: number[];
  anchorKey?: string;
}
const poolViewCache = new Map<string, PoolViewSnapshot>();

const pageSize = 36;
export const RadarPage: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const navType = useNavigationType();
  const [searchParams, setSearchParams] = useSearchParams();
  const isPicksRoute = location.pathname.startsWith('/library/picks');
  const { pushToast, authUser, bossMode, connected, transportCfg, openLightbox } = useApp();
  const canOpenShelf = Boolean(authUser) && !transport.isDemoMode() && connected !== false;
  const isAdmin = authUser?.role === 'admin';
  const [confirmBatchIgnore, setConfirmBatchIgnore] = useState(false);
  const authKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
  const authKeyRef = React.useRef(authKey);
  authKeyRef.current = authKey;
  const prevAuthKeyRef = React.useRef(authKey);
  const saveReqIdRef = React.useRef(0);
  const decideReqRef = React.useRef(0);
  const decideBusyRef = React.useRef(false);
  const latestItemRevisionRef = React.useRef<Map<number, { authKey: string; revision: string }>>(new Map());
  const batchReqRef = React.useRef(0);
  const bossModeRef = React.useRef(bossMode);
  bossModeRef.current = bossMode;
  const poolTabRefs = React.useRef<Record<string, HTMLButtonElement | null>>({});
  const workSourcesAnchorRef = React.useRef<HTMLDivElement>(null);
  const [feedLabels, setFeedLabels] = useState<Record<string, string>>({});
  const gapParam = isPicksRoute ? searchParams.get('gaps') : null;
  const gapActor = gapParam === null ? undefined : (/^\d{1,10}$/.test(gapParam) ? Number(gapParam) : 2147483647);
  const age = searchParams.get('age') || '';
  const period = searchParams.get('release') || '';
  const [feedQuery, setFeedQuery] = useState('');
  useEffect(() => setFeedQuery(''), [authUser, bossMode]);
  const since = React.useMemo(() => {
    if (!['1', '7', '30'].includes(age)) return undefined;
    const start = new Date();
    start.setHours(0, 0, 0, 0);
    start.setDate(start.getDate() - Number(age) + 1);
    return start.toISOString();
  }, [age]);
  const facetKey = [gapParam ?? '-', age, period].join('|');
  const hasActorParam = Boolean(Number(searchParams.get('actor_id') || 0));
  const rawUrlMode = searchParams.get('mode');
  const rawUrlTab = searchParams.get('tab');
  const parsedUrlState = parsePoolStateParam(searchParams.get('state'));
  const urlChannelParam = searchParams.get('channel');
  const focusKey = searchParams.get('key')?.trim().slice(0, 96);
  const initialMode: MainMode = hasActorParam
    ? 'radar'
    : (rawUrlMode === 'radar' || rawUrlMode === 'pool' || rawUrlMode === 'manage' || rawUrlMode === 'tombstones')
      ? rawUrlMode
      : rawUrlTab === 'manage'
        ? 'manage'
        : rawUrlTab === 'tombstones'
          ? 'tombstones'
          : rawUrlTab === 'radar'
            ? 'radar'
            : rawUrlTab === 'pool' || rawUrlTab === 'wanted'
              ? 'pool'
              : parsedUrlState !== undefined
                ? 'pool'
                : isPicksRoute
                  ? 'pool'
                  : 'radar';
  const rawSnap = authUser && !hasActorParam && navType === 'POP' && poolViewCache.get(authKey)?.facetKey === facetKey ? poolViewCache.get(authKey) : undefined;
  const initialStateFilter = rawUrlTab === 'wanted'
    ? 'wanted'
    : parsedUrlState !== undefined
      ? parsedUrlState
      : (rawSnap && rawSnap.mode === 'pool' ? rawSnap.stateFilter : 'review');
  const initialChannel = urlChannelParam !== null
    ? urlChannelParam
    : (rawSnap && rawSnap.stateFilter === initialStateFilter ? rawSnap.channel : '');
  const initialPopSnap = rawSnap && rawSnap.stateFilter === initialStateFilter && rawSnap.channel === initialChannel
    ? rawSnap
    : undefined;
  const [drawer, setDrawer] = useState<'subscribe' | 'import' | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [radarMenuOpen, setRadarMenuOpen] = useState(false);
  const radarMenuRef = React.useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!radarMenuOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (radarMenuRef.current && !radarMenuRef.current.contains(e.target as Node)) {
        setRadarMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setRadarMenuOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [radarMenuOpen]);
  const [cluesOpen, setCluesOpen] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [quickDownloadPref, setQuickDownloadPref] = useState<boolean>(() => readQuickDownloadPref(authKey));
  const [preferEdition, setPreferEdition] = useState<WaitTargetEdition>(() => readPreferEdition(authKey));
  const [quickBusyId, setQuickBusyId] = useState<number | null>(null);
  const [quickPick, setQuickPick] = useState<{ itemId: number; options: QuickVersionOption[] } | null>(null);
  const [sniffedEmptyKeys, setSniffedEmptyKeys] = useState<Record<string, boolean>>({});
  const [recheckingWanted, setRecheckingWanted] = useState(false);
  const [dispatchingReadyWanted, setDispatchingReadyWanted] = useState<'' | 'page' | 'all'>('');
  const [batchDispatchProvider, setBatchDispatchProvider] = useState('');
  const [actorStripExpanded, setActorStripExpanded] = useState(false);
  const [manageActorSearch, setManageActorSearch] = useState('');
  const [syncingFeedKey, setSyncingFeedKey] = useState('');
  const [checkingFeedStatus, setCheckingFeedStatus] = useState(false);
  const feedSyncReqRef = React.useRef(0);
  const feedCheckReqRef = React.useRef(0);
  const [mode, setMode] = useState<MainMode>(initialMode);
  const [offset, setOffset] = useState(() => initialPopSnap?.offset ?? 0);
  const [query, setQuery] = useState(() => focusKey || initialPopSnap?.query || '');
  const [poolSearch, setPoolSearch] = useState(() => focusKey || initialPopSnap?.poolSearch || '');
  const [handingOff, setHandingOff] = useState(false);
  const poolTop = React.useRef<HTMLElement>(null);
  const [channel, setChannel] = useState(initialChannel);
  const [stateFilter, setStateFilter] = useState(initialStateFilter);
  const [poolView, setPoolView] = useState<PoolView>(() => initialPopSnap?.poolView ?? 'cards');
  const [reviewedIds, setReviewedIds] = useState<number[]>(() => initialPopSnap?.reviewedIds ?? []);
  const [previewPoolAnchor, setPreviewPoolAnchor] = useState<{ id: number; canonicalKey: string } | null>(null);
  const previewTriggerRef = React.useRef<HTMLElement | null>(null);
  const pendingAnchorRef = React.useRef<string>(initialPopSnap?.anchorKey ?? '');
  const [deciding, setDeciding] = useState(false);
  const [ignoredSearch, setIgnoredSearch] = useState('');
  const [batchMode, setBatchMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchActionSpec, setBatchActionSpec] = useState('');
  const [moreBatchTools, setMoreBatchTools] = useState(false);
  const [batchBusy, setBatchBusy] = useState(false);
  const [targetOpenId, setTargetOpenId] = useState<number | null>(null);
  const [targetDraft, setTargetDraft] = useState<WaitTarget>(() => normalizeWaitTarget());
  const [savingTargetId, setSavingTargetId] = useState<number | null>(null);
  const targetBusyRef = React.useRef(false);
  const targetReqRef = React.useRef(0);
  const [retryConfirmId, setRetryConfirmId] = useState<number | null>(null);
  const [retryingId, setRetryingId] = useState<number | null>(null);
  const retryBusyRef = React.useRef(false), retryReqRef = React.useRef(0);
  const [pasteOpenId, setPasteOpenId] = useState<number | null>(null);
  const [pasteDraft, setPasteDraft] = useState('');
  const [pastingId, setPastingId] = useState<number | null>(null);
  const busy = handingOff || deciding || batchBusy || savingTargetId !== null || retryingId !== null || quickBusyId !== null || pastingId !== null;
  const busyRef = React.useRef(busy);
  busyRef.current = busy;
  const poolViewRef = React.useRef<PoolView>(poolView);
  poolViewRef.current = poolView;
  const sniffSequence = React.useRef(0);
  const [sniffIssues, setSniffIssues] = useState<Record<string, SniffSource[]>>({});
  const [sniffedMap, setSniffedMap] = useState<Record<string, PoolLink[]>>({});

  // Custom sub-pool creation & channel policy drawer state
  const [createPoolOpen, setCreatePoolOpen] = useState(false);
  const [newPoolSlug, setNewPoolSlug] = useState('');
  const [newPoolName, setNewPoolName] = useState('');
  const [newPoolMode, setNewPoolMode] = useState<'manual_review' | 'auto_push'>('manual_review');
  const [newPoolInterval, setNewPoolInterval] = useState('0');
  const [creatingPool, setCreatingPool] = useState(false);

  const [policyOpen, setPolicyOpen] = useState(false);
  const [policyEnabled, setPolicyEnabled] = useState(true);
  const [policyInterval, setPolicyInterval] = useState('0');
  const [policyBlocked, setPolicyBlocked] = useState('');
  const [policySkipComp, setPolicySkipComp] = useState(true);
  const [policyRequireLinks, setPolicyRequireLinks] = useState(false);
  const [policyMaxPerRun, setPolicyMaxPerRun] = useState('20');
  const [savingPolicy, setSavingPolicy] = useState(false);

  // Actor radar state (support ?actor_id= deep-link from Actor Detail)
  const [radarTab, setRadarTab] = useState('all');
  const [actorId, setActorNumber] = useState(() => Number(searchParams.get('actor_id') || 0) || 0);
  const [actorName, setActorName] = useState('');
  const setActorId = (id: number, name = '') => {
    setActorNumber(id);
    setActorName(id ? '' : name);
  };
  const radarTakeScope = `${authKey}:${actorId}:${actorName}:${radarTab}`;
  const [visibleState, setVisibleState] = useState<{ scope: string; count: number }>({
    scope: radarTakeScope,
    count: 36,
  });
  const visibleCards = visibleState.scope === radarTakeScope ? visibleState.count : 36;
  const setVisibleCards = (updater: number | ((prev: number) => number)) => {
    setVisibleState((prev) => {
      const base = prev.scope === radarTakeScope ? prev.count : 36;
      const next = typeof updater === 'function' ? updater(base) : updater;
      return { scope: radarTakeScope, count: next };
    });
  };
  const isSingleActorRadar = actorId > 0 || Boolean(actorName);
  const radarTake = isSingleActorRadar ? visibleCards : undefined;
  const [startingSync, setStartingSync] = useState(false);
  const [syncLabel, setSyncLabel] = useState('');
  const [batchNames, setBatchNames] = useState<string[]>([]);
  const [syncTargetActorId, setSyncTargetActorId] = useState<number | null>(null);
  const [justSaved, setJustSaved] = useState<{
    ownerKey: string;
    kind: CreatableRadarKind;
    target: string;
    inputTarget: string;
    mode: RadarSubscription['mode'];
    subscriptionId?: number;
    initialMeta?: ResolvedSubStatus;
  } | null>(null);
  const [showNoise, setShowNoise] = useState(false);
  const [preview, setPreview] = useState<RadarItem | null>(null);
  const [failedAvatars, setFailedAvatars] = useState<Set<string>>(() => new Set());
  const [failedStills, setFailedStills] = useState<Set<string>>(() => new Set());
  const cachedFailedStillsRef = React.useRef<{ key: string; urls: Set<string> }>({ key: '', urls: new Set() });
  const [sniffing, setSniffing] = useState('');

  useEffect(() => {
    cachedFailedStillsRef.current = { key: '', urls: new Set() };
    setFailedStills(new Set());
  }, [preview?.number]);

  const { data: poolResRaw, refetch: refetchPool, isLoading: poolLoading, isFetching: refreshingPool, isError: poolError } = useQuery({
    queryKey: ['v1-pool-items', authKey, channel, stateFilter, poolSearch, offset, facetKey, since],
    queryFn: () => fetchPoolItems({ gap_actor: gapActor, discovered_after: since, release_window: period, source_channel: channel || undefined, state: stateFilter || undefined, limit: pageSize, offset, search: poolSearch }),
    enabled: !transport.isDemoMode() && mode === 'pool' && !bossMode,
  });
  const poolRes = poolResRaw as (PoolItemsResponseWithReview<NonNullable<typeof poolResRaw>> & { selected_source?: string }) | undefined;

  const { data: poolSummary } = useQuery({
    queryKey: ['v1-pool-summary', authKey, transportCfg.serverBase],
    queryFn: () => transport.request<PoolSummaryCounts>('/api/v1/pool/summary'),
    enabled: canOpenShelf && !bossMode,
    retry: false,
    staleTime: 30_000,
  });

  const {
    data: poolIntakeQuick,
    refetch: refetchPoolIntake,
    isFetching: fetchingPoolIntake,
  } = useQuery({
    queryKey: ['v1-pool-intake', authKey, transportCfg.serverBase, 0],
    queryFn: ({ signal }) =>
      transport.request<PoolIntakeResponse>('/api/v1/pool/intake?offset=0&limit=20', { signal }),
    enabled: (mode === 'pool' || mode === 'radar' || mode === 'manage') && canOpenShelf && !bossMode,
    retry: false,
    staleTime: 15_000,
    gcTime: 0,
  });
  const quickFeeds = bossMode ? [] : (Array.isArray(poolIntakeQuick?.feeds) ? poolIntakeQuick.feeds : []);
  const { focused: focusedQuickFeed, otherIssues: otherQuickIssueFeeds } = selectFocusedIntakeFeed(quickFeeds, channel);
  const [showAllQuickFeeds, setShowAllQuickFeeds] = useState(false);

  useEffect(() => {
    setQuickDownloadPref(readQuickDownloadPref(authKey));
    setPreferEdition(readPreferEdition(authKey));
    setSniffedEmptyKeys({});
    setCluesOpen(false);
    setQuickPick(null);
  }, [authKey]);

  const toggleQuickDownloadPref = () => {
    setQuickDownloadPref((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(`avera:pool:quick_dl:${authKey}`, next ? '1' : '0');
      } catch { /* ignore storage quota errors */ }
      pushToast(next ? '已开启：点「要」将按默认去向一步加入下载中心' : '已切换：点「要」仅标记想看，不自动下载', 'info');
      return next;
    });
  };

  const togglePreferEdition = () => {
    setPreferEdition((prev) => {
      const next: WaitTargetEdition = prev === 'cracked' ? '' : 'cracked';
      try {
        window.localStorage.setItem(`avera:pool:prefer_edition:${authKey}`, next);
      } catch { /* ignore storage quota errors */ }
      pushToast(
        next === 'cracked'
          ? '已切换「只要破解版」：仅有普通源时会改为「等破解源」，不会误下普通版'
          : '已切换「版本不限」：任意可用源均可直接下载',
        'info',
      );
      return next;
    });
  };

  const { data: poolChannelsRaw = [], refetch: refetchChannels } = useQuery({
    queryKey: ['v1-pool-channels', authKey],
    queryFn: fetchPoolChannels,
    enabled: !transport.isDemoMode() && !bossMode,
  });

  const poolChannels: PoolChannelConfig[] = poolChannelsRaw.length > 0 ? poolChannelsRaw : FALLBACK_CHANNELS;
  // 个人细分订阅来源（@feed. 开头）仅用于筛选，绝不作为可配置派发策略的频道。
  const activeChannelObj = channel && !isFeedChannel(channel)
    ? poolChannels.find((c) => c.channel === channel)
    : undefined;
  const resolveActiveChannelLabel = (ch: string) => {
    if (!ch) return '全部来源';
    if (isFeedChannel(ch)) {
      const cached = feedLabels[ch]?.trim();
      if (cached && !isFeedChannel(cached)) return cached;
      const fromServer = typeof poolRes?.selected_source === 'string' ? poolRes.selected_source.trim() : '';
      if (fromServer && !isFeedChannel(fromServer)) return fromServer;
      return '已选订阅来源';
    }
    return channelLabel(ch, poolChannels.find((c) => c.channel === ch)?.name);
  };
  // 严格优先顶层去重 counts.review 与 /api/v1/pool/summary，绝不将可能重叠的频道计数相加。
  const pendingCount =
    typeof poolRes?.counts?.review === 'number' && !channel && !poolSearch
      ? poolRes.counts.review
      : typeof poolSummary?.review === 'number'
        ? poolSummary.review
        : typeof poolRes?.counts?.review === 'number'
          ? poolRes.counts.review
          : poolRes?.counts && Object.keys(poolRes.counts).length
            ? (poolRes.counts.new ?? 0) + (poolRes.counts.pending ?? 0) + (poolRes.counts.upgrade_available ?? 0)
            : undefined;
  const tools = useQuery({
    queryKey: ['pool-tools', authKey, transportCfg.serverBase, authUser?.role], queryFn: listReceivingTools,
    enabled: !transport.isDemoMode() && mode === 'pool', staleTime: 0, refetchOnMount: 'always',
  });
  const choices = useQuery({
    queryKey: ['download-choices', authKey, transportCfg.serverBase], queryFn: downloadChoices,
    enabled: canOpenShelf && (isAdmin || authUser?.can_download !== false),
    staleTime: 0, refetchOnMount: 'always', gcTime: 0, retry: false,
  });
  const destinations = tools.isError ? [] : tools.data ?? [];
  const poolPluginActions = destinations.filter(a => !a.single_link);
  const total = poolRes?.total ?? 0;
  const legacy = poolRes?.legacy_sources;
  const pageCount = Math.ceil(total / pageSize);
  const pageNumber = Math.floor(offset / pageSize) + 1;
  useEffect(() => {
    if (poolRes && offset > 0 && offset >= total) setOffset(Math.max(0, pageCount - 1) * pageSize);
  }, [poolRes, offset, total, pageCount]);

  useEffect(() => {
    if (!activeChannelObj || activeChannelObj.read_only) {
      setPolicyOpen(false);
      return;
    }
    const f = activeChannelObj.auto_push_filters || {};
    setPolicyEnabled(Boolean(activeChannelObj.enabled));
    setPolicyInterval(String(activeChannelObj.poll_interval_minutes ?? 0));
    setPolicyBlocked(Array.isArray(f.blocked_keywords) ? f.blocked_keywords.join(', ') : '');
    setPolicySkipComp(Boolean(f.skip_compilations ?? true));
    setPolicyRequireLinks(Boolean(f.require_links ?? false));
    setPolicyMaxPerRun(String(f.max_per_run ?? 20));
  }, [activeChannelObj]);

  const poolItems: ReviewItem[] = poolError || bossMode ? [] : (poolRes?.items ?? []);
  const poolItemsRef = React.useRef<ReviewItem[]>(poolItems);
  poolItemsRef.current = poolItems;
  const selectable = poolItems.filter(it => !historicalDecision(it) && it.state !== 'fulfilled');
  const selectedOnPage = selectable.filter(it => selectedIds.includes(it.id)).map(it => it.id);
  const batchActive = batchMode || selectedIds.length > 0;
  const selectedBatchTool = moreBatchTools && poolPluginActions.find(
    a => `${a.plugin_id}:${a.id}` === batchActionSpec,
  );
  // Never reuse a prior external selection for a changed set of titles.
  const batchKey = selectedOnPage.join(',');
  useEffect(() => {
    setBatchActionSpec('');
    setMoreBatchTools(false);
  }, [batchKey]);
  const exitBatch = () => {
    setBatchMode(false);
    setSelectedIds([]);
    setBatchActionSpec('');
    setMoreBatchTools(false);
  };
  const changePoolView = (view: PoolView) => {
    if (poolView === view) return;
    exitBatch();
    setReviewedIds([]);
    setPoolView(view);
  };
  const pageTo = (next: number) => {
    setOffset(next);
    setReviewedIds([]); exitBatch();
    setTargetOpenId(null); setRetryConfirmId(null);
    poolTop.current?.scrollIntoView({ block: 'start' });
  };
  const pager = pageCount > 1 && (
    <div className="flex flex-wrap items-center justify-center gap-2 text-xs tabular-nums">
      <GlassCapsule size="sm" disabled={busy || offset === 0} onClick={() => pageTo(offset - pageSize)}>上一页</GlassCapsule>
      <label>第 <select value={pageNumber} aria-label="挑选列表页码" disabled={busy}
        className="rounded-lg px-2 py-1 bg-[var(--bg-raised)]" onChange={e => pageTo((Number(e.target.value) - 1) * pageSize)}>
        {Array.from({ length: pageCount }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}
      </select> / {pageCount} 页</label>
      <GlassCapsule size="sm" disabled={busy || !poolRes?.has_more} onClick={() => pageTo(offset + pageSize)}>下一页</GlassCapsule>
    </div>
  );
  const prevLocSearchRef = React.useRef(`${location.pathname}${location.search}`);
  const syncPicksUrl = (nextMode: MainMode, nextState: string, nextChannel: string) => {
    const next = new URLSearchParams();
    if (nextMode === 'radar') {
      next.set('mode', 'radar');
      if (actorId > 0) next.set('actor_id', String(actorId));
    } else if (nextMode === 'manage') {
      next.set('mode', 'manage');
    } else if (nextMode === 'tombstones') {
      next.set('mode', 'tombstones');
    } else {
      if (!isPicksRoute) next.set('mode', 'pool');
      next.set('state', nextState || 'all');
      if (nextChannel) next.set('channel', nextChannel);
      if (gapParam !== null) next.set('gaps', gapParam);
      if (age) next.set('age', age);
      if (period) next.set('release', period);
    }
    const qs = next.toString();
    prevLocSearchRef.current = `${location.pathname}${qs ? `?${qs}` : ''}`;
    setSearchParams(next, { replace: true });
  };

  // 当在同一路由下切换查询参数（如从片库点新收录/待挑选/想看或浏览器前进后退）时同步视图。
  useEffect(() => {
    const locSig = `${location.pathname}${location.search}`;
    if (prevLocSearchRef.current === locSig) return;
    prevLocSearchRef.current = locSig;
    const params = new URLSearchParams(location.search);
    const nextHasActor = Boolean(Number(params.get('actor_id') || 0));
    const nextUrlMode = params.get('mode');
    const nextUrlTab = params.get('tab');
    const nextUrlState = parsePoolStateParam(params.get('state'));
    const nextUrlChannel = params.get('channel');
    const nextMode: MainMode = nextHasActor
      ? 'radar'
      : (nextUrlMode === 'radar' || nextUrlMode === 'pool' || nextUrlMode === 'manage' || nextUrlMode === 'tombstones')
        ? nextUrlMode
        : nextUrlTab === 'manage'
          ? 'manage'
          : nextUrlTab === 'tombstones'
            ? 'tombstones'
            : nextUrlTab === 'radar'
              ? 'radar'
              : nextUrlTab === 'pool' || nextUrlTab === 'wanted'
                ? 'pool'
                : nextUrlState !== undefined
                  ? 'pool'
                  : location.pathname.startsWith('/library/picks')
                    ? 'pool'
                    : 'radar';
    setMode(nextMode);
    if (nextHasActor) {
      setActorId(Number(params.get('actor_id') || 0) || 0);
    }
    if (nextMode === 'pool') {
      const targetState = nextUrlTab === 'wanted' ? 'wanted' : (nextUrlState !== undefined ? nextUrlState : 'review');
      const targetChannel = nextUrlChannel !== null ? nextUrlChannel : '';
      const snap = authUser && navType === 'POP' ? poolViewCache.get(authKey) : undefined;
      const matchedSnap = snap && snap.facetKey === facetKey && snap.stateFilter === targetState && snap.channel === targetChannel ? snap : undefined;
      setStateFilter(targetState);
      setChannel(targetChannel);
      setOffset(matchedSnap?.offset ?? 0);
      setReviewedIds(matchedSnap?.reviewedIds ?? []);
      const focus = params.get('key')?.trim().slice(0, 96);
      setQuery(focus || matchedSnap?.query || '');
      setPoolSearch(focus || matchedSnap?.poolSearch || '');
      if (matchedSnap?.poolView) setPoolView(matchedSnap.poolView);
      pendingAnchorRef.current = matchedSnap?.anchorKey ?? '';
      exitBatch();
      setPreviewPoolAnchor(null);
    }
  }, [location.pathname, location.search, navType, authUser, authKey]);

  const changeFacet = (key: 'age' | 'release' | 'reset', value = '') => {
    const next = key === 'reset' ? new URLSearchParams({ state: 'all' }) : new URLSearchParams(searchParams);
    if (key !== 'reset') {
      if (value) next.set(key, value); else next.delete(key);
      if (poolSearch) next.set('key', poolSearch); else next.delete('key');
    }
    setFeedQuery('');
    setSearchParams(next, { replace: true });
  };

  const selectChannel = (next: string) => {
    setOffset(0);
    setChannel(next);
    setPolicyOpen(false);
    setCreatePoolOpen(false);
    setReviewedIds([]);
    exitBatch();
    syncPicksUrl('pool', stateFilter, next);
  };

  const selectStateFilter = (nextState: string) => {
    if (stateFilter === nextState) return;
    setOffset(0);
    setStateFilter(nextState);
    setReviewedIds([]);
    exitBatch();
    syncPicksUrl('pool', nextState, channel);
  };

  const toggleSelectPoolId = (id: number) =>
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const handleBatchDecide = async (decision: 'want' | 'tombstone' | 'defer') => {
    if (!selectedOnPage.length || busy || poolError) return;
    const reqId = ++batchReqRef.current;
    const reqAuthKey = authKeyRef.current;
    const revisions: Record<number, string> = {};
    for (const it of poolItems) {
      if (selectedOnPage.includes(it.id) && it.work?.revision) {
        revisions[it.id] = it.work.revision;
      }
    }
    setBatchBusy(true);
    try {
      const result = await postPoolBatchDecideV1({
        item_ids: selectedOnPage,
        decision,
        trigger_action: decision === 'want' && selectedBatchTool ? batchActionSpec : undefined,
        ...(Object.keys(revisions).length > 0 ? { revisions } : {}),
      });
      if (batchReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      selectedOnPage.forEach((id) => latestItemRevisionRef.current.delete(id));
      const failed = Number(result.failed || 0);
      const deliveryFailed = Number(result.delivery_failed || 0);
      const deliveryUnknown = Number(result.delivery_unknown || 0);
      const action = decision === 'want' ? '加入想看' : decision === 'tombstone' ? '跳过' : '设为稍后决定';
      const toolIssue = [deliveryFailed > 0 ? `${deliveryFailed} 部交付失败` : '', deliveryUnknown > 0 ? `${deliveryUnknown} 部结果不明` : ''].filter(Boolean).join('、');
      if (failed) {
        const failedIds = extractBatchFailedIds(result, selectedOnPage);
        setSelectedIds(failedIds.length > 0 ? failedIds : selectedOnPage);
        setBatchMode(true);
        pushToast(
          toolIssue
            ? `有 ${failed} 部未能${action}（已保留选中）；其余仅想看已保留（${toolIssue}）`
            : `有 ${failed} 部未能${action}，已保留失败项，请刷新核对后重试`,
          'danger',
        );
      } else {
        if (toolIssue) pushToast(`仅想看已保留：${toolIssue}，未确认交付完成`, deliveryFailed > 0 ? 'danger' : 'info');
        else if (decision === 'want' && selectedBatchTool) pushToast(`已将 ${selectedOnPage.length} 部加入想看并交给工具，待文件出现`, 'accent');
        else pushToast(`已将 ${selectedOnPage.length} 部作品${action}`, 'accent');
        exitBatch();
      }
      await refreshPoolAndRadar();
    } catch (e) {
      if (batchReqRef.current === reqId && authKeyRef.current === reqAuthKey) {
        pushToast(`批量操作失败，${radarError(e)}`, 'danger');
      }
    } finally {
      if (batchReqRef.current === reqId && authKeyRef.current === reqAuthKey) {
        setBatchBusy(false);
      }
    }
  };

  const { data: tombstones = [], refetch: refetchTombstones, isLoading: ignoredLoading, isError: ignoredError } = useQuery({
    queryKey: ['v1-pool-tombstones', authKey],
    queryFn: fetchPoolTombstones,
    enabled: !transport.isDemoMode() && mode === 'tombstones' && !bossMode,
  });

  const {
    data: radarData,
    refetch: refetchRadar,
    isError: radarFailed,
    isLoading: loadingRadar,
    isFetching: fetchingRadar,
    dataUpdatedAt: radarUpdatedAt,
  } = useQuery({
    queryKey: ['radar', 'feed', radarTab, actorId, authKey, actorName, radarTake ?? 'all'],
    queryFn: ({ signal }) => fetchRadar(radarTab, actorId, true, actorName, {
      compact: true,
      ...(radarTake !== undefined ? { take: radarTake } : {}),
      signal,
    }),
    enabled: mode === 'radar' && !bossMode,
    staleTime: 0,
    placeholderData: (prev, previous) => {
      const key = previous?.queryKey;
      return key && key[2] === radarTab && key[3] === actorId && key[4] === authKey &&
        key[5] === actorName && typeof key[6] === 'number' && radarTake !== undefined && radarTake > key[6]
        ? prev : undefined;
    },
    refetchInterval: ({ state: { data } }) => !bossMode && (startingSync || data?.syncing || data?.sync_state?.running) ? 1800 : false,
  });
  const running = Boolean(radarData?.syncing || radarData?.sync_state?.running);
  const syncing = startingSync || running;

  const swipeCandidates = selectable.filter(it => !reviewedIds.includes(it.id) &&
    (!it.state || ['pending', 'new', 'review', 'recent', 'history', 'wanted', 'upgrade_available', 'needs_review'].includes(it.state) ||
      (stateFilter === 'deferred' && it.state === 'deferred')));
  const currentSwipe = poolError ? undefined : swipeCandidates[0];
  const poolReview = usePoolReviewController({
    active: mode === 'pool' && !poolError,
    authorized: canOpenShelf,
    authKey,
    bossMode,
    demoMode: transport.isDemoMode(),
    poolView,
    pageScopeKey: `${facetKey}|${mode}|${channel}|${stateFilter}|${poolSearch}|${offset}|${poolView}`,
    items: poolItems,
    activeSwipeId: currentSwipe?.id ?? null,
    reviewSettings: poolRes?.review_settings ?? null,
    refreshingPool,
    onRefresh: () => refetchPool(),
    pushToast,
  });
  const openPoolPreview = (item: ReviewItem, trigger: HTMLElement | null) => {
    previewTriggerRef.current = trigger;
    setPreviewPoolAnchor({ id: item.id, canonicalKey: item.canonical_key });
  };
  const closePoolPreview = () => {
    setPreviewPoolAnchor(null);
    const trigger = previewTriggerRef.current;
    if (trigger && trigger.isConnected) {
      window.requestAnimationFrame(() => trigger.focus({ preventScroll: true }));
    }
  };
  const openPoolArchive = (itemId: number, hasFiles: boolean) => {
    const matched = poolItems.find(x => x.work?.item_id === itemId || x.matched_item_id === itemId);
    if (authUser && prevAuthKeyRef.current === authKey) {
      poolViewCache.set(authKey, {
        mode, facetKey, channel, stateFilter, poolSearch, query, offset, poolView, reviewedIds,
        anchorKey: matched?.canonical_key || '',
      });
    }
    navigate(hasFiles ? `/item/${itemId}?tab=files` : `/item/${itemId}`);
  };
  const previewPoolItem = previewPoolAnchor !== null && mode === 'pool' && !bossMode && !poolError
    ? (poolItems.find(x => previewPoolAnchor.canonicalKey && x.canonical_key === previewPoolAnchor.canonicalKey)
        ?? poolItems.find(x => x.id === previewPoolAnchor.id)
        ?? null)
    : null;
  useEffect(() => {
    if (previewPoolAnchor === null) return;
    if (bossMode || poolError || mode !== 'pool' || !previewPoolItem) {
      setPreviewPoolAnchor(null);
    }
  }, [bossMode, poolError, mode, previewPoolItem, previewPoolAnchor]);
  useEffect(() => {
    if (mode !== 'pool' || !pendingAnchorRef.current || poolItems.length === 0) return;
    const anchor = pendingAnchorRef.current;
    pendingAnchorRef.current = '';
    window.requestAnimationFrame(() => {
      const nodes = document.querySelectorAll<HTMLElement>('[data-canonical-key]');
      for (const el of nodes) {
        if (el.dataset.canonicalKey === anchor) {
          el.scrollIntoView({ block: 'nearest' });
          break;
        }
      }
    });
  }, [mode, poolItems]);
  useEffect(() => {
    if (!authUser) {
      poolViewCache.clear();
      return;
    }
    if (prevAuthKeyRef.current !== authKey) return;
    const prevAnchor = poolViewCache.get(authKey)?.anchorKey;
    poolViewCache.set(authKey, {
      mode, facetKey, channel, stateFilter, poolSearch, query, offset, poolView, reviewedIds,
      anchorKey: prevAnchor,
    });
  }, [authUser, authKey, mode, facetKey, channel, stateFilter, poolSearch, query, offset, poolView, reviewedIds]);
  const handleDecision = async (
    item: ReviewItem,
    decision: PoolDecision,
    previousRevision?: string,
    autoDownload?: boolean,
  ) => {
    if (decideBusyRef.current || busyRef.current || historicalDecision(item) || bossModeRef.current || transport.isDemoMode()) return;
    const reqId = ++decideReqRef.current;
    const reqAuthKey = authKeyRef.current;
    const label = item.number || item.canonical_key;
    decideBusyRef.current = true;
    setDeciding(true);
    try {
      const receipt = await postPoolDecisionV1(
        item.id,
        decision,
        previousRevision || item.work?.revision,
        decision === 'want' ? autoDownload : undefined,
      );
      if (decideReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const msg = decision === 'want'
        ? (autoDownload ? `${label} 已加入想看，待资源或网盘就绪后将自动进下载` : `${label} 已加入想看`)
        : decision === 'tombstone'
          ? `${label} 已逐出，以后订阅不再拉回`
          : decision === 'defer'
            ? `${label} 已设为稍后决定`
            : decision === 'cancel'
              ? `${label} 已取消想看（保留档案，不影响已有下载）`
              : decision === 'promote'
                ? `${label} 已认定为常规作品并移回待挑选`
                : decision === 'revert' ? `${label} 已撤销上次选择` : `${label} 已恢复待挑选`;
      const next = typeof receipt.revision === 'string' ? receipt.revision : '';
      latestItemRevisionRef.current.set(item.id, { authKey: reqAuthKey, revision: next });
      pushToast(msg, decision === 'want' ? 'accent' : 'info', next && decision !== 'revert' ? {
        label: '撤销', run: () => {
          handleUndoFromToastRef.current(item, next, reqAuthKey);
        },
      } : undefined);
      // 操作会改变服务端排序，按已审 ID 前进，避免刷新后跳过下一部。
      if (poolViewRef.current === 'swipe') setReviewedIds(prev => decision === 'revert'
        ? prev.filter(id => id !== item.id) : [...prev, item.id]);
      setSelectedIds(prev => prev.filter(id => id !== item.id));
      await refreshPoolAndRadar();
    } catch (e) {
      if (decideReqRef.current === reqId && authKeyRef.current === reqAuthKey) {
        const status = e && typeof e === 'object' ? Number((e as { status?: unknown }).status ?? 0) : 0;
        const msg = e instanceof Error ? e.message : '';
        if (decision === 'revert' && (status === 409 || status === 400 || status === 412 || /revision|变化|冲突/i.test(msg))) {
          latestItemRevisionRef.current.delete(item.id);
          pushToast(`${label} 的状态已变化，无法撤销旧选择`, 'info');
        } else {
          pushToast(`操作失败，${radarError(e)}`, 'danger');
        }
        void refreshPool();
      }
    } finally {
      if (decideReqRef.current === reqId && authKeyRef.current === reqAuthKey) {
        decideBusyRef.current = false;
        setDeciding(false);
      }
    }
  };

  const handleUndoFromToast = (item: ReviewItem, targetRevision: string, reqAuthKey: string) => {
    if (authKeyRef.current !== reqAuthKey || bossModeRef.current || transport.isDemoMode()) return;
    const label = item.number || item.canonical_key;
    if (decideBusyRef.current || busyRef.current) {
      pushToast('正在处理上一项操作，请稍后再撤销', 'info');
      return;
    }
    const tracked = latestItemRevisionRef.current.get(item.id);
    if (tracked && (tracked.authKey !== reqAuthKey || tracked.revision !== targetRevision)) {
      pushToast(`${label} 的状态已变化，无法撤销旧选择`, 'info');
      return;
    }
    const live = poolItemsRef.current.find(x => x.id === item.id);
    if (live?.work?.revision && live.work.revision !== targetRevision) {
      latestItemRevisionRef.current.set(item.id, { authKey: reqAuthKey, revision: live.work.revision });
      pushToast(`${label} 的状态已变化，无法撤销旧选择`, 'info');
      void refreshPool();
      return;
    }
    void handleDecision(item, 'revert', targetRevision);
  };
  const handleUndoFromToastRef = React.useRef(handleUndoFromToast);
  handleUndoFromToastRef.current = handleUndoFromToast;

  useEffect(() => { targetReqRef.current += 1; retryReqRef.current += 1; retryBusyRef.current = false; setTargetOpenId(null); setRetryConfirmId(null); setRetryingId(null); setQuickPick(null); setPasteOpenId(null); setPasteDraft(''); }, [facetKey, mode, channel, stateFilter, offset, poolSearch, poolView, currentSwipe?.id, authUser]);
  useEffect(() => () => { targetReqRef.current += 1; retryReqRef.current += 1; }, []);
  useEffect(() => {
    if (targetOpenId !== null && !poolItems.some(x => x.id === targetOpenId && canEditWaitTarget(x))) setTargetOpenId(null);
    if (retryConfirmId !== null && !poolItems.some(x => x.id === retryConfirmId && x.delivery?.state === 'failed' && x.delivery.can_retry)) setRetryConfirmId(null);
  }, [poolItems, targetOpenId, retryConfirmId]);

  const handleRetryDelivery = async (item: PoolItem) => {
    if (retryBusyRef.current || busy || poolError || transport.isDemoMode() || item.delivery?.state !== 'failed' || !item.delivery.can_retry) return;
    const reqId = ++retryReqRef.current;
    retryBusyRef.current = true;
    setRetryingId(item.id);
    try {
      const res = await retryPoolDelivery(item.id);
      if (retryReqRef.current === reqId) {
        setRetryConfirmId(null);
        const st = String(res?.state || '');
        pushToast(st === 'sent' ? '已重新交给工具，待文件出现' : st === 'unknown' ? '重试结果不明，请到工具核对' : st === 'failed' ? '重试交付失败，仅想看已保留' : stripRawUri(res?.message) || '已提交重试交付', st === 'sent' ? 'accent' : st === 'failed' ? 'danger' : 'info');
        await refreshPoolAndRadar();
      }
    } catch {
      if (retryReqRef.current === reqId) { pushToast('重试交付失败，请稍后重试', 'danger'); void refreshPool(); }
    } finally { if (retryReqRef.current === reqId) { retryBusyRef.current = false; setRetryingId(null); } }
  };

  const toggleTargetEditor = (item: PoolItem) => {
    if (!canEditWaitTarget(item) || transport.isDemoMode() || busy) return;
    if (targetOpenId === item.id) { setTargetOpenId(null); return; }
    setTargetOpenId(item.id);
    setTargetDraft(normalizeWaitTarget(item.wait_target));
  };

  const handleSaveTarget = async (item: PoolItem, next: WaitTarget | null, autoDownload?: boolean) => {
    if (targetBusyRef.current || busy || poolError || transport.isDemoMode() || !canEditWaitTarget(item)) return;
    if (next && !hasAnyWaitTargetRule(next)) return;
    const reqId = ++targetReqRef.current;
    const label = item.number || item.canonical_key;
    const isOwned = Boolean(item.owned) || item.state === 'owned_sufficient' || item.state === 'fulfilled';
    targetBusyRef.current = true;
    setSavingTargetId(item.id);
    try {
      const res = await setPoolTarget(item.id, next, autoDownload);
      if (targetReqRef.current === reqId) {
        setTargetOpenId(null);
        const autoSuffix = autoDownload ? '（达标后自动进下载）' : '';
        const msg = !next ? '已恢复普通想看' : res.target_met && res.target_online === false ? '已设目标（已拥有但暂离线）' : res.target_met ? '已满足目标版本' : isOwned ? `已设为只等目标版${autoSuffix}` : `已加入特定版本等待${autoSuffix}`;
        pushToast(`${label} ${msg}`, !next || (res.target_met && res.target_online === false) ? 'info' : 'accent');
      }
      await refreshPoolAndRadar();
    } catch (e) {
      if (targetReqRef.current === reqId) pushToast(`设置等待条件失败，${radarError(e)}`, 'danger');
      void refreshPool();
    } finally {
      targetBusyRef.current = false;
      setSavingTargetId(null);
    }
  };

  const canDownloadAccess = !transport.isDemoMode() && (isAdmin || authUser?.can_download !== false);
  const liveChoices = choices.isError ? undefined : choices.data;
  const defaultRouteSummary = summarizeDefaultDownloadRoute(liveChoices);
  const quickDownloadActive = canDownloadAccess && quickDownloadPref && defaultRouteSummary.ready;

  const resolveCardResources = (item: ReviewItem): PoolLink[] => {
    if (sniffedMap[item.canonical_key]?.length) return sniffedMap[item.canonical_key];
    if (item.links?.length) return item.links;
    const imported = Array.isArray(item.payload?.links) ? item.payload.links : [];
    return imported
      .filter((uri): uri is string => typeof uri === 'string' && /^(magnet:|ed2k:)/i.test(uri))
      .map(uri => ({ uri }));
  };

  const handleUndoQuickDownload = async (
    item: ReviewItem,
    task: DownloadTask,
    workRevision: string,
    reqAuthKey: string,
  ) => {
    if (authKeyRef.current !== reqAuthKey || bossModeRef.current || transport.isDemoMode()) return;
    if (decideBusyRef.current || busyRef.current) {
      pushToast('正在处理上一项操作，请稍后再撤回', 'info');
      return;
    }
    const label = item.number || item.canonical_key;
    decideBusyRef.current = true;
    setQuickBusyId(item.id);
    try {
      let taskCancelled = false;
      try {
        await changeDownload(task, 'cancel');
        taskCancelled = true;
        transfersChanged();
      } catch {
        // Task may already have been submitted or changed; keep user informed cleanly.
      }
      if (workRevision) {
        try {
          await postPoolDecisionV1(item.id, 'revert', workRevision);
          if (poolViewRef.current === 'swipe') {
            setReviewedIds(prev => prev.filter(id => id !== item.id));
          }
        } catch {
          // Best-effort revert of pool decision.
        }
      }
      pushToast(
        taskCancelled
          ? `${label} 已撤回下载并放回待挑选`
          : `${label} 下载任务状态已变化，请到下载中心核对`,
        taskCancelled ? 'info' : 'danger',
      );
      await refreshPoolAndRadar();
    } finally {
      decideBusyRef.current = false;
      setQuickBusyId(null);
    }
  };
  const handleUndoQuickDownloadRef = React.useRef(handleUndoQuickDownload);
  handleUndoQuickDownloadRef.current = handleUndoQuickDownload;

  const handlePasteCardLink = async (item: ReviewItem, rawOverride?: string) => {
    const raw = (rawOverride ?? pasteDraft).trim();
    if (!raw || pastingId !== null || busy || bossMode || transport.isDemoMode()) return;
    const ck = item.canonical_key;
    const label = item.number || ck;
    const owner = authKeyRef.current;
    setPastingId(item.id);
    try {
      const res = await pasteLinksForItem(ck, raw);
      if (owner !== authKeyRef.current) return;
      if (res.conflicting_codes?.length) {
        pushToast(`粘贴的链接属于 ${res.conflicting_codes.join('、')}，与当前 ${label} 不一致`, 'danger');
        return;
      }
      if (!res.saved) {
        pushToast('未识别到有效的磁力或电驴视频链接（需为大于 50MB 的视频源）', 'info');
        return;
      }
      const toPoolLink = (l: NonNullable<typeof res.items>[number]): PoolLink => ({
        uri: l.uri,
        kind: l.kind || l.protocol || 'magnet',
        label: l.label || l.title || l.uri,
        size_text: l.size_text || '',
        score: l.score ?? l.quality_score ?? 0,
        badges: l.badges || [],
        marks: l.marks || [],
        version_key: l.version_key,
        version_label: l.version_label,
      });
      const allLinks = (res.all_items || res.items || [])
        .filter(l => /^(magnet:\?|ed2k:\/\/)/i.test(l.uri))
        .map(toPoolLink);
      const pastedLinks = (res.items || [])
        .filter(l => /^(magnet:\?|ed2k:\/\/)/i.test(l.uri))
        .map(toPoolLink);
      if (allLinks.length) {
        setSniffedMap(prev => ({ ...prev, [ck]: allLinks }));
        setSniffedEmptyKeys(prev => ({ ...prev, [ck]: false }));
      }
      setPasteOpenId(null);
      setPasteDraft('');
      setPastingId(null);
      const alreadyDelivered = Boolean(item.delivery && item.delivery.state !== 'failed');
      const topPasted = pastedLinks[0] || allLinks[0];
      if (topPasted && quickDownloadActive && !alreadyDelivered && item.state !== 'fulfilled') {
        await handleQuickWant(item, topPasted);
        return;
      }
      pushToast(`已为 ${label} 绑定粘贴的资源链接，可在下方点选下载`, 'accent');
      void refreshPool();
    } catch (e) {
      if (owner === authKeyRef.current) {
        pushToast(`粘贴链接失败，${radarError(e)}`, 'danger');
      }
    } finally {
      setPastingId(prev => (prev === item.id ? null : prev));
    }
  };

  const handleCardSniff = async (item: ReviewItem) => {
    if (!authUser || bossMode || sniffing || transport.isDemoMode()) return;
    const seq = ++sniffSequence.current;
    const owner = authKeyRef.current;
    const ck = item.canonical_key;
    const label = item.number || ck;
    setSniffing(ck);
    try {
      const res = await sniffPoolItem(item.id);
      if (seq !== sniffSequence.current || owner !== authKeyRef.current) return;
      const failed = (res.failed_sources ?? []).filter(s => ['javdb', 'javbus', 'sukebei', 'bt4g'].includes(s));
      setSniffIssues(prev => ({ ...prev, [ck]: failed }));
      if (res.skipped_unreleased || res.resource_state === 'upcoming') {
        setSniffedMap(prev => ({ ...prev, [ck]: [] }));
        pushToast(`${label} 尚未发售，暂不搜源`, 'info');
        return;
      }
      const links: PoolLink[] = (res.items || [])
        .filter(l => /^(magnet:\?|ed2k:\/\/)/i.test(l.uri))
        .map(l => ({
          uri: l.uri,
          kind: l.kind || l.protocol || 'magnet',
          label: l.label || l.title || l.uri,
          size_text: l.size_text || '',
          score: l.score ?? l.quality_score ?? 0,
          badges: l.badges || [],
          marks: l.marks || [],
          version_key: l.version_key,
          version_label: l.version_label,
        }));
      setSniffedMap(prev => ({ ...prev, [ck]: links }));
      setSniffedEmptyKeys(prev => ({ ...prev, [ck]: links.length === 0 }));
      const crackedCnt = res.cracked_resource_count ?? links.filter(l => linkEditionTier(l) >= 1).length;
      if (links.length === 0) {
        pushToast(`已全网嗅探 ${label}，暂未发现可用源`, 'info');
      } else if (effectiveMinEdition(item, preferEdition) && crackedCnt === 0) {
        pushToast(`${label} 搜到 ${links.length} 条普通源，暂无破解版，可点「等破解源」`, 'info');
      } else {
        pushToast(
          `为 ${label} 搜到 ${links.length} 条资源${crackedCnt > 0 ? `（含 ${crackedCnt} 条破解）` : ''}`,
          'accent',
        );
      }
      void refreshPool();
    } catch (e) {
      if (seq === sniffSequence.current && owner === authKeyRef.current) {
        pushToast(`搜源失败，${radarError(e)}`, 'danger');
      }
    } finally {
      if (seq === sniffSequence.current) setSniffing('');
    }
  };

  const handleRecheckWanted = async () => {
    if (recheckingWanted || busy || transport.isDemoMode() || bossMode) return;
    setRecheckingWanted(true);
    try {
      const res = await recheckWantedPool(6);
      const parts = [
        `已复查 ${res.checked} 部缺源想看`,
        res.newly_matched > 0 ? `新发现匹配源 ${res.newly_matched} 部` : '暂未发现新匹配源',
        res.skipped_cooldown > 0 ? `${res.skipped_cooldown} 部近期已查跳过` : '',
      ].filter(Boolean);
      pushToast(parts.join('，'), res.newly_matched > 0 ? 'accent' : 'info');
      await refreshPoolAndRadar();
    } catch (e) {
      pushToast(`复查想看失败，${radarError(e)}`, 'danger');
    } finally {
      setRecheckingWanted(false);
    }
  };

  const handleDispatchReadyWanted = async (scope: 'page' | 'all', itemIds?: number[]) => {
    if (dispatchingReadyWanted || busy || transport.isDemoMode() || bossMode) return;
    if (scope === 'page' && (!itemIds || itemIds.length === 0)) return;
    const services = liveChoices?.services ?? [];
    const effectiveProvider = batchDispatchProvider.trim();
    if (!effectiveProvider && !defaultRouteSummary.ready && services.length > 1) {
      pushToast('请先在左侧选择要发往的目标云盘，或点击「设置默认去向」为磁力/ED2K 指定默认云盘', 'info');
      return;
    }
    setDispatchingReadyWanted(scope);
    try {
      const res = await dispatchReadyWantedPool({
        ...(scope === 'page' ? { itemIds, limit: Math.max(50, itemIds?.length ?? 50) } : { limit: 500 }),
        ...(effectiveProvider ? { provider: effectiveProvider } : {}),
      });
      transfersChanged();
      const scopeLabel = scope === 'all' ? '全部想看页' : '当前页';
      const skipLabels: Record<string, string> = {
        no_route: '未指定目标云盘/默认去向',
        already_queued: '已在下载队列',
        wait_target_unmet: '暂未达到所选版本条件',
        no_links: '暂无可用链接',
        preview_blocked: res.preview_note ? `云盘目录/状态受限：${res.preview_note}` : '云盘未就绪或目录未配置',
        restricted: '受限模式不支持批量派发',
      };
      const reasonEntries = Object.entries(res.skip_reasons ?? {}).filter(([, cnt]) => cnt > 0);
      const skipDetail = reasonEntries.length > 0
        ? reasonEntries.map(([k, cnt]) => `${skipLabels[k] || k} ${cnt} 部`).join('、')
        : '已在队列或暂不满足条件';
      const parts = [
        res.dispatched > 0 ? `${scopeLabel}已新入队 ${res.dispatched} 部发往云盘` : '',
        res.skipped > 0 ? `跳过 ${res.skipped} 部（${skipDetail}）` : '',
        res.failed > 0 ? `${res.failed} 部提交失败` : '',
        res.has_more ? '仍有剩余影片待发，可再次点击继续' : '',
      ].filter(Boolean);
      const summary = parts.length > 0
        ? (res.dispatched > 0 ? parts.join('，') : `${scopeLabel}未新入队，${parts.join('，')}`)
        : (res.message || `${scopeLabel}暂无可立即发往云盘的想看项`);
      pushToast(summary, res.dispatched > 0 ? 'accent' : res.failed > 0 ? 'danger' : 'info');
      await refreshPoolAndRadar();
    } catch (e) {
      pushToast(`批量发往云盘失败，${radarError(e)}`, 'danger');
    } finally {
      setDispatchingReadyWanted('');
    }
  };

  const handleSyncIntakeFeed = async (feed: PoolIntakeFeed) => {
    const sync = feed.sync;
    if (!sync?.can_sync || syncingFeedKey || checkingFeedStatus || transport.isDemoMode() || bossMode) return;
    const reqId = ++feedSyncReqRef.current;
    const reqAuthKey = authKeyRef.current;
    setSyncingFeedKey(feed.key);
    try {
      const res = await syncPoolIntakeFeed(
        sync.kind === 'plugin_job'
          ? { job_id: sync.job_id, run_now: true }
          : { actor_name: sync.actor_name, run_now: true },
      );
      if (feedSyncReqRef.current !== reqId || authKeyRef.current !== reqAuthKey || bossModeRef.current) return;
      const toast = formatSyncResultToast(feed.label, res);
      pushToast(toast.message, toast.tone);
      await refreshPoolAndRadar();
    } catch (e) {
      if (feedSyncReqRef.current === reqId && authKeyRef.current === reqAuthKey && !bossModeRef.current) {
        pushToast(`同步「${feed.label}」失败，${radarError(e)}`, 'danger');
      }
    } finally {
      if (feedSyncReqRef.current === reqId) {
        setSyncingFeedKey('');
      }
    }
  };

  const handleCheckIntakeStatus = async () => {
    if (checkingFeedStatus || syncingFeedKey || transport.isDemoMode() || bossMode) return;
    const reqId = ++feedCheckReqRef.current;
    const reqAuthKey = authKeyRef.current;
    setCheckingFeedStatus(true);
    try {
      const result = await refetchPoolIntake();
      if (feedCheckReqRef.current !== reqId || authKeyRef.current !== reqAuthKey || bossModeRef.current) return;
      if (result.isError) {
        pushToast('未能核对最新来源状态，请稍后再试', 'danger');
      } else {
        pushToast('已核对最新来源状态', 'info');
      }
    } finally {
      if (feedCheckReqRef.current === reqId) {
        setCheckingFeedStatus(false);
      }
    }
  };

  const handleToggleFeedSchedule = async (feed: PoolIntakeFeed) => {
    const sync = feed.sync;
    if (!sync?.can_configure || !sync.job_id || syncingFeedKey || checkingFeedStatus || transport.isDemoMode() || bossMode) return;
    const reqId = ++feedSyncReqRef.current;
    const reqAuthKey = authKeyRef.current;
    const nextMode: 'immediate' | 'night_only' = sync.schedule_mode === 'immediate' ? 'night_only' : 'immediate';
    const nextSla = nextMode === 'immediate' ? 60 : 360;
    setSyncingFeedKey(feed.key);
    try {
      await syncPoolIntakeFeed({
        job_id: sync.job_id,
        schedule_mode: nextMode,
        sla_minutes: nextSla,
        run_now: false,
      });
      if (feedSyncReqRef.current !== reqId || authKeyRef.current !== reqAuthKey || bossModeRef.current) return;
      pushToast(
        nextMode === 'immediate'
          ? `「${feed.label}」已切换为每小时全天自动同步`
          : `「${feed.label}」已切换为仅夜间自动同步`,
        'accent',
      );
      await refreshPool();
    } catch (e) {
      if (feedSyncReqRef.current === reqId && authKeyRef.current === reqAuthKey && !bossModeRef.current) {
        pushToast(`切换同步周期失败，${radarError(e)}`, 'danger');
      }
    } finally {
      if (feedSyncReqRef.current === reqId) {
        setSyncingFeedKey('');
      }
    }
  };

  const handleQuickWant = async (item: ReviewItem, explicitLink?: PoolLink) => {
    if (decideBusyRef.current || busyRef.current || historicalDecision(item) || bossModeRef.current || transport.isDemoMode()) return;
    const targetEdition = explicitLink ? '' : effectiveMinEdition(item, preferEdition);
    const alreadyDelivered = Boolean(item.delivery && item.delivery.state !== 'failed');
    const cardInfo = resolveCardResourceInfo(
      item,
      resolveCardResources(item),
      targetEdition,
      Boolean(sniffedEmptyKeys[item.canonical_key]),
    );
    const label = item.number || item.canonical_key;
    // 用户开启了「点要自动进下载」但因暂缺源/未发售/网盘临时不可用而回退到想看时，保留 auto_download 意图
    const preserveAutoDownload = Boolean(quickDownloadPref && canDownloadAccess);

    // 仅标想看模式（或网盘暂未就绪时自动回退想看并保留自动下载意图）：若开了「只要破解版」，同时写入版本等待条件
    if (!quickDownloadActive || alreadyDelivered || item.state === 'fulfilled') {
      setQuickPick(null);
      if (!quickDownloadActive && targetEdition && !item.wait_target?.min_edition && canEditWaitTarget(item)) {
        await handleSaveTarget(item, { ...normalizeWaitTarget(item.wait_target), min_edition: targetEdition }, preserveAutoDownload);
        return;
      }
      await handleDecision(item, 'want', undefined, !alreadyDelivered && item.state !== 'fulfilled' ? preserveAutoDownload : undefined);
      return;
    }

    // 明确「仅有普通源、缺目标版本」：不误下普通版，一键设为等破解源并保留自动下载意图
    if (!explicitLink && cardInfo.state === 'edition_missing' && targetEdition) {
      setQuickPick(null);
      await handleSaveTarget(item, { ...normalizeWaitTarget(item.wait_target), min_edition: targetEdition }, true);
      return;
    }

    // 未发售 / 已嗅探无源：直接进盯源（若偏好破解版则写入 min_edition），并保留自动下载意图
    if (!explicitLink && (cardInfo.state === 'upcoming' || cardInfo.state === 'searched_empty')) {
      setQuickPick(null);
      if (targetEdition && canEditWaitTarget(item)) {
        await handleSaveTarget(item, { ...normalizeWaitTarget(item.wait_target), min_edition: targetEdition }, true);
        return;
      }
      await handleDecision(item, 'want', undefined, true);
      return;
    }

    const reqId = ++decideReqRef.current;
    const reqAuthKey = authKeyRef.current;
    decideBusyRef.current = true;
    setQuickBusyId(item.id);
    if (explicitLink) setQuickPick(null);
    try {
      let links = explicitLink ? [explicitLink] : resolveCardResources(item);
      if (!links.length && item.work?.resource_count) {
        const resData = await transport.request<{ canonical_key: string; items: PoolLink[] }>(
          `/api/v1/pool/items/${item.id}/resources`,
          { method: 'POST', body: '{}' },
        );
        if (decideReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
        links = (resData.items || []).filter(link => /^(magnet:\?|ed2k:\/\/)/i.test(link.uri));
        if (links.length) {
          setSniffedMap(prev => ({ ...prev, [item.canonical_key]: links }));
        }
      } else if (!links.length && !explicitLink && cardInfo.state === 'unsearched') {
        // 从未嗅探过：先现场全网嗅探，再按真实结果决定下载还是盯源
        const sniffRes = await sniffPoolItem(item.id);
        if (decideReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
        links = (sniffRes.items || [])
          .filter(l => /^(magnet:\?|ed2k:\/\/)/i.test(l.uri))
          .map(l => ({
            uri: l.uri,
            kind: l.kind || l.protocol || 'magnet',
            label: l.label || l.title || l.uri,
            size_text: l.size_text || '',
            score: l.score ?? l.quality_score ?? 0,
            badges: l.badges || [],
            marks: l.marks || [],
            version_key: l.version_key,
            version_label: l.version_label,
          }));
        setSniffedMap(prev => ({ ...prev, [item.canonical_key]: links }));
        setSniffedEmptyKeys(prev => ({ ...prev, [item.canonical_key]: links.length === 0 }));
      }

      if (!links.length) {
        decideBusyRef.current = false;
        setQuickBusyId(null);
        if (targetEdition && canEditWaitTarget(item)) {
          await setPoolTarget(item.id, { ...normalizeWaitTarget(item.wait_target), min_edition: targetEdition }, true);
          pushToast(`${label} 已全网嗅探，暂未发现源，已加入「等${EDITION_LABELS[targetEdition]}」（有源后自动进下载）`, 'info');
          await refreshPoolAndRadar();
        } else {
          await postPoolDecisionV1(item.id, 'want', item.work?.revision, true);
          pushToast(`${label} 已全网搜索，暂未发现可用片源，已加入想看清单（有源后自动找源）`, 'info');
          await refreshPoolAndRadar();
        }
        return;
      }

      const candidateLinks = targetEdition ? links.filter(l => linkMatchesEdition(l, targetEdition)) : links;
      if (targetEdition && !candidateLinks.length) {
        setSniffedMap(prev => ({ ...prev, [item.canonical_key]: links }));
        await setPoolTarget(item.id, { ...normalizeWaitTarget(item.wait_target), min_edition: targetEdition }, true);
        pushToast(
          `${label} 仅有 ${links.length} 条普通源，暂无${EDITION_LABELS[targetEdition]}；已加入「等${EDITION_LABELS[targetEdition]}」（达标后自动进下载）`,
          'accent',
        );
        await refreshPoolAndRadar();
        return;
      }

      if (!explicitLink) {
        const distinctVersions = groupDistinctRoutableVersions(candidateLinks, liveChoices);
        if (distinctVersions.length > 1) {
          setQuickPick({ itemId: item.id, options: distinctVersions });
          return;
        }
      }

      const picked = explicitLink ?? pickBestRoutableLink(candidateLinks, liveChoices);
      const route = picked ? resolveDefaultDownloadRoute(liveChoices, picked.uri) : null;
      if (!picked || !route) {
        setSniffedMap(prev => ({ ...prev, [item.canonical_key]: links }));
        pushToast(`${label} 的链接协议尚未配置默认下载服务，已展开链接供选择`, 'info');
        return;
      }

      const pvRes = await previewDownloads([{
        item_id: item.id,
        selected_uri: picked.uri,
        provider: route.provider,
        use_route: route.useRoute,
        selection_revision: route.selectionRevision,
      }]);
      if (decideReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const pv = Array.isArray(pvRes.items) ? pvRes.items[0] : undefined;
      if (!pv) {
        pushToast(`${label} 未能生成下载计划，请重试`, 'danger');
        return;
      }
      if (!pv.can_confirm) {
        setSniffedMap(prev => ({ ...prev, [item.canonical_key]: links }));
        if (pv.existing) {
          pushToast(`${label}：${pv.note || '片库或下载中心已有记录'}`, 'info', {
            label: '查看下载中心',
            run: () => navigate('/downloads'),
          });
          await refreshPoolAndRadar();
        } else {
          const needSetup = pv.service_state === 'waiting_login' || pv.service_state === 'waiting_destination';
          pushToast(
            `${label} 暂未能直接入队：${pv.note || '请检查下载服务或目录设置'}`,
            'info',
            needSetup ? { label: '去设置', run: () => navigate('/downloads?settings=1') } : undefined,
          );
        }
        return;
      }

      const selected = await selectDownload(
        item.id,
        picked.uri,
        route.provider,
        route.useRoute,
        route.selectionRevision,
        pv.revision,
        pv.folder_key || '',
      );
      if (decideReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      setQuickPick(null);
      transfersChanged();

      if (poolViewRef.current === 'swipe') {
        setReviewedIds(prev => [...prev, item.id]);
      }
      setSelectedIds(prev => prev.filter(id => id !== item.id));

      const verTag = inferLinkVersion(picked).label;
      const verSuffix = verTag && verTag !== '普通版' ? `（${verTag}）` : '';
      const destText = [pv.service || route.serviceName, pv.folder || route.folderName].filter(Boolean).join(' · ');
      const task = selected.task;
      const canUndoNow = Boolean(selected.created && task.actions?.includes('cancel'));
      if (!selected.created) {
        pushToast(`${label}${verSuffix} 在下载中心已有记录，保留原排位`, 'info', {
          label: '查看队列',
          run: () => navigate('/downloads'),
        });
      } else {
        pushToast(
          `${label}${verSuffix} 已加入下载${destText ? `（${destText}）` : ''}，1 分钟内可撤回`,
          'accent',
          canUndoNow
            ? {
                label: '撤回',
                run: () => {
                  void handleUndoQuickDownloadRef.current(item, task, selected.work_revision || '', reqAuthKey);
                },
              }
            : { label: '查看队列', run: () => navigate('/downloads') },
        );
      }
      await refreshPoolAndRadar();
    } catch (e) {
      if (decideReqRef.current === reqId && authKeyRef.current === reqAuthKey) {
        void choices.refetch();
        pushToast(`${label} 加入下载失败，${radarError(e)}`, 'danger');
        void refreshPool();
      }
    } finally {
      if (decideReqRef.current === reqId && authKeyRef.current === reqAuthKey) {
        decideBusyRef.current = false;
        setQuickBusyId(null);
      }
    }
  };

  const handleBatchQuickWant = async () => {
    if (!selectedOnPage.length || busy || poolError) return;
    if (!quickDownloadActive || selectedBatchTool) {
      await handleBatchDecide('want');
      return;
    }
    const reqId = ++batchReqRef.current;
    const reqAuthKey = authKeyRef.current;
    const targets = poolItems.filter(it => selectedOnPage.includes(it.id));
    setBatchBusy(true);
    let queued = 0;
    let wantedOnly = 0;
    let existingCnt = 0;
    const failedIds: number[] = [];
    try {
      for (const item of targets) {
        if (batchReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
        try {
          let links = resolveCardResources(item);
          if (!links.length && item.work?.resource_count) {
            const resData = await transport.request<{ canonical_key: string; items: PoolLink[] }>(
              `/api/v1/pool/items/${item.id}/resources`,
              { method: 'POST', body: '{}' },
            );
            links = (resData.items || []).filter(link => /^(magnet:\?|ed2k:\/\/)/i.test(link.uri));
          }
          const targetEdition = effectiveMinEdition(item, preferEdition);
          const candidateLinks = targetEdition ? links.filter(l => linkMatchesEdition(l, targetEdition)) : links;
          const picked = pickBestRoutableLink(candidateLinks, liveChoices);
          const route = picked ? resolveDefaultDownloadRoute(liveChoices, picked.uri) : null;
          if (!picked || !route) {
            if (targetEdition && canEditWaitTarget(item)) {
              await setPoolTarget(item.id, { ...normalizeWaitTarget(item.wait_target), min_edition: targetEdition });
            } else {
              await postPoolDecisionV1(item.id, 'want', item.work?.revision);
            }
            wantedOnly += 1;
            continue;
          }
          const pvRes = await previewDownloads([{
            item_id: item.id,
            selected_uri: picked.uri,
            provider: route.provider,
            use_route: route.useRoute,
            selection_revision: route.selectionRevision,
          }]);
          const pv = Array.isArray(pvRes.items) ? pvRes.items[0] : undefined;
          if (pv?.can_confirm) {
            const sel = await selectDownload(
              item.id,
              picked.uri,
              route.provider,
              route.useRoute,
              route.selectionRevision,
              pv.revision,
              pv.folder_key || '',
            );
            if (sel.created) queued += 1;
            else existingCnt += 1;
          } else if (pv?.existing) {
            existingCnt += 1;
          } else {
            await postPoolDecisionV1(item.id, 'want', item.work?.revision);
            wantedOnly += 1;
          }
        } catch {
          failedIds.push(item.id);
        }
      }
      if (batchReqRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      if (queued > 0) transfersChanged();
      const parts = [
        queued > 0 ? `已加入下载 ${queued} 部` : '',
        wantedOnly > 0 ? `仅加入想看 ${wantedOnly} 部` : '',
        existingCnt > 0 ? `已有记录 ${existingCnt} 部` : '',
        failedIds.length > 0 ? `失败 ${failedIds.length} 部` : '',
      ].filter(Boolean);
      pushToast(parts.join('，') || '批量处理完成', failedIds.length > 0 ? 'danger' : 'accent', queued > 0 ? {
        label: '查看队列',
        run: () => navigate('/downloads'),
      } : undefined);
      if (failedIds.length > 0) {
        setSelectedIds(failedIds);
        setBatchMode(true);
      } else {
        exitBatch();
      }
      await refreshPoolAndRadar();
    } finally {
      if (batchReqRef.current === reqId && authKeyRef.current === reqAuthKey) {
        setBatchBusy(false);
      }
    }
  };

  useEffect(() => {
    if (mode !== 'pool' || poolView !== 'swipe' || !currentSwipe || busy || drawer || moreOpen || cluesOpen || createPoolOpen || policyOpen || targetOpenId !== null || previewPoolAnchor !== null || poolReview.confirmEnableOpen || poolReview.confirmItemId !== null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.repeat || e.isComposing || e.ctrlKey || e.altKey || e.metaKey || e.defaultPrevented) return;
      if (document.querySelector('dialog[data-review-page][open]')) return;
      if (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest('input, textarea, select, [role="dialog"]'))) return;
      if (quickPick?.itemId === currentSwipe.id) {
        if (e.key === 'Escape') {
          e.preventDefault();
          setQuickPick(null);
          return;
        }
        if (/^[1-9]$/.test(e.key)) {
          const pickedOpt = quickPick.options[Number(e.key) - 1];
          if (pickedOpt) {
            e.preventDefault();
            void handleQuickWant(currentSwipe, pickedOpt.link);
            return;
          }
        }
      }
      const key = e.key.toLowerCase();
      if (key !== 'y' && key !== 's' && key !== 'n') return;
      e.preventDefault();
      if (key === 'y') void handleQuickWant(currentSwipe);
      else void handleDecision(currentSwipe, key === 's' ? 'defer' : 'tombstone');
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mode, poolView, currentSwipe, busy, drawer, moreOpen, cluesOpen, createPoolOpen, policyOpen, targetOpenId, previewPoolAnchor, poolReview.confirmEnableOpen, poolReview.confirmItemId, quickDownloadActive, quickPick]);

  const openResources = async (item: ReviewItem) => {
    if (!authUser || bossMode || sniffing || transport.isDemoMode()) return;
    const seq = ++sniffSequence.current;
    const owner = authKeyRef.current;
    const key = item.canonical_key;
    setSniffing(key);
    try {
      const data = await transport.request<{ canonical_key: string; items: PoolLink[] }>(
        `/api/v1/pool/items/${item.id}/resources`, { method: 'POST', body: '{}' },
      );
      if (seq !== sniffSequence.current || owner !== authKeyRef.current || data.canonical_key !== key) return;
      const found = data.items.filter(link => /^(magnet:\?|ed2k:\/\/)/i.test(link.uri));
      if (!found.length) pushToast('原来的资源已变化，请刷新作品。', 'info');
      setSniffedMap(prev => ({ ...prev, [key]: found }));
    } catch {
      if (seq === sniffSequence.current && owner === authKeyRef.current) {
        pushToast('暂时无法查看这部的资源，刷新后可再试。', 'danger');
      }
    } finally {
      if (seq === sniffSequence.current) setSniffing('');
    }
  };

  useEffect(() => {
    if (!bossMode) return;
    sniffSequence.current += 1;
    feedSyncReqRef.current += 1;
    feedCheckReqRef.current += 1;
    setSniffedMap({});
    setSniffing('');
    setSyncingFeedKey('');
    setCheckingFeedStatus(false);
    setPreview(null);
    setDrawer(null);
    setRadarMenuOpen(false);
    setMoreOpen(false);
    setCluesOpen(false);
    setFiltersOpen(false);
    setCreatePoolOpen(false);
    setPolicyOpen(false);
    setQuickPick(null);
    setTargetOpenId(null);
  }, [bossMode]);

  const handleSniff = async (ck: string, source?: SniffSource) => {
    const seq = ++sniffSequence.current;
    setSniffing(ck);
    try {
      const res = await sniffLinksForItem(ck, true, source);
      if (seq !== sniffSequence.current) return;
      const failed = (res.failed_sources ?? []).filter(s => ['javdb', 'javbus', 'sukebei', 'bt4g'].includes(s));
      setSniffIssues(prev => ({ ...prev, [ck]: source && !res.skipped_unreleased
        ? [...(prev[ck] || []).filter(s => s !== source), ...failed] : failed }));
      if (res.skipped_unreleased) {
        setSniffedMap((prev) => ({ ...prev, [ck]: [] }));
        pushToast(`${ck} 尚未到发售日期，暂不查找资源链接`, 'info');
        return;
      }
      const raw = res.links || res.items || res.top_resources || [];
      const links = raw.slice(0, 6).map((l) => ({
        uri: l.uri,
        kind: l.kind || l.protocol || 'magnet',
        label: l.label || l.title || l.uri,
        size_text: l.size_text || '',
        score: l.score ?? l.quality_score ?? 0,
        badges: l.badges || [],
      }));
      setSniffedMap((prev) => ({ ...prev, [ck]: links }));
      if (failed.length) {
        pushToast(links.length ? `${links.length} 条链接可用，有 ${failed.length} 家没查完` : '部分来源未查完，可以单独补查', 'info');
      } else if (source) {
        pushToast('已补查此来源', 'accent');
      } else if (links.length === 0) {
        pushToast(`${ck} 暂未找到可用磁力/ED2K 链接`, 'info');
      } else {
        pushToast(`为 ${ck} 找到 ${links.length} 条可用链接`, 'accent');
      }
    } catch (e) {
      if (seq !== sniffSequence.current) return;
      pushToast(`查找链接失败，${radarError(e)}`, 'danger');
    } finally {
      if (seq === sniffSequence.current) setSniffing('');
    }
  };

  const sniffNotice = (ck: string) => {
    const issues = sniffIssues[ck];
    if (!issues?.length) return null;
    return <div className="flex flex-wrap gap-1.5 items-center text-xs text-[var(--gold)]" role="status">
      <span>未查完</span>
      {issues.map(s => <button key={s} type="button" disabled={!!sniffing || transport.isDemoMode()}
        className="rounded-full border border-[var(--stroke)] min-h-8 px-2 hover:bg-[var(--soft)] disabled:opacity-50"
        onClick={e => { e.stopPropagation(); void handleSniff(ck, s); }}>
        {sniffing === ck ? '查询中' : '补查'} {{ javdb: 'JavDB', javbus: 'JavBus', sukebei: 'Sukebei', bt4g: 'BT4G' }[s]}
      </button>)}
      <SiteRepairLink group="资源嗅探" site={issues.length === 1 ? issues[0] : undefined}/>
    </div>;
  };

  const copy = async (value: string, message = `已复制 ${value}`) => {
    const ok = await copyToClipboard(value);
    if (ok) {
      pushToast(message, 'accent');
    } else {
      const { showManualCopyDialog } = await import('@/components/ui/ConfirmDialog');
      await showManualCopyDialog(value);
    }
  };

  const copyAllLinks = (links: Array<{ uri: string }>) => {
    const text = links.map(l => l.uri).filter(Boolean).join('\n');
    if (text) void copy(text, `已批量复制 ${links.length} 条磁力/ED2K 链接`);
  };

  const qc = useQueryClient();
  const [kind, setKind] = useState<CreatableRadarKind>('actor');
  const [target, setTarget] = useState('');
  const [policy, setPolicy] = useState<RadarSubscription['mode']>('new_only');
  const [post, setPost] = useState('');
  const [saving, setSaving] = useState(false);
  const { data: subscriptions = [], isError: subscriptionError, refetch: reloadSubscriptions } = useQuery({
    queryKey: ['radar', 'subscriptions', authKey],
    queryFn: fetchRadarSubscriptions,
    enabled: mode === 'radar' && !transport.isDemoMode() && !bossMode,
    staleTime: 0,
  });

  const refreshPool = () => Promise.all(['v1-pool-items', 'v1-pool-channels', 'v1-pool-tombstones', 'v1-pool-summary', 'v1-pool-intake', 'discovery-updates'].map(key =>
    qc.invalidateQueries({ queryKey: [key] })));
  const refreshPoolAndRadar = () => Promise.all([
    refreshPool(),
    qc.invalidateQueries({ queryKey: ['radar', 'feed'] }),
    qc.invalidateQueries({ queryKey: ['work-intent'] }),
  ]);
  const restore = useMutation({
    mutationFn: restoreTombstone,
    onSuccess: async (_, key) => {
      pushToast(`已恢复 ${key}`, 'accent');
      await refreshPoolAndRadar();
    },
    onError: err => pushToast(`恢复失败，${radarError(err)}`, 'danger'),
  });
  const ignoredQuery = ignoredSearch.trim().toLowerCase();
  const ignoredItems = tombstones.filter(t =>
    [t.number, t.canonical_key].some(value => String(value || '').toLowerCase().includes(ignoredQuery)));

  const refreshRadar = () => Promise.all(['radar', 'actor', 'discovery-updates'].map(key =>
    qc.invalidateQueries({ queryKey: [key] })));

  // 同步结束后统一刷新订阅、雷达与待审池；结合时间戳与非请求中态，避免切换 tab/演员时串态误触发。
  const syncReqIdRef = React.useRef(0);
  const syncActiveRef = React.useRef(false);
  const syncStartedAtRef = React.useRef(0);
  useEffect(() => {
    const prevKey = prevAuthKeyRef.current;
    prevAuthKeyRef.current = authKey;
    sniffSequence.current += 1;
    saveReqIdRef.current += 1;
    decideReqRef.current += 1;
    decideBusyRef.current = false;
    latestItemRevisionRef.current.clear();
    batchReqRef.current += 1;
    syncReqIdRef.current += 1;
    feedSyncReqRef.current += 1;
    feedCheckReqRef.current += 1;
    syncActiveRef.current = false;
    syncStartedAtRef.current = 0;
    setSniffedMap({});
    setSniffIssues({});
    setSniffing('');
    setPasteOpenId(null);
    setPasteDraft('');
    setPastingId(null);
    setSyncingFeedKey('');
    setCheckingFeedStatus(false);
    setJustSaved(null);
    setDrawer(null);
    setTarget('');
    setPost('');
    setSaving(false);
    setDeciding(false);
    setBatchBusy(false);
    setStartingSync(false);
    setSyncLabel('');
    setBatchNames([]); setSyncTargetActorId(null);
    setPreview(null);
    setPreviewPoolAnchor(null);
    setFailedAvatars(new Set());
    setFailedStills(new Set());
    previewTriggerRef.current = null;
    pendingAnchorRef.current = '';
    if (prevKey !== authKey) {
      poolViewCache.delete(prevKey);
      setFeedLabels({});
      qc.removeQueries({ queryKey: ['v1-pool-items', prevKey] });
      qc.removeQueries({ queryKey: ['v1-pool-channels', prevKey] });
      qc.removeQueries({ queryKey: ['v1-pool-tombstones', prevKey] });
      qc.removeQueries({ queryKey: ['v1-pool-summary', prevKey] });
      qc.removeQueries({ queryKey: ['v1-pool-intake', prevKey] });
    }
    if (prevKey !== 'anon' && prevKey !== authKey) {
      setActorId(0);
      setRadarTab('all');
      setOffset(0);
      setQuery('');
      setPoolSearch('');
      setChannel('');
      setStateFilter('review');
      setReviewedIds([]);
      setSelectedIds([]);
      setBatchMode(false);
      setBatchActionSpec('');
      setMoreBatchTools(false);
      setMoreOpen(false);
      setRadarMenuOpen(false);
    }
    return () => {
      sniffSequence.current += 1;
      saveReqIdRef.current += 1;
      decideReqRef.current += 1;
      batchReqRef.current += 1;
      syncReqIdRef.current += 1;
      feedSyncReqRef.current += 1;
      feedCheckReqRef.current += 1;
    };
  }, [authKey]);

  // 窄屏横向筛选条：切页、返回定位或计数徽标到位后确保当前选中 role="tab" 可见（仅调横向容器，不触碰页面纵向滚动）。
  useEffect(() => {
    if (mode !== 'pool') return;
    const tabEl = poolTabRefs.current[stateFilter || 'all'];
    const barEl = tabEl?.parentElement;
    if (!tabEl || !barEl || barEl.scrollWidth <= barEl.clientWidth) return;
    const barRect = barEl.getBoundingClientRect();
    const tabRect = tabEl.getBoundingClientRect();
    if (tabRect.width <= 0 || barRect.width <= 0) return;
    if (tabRect.left < barRect.left + 4) {
      barEl.scrollLeft = Math.max(0, barEl.scrollLeft + (tabRect.left - barRect.left - 6));
    } else if (tabRect.right > barRect.right - 4) {
      barEl.scrollLeft = Math.min(
        barEl.scrollWidth - barEl.clientWidth,
        barEl.scrollLeft + (tabRect.right - barRect.right + 6),
      );
    }
  }, [mode, stateFilter, channel, poolRes?.counts, poolSummary]);
  useEffect(() => {
    if (!radarData) return;
    if (running) {
      syncActiveRef.current = true;
      if (!syncStartedAtRef.current) syncStartedAtRef.current = radarUpdatedAt || Date.now();
      return;
    }
    if (syncActiveRef.current && !fetchingRadar && radarUpdatedAt >= syncStartedAtRef.current) {
      syncActiveRef.current = false;
      syncStartedAtRef.current = 0;
      setSyncLabel('');
      setBatchNames([]); setSyncTargetActorId(null);
      void Promise.all([refreshRadar(), refreshPool()]);
    }
  }, [running, radarData, fetchingRadar, radarUpdatedAt]);

  const handleSync = async (scan: 'incremental' | 'full', targetActorId: number = actorId, names?: string[]) => {
    if (syncing) return;
    const reqId = ++syncReqIdRef.current;
    const reqAuthKey = authKeyRef.current;
    const targetFollow = targetActorId > 0 ? (radarData?.follows ?? []).find(f => f.actor_id === targetActorId) : undefined;
    setBatchNames(names || []);
    const label = names ? `所选 ${names.length} 位演员` : targetFollow?.actor_name || targetFollow?.name || '';
    setSyncLabel(label);
    setSyncTargetActorId(targetActorId > 0 ? targetActorId : 0);
    setJustSaved(null);
    setStartingSync(true);
    try {
      const res = await triggerRadarSync(targetActorId, scan, names);
      if (syncReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const raw = res as Record<string, unknown>;
      const checked = typeof res.actors_checked === 'number'
        ? res.actors_checked
        : typeof raw.checked === 'number' ? raw.checked : undefined;
      const fetched = typeof res.discovered === 'number'
        ? res.discovered
        : typeof raw.fetched === 'number' ? raw.fetched : undefined;
      const added = typeof res.enqueued_to_pool === 'number'
        ? res.enqueued_to_pool
        : typeof raw.added === 'number' ? raw.added : undefined;
      const explicitFailed = typeof raw.failed === 'number'
        ? raw.failed
        : typeof raw.failed_count === 'number'
          ? raw.failed_count
          : Array.isArray(raw.errors) ? raw.errors.length : 0;
      const errMsg = typeof raw.error === 'string' ? raw.error.trim() : '';
      const isSyncResult = checked != null && fetched != null && added != null;

      if (isSyncResult) {
        syncActiveRef.current = false;
        syncStartedAtRef.current = 0;
        const [subsRes] = await Promise.all([
          transport.isDemoMode() ? Promise.resolve({ data: subscriptions }) : reloadSubscriptions(),
          refreshRadar(),
          refreshPool(),
        ]);
        if (syncReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
        const freshSubs = subsRes.data ?? subscriptions;
        const scopedSubs = targetActorId > 0 && label
          ? freshSubs.filter(s => s.kind === 'actor' && s.target_value.toLowerCase() === label.toLowerCase())
          : freshSubs;
        const inferredPartial = scopedSubs.filter(s => resolveSubStatus(s.kind, s).status === 'partial').length;
        const inferredFailed = scopedSubs.filter(s => resolveSubStatus(s.kind, s).status === 'error').length;
        const totalFailed = inferredFailed + Math.max(0, explicitFailed - inferredPartial - inferredFailed);
        if (errMsg) {
          pushToast(errMsg, 'danger');
        } else if (totalFailed > 0 || inferredPartial > 0) {
          const issueParts = [
            inferredPartial > 0 ? `${inferredPartial} 项部分结果` : '',
            totalFailed > 0 ? `${totalFailed} 项失败` : '',
          ].filter(Boolean).join('、');
          pushToast(`已检查 ${checked} 项（${issueParts}），本轮返回 ${fetched} 条，新增待审 ${added} 部`, totalFailed > 0 ? 'danger' : 'info');
        } else {
          pushToast(`已检查 ${checked} 项追更，本轮返回 ${fetched} 条记录，新增待审 ${added} 部`, added > 0 ? 'accent' : 'info');
        }
      } else {
        syncActiveRef.current = true;
        syncStartedAtRef.current = Date.now();
        pushToast(names ? '正在检查' + label : label ? `正在检查「${label}」（仅此演员）` : '正在检查全部追更', 'info');
        await Promise.all([refreshRadar(), refreshPool()]);
      }
    } catch (err) {
      if (syncReqIdRef.current === reqId && authKeyRef.current === reqAuthKey) {
        syncActiveRef.current = false;
        syncStartedAtRef.current = 0;
        pushToast(`雷达同步失败，${radarError(err)}`, 'danger');
      }
    } finally {
      if (syncReqIdRef.current === reqId && authKeyRef.current === reqAuthKey) {
        setStartingSync(false);
        if (!syncActiveRef.current) {
          setSyncLabel('');
          setBatchNames([]); setSyncTargetActorId(null);
        }
      }
    }
  };

  const isSameRadarItem = (a: RadarItem, b: RadarItem) => {
    const keyA = a.canonical_key?.trim();
    const keyB = b.canonical_key?.trim();
    if (keyA && keyB) return keyA === keyB;
    return a.number === b.number && a.actor_id === b.actor_id;
  };

  const updateItem = useMutation({
    mutationFn: async ({ item, action }: { item: RadarItem; action: RadarAction }) => {
      const ownerKey = authKeyRef.current;
      const legacy = radarData?.legacyBuckets;
      const itemKey = item.canonical_key?.trim() || item.number;
      if (item.collection && action !== 'legit') {
        await chooseActorWork(item.actor_name || '', itemKey, action);
      } else if (action !== 'pick') await setRadarItemState(
        itemKey,
        item.actor_id,
        legacy && action === 'legit' ? 'promoted_regular' : action,
      );
      return ownerKey;
    },
    onSuccess: async (ownerKey, { item, action }) => {
      if (ownerKey !== authKeyRef.current) return;
      if (action === 'pick') {
        setPreview(null);
        await refreshPoolAndRadar();
        if (ownerKey === authKeyRef.current) navigate('/library/picks?state=all&key=' + encodeURIComponent(item.number));
        return;
      }
      setPreview(current => current && isSameRadarItem(current, item) ? { ...current, state: action, pick_state: action } : current);
      pushToast({ wanted: '已加入想看', new: '已取消想看', ignored: '已忽略', legit: '已还原为正片' }[action], 'accent');
      await refreshPoolAndRadar();
    },
    onError: err => pushToast(`状态未更新，${radarError(err)}`, 'danger'),
  });

  const saveEntry = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    const reqId = ++saveReqIdRef.current;
    const reqAuthKey = authKeyRef.current;
    setSaving(true);
    try {
      if (drawer === 'subscribe') {
        const cleanedTarget = target.trim();
        if (!cleanedTarget) return;
        const matchKey = (value: string) => value.trim().toLowerCase();
        const findPriorMeta = (targetName: string): ResolvedSubStatus | undefined => {
          const key = matchKey(targetName);
          const priorSub = subscriptions.find(s => s.kind === kind && matchKey(s.target_value) === key);
          const priorFollow = kind === 'actor'
            ? (radarData?.follows ?? []).find(f => matchKey(f.actor_name || f.name || '') === key)
            : undefined;
          if (!priorSub && !priorFollow) return undefined;
          return resolveSubStatus(kind, priorSub, priorFollow);
        };
        const priorByInput = findPriorMeta(cleanedTarget);
        const mode = kind === 'actor' ? subscriptions.find(s => s.kind === kind &&
          matchKey(s.target_value) === matchKey(cleanedTarget))?.mode ?? 'new_only' : policy;
        const created = await createRadarSubscription({ kind, target_value: cleanedTarget, mode });
        if (saveReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
        const savedTarget = created?.target_value?.trim() || cleanedTarget;
        const priorBySaved = findPriorMeta(savedTarget) ?? priorByInput;
        const createdMeta = created ? resolveSubStatus(kind, created) : undefined;
        const initialMeta = (createdMeta && createdMeta.status !== 'never')
          ? createdMeta
          : (priorBySaved && priorBySaved.status !== 'never')
            ? priorBySaved
            : (createdMeta ?? priorBySaved);
        setTarget('');
        setActorId(0);
        setRadarTab('all');
        setJustSaved({
          ownerKey: reqAuthKey,
          kind,
          target: savedTarget,
          inputTarget: cleanedTarget,
          mode,
          subscriptionId: created?.id,
          initialMeta,
        });
        switchTab('radar');
        await refreshRadar();
      } else {
        if (!post.trim()) return;
        // 复用订阅池的多番号拆分、去重与库存过滤规则。
        const res = await importPoolBatch([{ body: post.trim() }], 'manual_mcp');
        if (saveReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
        if (res.skipped_channel_disabled) throw new Error('手动添加已暂停，请在待审池的「手动添加」规则中开启');
        if (!res.ok) throw new Error('添加失败，请稍后重试');
        const added = res.inserted_new + res.upgrade_available;
        const skipped = res.skipped_owned + res.skipped_tombstone + res.skipped_filtered;
        if (!added && !skipped) throw new Error('没有识别到番号，请使用 ABC-123 格式');
        pushToast(`已添加 ${added} 条，跳过已入库或已过滤的 ${skipped} 条`, added ? 'accent' : 'info');
        setPost('');
        setQuery(''); setPoolSearch('');
        setOffset(0);
        setChannel('manual_mcp');
        setStateFilter('');
        setPolicyOpen(false);
        setCreatePoolOpen(false);
        setReviewedIds([]);
        exitBatch();
        setPoolView('cards');
        setMode('pool');
        syncPicksUrl('pool', '', 'manual_mcp');
        await refreshPoolAndRadar();
      }
      if (saveReqIdRef.current === reqId && authKeyRef.current === reqAuthKey) {
        setDrawer(null);
      }
    } catch (err) {
      if (saveReqIdRef.current === reqId && authKeyRef.current === reqAuthKey) {
        pushToast(radarError(err), 'danger');
      }
    } finally {
      if (saveReqIdRef.current === reqId) setSaving(false);
    }
  };

  const cancelFollow = async (name: string, subscription?: RadarSubscription, id = 0) => {
    if (subscription?.kind === 'creator') return;
    const reqId = ++saveReqIdRef.current;
    const reqAuthKey = authKeyRef.current;
    setSaving(true);
    try {
      if (subscription?.id) await deleteRadarSubscription(subscription.id);
      else await toggleRadarFollow(id, false, name);
      if (saveReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      if (id === actorId) setActorId(0);
      setJustSaved(prev => (
        prev && prev.target.toLowerCase() === name.toLowerCase() && (!subscription || prev.kind === subscription.kind)
          ? null
          : prev
      ));
      await refreshRadar();
      if (saveReqIdRef.current === reqId && authKeyRef.current === reqAuthKey) {
        pushToast(`已取消追更「${name}」`, 'info');
      }
    } catch (err) {
      if (saveReqIdRef.current === reqId && authKeyRef.current === reqAuthKey) {
        pushToast(`取消追更失败，${radarError(err)}`, 'danger');
      }
    } finally {
      if (saveReqIdRef.current === reqId) setSaving(false);
    }
  };

  const follows = radarData?.follows ?? [];
  const actors = new Map(follows.map(f => {
    const name = f.actor_name || f.name || '';
    return [name.toLowerCase(), { name, follow: f, subscription: undefined as RadarSubscription | undefined }] as const;
  }));
  const workSubscriptions = subscriptions.filter(s => s.kind !== 'actor' && s.kind !== 'creator');
  const creatorSubscriptions = subscriptions.filter(s => s.kind === 'creator');
  for (const subscription of subscriptions) {
    if (subscription.kind !== 'actor') continue;
    const name = subscription.target_value;
    const key = name.toLowerCase();
    const follow = actors.get(key)?.follow ?? {
      actor_id: 0, actor_name: name, total_count: 0, owned_count: 0, missing_count: 0,
    };
    actors.set(key, { name, follow, subscription });
  }
  const actorEntries = Array.from(actors.values()).map(entry => ({
    ...entry,
    meta: resolveSubStatus('actor', entry.subscription, entry.follow),
  }));
  const trackedEntries: TrackedEntry[] = [
    ...actorEntries.map(entry => ({
      key: `actor:${entry.name.toLowerCase()}`,
      kind: 'actor' as RadarKind,
      label: entry.name,
      actorId: entry.follow.actor_id,
      knownCount: entry.follow.total_count,
      ownedCount: entry.follow.owned_count,
      meta: entry.meta,
    })),
    ...workSubscriptions.map(sub => ({
      key: `sub:${sub.id}`,
      kind: sub.kind,
      label: sub.target_value,
      actorId: 0,
      meta: resolveSubStatus(sub.kind, sub),
    })),
    ...creatorSubscriptions.map(sub => ({
      key: `creator:${sub.id}:${sub.target_value.toLowerCase()}`,
      kind: 'creator' as RadarKind,
      label: sub.target_value,
      actorId: 0,
      meta: resolveSubStatus('creator', sub),
    })),
  ];
  useEffect(() => {
    setVisibleState({ scope: radarTakeScope, count: 36 });
  }, [radarTakeScope]);
  const collection = radarData?.collection;
  const tabs = collection || actorId || actorName ? COLLECTION_TABS : RADAR_TABS;
  const radarItems = collection ? radarData?.items ?? [] : dedupeRadarItems(radarData?.items ?? []);
  const collectionVisibleItems = collection ? radarItems.slice(0, visibleCards) : radarItems;
  const collectionTotalItems = collection
    ? Math.max(
        radarItems.length,
        typeof radarData?.items_total === 'number' && Number.isFinite(radarData.items_total)
          ? radarData.items_total
          : 0,
      )
    : radarItems.length;
  const loadedCollectionCount = collectionVisibleItems.length;
  const hasMoreCollectionItems = Boolean(collection && collectionTotalItems > loadedCollectionCount);
  const loadingMoreCollection = Boolean(collection && fetchingRadar && visibleCards > loadedCollectionCount);
  const noiseItems = dedupeRadarItems(radarData?.noise_items ?? []);
  const noiseCount = radarData?.noise_count ?? noiseItems.length;
  const selectedActorEntry = actorName ? actorEntries.find(e => e.name === actorName)
    : actorId ? actorEntries.find(e => e.follow.actor_id === actorId) : undefined;
  const selected = selectedActorEntry?.follow ?? (actorId ? follows.find(f => f.actor_id === actorId) : undefined);
  const selectedMeta = selectedActorEntry?.meta ?? (selected ? resolveSubStatus('actor', undefined, selected) : undefined);
  const effectiveActorId = selected ? selected.actor_id : (loadingRadar ? actorId : 0);
  const byName = actorName ? [actorName] : undefined;
  const scopedEntries = selected
    ? trackedEntries.filter(e => e.kind === 'actor' && e.label === selected.actor_name)
    : trackedEntries;
  const scopedOkCount = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'ok').length;
  const scopedPartialEntries = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'partial');
  const scopedFailedEntries = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'error');
  const scopedNeverEntries = scopedEntries.filter(e => !checkpoint(e.meta) && e.meta.status === 'never');
  const scopedLatestOkIso = pickLatestIso(scopedEntries.map(e => e.meta.lastAttempt || e.meta.lastSync));
  const isScopeSyncing = syncing && (!batchNames.length || !selected || batchNames.includes(selected.actor_name)) && (
    syncTargetActorId === null || syncTargetActorId === 0 || (selected != null && selected.actor_id === syncTargetActorId)
  );
  const activeJustSaved = justSaved && justSaved.ownerKey === authKey ? justSaved : null;
  const justSavedActor = activeJustSaved?.kind === 'actor'
    ? actorEntries.find(e => e.name.toLowerCase() === activeJustSaved.target.toLowerCase())
    : undefined;
  const justSavedActorId = justSavedActor?.follow.actor_id || 0;
  const justSavedLiveEntry = activeJustSaved
    ? trackedEntries.find(e =>
      (activeJustSaved.subscriptionId != null && e.key === `sub:${activeJustSaved.subscriptionId}`) ||
      (e.kind === activeJustSaved.kind && e.label.toLowerCase() === activeJustSaved.target.toLowerCase()),
    )
    : undefined;
  const justSavedMeta = (justSavedLiveEntry?.meta && justSavedLiveEntry.meta.status !== 'never')
    ? justSavedLiveEntry.meta
    : (activeJustSaved?.initialMeta && activeJustSaved.initialMeta.status !== 'never')
      ? activeJustSaved.initialMeta
      : (justSavedLiveEntry?.meta ?? activeJustSaved?.initialMeta);
  const previewAttribution = preview ? getItemAttribution(preview) : null;
  const previewMatches = preview ? normalizeMatches(preview) : [];
  const previewIsNonJav = Boolean(
    preview && (
      (preview.kind && NON_JAV_RADAR_KINDS.has(preview.kind)) ||
      (previewMatches.length > 0 && previewMatches.every(m => NON_JAV_RADAR_KINDS.has(m.kind)))
    ),
  );
  const previewShelfNumber = preview ? String(preview.number || preview.canonical_key || '').trim() : '';
  const canOpenPreviewShelf = Boolean(
    canOpenShelf && preview && !previewIsNonJav && previewShelfNumber && isShelfNumber(previewShelfNumber),
  );
  const gridProps = {
    busy: updateItem.isPending || transport.isDemoMode(),
    change: (item: RadarItem, action: RadarAction) => updateItem.mutate({ item, action }),
    preview: setPreview, copy,
  };
  const blockedPreview = ['queued', 'verify', 'uncertain'].includes(preview?.pick_state ?? '');
  const links = preview && !blockedPreview ? sniffedMap[preview.number] : undefined;
  const results = React.useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!preview || ['queued', 'verify', 'uncertain'].includes(preview.pick_state ?? '') || transport.isDemoMode()) return;
    const ck = preview.number;
    if (sniffedMap[ck]) return;
    let alive = true;
    sniffLinksForItem(ck, false)
      .then((res) => {
        if (!alive) return;
        const raw = res.links || res.items || res.top_resources || [];
        if (raw.length > 0) {
          setSniffedMap((prev) => prev[ck] ? prev : ({
            ...prev,
            [ck]: raw.slice(0, 6).map((l) => ({
              uri: l.uri,
              kind: l.kind || l.protocol || 'magnet',
              label: l.label || l.title || l.uri,
              size_text: l.size_text || '',
              score: l.score ?? l.quality_score ?? 0,
              badges: l.badges || [],
            })),
          }));
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [preview?.number, authUser]);
  useEffect(() => {
    if (links) results.current?.scrollIntoView({ block: 'nearest' });
  }, [links]);
  const openDrawer = (next: 'subscribe' | 'import') => {
    if (transport.isDemoMode()) pushToast('连接服务器后即可追更或添加番号', 'info');
    else {
      setCreatePoolOpen(false);
      setPolicyOpen(false);
      setDrawer(drawer === next ? null : next);
    }
  };

  const switchTab = (next: MainMode, nextStateOverride?: string) => {
    const resolvedState = nextStateOverride !== undefined ? nextStateOverride : stateFilter;
    if (mode === next && (next !== 'pool' || stateFilter === resolvedState)) return;
    setDrawer(null);
    setMoreOpen(false);
    setRadarMenuOpen(false);
    setPolicyOpen(false);
    setCreatePoolOpen(false);
    exitBatch();
    setReviewedIds([]);
    if (next === 'pool' && nextStateOverride !== undefined) {
      setOffset(0);
      setStateFilter(resolvedState);
    }
    setMode(next);
    syncPicksUrl(next, resolvedState, channel);
  };

  const renderPoolCard = (it: ReviewItem) => {
    const untitledClue = /^CR-[0-9A-F]{24}$/.test(it.canonical_key);
    const number = untitledClue ? '待确认作品' : it.number || it.canonical_key;
    const cleanedTitle = cleanPoolCardTitle(it.title, number);
    const source = channelLabel(it.source_channel, poolChannels.find(ch => ch.channel === it.source_channel)?.name);
    const uniqueOrigins = Array.from(new Set((it.origins ?? []).map(o => formatOrigin(o, poolChannels)).filter(Boolean)));
    const rawSourceLabel = typeof it.source_label === 'string' ? it.source_label.trim() : '';
    const cleanSourceLabel = rawSourceLabel && !isFeedChannel(rawSourceLabel) ? rawSourceLabel : '';
    const displaySource = cleanSourceLabel || (source === '其他来源' && uniqueOrigins[0] ? uniqueOrigins[0] : source);
    const historyOnly = historicalDecision(it);
    const canChoose = !historyOnly && it.state !== 'fulfilled';
    const clueNotes = safeClueNotes(it.clue_notes);
    const delivery = it.delivery;
    const deliveryDetail = delivery ? stripRawUri(delivery.message) : '';
    const swipe = poolView === 'swipe';
    const checked = selectedIds.includes(it.id);
    const comparison = it.payload?.compare;
    const upgrade = !!it.upgrade_available || it.state === 'upgrade_available';
    const importedLinks = Array.isArray(it.payload?.links) ? it.payload.links : [];
    const existingLinks = it.links?.length ? it.links : importedLinks
      .filter(uri => typeof uri === 'string' && /^(magnet:|ed2k:)/i.test(uri)).map(uri => ({ uri }));
    const resources: PoolLink[] = sniffedMap[it.canonical_key]?.length ? sniffedMap[it.canonical_key] : existingLinks;
    const isFoldedComp = it.state === 'folded_compilation';
    const targetEdition = effectiveMinEdition(it, preferEdition);
    const cardResInfo = resolveCardResourceInfo(
      it,
      resources,
      targetEdition,
      Boolean(sniffedEmptyKeys[it.canonical_key]),
    );
    const sniffButton = !untitledClue && !isFoldedComp && (
      <GlassCapsule size="sm" disabled={!!sniffing || transport.isDemoMode()} onClick={() => void handleCardSniff(it)}>
        <Magnet className="size-3.5" />
        {sniffing === it.canonical_key ? '搜源中…' : swipe ? '立即搜源' : '搜源'}
      </GlassCapsule>
    );
    const canCardSniff = !swipe && !historyOnly && !bossMode && canChoose && !untitledClue && !isFoldedComp && cardResInfo.state !== 'upcoming';
    const cardSniffIconButton = canCardSniff && (
      <button
        type="button"
        disabled={!!sniffing || transport.isDemoMode()}
        aria-label={sniffing === it.canonical_key ? '正在全网搜源' : '重新全网搜源'}
        title={sniffing === it.canonical_key ? '正在全网搜源…' : '全网搜索最新磁力/ED2K 资源'}
        onClick={() => void handleCardSniff(it)}
        className="inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 text-[var(--text-dim)] transition-colors hover:border-[var(--stroke-hi)] hover:text-[var(--ink)] disabled:cursor-not-allowed disabled:opacity-50"
      >
        {sniffing === it.canonical_key ? <RefreshCw className="size-3.5 animate-spin" /> : <Search className="size-3.5" />}
      </button>
    );
    const canPasteLink = !historyOnly && !bossMode && !untitledClue && !isFoldedComp && !transport.isDemoMode();
    const pasteOpen = canPasteLink && pasteOpenId === it.id;
    const togglePasteButton = canPasteLink && (
      <button
        type="button"
        disabled={busy}
        aria-expanded={pasteOpen}
        title="粘贴从外部网站复制的磁力或电驴链接，一键直下"
        onClick={() => {
          if (pasteOpen) {
            setPasteOpenId(null);
            setPasteDraft('');
          } else {
            setPasteOpenId(it.id);
            setPasteDraft('');
          }
        }}
        className={`inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors disabled:opacity-50 ${
          pasteOpen
            ? 'border-[var(--ink)] bg-[var(--soft)] text-[var(--ink)]'
            : 'border-[var(--stroke-hi)] bg-[var(--bg-root)]/45 text-[var(--text-primary)] hover:border-[var(--ink)] hover:text-[var(--ink)]'
        }`}
      >
        <Plus className="size-3" />
        <span>贴链接</span>
      </button>
    );
    const hasCardResourceRow = !historyOnly && !bossMode && !isFoldedComp;
    const canWaitTarget = !historyOnly && canEditWaitTarget(it);
    const targetSummary = formatWaitTarget(it.wait_target);
    const statusTags = getPoolStatusTags(it);
    const releaseInfo = formatPoolReleaseDate(it.release_date);
    const isReviewLikeState = !it.state || ['new', 'pending', 'review', 'upgrade_available'].includes(it.state);
    const showCardState = stateFilter === '' || !isReviewLikeState;
    const targetOpen = canWaitTarget && targetOpenId === it.id;
    const isOwned = Boolean(it.owned) || it.state === 'owned_sufficient' || it.state === 'fulfilled';

    return (
      <article
        key={it.id}
        data-canonical-key={it.canonical_key}
        ref={!swipe ? poolReview.registerVisibleNode(it.id) : undefined}
        className={`group glass-card flex min-w-0 flex-col overflow-hidden ${swipe ? 'mx-auto max-w-xl edge-light' : ''} ${checked ? 'ring-2 ring-[var(--ink)]' : ''}`}
      >
        <PoolReviewCover
          authKey={authKey}
          itemId={it.id}
          cover={it.cover}
          number={number}
          swipe={swipe}
          canLoadImages={poolReview.canLoadImages}
          onOpenPreview={(el) => openPoolPreview(it, el)}
          onCopyNumber={!untitledClue && !bossMode ? (num) => void copy(num, `已复制番号 ${num}`) : undefined}
          topLeft={
            <>
              <span className="truncate rounded-full bg-[var(--bg-root)]/75 px-2 py-0.5 text-[var(--text-dim)] backdrop-blur-md" title={displaySource}>{displaySource}</span>
              {showCardState && (
                <span className="shrink-0 rounded-full bg-[var(--soft)] px-2 py-0.5 text-[var(--ink)]">{STATE_LABELS[it.state] || '待挑选'}</span>
              )}
            </>
          }
          topRight={
            <>
              {upgrade && <span className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-root)]/90 px-2 py-0.5 text-[var(--gold)]">
                <Sparkles className="size-3" /> 可洗版
              </span>}
              {!swipe && canChoose && <label className={`cursor-pointer items-center rounded-lg bg-[var(--bg-root)]/75 p-1 ${batchActive ? 'flex' : 'hidden group-hover:flex'}`}>
                <input type="checkbox" aria-label={`选择 ${number}`} checked={checked} disabled={busy}
                  onChange={() => toggleSelectPoolId(it.id)} className="size-4 cursor-pointer accent-[var(--accent)]" />
              </label>}
            </>
          }
          bottomRight={swipe ? `剩余 ${swipeCandidates.length} 部` : releaseInfo.text}
        />

        <div className={`flex flex-col gap-2 ${swipe ? 'p-4' : 'p-3 pt-2.5'}`}>
          <div className="flex items-start justify-between gap-2">
            <button
              type="button"
              onClick={(e) => openPoolPreview(it, e.currentTarget)}
              className="min-w-0 flex-1 cursor-pointer text-left"
            >
              <h3 className={`line-clamp-2 break-words font-semibold hover:text-[var(--ink)] transition-colors ${swipe ? 'text-base leading-snug' : 'text-sm leading-snug'}`}>
                {cleanedTitle || clueNotes[0] || <span className="font-normal text-[var(--text-dim)]">{number}</span>}
              </h3>
            </button>
            {swipe ? <div className="flex shrink-0 items-center gap-1.5">{togglePasteButton}{sniffButton}</div> : !hasCardResourceRow ? cardSniffIconButton : null}
          </div>
          <PoolReviewCardDetails
            item={it}
            number={number}
            channelSource={displaySource}
            swipe={swipe}
            demoMode={transport.isDemoMode()}
            busy={busy}
            controller={poolReview}
            onOpenPreview={(el) => openPoolPreview(it, el)}
            onOpenArchive={openPoolArchive}
          />
          {upgrade && <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-[var(--gold)]/25 bg-[var(--gold)]/10 px-2.5 py-1.5 text-xs text-[var(--gold)]">
            <span>库内 · {it.owned_summary || comparison?.current_label || '已有版本'}</span>
            {!!it.owned_marks?.length && <MarkBadges marks={it.owned_marks} size="xs" />}
            <span>→ {comparison?.incoming_label || '更高画质'}</span>
          </div>}
          {(statusTags.length > 0 || targetSummary) && (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] leading-4">
              {statusTags.map(([text, tone]) => <span key={text} className={`rounded-full px-2 py-0.5 font-medium ${tone}`}>{text}</span>)}
              {targetSummary && <span className="rounded-full border border-[var(--stroke-hi)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[var(--text-dim)]" title="已选等待条件">{it.target_met ? '' : '等 '}{targetSummary}</span>}
            </div>
          )}
          {!it.plot && cleanedTitle && clueNotes.length > 0 && (
            <p className="line-clamp-1 text-[11px] text-[var(--text-dim)]" title={clueNotes.join(' · ')}>线索：{clueNotes[0]}</p>
          )}
          {sniffNotice(it.canonical_key)}
          {delivery && (
            <div className={`flex flex-wrap items-center justify-between gap-1.5 rounded-xl border px-2.5 py-1.5 text-[11px] ${delivery.state === 'failed' ? 'border-[var(--danger)]/30 bg-[var(--danger)]/10 text-[var(--danger)]' : delivery.state === 'unknown' ? 'border-[var(--gold)]/30 bg-[var(--gold)]/10 text-[var(--gold)]' : 'border-[var(--stroke-hi)] bg-[var(--bg-root)]/45 text-[var(--text-dim)]'}`}>
              <span className="min-w-0 flex-1 break-words" title={deliveryDetail || undefined}>{delivery.state === 'sent' ? '已交给工具，待文件出现' : delivery.state === 'sending' ? '正在交给工具…' : delivery.state === 'unknown' ? '交付结果不明，请到工具核对' : `交付失败${deliveryDetail ? `：${deliveryDetail}` : '，仅想看已保留'}`}</span>
              {delivery.state === 'failed' && delivery.can_retry && !transport.isDemoMode() && (retryConfirmId === it.id ? (
                <span className="flex shrink-0 items-center gap-1">
                  <button type="button" disabled={busy || poolError} onClick={() => void handleRetryDelivery(it)} className="cursor-pointer rounded-full bg-[var(--soft)] px-2 py-0.5 font-medium text-[var(--ink)] disabled:opacity-50">{retryingId === it.id ? '重试中…' : '确认重试'}</button>
                  <button type="button" disabled={busy} onClick={() => setRetryConfirmId(null)} className="cursor-pointer rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[var(--text-dim)]">取消</button>
                </span>
              ) : <button type="button" disabled={busy || poolError} onClick={() => setRetryConfirmId(it.id)} className="shrink-0 cursor-pointer rounded-full border border-[var(--stroke-hi)] bg-[var(--bg-root)]/55 px-2 py-0.5 font-medium text-[var(--text-primary)] hover:border-[var(--ink)] disabled:opacity-50">重试交付</button>)}
            </div>
          )}

          {isFoldedComp && (
            <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-[var(--gold)]/30 bg-[var(--gold)]/10 px-2.5 py-1.5 text-[11px] text-[var(--gold)]">
              <span>已自动折叠：{it.work?.noise_reason || '合集 / 特典 / 重发版'}</span>
            </div>
          )}

          {!historyOnly && !bossMode && !isFoldedComp && !resources.length && cardResInfo.state === 'ready' && !!it.work?.resource_count && (
            <div className="flex items-center justify-between gap-1.5">
              <GlassCapsule size="sm" disabled={!!sniffing} onClick={() => void openResources(it)}>
                <Magnet className="size-3.5" />
                查看资源（{it.work.resource_count}{cardResInfo.crackedCount > 0 ? ` · 含${cardResInfo.crackedCount}破解` : ''}）
              </GlassCapsule>
              <div className="flex shrink-0 items-center gap-1.5">
                {togglePasteButton}
                {cardSniffIconButton}
              </div>
            </div>
          )}
          {!historyOnly && !bossMode && !isFoldedComp && cardResInfo.state === 'edition_missing' && (
            <div className="flex flex-wrap items-center justify-between gap-1.5 rounded-xl border border-[var(--gold)]/30 bg-[var(--gold)]/10 px-2.5 py-1.5 text-[11px] text-[var(--gold)]">
              <span className="min-w-0 flex-1">
                已有 {cardResInfo.totalCount} 条普通源 · 暂无{EDITION_LABELS[targetEdition]}
              </span>
              <div className="flex shrink-0 items-center gap-1.5">
                {togglePasteButton}
                {!resources.length && (
                  <button
                    type="button"
                    disabled={!!sniffing}
                    onClick={() => void openResources(it)}
                    className="cursor-pointer rounded-full border border-[var(--gold)]/40 px-2 py-0.5 font-medium hover:bg-[var(--gold)]/15 disabled:opacity-50"
                  >
                    看普通源
                  </button>
                )}
                {cardSniffIconButton}
              </div>
            </div>
          )}
          {!historyOnly && !bossMode && !isFoldedComp && !resources.length && cardResInfo.state === 'upcoming' && (
            <div className="flex items-center justify-between gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/40 px-2.5 py-1.5 text-[11px] text-[var(--text-dim)]">
              <span>待发行{releaseInfo.text ? `（${releaseInfo.text}）` : ''} · 发售后开放搜源</span>
              {togglePasteButton}
            </div>
          )}
          {!historyOnly && !bossMode && !isFoldedComp && !resources.length && cardResInfo.state === 'searched_empty' && (
            <div className="flex items-center justify-between gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/40 px-2.5 py-1.5 text-[11px] text-[var(--text-dim)]">
              <span>已嗅探 · 全网暂无可用源</span>
              <div className="flex shrink-0 items-center gap-1.5">
                {togglePasteButton}
                {canCardSniff && (
                  <button
                    type="button"
                    disabled={!!sniffing || transport.isDemoMode()}
                    onClick={() => void handleCardSniff(it)}
                    className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full border border-[var(--stroke-hi)] px-2 py-0.5 text-[var(--text-primary)] hover:border-[var(--ink)] hover:text-[var(--ink)] disabled:opacity-50"
                  >
                    {sniffing === it.canonical_key ? <RefreshCw className="size-3 animate-spin" /> : <Search className="size-3" />}
                    {sniffing === it.canonical_key ? '搜源中…' : '重新搜源'}
                  </button>
                )}
              </div>
            </div>
          )}
          {!historyOnly && !bossMode && !isFoldedComp && !resources.length && cardResInfo.state === 'unsearched' && (
            <div className="flex items-center justify-between gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/40 px-2.5 py-1.5 text-[11px] text-[var(--text-dim)]">
              <span>尚未嗅探资源</span>
              <div className="flex shrink-0 items-center gap-1.5">
                {togglePasteButton}
                {canCardSniff && (
                  <button
                    type="button"
                    disabled={!!sniffing || transport.isDemoMode()}
                    onClick={() => void handleCardSniff(it)}
                    className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full border border-[var(--stroke-hi)] px-2 py-0.5 text-[var(--ink)] hover:border-[var(--ink)] hover:bg-[var(--soft)]/40 disabled:opacity-50"
                  >
                    {sniffing === it.canonical_key ? <RefreshCw className="size-3 animate-spin" /> : <Search className="size-3" />}
                    {sniffing === it.canonical_key ? '搜源中…' : '立即搜源'}
                  </button>
                )}
              </div>
            </div>
          )}
          {!historyOnly && !bossMode && resources.length > 0 && <div className="space-y-1 text-xs">
            <div className="flex items-center justify-between gap-2 pb-1 text-[var(--text-dim)]">
              <span>优选链接</span>
              <div className="flex items-center gap-1.5">
                {togglePasteButton}
                {cardSniffIconButton}
                <button type="button" className="cursor-pointer text-[var(--ink)] hover:underline" onClick={() => copyAllLinks(resources)}>
                  复制全部（{resources.length}）
                </button>
              </div>
            </div>
            {resources.slice(0, 3).map((link, index) => (
              <div key={index} className="flex flex-wrap items-center gap-1.5">
              <button type="button" onClick={() => void copy(link.uri, '已复制资源链接')}
                className="flex w-full cursor-pointer items-center gap-2 rounded-lg bg-[var(--bg-root)]/50 px-2.5 py-2 text-left hover:bg-[var(--soft)]">
                <span className="flex-1 truncate">{index + 1}. {describeResource(link)}</span>
                <span className="text-[var(--text-dim)]">{link.size_text}</span>
                <span className="inline-flex shrink-0 items-center gap-1 text-[var(--ink)]"><ClipboardCopy className="size-3" />复制</span>
              </button>
              {swipe && <SaveResource resource={{ item_id: it.id, selected_uri: link.uri }} />}
              </div>
            ))}
            {!swipe && !transport.isDemoMode() && (isAdmin || authUser?.can_download !== false) && <PoolHandoff
              key={JSON.stringify([authKey, transportCfg.serverBase, it.id])}
              choices={choices.isError ? undefined : choices.data} loading={choices.isFetching}
              failed={choices.isError} retry={() => void choices.refetch()}
              item={it} links={resources} tools={destinations} busy={busy}
              triggerLabel={quickDownloadActive ? '选目录 / 存链接' : '下载'}
              onChange={setHandingOff} refresh={refreshPoolAndRadar} />}
          </div>}

          {pasteOpen && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handlePasteCardLink(it);
              }}
              className="space-y-1.5 rounded-xl border border-[var(--ink)]/35 bg-[var(--bg-root)]/70 p-2 text-xs"
            >
              <div className="flex items-center gap-1.5">
                <input
                  autoFocus
                  type="text"
                  value={pasteDraft}
                  disabled={pastingId === it.id}
                  onChange={(e) => setPasteDraft(e.target.value)}
                  placeholder={`粘贴 ${number} 的 magnet:? 或 ed2k:// 链接…`}
                  aria-label={`粘贴 ${number} 的资源链接`}
                  className="min-w-0 flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 font-mono text-xs text-white placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
                />
                <PrimaryCta size="sm" type="submit" disabled={pastingId === it.id || !pasteDraft.trim()}>
                  {pastingId === it.id ? '提交中…' : quickDownloadActive ? '直下' : '绑定'}
                </PrimaryCta>
                <button
                  type="button"
                  disabled={pastingId === it.id}
                  onClick={() => { setPasteOpenId(null); setPasteDraft(''); }}
                  className="cursor-pointer px-1 text-[11px] text-[var(--text-dim)] hover:text-white"
                >
                  取消
                </button>
              </div>
            </form>
          )}

          {quickPick?.itemId === it.id && (
            <div
              role="region"
              aria-label="选择要下载的版本"
              className="space-y-1.5 rounded-xl border border-[var(--ink)]/35 bg-[var(--soft)]/45 p-2.5 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-[var(--ink)]">
                  检测到 {quickPick.options.length} 个不同版本，点选即下{swipe ? `（可按 1-${Math.min(9, quickPick.options.length)}）` : ''}
                </span>
                <button
                  type="button"
                  onClick={() => setQuickPick(null)}
                  className="cursor-pointer text-[11px] text-[var(--text-dim)] hover:text-white"
                >
                  取消
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {quickPick.options.map((opt, idx) => (
                  <button
                    key={opt.link.uri}
                    type="button"
                    disabled={busy}
                    onClick={() => void handleQuickWant(it, opt.link)}
                    className={`inline-flex cursor-pointer items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors disabled:opacity-50 ${
                      idx === 0
                        ? 'border-[var(--ink)] bg-[var(--ink)] text-[var(--bg-root)] hover:opacity-90'
                        : 'border-[var(--stroke-hi)] bg-[var(--bg-root)]/70 text-[var(--text-primary)] hover:border-[var(--ink)]'
                    }`}
                  >
                    {idx === 0 && <Sparkles className="size-3 shrink-0" />}
                    <span>{opt.label}</span>
                    <span className="text-[10px] opacity-75">
                      · {opt.protocolLabel}{opt.link.size_text ? ` · ${opt.link.size_text}` : ''}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {(() => {
            const isQuickBusy = quickBusyId === it.id;
            const alreadyDelivered = Boolean(delivery && delivery.state !== 'failed');
            const editionTag = targetEdition ? EDITION_LABELS[targetEdition] : '';
            const willAutoDownload = quickDownloadActive && cardResInfo.state === 'ready' && !alreadyDelivered;
            const wantCtaContent = isQuickBusy ? (
              <><RefreshCw className="size-3.5 animate-spin" /> {cardResInfo.state === 'unsearched' ? '搜源中…' : '处理中…'}</>
            ) : cardResInfo.state === 'edition_missing' ? (
              <>♡ 等{editionTag || '破解源'}</>
            ) : cardResInfo.state === 'upcoming' ? (
              <>♡ {targetEdition ? `发售后等${editionTag}` : '发售后提醒'}</>
            ) : cardResInfo.state === 'searched_empty' ? (
              <>♡ {targetEdition ? `等${editionTag}` : '等待片源'}</>
            ) : cardResInfo.state === 'unsearched' ? (
              quickDownloadActive
                ? <><Search className="size-3.5" /> {targetEdition ? `搜源并要${editionTag}` : '搜源并下载'}</>
                : <>♡ {targetEdition ? `等${editionTag}` : '想看'}</>
            ) : willAutoDownload ? (
              <><Download className="size-3.5" /> {targetEdition ? `要 · 下${editionTag}` : '要 · 下载'}</>
            ) : (
              <>♡ {targetEdition ? `想看(${editionTag})` : '想看'}</>
            );
            const wantCtaTitle = cardResInfo.state === 'edition_missing'
              ? `当前仅有普通源，暂无${editionTag}；点击后只加入「等${editionTag}」跟踪，不会误下普通版`
              : cardResInfo.state === 'upcoming'
                ? '作品尚未发售，先加入想看清单，发售后可自动复查'
                : cardResInfo.state === 'searched_empty'
                  ? '已全网搜索暂未发现可用片源，点击后加入想看清单，后续可一键复查'
                  : cardResInfo.state === 'unsearched' && quickDownloadActive
                    ? `尚未搜过资源：点击后将先现场全网搜源，有${targetEdition ? editionTag : '源'}即下，无匹配源则自动转入想看清单`
                    : willAutoDownload
                      ? `一键想要并按默认去向加入下载中心（${defaultRouteSummary.summary}，1 分钟内可撤回）`
                      : '加入想看列表';
            const rejectTitle = '不要这部片：移出列表并永久记住，以后订阅不再拉回（可在「跳过历史」找回）';

            if (historyOnly) return <p className="text-xs text-[var(--text-dim)]">原记录仅供核对，不会再次提交。</p>;
            if (isFoldedComp) {
              return (
                <div className="flex flex-wrap items-center gap-1.5 whitespace-nowrap pt-0.5">
                  <PrimaryCta size="sm" className="flex-1" disabled={busy} title="认定这不是合集，移回待挑选列表" onClick={() => void handleDecision(it, 'promote')}>
                    移回待挑选
                  </PrimaryCta>
                  <GlassCapsule size="sm" disabled={busy} title={rejectTitle} onClick={() => void handleDecision(it, 'tombstone')}>不要</GlassCapsule>
                </div>
              );
            }
            if (!canChoose) return null;
            if (swipe) {
              return (
                <div className="space-y-3">
                  <p className="text-center text-xs tracking-wide text-[var(--text-dim)]">
                    {quickDownloadActive ? 'Y 要（自动进下载） · S 稍后 · N 不要（永不回流）' : 'Y 想看 · S 稍后 · N 不要（永不回流）'}
                  </p>
                  <div className="grid grid-cols-3 gap-2 whitespace-nowrap">
                    {it.state === 'wanted' ? (
                      <GlassCapsule size="lg" active disabled={busy} title="取消想看（保留档案，不影响已有下载）" onClick={() => void handleDecision(it, 'cancel')}>取消想看</GlassCapsule>
                    ) : (
                      <PrimaryCta size="lg" className="px-2!" disabled={busy} title={wantCtaTitle} onClick={() => void handleQuickWant(it)}>
                        {wantCtaContent}
                      </PrimaryCta>
                    )}
                    <GlassCapsule size="lg" disabled={busy} onClick={() => void handleDecision(it, 'defer')}>稍后</GlassCapsule>
                    <GlassCapsule size="lg" disabled={busy} title={rejectTitle} onClick={() => void handleDecision(it, 'tombstone')}>不要</GlassCapsule>
                  </div>
                </div>
              );
            }
            return (
              <div className="flex flex-wrap items-center gap-1.5 whitespace-nowrap pt-0.5">
                {it.state === 'wanted' ? (
                  <>
                    <GlassCapsule size="sm" active className="flex-1" disabled={busy} title="取消想看（保留档案，不影响已有下载）" onClick={() => void handleDecision(it, 'cancel')}>
                      取消想看
                    </GlassCapsule>
                    <GlassCapsule size="sm" disabled={busy} title={rejectTitle} onClick={() => void handleDecision(it, 'tombstone')}>不要</GlassCapsule>
                  </>
                ) : it.state === 'deferred' ? (
                  <>
                    <PrimaryCta size="sm" className="flex-1" disabled={busy} title={wantCtaTitle} onClick={() => void handleQuickWant(it)}>
                      {wantCtaContent}
                    </PrimaryCta>
                    <GlassCapsule size="sm" disabled={busy} onClick={() => void handleDecision(it, 'undo')}>移回待挑选</GlassCapsule>
                    <GlassCapsule size="sm" disabled={busy} title={rejectTitle} onClick={() => void handleDecision(it, 'tombstone')}>不要</GlassCapsule>
                  </>
                ) : (
                  <>
                    <PrimaryCta size="sm" className="flex-1" disabled={busy} title={wantCtaTitle} onClick={() => void handleQuickWant(it)}>
                      {wantCtaContent}
                    </PrimaryCta>
                    <GlassCapsule size="sm" disabled={busy} title={rejectTitle} onClick={() => void handleDecision(it, 'tombstone')}>不要</GlassCapsule>
                    <GlassCapsule size="sm" dim disabled={busy} onClick={() => void handleDecision(it, 'defer')}>稍后</GlassCapsule>
                  </>
                )}
              </div>
            );
          })()}
          {canWaitTarget && (
            <div className="border-t border-[var(--stroke)]/60 pt-2">
              <div className="flex items-center justify-between gap-2">
                <button type="button" aria-expanded={targetOpen} disabled={busy || transport.isDemoMode()} onClick={() => toggleTargetEditor(it)}
                  className="flex flex-1 cursor-pointer items-center justify-between text-[11px] text-[var(--text-dim)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-50">
                  <span className="py-1 text-xs">{targetSummary ? '修改等待条件' : '等特定版本'}</span>
                  <ChevronDown className={`size-3 transition-transform ${targetOpen ? 'rotate-180' : ''}`} />
                </button>
                {!targetEdition && cardResInfo.totalCount > 0 && cardResInfo.crackedCount === 0 && !it.wait_target?.min_edition && (
                  <button
                    type="button"
                    disabled={busy || poolError || transport.isDemoMode()}
                    title="当前仅有普通源：一键加入「只等破解源」"
                    onClick={() => void handleSaveTarget(it, { ...normalizeWaitTarget(it.wait_target), min_edition: 'cracked' })}
                    className="shrink-0 cursor-pointer rounded-full border border-[var(--gold)]/35 bg-[var(--gold)]/10 px-2 py-0.5 text-[11px] font-medium text-[var(--gold)] hover:bg-[var(--gold)]/20 disabled:opacity-50"
                  >
                    只等破解源
                  </button>
                )}
              </div>
              {targetOpen && (
                <div className="mt-2 space-y-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/55 p-2.5 text-xs">
                  <p className="leading-relaxed text-[var(--text-dim)]">先加入想看。片库扫描到同一份文件同时符合以下条件，才算等到。这里不会启动下载。</p>
                  <div className="flex flex-wrap items-center gap-1" role="group" aria-label="版本要求">
                    {MIN_EDITION_OPTIONS.map(([val, label]) => (
                      <button type="button" key={val || 'any'} disabled={busy} aria-pressed={(targetDraft.min_edition || '') === val} onClick={() => setTargetDraft(d => ({ ...d, min_edition: val }))}
                        className={`cursor-pointer rounded-full px-2 py-0.5 text-[11px] ${(targetDraft.min_edition || '') === val ? 'bg-[var(--soft)] font-medium text-[var(--ink)]' : 'bg-[var(--stroke)] text-[var(--text-dim)] hover:text-[var(--text-primary)]'}`}>{label}</button>
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[var(--text-primary)]">
                    <label className="inline-flex cursor-pointer items-center gap-1.5"><input type="checkbox" checked={targetDraft.require_local} disabled={busy} onChange={e => setTargetDraft(d => ({ ...d, require_local: e.target.checked }))} className="accent-[var(--accent)]" />须有本地副本</label>
                    <label className="inline-flex cursor-pointer items-center gap-1.5"><input type="checkbox" checked={targetDraft.subtitled} disabled={busy} onChange={e => setTargetDraft(d => ({ ...d, subtitled: e.target.checked }))} className="accent-[var(--accent)]" />有中文字幕</label>
                  </div>
                  <div className="flex flex-wrap items-center gap-1" role="group" aria-label="最低画质">
                    {MIN_RES_OPTIONS.map(([val, label]) => (
                      <button type="button" key={val} disabled={busy} aria-pressed={targetDraft.min_resolution === val} onClick={() => setTargetDraft(d => ({ ...d, min_resolution: val }))}
                        className={`cursor-pointer rounded-full px-2 py-0.5 text-[11px] ${targetDraft.min_resolution === val ? 'bg-[var(--soft)] font-medium text-[var(--ink)]' : 'bg-[var(--stroke)] text-[var(--text-dim)] hover:text-[var(--text-primary)]'}`}>{label}</button>
                    ))}
                  </div>
                  <p className="leading-relaxed text-[var(--text-dim)]">{targetDraft.min_edition
                    ? `仅有普通源时不会满足条件，必须等到「${EDITION_LABELS[targetDraft.min_edition]}」入库。`
                    : targetDraft.require_local
                      ? '只有网盘在线片源时会继续等，直到本地硬盘已有符合条件的文件。'
                      : '网盘在线片源也可以。只想等文件保存到家里本地硬盘，请勾选「须有本地副本」。'}</p>
                  {formatWaitTarget(targetDraft) && <p className="text-[var(--ink)]">等待 · {formatWaitTarget(targetDraft)}</p>}
                  <div className="flex flex-wrap items-center gap-1.5">
                    <PrimaryCta size="sm" disabled={busy || !hasAnyWaitTargetRule(targetDraft) || poolError || transport.isDemoMode()} onClick={() => void handleSaveTarget(it, targetDraft)}>
                      {savingTargetId === it.id ? '提交中…' : isOwned || it.state === 'wanted' ? '保存等待条件' : '加入想看并等待'}
                    </PrimaryCta>
                    {Boolean(it.wait_target) && <GlassCapsule size="sm" disabled={busy || poolError || transport.isDemoMode()} onClick={() => void handleSaveTarget(it, null)}>恢复普通想看</GlassCapsule>}
                    <GlassCapsule size="sm" disabled={busy} onClick={() => setTargetOpenId(null)}>取消</GlassCapsule>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </article>
    );
  };

  const conflictCount = typeof poolRes?.counts?.needs_review === 'number' ? poolRes.counts.needs_review : 0;
  const foldedCount = typeof poolRes?.counts?.folded_compilation === 'number' ? poolRes.counts.folded_compilation : 0;
  const issuesCount = typeof poolSummary?.issues === 'number' ? poolSummary.issues : 0;
  const hasSourceIssues = !bossMode && !transport.isDemoMode() && (issuesCount > 0 || conflictCount > 0);
  const actorRail = React.useRef<HTMLDivElement>(null);
  React.useLayoutEffect(() => {
    const rail = actorRail.current;
    if (!rail) return;
    const reveal = () => {
      const target = rail.querySelector<HTMLElement>('[aria-pressed="true"]');
      if (!actorId) rail.scrollLeft = 0;
      else if (target) {
        const card = target.getBoundingClientRect();
        const bounds = rail.getBoundingClientRect();
        if (card.left < bounds.left || card.right > bounds.right) {
          rail.scrollLeft += card.left - bounds.left - (bounds.width - card.width) / 2;
        }
      }
    };
    reveal();
    const resize = new ResizeObserver(reveal);
    resize.observe(rail);
    return () => resize.disconnect();
  }, [actorId, actorEntries.length, mode]);

  const downloadAttention = !choices.isError && choices.data?.attention ? choices.data.attention : 0;
  const reviews = choices.data?.review_counts;
  const reviewSummary = reviews
    ? [reviews.manual && reviews.manual + ' 需确认', reviews.waiting && reviews.waiting + ' 自动核对',
       reviews.failed && reviews.failed + ' 失败'].filter(Boolean).join(' · ')
    : downloadAttention + ' 待核实';

  const visiblePoolFilters = [
    POOL_FILTERS[0],
    ...(stateFilter === 'needs_review' || conflictCount > 0 ? [{ key: 'needs_review', label: '待核对' }] : []),
    ...POOL_FILTERS.slice(1, -1),
    ...(['recent','history','folded_compilation'].includes(stateFilter)
      ? [{key: stateFilter, label: STATE_LABELS[stateFilter]}] : []),
    POOL_FILTERS[POOL_FILTERS.length - 1],
  ];

  return (
    <div className="min-w-0 space-y-3 pb-[calc(5.5rem+env(safe-area-inset-bottom))] md:pb-6">
      <AmbientBackdrop />

      <header className="relative flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {isPicksRoute && (
            <GlassCapsule size="sm" dim className="shrink-0" onClick={() => navigate('/library')}>
              <ChevronLeft className="size-3.5" /> 片库
            </GlassCapsule>
          )}
          <h1 className="truncate text-lg font-bold tracking-tight sm:text-xl">
            {isPicksRoute ? '片库挑选' : '订阅雷达'}
          </h1>
          {mode === 'radar' && <ArrivalsEntry variant="radar" />}
          {mode === 'pool' && poolRes && !poolError && (
            <span className="shrink-0 text-xs text-[var(--text-dim)] tabular-nums">
              {total.toLocaleString()} 部
            </span>
          )}
        </div>
        <div className="flex max-w-full shrink-0 flex-wrap items-center gap-1.5">
          {mode === 'pool' ? (
            <>
              {hasSourceIssues && (
                <GlassCapsule
                  size="sm"
                  active={cluesOpen || stateFilter === 'needs_review'}
                  aria-expanded={cluesOpen}
                  title="展开或收起待核对来源线索（平时收起，不挤占挑片列表）"
                  onClick={() => {
                    setCluesOpen(v => {
                      const next = !v;
                      if (next) setMoreOpen(false);
                      return next;
                    });
                  }}
                >
                  <AlertCircle className="size-3.5 text-[var(--gold)]" />
                  <span>核对来源</span>
                  <span className="rounded-full bg-[var(--gold)]/20 px-1.5 text-[11px] text-[var(--gold)] tabular-nums">
                    {issuesCount > 0 ? issuesCount : conflictCount}
                  </span>
                </GlassCapsule>
              )}
              <GlassCapsule
                size="sm"
                active={moreOpen || Boolean(poolSearch)}
                aria-expanded={moreOpen}
                onClick={() => {
                  setMoreOpen(v => {
                    const next = !v;
                    if (next) setCluesOpen(false);
                    return next;
                  });
                }}
              >
                <SlidersHorizontal className="size-3.5" />
                <span>更多</span>
                {Boolean(poolSearch) && <span className="size-1.5 rounded-full bg-[var(--ink)]" aria-hidden="true" />}
              </GlassCapsule>
            </>
          ) : mode === 'tombstones' ? null : mode === 'manage' ? (
            <>
              <GlassCapsule
                size="sm"
                active={drawer === 'subscribe'}
                aria-expanded={drawer === 'subscribe'}
                disabled={saving}
                onClick={() => {
                  setRadarMenuOpen(false);
                  openDrawer('subscribe');
                }}
              >
                <Plus className="size-3.5" /> 添加订阅
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                disabled={checkingFeedStatus || Boolean(syncingFeedKey) || transport.isDemoMode()}
                onClick={() => void handleCheckIntakeStatus()}
              >
                <RefreshCw className={`size-3.5 ${checkingFeedStatus || fetchingPoolIntake ? 'animate-spin' : ''}`} />
                检查来源状态
              </GlassCapsule>
            </>
          ) : (
            <>
              <GlassCapsule size="sm" active={drawer === 'subscribe'} aria-expanded={drawer === 'subscribe'} disabled={saving}
                onClick={() => { setRadarMenuOpen(false); openDrawer('subscribe'); }}>
                <Plus className="size-3.5" /> 追更
              </GlassCapsule>
              <PrimaryCta size="sm" disabled={syncing || transport.isDemoMode()}
                title={selected || actorName ? `自动检查「${selected?.actor_name || actorName || '当前演员'}」的新作与缺漏` : '自动检查全部追更新作'}
                onClick={() => {
                  const autoMode = effectiveActorId > 0 && selected && !selected.last_sync && selectedActorEntry?.subscription?.mode === 'full_backfill' ? 'full' : 'incremental';
                  void handleSync(autoMode, effectiveActorId, byName);
                }}>
                <RefreshCw className={`size-3.5 ${syncing ? 'animate-spin' : ''}`} /> {selected || actorName ? '更新此演员' : '立即更新'}
              </PrimaryCta>
              {canOpenShelf && isAdmin && <SubscriptionReviewEntries sessionKey={authKey} />}
              <div ref={radarMenuRef} className="relative">
                <GlassCapsule size="sm" dim active={radarMenuOpen} aria-expanded={radarMenuOpen} aria-haspopup="menu"
                  title={canOpenShelf && downloadAttention > 0 ? `更多操作（下载中心 ${reviewSummary}）` : '更多操作'}
                  onClick={() => setRadarMenuOpen((v) => !v)}>
                  <SlidersHorizontal className="size-3.5" />
                  <span>更多</span>
                  {canOpenShelf && downloadAttention > 0 && (
                    <span
                      className="rounded-full bg-[var(--gold)]/20 px-1.5 text-[11px] font-medium text-[var(--gold)] tabular-nums"
                      aria-label={`下载中心 ${reviewSummary}`}
                    >
                      {downloadAttention}
                    </span>
                  )}
                </GlassCapsule>
                {radarMenuOpen ? (
                  <div role="menu" className="absolute right-0 mt-1.5 w-60 max-w-[calc(100vw-1.5rem)] rounded-2xl bg-[var(--bg-raised)]/95 backdrop-blur-xl border border-[var(--stroke-hi)] p-1.5 shadow-2xl z-40 space-y-1 text-xs">
                    {canOpenShelf && (
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setRadarMenuOpen(false);
                          navigate(downloadAttention ? '/downloads?tab=review' : '/downloads');
                        }}
                        className="flex w-full flex-col items-start gap-1 px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 cursor-pointer"
                      >
                        <span className="shrink-0">下载中心</span>
                        {downloadAttention > 0 && (
                          <span className="min-w-0 whitespace-normal break-words text-left text-[11px] text-[var(--gold)] tabular-nums">
                            {reviewSummary}
                          </span>
                        )}
                      </button>
                    )}
                    <button
                      type="button"
                      role="menuitem"
                      disabled={saving}
                      onClick={() => { setRadarMenuOpen(false); openDrawer('import'); }}
                      className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 cursor-pointer disabled:opacity-50"
                    >
                      粘贴番号批量导入
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      disabled={syncing || transport.isDemoMode()}
                      onClick={() => { setRadarMenuOpen(false); void handleSync('full', effectiveActorId, byName); }}
                      className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 cursor-pointer disabled:opacity-50"
                    >
                      {effectiveActorId > 0 || actorName ? '强制全量重查此演员' : '强制全量重查全部'}
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => { setRadarMenuOpen(false); switchTab('tombstones'); }}
                      className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 cursor-pointer"
                    >
                      查看跳过历史
                    </button>
                    {canOpenShelf ? (
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => { setRadarMenuOpen(false); navigate('/radar/shelf'); }}
                        className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 cursor-pointer"
                      >
                        关注与查缺资料
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </>
          )}
        </div>
      </header>

      {/* 订阅工作台主导航：待挑片单 / 演员查缺 / 想看清单 / 订阅管理 + 右侧跳过历史 */}
      {(() => {
        const reviewBadge = typeof poolSummary?.review === 'number' ? poolSummary.review : pendingCount;
        const actorCountBadge = actors.size;
        const wantedBadge =
          typeof poolSummary?.wanted === 'number'
            ? poolSummary.wanted
            : typeof poolRes?.counts?.wanted === 'number'
              ? poolRes.counts.wanted
              : undefined;
        const extFeedCount = quickFeeds.filter((f) => f.channel !== 'actor_radar').length;
        const totalManageCount =
          extFeedCount + actors.size + workSubscriptions.length + creatorSubscriptions.length;
        const isReviewTabActive = mode === 'pool' && stateFilter !== 'wanted';
        const isRadarTabActive = mode === 'radar';
        const isWantedTabActive = mode === 'pool' && stateFilter === 'wanted';
        const isManageTabActive = mode === 'manage';
        const isTombstoneTabActive = mode === 'tombstones';
        return (
          <nav
            aria-label="订阅工作台"
            className="relative flex flex-wrap items-center justify-between gap-2"
          >
            <div
              role="tablist"
              aria-label="订阅雷达主分区"
              className="inline-flex max-w-full items-center gap-1 overflow-x-auto no-scrollbar rounded-full glass-bar edge-light-subtle p-1 text-xs"
            >
              <button
                type="button"
                role="tab"
                aria-selected={isReviewTabActive}
                onClick={() =>
                  switchTab(
                    'pool',
                    mode === 'pool' && stateFilter !== 'wanted' ? stateFilter : 'review',
                  )
                }
                className={`inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1.5 font-medium transition-all whitespace-nowrap ${
                  isReviewTabActive
                    ? 'bg-[var(--accent)] text-[var(--on-accent)] shadow-sm'
                    : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06]'
                }`}
              >
                <span>待挑片单</span>
                {typeof reviewBadge === 'number' && reviewBadge > 0 ? (
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[11px] tabular-nums ${
                      isReviewTabActive ? 'bg-black/20 text-white' : 'bg-[var(--soft)] text-[var(--ink)]'
                    }`}
                  >
                    {reviewBadge}
                  </span>
                ) : null}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={isRadarTabActive}
                onClick={() => switchTab('radar')}
                className={`inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1.5 font-medium transition-all whitespace-nowrap ${
                  isRadarTabActive
                    ? 'bg-[var(--accent)] text-[var(--on-accent)] shadow-sm'
                    : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06]'
                }`}
              >
                <span>演员查缺</span>
                {actorCountBadge > 0 ? (
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[11px] tabular-nums ${
                      isRadarTabActive ? 'bg-black/20 text-white' : 'bg-white/10 text-white/80'
                    }`}
                  >
                    {actorCountBadge}
                  </span>
                ) : null}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={isWantedTabActive}
                onClick={() => switchTab('pool', 'wanted')}
                className={`inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1.5 font-medium transition-all whitespace-nowrap ${
                  isWantedTabActive
                    ? 'bg-[var(--accent)] text-[var(--on-accent)] shadow-sm'
                    : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06]'
                }`}
              >
                <span>想看清单</span>
                {typeof wantedBadge === 'number' && wantedBadge > 0 ? (
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[11px] tabular-nums ${
                      isWantedTabActive ? 'bg-black/20 text-white' : 'bg-white/10 text-white/80'
                    }`}
                  >
                    {wantedBadge}
                  </span>
                ) : null}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={isManageTabActive}
                onClick={() => switchTab('manage')}
                className={`inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1.5 font-medium transition-all whitespace-nowrap ${
                  isManageTabActive
                    ? 'bg-[var(--accent)] text-[var(--on-accent)] shadow-sm'
                    : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06]'
                }`}
              >
                <span>订阅管理</span>
                {totalManageCount > 0 ? (
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[11px] tabular-nums ${
                      isManageTabActive ? 'bg-black/20 text-white' : 'bg-white/10 text-white/80'
                    }`}
                  >
                    {totalManageCount}
                  </span>
                ) : null}
              </button>
            </div>

            <button
              type="button"
              role="tab"
              aria-selected={isTombstoneTabActive}
              onClick={() => switchTab('tombstones')}
              className={`inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3 py-1.5 text-xs transition-all border whitespace-nowrap ${
                isTombstoneTabActive
                  ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.4)] text-[var(--ink)] font-medium'
                  : 'bg-white/[0.03] border-white/[0.08] text-[var(--text-dim)] hover:text-white hover:bg-white/[0.07]'
              }`}
            >
              跳过历史
            </button>
          </nav>
        );
      })()}

      {drawer && (
        <form key={drawer} onSubmit={saveEntry}
          className="glass-card relative p-4 motion-safe:transition-all! motion-safe:duration-200 starting:-translate-y-2 starting:opacity-0">
          <fieldset disabled={saving} className="flex flex-wrap items-center gap-3 text-sm">
            {drawer === 'subscribe' ? <>
              <select aria-label="追更类型" className={inputClass} value={kind} onChange={e => setKind(e.target.value as CreatableRadarKind)}>
                {CREATABLE_KINDS.map(value => <option key={value} value={value}>{kindLabels[value]}</option>)}
              </select>
              <input required aria-label="订阅名称" value={target} onChange={e => setTarget(e.target.value)}
                className={`flex-1 min-w-40 ${inputClass}`} placeholder={KIND_PLACEHOLDERS[kind]} />
              {kind !== 'actor' && <select aria-label="追更范围" className={inputClass} value={policy}
                onChange={e => setPolicy(e.target.value as RadarSubscription['mode'])}>
                <option value="new_only">仅追新作</option>
                <option value="full_backfill">补齐历史</option>
              </select>}
            </> : (
              <textarea rows={3} required aria-label="想看番号或帖子" className={`w-full ${inputClass}`}
                value={post} onChange={e => setPost(e.target.value)} placeholder="粘贴多个番号或整段帖子，自动拆分去重。例如 ABC-123、DEF-456" />
            )}
            <PrimaryCta type="submit" disabled={saving || !(drawer === 'subscribe' ? target : post).trim()}>
              {saving ? (drawer === 'subscribe' ? '保存中…' : '提交中…') : drawer === 'subscribe' ? '保存订阅' : '加入挑选列表'}
            </PrimaryCta>
            <GlassCapsule disabled={saving} onClick={() => setDrawer(null)}>取消</GlassCapsule>
          </fieldset>
          {drawer === 'subscribe' && (
            <p className="mt-2.5 text-xs leading-relaxed text-[var(--text-dim)]">{KIND_HINTS[kind]}</p>
          )}
        </form>
      )}

      {mode === 'pool' && (
        <section ref={poolTop} className="relative min-w-0 space-y-3 scroll-mt-24">
          <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
            <div
              role="tablist"
              aria-label="挑选视图"
              className="flex w-full min-w-0 items-center gap-0.5 overflow-x-auto no-scrollbar rounded-full glass-bar edge-light-subtle px-1 py-0.5 scroll-px-1 text-xs whitespace-nowrap md:w-auto md:flex-1"
            >
              {visiblePoolFilters.map(st => {
                const filteredView = Boolean(channel || poolSearch || age || period || gapActor !== undefined);
                const serverCount = typeof poolRes?.counts?.[st.key || 'all'] === 'number'
                  ? poolRes.counts[st.key || 'all']
                  : undefined;
                const badgeCount = filteredView
                  ? serverCount
                  : serverCount ?? (
                      st.key === 'review'
                        ? poolSummary?.review
                        : st.key === 'recent'
                          ? poolSummary?.recent
                          : st.key === 'wanted'
                            ? poolSummary?.wanted
                            : undefined
                    );
                const active = stateFilter === st.key;
                return (
                  <button
                    key={st.key || 'all'}
                    ref={(el) => { poolTabRefs.current[st.key || 'all'] = el; }}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => selectStateFilter(st.key)}
                    className={`inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 transition-colors ${
                      active
                        ? 'bg-[var(--soft)] font-semibold text-[var(--ink)]'
                        : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06]'
                    }`}
                  >
                    <span>{st.key === '' && gapActor !== undefined ? '常规作品' : st.label}</span>
                    {typeof badgeCount === 'number' && badgeCount > 0 && (
                      <span className="rounded-full bg-[var(--bg-root)]/55 px-1.5 text-[11px] tabular-nums">{badgeCount}</span>
                    )}
                  </button>
                );
              })}
            </div>
            <div className="flex min-w-0 max-w-full flex-wrap items-center justify-between gap-1.5 md:shrink-0 md:flex-nowrap md:justify-end">
              <div role="group" aria-label="浏览方式" className="glass-bar inline-flex items-center gap-0.5 rounded-full p-0.5 text-xs">
                <button
                  type="button"
                  aria-pressed={poolView === 'cards'}
                  onClick={() => changePoolView('cards')}
                  className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 transition-colors whitespace-nowrap ${
                    poolView === 'cards' ? 'bg-[var(--soft)] font-medium text-[var(--ink)]' : 'text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  <LayoutGrid className="size-3.5" /> 卡片
                </button>
                <button
                  type="button"
                  aria-pressed={poolView === 'swipe'}
                  onClick={() => changePoolView('swipe')}
                  className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 transition-colors whitespace-nowrap ${
                    poolView === 'swipe' ? 'bg-[var(--soft)] font-medium text-[var(--ink)]' : 'text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  <GalleryHorizontalEnd className="size-3.5" /> 滑卡
                </button>
              </div>
              <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5 md:shrink-0 md:flex-nowrap">
                {stateFilter === 'wanted' && !transport.isDemoMode() && !bossMode && (
                  <GlassCapsule
                    size="sm"
                    disabled={recheckingWanted || busy}
                    title="对已发售但暂缺匹配源的想看作品执行一次全网复查（每部 6 小时冷却）"
                    onClick={() => void handleRecheckWanted()}
                  >
                    <RefreshCw className={`size-3.5 ${recheckingWanted ? 'animate-spin' : ''}`} />
                    {recheckingWanted ? '复查中…' : '复查缺源想看'}
                  </GlassCapsule>
                )}
                <GlassCapsule size="sm" active={filtersOpen} aria-expanded={filtersOpen} disabled={busy}
                  onClick={() => setFiltersOpen(v => !v)}>
                  <SlidersHorizontal className="size-3.5" />
                  <span>筛选</span>
                  {Boolean(age || period || channel || ['recent', 'history', 'folded_compilation'].includes(stateFilter) || preferEdition === 'cracked') && (
                    <span className="size-1.5 rounded-full bg-[var(--ink)]" aria-hidden="true" />
                  )}
                </GlassCapsule>
                <GlassCapsule size="sm" active={batchActive} aria-pressed={batchActive} disabled={busy}
                  onClick={() => {
                    if (batchActive) exitBatch();
                    else {
                      changePoolView('cards');
                      setBatchMode(true);
                    }
                  }}>批量</GlassCapsule>
                <GlassIconButton round className="!w-8 !h-8 shrink-0" title="刷新列表" aria-label="刷新列表" disabled={refreshingPool || transport.isDemoMode() || bossMode}
                  onClick={() => {
                    setReviewedIds([]);
                    void Promise.all([refetchPool(), refetchChannels()]);
                  }}>
                  <RefreshCw className={`size-3.5 ${refreshingPool ? 'animate-spin' : ''}`} />
                </GlassIconButton>
              </div>
            </div>
          </div>

          {/* 一等公民「订阅来源」横向快切条（无需点开筛选即可一眼看清每部新片的订阅来路并 1 键切换） */}
          {!poolSearch && (() => {
            const externalFeeds = quickFeeds.filter((f) => f.channel !== 'actor_radar');
            const actorRadarChannel = poolChannels.find((c) => c.channel === 'actor_radar');
            const actorRadarCount =
              poolRes?.source_counts?.actor_radar ??
              (typeof actorRadarChannel?.pending_count === 'number' ? actorRadarChannel.pending_count : undefined);
            const fallbackExtraChannels = poolChannels.filter(
              (c) =>
                c.channel !== 'actor_radar' &&
                !externalFeeds.some((f) => f.channel === c.channel || f.key === c.channel) &&
                (channel === c.channel || (typeof c.pending_count === 'number' && c.pending_count > 0) || (poolRes?.source_counts?.[c.channel] ?? 0) > 0),
            );
            const activeFeedObj = externalFeeds.find((f) => f.key === channel) ?? focusedQuickFeed;
            const canSyncFocused = Boolean(activeFeedObj?.sync?.can_sync);
            return (
              <div className="flex items-center gap-2 rounded-2xl border border-white/[0.07] bg-white/[0.025] px-3 py-2 text-xs min-w-0">
                <span className="shrink-0 text-[11px] font-medium text-[var(--text-faint)]">订阅来源</span>
                <div className="flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto no-scrollbar py-0.5">
                  <GlassCapsule
                    size="sm"
                    active={!channel}
                    aria-pressed={!channel}
                    className="shrink-0"
                    onClick={() => {
                      setFeedQuery('');
                      selectChannel('');
                    }}
                  >
                    <span>全部来源</span>
                    {typeof poolRes?.source_counts?.all === 'number' ? (
                      <span className="rounded-full bg-white/10 px-1.5 text-[10.5px] tabular-nums">
                        {poolRes.source_counts.all}
                      </span>
                    ) : null}
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    active={channel === 'actor_radar'}
                    aria-pressed={channel === 'actor_radar'}
                    className="shrink-0"
                    onClick={() => selectChannel(channel === 'actor_radar' ? '' : 'actor_radar')}
                  >
                    <span>演员追更</span>
                    {typeof actorRadarCount === 'number' && actorRadarCount > 0 ? (
                      <span className="rounded-full bg-white/10 px-1.5 text-[10.5px] tabular-nums">
                        {actorRadarCount}
                      </span>
                    ) : null}
                  </GlassCapsule>
                  {externalFeeds.map((feed) => {
                    const feedLabel = sanitizeSourceLabel(feed.label) || '订阅来源';
                    const active = channel === feed.key;
                    const count = poolRes?.source_counts ? poolRes.source_counts[feed.key] : undefined;
                    const health = normalizeSourceHealth(feed.sync?.health);
                    const hasIssue = Boolean(
                      (health && health.status !== 'ok') ||
                        (!health && (feed.sync?.last_error || feed.sync?.last_status === 'error' || feed.sync?.last_status === 'failed')),
                    );
                    return (
                      <GlassCapsule
                        key={`strip-${feed.key}`}
                        size="sm"
                        active={active}
                        aria-pressed={active}
                        className="shrink-0 max-w-full"
                        onClick={() => {
                          if (!active && feed.key && feedLabel) {
                            setFeedLabels((prev) =>
                              prev[feed.key] === feedLabel ? prev : { ...prev, [feed.key]: feedLabel },
                            );
                          }
                          selectChannel(active ? '' : feed.key);
                        }}
                      >
                        {hasIssue ? (
                          <span className="size-1.5 rounded-full bg-[var(--gold)] shrink-0" aria-hidden="true" />
                        ) : null}
                        <span className="max-w-40 truncate">{feedLabel}</span>
                        {typeof count === 'number' && count > 0 ? (
                          <span className="rounded-full bg-white/10 px-1.5 text-[10.5px] tabular-nums">{count}</span>
                        ) : null}
                      </GlassCapsule>
                    );
                  })}
                  {fallbackExtraChannels.map((ch) => {
                    const count = poolRes?.source_counts?.[ch.channel] ?? ch.pending_count;
                    return (
                      <GlassCapsule
                        key={`strip-ch-${ch.channel}`}
                        size="sm"
                        active={channel === ch.channel}
                        aria-pressed={channel === ch.channel}
                        className="shrink-0"
                        onClick={() => selectChannel(channel === ch.channel ? '' : ch.channel)}
                      >
                        <span className="max-w-36 truncate">{channelLabel(ch.channel, ch.name)}</span>
                        {typeof count === 'number' && count > 0 ? (
                          <span className="rounded-full bg-white/10 px-1.5 text-[10.5px] tabular-nums">{count}</span>
                        ) : null}
                      </GlassCapsule>
                    );
                  })}
                </div>
                {canOpenShelf && !transport.isDemoMode() && !bossMode ? (
                  <div className="flex shrink-0 items-center gap-1.5">
                    {canSyncFocused && activeFeedObj ? (
                      <GlassCapsule
                        size="sm"
                        disabled={Boolean(syncingFeedKey) || checkingFeedStatus}
                        title={`立即同步「${sanitizeSourceLabel(activeFeedObj.label) || '当前订阅来源'}」`}
                        onClick={() => void handleSyncIntakeFeed(activeFeedObj)}
                      >
                        <RefreshCw className={`size-3 ${syncingFeedKey === activeFeedObj.key ? 'animate-spin' : ''}`} />
                        <span className="hidden sm:inline">同步来源</span>
                      </GlassCapsule>
                    ) : (
                      <GlassCapsule
                        size="sm"
                        disabled={checkingFeedStatus || fetchingPoolIntake}
                        title="核对全部订阅来源最新状态"
                        onClick={() => void handleCheckIntakeStatus()}
                      >
                        <RefreshCw className={`size-3 ${checkingFeedStatus || fetchingPoolIntake ? 'animate-spin' : ''}`} />
                        <span className="hidden sm:inline">核对来源</span>
                      </GlassCapsule>
                    )}
                  </div>
                ) : null}
              </div>
            );
          })()}

          {stateFilter === 'wanted' && canDownloadAccess && !transport.isDemoMode() && !bossMode && (() => {
            const readyWantedIds = poolItems.filter((it) => {
              if (it.delivery && it.delivery.state !== 'failed') return false;
              if (it.target_met) return false;
              if ((it.work?.jobs?.length ?? 0) > 0) return false;
              if (it.work?.stage === 'queued' || it.work?.stage === 'verify') return false;
              if (it.work?.resource_state && it.work.resource_state !== 'ready') return false;
              const links = resolveCardResources(it);
              return links.length > 0 || (it.work?.resource_count ?? 0) > 0;
            }).map((it) => it.id);
            const allReadyCount = Math.max(readyWantedIds.length, poolRes?.ready_wanted_count ?? 0);
            if (allReadyCount <= 0) return null;
            const services = liveChoices?.services ?? [];
            const needPickProvider = !defaultRouteSummary.ready && services.length > 1;
            const showAllBtn = allReadyCount > readyWantedIds.length;
            return (
              <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-[rgba(245,196,105,0.38)] bg-[rgba(245,196,105,0.09)] px-3.5 py-2.5 text-xs">
                <div className="flex items-center gap-2 text-white">
                  <Zap className="size-4 shrink-0 text-[var(--gold)]" />
                  <span>
                    {readyWantedIds.length > 0 && showAllBtn ? (
                      <>
                        当前页发现 <strong className="text-[var(--gold)] tabular-nums">{readyWantedIds.length}</strong> 部（全部想看共{' '}
                        <strong className="text-[var(--gold)] tabular-nums">{allReadyCount}</strong> 部）已有可用资源但尚未下载的想看影片，可一键发往云盘（自动去重）。
                      </>
                    ) : readyWantedIds.length === 0 ? (
                      <>
                        全部想看中共有 <strong className="text-[var(--gold)] tabular-nums">{allReadyCount}</strong> 部已有可用资源但尚未下载的影片，可直接一键全部发往云盘（自动去重）。
                      </>
                    ) : (
                      <>
                        当前页发现 <strong className="text-[var(--gold)] tabular-nums">{readyWantedIds.length}</strong> 部已有可用资源但尚未下载的想看影片，可直接一键发往云盘（自动去重）。
                      </>
                    )}
                    {needPickProvider && !batchDispatchProvider && (
                      <span className="ml-1.5 text-[var(--gold)]">
                        未设默认去向，请先在右侧选择云盘或{' '}
                        <button
                          type="button"
                          onClick={() => navigate('/downloads?settings=1')}
                          className="cursor-pointer underline hover:text-white"
                        >
                          设置默认去向
                        </button>
                      </span>
                    )}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {services.length > 1 && (
                    <select
                      aria-label="选择批量发往的目标云盘"
                      value={batchDispatchProvider}
                      onChange={(e) => setBatchDispatchProvider(e.target.value)}
                      className={`h-8 rounded-full border px-3 text-xs text-white outline-none transition ${
                        needPickProvider && !batchDispatchProvider
                          ? 'border-[rgba(245,196,105,0.72)] bg-[rgba(245,196,105,0.16)]'
                          : 'border-[var(--stroke)] bg-[var(--bg-root)]'
                      }`}
                    >
                      <option value="">
                        {defaultRouteSummary.ready ? `按默认去向（${defaultRouteSummary.summary}）` : '选择目标云盘…'}
                      </option>
                      {services.map((svc) => (
                        <option key={svc.id} value={svc.id}>
                          发往 {svc.name}
                        </option>
                      ))}
                    </select>
                  )}
                  {readyWantedIds.length > 0 && showAllBtn && (
                    <GlassCapsule
                      size="sm"
                      disabled={Boolean(dispatchingReadyWanted) || busy}
                      onClick={() => void handleDispatchReadyWanted('page', readyWantedIds)}
                    >
                      <Download className="size-3.5" />
                      {dispatchingReadyWanted === 'page' ? '正在发送当前页…' : `仅当前页（${readyWantedIds.length} 部）`}
                    </GlassCapsule>
                  )}
                  <PrimaryCta
                    size="sm"
                    disabled={Boolean(dispatchingReadyWanted) || busy}
                    onClick={() =>
                      void handleDispatchReadyWanted(
                        showAllBtn || readyWantedIds.length === 0 ? 'all' : 'page',
                        showAllBtn || readyWantedIds.length === 0 ? undefined : readyWantedIds,
                      )
                    }
                  >
                    <Download className="size-3.5" />
                    {dispatchingReadyWanted === 'all'
                      ? '正在发送全部页…'
                      : dispatchingReadyWanted === 'page'
                        ? '正在发往云盘…'
                        : showAllBtn || readyWantedIds.length === 0
                          ? `全部页一键发往云盘（${allReadyCount} 部）`
                          : `一键发往云盘（${readyWantedIds.length} 部）`}
                  </PrimaryCta>
                </div>
              </div>
            );
          })()}
          {gapActor !== undefined && (
            <div className="flex flex-wrap items-center gap-2 rounded-2xl bg-[var(--soft)] px-3 py-2 text-sm">
              <strong className="min-w-0 break-all">{poolRes?.scope?.actor || (gapActor ? '这位演员' : '全部追更')} · 缺片</strong>
              {poolRes?.scope && <>
                <span>共 {poolRes.scope.total} 部 · 常规作品 {poolRes.scope.visible} 部</span>
                {poolRes.scope.folded > 0 && <GlassCapsule size="sm" onClick={() => setSearchParams({ state:'folded_compilation', gaps:String(gapActor) }, { replace:true })}>查看折叠的 {poolRes.scope.folded} 部</GlassCapsule>}
                {poolRes.scope.excluded > 0 && <span>{poolRes.scope.excluded} 部尚未进入挑选或已处理，可回追更核对</span>}
              </>}
              <GlassCapsule size="sm" onClick={() => navigate('/radar?mode=radar' + (gapActor ? '&actor_id=' + gapActor : ''))}>返回追更</GlassCapsule>
              <GlassCapsule size="sm" onClick={() => changeFacet('reset')}>退出缺片筛选</GlassCapsule>
            </div>
          )}
          {filtersOpen && !poolSearch && (
          <div className="glass-card p-3 space-y-2.5">
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-dim)]">
            <select aria-label="首次发现时间" className="rounded-full bg-[var(--bg-root)] px-3 py-2" value={age} onChange={e => changeFacet('age', e.target.value)}>
              <option value="">不限发现时间</option><option value="1">今天发现</option><option value="7">近 7 天发现</option><option value="30">近 30 天发现</option>
            </select>
            <select aria-label="发行时间" className="rounded-full bg-[var(--bg-root)] px-3 py-2" value={period} onChange={e => changeFacet('release', e.target.value)}>
              <option value="">不限发行时间</option><option value="recent">近 180 天发行</option><option value="past">往期作品</option><option value="future">即将发行</option><option value="unknown">发行时间未知</option>
            </select>
            <select aria-label="更多挑选视图" className="rounded-full bg-[var(--bg-root)] px-3 py-2" value={['recent','history','folded_compilation'].includes(stateFilter) ? stateFilter : ''} onChange={e => selectStateFilter(e.target.value)}>
              <option value="">常规列表</option><option value="recent">订阅更新</option><option value="history">往期补齐</option><option value="folded_compilation">已折叠合集 · {foldedCount}</option>
            </select>
            {(age || period) && <GlassCapsule size="sm" onClick={() => changeFacet('reset')}>清除全部条件</GlassCapsule>}
            {stateFilter === 'recent' && <span>日常同步发现的作品或版本更新，含已处理作品。查看全部缺片提醒请从追更进入。</span>}
            {stateFilter === 'history' && <span>首次同步或补查时找到的作品，与发行时间无关。</span>}
          </div>

          {/* 来源快切（自然换行不裁切，超多来源支持展开）+ 版本与一键下载控制条 */}
          <div className="min-w-0 space-y-2">
            {(() => {
              const extraChannels = poolChannels.filter(
                ch => channel === ch.channel || (typeof ch.pending_count === 'number' && ch.pending_count > 0),
              );
              const candidates = quickFeeds.filter(f => feedQuery.trim()
                ? f.label.toLocaleLowerCase().includes(feedQuery.trim().toLocaleLowerCase())
                : f.channel !== 'actor_radar' || f.key === channel);
              const MAX_VISIBLE_FEEDS = 5;
              const needFold = !showAllQuickFeeds && candidates.length > MAX_VISIBLE_FEEDS;
              const visibleFeeds = needFold
                ? (() => {
                    const base = candidates.slice(0, MAX_VISIBLE_FEEDS);
                    const extras: PoolIntakeFeed[] = [];
                    if (channel && !base.some(f => f.key === channel)) {
                      const activeFeed = candidates.find(f => f.key === channel);
                      if (activeFeed) extras.push(activeFeed);
                    }
                    if (
                      !feedQuery && focusedQuickFeed &&
                      !base.some(f => f.key === focusedQuickFeed.key) &&
                      !extras.some(f => f.key === focusedQuickFeed.key)
                    ) {
                      extras.push(focusedQuickFeed);
                    }
                    return extras.length ? [...base, ...extras] : base;
                  })()
                : candidates;
              const hiddenFeedCount = Math.max(0, candidates.length - visibleFeeds.length);

              return (
                <div
                  role="group"
                  aria-label="快捷来源筛选"
                  className="flex min-w-0 flex-wrap items-center gap-1.5 py-0.5 text-xs"
                >
                  <GlassCapsule size="sm" active={!channel} aria-pressed={!channel} className="shrink-0" onClick={() => {setFeedQuery(''); selectChannel('');}}>
                    全部来源 {poolRes?.source_counts?.all ?? ''}
                  </GlassCapsule>
                  {quickFeeds.some(f => f.channel === 'actor_radar') && <select aria-label="选择演员来源" className="max-w-full rounded-full bg-[var(--bg-root)] px-3 py-2" value={quickFeeds.some(f => f.channel === 'actor_radar' && f.key === channel) ? channel : ''} onChange={e => selectChannel(e.target.value)}>
                    <option value="">演员追更</option>
                    {quickFeeds.filter(f => f.channel === 'actor_radar' && (!feedQuery.trim() || f.key === channel || f.label.toLocaleLowerCase().includes(feedQuery.trim().toLocaleLowerCase()))).map(f => <option key={f.key} value={f.key}>{sanitizeSourceLabel(f.label).replace(/^演员追更\s*·\s*/, '')} · {poolRes?.source_counts ? poolRes.source_counts[f.key] ?? 0 : '—'}</option>)}
                  </select>}
                  {quickFeeds.length > 6 && <input type="search" aria-label="搜索来源或演员" placeholder="搜索来源或演员" className="max-w-full rounded-full bg-[var(--soft)] px-3 py-2" value={feedQuery} onChange={e => setFeedQuery(e.target.value)} />}
                  {visibleFeeds.map((feed) => {
                    const feedLabel = sanitizeSourceLabel(feed.label) || '订阅来源';
                    const active = channel === feed.key;
                    const badge = poolRes?.source_counts ? poolRes.source_counts[feed.key] ?? 0 : null;
                    const health = normalizeSourceHealth(feed.sync?.health);
                    const info = health ? describeSourceHealth(health) : null;
                    const legacyContinuing = feed.sync?.last_status === 'continuing' || /系统将接着查|无需重试/.test(String(feed.sync?.last_error || ''));
                    const legacyErr = !health && !legacyContinuing && Boolean(
                      feed.sync?.last_error || feed.sync?.last_status === 'error' || feed.sync?.last_status === 'failed',
                    );
                    const legacyOkAt = !health ? (feed.sync?.last_ok_at || '') : '';
                    const legacyStale = !health && feed.sync?.kind === 'plugin_job' && !legacyErr && Boolean(legacyOkAt) && isFeedLegacyStale(legacyOkAt, feed.sync?.sla_minutes);
                    const historyCount = typeof feed.history_count === 'number' && feed.history_count > 0
                      ? Math.trunc(feed.history_count)
                      : 0;
                    const suffixText = info
                      ? (info.status !== 'ok' ? info.shortLabel : info.sourceOkRel)
                      : legacyErr
                        ? '异常'
                        : legacyOkAt
                          ? formatHealthRelativeTime(legacyOkAt)
                          : '';
                    const suffixTone = info
                      ? (info.status === 'ok'
                        ? 'text-[var(--text-dim)]'
                        : info.tone === 'danger'
                          ? 'text-[var(--danger)] font-medium'
                          : info.tone === 'info'
                            ? 'text-[var(--ink)] font-medium'
                            : 'text-[var(--gold)] font-medium')
                      : legacyErr
                        ? 'text-[var(--danger)] font-medium'
                        : legacyStale
                          ? 'text-[var(--gold)]'
                          : 'text-[var(--text-dim)]';
                    const tipParts = info
                      ? [
                          feedLabel,
                          info.statusLabel,
                          info.sourceOkClock ? `来源更新：${info.sourceOkClock}` : '还没有获取到完整清单',
                          info.summary,
                          historyCount > 0 ? `往期补齐 ${historyCount} 部` : '',
                          formatFeedScheduleLabel(feed.sync?.schedule_mode, feed.sync?.sla_minutes),
                        ].filter(Boolean)
                      : [
                          feedLabel,
                          legacyErr ? (sanitizeHealthText(feed.sync?.last_error) || '上次同步未完成') : '',
                          legacyOkAt
                            ? `上次同步成功：${formatHealthClock(legacyOkAt)}`
                            : feed.sync?.last_sync_at
                              ? `最近检查：${formatHealthClock(feed.sync.last_sync_at)}`
                              : feed.last_seen
                                ? `最近记录：${formatHealthClock(feed.last_seen)}`
                                : '尚未同步',
                          !legacyErr ? sanitizeHealthText(feed.sync?.last_summary) : '',
                          historyCount > 0 ? `往期补齐 ${historyCount} 部` : '',
                          formatFeedScheduleLabel(feed.sync?.schedule_mode, feed.sync?.sla_minutes),
                        ].filter(Boolean);
                    return (
                      <GlassCapsule
                        key={feed.key}
                        size="sm"
                        active={active}
                        aria-pressed={active}
                        title={tipParts.join(' · ')}
                        className="shrink-0 max-w-full"
                        onClick={() => {
                          if (!active && feed.key && feedLabel) {
                            setFeedLabels(prev => (prev[feed.key] === feedLabel ? prev : { ...prev, [feed.key]: feedLabel }));
                          }
                          selectChannel(active ? '' : feed.key);
                        }}
                      >
                        <span className="max-w-44 truncate">{feedLabel}</span>
                        {badge !== null && (
                          <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums">{badge}</span>
                        )}
                        {suffixText && (
                          <span className={`text-[10px] ${suffixTone}`}>
                            {suffixText}
                          </span>
                        )}
                      </GlassCapsule>
                    );
                  })}
                  {extraChannels.map(ch => (
                    <GlassCapsule
                      key={ch.channel}
                      size="sm"
                      active={channel === ch.channel}
                      aria-pressed={channel === ch.channel}
                      className="shrink-0 max-w-full"
                      onClick={() => selectChannel(channel === ch.channel ? '' : ch.channel)}
                    >
                      <span className="max-w-36 truncate">{channelLabel(ch.channel, ch.name)}</span>
                      {poolRes?.source_counts && (
                        <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums">{poolRes.source_counts[ch.channel] ?? 0}</span>
                      )}
                    </GlassCapsule>
                  ))}
                  {hiddenFeedCount > 0 ? (
                    <GlassCapsule size="sm" dim className="shrink-0" onClick={() => setShowAllQuickFeeds(true)}>
                      展开其余 {hiddenFeedCount} 个来源
                    </GlassCapsule>
                  ) : showAllQuickFeeds && candidates.length > MAX_VISIBLE_FEEDS ? (
                    <GlassCapsule size="sm" dim className="shrink-0" onClick={() => setShowAllQuickFeeds(false)}>
                      收起来源
                    </GlassCapsule>
                  ) : null}
                </div>
              );
            })()}

            {!bossMode && !transport.isDemoMode() && (
              <div className="flex max-w-full flex-wrap items-center gap-2">
                <div className="inline-flex max-w-full flex-wrap items-center gap-2 rounded-2xl sm:rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2.5 py-1 text-xs">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={preferEdition === 'cracked'}
                    title={preferEdition === 'cracked'
                      ? '已开启只要破解版：有破解源才直接下载，仅有普通源时转为「等破解源」'
                      : '点击切换为「只要破解版」，避免仅有普通源时误下普通版'}
                    onClick={togglePreferEdition}
                    className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 font-medium transition-colors ${
                      preferEdition === 'cracked'
                        ? 'bg-[var(--gold)]/20 text-[var(--gold)]'
                        : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                    }`}
                  >
                    <Sparkles className="size-3" />
                    <span>{preferEdition === 'cracked' ? '只要破解版' : '版本：不限'}</span>
                  </button>
                  {canDownloadAccess && (
                    <>
                      <span className="hidden sm:inline-block h-3 w-px bg-[var(--stroke)]" aria-hidden="true" />
                      {defaultRouteSummary.ready ? (
                        <>
                          <button
                            type="button"
                            role="switch"
                            aria-checked={quickDownloadPref}
                            onClick={toggleQuickDownloadPref}
                            className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full px-2 py-0.5 font-medium transition-colors ${
                              quickDownloadPref
                                ? 'bg-[var(--soft)] text-[var(--ink)]'
                                : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                            }`}
                          >
                            <Zap className={`size-3.5 ${quickDownloadPref ? 'text-[var(--gold)]' : ''}`} />
                            <span>{quickDownloadPref ? '点「要」自动进下载' : '仅标想看'}</span>
                          </button>
                          {quickDownloadPref && (
                            <span className="max-w-56 truncate text-[11px] text-[var(--text-dim)]" title={defaultRouteSummary.summary}>
                              {defaultRouteSummary.summary}
                            </span>
                          )}
                          <button
                            type="button"
                            onClick={() => navigate('/downloads?settings=1')}
                            className="cursor-pointer text-[11px] text-[var(--ink)] hover:underline"
                          >
                            去向
                          </button>
                        </>
                      ) : (
                        <>
                          <span className="text-[11px] text-[var(--text-dim)]">未设默认下载服务（点「要」先加入想看）</span>
                          <button
                            type="button"
                            onClick={() => navigate('/downloads?settings=1')}
                            className="cursor-pointer text-[11px] text-[var(--ink)] hover:underline"
                          >
                            去连接
                          </button>
                        </>
                      )}
                    </>
                  )}
                </div>
              </div>
            )}
          </div>

          {!bossMode && !transport.isDemoMode() && focusedQuickFeed?.sync && (
            <details key={channel} className="border-t border-[var(--stroke)] pt-2">
              <summary className="cursor-pointer text-xs text-[var(--text-dim)] hover:text-white">同步状态与来源管理 · {sanitizeSourceLabel(focusedQuickFeed.label)}</summary>
            <div className="mt-2">
            <FeedSyncStatus
              feed={focusedQuickFeed}
              otherIssueFeeds={otherQuickIssueFeeds}
              onSelectFeed={(feedKey, label) => {
                if (feedKey && label) {
                  setFeedLabels(prev => (prev[feedKey] === label ? prev : { ...prev, [feedKey]: label }));
                }
                selectChannel(feedKey);
              }}
              onOpenUnresolved={() => {
                setMoreOpen(false);
                setCluesOpen(true);
              }}
              onCheckStatus={() => void handleCheckIntakeStatus()}
              checkingStatus={checkingFeedStatus || fetchingPoolIntake}
              onSyncNow={(f) => void handleSyncIntakeFeed(f)}
              syncing={syncingFeedKey === focusedQuickFeed.key}
              onToggleSchedule={(f) => void handleToggleFeedSchedule(f)}
              scheduleBusy={Boolean(syncingFeedKey)}
              resetKey={`${authKey}:${channel}`}
            />
            </div>
            </details>
          )}
          </div>
          )}

          {stateFilter === 'folded_compilation' && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--gold)]/25 bg-[var(--gold)]/8 px-3 py-2 text-xs text-[var(--text-dim)]">
              <span>这里集中收纳系统自动识别的合集、特典、重发版与多演员拼盘，不会打扰「待挑选」。若发现误折，点卡片「移回待挑选」即可恢复。</span>
            </div>
          )}

          {/* 独立可折叠的「核对来源 / 待核对线索」面板：仅在点右上角「核对来源」时展开 */}
          {cluesOpen && (
            <div ref={workSourcesAnchorRef} className="glass-card space-y-2.5 p-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-[var(--text-primary)]">来源核对与待确认线索</span>
                <button
                  type="button"
                  onClick={() => setCluesOpen(false)}
                  className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-[var(--text-dim)] hover:text-[var(--ink)]"
                >
                  <span>收起</span>
                  <X className="size-3.5" />
                </button>
              </div>
              <WorkSources
                open={cluesOpen && mode === 'pool'}
                enabled={canOpenShelf && !bossMode}
                authKey={authKey}
                serverBase={transportCfg.serverBase}
                selectedChannel={channel}
                showFeeds={false}
                showClues={true}
                conflictCount={conflictCount}
                issuesCount={issuesCount}
                onSelectFeed={(feedKey, label) => {
                  if (feedKey && label) {
                    setFeedLabels(prev => (prev[feedKey] === label ? prev : { ...prev, [feedKey]: label }));
                  }
                  selectChannel(feedKey);
                }}
                onOpenConflicts={() => {
                  selectStateFilter('needs_review');
                  setCluesOpen(false);
                }}
                onConfirmed={() => {
                  void refreshPoolAndRadar();
                }}
                onMutated={() => {
                  void refreshPoolAndRadar();
                }}
                pushToast={pushToast}
              />
            </div>
          )}

          {(channel || poolSearch || age || period) && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              {channel && (
                <button
                  type="button"
                  onClick={() => selectChannel('')}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-[var(--soft)] px-2.5 py-0.5 text-[var(--ink)]"
                >
                  <span className="max-w-44 truncate">来源：{resolveActiveChannelLabel(channel)}</span>
                  <X className="size-3 shrink-0" />
                </button>
              )}
              {poolSearch && (
                <button
                  type="button"
                  onClick={() => {
                    const nextState = stateFilter === 'all' ? 'review' : stateFilter;
                    setOffset(0); setQuery(''); setPoolSearch(''); setReviewedIds([]); exitBatch();
                    if (nextState !== stateFilter) setStateFilter(nextState);
                    syncPicksUrl('pool', nextState, channel);
                  }}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-[var(--soft)] px-2.5 py-0.5 text-[var(--ink)]"
                >
                  <span className="max-w-44 truncate">搜索：{poolSearch}</span>
                  <X className="size-3" />
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  const nextState = stateFilter === 'all' && poolSearch ? 'review' : stateFilter;
                  setOffset(0); setQuery(''); setPoolSearch(''); setChannel(''); setReviewedIds([]); exitBatch();
                  if (nextState !== stateFilter) setStateFilter(nextState);
                  if (age || period) {
                    const next = new URLSearchParams({ state: nextState || 'review' });
                    setSearchParams(next, { replace: true });
                  } else {
                    syncPicksUrl('pool', nextState, '');
                  }
                }}
                className="cursor-pointer px-1 text-[var(--text-dim)] hover:text-[var(--ink)]"
              >
                清除条件
              </button>
            </div>
          )}

          {/* 按需展开的搜索、来源筛选与扩展工具区（折叠时保持 0 高度且不卸载私有插件挂载点） */}
          <div className={moreOpen ? 'glass-card space-y-3 p-3 text-xs' : 'hidden'}>
            <form className="flex items-center gap-2" onSubmit={e => {
              e.preventDefault();
              if (busy) return;
              setOffset(0); setPoolSearch(query.trim()); setReviewedIds([]); exitBatch();
            }}>
              <input type="search" aria-label="搜索挑选列表" placeholder="搜番号、片名或演员" maxLength={96}
                className="min-w-0 flex-1 text-sm bg-[var(--bg-raised)] rounded-xl border border-[var(--stroke)] px-3 py-1.5"
                value={query} onChange={e => { setQuery(e.target.value); if (!e.target.value) {
                  setOffset(0); setPoolSearch(''); setReviewedIds([]); exitBatch();
                }}}/>
              <GlassCapsule size="sm" type="submit" disabled={busy} className="shrink-0 whitespace-nowrap">
                <Search className="size-3.5 shrink-0" />
                <span>搜索</span>
              </GlassCapsule>
            </form>

            <div data-testid="pool-channels-bar" className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--stroke)] pt-2.5">
              <div role="group" aria-label="来源筛选" className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
                <GlassCapsule size="sm" active={!channel} aria-pressed={!channel} onClick={() => selectChannel('')}>全部来源</GlassCapsule>
                {poolChannels.map(ch => (
                  <GlassCapsule key={ch.channel} size="sm" active={channel === ch.channel} aria-pressed={channel === ch.channel}
                    onClick={() => selectChannel(ch.channel)} className={ch.enabled ? 'shrink-0' : 'shrink-0 opacity-60'}>
                    {ch.dispatch_mode === 'auto_push' && <Zap className="size-3 text-[var(--gold)]" aria-label="自动加入想看" />}
                    <span className="max-w-36 truncate">{channelLabel(ch.channel, ch.name)}</span>
                    {ch.pending_count != null && <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums">
                      {ch.pending_count}
                    </span>}
                  </GlassCapsule>
                ))}
                {isAdmin && !transport.isDemoMode() && (
                  <GlassCapsule size="sm" data-testid="btn-create-subpool" active={createPoolOpen} aria-expanded={createPoolOpen}
                    className="shrink-0" onClick={() => {
                      setDrawer(null);
                      setPolicyOpen(false);
                      setCreatePoolOpen(v => !v);
                    }}>
                    <Plus className="size-3.5" /> 新增来源分组
                  </GlassCapsule>
                )}
              </div>
              {activeChannelObj && !activeChannelObj.read_only && <GlassCapsule size="sm" className="shrink-0" active={policyOpen} aria-expanded={policyOpen}
                onClick={() => {
                  setDrawer(null);
                  setCreatePoolOpen(false);
                  setPolicyOpen(v => !v);
                }}>
                <SlidersHorizontal className="size-3.5" /> 规则
              </GlassCapsule>}
            </div>

            <div>
              <WorkSources
                open={moreOpen && mode === 'pool'}
                enabled={canOpenShelf && !bossMode}
                authKey={authKey}
                serverBase={transportCfg.serverBase}
                selectedChannel={channel}
                showFeeds={true}
                showClues={false}
                conflictCount={conflictCount}
                issuesCount={issuesCount}
                onSelectFeed={(feedKey, label) => {
                  if (feedKey && label) {
                    setFeedLabels(prev => (prev[feedKey] === label ? prev : { ...prev, [feedKey]: label }));
                  }
                  selectChannel(feedKey);
                }}
                onOpenConflicts={() => {
                  selectStateFilter('needs_review');
                  setMoreOpen(false);
                }}
                onFeedsLoaded={(loadedFeeds: PoolIntakeFeed[]) => {
                  setFeedLabels(prev => {
                    let changed = false;
                    const next = { ...prev };
                    for (const f of loadedFeeds) {
                      const clean = (f.label || '').trim();
                      if (f.key && clean && !isFeedChannel(clean) && next[f.key] !== clean) {
                        next[f.key] = clean;
                        changed = true;
                      }
                    }
                    return changed ? next : prev;
                  });
                }}
                onConfirmed={() => {
                  void refreshPoolAndRadar();
                }}
                onMutated={() => {
                  void refreshPoolAndRadar();
                }}
                pushToast={pushToast}
              />
            </div>

            <div className="flex flex-wrap items-center gap-1.5 border-t border-[var(--stroke)] pt-2.5">
              <PoolReviewAutoToggle controller={poolReview} disabled={busy || bossMode || poolError} />
              <GlassCapsule size="sm" dim onClick={() => switchTab('tombstones')}>跳过历史</GlassCapsule>
              <GlassCapsule size="sm" active={drawer === 'subscribe'} aria-expanded={drawer === 'subscribe'} disabled={saving}
                onClick={() => openDrawer('subscribe')}>
                <Plus className="size-3.5" /> 新增追更
              </GlassCapsule>
              <GlassCapsule size="sm" active={drawer === 'import'} aria-expanded={drawer === 'import'} disabled={saving}
                onClick={() => openDrawer('import')}>
                <Plus className="size-3.5" /> 粘贴番号
              </GlassCapsule>
              <ArrivalsEntry variant="radar" />
              {canOpenShelf && <GlassCapsule size="sm" onClick={() => navigate(!choices.isError && choices.data?.attention ? '/downloads?tab=review' : '/downloads')}>
                下载中心{!choices.isError && Boolean(choices.data?.attention) && (
                  <span className="text-[var(--gold)] ml-1.5">{reviewSummary}</span>
                )}
              </GlassCapsule>}
              {canOpenShelf && (
                <GlassCapsule size="sm" dim title="查看关注与查缺资料" onClick={() => navigate('/radar/shelf')}>
                  <BookOpen className="size-3.5" /> 补充作品资料
                </GlassCapsule>
              )}
              {isAdmin && !transport.isDemoMode() && (
                <GlassCapsule size="sm" dim onClick={() => navigate('/downloads?settings=1')}>接收账号与目录</GlassCapsule>
              )}
              {canOpenShelf && isAdmin && <SubscriptionReviewEntries sessionKey={authKey} />}
            </div>

            {!!legacy && legacy.matched + legacy.unconfirmed > 0 && (
              <details className="border-t border-[var(--stroke)] pt-2 text-[var(--text-dim)]">
                <summary className="cursor-pointer">这些历史记录从哪来？</summary>
                <p className="pt-1.5 leading-relaxed">全池有 {legacy.matched.toLocaleString()} 条旧记录与 RSS 资源对应，已归到「RSS 订阅」。
                  {legacy.unconfirmed > 0 && `另有 ${legacy.unconfirmed.toLocaleString()} 条与订阅同批到达，具体来源无法确认，单列在「历史批量」。`}
                  原来的处理决定和备注保持不变。</p>
              </details>
            )}
          </div>

          <PoolReviewEnableConfirmBanner controller={poolReview} />

          {poolRes && !poolError && pageCount > 1 && (
            <div className="flex justify-end">{pager}</div>
          )}
          {tools.isError && <details className="text-xs text-[var(--text-dim)]"><summary className="cursor-pointer">更多方式</summary>
            <button type="button" className="mt-2 text-[var(--ink)]" onClick={() => void tools.refetch()}>接收脚本暂不可用，点此重试。</button></details>}
          {/* 管理员新增来源分组表单 */}
          {createPoolOpen && isAdmin ? (
            <form
              data-testid="create-subpool-form"
              onSubmit={async (e) => {
                e.preventDefault();
                const rawSlug = newPoolSlug.trim().toLowerCase();
                if (!rawSlug) {
                  pushToast('请填写分组短名（如 s1_4k）', 'danger');
                  return;
                }
                const slug = rawSlug.includes(':') ? rawSlug : `custom:${rawSlug}`;
                setCreatingPool(true);
                try {
                  await createOrUpdatePoolChannel({
                    channel: slug,
                    name: newPoolName.trim() || slug,
                    enabled: true,
                    dispatch_mode: newPoolMode,
                    poll_interval_minutes: Math.max(0, Number(newPoolInterval) || 0),
                  });
                  pushToast(`来源分组「${newPoolName.trim() || rawSlug}」已创建`, 'accent');
                  setNewPoolSlug('');
                  setNewPoolName('');
                  setNewPoolMode('manual_review');
                  setNewPoolInterval('0');
                  setCreatePoolOpen(false);
                  await refetchChannels();
                  selectChannel(slug);
                } catch (err) {
                  pushToast(`创建分组失败，${radarError(err)}`, 'danger');
                } finally {
                  setCreatingPool(false);
                }
              }}
              className="glass-card p-4 space-y-3 text-xs"
            >
              <div className="font-semibold text-[var(--text-primary)]">新增来源分组</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                <input
                  value={newPoolSlug}
                  onChange={(e) => setNewPoolSlug(e.target.value)}
                  placeholder="分组短名（如 s1_4k）"
                  className={inputClass}
                />
                <input
                  value={newPoolName}
                  onChange={(e) => setNewPoolName(e.target.value)}
                  placeholder="显示名称（如 S1 4K 精选）"
                  className={inputClass}
                />
                <select
                  value={newPoolMode}
                  onChange={(e) => setNewPoolMode(e.target.value as 'manual_review' | 'auto_push')}
                  className={inputClass}
                >
                  <option value="manual_review" className="bg-[var(--card)]">人工挑选（先看卡再决定）</option>
                  <option value="auto_push" className="bg-[var(--card)]">按规则加入想看（通知已启用的插件）</option>
                </select>
                <label className="flex items-center gap-2 whitespace-nowrap text-[var(--text-dim)]">
                  检查间隔
                  <input type="number" min={0} max={10080} value={newPoolInterval} className={`min-w-0 flex-1 ${inputClass}`}
                    onChange={e => setNewPoolInterval(e.target.value)} />
                  分钟（0 为手动）
                </label>
              </div>
              <div className="flex justify-end gap-2">
                <GlassCapsule size="sm" onClick={() => setCreatePoolOpen(false)}>取消</GlassCapsule>
                <PrimaryCta size="sm" type="submit" disabled={creatingPool || !newPoolSlug.trim()}>
                  {creatingPool ? '创建中…' : '创建分组'}
                </PrimaryCta>
              </div>
            </form>
          ) : null}

          {/* 当前子池分池策略 + 过滤规则配置（manual_review / auto_push + auto_push_filters） */}
          {activeChannelObj && !activeChannelObj.read_only && policyOpen ? (
            (() => {
              const chObj = activeChannelObj;
              const isAuto = chObj.dispatch_mode === 'auto_push';
              return (
                <div className="glass-card overflow-hidden text-xs" data-testid="channel-policy-bar">
                  <div className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[var(--text-dim)]">
                      <strong className="text-[var(--text-primary)]">{channelLabel(chObj.channel, chObj.name)}</strong>
                      <span
                        className={[
                          'px-2 py-0.5 rounded-full text-[10px]',
                          chObj.enabled ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-[var(--stroke-hi)] text-[var(--text-dim)]',
                        ].join(' ')}
                      >
                        {chObj.enabled ? '启用中' : '已暂停'}
                      </span>
                      <span>·</span>
                      <span>{isAuto ? '自动加入想看' : '人工审片'}</span>
                      {chObj.poll_interval_minutes ? (
                        <span className="text-[11px] text-[var(--text-dim)]">· 每 {chObj.poll_interval_minutes} 分钟检查一次</span>
                      ) : null}
                    </div>
                    {isAdmin ? (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <GlassCapsule
                          size="sm"
                          active={isAuto}
                          disabled={savingPolicy}
                          onClick={async () => {
                            const nextMode = isAuto ? 'manual_review' : 'auto_push';
                            setSavingPolicy(true);
                            try {
                              await updatePoolChannel(chObj.channel, { dispatch_mode: nextMode });
                              pushToast(isAuto ? '已切回人工审片' : '已开启按规则加入想看', 'accent');
                              await refetchChannels();
                            } catch (err) {
                              pushToast(`切换失败，${radarError(err)}`, 'danger');
                            } finally {
                              setSavingPolicy(false);
                            }
                          }}
                        >
                          <Zap className="w-3 h-3" /> {isAuto ? '切回人工审片' : '开启自动想看'}
                        </GlassCapsule>
                      </div>
                    ) : null}
                  </div>

                  {isAdmin ? (
                    <div className="px-4 py-3.5 border-t border-[var(--stroke)] bg-[var(--bg-root)]/65 space-y-3">
                      <p className="text-xs text-[var(--text-dim)]">符合规则的新条目可自动加入想看，并通知已启用的插件。下载中心仍按你的授权处理。</p>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                        <div>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">屏蔽关键词（逗号分隔）</label>
                          <input
                            value={policyBlocked}
                            onChange={(e) => setPolicyBlocked(e.target.value)}
                            placeholder="VR, 合集, BEST, 总集篇"
                            className={`w-full ${inputClass}`}
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">单次自动加入上限</label>
                          <input
                            type="number"
                            min={1}
                            max={200}
                            value={policyMaxPerRun}
                            onChange={(e) => setPolicyMaxPerRun(e.target.value)}
                            className={`w-full ${inputClass}`}
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">检查间隔（分钟，0 为手动）</label>
                          <input
                            type="number"
                            min={0}
                            max={10080}
                            value={policyInterval}
                            onChange={(e) => setPolicyInterval(e.target.value)}
                            className={`w-full ${inputClass}`}
                          />
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-4">
                          <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                            <input
                              type="checkbox"
                              checked={policyEnabled}
                              onChange={(e) => setPolicyEnabled(e.target.checked)}
                              className="accent-[var(--accent)]"
                            />
                            启用该子池
                          </label>
                          <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                            <input
                              type="checkbox"
                              checked={policySkipComp}
                              onChange={(e) => setPolicySkipComp(e.target.checked)}
                              className="accent-[var(--accent)]"
                            />
                            自动跳过合集/精选
                          </label>
                          <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                            <input
                              type="checkbox"
                              checked={policyRequireLinks}
                              onChange={(e) => setPolicyRequireLinks(e.target.checked)}
                              className="accent-[var(--accent)]"
                            />
                            仅推送有资源链接的作品
                          </label>
                        </div>
                        <PrimaryCta
                          size="sm"
                          disabled={savingPolicy}
                          onClick={async () => {
                            setSavingPolicy(true);
                            try {
                              const kws = policyBlocked
                                .split(/[,，\n]/)
                                .map((s) => s.trim())
                                .filter(Boolean);
                              await updatePoolChannel(chObj.channel, {
                                enabled: policyEnabled,
                                poll_interval_minutes: Math.max(0, Number(policyInterval) || 0),
                                auto_push_filters: {
                                  blocked_keywords: kws,
                                  skip_compilations: policySkipComp,
                                  require_links: policyRequireLinks,
                                  max_per_run: Math.max(1, Number(policyMaxPerRun) || 20),
                                },
                              });
                              pushToast(`子池「${channelLabel(chObj.channel, chObj.name)}」规则已保存`, 'accent');
                              await refetchChannels();
                              setPolicyOpen(false);
                            } catch (err) {
                              pushToast(`保存规则失败，${radarError(err)}`, 'danger');
                            } finally {
                              setSavingPolicy(false);
                            }
                          }}
                        >
                          {savingPolicy ? '保存中…' : '保存子池规则'}
                        </PrimaryCta>
                      </div>
                    </div>
                  ) : null}
                </div>
              );
            })()
          ) : null}

          {batchActive && !poolError && (
            <div className="glass-card flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <span className="font-semibold tabular-nums text-[var(--ink)]">已选 {selectedOnPage.length} 部</span>
                <GlassCapsule size="sm" disabled={busy || !poolItems.length}
                  onClick={() => setSelectedIds(selectedOnPage.length === selectable.length ? [] : selectable.map(it => it.id))}>
                  {selectable.length && selectedOnPage.length === selectable.length ? '取消全选' : '全选本页'}
                </GlassCapsule>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {poolPluginActions.length > 0 && (
                  <>
                    <button type="button" aria-expanded={moreBatchTools} disabled={busy || !selectedOnPage.length}
                      className="text-xs text-[var(--text-dim)] hover:text-[var(--ink)] disabled:opacity-50"
                      onClick={() => { setBatchActionSpec(''); setMoreBatchTools(v => !v); }}>
                      {moreBatchTools ? '收起更多方式' : '更多方式'}
                    </button>
                    {moreBatchTools && <select value={selectedBatchTool ? batchActionSpec : ''} aria-label="加入想看后的操作" disabled={busy}
                      onChange={e => setBatchActionSpec(e.target.value)} className={`max-w-52 ${inputClass}`}>
                      <option value="">仅加入想看</option>
                      {poolPluginActions.map(a => (
                        <option key={`${a.plugin_id}:${a.id}`} value={`${a.plugin_id}:${a.id}`}>加入想看并{a.label}</option>
                      ))}
                    </select>}
                  </>
                )}
                <PrimaryCta size="sm" disabled={busy || !selectedOnPage.length} onClick={() => void handleBatchQuickWant()}>
                  {selectedBatchTool
                    ? `加入想看并交给工具（${selectedOnPage.length} 部）`
                    : quickDownloadActive
                      ? `批量要并下载（${selectedOnPage.length} 部）`
                      : '批量想看'}
                </PrimaryCta>
                <GlassCapsule
                  size="sm"
                  active={confirmBatchIgnore}
                  disabled={busy || !selectedOnPage.length}
                  onClick={() => {
                    if (!confirmBatchIgnore) {
                      setConfirmBatchIgnore(true);
                      window.setTimeout(() => setConfirmBatchIgnore(false), 3500);
                      return;
                    }
                    setConfirmBatchIgnore(false);
                    void handleBatchDecide('tombstone');
                  }}
                >
                  {confirmBatchIgnore ? `再点确认不要 (${selectedOnPage.length})` : '批量不要'}
                </GlassCapsule>
                <GlassCapsule size="sm" disabled={busy || !selectedOnPage.length} onClick={() => void handleBatchDecide('defer')}>
                  批量稍后
                </GlassCapsule>
                <GlassCapsule size="sm" disabled={busy} onClick={exitBatch}>取消</GlassCapsule>
              </div>
            </div>
          )}

          {poolLoading ? <RefreshCw className="mx-auto size-5 animate-spin" aria-label="正在加载挑选列表" />
            : poolError ? <EmptyGlassState title="暂时无法读取挑选列表" desc="请检查连接后重试"
              action={<GlassCapsule onClick={() => void refetchPool()}>重新加载</GlassCapsule>} />
            : !poolItems.length ? (
              <EmptyGlassState icon={<Layers className="size-6" />}
                title={channel || poolSearch || age || period || gapActor !== undefined || (stateFilter && stateFilter !== 'review') ? '没有符合筛选条件的作品' : '当前暂无待挑选作品'}
                desc={gapActor !== undefined || channel || age || period ? "可切换状态或清除筛选，已做的决定会保留。" : "可以追更新作、粘贴番号，或用油猴伴侣导入想看片单"}
                action={channel || poolSearch || age || period || gapActor !== undefined || (stateFilter && stateFilter !== 'review')
                  ? <GlassCapsule onClick={() => {
                    setOffset(0);
                    setChannel('');
                    setStateFilter('review');
                    setQuery('');
                    setPoolSearch('');
                    setPolicyOpen(false);
                    setCreatePoolOpen(false);
                    setReviewedIds([]);
                    exitBatch();
                    changeFacet('reset');
                  }}>清除条件，查看全部</GlassCapsule>
                  : <PrimaryCta size="sm" onClick={() => switchTab('radar')}>前往追更雷达</PrimaryCta>} />
            ) : poolView === 'cards' ? (
              <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,18rem),1fr))] items-start gap-3">
                {poolItems.map(renderPoolCard)}
              </div>
            ) : currentSwipe ? renderPoolCard(currentSwipe) : (
              <EmptyGlassState icon={<CheckCircle2 className="size-6" />} title="这组卡片看完了"
                action={<GlassCapsule onClick={() => changePoolView('cards')}>查看卡片</GlassCapsule>} />
            )}
          {poolView === 'cards' && !poolError && poolItems.length > 6 && pager}
          {previewPoolItem && (() => {
            const untitled = /^CR-[0-9A-F]{24}$/.test(previewPoolItem.canonical_key);
            const previewNum = untitled ? '待确认作品' : previewPoolItem.number || previewPoolItem.canonical_key;
            const previewSource = channelLabel(
              previewPoolItem.source_channel,
              poolChannels.find(ch => ch.channel === previewPoolItem.source_channel)?.name,
            );
            const mergedOrigins = Array.from(new Set(
              [...(previewPoolItem.origins ?? []), ...(previewPoolItem.review?.origins ?? [])]
                .map(o => formatOrigin(o, poolChannels))
                .filter(Boolean),
            ));
            const previewChannelDisplay = previewSource === '其他来源' && mergedOrigins[0] ? mergedOrigins[0] : previewSource;
            const previewEdition = effectiveMinEdition(previewPoolItem, preferEdition);
            const previewInfo = resolveCardResourceInfo(
              previewPoolItem,
              resolveCardResources(previewPoolItem),
              previewEdition,
              Boolean(sniffedEmptyKeys[previewPoolItem.canonical_key]),
            );
            const previewEditionTag = previewEdition ? EDITION_LABELS[previewEdition] : '';
            const previewWantLabel = previewInfo.state === 'edition_missing'
              ? `♡ 等${previewEditionTag || '破解源'}`
              : previewInfo.state === 'upcoming'
                ? (previewEdition ? `♡ 发售后等${previewEditionTag}` : '♡ 发售后提醒')
                : previewInfo.state === 'searched_empty'
                  ? (previewEdition ? `♡ 等${previewEditionTag}` : '♡ 等待片源')
                  : previewInfo.state === 'unsearched'
                    ? (quickDownloadActive ? (previewEdition ? `搜源并要${previewEditionTag}` : '搜源并下载') : '♡ 想看')
                    : quickDownloadActive
                      ? (previewEdition ? `要 · 下${previewEditionTag}` : '要 · 下载')
                      : '♡ 想看';
            return (
              <PoolReviewDialog
                item={previewPoolItem}
                authKey={authKey}
                number={previewNum}
                channelDisplay={previewChannelDisplay}
                allOrigins={mergedOrigins}
                clueNotes={safeClueNotes(previewPoolItem.clue_notes)}
                demoMode={transport.isDemoMode()}
                busy={busy}
                controller={poolReview}
                onClose={closePoolPreview}
                onWant={!historicalDecision(previewPoolItem) && previewPoolItem.state !== 'fulfilled' && previewPoolItem.state !== 'wanted' && previewPoolItem.state !== 'folded_compilation'
                  ? () => {
                      const targetItem = previewPoolItem;
                      closePoolPreview();
                      void handleQuickWant(targetItem);
                    }
                  : undefined}
                wantLabel={previewWantLabel}
                onReject={!historicalDecision(previewPoolItem) && previewPoolItem.state !== 'fulfilled'
                  ? () => {
                      const targetItem = previewPoolItem;
                      closePoolPreview();
                      void handleDecision(targetItem, 'tombstone');
                    }
                  : undefined}
                onDefer={() => {
                  const targetItem = previewPoolItem;
                  closePoolPreview();
                  void handleDecision(targetItem, 'defer');
                }}
                onOpenArchive={openPoolArchive}
                onOpenLightbox={openLightbox}
              />
            );
          })()}
        </section>
      )}

      {mode === 'tombstones' && (
        <section className="relative">
          <div className="flex flex-wrap items-start justify-between gap-x-4">
            <SectionHeader title="跳过历史" badge={ignoredLoading || ignoredError ? undefined : `${ignoredItems.length} 部`}
              subtitle="已跳过的作品不会再重复推送，随时可恢复" />
            <label className="mb-4 flex items-center gap-2 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 focus-within:border-[var(--ink)]">
              <Search className="size-4 text-[var(--text-dim)]" />
              <input type="search" aria-label="筛选番号" placeholder="筛选番号…" className="w-40 bg-transparent text-sm outline-none"
                value={ignoredSearch} onChange={e => setIgnoredSearch(e.target.value)} />
            </label>
          </div>
          {ignoredLoading ? <RefreshCw className="mx-auto size-5 animate-spin" aria-label="正在加载跳过历史" />
            : ignoredError ? <EmptyGlassState title="暂时无法读取跳过历史" desc="请检查连接后重试"
              action={<GlassCapsule onClick={() => void refetchTombstones()}>重新加载</GlassCapsule>} />
            : !ignoredItems.length ? <EmptyGlassState title={ignoredQuery ? '没有匹配的番号' : '暂无跳过的作品'}
              action={ignoredQuery && <GlassCapsule onClick={() => setIgnoredSearch('')}>清除筛选</GlassCapsule>} />
            : (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {ignoredItems.map(t => {
                  const key = String(t.canonical_key || t.number || '');
                  return (
                    <article key={key} className="glass-card flex items-center justify-between gap-3 px-4 py-3">
                      <div className="min-w-0">
                        <h3 className="truncate font-mono text-sm font-semibold">{String(t.number || key)}</h3>
                        <p className="mt-1 break-words text-xs text-[var(--text-dim)]">{ignoredReason(t.reason)}</p>
                      </div>
                      <GlassCapsule size="sm" className="shrink-0" disabled={!key || restore.isPending} onClick={() => restore.mutate(key)}>
                        <RotateCcw className="size-3.5" /> {restore.isPending && restore.variables === key ? '恢复中…' : '恢复'}
                      </GlassCapsule>
                    </article>
                  );
                })}
              </div>
            )}
        </section>
      )}

      {mode === 'manage' && (
        <section className="relative space-y-5 scroll-mt-24">
          {subscriptionError && (
            <GlassCapsule onClick={() => void reloadSubscriptions()}>订阅读取失败，点击重试</GlassCapsule>
          )}

          {/* ① 外部订阅源与频道 */}
          <div className="glass-card p-4 sm:p-5 space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-white">外部订阅源与频道</h2>
                <p className="text-xs text-[var(--text-dim)] mt-0.5">
                  已接入的 RSS、榜单及插件推送来源，新片会自动进入「待挑片单」
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <GlassCapsule
                  size="sm"
                  disabled={checkingFeedStatus || Boolean(syncingFeedKey) || transport.isDemoMode()}
                  onClick={() => void handleCheckIntakeStatus()}
                >
                  <RefreshCw className={`size-3.5 ${checkingFeedStatus || fetchingPoolIntake ? 'animate-spin' : ''}`} />
                  核对状态
                </GlassCapsule>
                {isAdmin && (
                  <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=plugins')}>
                    管理订阅插件 ›
                  </GlassCapsule>
                )}
              </div>
            </div>

            {(() => {
              const extFeeds = quickFeeds.filter((f) => f.channel !== 'actor_radar');
              if (extFeeds.length === 0) {
                return (
                  <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] px-4 py-6 text-center text-xs text-[var(--text-dim)] space-y-2">
                    <p>暂未接入外部 RSS 或插件订阅源。</p>
                    {isAdmin && (
                      <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=plugins')}>
                        前往插件与订阅源设置 ›
                      </GlassCapsule>
                    )}
                  </div>
                );
              }
              return (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {extFeeds.map((feed) => {
                    const sync = feed.sync;
                    const health = normalizeSourceHealth(sync?.health);
                    const healthDesc = health ? describeSourceHealth(health) : null;
                    const isFeedBusy = syncingFeedKey === feed.key;
                    const lastTime = formatHealthClock(sync?.last_sync_at || sync?.last_ok_at || feed.last_seen);
                    const relTime = formatHealthRelativeTime(sync?.last_sync_at || sync?.last_ok_at || feed.last_seen);
                    const enabled = sync?.enabled !== false;
                    return (
                      <div
                        key={feed.key}
                        className="rounded-2xl border border-white/[0.08] bg-white/[0.025] p-3.5 flex flex-col justify-between gap-3"
                      >
                        <div className="space-y-1.5">
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <strong className="text-sm font-semibold text-white truncate">
                                  {sanitizeSourceLabel(feed.label)}
                                </strong>
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[10.5px] font-medium ${
                                    !enabled
                                      ? 'bg-white/10 text-white/50'
                                      : healthDesc?.tone === 'danger'
                                        ? 'bg-[var(--danger)]/15 text-[var(--danger)]'
                                        : healthDesc?.tone === 'warn'
                                          ? 'bg-[var(--gold)]/15 text-[var(--gold)]'
                                          : 'bg-emerald-500/15 text-emerald-300'
                                  }`}
                                >
                                  {!enabled ? '已停用' : healthDesc?.statusLabel || '已启用'}
                                </span>
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-[var(--text-dim)] tabular-nums">
                                <span>待挑 {feed.review ?? 0} 部 · 累计 {feed.total ?? 0} 部</span>
                                {(relTime || lastTime) && (
                                  <span title={lastTime || undefined}>
                                    上次同步 {relTime || lastTime}
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>
                          {sync?.last_summary ? (
                            <p className="text-[11px] text-white/60 line-clamp-1">
                              {sanitizeHealthText(sync.last_summary)}
                            </p>
                          ) : null}
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-white/[0.06]">
                          <div className="flex items-center gap-1.5">
                            {sync?.can_sync && !transport.isDemoMode() && (
                              <GlassCapsule
                                size="sm"
                                disabled={Boolean(syncingFeedKey) || checkingFeedStatus}
                                onClick={() => void handleSyncIntakeFeed(feed)}
                              >
                                <RefreshCw className={`size-3 ${isFeedBusy ? 'animate-spin' : ''}`} />
                                {isFeedBusy ? '同步中…' : '立即同步'}
                              </GlassCapsule>
                            )}
                            {sync?.can_configure && !transport.isDemoMode() && (
                              <button
                                type="button"
                                disabled={Boolean(syncingFeedKey) || checkingFeedStatus}
                                onClick={() => void handleToggleFeedSchedule(feed)}
                                className="px-2.5 py-1 rounded-full border border-white/[0.08] bg-white/[0.03] text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer disabled:opacity-50"
                              >
                                {formatFeedScheduleLabel(sync.schedule_mode)}
                              </button>
                            )}
                          </div>
                          <button
                            type="button"
                            onClick={() => {
                              setOffset(0);
                              setChannel(feed.channel || '');
                              setStateFilter('review');
                              setReviewedIds([]);
                              exitBatch();
                              setMode('pool');
                              syncPicksUrl('pool', 'review', feed.channel || '');
                            }}
                            className="text-xs font-medium text-[var(--ink)] hover:underline cursor-pointer"
                          >
                            查看待挑片单 →
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              );
            })()}
          </div>

          {/* ② 追更女优名单 */}
          <div className="glass-card p-4 sm:p-5 space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2.5">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  追更女优名单 <span className="ml-1 text-xs font-normal text-[var(--text-dim)] tabular-nums">({actors.size} 位)</span>
                </h2>
                <p className="text-xs text-[var(--text-dim)] mt-0.5">
                  点击任意女优即可进入「演员查缺」查看她的全部新作与缺片
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {actorEntries.length > 0 && (
                  <label className="flex items-center gap-1.5 rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/55 px-3 py-1.5 text-xs focus-within:border-[var(--ink)]">
                    <Search className="size-3.5 text-[var(--text-dim)]" />
                    <input
                      type="search"
                      aria-label="筛选已追更女优"
                      placeholder="搜已追更女优…"
                      value={manageActorSearch}
                      onChange={(e) => setManageActorSearch(e.target.value)}
                      className="w-32 sm:w-40 bg-transparent text-xs text-white outline-none placeholder:text-[var(--text-faint)]"
                    />
                    {manageActorSearch && (
                      <button
                        type="button"
                        aria-label="清空女优搜索"
                        onClick={() => setManageActorSearch('')}
                        className="text-[var(--text-dim)] hover:text-white cursor-pointer"
                      >
                        <X className="size-3" />
                      </button>
                    )}
                  </label>
                )}
                <GlassCapsule
                  size="sm"
                  disabled={saving}
                  onClick={() => {
                    setKind('actor');
                    openDrawer('subscribe');
                  }}
                >
                  <Plus className="size-3.5" /> 添加追更女优
                </GlassCapsule>
              </div>
            </div>

            {(() => {
              const needle = manageActorSearch.trim().toLowerCase();
              const filteredActors = needle
                ? actorEntries.filter(({ name }) => name.toLowerCase().includes(needle))
                : actorEntries;
              if (actorEntries.length === 0) {
                return (
                  <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] px-4 py-6 text-center text-xs text-[var(--text-dim)]">
                    还没有追更的女优，点右上角「添加追更女优」开始追踪新作与缺片。
                  </div>
                );
              }
              if (filteredActors.length === 0) {
                return (
                  <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] px-4 py-6 text-center text-xs text-[var(--text-dim)]">
                    没有找到匹配「{manageActorSearch.trim()}」的追更女优。
                  </div>
                );
              }
              return (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {filteredActors.map(({ name, follow: f, subscription }) => (
                    <div
                      key={name}
                      className="flex items-center justify-between gap-2.5 rounded-2xl border border-white/[0.08] bg-white/[0.025] hover:border-[var(--stroke-hi)] px-3 py-2.5 transition-colors"
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setActorId(f.actor_id, name);
                          setRadarTab('all');
                          switchTab('radar');
                        }}
                        className="flex min-w-0 flex-1 items-center gap-2.5 text-left cursor-pointer"
                      >
                        <span className="relative grid size-9 shrink-0 place-items-center rounded-full bg-[var(--bg-root)]/70 text-xs font-medium text-white/90">
                          {name.slice(0, 1)}
                          {f.avatar && !failedAvatars.has(f.avatar) && (
                            <img
                              src={transport.resolveMediaUrl(f.avatar)}
                              loading="lazy"
                              alt=""
                              className="absolute inset-0 size-full rounded-full object-cover object-top"
                              onError={() => setFailedAvatars((prev) => new Set(prev).add(f.avatar!))}
                            />
                          )}
                        </span>
                        <span className="min-w-0 flex-1">
                          <strong className="block truncate text-xs font-semibold text-white">
                            {name}
                          </strong>
                          <span className="block truncate text-[11px] text-[var(--text-dim)] tabular-nums mt-0.5">
                            {f.total_count > 0
                              ? `已收 ${f.owned_count} · 缺 ${f.missing_count} · 去查缺 →`
                              : f.owned_count > 0
                                ? `已收 ${f.owned_count} 部 · 去查缺 →`
                                : '点击进入演员查缺 →'}
                          </span>
                        </span>
                      </button>
                      <button
                        type="button"
                        disabled={saving || transport.isDemoMode()}
                        aria-label={`取消追更 ${name}`}
                        title="取消追更"
                        onClick={() => void cancelFollow(name, subscription, f.actor_id)}
                        className="shrink-0 rounded-full border border-white/[0.08] px-2.5 py-1 text-[11px] text-[var(--text-dim)] hover:border-[var(--danger)]/40 hover:bg-[var(--danger)]/15 hover:text-rose-200 cursor-pointer disabled:opacity-50"
                      >
                        取消追更
                      </button>
                    </div>
                  ))}
                </div>
              );
            })()}
          </div>

          {/* ③ 系列 / 片商 / 关键词追更 & 网黄创作者关注 */}
          <div className="glass-card p-4 sm:p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  系列 / 片商 / 关键词追更与网黄关注
                  <span className="ml-1.5 text-xs font-normal text-[var(--text-dim)] tabular-nums">
                    ({workSubscriptions.length + creatorSubscriptions.length} 项)
                  </span>
                </h2>
                <p className="text-xs text-[var(--text-dim)] mt-0.5">
                  按系列、片商、关键词或国产/网黄创作者自动发现新片，推送到「待挑片单」
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <GlassCapsule
                  size="sm"
                  disabled={saving}
                  onClick={() => {
                    setKind('series');
                    openDrawer('subscribe');
                  }}
                >
                  <Plus className="size-3.5" /> 添加规则追更
                </GlassCapsule>
                <GlassCapsule size="sm" onClick={() => navigate('/influencers')}>
                  国产/网黄管理 ›
                </GlassCapsule>
              </div>
            </div>

            {workSubscriptions.length === 0 && creatorSubscriptions.length === 0 ? (
              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] px-4 py-6 text-center text-xs text-[var(--text-dim)]">
                暂无系列、片商、关键词追更或网黄关注。
              </div>
            ) : (
              <div className="space-y-4">
                {!!workSubscriptions.length && (
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-white/75">
                      系列 / 片商 / 关键词（{workSubscriptions.length}）
                    </div>
                    <div className="grid grid-cols-1 gap-2 min-[390px]:grid-cols-2 lg:grid-cols-3">
                      {workSubscriptions.map((sub) => {
                        const meta = resolveSubStatus(sub.kind, sub);
                        const cardSyncing = syncing && syncTargetActorId === 0;
                        const attemptText = formatSyncTime(meta.lastAttempt);
                        const okTimeText = formatSyncTime(meta.lastAttempt || meta.lastSync);
                        return (
                          <div
                            key={sub.id}
                            className={`flex min-w-0 flex-col gap-1 rounded-2xl border px-3 py-2.5 text-xs ${
                              cardSyncing
                                ? 'border-[var(--stroke-hi)] bg-[var(--soft)]'
                                : meta.status === 'error'
                                  ? 'border-[var(--danger)]/35 bg-[var(--danger)]/10'
                                  : meta.status === 'partial'
                                    ? 'border-[var(--gold)]/35 bg-[var(--gold)]/10'
                                    : 'border-[var(--stroke)] bg-white/[0.025]'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex min-w-0 flex-1 items-center gap-1.5">
                                <span className="shrink-0 rounded-full bg-[var(--soft)] px-2 py-0.5 text-[11px] text-[var(--ink)]">
                                  {kindLabel(sub.kind)}
                                </span>
                                <strong className="truncate text-[var(--text-primary)]" title={sub.target_value}>
                                  {sub.target_value}
                                </strong>
                                <span className="shrink-0 text-[11px] text-[var(--text-dim)]">
                                  {sub.mode === 'new_only' ? '新作' : '历史'}
                                </span>
                              </div>
                              <button
                                type="button"
                                disabled={saving || transport.isDemoMode()}
                                aria-label={`取消追更 ${sub.target_value}`}
                                title="取消追更"
                                className="grid size-6 shrink-0 place-items-center rounded-full text-[var(--text-dim)] hover:bg-[var(--danger)]/25 hover:text-[var(--text-primary)] cursor-pointer"
                                onClick={() => void cancelFollow(sub.target_value, sub)}
                              >
                                <X className="size-3.5" />
                              </button>
                            </div>
                            <div className="min-w-0 text-[11px] leading-4 tabular-nums">
                              {cardSyncing ? (
                                <span className="inline-flex items-center gap-1 text-[var(--ink)]">
                                  <RefreshCw className="size-3 animate-spin shrink-0" /> 正在检查…
                                </span>
                              ) : meta.status === 'never' ? (
                                <span className="text-[var(--text-dim)]">未检查</span>
                              ) : meta.status === 'ok' ? (
                                <span className="block truncate text-[var(--text-dim)]">
                                  {okTimeText ? `上次 ${okTimeText}` : '已完成'}
                                  {meta.lastAdded
                                    ? ` · +${meta.lastAdded} 待挑`
                                    : meta.lastFetched != null
                                      ? ` · 本轮返回 ${meta.lastFetched} 条`
                                      : ''}
                                </span>
                              ) : meta.status === 'partial' ? (
                                <span className="block truncate text-[var(--gold)]">
                                  部分结果{attemptText ? ` · ${attemptText}` : ''}
                                </span>
                              ) : (
                                <span className="block truncate text-[var(--danger)]">
                                  检查失败{attemptText ? ` · ${attemptText}` : ''}
                                </span>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {!!creatorSubscriptions.length && (
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-white/75">
                      国产/网黄关注（{creatorSubscriptions.length} 位）
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                      {creatorSubscriptions.map((sub) => {
                        const meta = resolveSubStatus('creator', sub);
                        const cardSyncing = syncing && syncTargetActorId === 0;
                        const attemptText = formatSyncTime(meta.lastAttempt);
                        const okTimeText = formatSyncTime(meta.lastAttempt || meta.lastSync);
                        return (
                          <div
                            key={`manage-creator-${sub.id}-${sub.target_value}`}
                            className={`flex min-w-0 flex-col gap-1 rounded-2xl border px-3 py-2.5 text-xs ${
                              cardSyncing
                                ? 'border-[var(--stroke-hi)] bg-[var(--soft)]'
                                : meta.status === 'error'
                                  ? 'border-[var(--danger)]/35 bg-[var(--danger)]/10'
                                  : meta.status === 'partial'
                                    ? 'border-[var(--gold)]/35 bg-[var(--gold)]/10'
                                    : 'border-[var(--stroke)] bg-white/[0.025]'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex min-w-0 items-center gap-1.5">
                                <span className="shrink-0 rounded-full bg-white/[0.08] px-2 py-0.5 text-[10px] text-[var(--text-dim)]">
                                  网黄创作者
                                </span>
                                <strong className="truncate text-[var(--text-primary)]" title={sub.target_value}>
                                  {sub.target_value}
                                </strong>
                              </div>
                              <div className="flex items-center gap-1.5 shrink-0">
                                {isAdmin && (meta.status === 'error' || meta.status === 'partial') && meta.unconfiguredCreator && (
                                  <button
                                    type="button"
                                    className="cursor-pointer text-[11px] text-[var(--ink)] hover:underline"
                                    onClick={() => navigate('/admin?tab=plugins')}
                                  >
                                    去配置
                                  </button>
                                )}
                                <button
                                  type="button"
                                  disabled={saving || transport.isDemoMode()}
                                  aria-label={`取消关注 ${sub.target_value}`}
                                  title="取消关注"
                                  className="grid size-6 place-items-center rounded-full text-[var(--text-dim)] hover:bg-[var(--danger)]/25 hover:text-[var(--text-primary)] cursor-pointer"
                                  onClick={() => void cancelFollow(sub.target_value, sub)}
                                >
                                  <X className="size-3.5" />
                                </button>
                              </div>
                            </div>
                            <div className="min-w-0 text-[11px] leading-4 tabular-nums">
                              {cardSyncing ? (
                                <span className="inline-flex items-center gap-1 text-[var(--ink)]">
                                  <RefreshCw className="size-3 animate-spin shrink-0" /> 正在检查…
                                </span>
                              ) : meta.status === 'never' ? (
                                <span className="text-[var(--text-dim)]">未检查</span>
                              ) : meta.status === 'ok' ? (
                                <span className="block truncate text-[var(--text-dim)]">
                                  {okTimeText ? `上次 ${okTimeText}` : '已完成'}
                                  {meta.lastAdded
                                    ? ` · +${meta.lastAdded} 待挑`
                                    : meta.lastFetched != null
                                      ? ` · 本轮返回 ${meta.lastFetched} 条`
                                      : ''}
                                </span>
                              ) : meta.status === 'partial' ? (
                                <span className="block truncate text-[var(--gold)]">
                                  部分结果{attemptText ? ` · ${attemptText}` : ''}
                                </span>
                              ) : (
                                <span className="block truncate text-[var(--danger)]">
                                  {meta.unconfiguredCreator ? '未配置来源' : '检查失败'}
                                  {attemptText ? ` · ${attemptText}` : ''}
                                </span>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* ④ 跳过历史 */}
          <div className="glass-card p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-white">跳过历史</h2>
              <p className="text-xs text-[var(--text-dim)] mt-0.5">
                在「待挑片单」或「演员查缺」中跳过的作品会记录在这里，不会重复推送，随时可恢复
              </p>
            </div>
            <GlassCapsule size="sm" onClick={() => switchTab('tombstones')}>
              查看跳过历史 →
            </GlassCapsule>
          </div>
        </section>
      )}

      {mode === 'radar' && (
        <section className="relative space-y-2.5 scroll-mt-24">
          {subscriptionError && <GlassCapsule onClick={() => void reloadSubscriptions()}>订阅读取失败，点击重试</GlassCapsule>}
          {activeJustSaved && (() => {
            const savedModeText = activeJustSaved.kind === 'actor' ? '全部作品' : activeJustSaved.mode === 'full_backfill' ? '补齐历史' : '仅追新作';
            const savedStatus = justSavedMeta?.status ?? 'never';
            const savedOkTime = formatSyncTime(justSavedMeta?.lastAttempt || justSavedMeta?.lastSync);
            const savedAttemptTime = formatSyncTime(justSavedMeta?.lastAttempt);
            const isPreviouslyChecked = savedStatus !== 'never';
            const statusLine = savedStatus === 'ok'
              ? `已保留上次检查${savedOkTime ? `（${savedOkTime}）` : ''}，本次未重新检查。`
              : savedStatus === 'partial'
                ? `上次仅获部分结果${savedAttemptTime ? `（${savedAttemptTime}）` : ''}，本次未重新检查。`
                : savedStatus === 'error'
                  ? `上次检查失败${savedAttemptTime ? `（${savedAttemptTime}）` : ''}，本次未重新检查。`
                  : '未检查，可等定时检查或现在更新。';
            return (
              <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--stroke-hi)] bg-[var(--soft)] px-3.5 py-2.5 text-xs">
                <div className="min-w-0 flex-1 break-words leading-5">
                  <span className="font-medium text-[var(--text-primary)]">
                    {isPreviouslyChecked ? '已更新' : '已保存'} {kindLabels[activeJustSaved.kind]} · {activeJustSaved.target}（{savedModeText}）
                    {activeJustSaved.inputTarget !== activeJustSaved.target ? ` · 来自「${activeJustSaved.inputTarget}」` : ''}
                  </span>
                  <span className="mx-1.5 text-[var(--text-dim)]">·</span>
                  <span className="text-[var(--text-dim)]">{statusLine}</span>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  {justSavedActorId > 0 && !transport.isDemoMode() && (
                    <GlassCapsule size="sm" disabled={syncing}
                      title={`仅增量检查「${activeJustSaved.target}」`}
                      onClick={() => void handleSync('incremental', justSavedActorId)}>
                      <RefreshCw className={`size-3 ${syncing ? 'animate-spin' : ''}`} />
                      仅更新此演员
                    </GlassCapsule>
                  )}
                  <button type="button" aria-label="关闭保存提示"
                    className="grid size-7 sm:size-6 cursor-pointer place-items-center rounded-full text-[var(--text-dim)] hover:bg-[var(--stroke)] hover:text-[var(--text-primary)]"
                    onClick={() => setJustSaved(null)}>
                    <X className="size-3.5" />
                  </button>
                </div>
              </div>
            );
          })()}
          {(() => {
            const actorChips = (
              <>
                <GlassCapsule
                  active={!actorId && !actorName}
                  className="shrink-0"
                  title={`全部追更女优（${actors.size} 位）`}
                  onClick={() => { setActorId(0); setRadarTab('all'); }}
                >
                  <span>全部女优</span>
                  <span className="tabular-nums opacity-75">
                    {actors.size}
                  </span>
                </GlassCapsule>
                {actorEntries.map(({ name, follow: f, subscription, meta }) => {
                  const active = actorName ? actorName === name : actorId > 0 && actorId === f.actor_id;
                  const modeText = subscription?.mode === 'full_backfill' ? '提醒含旧作' : '新作提醒';
                  const savedPage = checkpoint(meta);
                  const cardSyncing = syncing && (!batchNames.length || batchNames.includes(name)) && (
                    syncTargetActorId === 0 || (syncTargetActorId !== null && syncTargetActorId > 0 && syncTargetActorId === f.actor_id)
                  );
                  const attemptText = formatSyncTime(meta.lastAttempt);
                  const syncTimeText = formatSyncTime(meta.lastSync);
                  const okTimeText = formatSyncTime(meta.lastAttempt || meta.lastSync);
                  const hasKnown = f.total_count > 0;
                  const hasOwned = f.owned_count > 0;
                  const syncTitle = [
                    name,
                    modeText,
                    hasKnown ? `${active && collection ? '已收' : '在库'} ${f.owned_count} · ${active && collection ? '缺' : '提醒'} ${f.missing_count}` : hasOwned ? `在库 ${f.owned_count} 部` : '暂无已知作品',
                    savedPage ? progressText(meta.coverage!) : cardSyncing
                      ? '正在检查'
                      : meta.status === 'never'
                        ? '未检查'
                        : !savedPage && meta.status === 'partial'
                          ? `本轮部分结果${attemptText ? `（${attemptText}）` : ''}`
                          : !savedPage && meta.status === 'error'
                            ? `最近检查失败${attemptText ? `（${attemptText}）` : ''}`
                            : `已完成${okTimeText ? `（${okTimeText}）` : ''}`,
                    meta.status !== 'ok' && syncTimeText ? `上次完整成功：${syncTimeText}` : '',
                    (meta.status === 'ok' || !savedPage && meta.status === 'partial') && (meta.lastFetched != null || meta.lastAdded != null)
                      ? `本轮返回 ${meta.lastFetched ?? 0} 条，新增待审 ${meta.lastAdded ?? 0} 部`
                      : '',
                    meta.lastSources.length > 0 ? `有结果来源：${meta.lastSources.join('、')}` : '',
                    (!savedPage && meta.status === 'error' || !savedPage && meta.status === 'partial') ? meta.lastError : '',
                  ].filter(Boolean).join(' · ');
                  const metricsText = loadingRadar && follows.length === 0
                    ? '加载中…'
                    : hasKnown
                      ? `已有 ${f.owned_count} · 缺 ${f.missing_count}`
                      : hasOwned
                        ? `已有 ${f.owned_count}`
                        : cardSyncing
                          ? '更新中'
                          : meta.status === 'never'
                            ? '未更新'
                            : '已有 0';
                  const statusTag = (hasKnown || hasOwned)
                    ? (cardSyncing ? { label: '更新中', tone: 'text-[var(--ink)]' } : null)
                    : null;
                  const metricsTone = active ? 'text-[var(--ink)]/90' : 'text-[var(--text-dim)]';
                  return (
                    <div key={name} className={`group relative shrink-0 rounded-2xl border transition-colors ${
                      active
                        ? 'border-[var(--accent)] bg-[var(--soft)] ring-1 ring-[var(--accent)]/35'
                        : cardSyncing
                          ? 'border-[var(--stroke-hi)] bg-[var(--soft)]'
                          : 'border-[var(--stroke)] bg-[var(--card)]/70 hover:border-[var(--stroke-hi)]'
                    }`}>
                      <button type="button" className="flex items-center gap-2 px-2 py-1.5 pr-8 text-left enabled:cursor-pointer" disabled={!f.actor_id && transport.isDemoMode()}
                        title={syncTitle} aria-pressed={active}
                        onClick={() => { setActorId(f.actor_id, name); setRadarTab('all'); }}>
                        <span className="relative grid place-items-center rounded-full size-8 shrink-0 bg-[var(--bg-root)]/70 text-xs font-medium">
                          {name.slice(0, 1)}
                          {f.avatar && !failedAvatars.has(f.avatar) && (
                            <img
                              src={transport.resolveMediaUrl(f.avatar)}
                              loading="lazy"
                              alt=""
                              className="absolute inset-0 size-full rounded-full object-cover object-top"
                              onLoad={e => {
                                if (e.currentTarget.naturalWidth === 0) {
                                  setFailedAvatars(prev => new Set(prev).add(f.avatar!));
                                }
                              }}
                              onError={() => setFailedAvatars(prev => new Set(prev).add(f.avatar!))}
                            />
                          )}
                          {cardSyncing && (
                            <span className="absolute -top-0.5 -right-0.5 grid size-3.5 place-items-center rounded-full bg-[var(--soft)] text-[var(--ink)]">
                              <RefreshCw className="size-2.5 animate-spin" />
                            </span>
                          )}
                        </span>
                        <span className="min-w-0 max-w-36 space-y-0.5">
                          <strong className={`block truncate text-xs font-semibold leading-tight ${active ? 'text-[var(--ink)]' : 'text-[var(--text-primary)]'}`}>
                            {name}
                          </strong>
                          <span className={`block truncate text-[11px] leading-tight tabular-nums ${metricsTone}`}>
                            {metricsText}
                            {statusTag && <span className={statusTag.tone}> · {statusTag.label}</span>}
                          </span>
                        </span>
                      </button>
                      <button type="button" aria-label={`取消追更 ${name}`} title="取消追更" disabled={saving || transport.isDemoMode()}
                        className="absolute top-1/2 right-1.5 -translate-y-1/2 grid place-items-center size-6 bg-[var(--bg-root)]/75 rounded-full cursor-pointer hover:bg-[var(--danger)]/50 [@media(hover:hover)]:md:opacity-0 group-hover:opacity-100 focus:opacity-100 focus-visible:opacity-100"
                        onClick={() => void cancelFollow(name, subscription, f.actor_id)}><X className="size-3" /></button>
                    </div>
                  );
                })}
              </>
            );
            const canExpandActors = actorEntries.length > 4;
            return (
              <div className="space-y-2">
                <div className="flex flex-wrap sm:flex-nowrap items-center gap-2 min-w-0">
                  <RadarRoster key={authKey} actors={actorEntries} busy={syncing || saving} demo={transport.isDemoMode() || bossMode}
                    openActor={(id, name) => {setActorId(id, name); setRadarTab('all');}}
                    check={names => void handleSync('incremental', 0, names)} />
                  {!actorStripExpanded ? (
                    <HorizontalScrollRail
                      railRef={actorRail}
                      ariaLabel="追更演员列表"
                      className="order-last basis-full w-full min-w-0 sm:order-none sm:basis-auto sm:w-auto sm:flex-1"
                      trackClassName="flex items-center gap-2 pb-0.5"
                    >
                      {actorChips}
                    </HorizontalScrollRail>
                  ) : (
                    <div className="order-last basis-full w-full text-xs text-[var(--text-dim)] sm:order-none sm:basis-auto sm:w-auto sm:flex-1">
                      已展开全部 <strong className="text-white tabular-nums">{actorEntries.length}</strong> 位追更演员，点击即可筛选
                    </div>
                  )}
                  {canExpandActors && (
                    <GlassCapsule
                      size="sm"
                      active={actorStripExpanded}
                      aria-expanded={actorStripExpanded}
                      className="ml-auto shrink-0 sm:ml-0"
                      onClick={() => setActorStripExpanded((v) => !v)}
                      title={actorStripExpanded ? '收起为单行横条' : `向下展开全部 ${actorEntries.length} 位追更演员`}
                    >
                      <span>{actorStripExpanded ? '收起' : `展开全部 (${actorEntries.length})`}</span>
                      {actorStripExpanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                    </GlassCapsule>
                  )}
                </div>
                {actorStripExpanded && (
                  <div
                    role="region"
                    aria-label="全部追更演员展开列表"
                    className="flex flex-wrap items-center gap-2 rounded-2xl border border-[var(--stroke)] bg-[var(--bg-raised)]/55 p-2.5"
                  >
                    {actorChips}
                  </div>
                )}
              </div>
            );
          })()}

          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {collection && <span className="inline-flex flex-wrap items-center gap-2 text-sm font-medium tabular-nums">
              <span>
                正片已收 {collection.owned} / {collection.total} 部
                {collection.total > 0 && <span className="ml-2 text-[var(--ink)]">{(collection.owned * 100 / collection.total).toFixed(1)}%</span>}
              </span>
              {(collection.folded > 0 || collection.review > 0) && (
                <span className="text-[11px] font-normal text-[var(--text-faint)]">
                  {[
                    collection.folded > 0 ? `已滤合集/特典 ${collection.folded}` : '',
                    collection.review > 0 ? `待核对 ${collection.review}` : '',
                  ].filter(Boolean).join(' · ')}
                </span>
              )}
            </span>}
            {!transport.isDemoMode() && selected?.actor_name && !bossMode &&
              <RadarCatalogue key={authKey + ':' + selected.actor_name} owner={authKey}
                name={selected.actor_name} stamp={selectedMeta?.lastAttempt} busy={syncing}
                onCheck={() => void handleSync('incremental', 0, [selected.actor_name])} />}
            <StatusBanner
              data={radarData}
              selected={selected}
              selectedMeta={selectedMeta}
              entries={trackedEntries}
              syncing={syncing}
              syncLabel={syncLabel}
              syncTargetActorId={syncTargetActorId}
              demoMode={transport.isDemoMode()}
              isAdmin={isAdmin}
              resetKey={authKey}
              onRetry={(targetId) => void handleSync('incremental', targetId, byName)}
              onContinue={name => void handleSync('incremental', 0, [name])}
            />
          </div>
          <div className="flex items-center justify-between gap-2">
            <div
              role="tablist"
              aria-label="缺片分类"
              className="grid grid-cols-5 min-w-0 max-w-full flex-1 sm:flex sm:flex-none items-center gap-0.5 rounded-2xl sm:rounded-full glass-bar edge-light-subtle p-0.5 text-xs whitespace-nowrap"
            >
              {tabs.map(t => {
                const active = radarTab === t.key;
                return (
                  <button
                    key={t.key}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    aria-label={t.label + ' ' + (radarData?.tab_counts?.[t.key] ?? '—')}
                    onClick={() => setRadarTab(t.key)}
                    className={`inline-flex flex-col sm:flex-row cursor-pointer items-center sm:gap-1 rounded-xl sm:rounded-full sm:px-2.5 py-1 transition-colors ${
                      active
                        ? 'bg-[var(--soft)] font-semibold text-[var(--ink)]'
                        : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06]'
                    }`}
                  >
                    <span className="sm:hidden">{t.label.slice(0, 2)}</span>
                    <span className="hidden sm:inline">{t.label}</span>
                    <span className="tabular-nums opacity-75">{radarData?.tab_counts?.[t.key] ?? '—'}</span>
                  </button>
                );
              })}
            </div>
            {!transport.isDemoMode() && !bossMode && !actorName && !!radarData?.tab_counts?.all && (
              <GlassCapsule
                size="sm"
                className="shrink-0"
                title={collection ? "查看已进入挑选的缺片" : "前往片库挑选页集中处理缺片"}
                onClick={() => navigate('/library/picks?state=all&gaps=' + actorId)}
              >
                {collection ? '已选作品' : '去挑选'} <span aria-hidden="true">›</span>
              </GlassCapsule>
            )}
          </div>
          {radarFailed && <GlassCapsule onClick={() => void refetchRadar()}>雷达加载失败，请检查连接后重试</GlassCapsule>}
          {loadingRadar ? <RefreshCw className="mx-auto size-5 animate-spin" aria-label="正在加载雷达" />
            : radarItems.length ? <>
                <CinemaGrid items={collectionVisibleItems} {...gridProps} />
                {hasMoreCollectionItems && <div className="flex justify-center">
                  <GlassCapsule
                    disabled={loadingMoreCollection}
                    onClick={() => {
                      if (visibleCards > loadedCollectionCount) {
                        void refetchRadar();
                      } else {
                        setVisibleCards(n => n + 36);
                      }
                    }}
                  >
                    {loadingMoreCollection
                      ? `加载中… · 已加载 ${loadedCollectionCount} / ${collectionTotalItems} 个编号`
                      : `加载更多 · 已加载 ${loadedCollectionCount} / ${collectionTotalItems} 个编号`}
                  </GlassCapsule>
                </div>}
              </>
            : collection && !radarFailed && !isScopeSyncing ? <EmptyGlassState icon={<RadarIcon className="size-6" />}
                title={radarTab === 'all' ? '当前没有已确认的缺片' : '当前没有' + tabs.find(t => t.key === radarTab)?.label + '作品'}
                desc={collection.review ? `还有 ${collection.review} 个编号待核对，可在作品目录查看。` : '可切换分类或更新此演员。'}
                action={radarTab !== 'all' && <GlassCapsule onClick={() => setRadarTab('all')}>全部缺片</GlassCapsule>} />
            : !radarFailed && (() => {
              const hasAllItems = radarTab !== 'all' && (radarData?.tab_counts?.all ?? 0) > 0;
              if (isScopeSyncing) {
                return <EmptyGlassState icon={<RadarIcon className="size-6" />}
                  title={syncTargetActorId && syncTargetActorId > 0 && syncLabel
                    ? `正在检查「${syncLabel}」（仅此演员）并与片库比对…`
                    : syncLabel ? `正在检查「${syncLabel}」并与片库比对…` : '正在检查全部追更订阅并与片库比对…'}
                  desc="检查完成后将自动刷新订阅状态、雷达与待审池" />;
              }
              if (scopedEntries.length === 0 && trackedEntries.length === 0) {
                return <EmptyGlassState icon={<RadarIcon className="size-6" />}
                  title="还没有追更订阅"
                  desc="点击顶部「追更」添加演员、厂牌、系列、导演、关键词或动画系列，或在创作者页关注创作者"
                  action={!transport.isDemoMode() && <PrimaryCta size="sm" onClick={() => openDrawer('subscribe')}><Plus className="size-3.5" /> 添加追更</PrimaryCta>} />;
              }
              if (scopedEntries.some(e => checkpoint(e.meta)) && !scopedPartialEntries.length && !scopedFailedEntries.length && !hasAllItems) {
                return <EmptyGlassState icon={<RadarIcon className="size-6" />} title="当前筛选下暂未发现缺片"
                  desc="仍有作品待续查。可在演员名单里查看进度，或等待下一次自动检查。" />;
              }
              if (scopedPartialEntries.length > 0 && scopedOkCount === 0 && scopedFailedEntries.length === 0) {
                const firstPartial = scopedPartialEntries[0];
                const partAttempt = formatSyncTime(firstPartial.meta.lastAttempt);
                const partSync = formatSyncTime(firstPartial.meta.lastSync);
                const descParts = [
                  partAttempt ? `本轮 ${partAttempt}` : '本轮部分结果',
                  `本轮返回 ${firstPartial.meta.lastFetched ?? 0} 条，新增待审 ${firstPartial.meta.lastAdded ?? 0} 部`,
                  firstPartial.meta.lastSources.length > 0 ? `有结果来源：${firstPartial.meta.lastSources.join('、')}` : '',
                  partSync ? `上次完整成功：${partSync}` : '',
                  formatErrorWithHint(firstPartial.kind, firstPartial.meta.lastError, firstPartial.meta.unconfiguredCreator, true),
                ].filter(Boolean).join(' · ');
                return <EmptyGlassState icon={<AlertCircle className="size-6" />}
                  title={selected ? `「${selected.actor_name}」本轮仅获得部分结果` : '本轮仅获得部分结果'}
                  desc={descParts}
                  action={<div className="flex flex-wrap justify-center gap-2">
                    {hasAllItems && <GlassCapsule size="sm" onClick={() => setRadarTab('all')}>查看全部缺片提醒</GlassCapsule>}
                    {!transport.isDemoMode() && !activeJustSaved && (
                      <PrimaryCta size="sm" disabled={syncing} onClick={() => void handleSync('incremental', selected?.actor_id || 0)}>
                        <RefreshCw className="size-3.5" /> {selected ? '仅更新此演员' : '增量更新全部'}
                      </PrimaryCta>
                    )}
                  </div>} />;
              }
              if (scopedFailedEntries.length > 0 && scopedOkCount === 0 && scopedPartialEntries.length === 0) {
                const onlyUnconfiguredCreators = scopedFailedEntries.every(e => e.meta.unconfiguredCreator);
                const firstFail = scopedFailedEntries[0];
                const failAttempt = formatSyncTime(firstFail.meta.lastAttempt);
                const failSync = formatSyncTime(firstFail.meta.lastSync);
                const descParts = [
                  failAttempt ? `本轮 ${failAttempt}` : '',
                  formatErrorWithHint(firstFail.kind, firstFail.meta.lastError, firstFail.meta.unconfiguredCreator),
                  failSync ? `上次完整成功：${failSync}` : '',
                ].filter(Boolean).join(' · ');
                return <EmptyGlassState icon={<AlertCircle className="size-6" />}
                  title={onlyUnconfiguredCreators
                    ? '未配置创作者来源'
                    : selected ? `「${selected.actor_name}」最近检查失败` : '最近检查失败'}
                  desc={descParts}
                  action={<div className="flex flex-wrap justify-center gap-2">
                    {hasAllItems && <GlassCapsule size="sm" onClick={() => setRadarTab('all')}>查看全部缺片提醒</GlassCapsule>}
                    {!transport.isDemoMode() && !activeJustSaved && (
                      <PrimaryCta size="sm" disabled={syncing} onClick={() => void handleSync('incremental', selected?.actor_id || 0)}>
                        <RefreshCw className="size-3.5" /> {selected ? '仅更新此演员' : '增量更新全部'}
                      </PrimaryCta>
                    )}
                    {onlyUnconfiguredCreators && (
                      <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=plugins')}>配置创作者来源 ›</GlassCapsule>
                    )}
                  </div>} />;
              }
              if (scopedNeverEntries.length > 0 && scopedOkCount === 0 && scopedPartialEntries.length === 0 && scopedFailedEntries.length === 0) {
                return <EmptyGlassState icon={<RadarIcon className="size-6" />}
                  title="订阅待检查"
                  desc="可以现在更新。已开启定时检查时，也可以等下一轮。"
                  action={!transport.isDemoMode() && !activeJustSaved && (
                    <PrimaryCta size="sm" disabled={syncing} onClick={() => void handleSync('incremental', selected?.actor_id || 0)}>
                      <RefreshCw className="size-3.5" /> {selected ? '仅更新此演员' : '增量更新全部'}
                    </PrimaryCta>
                  )} />;
              }
              const pendingOrIssueTotal = scopedPartialEntries.length + scopedFailedEntries.length + scopedNeverEntries.length;
              if (pendingOrIssueTotal > 0) {
                const detailParts = [
                  scopedPartialEntries.length ? `${scopedPartialEntries.length} 项部分结果` : '',
                  scopedFailedEntries.length ? `${scopedFailedEntries.length} 项失败` : '',
                  scopedNeverEntries.length ? `${scopedNeverEntries.length} 项未检查` : '',
                ].filter(Boolean).join('、');
                return <EmptyGlassState icon={<RadarIcon className="size-6" />}
                  title="当前筛选下暂无待补作品"
                  desc={scopedOkCount > 0
                    ? `另有 ${detailParts}；已完成的 ${scopedOkCount} 项当前无符合条件的新缺片`
                    : `当前包含 ${detailParts}，暂未产生可展示的待补作品`}
                  action={<div className="flex flex-wrap justify-center gap-2">
                    {hasAllItems && <GlassCapsule size="sm" onClick={() => setRadarTab('all')}>查看全部缺片提醒</GlassCapsule>}
                    {!transport.isDemoMode() && !activeJustSaved && (
                      <GlassCapsule size="sm" disabled={syncing} onClick={() => void handleSync('incremental', selected?.actor_id || 0)}>
                        <RefreshCw className="size-3.5" /> {selected ? '仅更新此演员' : '增量更新全部'}
                      </GlassCapsule>
                    )}
                  </div>} />;
              }
              const activeTabLabel = tabs.find(t => t.key === radarTab)?.label || '当前筛选';
              const selectedZeroKnown = Boolean(selected && selected.total_count === 0 && selected.owned_count === 0);
              return <EmptyGlassState icon={<CheckCircle2 className="size-6" />}
                title={radarTab === 'all'
                  ? (selectedZeroKnown ? '已完成检查，暂未查到作品' : '已完成检查，暂无缺片')
                  : `「${activeTabLabel}」下暂无作品`}
                desc={selectedZeroKnown
                  ? `已完成检查${scopedLatestOkIso ? `（${formatSyncTime(scopedLatestOkIso)}）` : ''}，暂未查到该演员的已知作品记录`
                  : `已完成检查${scopedLatestOkIso ? `（${formatSyncTime(scopedLatestOkIso)}）` : ''}，当前没有需要补齐的新作`}
                action={radarTab !== 'all' && <GlassCapsule size="sm" onClick={() => setRadarTab('all')}>查看全部缺片提醒</GlassCapsule>} />;
            })()}

          {noiseCount > 0 && (
            <div className="space-y-4 border-t border-[var(--stroke)] pt-4">
              <button aria-expanded={showNoise} className="w-full py-2 text-sm text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                onClick={() => setShowNoise(!showNoise)}>已自动过滤 {noiseCount} 部合集 / VR（{showNoise ? '收起' : '展开核查'}）</button>
              {showNoise && <CinemaGrid items={noiseItems} noise {...gridProps} />}
            </div>
          )}

          {preview && (
            <GalleryDialog title={preview.number} onClose={() => setPreview(null)}
              tools={<span className="text-xs text-[var(--text-dim)] tabular-nums">
                {[preview.release_date, preview.runtime ? `${preview.runtime} 分钟` : ''].filter(Boolean).join(' · ')}
              </span>}>
              <div className="space-y-4">
                <RadarCover key={preview.number} item={preview} full onRetry={() => { cachedFailedStillsRef.current = { key: '', urls: new Set() }; setFailedStills(new Set()); }} />
                <div className="space-y-2">
                  <h3 className="font-semibold leading-relaxed break-words">{preview.title || preview.number}</h3>
                  {preview.pick_state === 'folded_compilation' && <GlassCapsule size="sm" onClick={() => {
                  setPreview(null);
                  navigate('/library/picks?state=folded_compilation&gaps=' + actorId + '&key=' + encodeURIComponent(preview.canonical_key || preview.number));
                }}>挑选页已折叠 · 查看并纠正</GlassCapsule>}
                {previewAttribution && previewAttribution.hitBadges.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-1.5 text-xs">
                      <span className="text-[var(--text-dim)]">命中原因：</span>
                      {previewAttribution.hitBadges.map(m => (
                        <span key={`${m.kind}:${m.target_value}`}
                          className={`rounded-full px-2.5 py-0.5 ${
                            m.kind === 'actor'
                              ? 'bg-[var(--soft)] text-[var(--ink)]'
                              : 'bg-[var(--stroke)] text-[var(--text-dim)]'
                          }`}>
                          {kindLabel(m.kind)} · {m.target_value}
                        </span>
                      ))}
                    </div>
                  ) : previewAttribution?.actorLabel ? (
                    <p className="text-xs text-[var(--text-dim)]">演员 · {previewAttribution.actorLabel}</p>
                  ) : null}
                </div>
                {(() => {
                  const key = radarImageIdentity(preview, authUser && !bossMode ? authKey : '').itemKey;
                  const failed = radarCoverFailedCache.get(key);
                  const now = Date.now();
                  if (cachedFailedStillsRef.current.key !== key) cachedFailedStillsRef.current = { key, urls: new Set() };
                  const heldFailed = cachedFailedStillsRef.current.urls;
                  const visibleStills = (preview.stills ?? []).filter(url => {
                    if (!url) return false;
                    if ((failed?.get(url) ?? 0) > now) { heldFailed.add(url); return false; }
                    return !failedStills.has(url) && !heldFailed.has(url);
                  });
                  if (!visibleStills.length) return null;
                  const markStillFailed = (url: string) => {
                    rememberRadarCoverFailure(authUser && !bossMode ? authKey : '', key, url);
                    setFailedStills(prev => new Set(prev).add(url));
                  };
                  return (
                    <div className="flex gap-2 overflow-x-auto pb-1">
                      {visibleStills.map((url, index) => (
                        <button key={`${index}-${url}`} type="button" className="shrink-0 cursor-zoom-in"
                          onClick={() => openLightbox(visibleStills.map(src => ({ url: src, title: preview.number })), index)}>
                          {isReviewArtworkPath(url) ? (
                            <ReviewArtwork url={url} alt={`${preview.number} 剧照 ${index + 1}`} className="h-24 rounded-xl object-cover" onUnavailable={() => markStillFailed(url)} />
                          ) : (
                            <QueuedImage
                              alt={`${preview.number} 剧照 ${index + 1}`}
                              src={transport.resolveMediaUrl(url)}
                              className="h-24 rounded-xl object-cover"
                              loading="lazy"
                              onLoad={e => { if (e.currentTarget.naturalWidth === 0) markStillFailed(url); }}
                              onError={() => markStillFailed(url)}
                            />
                          )}
                        </button>
                      ))}
                    </div>
                  );
                })()}
                <div className="flex flex-wrap gap-2">
                  {blockedPreview && <span className="text-xs text-[var(--gold)]">{preview.pick_reason || (preview.pick_state === 'uncertain' ? '来源记录待核对，暂不挑选' : '已有任务，可在下载中心查看')}</span>}
                  {canChoose(preview) && <PrimaryCta size="lg" disabled={gridProps.busy}
                    onClick={() => gridProps.change(preview, 'pick')}>挑选</PrimaryCta>}
                  <PrimaryCta size="lg" disabled={gridProps.busy || preview.pick_state === 'uncertain'} onClick={() => fromPicks(preview) ? navigate(viewWish(preview)) : gridProps.change(preview, preview.state === 'wanted' ? 'new' : 'wanted')}>
                    {fromPicks(preview) ? '查看想看' : preview.state === 'wanted' ? '♥ 已标想看' : '♡ 加入想看'}
                  </PrimaryCta>
                  <GlassCapsule size="lg" onClick={() => void copy(preview.number)}>复制番号</GlassCapsule>
                  <GlassCapsule size="lg" disabled={blockedPreview || !!sniffing || transport.isDemoMode()} onClick={() => void handleSniff(preview.number)}>
                    <Magnet className="size-4" /> {sniffing === preview.number ? '查找中…' : links?.length ? '重新查找' : '查找资源'}
                  </GlassCapsule>
                  {canOpenPreviewShelf && (!preview.collection || preview.pick_state !== 'unlisted') && !blockedPreview && (
                    <GlassCapsule
                      size="lg"
                      onClick={() => {
                        setPreview(null);
                        navigate(`/radar/shelf?number=${encodeURIComponent(previewShelfNumber)}`);
                      }}
                    >
                      <BookOpen className="size-4" /> 补充作品资料
                    </GlassCapsule>
                  )}
                  {preview.owned && !!preview.metadata_id && <GlassCapsule size="lg" onClick={() => navigate(`/item/${preview.metadata_id}`)}>查看库内详情</GlassCapsule>}
                </div>
                {sniffNotice(preview.number)}
                {links && <div ref={results} className="space-y-2 text-xs" aria-live="polite">
                  {links.length > 0 ? <div className="flex items-center justify-between">
                    <strong>可用资源 {links.length} 条</strong>
                    <button className="cursor-pointer text-[var(--text-dim)]" onClick={() => copyAllLinks(links)}>复制全部</button>
                  </div> : <span className="text-[var(--text-dim)]">{sniffIssues[preview.number]?.length ? '其他来源暂未找到可用链接。' : '暂无可用磁力或 ED2K 链接（可点击上方「查找资源」实时拉取）'}</span>}
                  {links.map((link, i) => (
                    <div key={i} className="flex flex-wrap gap-2 items-center rounded-xl bg-[var(--stroke)] px-2.5 py-2">
                      <div className="min-w-0 basis-full sm:flex-1 space-y-1">
                        <div className="truncate font-medium text-[var(--text-primary)]">{i + 1}. {describeResource(link)}</div>
                        <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-[var(--text-dim)]">
                          {(link.badges || []).slice(0, 4).map((b) => (
                            <span key={b} className="rounded-md bg-white/[0.08] px-1.5 py-0.5 text-[var(--text-secondary)]">{b}</span>
                          ))}
                          {link.size_text && <span className="tabular-nums font-medium text-[var(--accent)]">{link.size_text}</span>}
                        </div>
                      </div>
                      <RadarDownload choices={choices.isError ? undefined : choices.data} route={resolveDefaultDownloadRoute(choices.data, link.uri)} key={JSON.stringify([authKey, link.uri, preview.number])} number={preview.number} uri={link.uri} owned={preview.owned} multiple={links.length > 1} />
                      <GlassCapsule size="sm" onClick={() => void copy(link.uri, '已复制资源链接')}>复制</GlassCapsule>
                    </div>
                  ))}
                </div>}
              </div>
            </GalleryDialog>
          )}
        </section>
      )}
    </div>
  );
};
