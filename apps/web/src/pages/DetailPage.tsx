import { FieldRefresh } from '@/components/FieldRefresh';
import { SubtitleFinder } from '@/components/SubtitleFinder';
import { ResourceFinder } from '@/components/ResourceFinder';
import { PersonalMemory, useChapterJump, useMemoryAccess, useReplayMoment, useSaveBookmark } from '@/components/PersonalMemory';
import { parseMemorySourceId } from '@/api/personalMemory';
import { PersonalTags } from '@/components/PersonalTags';
import { SatisfactionButton } from '@/components/ui/SatisfactionButton';
import { LibraryCoverHint, normalizeCoverHint } from '@/components/media/LibraryCoverHint';
import { MetadataRemoval } from '@/components/media/MetadataRemoval';
import { SourceCorrectionSheet, type SourceOptionItem } from '@/components/media/SourceCorrectionSheet';
import { describeOrigin, removeCatalogMetadata, restoreCatalogMetadata } from '@/api/catalogMetadata';
import { MemoryImage, ReviewArtwork } from '@/components/MemoryImage';
import { detailLength, formatFileBytes } from '@/components/FileFacts';
import { WorkIntent } from '@/components/WorkIntent';
import { FileEvidence } from '@/components/FileEvidence';
import React, { useEffect, useRef, useState } from 'react';
import { editionLabels, sourceKindLabel } from '@/adapters/sourceEdition';
import { filmSourceDisplay } from '../adapters/sourceDisplay.js';
import { SourceFinder } from '@/components/SourceFinder';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bookmark,
  BookOpen,
  Cast,
  Check,
  Copy,
  Download,
  Edit3,
  ExternalLink,
  Film,
  FolderPlus,
  HardDrive,
  Heart,
  HelpCircle,
  Image as ImageIcon,
  Info,
  Languages,
  Loader2,
  Magnet,
  MessageSquare,
  MoreHorizontal,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Sparkles,
  Star,
  Subtitles,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import {
  buildExternalPlayerUri,
  formatBytes,
  formatMs,
  formatTime,
  launchExternalPlayer,
  mayNeedExternalPlayer,
} from '@/adapters/player';
import {
  clearCustomCover,
  createCastToken,
  fetchItemFacetsV1,
  fetchItemSiblingsV1,
  recomputeItemMetadata,
  removeItemSourceV1,
  rescrapeItemV1,
  runPluginAction,
  translateItemV1,
  uploadCustomCover,
} from '@/api/averaV1';
import {
  discardLocalCopy,
  fetchLocalCopies,
  pauseLocalCopy,
  requestLocalCopy,
  retryLocalCopy,
  type CopySource,
  type LocalCopyJob,
} from '@/api/localCopies';
import {
  formatLocalCopyError,
  getAllowedCopyTargets,
  canStartLocalCopy,
  getLocalCopiesUserScope,
  isActiveLocalCopyState,
  LocalCopyConfirmPanel,
  LocalCopyJobCard,
  LocalCopySourceLine,
  LocalCopyTabStrip,
  pickJobForSource,
  usePageVisible,
} from '@/components/LocalCopies';
import { useExperienceCapabilities, useExperienceFocus } from '@/api/firstRun';
import { MarkBadges } from '@/components/media/MarkBadges';
import { copyToClipboard } from '@/utils/clipboard';
import {
  clearMetaOverride,
  createCompatCastLink,
  deleteAnnotation,
  deleteHighlightSnap,
  deleteItemComment,
  deleteOwnedSubtitle,
  fetchAnnotations,
  fetchChapters,
  fetchHighlights,
  fetchItemDetail,
  fetchItemSimilar,
  fetchItemStreams,
  fetchStreamChoice,
  fetchSubtitles,
  importSubtitleUrl,
  postItemComment,
  saveMetaOverride,
  saveStreamChoice,
  saveSubtitleChoice,
  setMyRating,
  toggleFavorite,
  toggleLikeStill,
  triggerAutoSubtitle,
  triggerChapterAnalyze,
  updateItemComment,
  type CompatCastLinkData,
} from '@/api/client';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  GlassIconButton,
  PrimaryCta,
  SectionHeader,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import { LocalPreview } from '@/components/LocalPreview';
import { useTonight } from '@/components/Tonight';
import type { ItemDetail, MediaFile, MediaSourceItem, StreamItem } from '@/types/amane';

const detailTabs = ['overview', 'chapters', 'stills', 'highlights', 'files', 'reviews'] as const;
type DetailTab = typeof detailTabs[number];

const LINKIFY_RE = /(https?:\/\/[^\s<>]+|magnet:\?xt=urn:btih:[^\s<>]+)/gi;

function renderLinkifiedText(text: string): React.ReactNode {
  const parts = text.split(LINKIFY_RE);
  if (parts.length <= 1) return text;
  return parts.map((part, i) => {
    if (!part) return null;
    if (/^(https?:\/\/|magnet:\?xt=urn:btih:)/i.test(part)) {
      const cleaned = part.replace(/[，。！？；：、）》」』”’.,!?;:)\]]+$/, '');
      const trail = part.slice(cleaned.length);
      return (
        <React.Fragment key={i}>
          <a
            href={cleaned}
            target={cleaned.startsWith('http') ? '_blank' : undefined}
            rel="noreferrer"
            className="text-[var(--ink)] underline hover:text-white break-all"
          >
            {cleaned}
          </a>
          {trail}
        </React.Fragment>
      );
    }
    return <React.Fragment key={i}>{part}</React.Fragment>;
  });
}

type RatingFeedback =
  | { kind: 'conflict'; message: string }
  | { kind: 'error'; message: string; targetScore: number; previousScore: number };

interface CommentEditDraft {
  itemId: number;
  commentId: number;
  body: string;
  baseBody: string;
  conflict: boolean;
  error: string | null;
  errorAction: 'update' | 'saveAsNew' | null;
  submitting: 'update' | 'saveAsNew' | null;
}

interface CommentDeleteError {
  commentId: number;
  previousBody: string;
  message: string;
}

interface ChapterBookmarkUiState {
  idx: number;
  startMs: number;
  endMs: number;
  mode: 'checking' | 'pick' | 'notice';
  message?: string;
  action?: 'retry' | 'refresh';
  savingSourceId?: number;
}

function getErrorStatus(err: unknown): number | undefined {
  if (err instanceof TransportError) return err.status;
  if (typeof err === 'object' && err !== null && 'status' in err && typeof (err as { status?: unknown }).status === 'number') {
    return (err as { status: number }).status;
  }
  return undefined;
}
let detailVisitSeq = 0;
const isDetailAccessDeniedStatus = (status: number | undefined): boolean => status === 401 || status === 403 || status === 404;

function isConflictError(err: unknown): boolean {
  return err instanceof TransportError && err.status === 409;
}

function formatWriteError(err: unknown, offlineText: string, fallbackText: string): string {
  if (err instanceof TransportError) {
    if (err.status === 403) return '当前账号没有权限，请检查账号和片库。';
    if (err.status === 400 || err.status === 422) return '请把笔记内容控制在 1 到 4000 字。';
    if (err.status === 0 || err.status === 408) return offlineText;
  }
  return navigator.onLine === false ? offlineText : fallbackText;
}

function isDraftDirty(draft: CommentEditDraft): boolean {
  return draft.body !== draft.baseBody || draft.conflict || Boolean(draft.error) || Boolean(draft.submitting);
}

function resolveStrictSourceId(fileId?: number, key?: string): number | null {
  const validFileId =
    typeof fileId === 'number' && Number.isSafeInteger(fileId) && fileId > 0 ? fileId : null;
  const trimmedKey = typeof key === 'string' ? key.trim() : '';
  const parsedFromKey = trimmedKey ? parseMemorySourceId(trimmedKey) : null;
  if (validFileId !== null && parsedFromKey !== null) {
    return validFileId === parsedFromKey ? validFileId : null;
  }
  return validFileId ?? parsedFromKey;
}

function isRawFileKeyLabel(label: string, fileKey?: string): boolean {
  const trimmed = label.trim();
  if (!trimmed) return true;
  if (fileKey && trimmed === fileKey.trim()) return true;
  return /^f[1-9]\d*$/.test(trimmed);
}

function RescrapePanel({ detail, canonicalKey, needsScrape, canFieldRefresh = false, onClose }: {
  detail: ItemDetail;
  canonicalKey: string;
  needsScrape: boolean;
  canFieldRefresh?: boolean;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const metaId = detail.id;
  const [number, setNumber] = useState(detail.suggested_number || (canonicalKey.startsWith('NONSTD-') ? '' : detail.number));
  const [learnAffix, setLearnAffix] = useState(needsScrape);
  const [search] = useSearchParams();
  const initial = canFieldRefresh ? (search.get('repair') || '') : '';
  const [partial, setPartial] = useState(!!initial);
  const fieldBusy = useIsMutating({mutationKey: ['item-rescrape', metaId]}) > 0;
  React.useEffect(() => {
    if (initial || !needsScrape) document.getElementById('item-rescrape')?.scrollIntoView({block:'center'});
  }, [initial, needsScrape]);
  const recognized = detail.suggested_number && detail.suggested_number !== detail.number;

  const operation = useMutation({
    mutationKey: ['item-rescrape', metaId],
    mutationFn: async (action: 'scrape' | 'cache') => {
      if (action === 'cache') {
        const res = await recomputeItemMetadata(canonicalKey);
        if (res.ok === false) throw new Error(String(res.detail || res.error || '缓存不足，请尝试联网刮削'));
        return null;
      }
      const res = await rescrapeItemV1(metaId, { number: number.trim(), learn_affix: learnAffix, use_cache: false });
      if (!res.ok) throw new Error(res.reason_human || res.error || '未找到影片，请核对番号后重试');
      return res;
    },
    onSuccess: (res) => {
      if (!res) {
        pushToast('已根据本地缓存重新计算影片信息', 'accent');
        void qc.invalidateQueries({ queryKey: ['item', metaId] });
        return;
      }
      const moved = res.item_id !== metaId;
      pushToast(`${res.canonical_key} 刮削成功${moved ? '，已合并到匹配的影片' : ''}`, 'accent');
      // The previous ID no longer exists after a merge. Refresh the destination even if it was cached.
      void qc.invalidateQueries({ queryKey: ['item', metaId], refetchType: moved ? 'none' : 'active' });
      if (moved) void qc.invalidateQueries({ queryKey: ['item', res.item_id] });
      for (const key of ['home', 'browse', 'v1-triage-inbox', 'task-logs']) {
        void qc.invalidateQueries({ queryKey: [key] });
      }
    },
  });
  const busy = operation.isPending;
  const pending = busy ? operation.variables : null;
  const error = operation.error instanceof TransportError && operation.error.status === 403
    ? '仅管理员可以重新刮削或重算缓存，请切换管理员账号。'
    : operation.error?.message;

  return (
    <form
      id="item-rescrape"
      aria-label="重新刮削"
      aria-busy={busy}
      className="glass-card p-4 md:px-6 space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!partial && !busy) operation.mutate('scrape', {
          // Only navigate if the user is still looking at this film.
          onSuccess: (res) => {
            if (res && res.item_id !== metaId) navigate('/item/' + res.item_id, { replace: true });
            else onClose();
          },
        });
      }}
    >
      <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
        <span className="inline-flex items-start gap-2">
          <Sparkles className="w-4 h-4 mt-0.5 shrink-0 text-[var(--ink)]" />
          {needsScrape ? '当前影片尚未匹配档案 · 核对番号即可一键重新刮削' : '重新联网刮削 · 补齐最新封面、演职员与剧照'}
        </span>
        <GlassCapsule type="button" size="sm" onClick={() => navigate('/admin?tab=logs')}>
          查看任务日志 →
        </GlassCapsule>
        {recognized && (
          <span className="rounded-full border border-emerald-400/20 bg-emerald-400/10 px-2.5 py-1 text-xs text-emerald-300">
            自动识别：{detail.suggested_number}
          </span>
        )}
      </div>
      {canFieldRefresh && <div className="flex flex-wrap gap-2">
        <GlassCapsule type="button" active={!partial} disabled={fieldBusy} onClick={() => setPartial(false)}>整部刮削</GlassCapsule>
        <GlassCapsule type="button" active={partial} disabled={fieldBusy} onClick={() => setPartial(true)}>按字段刮削</GlassCapsule>
      </div>}
      {canFieldRefresh && partial ? <FieldRefresh id={metaId} number={canonicalKey} initial={initial} close={onClose}/> : <>
      {detail.triage_reason && <p className="text-xs text-[var(--text-dim)]">{detail.triage_reason}</p>}
      <div className="flex flex-wrap items-center gap-3">
        <input
          aria-label="影片番号"
          placeholder="输入正确番号"
          autoComplete="off"
          value={number}
          disabled={busy}
          onChange={(event) => { setNumber(event.target.value); if (error) operation.reset(); }}
          className="min-w-32 flex-1 md:max-w-xs rounded-full border border-[var(--stroke-hi)] bg-black/30 px-4 py-2 text-sm font-medium tracking-wide focus:border-[var(--ink)] outline-none"
        />
        <PrimaryCta type="submit" disabled={busy} className="disabled:opacity-70">
          {pending === 'scrape' ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
          {pending === 'scrape' ? '刮削中…' : '立即刮削'}
        </PrimaryCta>
        <label className="inline-flex items-center gap-2 cursor-pointer text-xs text-[var(--text-dim)]">
          <input type="checkbox" className="accent-[var(--ink)]" checked={learnAffix} disabled={busy}
            onChange={(event) => setLearnAffix(event.target.checked)} />
          记住此站前缀
        </label>
        <button type="button" disabled={busy || !canonicalKey}
          className="ml-auto inline-flex items-center gap-1.5 text-xs text-[var(--text-dim)] hover:text-white cursor-pointer"
          onClick={() => operation.mutate('cache')}>
          <RotateCcw className={`w-3.5 h-3.5 ${pending === 'cache' ? 'animate-spin' : ''}`} />
          仅重算缓存
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-rose-300 break-words">{error}</p>}
      </>}
    </form>
  );
}

