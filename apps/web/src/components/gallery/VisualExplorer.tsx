import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { QueuedImage } from '@/components/MemoryImage';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Check,
  ExternalLink,
  Eye,
  EyeOff,
  Heart,
  Image,
  Layers,
  Lock,
  MoreHorizontal,
  Pencil,
  Pin,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Tag,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  Undo2,
  UserRound,
  Users,
  X,
} from 'lucide-react';
import { GalleryMaintenance } from './GalleryMaintenance';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { transport } from '@/adapters/transport';
import {
  ConditionBar,
  OrPickerDialog,
  PreferencesPanel,
  SaveRuleDialog,
  SearchAndCreateBar,
  SuggestionRows,
  type OrPickerState,
} from './Controls';
import {
  EMPTY_SELECTION,
  MAX_REFS,
  PAGE_SIZE,
  addExcludeTerm,
  addRefPhoto,
  addTermAnd,
  addTermOr,
  browseGallery,
  canMarkTerm,
  cloneSelection,
  computeFeedbackDiff,
  createVisitEventId,
  fetchGalleryActors,
  findConflicts,
  formatSelectionParts,
  getSingleActiveTermId,
  hasSelection,
  isAbortError,
  isGalleryView,
  isPermissionError,
  isRetryableGalleryError,
  listFeedbackCandidates,
  listPhotoSubjects,
  manageGallery,
  matchesTermSearch,
  moveTermToExclude,
  nextAvailableSubject,
  normalizeSelection,
  removeExcludeTerm,
  removeGroup,
  removeRefPhoto,
  removeTermFromGroup,
  resolveConflictKeepExclude,
  resolveConflictKeepInclude,
  resolveTermName,
  setQueryText,
  subjectLabel,
  toggleStandaloneTerm,
  type ActiveCardMeta,
  type BrowseResponse,
  type Card,
  type ExplorerSnapshot,
  type FeedbackDiff,
  type GalleryActorCard,
  type GalleryActorSort,
  type GalleryActorsResponse,
  type GalleryPreferences,
  type GalleryView,
  type ManageRequest,
  type Photo,
  type PhotoMark,
  type Selection,
  type Term,
  type VisualExplorerProps,
} from './gallery';

export type {
  Card,
  GalleryView,
  Photo,
  Selection,
  Term,
  VisualExplorerProps,
} from './gallery';

const DEFAULT_PREFERENCES: GalleryPreferences = {
  personalized: true,
  paused: false,
  recent: true,
};

interface BrowseRunOpts {
  nextView: GalleryView;
  nextQuery: Selection;
  nextFocus?: string;
  offset: number;
  limit: number;
  append: boolean;
  nextMode: 'overview' | 'results';
  seed?: number;
  allowRevisionReset?: boolean;
  feedbackCompare?: {
    termId: string;
    kind: 'positive' | 'negative';
    beforeIds: string[];
    message: string;
  };
}

const GALLERY_GROUP_ORDER = ['outfit', 'look', 'state', 'action', 'scene', 'angle'] as const;
const GALLERY_GROUP_LABELS: Record<string, string> = {
  outfit: '穿搭',
  look: '外观',
  state: '状态',
  action: '动作',
  scene: '场景',
  angle: '视角',
};

function galleryGroupLabel(raw: string): string {
  return GALLERY_GROUP_LABELS[raw] ?? raw;
}

const LOW_SIGNAL_STILL_TERMS = new Set([
  'landscape',
  'portrait',
  'pair',
  'alone',
  'crowd',
  'standing',
  'seated',
  'clothed',
  'close',
  'half-body',
  'full-body',
  'wide',
  'all-stills',
  'without-theme',
]);

function resolveExpressivePhotoTerms(
  tags: readonly string[],
  termMap: ReadonlyMap<string, Term>,
): Array<{ id: string; name: string; group?: string }> {
  const cleanIds: string[] = [];
  const seen = new Set<string>();
  for (const raw of tags || []) {
    const id = String(raw || '').trim();
    if (!id || id === 'all-stills' || id === 'without-theme' || seen.has(id)) continue;
    seen.add(id);
    cleanIds.push(id);
  }
  const expressive = cleanIds.filter((id) => !LOW_SIGNAL_STILL_TERMS.has(id));
  const picked = (expressive.length > 0 ? expressive : cleanIds).slice(0, 4);
  return picked.map((id) => ({
    id,
    name: resolveTermName(termMap, id),
    group: termMap.get(id)?.group || '',
  }));
}

function galleryThumbUrl(rawUrl: string, w = 480): string {
  const trimmed = String(rawUrl || '').trim();
  if (!trimmed) return '';
  let target = trimmed;
  if (target.startsWith('/api/v1/gallery/images/') && !/[?&]w=\d+/i.test(target)) {
    target += `${target.includes('?') ? '&' : '?'}w=${w}`;
  }
  return transport.resolveMediaUrl(target);
}

function photoGridClass(columns: number): string {
  const clamped = Math.max(2, Math.min(6, Math.round(columns || 3)));
  if (clamped <= 2) return 'grid-cols-2';
  if (clamped === 3) return 'grid-cols-2 sm:grid-cols-3';
  if (clamped === 4) return 'grid-cols-2 sm:grid-cols-3 lg:grid-cols-4';
  if (clamped === 5) return 'grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5';
  return 'grid-cols-2 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-6';
}

const themeGrids = {
  large: 'grid-cols-1 sm:grid-cols-2 lg:grid-cols-3',
  auto: 'grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 min-[100rem]:grid-cols-4 min-[137.5rem]:grid-cols-5',
  compact: 'grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 min-[100rem]:grid-cols-5 min-[125rem]:grid-cols-6',
};

const preserveFrame = new Set([
  'updo', 'ponytail', 'pigtails', 'short-hair', 'long-hair', 'red-lips', 'wet-hair',
  'close', 'wide', 'half-body', 'full-body', 'portrait', 'landscape',
]);

const SafeGalleryImg: React.FC<{
  src: string;
  alt: string;
  className?: string;
  loading?: 'lazy' | 'eager';
  fallback?: React.ReactNode;
}> = ({ src, alt, className = '', loading = 'lazy', fallback = null }) => {
  const [broken, setBroken] = useState(false);
  useEffect(() => setBroken(false), [src]);
  if (!src || broken) return <>{fallback}</>;
  return (
    <QueuedImage
      src={src}
      alt={alt}
      loading={loading}
      decoding="async"
      onLoad={(e) => {
        if (e.currentTarget.naturalWidth === 0) setBroken(true);
      }}
      onError={() => setBroken(true)}
      className={className}
    />
  );
};

interface ThemeCardItemProps {
  card: Card;
  busy: boolean;
  onOpenPhoto: (card: Card, photo?: Photo) => void;
  onPin: (card: Card) => void;
  onEditChannel: (card: Card) => void;
  onRenameChannel: (card: Card, nextName: string) => void;
  onToggleHide: (card: Card) => void;
  onDeleteChannel: (card: Card) => void;
  onReduceTerm: (termId: string) => void;
}

