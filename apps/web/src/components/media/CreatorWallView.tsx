import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useNavigationType, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowUpRight, Bell, Building2, Camera, Check, Clock, Compass, Copy, Film, FolderOpen, Layers, Magnet, PackageOpen, Sparkles, UserRound, X } from 'lucide-react';
import { formatBytes, formatTime } from '@/adapters/player';
import { transport } from '@/adapters/transport';
import { copyToClipboard } from '@/utils/clipboard';
import {
  claimCreatorSuggestionV1,
  claimFolderToCreatorV1,
  claimItemToCreatorV1,
  cropCreatorAvatarV1,
  dismissCreatorSuggestionV1,
  fetchCategoryStudiosV1,
  fetchCreatorDetailV1,
  fetchCreatorSubscriptionsV1,
  fetchCreatorSuggestionsV1,
  fetchCreatorsV1,
  fetchDedupCandidatesV1,
  fetchUnassignedFoldersV1,
  fetchUnassignedItemsV1,
  keepCreatorClue,
  resolveDedupCandidateV1,
  sniffCreatorResourcesV1,
  toggleCreatorSubscribeV1,
  unlinkCreatorWorkV1,
  type CreatorDetailOrder,
  type CreatorSniffItem,
  type CreatorSniffResponse,
  type CreatorV1,
  type StudioCardV1,
  type UnassignedFolderV1,
} from '@/api/averaV1';
import type { MediaItem } from '@/types/amane';
import {
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import {
  getLibraryCoverSurface,
  LibraryCoverHint,
  pickCoverVariant,
  normalizeCoverHint,
} from '@/components/media/LibraryCoverHint';
import { CreatorWorkShelf } from './CreatorWorkShelf';
import { useApp } from '@/state/appStore';

interface CreatorWallViewProps {
  creatorKind: 'cn_selfie' | 'western_performer' | 'creators';
  searchQuery: string;
  isAdmin: boolean;
}

function collectCreatorPreviewUrls(
  previewImages?: string[],
  previewPosters?: string[],
  avatarUrl?: string,
): string[] {
  const rawCandidates: Array<string | undefined> = [
    // An explicit empty list also means that no work image was safe to attribute.
    ...(Array.isArray(previewImages) ? previewImages : [...(previewPosters ?? []), avatarUrl]),
  ];
  const seen = new Set<string>();
  const urls: string[] = [];
  for (const entry of rawCandidates) {
    if (typeof entry !== 'string') continue;
    const trimmed = entry.trim();
    if (!trimmed) continue;
    const resolved = transport.resolveMediaUrl(trimmed).trim();
    if (!resolved || seen.has(resolved)) continue;
    seen.add(resolved);
    urls.push(resolved);
  }
  return urls;
}

function normalizeStringList(raw?: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const entry of raw) {
    if (typeof entry !== 'string') continue;
    const trimmed = entry.trim();
    if (!trimmed) continue;
    const key = trimmed.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(trimmed);
  }
  return out;
}

function getCreatorPlatform(creator?: CreatorV1 | null): string {
  const raw = creator?.display_platform ?? creator?.platform ?? '';
  return typeof raw === 'string' ? raw.trim() : '';
}

function librarySummary(creator?: CreatorV1 | null): string {
  if (!creator) return '';
  return [
    creator.measured_count && creator.measured_seconds
      ? `实测 ${creator.measured_count} 部 · ${formatTime(creator.measured_seconds)}` : '',
    creator.latest_source_at ? `最近入库 ${creator.latest_source_at.slice(0, 10)}` : '',
  ].filter(Boolean).join(' · ');
}

function getCreatorBio(creator?: CreatorV1 | null): string {
  const raw = creator?.display_bio ?? creator?.bio ?? '';
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed) return '';
  // The work count already has its own badge. Never trim a person's biography.
  if (creator?.profile_label === LIBRARY_RECORD_LABEL && !creator.bio) {
    return trimmed.replace(/^片库中有 \d+ 部作品(?: · )?/, '').trim();
  }
  return /^片库中有 \d+ 部作品$/.test(trimmed) ? '' : trimmed;
}

function getCreatorStyleTags(creator?: CreatorV1 | null): string[] {
  const primary = normalizeStringList(creator?.style_tags);
  if (primary.length > 0) return primary;
  return normalizeStringList(creator?.tags);
}

function getCreatorSignatureWorks(creator?: CreatorV1 | null): string[] {
  return normalizeStringList(creator?.signature_works);
}

const LIBRARY_RECORD_LABEL = '片库记录';

function getCreatorProfileLabel(creator?: CreatorV1 | null): string {
  const raw = creator?.profile_label ?? '';
  return typeof raw === 'string' ? raw.trim() : '';
}

interface CreatorDossierTone {
  surface: React.CSSProperties;
  rail: string;
}

const CREATOR_DOSSIER_TONES: readonly CreatorDossierTone[] = [
  {
    surface: {
      backgroundColor: 'var(--card)',
      backgroundImage:
        'radial-gradient(circle at 92% 14%, rgba(var(--accent-rgb), 0.16), transparent 56%), linear-gradient(160deg, var(--soft) 0%, var(--card) 58%, var(--bg-root) 100%)',
    },
    rail: 'var(--accent)',
  },
  {
    surface: {
      backgroundColor: 'var(--card)',
      backgroundImage:
        'radial-gradient(circle at 14% 88%, color-mix(in srgb, var(--gold) 14%, transparent), transparent 58%), linear-gradient(155deg, color-mix(in srgb, var(--gold) 8%, var(--card)) 0%, var(--card) 56%, var(--bg-root) 100%)',
    },
    rail: 'var(--gold)',
  },
  {
    surface: {
      backgroundColor: 'var(--card)',
      backgroundImage:
        'radial-gradient(circle at 88% 82%, rgba(var(--ink-rgb), 0.14), transparent 58%), linear-gradient(145deg, var(--card) 0%, var(--bg-root) 100%)',
    },
    rail: 'var(--ink)',
  },
  {
    surface: {
      backgroundColor: 'var(--card)',
      backgroundImage:
        'radial-gradient(circle at 16% 18%, color-mix(in srgb, var(--accent-2) 15%, transparent), transparent 56%), linear-gradient(165deg, var(--soft) 0%, var(--card) 54%, var(--bg-root) 100%)',
    },
    rail: 'var(--accent-2)',
  },
  {
    surface: {
      backgroundColor: 'var(--card)',
      backgroundImage:
        'radial-gradient(circle at 16% 20%, rgba(var(--accent-rgb), 0.14), transparent 54%), radial-gradient(circle at 86% 80%, color-mix(in srgb, var(--gold) 11%, transparent), transparent 54%), linear-gradient(180deg, var(--card) 0%, var(--bg-root) 100%)',
    },
    rail: 'var(--accent-2)',
  },
  {
    surface: {
      backgroundColor: 'var(--card)',
      backgroundImage:
        'radial-gradient(circle at 50% 0%, rgba(var(--ink-rgb), 0.1), transparent 54%), linear-gradient(180deg, var(--card) 0%, var(--bg-root) 86%)',
    },
    rail: 'var(--stroke-hi)',
  },
];

function getCreatorAliases(creator?: CreatorV1 | null): string[] {
  const nameKey = (creator?.name || '').trim().toLowerCase();
  return normalizeStringList(creator?.aliases).filter((a) => a.toLowerCase() !== nameKey);
}

function getCreatorHandle(creator?: CreatorV1 | null): string {
  const raw = creator?.social_handle ?? '';
  return typeof raw === 'string' ? raw.trim() : '';
}

function getCreatorCopySearchTerm(creator?: CreatorV1 | null): string {
  if (!creator) return '';
  const terms: string[] = [];
  const seen = new Set<string>();
  const push = (val?: string) => {
    const trimmed = (val || '').trim();
    if (!trimmed) return;
    const key = trimmed.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    terms.push(trimmed);
  };
  push(creator.name);
  for (const alias of getCreatorAliases(creator).slice(0, 2)) push(alias);
  push(getCreatorHandle(creator));
  return terms.join(' ');
}

function formatFriendlyError(err: unknown, fallback: string): string {
  const raw = err instanceof Error ? err.message : typeof err === 'string' ? err : '';
  const msg = raw.trim();
  if (!msg) return fallback;
  if (/(?:^|\b)(401|403)(?:\b|$)|unauthoriz|forbidden|permission|权限|登录/i.test(msg)) {
    return '当前账号暂无此操作权限或登录已失效，请重新登录后再试';
  }
  if (/network|failed to fetch|timeout|timed out|abort|econn|offline|网络|超时/i.test(msg)) {
    return '网络暂时不可用，请稍后重试';
  }
  if (/^https?:\/\/|^\/api\/|stack|typeerror|syntaxerror|referenceerror|unexpected token|http\s+\d{3}|\{\s*"/i.test(msg)) {
    return fallback;
  }
  if (/[\u4e00-\u9fff]/.test(msg) && msg.length <= 60) {
    return msg;
  }
  return fallback;
}

const SafeWorkThumb: React.FC<{
  src: string;
  alt: string;
  className?: string;
  fallback?: React.ReactNode;
}> = ({ src, alt, className = '', fallback }) => {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    if (fallback) return <>{fallback}</>;
    return (
      <div className="w-full h-full flex items-center justify-center text-xs text-[var(--text-faint)]">
        暂无封面
      </div>
    );
  }

  return (
    <img
      src={src}
      alt={alt}
      loading="lazy"
      onLoad={(e) => {
        if (e.currentTarget.naturalWidth === 0) setFailed(true);
      }}
      onError={() => setFailed(true)}
      className={className}
    />
  );
};

const SafeAvatarImg: React.FC<{
  src: string;
  alt: string;
  className?: string;
  fallback: React.ReactNode;
}> = ({ src, alt, className = '', fallback }) => {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    return <>{fallback}</>;
  }

  return (
    <img
      src={src}
      alt={alt}
      loading="lazy"
      onLoad={(e) => {
        if (e.currentTarget.naturalWidth === 0) setFailed(true);
      }}
      onError={() => setFailed(true)}
      className={className}
    />
  );
};

const CreatorPreviewCollage: React.FC<{
  urls: string[];
  alt: string;
  zoomOnGroupHover?: boolean;
  onImageError: (url: string) => void;
}> = ({ urls, alt, zoomOnGroupHover = false, onImageError }) => {
  const imgClass = zoomOnGroupHover
    ? 'w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500'
    : 'w-full h-full object-cover object-[50%_18%]';

  const handleLoad = (url: string) => (e: React.SyntheticEvent<HTMLImageElement>) => {
    if (e.currentTarget.naturalWidth === 0) onImageError(url);
  };

  if (urls.length >= 3) {
    return (
      <div className="grid grid-cols-12 gap-0.5 w-full h-full">
        <div className="col-span-7 h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
          <img
            key={urls[0]}
            src={urls[0]}
            alt={alt}
            loading="lazy"
            onLoad={handleLoad(urls[0])}
            onError={() => onImageError(urls[0])}
            className={imgClass}
          />
        </div>
        <div className="col-span-5 grid grid-rows-2 gap-0.5 h-full min-h-0 min-w-0">
          <div className="h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
            <img
              key={urls[1]}
              src={urls[1]}
              alt=""
              loading="lazy"
              onLoad={handleLoad(urls[1])}
              onError={() => onImageError(urls[1])}
              className={imgClass}
            />
          </div>
          <div className="h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
            <img
              key={urls[2]}
              src={urls[2]}
              alt=""
              loading="lazy"
              onLoad={handleLoad(urls[2])}
              onError={() => onImageError(urls[2])}
              className={imgClass}
            />
          </div>
        </div>
      </div>
    );
  }

  if (urls.length === 2) {
    return (
      <div className="grid grid-cols-2 gap-0.5 w-full h-full">
        {urls.map((url, idx) => (
          <div key={url} className="h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
            <img
              src={url}
              alt={idx === 0 ? alt : ''}
              loading="lazy"
              onLoad={handleLoad(url)}
              onError={() => onImageError(url)}
              className={imgClass}
            />
          </div>
        ))}
      </div>
    );
  }

  return (
    <img
      key={urls[0]}
      src={urls[0]}
      alt={alt}
      loading="lazy"
      onLoad={handleLoad(urls[0])}
      onError={() => onImageError(urls[0])}
      className={imgClass}
    />
  );
};

