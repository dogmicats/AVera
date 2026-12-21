import { SiteRulesPanel } from '@/components/admin/SiteRulesPanel';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { transport } from '@/adapters/transport';
import { EyeOff, Bell, Check, ChevronDown, ChevronUp, Copy, Magnet, Play, RefreshCw, CheckCheck, X } from 'lucide-react';
import { DramaPoster, LocalEpisodes, normalizeInventory, type DramaInventory } from './DramaLibrary';
import { SaveResource, resourceLabel } from '@/components/downloads/SaveResource';
import { copyToClipboard } from '@/utils/clipboard';
import { useApp } from '@/state/appStore';

import { PublicSources, SourceReportList, type SourceReport } from './DiscoverySources';

type FoundResource = { title: string; uri: string; size_text?: string; seeders?: number; source?: string; protocol?: string;
  coverage_label?: string; episode_range?: number[]; range_season?: number };
function overlap(row: FoundResource, owned?: DramaInventory | null) {
  if (!owned || owned.state !== 'ready' || row.episode_range?.length !== 2) return '';
  const [a, b] = row.episode_range;
  const seasons = new Set(owned.episodes.map(ep => ep.season));
  if (!row.range_season && seasons.size !== 1) return ' · 季数待确认';
  const count = owned.episodes.filter(ep => ep.number >= a && ep.number <= b && ep.versions.length &&
    (!row.range_season || row.range_season === ep.season)).length;
  return count === b-a+1 ? ' · 这些集数已在库' : ' · 与库内重叠 ' + count + ' 集';
}

export interface Series {
  tagline?: string;
  theme?: string;
  key: string;
  title: string;
  source: string;
  site_origin?: string;
  source_name: string;
  reported: number;
  complete: boolean;
  reference: boolean;
  rank: number;
  page_url?: string;
  episodes: { number: number; page_url?: string }[];
  following: boolean;
  checking: boolean;
  new_numbers: number[];
  warning: string;
  checked_at: string;
  revision: number;
  status: string;
  disabled?: boolean;
  notice?: string;
  same_title?: string[];
  poster_url?: string;
  cover_state?: 'ready' | 'pending' | 'network' | 'unavailable' | 'missing';
  cover_retryable?: boolean;
  cover_hint?: string;
  library?: DramaInventory;
  shelf?: DramaInventory;
}

interface Props {
  item: Series;
  expanded: boolean;
  busy: boolean;
  pending: boolean;
  canFetch: boolean;
  alternatives: Series[];
  active: boolean;
  sessionScope?: string;
  sourceDegraded?: boolean;
  boardWarning?: string;
  boardBannerVisible?: boolean;
  boardCoverBusy?: boolean;
  coverRetrying?: boolean;
  cardRef?: (node: HTMLElement | null) => void;
  onExpand: () => void;
  onFollow: () => void;
  onCheck: () => void;
  onSeen: () => void;
  onRetryCover?: () => void;
  onSelectAlternative?: (key: string) => void;
  onSniff?: () => void;
  onHide?: () => void;
  hiddenHere?: boolean;
}

const LEGACY_EPISODE_LIMIT = 24;

function safeText(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  return raw.replace(/[\u0000-\u001f\u007f]+/g, ' ').trim();
}

function safeNotice(raw: unknown): string {
  return safeText(raw)
    .replace(/https?:\/\/\S+/gi, '外部来源')
    .replace(/[a-z0-9._%+-]+:[^@\s]+@/gi, '')
    .trim();
}

function when(stamp: string) {
  const value = new Date(stamp);
  return Number.isFinite(+value) ? value.toLocaleString('zh-CN', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }) : '';
}