const ThemeCardItem: React.FC<ThemeCardItemProps> = ({
  card,
  busy,
  onOpenPhoto,
  onPin,
  onEditChannel,
  onRenameChannel,
  onToggleHide,
  onDeleteChannel,
  onReduceTerm,
}) => {
  const [menuOpen, setMenuOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [renameDraft, setRenameDraft] = useState(card.name);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!menuOpen) {
      setConfirmDelete(false);
      return;
    }
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [menuOpen]);

  const singleTermId = getSingleActiveTermId(card.query);
  const photos = card.photos;
  const keepFrame = card.query.groups.some(group => group.some(t => preserveFrame.has(t)));
  const fit = keepFrame ? 'w-full h-full object-contain' : 'w-full h-full object-cover';

  const submitRename = () => {
    const trimmed = renameDraft.trim();
    if (!trimmed) return;
    setRenaming(false);
    if (trimmed !== card.name) {
      onRenameChannel(card, trimmed);
    }
  };

  return (
    <article
      className={`glass-card edge-light-subtle rounded-2xl overflow-visible flex flex-col transition-transform ${
        card.hidden ? 'opacity-65' : ''
      }`}
    >
      <div className="relative rounded-t-2xl overflow-hidden bg-[var(--bg-root)] aspect-[16/10]">
        {photos.length >= 3 ? (
          <div className="grid grid-cols-3 grid-rows-2 gap-0.5 w-full h-full">
            <button
              type="button"
              onClick={() => onOpenPhoto(card, photos[0])}
              className="col-span-2 row-span-2 relative overflow-hidden bg-[var(--card)] cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
              aria-label={`打开${card.name}主图`}
            >
              <SafeGalleryImg
                src={galleryThumbUrl(photos[0].url)}
                alt={photos[0].title || card.name}
                loading="lazy"
                className={fit}
                fallback={<div className="w-full h-full bg-[var(--card)]" />}
              />
            </button>
            <button
              type="button"
              onClick={() => onOpenPhoto(card, photos[1])}
              className="col-span-1 row-span-1 relative overflow-hidden bg-[var(--card)] cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
              aria-label={`打开${card.name}辅图一`}
            >
              <SafeGalleryImg
                src={galleryThumbUrl(photos[1].url)}
                alt={photos[1].title || card.name}
                loading="lazy"
                className={fit}
                fallback={<div className="w-full h-full bg-[var(--card)]" />}
              />
            </button>
            <button
              type="button"
              onClick={() => onOpenPhoto(card, photos[2])}
              className="col-span-1 row-span-1 relative overflow-hidden bg-[var(--card)] cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
              aria-label={`打开${card.name}辅图二`}
            >
              <SafeGalleryImg
                src={galleryThumbUrl(photos[2].url)}
                alt={photos[2].title || card.name}
                loading="lazy"
                className={fit}
                fallback={<div className="w-full h-full bg-[var(--card)]" />}
              />
            </button>
          </div>
        ) : photos.length === 2 ? (
          <div className="grid grid-cols-2 gap-0.5 w-full h-full">
            {photos.map((photo, idx) => (
              <button
                key={photo.id}
                type="button"
                onClick={() => onOpenPhoto(card, photo)}
                className="relative overflow-hidden bg-[var(--card)] cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
                aria-label={`打开${card.name}代表图 ${idx + 1}`}
              >
                <SafeGalleryImg
                  src={galleryThumbUrl(photo.url)}
                  alt={photo.title || card.name}
                  loading="lazy"
                  className={fit}
                  fallback={<div className="w-full h-full bg-[var(--card)]" />}
                />
              </button>
            ))}
          </div>
        ) : photos.length === 1 ? (
          <button
            type="button"
            onClick={() => onOpenPhoto(card, photos[0])}
            className="w-full h-full relative overflow-hidden bg-[var(--card)] cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
            aria-label={`打开${card.name}`}
          >
            <SafeGalleryImg
              src={galleryThumbUrl(photos[0].url)}
              alt={photos[0].title || card.name}
              loading="lazy"
              className={fit}
              fallback={<div className="w-full h-full bg-[var(--card)]" />}
            />
          </button>
        ) : (
          <button
            type="button"
            onClick={() => onOpenPhoto(card)}
            className="w-full h-full flex flex-col items-center justify-center gap-1.5 px-4 text-center bg-[var(--card)] text-[var(--text-dim)] cursor-pointer"
          >
            <Image className="w-5 h-5 text-[var(--text-faint)]" />
            <span className="text-xs leading-snug">
              {card.message || '当前没有可展示的代表图'}
            </span>
          </button>
        )}

        <div className="pointer-events-none absolute top-2 left-2 flex flex-wrap items-center gap-1">
          {card.fresh ? (
            <span className="rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-2 py-0.5 text-[10px] font-bold">
              新
            </span>
          ) : null}
          {card.pinned ? (
            <span className="rounded-full bg-[var(--bg-root)]/80 border border-[var(--stroke-hi)] text-[var(--ink)] px-1.5 py-0.5 text-[10px] inline-flex items-center gap-0.5">
              <Pin className="w-2.5 h-2.5" /> 固定
            </span>
          ) : null}
          {card.personal ? (
            <span className="rounded-full bg-[var(--bg-root)]/80 border border-[var(--stroke)] text-[var(--text-primary)] px-1.5 py-0.5 text-[10px] inline-flex items-center gap-0.5">
              <Lock className="w-2.5 h-2.5 text-[var(--gold)]" /> 私人
            </span>
          ) : null}
          {card.hidden ? (
            <span className="rounded-full bg-[var(--bg-root)]/85 border border-[var(--stroke)] text-[var(--text-dim)] px-1.5 py-0.5 text-[10px]">
              已隐藏
            </span>
          ) : null}
        </div>
      </div>

      <div className="px-3 py-2 flex items-center justify-between gap-2 min-w-0">
        {renaming ? (
          <div className="flex items-center gap-1.5 flex-1 min-w-0">
            <input
              autoFocus
              value={renameDraft}
              onChange={(e) => setRenameDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') submitRename();
                if (e.key === 'Escape') setRenaming(false);
              }}
              aria-label="修改频道名称"
              className="flex-1 min-w-0 px-2 py-1 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke-hi)] text-xs text-[var(--text-primary)] focus:outline-none focus:border-[var(--ink)]"
            />
            <button
              type="button"
              disabled={busy || !renameDraft.trim()}
              onClick={submitRename}
              aria-label="保存名称"
              className="p-1 rounded-lg bg-[var(--accent)] text-[var(--on-accent)] cursor-pointer"
            >
              <Check className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setRenaming(false)}
              aria-label="取消改名"
              className="p-1 rounded-lg bg-[var(--bg-raised)] text-[var(--text-dim)] cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => onOpenPhoto(card, photos[0])}
            className="flex items-center justify-between gap-2 flex-1 min-w-0 text-left cursor-pointer"
          >
            <span className="text-sm font-semibold text-[var(--text-primary)] truncate">
              {card.name}
            </span>
            <span className="text-xs text-[var(--text-dim)] tabular-nums shrink-0">
              {card.works} 部
            </span>
          </button>
        )}

        <div ref={menuOpen ? menuRef : undefined} className="relative shrink-0">
          <button
            type="button"
            disabled={busy}
            aria-label={`${card.name}更多操作`}
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((v) => !v)}
            className="p-1 rounded-lg text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-[var(--soft)] transition-colors cursor-pointer"
          >
            <MoreHorizontal className="w-4 h-4" />
          </button>

          {menuOpen ? (
            <div className="absolute right-0 bottom-full mb-1.5 z-40 w-44 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-1.5 shadow-xl space-y-0.5 text-xs text-[var(--text-primary)]">
              <button
                type="button"
                onClick={() => {
                  setMenuOpen(false);
                  onPin(card);
                }}
                className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
              >
                <Pin className="w-3.5 h-3.5 text-[var(--ink)]" />
                <span>{card.pinned ? '取消固定' : '固定到常用'}</span>
              </button>

              {card.personal ? (
                <>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onEditChannel(card);
                    }}
                    className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
                  >
                    <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink)]" />
                    <span>编辑条件</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      setRenameDraft(card.name);
                      setRenaming(true);
                    }}
                    className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
                  >
                    <Pencil className="w-3.5 h-3.5 text-[var(--text-dim)]" />
                    <span>重命名</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onToggleHide(card);
                    }}
                    className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
                  >
                    {card.hidden ? (
                      <>
                        <Eye className="w-3.5 h-3.5 text-[var(--ink)]" />
                        <span>恢复显示</span>
                      </>
                    ) : (
                      <>
                        <EyeOff className="w-3.5 h-3.5 text-[var(--text-dim)]" />
                        <span>隐藏频道</span>
                      </>
                    )}
                  </button>
                  {!confirmDelete ? (
                    <button
                      type="button"
                      onClick={() => setConfirmDelete(true)}
                      className="w-full text-left px-2.5 py-1.5 rounded-lg text-[var(--gold)] hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                      <span>删除频道</span>
                    </button>
                  ) : (
                    <div className="rounded-lg bg-[var(--card)] border border-[var(--gold)]/60 p-2 space-y-1.5">
                      <div className="text-[11px] text-[var(--gold)]">确认删除该私人频道？</div>
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => setConfirmDelete(false)}
                          className="px-2 py-0.5 rounded bg-[var(--bg-raised)] text-[var(--text-dim)] cursor-pointer"
                        >
                          取消
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setMenuOpen(false);
                            setConfirmDelete(false);
                            onDeleteChannel(card);
                          }}
                          className="px-2 py-0.5 rounded bg-[var(--accent)] text-[var(--on-accent)] font-semibold cursor-pointer"
                        >
                          删除
                        </button>
                      </div>
                    </div>
                  )}
                </>
              ) : null}

              {singleTermId ? (
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onReduceTerm(singleTermId);
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-lg text-[var(--text-dim)] hover:bg-[var(--soft)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  减少这类推荐
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
    </article>
  );
};

interface PhotoActionModalProps {
  photo: Photo | null;
  query: Selection;
  terms: Term[];
  termMap: ReadonlyMap<string, Term>;
  busy: boolean;
  onClose: () => void;
  onOpenViewer: () => void;
  onOpenDetail: () => void;
  onOpenSimilar: () => void;
  onToggleRef: (photo: Photo) => void;
  onPivotQuery: (next: Selection, notice: string) => void;
  onFeedback: (kind: 'positive' | 'negative', termId: string, photoId: string) => void;
  onMarkTag: (termId: string, photoId: string, value: boolean, subject?: number) => void;
}

const MARK_BATCH = 36;

const PhotoActionModal: React.FC<PhotoActionModalProps> = ({
  photo,
  query,
  terms,
  termMap,
  busy,
  onClose,
  onOpenViewer,
  onOpenDetail,
  onOpenSimilar,
  onToggleRef,
  onPivotQuery,
  onFeedback,
  onMarkTag,
}) => {
  const [selectedFeedbackTerm, setSelectedFeedbackTerm] = useState<string>('');
  const [markSearch, setMarkSearch] = useState('');
  const [showAllMarkable, setShowAllMarkable] = useState(false);
  const [activeSubject, setActiveSubject] = useState<number>(1);
  const [extraSubjects, setExtraSubjects] = useState<number[]>([]);

  const feedbackCandidates = useMemo(
    () => (photo ? listFeedbackCandidates(photo, query)
      .filter(id => termMap.has(id) && termMap.get(id)?.markable !== false) : []),
    [photo, query, termMap],
  );

  const photoId = photo?.id ?? null;

  useEffect(() => {
    if (!photoId) return;
    setSelectedFeedbackTerm(feedbackCandidates[0] ?? '');
    setMarkSearch('');
    setShowAllMarkable(false);
    const existing = listPhotoSubjects(photo?.marks);
    setActiveSubject(existing[0] ?? 1);
    setExtraSubjects([]);
    // Reset only when switching to a different photo.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [photoId]);

  useEffect(() => {
    if (!photoId) return;
    if (selectedFeedbackTerm && !feedbackCandidates.includes(selectedFeedbackTerm)) {
      setSelectedFeedbackTerm(feedbackCandidates[0] ?? '');
    } else if (!selectedFeedbackTerm && feedbackCandidates.length > 0) {
      setSelectedFeedbackTerm(feedbackCandidates[0]);
    }
  }, [photoId, feedbackCandidates, selectedFeedbackTerm]);

  useEffect(() => {
    setShowAllMarkable(false);
  }, [markSearch, activeSubject]);

  useEffect(() => {
    if (!photoId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [photoId, onClose]);

  const subjectOptions = useMemo(() => {
    const set = new Set<number>([1, ...listPhotoSubjects(photo?.marks), ...extraSubjects]);
    return [...set].sort((a, b) => a - b);
  }, [photo?.marks, extraSubjects]);

  const marksBySubject = useMemo(() => {
    const map = new Map<number, PhotoMark[]>();
    for (const m of photo?.marks ?? []) {
      const list = map.get(m.subject);
      if (list) list.push(m);
      else map.set(m.subject, [m]);
    }
    return [...map.entries()].sort((a, b) => a[0] - b[0]);
  }, [photo?.marks]);

  if (!photo) return null;

  const isRef = query.refs.includes(photo.id);
  const photoMarks = photo.marks ?? [];
  const nextSubj = nextAvailableSubject(subjectOptions);
  const soloActor = (photo.solo_actor ?? '').trim();
  const outfitTags = photo.tags.filter((id) => {
    const g = termMap.get(id)?.group;
    return g === 'outfit' || g === 'state';
  });
  const sceneTags = photo.tags.filter((id) => termMap.get(id)?.group === 'scene');
  const hasPivotActions = outfitTags.length > 0 || Boolean(soloActor) || sceneTags.length > 0;

  const allMarkableTerms = terms
    .filter((t) => canMarkTerm(t))
    .filter((t) => {
      const targetSubject = t.person ? activeSubject : 0;
      return !photoMarks.some((m) => m.id === t.id && m.subject === targetSubject);
    })
    .filter((t) => matchesTermSearch(t, markSearch));
  const markableTerms =
    showAllMarkable || markSearch.trim() ? allMarkableTerms : allMarkableTerms.slice(0, MARK_BATCH);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="画面操作"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center p-3 sm:p-4 bg-[var(--bg-root)]/75 backdrop-blur-sm"
    >
      <div className="w-full max-w-md max-h-[88vh] overflow-y-auto rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] edge-light p-4 space-y-3.5 shadow-2xl text-xs">
        <div className="flex items-center gap-3">
          <SafeGalleryImg
            src={transport.resolveMediaUrl(photo.url)}
            alt={photo.title || photo.number}
            className="w-16 h-11 rounded-lg object-cover bg-[var(--bg-root)] shrink-0"
            fallback={
              <div className="w-16 h-11 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] shrink-0 flex items-center justify-center text-[var(--text-faint)]">
                <Image className="w-4 h-4" />
              </div>
            }
          />
          <div className="min-w-0 flex-1">
            <div className="text-xs font-bold text-[var(--ink)] tabular-nums truncate">
              {photo.number}
            </div>
            <div className="text-xs text-[var(--text-primary)] truncate">
              {photo.title || '未命名作品'}
            </div>
          </div>
          <button
            type="button"
            aria-label="关闭"
            onClick={onClose}
            className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="grid grid-cols-2 gap-1.5">
          <button
            type="button"
            onClick={() => {
              onClose();
              onOpenViewer();
            }}
            className="px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke)] hover:bg-[var(--soft)] text-[var(--text-primary)] inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <Eye className="w-3.5 h-3.5 text-[var(--ink)]" /> 看大图
          </button>
          <button
            type="button"
            onClick={() => {
              onClose();
              onOpenDetail();
            }}
            className="px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke)] hover:bg-[var(--soft)] text-[var(--text-primary)] inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <ExternalLink className="w-3.5 h-3.5 text-[var(--ink)]" /> 作品详情
          </button>
          <button
            type="button"
            onClick={() => {
              onClose();
              onOpenSimilar();
            }}
            className="px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke)] hover:bg-[var(--soft)] text-[var(--text-primary)] inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <Search className="w-3.5 h-3.5 text-[var(--ink)]" /> 找相似画面
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              onToggleRef(photo);
              onClose();
            }}
            className={`px-3 py-2 rounded-xl border inline-flex items-center justify-center gap-1.5 cursor-pointer ${
              isRef
                ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium'
                : 'bg-[var(--card)] border-[var(--stroke)] hover:bg-[var(--soft)] text-[var(--text-primary)]'
            }`}
          >
            <Image className="w-3.5 h-3.5" />
            <span>{isRef ? '移出参考图' : `用作参考图 (${query.refs.length}/${MAX_REFS})`}</span>
          </button>
        </div>

        {hasPivotActions ? (
          <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] p-2.5 space-y-1.5">
            <div className="text-[11px] text-[var(--text-dim)]">顺着这张图换个方向</div>
            <div className="flex flex-wrap gap-1.5">
              {outfitTags.length > 0 ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    onPivotQuery(
                      normalizeSelection({
                        groups: outfitTags.slice(0, 4).map((t) => [t]),
                        exclude: [],
                        refs: [],
                        text: '',
                        ...(soloActor ? { exclude_actor: soloActor } : {}),
                      }),
                      soloActor ? `已保留穿搭并换看其他演员（排除 ${soloActor}）。` : '已按这张图的穿搭筛选。',
                    );
                    onClose();
                  }}
                  className="rounded-full bg-[var(--bg-raised)] border border-[var(--stroke)] hover:bg-[var(--soft)] hover:text-[var(--ink)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] cursor-pointer"
                >
                  {soloActor ? '换人，保留穿搭' : '同款穿搭'}
                </button>
              ) : null}
              {soloActor ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    onPivotQuery(
                      normalizeSelection({
                        groups: [],
                        exclude: sceneTags.slice(0, 4),
                        refs: [],
                        text: '',
                        actor: soloActor,
                      }),
                      sceneTags.length > 0
                        ? `已保留「${soloActor}」，并排除当前场景。`
                        : `已按「${soloActor}」筛选画面。`,
                    );
                    onClose();
                  }}
                  className="rounded-full bg-[var(--bg-raised)] border border-[var(--stroke)] hover:bg-[var(--soft)] hover:text-[var(--ink)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] cursor-pointer"
                >
                  {sceneTags.length > 0 ? '保留演员，换场景' : `只看 ${soloActor}`}
                </button>
              ) : null}
              {sceneTags.length > 0 ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    onPivotQuery(
                      normalizeSelection({
                        groups: sceneTags.slice(0, 3).map((t) => [t]),
                        exclude: [],
                        refs: [],
                        text: '',
                      }),
                      '已按这张图的场景筛选。',
                    );
                    onClose();
                  }}
                  className="rounded-full bg-[var(--bg-raised)] border border-[var(--stroke)] hover:bg-[var(--soft)] hover:text-[var(--ink)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] cursor-pointer"
                >
                  相似场景
                </button>
              ) : null}
            </div>
          </div>
        ) : null}

        {feedbackCandidates.length > 0 ? (
          <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] p-3 space-y-2">
            <div className="text-[var(--text-dim)]">单标签反馈（仅限当前图命中）</div>
            <div className="flex flex-wrap gap-1.5">
              {feedbackCandidates.map((id) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setSelectedFeedbackTerm(id)}
                  className={`rounded-full px-2.5 py-1 text-[11px] border cursor-pointer ${
                    selectedFeedbackTerm === id
                      ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold'
                      : 'bg-[var(--bg-raised)] border-[var(--stroke)] text-[var(--text-primary)]'
                  }`}
                >
                  {resolveTermName(termMap, id)}
                </button>
              ))}
            </div>
            {selectedFeedbackTerm ? (
              <div className="grid grid-cols-2 gap-1.5 pt-0.5">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    onFeedback('positive', selectedFeedbackTerm, photo.id);
                    onClose();
                  }}
                  className="px-3 py-2 rounded-xl bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)] font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer"
                >
                  <ThumbsUp className="w-3.5 h-3.5" /> 就是这种
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    onFeedback('negative', selectedFeedbackTerm, photo.id);
                    onClose();
                  }}
                  className="px-3 py-2 rounded-xl bg-[var(--bg-raised)] border border-[var(--gold)]/60 text-[var(--gold)] font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer"
                >
                  <ThumbsDown className="w-3.5 h-3.5" /> 不像这种
                </button>
              </div>
            ) : null}
          </div>
        ) : null}

        {photo.tags.length > 0 ? (
          <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] p-2.5 space-y-1.5">
            <div className="text-[11px] text-[var(--text-dim)]">命中标签</div>
            <div className="flex flex-wrap gap-1.5">
              {photo.tags.map((tagId) => (
                <span
                  key={tagId}
                  className="rounded-full bg-[var(--bg-raised)] border border-[var(--stroke)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]"
                >
                  {resolveTermName(termMap, tagId)}
                </span>
              ))}
            </div>
          </div>
        ) : null}

        <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] p-3 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[var(--text-dim)] inline-flex items-center gap-1">
              <Tag className="w-3.5 h-3.5 text-[var(--ink)]" /> 本人标记
            </span>
            <span className="text-[10px] text-[var(--text-faint)]">仅在本张区分人物</span>
          </div>

          {marksBySubject.length > 0 ? (
            <div className="space-y-1.5">
              {marksBySubject.map(([subj, list]) => (
                <div key={subj} className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[10px] text-[var(--text-faint)] shrink-0">
                    {subjectLabel(subj)}
                  </span>
                  {list.map((mark) => (
                    <span
                      key={`${mark.subject}-${mark.id}`}
                      className="inline-flex items-center gap-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] px-2 py-0.5 text-[11px] text-[var(--ink)]"
                    >
                      <span>{resolveTermName(termMap, mark.id)}</span>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`移除${subjectLabel(mark.subject)}${resolveTermName(termMap, mark.id)}`}
                        onClick={() => onMarkTag(mark.id, photo.id, false, mark.subject)}
                        className="cursor-pointer"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </span>
                  ))}
                </div>
              ))}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center gap-1.5">
            {subjectOptions.map((subj) => (
              <button
                key={subj}
                type="button"
                onClick={() => setActiveSubject(subj)}
                className={`rounded-full px-2.5 py-0.5 text-[11px] border cursor-pointer ${
                  activeSubject === subj
                    ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold'
                    : 'bg-[var(--bg-raised)] border-[var(--stroke)] text-[var(--text-dim)]'
                }`}
              >
                {subjectLabel(subj)}
              </button>
            ))}
            {nextSubj !== null ? (
              <button
                type="button"
                onClick={() => {
                  setExtraSubjects((prev) => (prev.includes(nextSubj) ? prev : [...prev, nextSubj]));
                  setActiveSubject(nextSubj);
                }}
                className="rounded-full px-2 py-0.5 text-[11px] bg-[var(--bg-raised)] border border-dashed border-[var(--stroke-hi)] text-[var(--text-primary)] hover:bg-[var(--soft)] cursor-pointer"
              >
                + 新人物
              </button>
            ) : null}
          </div>

          {terms.length > 0 ? (
            <>
              <input
                value={markSearch}
                onChange={(e) => setMarkSearch(e.target.value)}
                placeholder="搜词或别名添加标记…"
                className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
              />
              <div className="flex flex-wrap gap-1.5 max-h-36 overflow-y-auto">
                {markableTerms.map((term) => (
                  <button
                    key={term.id}
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      onMarkTag(term.id, photo.id, true, term.person ? activeSubject : undefined)
                    }
                    className="rounded-full bg-[var(--bg-raised)] border border-[var(--stroke)] hover:bg-[var(--soft)] hover:text-[var(--ink)] px-2 py-0.5 text-[11px] text-[var(--text-primary)] cursor-pointer"
                  >
                    + {term.name}
                  </button>
                ))}
                {!showAllMarkable && !markSearch.trim() && allMarkableTerms.length > markableTerms.length ? (
                  <button
                    type="button"
                    onClick={() => setShowAllMarkable(true)}
                    className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-2.5 py-0.5 text-[11px] font-medium cursor-pointer"
                  >
                    展开全部 {allMarkableTerms.length} 词
                  </button>
                ) : null}
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
};

export const VisualExplorer: React.FC<VisualExplorerProps> = ({
  session,
  entry,
  restore,
  columns,
  incognito,
  initialView,
  initialResultView,
  initialTerms,
  initialLabel,
  onDetail,
  onActor,
  onViewer,
  onSimilar,
  onLegacy,
  onSavedStills,
  onClearDeepLink,
}) => {
  const queryClient = useQueryClient();
  const stateKey = useMemo(
    () => ['visual-gallery-state', session, entry, incognito] as const,
    [session, entry, incognito],
  );

  const initialSnapshot = useMemo<ExplorerSnapshot | undefined>(
    () => (restore ? queryClient.getQueryData<ExplorerSnapshot>(stateKey) : undefined),
    // Read snapshot strictly once per session+entry mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [stateKey],
  );

  const cleanedInitialTerms = useMemo(
    () => (initialTerms ?? []).map((t) => t.trim()).filter(Boolean),
    [initialTerms],
  );
  const initialAsOrGroup = initialResultView === 'actors';

  const [view, setView] = useState<GalleryView>(
    initialSnapshot?.view ?? (initialView && isGalleryView(initialView) ? initialView : 'featured'),
  );
  const [query, setQuery] = useState<Selection>(() => {
    if (initialSnapshot) return cloneSelection(initialSnapshot.query);
    if (cleanedInitialTerms.length > 0) {
      return normalizeSelection({
        ...EMPTY_SELECTION,
        groups: initialAsOrGroup ? [cleanedInitialTerms] : cleanedInitialTerms.map((id) => [id]),
      });
    }
    return EMPTY_SELECTION;
  });
  const [focus, setFocus] = useState<string | undefined>(initialSnapshot?.focus);
  const [mode, setMode] = useState<'overview' | 'results'>(() => {
    if (initialSnapshot?.mode) return initialSnapshot.mode;
    if (initialSnapshot && hasSelection(initialSnapshot.query)) return 'results';
    if (cleanedInitialTerms.length > 0) return 'results';
    return 'overview';
  });
  const [resultView, setResultView] = useState<'actors' | 'photos'>(() => {
    if (initialSnapshot?.resultView) return initialSnapshot.resultView;
    if (initialResultView) return initialResultView;
    return 'photos';
  });
  const [actorSort, setActorSort] = useState<GalleryActorSort>(
    initialSnapshot?.actorSort ?? 'works',
  );
  const [actorsResp, setActorsResp] = useState<GalleryActorsResponse | null>(null);
  const [actorCards, setActorCards] = useState<GalleryActorCard[]>([]);
  const [actorsLoading, setActorsLoading] = useState(false);
  const [actorsLoadingMore, setActorsLoadingMore] = useState(false);
  const [actorsError, setActorsError] = useState<string | null>(null);
  const [maintenanceOpen, setMaintenanceOpen] = useState(false);
  const [showActorConditionBar, setShowActorConditionBar] = useState(false);
  const actorsReqSeqRef = useRef(0);
  const [activeCard, setActiveCard] = useState<ActiveCardMeta | null>(
    initialSnapshot?.activeCard ??
      (initialLabel?.trim()
        ? { id: 'initial-theme', name: initialLabel.trim(), personal: false, pinned: false, hidden: false }
        : null),
  );
  const [editingChannelId, setEditingChannelId] = useState<string | null>(
    initialSnapshot?.editingChannelId ?? null,
  );

  const [density, setDensity] = useState<keyof typeof themeGrids>(initialSnapshot?.density ?? 'auto');
  const [response, setResponse] = useState<BrowseResponse | null>(null);
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [managing, setManaging] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [missingFocusNotice, setMissingFocusNotice] = useState<string | null>(null);
  const [feedbackDiff, setFeedbackDiff] = useState<FeedbackDiff | null>(null);

  const [topPanel, setTopPanel] = useState<'none' | 'combinator' | 'search' | 'create'>(() =>
    !initialSnapshot && !initialAsOrGroup && cleanedInitialTerms.length >= 2 ? 'combinator' : 'none',
  );
  const [featuredSeed, setFeaturedSeed] = useState(0);
  const [combinatorFilter, setCombinatorFilter] = useState('');
  const [headerMenuOpen, setHeaderMenuOpen] = useState(false);
  const [prefsOpen, setPrefsOpen] = useState(false);
  const [orPicker, setOrPicker] = useState<OrPickerState>(null);
  const [saveDialog, setSaveDialog] = useState<{ open: boolean; kind: 'channel' | 'label' }>({
    open: false,
    kind: 'channel',
  });
  const [activePhotoId, setActivePhotoId] = useState<string | null>(null);
  const [refThumbs, setRefThumbs] = useState<Map<string, string>>(() => new Map());
  const [invalidRefIds, setInvalidRefIds] = useState<ReadonlySet<string>>(() => new Set());

  const headerMenuRef = useRef<HTMLDivElement | null>(null);
  const requestSeqRef = useRef(0);
  const browseAbortRef = useRef<AbortController | null>(null);
  const actorsAbortRef = useRef<AbortController | null>(null);
  const revisionRef = useRef<string | null>(null);
  const loadedScopeRef = useRef<string | null>(null);
  const [loadedScopeKey, setLoadedScopeKey] = useState<string | null>(null);
  const loadedActorsScopeRef = useRef<string | null>(null);
  const [loadedActorsScopeKey, setLoadedActorsScopeKey] = useState<string | null>(null);
  const failedBrowseRef = useRef<BrowseRunOpts | null>(null);

  const normalizedQuery = useMemo(() => normalizeSelection(query), [query]);
  const normalizedQueryKey = useMemo(() => JSON.stringify(normalizedQuery), [normalizedQuery]);
  const effectiveBrowseSeed =
    mode === 'overview' && view === 'featured' && featuredSeed > 0 ? featuredSeed : 0;
  const currentBrowseScopeKey = useMemo(
    () =>
      JSON.stringify([
        view,
        mode,
        normalizedQuery,
        focus ?? '',
        incognito,
        effectiveBrowseSeed,
      ]),
    [view, mode, normalizedQuery, focus, incognito, effectiveBrowseSeed],
  );
  const currentActorsScopeKey = useMemo(
    () => JSON.stringify([view, normalizedQueryKey, actorSort, incognito]),
    [view, normalizedQueryKey, actorSort, incognito],
  );
  const isCurrentBrowseLoaded = Boolean(response) && loadedScopeKey === currentBrowseScopeKey;
  const isBrowsePending = loading || (!isCurrentBrowseLoaded && !errorMessage);
  const isCurrentActorsLoaded = Boolean(actorsResp) && loadedActorsScopeKey === currentActorsScopeKey;
  const isActorsPending = actorsLoading || (!isCurrentActorsLoaded && !actorsError);
  const scrollYRef = useRef(initialSnapshot?.scrollY ?? 0);
  const overviewScrollRef = useRef(initialSnapshot?.overviewScrollY ?? 0);
  const anchorRef = useRef(initialSnapshot?.anchor);
  const returningRevision = useRef(initialSnapshot?.revision);
  const resultGrid = useRef<HTMLDivElement>(null);
  const pendingRestoreScrollRef = useRef<number | null>(
    initialSnapshot ? initialSnapshot.scrollY : null,
  );
  const initialLimitRef = useRef<number>(
    initialSnapshot ? Math.max(PAGE_SIZE, initialSnapshot.loadedCount) : PAGE_SIZE,
  );
  const stepHistoryRef = useRef<Selection[]>([]);
  const loadedCountRef = useRef(initialSnapshot?.loadedCount ?? PAGE_SIZE);
  const photosRef = useRef<Photo[]>([]);

  useEffect(() => {
    photosRef.current = photos;
    loadedCountRef.current = Math.max(PAGE_SIZE, photos.length);
  }, [photos]);

  useEffect(() => {
    const onScroll = () => {
      scrollYRef.current = typeof window !== 'undefined' ? window.scrollY : 0;
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  useEffect(() => {
    if (!headerMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (headerMenuRef.current && !headerMenuRef.current.contains(e.target as Node)) {
        setHeaderMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setHeaderMenuOpen(false);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [headerMenuOpen]);

  const persistSnapshot = useCallback(
    (override?: Partial<ExplorerSnapshot>) => {
      const next: ExplorerSnapshot = {
        density,
        view: override?.view ?? view,
        query: cloneSelection(override?.query ?? query),
        focus: override && 'focus' in override ? override.focus : focus,
        loadedCount: override?.loadedCount ?? loadedCountRef.current,
        scrollY:
          override?.scrollY ??
          (typeof window !== 'undefined' ? window.scrollY : scrollYRef.current),
        overviewScrollY: override?.overviewScrollY ?? overviewScrollRef.current,
        anchor: anchorRef.current,
        revision: revisionRef.current ?? undefined,
        mode: override?.mode ?? mode,
        resultView: override?.resultView ?? resultView,
        actorSort: override?.actorSort ?? actorSort,
        activeCard: override && 'activeCard' in override ? override.activeCard ?? null : activeCard,
        editingChannelId:
          override && 'editingChannelId' in override
            ? override.editingChannelId ?? null
            : editingChannelId,
      };
      queryClient.setQueryData<ExplorerSnapshot>(stateKey, next);
    },
    [queryClient, stateKey, view, query, focus, mode, resultView, actorSort, activeCard, editingChannelId, density],
  );

  useEffect(() => {
    persistSnapshot();
  }, [persistSnapshot]);

  useEffect(() => {
    return () => {
      browseAbortRef.current?.abort();
      actorsAbortRef.current?.abort();
      // The router can already have removed the gallery by cleanup time.
      // Preserve its last measured position, not the shorter detail page's scrollY.
      persistSnapshot({ scrollY: scrollYRef.current });
    };
  }, [persistSnapshot]);

  React.useLayoutEffect(() => {
    if (!response || !isCurrentBrowseLoaded || loading || pendingRestoreScrollRef.current === null) return;
    let top = pendingRestoreScrollRef.current;
    pendingRestoreScrollRef.current = null;
    const anchor = anchorRef.current;
    anchorRef.current = undefined;
    const changed = returningRevision.current && returningRevision.current !== response.revision;
    returningRevision.current = undefined;
    if (anchor && /^[a-f0-9]{32}$/.test(anchor.id)) {
      const photo = resultGrid.current?.querySelector<HTMLElement>(`[data-gallery-photo="${anchor.id}"]`);
      if (photo) {
        top = window.scrollY + photo.getBoundingClientRect().top - anchor.top;
      } else {
        top = 0;
        setMissingFocusNotice('返回时这张图已不在当前结果中，已从头显示。');
      }
    } else if (changed) {
      top = 0;
    }
    window.scrollTo({ top, behavior: 'instant' });
    scrollYRef.current = window.scrollY;
  }, [response, isCurrentBrowseLoaded, loading]);

  const termMap = useMemo(() => {
    const map = new Map<string, Term>();
    if (response) {
      for (const t of response.terms) map.set(t.id, t);
      for (const g of response.suggestions) {
        for (const t of g.terms) {
          if (!map.has(t.id)) map.set(t.id, t);
        }
      }
      for (const t of response.reduced) {
        if (!map.has(t.id)) map.set(t.id, t);
      }
    }
    return map;
  }, [response]);

  const editedSet = useMemo(() => new Set(response?.edited ?? []), [response?.edited]);
  const preferences = response?.preferences ?? DEFAULT_PREFERENCES;

  const clearStaleResults = useCallback((keepChrome = false) => {
    photosRef.current = [];
    revisionRef.current = null;
    loadedScopeRef.current = null;
    setLoadedScopeKey(null);
    setPhotos([]);
    setResponse((prev) =>
      keepChrome && prev
        ? {
            revision: '',
            tabs: prev.tabs,
            terms: prev.terms.map((t) => ({ ...t, count: 0 })),
            sections: [],
            photos: [],
            references: undefined,
            total: 0,
            works: 0,
            more: false,
            suggestions: [],
            message: '',
            preferences: prev.preferences,
            reduced: [],
            edited: [],
            suggested_name: '',
          }
        : null,
    );
    setRefThumbs(new Map());
    setInvalidRefIds(new Set());
    setActivePhotoId(null);
    setFeedbackDiff(null);
  }, []);

  const clearUnauthorizedGallery = useCallback(() => {
    ++requestSeqRef.current;
    ++actorsReqSeqRef.current;
    browseAbortRef.current?.abort();
    actorsAbortRef.current?.abort();
    clearStaleResults();
    loadedActorsScopeRef.current = null;
    setLoadedActorsScopeKey(null);
    setActorsResp(null);
    setActorCards([]);
    setLoading(false);
    setLoadingMore(false);
    setActorsLoading(false);
    setActorsLoadingMore(false);
    setActorsError('访问权限已更新，请重试。');
    setErrorMessage('访问权限已更新，旧画面已清理，请重试或调整条件。');
  }, [clearStaleResults]);

  const rebuildAuthorizedRefThumbs = useCallback(
    (res: BrowseResponse, activeRefs: readonly string[]): void => {
      if (activeRefs.length === 0) {
        setRefThumbs(new Map());
        setInvalidRefIds(new Set());
        return;
      }
      if (res.references !== undefined) {
        const authMap = new Map<string, string>();
        for (const p of res.references) {
          authMap.set(p.id, p.url);
        }
        const nextThumbs = new Map<string, string>();
        const nextInvalid = new Set<string>();
        for (const id of activeRefs) {
          const url = authMap.get(id);
          if (url) nextThumbs.set(id, url);
          else nextInvalid.add(id);
        }
        setRefThumbs(nextThumbs);
        setInvalidRefIds(nextInvalid);
        return;
      }
      const refSet = new Set(activeRefs);
      const next = new Map<string, string>();
      for (const p of res.photos) {
        if (refSet.has(p.id)) next.set(p.id, p.url);
      }
      for (const sec of res.sections) {
        for (const c of sec.cards) {
          for (const p of c.photos) {
            if (refSet.has(p.id) && !next.has(p.id)) next.set(p.id, p.url);
          }
        }
      }
      setRefThumbs(next);
      setInvalidRefIds(new Set());
    },
    [],
  );

  const runBrowse: (opts: BrowseRunOpts) => Promise<void> = useCallback(
    async (opts: BrowseRunOpts): Promise<void> => {
      browseAbortRef.current?.abort();
      const controller = new AbortController();
      browseAbortRef.current = controller;
      const seq = ++requestSeqRef.current;
      const normalized = normalizeSelection(opts.nextQuery);
      const effectiveSeed =
        opts.nextMode === 'overview' && opts.nextView === 'featured' && (opts.seed ?? 0) > 0
          ? opts.seed
          : undefined;
      const scopeKey = JSON.stringify([
        opts.nextView,
        opts.nextMode,
        normalized,
        opts.nextFocus ?? '',
        incognito,
        effectiveSeed ?? 0,
      ]);
      if (!opts.append && loadedScopeRef.current !== scopeKey) {
        clearStaleResults(true);
      }
      if (opts.append) {
        setLoadingMore(true);
      } else {
        setLoading(true);
      }
      failedBrowseRef.current = null;
      setErrorMessage(null);

      try {
        const retryDelays = [200, 450];
        let res!: BrowseResponse;
        for (let attempt = 0; ; attempt += 1) {
          try {
            res = await browseGallery(
              {
                view: opts.nextView,
                query: normalized,
                focus: opts.nextFocus,
                offset: opts.offset,
                limit: opts.limit,
                incognito,
                ...(effectiveSeed !== undefined ? { seed: effectiveSeed } : {}),
              },
              controller.signal,
            );
            break;
          } catch (attemptErr) {
            if (
              controller.signal.aborted ||
              seq !== requestSeqRef.current ||
              attempt >= retryDelays.length ||
              !isRetryableGalleryError(attemptErr)
            ) {
              throw attemptErr;
            }
            await new Promise<void>((resolve) => {
              const onAbort = () => {
                window.clearTimeout(timer);
                resolve();
              };
              const timer = window.setTimeout(() => {
                controller.signal.removeEventListener('abort', onAbort);
                resolve();
              }, retryDelays[attempt]);
              controller.signal.addEventListener('abort', onAbort, { once: true });
            });
            if (controller.signal.aborted || seq !== requestSeqRef.current) return;
          }
        }
        if (seq !== requestSeqRef.current || controller.signal.aborted) return;

        if (opts.append) {
          const revisionChanged =
            revisionRef.current !== null &&
            Boolean(res.revision) &&
            res.revision !== revisionRef.current;
          const refInvalidated =
            normalized.refs.length > 0 &&
            ((res.references !== undefined &&
              normalized.refs.some((id) => !res.references?.some((r) => r.id === id))) ||
              (res.total === 0 && res.photos.length === 0 && Boolean(res.message)));
          const permissionDropped =
            res.total === 0 && res.photos.length === 0 && photosRef.current.length > 0;

          if ((revisionChanged || refInvalidated || permissionDropped) && opts.allowRevisionReset !== false) {
            clearStaleResults();
            persistSnapshot({ loadedCount: PAGE_SIZE, scrollY: 0 });
            if (typeof window !== 'undefined') {
              window.scrollTo({ top: 0, behavior: 'auto' });
            }
            void runBrowse({
              nextView: opts.nextView,
              nextQuery: opts.nextQuery,
              nextFocus: opts.nextFocus,
              offset: 0,
              limit: PAGE_SIZE,
              append: false,
              nextMode: opts.nextMode,
              seed: effectiveSeed,
              allowRevisionReset: false,
            });
            return;
          }
        }

        loadedScopeRef.current = scopeKey;
        setLoadedScopeKey(scopeKey);
        revisionRef.current = res.revision ?? '';
        setResponse(res);
        if (opts.append) {
          const prev = photosRef.current;
          const seen = new Set(prev.map((p) => p.id));
          const merged = [...prev];
          for (const item of res.photos) {
            if (!seen.has(item.id)) {
              seen.add(item.id);
              merged.push(item);
            }
          }
          photosRef.current = merged;
          setPhotos(merged);
          rebuildAuthorizedRefThumbs(res, normalized.refs);
        } else {
          photosRef.current = res.photos;
          setPhotos(res.photos);
          rebuildAuthorizedRefThumbs(res, normalized.refs);
        }

        if (!opts.append && !opts.feedbackCompare && opts.nextMode === 'results' && opts.nextFocus) {
          const foundFocus = res.photos.some((p) => p.id === opts.nextFocus);
          if (!foundFocus) {
            setMissingFocusNotice(
              res.message || '原点击的画面已移除或当前无访问权限，未以其他画面替代。',
            );
          } else {
            setMissingFocusNotice(null);
          }
        } else if (!opts.append) {
          setMissingFocusNotice(null);
        }

        if (opts.feedbackCompare) {
          const diff = computeFeedbackDiff(
            opts.feedbackCompare.beforeIds,
            res.photos.map((p) => p.id),
          );
          setFeedbackDiff({
            termId: opts.feedbackCompare.termId,
            kind: opts.feedbackCompare.kind,
            addedCount: diff.addedCount,
            removedCount: diff.removedCount,
            message: opts.feedbackCompare.message,
          });
        }

      } catch (err) {
        if (seq !== requestSeqRef.current || controller.signal.aborted || isAbortError(err)) return;
        if (isPermissionError(err)) {
          clearUnauthorizedGallery();
          failedBrowseRef.current = opts;
          setErrorMessage('访问权限已更新，旧画面已清理，请重试或调整条件。');
        } else {
          failedBrowseRef.current = opts;
          setErrorMessage('画廊内容暂时无法读取，当前筛选条件已保留，请重试。');
        }
      } finally {
        if (seq === requestSeqRef.current) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [incognito, rebuildAuthorizedRefThumbs, clearStaleResults, clearUnauthorizedGallery, persistSnapshot],
  );

  // Trigger browse whenever view, normalized query, focus, mode, featuredSeed, or incognito changes.
  useEffect(() => {
    const limit = initialLimitRef.current;
    initialLimitRef.current = PAGE_SIZE;
    void runBrowse({
      nextView: view,
      nextQuery: query,
      nextFocus: focus,
      offset: 0,
      limit,
      append: false,
      nextMode: mode,
      seed: mode === 'overview' && view === 'featured' && featuredSeed > 0 ? featuredSeed : undefined,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, normalizedQueryKey, focus, mode, incognito, featuredSeed]);

  // Apply deep-linked initialTerms if they arrive dynamically while mounted.
  const appliedInitialTermsRef = useRef<string>(`${initialResultView ?? ''}:${cleanedInitialTerms.join(',')}`);
  useEffect(() => {
    const sig = `${initialResultView ?? ''}:${cleanedInitialTerms.join(',')}`;
    if (!cleanedInitialTerms.length || sig === appliedInitialTermsRef.current) return;
    appliedInitialTermsRef.current = sig;
    const asOr = initialResultView === 'actors';
    setQuery(
      normalizeSelection({
        ...EMPTY_SELECTION,
        groups: asOr ? [cleanedInitialTerms] : cleanedInitialTerms.map((id) => [id]),
      }),
    );
    setFocus(undefined);
    setMode('results');
    setResultView(initialResultView ?? 'photos');
    if (!asOr && cleanedInitialTerms.length >= 2) {
      setTopPanel('combinator');
    } else if (asOr) {
      setTopPanel('none');
    }
  }, [cleanedInitialTerms, initialResultView]);

  const updateQueryWithHistory = useCallback(
    (updater: (prev: Selection) => Selection, options?: { keepFocus?: boolean; enterResults?: boolean }) => {
      setQuery((prev) => {
        const next = updater(prev);
        if (JSON.stringify(normalizeSelection(prev)) !== JSON.stringify(normalizeSelection(next))) {
          stepHistoryRef.current = [...stepHistoryRef.current.slice(-11), cloneSelection(prev)];
        }
        return next;
      });
      if (!options?.keepFocus) {
        setFocus(undefined);
      }
      setFeedbackDiff(null);
      if (options?.enterResults !== false) {
        setMode('results');
      }
    },
    [],
  );

  const handleStepBack = useCallback(() => {
    const prev = stepHistoryRef.current.pop();
    if (!prev) {
      setQuery(EMPTY_SELECTION);
      setFocus(undefined);
      setMode('overview');
      return;
    }
    setQuery(prev);
    setFocus(undefined);
    setMode(hasSelection(prev) ? 'results' : 'overview');
  }, []);

  const handleSelectTab = useCallback((nextTabId: string) => {
    if (!isGalleryView(nextTabId)) return;
    setView(nextTabId);
    setMode('overview');
    setQuery(EMPTY_SELECTION);
    setFocus(undefined);
    setActiveCard(null);
    setEditingChannelId(null);
    setFeedbackDiff(null);
    setMissingFocusNotice(null);
    setTopPanel('none');
    stepHistoryRef.current = [];
  }, []);

  const handleOpenCard = useCallback(
    (card: Card, clickedPhoto?: Photo) => {
      overviewScrollRef.current = typeof window !== 'undefined' ? window.scrollY : 0;
      const nextQuery = cloneSelection(card.query);
      stepHistoryRef.current = [];
      setQuery(nextQuery);
      setFocus(clickedPhoto?.id);
      setActiveCard({
        id: card.id,
        name: card.name,
        personal: card.personal,
        pinned: card.pinned,
        hidden: card.hidden,
      });
      setEditingChannelId(null);
      setFeedbackDiff(null);
      const preferActors = view === 'outfit' || view === 'look' || view === 'state';
      setResultView(preferActors && !nextQuery.actor ? 'actors' : 'photos');
      setMode('results');
      if (typeof window !== 'undefined') {
        window.scrollTo({ top: 0, behavior: 'auto' });
      }

      if (!incognito && !preferences.paused) {
        void manageGallery({
          op: 'visit',
          card: card.id,
          query: normalizeSelection(nextQuery),
          event: createVisitEventId(),
          incognito,
        }).catch(() => {
          // Visit logging must never block browsing.
        });
      }
    },
    [incognito, preferences.paused],
  );

  const handleReturnOverview = useCallback(() => {
    const targetY = overviewScrollRef.current;
    pendingRestoreScrollRef.current = targetY;
    appliedInitialTermsRef.current = '';
    setMode('overview');
    setQuery(EMPTY_SELECTION);
    setFocus(undefined);
    setActiveCard(null);
    setEditingChannelId(null);
    setFeedbackDiff(null);
    setMissingFocusNotice(null);
    setTopPanel('none');
    stepHistoryRef.current = [];
    onClearDeepLink?.();
  }, [onClearDeepLink]);

  const runManage = useCallback(
    async (
      req: Omit<ManageRequest, 'incognito'>,
      opts?: {
        refreshLimit?: number;
        feedbackCompare?: { termId: string; kind: 'positive' | 'negative'; beforeIds: string[] };
      },
    ) => {
      setManaging(true);
      setStatusNotice(null);
      try {
        const res = await manageGallery({ ...req, incognito });
        if (res.message && !opts?.feedbackCompare) {
          setStatusNotice(res.message);
        }
        await runBrowse({
          nextView: view,
          nextQuery: query,
          nextFocus: focus,
          offset: 0,
          limit: opts?.refreshLimit ?? Math.max(PAGE_SIZE, photos.length),
          append: false,
          nextMode: mode,
          seed: effectiveBrowseSeed || undefined,
          feedbackCompare: opts?.feedbackCompare
            ? { ...opts.feedbackCompare, message: res.message || '' }
            : undefined,
        });
        return res;
      } catch (error) {
        if (isPermissionError(error)) {
          clearUnauthorizedGallery();
          setStatusNotice('查看权限已变化，请重新打开画廊。');
        } else {
          setStatusNotice('操作未完成，当前筛选已保留。请刷新后重试。');
        }
        return null;
      } finally {
        setManaging(false);
      }
    },
    [incognito, runBrowse, view, query, focus, photos.length, mode, effectiveBrowseSeed, clearUnauthorizedGallery],
  );

  const handlePinCard = useCallback(
    (card: Card) => {
      void runManage({
        op: 'pin',
        card: card.id,
        query: normalizeSelection(card.query),
        name: card.name,
        value: !card.pinned,
      });
    },
    [runManage],
  );

  const handleEditChannel = useCallback((card: Card) => {
    overviewScrollRef.current = typeof window !== 'undefined' ? window.scrollY : 0;
    setQuery(cloneSelection(card.query));
    setFocus(undefined);
    setActiveCard({
      id: card.id,
      name: card.name,
      personal: card.personal,
      pinned: card.pinned,
      hidden: card.hidden,
    });
    setEditingChannelId(card.id);
    setMode('results');
    if (typeof window !== 'undefined') {
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
  }, []);

  const handleRenameChannel = useCallback(
    (card: Card, nextName: string) => {
      void runManage({
        op: 'rename',
        card: card.id,
        name: nextName,
      });
    },
    [runManage],
  );

  const handleToggleHideCard = useCallback(
    (card: Card) => {
      void runManage({
        op: 'hide',
        card: card.id,
        query: normalizeSelection(card.query),
        value: !card.hidden,
      });
    },
    [runManage],
  );

  const handleDeleteCard = useCallback(
    (card: Card) => {
      void runManage({
        op: 'delete',
        card: card.id,
      });
    },
    [runManage],
  );

  const handleSaveRule = useCallback(
    async (kind: 'channel' | 'label', name: string) => {
      const normalized = normalizeSelection(query);
      const res = await runManage({
        op: kind === 'channel' ? 'save' : 'label',
        card: kind === 'channel' && editingChannelId ? editingChannelId : undefined,
        name,
        query: normalized,
      });
      if (res) {
        setSaveDialog((prev) => ({ ...prev, open: false }));
        if (kind === 'channel') {
          setEditingChannelId(null);
        }
      }
    },
    [query, runManage, editingChannelId],
  );

  const handleFeedback = useCallback(
    (kind: 'positive' | 'negative', termId: string, photoId: string) => {
      const beforeIds = photos.map((p) => p.id);
      void runManage(
        {
          op: kind,
          term: termId,
          photo: photoId,
        },
        {
          feedbackCompare: { termId, kind, beforeIds },
        },
      );
    },
    [photos, runManage],
  );

  const handleUndoTerm = useCallback(
    (termId: string) => {
      setFeedbackDiff(null);
      void runManage({ op: 'undo', term: termId });
    },
    [runManage],
  );

  const handleResetTerm = useCallback(
    (termId: string) => {
      setFeedbackDiff(null);
      void runManage({ op: 'reset', term: termId });
    },
    [runManage],
  );

  const handleReduceTerm = useCallback(
    (termId: string, value: boolean) => {
      void runManage({ op: 'reduce', term: termId, value });
    },
    [runManage],
  );

  const handleToggleLike = useCallback(
    (photo: Photo) => {
      void runManage({ op: 'like', photo: photo.id, value: !photo.liked });
    },
    [runManage],
  );

  const handleMarkTag = useCallback(
    (termId: string, photoId: string, value: boolean, subject?: number) => {
      void runManage({
        op: 'mark',
        term: termId,
        photo: photoId,
        value,
        ...(subject !== undefined ? { subject } : {}),
      });
    },
    [runManage],
  );

  const handleRemoveInvalidRefs = useCallback(() => {
    if (invalidRefIds.size === 0) return;
    updateQueryWithHistory(
      (prev) =>
        normalizeSelection({
          ...cloneSelection(prev),
          refs: prev.refs.filter((id) => !invalidRefIds.has(id)),
        }),
      { enterResults: true },
    );
  }, [invalidRefIds, updateQueryWithHistory]);

  const handleReplaceRef = useCallback(
    (refId: string) => {
      const nextQuery = removeRefPhoto(query, refId);
      const stillHas = hasSelection(nextQuery);
      updateQueryWithHistory(() => nextQuery, { enterResults: stillHas });
      setStatusNotice('已移除失效参考图，可在画面菜单选「用作参考图」补选。');
      if (!stillHas) {
        setMode('overview');
      }
    },
    [query, updateQueryWithHistory],
  );

  const handleToggleRefPhoto = useCallback(
    (photo: Photo) => {
      if (query.refs.includes(photo.id)) {
        updateQueryWithHistory((prev) => removeRefPhoto(prev, photo.id));
        return;
      }
      const res = addRefPhoto(query, photo.id);
      if (res.limitReached) {
        setStatusNotice(`最多同时选择 ${MAX_REFS} 张参考图，请先移除一张。`);
        return;
      }
      setRefThumbs((prev) => {
        const next = new Map(prev);
        next.set(photo.id, photo.url);
        return next;
      });
      updateQueryWithHistory(() => res.next);
    },
    [query, updateQueryWithHistory],
  );

  const handleLoadMore = useCallback(() => {
    if (loadingMore || loading || !response?.more) return;
    void runBrowse({
      nextView: view,
      nextQuery: query,
      nextFocus: focus,
      offset: photos.length,
      limit: PAGE_SIZE,
      append: true,
      nextMode: mode,
    });
  }, [loadingMore, loading, response?.more, runBrowse, view, query, focus, photos.length, mode]);

  const handleOpenViewer = useCallback(
    (index: number) => {
      persistSnapshot();
      const enriched = photos.map((p) => ({
        ...p,
        resolved_terms: resolveExpressivePhotoTerms(p.tags, termMap),
      }));
      onViewer(enriched, index);
    },
    [photos, termMap, persistSnapshot, onViewer],
  );

  const handleOpenDetail = useCallback(
    (photo: Photo) => {
      scrollYRef.current = window.scrollY;
      const selected = resultGrid.current?.querySelector<HTMLElement>(`[data-gallery-photo="${photo.id}"]`);
      anchorRef.current = selected ? { id: photo.id, top: selected.getBoundingClientRect().top } : undefined;
      persistSnapshot({ scrollY: scrollYRef.current });
      onDetail(photo.metadata_id);
    },
    [persistSnapshot, onDetail],
  );

  const handleOpenSimilar = useCallback(
    (photo: Photo) => {
      persistSnapshot();
      onSimilar(photo.url);
    },
    [persistSnapshot, onSimilar],
  );

  const closeOrPicker = useCallback(() => setOrPicker(null), []);
  const closeSaveDialog = useCallback(
    () => setSaveDialog((prev) => ({ ...prev, open: false })),
    [],
  );
  const closePrefs = useCallback(() => setPrefsOpen(false), []);
  const closePhotoAction = useCallback(() => setActivePhotoId(null), []);

  const activePhotoIndex = activePhotoId ? photos.findIndex((p) => p.id === activePhotoId) : -1;
  const activePhoto = activePhotoIndex >= 0 ? photos[activePhotoIndex] : null;

  const singleActiveTermId = getSingleActiveTermId(query);
  const singleActiveEdited = singleActiveTermId ? editedSet.has(singleActiveTermId) : false;
  const conflicts = useMemo(() => findConflicts(query), [query]);
  const visibleSections = useMemo(
    () => (response?.sections ?? []).filter((sec) => sec.cards.length > 0),
    [response?.sections],
  );
  const tabsRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const nav = tabsRef.current;
    if (!nav) return;
    const reveal = () => {
      const selected = nav.querySelector<HTMLElement>('[aria-current="page"]');
      if (!selected) return;
      const outer = nav.getBoundingClientRect();
      const inner = selected.getBoundingClientRect();
      if (inner.right > outer.right) nav.scrollLeft += inner.right - outer.right;
      if (inner.left < outer.left) nav.scrollLeft -= outer.left - inner.left;
    };
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [view, mode, response?.tabs]);

  const coverage = response?.coverage;
  const [reviewText, setReviewText] = useState('');
  const [reviewing, setReviewing] = useState(false);
  const reviewBusy = useRef(false);
  const reviewExisting = async (first = false) => {
    if (incognito || !response?.can_review || reviewBusy.current) return;
    reviewBusy.current = true;
    const startSeq = requestSeqRef.current;
    setReviewing(true);
    setReviewText(first ? '正在本机分析没有索引的作品…' : '正在核对本机已有的图像索引…');
    try {
      const data = await transport.request<{ok:boolean; reason:string; tagged:number; labeled:number; remaining:number; other_space?:boolean}>(
        first ? '/api/v1/gallery/first-pictures' : '/api/v1/gallery/tag-existing',
        {method:'POST', body:JSON.stringify(first ? {} : {review:true,limit:192})});
      if (startSeq !== requestSeqRef.current) return;
      if (!data.ok) {
        setReviewText(data.reason || '此时无法核对，已有主题仍可查看。');
        return;
      }
      const summary = data.tagged
        ? '本批核对 ' + data.tagged + ' 张，' + data.labeled + ' 张有明确主题。' +
          (data.remaining ? '还有候选可继续核对。' : '')
        : first ? '没有可新增的作品。已有记录的作品会跳过。'
          : '没有可继续核对的同模型索引。未分析的画面仍可在「未归类」浏览。';
      setReviewText(summary + (data.other_space ? ' 其他模型的旧索引已保留，需用对应模型核对。' : ''));
      if (data.tagged) await runBrowse({nextView:view,nextQuery:query,nextFocus:focus,
        offset:0,limit:PAGE_SIZE,append:false,nextMode:mode,seed:effectiveBrowseSeed || undefined});
    } catch {
      if (startSeq === requestSeqRef.current) setReviewText('暂时无法确认本批结果。请先刷新查看，不会自动重试。');
    } finally {
      reviewBusy.current = false;
      setReviewing(false);
    }
  };
  const browsingCollection = (singleActiveTermId === 'without-theme' || singleActiveTermId === 'all-stills')
    && !query.actor && !query.exclude_actor && !query.text && !query.refs.length && !query.exclude.length;
  const showCollection = (term: string) => {
    overviewScrollRef.current = window.scrollY;
    setActiveCard(null);
    setEditingChannelId(null);
    stepHistoryRef.current = [];
    setResultView('photos');
    updateQueryWithHistory(() => ({ ...EMPTY_SELECTION, groups: [[term]] }));
    window.scrollTo({ top: 0 });
  };
  const showingResults = mode === 'results' || hasSelection(query);
  const canUseActorWall = showingResults && !browsingCollection && !query.actor;
  const effectiveResultView: 'actors' | 'photos' = canUseActorWall ? resultView : 'photos';

  // 处于画廊次级结果态时，通知顶栏启用 `<` 返回按钮，并拦截返回先退回画廊主页。
  useEffect(() => {
    const win = window as unknown as { __averaSubViewDepth?: number };
    const depth = showingResults ? 1 : 0;
    win.__averaSubViewDepth = depth;
    window.dispatchEvent(new CustomEvent('avera:subview-depth', { detail: { depth } }));
    return () => {
      win.__averaSubViewDepth = 0;
      window.dispatchEvent(new CustomEvent('avera:subview-depth', { detail: { depth: 0 } }));
    };
  }, [showingResults]);

  useEffect(() => {
    if (!showingResults) return;
    const onNavBack = (ev: Event) => {
      ev.preventDefault();
      if (stepHistoryRef.current.length > 0) {
        handleStepBack();
      } else {
        handleReturnOverview();
      }
    };
    window.addEventListener('avera:nav-back', onNavBack);
    return () => window.removeEventListener('avera:nav-back', onNavBack);
  }, [showingResults, handleStepBack, handleReturnOverview]);

  const primaryFeedbackTermId = useMemo(() => {
    if (!showingResults || effectiveResultView !== 'photos') return null;
    if (
      !singleActiveTermId ||
      singleActiveTermId === 'all-stills' ||
      singleActiveTermId === 'without-theme'
    ) {
      return null;
    }
    const term = termMap.get(singleActiveTermId);
    if (term && term.markable === false) return null;
    return singleActiveTermId;
  }, [showingResults, effectiveResultView, singleActiveTermId, termMap]);

  const loadActorWall = useCallback(
    async (offset: number, append: boolean) => {
      actorsAbortRef.current?.abort();
      const controller = new AbortController();
      actorsAbortRef.current = controller;
      const seq = ++actorsReqSeqRef.current;
      const scopeKey = currentActorsScopeKey;
      if (!append) {
        loadedActorsScopeRef.current = null;
        setLoadedActorsScopeKey(null);
        setActorsResp(null);
        setActorCards([]);
      }
      if (append) setActorsLoadingMore(true);
      else setActorsLoading(true);
      setActorsError(null);
      try {
        const retryDelays = [200, 450];
        let res!: GalleryActorsResponse;
        for (let attempt = 0; ; attempt += 1) {
          try {
            res = await fetchGalleryActors(
              {
                query: normalizeSelection(query),
                sort: actorSort,
                offset,
                limit: 24,
                incognito,
              },
              controller.signal,
            );
            break;
          } catch (attemptErr) {
            if (
              controller.signal.aborted ||
              seq !== actorsReqSeqRef.current ||
              attempt >= retryDelays.length ||
              !isRetryableGalleryError(attemptErr)
            ) {
              throw attemptErr;
            }
            await new Promise<void>((resolve) => {
              const onAbort = () => {
                window.clearTimeout(timer);
                resolve();
              };
              const timer = window.setTimeout(() => {
                controller.signal.removeEventListener('abort', onAbort);
                resolve();
              }, retryDelays[attempt]);
              controller.signal.addEventListener('abort', onAbort, { once: true });
            });
            if (controller.signal.aborted || seq !== actorsReqSeqRef.current) return;
          }
        }
        if (seq !== actorsReqSeqRef.current || controller.signal.aborted) return;
        loadedActorsScopeRef.current = scopeKey;
        setLoadedActorsScopeKey(scopeKey);
        setActorsResp(res);
        setActorCards((prev) => {
          if (!append) return res.items;
          const seen = new Set(prev.map((x) => `${x.actor_id}:${x.name}`));
          const merged = [...prev];
          for (const item of res.items) {
            const k = `${item.actor_id}:${item.name}`;
            if (!seen.has(k)) {
              seen.add(k);
              merged.push(item);
            }
          }
          return merged;
        });
      } catch (err) {
        if (seq !== actorsReqSeqRef.current || controller.signal.aborted || isAbortError(err)) return;
        if (isPermissionError(err)) return clearUnauthorizedGallery();
        setActorsError('演员造型墙暂时无法加载，请重试或切换「全部剧照」。');
      } finally {
        if (seq === actorsReqSeqRef.current) {
          setActorsLoading(false);
          setActorsLoadingMore(false);
        }
      }
    },
    [currentActorsScopeKey, query, actorSort, incognito, clearUnauthorizedGallery],
  );

  useEffect(() => {
    if (effectiveResultView !== 'actors') return;
    void loadActorWall(0, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveResultView, view, normalizedQueryKey, actorSort, incognito]);

  const combinatorMatrix = useMemo(() => {
    const allTerms = response?.terms ?? [];
    const selectedIds = new Set(query.groups.flat());
    const byGroup = new Map<string, Term[]>();
    for (const t of allTerms) {
      if (t.id === 'all-stills' || t.id === 'without-theme') continue;
      if (t.count <= 0 && !selectedIds.has(t.id)) continue;
      if (combinatorFilter.trim() && !matchesTermSearch(t, combinatorFilter)) continue;
      const g = (t.group || 'other').trim();
      const list = byGroup.get(g);
      if (list) list.push(t);
      else byGroup.set(g, [t]);
    }
    const orderedKeys = [
      ...GALLERY_GROUP_ORDER.filter((k) => byGroup.has(k)),
      ...[...byGroup.keys()].filter((k) => !(GALLERY_GROUP_ORDER as readonly string[]).includes(k)),
    ];
    return orderedKeys.map((key) => ({
      key,
      label: galleryGroupLabel(key),
      terms: (byGroup.get(key) ?? []).sort((a, b) => b.count - a.count),
    }));
  }, [response?.terms, query.groups, combinatorFilter]);

  const displaySections = isCurrentBrowseLoaded ? visibleSections : [];
  const displayPhotos = isCurrentBrowseLoaded ? photos : [];
  const displayActorCards = isCurrentActorsLoaded ? actorCards : [];
  const canShowEmpty = isCurrentBrowseLoaded && !loading && !errorMessage;
  const canShowActorsEmpty = isCurrentActorsLoaded && !actorsLoading && !actorsError;
  const suggestedSaveName =
    (editingChannelId && activeCard?.name) ||
    response?.suggested_name ||
    formatSelectionParts(query, termMap).slice(0, 2).join(' · ') ||
    '';

  return (
    <section className="space-y-4 min-w-0">
      {/* 统一高级玻璃顶栏：一行收束标题/分类/搜索/新建/密度/更多，彻底告别杂乱多层 */}
      <header className="glass-card edge-light-subtle rounded-2xl px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 min-w-0">
        <div className="flex items-center gap-2.5 min-w-0 flex-1">
          {showingResults ? (
            <>
              <button
                type="button"
                onClick={handleReturnOverview}
                aria-label="返回画廊分区"
                className="inline-flex items-center gap-1 rounded-full bg-white/[0.06] hover:bg-[var(--soft)] border border-white/[0.1] px-2.5 py-1 text-xs text-[var(--text-primary)] shrink-0 cursor-pointer transition-colors"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                <span>返回</span>
              </button>
              {activeCard ? (
                <h2 className="text-base sm:text-lg font-bold text-white tracking-tight truncate">
                  {activeCard.name}
                </h2>
              ) : null}
            </>
          ) : (
            <div className="flex items-center gap-3 min-w-0 flex-1">
              <h1 className="text-lg sm:text-xl font-bold text-white tracking-tight shrink-0">视觉画廊</h1>
              <span className="hidden sm:inline-block h-4 w-px bg-white/10 shrink-0" aria-hidden="true" />
              <nav ref={tabsRef} aria-label="视觉画廊分类" className="flex items-center gap-1 overflow-x-auto no-scrollbar py-0.5 min-w-0">
                {response?.tabs && response.tabs.length > 0 ? (
                  response.tabs.map((tab) => {
                    const active = !showingResults && view === tab.id;
                    return (
                      <button
                        key={tab.id}
                        aria-current={active ? 'page' : undefined}
                        type="button"
                        onClick={() => handleSelectTab(tab.id)}
                        className={`shrink-0 rounded-full px-3 py-1 text-xs font-medium transition-all cursor-pointer ${
                          active
                            ? 'bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.45)] text-[var(--ink)] shadow-[0_2px_10px_rgba(var(--accent-rgb),0.18)]'
                            : 'border border-transparent text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06]'
                        }`}
                      >
                        {tab.name}
                      </button>
                    );
                  })
                ) : loading ? (
                  <div className="flex items-center gap-1.5">
                    {[0, 1, 2, 3, 4].map((idx) => (
                      <span
                        key={idx}
                        className="h-6 w-12 rounded-full bg-white/[0.06] animate-pulse"
                      />
                    ))}
                  </div>
                ) : null}
              </nav>
            </div>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {!showingResults && displaySections.length > 0 ? (
            <div
              role="group"
              aria-label="主题卡片大小"
              className="hidden xl:flex items-center gap-0.5 rounded-full bg-white/[0.04] border border-white/[0.08] p-0.5 text-[11px] mr-1"
            >
              {([['large', '大图'], ['auto', '自适应'], ['compact', '紧凑']] as const).map(([id, name]) => (
                <button
                  key={id}
                  type="button"
                  aria-pressed={density === id}
                  onClick={() => setDensity(id)}
                  className="px-2.5 py-0.5 rounded-full cursor-pointer text-[var(--text-dim)] hover:text-white aria-pressed:bg-[var(--soft)] aria-pressed:text-[var(--ink)] aria-pressed:font-medium transition-colors"
                >
                  {name}
                </button>
              ))}
            </div>
          ) : null}

          <button
            type="button"
            aria-label="自由组合多个视觉元素筛选"
            aria-expanded={topPanel === 'combinator'}
            onClick={() => setTopPanel((p) => (p === 'combinator' ? 'none' : 'combinator'))}
            className={`inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-xs border transition-colors cursor-pointer ${
              topPanel === 'combinator' || query.groups.length >= 2
                ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold shadow-[0_2px_10px_rgba(var(--accent-rgb),0.16)]'
                : 'bg-white/[0.05] hover:bg-white/[0.09] border-white/[0.1] text-white/90'
            }`}
          >
            <SlidersHorizontal className="w-3.5 h-3.5" />
            <span>
              组合筛选{query.groups.length > 0 ? ` (${query.groups.length})` : ''}
            </span>
          </button>

          <button
            type="button"
            aria-label="搜索画面或完整词表"
            aria-expanded={topPanel === 'search'}
            onClick={() => setTopPanel((p) => (p === 'search' ? 'none' : 'search'))}
            className={`inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-xs border transition-colors cursor-pointer ${
              topPanel === 'search'
                ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium'
                : 'bg-white/[0.05] hover:bg-white/[0.09] border-white/[0.1] text-white/90'
            }`}
          >
            <Search className="w-3.5 h-3.5" />
            <span>搜索</span>
          </button>

          <button
            type="button"
            aria-label="用一句话或参考图创建"
            aria-expanded={topPanel === 'create'}
            onClick={() => setTopPanel((p) => (p === 'create' ? 'none' : 'create'))}
            className={`inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-xs border transition-colors cursor-pointer ${
              topPanel === 'create'
                ? 'bg-[var(--accent)] border-transparent text-[var(--on-accent)] font-semibold'
                : 'bg-white/[0.05] hover:bg-white/[0.09] border-white/[0.1] text-white/90'
            }`}
          >
            <Plus className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">新建</span>
          </button>

          <div ref={headerMenuOpen ? headerMenuRef : undefined} className="relative">
            <button
              type="button"
              aria-label="更多入口与偏好控制"
              aria-expanded={headerMenuOpen}
              onClick={() => setHeaderMenuOpen((v) => !v)}
              className="inline-flex items-center justify-center w-8 h-8 rounded-full bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.1] text-[var(--text-dim)] hover:text-white cursor-pointer transition-colors"
            >
              <MoreHorizontal className="w-4 h-4" />
            </button>

            {headerMenuOpen ? (
              <div className="absolute right-0 top-full mt-1.5 z-40 w-48 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-1.5 shadow-2xl space-y-0.5 text-xs text-[var(--text-primary)]">
                <button
                  type="button"
                  onClick={() => {
                    setHeaderMenuOpen(false);
                    onSavedStills();
                  }}
                  className="w-full text-left px-2.5 py-2 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
                >
                  <Heart className="w-3.5 h-3.5 text-[var(--ink)]" /> 剧照收藏
                </button>
                {response?.can_review && !incognito ? (
                  <button
                    type="button"
                    onClick={() => {
                      setHeaderMenuOpen(false);
                      setMaintenanceOpen(true);
                    }}
                    className="w-full text-left px-2.5 py-2 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
                  >
                    <RefreshCw className="w-3.5 h-3.5 text-[var(--ink)]" /> 主题补齐与校正
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => {
                    setHeaderMenuOpen(false);
                    setPrefsOpen(true);
                  }}
                  className="w-full text-left px-2.5 py-2 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 cursor-pointer"
                >
                  <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 偏好与记录
                </button>
                <div className="my-1 border-t border-white/[0.08]" />
                <button
                  type="button"
                  onClick={() => {
                    setHeaderMenuOpen(false);
                    onLegacy();
                  }}
                  className="w-full text-left px-2.5 py-2 rounded-lg hover:bg-[var(--soft)] inline-flex items-center gap-2 text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  <Layers className="w-3.5 h-3.5" /> 旧版视觉频道
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </header>

      {/* 自由组合筛选面板（XX 与 XX 与 XX） */}
      {topPanel === 'combinator' ? (
        <div className="glass-card edge-light rounded-2xl p-3.5 sm:p-4 space-y-3.5">
          {/* 顶部实时公式栏 */}
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-white/[0.08]">
            <div className="flex flex-wrap items-center gap-1.5 min-w-0 flex-1 text-xs">
              <span className="text-[11px] font-semibold text-[var(--ink)] shrink-0 mr-1">
                组合条件
              </span>
              {query.groups.length > 0 ? (
                query.groups.map((grp, grpIdx) => (
                  <React.Fragment key={`comb-grp-${grpIdx}-${grp.join('|')}`}>
                    {grpIdx > 0 ? (
                      <span className="px-1 text-[11px] font-semibold text-[var(--gold)]">与</span>
                    ) : null}
                    <span className="inline-flex items-center gap-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] px-2.5 py-1 text-xs font-medium text-[var(--ink)]">
                      <span>{grp.map((id) => resolveTermName(termMap, id)).join(' 或 ')}</span>
                      <button
                        type="button"
                        aria-label={`移除条件 ${grp.map((id) => resolveTermName(termMap, id)).join('或')}`}
                        onClick={() => {
                          updateQueryWithHistory((prev) => removeGroup(prev, grpIdx), {
                            enterResults: true,
                          });
                        }}
                        className="p-0.5 rounded-full hover:bg-white/15 cursor-pointer"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </span>
                  </React.Fragment>
                ))
              ) : (
                <span className="text-xs text-[var(--text-dim)]">
                  点选下方任意多个元素，自由叠加「XX 与 XX 与 XX」同时满足的画面
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2 shrink-0 text-xs">
              {query.groups.length > 0 && isCurrentBrowseLoaded && response ? (
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                  共 <strong className="text-white">{response.total}</strong> 张画面 ·{' '}
                  <strong className="text-white">{response.works}</strong> 部作品
                </span>
              ) : null}
              {query.groups.length > 0 ? (
                <>
                  <button
                    type="button"
                    disabled={managing}
                    onClick={() => setSaveDialog({ open: true, kind: 'channel' })}
                    className="rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-3 py-1 text-[11px] font-semibold hover:brightness-110 cursor-pointer"
                  >
                    存为频道
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      updateQueryWithHistory(() => EMPTY_SELECTION, { enterResults: false });
                      setActiveCard(null);
                      setEditingChannelId(null);
                    }}
                    className="rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] px-2.5 py-1 text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer"
                  >
                    清空
                  </button>
                </>
              ) : null}
              <button
                type="button"
                aria-label="收起组合筛选"
                onClick={() => setTopPanel('none')}
                className="p-1 rounded-full text-[var(--text-dim)] hover:text-white hover:bg-white/[0.08] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          {/* 快捷过滤元素名 */}
          <div className="flex items-center gap-2">
            <div className="relative w-full sm:w-64">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={combinatorFilter}
                onChange={(e) => setCombinatorFilter(e.target.value)}
                placeholder="快速过滤元素（如 黑丝、办公室、眼镜…）"
                className="w-full pl-8 pr-7 py-1.5 rounded-full bg-[var(--bg-root)]/70 border border-white/[0.1] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
              />
              {combinatorFilter ? (
                <button
                  type="button"
                  aria-label="清除元素过滤"
                  onClick={() => setCombinatorFilter('')}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              ) : null}
            </div>
          </div>

          {/* 6 维元素矩阵 */}
          {combinatorMatrix.length > 0 ? (
            <div className="space-y-2.5 max-h-[42vh] overflow-y-auto pr-1">
              {combinatorMatrix.map((row) => (
                <div key={row.key} className="flex flex-col sm:flex-row sm:items-start gap-1.5 sm:gap-3">
                  <span className="shrink-0 sm:w-12 pt-1 text-[11px] font-semibold text-[var(--text-dim)]">
                    {row.label}
                  </span>
                  <div className="flex flex-wrap gap-1.5 flex-1 min-w-0">
                    {row.terms.map((term) => {
                      const active = query.groups.some((g) => g.includes(term.id));
                      return (
                        <button
                          key={term.id}
                          type="button"
                          disabled={managing}
                          aria-pressed={active}
                          onClick={() => {
                            setActiveCard(null);
                            setResultView('photos');
                            updateQueryWithHistory((prev) => toggleStandaloneTerm(prev, term.id), {
                              enterResults: true,
                            });
                          }}
                          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs border transition-colors cursor-pointer ${
                            active
                              ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold'
                              : 'bg-white/[0.04] border-white/[0.08] text-white/85 hover:bg-white/[0.1] hover:text-white'
                          }`}
                        >
                          <span>{term.name}</span>
                          {term.count > 0 ? (
                            <span className="text-[10px] opacity-60 tabular-nums">{term.count}</span>
                          ) : null}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="py-4 text-center text-xs text-[var(--text-dim)]">
              {combinatorFilter.trim() ? '没有找到匹配的元素，试试换个关键词。' : '暂无可组合的视觉元素。'}
            </div>
          )}
        </div>
      ) : null}

      {/* 搜索或＋创建面板 */}
      {topPanel === 'search' || topPanel === 'create' ? (
        <SearchAndCreateBar
          mode={topPanel}
          initialText={query.text}
          terms={response?.terms ?? []}
          query={query}
          refThumbs={refThumbs}
          invalidRefIds={invalidRefIds}
          busy={loading || managing}
          onClose={() => setTopPanel('none')}
          onSubmitText={(text) => {
            updateQueryWithHistory((prev) => setQueryText(prev, text));
          }}
          onAddAnd={(termId) => updateQueryWithHistory((prev) => addTermAnd(prev, termId))}
          onStartOrForUnselected={(termId) => setOrPicker({ mode: 'choose-target-group', termId })}
          onExcludeTerm={(termId) => updateQueryWithHistory((prev) => addExcludeTerm(prev, termId))}
          onRemoveRef={(refId) => updateQueryWithHistory((prev) => removeRefPhoto(prev, refId))}
          onReplaceRef={handleReplaceRef}
          onOpenSave={(kind) => setSaveDialog({ open: true, kind })}
        />
      ) : null}

      {/* 状态与操作反馈条 */}
      {statusNotice ? (
        <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke-hi)] px-3 py-2 flex items-center justify-between gap-2 text-xs text-[var(--text-primary)]">
          <span>{statusNotice}</span>
          <button
            type="button"
            aria-label="关闭提示"
            onClick={() => setStatusNotice(null)}
            className="text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      ) : null}

      {/* 错误重试条（不清空当前条件） */}
      {errorMessage ? (
        <div
          role="alert"
          className="rounded-xl bg-[var(--bg-raised)] border border-[var(--gold)]/60 px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs"
        >
          <span className="text-[var(--gold)]">{errorMessage}</span>
          <button
            type="button"
            onClick={() =>
              void runBrowse(
                failedBrowseRef.current ?? {
                  nextView: view,
                  nextQuery: query,
                  nextFocus: focus,
                  offset: 0,
                  limit: Math.max(PAGE_SIZE, photos.length),
                  append: false,
                  nextMode: mode,
                  seed: effectiveBrowseSeed || undefined,
                },
              )
            }
            className="inline-flex items-center gap-1 rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-3 py-1 font-semibold cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5" /> 重试
          </button>
        </div>
      ) : null}

      {/* 已选条件条与冲突修复（按演员看造型墙且已有明确中文主题名时默认收纳，避免暴露底层多词语法） */}
      {showingResults && (effectiveResultView !== 'actors' || !activeCard?.name || showActorConditionBar) ? (
        <ConditionBar
          query={query}
          termMap={termMap}
          refThumbs={refThumbs}
          invalidRefIds={invalidRefIds}
          editedIds={editedSet}
          editingChannelName={editingChannelId ? activeCard?.name ?? '私人频道' : null}
          busy={managing}
          onRemoveTermFromGroup={(groupIdx, termId) =>
            updateQueryWithHistory((prev) => removeTermFromGroup(prev, groupIdx, termId))
          }
          onRemoveGroup={(groupIdx) =>
            updateQueryWithHistory((prev) => removeGroup(prev, groupIdx))
          }
          onRemoveExclude={(termId) =>
            updateQueryWithHistory((prev) => removeExcludeTerm(prev, termId))
          }
          onMoveToExclude={(termId) =>
            updateQueryWithHistory((prev) => moveTermToExclude(prev, termId))
          }
          onRemoveRef={(refId) => updateQueryWithHistory((prev) => removeRefPhoto(prev, refId))}
          onReplaceRef={handleReplaceRef}
          onRemoveInvalidRefs={handleRemoveInvalidRefs}
          onClearText={() => updateQueryWithHistory((prev) => setQueryText(prev, ''))}
          onClearActor={() =>
            updateQueryWithHistory((prev) => normalizeSelection({ ...prev, actor: '' }))
          }
          onClearExcludeActor={() =>
            updateQueryWithHistory((prev) => normalizeSelection({ ...prev, exclude_actor: '' }))
          }
          onClearAll={() => {
            updateQueryWithHistory(() => EMPTY_SELECTION, { enterResults: false });
            setActiveCard(null);
            setEditingChannelId(null);
          }}
          onResolveKeepInclude={(termId) =>
            updateQueryWithHistory((prev) => resolveConflictKeepInclude(prev, termId))
          }
          onResolveKeepExclude={(termId) =>
            updateQueryWithHistory((prev) => resolveConflictKeepExclude(prev, termId))
          }
          onOpenAddOrForGroup={(groupIndex) => setOrPicker({ mode: 'add-to-group', groupIndex })}
          onOpenSave={(kind) => setSaveDialog({ open: true, kind })}
          onUndoTerm={handleUndoTerm}
          onResetTerm={handleResetTerm}
          onReduceTerm={(termId) => handleReduceTerm(termId, true)}
        />
      ) : null}

      {/* G01 就地状态/搭配/场景建议行（严格动态） */}
      {showingResults && response?.suggestions && response.suggestions.length > 0 ? (
        <SuggestionRows
          suggestions={response.suggestions}
          query={query}
          busy={loading || managing}
          onToggleTerm={(termId) =>
            updateQueryWithHistory((prev) => toggleStandaloneTerm(prev, termId))
          }
          onAddAnd={(termId) => updateQueryWithHistory((prev) => addTermAnd(prev, termId))}
          onStartOrForUnselected={(termId) => setOrPicker({ mode: 'choose-target-group', termId })}
          onExcludeTerm={(termId) =>
            updateQueryWithHistory((prev) => addExcludeTerm(prev, termId))
          }
          onReduceTerm={(termId) => handleReduceTerm(termId, true)}
        />
      ) : null}

      {/* 原图失权/移除说明（不冒充其他图） */}
      {missingFocusNotice ? (
        <div className="rounded-xl bg-[var(--card)] border border-[var(--gold)]/50 px-3 py-2 flex items-center justify-between gap-2 text-xs text-[var(--gold)]">
          <span>{missingFocusNotice}</span>
          <button
            type="button"
            onClick={() => setMissingFocusNotice(null)}
            aria-label="关闭说明"
            className="cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      ) : null}

      {/* G04 单标签正反例前后对比条 + 撤销与恢复默认 */}
      {feedbackDiff ? (
        <div className="rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="text-[var(--text-primary)]">
            {feedbackDiff.kind === 'negative'
              ? `已移除不符画面并优化「${resolveTermName(termMap, feedbackDiff.termId)}」同类排序（移出 ${feedbackDiff.removedCount} 张，补入 ${feedbackDiff.addedCount} 张）`
              : `已按「就是这种」更新「${resolveTermName(termMap, feedbackDiff.termId)}」：首屏新进入 ${feedbackDiff.addedCount} 张，移出 ${feedbackDiff.removedCount} 张。`}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={managing}
              onClick={() => handleUndoTerm(feedbackDiff.termId)}
              className="inline-flex items-center gap-1 rounded-full bg-[var(--soft)] text-[var(--ink)] px-2.5 py-1 font-medium cursor-pointer"
            >
              <Undo2 className="w-3 h-3" /> 撤销
            </button>
            <button
              type="button"
              disabled={managing}
              onClick={() => handleResetTerm(feedbackDiff.termId)}
              className="inline-flex items-center gap-1 rounded-full bg-[var(--card)] border border-[var(--stroke)] text-[var(--text-primary)] px-2.5 py-1 cursor-pointer"
            >
              <RotateCcw className="w-3 h-3" /> 恢复公共默认
            </button>
            <button
              type="button"
              aria-label="关闭对比提示"
              onClick={() => setFeedbackDiff(null)}
              className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      ) : showingResults && singleActiveTermId && singleActiveEdited ? (
        <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] px-3 py-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="text-[var(--text-dim)]">
            「{resolveTermName(termMap, singleActiveTermId)}」当前按你的个人正反例展示
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={managing}
              onClick={() => handleUndoTerm(singleActiveTermId)}
              className="inline-flex items-center gap-1 text-[var(--text-primary)] hover:text-[var(--ink)] cursor-pointer"
            >
              <Undo2 className="w-3 h-3" /> 撤销上次
            </button>
            <button
              type="button"
              disabled={managing}
              onClick={() => handleResetTerm(singleActiveTermId)}
              className="inline-flex items-center gap-1 text-[var(--ink)] hover:underline cursor-pointer"
            >
              <RotateCcw className="w-3 h-3" /> 恢复公共默认
            </button>
          </div>
        </div>
      ) : null}

      {/* 主体：分区卡片浏览 OR 结果画面墙 */}
      {!showingResults ? (
        <div className="space-y-5">
          {view === 'mine' ? (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <button
                type="button"
                onClick={onSavedStills}
                className="inline-flex items-center gap-1.5 rounded-full glass-bar edge-light-subtle px-3 py-1.5 text-[var(--text-primary)] hover:bg-[var(--soft)] cursor-pointer"
              >
                <Heart className="w-3.5 h-3.5 text-[var(--ink)]" /> 已收藏剧照
              </button>
              <button
                type="button"
                onClick={() => setPrefsOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-full glass-bar edge-light-subtle px-3 py-1.5 text-[var(--text-primary)] hover:bg-[var(--soft)] cursor-pointer"
              >
                <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 偏好与记录
              </button>
            </div>
          ) : null}

          {displaySections.length > 0 && view === 'featured' ? (
            <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-[var(--text-dim)]">
              <div className="flex flex-wrap items-center gap-2">
                {coverage && coverage.works > 0 ? (
                  <>
                    <span className="tabular-nums">
                      已收录 <strong className="text-white/90 font-semibold">{coverage.works.toLocaleString()}</strong> 部 ·{' '}
                      <strong className="text-white/90 font-semibold">{coverage.themed.toLocaleString()}</strong> 部已归类
                    </span>
                    <span className="text-white/20">·</span>
                    <button
                      type="button"
                      onClick={() => showCollection('all-stills')}
                      className="rounded-full bg-white/[0.05] hover:bg-[var(--soft)] border border-white/[0.08] px-2.5 py-0.5 text-[11px] text-[var(--ink)] transition-colors cursor-pointer"
                    >
                      浏览全部剧照
                    </button>
                    {coverage.unthemed > 0 ? (
                      <button
                        type="button"
                        onClick={() => showCollection('without-theme')}
                        className="rounded-full bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] px-2.5 py-0.5 text-[11px] text-[var(--text-dim)] hover:text-white tabular-nums transition-colors cursor-pointer"
                      >
                        未归类 {coverage.unthemed.toLocaleString()} 张
                      </button>
                    ) : null}
                  </>
                ) : null}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => setFeaturedSeed((s) => s + 1)}
                  className="inline-flex items-center gap-1.5 rounded-full bg-white/[0.06] hover:bg-[var(--soft)] border border-white/[0.1] hover:border-[var(--stroke-hi)] px-3 py-1 text-xs text-white/90 hover:text-[var(--ink)] disabled:opacity-50 transition-colors cursor-pointer"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
                  <span>换一批</span>
                </button>
                <div
                  role="group"
                  aria-label="主题卡片大小"
                  className="hidden lg:flex xl:hidden items-center gap-0.5 rounded-full border border-white/[0.08] bg-white/[0.03] p-0.5 text-[11px]"
                >
                  {([['large', '大图'], ['auto', '自适应'], ['compact', '紧凑']] as const).map(([id, name]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={density === id}
                      onClick={() => setDensity(id)}
                      className="px-2 py-0.5 rounded-full cursor-pointer text-[var(--text-dim)] hover:text-white aria-pressed:bg-[var(--soft)] aria-pressed:text-[var(--ink)]"
                    >
                      {name}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : null}
          {isBrowsePending && displaySections.length === 0 ? (
            <div className={`grid gap-3 ${themeGrids[density]}`}>
              {[0, 1, 2, 3, 4, 5].map((idx) => (
                <div
                  key={idx}
                  className="rounded-2xl bg-[var(--card)] border border-[var(--stroke)] aspect-[16/11] animate-pulse"
                />
              ))}
            </div>
          ) : displaySections.length > 0 ? (
            displaySections.map((sec) => (
              <div key={sec.id} className="space-y-2.5">
                {sec.title ? (
                  <h2 className="text-sm font-semibold text-[var(--text-primary)]">{sec.title}</h2>
                ) : null}
                <div className={`grid gap-3 ${themeGrids[density]}`}>
                  {sec.cards.map((card) => (
                    <ThemeCardItem
                      key={card.id}
                      card={card}
                      busy={managing}
                      onOpenPhoto={handleOpenCard}
                      onPin={handlePinCard}
                      onEditChannel={handleEditChannel}
                      onRenameChannel={handleRenameChannel}
                      onToggleHide={handleToggleHideCard}
                      onDeleteChannel={handleDeleteCard}
                      onReduceTerm={(termId) => handleReduceTerm(termId, true)}
                    />
                  ))}
                </div>
              </div>
            ))
          ) : !canShowEmpty ? null : (
            <div className="glass-card edge-light-subtle rounded-2xl p-6 text-center space-y-3">
              <div className="text-sm font-medium text-[var(--text-primary)]">
                {response?.message || '当前分类暂无可展示的主题画面'}
              </div>
              <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
                {view !== 'featured' ? (
                  <button
                    type="button"
                    onClick={() => handleSelectTab('featured')}
                    className="rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-3.5 py-1.5 font-semibold cursor-pointer"
                  >
                    回到精选
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => setTopPanel('search')}
                  className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-3.5 py-1.5 font-medium cursor-pointer"
                >
                  搜索或按词表浏览
                </button>
                <button
                  type="button"
                  onClick={onSavedStills}
                  className="rounded-full bg-[var(--card)] border border-[var(--stroke)] text-[var(--text-primary)] px-3.5 py-1.5 cursor-pointer"
                >
                  查看已收藏剧照
                </button>
                <button
                  type="button"
                  onClick={onLegacy}
                  className="rounded-full bg-[var(--card)] border border-[var(--stroke)] text-[var(--text-dim)] hover:text-[var(--text-primary)] px-3.5 py-1.5 cursor-pointer"
                >
                  旧版视觉频道
                </button>
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {canUseActorWall || (isCurrentBrowseLoaded && response && !loading && (!errorMessage || displayPhotos.length > 0)) ? (
            <div className="flex flex-wrap items-center justify-between gap-2.5 text-xs">
              <div className="flex flex-wrap items-center gap-2.5">
                {canUseActorWall ? (
                  <div
                    role="tablist"
                    aria-label="结果展示方式"
                    className="inline-flex items-center p-0.5 rounded-full bg-[var(--card)] border border-[var(--stroke)]"
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={effectiveResultView === 'actors'}
                      onClick={() => setResultView('actors')}
                      className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs transition-all cursor-pointer ${
                        effectiveResultView === 'actors'
                          ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold shadow-sm'
                          : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                      }`}
                    >
                      <Users className="w-3.5 h-3.5" />
                      按演员看（造型墙）
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={effectiveResultView === 'photos'}
                      onClick={() => setResultView('photos')}
                      className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs transition-all cursor-pointer ${
                        effectiveResultView === 'photos'
                          ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold shadow-sm'
                          : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                      }`}
                    >
                      <Image className="w-3.5 h-3.5" />
                      全部剧照
                    </button>
                  </div>
                ) : null}

                {effectiveResultView === 'actors' ? (
                  isCurrentActorsLoaded && actorsResp && !actorsLoading ? (
                    <span className="text-[var(--text-dim)] tabular-nums">
                      共 {actorsResp.total_actors} 位演员有同款造型
                    </span>
                  ) : null
                ) : isCurrentBrowseLoaded && response && !loading && (!errorMessage || displayPhotos.length > 0) ? (
                  <span className="text-[var(--text-dim)] tabular-nums">
                    {response.works} 部作品 · {response.total} 张画面
                  </span>
                ) : null}
              </div>

              {effectiveResultView === 'actors' ? (
                <div className="inline-flex items-center gap-1 rounded-full bg-[var(--card)] border border-[var(--stroke)] p-0.5">
                  {(
                    [
                      ['works', '作品最多'],
                      ['favorite', '我常看'],
                      ['fresh', '新面孔优先'],
                    ] as const
                  ).map(([sortKey, label]) => (
                    <button
                      key={sortKey}
                      type="button"
                      onClick={() => setActorSort(sortKey)}
                      className={`rounded-full px-2.5 py-1 text-[11px] transition-colors cursor-pointer ${
                        actorSort === sortKey
                          ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold'
                          : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              ) : response?.message && response.total > 0 && !missingFocusNotice && !feedbackDiff ? (
                <span className="text-[var(--text-faint)]">{response.message}</span>
              ) : null}
            </div>
          ) : null}

          {effectiveResultView === 'actors' ? (
            actorsError ? (
              <div className="glass-card rounded-2xl p-6 text-center space-y-3 text-xs">
                <div className="text-[var(--gold)]">{actorsError}</div>
                <div className="flex items-center justify-center gap-2">
                  <button
                    type="button"
                    onClick={() => void loadActorWall(0, false)}
                    className="rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-3.5 py-1.5 font-semibold cursor-pointer"
                  >
                    重试
                  </button>
                  <button
                    type="button"
                    onClick={() => setResultView('photos')}
                    className="rounded-full bg-[var(--card)] border border-[var(--stroke)] text-[var(--text-primary)] px-3.5 py-1.5 cursor-pointer"
                  >
                    切回全部剧照
                  </button>
                </div>
              </div>
            ) : isActorsPending && displayActorCards.length === 0 ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3.5">
                {[0, 1, 2, 3, 4, 5, 6, 7].map((idx) => (
                  <div
                    key={idx}
                    className="rounded-2xl bg-[var(--card)] border border-[var(--stroke)] aspect-[16/12] animate-pulse"
                  />
                ))}
              </div>
            ) : displayActorCards.length > 0 ? (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3.5">
                  {displayActorCards.map((card) => {
                    const covers = card.covers ?? [];
                    return (
                      <article
                        key={`${card.actor_id}-${card.name}`}
                        className="group glass-card edge-light-subtle rounded-2xl overflow-hidden flex flex-col border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
                      >
                        <button
                          type="button"
                          onClick={() => {
                            setResultView('photos');
                            updateQueryWithHistory(
                              (prev) => normalizeSelection({ ...prev, actor: card.name }),
                              { enterResults: true },
                            );
                          }}
                          className="relative aspect-[16/10] w-full overflow-hidden bg-[var(--bg-root)] cursor-pointer text-left"
                          aria-label={`查看 ${card.name} 的同款造型剧照`}
                        >
                          {covers.length >= 3 ? (
                            <div className="grid grid-cols-3 grid-rows-2 gap-0.5 w-full h-full">
                              <SafeGalleryImg
                                src={galleryThumbUrl(covers[0])}
                                alt={card.name}
                                loading="lazy"
                                className="col-span-2 row-span-2 w-full h-full object-cover object-[50%_20%] group-hover:scale-[1.03] transition-transform duration-500"
                                fallback={<div className="col-span-2 row-span-2 w-full h-full bg-[var(--card)]" />}
                              />
                              <SafeGalleryImg
                                src={galleryThumbUrl(covers[1])}
                                alt=""
                                loading="lazy"
                                className="col-span-1 row-span-1 w-full h-full object-cover object-[50%_20%]"
                                fallback={<div className="col-span-1 row-span-1 w-full h-full bg-[var(--card)]" />}
                              />
                              <SafeGalleryImg
                                src={galleryThumbUrl(covers[2])}
                                alt=""
                                loading="lazy"
                                className="col-span-1 row-span-1 w-full h-full object-cover object-[50%_20%]"
                                fallback={<div className="col-span-1 row-span-1 w-full h-full bg-[var(--card)]" />}
                              />
                            </div>
                          ) : covers.length === 2 ? (
                            <div className="grid grid-cols-2 gap-0.5 w-full h-full">
                              {covers.map((c, idx) => (
                                <SafeGalleryImg
                                  key={`${c}-${idx}`}
                                  src={galleryThumbUrl(c)}
                                  alt={card.name}
                                  loading="lazy"
                                  className="w-full h-full object-cover object-[50%_20%] group-hover:scale-[1.03] transition-transform duration-500"
                                  fallback={<div className="w-full h-full bg-[var(--card)]" />}
                                />
                              ))}
                            </div>
                          ) : covers.length === 1 ? (
                            <SafeGalleryImg
                              src={galleryThumbUrl(covers[0])}
                              alt={card.name}
                              loading="lazy"
                              className="w-full h-full object-cover object-[50%_20%] group-hover:scale-[1.03] transition-transform duration-500"
                              fallback={
                                <div className="w-full h-full flex items-center justify-center bg-[var(--card)] text-[var(--text-dim)] text-xs">
                                  暂无造型图
                                </div>
                              }
                            />
                          ) : (
                            <div className="w-full h-full flex items-center justify-center bg-[var(--card)] text-[var(--text-dim)] text-xs">
                              暂无造型图
                            </div>
                          )}
                          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t from-black/75 to-transparent" />
                          <span className="absolute bottom-2 right-2 rounded-full bg-black/65 backdrop-blur-md border border-white/15 px-2 py-0.5 text-[10px] text-white tabular-nums">
                            {card.works} 部 · {card.photo_count} 张
                          </span>
                        </button>

                        <div className="px-3 py-2.5 flex items-center justify-between gap-2 min-w-0">
                          <button
                            type="button"
                            onClick={() => {
                              setResultView('photos');
                              updateQueryWithHistory(
                                (prev) => normalizeSelection({ ...prev, actor: card.name }),
                                { enterResults: true },
                              );
                            }}
                            className="flex items-center gap-2 min-w-0 flex-1 text-left cursor-pointer"
                          >
                            {card.avatar ? (
                              <SafeGalleryImg
                                src={transport.resolveMediaUrl(card.avatar)}
                                alt={card.name}
                                loading="lazy"
                                className="w-7 h-7 rounded-full object-cover object-top border border-white/15 shrink-0"
                                fallback={
                                  <span className="w-7 h-7 rounded-full bg-white/10 border border-white/15 flex items-center justify-center text-[11px] font-bold text-white/75 shrink-0">
                                    {card.name.slice(0, 1)}
                                  </span>
                                }
                              />
                            ) : (
                              <span className="w-7 h-7 rounded-full bg-white/10 border border-white/15 flex items-center justify-center text-[11px] font-bold text-white/75 shrink-0">
                                {card.name.slice(0, 1)}
                              </span>
                            )}
                            <div className="min-w-0">
                              <div className="text-sm font-semibold text-[var(--text-primary)] group-hover:text-[var(--ink)] truncate transition-colors">
                                {card.name}
                              </div>
                              <div className="text-[11px] text-[var(--text-dim)] truncate">
                                点开看她的同款剧照
                              </div>
                            </div>
                          </button>
                          {card.actor_id > 0 && onActor ? (
                            <button
                              type="button"
                              title={`进入 ${card.name} 详情页`}
                              onClick={() => {
                                persistSnapshot();
                                onActor(card.actor_id);
                              }}
                              className="inline-flex items-center gap-1 rounded-full bg-[var(--card)] border border-[var(--stroke)] hover:bg-[var(--soft)] hover:text-[var(--ink)] px-2.5 py-1 text-[11px] text-[var(--text-dim)] shrink-0 cursor-pointer transition-colors"
                            >
                              <UserRound className="w-3 h-3" />
                              主页
                            </button>
                          ) : null}
                        </div>
                      </article>
                    );
                  })}
                </div>

                {actorsResp?.has_more ? (
                  <div className="flex justify-center pt-1">
                    <button
                      type="button"
                      disabled={actorsLoadingMore}
                      onClick={() => void loadActorWall(actorCards.length, true)}
                      className="rounded-full glass-bar edge-light-subtle px-5 py-2 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--soft)] disabled:opacity-50 cursor-pointer tabular-nums"
                    >
                      {actorsLoadingMore
                        ? '加载中…'
                        : `加载更多演员（已显示 ${actorCards.length} / ${actorsResp.total_actors}）`}
                    </button>
                  </div>
                ) : null}

                {actorsResp && actorsResp.unattributed_photos > 0 ? (
                  <div className="flex items-center justify-center pt-1">
                    <button
                      type="button"
                      onClick={() => setResultView('photos')}
                      className="text-xs text-[var(--text-dim)] hover:text-[var(--ink)] transition-colors cursor-pointer"
                    >
                      另有 {actorsResp.unattributed_photos} 张多人同框或未归属单人的画面，点此在「全部剧照」查看 ›
                    </button>
                  </div>
                ) : null}
              </>
            ) : !canShowActorsEmpty ? null : (
              <div className="glass-card edge-light-subtle rounded-2xl p-6 text-center space-y-3">
                <div className="text-sm font-medium text-[var(--text-primary)]">
                  当前条件下暂无归属到单人的演员造型卡
                </div>
                <p className="text-xs text-[var(--text-dim)]">
                  {actorsResp && actorsResp.unattributed_photos > 0
                    ? `有 ${actorsResp.unattributed_photos} 张多人同框或未标注单人演员的符合画面，可切到「全部剧照」查看。`
                    : '可以放宽条件，或切换到「全部剧照」查看完整结果。'}
                </p>
                <div className="flex justify-center gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => setResultView('photos')}
                    className="rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-4 py-1.5 font-semibold cursor-pointer"
                  >
                    切换全部剧照
                  </button>
                </div>
              </div>
            )
          ) : isBrowsePending && displayPhotos.length === 0 ? (
            <div className={`grid gap-2.5 ${photoGridClass(columns)}`}>
              {[0, 1, 2, 3, 4, 5, 6, 7].map((idx) => (
                <div
                  key={idx}
                  className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] aspect-[4/3] animate-pulse"
                />
              ))}
            </div>
          ) : displayPhotos.length > 0 ? (
            <>
              <div ref={resultGrid} className={`grid gap-2.5 ${photoGridClass(columns)}`}>
                {displayPhotos.map((photo, index) => {
                  const isFocused = Boolean(focus && focus === photo.id);
                  return (
                    <figure
                      key={photo.id}
                      data-gallery-photo={photo.id}
                      className={`glass-card rounded-xl overflow-hidden flex flex-col border ${
                        isFocused ? 'border-[var(--ink)] edge-light' : 'border-[var(--stroke)]'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => handleOpenViewer(index)}
                        className="relative aspect-[4/3] w-full overflow-hidden bg-[var(--bg-root)] cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
                        aria-label={`查看大图 ${photo.number || photo.title}`}
                      >
                        <SafeGalleryImg
                          src={galleryThumbUrl(photo.url)}
                          alt={photo.title || photo.number}
                          loading="lazy"
                          className="w-full h-full object-cover"
                          fallback={
                            <div className="w-full h-full flex items-center justify-center bg-[var(--card)] text-[var(--text-faint)]">
                              <Image className="w-5 h-5" />
                            </div>
                          }
                        />
                        {isFocused ? (
                          <span className="absolute top-1.5 left-1.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-2 py-0.5 text-[10px] font-bold">
                            当前选图
                          </span>
                        ) : null}
                      </button>

                      {browsingCollection && (
                        <button type="button" aria-label={`从这张图找相似 ${photo.number}`}
                          className="w-full text-xs text-[var(--ink)] cursor-pointer hover:bg-[var(--soft)] py-2"
                          onClick={() => {
                            updateQueryWithHistory(() => ({ ...EMPTY_SELECTION, refs: [photo.id] }));
                            setFocus(photo.id);
                            window.scrollTo({ top: 0 });
                          }}>
                          找相似画面
                        </button>
                      )}
                      <figcaption className="px-2 py-1.5 flex items-center justify-between gap-1 min-w-0 text-xs">
                        <button
                          type="button"
                          onClick={() => handleOpenDetail(photo)}
                          className="min-w-0 flex-1 text-left truncate text-[var(--text-primary)] hover:text-[var(--ink)] tabular-nums cursor-pointer"
                          title={photo.title || photo.number}
                        >
                          {photo.number || photo.title}
                        </button>
                        <div className="flex items-center gap-0.5 shrink-0">
                          {(() => {
                            const negTermId =
                              primaryFeedbackTermId ??
                              (showingResults && effectiveResultView === 'photos' && query.groups.length === 1
                                ? query.groups[0].find(
                                    (id) =>
                                      id !== 'all-stills' &&
                                      id !== 'without-theme' &&
                                      photo.tags.includes(id) &&
                                      termMap.get(id)?.markable !== false,
                                  ) ?? null
                                : null);
                            if (!negTermId) return null;
                            const termLabel = resolveTermName(termMap, negTermId);
                            return (
                              <button
                                type="button"
                                disabled={managing}
                                title={`这张不算「${termLabel}」（移除并优化同类识别）`}
                                aria-label={`这张不算${termLabel}`}
                                onClick={() => handleFeedback('negative', negTermId, photo.id)}
                                className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-lg text-[10.5px] text-[var(--text-dim)] hover:text-rose-300 hover:bg-rose-500/15 transition-colors cursor-pointer whitespace-nowrap"
                              >
                                <X className="w-3 h-3" />
                                <span>不符</span>
                              </button>
                            );
                          })()}
                          <button
                            type="button"
                            disabled={managing}
                            aria-label={photo.liked ? '取消收藏剧照' : '收藏剧照'}
                            onClick={() => handleToggleLike(photo)}
                            className={`p-1 rounded-lg transition-colors cursor-pointer ${
                              photo.liked
                                ? 'text-[var(--ink)] bg-[var(--soft)]'
                                : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                            }`}
                          >
                            <Heart className={`w-3.5 h-3.5 ${photo.liked ? 'fill-current' : ''}`} />
                          </button>
                          <button
                            type="button"
                            disabled={managing}
                            aria-label="画面更多操作"
                            onClick={() => setActivePhotoId(photo.id)}
                            className="p-1 rounded-lg text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-[var(--soft)] transition-colors cursor-pointer"
                          >
                            <MoreHorizontal className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </figcaption>
                    </figure>
                  );
                })}
              </div>

              {response?.more ? (
                <div className="flex justify-center pt-2">
                  <button
                    type="button"
                    disabled={loadingMore}
                    onClick={handleLoadMore}
                    className="rounded-full glass-bar edge-light-subtle px-5 py-2 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--soft)] disabled:opacity-50 cursor-pointer tabular-nums"
                  >
                    {loadingMore ? '加载中…' : `加载更多（已显示 ${photos.length} / ${response.total}）`}
                  </button>
                </div>
              ) : null}
            </>
          ) : !canShowEmpty ? null : (
            <div className="glass-card edge-light-subtle rounded-2xl p-6 text-center space-y-3">
              <div className="text-sm font-medium text-[var(--text-primary)]">
                {conflicts.length > 0
                  ? '存在同时包含和排除的冲突条件，请先解决上方冲突。'
                  : '当前条件下没有符合的画面'}
              </div>
              {response?.message ? (
                <p className="text-xs text-[var(--text-dim)]">{response.message}</p>
              ) : null}
              {formatSelectionParts(query, termMap).length > 0 ? (
                <p className="text-xs text-[var(--text-faint)]">
                  收紧范围的条件：{formatSelectionParts(query, termMap).join(' × ')}
                </p>
              ) : null}
              <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
                {invalidRefIds.size > 0 ? (
                  <button
                    type="button"
                    onClick={handleRemoveInvalidRefs}
                    className="rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-3.5 py-1.5 font-semibold cursor-pointer"
                  >
                    移除失效参考图
                  </button>
                ) : null}
                {stepHistoryRef.current.length > 0 ? (
                  <button
                    type="button"
                    onClick={handleStepBack}
                    className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-3.5 py-1.5 font-medium cursor-pointer"
                  >
                    退回上一步
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={handleReturnOverview}
                  className="rounded-full bg-[var(--card)] border border-[var(--stroke)] text-[var(--text-primary)] px-3.5 py-1.5 cursor-pointer"
                >
                  返回画廊首页
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* 对话框与操作面板 */}
      <OrPickerDialog
        picker={orPicker}
        query={query}
        terms={response?.terms ?? []}
        termMap={termMap}
        onClose={closeOrPicker}
        onAddTermOr={(groupIndex, termId) =>
          updateQueryWithHistory((prev) => addTermOr(prev, groupIndex, termId))
        }
        onAddTermAnd={(termId) => updateQueryWithHistory((prev) => addTermAnd(prev, termId))}
      />

      <SaveRuleDialog
        open={saveDialog.open}
        kind={saveDialog.kind}
        editingChannelId={editingChannelId}
        defaultName={suggestedSaveName}
        query={query}
        termMap={termMap}
        busy={managing}
        onClose={closeSaveDialog}
        onConfirm={(kind, name) => void handleSaveRule(kind, name)}
      />

      <PreferencesPanel
        open={prefsOpen}
        incognito={incognito}
        preferences={preferences}
        reduced={response?.reduced ?? []}
        edited={response?.edited ?? []}
        termMap={termMap}
        busy={managing}
        onClose={closePrefs}
        onTogglePref={(op, value) => void runManage({ op, value })}
        onClearRecent={() => void runManage({ op: 'clear_recent' })}
        onClearPreferences={() => void runManage({ op: 'clear_preferences' })}
        onRestoreReduced={(termId) => handleReduceTerm(termId, false)}
        onUndoTerm={handleUndoTerm}
        onResetTerm={handleResetTerm}
      />

      {maintenanceOpen && response?.can_review && !incognito ? (
        <GalleryDialog title="主题补齐与校正" onClose={() => setMaintenanceOpen(false)}>
          <div className="space-y-4 text-xs text-[var(--text-dim)]">
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5 space-y-2">
              <div className="text-sm font-semibold text-white">后台自动补齐主题</div>
              <GalleryMaintenance
                key={session}
                refresh={() => {
                  void runBrowse({
                    nextView: view,
                    nextQuery: query,
                    nextFocus: focus,
                    offset: 0,
                    limit: PAGE_SIZE,
                    append: false,
                    nextMode: mode,
                    seed: effectiveBrowseSeed || undefined,
                  });
                }}
              />
            </div>

            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3.5 space-y-2.5">
              <div className="text-sm font-semibold text-white">手动立即核对一批</div>
              <p className="leading-relaxed">
                优先补齐未归类剧照，再校正旧版自动标签（每次最多 192 张，直接复用已有索引，保留人工标记）。
              </p>
              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                <button
                  type="button"
                  disabled={reviewing || loading}
                  onClick={() => void reviewExisting()}
                  className="rounded-full px-3.5 py-1.5 bg-[var(--soft)] hover:brightness-110 border border-[rgba(var(--ink-rgb),0.4)] text-[var(--ink)] font-medium disabled:opacity-50 cursor-pointer"
                >
                  {reviewing ? '核对中…' : '核对一批（192 张）'}
                </button>
                <button
                  type="button"
                  disabled={reviewing || loading}
                  onClick={() => void reviewExisting(true)}
                  className="rounded-full px-3.5 py-1.5 bg-white/[0.06] hover:bg-white/[0.11] border border-white/[0.12] text-white font-medium disabled:opacity-50 cursor-pointer"
                >
                  分析新作品首图（最多 16 部）
                </button>
              </div>
              {reviewText ? (
                <p role="status" className="text-[var(--ink)] leading-relaxed pt-1">
                  {reviewText}
                </p>
              ) : null}
            </div>
          </div>
        </GalleryDialog>
      ) : null}

      <PhotoActionModal
        photo={activePhoto}
        query={query}
        terms={response?.terms ?? []}
        termMap={termMap}
        busy={managing}
        onClose={closePhotoAction}
        onOpenViewer={() => {
          if (activePhotoIndex >= 0) handleOpenViewer(activePhotoIndex);
        }}
        onOpenDetail={() => {
          if (activePhoto) handleOpenDetail(activePhoto);
        }}
        onOpenSimilar={() => {
          if (activePhoto) handleOpenSimilar(activePhoto);
        }}
        onToggleRef={handleToggleRefPhoto}
        onPivotQuery={(next, notice) => {
          updateQueryWithHistory(() => next, { enterResults: true });
          setStatusNotice(notice);
        }}
        onFeedback={handleFeedback}
        onMarkTag={handleMarkTag}
      />
    </section>
  );
};