interface LocalInfluencerCardProps {
  creator: CreatorV1;
  isSubscribed: boolean;
  subscribeBusy: boolean;
  privacyMasked: boolean;
  hasDuplicateName?: boolean;
  onToggleSubscribe: (creatorId: number, creatorName: string) => void;
  onCopySearchTerm: (term: string) => void;
  onSelect: (creatorId: number) => void;
}

const LocalInfluencerCard: React.FC<LocalInfluencerCardProps> = ({
  creator,
  isSubscribed,
  subscribeBusy,
  privacyMasked,
  hasDuplicateName = false,
  onToggleSubscribe,
  onCopySearchTerm,
  onSelect,
}) => {
  const candidates = useMemo(
    () => collectCreatorPreviewUrls(creator.preview_images, creator.preview_posters, creator.avatar_url),
    [creator.preview_images, creator.preview_posters, creator.avatar_url],
  );
  const candidatesKey = candidates.join('\n');
  const [failedUrls, setFailedUrls] = useState<ReadonlySet<string>>(() => new Set());

  useEffect(() => {
    setFailedUrls((prev) => (prev.size === 0 ? prev : new Set()));
  }, [candidatesKey]);

  const markFailed = (url: string) => {
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  const visiblePreviews = privacyMasked
    ? []
    : candidates.filter((url) => !failedUrls.has(url)).slice(0, 3);
  const platform = getCreatorPlatform(creator);
  const profileLabel = getCreatorProfileLabel(creator);
  const displayPlatform = platform === profileLabel ? '' : platform;
  const facts = privacyMasked ? '' : librarySummary(creator);
  const displayBio = privacyMasked ? '' : getCreatorBio(creator);
  const styleTags = privacyMasked ? [] : getCreatorStyleTags(creator);
  const signatureWorks = privacyMasked ? [] : getCreatorSignatureWorks(creator);
  const aliases = privacyMasked ? [] : getCreatorAliases(creator);
  const socialHandle = privacyMasked ? '' : getCreatorHandle(creator);
  const copySearchTerm = getCreatorCopySearchTerm(creator);
  const hasVisualPreview = visiblePreviews.length > 0;
  const hasProfileBody =
    hasVisualPreview &&
    (Boolean(displayBio) ||
      styleTags.length > 0 ||
      signatureWorks.length > 0 ||
      aliases.length > 0 ||
      Boolean(socialHandle && socialHandle !== displayPlatform));
  const dossierTone = CREATOR_DOSSIER_TONES[pickCoverVariant(creator.id || creator.name || 0)];
  const eyebrowPrimary = displayPlatform || (socialHandle && socialHandle !== creator.name?.trim() ? socialHandle : '') || profileLabel;
  const eyebrowSecondary = profileLabel && profileLabel !== eyebrowPrimary ? profileLabel : '';
  const distinctHandle =
    socialHandle &&
    socialHandle !== eyebrowPrimary &&
    socialHandle !== displayPlatform &&
    socialHandle.toLowerCase() !== (creator.name || '').trim().toLowerCase()
      ? socialHandle
      : '';
  const identityParts = [
    distinctHandle,
    aliases.length > 0 ? `别名：${aliases.slice(0, 2).join(' · ')}` : '',
  ].filter(Boolean);
  const duplicateCue =
    hasDuplicateName && identityParts.length === 0 && !displayPlatform && signatureWorks.length > 0
      ? `代表作：${signatureWorks[0]}`
      : '';
  const shownDossierTags = styleTags.slice(0, 4);
  const showDossierSignature =
    signatureWorks.length > 0 &&
    !duplicateCue;
  const hasDossierDetails =
    Boolean(facts) || Boolean(displayBio) ||
    shownDossierTags.length > 0 ||
    showDossierSignature ||
    identityParts.length > 0 ||
    Boolean(duplicateCue);
  const visualSubline =
    displayPlatform ||
    (hasDuplicateName && (socialHandle || aliases[0])) ||
    '';

  return (
    <article
      role="button"
      tabIndex={0}
      onClick={() => onSelect(creator.id)}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelect(creator.id);
        }
      }}
      className="group glass-card overflow-hidden flex flex-col cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:border-[rgba(var(--ink-rgb),0.65)] transition-all min-w-0"
    >
      {hasVisualPreview ? (
        <>
          <div className="relative aspect-[16/10] w-full bg-[var(--card)] overflow-hidden shrink-0">
            <CreatorPreviewCollage
              urls={visiblePreviews}
              alt={creator.name}
              zoomOnGroupHover
              onImageError={markFailed}
            />
            {profileLabel ? (
              <div className="absolute top-2.5 right-2.5 z-10 max-w-[65%]">
                <span
                  className="inline-block max-w-full truncate px-2 py-0.5 rounded-full text-[10px] bg-black/65 backdrop-blur-sm border border-[var(--stroke)] text-white/85"
                  title={profileLabel}
                >
                  {profileLabel}
                </span>
              </div>
            ) : null}
            <div className="pointer-events-none absolute inset-x-0 bottom-0 h-24 bg-gradient-to-t from-black/80 via-black/30 to-transparent" />
            <div className="absolute bottom-2.5 left-3 right-3 z-10 flex items-end justify-between gap-2 min-w-0">
              <div className="min-w-0">
                <div
                  className="text-sm font-bold text-white line-clamp-2 break-words leading-snug pill-shadow-text"
                  title={creator.name}
                >
                  {creator.name}
                </div>
                {visualSubline ? (
                  <div className="text-[11px] text-white/75 truncate">{visualSubline}</div>
                ) : null}
              </div>
            </div>
          </div>

          {hasProfileBody ? (
            <div className="px-3.5 pt-2.5 pb-2 space-y-1.5 min-w-0 flex-1">
              {displayBio ? (
                <p className="text-xs text-[var(--text-dim)] leading-relaxed line-clamp-2 break-words">
                  {displayBio}
                </p>
              ) : null}
              {styleTags.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1 min-w-0">
                  {styleTags.slice(0, 3).map((tag) => (
                    <span
                      key={tag}
                      className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.06] border border-[var(--stroke)] text-white/85 max-w-full truncate"
                    >
                      {tag}
                    </span>
                  ))}
                  {styleTags.length > 3 ? (
                    <span className="text-[10px] text-[var(--text-faint)] tabular-nums">
                      +{styleTags.length - 3}
                    </span>
                  ) : null}
                </div>
              ) : null}
              {signatureWorks.length > 0 ? (
                <div
                  className="text-[11px] text-[var(--text-faint)] line-clamp-1 break-words"
                  title={`代表作：${signatureWorks.join(' · ')}`}
                >
                  代表作：{signatureWorks.slice(0, 2).join(' · ')}
                </div>
              ) : !displayBio && aliases.length > 0 ? (
                <div className="text-[11px] text-[var(--text-faint)] line-clamp-1 break-words">
                  别名：{aliases.slice(0, 2).join(' · ')}
                </div>
              ) : socialHandle && socialHandle !== displayPlatform && !displayBio ? (
                <div className="text-[11px] text-[var(--text-faint)] truncate">{socialHandle}</div>
              ) : null}
            </div>
          ) : null}
        </>
      ) : (
        <div
          className={`relative flex-1 flex flex-col px-4 py-3.5 min-h-[126px] min-w-0 overflow-hidden ${
            hasDossierDetails ? 'justify-center gap-3' : 'justify-center gap-2'
          }`}
          style={privacyMasked ? { backgroundColor: 'var(--card)' } : dossierTone.surface}
        >
          <span
            aria-hidden="true"
            className="pointer-events-none absolute left-0 top-3.5 bottom-3.5 w-[3px] rounded-r-full opacity-75 group-hover:opacity-100 transition-opacity"
            style={{ background: privacyMasked ? 'var(--stroke-hi)' : dossierTone.rail }}
          />
          {!privacyMasked && (
            <span
              aria-hidden="true"
              className="absolute pointer-events-none -right-4 -top-10 w-40 h-40 rounded-full opacity-[0.08]"
              style={{ background: `repeating-radial-gradient(circle, transparent 0 6px, ${dossierTone.rail} 6px 7px)` }}
            />
          )}
          <div className="relative space-y-1.5 min-w-0 pl-1">
            {eyebrowPrimary ? (
              <div className="flex items-center justify-between gap-2 min-w-0 text-[10px]">
                <span
                  className="font-medium tracking-wide text-[var(--text-dim)] truncate"
                  title={eyebrowPrimary}
                >
                  {eyebrowPrimary}
                </span>
                {eyebrowSecondary ? (
                  <span
                    className="text-[var(--text-faint)] truncate max-w-[45%] shrink-0"
                    title={eyebrowSecondary}
                  >
                    {eyebrowSecondary}
                  </span>
                ) : null}
              </div>
            ) : null}
            <div
              className="text-base font-bold text-[var(--text-primary)] group-hover:text-[var(--ink)] leading-snug line-clamp-2 break-words transition-colors"
              title={creator.name}
            >
              {creator.name}
            </div>
            {identityParts.length > 0 || duplicateCue ? (
              <div
                className={`text-[11px] leading-snug line-clamp-1 break-words ${
                  hasDuplicateName ? 'text-[var(--ink)]' : 'text-[var(--text-dim)]'
                }`}
                title={identityParts.join(' · ') || duplicateCue}
              >
                {identityParts.join(' · ') || duplicateCue}
              </div>
            ) : null}
            {displayBio ? (
              <p className="text-xs text-[var(--text-dim)] leading-relaxed line-clamp-2 break-words pt-0.5">
                {displayBio}
              </p>
            ) : null}
          </div>

          {facts && <div className="text-[11px] text-[var(--text-dim)] tabular-nums" title="每部取已知片源中最长的一份合计">{facts}</div>}
          {shownDossierTags.length > 0 || showDossierSignature ? (
            <div
              className="pl-1 pt-2 border-t space-y-1 min-w-0"
              style={{ borderColor: 'color-mix(in srgb, var(--stroke) 70%, transparent)' }}
            >
              {shownDossierTags.length > 0 ? (
                <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-[var(--text-dim)] min-w-0">
                  {shownDossierTags.map((tag, idx) => (
                    <React.Fragment key={tag}>
                      {idx > 0 ? (
                        <span aria-hidden="true" className="text-[var(--text-faint)]">
                          ·
                        </span>
                      ) : null}
                      <span className="truncate max-w-full">{tag}</span>
                    </React.Fragment>
                  ))}
                  {styleTags.length > shownDossierTags.length ? (
                    <span className="text-[10px] text-[var(--text-faint)] tabular-nums">
                      +{styleTags.length - shownDossierTags.length}
                    </span>
                  ) : null}
                </div>
              ) : null}
              {showDossierSignature ? (
                <div
                  className="text-[11px] text-[var(--text-faint)] line-clamp-1 break-words"
                  title={`代表作：${signatureWorks.join(' · ')}`}
                >
                  代表作：{signatureWorks.slice(0, 2).join(' · ')}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      )}

      <div className="mt-auto px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 min-w-0 border-t border-[var(--stroke)]">
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] min-w-0">
          <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] font-medium tabular-nums shrink-0">
            {creator.item_count} 部
          </span>
          {creator.open_duplicates > 0 ? (
            <span className="px-2 py-0.5 rounded-full bg-amber-500/20 text-[var(--gold)] tabular-nums shrink-0">
              {creator.open_duplicates} 重复
            </span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          <button
            type="button"
            disabled={subscribeBusy}
            aria-pressed={isSubscribed}
            title={isSubscribed ? '点击取消追更' : '追更新作'}
            onClick={(e) => {
              e.stopPropagation();
              onToggleSubscribe(creator.id, creator.name);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
            }}
            className={`inline-flex items-center gap-1 px-2.5 py-1.5 sm:px-2 sm:py-1 rounded-full text-[11px] font-medium border transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:opacity-60 disabled:cursor-not-allowed ${
              isSubscribed
                ? 'bg-emerald-500/20 border-emerald-400/30 text-emerald-300 hover:bg-emerald-500/25'
                : 'bg-white/[0.05] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white hover:border-[var(--stroke-hi)]'
            }`}
          >
            <Bell className="w-3 h-3 shrink-0" />
            <span>{isSubscribed ? '追更中' : '追更'}</span>
          </button>
          {copySearchTerm ? (
            <button
              type="button"
              title={privacyMasked ? '复制搜词' : `复制搜词：${copySearchTerm}`}
              onClick={(e) => {
                e.stopPropagation();
                onCopySearchTerm(copySearchTerm);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 sm:px-2 sm:py-1 rounded-full text-[11px] font-medium bg-white/[0.05] border border-[var(--stroke)] text-[var(--text-dim)] hover:text-white hover:border-[var(--stroke-hi)] transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <Copy className="w-3 h-3 shrink-0" />
              <span>搜词</span>
            </button>
          ) : null}
          <span className="text-[11px] text-[var(--text-dim)] group-hover:text-white transition-colors shrink-0">
            去作品 →
          </span>
        </div>
      </div>
    </article>
  );
};

interface LocalInfluencerProfileHeaderProps {
  creator?: CreatorV1;
  worksCount: number;
  isLoading: boolean;
  isError: boolean;
  isSubscribed: boolean;
  isAdmin: boolean;
  privacyMasked: boolean;
  showDedup: boolean;
  busyKey: string;
  onBack: () => void;
  onToggleSubscribe: (creatorId: number, creatorName: string) => void;
  onCopySearchTerm: (term: string) => void;
  onCropAvatar: (creator: CreatorV1) => void;
  onOpenDedup: () => void;
}

const LocalInfluencerProfileHeader: React.FC<LocalInfluencerProfileHeaderProps> = ({
  creator,
  worksCount,
  isLoading,
  isError,
  isSubscribed,
  isAdmin,
  privacyMasked,
  showDedup,
  busyKey,
  onBack,
  onToggleSubscribe,
  onCopySearchTerm,
  onCropAvatar,
  onOpenDedup,
}) => {
  const candidates = useMemo(
    () =>
      creator
        ? collectCreatorPreviewUrls(creator.preview_images, creator.preview_posters, creator.avatar_url)
        : [],
    [creator],
  );
  const candidatesKey = candidates.join('\n');
  const [failedUrls, setFailedUrls] = useState<ReadonlySet<string>>(() => new Set());
  const [bioExpanded, setBioExpanded] = useState(false);
  const [tagsExpanded, setTagsExpanded] = useState(false);
  const [worksExpanded, setWorksExpanded] = useState(false);

  useEffect(() => {
    setFailedUrls((prev) => (prev.size === 0 ? prev : new Set()));
  }, [candidatesKey]);

  useEffect(() => {
    setBioExpanded(false);
    setTagsExpanded(false);
    setWorksExpanded(false);
  }, [creator?.id]);

  const markFailed = (url: string) => {
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  const visiblePreviews = privacyMasked
    ? []
    : candidates.filter((url) => !failedUrls.has(url)).slice(0, 3);
  const initial = (creator?.name || '?').trim().slice(0, 1).toUpperCase() || '?';
  const platform = getCreatorPlatform(creator);
  const displayPlatform = platform === getCreatorProfileLabel(creator) ? '' : platform;
  const displayBio = getCreatorBio(creator);
  const styleTags = getCreatorStyleTags(creator);
  const signatureWorks = getCreatorSignatureWorks(creator);
  const profileLabel = getCreatorProfileLabel(creator);
  const aliases = getCreatorAliases(creator);
  const socialHandle = getCreatorHandle(creator);
  const copySearchTerm = getCreatorCopySearchTerm(creator);
  const shownTags = tagsExpanded ? styleTags : styleTags.slice(0, 6);
  const shownSignatureWorks = worksExpanded ? signatureWorks : signatureWorks.slice(0, 4);
  return (
    <div className="glass-card p-3.5 sm:p-4 space-y-3 min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
        <GlassCapsule size="sm" onClick={onBack}>
          <ArrowLeft className="w-3.5 h-3.5" /> 返回列表
        </GlassCapsule>
        {creator ? (
          <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 min-w-0">
            <GlassCapsule
              size="sm"
              active={isSubscribed}
              disabled={busyKey === `sub-${creator.id}`}
              aria-pressed={isSubscribed}
              title={isSubscribed ? '点击取消追更' : '追更新作'}
              onClick={() => onToggleSubscribe(creator.id, creator.name)}
            >
              <Bell className="w-3.5 h-3.5" /> {isSubscribed ? '追更中' : '追更新作'}
            </GlassCapsule>
            {copySearchTerm ? (
              <GlassCapsule
                size="sm"
                title={`复制搜词：${copySearchTerm}`}
                onClick={() => onCopySearchTerm(copySearchTerm)}
              >
                <Copy className="w-3.5 h-3.5" /> 复制搜词
              </GlassCapsule>
            ) : null}
            {isAdmin ? (
              <GlassCapsule
                size="sm"
                dim
                disabled={busyKey === `crop-${creator.id}`}
                onClick={() => onCropAvatar(creator)}
              >
                <Camera className="w-3.5 h-3.5" /> 重裁头像
              </GlassCapsule>
            ) : null}
            {isAdmin && creator.open_duplicates > 0 ? (
              <GlassCapsule
                size="sm"
                dim
                active={showDedup}
                onClick={onOpenDedup}
              >
                <Layers className="w-3.5 h-3.5 text-[var(--gold)]" /> 查重 ({creator.open_duplicates})
              </GlassCapsule>
            ) : null}
          </div>
        ) : null}
      </div>

      {isLoading && !creator ? (
        <div className="flex flex-col sm:flex-row gap-3.5 items-start">
          <SkeletonBlock className="w-full sm:w-52 aspect-[16/10] rounded-2xl shrink-0" />
          <div className="flex-1 w-full space-y-2 py-1">
            <SkeletonBlock className="h-5 w-40 rounded-lg" />
            <SkeletonBlock className="h-3.5 w-64 max-w-full rounded-lg" />
            <SkeletonBlock className="h-3.5 w-48 max-w-full rounded-lg" />
          </div>
        </div>
      ) : creator ? (
        <div className="flex flex-col md:flex-row gap-3.5 items-start min-w-0">
          {visiblePreviews.length > 0 ? (
            <div className="w-full h-36 sm:h-auto sm:w-56 md:w-60 shrink-0 sm:aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] bg-[var(--card)]">
              <CreatorPreviewCollage
                urls={visiblePreviews}
                alt={creator.name}
                onImageError={markFailed}
              />
            </div>
          ) : null}

          <div className="flex-1 min-w-0 w-full space-y-2">
            <div className="flex items-start gap-2.5 min-w-0">
              {visiblePreviews.length === 0 ? (
                <div className="w-11 h-11 rounded-2xl bg-[var(--soft)] border border-[var(--stroke-hi)] flex items-center justify-center text-base font-bold text-[var(--ink)] shrink-0">
                  {initial}
                </div>
              ) : null}
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 min-w-0">
                  <h2
                    className="text-base sm:text-lg font-bold text-white leading-snug break-words"
                    title={creator.name}
                  >
                    {creator.name}
                  </h2>
                  <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums shrink-0">
                    {creator.item_count ?? worksCount} 部作品
                  </span>
                  {profileLabel ? (
                    <span
                      className="px-2 py-0.5 rounded-full text-[11px] bg-white/[0.06] border border-[var(--stroke)] text-[var(--text-dim)] max-w-full truncate"
                      title={profileLabel}
                    >
                      {profileLabel}
                    </span>
                  ) : null}
                </div>
                {displayPlatform || socialHandle || aliases.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-[var(--text-dim)] min-w-0">
                    {displayPlatform ? <span className="break-words">{displayPlatform}</span> : null}
                    {socialHandle && socialHandle !== displayPlatform ? (
                      <span className="text-[var(--text-faint)] break-all">{socialHandle}</span>
                    ) : null}
                    {aliases.length > 0 ? (
                      <span className="text-[var(--text-faint)] break-words">
                        别名：{aliases.slice(0, 4).join(' · ')}
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </div>

            {styleTags.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                {shownTags.map((tag) => (
                  <span
                    key={tag}
                    className="px-2 py-0.5 rounded-full text-[11px] bg-white/[0.06] border border-[var(--stroke)] text-white/85 max-w-full truncate"
                  >
                    {tag}
                  </span>
                ))}
                {styleTags.length > 6 ? (
                  <button
                    type="button"
                    onClick={() => setTagsExpanded((v) => !v)}
                    className="px-2 py-0.5 rounded-full text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    {tagsExpanded ? '收起标签' : `+${styleTags.length - 6}`}
                  </button>
                ) : null}
              </div>
            ) : null}

            {!privacyMasked && librarySummary(creator) && <div className="text-xs text-[var(--text-dim)]">
              {librarySummary(creator)} · 每部按最长实测片源合计
            </div>}
            {displayBio ? (
              <div className="space-y-1 min-w-0">
                <p
                  className={`text-xs text-[var(--text-dim)] leading-relaxed break-words ${
                    bioExpanded ? '' : 'line-clamp-2'
                  }`}
                >
                  {displayBio}
                </p>
                {displayBio.length > 90 ? (
                  <button
                    type="button"
                    onClick={() => setBioExpanded((v) => !v)}
                    className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    {bioExpanded ? '收起简介' : '展开简介'}
                  </button>
                ) : null}
              </div>
            ) : null}

            {signatureWorks.length > 0 ? (
              <div className="text-[11px] text-[var(--text-faint)] leading-relaxed break-words">
                <span className="text-[var(--text-dim)]">代表作：</span>
                <span>{shownSignatureWorks.join(' · ')}</span>
                {signatureWorks.length > 4 ? (
                  <button
                    type="button"
                    onClick={() => setWorksExpanded((v) => !v)}
                    className="ml-1.5 text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    {worksExpanded ? '收起' : `展开全部 (${signatureWorks.length})`}
                  </button>
                ) : null}
              </div>
            ) : null}
          </div>
        </div>
      ) : !isError ? (
        <div className="text-xs text-[var(--text-dim)]">未找到对应的创作者档案</div>
      ) : null}
    </div>
  );
};

type CreatorWallSort = 'count_desc' | 'latest_source' | 'recent' | 'name_asc';
type CreatorWorkItem = MediaItem & {
  source_summary?: string;
  latest_source_at?: string;
  first_source_at?: string;
};

const CREATOR_ORDER_OPTIONS: ReadonlyArray<readonly [CreatorDetailOrder, string]> = [
  ['default', '默认'],
  ['latest_source', '新到片源'],
  ['release', '发行时间'],
];

let lastCreatorScroll: { key: string; y: number } | null = null;

function readSavedWallSort(kind: string): CreatorWallSort {
  try {
    const saved = localStorage.getItem(`avera_creator_sort_${kind}`);
    if (saved === 'count_desc' || saved === 'latest_source' || saved === 'recent' || saved === 'name_asc') {
      return saved;
    }
  } catch {
    // ignore storage error
  }
  return 'count_desc';
}

function cleanWorkMeta(raw?: unknown): string {
  if (typeof raw !== 'string') return '';
  const value = raw.trim();
  return !value || /^[-—–]+$/.test(value) ? '' : value;
}

function formatWorkUtcDate(raw?: unknown): string {
  const trimmed = cleanWorkMeta(raw);
  if (!trimmed) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return trimmed;
  const iso =
    /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(trimmed) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(trimmed)
      ? `${trimmed.replace(' ', 'T')}Z`
      : trimmed;
  const parsed = new Date(iso);
  if (!Number.isNaN(parsed.getTime())) {
    const y = parsed.getFullYear();
    const m = String(parsed.getMonth() + 1).padStart(2, '0');
    const d = String(parsed.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }
  const match = trimmed.match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : '';
}

export const CreatorWallView: React.FC<CreatorWallViewProps> = ({
  creatorKind,
  searchQuery,
  isAdmin,
}) => {
  const navigate = useNavigate();
  const nav = useNavigationType();
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();
  const app = useApp();
  const { pushToast, authUser } = app;
  const privacyMasked = app.bossMode;
  const isInfluencer = creatorKind === 'cn_selfie';
  const viewer = authUser?.user_id ?? authUser?.id;

  const [sort, setSort] = useState<CreatorWallSort>(() => readSavedWallSort(creatorKind));
  useEffect(() => {
    setSort(readSavedWallSort(creatorKind));
  }, [creatorKind]);
  const updateSort = (next: CreatorWallSort) => {
    setSort(next);
    try {
      localStorage.setItem(`avera_creator_sort_${creatorKind}`, next);
    } catch {
      // ignore storage error
    }
  };
  // Sub-view state synced in URL searchParams so clicking into an item and pressing Back returns to the EXACT sub-view!
  const rawCreatorParam = Number(searchParams.get('creator') || 0);
  const selectedId = rawCreatorParam > 0 ? rawCreatorParam : null;
  const rawCreatorOrder = searchParams.get('creator_order');
  const creatorOrder: CreatorDetailOrder =
    rawCreatorOrder === 'latest_source' || rawCreatorOrder === 'release' ? rawCreatorOrder : 'default';
  const viewingUnassigned = searchParams.get('unassigned') === '1';
  const showDedup = searchParams.get('dedup') === '1';
  const scrollKey = `${viewer ?? 0}:${sort}:${searchQuery.trim()}:${creatorKind}:${selectedId ?? 0}:${creatorOrder}:${viewingUnassigned ? 1 : 0}:${showDedup ? 1 : 0}`;

  const setCreatorOrder = (nextOrder: CreatorDetailOrder) => {
    lastCreatorScroll = null;
    const next = new URLSearchParams(searchParams);
    if (nextOrder === 'default') next.delete('creator_order');
    else next.set('creator_order', nextOrder);
    setSearchParams(next, { replace: true });
  };

  const setSelectedId = (id: number | null) => {
    if (id !== null && id > 0 && selectedId === null) {
      lastCreatorScroll = { key: scrollKey, y: window.scrollY };
    }
    const next = new URLSearchParams(searchParams);
    next.delete('creator_order');
    if (id !== null && id > 0) {
      next.set('creator', String(id));
      next.delete('unassigned');
    } else {
      next.delete('creator');
    }
    setSearchParams(next);
  };
  const setViewingUnassigned = (open: boolean) => {
    const next = new URLSearchParams(searchParams);
    next.delete('creator_order');
    if (open) {
      next.set('unassigned', '1');
      next.delete('creator');
    } else {
      next.delete('unassigned');
    }
    setSearchParams(next);
  };
  const setShowDedup = (open: boolean | ((prev: boolean) => boolean)) => {
    const val = typeof open === 'function' ? open(showDedup) : open;
    const next = new URLSearchParams(searchParams);
    next.delete('creator_order');
    if (val) {
      next.set('dedup', '1');
      next.delete('creator');
      next.delete('unassigned');
    } else {
      next.delete('dedup');
    }
    setSearchParams(next);
  };
  const openWork = (workId: number) => {
    lastCreatorScroll = { key: scrollKey, y: window.scrollY };
    navigate(`/item/${workId}`);
  };
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [busyKey, setBusyKey] = useState('');
  const [sniffModal, setSniffModal] = useState<{ creatorName: string; loading: boolean; data: CreatorSniffResponse | null; error: string } | null>(null);
  const [clueStates, setClueStates] = useState<Record<string, string>>({});
  const clueGenRef = useRef(0), clueBusyRef = useRef(new Set<string>());
  const prevAuthUserRef = useRef(authUser);
  useEffect(() => { clueGenRef.current += 1; clueBusyRef.current.clear(); setClueStates({}); }, [authUser, sniffModal?.creatorName, !sniffModal]);
  useEffect(() => () => { clueGenRef.current += 1; clueBusyRef.current.clear(); }, []);
  useEffect(() => {
    if (isInfluencer && sniffModal) setSniffModal(null);
  }, [isInfluencer, sniffModal]);
  useEffect(() => {
    if (prevAuthUserRef.current === authUser) return;
    prevAuthUserRef.current = authUser;
    lastCreatorScroll = null;
    setSniffModal(null);
    setShowSuggestions(false);
    setBusyKey('');
    void qc.invalidateQueries({ queryKey: ['v1-creator-subscriptions'] });
    void qc.invalidateQueries({ queryKey: ['v1-creators-wall'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-detail'] });
    void qc.invalidateQueries({ queryKey: ['v1-unassigned-items'] });
  }, [authUser, qc]);
  const isClueItem = (it: CreatorSniffItem) => /^(magnet:|ed2k:)/i.test(String(it.uri || '').trim()) && /^(|magnet|ed2k)$/i.test(String(it.protocol || it.kind || '').trim());
  const clueLabels: Record<string, string> = { pending: '保存中…', wanted: '已想看', owned: '已入库', ignored: '已忽略', deferred: '已延后', shared: '已保留' };
  const handleKeepClue = async (it: CreatorSniffItem) => {
    const uri = String(it.uri || '').trim();
    if (!isClueItem(it) || clueBusyRef.current.has(uri) || clueStates[uri]) return;
    const gen = clueGenRef.current;
    clueBusyRef.current.add(uri);
    setClueStates((p) => ({ ...p, [uri]: 'pending' }));
    try {
      const res = await keepCreatorClue(it);
      if (clueGenRef.current !== gen) return;
      setClueStates((p) => ({ ...p, [uri]: res.state || 'wanted' }));
      pushToast(res.message || '已保留线索', res.state === 'wanted' || res.state === 'shared' ? 'accent' : 'info');
      for (const queryKey of [['v1-pool-items'], ['v1-pool-channels'], ['radar', 'feed']]) void qc.invalidateQueries({ queryKey });
    } catch {
      if (clueGenRef.current !== gen) return;
      setClueStates((p) => { const n = { ...p }; delete n[uri]; return n; });
      pushToast('保留线索失败，请稍后重试', 'danger');
    } finally { if (clueGenRef.current === gen) clueBusyRef.current.delete(uri); }
  };

  const { data: subResp, isError: subError, refetch: refetchSubs } = useQuery({
    queryKey: ['v1-creator-subscriptions', viewer],
    queryFn: () => fetchCreatorSubscriptionsV1(),
    enabled: creatorKind === 'cn_selfie' || creatorKind === 'creators',
  });
  const subscribedIds = useMemo(
    () => new Set<number>(subError ? [] : (subResp?.creator_ids ?? [])),
    [subError, subResp?.creator_ids],
  );

  const handleCopySearchTerm = async (term: string) => {
    const trimmed = term.trim();
    if (!trimmed) return;
    const ok = await copyToClipboard(trimmed);
    pushToast(ok ? `已复制搜词：${trimmed}` : '复制失败，请手动复制', ok ? 'accent' : 'danger');
  };

  const handleSniffCreator = async (creatorId: number, creatorName: string) => {
    if (isInfluencer) return;
    setSniffModal({ creatorName, loading: true, data: null, error: '' });
    try {
      const res = await sniffCreatorResourcesV1(creatorId, 20);
      setSniffModal({ creatorName, loading: false, data: res, error: '' });
    } catch (e) {
      setSniffModal({
        creatorName,
        loading: false,
        data: null,
        error: formatFriendlyError(e, '嗅探请求失败，请稍后重试'),
      });
    }
  };

  const handleToggleSubscribe = async (creatorId: number, creatorName: string) => {
    setBusyKey(`sub-${creatorId}`);
    try {
      const nextSub = !subscribedIds.has(creatorId);
      const res = await toggleCreatorSubscribeV1(creatorId, nextSub);
      const addedMsg = isInfluencer
        ? `已追更「${creatorName}」`
        : `已将「${creatorName}」加入自动追更嗅探`;
      pushToast(res.subscribed ? addedMsg : `已取消追更「${creatorName}」`, res.subscribed ? 'accent' : 'info');
      await refetchSubs();
    } catch (e) {
      pushToast(formatFriendlyError(e, '追更操作失败，请稍后重试'), 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleCropAvatar = async (cr: CreatorV1) => {
    setBusyKey(`crop-${cr.id}`);
    try {
      await cropCreatorAvatarV1(cr.id);
      pushToast(`已为「${cr.name}」重新裁切头像`, 'accent');
      invalidateAll();
    } catch (e) {
      pushToast(formatFriendlyError(e, '重裁头像失败，请确认存在本地清晰帧'), 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const [personSearch, setPersonSearch] = useState('');
  const [newFolderCreator, setNewFolderCreator] = useState<Record<string, string>>({});
  const { data: unassignedFoldersResp } = useQuery({
    queryKey: ['v1-unassigned-folders', creatorKind, viewer],
    queryFn: () => fetchUnassignedFoldersV1('cn_selfie'),
    enabled: isAdmin && viewingUnassigned && creatorKind === 'cn_selfie',
  });
  const unassignedFolders: UnassignedFolderV1[] = unassignedFoldersResp?.folders ?? [];
  const unassigned = useInfiniteQuery({
    queryKey: ['v1-unassigned-items', 'pages', creatorKind, searchQuery.trim(), viewer],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchUnassignedItemsV1('cn_selfie', searchQuery.trim(), 120, pageParam),
    getNextPageParam: (last, _, offset) => offset + 120 < last.total ? offset + 120 : undefined,
    enabled: creatorKind === 'cn_selfie',
  });
  const { isLoading: unassignedLoading, refetch: refetchUnassigned } = unassigned;
  const unassignedError = unassigned.isError && !unassigned.data;
  const searchPerson = viewingUnassigned && isAdmin;
  const term = searchPerson ? personSearch.trim() : searchQuery.trim();
  const wall = useInfiniteQuery({
    queryKey: ['v1-creators-wall', 'pages', creatorKind, term, sort, viewer, searchPerson],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchCreatorsV1({
      creator_kind: creatorKind, owned_only: isInfluencer && !searchPerson || undefined,
      q: term || undefined, sort, limit: 120, offset: pageParam,
    }),
    getNextPageParam: (last, _, offset) => offset + 120 < last.total ? offset + 120 : undefined,
  });
  const { isLoading, refetch: refetchList } = wall;
  const listError = wall.isError && !wall.data;
  const morePeople = wall.hasNextPage && <div className="flex justify-center py-2">
    <GlassCapsule size="sm" disabled={wall.isFetching} onClick={() => void wall.fetchNextPage()}>
      {wall.isFetchNextPageError ? '重试加载' : '加载更多创作者'}
    </GlassCapsule></div>;

  const {
    data: workPages, isLoading: detailLoading, isError, refetch: refetchDetail,
    hasNextPage, fetchNextPage, isFetchingNextPage, isFetchNextPageError,
  } = useInfiniteQuery({
    queryKey: ['v1-creator-detail', selectedId, viewer, isInfluencer, creatorOrder],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchCreatorDetailV1(selectedId!, isInfluencer, pageParam, creatorOrder),
    getNextPageParam: (last, _, offset) =>
      last.has_more && last.works.length ? offset + last.works.length : undefined,
    enabled: selectedId !== null,
  });
  const detailResp = workPages?.pages[0];
  const detailError = isError && !detailResp;
  const works = useMemo(() => {
    const rows = (workPages?.pages ?? []).flatMap(page => page.works);
    return Array.from(new Map(rows.map(work => [work.id, work])).values());
  }, [workPages]);

  const { data: suggestionsResp } = useQuery({
    queryKey: ['v1-creator-suggestions'],
    queryFn: () => fetchCreatorSuggestionsV1(16),
    enabled: isAdmin && selectedId === null && creatorKind === 'cn_selfie',
  });

  const { data: dedupResp, refetch: refetchDedup } = useQuery({
    queryKey: ['v1-dedup-candidates', showDedup],
    queryFn: () => fetchDedupCandidatesV1('open', 40),
    enabled: isAdmin && (showDedup || creatorKind === 'cn_selfie'),
  });

  const creators = Array.from(new Map(wall.data?.pages.flatMap(page => page.items.map(c => [c.id, c] as const))).values());
  const totalCreators = wall.data?.pages[0]?.total ?? creators.length;
  const duplicateNameKeys = useMemo(() => {
    const counts = new Map<string, number>();
    for (const c of creators) {
      const key = (c.name || '').trim().toLowerCase();
      if (!key) continue;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    const dups = new Set<string>();
    for (const [key, count] of counts) {
      if (count > 1) dups.add(key);
    }
    return dups;
  }, [creators]);
  const unassignedItems = Array.from(new Map(unassigned.data?.pages.flatMap(page => page.items.map(c => [c.id,c] as const))).values());
  const unassignedTotal = unassigned.data?.pages[0]?.total ?? unassignedItems.length;
  const suggestions = suggestionsResp?.items ?? [];
  const dedupItems = dedupResp?.items ?? [];
  const dedupTotal = dedupResp?.total ?? dedupItems.length;

  const restoreReady =
    selectedId !== null
      ? !detailLoading && works.length > 0
      : viewingUnassigned
        ? !unassignedLoading && unassignedItems.length > 0
        : !isLoading && creators.length > 0;
  useEffect(() => {
    if (nav !== 'POP' || !restoreReady || !lastCreatorScroll || lastCreatorScroll.key !== scrollKey) return;
    const y = lastCreatorScroll.y;
    lastCreatorScroll = null;
    const raf = window.requestAnimationFrame(() => window.scrollTo({ top: y }));
    return () => window.cancelAnimationFrame(raf);
  }, [nav, restoreReady, scrollKey]);

  const invalidateAll = () => {
    void qc.invalidateQueries({ queryKey: ['v1-creators-wall'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-detail'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-suggestions'] });
    void qc.invalidateQueries({ queryKey: ['v1-dedup-candidates'] });
    void qc.invalidateQueries({ queryKey: ['v1-unassigned-items'] });
    void qc.invalidateQueries({ queryKey: ['v1-unassigned-folders'] });
  };

  // Sub-view C: Standalone / unassigned clips drawer
  if (viewingUnassigned && creatorKind === 'cn_selfie') {
    return (
      <div className="space-y-4">
        <div className="glass-card p-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 sm:gap-3">
            <GlassCapsule size="sm" onClick={() => setViewingUnassigned(false)}>
              <ArrowLeft className="w-3.5 h-3.5" /> 返回网黄列表
            </GlassCapsule>
            <h2 className="text-base font-bold text-white">未归属散片 / 孤片</h2>
            <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums">
              {unassignedTotal} 部
            </span>
          </div>
          <span className="text-xs text-[var(--text-dim)]">{isAdmin ? "可打开作品或为散片选择创作者" : "打开作品查看可用片源"}</span>
        </div>

        {isAdmin && unassignedFolders.length > 0 ? (
          <div className="glass-card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <FolderOpen className="w-4 h-4 text-[var(--ink)] shrink-0" />
                <h3 className="text-sm font-semibold text-white">按文件夹一键归类</h3>
                <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                  {unassignedFolders.length} 个目录
                </span>
              </div>
              <span className="text-[11px] text-[var(--text-dim)]">
                归入后自动记住该目录，后续新视频扫完自动归到同一创作者
              </span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {unassignedFolders.map((f) => {
                const fkey = `${f.library_key}::${f.folder}`;
                const busy = busyKey === `folder-${fkey}`;
                const draftName = newFolderCreator[fkey] ?? '';
                return (
                  <div
                    key={fkey}
                    className="rounded-xl border border-[var(--stroke)] bg-white/[0.03] p-3 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-xs font-semibold text-white truncate" title={f.folder}>
                          {f.folder}
                        </div>
                        <div className="text-[11px] text-[var(--text-faint)] truncate">
                          {f.library_name || f.library_key} · {f.item_count} 部
                        </div>
                      </div>
                    </div>
                    {f.sample_titles.length > 0 ? (
                      <div className="text-[11px] text-[var(--text-dim)] truncate">
                        示例：{f.sample_titles.slice(0, 2).join(' / ')}
                      </div>
                    ) : null}
                    <div className="flex flex-wrap items-center gap-1.5">
                      {creators.length > 0 ? (
                        <select
                          defaultValue=""
                          disabled={busy}
                          onChange={async (e) => {
                            const cid = Number(e.target.value);
                            if (!cid) return;
                            setBusyKey(`folder-${fkey}`);
                            try {
                              const res = await claimFolderToCreatorV1({
                                library_key: f.library_key,
                                folder: f.folder,
                                creator_id: cid,
                                remember: true,
                              });
                              pushToast(
                                `已将「${f.folder}」下 ${res.claimed} 部归入「${res.creator_name}」，后续自动归类`,
                                'accent',
                              );
                              invalidateAll();
                            } catch (err) {
                              pushToast(formatFriendlyError(err, '目录归类失败，请稍后重试'), 'danger');
                            } finally {
                              setBusyKey('');
                            }
                          }}
                          className="flex-1 min-w-[140px] px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-[11px] text-white cursor-pointer"
                        >
                          <option value="" className="bg-[#161215]">整文件夹归给已有创作者…</option>
                          {creators.map((c) => (
                            <option key={c.id} value={c.id} className="bg-[#161215]">
                              {c.name} ({c.item_count}部)
                            </option>
                          ))}
                        </select>
                      ) : null}
                      <div className="flex items-center gap-1 flex-1 min-w-[160px]">
                        <input
                          type="text"
                          value={draftName}
                          disabled={busy}
                          placeholder="或输入新创作者名"
                          onChange={(e) => setNewFolderCreator((prev) => ({ ...prev, [fkey]: e.target.value }))}
                          className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-[11px] text-white placeholder:text-[var(--text-faint)]"
                        />
                        <button
                          type="button"
                          disabled={busy || !draftName.trim()}
                          onClick={async () => {
                            const name = draftName.trim();
                            if (!name) return;
                            setBusyKey(`folder-${fkey}`);
                            try {
                              const res = await claimFolderToCreatorV1({
                                library_key: f.library_key,
                                folder: f.folder,
                                creator_name: name,
                                remember: true,
                              });
                              setNewFolderCreator((prev) => ({ ...prev, [fkey]: '' }));
                              pushToast(
                                `已新建「${res.creator_name}」并归入 ${res.claimed} 部，后续自动归类`,
                                'accent',
                              );
                              invalidateAll();
                            } catch (err) {
                              pushToast(formatFriendlyError(err, '目录归类失败，请稍后重试'), 'danger');
                            } finally {
                              setBusyKey('');
                            }
                          }}
                          className="px-2.5 py-1.5 rounded-lg border border-[var(--accent)] bg-[var(--soft)] text-[11px] font-medium text-[var(--ink)] disabled:opacity-45 shrink-0 cursor-pointer"
                        >
                          归入
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ) : null}

        {isAdmin && <div className="flex flex-wrap items-center gap-2">
          <input type="search" placeholder="按姓名或别名查找可归入的创作者" value={personSearch}
            className="w-full sm:w-72 rounded-xl px-3 py-2 text-sm bg-[var(--card)] border border-[var(--stroke)]"
            onChange={e => setPersonSearch(e.target.value)} />
          {morePeople}
          {listError ? <button onClick={() => void refetchList()}>重新加载创作者</button> :
            !isLoading && !creators.length && <span className="text-xs">找不到可归入的创作者</span>}
        </div>}
        {unassignedLoading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-video rounded-2xl" />
            ))}
          </div>
        ) : unassignedError ? (
          <EmptyGlassState
            title="暂时无法加载未归属散片"
            desc="可能登录已过期或暂无访问权限，请稍后重试。"
            action={
              <GlassCapsule size="sm" onClick={() => void refetchUnassigned()}>
                重新加载
              </GlassCapsule>
            }
          />
        ) : unassignedItems.length === 0 ? (
          <EmptyGlassState title="已全部归集完毕" desc="当前没有未归属的散片。" />
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {unassignedItems.map((w) => {
              const thumb = w.fanart || w.poster || '';
              const coverHint = privacyMasked ? null : normalizeCoverHint(w.cover_hint);
              return (
                <div key={w.id} className="glass-card overflow-hidden flex flex-col">
                  <div
                    onClick={() => openWork(w.id)}
                    className="relative aspect-video bg-black/50 overflow-hidden cursor-pointer group"
                  >
                    <SafeWorkThumb
                      src={thumb ? transport.resolveMediaUrl(thumb) : ''}
                      alt={w.title || w.number}
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      fallback={coverHint ? <LibraryCoverHint hint={coverHint} layout="landscape" safeOverlay={false} /> : undefined}
                    />
                  </div>
                  <div className="p-3 space-y-2 flex-1 flex flex-col justify-between">
                  {thumb || !coverHint ? (
                      <div
                        onClick={() => openWork(w.id)}
                        className="text-xs font-semibold text-white line-clamp-2 cursor-pointer hover:text-[var(--ink)] break-words"
                      >
                        {w.title || w.number}
                      </div>
                  ) : null}
                    {isAdmin && creators.length > 0 ? (
                      <select
                        defaultValue=""
                        disabled={busyKey === `assign-${w.id}`}
                        onChange={async (e) => {
                          const cid = Number(e.target.value);
                          if (!cid) return;
                          setBusyKey(`assign-${w.id}`);
                          try {
                            const res = await claimItemToCreatorV1(cid, w.id);
                            pushToast(`已归入「${String((res as { creator_name?: string }).creator_name || '')}」`, 'accent');
                            invalidateAll();
                          } catch (err) {
                            pushToast(formatFriendlyError(err, '归入操作失败，请稍后重试'), 'danger');
                          } finally {
                            setBusyKey('');
                          }
                        }}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-[11px] text-white cursor-pointer"
                      >
                        <option value="" className="bg-[#161215]">归入已有网黄…</option>
                        {creators.map((c) => (
                          <option key={c.id} value={c.id} className="bg-[#161215]">
                            {c.name} ({c.item_count}部)
                          </option>
                        ))}
                      </select>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        )}
        {unassigned.hasNextPage && <GlassCapsule disabled={unassigned.isFetching} onClick={() => void unassigned.fetchNextPage()}>
          {unassigned.isFetchNextPageError ? '重试加载' : '加载更多散片'}
        </GlassCapsule>}
      </div>
    );
  }

  function renderSniffModal() {
    if (!sniffModal) return null;
    const items = sniffModal.data?.items ?? [];
    return (
      <div
        className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        onClick={() => setSniffModal(null)}
      >
        <div
          className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-5 space-y-4 max-h-[82vh] flex flex-col"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="text-sm font-bold text-white flex items-center gap-2">
                <Magnet className="w-4 h-4 text-[var(--ink)] shrink-0" />
                <span className="truncate">自动嗅探资源 · {sniffModal.creatorName}</span>
              </div>
              {sniffModal.data?.queries?.length ? (
                <div className="text-[11px] text-[var(--text-faint)] mt-0.5 truncate">
                  检索词：{sniffModal.data.queries.join(' · ')}
                </div>
              ) : null}
            </div>
            <button
              type="button"
              onClick={() => setSniffModal(null)}
              className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="overflow-y-auto space-y-2 pr-1">
            <CreatorSourceNotice failed={sniffModal.data?.failed_sources} hasItems={!!sniffModal.data?.items?.length}/>
            {sniffModal.loading ? (
              <div className="py-10 text-center text-xs text-[var(--text-dim)]">
                正在扩展别名与社交账号，跨公开索引源嗅探并过滤水印垃圾…
              </div>
            ) : sniffModal.error ? (
              <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-400/25 text-xs text-rose-200">
                {sniffModal.error}
              </div>
            ) : items.length === 0 ? (
              <EmptyGlassState
                title="暂未嗅探到可用直链或磁力"
                desc={sniffModal.data?.note || '可在设置中配置刮削代理或安装自定义嗅探源插件扩展抓取渠道。'}
              />
            ) : (
              items.map((it, idx) => (
                <div
                  key={`${it.uri}-${idx}`}
                  className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-3"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="text-xs font-medium text-white line-clamp-2">{it.title || it.label || it.uri}</div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                      {it.size_text ? (
                        <span className="px-1.5 py-0.5 rounded bg-white/[0.08] text-white/85 tabular-nums">{it.size_text}</span>
                      ) : null}
                      {it.source ? (
                        <span className="px-1.5 py-0.5 rounded bg-white/[0.06] text-[var(--text-dim)]">{it.source}</span>
                      ) : null}
                      {(it.badges ?? []).map((b) => (
                        <span key={b} className="px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)]">{b}</span>
                      ))}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {isClueItem(it) && <button type="button" disabled={Boolean(clueStates[String(it.uri || '').trim()])} title="仅保留线索到我的待审池，不触发下载" onClick={() => void handleKeepClue(it)} className="cursor-pointer whitespace-nowrap rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-1 text-[11px] font-medium text-[var(--ink)] hover:border-[var(--stroke-hi)] disabled:cursor-not-allowed disabled:opacity-60">{clueLabels[clueStates[String(it.uri || '').trim()]] || '想看'}</button>}
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        const ok = await copyToClipboard(it.uri);
                        pushToast(ok ? '已复制磁力/资源链接' : '复制失败，请手动复制', ok ? 'accent' : 'danger');
                      }}
                    >
                      <Copy className="w-3 h-3" /> 复制
                    </GlassCapsule>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    );
  }

  // Sub-view B: Drilled-down creator works
  if (selectedId !== null) {
    const cr = detailResp?.creator;
    const avatarSrc = cr?.avatar_url || cr?.preview_images?.[0] || cr?.preview_posters?.[0] || '';
    const nonInfluencerPlatform = getCreatorPlatform(cr);
    const handleUnlinkWork = async (workId: number) => {
      if (busyKey.startsWith('unlink-')) return;
      setBusyKey(`unlink-${workId}`);
      try {
        await unlinkCreatorWorkV1(selectedId, workId);
        pushToast('已从该创作者档案移出', 'info');
        invalidateAll();
      } catch (err) {
        pushToast(formatFriendlyError(err, '移出操作失败，请稍后重试'), 'danger');
      } finally {
        setBusyKey('');
      }
    };
    return (
      <div className="space-y-4">
        {isInfluencer ? (
          <LocalInfluencerProfileHeader
            creator={cr}
            worksCount={cr?.item_count ?? works.length}
            isLoading={detailLoading}
            isError={detailError}
            isSubscribed={cr ? subscribedIds.has(cr.id) : false}
            isAdmin={isAdmin}
            privacyMasked={privacyMasked}
            showDedup={showDedup}
            busyKey={busyKey}
            onBack={() => setSelectedId(null)}
            onToggleSubscribe={(id, name) => void handleToggleSubscribe(id, name)}
            onCopySearchTerm={(term) => void handleCopySearchTerm(term)}
            onCropAvatar={(creator) => void handleCropAvatar(creator)}
            onOpenDedup={() => {
              setSelectedId(null);
              setShowDedup(true);
            }}
          />
        ) : (
          <div className="glass-card p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 min-w-0">
              <GlassCapsule size="sm" onClick={() => setSelectedId(null)}>
                <ArrowLeft className="w-3.5 h-3.5" /> 返回列表
              </GlassCapsule>
              <div className="w-11 h-11 rounded-full overflow-hidden border border-[var(--stroke-hi)] bg-white/[0.06] shrink-0 flex items-center justify-center">
                <SafeAvatarImg
                  src={avatarSrc ? transport.resolveMediaUrl(avatarSrc) : ''}
                  alt={cr?.name || ''}
                  className="w-full h-full object-cover"
                  fallback={<UserRound className="w-5 h-5 text-[var(--text-dim)]" />}
                />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-base font-bold text-white break-words">
                    {cr?.name || (detailLoading ? '加载中…' : '创作者档案')}
                  </h2>
                  {cr ? (
                    <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums shrink-0">
                      {cr.item_count ?? works.length} 部作品
                    </span>
                  ) : null}
                </div>
                {nonInfluencerPlatform ? (
                  <div className="text-[11px] text-[var(--text-dim)]">{nonInfluencerPlatform}</div>
                ) : null}
              </div>
            </div>
            {cr ? (
              <div className="flex flex-wrap items-center gap-2">
                <GlassCapsule
                  size="sm"
                  onClick={() => void handleSniffCreator(cr.id, cr.name)}
                >
                  <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" /> 嗅探资源
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={subscribedIds.has(cr.id)}
                  disabled={busyKey === `sub-${cr.id}`}
                  aria-pressed={subscribedIds.has(cr.id)}
                  title={subscribedIds.has(cr.id) ? '点击取消追更' : '追更新作'}
                  onClick={() => void handleToggleSubscribe(cr.id, cr.name)}
                >
                  <Bell className="w-3.5 h-3.5" /> {subscribedIds.has(cr.id) ? '追更中' : '追更新作'}
                </GlassCapsule>
                {isAdmin ? (
                  <GlassCapsule
                    size="sm"
                    disabled={busyKey === `crop-${cr.id}`}
                    onClick={() => void handleCropAvatar(cr)}
                  >
                    <Camera className="w-3.5 h-3.5" /> 重裁头像
                  </GlassCapsule>
                ) : null}
                {isAdmin && cr.open_duplicates > 0 ? (
                  <GlassCapsule
                    size="sm"
                    active={showDedup}
                    onClick={() => {
                      setSelectedId(null);
                      setShowDedup(true);
                    }}
                  >
                    <Copy className="w-3.5 h-3.5 text-[var(--gold)]" /> 查重 ({cr.open_duplicates})
                  </GlassCapsule>
                ) : null}
              </div>
            ) : null}
          </div>
        )}

        {!detailError ? (
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs min-w-0">
            <div className="flex flex-wrap items-center gap-1.5 min-w-0" role="group" aria-label="作品顺序">
              <span className="text-[var(--text-dim)] shrink-0">作品顺序</span>
              {CREATOR_ORDER_OPTIONS.map(([key, label]) => (
                <GlassCapsule
                  key={key}
                  size="sm"
                  active={creatorOrder === key}
                  aria-pressed={creatorOrder === key}
                  onClick={() => setCreatorOrder(key)}
                >
                  {label}
                </GlassCapsule>
              ))}
            </div>
            {works.length > 0 ? (
              <span className="text-[11px] text-[var(--text-faint)] tabular-nums shrink-0">
                {detailResp?.total && detailResp.total > works.length
                  ? `已显示 ${works.length} / ${detailResp.total} 部`
                  : `共 ${detailResp?.total ?? works.length} 部`}
              </span>
            ) : null}
          </div>
        ) : null}

        {detailLoading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-video rounded-2xl" />
            ))}
          </div>
        ) : detailError ? (
          <EmptyGlassState
            title="暂时无法加载这位创作者的档案"
            desc="可能没有查看权限、登录已过期，或档案已被移出，请稍后重试。"
            action={
              <div className="flex flex-wrap items-center justify-center gap-2">
                <GlassCapsule size="sm" onClick={() => setSelectedId(null)}>
                  返回列表
                </GlassCapsule>
                <GlassCapsule size="sm" onClick={() => void refetchDetail()}>
                  重新加载
                </GlassCapsule>
              </div>
            }
          />
        ) : works.length === 0 ? (
          <EmptyGlassState title="该创作者名下暂无可见作品" desc="可能已被移出或不在当前权限范围内。" />
        ) : isInfluencer || works.every(w => !w.poster && !w.fanart) ? (
          <CreatorWorkShelf
            works={works}
            order={creatorOrder}
            onOpen={openWork}
            onUnlink={isAdmin ? (workId) => void handleUnlinkWork(workId) : undefined}
            busy={busyKey.startsWith('unlink-')}
            privacyMasked={privacyMasked}
          />
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {works.map((w) => {
              const workExt = w as CreatorWorkItem;
              const thumb = w.fanart || w.poster || '';
              const coverHint = privacyMasked ? null : normalizeCoverHint(w.cover_hint);
              const sourceSummary = privacyMasked ? '' : cleanWorkMeta(workExt.source_summary);
              const releaseDate = cleanWorkMeta(w.release_date) || cleanWorkMeta(w.release);
              const latestDate = formatWorkUtcDate(workExt.latest_source_at);
              const orderDateLabel =
                creatorOrder === 'latest_source'
                  ? (latestDate ? `新到 ${latestDate}` : '新到日期未知')
                  : creatorOrder === 'release'
                    ? (releaseDate ? `发行 ${releaseDate}` : '发行日期未知')
                    : '';
              const showFullFooter = Boolean(thumb || !coverHint);
              const showCompactFacts = !showFullFooter && !privacyMasked && Boolean(sourceSummary || orderDateLabel);
              return (
                <div
                  key={w.id}
                  onClick={() => openWork(w.id)}
                  className="group glass-card overflow-hidden cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] transition-all flex flex-col min-w-0"
                >
                  <div className="relative aspect-video bg-black/50 overflow-hidden">
                    <SafeWorkThumb
                      src={thumb ? transport.resolveMediaUrl(thumb) : ''}
                      alt={w.title || w.number}
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      fallback={coverHint ? <LibraryCoverHint hint={coverHint} layout="landscape" safeOverlay={false} /> : undefined}
                    />
                    {isAdmin ? (
                      <button
                        type="button"
                        title="移出该创作者名下"
                        disabled={busyKey === `unlink-${w.id}`}
                        onClick={async (e) => {
                          e.stopPropagation();
                          await handleUnlinkWork(w.id);
                        }}
                        className="absolute top-2 right-2 w-7 h-7 rounded-full bg-black/65 text-white/80 hover:text-white opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity flex items-center justify-center cursor-pointer disabled:opacity-50"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    ) : null}
                  </div>
                  {showFullFooter ? (
                    <div className="p-3 space-y-1 min-w-0">
                      <div className="text-xs font-semibold text-white line-clamp-2 leading-snug break-words" title={w.title || w.number}>
                        {w.title || w.number}
                      </div>
                      {sourceSummary ? (
                        <div className="text-[11px] text-[var(--ink)]/90 truncate tabular-nums leading-snug" title={sourceSummary}>
                          {sourceSummary}
                        </div>
                      ) : null}
                      <div className="text-[11px] text-[var(--text-dim)] flex items-center justify-between gap-2 tabular-nums min-w-0">
                        {creatorOrder === 'latest_source' ? (
                          <span className={latestDate ? 'shrink-0 text-[var(--ink)]' : 'shrink-0 text-[var(--text-faint)]'}>
                            {latestDate ? `新到 ${latestDate}` : '新到日期未知'}
                          </span>
                        ) : creatorOrder === 'release' ? (
                          <span className={releaseDate ? 'shrink-0 text-[var(--ink)]' : 'shrink-0 text-[var(--text-faint)]'}>
                            {releaseDate || '发行日期未知'}
                          </span>
                        ) : (
                          <span className="shrink-0">{releaseDate || '—'}</span>
                        )}
                        {w.studio ? <span className="truncate">{w.studio}</span> : null}
                      </div>
                    </div>
                  ) : showCompactFacts ? (
                    <div className="px-3 py-2 space-y-0.5 min-w-0 border-t border-[var(--stroke)]">
                      {sourceSummary ? (
                        <div className="text-[11px] text-[var(--ink)]/90 truncate tabular-nums leading-snug" title={sourceSummary}>
                          {sourceSummary}
                        </div>
                      ) : null}
                      {orderDateLabel ? (
                        <div className={`text-[11px] truncate tabular-nums ${orderDateLabel.endsWith('未知') ? 'text-[var(--text-faint)]' : 'text-[var(--ink)]'}`}>
                          {orderDateLabel}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
        {hasNextPage && (
          <div className="flex items-center justify-center gap-3 py-3">
            <span className="text-xs tabular-nums text-[var(--text-dim)]">
              {isFetchNextPageError ? '后续作品未加载，已保留前面的内容' : `已显示 ${works.length} / ${detailResp?.total ?? cr?.item_count} 部`}
            </span>
            <GlassCapsule size="sm" disabled={isFetchingNextPage}
              onClick={() => void fetchNextPage({ cancelRefetch: false })}>
              {isFetchingNextPage ? '加载中…' : isFetchNextPageError ? '重试' : '显示更多作品'}
            </GlassCapsule>
          </div>
        )}
        {!isInfluencer ? renderSniffModal() : null}
      </div>
    );
  }

  // Sub-view A: Creator avatar wall + optional inline dedup & suggestions (STRICTLY owned local library!)
  return (
    <div className="space-y-2 md:space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[var(--text-dim)] tabular-nums hidden md:inline">
            我已收录 {totalCreators} 位{creatorKind === 'western_performer' ? '欧美演员' : '网黄 / 创作者'}
          </span>
          <select aria-label="创作者排序" value={sort} onChange={e => updateSort(e.target.value as typeof sort)}
            className="md:hidden py-1 px-1.5 rounded-full bg-[var(--card)] border border-[var(--stroke)] text-[var(--ink)]">
            <option value="count_desc">按作品数</option><option value="latest_source">新增片源</option>
            <option value="recent">资料更新</option><option value="name_asc">按名称</option>
          </select>
          <div className="hidden md:flex flex-wrap items-center gap-1">
            {(
              [
                ['count_desc', '按作品数'],
                ['latest_source', '新增片源'],
                ['recent', '资料更新'],
                ['name_asc', '按名称'],
              ] as const
            ).map(([k, lbl]) => (
              <GlassCapsule key={k} size="sm" active={sort === k} onClick={() => updateSort(k)}>
                {lbl}
              </GlassCapsule>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="md:hidden text-[var(--text-dim)]">{totalCreators} 位</span>
          {creatorKind === 'cn_selfie' ? (
            <GlassCapsule
              size="sm"
              edgeLight
              onClick={() => navigate('/discover?tab=creators')}
              title="前往发现页浏览站外创作者与榜单"
            >
              <Compass className="w-3.5 h-3.5 text-[var(--ink)]" /><span className="hidden md:inline">去发现页逛站外热榜</span><span className="md:hidden">热榜</span>
              <ArrowUpRight className="w-3.5 h-3.5 text-[var(--ink)]" />
            </GlassCapsule>
          ) : null}
          {isAdmin ? (
            <>
              {suggestions.length > 0 ? (
                <GlassCapsule
                  size="sm"
                  active={showSuggestions}
                  onClick={() => setShowSuggestions((v) => !v)}
                >
                  <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /><span className="hidden md:inline">待</span>归集 ({suggestions.length})
                </GlassCapsule>
              ) : null}
              <GlassCapsule
                size="sm"
                active={showDedup}
                onClick={() => setShowDedup((v) => !v)}
              >
                <Layers className="w-3.5 h-3.5 text-[var(--gold)]" /><span className="hidden md:inline">视觉</span>查重
                {dedupTotal > 0 ? (
                  <span className="ml-1 px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-[var(--accent)] text-[var(--on-accent)] tabular-nums">
                    {dedupTotal}
                  </span>
                ) : null}
              </GlassCapsule>
            </>
          ) : null}
        </div>
      </div>

      {/* Collapsible unclaimed creator suggestions */}
      {isAdmin && showSuggestions && suggestions.length > 0 ? (
        <div className="glass-card p-4 space-y-2.5 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-white">高置信待归集创作者（一键建卡，以后自动归拢）</span>
            <button
              type="button"
              onClick={() => setShowSuggestions(false)}
              className="text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              收起
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            {suggestions.map((sg) => (
              <div
                key={sg.name}
                className="inline-flex items-center gap-1.5 pl-3 pr-1.5 py-1 rounded-full bg-white/[0.05] border border-[var(--stroke)]"
              >
                <span className="font-medium text-white">{sg.name}</span>
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{sg.count} 部</span>
                <button
                  type="button"
                  disabled={busyKey === `claim-${sg.name}`}
                  onClick={async () => {
                    setBusyKey(`claim-${sg.name}`);
                    try {
                      await claimCreatorSuggestionV1(sg.name, sg);
                      pushToast(`已归拢「${sg.name}」`, 'accent');
                      invalidateAll();
                    } catch (err) {
                      pushToast(formatFriendlyError(err, '建卡操作失败，请稍后重试'), 'danger');
                    } finally {
                      setBusyKey('');
                    }
                  }}
                  className="px-2 py-0.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-semibold cursor-pointer"
                >
                  建卡
                </button>
                <button
                  type="button"
                  title="忽略并拉黑"
                  disabled={busyKey === `dismiss-${sg.name}`}
                  onClick={async () => {
                    setBusyKey(`dismiss-${sg.name}`);
                    try {
                      await dismissCreatorSuggestionV1(sg.name);
                      invalidateAll();
                    } catch (err) {
                      pushToast(formatFriendlyError(err, '忽略操作失败，请稍后重试'), 'danger');
                    } finally {
                      setBusyKey('');
                    }
                  }}
                  className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* Inline visual dedup side-by-side drawer with persuasive evidence */}
      {isAdmin && showDedup ? (
        <div className="glass-card p-4 space-y-3 text-xs border-[rgba(var(--ink-rgb),0.45)]">
          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="font-semibold text-white">视觉指纹查重</div>
              <div className="text-[11px] text-[var(--text-dim)]">
                合并仅折叠为同影片多版本，不删除原始视频文件。
              </div>
            </div>
            <GlassCapsule size="sm" onClick={() => setShowDedup(false)}>
              关闭查重
            </GlassCapsule>
          </div>
          {dedupItems.length === 0 ? (
            <div className="py-6 text-center text-[var(--text-dim)]">当前没有待处理的视觉重复视频。</div>
          ) : (
            <div className="space-y-3.5 max-h-[640px] overflow-y-auto pr-1">
              {dedupItems.slice(0, 20).map((cand) => {
                const recKeep = cand.recommended_keep === 'b' ? 'b' : 'a';
                return (
                  <div
                    key={cand.id}
                    className="p-3.5 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 min-w-0">
                        <span className="px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] font-bold tabular-nums shrink-0">
                          相似度 {Math.round(cand.confidence)}%
                        </span>
                        {cand.match_label ? (
                          <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-white/90 text-[11px] shrink-0">
                            {cand.match_label}
                          </span>
                        ) : null}
                        {cand.evidence_summary ? (
                          <span className="text-[11px] text-[var(--text-dim)] truncate">
                            {cand.evidence_summary}
                          </span>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap gap-1.5 shrink-0">
                        {recKeep === 'a' ? (
                          <PrimaryCta
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_a');
                                pushToast('已合并并保留左版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } catch (err) {
                                pushToast(formatFriendlyError(err, '合并操作失败，请稍后重试'), 'danger');
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            <Check className="w-3 h-3" /> 留左合并（推荐）
                          </PrimaryCta>
                        ) : (
                          <GlassCapsule
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_a');
                                pushToast('已合并并保留左版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } catch (err) {
                                pushToast(formatFriendlyError(err, '合并操作失败，请稍后重试'), 'danger');
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            留左合并
                          </GlassCapsule>
                        )}
                        {recKeep === 'b' ? (
                          <PrimaryCta
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_b');
                                pushToast('已合并并保留右版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } catch (err) {
                                pushToast(formatFriendlyError(err, '合并操作失败，请稍后重试'), 'danger');
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            <Check className="w-3 h-3" /> 留右合并（推荐）
                          </PrimaryCta>
                        ) : (
                          <GlassCapsule
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_b');
                                pushToast('已合并并保留右版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } catch (err) {
                                pushToast(formatFriendlyError(err, '合并操作失败，请稍后重试'), 'danger');
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            留右合并
                          </GlassCapsule>
                        )}
                        <GlassCapsule
                          size="sm"
                          disabled={busyKey === `dedup-${cand.id}`}
                          onClick={async () => {
                            setBusyKey(`dedup-${cand.id}`);
                            try {
                              await resolveDedupCandidateV1(cand.id, 'dismiss');
                              await refetchDedup();
                              invalidateAll();
                            } catch (err) {
                              pushToast(formatFriendlyError(err, '处理查重项失败，请稍后重试'), 'danger');
                            } finally {
                              setBusyKey('');
                            }
                          }}
                        >
                          不是同一段
                        </GlassCapsule>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                      {([
                        ['a', '左版', cand.side_a],
                        ['b', '右版', cand.side_b],
                      ] as const).map(([sideKey, sideLabel, side]) => {
                        const isRec = recKeep === sideKey;
                        const frames = side.preview_frames ?? [];
                        const tsList = side.preview_timestamps ?? [];
                        return (
                          <div
                            key={sideKey}
                            className={`p-3 rounded-xl space-y-2 border ${
                              isRec
                                ? 'bg-emerald-500/[0.06] border-emerald-400/30'
                                : 'bg-black/25 border-[var(--stroke)]'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="text-white font-semibold truncate" title={side.title || side.file_name}>
                                {sideLabel}：{side.title || side.file_name || '未命名'}
                              </div>
                              {isRec ? (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/25 text-emerald-200 shrink-0">
                                  推荐保留
                                </span>
                              ) : null}
                            </div>
                            <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)] tabular-nums">
                              {side.duration_sec ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-white/[0.06] text-white">
                                  <Clock className="w-3 h-3 text-[var(--ink)]" />
                                  时长 {formatTime(side.duration_sec)}
                                </span>
                              ) : null}
                              {side.file_size ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-white/[0.06] text-white">
                                  <Film className="w-3 h-3 text-[var(--ink)]" />
                                  {formatBytes(side.file_size)}
                                </span>
                              ) : null}
                              {side.quality_label ? (
                                <span className="px-2 py-0.5 rounded-md bg-white/[0.05]">{side.quality_label}</span>
                              ) : null}
                              {side.fps && side.fps > 0 ? (
                                <span>{Math.round(side.fps)}fps</span>
                              ) : null}
                              {side.watermark_penalty && side.watermark_penalty > 0 ? (
                                <span className="px-1.5 py-0.5 rounded-md bg-amber-500/20 text-amber-200">疑似水印</span>
                              ) : null}
                            </div>
                            {side.file_name ? (
                              <div className="font-mono text-[10px] text-[var(--text-faint)] truncate" title={side.file_path}>
                                {side.file_name}
                              </div>
                            ) : null}
                            <div className="grid grid-cols-2 gap-1.5">
                              {frames.slice(0, 4).map((fr, fi) => (
                                <div key={fi} className="relative rounded-lg overflow-hidden bg-black/50">
                                  <img
                                    src={transport.resolveMediaUrl(fr)}
                                    alt=""
                                    loading="lazy"
                                    className="w-full aspect-video object-cover"
                                  />
                                  {tsList[fi] !== undefined ? (
                                    <span className="absolute bottom-1 right-1 px-1.5 py-0.5 rounded bg-black/75 text-[10px] text-white font-mono tabular-nums">
                                      {formatTime(tsList[fi])}
                                    </span>
                                  ) : null}
                                </div>
                              ))}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {creatorKind === 'cn_selfie' && unassignedTotal > 0 && creators.length > 0 &&
        <button type="button" className="text-xs cursor-pointer text-[var(--ink)]" onClick={() => setViewingUnassigned(true)}>
          未归属散片 · {unassignedTotal} 部 →
        </button>}
      {/* Creator card grid (cn_selfie uses multi-image gallery cards; others keep avatar cards) */}
      {isLoading ? (
        creatorKind === 'cn_selfie' ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4 gap-4">
            {Array.from({ length: 6 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-[16/12] rounded-2xl" />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
            {Array.from({ length: 12 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-[4/5] rounded-2xl" />
            ))}
          </div>
        )
      ) : listError ? (
        <EmptyGlassState
          title="暂时无法加载创作者列表"
          desc="可能登录已过期或网络暂时不可用，请稍后重试。"
          action={
            <GlassCapsule size="sm" onClick={() => void refetchList()}>
              重新加载
            </GlassCapsule>
          }
        />
      ) : creators.length === 0 && !(creatorKind === 'cn_selfie' && unassignedTotal > 0) ? (
        <EmptyGlassState
          title={searchQuery.trim() ? '没有找到匹配的创作者' : '还没有归集到创作者档案'}
          desc="可切换到「全部视频」浏览，或在扫描本地目录后自动归集创作者。"
        />
      ) : creatorKind === 'cn_selfie' ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4 gap-4">
          {creators.map((c: CreatorV1) => (
            <LocalInfluencerCard
              key={c.id}
              creator={c}
              isSubscribed={subscribedIds.has(c.id)}
              subscribeBusy={busyKey === `sub-${c.id}`}
              privacyMasked={privacyMasked}
              hasDuplicateName={duplicateNameKeys.has((c.name || '').trim().toLowerCase())}
              onToggleSubscribe={(id, name) => void handleToggleSubscribe(id, name)}
              onCopySearchTerm={(term) => void handleCopySearchTerm(term)}
              onSelect={setSelectedId}
            />
          ))}
          {unassignedTotal > 0 && creators.length === 0 ? (
            <article
              onClick={() => setViewingUnassigned(true)}
              className="group glass-card overflow-hidden flex flex-col cursor-pointer border-dashed border-[rgba(var(--ink-rgb),0.45)] hover:border-[var(--accent)] transition-all min-w-0"
            >
              <div
                className="relative aspect-[16/10] w-full bg-[var(--card)] overflow-hidden flex flex-col items-center justify-center gap-2 text-center px-4"
                style={{
                  background:
                    'radial-gradient(circle at 25% 25%, rgba(var(--accent-rgb),0.16), transparent 65%)',
                }}
              >
                <PackageOpen className="w-10 h-10 text-[var(--ink)] opacity-85 group-hover:scale-105 transition-transform duration-300" />
                <div className="text-sm font-semibold text-white">未归属散片</div>
                <div className="text-[11px] text-[var(--text-dim)]">{isAdmin ? "查看作品或选择创作者" : "查看作品和可用片源"}</div>
              </div>
              <div className="mt-auto px-3.5 py-2.5 flex items-center justify-between gap-2 min-w-0 border-t border-[var(--stroke)]">
                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] font-medium tabular-nums shrink-0">
                  {unassignedTotal} 部孤片
                </span>
                <span className="text-[11px] text-[var(--text-dim)] group-hover:text-white transition-colors shrink-0">
                  查看散片 →
                </span>
              </div>
            </article>
          ) : null}
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {creators.map((c: CreatorV1) => {
            const img = c.avatar_url || c.preview_posters?.[0] || '';
            const isLibraryRecord = getCreatorProfileLabel(c) === LIBRARY_RECORD_LABEL && !privacyMasked;
            const monogram = (c.name || '?').trim().slice(0, isLibraryRecord ? 2 : 1).toUpperCase() || '?';
            return (
              <div
                key={c.id}
                onClick={() => setSelectedId(c.id)}
                className="group glass-card p-3.5 flex flex-col items-center text-center gap-2.5 cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
              >
                <div className="relative w-24 h-24 rounded-full overflow-hidden border-2 border-[var(--stroke-hi)] group-hover:border-[var(--accent)] bg-white/[0.06] transition-colors shrink-0">
                  <SafeAvatarImg
                    src={img ? transport.resolveMediaUrl(img) : ''}
                    alt={c.name}
                    className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                    fallback={
                      <div
                        className={`w-full h-full flex flex-col items-center justify-center px-2 font-bold text-[var(--ink)] ${
                          isLibraryRecord && monogram.length > 1 ? 'text-sm tracking-wide' : 'text-xl'
                        }`}
                        style={isLibraryRecord ? getLibraryCoverSurface(pickCoverVariant(c.id || c.name || 0)) : undefined}
                      >
                        <span className="truncate max-w-full">{monogram}</span>
                        {isLibraryRecord ? (
                          <span className="mt-0.5 text-[9px] font-normal text-[var(--text-dim)]">片库记录</span>
                        ) : null}
                      </div>
                    }
                  />
                </div>
                <div className="min-w-0 w-full space-y-1">
                  <div className="text-sm font-semibold text-white truncate" title={c.name}>
                    {c.name}
                  </div>
                  <div className="flex flex-wrap items-center justify-center gap-1.5 text-[11px]">
                    <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                      {c.item_count} 部
                    </span>
                    {subscribedIds.has(c.id) ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">追更中</span>
                    ) : null}
                    {c.open_duplicates > 0 ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-amber-500/20 text-[var(--gold)] tabular-nums">
                        {c.open_duplicates} 重复
                      </span>
                    ) : null}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
      {morePeople}
      {!isInfluencer ? renderSniffModal() : null}
    </div>
  );
};

/* =========================================================================
 * 纯净厂牌墙（欧美厂牌与欧美演员彻底分离）
 * ========================================================================= */
export const StudioWallView: React.FC<{
  contentType: string;
  searchQuery: string;
  onSelectStudio: (studio: string) => void;
}> = ({ contentType, searchQuery, onSelectStudio }) => {
  const { authUser } = useApp();
  const { data, isLoading, isError, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useInfiniteQuery({
    queryKey: ['v1-category-studios', authUser?.id ?? authUser?.user_id, contentType, searchQuery.trim()],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchCategoryStudiosV1(contentType, searchQuery.trim(), 160, pageParam),
    getNextPageParam: (last, _, offset) => last.items.length && offset + last.items.length < last.total
      ? offset + last.items.length : undefined,
  });
  const studios = [...new Map(data?.pages.flatMap(page => page.items.map(st => [st.studio, st] as const))).values()];
  if (isError && !studios.length) return <GlassCapsule onClick={() => void refetch()}>厂牌读取失败，重试</GlassCapsule>;
  if (isLoading) {
    return (
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4">
        {Array.from({ length: 8 }).map((_, i) => (
          <SkeletonBlock key={i} className="aspect-[16/9] rounded-2xl" />
        ))}
      </div>
    );
  }
  if (studios.length === 0) {
    return <EmptyGlassState title="暂无已识别厂牌" desc="可切回「全部影片」浏览，或等待元数据补齐厂牌信息。" />;
  }
  return (
    <div className="space-y-3">
      <div className="text-xs text-[var(--text-dim)] tabular-nums">已显示 {studios.length} / {data?.pages[0]?.total ?? studios.length} 个厂牌</div>
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4">
        {studios.map((st: StudioCardV1) => {
          const cover = st.preview_posters?.[0] || '';
          return (
            <div
              key={st.studio}
              onClick={() => onSelectStudio(st.studio)}
              className="group relative aspect-[16/9] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[var(--accent)] cursor-pointer transition-all"
            >
              {cover ? (
                <img
                  src={transport.resolveMediaUrl(cover)}
                  alt={st.studio}
                  loading="lazy"
                  className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                />
              ) : (
                <div className="w-full h-full bg-[var(--card)] flex items-center justify-center">
                  <Building2 className="w-8 h-8 text-[var(--text-faint)]" />
                </div>
              )}
              <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/30 to-transparent" />
              <div className="absolute bottom-3 left-3.5 right-3.5 flex items-end justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-sm font-bold text-white truncate pill-shadow-text">{st.studio}</div>
                  <div className="text-[11px] text-white/80 tabular-nums">{st.item_count} 部作品</div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
      {hasNextPage && <GlassCapsule disabled={isFetchingNextPage} onClick={() => void fetchNextPage()}>
        {isFetchingNextPage ? '正在读取…' : isError ? '重试加载更多厂牌' : '加载更多厂牌'}
      </GlassCapsule>}
    </div>
  );
};