function posterKind(raw?: string): 'none' | 'asset' | 'thumb' {
  if (typeof raw !== 'string') return 'none';
  const trimmed = raw.trim();
  if (!trimmed || !trimmed.startsWith('/') || trimmed.startsWith('//')) return 'none';
  if (/[\u0000-\u001f\u007f\s<>'"\\]/.test(trimmed)) return 'none';
  const [beforeHash] = trimmed.split('#', 1);
  const [pathname, search = ''] = beforeHash.split('?', 2);
  if (!/^\/api\/v1\/media\/(?:asset|thumb\/[1-9]\d*)$/.test(pathname)) return 'none';
  const query = new URLSearchParams(search);
  if (!query.get('sig') || !query.get('exp')) return 'none';
  return pathname.startsWith('/api/v1/media/thumb/') ? 'thumb' : 'asset';
}

export function SeriesRow({
  item,
  expanded,
  busy,
  pending,
  canFetch,
  alternatives,
  active,
  sessionScope = '',
  sourceDegraded = false,
  boardWarning = '',
  boardBannerVisible = true,
  boardCoverBusy = false,
  coverRetrying = false,
  cardRef,
  onExpand,
  onFollow,
  onCheck,
  onSeen,
  onRetryCover,
  onSelectAlternative,
  onSniff,
  onHide,
  hiddenHere,
}: Props) {
  const [showAllLegacy, setShowAllLegacy] = useState(false);

  const isRef = Boolean(item.reference);
  const title = safeText(item.title) || '未命名剧目';
  const sourceLabel = safeText(item.source_name) || safeText(item.source);
  const statusText = safeText(item.status) || (item.reported > 0 ? `${item.complete ? '全' : '更新至'} ${item.reported} 集` : '');
  const unreadList = isRef || !Array.isArray(item.new_numbers)
    ? []
    : Array.from(new Set(item.new_numbers.filter((n) => Number.isInteger(n) && n > 0)));
  const unreadSet = new Set(unreadList);

  const navigate = useNavigate();
  const inventory = normalizeInventory(item.shelf ?? item.library);
  const openDrama = () => navigate('/library/dramas/' + (inventory?.key || 'catalog-' + encodeURIComponent(item.key)));
  const hasLocalLibrary = Boolean(inventory);
  const localCount = inventory ? inventory.episodes.filter((ep) => ep.versions.length > 0).length : 0;
  const playableCount = inventory
    ? inventory.episodes.filter((ep) => ep.versions.some((v) => v.online)).length
    : 0;
  const canExpand = !isRef || hasLocalLibrary;

  const collapsedLocalText = inventory && !expanded
    ? inventory.state === 'ready' && localCount > 0
      ? inventory.summary ||
        (playableCount > 0
          ? playableCount < localCount
            ? `本地已收 ${localCount} 集 · ${playableCount} 集可播`
            : `本地可播 ${playableCount} 集`
          : `本地已收 ${localCount} 集（离线）`)
      : inventory.state === 'ambiguous'
        ? inventory.summary || '同名待确认'
        : ''
    : '';
  const collapsedMissingText = inventory && !expanded && inventory.state === 'ready' ? inventory.missing : '';
  const hasCollapsedLocal = Boolean(collapsedLocalText || collapsedMissingText);

  const legacyNumbers = isRef || !Array.isArray(item.episodes)
    ? []
    : Array.from(
        new Set(
          item.episodes
            .map((ep) => Number(ep?.number))
            .filter((n) => Number.isInteger(n) && n > 0),
        ),
      );
  const visibleLegacy = showAllLegacy || legacyNumbers.length <= LEGACY_EPISODE_LIMIT
    ? legacyNumbers
    : legacyNumbers.slice(0, LEGACY_EPISODE_LIMIT);

  const warn = safeNotice(item.warning);
  const notice = safeNotice(item.notice);
  const normalizedBoardWarn = safeNotice(boardWarning);
  const sameAsBoardWarning = Boolean(
    warn &&
      normalizedBoardWarn &&
      (warn === normalizedBoardWarn || warn.includes(normalizedBoardWarn) || normalizedBoardWarn.includes(warn)),
  );
  const showCollapsedWarn = Boolean(warn) && !sourceDegraded && !sameAsBoardWarning;
  const showExpandedWarn = Boolean(warn) && (!boardBannerVisible || !sameAsBoardWarning);

  const matches = alternatives.filter((other) => Boolean(other) && other.key !== item.key && other.source !== item.source);
  const writeDisabled = busy || pending;
  const posterType = posterKind(item.poster_url);
  const missingCover = posterType === 'none' && item.cover_state !== 'ready';
  const coverPending = item.cover_state === 'pending' || coverRetrying;
  const coverHint = safeNotice(item.cover_hint);
  const canShowCoverRetry = Boolean(
    expanded &&
      missingCover &&
      canFetch &&
      !item.disabled &&
      onRetryCover &&
      (item.cover_retryable === true || coverRetrying),
  );
  const coverRetryDisabled = writeDisabled || coverPending || boardCoverBusy;
  const coverNoteText = !missingCover
    ? ''
    : coverHint ||
      (coverPending
        ? '正在重新获取封面'
        : item.cover_state === 'network'
          ? '封面获取超时，暂以剧名显示'
          : item.cover_state === 'unavailable'
            ? '来源封面暂不可解码，可待来源刷新'
            : item.cover_state === 'missing'
              ? '来源暂未提供封面，可待来源刷新'
              : canShowCoverRetry
                ? '暂缺封面'
                : '');
  const showExpandedCoverInfo = Boolean(expanded && missingCover && (coverNoteText || canShowCoverRetry));
  const btn = 'min-h-8 sm:min-h-9 py-1 sm:py-1.5 px-2.5 rounded-full border text-[11px] whitespace-nowrap inline-flex items-center justify-center gap-1 shrink-0 cursor-pointer disabled:opacity-50 transition-colors';
  const subBtn = 'min-h-8 sm:min-h-9 py-1 sm:py-1.5 px-2.5 rounded-full border text-[11px] inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 transition-colors';

  const actionButtons = (canExpand || !isRef || onSniff) ? (
    <div className={expanded ? 'flex flex-wrap items-center gap-1.5 pt-0.5' : 'flex items-center gap-1.5 mt-auto sm:px-3 sm:pb-3'}>
      {hasLocalLibrary && playableCount > 0 ? (
        <button
          type="button"
          onClick={openDrama}
          className={`${btn} ${expanded ? '' : 'flex-1 min-w-0'} border-[rgba(var(--ink-rgb),0.45)] bg-[var(--soft)] hover:bg-[var(--hover)] text-[var(--ink)] font-semibold`}
        >
          <Play className="w-3 h-3 fill-current" />
          续播 ({playableCount}集)
        </button>
      ) : onSniff ? (
        <button
          type="button"
          onClick={onSniff}
          className={`${btn} ${expanded ? '' : 'flex-1 min-w-0'} border-[var(--stroke-hi)] bg-[var(--soft)] hover:bg-[var(--hover)] text-[var(--ink)] font-medium`}
        >
          <Magnet className="w-3 h-3" />
          搜片源
        </button>
      ) : null}
      {canExpand && (
        <button
          type="button"
          onClick={onExpand}
          disabled={busy && !expanded}
          aria-expanded={expanded}
          className={`${btn} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.12] text-white/85`}
        >
          {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          {expanded ? '收起' : item.disabled ? '记录' : '分集'}
        </button>
      )}
      {!isRef && (
        <button
          type="button"
          disabled={busy || ((!active || item.disabled) && !item.following)}
          title={item.following ? '取消追更' : '追更这部剧'}
          onClick={onFollow}
          className={`${btn} ${
            item.following
              ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold'
              : 'bg-white/[0.05] hover:bg-white/[0.12] border-[var(--stroke)] text-white/80'
          }`}
        >
          {pending && !expanded ? <RefreshCw className="w-3 h-3 animate-spin" /> : item.following ? <Check className="w-3 h-3" /> : <Bell className="w-3 h-3" />}
          {item.following ? '已追' : '追更'}
        </button>
      )}
    </div>
  ) : null;

  return (
    <article
      ref={cardRef}
      data-testid="drama-series"
      aria-busy={pending}
      className={`relative rounded-2xl border min-w-0 scroll-mt-20 scroll-mb-24 transition-colors flex flex-col overflow-hidden ${
        expanded
          ? 'col-span-full p-3 sm:p-4 gap-3 border-[var(--stroke-hi)] bg-white/[0.05]'
          : `p-2.5 sm:p-0 gap-2.5 sm:gap-0 ${
              unreadSet.size > 0 ? 'border-[var(--stroke-hi)] bg-white/[0.05]' : 'border-[var(--stroke)] bg-white/[0.03]'
            }`
      }`}
    >
      {onHide && <button type="button" onClick={onHide}
        className="absolute z-10 top-2 right-2 flex items-center gap-1 rounded-full p-2 text-xs bg-[var(--card)] border border-[var(--stroke)] cursor-pointer"
        aria-label={hiddenHere ? '恢复到榜单' : '在本机隐藏这部剧'}
        title={hiddenHere ? '恢复到榜单' : '在本机隐藏这部剧'}>
        {hiddenHere ? '恢复' : <EyeOff className="size-4" />}
      </button>}
      <div
        className={
          expanded
            ? 'flex items-start gap-3 sm:gap-4 min-w-0'
            : 'flex items-start gap-3 sm:flex-col sm:gap-0 min-w-0 flex-1'
        }
      >
        <button
          type="button"
          className={
            expanded
              ? 'relative shrink-0 rounded-xl text-left disabled:cursor-default enabled:cursor-pointer'
              : 'relative shrink-0 rounded-xl sm:w-full sm:rounded-none text-left disabled:cursor-default enabled:cursor-pointer'
          }
          onClick={openDrama}
          aria-label={`查看《${title}》整剧详情`}
          disabled={!canExpand || (busy && !expanded)}
        >
          <DramaPoster
            url={item.poster_url}
            title={title}
            itemKey={item.key}
            sessionScope={sessionScope}
            size={expanded ? 'sm' : 'md'}
            className={
              expanded
                ? 'w-[76px] sm:w-[96px] aspect-[3/4] rounded-xl'
                : 'w-[76px] sm:w-full aspect-[3/4] rounded-xl sm:rounded-none sm:border-x-0 sm:border-t-0'
            }
          />
          {!expanded && item.rank > 0 && (
            <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded-full bg-black/65 backdrop-blur-sm border border-white/15 text-[11px] font-semibold text-[var(--ink)] tabular-nums absolute top-2 left-2 z-[2] pointer-events-none">
              #{item.rank}
            </span>
          )}
          {!expanded && unreadSet.size > 0 && (
            <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded-full bg-black/75 backdrop-blur-sm border border-[var(--stroke-hi)] text-[10px] font-semibold text-[var(--ink)] tabular-nums absolute top-2 right-2 z-[2] pointer-events-none">
              新 +{unreadSet.size}
            </span>
          )}
        </button>

        <div
          className={
            expanded
              ? 'min-w-0 flex-1 flex flex-col gap-2'
              : 'min-w-0 flex-1 sm:w-full sm:px-3 sm:pt-3 sm:pb-2.5 flex flex-col gap-1.5'
          }
        >
          <div className="flex items-baseline gap-1.5 min-w-0">
            {item.rank > 0 && (
              <span
                className={`text-[11px] font-semibold text-[var(--ink)] shrink-0 tabular-nums ${
                  expanded ? '' : 'sm:hidden'
                }`}
              >
                #{item.rank}
              </span>
            )}
            <h3
              className={`min-w-0 max-w-full font-semibold text-white leading-snug [overflow-wrap:anywhere] ${
                expanded ? 'text-sm sm:text-base' : 'text-[13.5px] sm:text-sm line-clamp-2'
              }`}
            >
              {canExpand ? (
                <button
                  type="button"
                  className="text-left cursor-pointer hover:text-[var(--ink)] transition-colors [overflow-wrap:anywhere]"
                  onClick={openDrama}
                  disabled={busy && !expanded}
                >
                  {title}
                </button>
              ) : (
                title
              )}
            </h3>
          </div>

          {expanded && item.tagline && <p className="text-xs text-[var(--text-dim)]">{item.tagline}</p>}
          {/* 来源与更新进度（简练纯排版，不堆小胶囊） */}
          <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-[var(--text-dim)] min-w-0">
            <span className="max-w-[140px] truncate">{sourceLabel}</span>
            {statusText && (
              <>
                <span aria-hidden="true">·</span>
                <span
                  className={
                    expanded
                      ? 'text-[var(--text-dim)] min-w-0 max-w-full break-words leading-snug'
                      : 'text-[var(--text-dim)] truncate max-w-full'
                  }
                >
                  {statusText}
                </span>
              </>
            )}
            {isRef && (
              <>
                <span aria-hidden="true">·</span>
                <span className="text-white/75 shrink-0">仅榜单参考</span>
              </>
            )}
            {item.disabled && (
              <>
                <span aria-hidden="true">·</span>
                <span className="shrink-0">已停用</span>
              </>
            )}
          </div>

          {/* 收起态本地收录/离线状态（仅在有本地记录或同名待确认时展示，区分已收与可播） */}
          {hasCollapsedLocal && (
            <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] min-w-0 leading-snug">
              {collapsedLocalText && (
                <span
                  className={`max-w-full break-words ${
                    inventory?.state === 'ambiguous'
                      ? 'text-[var(--gold)]'
                      : playableCount > 0
                        ? 'text-white/95 font-medium'
                        : 'text-[var(--text-dim)]'
                  }`}
                >
                  {collapsedLocalText}
                </span>
              )}
              {collapsedMissingText && (
                <span className="text-[var(--gold)] max-w-full break-words">
                  {collapsedLocalText ? '· ' : ''}
                  {collapsedMissingText}
                </span>
              )}
            </div>
          )}

          {/* 个人新集提醒 */}
          {unreadSet.size > 0 && (
            expanded ? (
              <span className="self-start px-2 py-0.5 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[11px] text-[var(--ink)] font-semibold">
                提醒 · 新到 {unreadSet.size} 集
              </span>
            ) : (
              <p className="text-[11px] text-[var(--ink)] leading-snug truncate">
                新到第 {unreadList.slice(0, 4).join('、')} 集{unreadList.length > 4 ? ' 等' : ''}
              </p>
            )
          )}

          {!expanded && showCollapsedWarn && (
            <p className="text-[11px] text-[var(--gold)] leading-snug line-clamp-2 break-words">{warn}</p>
          )}
          {!expanded && notice && !pending && !warn && (
            <p role="status" className="text-[11px] text-[var(--ink)] leading-snug line-clamp-2 break-words">{notice}</p>
          )}

          {expanded && actionButtons}
        </div>
      </div>

      {!expanded && actionButtons}

      {expanded && showExpandedWarn && <p className="text-[11px] text-[var(--gold)] leading-snug break-words">{warn}</p>}
      {expanded && notice && !pending && !warn && <p role="status" className="text-xs text-[var(--ink)] break-words">{notice}</p>}

      {canExpand && expanded && (
        <div className="pt-2.5 border-t border-[var(--stroke)] flex flex-col gap-2.5 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px] text-[var(--text-dim)]">
            <span className="min-w-0 break-words">
              {item.checked_at
                ? `上次核对 ${when(item.checked_at)}`
                : isRef
                  ? '榜单参考'
                  : item.disabled
                    ? '来源已停用'
                    : '等待核对更新'}
            </span>
            {!isRef && (
              <div className="flex flex-wrap items-center gap-1.5">
                {unreadSet.size > 0 && (
                  <button
                    type="button"
                    disabled={writeDisabled}
                    onClick={onSeen}
                    title="仅清除本次新集提醒，不影响观看记录"
                    className={`${subBtn} border-[var(--stroke-hi)] bg-[var(--soft)] text-[var(--ink)]`}
                  >
                    <CheckCheck className="w-3 h-3" />标记这次已读
                  </button>
                )}
                {canFetch && !item.disabled && (
                  <button
                    type="button"
                    disabled={writeDisabled}
                    onClick={onCheck}
                    className={`${subBtn} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.12] text-white/80`}
                  >
                    <RefreshCw className={`w-3 h-3 ${pending ? 'animate-spin' : ''}`} />
                    {pending ? '核对中' : '重新核对分集'}
                  </button>
                )}
              </div>
            )}
          </div>

          {showExpandedCoverInfo && (
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-dim)] min-w-0">
              <span className="inline-flex items-center gap-1.5 min-w-0 break-words leading-snug">
                {coverPending && !canShowCoverRetry && (
                  <RefreshCw className="w-3 h-3 shrink-0 animate-spin text-[var(--ink)]" />
                )}
                <span>{coverNoteText}</span>
              </span>
              {canShowCoverRetry && (
                <button
                  type="button"
                  disabled={coverRetryDisabled}
                  onClick={onRetryCover}
                  aria-label={`补《${title}》封面`}
                  className={`${subBtn} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.12] text-white/80 shrink-0`}
                >
                  <RefreshCw className={`w-3 h-3 ${coverPending ? 'animate-spin' : ''}`} />
                  {coverPending ? '补图中…' : '补封面'}
                </button>
              )}
            </div>
          )}

          {item.disabled && (
            <p className="text-[11px] text-[var(--text-dim)] leading-snug">
              该来源已停用，已有记录与本地剧集仍可查看。
            </p>
          )}

          {item.shelf && item.library?.state === 'ready' && <p className="text-xs text-[var(--text-dim)]">仅本地副本 · {item.library.summary}</p>}
          {inventory ? (
            <>
              <LocalEpisodes library={inventory} newNumbers={unreadList} />
              {inventory.episodes.length === 0 && !inventory.note && !isRef && (
                <p className="text-xs text-[var(--text-dim)]">
                  {pending
                    ? '正在核对最新分集…'
                    : !active
                      ? '已暂停站外核对'
                      : !canFetch
                        ? (item.following ? '服务器将定时核对你追的剧。' : '追更后由服务器定时核对。')
                        : '暂未列出具体分集'}
                </p>
              )}
            </>
          ) : visibleLegacy.length > 0 ? (
            <div className="flex flex-col gap-2 min-w-0">
              <div
                className={`flex flex-wrap gap-1.5 min-w-0 ${
                  visibleLegacy.length > 16 ? 'max-h-56 sm:max-h-72 overflow-y-auto overscroll-contain pr-1' : ''
                }`}
              >
                {visibleLegacy.map((num) => (
                  <span
                    key={num}
                    className={`min-h-8 sm:min-h-9 px-2.5 sm:px-3 py-1 sm:py-1.5 rounded-lg border text-[11px] sm:text-xs inline-flex items-center gap-1 ${
                      unreadSet.has(num)
                        ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold'
                        : 'bg-white/[0.03] border-[var(--stroke)] text-white/80'
                    }`}
                  >
                    第{num}集
                    {unreadSet.has(num) && <span className="text-[10px]">新</span>}
                  </span>
                ))}
              </div>
              {legacyNumbers.length > LEGACY_EPISODE_LIMIT && (
                <div className="flex items-center">
                  <button
                    type="button"
                    onClick={() => setShowAllLegacy((prev) => !prev)}
                    className="min-h-8 px-3 py-1 rounded-full border border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[11px] text-white/80 inline-flex items-center gap-1 cursor-pointer transition-colors"
                  >
                    {showAllLegacy ? (
                      <>
                        <ChevronUp className="w-3.5 h-3.5" />
                        <span>收起部分分集</span>
                      </>
                    ) : (
                      <>
                        <ChevronDown className="w-3.5 h-3.5" />
                        <span>展开其余 {legacyNumbers.length - visibleLegacy.length} 集（共 {legacyNumbers.length} 集）</span>
                      </>
                    )}
                  </button>
                </div>
              )}
            </div>
          ) : (
            <p className="text-xs text-[var(--text-dim)]">
              {pending
                ? '正在核对最新分集…'
                : item.disabled
                  ? '没有已保存的分集记录。'
                  : !active
                    ? '已暂停站外核对'
                    : !canFetch
                      ? (item.following ? '服务器将定时核对你追的剧。' : '追更后由服务器定时核对。')
                      : '暂未列出具体分集'}
            </p>
          )}

          {matches.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t border-[var(--stroke)] text-[11px] text-[var(--text-dim)]">
              <span>其他来源有同名剧，请核对版本</span>
              {matches.map((other) => {
                const otherSource = safeText(other.source_name) || safeText(other.source);
                const otherStatus = safeText(other.status);
                return onSelectAlternative ? (
                  <button
                    key={other.key}
                    type="button"
                    onClick={() => onSelectAlternative(other.key)}
                    className={`${subBtn} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.12] text-white/85`}
                  >
                    <span>查看 {otherSource}</span>
                    {otherStatus && <span className="text-[var(--text-dim)]">· {otherStatus}</span>}
                  </button>
                ) : (
                  <span
                    key={other.key}
                    className="px-2 py-0.5 rounded-full border border-[var(--stroke)] bg-white/[0.04] text-white/75"
                  >
                    {otherSource}
                    {otherStatus ? ` · ${otherStatus}` : ''}
                  </span>
                );
              })}
            </div>
          )}
        </div>
      )}
    </article>
  );
}