export const DetailPage: React.FC = () => {
  const { id } = useParams();
  const metaId = Number(id || 0);
  const navigate = useNavigate();
  const qc = useQueryClient();
  React.useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return;
    let ch: BroadcastChannel | null = null;
    try {
      ch = new BroadcastChannel('avera-file-recycle');
      ch.onmessage = (ev) => {
        if (ev.data !== 'version-changed') return;
        void qc.invalidateQueries({ queryKey: ['item', metaId] });
        void qc.invalidateQueries({ queryKey: ['streams', metaId] });
        void qc.invalidateQueries({ queryKey: ['stream-choice', metaId] });
        void qc.invalidateQueries({ queryKey: ['local-copies'] });
      };
    } catch { return; }
    return () => { try { if (ch) { ch.onmessage = null; ch.close(); } } catch { /* ignore */ } };
  }, [qc, metaId]);
  const { openTagModal, openLightbox, pushToast, capabilities, cloudPrefs, authUser, bossMode, captureSession, refreshAuthMe } = useApp();
  const tonight = useTonight();
  const isAdmin = !authUser || authUser.role === 'admin';
  const canCast = isAdmin || authUser?.can_cast !== false;
  const canEditMeta = isAdmin || authUser?.can_edit_meta === true;
  const { data: expCap } = useExperienceCapabilities(metaId);
  useExperienceFocus(metaId > 0 ? metaId : null);

  const [params, setParams] = useSearchParams();
  const tab = detailTabs.find((key) => key === params.get('tab')) ?? 'overview';
  const jumpChapter = useChapterJump(`${metaId}/${tab}`);
  const replay = useReplayMoment(`${metaId}/${tab}`);
  const { scope: memoryScope } = useMemoryAccess();
  const bookmarkSave = useSaveBookmark(metaId, `${metaId}/${tab}`);
  const [chapterBookmarkUi, setChapterBookmarkUi] = useState<ChapterBookmarkUiState | null>(null);
  const versionRegion = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (chapterBookmarkUi?.mode === 'pick') versionRegion.current?.scrollIntoView({ block: 'center' });
  }, [chapterBookmarkUi?.idx, chapterBookmarkUi?.mode]);
  const chapterBookmarkAbortRef = useRef<AbortController | null>(null);
  const chapterBookmarkSeqRef = useRef(0);
  const chapterBookmarkBusyRef = useRef(false);
  const chapterBookmarkLiveRef = useRef({ metaId, tab, memoryScope });
  chapterBookmarkLiveRef.current = { metaId, tab, memoryScope };
  useEffect(() => {
    chapterBookmarkSeqRef.current += 1;
    chapterBookmarkAbortRef.current?.abort();
    chapterBookmarkAbortRef.current = null;
    chapterBookmarkBusyRef.current = false;
    setChapterBookmarkUi(null);
    return () => {
      chapterBookmarkSeqRef.current += 1;
      chapterBookmarkAbortRef.current?.abort();
      chapterBookmarkAbortRef.current = null;
      chapterBookmarkBusyRef.current = false;
    };
  }, [metaId, tab, memoryScope]);
  const fromTransfer = params.get('via') === 'downloads';
  const arrivalId = Number(params.get('arrival') || 0);
  const arrivalNode = useRef<HTMLDivElement | null>(null);
  const rawMomentMs = params.get('moment_ms');
  const parsedMomentMs = rawMomentMs !== null && rawMomentMs.trim() !== '' ? Number(rawMomentMs) : NaN;
  const momentMs = Number.isFinite(parsedMomentMs) && parsedMomentMs >= 0 ? Math.floor(parsedMomentMs) : null;
  const momentSec = momentMs !== null ? momentMs / 1000 : null;
  useEffect(() => {
    if (tab !== 'files' || momentMs === null) return;
    window.requestAnimationFrame(() => {
      document.getElementById('item-files')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }, [tab, momentMs]);
  const setTab = (key: DetailTab) => {
    if (tab === key) return;
    const next = new URLSearchParams(params);
    next.set('tab', key);
    setParams(next);
  };
  const activeMetaIdRef = useRef(metaId);
  activeMetaIdRef.current = metaId;
  const metaSessionGenRef = useRef(0);
  const [ratingSubmittingItemId, setRatingSubmittingItemId] = useState<number | null>(null);
  const ratingSubmittingItemsRef = useRef<Set<number>>(new Set());
  const [ratingFeedback, setRatingFeedback] = useState<RatingFeedback | null>(null);
  const [commentText, setCommentText] = useState('');
  const commentTextRef = useRef('');
  commentTextRef.current = commentText;
  const [commentPosting, setCommentPosting] = useState(false);
  const commentPostingItemsRef = useRef<Set<number>>(new Set());
  const pendingNotes = useRef(new Map<number, { text: string; id: string }>());
  const [commentPostError, setCommentPostError] = useState<string | null>(null);
  const [editDrafts, setEditDrafts] = useState<Record<number, CommentEditDraft>>({});
  const editDraftsRef = useRef<Record<number, CommentEditDraft>>({});
  editDraftsRef.current = editDrafts;
  const editSubmittingKeysRef = useRef<Set<string>>(new Set());
  const [deletingCommentIds, setDeletingCommentIds] = useState<Record<number, boolean>>({});
  const deletingCommentKeysRef = useRef<Set<string>>(new Set());
  const [commentDeleteErrors, setCommentDeleteErrors] = useState<Record<number, CommentDeleteError>>({});
  const [commentListNotice, setCommentListNotice] = useState<string | null>(null);
  const [likedStillsMap, setLikedStillsMap] = useState<Record<string, boolean>>({});
  const [brokenChapterThumbs, setBrokenChapterThumbs] = useState<Record<number, boolean>>({});
  const [analyzing, setAnalyzing] = useState(false);
  const [plotReviewRequest, setPlotReviewRequest] = useState(0);
  const [rescrapeOpen, setRescrapeOpen] = useState<boolean | null>(null);
  const rescrapeBusy = useIsMutating({ mutationKey: ['item-rescrape', metaId] }) > 0;
  const translation = useMutation({
    mutationKey: ['item-translate', metaId],
    mutationFn: translateItemV1,
    onSuccess: async (res) => {
      if (!res.ok) {
        pushToast(
          res.detail || (expCap.can_configure ? '翻译失败，请检查 AI 模型设置后重试' : '翻译失败，请稍后重试'),
          'danger',
        );
        return;
      }
      if (res.translated_fields?.length === 0) {
        pushToast(res.detail || '未更新标题或梗概，请检查字段是否锁定，或稍后重试', 'info');
      } else {
        pushToast('已翻译为中文', 'accent');
      }
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['item', metaId] }),
        qc.invalidateQueries({ queryKey: ['home'] }),
        qc.invalidateQueries({ queryKey: ['browse'] }),
      ]);
    },
    onError: (err) => {
      if (err instanceof TransportError && err.status === 403) {
        pushToast('当前服务仅允许管理员翻译，请切换管理员账号', 'danger');
      } else if (err instanceof TransportError && err.status === 404 && /^(Not Found|HTTP 404)$/i.test(err.message)) {
        pushToast('暂时无法翻译，请稍后重试或检查 AI 助手设置', 'danger');
      } else {
        pushToast(err.message || '翻译失败，请稍后重试', 'danger');
      }
    },
  });
  const [posterBroken, setPosterBroken] = useState(false);
  const [fanartBroken, setFanartBroken] = useState(false);
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [subModalOpen, setSubModalOpen] = useState(false);
  const [resourceModalOpen, setResourceModalOpen] = useState(false);
  const [correctionSourceId, setCorrectionSourceId] = useState<number | null>(null);
  const [castModal, setCastModal] = useState<CompatCastLinkData | null>(null);
  const [castLoading, setCastLoading] = useState(false);
  const [deleteConfirmSourceId, setDeleteConfirmSourceId] = useState<number | null>(null);
  const [deletingSourceId, setDeletingSourceId] = useState<number | null>(null);
  const [deleteSourceNotice, setDeleteSourceNotice] = useState<{
    sourceId: number;
    reason: string;
    hint?: string;
    readOnlyBlocked?: boolean;
  } | null>(null);
  useEffect(() => {
    setDeleteConfirmSourceId(null);
    setDeletingSourceId(null);
    setDeleteSourceNotice(null);
    setCorrectionSourceId(null);
  }, [metaId]);
  const handleRemoveItemSource = async (
    targetSourceId: number,
    mode: 'record_only' | 'recycle_file',
    versionLabel: string,
  ) => {
    if (!detail || deletingSourceId !== null) return;
    setDeletingSourceId(targetSourceId);
    setDeleteSourceNotice(null);
    try {
      const res = await removeItemSourceV1(detail.id, targetSourceId, { mode, confirmed: true });
      if (res.removed) {
        setDeleteConfirmSourceId(null);
        setDeleteSourceNotice(null);
        await Promise.all([
          qc.invalidateQueries({ queryKey: ['item', metaId] }),
          qc.invalidateQueries({ queryKey: ['item-v1'] }),
          qc.invalidateQueries({ queryKey: ['streams', metaId] }),
          qc.invalidateQueries({ queryKey: ['stream-choice', metaId] }),
          qc.invalidateQueries({ queryKey: ['local-copies'] }),
          qc.invalidateQueries({ queryKey: ['browse'] }),
          qc.invalidateQueries({ queryKey: ['home'] }),
        ]);
        pushToast(
          mode === 'recycle_file'
            ? `已将「${versionLabel}」移入同盘回收站并移除（可在回收站还原）`
            : `已从片库移除「${versionLabel}」记录，原文件未改动`,
          'accent',
        );
      } else {
        setDeleteSourceNotice({
          sourceId: targetSourceId,
          reason: res.reason_human || '未能移除该版本，请稍后重试。',
          hint: res.action_hint,
          readOnlyBlocked: Boolean(res.read_only_blocked || res.mount_unavailable),
        });
      }
    } catch (err) {
      setDeleteSourceNotice({
        sourceId: targetSourceId,
        reason: err instanceof Error ? err.message : '移除版本失败，请稍后重试。',
      });
    } finally {
      setDeletingSourceId(null);
    }
  };
  const [resumePickerOpen, setResumePickerOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const [removal, setRemoval] = useState<{
    id: number; title: string; number: string; origin: string; revision: string;
    busy: boolean; error: string; current: () => boolean;
  } | null>(null);
  const removing = useRef(false);
  const openedItem = useRef(metaId);
  useEffect(() => {
    openedItem.current = metaId;
    setRemoval(null);
    return () => { openedItem.current = 0; };
  }, [metaId, authUser]);
  useEffect(() => { if (bossMode) setRemoval(null); }, [bossMode]);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);
  const morePanelRef = useRef<HTMLDivElement | null>(null);
  const localCopiesUserScope = getLocalCopiesUserScope(authUser, capabilities);
  const pageVisible = usePageVisible();
  const [copyConfirmSourceId, setCopyConfirmSourceId] = useState<number | null>(null);
  const [copySubmitError, setCopySubmitError] = useState('');
  const [copySubmittingSourceId, setCopySubmittingSourceId] = useState<number | null>(null);
  const [openVersionMenuId, setOpenVersionMenuId] = useState<number | null>(null);
  const [openEvidenceIds, setOpenEvidenceIds] = useState<Record<number, boolean>>({});
  const [dismissedCopyJobs, setDismissedCopyJobs] = useState<Record<string, boolean>>({});
  useEffect(() => {
    if (openVersionMenuId === null) return;
    const onDocClick = () => setOpenVersionMenuId(null);
    document.addEventListener('click', onDocClick);
    return () => document.removeEventListener('click', onDocClick);
  }, [openVersionMenuId]);
  const [pausingCopyJobs, setPausingCopyJobs] = useState<Record<string, boolean>>({});
  const [retryingCopyJobs, setRetryingCopyJobs] = useState<Record<string, boolean>>({});
  const [discardingCopyJobs, setDiscardingCopyJobs] = useState<Record<string, boolean>>({});
  const copySubmittingRef = useRef<Set<number>>(new Set());
  const copyPausingRef = useRef<Set<string>>(new Set());
  const copyRetryingRef = useRef<Set<string>>(new Set());
  const copyDiscardingRef = useRef<Set<string>>(new Set());
  const prevCopyUserScopeRef = useRef(localCopiesUserScope);
  const refreshedReadyCopyJobsRef = useRef<Set<string>>(new Set());
  const hadActiveCopyJobRef = useRef(false);

  useEffect(() => {
    if (!resumePickerOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setResumePickerOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [resumePickerOpen]);

  useEffect(() => {
    if (!castModal) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setCastModal(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [castModal]);

  React.useLayoutEffect(() => {
    if (!moreMenuOpen) return;
    const anchor = moreMenuRef.current;
    const panel = morePanelRef.current;
    if (!anchor || !panel) return;
    const place = () => {
      const target = anchor.getBoundingClientRect();
      const width = document.documentElement.clientWidth;
      const left = Math.max(12, Math.min(target.right - panel.offsetWidth, width - panel.offsetWidth - 12));
      panel.style.left = (left - target.left) + 'px';
      const bottom = window.innerHeight - (width < 768 ? 88 : 16);
      const below = bottom - target.bottom - 8;
      const above = target.top - 80;
      const up = panel.scrollHeight + 2 > below && above > below;
      panel.style.maxHeight = Math.max(112, Math.floor(up ? above : below)) + 'px';
      panel.style.top = up ? 'auto' : 'calc(100% + 8px)';
      panel.style.bottom = up ? 'calc(100% + 8px)' : 'auto';
    };
    place();
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [moreMenuOpen]);

  useEffect(() => {
    if (!moreMenuOpen) return;
    const onDown = (ev: PointerEvent) => {
      if (moreMenuRef.current && !moreMenuRef.current.contains(ev.target as Node)) {
        setMoreMenuOpen(false);
      }
    };
    const onEscape = (ev: KeyboardEvent) => {
      if (ev.key !== 'Escape') return;
      setMoreMenuOpen(false);
      moreMenuRef.current?.querySelector('button')?.focus({ preventScroll: true });
    };
    document.addEventListener('pointerdown', onDown, true);
    document.addEventListener('keydown', onEscape);
    return () => {
      document.removeEventListener('pointerdown', onDown, true);
      document.removeEventListener('keydown', onEscape);
    };
  }, [moreMenuOpen]);

  const isProtectedDetail = !transport.isDemoMode();
  const detailAccessScope = `${isProtectedDetail ? 'live' : 'demo'}:${metaId}:${localCopiesUserScope}:${authUser?.role ?? ''}:${canCast ? 1 : 0}:${canEditMeta ? 1 : 0}`;
  const [detailVisit, setDetailVisit] = useState(() => ({ scope: detailAccessScope, id: ++detailVisitSeq }));
  if (detailVisit.scope !== detailAccessScope) {
    setDetailVisit({ scope: detailAccessScope, id: ++detailVisitSeq });
  }
  const detailVisitReady = detailVisit.scope === detailAccessScope;
  const detailVisitId = detailVisit.id;
  const revokedHandledVisitRef = useRef<number | null>(null);
  const detailQuery = useQuery({
    queryKey: isProtectedDetail ? ['item', metaId, localCopiesUserScope, detailVisitId] : ['item', metaId, localCopiesUserScope],
    queryFn: ({ signal }) => fetchItemDetail(metaId, signal),
    enabled: metaId > 0 && detailVisitReady,
    ...(isProtectedDetail ? { gcTime: 0, refetchOnMount: 'always' as const } : {}),
    retry: (failureCount, err) => !(isProtectedDetail && isDetailAccessDeniedStatus(getErrorStatus(err))) && failureCount < 1,
    refetchInterval: (q) => {
      if (!isProtectedDetail || !detailVisitReady || tab !== 'stills' || q.state.status !== 'success') return false;
      const d = q.state.data;
      if (!d || d.id !== metaId || !d.stills_pending || d.stills?.length) return false;
      return [2000, 2000, 2000, 4000, 6000, 8000, 10000][q.state.dataUpdateCount - 1] ?? false;
    },
    refetchIntervalInBackground: false,
  });
  const detailAccessRevoked = isProtectedDetail && detailQuery.isError && isDetailAccessDeniedStatus(getErrorStatus(detailQuery.error));
  const detail = detailVisitReady && !detailAccessRevoked ? detailQuery.data : undefined;
  const isLoading = detailQuery.isLoading || (metaId > 0 && isProtectedDetail && (!detailVisitReady || (detailQuery.isPending && !detailQuery.isError)));
  const detailFetching = detailQuery.isFetching;
  const canQueryDetailChildren = metaId > 0 && Boolean(detail);
  useEffect(() => {
    if (!detailAccessRevoked || revokedHandledVisitRef.current === detailVisitId) return;
    revokedHandledVisitRef.current = detailVisitId;
    const staleItemFilter = { queryKey: ['item', metaId], predicate: (q: { queryKey: readonly unknown[] }) => q.queryKey[3] !== detailVisitId };
    void qc.cancelQueries(staleItemFilter);
    qc.removeQueries(staleItemFilter);
    for (const key of ['chapters', 'highlights', 'streams', 'annotations', 'similar'] as const) {
      void qc.cancelQueries({ queryKey: [key, metaId] });
      qc.removeQueries({ queryKey: [key, metaId] });
    }
    void refreshAuthMe();
  }, [detailAccessRevoked, detailVisitId, metaId, qc, refreshAuthMe]);

  const { data: chapters, refetch: refetchChapters } = useQuery({
    queryKey: ['chapters', metaId],
    queryFn: () => fetchChapters(metaId),
    enabled: canQueryDetailChildren,
  });

  const { data: highlights, isLoading: loadingHighlights, isError: highlightsFailed, refetch: refetchHighlights } = useQuery({
    queryKey: ['highlights', metaId],
    queryFn: () => fetchHighlights(metaId),
    enabled: canQueryDetailChildren,
    refetchInterval: (q) => (canQueryDetailChildren && tab === 'highlights' && (q.state.data?.pending ?? 0) > 0 ? 2000 : false),
  });

  const { data: streams = [], isLoading: streamsLoading } = useQuery({
    queryKey: ['streams', metaId],
    queryFn: () => fetchItemStreams(metaId),
    enabled: canQueryDetailChildren,
  });

  useEffect(() => {
    if (tab !== 'files' || !arrivalId || streamsLoading || !detail) return;
    const frame = requestAnimationFrame(() => arrivalNode.current?.scrollIntoView({ block: 'center' }));
    return () => cancelAnimationFrame(frame);
  }, [arrivalId, detail?.id, streamsLoading, tab]);
  const { data: savedStreamKey = '' } = useQuery({
    queryKey: ['stream-choice', metaId],
    queryFn: () => fetchStreamChoice(metaId),
    enabled: metaId > 0 && !transport.isDemoMode(),
  });

  const { data: annotations = [], refetch: refetchAnns } = useQuery({
    queryKey: ['annotations', metaId],
    queryFn: () => fetchAnnotations(metaId),
    enabled: canQueryDetailChildren,
  });

  const { data: allSimilar = [] } = useQuery({
    queryKey: ['similar', metaId],
    queryFn: () => fetchItemSimilar(metaId),
    enabled: canQueryDetailChildren,
  });

  const { data: localCopies } = useQuery({
    queryKey: ['local-copies', 'item', metaId, localCopiesUserScope],
    queryFn: () => fetchLocalCopies(metaId),
    enabled: metaId > 0 && !transport.isDemoMode(),
    retry: false,
    refetchInterval: (q) => {
      if (!pageVisible) return false;
      const jobs = q.state.data?.jobs ?? [];
      return jobs.some((j) => isActiveLocalCopyState(j.state) || Boolean(j.pausing)) ? 3500 : false;
    },
  });

  const canManageLocalCopies = isAdmin && Boolean(localCopies?.can_manage);

  useEffect(() => {
    if (prevCopyUserScopeRef.current !== localCopiesUserScope) {
      prevCopyUserScopeRef.current = localCopiesUserScope;
      qc.removeQueries({ queryKey: ['local-copies'] });
      setCopyConfirmSourceId(null);
      setCopySubmitError('');
      refreshedReadyCopyJobsRef.current.clear();
      hadActiveCopyJobRef.current = false;
    }
  }, [localCopiesUserScope, qc]);

  useEffect(() => {
    if (!canManageLocalCopies) {
      setCopyConfirmSourceId(null);
      setCopySubmitError('');
    }
  }, [canManageLocalCopies]);

  useEffect(() => {
    const jobs = localCopies?.jobs ?? [];
    if (jobs.length === 0) return;
    const knownIds = new Set<number>([
      ...streams.map((s) => s.file_id),
      ...(detail?.files ?? []).map((f) => f.id),
    ]);
    let shouldInvalidate = false;
    for (const job of jobs) {
      if (isActiveLocalCopyState(job.state)) {
        hadActiveCopyJobRef.current = true;
      }
      if (job.state !== 'ready') continue;
      if (refreshedReadyCopyJobsRef.current.has(job.job_id)) continue;
      const missingInCurrent = job.local_source_id != null && !knownIds.has(job.local_source_id);
      if (hadActiveCopyJobRef.current || missingInCurrent) {
        shouldInvalidate = true;
      }
      refreshedReadyCopyJobsRef.current.add(job.job_id);
    }
    if (shouldInvalidate && metaId > 0) {
      void qc.invalidateQueries({ queryKey: ['item', metaId] });
      void qc.invalidateQueries({ queryKey: ['streams', metaId] });
    }
  }, [localCopies?.jobs, streams, detail?.files, metaId, qc]);

  const canonicalKey = detail?.canonical_key || detail?.number || '';
  const fanartUrl = detail?.fanart || detail?.poster || '';
  const posterUrl = detail?.poster || detail?.fanart || '';
  const coverHint = normalizeCoverHint(detail?.cover_hint);
  const refreshCover = () => {
    for (const key of ['item', 'item-v1', 'browse', 'v1-creators-wall', 'v1-creator-detail', 'home']) {
      void qc.invalidateQueries({ queryKey: [key] });
    }
  };
  useEffect(() => setPosterBroken(false), [detail?.id, posterUrl]);
  useEffect(() => setFanartBroken(false), [detail?.id, fanartUrl]);
  useEffect(() => {
    if (!detail) {
      setLikedStillsMap({});
      return;
    }
    const likes = detail.still_likes;
    if (!Array.isArray(likes) || likes.length === 0) {
      setLikedStillsMap({});
      return;
    }
    const stillIdentity = (u: string) => {
      const qIdx = u.indexOf('?');
      if (qIdx < 0) return u;
      const path = u.slice(0, qIdx);
      const sp = new URLSearchParams(u.slice(qIdx + 1));
      sp.delete('sig');
      sp.delete('exp');
      sp.sort();
      const qs = sp.toString();
      return qs ? `${path}?${qs}` : path;
    };
    const exactSet = new Set(likes);
    const idSet = new Set(likes.map(stillIdentity));
    const next: Record<string, boolean> = {};
    for (const u of likes) {
      next[u] = true;
    }
    for (const sUrl of detail.stills || []) {
      if (exactSet.has(sUrl) || idSet.has(stillIdentity(sUrl))) {
        next[sUrl] = true;
      }
    }
    setLikedStillsMap(next);
  }, [detail?.id, detail?.still_likes, detail?.stills]);
  useEffect(() => {
    setBrokenChapterThumbs({});
  }, [metaId, chapters?.chapters]);
  useEffect(() => {
    metaSessionGenRef.current += 1;
    setRescrapeOpen(null);
    setResumePickerOpen(false);
    setCopyConfirmSourceId(null);
    setCopySubmitError('');
    setRatingFeedback(null);
    setRatingSubmittingItemId(ratingSubmittingItemsRef.current.has(metaId) ? metaId : null);
    setCommentText('');
    commentTextRef.current = '';
    pendingNotes.current.clear();
    setCommentPostError(null);
    setCommentPosting(commentPostingItemsRef.current.has(metaId));
    setEditDrafts({});
    editDraftsRef.current = {};
    setDeletingCommentIds({});
    setCommentDeleteErrors({});
    setCommentListNotice(null);
    refreshedReadyCopyJobsRef.current.clear();
    hadActiveCopyJobRef.current = false;
  }, [metaId]);

  const { data: allSiblings = [] } = useQuery({
    queryKey: ['siblings', canonicalKey],
    queryFn: () => fetchItemSiblingsV1(canonicalKey),
    enabled: Boolean(canonicalKey) && !transport.isDemoMode(),
  });

  const shownIds = new Set([String(metaId), String(detail?.id ?? metaId)]);
  const shownKeys = new Set([canonicalKey]);
  function unseen(item: {id?: unknown; canonical_key?: unknown}) {
    const id = String(item.id ?? '');
    const key = String(item.canonical_key ?? '');
    if ((id && shownIds.has(id)) || (key && shownKeys.has(key))) return false;
    if (id) shownIds.add(id);
    if (key) shownKeys.add(key);
    return true;
  }
  const siblings = allSiblings.filter(unseen);
  const similar = allSimilar.filter(unseen);

  const { data: itemFacets } = useQuery({
    queryKey: ['item-facets', canonicalKey],
    queryFn: () => fetchItemFacetsV1(canonicalKey),
    enabled: Boolean(canonicalKey) && !transport.isDemoMode(),
  });

  const preferredStream =
    (savedStreamKey ? streams.find((s) => s.key === savedStreamKey) : undefined) ?? streams[0];

  const handleCreateCastLink = async (regenerate = false) => {
    if (!detail || transport.isDemoMode()) return;
    setCastLoading(true);
    try {
      const data = await createCompatCastLink(detail.id, preferredStream?.key || '', 12, regenerate);
      setCastModal(data);
      if (regenerate) pushToast('已重新生成投屏直链', 'accent');
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '生成投屏直链失败', 'danger');
    } finally {
      setCastLoading(false);
    }
  };

  if (isLoading && !detail) {
    return (
      <div className="space-y-6">
        <SkeletonBlock className="h-[380px] rounded-3xl" />
        <SkeletonBlock className="h-44 rounded-3xl" />
      </div>
    );
  }

  if (!detail) {
    if (detailQuery.isError && !detailAccessRevoked) {
      const status = getErrorStatus(detailQuery.error);
      if (status !== 404) {
        return (
          <EmptyGlassState
            title="影片详情暂时加载失败"
            desc="服务器暂时不可用或网络异常，请稍后重试（不会影响已有片库数据）。"
            action={
              <PrimaryCta size="sm" onClick={() => void detailQuery.refetch()}>
                重新加载
              </PrimaryCta>
            }
          />
        );
      }
    }
    return <EmptyGlassState title="未找到影片详情" />;
  }

  const inTonight = tonight.has(detail.id);

  // A creator upload with an internal file ID has no catalogue number to correct.
  const unnumberedWork = detail.content_type === 'cn_selfie' &&
    /^(?:nonstd|file|local|path|sha\d*)[:_-]/i.test(detail.number || canonicalKey);
  const heroLabel = unnumberedWork
    ? (coverHint?.group || (coverHint?.cloud ? '网盘作品' : '创作者作品'))
    : detail.number;
  const needsScrape = !unnumberedWork && Boolean(detail.needs_scrape || canonicalKey.startsWith('NONSTD-') ||
    (!posterUrl && !detail.plot && !detail.actors?.length));
  const canRescrape = canEditMeta && !transport.isDemoMode();
  const canFieldRefresh = canRescrape && authUser?.role === 'admin';
  const hasForeignText = /[\u3041-\u3096\u30a1-\u30fa]/.test((detail.title || '') + (detail.plot || ''));
  const canTranslate = canEditMeta && expCap.translate && !transport.isDemoMode() && hasForeignText;
  const hasCachedStory = Boolean(detail.has_story || expCap.cached_story_styles.length > 0);
  const canShowStory = hasCachedStory || (expCap.story && Boolean(detail.has_chapters || chapters?.chapters?.length));
  const hasExistingChapters = Boolean((chapters?.chapters?.length ?? 0) > 0 || (detail.chapter_count ?? 0) > 0);
  const canPlotSplit = expCap.plot_split;
  const showChaptersTab = hasExistingChapters || canPlotSplit || tab === 'chapters';
  const showRescrape = canRescrape && (rescrapeOpen ?? (needsScrape || (canFieldRefresh && params.has('repair'))));
  const findSource = detail.is_online === false || detail.source_count === 0;
  const canResume = !findSource && (detail.position || 0) > 10;
  const detailResume = detail as ItemDetail & {
    resume_file_key?: string | null;
    resume_status?: 'matched' | 'unassigned' | 'unmatched' | string | null;
    resume_label?: string | null;
    resume_versions?: Array<{
      file_key: string;
      position: number;
      duration: number;
      finished: boolean;
    }>;
  };
  const resumePosSec = Math.max(0, Math.floor(detail.position || 0));
  const resumeKey = typeof detailResume.resume_file_key === 'string' ? detailResume.resume_file_key.trim() : '';
  const playableStreams: StreamItem[] =
    streams.length > 0
      ? streams
      : (detail.files ?? []).map((f) => ({
          key: `f${f.id}`,
          file_id: f.id,
          name: f.path.split('/').pop() || `${detail.number}.mp4`,
          size: f.size,
          duration: f.duration,
          definition: f.definition,
          has_subtitle: f.has_external_subtitle,
          library: `库 #${f.library_id}`,
          content_type: '',
          available: (f.is_online == null || Boolean(f.is_online)) && !mayNeedExternalPlayer(f.path),
          detail: f.mosaic,
          source_title: f.source_title,
          part_number: f.part_number,
          part_group: f.part_group,
          part_count: f.part_count,
        }));
  const hasMultipleVersions = playableStreams.length > 1;
  const resumeVersionMap = new Map<
    string,
    { file_key: string; position: number; duration: number; finished: boolean }
  >();
  if (Array.isArray(detailResume.resume_versions)) {
    for (const rv of detailResume.resume_versions) {
      const k = typeof rv?.file_key === 'string' ? rv.file_key.trim() : '';
      if (k) resumeVersionMap.set(k, rv);
    }
  } else if (resumeKey && canResume) {
    resumeVersionMap.set(resumeKey, {
      file_key: resumeKey,
      position: detail.position || 0,
      duration: 0,
      finished: false,
    });
  }
  const handleHeroPlayClick = () => {
    if (!canResume) {
      const target = hasSegmentedParts && preferredSourceForHero?.available ? preferredSourceForHero.key : '';
      navigate(`/play/${detail.id}` + (target ? `?key=${encodeURIComponent(target)}` : ''));
      return;
    }
    if (resumeKey && resumeKeyMatched) {
      navigate(`/play/${detail.id}?t=${resumePosSec}&key=${encodeURIComponent(resumeKey)}`);
      return;
    }
    if (resumeUnconfirmed) {
      setResumePickerOpen(true);
      return;
    }
    navigate(`/play/${detail.id}?t=${resumePosSec}`);
  };
  const resolveSignedExternalUrl = (st?: { key?: string; file_id?: number; url?: string }) => {
    const matchedSrc = detail.sources?.find((s) => (st?.file_id ? s.id === st.file_id : `f${s.id}` === st?.key)) ?? detail.sources?.[0];
    const signedPath = st?.url || matchedSrc?.play_direct || matchedSrc?.play_remux;
    if (signedPath) return transport.resolveAbsoluteUrl(signedPath);
    return transport.resolveAbsolutePlayUrl(detail.id, st?.key || '');
  };
  const absPlayUrl = resolveSignedExternalUrl(preferredStream);

  const copySourceById = new Map<number, CopySource>();
  for (const src of localCopies?.sources ?? []) {
    copySourceById.set(src.source_id, src);
  }
  const detailFileById = new Map<number, MediaFile>();
  for (const f of detail.files ?? []) {
    if (typeof f.id === 'number' && Number.isSafeInteger(f.id) && f.id > 0) {
      detailFileById.set(f.id, f);
    }
  }
  const detailSourceById = new Map<number, MediaSourceItem>();
  for (const s of detail.sources ?? []) {
    if (typeof s.id === 'number' && Number.isSafeInteger(s.id) && s.id > 0) {
      detailSourceById.set(s.id, s);
    }
  }
  const streamById = new Map<number, StreamItem>();
  for (const st of playableStreams) {
    const sid = resolveStrictSourceId(st.file_id, st.key);
    if (sid !== null) streamById.set(sid, st);
  }
  const editions = editionLabels(detail.files, detail.sources, playableStreams);
  const hasSegmentedParts = editions.count > 0;
  const heroSegmentBadge = hasSegmentedParts ? `选段 · ${editions.count} 段` : '';
  const filesSectionSubtitle = hasSegmentedParts ? '每段单独记进度，同一段可按画质和来源选择' : undefined;
  const getSourceDisplayMeta = (id: number | null, key?: string) => {
    const sid = id && (!key || !/^f[0-9]+$/.test(key) || key === 'f' + id) ? id : 0;
    const entry = editions.lookup(sid);
    const st = streamById.get(sid);
    const source = detailSourceById.get(sid);
    const file = detailFileById.get(sid);
    const copySrc = copySourceById.get(sid);
    const fact = file?.file_fact ?? source?.file_fact;
    return {
      ...entry, source, file, copySrc, fact,
      compactLabel: entry.displayTitle,
      kindLabel: sourceKindLabel(copySrc?.kind),
      definition: fact?.resolution || st?.definition || file?.definition || source?.resolution || '',
      size: fact ? fact.bytes ?? 0 : Number(st?.size || file?.size || source?.file_size || 0),
      duration: fact ? fact.seconds ?? 0 : Number(st?.duration || file?.duration || source?.duration_sec || 0),
    };
  };

  const isOfflineVersion = (st: StreamItem) => {
    const meta = getSourceDisplayMeta(resolveStrictSourceId(st.file_id, st.key), st.key);
    const online = meta.fact?.online ?? meta.file?.is_online ?? meta.source?.is_online;
    return online != null && !online;
  };
  const onlineResumeStreams = playableStreams.filter((st) => !isOfflineVersion(st));
  const onlineVersionCount = onlineResumeStreams.length;
  const allVersionsOffline = !streamsLoading && playableStreams.length > 0 && onlineVersionCount === 0;
  const resumeKeyMatched = Boolean(
    resumeKey && (streamsLoading || playableStreams.length === 0 || onlineResumeStreams.some((st) => st.key === resumeKey)),
  );
  const resumeUnconfirmed =
    allVersionsOffline ||
    (!resumeKey && (detailResume.resume_status === 'unassigned' || detailResume.resume_status === 'unmatched' || hasMultipleVersions)) ||
    (Boolean(resumeKey) && !resumeKeyMatched);

  const resolveLinkedSourceLabel = (
    fileId?: number,
    fileKey?: string,
    fallbackLabel?: string,
    versionStatus?: string,
  ): string => {
    const fallback = typeof fallbackLabel === 'string' ? fallbackLabel.trim() : '';
    if (versionStatus && versionStatus !== 'matched') return fallback;
    const sourceId = resolveStrictSourceId(fileId, fileKey);
    const meta = getSourceDisplayMeta(sourceId, fileKey);
    if (meta.stableVersionNumber === null) return fallback;
    if (meta.hasPartMeta) return meta.compactLabel;
    if (fallback && !isRawFileKeyLabel(fallback, fileKey)) return fallback;
    return meta.displayTitle;
  };

  const preferredSourceForHero = preferredStream ?? playableStreams.find(s => s.key === savedStreamKey) ?? playableStreams[0];
  const preferredSourceMeta = preferredSourceForHero
    ? getSourceDisplayMeta(
        resolveStrictSourceId(preferredSourceForHero.file_id, preferredSourceForHero.key),
        preferredSourceForHero.key,
      )
    : null;

  const durationRows = new Map<number, MediaFile | MediaSourceItem>(detailSourceById);
  for (const [id, file] of detailFileById) {
    if (file.file_fact || !durationRows.has(id)) durationRows.set(id, file);
  }
  const heroDuration = detailLength([...durationRows.values()], parseMemorySourceId(
    savedStreamKey || (canResume && resumeKeyMatched && !resumeUnconfirmed ? resumeKey : ''),
  ), detail.runtime, detail.source_count);
  const heroResumeLabel = (() => {
    if (resumeUnconfirmed) return hasSegmentedParts ? '待选分段' : '待选版本';
    const resolvedResume = resumeKey
      ? resolveLinkedSourceLabel(undefined, resumeKey, detailResume.resume_label || undefined, 'matched')
      : '';
    if (resolvedResume) return resolvedResume;
    return typeof detailResume.resume_label === 'string' ? detailResume.resume_label.trim() : '';
  })();

  const chapterBookmarkVersions = findSource ? [] : playableStreams.flatMap(st => {
    const sourceId = parseMemorySourceId(st.key);
    if (!sourceId || (st.file_id > 0 && sourceId !== st.file_id) || !st.available) return [];
    const meta = getSourceDisplayMeta(sourceId, st.key);
    const { label } = filmSourceDisplay(meta.source, meta.file, false);
    const name = meta.displayTitle;
    return [{
      sourceId,
      key: st.key,
      isPart: meta.isPart,
      label: label && label !== '已授权在线片源' && label !== name ? `${name} · ${label}` : name,
      duration: meta.duration,
      definition: meta.definition,
      copyKind: meta.kindLabel,
      library: st.library || '',
      size: meta.size,
    }];
  });

  const handleBookmarkChapter = async (ch: { idx: number; start_ms: number; end_ms?: number }) => {
    if (!detail || bookmarkSave.saving || chapterBookmarkBusyRef.current) return;
    const targetItemId = detail.id;
    const startMs = ch.start_ms;
    const endMs = typeof ch.end_ms === 'number' ? ch.end_ms : -1;

    if (
      chapterBookmarkUi &&
      chapterBookmarkUi.idx === ch.idx &&
      chapterBookmarkUi.startMs === startMs &&
      chapterBookmarkUi.endMs === endMs &&
      chapterBookmarkUi.mode === 'pick'
    ) {
      setChapterBookmarkUi(null);
      return;
    }

    if (transport.isDemoMode()) {
      setChapterBookmarkUi({
        idx: ch.idx,
        startMs,
        endMs,
        mode: 'notice',
        message: '演示模式仅作预览，不会保存真实收藏记录。连接片库并登录后可收藏本章。',
      });
      return;
    }

    if (!bookmarkSave.enabled) {
      setChapterBookmarkUi({
        idx: ch.idx,
        startMs,
        endMs,
        mode: 'notice',
        message: !authUser
          ? '请先登录账号，再将本章收藏到你的私人回看记录。'
          : '当前未连接可用服务或已开启隐私隐藏，恢复连接后再收藏本章。',
      });
      return;
    }

    if (
      !Number.isSafeInteger(startMs) ||
      !Number.isSafeInteger(endMs) ||
      startMs < 0 ||
      startMs >= endMs
    ) {
      setChapterBookmarkUi({
        idx: ch.idx,
        startMs,
        endMs,
        mode: 'notice',
        message: '该章节缺少有效的起止时间，请刷新章节后确认。',
        action: 'refresh',
      });
      return;
    }

    chapterBookmarkAbortRef.current?.abort();
    const ctrl = new AbortController();
    chapterBookmarkAbortRef.current = ctrl;
    chapterBookmarkBusyRef.current = true;
    const seq = ++chapterBookmarkSeqRef.current;
    const snapScope = chapterBookmarkLiveRef.current.memoryScope;
    setChapterBookmarkUi({ idx: ch.idx, startMs, endMs, mode: 'checking' });

    const isStillValid = () =>
      !ctrl.signal.aborted &&
      seq === chapterBookmarkSeqRef.current &&
      chapterBookmarkLiveRef.current.metaId === targetItemId &&
      chapterBookmarkLiveRef.current.tab === 'chapters' &&
      chapterBookmarkLiveRef.current.memoryScope === snapScope;

    let fileKey = '';
    try {
      try {
        const target = await transport.request<{ file_key?: string }>(
          `/api/v1/memories/${targetItemId}/chapter-target`,
          { signal: ctrl.signal },
        );
        if (!isStillValid()) return;
        fileKey = typeof target?.file_key === 'string' ? target.file_key.trim() : '';
      } catch (err) {
        if (!isStillValid()) return;
        const status = getErrorStatus(err);
        let message = hasSegmentedParts
          ? '暂时无法确认影片分段或版本，请稍后重试，或到「分段与文件」页查看可用片源。'
          : '暂时无法确认影片版本，请稍后重试，或到「文件」页查看可用片源。';
        let action: ChapterBookmarkUiState['action'] = 'retry';
        if (status === 401 || status === 403) {
          message = '当前账号无权收藏本章，请检查登录状态和片库权限。';
          action = undefined;
        } else if (status === 404) {
          message = '影片或章节信息已变化，请刷新章节后确认。';
          action = 'refresh';
        } else if (status === 0 || status === 408) {
          message = '连接服务超时或网络中断，请恢复连接后重试。';
          action = 'retry';
        }
        setChapterBookmarkUi({ idx: ch.idx, startMs, endMs, mode: 'notice', message, action });
        return;
      }

      const singleSourceId = parseMemorySourceId(fileKey);
      if (singleSourceId !== null) {
        setChapterBookmarkUi({ idx: ch.idx, startMs, endMs, mode: 'checking', savingSourceId: singleSourceId });
        await bookmarkSave.save({
          kind: 'chapter',
          source_id: singleSourceId,
          start_ms: startMs,
          end_ms: endMs,
        });
        if (!isStillValid()) return;
        setChapterBookmarkUi(null);
        return;
      }

      setChapterBookmarkUi({ idx: ch.idx, startMs, endMs, mode: 'pick' });
    } finally {
      if (seq === chapterBookmarkSeqRef.current) {
        chapterBookmarkBusyRef.current = false;
        if (chapterBookmarkAbortRef.current === ctrl) chapterBookmarkAbortRef.current = null;
      }
    }
  };

  const handlePickChapterBookmarkVersion = async (
    ch: { idx: number; start_ms: number; end_ms?: number },
    sourceId: number,
  ) => {
    if (!detail || bookmarkSave.saving || chapterBookmarkBusyRef.current) return;
    const startMs = ch.start_ms;
    const endMs = typeof ch.end_ms === 'number' ? ch.end_ms : -1;
    if (
      !Number.isSafeInteger(sourceId) || sourceId < 1 ||
      !Number.isSafeInteger(startMs) || !Number.isSafeInteger(endMs) ||
      startMs < 0 || startMs >= endMs
    ) {
      return;
    }
    const targetItemId = detail.id;
    const snapScope = chapterBookmarkLiveRef.current.memoryScope;
    const seq = ++chapterBookmarkSeqRef.current;
    chapterBookmarkBusyRef.current = true;
    setChapterBookmarkUi((cur) =>
      cur && cur.idx === ch.idx && cur.startMs === startMs && cur.endMs === endMs
        ? { ...cur, savingSourceId: sourceId }
        : cur,
    );
    try {
      const saved = await bookmarkSave.save({
        kind: 'chapter',
        source_id: sourceId,
        start_ms: startMs,
        end_ms: endMs,
      });
      if (
        seq !== chapterBookmarkSeqRef.current ||
        chapterBookmarkLiveRef.current.metaId !== targetItemId ||
        chapterBookmarkLiveRef.current.tab !== 'chapters' ||
        chapterBookmarkLiveRef.current.memoryScope !== snapScope
      ) {
        return;
      }
      if (saved) {
        setChapterBookmarkUi(null);
      } else {
        setChapterBookmarkUi((cur) =>
          cur && cur.idx === ch.idx && cur.startMs === startMs && cur.endMs === endMs
            ? { ...cur, savingSourceId: undefined }
            : cur,
        );
      }
    } finally {
      if (seq === chapterBookmarkSeqRef.current) {
        chapterBookmarkBusyRef.current = false;
      }
    }
  };

  const handleAnalyze = async () => {
    setAnalyzing(true);
    try {
      const res = await triggerChapterAnalyze(detail.id, Boolean(chapters?.chapters?.length));
      if (res?.status === 'no_plot') {
        pushToast(res.error || '未找到足够的中文字幕台词，暂无法生成剧情章节', 'info');
      } else {
        pushToast('AI 剧情章节拆解已完成', 'accent');
      }
      await refetchChapters();
      void qc.invalidateQueries({ queryKey: ['item', metaId] });
    } catch (e) {
      pushToast(
        e instanceof Error && e.message
          ? e.message
          : (expCap.can_configure ? '触发拆解失败，请检查管理台 AI 接口配置' : '触发拆解失败，请稍后重试'),
        'danger',
      );
    } finally {
      setAnalyzing(false);
    }
  };

  const isRatingSubmitting = ratingSubmittingItemId === metaId || ratingSubmittingItemsRef.current.has(metaId);

  const handleSetRating = async (nextScore: number, previousScore: number) => {
    if (!detail) return;
    const targetItemId = detail.id;
    if (ratingSubmittingItemsRef.current.has(targetItemId)) return;
    const sessionGen = metaSessionGenRef.current;
    ratingSubmittingItemsRef.current.add(targetItemId);
    setRatingSubmittingItemId(targetItemId);
    setRatingFeedback(null);
    try {
      await setMyRating(targetItemId, nextScore, previousScore);
      void qc.invalidateQueries({ queryKey: ['my-ratings'] });
      void qc.invalidateQueries({ queryKey: ['browse'] });
      void qc.invalidateQueries({ queryKey: ['personal-memory'] });
      void qc.invalidateQueries({ queryKey: ['item', targetItemId] });
      if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        pushToast(nextScore > 0 ? `已打分 ${'★'.repeat(nextScore)}` : '已清除评分', 'accent');
      }
    } catch (err) {
      if (isConflictError(err)) {
        void qc.invalidateQueries({ queryKey: ['item', targetItemId] });
        void qc.invalidateQueries({ queryKey: ['personal-memory'] });
        if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
          setRatingFeedback({
            kind: 'conflict',
            message: '另一窗口改了评分，请核对后再选。',
          });
        }
      } else if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        const actionLabel = nextScore > 0 ? `${nextScore} 星评分` : '清除评分';
        setRatingFeedback({
          kind: 'error',
          message: formatWriteError(
            err,
            `当前网络已断开，${actionLabel}尚未保存，恢复网络后可重试`,
            `保存评分失败，${actionLabel}尚未提交，请重试`,
          ),
          targetScore: nextScore,
          previousScore,
        });
      }
    } finally {
      ratingSubmittingItemsRef.current.delete(targetItemId);
      setRatingSubmittingItemId((cur) => (cur === targetItemId ? null : cur));
    }
  };

  // Reuse the same submission only while retrying the same unsent text.
  // Keep drafts local to this work and this authenticated screen.
  const postDraft = async (id: number, text: string, from = 0) => {
    let pending = pendingNotes.current.get(from);
    if (pending?.text !== text) {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      pending = { text, id: Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('') };
      pendingNotes.current.set(from, pending);
    }
    await postItemComment(id, text, pending.id);
    if (pendingNotes.current.get(from) === pending) pendingNotes.current.delete(from);
  };

  const submitNewComment = async () => {
    if (!detail) return;
    const targetItemId = detail.id;
    if (commentPostingItemsRef.current.has(targetItemId)) return;
    const rawSnapshot = commentTextRef.current;
    const trimmed = rawSnapshot.trim();
    if (!trimmed) return;
    const sessionGen = metaSessionGenRef.current;
    commentPostingItemsRef.current.add(targetItemId);
    setCommentPosting(true);
    setCommentPostError(null);
    try {
      await postDraft(targetItemId, trimmed);
      void qc.invalidateQueries({ queryKey: ['personal-memory'] });
      void qc.invalidateQueries({ queryKey: ['item', targetItemId] });
      if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        setCommentText((cur) => (cur === rawSnapshot || cur.trim() === trimmed ? '' : cur));
        pushToast('评价已发布', 'accent');
      }
    } catch (err) {
      if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        setCommentPostError(
          formatWriteError(
            err,
            '连接中断，草稿还在。恢复连接后可重试。',
            '发布评价失败，已保留当前输入，请重试',
          ),
        );
      }
    } finally {
      commentPostingItemsRef.current.delete(targetItemId);
      if (activeMetaIdRef.current === targetItemId) {
        setCommentPosting(false);
      }
    }
  };

  const handlePostComment = async (e: React.FormEvent) => {
    e.preventDefault();
    await submitNewComment();
  };

  const handleStartEditComment = (comment: { id: number; body: string }) => {
    if (!detail) return;
    const targetItemId = detail.id;
    setEditDrafts((prev) => {
      if (prev[comment.id] && prev[comment.id].itemId === targetItemId) {
        return prev;
      }
      const next: Record<number, CommentEditDraft> = {};
      for (const [k, d] of Object.entries(prev)) {
        if (d.itemId === targetItemId && isDraftDirty(d)) {
          next[Number(k)] = d;
        }
      }
      next[comment.id] = {
        itemId: targetItemId,
        commentId: comment.id,
        body: comment.body,
        baseBody: comment.body,
        conflict: false,
        error: null,
        errorAction: null,
        submitting: null,
      };
      return next;
    });
  };

  const handleChangeEditDraft = (commentId: number, nextBody: string) => {
    setEditDrafts((prev) => {
      const cur = prev[commentId];
      if (!cur) return prev;
      return {
        ...prev,
        [commentId]: {
          ...cur,
          body: nextBody,
        },
      };
    });
  };

  const handleCancelEditDraft = (commentId: number) => {
    pendingNotes.current.delete(commentId);
    setEditDrafts((prev) => {
      const cur = prev[commentId];
      if (!cur || cur.submitting) return prev;
      const next = { ...prev };
      delete next[commentId];
      return next;
    });
  };

  const handleSaveEditDraft = async (commentId: number, asNew = false) => {
    const draft = editDraftsRef.current[commentId];
    const text = draft?.body.trim();
    if (!detail || !draft || draft.itemId !== detail.id || !text) return;
    const targetItemId = detail.id;
    const submitKey = `${targetItemId}:${commentId}`;
    if (editSubmittingKeysRef.current.has(submitKey)) return;
    const sessionGen = metaSessionGenRef.current;
    const action = asNew ? 'saveAsNew' : 'update';

    const updateDraft = (change: (cur: CommentEditDraft) => CommentEditDraft | null) => {
      if (metaSessionGenRef.current !== sessionGen || activeMetaIdRef.current !== targetItemId) return;
      setEditDrafts(prev => {
        const cur = prev[commentId];
        if (cur?.itemId !== targetItemId) return prev;
        const updated = change(cur);
        const next = { ...prev };
        if (updated) next[commentId] = updated;
        else delete next[commentId];
        return next;
      });
    };
    const refresh = () => {
      void qc.invalidateQueries({ queryKey: ['personal-memory'] });
      void qc.invalidateQueries({ queryKey: ['item', targetItemId] });
    };

    editSubmittingKeysRef.current.add(submitKey);
    updateDraft(cur => ({ ...cur, submitting: action, error: null, errorAction: null }));
    try {
      if (asNew) await postDraft(targetItemId, text, commentId);
      else await updateItemComment(targetItemId, commentId, text, draft.baseBody);
      refresh();
      updateDraft(cur => cur.body.trim() === text ? null : ({
        ...cur, baseBody: asNew ? cur.baseBody : text, submitting: null,
      }));
      if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        pushToast(asNew ? '已另存为新笔记' : '笔记已更新', 'accent');
      }
    } catch (err) {
      if (isConflictError(err)) {
        refresh();
        updateDraft(cur => ({ ...cur, conflict: true, submitting: null }));
      } else {
        const error = formatWriteError(err, '连接中断，草稿还在。恢复连接后可重试。', '笔记未能保存，草稿还在，请重试。');
        updateDraft(cur => ({ ...cur, error, errorAction: action, submitting: null }));
      }
    } finally {
      editSubmittingKeysRef.current.delete(submitKey);
    }
  };

  const handleSaveDraftAsNew = (id: number) => handleSaveEditDraft(id, true);

  const handleDeleteComment = async (commentId: number, previousBody: string) => {
    if (!detail) return;
    const targetItemId = detail.id;
    const deleteKey = `${targetItemId}:${commentId}`;
    if (deletingCommentKeysRef.current.has(deleteKey)) return;
    const sessionGen = metaSessionGenRef.current;

    deletingCommentKeysRef.current.add(deleteKey);
    setDeletingCommentIds((prev) => ({ ...prev, [commentId]: true }));
    setCommentDeleteErrors((prev) => {
      if (!prev[commentId]) return prev;
      const next = { ...prev };
      delete next[commentId];
      return next;
    });
    setCommentListNotice(null);

    try {
      await deleteItemComment(targetItemId, commentId, previousBody);
      void qc.invalidateQueries({ queryKey: ['personal-memory'] });
      void qc.invalidateQueries({ queryKey: ['item', targetItemId] });
      if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        setEditDrafts((prev) => {
          const cur = prev[commentId];
          if (!cur || cur.itemId !== targetItemId || isDraftDirty(cur)) return prev;
          const next = { ...prev };
          delete next[commentId];
          return next;
        });
        pushToast('已删除这条笔记', 'info');
      }
    } catch (err) {
      if (isConflictError(err)) {
        void qc.invalidateQueries({ queryKey: ['item', targetItemId] });
        void qc.invalidateQueries({ queryKey: ['personal-memory'] });
        if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
          setCommentListNotice('原笔记在另一窗口有变动，请核对后再操作。');
        }
      } else if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        setCommentDeleteErrors((prev) => ({
          ...prev,
          [commentId]: {
            commentId,
            previousBody,
            message: formatWriteError(
              err,
              '当前网络已断开，删除笔记失败，恢复网络后可重试',
              '删除笔记失败，请重试',
            ),
          },
        }));
      }
    } finally {
      deletingCommentKeysRef.current.delete(deleteKey);
      if (metaSessionGenRef.current === sessionGen && activeMetaIdRef.current === targetItemId) {
        setDeletingCommentIds((prev) => {
          if (!prev[commentId]) return prev;
          const next = { ...prev };
          delete next[commentId];
          return next;
        });
      }
    }
  };

  const handleConfirmLocalCopy = async (src: CopySource, targetKey: string, choice?: string) => {
    if (!canManageLocalCopies || !detail) return;
    if (copySubmittingRef.current.has(src.source_id)) return;
    const activeForSource = (localCopies?.jobs ?? []).some(
      (j) => j.source_id === src.source_id && isActiveLocalCopyState(j.state),
    );
    if (activeForSource) {
      setCopySubmitError('该版本已有进行中的入库任务，请勿重复提交');
      return;
    }
    copySubmittingRef.current.add(src.source_id);
    setCopySubmittingSourceId(src.source_id);
    setCopySubmitError('');
    try {
      await requestLocalCopy(detail.id, src, targetKey, choice);
      setCopyConfirmSourceId(null);
      pushToast('已加入手动入库队列', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'item', metaId, localCopiesUserScope] }),
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
      ]);
    } catch (e) {
      setCopySubmitError(formatLocalCopyError(e, '提交手动入库失败，请稍后重试'));
    } finally {
      copySubmittingRef.current.delete(src.source_id);
      setCopySubmittingSourceId((cur) => (cur === src.source_id ? null : cur));
    }
  };

  const handlePauseLocalCopy = async (job: LocalCopyJob) => {
    if (!canManageLocalCopies || !job.can_pause || job.pausing || copyPausingRef.current.has(job.job_id)) return;
    copyPausingRef.current.add(job.job_id);
    setPausingCopyJobs((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      const updated = await pauseLocalCopy(job.job_id);
      pushToast(
        updated?.pausing
          ? '已请求暂停，正在保存当前断点'
          : updated?.state === 'paused'
            ? '任务已暂停'
            : '已更新任务状态',
        'accent',
      );
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'item', metaId, localCopiesUserScope] }),
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
      ]);
    } catch (e) {
      pushToast(formatLocalCopyError(e, '暂停任务失败，请稍后重试'), 'danger');
    } finally {
      copyPausingRef.current.delete(job.job_id);
      setPausingCopyJobs((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  const handleRetryLocalCopy = async (job: LocalCopyJob) => {
    if (!canManageLocalCopies || !job.can_retry || copyRetryingRef.current.has(job.job_id)) return;
    copyRetryingRef.current.add(job.job_id);
    setRetryingCopyJobs((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      await retryLocalCopy(job.job_id);
      const hasResume = typeof job.resume_bytes === 'number' && job.resume_bytes > 0;
      pushToast(job.outcome === 'review' ? '正在核对原取回任务' : job.verify_only ? '正在重新核对本地文件' : hasResume ? '正在核对来源和已复制的部分' : '已重新加入本地保存队列', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'item', metaId, localCopiesUserScope] }),
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
      ]);
    } catch (e) {
      pushToast(formatLocalCopyError(e, '继续复制失败，请稍后重试'), 'danger');
    } finally {
      copyRetryingRef.current.delete(job.job_id);
      setRetryingCopyJobs((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  const handleDiscardLocalCopy = async (job: LocalCopyJob): Promise<boolean> => {
    if (
      !canManageLocalCopies ||
      !job.can_discard ||
      job.state === 'ready' ||
      copyDiscardingRef.current.has(job.job_id)
    ) {
      return false;
    }
    copyDiscardingRef.current.add(job.job_id);
    setDiscardingCopyJobs((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      await discardLocalCopy(job.job_id);
      pushToast('已永久清除该未完成任务及暂存文件，原文件不受影响', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'item', metaId, localCopiesUserScope] }),
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
      ]);
      return true;
    } catch (e) {
      pushToast(formatLocalCopyError(e, '清理暂存失败，请稍后重试'), 'danger');
      return false;
    } finally {
      copyDiscardingRef.current.delete(job.job_id);
      setDiscardingCopyJobs((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  const canRemove = detail.source_count === 0 && !detail.files?.length && !!detail.removal_revision
    && authUser?.role === 'admin' && !transport.isDemoMode();

  async function confirmMetadataRemoval() {
    if (!removal || !removal.current() || removing.current || bossMode) return;
    const { id, revision, current } = removal;
    const resetLists = () => {
      for (const key of ['browse', 'home', 'smart-groups', 'v1-creator-detail', 'v1-creators-wall',
        'v1-unassigned-items', 'library-counts', 'discovery', 'search', 'favorites', 'v1-libraries-discovery']) {
        void qc.invalidateQueries({ queryKey: [key] });
      }
      void qc.invalidateQueries({ queryKey: ['item', metaId], refetchType: 'none' });
    };
    removing.current = true;
    setRemoval({ ...removal, busy: true, error: '' });
    try {
      const { undo_key: undoKey } = await removeCatalogMetadata(id, revision);
      if (!current()) return;
      resetLists();
      setRemoval(null);
      pushToast('已从片库删除这条资料', 'info', !undoKey ? undefined : {
        label: '撤销删除',
        run: async () => {
          if (!current()) return;
          try {
            await restoreCatalogMetadata(id, undoKey);
            if (!current()) return;
            resetLists();
            pushToast('已恢复原资料', 'accent');
          } catch (err) {
            if (current()) pushToast(err instanceof TransportError && [404, 409].includes(err.status)
              ? err.message : '恢复未确认，请刷新片库核对。', 'danger');
          }
        },
      });
      if (openedItem.current === metaId) {
        if (window.history.state?.idx > 0) navigate(-1);
        else navigate('/library?stock=missing', { replace: true });
      }
    } catch (err) {
      if (current() && openedItem.current === metaId) {
        const message = err instanceof TransportError && [400, 403, 404, 409].includes(err.status)
          ? err.message : '删除未确认，请返回片库核对后再试。';
        setRemoval(prev => prev ? { ...prev, busy: false, error: message } : null);
        void qc.invalidateQueries({ queryKey: ['item', metaId] });
      }
    } finally {
      removing.current = false;
    }
  }

  const copyTargets = localCopies?.targets ?? [];
  const itemCopyJobs = localCopies?.jobs ?? [];
  const playableFileIds = new Set(playableStreams.map((st) => st.file_id));
  const correctionSourceOptions: SourceOptionItem[] = playableStreams
    .map((st): SourceOptionItem | null => {
      const sid = resolveStrictSourceId(st.file_id, st.key) ?? st.file_id;
      if (!sid || sid <= 0) return null;
      const meta = getSourceDisplayMeta(sid, st.key);
      const { label } = filmSourceDisplay(meta.source, meta.file, authUser?.role === 'admin');
      return {
        id: sid,
        label: meta.displayTitle && meta.displayTitle !== label ? `${meta.displayTitle} · ${label}` : label || `文件 #${sid}`,
        ...(meta.size > 0 ? { sizeText: formatFileBytes(meta.size) } : {}),
      };
    })
    .filter((v): v is SourceOptionItem => v !== null);
  const defaultCorrectionSourceId =
    (preferredSourceForHero
      ? resolveStrictSourceId(preferredSourceForHero.file_id, preferredSourceForHero.key) ?? preferredSourceForHero.file_id
      : 0) ||
    correctionSourceOptions[0]?.id ||
    0;
  const unmatchedCopyJobs = itemCopyJobs.filter((j) => !playableFileIds.has(j.source_id));
  const needsCopyTarget = localCopies?.sources.some((source) => source.needs_target);

  const stillLightboxList = (detail.stills || []).map((url, i) => ({
    url,
    stillIndex: i,
    title: `${detail.number} · 剧照 #${i + 1}`,
    subtitle: detail.title,
    metadataId: detail.id,
    galleryTerms: detail.still_terms?.[i],
  }));

  return (
    <div className="relative space-y-8 pb-10">
      {removal && removal.current() && !bossMode && (
        <MetadataRemoval {...removal} onConfirm={() => void confirmMetadataRemoval()}
          onCancel={() => { setRemoval(null); moreMenuRef.current?.querySelector('button')?.focus(); }} />
      )}
      <AmbientBackdrop
        dominant={detail.palette?.dominant}
        secondary={detail.palette?.secondary}
      />

      {/* 顶部电影氛围光头图区 */}
      <section className="relative rounded-3xl border border-[var(--stroke)] min-h-[360px] lg:min-h-[420px] flex flex-col justify-between shadow-2xl">
        <div className="absolute inset-0 rounded-3xl overflow-hidden pointer-events-none">
          {fanartUrl && !fanartBroken ? (
            <ReviewArtwork
              url={fanartUrl}
              alt=""
              loading="eager"
              onUnavailable={() => setFanartBroken(true)}
              className="w-full h-full object-cover object-[50%_18%]"
            />
          ) : (
            <div className="absolute inset-0 bg-black/60"
              style={{ backgroundImage: 'radial-gradient(ellipse at 80% 15%, rgba(var(--ink-rgb), 0.35), transparent 70%)' }} />
          )}
          <div className="absolute inset-0 bg-gradient-to-r from-[#0B0B0F]/95 via-[#0B0B0F]/72 to-[#0B0B0F]/35" />
          <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/35 to-transparent" />
        </div>

        {/* 头图右上角保持极简：仅留高频字幕或待补资料引导，低频管理项统一收进「更多 ⋯」 */}
        <div className="relative z-20 flex flex-wrap justify-end items-center gap-2 px-4 pt-4">
          {canRescrape && needsScrape ? (
            <GlassCapsule
              size="sm"
              edgeLight
              active={showRescrape}
              disabled={rescrapeBusy}
              aria-expanded={showRescrape}
              aria-controls="item-rescrape"
              onClick={() => setRescrapeOpen(!showRescrape)}
            >
              <Sparkles className="w-3.5 h-3.5" /> 补全资料
            </GlassCapsule>
          ) : null}
          {!transport.isDemoMode() && !bossMode && (
            <GlassCapsule
              size="sm"
              className="!bg-black/60 !border-white/20 !text-white/95 hover:!bg-black/80 backdrop-blur-md shadow-md"
              onClick={() => setResourceModalOpen(true)}
            >
              <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" /> 搜资源
            </GlassCapsule>
          )}
          {detail.source_count !== 0 && (
            <GlassCapsule
              size="sm"
              className="!bg-black/60 !border-white/20 !text-white/95 hover:!bg-black/80 backdrop-blur-md shadow-md"
              onClick={() => setSubModalOpen(true)}
            >
              <Subtitles className="w-3.5 h-3.5 text-[var(--ink)]" /> 字幕
            </GlassCapsule>
          )}
        </div>

        <div className="relative z-10 w-full p-5 sm:p-6 lg:p-9 flex flex-col lg:flex-row gap-6 lg:items-end">
          <div className="hidden lg:block w-44 aspect-[116/164] rounded-2xl overflow-hidden border border-[var(--stroke-hi)] shadow-2xl shrink-0 bg-black/50">
            {posterUrl && !posterBroken ? (
              <ReviewArtwork url={posterUrl} alt={detail.number} loading="eager" onUnavailable={() => setPosterBroken(true)} className="w-full h-full object-cover" />
            ) : coverHint ? (
              <div className="relative w-full h-full"><LibraryCoverHint hint={coverHint} safeOverlay={false} /></div>
            ) : (
              <div className="flex h-full flex-col items-center justify-center gap-3 bg-gradient-to-br from-white/10 to-transparent backdrop-blur-xl text-[var(--text-dim)]">
                <Film className="w-9 h-9 opacity-70" strokeWidth={1.3} />
                <span className="text-xs tracking-widest">暂无封面</span>
              </div>
            )}
          </div>

          <div className="w-full flex-1 min-w-0 space-y-3.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="max-w-full break-all px-2.5 py-0.5 rounded-full text-xs font-bold tracking-wider bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] tabular-nums">
                {heroLabel}
              </span>
              <MarkBadges
                marks={detail.marks}
                hasChapters={Boolean(detail.has_chapters)}
                isOffline={detail.source_count !== 0 && detail.is_online === false}
                size="sm"
              />
              {detail.source_count === 0 && (
                <span className="text-xs leading-relaxed break-words text-[var(--gold)]">
                  仅有资料 · {describeOrigin(detail)}
                </span>
              )}
              {heroSegmentBadge ? (
                <button
                  type="button"
                  className="px-3 py-1.5 rounded-full text-xs font-semibold bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)] hover:bg-[var(--card)] cursor-pointer"
                  onClick={() => {
                    setTab('files');
                    requestAnimationFrame(() => document.getElementById('item-files')?.scrollIntoView({ block: 'center' }));
                  }}
                >
                  {heroSegmentBadge} ›
                </button>
              ) : null}
              {detail.overridden ? (
                <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/10 text-[var(--gold)]">已手动编辑</span>
              ) : null}
              {detail.release ? <span className="text-xs text-[var(--text-dim)] tabular-nums">{detail.release}</span> : null}
              {heroDuration ? (
                <span className="text-xs text-[var(--text-dim)] tabular-nums">
                  {heroDuration}
                </span>
              ) : null}
              {!bossMode && detail.studio ? <span className="text-xs text-[var(--text-dim)]">· {detail.studio}</span> : null}
              {detail.score ? (
                <span className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--gold)] tabular-nums">
                  <Star className="w-3.5 h-3.5 fill-current" /> {detail.score.toFixed(1)}
                </span>
              ) : null}
            </div>

            <h1 className="break-words text-xl sm:text-2xl lg:text-3xl font-bold text-white leading-snug pill-shadow-text">
              {bossMode ? '已开启隐私保护模式' : (detail.display_title || detail.title)}
            </h1>
            <WorkIntent placement={tab === 'files' ? 'hidden-owned' : 'summary'} onManage={() => setTab('files')} itemId={detail.id} onOpenVersion={(sourceId) => {
              const next = new URLSearchParams(params);
              next.set('tab', 'files');
              next.set('via', 'wish');
              next.set('arrival', String(sourceId));
              setParams(next);
            }} />

            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <PrimaryCta
                size="lg"
                onClick={findSource ? () => {
                  setTab('files');
                  requestAnimationFrame(() => document.getElementById('item-files')?.scrollIntoView({ block: 'center' }));
                } : handleHeroPlayClick}
              >
                {findSource ? <Search className="size-4" /> : <Play className="w-4 h-4 fill-current shrink-0" />}
                {findSource ? detail.source_count ? '查看离线文件' : '找片源' : canResume ? (
                  <span className="flex flex-col items-start leading-tight text-left">
                    <span className="text-[13px] font-bold">继续播放</span>
                    <span className="text-[10px] opacity-85 tabular-nums max-w-[14rem] truncate">
                      {formatTime(detail.position)} 起
                      {heroResumeLabel ? ` · ${heroResumeLabel}` : ''}
                    </span>
                  </span>
                ) : hasSegmentedParts && preferredSourceMeta?.displayTitle ? (
                  <span className="flex flex-col items-start leading-tight text-left">
                    <span className="text-[13px] font-bold">立即播放</span>
                    <span className="text-[10px] opacity-85 max-w-[14rem] truncate">
                      {preferredSourceMeta.compactLabel}
                    </span>
                  </span>
                ) : (
                  '立即播放'
                )}
              </PrimaryCta>

              {canResume ? (
                <GlassCapsule size="lg" edgeLight onClick={() => {
                  const key = hasSegmentedParts && resumeKeyMatched ? resumeKey : '';
                  navigate(`/play/${detail.id}?t=0` + (key ? `&key=${encodeURIComponent(key)}` : ''));
                }}>
                  <RotateCcw className="w-4 h-4" /> {hasSegmentedParts && resumeKeyMatched ? '本段从头' : '从头'}
                </GlassCapsule>
              ) : null}

              {canShowStory ? (
                <GlassCapsule size="lg" edgeLight onClick={() => navigate(`/story/${detail.id}`)}>
                  <BookOpen className="w-4 h-4 text-[var(--ink)]" /> 视觉小说
                </GlassCapsule>
              ) : null}

              <GlassCapsule
                size="md"
                active={detail.favorite}
                onClick={async () => {
                  try {
                    await toggleFavorite(detail.id, !detail.favorite);
                    void qc.invalidateQueries({ queryKey: ['personal-memory'] });
                    pushToast(detail.favorite ? '已取消收藏' : '已加入收藏 ♥', 'accent');
                    void qc.invalidateQueries({ queryKey: ['item', metaId] });
                  } catch (err) {
                    pushToast(err instanceof Error ? err.message : '收藏状态更新失败，请稍后重试', 'danger');
                  }
                }}
              >
                <Heart className={`w-4 h-4 ${detail.favorite ? 'fill-current' : ''}`} />
                {detail.favorite ? '已收藏' : '收藏'}
              </GlassCapsule>

              <GlassCapsule size="md" onClick={() => openTagModal(detail)}>
                <FolderPlus className="w-4 h-4" /> 收藏夹
              </GlassCapsule>

              {tonight.available && (
                <GlassCapsule size="md" active={inTonight} onClick={() => tonight.toggle(detail.id)}>
                  {inTonight ? <Check className="size-4" /> : <Plus className="size-4" />}
                  {inTonight ? '已在今晚候选' : '加入今晚候选'}
                </GlassCapsule>
              )}

              {/* 资料管理、投屏、外部播放器与扩展插件统一收纳进「更多 ⋯」，保持头图清爽沉浸 */}
              {(canEditMeta || canRescrape || canCast || canRemove || !findSource || capabilities?.plugins?.actions?.some(a => a.placement === 'detail'
                && (!a.requires_admin || capabilities.role === 'admin'))) && <div ref={moreMenuRef} className="relative">
                <GlassCapsule size="md" active={moreMenuOpen} onClick={() => setMoreMenuOpen((v) => !v)}>
                  <MoreHorizontal className="w-4 h-4" /> 更多
                </GlassCapsule>
                {moreMenuOpen ? (
                  <div ref={morePanelRef} className="absolute w-56 max-w-[calc(100vw-24px)] overflow-y-auto overscroll-contain rounded-2xl bg-[var(--bg-raised)]/95 backdrop-blur-xl border border-[var(--stroke-hi)] edge-light p-2 shadow-2xl z-50 space-y-1 text-xs">
                    {(canEditMeta || canRescrape || (canCast && !findSource && !transport.isDemoMode())) ? (
                      <>
                        <div className="px-2.5 py-1 text-[10px] text-[var(--text-faint)]">资料与投屏</div>
                        {isAdmin && !transport.isDemoMode() && defaultCorrectionSourceId > 0 ? (
                          <button
                            type="button"
                            onClick={() => {
                              setMoreMenuOpen(false);
                              setCorrectionSourceId(defaultCorrectionSourceId);
                            }}
                            className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/95 font-medium flex items-center gap-2 cursor-pointer"
                          >
                            <HelpCircle className="w-3.5 h-3.5 text-amber-300" /> 识别错了？
                          </button>
                        ) : null}
                        {canEditMeta ? (
                          <button
                            type="button"
                            onClick={() => {
                              setMoreMenuOpen(false);
                              setEditModalOpen(true);
                            }}
                            className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer"
                          >
                            <Edit3 className="w-3.5 h-3.5 text-[var(--ink)]" /> 编辑影片资料
                          </button>
                        ) : null}
                        {isAdmin && canonicalKey && !transport.isDemoMode() ? (
                          <>
                            <button
                              type="button"
                              onClick={() => {
                                setMoreMenuOpen(false);
                                navigate('/admin?tab=organizer&work=' + encodeURIComponent(canonicalKey));
                              }}
                              className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer"
                            >
                              <HardDrive className="w-3.5 h-3.5 text-[var(--ink)]" /> 整理文件
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setMoreMenuOpen(false);
                                navigate('/admin?tab=organizer&work=' + encodeURIComponent(canonicalKey) + '&export=1');
                              }}
                              className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer"
                            >
                              <Download className="w-3.5 h-3.5 text-[var(--ink)]" /> 导出元数据
                            </button>
                          </>
                        ) : null}
                        {canRescrape ? (
                          <button
                            type="button"
                            disabled={rescrapeBusy}
                            onClick={() => {
                              setMoreMenuOpen(false);
                              setRescrapeOpen(!showRescrape);
                            }}
                            className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer disabled:opacity-50"
                          >
                            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 重新刮削资料
                          </button>
                        ) : null}
                        {canEditMeta && canonicalKey && !transport.isDemoMode() ? (
                          <label className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer">
                            <Upload className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 更换自选封面
                            <input
                              type="file"
                              accept="image/*"
                              className="hidden"
                              onChange={(e) => {
                                const file = e.target.files?.[0];
                                if (!file) return;
                                setMoreMenuOpen(false);
                                const current = captureSession();
                                const reader = new FileReader();
                                reader.onload = async () => {
                                  if (!current() || openedItem.current !== metaId) return;
                                  try {
                                    await uploadCustomCover(canonicalKey, String(reader.result || ''));
                                    if (!current()) return;
                                    pushToast('已更换封面，重新刮削时会保留。', 'accent');
                                    refreshCover();
                                  } catch {
                                    if (current()) pushToast('封面上传失败，请检查图片和连接。', 'danger');
                                  }
                                };
                                reader.readAsDataURL(file);
                              }}
                            />
                          </label>
                        ) : null}
                        {canEditMeta && detail.poster_is_custom && canonicalKey ? (
                          <button
                            type="button"
                            onClick={async () => {
                              setMoreMenuOpen(false);
                              const current = captureSession();
                              try {
                                await clearCustomCover(canonicalKey);
                                if (!current()) return;
                                pushToast('已清除自选封面', 'info');
                                refreshCover();
                              } catch {
                                if (current()) pushToast('没有清除封面，请检查连接后重试。', 'danger');
                              }
                            }}
                            className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/80 flex items-center gap-2 cursor-pointer"
                          >
                            <RotateCcw className="w-3.5 h-3.5" /> 清除自选封面
                          </button>
                        ) : null}
                        {canCast && !findSource && !transport.isDemoMode() ? (
                          <button
                            type="button"
                            disabled={castLoading}
                            onClick={() => {
                              setMoreMenuOpen(false);
                              void handleCreateCastLink(false);
                            }}
                            className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer disabled:opacity-50"
                          >
                            <Cast className="w-3.5 h-3.5 text-[var(--ink)]" />
                            {castLoading ? '生成投屏直链中…' : '生成投屏直链'}
                          </button>
                        ) : null}
                        <div className="my-1 border-t border-[var(--stroke)]" />
                      </>
                    ) : null}
                    {canRemove && (
                      <button type="button"
                        className="flex w-full items-center gap-2 px-2.5 py-2.5 rounded-xl text-[var(--danger)] hover:bg-[var(--soft)] cursor-pointer"
                        onClick={() => {
                          setMoreMenuOpen(false);
                          setRemoval({ id: detail.id, revision: detail.removal_revision!, title: detail.display_title || detail.title,
                            number: detail.number, origin: describeOrigin(detail), busy: false, error: '', current: captureSession() });
                        }}>
                        <Trash2 className="w-4 h-4"/> 删除元数据
                      </button>
                    )}
                    {!findSource && <>
                    <div className="px-2.5 py-1 text-[10px] text-[var(--text-faint)] truncate">
                      外部播放器{hasSegmentedParts && preferredSourceMeta ? ` · ${preferredSourceMeta.compactLabel}` : ''}
                    </div>
                    {([
                      ['mpv', '用 mpv 播放'],
                      ['potplayer', '用 PotPlayer 播放'],
                      ['iina', '用 IINA 播放'],
                      ['vlc', '用 VLC 播放'],
                      ['infuse', '用 Infuse 播放'],
                    ] as const).map(([proto, lbl]) => (
                      <button
                        key={proto}
                        type="button"
                        onClick={() => {
                          setMoreMenuOpen(false);
                          void launchExternalPlayer(proto, absPlayUrl);
                        }}
                        className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 flex items-center justify-between cursor-pointer"
                      >
                        <span>{lbl}</span>
                        <ExternalLink className="w-3 h-3 text-[var(--text-faint)]" />
                      </button>
                    ))}
                    </>}
                    {(() => {
                      const acts = (capabilities?.plugins?.actions || []).filter(
                        (a) => a.placement === 'detail' && (!a.requires_admin || capabilities?.role === 'admin'),
                      );
                      if (acts.length === 0) return null;
                      return (
                        <>
                          <div className="my-1 border-t border-[var(--stroke)]" />
                          <div className="px-2.5 py-1 text-[10px] text-[var(--text-faint)]">扩展插件动作</div>
                          {acts.map((act) => (
                            <button
                              key={`${act.plugin_id}:${act.id}`}
                              type="button"
                              onClick={async () => {
                                setMoreMenuOpen(false);
                                try {
                                  const res = await runPluginAction(act.plugin_id, act.id, {
                                    canonical_key: canonicalKey,
                                    item_id: detail.id,
                                    number: detail.number,
                                  });
                                  pushToast(`${act.label}：${String(res.message || res.summary || '执行完成')}`, 'accent');
                                } catch (e) {
                                  pushToast(e instanceof Error ? e.message : `${act.label} 失败`, 'danger');
                                }
                              }}
                              className="w-full px-2.5 py-2 rounded-xl hover:bg-white/[0.08] text-left text-white/90 truncate cursor-pointer"
                            >
                              {act.label}
                            </button>
                          ))}
                        </>
                      );
                    })()}
                  </div>
                ) : null}
              </div>}
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-1.5 text-xs">
              {canonicalKey ? (
                <div className="inline-flex items-center">
                  <SatisfactionButton canonicalKey={canonicalKey} size="md" />
                </div>
              ) : null}
              <div
                aria-busy={isRatingSubmitting}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-full bg-black/45 border border-white/10"
              >
                <button type="button" title="查看全部评分记录" className="text-[var(--text-dim)] mr-1 hover:text-[var(--ink)] cursor-pointer" onClick={() => navigate('/mine?tab=footprint&sub=ratings')}>我的评分 ›</button>
                {[1, 2, 3, 4, 5].map((star) => (
                  <button
                    key={star}
                    type="button"
                    disabled={isRatingSubmitting}
                    aria-label={detail.my_rating === star ? `取消 ${star} 星评分` : `评分 ${star} 星`}
                    onClick={() => {
                      const currentScore = typeof detail.my_rating === 'number' ? detail.my_rating : 0;
                      const next = currentScore === star ? 0 : star;
                      void handleSetRating(next, currentScore);
                    }}
                    className="p-0.5 cursor-pointer hover:scale-125 transition-transform disabled:opacity-60 disabled:cursor-not-allowed"
                  >
                    <Star
                      className={`w-4 h-4 ${
                        star <= (detail.my_rating || 0)
                          ? 'text-[var(--gold)] fill-[var(--gold)]'
                          : 'text-white/25'
                      }`}
                    />
                  </button>
                ))}
              </div>
              {ratingFeedback ? (
                <div
                  role="alert"
                  className={[
                    'inline-flex flex-wrap items-center gap-2 px-3 py-1.5 rounded-2xl border text-xs max-w-full',
                    ratingFeedback.kind === 'conflict'
                      ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-white/95'
                      : 'bg-black/50 border-[var(--danger)] text-white/95',
                  ].join(' ')}
                >
                  <span className={ratingFeedback.kind === 'conflict' ? 'text-[var(--gold)]' : 'text-[var(--danger)]'}>
                    {ratingFeedback.message}
                  </span>
                  {ratingFeedback.kind === 'error' ? (
                    <button
                      type="button"
                      disabled={isRatingSubmitting}
                      onClick={() => void handleSetRating(ratingFeedback.targetScore, ratingFeedback.previousScore)}
                      className="px-2.5 py-0.5 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] hover:text-white whitespace-nowrap cursor-pointer disabled:opacity-50"
                    >
                      重试
                    </button>
                  ) : null}
                  <button
                    type="button"
                    aria-label="关闭评分提示"
                    onClick={() => setRatingFeedback(null)}
                    className="p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </section>

      {showRescrape && (
        <RescrapePanel key={JSON.stringify([detailAccessScope, params.get('repair'), plotReviewRequest])} detail={detail} canonicalKey={canonicalKey}
          needsScrape={needsScrape} canFieldRefresh={canFieldRefresh} onClose={() => setRescrapeOpen(false)} />
      )}

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1 p-1 rounded-2xl glass-bar edge-light-subtle edge-light max-w-full overflow-x-auto no-scrollbar [&>button]:shrink-0">
          <GlassCapsule size="sm" active={tab === 'overview'} onClick={() => setTab('overview')}>
            概览
          </GlassCapsule>
          {showChaptersTab ? (
            <GlassCapsule size="sm" active={tab === 'chapters'} onClick={() => setTab('chapters')}>
              <Sparkles className="w-3.5 h-3.5" /> 剧情章节 ({chapters?.chapters?.length ?? detail.chapter_count ?? 0})
            </GlassCapsule>
          ) : null}
          <GlassCapsule size="sm" active={tab === 'stills'} onClick={() => setTab('stills')}>
            <ImageIcon className="w-3.5 h-3.5" /> 剧照 ({detail.stills?.length || 0})
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'highlights'} onClick={() => setTab('highlights')}>
            <Star className="w-3.5 h-3.5" /> 高光 ({highlights?.items?.length || 0})
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'files'} onClick={() => setTab('files')}>
            <HardDrive className="w-3.5 h-3.5" /> {hasSegmentedParts ? '分段与文件' : '文件与版本'} ({streams.length || detail.files?.length || 0})
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'reviews'} onClick={() => setTab('reviews')}>
            <MessageSquare className="w-3.5 h-3.5" /> 评价 ({(detail.comments?.length || 0) + annotations.length})
          </GlassCapsule>
        </div>
        {itemCopyJobs.length > 0 && tab !== 'files' ? (
          <LocalCopyTabStrip jobs={itemCopyJobs} onOpenFilesTab={() => setTab('files')} />
        ) : null}
      </div>

      {/* Tab 1: 概览 */}
      {tab === 'overview' ? (
        <div className="space-y-8">
          <PersonalMemory key={detail.id} itemId={detail.id} initialOpen={params.get('memory') === '1'}
            onLists={() => openTagModal(detail)} onNotes={() => setTab('reviews')} onHighlights={() => setTab('highlights')} />
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <div className="lg:col-span-2 glass-card p-6 space-y-4">
              <SectionHeader
                title="剧情梗概"
                action={!bossMode && canTranslate ? (
                  <GlassCapsule size="sm" disabled={translation.isPending} onClick={() => translation.mutate(detail.id)}>
                    {translation.isPending
                      ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      : <Languages className="w-3.5 h-3.5 text-[var(--ink)]" />}
                    {translation.isPending ? '翻译中…' : '译为中文'}
                  </GlassCapsule>
                ) : undefined}
              />
              {bossMode ? (
                <p className="text-sm text-[var(--text-dim)] leading-7">
                  已开启隐私保护模式，剧情简介与标签已隐藏。
                </p>
              ) : (
                <>
                  {detail.plot_review && !detail.plot ? (
                    <details className="text-sm text-[var(--text-dim)]">
                      <summary className="cursor-pointer">{detail.plot_review.reason} 查看旧简介</summary>
                      <div className="mt-2 rounded-lg bg-[var(--card)] p-3">
                        <p className="text-xs text-[var(--text-dim)]">保留的旧简介原文</p>
                        <p className="mt-1 break-words whitespace-pre-wrap text-[var(--text-primary)]/90">{detail.plot_review.original}</p>
                      </div>
                      {canFieldRefresh && <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1"><button type="button" disabled={rescrapeBusy} className="text-[var(--ink)] underline underline-offset-4" onClick={() => {
                        const next = new URLSearchParams(params);
                        next.set('repair', 'plot');
                        setPlotReviewRequest(n => n + 1);
                        setParams(next);
                        setRescrapeOpen(true);
                      }}>重新核对简介 ›</button><span className="text-xs">仅打开核对，不会立即覆盖原文</span></div>}
                    </details>
                  ) : <p className="text-sm text-[var(--text-primary)]/90 leading-7 whitespace-pre-wrap">
                    {detail.plot || detail.plot_summary || '暂无剧情简介'}
                  </p>}

                  {(chapters?.tags?.length || 0) > 0 ? (
                    <div className="pt-2 space-y-2">
                      <div className="text-xs font-semibold text-[var(--ink)]">AI 剧情桥段</div>
                      <div className="flex flex-wrap gap-2">
                        {(chapters?.tags || []).map((t) => (
                          <GlassCapsule
                            key={t.id}
                            size="sm"
                            active
                            onClick={() => navigate(`/discover?tab=plot&tag=${t.id}`)}
                          >
                            # {t.name}
                          </GlassCapsule>
                        ))}
                      </div>
                    </div>
                  ) : null}

                  {detail.tags && detail.tags.length > 0 ? (
                    <div className="pt-2 flex flex-wrap gap-1.5">
                      {detail.tags.map((t) => (
                        <button
                          key={t}
                          type="button"
                          onClick={() =>
                            navigate(`/library?facetKind=tag&facetName=${encodeURIComponent(t)}`, {
                              state: { returnTo: `/item/${detail.id}`, returnLabel: `返回 ${detail.number}` },
                            })
                          }
                          className="px-2.5 py-1 rounded-full text-xs bg-white/[0.06] hover:bg-white/[0.14] text-[var(--text-dim)] hover:text-white transition-colors cursor-pointer"
                        >
                          {t}
                        </button>
                      ))}
                    </div>
                  ) : null}
                  <PersonalTags itemId={detail.id} returnLabel={`返回 ${detail.number}`} />
                </>
              )}
            </div>

            <div className="glass-card p-6 space-y-4">
              <SectionHeader title="演职员" />
              {bossMode ? (
                <p className="text-xs text-[var(--text-dim)] leading-6">
                  已开启隐私保护模式，演职员与归属信息已隐藏。
                </p>
              ) : (
                <div className="space-y-3 text-xs">
                  <div>
                    <div className="text-[var(--text-faint)] mb-2">主演</div>
                    <div className="flex flex-wrap gap-2">
                      {((detail.actor_details && detail.actor_details.length > 0)
                        ? detail.actor_details
                        : (detail.actors || []).map((name) => ({ id: 0, name, avatar: '', age: null as number | null }))
                      ).map((actor) => {
                        const avatarUrl = actor.avatar ? transport.resolveMediaUrl(actor.avatar) : '';
                        const targetUrl =
                          actor.id && actor.id > 0
                            ? `/actors/${actor.id}`
                            : `/library?facetKind=actor&facetName=${encodeURIComponent(actor.name)}`;
                        return (
                          <button
                            key={`${actor.id}-${actor.name}`}
                            data-actor-id={actor.id}
                            type="button"
                            onClick={() =>
                              navigate(targetUrl, {
                                state: { returnTo: `/item/${detail.id}`, returnLabel: `返回 ${detail.number}` },
                              })
                            }
                            className="group inline-flex items-center gap-2 pl-1.5 pr-3 py-1 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-[var(--stroke)] hover:border-[var(--ink)] transition-colors cursor-pointer"
                          >
                            {avatarUrl ? (
                              <img
                                src={avatarUrl}
                                alt={actor.name}
                                loading="lazy"
                                className="w-7 h-7 rounded-full object-cover object-top bg-black/40 border border-white/15 shrink-0"
                              />
                            ) : (
                              <span className="w-7 h-7 rounded-full bg-white/[0.1] border border-white/15 flex items-center justify-center text-[11px] font-semibold text-white/75 shrink-0">
                                {actor.name.slice(0, 1)}
                              </span>
                            )}
                            <span className="text-xs font-medium text-white group-hover:text-[var(--ink)]">
                              {actor.name}
                            </span>
                            {typeof actor.age === 'number' && actor.age > 0 ? (
                              <span
                                title="本片发行时的出演年龄"
                                className="px-1.5 py-0.5 rounded-full text-[10px] font-semibold tabular-nums bg-[rgba(var(--accent-rgb),0.18)] text-[var(--ink)]"
                              >
                                {actor.age}岁
                              </span>
                            ) : null}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                  {typeof itemFacets?.prefix === 'string' && itemFacets.prefix ? (
                    <div className="flex justify-between py-2 border-t border-[var(--stroke)]">
                      <span className="text-[var(--text-faint)]">番号前缀</span>
                      <button
                        type="button"
                        onClick={() =>
                          navigate(`/library?prefix=${encodeURIComponent(String(itemFacets.prefix))}`, {
                            state: { returnTo: `/item/${detail.id}`, returnLabel: `返回 ${detail.number}` },
                          })
                        }
                        className="text-[var(--ink)] hover:underline cursor-pointer font-mono"
                      >
                        {String(itemFacets.prefix)}
                      </button>
                    </div>
                  ) : null}
                  {detail.series ? (
                    <div className="flex justify-between py-2 border-t border-[var(--stroke)]">
                      <span className="text-[var(--text-faint)]">系列</span>
                      <button
                        type="button"
                        onClick={() =>
                          navigate(`/library?facetKind=series&facetName=${encodeURIComponent(detail.series || '')}`, {
                            state: { returnTo: `/item/${detail.id}`, returnLabel: `返回 ${detail.number}` },
                          })
                        }
                        className="text-[var(--ink)] hover:underline cursor-pointer"
                      >
                        {detail.series}
                      </button>
                    </div>
                  ) : null}
                  {detail.studio ? (
                    <div className="flex justify-between py-2 border-t border-[var(--stroke)]">
                      <span className="text-[var(--text-faint)]">制作商</span>
                      <button
                        type="button"
                        onClick={() =>
                          navigate(`/library?facetKind=studio&facetName=${encodeURIComponent(detail.studio || '')}`, {
                            state: { returnTo: `/item/${detail.id}`, returnLabel: `返回 ${detail.number}` },
                          })
                        }
                        className="text-white hover:text-[var(--ink)] cursor-pointer"
                      >
                        {detail.studio}
                      </button>
                    </div>
                  ) : null}
                  {detail.publisher && detail.publisher !== detail.studio ? (
                    <div className="flex justify-between py-2 border-t border-[var(--stroke)]">
                      <span className="text-[var(--text-faint)]">发行商</span>
                      <span className="text-white/90">{detail.publisher}</span>
                    </div>
                  ) : null}
                  {detail.director ? (
                    <div className="flex justify-between py-2 border-t border-[var(--stroke)]">
                      <span className="text-[var(--text-faint)]">导演</span>
                      <button
                        type="button"
                        onClick={() =>
                          navigate(`/library?facetKind=director&facetName=${encodeURIComponent(detail.director || '')}`, {
                            state: { returnTo: `/item/${detail.id}`, returnLabel: `返回 ${detail.number}` },
                          })
                        }
                        className="text-white hover:text-[var(--ink)] cursor-pointer"
                      >
                        {detail.director}
                      </button>
                    </div>
                  ) : null}
                </div>
              )}
            </div>
          </div>

          {/* 同番号前缀 / 同系列 / 同片商 / 同导演 关联入口块（仅展示库内 >= 2 部的有效合集，消除单条重复） */}
          {(() => {
            if (!itemFacets || bossMode) return null;
            const entries: Array<{
              key: string;
              label: string;
              blk: { name: string; count?: number; posters?: string[] };
              url: string;
            }> = [];
            const prefixBlk = itemFacets.prefix_block as { name?: string; count?: number; posters?: string[] } | undefined;
            if (prefixBlk?.name && Number(prefixBlk.count || 0) >= 2) {
              entries.push({
                key: 'prefix',
                label: '同番号前缀作品',
                blk: { name: prefixBlk.name, count: prefixBlk.count, posters: prefixBlk.posters },
                url: `/library?prefix=${encodeURIComponent(prefixBlk.name)}`,
              });
            }
            for (const [fk, label, raw] of [
              ['series', '同系列合集', itemFacets.series],
              ['studio', '同片商作品', itemFacets.studio],
              ['director', '同导演作品', itemFacets.director],
            ] as const) {
              const blk = raw as { name?: string; count?: number; posters?: string[] } | undefined;
              if (blk?.name && Number(blk.count || 0) >= 2) {
                entries.push({
                  key: fk,
                  label,
                  blk: { name: blk.name, count: blk.count, posters: blk.posters },
                  url: `/library?facetKind=${fk}&facetName=${encodeURIComponent(blk.name)}`,
                });
              }
            }
            if (entries.length === 0) return null;
            return (
              <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                {entries.map((ent) => (
                  <button
                    key={ent.key}
                    type="button"
                    onClick={() =>
                      navigate(ent.url, {
                        state: { returnTo: `/item/${detail.id}`, returnLabel: `返回 ${detail.number}` },
                      })
                    }
                    className="glass-card p-4 text-left flex items-center justify-between gap-3 hover:border-[var(--ink)] cursor-pointer transition-colors"
                  >
                    <div className="min-w-0">
                      <div className="text-[11px] text-[var(--text-faint)]">{ent.label}</div>
                      <div className="text-sm font-bold text-white truncate mt-0.5">{ent.blk.name}</div>
                      <div className="text-[11px] text-[var(--ink)] tabular-nums mt-0.5">
                        库内 {ent.blk.count ?? 0} 部 →
                      </div>
                    </div>
                    {Array.isArray(ent.blk.posters) && ent.blk.posters.length > 0 ? (
                      <div className="flex -space-x-2 shrink-0">
                        {ent.blk.posters.slice(0, 3).map((p, i) => (
                          <img
                            key={`${p}-${i}`}
                            src={transport.resolveMediaUrl(p)}
                            alt=""
                            className="w-8 h-11 rounded object-cover border border-black/70"
                          />
                        ))}
                      </div>
                    ) : null}
                  </button>
                ))}
              </section>
            );
          })()}

          {/* 预告片入口严格随 capabilities.trailersEnabled 默认隐藏 */}
          {!bossMode && capabilities?.trailersEnabled && detail.trailers && detail.trailers.length > 0 ? (
            <section className="glass-card p-5 space-y-3">
              <SectionHeader title="预告片" />
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {detail.trailers.map((tUrl, idx) => (
                  <video
                    key={tUrl}
                    src={transport.resolveMediaUrl(tUrl)}
                    controls
                    preload="metadata"
                    className="w-full aspect-video rounded-xl bg-black border border-[var(--stroke)]"
                    title={`预告片 #${idx + 1}`}
                  />
                ))}
              </div>
            </section>
          ) : null}

          {!bossMode && siblings.length > 0 ? (
            <section>
              <SectionHeader
                title={detail.series ? `同系列作品 · ${detail.series}` : '同系列作品'}
                badge={`${siblings.length} 部`}
              />
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
                {siblings.slice(0, 6).map((s, idx) => (
                  <PosterCard key={String(s.id || s.canonical_key || idx)} item={s as unknown as typeof detail} />
                ))}
              </div>
            </section>
          ) : null}

          {!bossMode && similar.length > 0 ? (
            <section>
              <SectionHeader title="相似影片推荐" />
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
                {similar.slice(0, 6).map((s) => (
                  <PosterCard key={s.id} item={s} list={similar} />
                ))}
              </div>
            </section>
          ) : null}
        </div>
      ) : null}

      {/* Tab 2: AI 剧情章节（1:1 对齐鸿蒙：不做防剧透折叠，完整展示剧情时间线） */}
      {tab === 'chapters' ? (
        <div className="space-y-4">
          {(hasExistingChapters || canPlotSplit) ? (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <PrimaryCta
                  size="sm"
                  onClick={() => navigate(`/play/${detail.id}?plotOnly=1`)}
                  disabled={!chapters?.chapters?.length}
                >
                  <Sparkles className="w-3.5 h-3.5" /> 「只看剧情」自动跳播
                </PrimaryCta>
              </div>
              {canPlotSplit ? (
                <GlassCapsule
                  size="sm"
                  onClick={() => void handleAnalyze()}
                  disabled={analyzing}
                >
                  <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" />
                  {analyzing ? '拆解中…' : chapters?.chapters?.length ? '重新拆解章节' : '立即 AI 拆解章节'}
                </GlassCapsule>
              ) : null}
            </div>
          ) : null}

          {!chapters || chapters.chapters.length === 0 ? (
            canPlotSplit ? (
              <EmptyGlassState
                icon={<Sparkles className="w-6 h-6" />}
                title="尚未生成剧情章节"
                desc={chapters?.error || '点击右上角「立即 AI 拆解章节」，系统将基于中文字幕自动切分剧情与高潮节点'}
              />
            ) : (
              <EmptyGlassState
                icon={<Sparkles className="w-6 h-6" />}
                title="暂无剧情章节"
                desc={
                  expCap.can_configure
                    ? '当前未启用 AI 剧情拆解，配置 AI 模型后可基于中文字幕自动切分剧情与高潮节点'
                    : '当前影片暂无剧情章节'
                }
                action={
                  expCap.can_configure ? (
                    <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=ai')}>
                      前往 AI 设置
                    </GlassCapsule>
                  ) : undefined
                }
              />
            )
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {chapters.chapters.map((ch) => {
                const chEndMs = typeof ch.end_ms === 'number' ? ch.end_ms : -1;
                const isActiveUi =
                  chapterBookmarkUi !== null &&
                  chapterBookmarkUi.idx === ch.idx &&
                  chapterBookmarkUi.startMs === ch.start_ms &&
                  chapterBookmarkUi.endMs === chEndMs;
                const isCheckingThis = isActiveUi && chapterBookmarkUi.mode === 'checking';
                const isPickerOpen = isActiveUi && chapterBookmarkUi.mode === 'pick';
                const isNoticeOpen = isActiveUi && chapterBookmarkUi.mode === 'notice';
                const isBusyAny = bookmarkSave.saving || chapterBookmarkUi?.mode === 'checking';
                const rangeText =
                  chEndMs > ch.start_ms
                    ? `${formatMs(ch.start_ms)} – ${formatMs(chEndMs)}`
                    : formatMs(ch.start_ms);
                return (
                  <div
                    key={ch.idx}
                    onClick={() => void jumpChapter(detail.id, ch.start_ms)}
                    className="glass-card p-3.5 sm:p-4 flex flex-col gap-3 cursor-pointer group touch-manipulation"
                  >
                    <div className="flex flex-col sm:flex-row gap-3 sm:gap-4 min-w-0">
                      <div className="relative w-full sm:w-36 aspect-video rounded-xl overflow-hidden bg-black/50 border border-[var(--stroke)] shrink-0">
                        {!bossMode && ch.thumb && !brokenChapterThumbs[ch.idx] ? (
                          <img
                            src={transport.resolveMediaUrl(ch.thumb)}
                            alt={ch.title}
                            onError={() =>
                              setBrokenChapterThumbs((prev) =>
                                prev[ch.idx] ? prev : { ...prev, [ch.idx]: true },
                              )
                            }
                            className="w-full h-full object-cover"
                          />
                        ) : (
                          <div
                            className="w-full h-full flex items-center justify-center bg-[var(--bg-raised)]/80 text-white/40"
                            style={{
                              backgroundImage:
                                'radial-gradient(ellipse at 50% 35%, rgba(var(--ink-rgb), 0.32), transparent 72%)',
                            }}
                          >
                            <Film className="w-6 h-6" strokeWidth={1.5} />
                          </div>
                        )}
                        <span className="absolute bottom-2 left-2 px-2 py-0.5 rounded-md bg-black/75 text-[11px] font-bold text-white inline-flex items-center gap-1 tabular-nums">
                          <Play className="w-2.5 h-2.5 fill-current" />
                          {formatMs(ch.start_ms)}
                        </span>
                      </div>
                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 min-w-0">
                          <span
                            className={[
                              'px-1.5 py-0.5 rounded text-[10px] font-semibold shrink-0',
                              ch.kind === 'plot'
                                ? 'bg-[var(--soft)] text-[var(--ink)]'
                                : 'bg-[rgba(242,193,78,0.16)] text-[var(--gold)]',
                            ].join(' ')}
                          >
                            {ch.kind === 'plot' ? '剧情幕' : '高潮幕'}
                          </span>
                          <span className="text-sm font-semibold text-white sm:truncate group-hover:text-[var(--ink)] min-w-0">
                            {bossMode ? `章节 #${ch.idx + 1}` : ch.title}
                          </span>
                        </div>
                        <p className="text-xs text-[var(--text-dim)] leading-relaxed sm:line-clamp-2 break-words">
                          {bossMode ? '隐私保护模式已开启' : ch.detail}
                        </p>
                        {!bossMode && ch.quote_text ? (
                          <p className="text-xs text-[var(--gold)] line-clamp-2 sm:line-clamp-1 break-words">{ch.quote_text}</p>
                        ) : null}
                      </div>
                    </div>

                    <div
                      onClick={(e) => e.stopPropagation()}
                      className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--stroke)] cursor-default"
                    >
                      <button
                        type="button"
                        onClick={() => void jumpChapter(detail.id, ch.start_ms)}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.08] hover:bg-[var(--accent)] hover:text-[var(--on-accent)] text-[11px] font-medium text-white/90 tabular-nums transition-colors cursor-pointer touch-manipulation"
                      >
                        <Play className="w-3 h-3 fill-current" />
                        跳播 · {rangeText}
                      </button>
                      <GlassCapsule
                        type="button"
                        size="sm"
                        active={isPickerOpen}
                        disabled={isBusyAny}
                        aria-expanded={isPickerOpen}
                        aria-busy={isCheckingThis}
                        onClick={() => void handleBookmarkChapter(ch)}
                      >
                        {isCheckingThis ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Bookmark className="w-3.5 h-3.5 text-[var(--ink)]" />
                        )}
                        {isCheckingThis
                          ? chapterBookmarkUi.savingSourceId
                            ? '收藏中…'
                            : hasSegmentedParts
                              ? '确认分段…'
                              : '确认版本…'
                          : isPickerOpen
                            ? hasSegmentedParts
                              ? '收起分段选择'
                              : '收起版本选择'
                            : '收藏本章'}
                      </GlassCapsule>
                    </div>

                    {isPickerOpen ? (
                      <div
                        onClick={(e) => e.stopPropagation()}
                        role="region"
                        ref={versionRegion}
                        aria-label={hasSegmentedParts ? '选择本章对应分段或片源' : '选择本章对应版本'}
                        className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-3 space-y-2.5 cursor-default text-xs"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0 space-y-0.5">
                            <div className="font-semibold text-[var(--text-primary)]">
                              {hasSegmentedParts ? '选择要收藏的分段或片源' : '选择要收藏的影片版本'}
                            </div>
                            <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                              {hasSegmentedParts
                                ? `各分段与剪辑的时间轴可能不同，请核对 ${rangeText} 对应的分段或片源。`
                                : `各版剪辑可能不同，请核对 ${rangeText} 对应的版本。`}
                            </p>
                          </div>
                          <button
                            type="button"
                            aria-label={hasSegmentedParts ? '关闭分段选择' : '关闭版本选择'}
                            disabled={bookmarkSave.saving}
                            onClick={() => setChapterBookmarkUi(null)}
                            className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer shrink-0 disabled:opacity-50"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>

                        {streamsLoading ? (
                          <div className="flex items-center gap-2 py-2 text-[11px] text-[var(--text-dim)]">
                            <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                            <span>{hasSegmentedParts ? '正在读取可播分段…' : '正在读取可播版本…'}</span>
                          </div>
                        ) : chapterBookmarkVersions.length === 0 ? (
                          <div className="space-y-2">
                            <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                              {detail.source_count === 0
                                ? '当前影片暂无可用文件，匹配到片源后再收藏本章。'
                                : detail.is_online === false
                                  ? '当前影片文件处于离线状态，恢复在线后再收藏本章。'
                                  : hasSegmentedParts
                                    ? '暂未找到明确的可播分段，请到「分段与文件」页确认可用片源。'
                                    : '暂未找到明确的可播版本，请到「文件」页确认可用片源。'}
                            </p>
                            <div className="flex flex-wrap items-center gap-2">
                              <GlassCapsule
                                type="button"
                                size="sm"
                                onClick={() => {
                                  setChapterBookmarkUi(null);
                                  setTab('files');
                                }}
                              >
                                {detail.source_count === 0 ? '去查找片源' : hasSegmentedParts ? '查看分段与文件' : '查看文件'}
                              </GlassCapsule>
                              <GlassCapsule
                                type="button"
                                size="sm"
                                onClick={() => setChapterBookmarkUi(null)}
                              >
                                关闭
                              </GlassCapsule>
                            </div>
                          </div>
                        ) : (
                          <div className="space-y-1.5">
                            {chapterBookmarkVersions.map((ver) => {
                              const savingThis =
                                bookmarkSave.saving && chapterBookmarkUi.savingSourceId === ver.sourceId;
                              return (
                                <button
                                  key={ver.key}
                                  data-edition={ver.key}
                                  type="button"
                                  disabled={bookmarkSave.saving}
                                  onClick={() => void handlePickChapterBookmarkVersion(ch, ver.sourceId)}
                                  className="w-full text-left rounded-xl border border-[var(--stroke)] hover:border-[var(--ink)] bg-[color-mix(in_srgb,var(--card)_50%,transparent)] hover:bg-[color-mix(in_srgb,var(--text-primary)_8%,transparent)] px-3 py-2 min-h-[44px] flex flex-wrap items-center justify-between gap-2 transition-colors cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
                                >
                                  <div className="min-w-0 flex-1 space-y-0.5">
                                    <div className="text-xs font-medium text-[var(--text-primary)] break-words line-clamp-2" title={ver.label}>
                                      {ver.label}
                                    </div>
                                    <div className="text-[11px] text-[var(--text-dim)] tabular-nums flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                                      <span>时长 {ver.duration > 0 ? formatTime(ver.duration) : '未知'}</span>
                                      {ver.definition ? <span>· {ver.definition}</span> : null}
                                      {ver.copyKind ? <span>· {ver.copyKind}</span> : null}
                                      {ver.library ? <span>· {ver.library}</span> : null}
                                      {ver.size > 0 ? <span>· {formatBytes(ver.size)}</span> : null}
                                    </div>
                                  </div>
                                  <span className="shrink-0 inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ink)]">
                                    {savingThis ? (
                                      <>
                                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                        保存中…
                                      </>
                                    ) : (
                                      <>
                                        <Bookmark className="w-3.5 h-3.5" />
                                        {ver.isPart ? '收藏此段' : '收藏此版'}
                                      </>
                                    )}
                                  </span>
                                </button>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    ) : null}

                    {isNoticeOpen && chapterBookmarkUi.message ? (
                      <div
                        onClick={(e) => e.stopPropagation()}
                        role="status"
                        aria-live="polite"
                        className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 cursor-default text-xs"
                      >
                        <span className="text-[var(--text-dim)] leading-relaxed min-w-0 flex-1 break-words">
                          {chapterBookmarkUi.message}
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                          {chapterBookmarkUi.action === 'retry' ? (
                            <GlassCapsule
                              type="button"
                              size="sm"
                              disabled={isBusyAny}
                              onClick={() => void handleBookmarkChapter(ch)}
                            >
                              重试
                            </GlassCapsule>
                          ) : null}
                          {chapterBookmarkUi.action === 'refresh' ? (
                            <GlassCapsule
                              type="button"
                              size="sm"
                              onClick={() => {
                                setChapterBookmarkUi(null);
                                void refetchChapters();
                              }}
                            >
                              刷新章节
                            </GlassCapsule>
                          ) : null}
                          <button
                            type="button"
                            aria-label="关闭提示"
                            onClick={() => setChapterBookmarkUi(null)}
                            className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {tab === 'stills' ? (
        <section>
          <SectionHeader title="剧照" badge={`${detail.stills?.length || 0} 张`} subtitle="点击任意剧照放大查看（支持 ←/→ 切换，悬停可赞或找相似画面）" />
          {!detail.stills?.length && (detail.stills_pending ? (
            <EmptyGlassState
              title="剧照尚未就绪"
              action={(
                <button type="button" disabled={detailFetching} onClick={() => void detailQuery.refetch({ cancelRefetch: false })}
                  className="rounded-full px-3.5 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-50"
                  style={{ background: 'var(--soft)', color: 'var(--ink)' }}>
                  查看最新结果
                </button>
              )}
            />
          ) : <EmptyGlassState title="暂无剧照" />)}
          {(() => {
            const desiredStillCols = Math.max(1, Math.min(4, Number(cloudPrefs.still_columns || 3)));
            const stillColClass =
              desiredStillCols === 1
                ? 'columns-1'
                : desiredStillCols === 2
                  ? 'columns-2'
                  : desiredStillCols === 3
                    ? 'columns-2 sm:columns-3'
                    : 'columns-2 sm:columns-4';
            return (
              <div className={`gap-3.5 ${stillColClass}`}>
                {(detail.stills || []).map((url, idx) => {
                  const isLiked = Boolean(likedStillsMap[url]);
                  return (
                    <div
                      key={`${url}-${idx}`}
                      onClick={() => openLightbox(stillLightboxList, idx)}
                      className="relative group break-inside-avoid mb-3.5 rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[var(--ink)] cursor-zoom-in transition-colors"
                    >
                      <ReviewArtwork url={url} alt={`剧照 ${idx + 1}`} className="w-full block" />
                      <div className="absolute top-2 right-2 flex items-center gap-1.5">
                        <button
                          type="button"
                          title="按这张剧照找相似画面"
                          onClick={(e) => {
                            e.stopPropagation();
                            navigate(`/discover?view=gallery&similar=${encodeURIComponent(url)}&mid=${detail.id}`);
                          }}
                          className="px-2 py-1 rounded-full bg-black/65 backdrop-blur-md text-[10px] text-white hover:bg-black/85 cursor-pointer transition-opacity opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
                        >
                          找相似
                        </button>
                        <button
                          type="button"
                          title={isLiked ? '取消点赞剧照' : '点赞收藏剧照'}
                          aria-label={isLiked ? '取消点赞剧照' : '点赞收藏剧照'}
                          onClick={async (e) => {
                            e.stopPropagation();
                            const next = !isLiked;
                            setLikedStillsMap((prev) => ({ ...prev, [url]: next }));
                            try {
                              await toggleLikeStill(url, detail.id, next);
                              pushToast(next ? '已收藏这张剧照' : '已取消收藏剧照', 'accent');
                              void qc.invalidateQueries({ queryKey: ['item', metaId] });
                            } catch {
                              setLikedStillsMap((prev) => ({ ...prev, [url]: !next }));
                              pushToast('收藏剧照状态更新失败，请稍后重试', 'danger');
                            }
                          }}
                          className={`p-1.5 rounded-full bg-black/65 backdrop-blur-md text-white hover:bg-black/85 cursor-pointer transition-opacity ${
                            isLiked
                              ? 'opacity-100'
                              : 'opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100'
                          }`}
                        >
                          <Heart className={`w-3.5 h-3.5 ${isLiked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            );
          })()}
        </section>
      ) : null}

      {tab === 'highlights' ? (
        <div aria-live="polite">
          {highlights && (highlights.items.length > 0 || (highlights.pending ?? 0) > 0) ? (
            <section>
              <SectionHeader
                title="时间点高光截帧"
                badge={(highlights.pending ?? 0) > 0 ? `抽帧中 (${highlights.items.length}/${highlights.items.length + (highlights.pending ?? 0)})` : `${highlights.items.length} 帧`}
                subtitle="点击关键帧进入灯箱大图或直达对应秒数播放"
              />
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
                {highlights.items.map((h, i) => {
                  const highlightLabel = resolveLinkedSourceLabel(
                    h.file_id,
                    h.file_key,
                    h.file_label,
                    h.version_status,
                  );
                  return (
                  <div
                    key={`${h.file_id}-${h.ms}`}
                    onClick={() =>
                      openLightbox(
                        highlights.items.map((x) => {
                          const itemLabel = resolveLinkedSourceLabel(
                            x.file_id,
                            x.file_key,
                            x.file_label,
                            x.version_status,
                          );
                          return {
                            url: x.url,
                            title: `${detail.number} · ${formatTime(x.t)}`,
                            subtitle: [itemLabel, detail.title].filter(Boolean).join(' · '),
                            metadataId: detail.id,
                            timestampSec: x.version_status && x.version_status !== 'matched' ? undefined : x.ms / 1000,
                            momentMs: x.ms,
                            picked: x.picked,
                            revision: x.revision,
                            fileKey: x.file_key,
                          };
                        }),
                        i,
                      )
                    }
                    className="glass-card overflow-hidden cursor-pointer group"
                  >
                    <div className="relative aspect-video bg-black/40">
                      <MemoryImage
                        url={h.url}
                        alt={formatTime(h.t)}
                        className={[
                          'w-full h-full object-cover group-hover:scale-105 transition-transform',
                          h.live_clip ? 'group-hover:opacity-0 transition-opacity duration-200' : '',
                        ].join(' ')}
                      />
                      {h.live_clip ? (
                        <MemoryImage
                          url={h.live_clip}
                          alt=""
                          loading="lazy"
                          className="absolute inset-0 w-full h-full object-cover opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none"
                        />
                      ) : null}
                      {h.picked ? (
                        <div className="absolute top-1.5 left-1.5 flex items-center gap-1 z-10 max-w-[calc(100%-0.75rem)]">
                          <span className="px-1.5 py-0.5 rounded bg-[var(--accent)]/85 text-[10px] font-semibold text-[var(--on-accent)] truncate">
                            我选的{highlightLabel ? ` · ${highlightLabel}` : ''}
                          </span>
                          {h.live_clip ? (
                            <span className="px-1.5 py-0.5 rounded bg-black/65 border border-white/15 text-[9px] font-semibold text-white/90">
                              LIVE
                            </span>
                          ) : null}
                          <button
                            type="button"
                            title="删除自截帧"
                            onClick={async (e) => {
                              e.stopPropagation();
                              try {
                                await deleteHighlightSnap(detail.id, h.ms, h.file_id);
                                void qc.invalidateQueries({ queryKey: ['highlight-picks'] });
                                void qc.invalidateQueries({ queryKey: ['personal-memory'] });
                                void qc.invalidateQueries({ queryKey: ['private-picture'] });
                                pushToast('已删除自截高光帧', 'info');
                                await refetchHighlights();
                              } catch {
                                pushToast('删除截帧失败', 'danger');
                              }
                            }}
                            className="p-0.5 rounded bg-black/70 text-white/80 hover:text-rose-300 cursor-pointer shrink-0"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                      ) : hasSegmentedParts && highlightLabel ? (
                        <span className="absolute top-1.5 left-1.5 z-10 px-1.5 py-0.5 rounded bg-black/70 border border-white/15 text-[10px] font-medium text-white/90 max-w-[75%] truncate">
                          {highlightLabel}
                        </span>
                      ) : null}
                      <span className="absolute bottom-1.5 right-1.5 z-10 px-1.5 py-0.5 rounded bg-black/75 text-[10px] font-bold text-[var(--ink)] tabular-nums">
                        {formatTime(h.t)}
                      </span>
                    </div>
                  </div>
                  );
                })}
              </div>
            </section>
          ) : loadingHighlights ? (
            <p className="text-sm text-[var(--text-dim)]">正在加载高光…</p>
          ) : highlightsFailed ? (
            <EmptyGlassState title="高光加载失败" action={<GlassCapsule onClick={() => void refetchHighlights()}>重试</GlassCapsule>} />
          ) : (
            <EmptyGlassState title="暂无高光" desc="播放时截取精彩画面，就能在这里回看。" />
          )}
        </div>
      ) : null}

      {tab === 'files' ? (
        <div className="glass-card p-5 space-y-4">
          <div id="item-files" />
          <SectionHeader
            title={
              findSource && playableStreams.length === 0
                ? '查找片源'
                : hasSegmentedParts
                  ? '分段与片源'
                  : '文件与版本'
            }
            badge={
              !findSource && !hasSegmentedParts && playableStreams.length > onlineVersionCount
                ? `${onlineVersionCount} 可播 · ${playableStreams.length - onlineVersionCount} 离线`
                : `${findSource || hasSegmentedParts ? playableStreams.length : onlineVersionCount} ${hasSegmentedParts ? '份' : '个'}`
            }
            subtitle={filesSectionSubtitle}
            action={
              canManageLocalCopies && !transport.isDemoMode() ? (
                <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=copies')}>
                  <HardDrive className="w-3 h-3 text-[var(--ink)]" /> 本地保存管理 →
                </GlassCapsule>
              ) : undefined
            }
          />
          {canManageLocalCopies && copyTargets.length === 0 && needsCopyTarget ? (
            <div className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="text-[var(--text-dim)] leading-relaxed">
                请先在「管理片源」选一个可写的本地文件夹，开启「接收手动保存的副本」。
              </span>
              <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=sources')}>
                前往管理片源
              </GlassCapsule>
            </div>
          ) : null}
          {momentMs !== null && momentSec !== null ? (
            <div className="p-3.5 rounded-2xl bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.4)] flex flex-wrap items-center justify-between gap-2.5 text-xs">
              <div className="space-y-0.5 min-w-0 flex-1">
                <div className="font-semibold text-white">
                  {hasSegmentedParts ? '该片段原分段或版本未确定' : '该片段原版本未确定'} · 目标时间{' '}
                  <span className="text-[var(--ink)] tabular-nums">{formatMs(momentMs)}</span>
                </div>
                <div className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                  {hasSegmentedParts
                    ? '选对应分段或片源从这个时间播放。不同分段与剪辑的画面和时间轴可能有差异。'
                    : '选一份从这个时间播放。不同剪辑的画面可能有差异。'}
                </div>
              </div>
              <GlassCapsule
                size="sm"
                onClick={() => {
                  const next = new URLSearchParams(params);
                  next.delete('moment_ms');
                  setParams(next, { replace: true });
                }}
              >
                <X className="w-3 h-3" /> 取消定位
              </GlassCapsule>
            </div>
          ) : null}
          {!streams.length && !detail.files?.length && <p className="text-xs text-[var(--text-dim)]">目前只有资料。匹配到文件后可直接在这里播放。</p>}
          <div className="space-y-2.5">
            {playableStreams.map((st) => {
              const needExt = mayNeedExternalPlayer(st.name);
              const sourceId = resolveStrictSourceId(st.file_id, st.key);
              const sourceMeta = getSourceDisplayMeta(sourceId, st.key);
              const { label, copyPath } = filmSourceDisplay(
                sourceMeta.source,
                sourceMeta.file,
                authUser?.role === 'admin',
              );
              const showSourceBadge =
                hasSegmentedParts || (playableStreams.length > 1 && sourceMeta.stableVersionNumber !== null);
              const streamAbs = resolveSignedExternalUrl(st);
              const verHist = hasMultipleVersions ? resumeVersionMap.get(st.key) : undefined;
              const verPosSec = verHist ? Math.max(0, Math.floor(verHist.position || 0)) : 0;
              const canContinueVer = Boolean(verHist && !verHist.finished && verPosSec > 0);
              const playFromStartUrl =
                canContinueVer || (hasMultipleVersions && (resumeVersionMap.size > 0 || canResume))
                  ? `/play/${detail.id}?t=0&key=${encodeURIComponent(st.key)}`
                  : `/play/${detail.id}?key=${encodeURIComponent(st.key)}`;
              const copySrc = sourceMeta.copySrc;
              const copySourceId = sourceId ?? st.file_id;
              const sourceJob = pickJobForSource(itemCopyJobs, copySourceId);
              const allowedTargets = getAllowedCopyTargets(copySrc, copyTargets);
              const hasActiveCopy = Boolean(sourceJob && isActiveLocalCopyState(sourceJob.state));
              const canSaveToLocal = Boolean(
                canManageLocalCopies && canStartLocalCopy(copySrc) && allowedTargets.length > 0 && !hasActiveCopy,
              );
              const isCopyConfirmOpen = copyConfirmSourceId === copySourceId && canSaveToLocal;
              const canRemoveVersion = Boolean(isAdmin && !transport.isDemoMode() && copySourceId > 0);
              const isDeleteConfirmOpen = canRemoveVersion && deleteConfirmSourceId === copySourceId;
              const isSourceOffline = isOfflineVersion(st);
              const versionShortLabel = sourceMeta.displayTitle || label || `版本 #${copySourceId}`;
              const copyConfirmFallbackLabel =
                hasSegmentedParts && label && label !== sourceMeta.displayTitle && label !== '已授权在线片源'
                  ? `${sourceMeta.displayTitle} · ${label}`
                  : hasSegmentedParts
                    ? sourceMeta.displayTitle
                    : label;
              const libraryName = sourceMeta.fact?.library || st.library || '';
              const baseFilename = copySrc?.filename || label.split(/[\\/]/).pop() || label;
              const cardHeadline = bossMode
                ? [sourceMeta.definition, sourceMeta.fact?.format].filter(Boolean).join(' · ') || '媒体文件'
                : [
                    libraryName,
                    sourceMeta.definition,
                    sourceMeta.fact?.format,
                  ].filter(Boolean).join(' · ') || baseFilename;
              const isMenuOpen = openVersionMenuId === copySourceId;
              const showEvidence = Boolean(openEvidenceIds[copySourceId]);
              const showJobCard = Boolean(
                sourceJob &&
                !(isCopyConfirmOpen && sourceJob.state === 'cancelled') &&
                !(sourceJob.state === 'cancelled' && dismissedCopyJobs[sourceJob.job_id]),
              );
              return (
                <div
                  key={st.key}
                  ref={arrivalId > 0 && arrivalId === copySourceId ? arrivalNode : undefined}
                  className={`p-4 rounded-2xl bg-white/[0.035] border border-[var(--stroke)] space-y-2.5 ${
                    arrivalId > 0 && arrivalId === copySourceId ? 'ring-1 ring-[var(--ink)]' : ''
                  }`}
                >
                  {arrivalId > 0 && arrivalId === copySourceId ? (
                    <span className="text-xs font-semibold text-[var(--ink)]">
                      {params.get('via') === 'wish' ? '符合想看条件的版本' : params.get('via') === 'review' ? '正在核对的文件' : fromTransfer
                        ? (sourceMeta.isPart ? `本次下载的分段（${sourceMeta.displayTitle}）` : '下载中心选中的版本')
                        : sourceMeta.isPart ? `个人动态提到的分段（${sourceMeta.displayTitle}）` : '个人动态提到的版本'}
                    </span>
                  ) : null}

                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2 min-w-0">
                        {showSourceBadge ? (
                          <span
                            className={[
                              'px-2 py-0.5 rounded-full text-[10px] font-semibold shrink-0 border',
                              sourceMeta.isPart
                                ? 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.4)]'
                                : 'bg-white/10 text-white/85 border-[var(--stroke)]',
                            ].join(' ')}
                          >
                            {sourceMeta.displayTitle}
                          </span>
                        ) : null}
                        <span className="text-[13px] font-semibold text-white truncate" title={cardHeadline}>
                          {cardHeadline}
                        </span>
                        {copySrc ? <LocalCopySourceLine source={copySrc} /> : null}
                        {sourceMeta.duration > 0 ? (
                          <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                            {formatTime(sourceMeta.duration)}
                          </span>
                        ) : null}
                        {sourceMeta.size > 0 ? (
                          <span className="text-[11px] text-[var(--ink)] font-medium tabular-nums">
                            {formatFileBytes(sourceMeta.size)}
                          </span>
                        ) : null}
                        {sourceMeta.file?.has_external_subtitle ? (
                          <span className="text-[11px] text-emerald-400">· 外挂字幕</span>
                        ) : st.has_subtitle ? (
                          <span className="text-[11px] text-emerald-400">· 中字</span>
                        ) : null}
                        {verHist?.finished ? (
                          <span className="text-[11px] text-[var(--ink)]">· 已看完</span>
                        ) : null}
                        {sourceMeta.fact && !sourceMeta.fact.online ? (
                          <span className="text-[11px] text-[var(--gold)]">
                            · {sourceMeta.fact.missing ? '原位置找不到' : '离线'}
                          </span>
                        ) : null}
                        {needExt ? (
                          <span className="text-[11px] text-[var(--gold)]">· 建议外部播放器</span>
                        ) : null}
                      </div>

                      <div className="flex items-center gap-1.5 min-w-0 text-[11px] text-[var(--text-faint)]">
                        <span className="truncate font-mono" title={bossMode ? '文件路径已隐藏' : (copyPath || label)}>
                          {bossMode ? '文件路径已隐藏' : (copyPath || label)}
                        </span>
                        {!bossMode && copyPath ? (
                          <button
                            type="button"
                            title="复制路径"
                            onClick={async () => {
                              const ok = await copyToClipboard(copyPath);
                              pushToast(ok ? '路径已复制' : '请手动复制路径', ok ? 'accent' : 'info');
                            }}
                            className="p-0.5 text-[var(--text-faint)] hover:text-white cursor-pointer shrink-0"
                          >
                            <Copy className="w-3 h-3" />
                          </button>
                        ) : null}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                      {!isSourceOffline && momentMs !== null && momentSec !== null ? (
                        <PrimaryCta
                          size="sm"
                          onClick={() => {
                            navigate(`/play/${detail.id}?t=${momentSec}&key=${encodeURIComponent(st.key)}`);
                          }}
                        >
                          <Play className="w-3 h-3 fill-current" /> 从 {formatMs(momentMs)} {sourceMeta.isPart ? '播此段' : '播此版'}
                        </PrimaryCta>
                      ) : null}
                      {!isSourceOffline ? (
                        canContinueVer ? (
                          <GlassCapsule
                            size="sm"
                            active
                            onClick={() => {
                              navigate(`/play/${detail.id}?t=${verPosSec}&key=${encodeURIComponent(st.key)}`);
                            }}
                          >
                            <Play className="w-3 h-3 fill-current" /> 继续 {formatTime(verPosSec)}
                          </GlassCapsule>
                        ) : (
                          <GlassCapsule
                            size="sm"
                            edgeLight
                            onClick={() => {
                              void saveStreamChoice(detail.id, st.key);
                              navigate(playFromStartUrl);
                            }}
                          >
                            <Play className="w-3 h-3 fill-current text-[var(--ink)]" /> {sourceMeta.isPart ? '播放此段' : '播放此版'}
                          </GlassCapsule>
                        )
                      ) : null}
                      {canSaveToLocal ? (
                        <GlassCapsule
                          size="sm"
                          active={isCopyConfirmOpen}
                          onClick={() => {
                            setCopySubmitError('');
                            setDeleteConfirmSourceId(null);
                            setOpenVersionMenuId(null);
                            setCopyConfirmSourceId((cur) => (cur === copySourceId ? null : copySourceId));
                          }}
                        >
                          <HardDrive className="w-3 h-3 text-[var(--ink)]" />
                          存到本地
                        </GlassCapsule>
                      ) : null}

                      <div className="relative" onClick={(e) => e.stopPropagation()}>
                        <GlassCapsule
                          size="sm"
                          active={isMenuOpen}
                          aria-label="更多版本操作"
                          onClick={() => setOpenVersionMenuId((cur) => (cur === copySourceId ? null : copySourceId))}
                        >
                          <MoreHorizontal className="w-3.5 h-3.5" />
                        </GlassCapsule>
                        {isMenuOpen ? (
                          <div className="absolute right-0 mt-1.5 w-44 rounded-xl bg-[var(--bg-raised)]/95 backdrop-blur-xl border border-[var(--stroke-hi)] p-1.5 shadow-2xl z-40 space-y-0.5 text-xs">
                            {!isSourceOffline && canContinueVer ? (
                              <button
                                type="button"
                                onClick={() => {
                                  setOpenVersionMenuId(null);
                                  void saveStreamChoice(detail.id, st.key);
                                  navigate(playFromStartUrl);
                                }}
                                className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer"
                              >
                                <Play className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 从头播放
                              </button>
                            ) : null}
                            {!isSourceOffline ? (
                              <a
                                href={buildExternalPlayerUri('mpv', streamAbs)}
                                onClick={() => setOpenVersionMenuId(null)}
                                className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2"
                              >
                                <ExternalLink className="w-3.5 h-3.5 text-[var(--text-dim)]" /> mpv 外部播放
                              </a>
                            ) : null}
                            {copyPath ? (
                              <button
                                type="button"
                                onClick={async () => {
                                  setOpenVersionMenuId(null);
                                  const ok = await copyToClipboard(copyPath);
                                  pushToast(ok ? '路径已复制' : '请手动复制路径', ok ? 'accent' : 'info');
                                }}
                                className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer"
                              >
                                <Copy className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 复制完整路径
                              </button>
                            ) : null}
                            {sourceMeta.fact ? (
                              <button
                                type="button"
                                onClick={() => {
                                  setOpenVersionMenuId(null);
                                  setOpenEvidenceIds((prev) => ({ ...prev, [copySourceId]: !prev[copySourceId] }));
                                }}
                                className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer"
                              >
                                <Info className="w-3.5 h-3.5 text-[var(--text-dim)]" /> {showEvidence ? '收起文件参数' : '查看文件参数'}
                              </button>
                            ) : null}
                            {canRemoveVersion ? (
                              <>
                                <div className="my-1 border-t border-white/[0.07]" />
                                <button
                                  type="button"
                                  onClick={() => {
                                    setOpenVersionMenuId(null);
                                    setCopyConfirmSourceId(null);
                                    setDeleteConfirmSourceId(null);
                                    setCorrectionSourceId(copySourceId);
                                  }}
                                  className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/[0.08] text-left text-white/90 flex items-center gap-2 cursor-pointer"
                                >
                                  <HelpCircle className="w-3.5 h-3.5 text-amber-300" /> 识别错了？
                                </button>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setOpenVersionMenuId(null);
                                    setCopyConfirmSourceId(null);
                                    setDeleteSourceNotice(null);
                                    setDeleteConfirmSourceId((cur) => (cur === copySourceId ? null : copySourceId));
                                  }}
                                  className="w-full px-2.5 py-1.5 rounded-lg hover:bg-rose-500/15 text-left text-rose-300 flex items-center gap-2 cursor-pointer"
                                >
                                  <Trash2 className="w-3.5 h-3.5" /> 删除此版
                                </button>
                              </>
                            ) : null}
                          </div>
                        ) : null}
                      </div>
                    </div>
                  </div>

                  {showEvidence && sourceMeta.fact ? <FileEvidence fact={sourceMeta.fact} /> : null}
                  {copySrc?.kind === 'local' && copySrc.available ? (
                    <LocalPreview itemId={detail.id} sourceId={copySourceId} />
                  ) : null}
                  {isDeleteConfirmOpen ? (
                    <div className="rounded-xl border border-rose-500/30 bg-rose-950/20 p-3 space-y-2.5 text-xs">
                      <div className="space-y-1">
                        <div className="font-semibold text-white">
                          确认删除「{versionShortLabel}」？
                        </div>
                        <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                          仅移除这个文件版本，不会删除影片档案、评分、收藏、外挂字幕或观影记录。
                          {isSourceOffline
                            ? ' 该版本当前已离线，可直接清理这条失效记录。'
                            : ' 若选择「移入回收站」，原文件会安全移至同盘回收站，随时可还原；若选「仅移除片库记录」，不会改动磁盘文件（若文件仍在扫描目录内，下次全库扫描可能会重新收录）。'}
                        </p>
                      </div>
                      {deleteSourceNotice && deleteSourceNotice.sourceId === copySourceId ? (
                        <div className="rounded-lg border border-amber-400/35 bg-amber-500/10 p-2.5 space-y-1.5 text-[11px] text-amber-100">
                          <div className="font-medium leading-relaxed">{deleteSourceNotice.reason}</div>
                          {deleteSourceNotice.hint ? (
                            <div className="text-amber-200/80 leading-relaxed">{deleteSourceNotice.hint}</div>
                          ) : null}
                          {deleteSourceNotice.readOnlyBlocked ? (
                            <div className="flex flex-wrap items-center gap-2 pt-1">
                              <button
                                type="button"
                                disabled={deletingSourceId !== null}
                                onClick={() => void handleRemoveItemSource(copySourceId, 'record_only', versionShortLabel)}
                                className="px-2.5 py-1 rounded-full bg-white/15 hover:bg-white/25 text-white font-medium cursor-pointer disabled:opacity-50"
                              >
                                改为仅移除片库记录
                              </button>
                              {copyPath ? (
                                <button
                                  type="button"
                                  onClick={async () => {
                                    const ok = await copyToClipboard(copyPath);
                                    pushToast(ok ? '已复制原文件路径' : '请手动复制上方路径', ok ? 'accent' : 'info');
                                  }}
                                  className="px-2.5 py-1 rounded-full border border-white/20 hover:bg-white/10 text-white/90 cursor-pointer"
                                >
                                  复制文件路径
                                </button>
                              ) : null}
                            </div>
                          ) : null}
                        </div>
                      ) : null}
                      <div className="flex flex-wrap items-center gap-2">
                        {!isSourceOffline ? (
                          <button
                            type="button"
                            disabled={deletingSourceId !== null}
                            onClick={() => void handleRemoveItemSource(copySourceId, 'recycle_file', versionShortLabel)}
                            className="px-3 py-1.5 rounded-full bg-rose-500/85 hover:bg-rose-500 text-white font-medium cursor-pointer disabled:opacity-50 inline-flex items-center gap-1.5"
                          >
                            <Trash2 className="w-3 h-3" />
                            {deletingSourceId === copySourceId ? '处理中…' : '移入回收站并移除'}
                          </button>
                        ) : null}
                        <GlassCapsule
                          size="sm"
                          disabled={deletingSourceId !== null}
                          onClick={() => void handleRemoveItemSource(copySourceId, 'record_only', versionShortLabel)}
                        >
                          {deletingSourceId === copySourceId
                            ? '处理中…'
                            : isSourceOffline
                              ? '移除这条离线记录'
                              : '仅移除片库记录'}
                        </GlassCapsule>
                        <button
                          type="button"
                          disabled={deletingSourceId !== null}
                          onClick={() => {
                            setDeleteConfirmSourceId(null);
                            setDeleteSourceNotice(null);
                          }}
                          className="px-2.5 py-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
                        >
                          取消
                        </button>
                      </div>
                    </div>
                  ) : null}
                  {isCopyConfirmOpen && copySrc ? (
                    <LocalCopyConfirmPanel
                      source={copySrc}
                      fallbackLabel={copyConfirmFallbackLabel}
                      fallbackSize={st.size}
                      targets={allowedTargets}
                      submitting={copySubmittingSourceId === copySourceId}
                      errorText={copySubmitError}
                      onConfirm={(targetKey, choice) => void handleConfirmLocalCopy(copySrc, targetKey, choice)}
                      onCancel={() => {
                        setCopyConfirmSourceId(null);
                        setCopySubmitError('');
                      }}
                    />
                  ) : null}
                  {showJobCard && sourceJob ? (
                    <LocalCopyJobCard
                      job={sourceJob}
                      compact
                      canManage={canManageLocalCopies}
                      pausingAction={Boolean(pausingCopyJobs[sourceJob.job_id])}
                      retrying={Boolean(retryingCopyJobs[sourceJob.job_id])}
                      discarding={Boolean(discardingCopyJobs[sourceJob.job_id])}
                      onPause={(j) => void handlePauseLocalCopy(j)}
                      onRetry={(j) => void handleRetryLocalCopy(j)}
                      onDiscard={(j) => handleDiscardLocalCopy(j)}
                      onDismiss={() => setDismissedCopyJobs((prev) => ({ ...prev, [sourceJob.job_id]: true }))}
                      onPlayReady={(j) => {
                        if (j.local_source_id == null) return;
                        const readyStream = playableStreams.find((s) => s.file_id === j.local_source_id);
                        const readyKey = readyStream?.key ?? `f${j.local_source_id}`;
                        navigate(`/play/${detail.id}?key=${encodeURIComponent(readyKey)}`);
                      }}
                    />
                  ) : null}
                </div>
              );
            })}
          </div>
          <div className="pt-2 space-y-3 border-t border-white/[0.06]">
            <WorkIntent
              placement="files"
              itemId={detail.id}
              onOpenVersion={(sourceId) => {
                const next = new URLSearchParams(params);
                next.set('tab', 'files');
                next.set('via', 'wish');
                next.set('arrival', String(sourceId));
                setParams(next);
              }}
            />
            <SourceFinder item={detail} compact={playableStreams.length > 0 && !findSource} />
          </div>
          {unmatchedCopyJobs.length > 0 ? (
            <div className="pt-2 border-t border-[var(--stroke)] space-y-2">
              <div className="text-xs font-semibold text-white">手动入库任务</div>
              {unmatchedCopyJobs.map((job) => (
                <LocalCopyJobCard
                  key={job.job_id}
                  job={job}
                  compact
                  canManage={canManageLocalCopies}
                  pausingAction={Boolean(pausingCopyJobs[job.job_id])}
                  retrying={Boolean(retryingCopyJobs[job.job_id])}
                  discarding={Boolean(discardingCopyJobs[job.job_id])}
                  onPause={(j) => void handlePauseLocalCopy(j)}
                  onRetry={(j) => void handleRetryLocalCopy(j)}
                  onDiscard={(j) => handleDiscardLocalCopy(j)}
                  onPlayReady={(j) => {
                    if (j.local_source_id == null) return;
                    const readyStream = playableStreams.find((s) => s.file_id === j.local_source_id);
                    const readyKey = readyStream?.key ?? `f${j.local_source_id}`;
                    navigate(`/play/${detail.id}?key=${encodeURIComponent(readyKey)}`);
                  }}
                />
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {tab === 'reviews' ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 pb-20 md:pb-0">
          <div className="glass-card p-5 space-y-3">
            <SectionHeader title="时间点弹幕笔记" badge={`${annotations.length} 条`} subtitle="点击直接跳到该秒数播放" />
            {annotations.length === 0 ? (
              <div className="text-xs text-[var(--text-faint)] py-3">
                暂无时间点笔记，可在播放室中随时记录精彩秒数
              </div>
            ) : (
              <div className="space-y-2">
                {annotations.map((a) => {
                  const matchedKey = a.file_key && a.version_status === 'matched' ? a.file_key : '';
                  const isUnassigned = a.version_status === 'unassigned' || a.version_status === 'unmatched';
                  const annotationSourceLabel = resolveLinkedSourceLabel(
                    undefined,
                    a.file_key,
                    a.file_label,
                    a.version_status,
                  );
                  return (
                    <div
                      key={a.id}
                      onClick={() => void replay(detail.id, 'annotation', a.id, matchedKey, a.t_ms ?? Math.round(a.time_sec * 1000))}
                      className="p-3 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-[var(--stroke)] flex items-center justify-between gap-3 cursor-pointer"
                    >
                      <div className="flex items-center gap-2 min-w-0 flex-wrap">
                        <span className="px-2 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)] text-[11px] font-bold tabular-nums shrink-0">
                          {formatTime(a.time_sec)}
                        </span>
                        {annotationSourceLabel ? (
                          <span
                            className={[
                              'px-2 py-0.5 rounded-full text-[10px] border shrink-0',
                              isUnassigned
                                ? 'bg-amber-500/15 text-amber-200 border-amber-400/35'
                                : 'bg-white/[0.07] text-white/80 border-white/15',
                            ].join(' ')}
                          >
                            {annotationSourceLabel}
                          </span>
                        ) : null}
                        <span className="text-xs text-white truncate">
                          {bossMode ? '隐私保护模式已开启，笔记已隐藏' : a.text}
                        </span>
                      </div>
                      {!bossMode ? (
                        <button
                          type="button"
                          title="删除时间点笔记"
                          aria-label="删除时间点笔记"
                          onClick={async (e) => {
                            e.stopPropagation();
                            try {
                              await deleteAnnotation(detail.id, a.id);
                              void qc.invalidateQueries({ queryKey: ['personal-memory'] });
                              await refetchAnns();
                              pushToast('已删除时间点笔记', 'info');
                            } catch (err) {
                              pushToast(err instanceof Error ? err.message : '删除时间点笔记失败，请稍后重试', 'danger');
                            }
                          }}
                          className="p-1 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer shrink-0"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="glass-card p-5 space-y-4">
            <SectionHeader title="观影评价" badge={`${detail.comments?.length || 0} 条`} />
            <form onSubmit={(e) => void handlePostComment(e)} className="flex items-center gap-2 min-w-0">
              <input
                value={commentText}
                autoComplete="off"
                onChange={(e) => setCommentText(e.target.value)}
                placeholder="写下你的观影笔记…"
                className="min-w-0 flex-1 px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-xs text-white focus:outline-none focus:border-[var(--ink)] scroll-mb-24"
              />
              <PrimaryCta size="sm" type="submit" disabled={commentPosting} className="shrink-0">
                <Send className="w-3.5 h-3.5" /> {commentPosting ? '发布中…' : '发布'}
              </PrimaryCta>
            </form>
            {commentPostError ? (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-black/35 border border-[var(--danger)] text-xs"
              >
                <span className="text-[var(--danger)] min-w-0 flex-1 break-words">{commentPostError}</span>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    disabled={commentPosting || !commentText.trim()}
                    onClick={() => void submitNewComment()}
                    className="px-2.5 py-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] hover:text-white whitespace-nowrap cursor-pointer disabled:opacity-50"
                  >
                    重试
                  </button>
                  <button
                    type="button"
                    aria-label="关闭发布失败提示"
                    onClick={() => setCommentPostError(null)}
                    className="p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ) : null}
            {commentListNotice ? (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-[var(--soft)] border border-[var(--stroke-hi)] text-xs"
              >
                <span className="text-[var(--gold)] min-w-0 flex-1 break-words">{commentListNotice}</span>
                <button
                  type="button"
                  aria-label="关闭提示"
                  onClick={() => setCommentListNotice(null)}
                  className="p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            ) : null}
            {(() => {
              const currentComments = detail.comments || [];
              const currentCommentIds = new Set(currentComments.map((c) => c.id));
              const orphanDrafts = Object.values(editDrafts).filter(
                (d) => d.itemId === detail.id && detail.id === metaId && !currentCommentIds.has(d.commentId),
              );
              return (
                <div className="space-y-2.5">
                  {!bossMode && orphanDrafts.map((draft) => {
                    const isBusy = Boolean(draft.submitting);
                    return (
                      <div
                        key={`orphan-draft-${draft.commentId}`}
                        className="p-3.5 rounded-2xl bg-[var(--soft)] border border-[var(--stroke-hi)] space-y-2"
                      >
                        <div role="alert" className="text-xs text-[var(--gold)] leading-relaxed">
                          找不到原笔记了。草稿还在，可以另存一条。
                        </div>
                        <textarea
                          rows={2}
                          aria-label="编辑笔记草稿"
                          value={draft.body}
                          onChange={(e) => handleChangeEditDraft(draft.commentId, e.target.value)}
                          className="w-full max-h-28 px-3 py-2 rounded-xl bg-black/30 border border-[var(--stroke)] text-xs text-white focus:outline-none focus:border-[var(--ink)] resize-y scroll-mb-24"
                        />
                        {draft.error ? (
                          <div
                            role="alert"
                            className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-black/35 border border-[var(--danger)] text-xs"
                          >
                            <span className="text-[var(--danger)] min-w-0 flex-1 break-words">{draft.error}</span>
                            <button
                              type="button"
                              disabled={isBusy || !draft.body.trim()}
                              onClick={() => void handleSaveDraftAsNew(draft.commentId)}
                              className="px-2.5 py-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] hover:text-white whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
                            >
                              重试
                            </button>
                          </div>
                        ) : null}
                        <div className="flex flex-wrap items-center justify-end gap-1.5 scroll-mb-24">
                          <GlassCapsule
                            size="sm"
                            disabled={isBusy}
                            onClick={() => handleCancelEditDraft(draft.commentId)}
                          >
                            取消
                          </GlassCapsule>
                          <PrimaryCta
                            size="sm"
                            disabled={isBusy || !draft.body.trim()}
                            onClick={() => void handleSaveDraftAsNew(draft.commentId)}
                          >
                            {draft.submitting === 'saveAsNew' ? '保存中…' : '另存为新笔记'}
                          </PrimaryCta>
                        </div>
                      </div>
                    );
                  })}
                  {currentComments.map((c) => {
                    const activeDraft =
                      detail.id === metaId && editDrafts[c.id]?.itemId === detail.id ? editDrafts[c.id] : undefined;
                    const isEditing = Boolean(activeDraft);
                    const isDeleting = Boolean(deletingCommentIds[c.id]);
                    const deleteError = commentDeleteErrors[c.id];
                    return (
                      <div key={c.id} className="p-3.5 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] space-y-1.5">
                        <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-faint)]">
                          <span className="inline-flex items-center gap-1 text-[var(--ink)] shrink-0">
                            <MessageSquare className="w-3 h-3" /> {c.mine ? '我的笔记' : '摘录评价'}
                          </span>
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className="tabular-nums truncate">{c.created_at}</span>
                            {c.mine && !bossMode ? (
                              <>
                                <button
                                  type="button"
                                  title="编辑笔记"
                                  aria-label="编辑笔记"
                                  onClick={() => handleStartEditComment(c)}
                                  className="p-1 text-white/60 hover:text-white cursor-pointer shrink-0"
                                >
                                  <Edit3 className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  title="删除笔记"
                                  aria-label="删除笔记"
                                  disabled={isDeleting}
                                  onClick={() => {
                                    const seenBody =
                                      activeDraft && !activeDraft.conflict ? activeDraft.baseBody : c.body;
                                    void handleDeleteComment(c.id, seenBody);
                                  }}
                                  className="p-1 text-white/60 hover:text-[var(--danger)] cursor-pointer shrink-0 disabled:opacity-40 disabled:cursor-not-allowed"
                                >
                                  <Trash2 className="w-3 h-3" />
                                </button>
                              </>
                            ) : null}
                          </div>
                        </div>
                        {!bossMode && isEditing && activeDraft ? (
                          <div className="space-y-2 pt-1">
                            {activeDraft.conflict ? (
                              <div className="space-y-1.5">
                                <div
                                  role="alert"
                                  className="px-3 py-2 rounded-xl bg-[var(--soft)] border border-[var(--stroke-hi)] text-xs text-[var(--gold)] leading-relaxed"
                                >
                                  另一窗口改过这条笔记。保留两份，还是取消这次编辑？
                                </div>
                                <div className="px-3 py-2 rounded-xl bg-black/35 border border-[var(--stroke)] space-y-1">
                                  <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
                                    <span>{c.body === activeDraft.baseBody ? '编辑前的内容' : '已保存的笔记'}</span>
                                    {detailFetching ? <span className="text-[var(--ink)]">同步中…</span> : null}
                                  </div>
                                  <p className="text-xs text-white/90 leading-relaxed whitespace-pre-wrap break-words max-h-24 overflow-y-auto overscroll-contain">
                                    {renderLinkifiedText(c.body)}
                                  </p>
                                </div>
                              </div>
                            ) : null}
                            <textarea
                              rows={2}
                              aria-label="编辑笔记"
                              value={activeDraft.body}
                              onChange={(e) => handleChangeEditDraft(c.id, e.target.value)}
                              className="w-full max-h-28 px-3 py-2 rounded-xl bg-black/30 border border-[var(--stroke)] text-xs text-white focus:outline-none focus:border-[var(--ink)] resize-y scroll-mb-24"
                            />
                            {activeDraft.error ? (
                              <div
                                role="alert"
                                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-black/35 border border-[var(--danger)] text-xs"
                              >
                                <span className="text-[var(--danger)] min-w-0 flex-1 break-words">{activeDraft.error}</span>
                                <button
                                  type="button"
                                  disabled={Boolean(activeDraft.submitting) || !activeDraft.body.trim()}
                                  onClick={() =>
                                    void (activeDraft.errorAction === 'saveAsNew' || activeDraft.conflict
                                      ? handleSaveDraftAsNew(c.id)
                                      : handleSaveEditDraft(c.id))
                                  }
                                  className="px-2.5 py-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] hover:text-white whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
                                >
                                  重试
                                </button>
                              </div>
                            ) : null}
                            <div className="flex flex-wrap items-center justify-end gap-1.5 scroll-mb-24">
                              <GlassCapsule
                                size="sm"
                                disabled={Boolean(activeDraft.submitting)}
                                onClick={() => handleCancelEditDraft(c.id)}
                              >
                                取消
                              </GlassCapsule>
                              {activeDraft.conflict ? (
                                <PrimaryCta
                                  size="sm"
                                  disabled={Boolean(activeDraft.submitting) || !activeDraft.body.trim()}
                                  onClick={() => void handleSaveDraftAsNew(c.id)}
                                >
                                  {activeDraft.submitting === 'saveAsNew' ? '保存中…' : '另存为新笔记'}
                                </PrimaryCta>
                              ) : (
                                <PrimaryCta
                                  size="sm"
                                  disabled={Boolean(activeDraft.submitting) || !activeDraft.body.trim()}
                                  onClick={() => void handleSaveEditDraft(c.id)}
                                >
                                  {activeDraft.submitting === 'update' ? '保存中…' : '保存'}
                                </PrimaryCta>
                              )}
                            </div>
                          </div>
                        ) : (
                          <p className="text-xs text-white/90 leading-relaxed whitespace-pre-wrap break-words">
                            {bossMode ? '隐私保护模式已开启，笔记已隐藏' : renderLinkifiedText(c.body)}
                          </p>
                        )}
                        {deleteError ? (
                          <div
                            role="alert"
                            className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-black/35 border border-[var(--danger)] text-xs"
                          >
                            <span className="text-[var(--danger)] min-w-0 flex-1 break-words">{deleteError.message}</span>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <button
                                type="button"
                                disabled={isDeleting}
                                onClick={() => void handleDeleteComment(c.id, deleteError.previousBody)}
                                className="px-2.5 py-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] hover:text-white whitespace-nowrap cursor-pointer disabled:opacity-50"
                              >
                                重试
                              </button>
                              <button
                                type="button"
                                aria-label="关闭删除失败提示"
                                onClick={() =>
                                  setCommentDeleteErrors((prev) => {
                                    if (!prev[c.id]) return prev;
                                    const next = { ...prev };
                                    delete next[c.id];
                                    return next;
                                  })
                                }
                                className="p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
                              >
                                <X className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              );
            })()}
          </div>
        </div>
      ) : null}

      {/* 元数据覆写编辑弹窗 */}
      {editModalOpen ? (
        <MetaEditModal
          detail={detail}
          onClose={() => setEditModalOpen(false)}
          onSaved={() => {
            setEditModalOpen(false);
            void qc.invalidateQueries({ queryKey: ['item', metaId] });
            void qc.invalidateQueries({ queryKey: ['item-facets', canonicalKey] });
            void qc.invalidateQueries({ queryKey: ['siblings', canonicalKey] });
            void qc.invalidateQueries({ queryKey: ['similar', metaId] });
            void qc.invalidateQueries({ queryKey: ['browse'] });
            void qc.invalidateQueries({ queryKey: ['home'] });
          }}
        />
      ) : null}

      {/* 单片字幕管理与多源搜字幕弹窗 */}
      {subModalOpen ? (
        <ItemSubtitleModal
          itemId={detail.id}
          number={detail.number}
          onClose={() => setSubModalOpen(false)}
        />
      ) : null}

      {/* 单片多源搜影片资源弹窗（与搜字幕操作逻辑一致） */}
      {resourceModalOpen && !bossMode ? (
        <ItemResourceModal
          itemId={detail.id}
          canonicalKey={canonicalKey}
          number={detail.number || canonicalKey}
          title={detail.title || ''}
          sourceCount={detail.source_count ?? 0}
          marks={detail.marks || []}
          onClose={() => setResourceModalOpen(false)}
        />
      ) : null}

      {isAdmin && correctionSourceId && !bossMode ? (
        <SourceCorrectionSheet
          sourceId={correctionSourceId}
          availableSources={correctionSourceOptions}
          onClose={() => setCorrectionSourceId(null)}
          onChanged={() => {
            void qc.invalidateQueries({ queryKey: ['item', metaId] });
            void qc.invalidateQueries({ queryKey: ['streams', metaId] });
          }}
          onJumpRescrape={canRescrape ? () => setRescrapeOpen(true) : undefined}
        />
      ) : null}

      {/* 旧记录原版本未确认时，点击继续播放弹出的轻量片源选择层 */}
      {resumePickerOpen && canResume && resumeUnconfirmed ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={hasSegmentedParts ? '选择续播分段或片源' : '选择续播片源'}
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setResumePickerOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md rounded-3xl glass-bar edge-light p-5 space-y-4 shadow-2xl text-xs"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-bold text-white">
                  {hasSegmentedParts ? '选择续播分段或片源' : '选择续播片源'}
                </h3>
                <p className="text-[11px] text-[var(--text-dim)] mt-1 leading-relaxed">
                  {hasSegmentedParts ? '原观看分段或版本未确认，为避免串错分段或剪辑，请明确选择要从 ' : '原观看版本未确认，为避免串错剪辑，请明确选择要从 '}
                  <span className="text-[var(--ink)] font-semibold tabular-nums">{formatTime(resumePosSec)}</span>{' '}
                  继续播放的片源。
                </p>
              </div>
              <button
                type="button"
                aria-label="关闭"
                onClick={() => setResumePickerOpen(false)}
                className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {onlineResumeStreams.length > 0 ? (
              <div className="space-y-2 max-h-64 overflow-y-auto pr-0.5">
                {onlineResumeStreams.map((st) => {
                  const sourceId = resolveStrictSourceId(st.file_id, st.key);
                  const sourceMeta = getSourceDisplayMeta(sourceId, st.key);
                  const { label } = filmSourceDisplay(
                    sourceMeta.source,
                    sourceMeta.file,
                    authUser?.role === 'admin',
                  );
                  const showBadge =
                    hasSegmentedParts || (playableStreams.length > 1 && sourceMeta.stableVersionNumber !== null);
                  const detailClues = [
                    sourceMeta.definition,
                    sourceMeta.kindLabel,
                    st.library,
                    sourceMeta.duration > 0 ? formatTime(sourceMeta.duration) : '',
                    sourceMeta.size > 0
                      ? formatFileBytes(sourceMeta.size)
                      : sourceMeta.copySrc?.kind === 'link'
                        ? '大小未知'
                        : '',
                  ]
                    .filter(Boolean)
                    .join(' · ');
                  return (
                    <button
                      key={st.key}
                      type="button"
                      onClick={() => {
                        setResumePickerOpen(false);
                        navigate(`/play/${detail.id}?t=${resumePosSec}&key=${encodeURIComponent(st.key)}`);
                      }}
                      className="w-full p-3 rounded-2xl bg-white/[0.04] hover:bg-white/[0.08] border border-[var(--stroke)] hover:border-[var(--ink)] flex items-center justify-between gap-3 text-left transition-colors cursor-pointer"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex items-center gap-1.5 min-w-0">
                          {showBadge ? (
                            <span
                              className={[
                                'px-2 py-0.5 rounded-full text-[10px] font-semibold shrink-0 border',
                                sourceMeta.isPart
                                  ? 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.4)]'
                                  : 'bg-white/10 text-white/85 border-[var(--stroke)]',
                              ].join(' ')}
                            >
                              {sourceMeta.displayTitle}
                            </span>
                          ) : null}
                          {(!showBadge || label !== sourceMeta.displayTitle) ? (
                            <div className="text-xs font-semibold text-white truncate" title={label}>
                              {label}
                            </div>
                          ) : null}
                        </div>
                        <div className="text-[11px] text-[var(--text-dim)] truncate tabular-nums">
                          {detailClues}
                        </div>
                      </div>
                      <span className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] font-semibold tabular-nums">
                        <Play className="w-3 h-3 fill-current" /> {formatTime(resumePosSec)}
                      </span>
                    </button>
                  );
                })}
              </div>
            ) : (
              <div className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] text-[var(--text-dim)]">
                {allVersionsOffline ? '当前所有片源均已离线，请先检查片源。' : '当前暂无可选片源，可直接从头播放。'}
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-1 border-t border-[var(--stroke)]">
              <GlassCapsule
                size="sm"
                {...(allVersionsOffline ? { disabled: true, className: 'hidden' } : {})}
                onClick={() => {
                  if (allVersionsOffline) return;
                  setResumePickerOpen(false);
                  navigate(`/play/${detail.id}?t=0`);
                }}
              >
                <RotateCcw className="w-3.5 h-3.5" /> 从头
              </GlassCapsule>
              <GlassCapsule size="sm" onClick={() => setResumePickerOpen(false)}>
                取消
              </GlassCapsule>
            </div>
          </div>
        </div>
      ) : null}

      {/* 临时投屏直链弹窗（对照鸿蒙 CastSheet） */}
      {castModal ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="临时投屏直链"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setCastModal(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg rounded-3xl glass-bar edge-light p-6 space-y-4 shadow-2xl text-xs"
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-white flex items-center gap-2">
                  <Cast className="w-4 h-4 text-[var(--ink)]" /> 临时投屏直链（{detail.number}）
                </h3>
                <p className="text-[11px] text-[var(--text-dim)] mt-0.5">
                  仅读权限临时直链，粘贴到电视 / Infuse / PotPlayer / DLNA 即可播放；可在「我的 → 设置 → 投屏」随时吊销。
                </p>
              </div>
              <button type="button" aria-label="关闭" onClick={() => setCastModal(null)} className="p-1.5 text-[var(--text-dim)] hover:text-white cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-2.5">
              <div className="space-y-1">
                <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
                  <span>视频播放直链</span>
                  {(() => {
                    const castLabel = castModal.key
                      ? resolveLinkedSourceLabel(undefined, castModal.key, undefined, 'matched')
                      : '';
                    return hasSegmentedParts && castLabel ? (
                      <span className="text-[var(--ink)] font-medium truncate max-w-[16rem]">{castLabel}</span>
                    ) : null;
                  })()}
                </div>
                <div className="p-3 rounded-2xl bg-black/40 border border-[var(--stroke)] font-mono text-[11px] text-[var(--ink)] break-all select-all">
                  {castModal.url}
                </div>
              </div>
              {castModal.cover_url ? (
                <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                  <span className="truncate font-mono text-[10px] text-[var(--text-dim)]">封面：{castModal.cover_url}</span>
                  <button
                    type="button"
                    onClick={async () => {
                      const ok = await copyToClipboard(castModal.cover_url);
                      pushToast(ok ? '封面直链已复制' : '请手动选中复制', ok ? 'accent' : 'info');
                    }}
                    className="shrink-0 text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    复制
                  </button>
                </div>
              ) : null}
              {castModal.subtitles_url ? (
                <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                  <span className="truncate font-mono text-[10px] text-[var(--text-dim)]">字幕：{castModal.subtitles_url}</span>
                  <button
                    type="button"
                    onClick={async () => {
                      const ok = await copyToClipboard(castModal.subtitles_url);
                      pushToast(ok ? '字幕直链已复制' : '请手动选中复制', ok ? 'accent' : 'info');
                    }}
                    className="shrink-0 text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    复制
                  </button>
                </div>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-faint)]">
              <span>有效期至：{castModal.expires_at ? castModal.expires_at.slice(0, 16).replace('T', ' ') : '12 小时后'}</span>
              <div className="flex items-center gap-2">
                <GlassCapsule size="sm" disabled={castLoading} onClick={() => void handleCreateCastLink(true)}>
                  <RefreshCw className={`w-3 h-3 ${castLoading ? 'animate-spin' : ''}`} /> 重新生成
                </GlassCapsule>
                <PrimaryCta
                  size="sm"
                  onClick={async () => {
                    const ok = await copyToClipboard(castModal.url);
                    pushToast(ok ? '投屏直链已复制到剪贴板' : '请手动选中上方链接复制', ok ? 'accent' : 'info');
                  }}
                >
                  <Copy className="w-3.5 h-3.5" /> 复制直链
                </PrimaryCta>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};

const MetaEditModal: React.FC<{
  detail: NonNullable<Awaited<ReturnType<typeof fetchItemDetail>>>;
  onClose: () => void;
  onSaved: () => void;
}> = ({ detail, onClose, onSaved }) => {
  const { pushToast } = useApp();
  const [title, setTitle] = useState(detail.title || '');
  const [plot, setPlot] = useState(detail.plot || '');
  const [series, setSeries] = useState(detail.series || '');
  const [studio, setStudio] = useState(detail.studio || '');
  const [actorsText, setActorsText] = useState((detail.actors || []).join(', '));
  const [tagsText, setTagsText] = useState((detail.tags || []).join(', '));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !saving) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, saving]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="编辑本地元数据覆盖层"
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
      onClick={() => { if (!saving) onClose(); }}
    >
      <div
        className="w-full max-w-lg rounded-3xl glass-bar edge-light p-6 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <div>
            <div className="text-xs font-bold text-[var(--ink)]">{detail.number}</div>
            <h3 className="text-base font-bold text-white">编辑本地元数据覆盖层</h3>
          </div>
          <button
            type="button"
            aria-label="关闭"
            disabled={saving}
            onClick={onClose}
            className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer disabled:opacity-50"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-3 text-xs">
          <div>
            <label className="block text-[var(--text-dim)] mb-1">标题</label>
            <input
              value={title}
              disabled={saving}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-60"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-[var(--text-dim)] mb-1">系列</label>
              <input
                value={series}
                disabled={saving}
                onChange={(e) => setSeries(e.target.value)}
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-60"
              />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">制作商</label>
              <input
                value={studio}
                disabled={saving}
                onChange={(e) => setStudio(e.target.value)}
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-60"
              />
            </div>
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">演员（逗号分隔）</label>
            <input
              value={actorsText}
              disabled={saving}
              onChange={(e) => setActorsText(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-60"
            />
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">标签（逗号分隔）</label>
            <input
              value={tagsText}
              disabled={saving}
              onChange={(e) => setTagsText(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-60"
            />
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">剧情简介</label>
            <textarea
              rows={4}
              value={plot}
              disabled={saving}
              onChange={(e) => setPlot(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-60"
            />
          </div>
        </div>

        <div className="flex items-center justify-between pt-2 border-t border-[var(--stroke)]">
          <GlassCapsule
            size="sm"
            disabled={saving}
            onClick={async () => {
              if (saving) return;
              setSaving(true);
              try {
                await clearMetaOverride(detail.id);
                pushToast('已恢复上游原始元数据', 'accent');
                onSaved();
              } catch (err) {
                pushToast(err instanceof Error ? err.message : '恢复原始元数据失败，请稍后重试', 'danger');
              } finally {
                setSaving(false);
              }
            }}
          >
            {saving ? '处理中…' : '恢复原始值'}
          </GlassCapsule>
          <div className="flex gap-2">
            <GlassCapsule size="sm" disabled={saving} onClick={onClose}>
              取消
            </GlassCapsule>
            <PrimaryCta
              size="sm"
              disabled={saving}
              onClick={async () => {
                if (saving) return;
                setSaving(true);
                try {
                  await saveMetaOverride(detail.id, {
                    title: title.trim(),
                    plot: plot.trim(),
                    series: series.trim(),
                    studio: studio.trim(),
                    actors: actorsText
                      .split(/[,，、]/)
                      .map((s) => s.trim())
                      .filter(Boolean),
                    tags: tagsText
                      .split(/[,，、]/)
                      .map((s) => s.trim())
                      .filter(Boolean),
                  });
                  pushToast('本地元数据覆盖已保存', 'accent');
                  onSaved();
                } catch (err) {
                  pushToast(err instanceof Error ? err.message : '保存元数据覆写失败，请稍后重试', 'danger');
                } finally {
                  setSaving(false);
                }
              }}
            >
              {saving ? '保存中…' : '保存覆写'}
            </PrimaryCta>
          </div>
        </div>
      </div>
    </div>
  );
};

const ItemSubtitleModal: React.FC<{ itemId: number; number: string; onClose: () => void }> = ({
  itemId,
  number,
  onClose,
}) => {
  const { pushToast, authUser, transportCfg } = useApp();
  const [urlInput, setUrlInput] = useState('');
  const [subAutoBusy, setSubAutoBusy] = useState(false);
  const [captchaRevision, setCaptchaRevision] = useState(0);
  const [captchaId, setCaptchaId] = useState('');
  const [captchaImg, setCaptchaImg] = useState('');
  const [captchaLoading, setCaptchaLoading] = useState(false);
  const [captchaCode, setCaptchaCode] = useState('');
  const [captchaSubmitting, setCaptchaSubmitting] = useState(false);

  const loadInlineCaptcha = async () => {
    setCaptchaLoading(true);
    setCaptchaImg('');
    setCaptchaId('');
    setCaptchaCode('');
    try {
      const resp = await transport.request<{
        captchaId?: string; image?: string; captcha?: string; svg?: string; data?: { svg?: string };
      }>('/api/user/subtitles/captcha', { cache: 'no-store' });
      const img = (resp.image || resp.captcha || resp.svg || resp.data?.svg || '').trim();
      if (!img.startsWith('data:') && !img.startsWith('http') && !img.startsWith('<svg')) {
        pushToast('验证码图片不可用，请重新获取', 'danger');
        return;
      }
      setCaptchaId(resp.captchaId || '');
      setCaptchaImg(img);
    } catch {
      pushToast('获取验证码失败，请稍后重试', 'danger');
    } finally {
      setCaptchaLoading(false);
    }
  };

  const submitInlineCaptcha = async () => {
    const answer = captchaCode.trim();
    if (!answer || !captchaImg || captchaSubmitting || captchaLoading) return;
    setCaptchaSubmitting(true);
    try {
      const res = await transport.request<{ ok?: boolean }>('/api/user/subtitles/captcha', {
        method: 'POST',
        body: JSON.stringify({ captchaId, answer, code: answer }),
      });
      if (res?.ok === false) throw new Error('验证码未通过');
      setCaptchaId('');
      setCaptchaImg('');
      setCaptchaCode('');
      pushToast('验证通过，正在重新搜索字幕…', 'accent');
      setCaptchaRevision((n) => n + 1);
    } catch {
      pushToast('验证码校验失败，请输入新验证码', 'danger');
      await loadInlineCaptcha();
    } finally {
      setCaptchaSubmitting(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const { authUser: subtitleUser } = useApp();
  const { data: owned = [], refetch } = useQuery({
    queryKey: ['subtitles', itemId, subtitleUser ?? ''],
    queryFn: () => fetchSubtitles(itemId),
  });

  return (
    <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4" onClick={onClose}>
      <div
        className="w-full max-w-2xl max-h-[82vh] flex flex-col rounded-3xl glass-bar edge-light overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-6 py-4 border-b border-[var(--stroke)] flex items-center justify-between">
          <div>
            <div className="text-xs font-bold text-[var(--ink)]">{number}</div>
            <h3 className="text-base font-bold text-white">外挂字幕</h3>
          </div>
          <div className="flex items-center gap-2">
            <GlassCapsule
              size="sm"
              disabled={subAutoBusy}
              onClick={async () => {
                if (subAutoBusy) return;
                setSubAutoBusy(true);
                try {
                  await triggerAutoSubtitle(itemId);
                  pushToast('已提交自动补字幕任务', 'accent');
                } catch (err) {
                  pushToast(err instanceof Error ? err.message : '提交自动补字幕任务失败，请稍后重试', 'danger');
                } finally {
                  setSubAutoBusy(false);
                }
              }}
            >
              {subAutoBusy ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--ink)]" />
              ) : (
                <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" />
              )}
              {subAutoBusy ? '提交中…' : '一键自动补齐'}
            </GlassCapsule>
            <button type="button" onClick={onClose} className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="p-6 overflow-y-auto space-y-5 text-xs">
          {/* 已有字幕 */}
          <div className="space-y-2">
            <div className="font-semibold text-[var(--text-dim)]">当前已挂载字幕 ({owned.length})</div>
            {owned.length === 0 ? (
              <div className="text-[var(--text-faint)]">暂无本地或已保存字幕</div>
            ) : (
              <div className="space-y-1.5">
                {owned.map((s) => (
                  <div
                    key={s.id}
                    className={`px-3.5 py-2 rounded-xl border flex items-center justify-between gap-2 ${
                      s.selected ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.45)]' : 'bg-white/[0.05] border-[var(--stroke)]'
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <span className="text-white truncate block">{s.label || s.name}</span>
                      <span className="text-[10px] text-[var(--text-dim)]">
                        {s.source === 'local' ? '同目录旁挂' : '已入库缓存'}
                        {s.selected ? ' · 当前首选' : ''}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      {!s.id.startsWith('local:') && !s.selected ? (
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              await saveSubtitleChoice(itemId, s.id);
                            } catch {
                              pushToast('字幕首选未保存，请刷新后重试', 'danger');
                              return;
                            }
                            pushToast('已设为默认字幕', 'accent');
                            await refetch();
                          }}
                          className="px-2 py-0.5 rounded-full bg-white/10 hover:bg-white/20 text-[10px] text-white cursor-pointer"
                        >
                          设为首选
                        </button>
                      ) : null}
                      {!s.id.startsWith('local:') ? (
                        <button
                          type="button"
                          title="删除已缓存字幕"
                          onClick={async () => {
                            try {
                              await deleteOwnedSubtitle(itemId, s.id);
                              pushToast('已删除该条缓存字幕', 'info');
                              await refetch();
                            } catch {
                              pushToast('删除字幕失败', 'danger');
                            }
                          }}
                          className="p-1 text-white/60 hover:text-rose-300 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 在线搜索字幕 */}
          <div className="space-y-2.5 pt-3 border-t border-[var(--stroke)]">
            <div className="font-semibold text-[var(--text-dim)]">多源在线搜索</div>
            <SubtitleFinder
              key={(authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon') + '-' + itemId}
              itemId={itemId}
              initialQuery={number}
              captchaRevision={captchaRevision}
              onCaptcha={() => void loadInlineCaptcha()}
              renderProviderInline={(providerId) => {
                if (providerId !== 'javzimu' || (!captchaLoading && !captchaImg)) return null;
                return (
                  <div className="mt-1.5 pt-2 border-t border-amber-400/20 space-y-2">
                    {captchaLoading ? (
                      <p role="status" className="text-xs text-amber-200/90">
                        正在获取验证码…
                      </p>
                    ) : null}
                    {captchaImg ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          aria-label="点击刷新验证码"
                          title="点击刷新验证码"
                          disabled={captchaSubmitting}
                          onClick={() => void loadInlineCaptcha()}
                        >
                          {captchaImg.startsWith('data:') || captchaImg.startsWith('http') ? (
                            <img
                              src={captchaImg}
                              alt="验证码"
                              title="点击刷新验证码"
                              className="h-10 min-w-[96px] rounded-lg bg-white p-1 cursor-pointer object-contain"
                            />
                          ) : captchaImg.trim().startsWith('<svg') ? (
                            // 第三方 SVG 仅作为图片加载，避免将其脚本或事件属性插入页面。
                            <div className="h-10 min-w-[96px] rounded-lg bg-white p-1 cursor-pointer flex items-center justify-center">
                              <img
                                alt="验证码"
                                className="h-full mx-auto"
                                src={`data:image/svg+xml,${encodeURIComponent(captchaImg)}`}
                              />
                            </div>
                          ) : null}
                        </button>
                        <input
                          autoFocus
                          value={captchaCode}
                          disabled={captchaSubmitting}
                          onChange={(e) => setCaptchaCode(e.target.value)}
                          onKeyDown={(e) => e.key === 'Enter' && void submitInlineCaptcha()}
                          placeholder="输入图中验证码"
                          className="w-32 px-2.5 py-1.5 rounded-xl bg-black/40 border border-white/15 text-xs text-white focus:outline-none focus:border-[var(--ink)]"
                        />
                        <PrimaryCta
                          size="sm"
                          disabled={!captchaCode.trim() || captchaSubmitting}
                          onClick={() => void submitInlineCaptcha()}
                        >
                          {captchaSubmitting ? '校验中…' : '验证并重搜'}
                        </PrimaryCta>
                      </div>
                    ) : null}
                  </div>
                );
              }}
              onSaved={() => { pushToast('已加入影片字幕，原选择已保留', 'accent'); void refetch(); }}
            />
          </div>

          {/* URL 导入 */}
          <div className="space-y-2 pt-3 border-t border-[var(--stroke)]">
            <div className="font-semibold text-[var(--text-dim)]">通过直链 URL 导入字幕</div>
            <div className="flex gap-2">
              <input
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                placeholder="https://.../subtitle.srt"
                className="flex-1 px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  if (!urlInput.trim()) return;
                  try {
                    await importSubtitleUrl(itemId, urlInput.trim());
                    setUrlInput('');
                    pushToast('字幕导入成功', 'accent');
                    await refetch();
                  } catch (err) {
                    pushToast(err instanceof Error ? err.message : '字幕链接导入失败，请检查地址后重试', 'danger');
                  }
                }}
              >
                导入
              </GlassCapsule>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

const ItemResourceModal: React.FC<{
  itemId: number;
  canonicalKey: string;
  number: string;
  title: string;
  sourceCount: number;
  marks: string[];
  onClose: () => void;
}> = ({ itemId, canonicalKey, number, title, sourceCount, marks, onClose }) => {
  const { authUser, transportCfg } = useApp();
  const initialQuery = number && !number.startsWith('NONSTD-') ? number : canonicalKey.startsWith('NONSTD-') ? title : canonicalKey;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="影片资源多源搜索"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-2xl max-h-[82vh] rounded-3xl glass-card edge-light flex flex-col overflow-hidden"
      >
        <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--stroke)]">
          <div className="flex items-center gap-2 min-w-0">
            <Magnet className="w-4 h-4 text-[var(--ink)] shrink-0" />
            <h3 className="text-base font-bold text-white truncate">影片资源</h3>
            {number && (
              <span className="text-xs font-mono text-[var(--text-dim)] shrink-0">{number}</span>
            )}
          </div>
          <button
            type="button"
            aria-label="关闭影片资源弹窗"
            onClick={onClose}
            className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 overflow-y-auto space-y-4 text-xs">
          {/* 当前已有片源状态（镜像外挂字幕里的「当前已挂载字幕」） */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--stroke)] bg-white/[0.03] px-3 py-2">
            <span className="font-semibold text-[var(--text-dim)]">
              {sourceCount > 0 ? `当前片库已有 ${sourceCount} 份片源` : '当前片库暂无片源（仅资料）'}
            </span>
            {marks.length > 0 && <MarkBadges marks={marks} size="xs" />}
          </div>

          {/* 多源在线搜索资源（镜像多源在线搜索字幕） */}
          <div className="space-y-2.5 pt-2 border-t border-[var(--stroke)]">
            <div className="font-semibold text-[var(--text-dim)]">多源在线搜索</div>
            <ResourceFinder
              key={(authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon') + '-' + itemId}
              itemId={itemId}
              canonicalKey={canonicalKey}
              initialQuery={initialQuery}
              itemTitle={title}
              onCloseModal={onClose}
            />
          </div>
        </div>
      </div>
    </div>
  );
};