interface Directory {
  items: Series[];
  supports_site_rules?: boolean;
  boards: {
    reference?: boolean;
    source: string;
    name: string;
    checked_at: string;
    checking: boolean;
    warning: string;
    count: number;
    retry?: '' | 'board' | 'more';
    issue?: string;
    notice?: string;
    cover_missing?: number;
    cover_retryable?: number;
    cover_issue?: string;
    cover_pending?: boolean;
  }[];
  supports_repair?: boolean;
  active: boolean | null;
  more: boolean;
  pending: number;
  checking: boolean;
  covers_pending?: boolean;
  can_fetch: boolean;
  unread: number;
  message: string;
}

interface CatalogProps {
  scope: string;
  admin: boolean;
  browse: boolean;
  own: number;
  children: ReactNode;
}

const tabs = { list: '站外新剧', following: '我的追更', charts: '黄果榜单', own: '我的来源' };
type Tab = keyof typeof tabs;

export function DramaCatalog({ scope, admin, browse, own, children }: CatalogProps) {
  const [params, setParams] = useSearchParams();
  const asked = params.get('series');
  const tab: Tab = asked && Object.hasOwn(tabs, asked) ? asked as Tab : 'list';
  const [data, setData] = useState<Directory>();
  const [expanded, setExpanded] = useState('');
  const [term, setTerm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [settings, setSettings] = useState(false);
  const [repairSite, setRepairSite] = useState('');
  const [explained, setExplained] = useState('');
  const [coverDetailsOpen, setCoverDetailsOpen] = useState(false);
  const [retryingCoverKey, setRetryingCoverKey] = useState('');
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const [ownedSeries, setOwnedSeries] = useState<Array<{
    key: string;
    title: string;
    poster_url?: string;
    available: number;
    total: number;
    unread: number;
    resume?: { item_id: number; source_id: number; position: number; episode_label: string; finished: boolean } | null;
    next?: { item_id: number; source_id: number; position: number; episode_label: string; finished: boolean } | null;
    first?: { item_id: number; source_id: number; position: number; episode_label: string; finished: boolean } | null;
  }>>([]);
  const [publicSources, setPublicSources] = useState(['sukebei']);
  const [includeAll, setIncludeAll] = useState(false);
  const { authUser } = useApp();
  // ScopedShortDrama is remounted on an account change. Never persist titles or links.
  const preference = authUser?.local_scope ? 'avera.drama.hidden.' + authUser.local_scope : '';
  const [hiddenKeys, setHiddenKeys] = useState<string[]>(() => {
    try {
      const rows: unknown = preference && JSON.parse(localStorage.getItem(preference) || '[]');
      return Array.isArray(rows) ? rows.filter(k => typeof k === 'string').slice(-500) : [];
    } catch { return []; }
  });
  function toggleHide(key: string) {
    const next = hiddenKeys.includes(key) ? hiddenKeys.filter(k => k !== key) : [...hiddenKeys, key].slice(-500);
    setHiddenKeys(next);
    if (expanded === key) setExpanded('');
    try {
      if (preference) {
        localStorage.setItem(preference, JSON.stringify(next.filter(k => /^[a-f0-9]{16,64}$/i.test(k))));
        if (/^[a-f0-9]{16,64}$/i.test(key)) return;
      }
    } catch { /* Restricted storage: the in-memory preference still works. */ }
    pushToast('当前仅在本页生效', 'info');
  }
  const searchSeq = useRef(0);
  const [sniffModal, setSniffModal] = useState<{
    title: string;
    loading: boolean;
    items: FoundResource[]; report?: SourceReport[]; note?: string; inventory?: DramaInventory | null;
    error: string;
  } | null>(null);
  const qc = useQueryClient();
  const inflight = useRef<AbortController | null>(null);
  const writing = useRef(false);
  const initial = useRef(true);
  const epochRef = useRef(0);
  const prevScopeRef = useRef(scope);
  const cardNodesRef = useRef<Map<string, HTMLElement>>(new Map());
  const scrollIntentRef = useRef<{ key: string; mode: 'expand' | 'collapse' } | null>(null);

  const request = useCallback(async (path = '', body: object = {}) => {
    if (writing.current) return;
    inflight.current?.abort();
    const ac = new AbortController();
    inflight.current = ac;
    const reqEpoch = epochRef.current;
    writing.current = !!path;
    if (path) {
      setBusy(true);
      setMessage('');
    }
    setError('');
    try {
      const raw = await transport.request<Directory>(`/api/v1/short-dramas/catalog${path}`, {
        method: path ? 'POST' : 'GET',
        ...(path ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
        signal: ac.signal,
      });
      if (ac.signal.aborted || reqEpoch !== epochRef.current) return;
      if (!Array.isArray(raw?.boards) || !Array.isArray(raw?.items)) throw new Error();
      setData(raw);
      if (path) setMessage(safeNotice(raw.message));
      void qc.invalidateQueries({ queryKey: ['discovery-updates', scope], refetchType: 'none' });
    } catch (e) {
      if (ac.signal.aborted || reqEpoch !== epochRef.current) return;
      const status = (e as { status?: number })?.status;
      if (status === 401 || status === 403) {
        setData(undefined);
        setExpanded('');
        setMessage('');
      }
      setError(status === 409 && e instanceof Error && /^[\u4e00-\u9fff][^<>\n]{1,130}$/.test(e.message)
        ? safeNotice(e.message) : status === 401 ? '登录已失效，请重新登录。' : status === 403
          ? '当前账号无法执行此操作，请重新读取。' : '短剧目录暂时没有响应。可重试或先看「我的来源」。');
    } finally {
      if (inflight.current === ac) {
        inflight.current = null;
        writing.current = false;
        setBusy(false);
      }
    }
  }, [scope, qc]);

  useEffect(() => {
    epochRef.current += 1;
    inflight.current?.abort();
    inflight.current = null;
    writing.current = false;
    setBusy(false);
    if (prevScopeRef.current !== scope) {
      prevScopeRef.current = scope;
      initial.current = true;
      setData(undefined);
      setExpanded('');
      setTerm('');
      setError('');
      setMessage('');
      setSettings(false);
      setRepairSite('');
      setExplained('');
      setCoverDetailsOpen(false);
      setRetryingCoverKey('');
    }
    // A direct link, restored page or ordinary login must not activate a server-wide setting.
    void request(admin && browse ? '/visit' : '');
    return () => {
      epochRef.current += 1;
      inflight.current?.abort();
      inflight.current = null;
      writing.current = false;
    };
  }, [request, scope, admin, browse]);

  useEffect(() => {
    if (!data || busy || error || tab === 'own') return;
    if (initial.current) {
      initial.current = false;
      if (!browse && admin && data.active && !data.checking) {
        void request('/visit');
        return;
      }
    }
    // Only read the local server while a worker is busy or a member waits for a first check.
    const waiting = data.active && data.pending > 0;
    const coversPending =
      Boolean(data.covers_pending) ||
      data.boards.some((b) => Boolean(b.cover_pending)) ||
      data.items.some((it) => it.cover_state === 'pending');
    if (!data.checking && !coversPending && !waiting) return;
    const id = window.setTimeout(() => void request(), data.checking ? 1200 : coversPending ? 3000 : 10000);
    return () => window.clearTimeout(id);
  }, [request, data, busy, error, tab, admin, browse]);

  useEffect(() => {
    if (!message) return;
    const id = window.setTimeout(() => setMessage(''), 5500);
    return () => window.clearTimeout(id);
  }, [message]);

  useEffect(() => {
    const intent = scrollIntentRef.current;
    if (!intent) return;
    scrollIntentRef.current = null;
    if (typeof window === 'undefined' || typeof window.requestAnimationFrame !== 'function') return;
    const rafId = window.requestAnimationFrame(() => {
      const el = cardNodesRef.current.get(intent.key);
      if (!el || typeof el.getBoundingClientRect !== 'function' || typeof window.scrollTo !== 'function') return;
      const rect = el.getBoundingClientRect();
      const topSafe = 72;
      const bottomSafe = window.innerWidth < 640 ? 96 : 40;
      const usableBottom = window.innerHeight - bottomSafe;
      if (intent.mode === 'expand') {
        if (rect.top < topSafe || rect.top > usableBottom - 100) {
          window.scrollTo({ top: Math.max(0, window.scrollY + rect.top - topSafe), behavior: 'smooth' });
        } else if (rect.bottom > usableBottom) {
          const available = Math.max(160, usableBottom - topSafe);
          const nextTop =
            rect.height <= available
              ? window.scrollY + (rect.bottom - usableBottom)
              : window.scrollY + rect.top - topSafe;
          window.scrollTo({ top: Math.max(0, nextTop), behavior: 'smooth' });
        }
      } else if (rect.top < topSafe || rect.bottom > usableBottom) {
        window.scrollTo({ top: Math.max(0, window.scrollY + rect.top - 96), behavior: 'smooth' });
      }
    });
    return () => window.cancelAnimationFrame(rafId);
  }, [expanded, tab]);

  function show(next: Tab) {
    const updated = new URLSearchParams(params);
    updated.set('series', next);
    setParams(updated, { replace: true });
    setTerm('');
    setExplained('');
    setCoverDetailsOpen(false);
    setRetryingCoverKey('');
    setRepairSite('');
    setExpanded('');
    setSettings(false);
    setMessage('');
  }

  useEffect(() => {
    let alive = true;
    void transport.request<{ items?: typeof ownedSeries }>('/api/v1/short-dramas/library', { cache: 'no-store' })
      .then((res) => {
        if (alive && Array.isArray(res?.items)) {
          setOwnedSeries(res.items.filter((x) => (x.available || 0) > 0).slice(0, 8));
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [scope]);

  const closeSearch = () => { ++searchSeq.current; setSniffModal(null); };
  useEffect(() => { closeSearch(); setTerm(''); setIncludeAll(false); return () => { ++searchSeq.current; }; }, [scope]);
  const handleSniffDrama = async (dramaTitle: string, inventory?: DramaInventory | null) => {
    const requestNo = ++searchSeq.current;
    const cleanTitle = safeText(dramaTitle);
    if (!cleanTitle) return;
    setSniffModal({ title: cleanTitle, loading: true, items: [], error: '' });
    try {
      const res = await transport.request<{
        items?: FoundResource[]; source_report?: SourceReport[]; note?: string;
      }>('/api/v1/short-dramas/catalog/sniff', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: cleanTitle, limit: 24, public_sources: publicSources }),
      });
      if (searchSeq.current !== requestNo) return;
      setSniffModal({ title: cleanTitle, report: res.source_report, note: res.note, inventory, loading: false, items: Array.isArray(res?.items) ? res.items : [], error: '' });
    } catch (err) {
      if (searchSeq.current !== requestNo) return;
      setSniffModal({
        title: cleanTitle,
        loading: false,
        items: [],
        error: err instanceof Error ? err.message : '搜索片源暂时失败，请稍后重试',
      });
    }
  };

  const enabled = data?.active === true;
  const manage = admin && data?.can_fetch;
  const follows = data?.items.filter(it => it.following).length ?? 0;
  const list = data?.items.filter(it => it.theme !== 'male_romance').filter(it => tab === 'charts' ? it.reference : tab === 'following' ? it.following : !it.reference) ?? [];
  const q = term.trim().toLocaleLowerCase();
  const normalizeTerm = (v: string) => v.normalize('NFKC').toLocaleLowerCase().replace(/[\s._·-]/g, '');
  const candidates = q ? list.filter(it => normalizeTerm(safeText(it.title) + ' ' + safeText(it.source_name)).includes(normalizeTerm(q))) : list;
  const excluded = (it: Series) => hiddenKeys.includes(it.key);
  const filteredRaw = includeAll || tab === 'following' ? candidates : candidates.filter(it => !excluded(it));
  // Prioritize owned/followed dramas and series with real covers over blank text placeholders.
  const visible = [...filteredRaw].sort((a, b) => {
    const aOwned = Boolean(normalizeInventory(a.shelf ?? a.library)?.episodes?.some((e) => e.versions.some((v) => v.online)));
    const bOwned = Boolean(normalizeInventory(b.shelf ?? b.library)?.episodes?.some((e) => e.versions.some((v) => v.online)));
    if (aOwned !== bOwned) return aOwned ? -1 : 1;
    if (a.following !== b.following) return a.following ? -1 : 1;
    if (tab === 'charts' && a.rank > 0 && b.rank > 0 && a.rank !== b.rank) return a.rank - b.rank;
    const aHasPoster = posterKind(a.poster_url) !== 'none' || a.cover_state === 'ready';
    const bHasPoster = posterKind(b.poster_url) !== 'none' || b.cover_state === 'ready';
    if (aHasPoster !== bHasPoster) return aHasPoster ? -1 : 1;
    return 0;
  });
  const boards = data?.boards.filter(it => (it.reference ?? ['charts', 'calendar'].includes(it.source)) === (tab === 'charts')) || [];
  const degradedSources = new Set(
    boards
      .filter(b => Boolean(safeNotice(b.warning) || safeNotice(b.issue)))
      .map(b => b.source),
  );
  const boardWarningBySource = new Map(
    boards.map(b => [b.source, safeNotice(b.warning) || safeNotice(b.issue)]),
  );
  const byKey = new Map(data?.items.map(it => [it.key, it]));
  const boardBySource = new Map((data?.boards ?? []).map((b) => [b.source, b]));
  const checking = boards.some(b => b.checking);
  const coverBoards = boards
    .map((b) => {
      const missing =
        typeof b.cover_missing === 'number' && Number.isFinite(b.cover_missing) && b.cover_missing > 0
          ? Math.floor(b.cover_missing)
          : 0;
      const retryable =
        typeof b.cover_retryable === 'number' && Number.isFinite(b.cover_retryable)
          ? Math.max(0, Math.floor(b.cover_retryable))
          : null;
      const issue = safeNotice(b.cover_issue);
      const pending = Boolean(b.cover_pending);
      return { board: b, missing, retryable, issue, pending };
    })
    .filter(({ missing, retryable, issue, pending }) => missing > 0 || (retryable !== null && retryable > 0) || Boolean(issue) || pending);
  const showCoverSummary = (tab !== 'following' || settings) && coverBoards.length > 0;
  const coverMissingTotal = coverBoards.reduce((sum, entry) => sum + entry.missing, 0);
  const coverPendingCount = coverBoards.filter((entry) => entry.pending).length;
  const allCoversPending = coverBoards.length > 0 && coverPendingCount === coverBoards.length;
  const canRepairAnyCover = Boolean(
    manage &&
      enabled &&
      coverBoards.some(
        (entry) =>
          !entry.board.retry &&
          !entry.board.checking &&
          !entry.pending &&
          (entry.retryable === null || entry.retryable > 0),
      ),
  );
  const singleCoverSourceName =
    coverBoards.length === 1
      ? safeText(coverBoards[0].board.name) || safeText(coverBoards[0].board.source) || '部分来源'
      : '';
  const coverSummaryText = allCoversPending
    ? coverMissingTotal > 0
      ? coverBoards.length > 1
        ? `${coverBoards.length} 个来源正在补封面（暂缺 ${coverMissingTotal} 张）`
        : `${singleCoverSourceName}正在补封面（暂缺 ${coverMissingTotal} 张）`
      : coverBoards.length > 1
        ? `${coverBoards.length} 个来源正在补封面`
        : `${singleCoverSourceName}正在补封面`
    : coverMissingTotal > 0
      ? coverBoards.length > 1
        ? `${coverBoards.length} 个来源共 ${coverMissingTotal} 张封面暂缺${coverPendingCount > 0 ? '，部分补图中' : ''}`
        : `${singleCoverSourceName}有 ${coverMissingTotal} 张封面暂缺`
      : coverBoards.length > 1
        ? `${coverBoards.length} 个来源封面暂有说明${coverPendingCount > 0 ? '（部分补图中）' : ''}`
        : `${singleCoverSourceName}封面暂有说明`;
  const details = tab === 'charts' || (tab === 'list' && (settings || (enabled && !list.length && !checking)));
  const action = 'min-h-9 py-1.5 rounded-full px-3 border border-[var(--stroke)] hover:bg-white/[0.07] disabled:opacity-60 cursor-pointer';

  useEffect(() => {
    if (coverBoards.length === 0 && coverDetailsOpen) {
      setCoverDetailsOpen(false);
    }
  }, [coverBoards.length, coverDetailsOpen]);

  async function retryItemCover(target: Series) {
    if (!manage || !enabled || target.disabled || target.cover_retryable !== true) return;
    if (posterKind(target.poster_url) !== 'none' || target.cover_state === 'ready') return;
    const board = boardBySource.get(target.source);
    if (busy || target.checking || target.cover_state === 'pending' || board?.checking || board?.cover_pending) return;
    setRetryingCoverKey(target.key);
    try {
      await request('/retry', {
        source: target.source,
        covers_only: true,
        cover_key: target.key,
      });
    } finally {
      setRetryingCoverKey((prev) => (prev === target.key ? '' : prev));
    }
  }

  function selectAlternative(targetKey: string) {
    const target = byKey.get(targetKey);
    if (!target) return;
    const nextTab: Tab = target.reference
      ? 'charts'
      : tab === 'following' && target.following
        ? 'following'
        : 'list';
    if (nextTab !== tab) {
      const updated = new URLSearchParams(params);
      updated.set('series', nextTab);
      setParams(updated, { replace: true });
    }
    if (q && !(safeText(target.title) + ' ' + safeText(target.source_name)).toLocaleLowerCase().includes(q)) {
      setTerm('');
    }
    scrollIntentRef.current = { key: target.key, mode: 'expand' };
    setExpanded(target.key);
    if (!target.reference && manage && enabled && !target.disabled && !target.checking) {
      void request('/episodes', { key: target.key });
    }
  }

  return (
    <section data-testid="drama-catalog" className="min-w-0 space-y-4 pb-24 sm:pb-6 text-xs">
      {ownedSeries.length > 0 ? (
        <div className="rounded-2xl border border-[var(--stroke-hi)] bg-white/[0.03] p-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-sm font-bold text-white">我在追 · 片库直接续播</span>
              <span className="text-[11px] text-[var(--text-dim)]">{ownedSeries.length} 部可播</span>
            </div>
            <button
              type="button"
              onClick={() => navigate('/library/dramas')}
              className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
            >
              管理全部我的短剧 ›
            </button>
          </div>
          <div className="flex gap-2.5 overflow-x-auto pb-1">
            {ownedSeries.map((s) => {
              const ep = s.resume ?? s.next ?? s.first;
              return (
                <div
                  key={s.key}
                  className="w-56 shrink-0 rounded-xl border border-[var(--stroke)] bg-black/25 p-2.5 flex items-center gap-2.5"
                >
                  <DramaPoster url={s.poster_url} title={s.title} size="sm" className="w-12 aspect-[3/4] rounded-lg shrink-0" />
                  <div className="min-w-0 flex-1 space-y-1">
                    <button
                      type="button"
                      onClick={() => navigate(`/library/dramas/${s.key}`)}
                      className="text-left text-xs font-semibold text-white hover:text-[var(--ink)] line-clamp-1 cursor-pointer"
                    >
                      {s.title}
                    </button>
                    <div className="text-[10.5px] text-[var(--text-dim)] truncate">
                      可播 {s.available} 集{s.unread > 0 ? ` · ${s.unread} 新集` : ''}
                    </div>
                    {ep ? (
                      <button
                        type="button"
                        onClick={() => {
                          const qs = new URLSearchParams({ key: `f${ep.source_id}`, drama: s.key });
                          if (ep.position > 0 && !ep.finished) qs.set('t', String(ep.position));
                          navigate(`/play/${ep.item_id}?${qs.toString()}`);
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-[10.5px] font-semibold cursor-pointer hover:opacity-90"
                      >
                        <Play className="w-2.5 h-2.5 fill-current" />
                        {ep.episode_label || '继续播放'}
                      </button>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}

      <nav className="flex flex-wrap gap-2" aria-label="短剧来源">
        {(Object.keys(tabs) as Tab[]).map(t => (
          <button key={t} type="button" aria-pressed={tab === t} onClick={() => show(t)}
            className={`${action} ${tab === t ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold' : 'text-[var(--text-dim)]'}`}>
            {tabs[t]}
            {t === 'own' && own > 0 && ` · ${own}`}
            {t === 'following' && follows > 0 && (data?.unread ? ` · ${data.unread} 部有新集` : ` · ${follows}`)}
          </button>
        ))}
      </nav>
      {tab === 'own' ? children : <>
        {error && <p role="alert" className="text-[var(--gold)]">{error} <button type="button" className={action} onClick={() => void request()}>重新读取</button></p>}
        {data ? <>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
            <h2 className="mr-auto text-base font-bold max-sm:w-full">
              {tab === 'charts' ? '黄果更新表与推荐榜' : tab === 'following' ? '我追的短剧' : '成人 AI 短剧'}
            </h2>
            <input type="search" aria-label="筛选当前短剧" value={term} onChange={e => setTerm(e.target.value)}
              placeholder="输入剧名或筛选来源" maxLength={96} className="min-h-9 min-w-0 w-40 max-sm:w-28 max-sm:flex-1 max-w-full rounded-full bg-white/[0.05] border border-[var(--stroke)] px-3" />
            <button type="button" className={action} disabled={!term.trim()} onClick={() => void handleSniffDrama(term.trim())}>搜片源</button>
            <PublicSources value={publicSources} onChange={setPublicSources} />
            {manage && enabled && <button type="button" className={action} disabled={busy || checking}
              onClick={() => void request('/refresh')}>查新</button>}
            {manage && <button type="button" className={action} aria-expanded={settings} onClick={() => { setRepairSite(''); setSettings(!settings); }}>站外设置</button>}
          </div>
          {settings && hiddenKeys.length > 0 && <button type="button" className={action} aria-pressed={includeAll}
            onClick={() => setIncludeAll(v => !v)}>{includeAll ? '恢复筛选' : '管理我隐藏的短剧'}</button>}
          {(settings || !enabled) && <div className="space-y-2 rounded-xl border border-[var(--stroke)] p-3 text-[var(--text-dim)]">
            <p>{data.active === null ? '还没有查询站外目录。' : !enabled ? '站外更新已暂停，已有记录与本地剧集仍可查看。' : ''}
              {manage ? '由服务器采集公开目录与更新进度。只有追更的剧会定时核对，约每 4 小时一次。此开关影响全服，个人追更各自可见。' :
                '请管理员开启站外更新。'}</p>
            {manage && <button type="button" className={action} disabled={busy} onClick={() => {
              setSettings(false);
              void request('/setting', { enabled: !enabled });
            }}>{enabled ? '暂停全服站外更新' : data.active === null ? '查看站外新剧' : '恢复全服站外更新'}</button>}
          </div>}
          <div className="space-y-1.5 text-[var(--text-dim)] leading-relaxed">
            <p>{tab === 'charts' ? '黄果仅列推荐及更新进度，没有可核对的逐集目录；本地已有剧集可直接展开播放。'
              : tab === 'following' ? '新集提醒优先展示。补上的缺集也会提醒，标记已读仅清提醒，不影响观看记录。'
              : '追更后有新集会出现在个人动态。展开可查看更新进度并播放本地已有剧集。'}</p>
            {tab === 'list' && !details && list.length > 0 && <p>
              {boards.filter(b => b.count > 0).length} 个来源 · {boards.reduce((n, b) => n + b.count, 0)} 条
              {checking ? ' · 正在查新…' : ''}
            </p>}
            {details && <div className="flex flex-wrap gap-x-4 gap-y-1">
              {boards.map(b => <span key={b.source}>{safeText(b.name)} · {b.count} 条 {b.checking ? ' · 查询中…' : b.checked_at && ` · ${when(b.checked_at)}`}</span>)}
            </div>}
            {(tab !== 'following' || settings) && boards.map(b => {
              const bWarning = safeNotice(b.warning);
              const bNotice = safeNotice(b.notice);
              const bIssue = safeNotice(b.issue);
              const bName = safeText(b.name);
              if (!bWarning && !bNotice) return null;
              const open = explained === b.source;
              return <div key={b.source} data-testid="drama-source-status">
                <div className="flex flex-wrap items-center gap-2">
                  {bIssue && !b.checking ? <button type="button" aria-expanded={open}
                    className="inline-flex items-center gap-1.5 min-h-9 text-left text-[var(--text-dim)] cursor-pointer hover:text-white"
                    onClick={() => setExplained(open ? '' : b.source)}>
                    <span className="size-1.5 shrink-0 rounded-full bg-[var(--gold)]" />
                    <span>{bName} · {bIssue}</span>
                    {open ? <ChevronUp className="size-3 shrink-0" /> : <ChevronDown className="size-3 shrink-0" />}
                  </button> : <span role="status">{bName} · {b.checking ? '正在核对…' : bWarning || bNotice}</span>}
                  {b.retry && enabled && manage && <button type="button" disabled={busy || b.checking}
                    className={`${action} shrink-0 text-white/90`} aria-label={`重试${bName}${b.retry === 'more' ? '的较早一页' : ''}`}
                    onClick={() => void request('/retry', { source: b.source })}>
                    {b.retry === 'more' ? '重试这一页' : '重试此来源'}
                  </button>}
                </div>
                {bIssue && open && !b.checking && <div className="pl-3 pb-1 flex flex-wrap items-center gap-2">
                  <span className="break-words">{bWarning}</span>
                  {manage && data.supports_site_rules && <button type="button" className={action}
                    aria-expanded={repairSite === b.source} onClick={() => setRepairSite(repairSite === b.source ? '' : b.source)}>
                    {repairSite === b.source ? '收起修复' : '修复站点'}
                  </button>}
                </div>}
              </div>;
            })}
            {showCoverSummary && (
              <div data-testid="drama-cover-status" className="space-y-1.5">
                <button
                  type="button"
                  aria-expanded={coverDetailsOpen}
                  onClick={() => setCoverDetailsOpen((prev) => !prev)}
                  className="inline-flex max-w-full items-center gap-1.5 min-h-8 text-left text-[11px] text-[var(--text-dim)] hover:text-white/90 transition-colors cursor-pointer"
                >
                  {coverPendingCount > 0 && (
                    <RefreshCw className="size-3 shrink-0 animate-spin text-[var(--ink)]" />
                  )}
                  <span className="truncate">{coverSummaryText}</span>
                  <span className="shrink-0 text-white/60">
                    {coverDetailsOpen ? '收起' : canRepairAnyCover ? '查看 / 补封面' : '查看'}
                  </span>
                  {coverDetailsOpen ? (
                    <ChevronUp className="size-3 shrink-0" />
                  ) : (
                    <ChevronDown className="size-3 shrink-0" />
                  )}
                </button>
                {coverDetailsOpen && (
                  <div className="rounded-xl border border-[var(--stroke)] bg-white/[0.02] px-3 py-2 space-y-1.5 text-[11px]">
                    {coverBoards.map(({ board, missing, retryable, issue, pending }) => {
                      const bName = safeText(board.name) || safeText(board.source);
                      const canRepairCover = Boolean(
                        manage && enabled && !board.retry && (retryable === null || retryable > 0),
                      );
                      return (
                        <div key={board.source} className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                          <div className="min-w-0 flex-1 break-words leading-snug">
                            <span className="text-white/85 font-medium">{bName}</span>
                            {pending ? (
                              <span> · 补图中…{missing > 0 ? `（暂缺 ${missing} 张）` : ''}</span>
                            ) : missing > 0 ? (
                              <span>
                                {' '}· 暂缺 {missing} 张封面
                                {retryable !== null && retryable > 0 && retryable < missing
                                  ? `（可补 ${retryable} 张）`
                                  : ''}
                              </span>
                            ) : null}
                            {issue && <span> · {issue}</span>}
                          </div>
                          {canRepairCover && (
                            <button
                              type="button"
                              disabled={busy || board.checking || pending}
                              aria-label={`补${bName}封面`}
                              onClick={() => void request('/retry', { source: board.source, covers_only: true })}
                              className="min-h-8 py-1 px-2.5 rounded-full border border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[11px] text-white/85 shrink-0 cursor-pointer disabled:opacity-50 transition-colors"
                            >
                              {pending ? '补图中…' : '补封面'}
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
            {tab === 'following' && data.pending > 0 && <p>还有 {data.pending} 部排队等候核对，可稍后回来查看。</p>}
            <div role="status" aria-live="polite" className="text-[var(--ink)]">{message}</div>
          </div>
          {manage && data.supports_site_rules && (settings || repairSite) &&
            <SiteRulesPanel compact focus={repairSite && 'drama.' + repairSite} onChanged={() => void request()} />}
          {visible.length > 0 ? <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5 grid-flow-dense items-stretch gap-3">
            {visible.map(it => {
              const itemBoard = boardBySource.get(it.source);
              return <SeriesRow key={it.key} item={it} expanded={expanded === it.key} busy={busy}
                pending={it.checking} canFetch={!!manage && enabled} active={enabled}
                sessionScope={scope}
                sourceDegraded={degradedSources.has(it.source)}
                boardWarning={boardWarningBySource.get(it.source) || ''}
                boardBannerVisible={tab !== 'following' || settings}
                boardCoverBusy={Boolean(itemBoard?.checking || itemBoard?.cover_pending)}
                coverRetrying={retryingCoverKey === it.key}
                cardRef={(node) => {
                  if (node) cardNodesRef.current.set(it.key, node);
                  else cardNodesRef.current.delete(it.key);
                }}
                alternatives={expanded === it.key && Array.isArray(it.same_title) ? it.same_title.map(k => byKey.get(k)).filter((x): x is Series => !!x) : []}
                onExpand={() => {
                  const opening = expanded !== it.key;
                  scrollIntentRef.current = { key: it.key, mode: opening ? 'expand' : 'collapse' };
                  setExpanded(opening ? it.key : '');
                  if (opening && !it.reference && manage && enabled && !it.disabled && !it.checking) void request('/episodes', { key: it.key });
                }}
                onFollow={() => void request('/follow', { key: it.key, enabled: !it.following })}
                onCheck={() => void (data.supports_repair ? request('/repair', { key: it.key }) : request('/episodes', { key: it.key, refresh: true }))}
                onSeen={() => void request('/seen', { key: it.key, revision: it.revision })}
                onRetryCover={() => void retryItemCover(it)}
                onSelectAlternative={selectAlternative}
                hiddenHere={hiddenKeys.includes(it.key)}
                onHide={tab === 'following' ? undefined : () => toggleHide(it.key)}
                onSniff={() => void handleSniffDrama(it.title, normalizeInventory(it.shelf ?? it.library))}
              />;
            })}
          </div> : <div className="py-8 text-center text-sm text-[var(--text-dim)]">
            {q ? '当前列表没有匹配的短剧' : tab === 'following' ? <>还没追剧。<button type="button" className={action} onClick={() => show('list')}>去挑一部</button></>
              : data.checking ? '正在读取公开目录，找到的剧会陆续出现…' : enabled ? '暂时没有可显示的剧目，稍后可再查。' : null}
          </div>}
          {tab === 'list' && data.more && manage && enabled && <div className="flex justify-center">
            <button type="button" disabled={busy || checking}
              className={action} onClick={() => void request('/more')}>
              {boards.some(b => b.checking) ? '正在查询…' : '再找一页较早的剧'}
            </button>
          </div>}
        </> : !error && <p role="status">正在读取短剧目录…</p>}
      </>}

      {sniffModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={closeSearch}
        >
          <div
            className="w-full max-w-2xl max-h-[82vh] rounded-3xl glass-bar edge-light flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4 border-b border-[var(--stroke)] flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-sm font-bold text-white truncate">搜片源 · 《{sniffModal.title}》</div>
                <div className="text-[11px] text-[var(--text-dim)]">找到磁力或电驴后可直接发送到你的网盘或下载工具</div>
              </div>
              <button
                type="button"
                aria-label="关闭搜片源"
                onClick={closeSearch}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-2.5">
              <SourceReportList rows={sniffModal.report} />
              {sniffModal.loading ? (
                <div className="py-10 text-center text-[var(--text-dim)] flex flex-col items-center gap-2">
                  <RefreshCw className="w-5 h-5 animate-spin text-[var(--ink)]" />
                  <span>正在查询个人线索和已启用的公开来源 · 《{sniffModal.title}》片源…</span>
                </div>
              ) : sniffModal.error ? (
                <div className="py-6 text-center text-amber-200 space-y-2">
                  <div>{sniffModal.error}</div>
                  <button type="button" className={action} onClick={() => void handleSniffDrama(sniffModal.title)}>重试</button>
                </div>
              ) : sniffModal.items.length === 0 ? (
                <div className="py-8 text-center text-[var(--text-dim)] space-y-2">
                  <div className="text-sm font-semibold text-white">{sniffModal.note || '没有匹配的资源'}</div>
                  <p className="text-xs">可尝试只输入剧名，去掉集数和宣传副标题，或检查来源后再搜。</p>
                </div>
              ) : (
                sniffModal.items.map((res, idx) => (
                  <div key={`${res.uri}-${idx}`} className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] space-y-2">
                    <div className="text-xs font-medium text-white break-words">{resourceLabel(res.title, `资源 ${idx + 1}`)}</div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                        {res.coverage_label && <span className="text-[var(--gold)]">{res.coverage_label}{overlap(res, sniffModal.inventory)}</span>}
                        {res.size_text ? <span>{res.size_text}</span> : null}
                        {typeof res.seeders === 'number' && res.seeders > 0 ? <span className="text-emerald-300">热度 {res.seeders}</span> : null}
                        {res.source ? <span>来源：{res.source}</span> : null}
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={async () => {
                            const ok = await copyToClipboard(res.uri);
                            pushToast(ok ? '已复制链接' : '复制失败，请手动复制', ok ? 'accent' : 'info');
                          }}
                          className="min-h-8 px-2.5 rounded-full border border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.12] text-[11px] text-white/90 inline-flex items-center gap-1 cursor-pointer"
                        >
                          <Copy className="w-3 h-3" /> 复制
                        </button>
                        <SaveResource
                          resource={{
                            selected_uri: res.uri,
                            title: res.title || sniffModal.title,
                            origin: 'discovery',
                          }}
                        />
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
