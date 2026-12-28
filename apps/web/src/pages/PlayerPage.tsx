import { SubtitleTranslation } from '@/components/SubtitleTranslation';
import { PlayerStoryPane } from '@/components/PlayerStoryPane';
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { FrameAsCover } from '@/components/media/FrameAsCover';
import { uploadCustomCover } from '@/api/averaV1';
import { EpisodeStep } from '@/components/media/MyDramas';
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Bookmark,
  BookOpen,
  Camera,
  Download,
  ExternalLink,
  Film,
  HardDrive,
  Image as ImageIcon,
  ListVideo,
  Maximize,
  MessageSquarePlus,
  Minimize2,
  Pause,
  PictureInPicture2,
  Play,
  RotateCcw,
  Sparkles,
  Subtitles,
  Trash2,
  UserCheck,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { isTauriRuntime, transport } from '@/adapters/transport';
import { desktopBridge, type NativeMpvState } from '@/adapters/desktop';
import {
  convertSubtitleToVtt,
  formatBytes,
  formatMs,
  formatTime,
  getPlayerCapabilities,
  launchExternalPlayer,
  mayNeedExternalPlayer,
  shiftVttTimestamps,
} from '@/adapters/player';
import { fetchItemCatalogDetailV1 } from '@/api/averaV1';
import { useExperienceCapabilities, useExperienceFocus } from '@/api/firstRun';
import {
  applyClipAction,
  assignAnnotationVersion,
  createAnnotation,
  deleteAnnotation,
  exportClipGif,
  fetchAnnotationsBundle,
  fetchChapters,
  fetchItemDetail,
  fetchPreviewMeta,
  fetchStreamChoice,
  fetchSubtitles,
  fetchSubtitleText,
  loadLocalSubtitle,
  reportHistory,
  saveStreamChoice,
  saveSubtitleChoice,
  snapHighlightFrame,
} from '@/api/client';
import { fetchLocalCopies, type CopySource } from '@/api/localCopies';
import { useApp } from '@/state/appStore';
import { GlassCapsule, GlassIconButton } from '@/components/ui/GlassKit';
import { SatisfactionButton } from '@/components/ui/SatisfactionButton';
import { useSaveBookmark } from '../components/PersonalMemory';
import { editionLabels, sourceKindLabel } from '@/adapters/sourceEdition';
import type { MediaChapter } from '@/types/amane';

const RATES = [0.75, 1, 1.25, 1.5, 2];
const UNSTABLE_BUFFER_DELAY_MS = 8000;

interface PlaybackSessionState {
  sourceToken: string;
  metaId: number;
  fileKey: string;
  streamUrl: string;
  metadataReady: boolean;
  hasPlayed: boolean;
  playingStartedAtPos: number | null;
  playingStartedAtMs: number | null;
  position: number;
  duration: number;
  ended: boolean;
  paused: boolean;
  flushed: boolean;
}

function matchesSourceKey(source: { id?: number } | undefined, key: string): boolean {
  if (!source || !key) return false;
  const id = source.id;
  return typeof id === 'number' && Number.isFinite(id) && id > 0 && (`f${id}` === key || String(id) === key);
}

function getSourceFileKey(source: { id?: number } | undefined): string {
  const id = source?.id;
  return typeof id === 'number' && Number.isFinite(id) && id > 0 ? `f${id}` : '';
}

function parseSourceIdFromFileKey(key: string): number | null {
  const match = /^f([1-9]\d*)$/.exec(key.trim());
  if (!match) return null;
  const parsed = Number(match[1]);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

function parseTimeInputToSec(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (/^\d+$/.test(trimmed)) {
    const secs = Number(trimmed);
    return Number.isSafeInteger(secs) && secs >= 0 ? secs : null;
  }
  const parts = trimmed.split(':');
  if (parts.length !== 2 && parts.length !== 3) return null;
  if (!parts.every((p) => /^\d{1,3}$/.test(p))) return null;
  const nums = parts.map(Number);
  if (parts.length === 2) {
    const [m, s] = nums;
    if (s >= 60) return null;
    const total = m * 60 + s;
    return Number.isSafeInteger(total) && total >= 0 ? total : null;
  }
  const [h, m, s] = nums;
  if (m >= 60 || s >= 60) return null;
  const total = h * 3600 + m * 60 + s;
  return Number.isSafeInteger(total) && total >= 0 ? total : null;
}

function formatSpanLabel(spanSec: number): string {
  const secs = Math.max(0, Math.floor(spanSec));
  if (secs < 60) return `${secs} 秒`;
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const rem = secs % 60;
  if (h > 0) {
    return rem > 0 ? `${h} 小时 ${m} 分 ${rem} 秒` : m > 0 ? `${h} 小时 ${m} 分` : `${h} 小时`;
  }
  return rem > 0 ? `${m} 分 ${rem} 秒` : `${m} 分`;
}

function createEmptyPlaybackSession(
  sourceToken: string,
  metaId: number,
  fileKey: string,
  streamUrl: string,
): PlaybackSessionState {
  return {
    sourceToken,
    metaId,
    fileKey,
    streamUrl,
    metadataReady: false,
    hasPlayed: false,
    playingStartedAtPos: null,
    playingStartedAtMs: null,
    position: 0,
    duration: 0,
    ended: false,
    paused: true,
    flushed: false,
  };
}

interface ParsedVttLine {
  text: string;
  isOrig: boolean;
}

interface ParsedVttCue {
  start: number;
  end: number;
  lines: ParsedVttLine[];
}

function parseVttTimeSec(raw: string): number {
  const clean = raw.trim().replace(',', '.');
  const parts = clean.split(':');
  if (parts.length === 3) {
    const h = Number(parts[0]);
    const m = Number(parts[1]);
    const s = Number(parts[2]);
    return Number.isFinite(h) && Number.isFinite(m) && Number.isFinite(s) ? h * 3600 + m * 60 + s : NaN;
  }
  if (parts.length === 2) {
    const m = Number(parts[0]);
    const s = Number(parts[1]);
    return Number.isFinite(m) && Number.isFinite(s) ? m * 60 + s : NaN;
  }
  return NaN;
}

function cleanVttLineText(raw: string): string {
  return raw
    .replace(/<rt>[\s\S]*?<\/rt>/gi, '')
    .replace(/<\/?(?:c(?:\.[^>]*)?|i|b|u|v(?:\s+[^>]*)?|ruby|lang(?:\s+[^>]*)?|\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})>/gi, '')
    .replace(/<[^>]+>/g, '')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&nbsp;/g, ' ')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .trim();
}

function parseWebVttCues(vtt: string): ParsedVttCue[] {
  if (!vtt) return [];
  const blocks = vtt.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split(/\n{2,}/);
  const cues: ParsedVttCue[] = [];
  const timeRe = /^(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})/;
  for (const block of blocks) {
    const rawLines = block.split('\n').map((l) => l.trim()).filter(Boolean);
    if (rawLines.length === 0) continue;
    const head = rawLines[0];
    if (/^(?:WEBVTT|NOTE|STYLE|REGION)\b/i.test(head)) continue;
    let timeIdx = rawLines.findIndex((l) => l.includes('-->'));
    if (timeIdx < 0) continue;
    const match = rawLines[timeIdx].match(timeRe);
    if (!match) continue;
    const start = parseVttTimeSec(match[1]);
    const end = parseVttTimeSec(match[2]);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) continue;
    const bodyLines = rawLines.slice(timeIdx + 1);
    const parsedLines: ParsedVttLine[] = [];
    for (const ln of bodyLines) {
      const isOrig = /<c\.sub-orig\b/i.test(ln) && !/<c\.sub-zh\b/i.test(ln);
      const text = cleanVttLineText(ln);
      if (text) parsedLines.push({ text, isOrig });
    }
    if (parsedLines.length > 0) {
      cues.push({ start, end, lines: parsedLines });
    }
  }
  return cues;
}

function formatSubShortLabel(label?: string): string {
  const s = (label || '').trim();
  if (!s) return '开';
  if (/双语|中日|中英/i.test(s)) return '双语';
  if (/简|繁|中|zh|chs|cht/i.test(s)) return '中文';
  if (/日|ja|jpn/i.test(s)) return '日语';
  if (/英|en|eng/i.test(s)) return '英语';
  return '开';
}

export const PlayerPage: React.FC = () => {
  const { id } = useParams();
  const metaId = Number(id || 0);
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, prefs, updatePrefs, setMiniPlayer, mpvInfo, authUser, captureSession, bossMode } = useApp();
  const copyScope = [authUser?.local_scope ?? authUser?.id, authUser?.role];
  const { data: expCap } = useExperienceCapabilities(metaId);
  const miniHandoff = (
    location.state as { miniHandoff?: { muted?: boolean; volume?: number; rate?: number } } | null
  )?.miniHandoff;

  const startSec = Number(searchParams.get('t') || 0);
  const validStartSec = Number.isFinite(startSec) && startSec > 0 ? startSec : 0;
  const fileKey = (searchParams.get('key') || '').trim();
  const initialPlotOnly = searchParams.get('plotOnly') === '1';

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);

  const [playing, setPlaying] = useState(false);
  useExperienceFocus(metaId > 0 ? metaId : null, playing);
  const [currentTime, setCurrentTime] = useState(() => (fileKey ? 0 : validStartSec));
  const liveCurrentTimeRef = useRef(fileKey ? 0 : validStartSec);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(() =>
    typeof miniHandoff?.volume === 'number' && Number.isFinite(miniHandoff.volume)
      ? Math.max(0, Math.min(1, miniHandoff.volume))
      : 0.9,
  );
  const [muted, setMuted] = useState(() => Boolean(miniHandoff?.muted));
  const [rate, setRate] = useState(() =>
    typeof miniHandoff?.rate === 'number' && Number.isFinite(miniHandoff.rate) && miniHandoff.rate > 0
      ? miniHandoff.rate
      : 1,
  );
  const [plotOnly, setPlotOnly] = useState(initialPlotOnly);
  const [skipBackFrom, setSkipBackFrom] = useState<number | null>(null);
  const [remuxMode, setRemuxMode] = useState<'auto' | 'direct' | 'remux' | 'transcode'>('auto');
  const [transcodeOriginSec, setTranscodeOriginSec] = useState(0);
  const autoTranscodeTriedRef = useRef<string>('');
  const [nativeState, setNativeState] = useState<NativeMpvState | null>(null);
  const [nativeReadyToken, setNativeReadyToken] = useState('');
  const [subOffMark, setSubOffMark] = useState({ scope: '', seq: 0 });
  const lastNativeSubCmdRef = useRef('');
  const [usedSmb, setUsedSmb] = useState(false);
  // 默认收起右侧抽屉，首帧 100% 聚焦沉浸观影（需要字幕/章节/笔记/伴读小说时一键展开）
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<'controls' | 'story'>('controls');
  const [isNarrowViewport, setIsNarrowViewport] = useState(() =>
    typeof window !== 'undefined' && window.innerWidth < 1024,
  );
  const [deletingAnnId, setDeletingAnnId] = useState<number | null>(null);
  const [drawerManualInRecovery, setDrawerManualInRecovery] = useState(false);
  const [chromeVisible, setChromeVisible] = useState(true);
  const [hudText, setHudText] = useState('');
  const [buffering, setBuffering] = useState(true);
  const [playError, setPlayError] = useState('');

  const [selectedSubId, setSelectedSubId] = useState('');
  const [rawVtt, setRawVtt] = useState('');
  const [savingSub, setSavingSub] = useState(false);
  const savingSubRef = useRef(false);
  const [subOffset, setSubOffset] = useState(0);
  const [subMenuOpen, setSubMenuOpen] = useState(false);
  const subMenuRef = useRef<HTMLDivElement | null>(null);
  const subMenuOpenRef = useRef(subMenuOpen);
  subMenuOpenRef.current = subMenuOpen;
  const [aspectMode, setAspectMode] = useState<'contain' | 'cover' | '16:9'>('contain');
  const [activeKeyOverride, setActiveKeyOverride] = useState('');
  const [unassignedOpen, setUnassignedOpen] = useState(false);
  const [noteSubmitting, setNoteSubmitting] = useState(false);
  const annReqGenRef = useRef(0);
  const activeVersionKeyRef = useRef('');

  useEffect(() => {
    annReqGenRef.current += 1;
  }, [metaId, fileKey]);
  const [clipPanelOpen, setClipPanelOpen] = useState(false);
  const [clipStartSec, setClipStartSec] = useState(0);
  const [clipDurSec, setClipDurSec] = useState<3 | 5>(3);
  const [bookmarkEndSec, setBookmarkEndSec] = useState(0);
  const [clipStartText, setClipStartText] = useState(() => formatTime(0));
  const [bookmarkEndText, setBookmarkEndText] = useState(() => formatTime(0));
  const [bookmarkBusyKey, setBookmarkBusyKey] = useState('');
  const bookmarkSubmitLockRef = useRef(false);
  const bookmarkSubmitReqIdRef = useRef(0);
  const coverCapturedForRef = useRef<number>(0);
  const [clipBusy, setClipBusy] = useState('');
  const [clipActorId, setClipActorId] = useState<number>(0);
  const [exportedGif, setExportedGif] = useState<{ url: string; downloadUrl: string; filename: string; sizeKb: number } | null>(null);
  const [noteInput, setNoteInput] = useState('');
  const [hoverBar, setHoverBar] = useState<{ pct: number; sec: number; chapter?: MediaChapter } | null>(null);
  const nativeStateRef = useRef<NativeMpvState | null>(null);

  const hideTimerRef = useRef<number | null>(null);
  const hudTimerRef = useRef<number | null>(null);

  const flashHud = (text: string) => {
    setHudText(text);
    if (hudTimerRef.current) window.clearTimeout(hudTimerRef.current);
    hudTimerRef.current = window.setTimeout(() => setHudText(''), 1100);
  };

  const { data: detail, isLoading: detailLoading } = useQuery({
    queryKey: ['item', metaId],
    queryFn: () => fetchItemDetail(metaId),
    enabled: metaId > 0,
  });

  const canonicalKey = detail?.canonical_key || detail?.number || '';
  const { data: v1Detail, isLoading: v1Loading } = useQuery({
    queryKey: ['item-v1', canonicalKey],
    queryFn: () => fetchItemCatalogDetailV1(canonicalKey),
    enabled: Boolean(canonicalKey) && !transport.isDemoMode(),
  });

  const { data: chaptersData } = useQuery({
    queryKey: ['chapters', metaId],
    queryFn: () => fetchChapters(metaId),
    enabled: metaId > 0,
  });

  const { data: savedStreamKey = '', isLoading: savedStreamLoading } = useQuery({
    queryKey: ['stream-choice', metaId],
    queryFn: () => fetchStreamChoice(metaId),
    enabled: metaId > 0 && !fileKey,
  });

  const { data: localCopies } = useQuery({
    queryKey: ['local-copies', 'player', metaId, ...copyScope],
    queryFn: () => fetchLocalCopies(metaId),
    enabled: metaId > 0 && !transport.isDemoMode(),
  });

  const chapters = chaptersData?.chapters ?? [];
  const caps = getPlayerCapabilities();
  const useNativeMpv = isTauriRuntime() && Boolean(mpvInfo?.available);
  const observation = useRef({ key: '', seconds: 0, size: '', position: 0, sent: false });
  const v1Sources = (v1Detail?.sources as Array<{
    observation_key?: string;
    id?: number;
    file_path?: string;
    desktop_smb_path?: string;
    play_direct?: string;
    play_remux?: string;
    play_transcode?: string;
    version_tags?: string[];
    is_online?: number | boolean;
    duration_sec?: number;
    is_strm?: boolean | number;
    is_cloud_mount?: boolean | number;
    resolution?: string;
    file_size?: number;
    source_title?: string;
    part_number?: number;
    part_group?: number;
    part_count?: number;
  }> | undefined) ?? detail?.sources ?? [];
  const copySourceById = useMemo(() => {
    const map = new Map<number, CopySource>();
    if (!localCopies || (localCopies.item_id && localCopies.item_id !== metaId)) return map;
    for (const src of localCopies.sources ?? []) {
      if (typeof src.source_id === 'number' && Number.isFinite(src.source_id) && src.source_id > 0) {
        map.set(src.source_id, src);
      }
    }
    return map;
  }, [localCopies, metaId]);
  const { sourceOptions, sourceOptionById, sourceOptionByKey, hasSegmentedParts, editions } = useMemo(() => {
    const editions = editionLabels(detail?.files, [...(detail?.sources ?? []), ...v1Sources]);
    const sourceOptions = v1Sources.map((s, i) => {
      const key = getSourceFileKey(s);
      const id = parseSourceIdFromFileKey(key);
      const entry = editions.lookup(id);
      const copy = id ? copySourceById.get(id) : undefined;
      const parts = [entry.displayTitle, sourceKindLabel(copy?.kind), s.version_tags?.join('/')];
      const fullLabel = parts.filter(Boolean).join(' · ');
      return {
        key, reactKey: key || 'idx-' + i, fullLabel, isPart: entry.isPart, hasPartMeta: entry.hasPartMeta,
        baseTitle: entry.displayTitle, topLabel: entry.displayTitle,
        isAvailable: (s.is_online == null || Boolean(s.is_online)) && (!copy || Boolean(copy.available)),
        unavailableReason: s.is_online != null && !s.is_online ? '已离线' : copy && !copy.available ? '当前不可用' : '',
      };
    });
    const sourceOptionById = new Map<number, typeof sourceOptions[number]>();
    const sourceOptionByKey = new Map<string, typeof sourceOptions[number]>();
    for (const entry of sourceOptions) {
      const id = parseSourceIdFromFileKey(entry.key);
      if (!id) continue;
      sourceOptionById.set(id, entry);
      sourceOptionByKey.set(entry.key, entry);
    }
    return { sourceOptions, sourceOptionById, sourceOptionByKey, editions, hasSegmentedParts: editions.count > 0 };
  }, [v1Sources, detail?.files, detail?.sources, copySourceById]);
  const firstOnlineSource = v1Sources.find((s) => s.is_online == null || Boolean(s.is_online));
  const effectiveKey = activeKeyOverride || fileKey || savedStreamKey;
  const matchedSource = effectiveKey ? v1Sources.find((s) => matchesSourceKey(s, effectiveKey)) : undefined;
  const matchedIsOffline = Boolean(
    matchedSource && matchedSource.is_online != null && !Boolean(matchedSource.is_online),
  );
  const primarySource =
    !activeKeyOverride && !fileKey && matchedIsOffline && firstOnlineSource
      ? firstOnlineSource
      : matchedSource ?? firstOnlineSource ?? v1Sources[0];
  const primarySourceId = typeof primarySource?.id === 'number' && Number.isFinite(primarySource.id) && primarySource.id > 0
    ? primarySource.id
    : 0;
  const { data: subtitles = [], isSuccess: subtitlesLoaded } = useQuery({
    queryKey: ['subtitles', metaId, primarySourceId, ...copyScope],
    queryFn: () => fetchSubtitles(metaId, primarySourceId),
    enabled: metaId > 0 && !detailLoading && !v1Loading && !savedStreamLoading && (transport.isDemoMode() || !effectiveKey || Boolean(matchedSource) || v1Sources.length === 0),
  });
  const { data: previewMeta } = useQuery({
    queryKey: ['preview-meta', metaId, primarySourceId, ...copyScope],
    queryFn: () => fetchPreviewMeta(metaId, primarySourceId),
    enabled: metaId > 0 && primarySourceId > 0,
    refetchInterval: (q) => (q.state.data?.pending ? 4000 : false),
  });

  const primarySourceFileKey = getSourceFileKey(primarySource);
  const primaryCopySource = primarySourceId > 0 ? copySourceById.get(primarySourceId) : undefined;
  const isCloudSource =
    primaryCopySource?.kind === 'link' ||
    primaryCopySource?.kind === 'mounted' ||
    primaryCopySource?.kind === 'provider';
  const isUnstableEligibleSource =
    !useNativeMpv &&
    (primaryCopySource
      ? primaryCopySource.kind === 'link' || primaryCopySource.kind === 'mounted'
      : Boolean(primarySource?.is_strm || primarySource?.is_cloud_mount));
  const alternativeVersions = sourceOptions
    .filter((opt) => Boolean(opt.key) && opt.key !== primarySourceFileKey && opt.isAvailable)
    .map((opt) => ({
      key: opt.key,
      label: opt.fullLabel,
      isAvailable: opt.isAvailable,
    }));
  const sameCutLocalTargets = useMemo(() => {
    if (useNativeMpv || !isCloudSource || !primarySourceId || !Array.isArray(primaryCopySource?.same_cut_ids)) {
      return [] as Array<{ id: number; key: string; index: number; label: string }>;
    }
    const seen = new Set<number>();
    const targets: Array<{ id: number; key: string; index: number; label: string }> = [];
    for (const cutId of primaryCopySource.same_cut_ids) {
      if (typeof cutId !== 'number' || !Number.isFinite(cutId) || cutId <= 0 || cutId === primarySourceId || seen.has(cutId)) {
        continue;
      }
      seen.add(cutId);
      const copy = copySourceById.get(cutId);
      if (!copy || copy.kind !== 'local' || !copy.available) continue;
      const sourceIndex = v1Sources.findIndex((s) => s.id === cutId);
      if (sourceIndex < 0) continue;
      const source = v1Sources[sourceIndex];
      if (source.is_online != null && !Boolean(source.is_online)) continue;
      const key = getSourceFileKey(source);
      if (!key || key === primarySourceFileKey) continue;
      const targetMeta = sourceOptionById.get(cutId);
      const label = targetMeta?.fullLabel ?? editions.lookup(cutId).displayTitle;
      targets.push({ id: cutId, key, index: sourceIndex, label });
    }
    return targets;
  }, [
    useNativeMpv,
    isCloudSource,
    primarySourceId,
    primaryCopySource,
    copySourceById,
    v1Sources,
    primarySourceFileKey,
    sourceOptionById,
    editions,
  ]);
  const requestedSourceMissing =
    Boolean(fileKey) && !activeKeyOverride && !detailLoading && (!canonicalKey || !v1Loading) && !matchedSource;
  const canApplyStartSec = validStartSec > 0 && !activeKeyOverride && (!fileKey || Boolean(matchedSource));
  const effectiveStartSec = canApplyStartSec ? validStartSec : 0;
  const activeVersionKey = primarySource?.id
    ? `f${primarySource.id}`
    : effectiveKey && !effectiveKey.startsWith('legacy:')
      ? effectiveKey
      : '';
  const resolveFallbackMetaByKey = (key: string) => {
    const m = editions.lookup(parseSourceIdFromFileKey(key));
    if (!m.stableVersionNumber) return undefined;
    return { baseTitle: m.displayTitle, topLabel: m.displayTitle, fullLabel: m.displayTitle, isPart: m.isPart, hasPartMeta: m.hasPartMeta };
  };
  const primarySourceMeta =
    (primarySourceId > 0 ? sourceOptionById.get(primarySourceId) : undefined) ??
    (primarySourceFileKey ? sourceOptionByKey.get(primarySourceFileKey) : undefined) ??
    (activeVersionKey ? resolveFallbackMetaByKey(activeVersionKey) ?? undefined : undefined);
  const primarySourceTopLabel = primarySourceMeta
    ? primarySourceMeta.hasPartMeta || hasSegmentedParts || v1Sources.length > 1
      ? primarySourceMeta.topLabel
      : ''
    : '';
  const activeVersionLabel = primarySourceMeta
    ? primarySourceMeta.fullLabel
    : activeVersionKey || '默认片源';
  activeVersionKeyRef.current = activeVersionKey;

  const needsRemuxInWeb = !useNativeMpv && mayNeedExternalPlayer(primarySource?.file_path || detail?.files?.[0]?.path);
  const effectiveRemux = remuxMode === 'remux' || (remuxMode === 'auto' && needsRemuxInWeb);
  const isTranscodeMode = !useNativeMpv && remuxMode === 'transcode' && Boolean(primarySource?.play_transcode);
  const [cloudPlaySession] = useState(() => globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`);

  const signedStreamPath = isTranscodeMode && primarySource?.play_transcode
    ? `${primarySource.play_transcode}${transcodeOriginSec > 0 ? `${primarySource.play_transcode.includes('?') ? '&' : '?'}start=${Math.floor(transcodeOriginSec)}` : ''}`
    : effectiveRemux
      ? primarySource?.play_remux || primarySource?.play_direct
      : primarySource?.play_direct || primarySource?.play_remux;
  const canSwitchToRemux =
    !effectiveRemux && !isTranscodeMode && !(primarySource as { is_strm?: boolean } | undefined)?.is_strm &&
    Boolean(primarySource?.play_remux && primarySource.play_remux !== primarySource.play_direct);
  const canSwitchToTranscode =
    !useNativeMpv && remuxMode !== 'transcode' && Boolean(primarySource?.play_transcode);

  // Wait until item/source metadata resolves so <video> NEVER fires a throwaway cloud stream that collides on FUSE!
  const waitingForKeyedSource = Boolean(effectiveKey) && !matchedSource && Boolean(canonicalKey) && v1Loading;
  const streamReady = !requestedSourceMissing && !detailLoading && !waitingForKeyedSource && (!canonicalKey || !v1Loading || Boolean(signedStreamPath));

  // Version-scoped annotations with strict request-generation + AbortSignal + version guard against late cross-version responses
  const { data: annBundle, refetch: refetchAnns } = useQuery({
    queryKey: ['annotations', metaId, activeVersionKey],
    queryFn: async ({ signal }) => {
      const reqGen = ++annReqGenRef.current;
      const reqKey = activeVersionKey;
      const res = await fetchAnnotationsBundle(metaId, reqKey, signal);
      if (
        signal.aborted ||
        reqGen !== annReqGenRef.current ||
        activeVersionKeyRef.current !== reqKey ||
        (res.requested_file_key || '') !== reqKey
      ) {
        throw new DOMException('Stale cross-version annotation response discarded', 'AbortError');
      }
      return res;
    },
    enabled: metaId > 0 && streamReady,
    retry: false,
  });
  const annotations = annBundle?.items ?? [];
  const unassignedAnnotations = annBundle?.unassigned_items ?? [];
  const streamUrl = !transport.isDemoMode() && streamReady
    ? signedStreamPath
      ? transport.resolveMediaUrl(!useNativeMpv && (effectiveRemux || isTranscodeMode)
        ? `${signedStreamPath}${signedStreamPath.includes('?') ? '&' : '?'}play_session=${encodeURIComponent(cloudPlaySession)}`
        : signedStreamPath)
      : transport.resolvePlayUrl(metaId, primarySourceFileKey || fileKey)
    : '';
  const absPlayUrl = signedStreamPath
    ? transport.resolveAbsoluteUrl(signedStreamPath)
    : transport.resolveAbsolutePlayUrl(metaId, primarySourceFileKey || fileKey);
  // Never invent a two-hour cut while metadata is pending or a link has expired.
  const sourceSeconds = Number(primarySource?.duration_sec || 0);
  const catalogSeconds = v1Sources.length <= 1 && !requestedSourceMissing ? Number(detail?.duration || 0) : 0;
  const knownSourceSeconds = [sourceSeconds, catalogSeconds].find((n) => Number.isFinite(n) && n > 0) ?? 0;
  const totalSec = (
    isTranscodeMode || effectiveRemux
      ? [sourceSeconds, catalogSeconds, duration]
      : [duration, sourceSeconds, catalogSeconds]
  ).find((n) => Number.isFinite(n) && n > 0) ?? 0;
  const transcodeOffset = isTranscodeMode ? transcodeOriginSec : 0;
  const transcodeOffsetRef = useRef(transcodeOffset);
  transcodeOffsetRef.current = transcodeOffset;
  const isTranscodeModeRef = useRef(isTranscodeMode);
  isTranscodeModeRef.current = isTranscodeMode;
  const knownSourceSecondsRef = useRef(knownSourceSeconds);
  knownSourceSecondsRef.current = knownSourceSeconds;

  const activeSourceToken = useNativeMpv
    ? streamReady && absPlayUrl
      ? `mpv:${metaId}:${primarySourceFileKey}:${absPlayUrl}`
      : ''
    : streamUrl
      ? `web:${metaId}:${primarySourceFileKey}:${streamUrl}`
      : '';

  const playbackSessionRef = useRef<PlaybackSessionState>(createEmptyPlaybackSession('', metaId, '', ''));
  const activeSourceTokenRef = useRef(activeSourceToken);
  activeSourceTokenRef.current = activeSourceToken;
  const totalSecRef = useRef({ token: activeSourceToken, seconds: totalSec });
  totalSecRef.current = { token: activeSourceToken, seconds: totalSec };
  const useNativeMpvRef = useRef(useNativeMpv);
  useNativeMpvRef.current = useNativeMpv;
  const isUnstableEligibleSourceRef = useRef(isUnstableEligibleSource);
  isUnstableEligibleSourceRef.current = isUnstableEligibleSource;
  const initialSeekConsumedRef = useRef(false);
  const missingKeyNotifiedRef = useRef('');
  const lastKeepaliveSigRef = useRef('');
  const pendingHandoffSeekRef = useRef<{ metaId: number; targetFileKey: string; time: number } | null>(null);
  const confirmedPlayedRef = useRef<{ token: string; pos: number } | null>(null);
  const [confirmedPlayed, setConfirmedPlayed] = useState<{ token: string; pos: number } | null>(null);
  const requestedTargetRef = useRef<{ token: string; time: number; explicit: boolean } | null>(null);
  const [requestedTarget, setRequestedTargetState] = useState<{ token: string; time: number; explicit: boolean } | null>(null);
  const firstFrameTokenRef = useRef('');
  const [firstFrameToken, setFirstFrameToken] = useState('');
  const userPausedRef = useRef(false);
  const stallTimerRef = useRef<number | null>(null);
  const waitingAtPosRef = useRef<number | null>(null);
  const [bufferingUnstable, setBufferingUnstable] = useState(false);
  const [unstableOptionsOpen, setUnstableOptionsOpen] = useState(false);
  const unmountedRef = useRef(false);

  const clearUnstableBuffer = () => {
    if (stallTimerRef.current !== null) {
      window.clearTimeout(stallTimerRef.current);
      stallTimerRef.current = null;
    }
    waitingAtPosRef.current = null;
    setBufferingUnstable(false);
    setUnstableOptionsOpen(false);
  };

  const clearConfirmedPosition = () => {
    confirmedPlayedRef.current = null;
    setConfirmedPlayed(null);
  };

  const clearRequestedTarget = () => {
    if (!requestedTargetRef.current) return;
    requestedTargetRef.current = null;
    setRequestedTargetState(null);
  };

  const setRequestedTarget = (token: string, time: number, explicit: boolean) => {
    if (!token || token !== activeSourceTokenRef.current) return;
    if (!Number.isFinite(time) || time < 0) return;
    const next = { token, time, explicit };
    requestedTargetRef.current = next;
    setRequestedTargetState((prev) =>
      prev && prev.token === token && prev.explicit === explicit && Math.abs(prev.time - time) < 0.05
        ? prev
        : next,
    );
  };

  const clearFirstFrame = () => {
    firstFrameTokenRef.current = '';
    setFirstFrameToken('');
  };

  const markFirstFrameArrived = (token: string) => {
    if (!token || token !== activeSourceTokenRef.current) return;
    if (firstFrameTokenRef.current === token) return;
    firstFrameTokenRef.current = token;
    setFirstFrameToken(token);
  };

  const recordConfirmedPosition = (token: string, pos: number) => {
    if (!token || token !== activeSourceTokenRef.current) return;
    if (!Number.isFinite(pos) || pos < 1) {
      if (confirmedPlayedRef.current?.token === token) {
        clearConfirmedPosition();
      }
      return;
    }
    confirmedPlayedRef.current = { token, pos };
    setConfirmedPlayed((prev) =>
      prev && prev.token === token && Math.floor(prev.pos) === Math.floor(pos)
        ? prev
        : { token, pos },
    );
  };

  const isVideoAwaitingData = (v: HTMLVideoElement, session: PlaybackSessionState): boolean => {
    if (v.ended || v.error || session.ended) return false;
    if (!v.paused) return v.seeking || v.readyState < 3;
    return v.autoplay && !userPausedRef.current && !session.hasPlayed && (v.seeking || v.readyState < 2);
  };

  const armUnstableBufferTimer = (v: HTMLVideoElement) => {
    if (useNativeMpvRef.current || !isUnstableEligibleSourceRef.current) return;
    const expectedToken = activeSourceTokenRef.current;
    const session = playbackSessionRef.current;
    if (!expectedToken || session.sourceToken !== expectedToken) return;
    if (!isVideoAwaitingData(v, session)) return;
    if (stallTimerRef.current !== null) return;
    waitingAtPosRef.current = Number.isFinite(v.currentTime) ? v.currentTime : null;
    stallTimerRef.current = window.setTimeout(() => {
      stallTimerRef.current = null;
      if (unmountedRef.current || useNativeMpvRef.current || !isUnstableEligibleSourceRef.current) return;
      if (activeSourceTokenRef.current !== expectedToken) return;
      const curVideo = videoRef.current;
      if (!curVideo || curVideo !== v) return;
      const curSession = playbackSessionRef.current;
      if (curSession.sourceToken !== expectedToken || !isVideoAwaitingData(curVideo, curSession)) return;
      setBuffering(true);
      setBufferingUnstable(true);
    }, UNSTABLE_BUFFER_DELAY_MS);
  };

  const validResumeSec =
    !useNativeMpv &&
    activeSourceToken &&
    confirmedPlayed &&
    confirmedPlayed.token === activeSourceToken &&
    Number.isFinite(confirmedPlayed.pos) &&
    confirmedPlayed.pos >= 1
      ? confirmedPlayed.pos
      : 0;
  const hasFirstFrame =
    !useNativeMpv &&
    Boolean(activeSourceToken) &&
    (firstFrameToken === activeSourceToken || validResumeSec >= 1);
  const hasSameCutResume = sameCutLocalTargets.length > 0 && validResumeSec >= 1;
  const hasOtherVersionOptions = hasSameCutResume || alternativeVersions.length > 0;
  const activeRequestedTarget =
    !useNativeMpv && requestedTarget?.token === activeSourceToken ? requestedTarget : null;
  const hasRecoveryOverlay = Boolean(playError || (buffering && bufferingUnstable));
  // The small-screen drawer overlays the video. Yield to recovery actions,
  // but keep the user's choice for normal playback and allow manual reopening.
  const drawerYielded = drawerOpen && hasRecoveryOverlay && isNarrowViewport && !drawerManualInRecovery;
  const effectiveDrawerOpen = drawerOpen && !drawerYielded;
  useEffect(() => {
    const mq = window.matchMedia?.('(min-width: 1024px)');
    const sync = () => setIsNarrowViewport(mq ? !mq.matches : window.innerWidth < 1024);
    sync();
    if (mq?.addEventListener) {
      mq.addEventListener('change', sync);
      return () => mq.removeEventListener('change', sync);
    }
    window.addEventListener('resize', sync);
    return () => window.removeEventListener('resize', sync);
  }, []);

  useEffect(() => {
    if (!hasRecoveryOverlay || !isNarrowViewport) setDrawerManualInRecovery(false);
  }, [hasRecoveryOverlay, isNarrowViewport]);

  const pendingSeekSec = activeRequestedTarget?.time ??
    (!useNativeMpv && effectiveStartSec > 0 && !initialSeekConsumedRef.current && !hasFirstFrame
      ? effectiveStartSec : null);
  const progressDetailText = [
    pendingSeekSec !== null && (activeRequestedTarget?.explicit || Math.abs(pendingSeekSec - validResumeSec) >= 1)
      ? `${playError ? '重试位置' : '正在跳到'} ${formatTime(pendingSeekSec)}` : '',
    validResumeSec > 0 ? `已播到 ${formatTime(validResumeSec)}` : '',
  ].filter(Boolean).join(' · ');

  // The audio clock can advance with HAVE_ENOUGH_DATA even when the browser
  // dropped the video track. A seek or a buffering pause is not playback time.
  const noVideoTrackRef = useRef<{ token: string; time: number; at: number } | null>(null);
  const hasVideoDimensions = (v: HTMLVideoElement): boolean => v.videoWidth > 0 && v.videoHeight > 0;
  const resetNoVideoTrackState = () => { noVideoTrackRef.current = null; };
  const tryAutoSwitchToTranscode = (reasonHud: string): boolean => {
    const tryKey = `${metaId}:${primarySourceFileKey}`;
    if (
      useNativeMpv ||
      remuxMode === 'transcode' ||
      !primarySource?.play_transcode ||
      autoTranscodeTriedRef.current === tryKey
    ) {
      return false;
    }
    autoTranscodeTriedRef.current = tryKey;
    const resumeSec = Math.max(
      0,
      Math.floor(confirmedPlayedRef.current?.pos || liveCurrentTimeRef.current || validStartSec || 0),
    );
    setTranscodeOriginSec(resumeSec);
    setPlayError('');
    setBuffering(true);
    setRemuxMode('transcode');
    flashHud(reasonHud);
    return true;
  };
  const failNoVideoTrackPlayback = (v: HTMLVideoElement) => {
    resetNoVideoTrackState();
    if (!v.paused) v.pause();
    clearUnstableBuffer();
    if (tryAutoSwitchToTranscode('当前视频编码浏览器不支持直播，已自动切换兼容模式')) {
      return;
    }
    setBuffering(false);
    setPlaying(false);
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
    setChromeVisible(true);
    setPlayError('浏览器未能显示视频画面，已暂停。可以重试或用外部播放器打开。');
  };
  const trackNoVideoPlayback = (v: HTMLVideoElement) => {
    const time = v.currentTime;
    if (v.paused || v.ended || v.seeking || v.error || v.readyState < 2 || !Number.isFinite(time)) {
      resetNoVideoTrackState();
      return;
    }
    const at = performance.now();
    const start = noVideoTrackRef.current;
    if (!start || start.token !== activeSourceToken || time < start.time) {
      noVideoTrackRef.current = { token: activeSourceToken, time, at };
    } else if (time - start.time >= 2 && at - start.at >= 2000) {
      failNoVideoTrackPlayback(v);
    }
  };

  const isCurrentVideoEvent = (v: HTMLVideoElement): boolean =>
    Boolean(
      !unmountedRef.current &&
      streamUrl &&
      activeSourceToken &&
      activeSourceToken === activeSourceTokenRef.current &&
      v === videoRef.current &&
      v.getAttribute('src') === streamUrl,
    );

  const clampSeekTarget = (target: number, mediaDuration: number): number => {
    if (!Number.isFinite(target) || target <= 0) return 0;
    if (Number.isFinite(mediaDuration) && mediaDuration > 0 && target >= mediaDuration) {
      return Math.max(0, mediaDuration - 1);
    }
    return target;
  };

  const resolveRetryTarget = (): { time: number; explicit: boolean } | null => {
    if (!activeSourceToken) return null;
    const requested = requestedTargetRef.current;
    if (requested && requested.token === activeSourceToken && Number.isFinite(requested.time) && requested.time >= 0) {
      return { time: requested.time, explicit: requested.explicit };
    }
    const last = playbackSessionRef.current;
    if (last.sourceToken === activeSourceToken && Number.isFinite(last.position) && last.position > 0) {
      return { time: last.position, explicit: false };
    }
    const confirmed = confirmedPlayedRef.current;
    if (confirmed && confirmed.token === activeSourceToken && Number.isFinite(confirmed.pos) && confirmed.pos > 0) {
      return { time: confirmed.pos, explicit: false };
    }
    if (effectiveStartSec > 0 && !initialSeekConsumedRef.current) {
      return { time: effectiveStartSec, explicit: false };
    }
    return null;
  };

  const handleRetryPlay = () => {
    const v = videoRef.current;
    if (!v || !streamUrl || v.getAttribute('src') !== streamUrl) return;
    const target = resolveRetryTarget();
    if (target) setRequestedTarget(activeSourceToken, target.time, target.explicit);
    // Loading resets the session. Keep the last rendered frame even if this retry also fails.
    flushPlaybackSession(playbackSessionRef.current, true);
    userPausedRef.current = false;
    clearUnstableBuffer();
    setPlayError('');
    setBuffering(true);
    v.load();
    void v.play().catch(() => {});
  };

  const flushPlaybackSession = (session: PlaybackSessionState, keepalive: boolean) => {
    if (!session.metaId || !session.sourceToken || session.flushed || transport.isDemoMode()) return;
    if (!session.hasPlayed) return;

    let pos = session.position;
    let dur = session.duration;
    let ended = session.ended;

    if (!useNativeMpvRef.current) {
      const v = videoRef.current;
      // 仅当 DOM video 仍绑定到同一 streamUrl 且已就绪时读取实时位置；卸载或切源时回退到 session 快照。
      if (
        v &&
        !v.error &&
        session.metadataReady &&
        session.streamUrl &&
        v.getAttribute('src') === session.streamUrl &&
        // During a seek currentTime is the requested time even when that frame
        // never arrives. Persist the last rendered position until data is ready.
        !v.seeking &&
        v.readyState >= 2 && hasVideoDimensions(v) &&
        Number.isFinite(v.currentTime)
      ) {
        const offset = isTranscodeModeRef.current ? transcodeOffsetRef.current : 0;
        pos = v.currentTime + offset;
        if (isTranscodeModeRef.current) {
          if (knownSourceSecondsRef.current > 0) {
            dur = knownSourceSecondsRef.current;
          }
        } else if (Number.isFinite(v.duration) && v.duration > 0) {
          dur = v.duration;
        }
        ended = ended || v.ended;
      }
    } else {
      const st = nativeStateRef.current;
      if (st && Number.isFinite(st.position) && st.position > 0) {
        pos = st.position;
        if (Number.isFinite(st.duration) && st.duration > 0) dur = st.duration;
      }
    }

    const effectiveDur =
      isTranscodeModeRef.current && knownSourceSecondsRef.current > 0
        ? knownSourceSecondsRef.current
        : Number.isFinite(dur) && dur > 0
          ? dur
          : totalSecRef.current.token === session.sourceToken
            ? totalSecRef.current.seconds
            : 0;
    const finished = useNativeMpvRef.current ? effectiveDur > 0 && pos / effectiveDur >= 0.95 : ended;
    if (!(pos > 5 || finished)) return;

    const sig = `${session.metaId}|${session.fileKey}|${Math.floor(pos)}|${finished ? 1 : 0}`;
    if (keepalive && lastKeepaliveSigRef.current === sig) return;
    if (keepalive) {
      lastKeepaliveSigRef.current = sig;
    }

    void reportHistory(session.metaId, pos, effectiveDur, finished, {
      fileKey: session.fileKey || undefined,
      keepalive,
      clientTsMs: Date.now(),
    }).then((saved) => {
      if (!saved) return;
      // A periodic write must not replace the signed stream under an active
      // player. After return, the newly mounted detail can race the final POST.
      const onPlayer = /^#\/play\//.test(window.location.hash);
      const refetchType = onPlayer ? 'none' : 'active';
      void qc.invalidateQueries({ queryKey: ['item', session.metaId], refetchType });
      void qc.invalidateQueries({ queryKey: ['home'], refetchType });
      void qc.invalidateQueries({ queryKey: ['history'], refetchType });
    });
  };

  const switchToSource = (nextKey: string, options?: { resumeAtSec?: number; hudText?: string }) => {
    if (!nextKey || nextKey === primarySourceFileKey) return;
    const prevSession = playbackSessionRef.current;
    flushPlaybackSession(prevSession, true);
    prevSession.flushed = true;
    playbackSessionRef.current = createEmptyPlaybackSession('', metaId, '', '');
    initialSeekConsumedRef.current = true;
    userPausedRef.current = false;
    const resumeAtSec = options?.resumeAtSec;
    pendingHandoffSeekRef.current =
      typeof resumeAtSec === 'number' && Number.isFinite(resumeAtSec) && resumeAtSec >= 1
        ? { metaId, targetFileKey: nextKey, time: resumeAtSec }
        : null;
    clearUnstableBuffer();
    clearRequestedTarget();
    clearFirstFrame();
    clearConfirmedPosition();
    videoRef.current?.pause();
    liveCurrentTimeRef.current = 0;
    setCurrentTime(0);
    setDuration(0);
    setPlaying(false);
    setPlayError('');
    setBuffering(true);
    if (useNativeMpv) nativeStateRef.current = null;
    annReqGenRef.current += 1;
    activeVersionKeyRef.current = nextKey;
    setActiveKeyOverride(nextKey);
    const nextParams = new URLSearchParams(searchParams);
    nextParams.set('key', nextKey);
    nextParams.delete('t');
    setSearchParams(nextParams, { replace: true });
    qc.setQueryData(['stream-choice', metaId], nextKey);
    void saveStreamChoice(metaId, nextKey).then(() => {
      void qc.invalidateQueries({ queryKey: ['stream-choice', metaId] });
    });
    const targetOption = sourceOptionByKey.get(nextKey);
    flashHud(
      options?.hudText ||
        (targetOption
          ? `已切换至 ${targetOption.topLabel}`
          : hasSegmentedParts
            ? '已切换播放片源'
            : '已切换片源版本'),
    );
  };

  const handleSwitchSource = (nextKey: string) => {
    const target = sourceOptions.find((opt) => opt.key === nextKey);
    if (target && !target.isAvailable) return;
    switchToSource(nextKey);
  };

  const handleResumeSameCutLocal = (targetKey: string) => {
    if (useNativeMpv || !targetKey || targetKey === primarySourceFileKey) return;
    const snapshot = confirmedPlayedRef.current;
    if (!snapshot || !activeSourceToken || snapshot.token !== activeSourceToken) return;
    const resumeSec = Number.isFinite(snapshot.pos) ? snapshot.pos : 0;
    if (resumeSec < 1) return;
    if (!sameCutLocalTargets.some((t) => t.key === targetKey)) return;
    switchToSource(targetKey, {
      resumeAtSec: resumeSec,
      hudText: primarySourceMeta?.isPart
        ? `已切至本地同段 · 从 ${formatTime(resumeSec)} 接着看`
        : `已切至本地同版 · 从 ${formatTime(resumeSec)} 接着看`,
    });
  };

  const routeKey = `${metaId}|${fileKey}|${validStartSec}`;
  const resolvedPlayingSource = effectiveKey
    ? matchedSource
    : !savedStreamLoading
      ? v1Sources[0]
      : undefined;
  const resolvedPlayingFileKey = getSourceFileKey(resolvedPlayingSource);
  const parsedPlayingSourceId = parseSourceIdFromFileKey(resolvedPlayingFileKey);
  const expectedPlayingToken = useNativeMpv
    ? absPlayUrl && resolvedPlayingFileKey
      ? `mpv:${metaId}:${resolvedPlayingFileKey}:${absPlayUrl}`
      : ''
    : streamUrl && resolvedPlayingFileKey
      ? `web:${metaId}:${resolvedPlayingFileKey}:${streamUrl}`
      : '';
  const hasLoadedPlaybackSource = Boolean(
    metaId > 0 &&
    !transport.isDemoMode() &&
    streamReady &&
    !requestedSourceMissing &&
    !detailLoading &&
    !(canonicalKey && v1Loading) &&
    !(!fileKey && !activeKeyOverride && savedStreamLoading) &&
    !playError &&
    parsedPlayingSourceId !== null &&
    resolvedPlayingSource?.id === parsedPlayingSourceId &&
    activeSourceToken &&
    activeSourceToken === expectedPlayingToken,
  );
  const bookmarkSourceId = hasLoadedPlaybackSource ? parsedPlayingSourceId : null;
  const bookmarkFileKey = hasLoadedPlaybackSource ? resolvedPlayingFileKey : '';
  const bookmarkSourceMeta =
    hasLoadedPlaybackSource && bookmarkSourceId !== null
      ? sourceOptionById.get(bookmarkSourceId) ??
        (bookmarkFileKey ? sourceOptionByKey.get(bookmarkFileKey) : undefined) ??
        (bookmarkFileKey ? resolveFallbackMetaByKey(bookmarkFileKey) ?? undefined : undefined)
      : undefined;
  const bookmarkVersionLabel =
    hasLoadedPlaybackSource && bookmarkSourceMeta
      ? bookmarkSourceMeta.fullLabel
      : hasSegmentedParts
        ? '当前分段未就绪'
        : '当前版本未就绪';
  const bookmarkScopeKey = `${routeKey}|${bookmarkFileKey || 'none'}|${activeSourceToken || 'idle'}`;
  const {
    enabled: bookmarkEnabled,
    saving: bookmarkSaving,
    save: saveBookmark,
  } = useSaveBookmark(metaId, bookmarkScopeKey);

  const knownDurationSec = totalSec > 0 && Number.isFinite(totalSec) ? totalSec : 0;
  const knownDurationMs = knownDurationSec > 0 ? Math.floor(knownDurationSec * 1000) : 0;
  const maxDurationWholeSec = knownDurationSec > 0 ? Math.floor(knownDurationSec) : 0;

  const parsedClipStartSec = parseTimeInputToSec(clipStartText);
  const parsedBookmarkEndSec = parseTimeInputToSec(bookmarkEndText);
  const validClipStart = parsedClipStartSec !== null && parsedClipStartSec === clipStartSec &&
    (knownDurationSec <= 0 || parsedClipStartSec < knownDurationSec);
  const segmentStartMs = parsedClipStartSec !== null ? parsedClipStartSec * 1000 : null;
  const segmentEndMs = parsedBookmarkEndSec !== null ? parsedBookmarkEndSec * 1000 : null;
  const segmentSpanSec =
    parsedClipStartSec !== null && parsedBookmarkEndSec !== null && parsedBookmarkEndSec > parsedClipStartSec
      ? parsedBookmarkEndSec - parsedClipStartSec
      : 0;
  let segmentValidationError = '';
  if (parsedClipStartSec === null) {
    segmentValidationError = '请输入有效起点时间（如 01:20 或 80）';
  } else if (parsedBookmarkEndSec === null) {
    segmentValidationError = '请输入有效终点时间（如 02:30 或 150）';
  } else if (segmentStartMs === null || segmentEndMs === null || segmentStartMs < 0) {
    segmentValidationError = '起点不能早于 00:00';
  } else if (segmentEndMs <= segmentStartMs) {
    segmentValidationError = '终点须晚于起点';
  } else if (knownDurationMs > 0 && segmentEndMs > knownDurationMs) {
    segmentValidationError = `终点不能超过当前视频总时长（${formatTime(knownDurationSec)}）`;
  }
  const canSaveSegment = Boolean(
    bookmarkEnabled &&
    bookmarkSourceId !== null &&
    !bookmarkSaving &&
    !bookmarkBusyKey &&
    !segmentValidationError &&
    segmentStartMs !== null &&
    segmentEndMs !== null,
  );

  const prevBookmarkScopeRef = useRef(bookmarkScopeKey);
  useEffect(() => {
    if (prevBookmarkScopeRef.current === bookmarkScopeKey) return;
    prevBookmarkScopeRef.current = bookmarkScopeKey;
    bookmarkSubmitReqIdRef.current += 1;
    bookmarkSubmitLockRef.current = false;
    setClipPanelOpen(false);
    setClipStartSec(0);
    setBookmarkEndSec(0);
    setClipStartText(formatTime(0));
    setBookmarkEndText(formatTime(0));
    setExportedGif(null);
    setBookmarkBusyKey('');
  }, [bookmarkScopeKey]);

  const openClipPanel = () => {
    const rawNow = Number.isFinite(currentTime) && currentTime > 0 ? Math.floor(currentTime) : 0;
    const initStart =
      maxDurationWholeSec > 0 ? Math.min(rawNow, Math.max(0, maxDurationWholeSec - 1)) : rawNow;
    const initEnd =
      maxDurationWholeSec > 0 ? Math.min(maxDurationWholeSec, initStart + 15) : initStart + 15;
    setClipStartSec(initStart);
    setBookmarkEndSec(initEnd);
    setClipStartText(formatTime(initStart));
    setBookmarkEndText(formatTime(initEnd));
    setExportedGif(null);
    setChromeVisible(true);
    setClipPanelOpen(true);
  };

  const toggleClipPanel = () => {
    if (clipPanelOpen) {
      setClipPanelOpen(false);
    } else {
      openClipPanel();
    }
  };

  const syncClipStartToCurrent = () => {
    const rawNow = Number.isFinite(currentTime) && currentTime > 0 ? Math.floor(currentTime) : 0;
    const nextStart = maxDurationWholeSec > 0 ? Math.min(rawNow, maxDurationWholeSec) : rawNow;
    setClipStartSec(nextStart);
    setClipStartText(formatTime(nextStart));
    const curEnd = parsedBookmarkEndSec ?? bookmarkEndSec;
    if (curEnd <= nextStart) {
      const nextEnd =
        maxDurationWholeSec > 0 ? Math.min(maxDurationWholeSec, nextStart + 15) : nextStart + 15;
      setBookmarkEndSec(nextEnd);
      setBookmarkEndText(formatTime(nextEnd));
    }
  };

  const syncBookmarkEndToCurrent = () => {
    const rawNow = Number.isFinite(currentTime) && currentTime > 0 ? Math.floor(currentTime) : 0;
    const nextEnd = maxDurationWholeSec > 0 ? Math.min(rawNow, maxDurationWholeSec) : rawNow;
    setBookmarkEndSec(nextEnd);
    setBookmarkEndText(formatTime(nextEnd));
  };

  const applySegmentPresetSec = (deltaSec: number) => {
    const baseStart = parsedClipStartSec ?? clipStartSec;
    const candidate = baseStart + deltaSec;
    const nextEnd = maxDurationWholeSec > 0 ? Math.min(maxDurationWholeSec, candidate) : candidate;
    setBookmarkEndSec(nextEnd);
    setBookmarkEndText(formatTime(nextEnd));
  };

  const handleSaveBookmark = async (
    kind: 'chapter' | 'segment',
    startMs: number,
    endMs: number,
    busyKey: string,
  ) => {
    if (!bookmarkEnabled || bookmarkSaving || bookmarkSubmitLockRef.current) return;
    const sourceIdAtClick = bookmarkSourceId;
    const fileKeyAtClick = bookmarkFileKey;
    const tokenAtClick = activeSourceToken;
    const streamUrlAtClick = streamUrl;
    const waitForVersion = () => pushToast('正在确认播放位置，请等画面就绪后再收藏。', 'info');
    if (!sourceIdAtClick || !fileKeyAtClick || !tokenAtClick) return waitForVersion();
    if (
      !Number.isInteger(startMs) ||
      !Number.isInteger(endMs) ||
      startMs < 0 ||
      startMs >= endMs
    ) {
      return;
    }
    if (kind === 'segment' && knownDurationMs > 0 && endMs > knownDurationMs) {
      return;
    }
    if (!useNativeMpv) {
      const v = videoRef.current;
      if (!v || !streamUrlAtClick || v.getAttribute('src') !== streamUrlAtClick ||
          v.seeking || v.readyState < 2 || !hasVideoDimensions(v)) {
        return waitForVersion();
      }
    }
    const session = playbackSessionRef.current;
    if (session.sourceToken !== tokenAtClick || session.fileKey !== fileKeyAtClick) return waitForVersion();

    const reqId = ++bookmarkSubmitReqIdRef.current;
    bookmarkSubmitLockRef.current = true;
    setBookmarkBusyKey(busyKey);
    try {
      await saveBookmark({
        kind,
        source_id: sourceIdAtClick,
        start_ms: startMs,
        end_ms: endMs,
      });
    } catch {
      // Save error feedback is handled by useSaveBookmark.
    } finally {
      if (bookmarkSubmitReqIdRef.current === reqId) {
        bookmarkSubmitLockRef.current = false;
        if (!unmountedRef.current) {
          setBookmarkBusyKey('');
        }
      }
    }
  };
  const prevRouteKeyRef = useRef(routeKey);
  useEffect(() => {
    if (prevRouteKeyRef.current === routeKey) return;
    prevRouteKeyRef.current = routeKey;
    if (
      pendingHandoffSeekRef.current &&
      (pendingHandoffSeekRef.current.metaId !== metaId ||
        pendingHandoffSeekRef.current.targetFileKey !== fileKey)
    ) {
      pendingHandoffSeekRef.current = null;
    }
    userPausedRef.current = false;
    clearUnstableBuffer();
    clearRequestedTarget();
    clearFirstFrame();
    setActiveKeyOverride('');
    setRemuxMode('auto');
    setTranscodeOriginSec(0);
    initialSeekConsumedRef.current = false;
    missingKeyNotifiedRef.current = '';
    const initTime = fileKey ? 0 : validStartSec;
    liveCurrentTimeRef.current = initTime;
    setCurrentTime(initTime);
    setDuration(0);
  }, [routeKey, metaId, fileKey, validStartSec]);

  useEffect(() => {
    if (!requestedSourceMissing) return;
    const notifyKey = `${metaId}|${fileKey}|${validStartSec}`;
    if (missingKeyNotifiedRef.current === notifyKey) return;
    missingKeyNotifiedRef.current = notifyKey;
    pushToast(
      hasSegmentedParts
        ? '原分段或片源暂时不可用，已保留进度。请在详情中选择可播片源。'
        : '原版本暂时不可用，已保留进度。请在详情中选择可播版本。',
      'info',
    );
    navigate('/item/' + metaId, { replace: true });
  }, [requestedSourceMissing, validStartSec, metaId, fileKey, hasSegmentedParts, pushToast, navigate]);

  useLayoutEffect(() => {
    const prev = playbackSessionRef.current;
    if (prev.sourceToken === activeSourceToken) return;
    if (prev.sourceToken) {
      flushPlaybackSession(prev, true);
      prev.flushed = true;
    }
    lastKeepaliveSigRef.current = '';
    userPausedRef.current = false;
    clearUnstableBuffer();
    clearRequestedTarget();
    clearFirstFrame();
    clearConfirmedPosition();
    setPlayError('');
    playbackSessionRef.current = createEmptyPlaybackSession(
      activeSourceToken,
      metaId,
      primarySourceFileKey,
      useNativeMpv ? absPlayUrl : streamUrl,
    );
    if (useNativeMpv) {
      nativeStateRef.current = null;
    }
  }, [activeSourceToken, metaId, primarySourceFileKey, streamUrl, absPlayUrl, useNativeMpv]);

  useEffect(() => {
    if (!isUnstableEligibleSource) {
      clearUnstableBuffer();
      return;
    }
    const v = videoRef.current;
    if (v && isCurrentVideoEvent(v) && !playError) {
      armUnstableBufferTimer(v);
    }
  }, [isUnstableEligibleSource, playError, streamUrl, activeSourceToken]);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
      pendingHandoffSeekRef.current = null;
      requestedTargetRef.current = null;
      firstFrameTokenRef.current = '';
      userPausedRef.current = false;
      if (stallTimerRef.current !== null) {
        window.clearTimeout(stallTimerRef.current);
        stallTimerRef.current = null;
      }
    };
  }, []);

  // Tauri 2 原生 libmpv 硬解播放加载与 250ms 状态同步 + 退出零残留停止
  useEffect(() => {
    if (!useNativeMpv || !streamReady || !absPlayUrl || transport.isDemoMode()) return;
    let alive = true;
    let readyMarked = false;
    const expectedToken = activeSourceToken;
    setUsedSmb(false); setNativeReadyToken(''); lastNativeSubCmdRef.current = '';
    void desktopBridge
      .mpvLoad({
        url: absPlayUrl,
        title: `${detail?.number || ''} ${detail?.title || ''}`.trim() || `AVera #${metaId}`,
        startSec: effectiveStartSec,
        smbPath: primarySource?.desktop_smb_path || '',
        authToken: transport.getConfig().token,
        hwdec: 'auto-safe',
        vo: 'gpu-next',
      })
      .then((res) => {
        if (!alive || !res || activeSourceTokenRef.current !== expectedToken) return;
        setUsedSmb(Boolean(res.used_smb));
        if (!res.ok && res.error) {
          pushToast(`libmpv 起播失败：${res.error}`, 'danger');
        }
      });

    const poll = window.setInterval(async () => {
      const st = await desktopBridge.mpvGetState();
      if (!alive || !st || activeSourceTokenRef.current !== expectedToken) return;
      nativeStateRef.current = st;
      if (!readyMarked && expectedToken && st.active && ((st.width ?? 0) > 0 || (st.duration ?? 0) > 0)) {
        readyMarked = true; setNativeReadyToken(expectedToken);
      }
      const session = playbackSessionRef.current;
      if (session.sourceToken === activeSourceTokenRef.current) {
        if (st.duration > 0) session.duration = st.duration;
        session.paused = !st.playing || st.paused;
        if (st.playing && !st.paused && Number.isFinite(st.position)) {
          if (session.playingStartedAtPos === null) {
            session.playingStartedAtPos = st.position;
            session.playingStartedAtMs = Date.now();
          } else if (
            Math.abs(st.position - session.playingStartedAtPos) >= 0.5 ||
            (session.playingStartedAtMs !== null && Date.now() - session.playingStartedAtMs >= 1000 && st.position > 0)
          ) {
            session.hasPlayed = true;
            initialSeekConsumedRef.current = true;
          }
          if (session.hasPlayed) {
            session.position = st.position;
            if (st.duration > 0 && st.position / st.duration >= 0.95) {
              session.ended = true;
            }
          }
        }
      }
      setNativeState(st);
      setPlaying(st.playing && !st.paused);
      if (st.duration > 0) setDuration(st.duration);
      liveCurrentTimeRef.current = st.position;
      setCurrentTime(st.position);
      setMuted(st.muted);
    }, 250);

    return () => {
      alive = false;
      window.clearInterval(poll);
      nativeStateRef.current = null;
      lastNativeSubCmdRef.current = ''; setNativeReadyToken('');
      void desktopBridge.mpvStop();
    };
  }, [useNativeMpv, streamReady, absPlayUrl, metaId, effectiveStartSec, primarySource?.desktop_smb_path]);

  // 自动隐藏播控栏（3.5s 无鼠标移动且正在播放）
  const bumpChrome = () => {
    setChromeVisible(true);
    if (hideTimerRef.current) window.clearTimeout(hideTimerRef.current);
    hideTimerRef.current = window.setTimeout(() => {
      if (videoRef.current && !videoRef.current.paused && !subMenuOpenRef.current) setChromeVisible(false);
    }, 3500);
  };

  useEffect(() => {
    return () => {
      if (hideTimerRef.current) window.clearTimeout(hideTimerRef.current);
      if (hudTimerRef.current) window.clearTimeout(hudTimerRef.current);
    };
  }, []);

  // Only initialise once per film. A new translated track must not override playback.
  const subScopeKey = `${metaId}:${primarySourceId}:${copyScope.join(':')}`;
  const subScopeRef = useRef(subScopeKey);
  subScopeRef.current = subScopeKey;
  const initializedFor = useRef('');
  useEffect(() => {
    if (initializedFor.current === subScopeKey) return;
    setSelectedSubId(''); setRawVtt('');
    if (!subtitlesLoaded) return;
    initializedFor.current = subScopeKey;
    const def = subtitles.some((s) => s.playback_disabled) ? undefined : (subtitles.find((s) => s.selected) ?? subtitles[0]);
    if (def) setSelectedSubId(def.id);
  }, [subtitles, subtitlesLoaded, subScopeKey]);
  const selectSubtitle = async (nextSub?: (typeof subtitles)[number]) => {
    if (savingSubRef.current) return;
    const nextId = nextSub?.id ?? '';
    if (nextSub && nextId.startsWith('local:') && !(nextSub.source_id && nextSub.source_id > 0)) { setSelectedSubId(nextId); setSubOffMark((prev) => ({ scope: '', seq: prev.seq })); return; }
    const [reqScope, reqMetaId] = [subScopeKey, metaId];
    savingSubRef.current = true; setSavingSub(true);
    try {
      await saveSubtitleChoice(reqMetaId, nextId);
      if (subScopeRef.current === reqScope) { setSelectedSubId(nextId); setSubOffMark((prev) => ({ scope: nextId ? '' : reqScope, seq: nextId ? prev.seq : prev.seq + 1 })); }
      void qc.invalidateQueries({ queryKey: ['subtitles', reqMetaId] });
    } catch {
      pushToast('字幕首选未保存，请刷新后重试', 'danger');
    } finally {
      savingSubRef.current = false; setSavingSub(false);
    }
  };

  const activeSub = selectedSubId ? subtitles.find((s) => s.id === selectedSubId) : undefined;
  const activeSubId = activeSub?.id ?? '', activeSubName = activeSub?.name ?? '', activeSubUrl = activeSub?.url ?? '';
  const activeSubSourceId = activeSub?.source_id ?? primarySourceId;
  const nativeSubReady = Boolean(activeSourceToken) && nativeReadyToken === activeSourceToken;
  const shouldOffNative = !selectedSubId && (subOffMark.scope === subScopeKey || (subtitlesLoaded && subtitles.some((s) => s.playback_disabled)));
  useEffect(() => {
    let active = true;
    const failLoad = async () => {
      if (!active) return;
      setRawVtt('');
      if (useNativeMpv) { lastNativeSubCmdRef.current = ''; await desktopBridge.mpvCommand('sub_off').catch(() => false); if (!active) return; }
      pushToast('字幕读取失败，请重新选择', 'danger');
    };
    const loadSub = async () => {
      if (!selectedSubId) {
        setRawVtt('');
        if (!useNativeMpv || !nativeSubReady || transport.isDemoMode() || !shouldOffNative) return;
        const offKey = `${nativeReadyToken}|off|${subOffMark.seq}`;
        if (lastNativeSubCmdRef.current === offKey) return;
        const ok = await desktopBridge.mpvCommand('sub_off').catch(() => false);
        if (!active) return;
        if (ok) lastNativeSubCmdRef.current = offKey;
        else { lastNativeSubCmdRef.current = ''; pushToast('字幕读取失败，请重新选择', 'danger'); }
        return;
      }
      if (!subtitlesLoaded || transport.isDemoMode() || !activeSubId) { setRawVtt(''); return; }
      if (useNativeMpv && !nativeSubReady) return;
      const addKey = `${nativeReadyToken}|add|${activeSubId}|${activeSubName}|${activeSubUrl}|${activeSubSourceId}`;
      if (useNativeMpv && lastNativeSubCmdRef.current === addKey) return;
      let resolvedId = selectedSubId;
      try {
        if (selectedSubId.startsWith('local:')) {
          const sid = await loadLocalSubtitle(
            metaId,
            activeSubName || selectedSubId.replace(/^local:(?:\d+:)?/, ''),
            activeSubSourceId,
          );
          if (!active || !sid) { if (active) await failLoad(); return; }
          resolvedId = sid;
        }
        const explicitUrl = activeSubUrl && !selectedSubId.startsWith('local:') ? activeSubUrl : undefined;
        const text = await fetchSubtitleText(resolvedId, explicitUrl);
        if (!active) return;
        const vtt = convertSubtitleToVtt(text);
        if (useNativeMpv) {
          const subAbs = transport.resolveAbsoluteUrl(explicitUrl || `/api/user/subtitle/${encodeURIComponent(resolvedId)}`);
          const ok = await desktopBridge.mpvCommand('sub_add', subAbs).catch(() => false);
          if (!active) return;
          if (!ok) { await failLoad(); return; }
          lastNativeSubCmdRef.current = addKey;
        }
        setRawVtt(vtt);
      } catch {
        await failLoad();
      }
    };
    void loadSub();
    return () => {
      active = false;
    };
  }, [selectedSubId, activeSubId, activeSubName, activeSubUrl, activeSubSourceId, subtitlesLoaded, metaId, useNativeMpv, nativeSubReady, nativeReadyToken, shouldOffNative, subOffMark]);

  // 字幕偏移实时同步：桌面 libmpv 同步 sub_delay；Web 端直接解析为高清自定义 HTML 字幕队列（彻底告别原生 ::cue 黑胶带）
  useEffect(() => {
    if (useNativeMpv) {
      void desktopBridge.mpvCommand('sub_delay', subOffset);
    }
  }, [subOffset, useNativeMpv]);

  const parsedWebCues = useMemo(
    () => (rawVtt && !useNativeMpv ? parseWebVttCues(shiftVttTimestamps(rawVtt, subOffset)) : []),
    [rawVtt, subOffset, useNativeMpv],
  );
  const activeWebCues = useMemo(() => {
    if (parsedWebCues.length === 0 || useNativeMpv || !selectedSubId) return [];
    const t = currentTime;
    return parsedWebCues.filter((c) => t >= c.start && t <= c.end);
  }, [parsedWebCues, currentTime, useNativeMpv, selectedSubId]);

  useEffect(() => {
    if (!subMenuOpen) return;
    setChromeVisible(true);
    if (hideTimerRef.current) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
    const onPointerDown = (ev: PointerEvent) => {
      if (subMenuRef.current && !subMenuRef.current.contains(ev.target as Node)) {
        setSubMenuOpen(false);
      }
    };
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        setSubMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      window.removeEventListener('keydown', onKeyDown, true);
    };
  }, [subMenuOpen]);

  useEffect(() => {
    if (bossMode) setSubMenuOpen(false);
  }, [bossMode]);

  // 定期上报播放进度（支持 Web HTML5 与桌面原生 libmpv 双模式，补齐 pagehide/切后台/卸载兜底）
  useEffect(() => {
    if (!metaId || transport.isDemoMode()) return;
    if (playbackSessionRef.current.metaId === metaId) {
      playbackSessionRef.current.flushed = false;
    }

    const idTimer = window.setInterval(() => {
      const session = playbackSessionRef.current;
      if (session.metaId !== metaId || !session.hasPlayed || session.paused) return;
      if (!useNativeMpv && videoRef.current?.paused) return;
      flushPlaybackSession(session, false);
    }, 15000);

    const onPageHide = () => {
      flushPlaybackSession(playbackSessionRef.current, true);
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === 'hidden') {
        flushPlaybackSession(playbackSessionRef.current, true);
      }
    };

    window.addEventListener('pagehide', onPageHide);
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      window.clearInterval(idTimer);
      window.removeEventListener('pagehide', onPageHide);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      const session = playbackSessionRef.current;
      if (session.metaId === metaId && session.hasPlayed) {
        flushPlaybackSession(session, true);
        session.flushed = true;
      }
    };
  }, [metaId, useNativeMpv]);

  useEffect(() => {
    const v = videoRef.current;
    return () => {
      if (!v || v.isConnected) return;
      v.pause();
      v.removeAttribute('src');
      v.load();
    };
  }, [streamUrl]);

  // 「只看剧情」自动跳过非剧情幕（带防抖与清理，避免缓冲期连环触发）
  const lastPlotSkipAtRef = useRef(0);
  useEffect(() => {
    if (!plotOnly || chapters.length === 0) return;
    const ms = currentTime * 1000;
    const cur = chapters.find((c) => ms >= c.start_ms && ms < c.end_ms);
    if (cur && cur.kind !== 'plot') {
      const now = Date.now();
      if (now - lastPlotSkipAtRef.current < 1800) return;
      const nextPlot = chapters.find((c) => c.start_ms >= cur.end_ms && c.kind === 'plot');
      if (nextPlot) {
        lastPlotSkipAtRef.current = now;
        const prevSec = currentTime;
        setSkipBackFrom(prevSec);
        const targetSec = nextPlot.start_ms / 1000;
        if (useNativeMpv) {
          void desktopBridge.mpvCommand('seek', targetSec);
        } else if (isTranscodeMode) {
          const nextOrigin = Math.floor(targetSec);
          liveCurrentTimeRef.current = targetSec;
          setCurrentTime(targetSec);
          if (nextOrigin !== transcodeOriginSec) {
            initialSeekConsumedRef.current = true;
            clearRequestedTarget();
            setPlayError('');
            setBuffering(true);
            setTranscodeOriginSec(nextOrigin);
          } else if (videoRef.current) {
            videoRef.current.currentTime = Math.max(0, targetSec - transcodeOriginSec);
          }
        } else if (videoRef.current) {
          videoRef.current.currentTime = targetSec;
        }
        pushToast(`只看剧情 · 已跳至「${nextPlot.title}」`, 'accent');
        const t = window.setTimeout(() => setSkipBackFrom((curVal) => (curVal === prevSec ? null : curVal)), 4500);
        return () => window.clearTimeout(t);
      }
    }
  }, [plotOnly, currentTime, chapters, pushToast, useNativeMpv]);

  const seekTo = (sec: number) => {
    const clamped = Math.max(0, totalSec > 0 ? Math.min(totalSec, sec) : sec);
    liveCurrentTimeRef.current = clamped;
    setCurrentTime(clamped);
    if (useNativeMpv) {
      void desktopBridge.mpvCommand('seek', clamped);
    } else if (isTranscodeMode) {
      const nextOrigin = Math.floor(clamped);
      if (nextOrigin !== transcodeOriginSec) {
        initialSeekConsumedRef.current = true;
        clearRequestedTarget();
        setPlayError('');
        setBuffering(true);
        setTranscodeOriginSec(nextOrigin);
      } else if (videoRef.current && videoRef.current.readyState >= 1) {
        try {
          videoRef.current.currentTime = Math.max(0, clamped - transcodeOriginSec);
        } catch {
          // Wait for stream readiness if local relative seek is not yet available.
        }
      }
    } else if (videoRef.current) {
      if (activeSourceToken) {
        setRequestedTarget(activeSourceToken, clamped, true);
        if (stallTimerRef.current !== null || bufferingUnstable) {
          waitingAtPosRef.current = clamped;
        }
      }
      if (videoRef.current.readyState >= 1) {
        try {
          videoRef.current.currentTime = clamped;
        } catch {
          // Wait for loadedmetadata to apply requestedTarget on mobile browsers.
        }
      }
    }
  };

  const jumpFromDrawer = (sec: number, label?: string) => {
    seekTo(sec);
    flashHud(label ? `跳至 ${label}` : `跳至 ${formatTime(sec)}`);
    if (isNarrowViewport) {
      setDrawerOpen(false);
    }
  };

  const togglePlay = () => {
    if (useNativeMpv) {
      void desktopBridge.mpvCommand('toggle');
      flashHud(playing ? '暂停' : '播放');
      return;
    }
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      userPausedRef.current = false;
      void v.play().catch(() => {});
      flashHud('播放');
    } else {
      userPausedRef.current = true;
      v.pause();
      setChromeVisible(true);
      flashHud('暂停');
    }
  };

  const handleSnap = async () => {
    try {
      if (!primarySourceId) return pushToast('等待片源准备好后再试', 'info');
      if (primaryCopySource?.kind === 'link') return pushToast('当前链接不支持截帧，可从本地文件截取', 'info');
      const sourceAtClick = activeSourceTokenRef.current;
      if (!sourceAtClick || sourceAtClick !== activeSourceToken) {
        return pushToast('正在切换片源，请等画面出现后再截取', 'info');
      }
      let at = currentTime;
      if (useNativeMpv) {
        const actual = await desktopBridge.mpvGetState();
        if (sourceAtClick !== activeSourceTokenRef.current) return;
        if (!actual?.active || !actual.width || !Number.isFinite(actual.position)) {
          return pushToast('正在准备画面，请稍后再截取', 'info');
        }
        at = actual.position;
      } else {
        const v = videoRef.current;
        if (!v || !isCurrentVideoEvent(v) || v.seeking || v.readyState < 2 || !hasVideoDimensions(v)) {
          return pushToast('请等画面出现后再截取', 'info');
        }
        at = v.currentTime + transcodeOffset;
      }
      await snapHighlightFrame(metaId, at * 1000, primarySourceId);
      void qc.invalidateQueries({ queryKey: ['highlights', metaId] });
      void qc.invalidateQueries({ queryKey: ['highlight-picks'] });
      void qc.invalidateQueries({ queryKey: ['personal-memory'] });
      pushToast(`已截帧 ${formatTime(at)} 并收藏到亮点墙`, 'accent');
    } catch (err) {
      // Only pass through the public, actionable responses from the snap route.
      const hint = err instanceof Error ? err.message : '';
      const safe = [
        '此链接不支持直接截帧。可以从本地文件截取画面。',
        '片源已变化，请重新扫描，再从新版本截取画面。',
        '文件暂时离线，请重新连接后再试。',
        '当前版本暂时无法截帧，请检查片源后重试。',
        '这一秒已有旧版画面。已为你保留，请换个位置截取。',
        '截帧期间源文件变了。请重新打开影片，再试一次。',
        '文件已离线，请重新连接后再截帧。',
        '版本已变化，请重新选择。',
      ];
      pushToast(safe.includes(hint) ? hint : '暂时无法截帧，请检查片源和连接后重试', 'danger');
    }
  };

  const handleMinimizeToFloat = () => {
    flushPlaybackSession(playbackSessionRef.current, true);
    const v = !useNativeMpv ? videoRef.current : null;
    const liveTime =
      v && Number.isFinite(v.currentTime) ? v.currentTime + transcodeOffset : liveCurrentTimeRef.current;
    const liveMuted = v ? v.muted : muted;
    const liveVolume = v && Number.isFinite(v.volume) ? v.volume : volume;
    const liveRate = v && Number.isFinite(v.playbackRate) && v.playbackRate > 0 ? v.playbackRate : rate;
    const livePaused = v ? v.paused : !playing;
    setMiniPlayer({
      metaId,
      number: detail?.number || `#${metaId}`,
      title: detail?.title || '',
      poster: detail?.fanart || detail?.poster,
      fileKey: activeVersionKey || fileKey,
      currentTime: liveTime,
      duration: totalSec,
      streamUrl,
      muted: liveMuted,
      volume: liveVolume,
      playbackRate: liveRate,
      paused: livePaused,
    });
    navigate(-1);
  };

  const handleDeleteAnnotation = async (annId: number) => {
    if (deletingAnnId !== null) return;
    setDeletingAnnId(annId);
    try {
      await deleteAnnotation(metaId, annId);
      pushToast('已删除时间点笔记', 'info');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['annotations', metaId, activeVersionKey] }),
        qc.invalidateQueries({ queryKey: ['annotations', metaId] }),
        qc.invalidateQueries({ queryKey: ['mine-annotations'] }),
      ]);
      await refetchAnns();
    } catch (err) {
      pushToast(err instanceof Error ? err.message : '删除笔记失败', 'danger');
    } finally {
      setDeletingAnnId(null);
    }
  };

  const toggleFullscreen = async () => {
    const el = containerRef.current;
    if (!el) return;
    if (!document.fullscreenElement) await el.requestFullscreen?.();
    else await document.exitFullscreen?.();
  };

  const seekStep = prefs.seekStep || 10;

  const keyActionsRef = useRef({
    bossMode,
    seekStep,
    useNativeMpv,
    clipPanelOpen,
    drawerOpen,
    volume,
    muted,
    togglePlay,
    seekTo,
    flashHud,
    handleSnap,
    toggleFullscreen,
    navigate,
  });
  keyActionsRef.current = {
    bossMode,
    seekStep,
    useNativeMpv,
    clipPanelOpen,
    drawerOpen,
    volume,
    muted,
    togglePlay,
    seekTo,
    flashHud,
    handleSnap,
    toggleFullscreen,
    navigate,
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const ctx = keyActionsRef.current;
      if (ctx.bossMode) return;
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement ||
        (e.target instanceof HTMLElement && e.target.isContentEditable)
      ) {
        return;
      }
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) {
        return;
      }
      const lowerKey = e.key.toLowerCase();
      if (e.key === ' ') {
        e.preventDefault();
        ctx.togglePlay();
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        ctx.seekTo(liveCurrentTimeRef.current + ctx.seekStep);
        ctx.flashHud(`+${ctx.seekStep}s`);
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        ctx.seekTo(liveCurrentTimeRef.current - ctx.seekStep);
        ctx.flashHud(`-${ctx.seekStep}s`);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        const baseVol = !ctx.useNativeMpv && videoRef.current ? videoRef.current.volume : ctx.volume;
        const nextVol = Math.max(0, Math.min(1, Math.round((baseVol + 0.05) * 100) / 100));
        setVolume(nextVol);
        if (ctx.muted || (!ctx.useNativeMpv && videoRef.current?.muted)) {
          setMuted(false);
          if (ctx.useNativeMpv) void desktopBridge.mpvCommand('mute', false);
          else if (videoRef.current) videoRef.current.muted = false;
        }
        if (ctx.useNativeMpv) {
          void desktopBridge.mpvCommand('volume', Math.round(nextVol * 100));
        } else if (videoRef.current) {
          videoRef.current.volume = nextVol;
        }
        ctx.flashHud(`音量 ${Math.round(nextVol * 100)}%`);
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        const baseVol = !ctx.useNativeMpv && videoRef.current ? videoRef.current.volume : ctx.volume;
        const nextVol = Math.max(0, Math.min(1, Math.round((baseVol - 0.05) * 100) / 100));
        setVolume(nextVol);
        if (ctx.useNativeMpv) {
          void desktopBridge.mpvCommand('volume', Math.round(nextVol * 100));
        } else if (videoRef.current) {
          videoRef.current.volume = nextVol;
        }
        ctx.flashHud(`音量 ${Math.round(nextVol * 100)}%`);
      } else if (lowerKey === 'f') {
        e.preventDefault();
        void ctx.toggleFullscreen();
      } else if (lowerKey === 'm') {
        setMuted((prev) => {
          const nextMuted = !prev;
          if (ctx.useNativeMpv) void desktopBridge.mpvCommand('mute', nextMuted);
          else if (videoRef.current) videoRef.current.muted = nextMuted;
          ctx.flashHud(nextMuted ? '已静音' : '恢复声音');
          return nextMuted;
        });
      } else if (lowerKey === 's') {
        e.preventDefault();
        void ctx.handleSnap();
      } else if (e.key === 'Escape') {
        if (ctx.clipPanelOpen) {
          setClipPanelOpen(false);
        } else if (ctx.drawerOpen) {
          setDrawerOpen(false);
        } else if (document.fullscreenElement) {
          void document.exitFullscreen?.();
        } else {
          ctx.navigate(-1);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const activeChapter = useMemo(() => {
    const ms = currentTime * 1000;
    return chapters.find((c) => ms >= c.start_ms && ms <= c.end_ms);
  }, [chapters, currentTime]);

  const togglePip = async () => {
    try {
      const v = videoRef.current;
      if (!v) return;
      if (document.pictureInPictureElement) {
        await document.exitPictureInPicture();
      } else if (v.requestPictureInPicture) {
        await v.requestPictureInPicture();
      }
    } catch {
      pushToast('当前浏览器未开启系统画中画，已可使用应用内迷你小窗', 'info');
    }
  };

  // 计算进度条悬停雪碧图切片样式
  let hoverSpriteStyle: React.CSSProperties | null = null;
  if (hoverBar && previewMeta?.ok && previewMeta.url && (previewMeta.cols || 0) > 0 && (previewMeta.rows || 0) > 0) {
    const cols = previewMeta.cols!;
    const rows = previewMeta.rows!;
    const count = previewMeta.count || cols * rows;
    const idx = Math.min(count - 1, Math.floor(hoverBar.pct * count));
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    const posX = cols > 1 ? (col / (cols - 1)) * 100 : 0;
    const posY = rows > 1 ? (row / (rows - 1)) * 100 : 0;
    hoverSpriteStyle = {
      backgroundImage: `url("${transport.resolveMediaUrl(previewMeta.url)}")`,
      backgroundSize: `${cols * 100}% ${rows * 100}%`,
      backgroundPosition: `${posX}% ${posY}%`,
      backgroundRepeat: 'no-repeat',
    };
  }

  const renderVersionRecoveryOptions = () => {
    if (!hasOtherVersionOptions) return null;
    return (
      <div className="space-y-2 pt-1">
        {hasSameCutResume ? (
          <div className="flex flex-wrap items-center justify-center gap-1.5">
            {sameCutLocalTargets.map((target) => (
              <GlassCapsule
                key={`same-cut-${target.key}`}
                size="sm"
                active
                onClick={() => handleResumeSameCutLocal(target.key)}
              >
                <HardDrive className="w-3 h-3" />
                {sameCutLocalTargets.length > 1
                  ? `从 ${formatTime(validResumeSec)} 接着看本地同${primarySourceMeta?.isPart ? '段' : '版'}（${target.label}）`
                  : `从 ${formatTime(validResumeSec)} 接着看本地同${primarySourceMeta?.isPart ? '段' : '版'}`}
              </GlassCapsule>
            ))}
          </div>
        ) : null}
        {alternativeVersions.length > 0 ? (
          <div className="space-y-1.5">
            <div className="text-[11px] text-[var(--text-dim)]">
              {hasSegmentedParts ? '手动切换其他分段或片源（从头播放）' : '手动切换其他版本（从头播放）'}
            </div>
            <div className="flex flex-wrap items-center justify-center gap-1.5 max-h-28 overflow-y-auto">
              {alternativeVersions.map((opt) => (
                <GlassCapsule
                  key={opt.key}
                  size="sm"
                  onClick={() => handleSwitchSource(opt.key)}
                >
                  {opt.label}
                </GlassCapsule>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <div
      ref={containerRef}
      onMouseMove={bumpChrome}
      className="fixed inset-0 bg-[#07070A] text-white flex overflow-hidden select-none"
      onWheel={(e) => {
        // Do not hijack wheel scrolling inside side drawers (subtitles, chapters, story reader), popovers or dialogs
        const target = e.target as HTMLElement | null;
        if (target?.closest('aside, [data-player-drawer], [data-player-popover], [role="dialog"], .overflow-y-auto')) return;
        if (Math.abs(e.deltaY) < 4) return;
        const nextVol = Math.max(0, Math.min(1, volume + (e.deltaY < 0 ? 0.05 : -0.05)));
        setVolume(nextVol);
        if (useNativeMpv) {
          void desktopBridge.mpvCommand('volume', Math.round(nextVol * 100));
        } else if (videoRef.current) {
          videoRef.current.volume = nextVol;
        }
        flashHud(`音量 ${Math.round(nextVol * 100)}%`);
      }}
    >
      {/* 主画面区 */}
      <div className="flex-1 relative min-w-0 bg-black overflow-hidden">
        {/* 顶部悬浮信息栏 */}
        <div
          className={[
            'absolute inset-x-0 top-0 z-20 px-2.5 py-2.5 md:px-5 md:py-4 flex flex-wrap lg:flex-nowrap items-center justify-between gap-2 lg:gap-3 bg-gradient-to-b from-black/85 via-black/45 to-transparent transition-opacity duration-300',
            chromeVisible ? 'opacity-100' : 'opacity-0 pointer-events-none',
          ].join(' ')}
        >
          <div className="flex items-center gap-2 md:gap-3 min-w-[min(100%,11rem)] flex-1 lg:flex-initial lg:min-w-0">
            <div className="shrink-0">
              <GlassIconButton round onClick={() => navigate(-1)} title="返回 (Esc)">
                <ArrowLeft className="w-4 h-4" />
              </GlassIconButton>
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 md:gap-2 min-w-0">
                <span className="text-xs font-bold text-[var(--ink)] tabular-nums shrink-0">{detail?.number}</span>
                {primarySourceTopLabel ? (
                  <span
                    title={activeVersionLabel}
                    className={[
                      'px-2 py-0.5 rounded-full text-[10px] font-semibold truncate max-w-[12rem] shrink-0 border',
                      primarySourceMeta?.isPart
                        ? 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.4)]'
                        : 'bg-white/10 text-white/85 border-[var(--stroke)]',
                    ].join(' ')}
                  >
                    {primarySourceTopLabel}
                  </span>
                ) : null}
                {activeChapter ? (
                  <span className="text-xs text-[var(--gold)] truncate">· {activeChapter.title}</span>
                ) : null}
              </div>
              <button
                type="button"
                onClick={() => metaId > 0 && navigate(`/item/${metaId}`)}
                title="查看影片详情"
                className="text-sm font-semibold truncate text-left hover:text-[var(--ink)] transition-colors cursor-pointer block max-w-full"
              >
                {detail?.title}
              </button>
            </div>
          </div>

          <div className="flex flex-wrap lg:flex-nowrap items-center gap-1.5 md:gap-2 max-w-full lg:shrink-0">
            {searchParams.has('drama') && <EpisodeStep series={searchParams.get('drama')!} item={metaId} source={primarySourceId ?? 0} />}
            {chapters.length > 0 || expCap.plot_split ? (
              <GlassCapsule
                size="sm"
                active={plotOnly}
                onClick={() => setPlotOnly((v) => !v)}
                title="自动跳过非剧情段落"
                className="whitespace-nowrap shrink-0"
              >
                <Sparkles className="w-3.5 h-3.5 shrink-0" /> 只看剧情 {plotOnly ? '开' : '关'}
              </GlassCapsule>
            ) : null}
            {metaId > 0 && (expCap.cached_story_styles.length > 0 || expCap.story || chapters.length > 0) ? (
              <GlassCapsule
                size="sm"
                active={effectiveDrawerOpen && drawerTab === 'story'}
                onClick={() => {
                  if (effectiveDrawerOpen && drawerTab === 'story') {
                    setDrawerOpen(false);
                  } else {
                    setDrawerTab('story');
                    setDrawerOpen(true);
                    setDrawerManualInRecovery(hasRecoveryOverlay && isNarrowViewport);
                  }
                }}
                title="边播边读：在侧栏同步阅读视觉小说，点章节时间可跳播"
                className="whitespace-nowrap shrink-0"
              >
                <BookOpen className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                伴读小说
                {expCap.cached_story_styles.length > 0 ? (
                  <span className="w-1.5 h-1.5 rounded-full bg-[var(--ink)] shrink-0" />
                ) : null}
              </GlassCapsule>
            ) : null}
            <GlassCapsule
              size="sm"
              onClick={handleMinimizeToFloat}
              title="缩小为应用内悬浮小窗继续逛片库"
              className="whitespace-nowrap shrink-0"
            >
              <Minimize2 className="w-3.5 h-3.5 shrink-0" /> 迷你小窗
            </GlassCapsule>
            {!useNativeMpv && (effectiveRemux || isTranscodeMode) ? (
              <GlassCapsule
                size="sm"
                active
                onClick={() => {
                  setTranscodeOriginSec(0);
                  setRemuxMode('direct');
                }}
                title="当前为兼容播放模式，点击切回直通播放"
                className="whitespace-nowrap shrink-0"
              >
                兼容模式
              </GlassCapsule>
            ) : null}
            <span className="hidden sm:inline-flex shrink-0">
              <GlassCapsule
                size="sm"
                onClick={() => void launchExternalPlayer(prefs.defaultExternalPlayer, primarySource?.desktop_smb_path || absPlayUrl)}
                title={`用本机 ${prefs.defaultExternalPlayer} 播放器打开`}
                className="whitespace-nowrap shrink-0"
              >
                用 {prefs.defaultExternalPlayer} 打开 <ExternalLink className="w-3 h-3 shrink-0" />
              </GlassCapsule>
            </span>
            <GlassIconButton
              round
              active={effectiveDrawerOpen && drawerTab === 'controls'}
              aria-expanded={effectiveDrawerOpen}
              title={drawerYielded ? '展开章节与字幕侧栏' : '切换章节与字幕侧栏'}
              className="shrink-0"
              onClick={() => {
                if (effectiveDrawerOpen && drawerTab === 'controls') {
                  setDrawerOpen(false);
                } else {
                  setDrawerTab('controls');
                  setDrawerOpen(true);
                  setDrawerManualInRecovery(hasRecoveryOverlay && isNarrowViewport);
                }
              }}
            >
              <ListVideo className="w-4 h-4" />
            </GlassIconButton>
          </div>
        </div>

        {/* 视频渲染层（Tauri 2 原生 libmpv 硬件直出 / Web HTML5 + Remux） */}
        <div className="absolute inset-0 flex items-center justify-center overflow-hidden" onClick={togglePlay}>
          {skipBackFrom !== null ? (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setPlotOnly(false);
                seekTo(Math.max(0, skipBackFrom - 1.5));
                setSkipBackFrom(null);
              }}
              className="absolute top-16 md:top-20 left-1/2 -translate-x-1/2 z-30 px-4 py-2 rounded-full glass-bar edge-light edge-light-accent text-xs font-semibold text-[var(--ink)] flex items-center gap-2 whitespace-nowrap cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" /> 已自动跳过非剧情段 · 点击回退 1.5s 查看
            </button>
          ) : null}

          {useNativeMpv ? (
            <div className="relative z-10 max-w-xl mx-auto p-6 rounded-3xl glass-bar edge-light text-center space-y-3">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] text-xs font-semibold">
                <HardDrive className="w-3.5 h-3.5" />
                原生 libmpv 零转码硬解引擎运行中 {usedSmb ? '· 局域网 SMB 直通' : ''}
              </div>
              <div className="text-base font-bold text-white">
                {detail?.number} · {detail?.title}
                {primarySourceTopLabel ? ` · ${primarySourceTopLabel}` : ''}
              </div>
              <div className="flex flex-wrap justify-center gap-2 text-[11px] text-[var(--text-dim)] tabular-nums">
                <span>视频：{nativeState?.video_codec || 'HEVC/H.264 硬件探测中'}</span>
                <span>· 音频：{nativeState?.audio_codec || '直出'}</span>
                {nativeState?.width ? <span>· {nativeState.width}×{nativeState.height}</span> : null}
                <span>· 硬件解码：{nativeState?.hwdec_current || 'auto-safe'}</span>
                <span>· ASS 特效字幕原生渲染</span>
              </div>
              <p className="text-[11px] text-[var(--text-faint)]">
                底部液态玻璃播控条、章节跳秒与快捷键已实时绑定至原生 libmpv 窗口
              </p>
            </div>
          ) : streamUrl ? (
            <>
              <video
                ref={videoRef}
                src={streamUrl}
                muted={muted}
                playsInline
                autoPlay
                onLoadStart={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  resetNoVideoTrackState();
                  clearUnstableBuffer();
                  setBuffering(true);
                  setPlayError('');
                  if (activeSourceToken) {
                    const session = playbackSessionRef.current;
                    if (session.sourceToken !== activeSourceToken) {
                      playbackSessionRef.current = createEmptyPlaybackSession(
                        activeSourceToken,
                        metaId,
                        primarySourceFileKey,
                        streamUrl,
                      );
                    } else {
                      session.metadataReady = false;
                      session.hasPlayed = false;
                      session.playingStartedAtPos = null;
                      session.playingStartedAtMs = null;
                      session.position = 0;
                      session.duration = 0;
                      session.ended = false;
                      session.paused = true;
                    }
                  }
                  armUnstableBufferTimer(v);
                }}
                onWaiting={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  resetNoVideoTrackState();
                  setBuffering(true);
                  armUnstableBufferTimer(v);
                }}
                onStalled={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  armUnstableBufferTimer(v);
                }}
                onSeeking={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  resetNoVideoTrackState();
                  armUnstableBufferTimer(v);
                }}
                onCanPlay={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  if (v.seeking || v.readyState < 2 || !hasVideoDimensions(v)) return;
                  resetNoVideoTrackState();
                  markFirstFrameArrived(activeSourceToken);
                  if (playbackSessionRef.current.sourceToken === activeSourceToken && playbackSessionRef.current.hasPlayed) {
                    clearRequestedTarget();
                  }
                  clearUnstableBuffer();
                  setBuffering(false);
                  setPlayError('');
                }}
                onPlaying={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  userPausedRef.current = false;
                  setPlaying(true);
                  if (!hasVideoDimensions(v)) {
                    trackNoVideoPlayback(v);
                    return;
                  }
                  resetNoVideoTrackState();
                  if (!v.seeking && v.readyState >= 2) {
                    markFirstFrameArrived(activeSourceToken);
                    if (playbackSessionRef.current.sourceToken === activeSourceToken && playbackSessionRef.current.hasPlayed) {
                      clearRequestedTarget();
                    }
                    clearUnstableBuffer();
                    setBuffering(false);
                    setPlayError('');
                  }
                  const session = playbackSessionRef.current;
                  if (session.sourceToken === activeSourceToken && session.metadataReady) {
                    session.paused = false;
                    if (!session.hasPlayed && !v.seeking && Number.isFinite(v.currentTime)) {
                      session.playingStartedAtPos = v.currentTime + transcodeOffset;
                      session.playingStartedAtMs = Date.now();
                    }
                  }
                }}
                onError={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  resetNoVideoTrackState();
                  clearUnstableBuffer();
                  const mediaErr = v.error;
                  if (
                    (mediaErr?.code === 3 || mediaErr?.code === 4) &&
                    tryAutoSwitchToTranscode('当前视频编码浏览器不支持直播，已自动切换兼容模式')
                  ) {
                    v.pause();
                    return;
                  }
                  if (
                    pendingHandoffSeekRef.current &&
                    pendingHandoffSeekRef.current.metaId === metaId &&
                    pendingHandoffSeekRef.current.targetFileKey === primarySourceFileKey
                  ) {
                    pendingHandoffSeekRef.current = null;
                  }
                  v.pause();
                  if (hideTimerRef.current) window.clearTimeout(hideTimerRef.current);
                  setChromeVisible(true);
                  setBuffering(false);
                  setPlaying(false);
                  const hadFirstFrame =
                    Boolean(activeSourceToken) &&
                    (firstFrameTokenRef.current === activeSourceToken ||
                      (confirmedPlayedRef.current?.token === activeSourceToken && confirmedPlayedRef.current.pos >= 1) ||
                      (playbackSessionRef.current.sourceToken === activeSourceToken && playbackSessionRef.current.hasPlayed));
                  const errorLead = hadFirstFrame ? '这次播放中断了。' : '暂时无法开始播放。';
                  const other = hasSegmentedParts ? '其他分段或片源' : '其他版本';
                  const action = alternativeVersions.length > 0
                    ? `手动切换${other}`
                    : canSwitchToRemux
                      ? `返回详情选择${hasSegmentedParts ? '其他片源' : other}`
                      : '返回详情检查片源';
                  setPlayError(`${errorLead}可以重试${canSwitchToRemux ? '、切换封装方式' : ''}，或${action}。`);
                }}
                onLoadedMetadata={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  resetNoVideoTrackState();
                  const metaDur = isTranscodeMode
                    ? knownSourceSeconds > 0
                      ? knownSourceSeconds
                      : Number.isFinite(v.duration) && v.duration > 0
                        ? v.duration + transcodeOriginSec
                        : 0
                    : Number.isFinite(v.duration) && v.duration > 0
                      ? v.duration
                      : 0;
                  setDuration(metaDur);
                  v.muted = bossMode || muted;
                  v.volume = volume;
                  v.playbackRate = rate;
                  if (activeSourceToken) {
                    if (playbackSessionRef.current.sourceToken !== activeSourceToken) {
                      playbackSessionRef.current = createEmptyPlaybackSession(
                        activeSourceToken,
                        metaId,
                        primarySourceFileKey,
                        streamUrl,
                      );
                    }
                    const session = playbackSessionRef.current;
                    session.metadataReady = true;
                    session.duration = metaDur;
                    session.hasPlayed = false;
                    session.playingStartedAtPos = null;
                    session.playingStartedAtMs = null;
                    session.position = isTranscodeMode ? transcodeOriginSec : 0;
                    session.ended = false;
                    session.paused = v.paused;
                  }
                  if (isTranscodeMode) {
                    initialSeekConsumedRef.current = true;
                    liveCurrentTimeRef.current = transcodeOriginSec;
                    setCurrentTime(transcodeOriginSec);
                    return;
                  }
                  const handoff = pendingHandoffSeekRef.current;
                  const pending = requestedTargetRef.current;
                  const requested = pending?.token === activeSourceToken ? pending : null;
                  let seek = requested?.time;
                  if (handoff && handoff.metaId === metaId && handoff.targetFileKey === primarySourceFileKey) {
                    pendingHandoffSeekRef.current = null;
                    if (!requested?.explicit && handoff.time > 0) {
                      const limit = Number.isFinite(v.duration) && v.duration > 0
                        ? Math.max(0, v.duration - 1) : handoff.time;
                      seek = Math.min(handoff.time, limit);
                      setRequestedTarget(activeSourceToken, seek, false);
                      initialSeekConsumedRef.current = true;
                    }
                  }
                  if (seek === undefined && effectiveStartSec > 0 && !initialSeekConsumedRef.current) {
                    seek = effectiveStartSec;
                  }
                  if (seek !== undefined) {
                    const targetTime = clampSeekTarget(seek, v.duration);
                    if (targetTime > 0 || v.currentTime > 0) v.currentTime = targetTime;
                    liveCurrentTimeRef.current = targetTime;
                    setCurrentTime(targetTime);
                  }
                }}
                onVolumeChange={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  setMuted(v.muted);
                  setVolume(v.volume);
                }}
                onSeeked={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  const session = playbackSessionRef.current;
                  if (session.sourceToken !== activeSourceToken || !session.metadataReady || v.error) return;
                  resetNoVideoTrackState();
                  if (v.seeking || v.readyState < 2 || !hasVideoDimensions(v) || !Number.isFinite(v.currentTime)) return;
                  const movieTime = v.currentTime + transcodeOffset;
                  markFirstFrameArrived(activeSourceToken);
                  if (v.paused || v.readyState >= 3) {
                    clearUnstableBuffer();
                    setBuffering(false);
                  }
                  if (!session.hasPlayed) {
                    session.playingStartedAtPos = movieTime;
                    session.playingStartedAtMs = v.paused ? null : Date.now();
                  } else {
                    session.position = movieTime;
                    session.ended = v.ended;
                    clearRequestedTarget();
                    if (!v.ended) recordConfirmedPosition(activeSourceToken, movieTime);
                  }
                }}
                onTimeUpdate={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  if (!hasVideoDimensions(v)) {
                    trackNoVideoPlayback(v);
                    return;
                  }
                  // Reuse stable metadata from this playing element only. No seek, probe or frame capture.
                  const ticket = primarySource?.observation_key;
                  if (ticket && !v.paused && !v.seeking && v.readyState >= 2 && !effectiveRemux && !isTranscodeMode &&
                      signedStreamPath === primarySource.play_direct && v.getAttribute('src') === streamUrl &&
                      Number.isFinite(v.duration) && v.duration >= 1 && v.duration <= 604800) {
                    const key = primarySourceId + ':' + ticket;
                    const seconds = Math.round(v.duration);
                    const size = v.videoWidth + 'x' + v.videoHeight;
                    const prior = observation.current;
                    if (prior.key !== key || (!prior.sent && (prior.seconds !== seconds || prior.size !== size))) {
                      observation.current = { key, seconds, size, position: v.currentTime, sent: false };
                    } else if (!prior.sent && v.currentTime > prior.position + 0.25) {
                      prior.sent = true;
                      void transport.request('/api/v1/media/play/' + primarySourceId + '/facts', {
                        method: 'POST',
                        body: JSON.stringify({ ticket, seconds, width: v.videoWidth, height: v.videoHeight }),
                      }).catch(() => undefined);
                    }
                  }
                  resetNoVideoTrackState();
                  const session = playbackSessionRef.current;
                  const pendingReq = requestedTargetRef.current;
                  const holdingPendingTarget =
                    Boolean(pendingReq && pendingReq.token === activeSourceToken) &&
                    (!session.metadataReady || v.seeking || v.readyState < 2);
                  const movieTime = v.currentTime + transcodeOffset;
                  if (!holdingPendingTarget) {
                    liveCurrentTimeRef.current = movieTime;
                    setCurrentTime(movieTime);
                  }
                  if (session.sourceToken !== activeSourceToken || !session.metadataReady || v.error) return;
                  const t = movieTime;
                  if (!Number.isFinite(t)) return;
                  if (!v.seeking && v.readyState >= 2) {
                    markFirstFrameArrived(activeSourceToken);
                  }
                  if (
                    !v.paused &&
                    !v.seeking &&
                    v.readyState >= 2 &&
                    (stallTimerRef.current !== null || bufferingUnstable) &&
                    (waitingAtPosRef.current === null || Math.abs(t - waitingAtPosRef.current) >= 0.25)
                  ) {
                    clearUnstableBuffer();
                    setBuffering(false);
                  }
                  if (!isTranscodeMode && Number.isFinite(v.duration) && v.duration > 0) {
                    session.duration = v.duration;
                  } else if (isTranscodeMode && knownSourceSeconds > 0) {
                    session.duration = knownSourceSeconds;
                  }
                  session.paused = v.paused;
                  if (!session.hasPlayed) {
                    if (!v.paused && !v.seeking && v.readyState >= 2) {
                      if (session.playingStartedAtPos === null) {
                        session.playingStartedAtPos = t;
                        session.playingStartedAtMs = Date.now();
                      } else if (
                        Math.abs(t - session.playingStartedAtPos) >= 0.5 ||
                        (session.playingStartedAtMs !== null && Date.now() - session.playingStartedAtMs >= 1000 && v.currentTime > 0)
                      ) {
                        session.hasPlayed = true;
                        initialSeekConsumedRef.current = true;
                        session.position = t;
                        session.ended = v.ended;
                        clearRequestedTarget();
                        if (!v.ended) recordConfirmedPosition(activeSourceToken, t);
                      }
                    }
                  } else if (!v.seeking && v.readyState >= 2) {
                    session.position = t;
                    session.ended = v.ended;
                    clearRequestedTarget();
                    if (!v.ended) recordConfirmedPosition(activeSourceToken, t);
                  }
                  // Zero-extra-cloud-cost cover capture: when playing a coverless/fallback film,
                  // silently persist a single decoded frame once playback passes 2s.
                  if (
                    metaId > 0 &&
                    coverCapturedForRef.current !== metaId &&
                    !transport.isDemoMode() &&
                    t >= 2.0 &&
                    v.videoWidth >= 160 &&
                    v.videoHeight >= 90 &&
                    (!detail?.poster || (detail as { cover_fallback?: string } | undefined)?.cover_fallback)
                  ) {
                    coverCapturedForRef.current = metaId;
                    try {
                      const scale = Math.min(1, 720 / v.videoWidth);
                      const cw = Math.max(160, Math.round(v.videoWidth * scale));
                      const ch = Math.max(90, Math.round(v.videoHeight * scale));
                      const canvas = document.createElement('canvas');
                      canvas.width = cw;
                      canvas.height = ch;
                      const ctx2d = canvas.getContext('2d');
                      if (ctx2d) {
                        ctx2d.drawImage(v, 0, 0, cw, ch);
                        canvas.toBlob(
                          (blob) => {
                            if (!blob || blob.size < 512) return;
                            void transport
                              .request(`/api/v1/media/tempcover/${metaId}/capture`, {
                                method: 'POST',
                                headers: { 'Content-Type': 'image/jpeg' },
                                body: blob,
                                timeoutMs: 8000,
                              })
                              .catch(() => {});
                          },
                          'image/jpeg',
                          0.82,
                        );
                      }
                    } catch {
                      // Cross-origin/tainted canvas or unsupported codec: fail silently, never impact playback
                    }
                  }
                }}
                onPlay={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  userPausedRef.current = false;
                  setPlaying(true);
                  if (v.seeking || v.readyState < 3) {
                    setBuffering(true);
                    armUnstableBufferTimer(v);
                  }
                }}
                onPause={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  if (!v.error) {
                    userPausedRef.current = true;
                  }
                  resetNoVideoTrackState();
                  clearUnstableBuffer();
                  setPlaying(false);
                  const session = playbackSessionRef.current;
                  if (session.sourceToken === activeSourceToken && session.metadataReady) {
                    session.paused = true;
                    if (session.hasPlayed && !v.error && !v.seeking && v.readyState >= 2 && hasVideoDimensions(v) && Number.isFinite(v.currentTime)) {
                      const movieTime = v.currentTime + transcodeOffset;
                      session.position = movieTime;
                      session.ended = v.ended;
                      if (!v.ended && movieTime >= 1) recordConfirmedPosition(activeSourceToken, movieTime);
                    }
                  }
                }}
                onEnded={(e) => {
                  const v = e.currentTarget;
                  if (!isCurrentVideoEvent(v)) return;
                  userPausedRef.current = false;
                  clearUnstableBuffer();
                  clearRequestedTarget();
                  if (!hasVideoDimensions(v)) {
                    if (!v.error) failNoVideoTrackPlayback(v);
                    return;
                  }
                  resetNoVideoTrackState();
                  clearConfirmedPosition();
                  setPlaying(false);
                  const session = playbackSessionRef.current;
                  if (session.sourceToken === activeSourceToken && session.metadataReady && session.hasPlayed) {
                    session.paused = true;
                    session.ended = true;
                    if (isTranscodeMode && knownSourceSeconds > 0) {
                      session.duration = knownSourceSeconds;
                      session.position = knownSourceSeconds;
                    } else if (Number.isFinite(v.duration) && v.duration > 0) {
                      session.duration = v.duration + transcodeOffset;
                      session.position = v.duration + transcodeOffset;
                    } else if (Number.isFinite(v.currentTime)) {
                      session.position = v.currentTime + transcodeOffset;
                    }
                    flushPlaybackSession(session, true);
                  }
                }}
              className={
                aspectMode === 'cover'
                  ? 'w-full h-full object-cover'
                  : aspectMode === '16:9'
                    ? 'w-full aspect-video max-h-full my-auto object-fill'
                    : 'w-full h-full object-contain'
              }
            />
              {/* 影院级自定义 HTML 字幕渲染层（仅 Web 模式，自动避让播控栏） */}
              {!useNativeMpv && activeWebCues.length > 0 && !playError ? (
                <div
                  aria-live="off"
                  className="pointer-events-none select-none absolute inset-x-4 sm:inset-x-10 z-10 flex flex-col items-center gap-1 text-center transition-[bottom] duration-300 ease-out"
                  style={{
                    bottom: chromeVisible
                      ? isNarrowViewport
                        ? '122px'
                        : '104px'
                      : `${Math.max(20, (prefs.subStyle.bottomOffset || 10) + 14)}px`,
                  }}
                >
                  {activeWebCues.map((cue, cIdx) => {
                    const isStrokeOnly = prefs.subStyle.bgOpacity <= 0.05;
                    const primaryFontSize = prefs.subStyle.fontSize || 20;
                    const origFontSize = Math.max(12, Math.round(primaryFontSize * 0.78));
                    return (
                      <div
                        key={`${cue.start}-${cue.end}-${cIdx}`}
                        className={
                          isStrokeOnly
                            ? 'max-w-[min(92vw,860px)] space-y-0.5'
                            : 'max-w-[min(92vw,860px)] px-4 py-1.5 rounded-2xl backdrop-blur-md border border-white/10 shadow-xl space-y-0.5'
                        }
                        style={
                          isStrokeOnly
                            ? undefined
                            : { backgroundColor: `rgba(8, 8, 14, ${prefs.subStyle.bgOpacity})` }
                        }
                      >
                        {cue.lines.map((ln, lIdx) => (
                          <div
                            key={lIdx}
                            className={
                              ln.isOrig
                                ? 'font-normal tracking-wide leading-snug break-words'
                                : 'font-semibold tracking-wide leading-snug break-words'
                            }
                            style={
                              isStrokeOnly
                                ? {
                                    fontSize: `${ln.isOrig ? origFontSize : primaryFontSize}px`,
                                    color: ln.isOrig ? 'rgba(255, 255, 255, 0.84)' : prefs.subStyle.color,
                                    paintOrder: 'stroke fill',
                                    WebkitTextStroke: ln.isOrig
                                      ? '2.2px rgba(0, 0, 0, 0.78)'
                                      : '3px rgba(0, 0, 0, 0.82)',
                                    textShadow: ln.isOrig
                                      ? '0 1px 4px rgba(0, 0, 0, 0.92), 0 3px 12px rgba(0, 0, 0, 0.68)'
                                      : '0 2px 6px rgba(0, 0, 0, 0.95), 0 4px 18px rgba(0, 0, 0, 0.72)',
                                  }
                                : {
                                    fontSize: `${ln.isOrig ? origFontSize : primaryFontSize}px`,
                                    color: ln.isOrig ? 'rgba(255, 255, 255, 0.78)' : prefs.subStyle.color,
                                    textShadow: '0 1px 3px rgba(0, 0, 0, 0.8)',
                                  }
                            }
                          >
                            {ln.text}
                          </div>
                        ))}
                      </div>
                    );
                  })}
                </div>
              ) : null}
              {buffering && !playError ? (
                <div className="pointer-events-none absolute inset-0 z-20 flex flex-col items-center justify-center gap-2 px-4 py-3">
                  <div
                    className={[
                      'max-w-full px-4 py-2.5 bg-black/70 backdrop-blur-md border border-white/15 text-xs text-white/90 inline-flex items-center gap-2.5 shadow-xl',
                      bufferingUnstable ? 'pointer-events-auto flex-wrap justify-center rounded-2xl max-h-full overflow-y-auto overscroll-contain' : 'rounded-full',
                    ].join(' ')}
                    onClick={bufferingUnstable ? (e) => e.stopPropagation() : undefined}
                  >
                    <span className="w-3.5 h-3.5 rounded-full border-2 border-[var(--accent)] border-t-transparent animate-spin shrink-0" />
                    {bufferingUnstable ? (
                      <span className="inline-flex flex-wrap items-center gap-1.5 tabular-nums">
                        <span>{hasFirstFrame ? '播放不稳定' : '尚未出画'}</span>
                        {progressDetailText ? (
                          <>
                            <span className="text-white/40">·</span>
                            <span className="text-white/80">{progressDetailText}</span>
                          </>
                        ) : null}
                        <span className="text-white/40">·</span>
                        <button
                          type="button"
                          onClick={handleRetryPlay}
                          className="text-[var(--ink)] hover:underline font-medium cursor-pointer"
                        >
                          重试
                        </button>
                        {hasOtherVersionOptions ? (
                          <>
                            <span className="text-white/40">/</span>
                            <button
                              type="button"
                              onClick={() => setUnstableOptionsOpen((open) => !open)}
                              className="text-[var(--ink)] hover:underline font-medium cursor-pointer"
                            >
                              {hasSegmentedParts ? '查看其他分段 / 片源' : '查看其他版本'}
                            </button>
                          </>
                        ) : null}
                      </span>
                    ) : (
                      <span className="inline-flex flex-wrap items-center gap-1.5 tabular-nums">
                        <span>正在缓冲影片…</span>
                        {isUnstableEligibleSource && progressDetailText ? (
                          <>
                            <span className="text-white/40">·</span>
                            <span className="text-white/80">{progressDetailText}</span>
                          </>
                        ) : null}
                      </span>
                    )}
                  </div>
                  {bufferingUnstable && unstableOptionsOpen && hasOtherVersionOptions ? (
                    <div
                      className="pointer-events-auto glass-bar edge-light rounded-2xl p-3.5 max-w-md text-center shadow-2xl"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {renderVersionRecoveryOptions()}
                    </div>
                  ) : null}
                </div>
              ) : null}
              {playError ? (
                <div
                  className="absolute inset-0 z-20 flex justify-center overflow-y-auto overscroll-contain px-3 pt-20 pb-28 sm:p-6 bg-black/60 backdrop-blur-sm"
                  onClick={(e) => e.stopPropagation()}
                >
                  <div className="my-auto w-full glass-bar edge-light rounded-3xl p-4 sm:p-5 max-w-md text-center space-y-3">
                    <div className="text-sm font-semibold text-white">{playError}</div>
                    {progressDetailText ? (
                      <div className="text-xs text-[var(--text-dim)] tabular-nums">{progressDetailText}</div>
                    ) : null}
                    {renderVersionRecoveryOptions()}
                    <div className="flex flex-wrap items-center justify-center gap-2">
                      <GlassCapsule size="sm" onClick={handleRetryPlay}>
                        <RotateCcw className="w-3 h-3" /> 重试
                      </GlassCapsule>
                      {canSwitchToTranscode ? (
                        <GlassCapsule
                          size="sm"
                          onClick={() => {
                            const resumeSec = Math.max(
                              0,
                              Math.floor(
                                confirmedPlayedRef.current?.pos || liveCurrentTimeRef.current || validStartSec || 0,
                              ),
                            );
                            setTranscodeOriginSec(resumeSec);
                            setPlayError('');
                            setBuffering(true);
                            setRemuxMode('transcode');
                          }}
                        >
                          兼容模式播放
                        </GlassCapsule>
                      ) : canSwitchToRemux ? (
                        <GlassCapsule size="sm" onClick={() => { setPlayError(''); setRemuxMode('remux'); }}>
                          切换兼容模式播放
                        </GlassCapsule>
                      ) : null}
                      <GlassCapsule
                        size="sm"
                        onClick={() => void launchExternalPlayer(prefs.defaultExternalPlayer, primarySource?.desktop_smb_path || absPlayUrl)}
                      >
                        用 {prefs.defaultExternalPlayer} 打开 <ExternalLink className="w-3 h-3" />
                      </GlassCapsule>
                      <GlassCapsule
                        size="sm"
                        onClick={() => {
                          if (metaId > 0) {
                            navigate(v1Sources.length > 1 ? `/item/${metaId}?tab=files` : `/item/${metaId}`);
                          } else {
                            navigate(-1);
                          }
                        }}
                      >
                        <ArrowLeft className="w-3 h-3" /> {v1Sources.length > 1 ? (hasSegmentedParts ? '返回选分段' : '返回选版本') : '返回详情'}
                      </GlassCapsule>
                    </div>
                  </div>
                </div>
              ) : null}
            </>
          ) : !transport.isDemoMode() ? (
            <div className="flex items-center justify-center text-xs text-white/80 gap-2">
              <span className="w-3.5 h-3.5 rounded-full border-2 border-[var(--accent)] border-t-transparent animate-spin" />
              正在准备播放流…
            </div>
          ) : (
            <div className="relative w-full h-full flex flex-col items-center justify-center p-6 text-center gap-4">
              {detail?.fanart ? (
                <img
                  src={transport.resolveMediaUrl(detail.fanart)}
                  alt=""
                  className="absolute inset-0 w-full h-full object-cover opacity-35 blur-sm"
                />
              ) : null}
              <div className="relative z-10 glass-bar edge-light rounded-3xl p-6 max-w-md space-y-2">
                <div className="text-base font-bold text-white">离线预览播控画布</div>
                <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                  当前处于离线演示模式。连接 AVera 服务后将自动直接播放，并支持进度条缩略图预览、字幕时间微调与外部播放器打开。
                </p>
              </div>
            </div>
          )}

          {/* 中央轻量 HUD 反馈 */}
          {hudText ? (
            <div className="pointer-events-none absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 px-5 py-2.5 rounded-full glass-bar edge-light text-sm font-semibold text-white">
              {hudText}
            </div>
          ) : null}
        </div>

        {/* 底部液态玻璃播控条 */}
        <div
          className={[
            'absolute inset-x-0 bottom-0 z-20 px-2.5 pb-3 pt-5 md:px-5 md:pb-5 md:pt-8 bg-gradient-to-t from-black/95 via-black/70 to-transparent space-y-2 md:space-y-3 transition-opacity duration-300',
            chromeVisible ? 'opacity-100' : 'opacity-0 pointer-events-none',
          ].join(' ')}
        >
          {/* 章节分色进度条 + 雪碧图悬停气泡（支持点击与按下拖拽/触屏滑动） */}
          <div
            className="relative h-6 flex items-center cursor-pointer group touch-none"
            onPointerDown={(e) => {
              if (!totalSec) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              const rect = e.currentTarget.getBoundingClientRect();
              const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
              seekTo(pct * totalSec);
            }}
            onPointerMove={(e) => {
              if (!totalSec) return;
              const rect = e.currentTarget.getBoundingClientRect();
              const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
              const sec = pct * totalSec;
              const ch = chapters.find((c) => sec * 1000 >= c.start_ms && sec * 1000 <= c.end_ms);
              setHoverBar({ pct, sec, chapter: ch });
              if (e.buttons === 1 || e.pointerType === 'touch') {
                seekTo(sec);
              }
            }}
            onPointerLeave={() => setHoverBar(null)}
          >
            {totalSec > 0 && hoverBar ? (
              <div
                className="absolute bottom-7 -translate-x-1/2 rounded-2xl glass-bar edge-light overflow-hidden pointer-events-none shadow-2xl"
                style={{ left: `${Math.min(90, Math.max(10, hoverBar.pct * 100))}%` }}
              >
                {hoverSpriteStyle ? (
                  <div className="w-44 aspect-video bg-black" style={hoverSpriteStyle} />
                ) : null}
                <div className="px-3 py-1.5 text-[11px] whitespace-nowrap">
                  <span className="font-bold text-[var(--ink)] tabular-nums">{formatTime(hoverBar.sec)}</span>
                  {hoverBar.chapter ? (
                    <span className="ml-2 text-white">{hoverBar.chapter.title}</span>
                  ) : null}
                </div>
              </div>
            ) : null}

            <div className="w-full h-1.5 group-hover:h-2.5 transition-all rounded-full bg-white/15 overflow-hidden relative">
              {totalSec > 0 && chapters.map((ch) => {
                const left = (ch.start_ms / 1000 / totalSec) * 100;
                const width = Math.max(1, ((ch.end_ms - ch.start_ms) / 1000 / totalSec) * 100);
                return (
                  <div
                    key={ch.idx}
                    className="absolute inset-y-0"
                    style={{
                      left: `${left}%`,
                      width: `${width}%`,
                      background:
                        ch.kind === 'plot'
                          ? 'rgba(var(--accent-rgb), 0.36)'
                          : 'rgba(242, 193, 78, 0.24)',
                      borderRight: '1px solid rgba(0,0,0,0.65)',
                    }}
                  />
                );
              })}

              {/* 弹幕笔记标记点 */}
              {totalSec > 0 && annotations.map((a) => (
                <div
                  key={a.id}
                  className="absolute top-0 bottom-0 w-1 bg-[var(--gold)] z-10"
                  style={{ left: `${Math.min(99, (a.time_sec / totalSec) * 100)}%` }}
                />
              ))}

              <div
                className="absolute inset-y-0 left-0 rounded-full"
                style={{
                  width: `${Math.min(100, totalSec ? (currentTime / totalSec) * 100 : 0)}%`,
                  background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                }}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 md:gap-3">
            <div className="flex items-center gap-2 md:gap-3 min-w-0">
              <GlassIconButton round onClick={togglePlay} title="播放/暂停 (Space)">
                {playing ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4 fill-current" />}
              </GlassIconButton>

              <GlassIconButton
                round
                onClick={() => {
                  const nextMuted = !muted;
                  setMuted(nextMuted);
                  if (useNativeMpv) void desktopBridge.mpvCommand('mute', nextMuted);
                  else if (videoRef.current) videoRef.current.muted = nextMuted;
                }}
                title="静音 (M)"
              >
                {muted || volume === 0 ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
              </GlassIconButton>

              <span className="text-xs text-white/90 tabular-nums whitespace-nowrap">
                {formatTime(currentTime)} <span className="text-white/45">/ {totalSec > 0 ? formatTime(totalSec) : '—'}</span>
              </span>
            </div>

            <div className="flex flex-wrap lg:flex-nowrap items-center gap-1.5 md:gap-2 max-w-full min-w-0">
              {v1Sources.length > 1 ? (
                <select
                  aria-label={hasSegmentedParts ? '切换播放分段或片源' : '切换片源版本'}
                  value={primarySource?.id ? `f${primarySource.id}` : ''}
                  onChange={(e) => handleSwitchSource(e.target.value)}
                  className="max-w-[min(100%,14rem)] lg:max-w-none min-w-0 truncate px-2.5 py-1 rounded-full bg-white/10 border border-white/15 text-xs text-white cursor-pointer"
                >
                  {sourceOptions.map((opt) => (
                    <option key={opt.reactKey} value={opt.key} disabled={!opt.isAvailable} className={opt.isAvailable ? 'bg-[var(--bg-raised)] text-white' : 'bg-[var(--bg-raised)] text-[var(--text-faint)]'}>
                      {opt.isAvailable ? opt.fullLabel : `${opt.fullLabel}（${opt.unavailableReason || '已离线'}）`}
                    </option>
                  ))}
                </select>
              ) : null}

              {/* 底栏直达「字幕」选择与样式浮层 */}
              <div ref={subMenuRef} className="relative shrink-0">
                <GlassCapsule
                  size="sm"
                  active={subMenuOpen || Boolean(selectedSubId)}
                  aria-expanded={subMenuOpen}
                  onClick={() => setSubMenuOpen((v) => !v)}
                  title="选择字幕与调整字幕样式"
                  className="whitespace-nowrap shrink-0"
                >
                  <Subtitles className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                  <span>
                    {selectedSubId
                      ? `字幕 · ${formatSubShortLabel(activeSub?.label || activeSub?.name)}`
                      : '字幕'}
                  </span>
                </GlassCapsule>
                {subMenuOpen ? (
                  <div
                    data-player-popover=""
                    onClick={(e) => e.stopPropagation()}
                    className="absolute bottom-full right-0 mb-2.5 w-[290px] sm:w-[320px] max-w-[calc(100vw-24px)] max-h-[70vh] overflow-y-auto rounded-2xl bg-[#12101A]/94 backdrop-blur-2xl border border-white/15 shadow-2xl p-3.5 space-y-3 z-40 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-white inline-flex items-center gap-1.5">
                        <Subtitles className="w-3.5 h-3.5 text-[var(--ink)]" /> 字幕与样式
                      </span>
                      <div className="flex items-center gap-2">
                        {metaId > 0 ? (
                          <button
                            type="button"
                            onClick={() => {
                              setSubMenuOpen(false);
                              navigate(`/item/${metaId}`);
                            }}
                            className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                          >
                            在线搜字幕 →
                          </button>
                        ) : null}
                        <button
                          type="button"
                          aria-label="收起字幕浮层"
                          onClick={() => setSubMenuOpen(false)}
                          className="p-0.5 text-white/55 hover:text-white cursor-pointer"
                        >
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    {/* 字幕轨切换 */}
                    <div className="space-y-1">
                      <button
                        type="button"
                        disabled={savingSub}
                        onClick={() => void selectSubtitle()}
                        className={`w-full px-2.5 py-1.5 rounded-xl text-left text-xs cursor-pointer transition-colors ${
                          selectedSubId === ''
                            ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold border border-[rgba(var(--ink-rgb),0.4)]'
                            : 'bg-white/[0.04] text-[var(--text-dim)] hover:bg-white/[0.08]'
                        }`}
                      >
                        关闭字幕
                      </button>
                      {subtitles.map((s) => (
                        <button
                          key={s.id}
                          type="button"
                          disabled={savingSub}
                          onClick={() => void selectSubtitle(s)}
                          className={`w-full px-2.5 py-1.5 rounded-xl text-left text-xs truncate cursor-pointer transition-colors ${
                            selectedSubId === s.id
                              ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold border border-[rgba(var(--ink-rgb),0.4)]'
                              : 'bg-white/[0.04] text-white/85 hover:bg-white/[0.08]'
                          }`}
                        >
                          {s.label || s.name}
                        </button>
                      ))}
                      {subtitles.length === 0 ? (
                        <div className="rounded-xl bg-white/[0.03] border border-white/[0.07] px-2.5 py-2 text-[11px] text-[var(--text-dim)] flex items-center justify-between gap-2">
                          <span>当前影片暂无外挂字幕</span>
                          {metaId > 0 ? (
                            <button
                              type="button"
                              onClick={() => {
                                setSubMenuOpen(false);
                                navigate(`/item/${metaId}`);
                              }}
                              className="text-[var(--ink)] hover:underline shrink-0 cursor-pointer font-medium"
                            >
                              去详情页搜 →
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>

                    {!transport.isDemoMode() && (
                      <SubtitleTranslation
                        key={`pop-${metaId}`}
                        itemId={metaId}
                        selected={selectedSubId}
                        onReady={() => void qc.invalidateQueries({ queryKey: ['subtitles', metaId] })}
                      />
                    )}

                    {/* 样式与时间同步 */}
                    <div className="pt-2.5 border-t border-white/10 space-y-2.5 text-[11px]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[var(--text-dim)]">底色风格</span>
                        <div className="flex items-center gap-1">
                          {[
                            { v: 0, lbl: '影院描边' },
                            { v: 0.45, lbl: '磨砂胶囊' },
                            { v: 0.78, lbl: '深底胶囊' },
                          ].map((bg) => (
                            <button
                              key={bg.lbl}
                              type="button"
                              onClick={() => updatePrefs({ subStyle: { ...prefs.subStyle, bgOpacity: bg.v } })}
                              className={`px-2 py-0.5 rounded-lg cursor-pointer transition-colors ${
                                Math.abs(prefs.subStyle.bgOpacity - bg.v) < 0.05
                                  ? 'bg-[var(--soft)] text-[var(--ink)] font-medium'
                                  : 'bg-white/10 text-white/75 hover:bg-white/15'
                              }`}
                            >
                              {bg.lbl}
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[var(--text-dim)]">字号</span>
                        <div className="flex items-center gap-1">
                          {[
                            { sz: 16, lbl: '小' },
                            { sz: 20, lbl: '标准' },
                            { sz: 24, lbl: '大' },
                            { sz: 28, lbl: '特大' },
                          ].map((opt) => (
                            <button
                              key={opt.sz}
                              type="button"
                              onClick={() => {
                                updatePrefs({ subStyle: { ...prefs.subStyle, fontSize: opt.sz } });
                                if (useNativeMpv) void desktopBridge.mpvCommand('sub_scale', Number((opt.sz / 20).toFixed(2)));
                              }}
                              className={`px-2 py-0.5 rounded-lg cursor-pointer transition-colors ${
                                prefs.subStyle.fontSize === opt.sz
                                  ? 'bg-[var(--soft)] text-[var(--ink)] font-medium'
                                  : 'bg-white/10 text-white/75 hover:bg-white/15'
                              }`}
                            >
                              {opt.lbl}
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[var(--text-dim)]">字色</span>
                        <div className="flex items-center gap-2">
                          {[
                            { c: '#FFFFFF', lbl: '纯白' },
                            { c: '#F6CD84', lbl: '暖金' },
                            { c: '#78E2D7', lbl: '青碧' },
                            { c: '#FF9EBF', lbl: '樱粉' },
                          ].map((opt) => (
                            <button
                              key={opt.c}
                              type="button"
                              title={opt.lbl}
                              onClick={() => updatePrefs({ subStyle: { ...prefs.subStyle, color: opt.c } })}
                              className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded-lg cursor-pointer transition-colors ${
                                prefs.subStyle.color === opt.c
                                  ? 'bg-[var(--soft)] text-[var(--ink)]'
                                  : 'bg-white/[0.06] text-white/70 hover:bg-white/10'
                              }`}
                            >
                              <span
                                className="w-2.5 h-2.5 rounded-full border border-white/30 shrink-0"
                                style={{ backgroundColor: opt.c }}
                              />
                              <span>{opt.lbl}</span>
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[var(--text-dim)]">时间偏移</span>
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => setSubOffset((o) => Number((o - 0.5).toFixed(1)))}
                            className="px-2 py-0.5 rounded-lg bg-white/10 hover:bg-white/20 cursor-pointer"
                          >
                            -0.5s
                          </button>
                          <button
                            type="button"
                            title="点击归零"
                            onClick={() => setSubOffset(0)}
                            className="w-12 text-center text-[var(--ink)] tabular-nums hover:underline cursor-pointer"
                          >
                            {subOffset === 0 ? '归零' : subOffset > 0 ? `+${subOffset}s` : `${subOffset}s`}
                          </button>
                          <button
                            type="button"
                            onClick={() => setSubOffset((o) => Number((o + 0.5).toFixed(1)))}
                            className="px-2 py-0.5 rounded-lg bg-white/10 hover:bg-white/20 cursor-pointer"
                          >
                            +0.5s
                          </button>
                        </div>
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>

              <GlassCapsule
                size="sm"
                onClick={() => {
                  const modes: Array<'contain' | 'cover' | '16:9'> = ['contain', 'cover', '16:9'];
                  const next = modes[(modes.indexOf(aspectMode) + 1) % modes.length];
                  setAspectMode(next);
                  flashHud(next === 'contain' ? '画面：适应' : next === 'cover' ? '画面：铺满' : '画面：16:9');
                }}
                title="切换画面比例"
                className="whitespace-nowrap shrink-0"
              >
                {aspectMode === 'contain' ? '适应' : aspectMode === 'cover' ? '铺满' : '16:9'}
              </GlassCapsule>

              <GlassCapsule
                size="sm"
                onClick={() => {
                  const next = RATES[(RATES.indexOf(rate) + 1) % RATES.length];
                  setRate(next);
                  if (useNativeMpv) void desktopBridge.mpvCommand('speed', next);
                  if (videoRef.current) videoRef.current.playbackRate = next;
                  flashHud(`${next}x 倍速`);
                }}
                className="whitespace-nowrap shrink-0"
              >
                {rate}x
              </GlassCapsule>

              <span className="hidden sm:inline-flex shrink-0">
                <GlassCapsule
                  size="sm"
                  onClick={() => void handleSnap()}
                  title="截当前高清帧加入亮点 (S)"
                  className="whitespace-nowrap shrink-0"
                >
                  <Camera className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" /> 截帧 (S)
                </GlassCapsule>
              </span>

              {canonicalKey ? (
                <SatisfactionButton
                  canonicalKey={canonicalKey}
                  size="sm"
                  positionSec={currentTime}
                  durationSec={totalSec}
                  showUndo={false}
                />
              ) : null}

              <div className="hidden sm:block lg:relative shrink-0">
                <GlassCapsule
                  size="sm"
                  active={clipPanelOpen}
                  onClick={toggleClipPanel}
                  title="收藏私人回看片段，或截取 GIF、动态封面、演员动态肖像与高光片段"
                  className="whitespace-nowrap shrink-0"
                >
                  <Film className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" /> 存片段 / 动图
                </GlassCapsule>
              </div>

              {caps.supportsPip ? (
                <GlassIconButton round onClick={() => void togglePip()} title="系统画中画" className="shrink-0">
                  <PictureInPicture2 className="w-4 h-4" />
                </GlassIconButton>
              ) : null}

              <GlassIconButton round onClick={() => void toggleFullscreen()} title="全屏 (F)" className="shrink-0">
                <Maximize className="w-4 h-4" />
              </GlassIconButton>
            </div>
          </div>
        </div>
      </div>

      {/* 右侧抽屉：外挂字幕 & AI 章节 & 笔记 | 伴读小说（阻止滚轮冒泡以免误调音量） */}
      {effectiveDrawerOpen ? (
        <>
          <div
            className="absolute inset-0 z-[25] bg-black/45 lg:hidden"
            onClick={() => setDrawerOpen(false)}
            aria-hidden="true"
          />
          <aside
            onWheel={(e) => e.stopPropagation()}
            className={[
              'absolute inset-y-0 right-0 flex shrink-0 flex-col bg-[#111016]/95 border-l border-[var(--stroke)] p-3 gap-3 overflow-hidden shadow-2xl z-30 lg:static lg:inset-auto lg:shadow-none md:p-4 md:gap-3.5',
              drawerTab === 'story'
                ? 'w-[min(22rem,calc(100vw-2.5rem))] sm:w-[21rem] md:w-[24rem] lg:w-[27rem]'
                : 'w-[min(17.5rem,calc(100vw-4.5rem))] sm:w-[17rem] md:w-80 lg:overflow-y-auto',
            ].join(' ')}
          >
          {/* 顶部模式切换：字幕与章节 / 伴读小说 */}
          <div className="flex items-center gap-1.5 pb-2 border-b border-[var(--stroke)] shrink-0">
            <div className="flex flex-1 p-0.5 rounded-xl bg-white/[0.05] border border-white/[0.08]">
              <button
                type="button"
                onClick={() => setDrawerTab('controls')}
                className={[
                  'flex-1 px-2 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer whitespace-nowrap',
                  drawerTab === 'controls' ? 'bg-[var(--soft)] text-[var(--ink)]' : 'text-white/65 hover:text-white',
                ].join(' ')}
              >
                字幕与章节
              </button>
              <button
                type="button"
                onClick={() => setDrawerTab('story')}
                className={[
                  'flex-1 px-2 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer whitespace-nowrap inline-flex items-center justify-center gap-1',
                  drawerTab === 'story' ? 'bg-[var(--soft)] text-[var(--ink)]' : 'text-white/65 hover:text-white',
                ].join(' ')}
              >
                <BookOpen className="w-3.5 h-3.5 shrink-0" /> 伴读小说
              </button>
            </div>
            <button
              type="button"
              onClick={() => setDrawerOpen(false)}
              title="收起侧栏"
              aria-label="收起侧栏"
              className="p-1.5 rounded-xl bg-white/[0.08] hover:bg-white/15 border border-[var(--stroke)] text-white/85 shrink-0 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          {drawerTab === 'story' ? (
            <PlayerStoryPane
              metaId={metaId}
              currentTimeSec={currentTime}
              onSeek={(sec) => jumpFromDrawer(sec)}
              onOpenFullStory={() => navigate(`/story/${metaId}`)}
              onClose={() => setDrawerOpen(false)}
            />
          ) : (
            <>
          <div className="flex flex-col gap-2 pb-2 border-b border-[var(--stroke)] shrink-0 min-w-0 lg:hidden">
            <div className="flex items-center justify-between gap-2 min-w-0">
              <span className="min-w-0 flex-1 text-xs font-semibold text-white/90 truncate">快捷操作</span>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => void handleSnap()}
                  title="截取当前画面"
                  aria-label="截取当前画面"
                  className="inline-flex items-center justify-center gap-1 min-h-9 px-2.5 py-1.5 rounded-full bg-[var(--soft)] hover:bg-white/15 border border-[var(--stroke-hi)] text-xs font-medium text-white/95 whitespace-nowrap shrink-0 touch-manipulation cursor-pointer"
                >
                  <Camera className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" /> 截帧
                </button>
              </div>
            </div>
            <button
              type="button"
              aria-expanded={clipPanelOpen}
              onClick={toggleClipPanel}
              title="直接打开收藏片段与动图面板"
              className={[
                'w-full inline-flex items-center justify-between gap-2 min-h-9 px-3 py-1.5 rounded-xl border text-xs font-medium whitespace-nowrap touch-manipulation cursor-pointer transition-colors',
                clipPanelOpen
                  ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)]'
                  : 'bg-white/[0.06] hover:bg-white/10 border-[var(--stroke)] text-white/95',
              ].join(' ')}
            >
              <span className="inline-flex items-center gap-1.5 min-w-0">
                <Bookmark className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                <span className="truncate">存片段 / 动图</span>
              </span>
              <span className="text-[11px] text-[var(--text-dim)] tabular-nums shrink-0">{formatTime(currentTime)}</span>
            </button>
          </div>
          <div className="flex flex-col gap-4 flex-1 min-h-0 overflow-y-auto lg:contents">
          {/* 1. 字幕轨 + 偏移 + 样式 */}
          <div className="space-y-2.5">
            <div className="text-xs font-bold text-[var(--ink)] flex items-center gap-1.5">
              <Subtitles className="w-4 h-4" /> 外挂字幕
            </div>
            <div className="space-y-1">
              <button
                type="button"
                disabled={savingSub}
                onClick={() => void selectSubtitle()}
                className={`w-full px-3 py-1.5 rounded-xl text-left text-xs cursor-pointer ${
                  selectedSubId === '' ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-white/[0.04] text-[var(--text-dim)]'
                }`}
              >
                关闭字幕
              </button>
              {subtitles.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  disabled={savingSub}
                  onClick={() => void selectSubtitle(s)}
                  className={`w-full px-3 py-1.5 rounded-xl text-left text-xs truncate cursor-pointer ${
                    selectedSubId === s.id
                      ? 'bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)]'
                      : 'bg-white/[0.04] text-white/85 hover:bg-white/[0.08]'
                  }`}
                >
                  {s.label || s.name}
                </button>
              ))}
            </div>

            {!transport.isDemoMode() && <SubtitleTranslation key={metaId} itemId={metaId} selected={selectedSubId}
              onReady={() => void qc.invalidateQueries({ queryKey: ['subtitles', metaId] })} />}

            {/* 时间偏移 & 字幕全套样式 & 快进步长（与鸿蒙 SubStyle / PlayerSettings 对齐） */}
            <div className="p-2.5 rounded-xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5 text-[11px]">
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-dim)]">时间偏移</span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setSubOffset((o) => Number((o - 0.5).toFixed(1)))}
                    className="px-1.5 py-0.5 rounded bg-white/10 hover:bg-white/20 cursor-pointer"
                  >
                    -0.5s
                  </button>
                  <button
                    type="button"
                    title="点击归零"
                    onClick={() => setSubOffset(0)}
                    className="w-11 text-center text-[var(--ink)] tabular-nums hover:underline cursor-pointer"
                  >
                    {subOffset > 0 ? `+${subOffset}s` : `${subOffset}s`}
                  </button>
                  <button
                    type="button"
                    onClick={() => setSubOffset((o) => Number((o + 0.5).toFixed(1)))}
                    className="px-1.5 py-0.5 rounded bg-white/10 hover:bg-white/20 cursor-pointer"
                  >
                    +0.5s
                  </button>
                </div>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-dim)]">字幕字号</span>
                <div className="flex items-center gap-1">
                  {[16, 20, 24, 28].map((sz) => (
                    <button
                      key={sz}
                      type="button"
                      onClick={() => {
                        updatePrefs({ subStyle: { ...prefs.subStyle, fontSize: sz } });
                        if (useNativeMpv) void desktopBridge.mpvCommand('sub_scale', Number((sz / 20).toFixed(2)));
                      }}
                      className={`px-1.5 py-0.5 rounded cursor-pointer ${
                        prefs.subStyle.fontSize === sz ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-white/10 text-white/70'
                      }`}
                    >
                      {sz}
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-dim)]">字幕字色</span>
                <div className="flex items-center gap-1.5">
                  {[
                    { c: '#FFFFFF', lbl: '纯白' },
                    { c: '#F6CD84', lbl: '暖金' },
                    { c: '#78E2D7', lbl: '青碧' },
                    { c: '#FF9EBF', lbl: '樱粉' },
                  ].map((opt) => (
                    <button
                      key={opt.c}
                      type="button"
                      title={opt.lbl}
                      onClick={() => updatePrefs({ subStyle: { ...prefs.subStyle, color: opt.c } })}
                      className={`w-4 h-4 rounded-full border cursor-pointer ${
                        prefs.subStyle.color === opt.c ? 'border-white scale-110 ring-2 ring-[var(--ink)]' : 'border-white/30'
                      }`}
                      style={{ backgroundColor: opt.c }}
                    />
                  ))}
                </div>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-dim)]">底色风格</span>
                <div className="flex items-center gap-1">
                  {[
                    { v: 0, lbl: '影院描边' },
                    { v: 0.45, lbl: '磨砂胶囊' },
                    { v: 0.78, lbl: '深底胶囊' },
                  ].map((bg) => (
                    <button
                      key={bg.lbl}
                      type="button"
                      onClick={() => updatePrefs({ subStyle: { ...prefs.subStyle, bgOpacity: bg.v } })}
                      className={`px-1.5 py-0.5 rounded cursor-pointer ${
                        Math.abs(prefs.subStyle.bgOpacity - bg.v) < 0.05 ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-white/10 text-white/70'
                      }`}
                    >
                      {bg.lbl}
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex items-center justify-between pt-1.5 border-t border-white/10">
                <span className="text-[var(--text-dim)]">左右键步长</span>
                <div className="flex items-center gap-1">
                  {[5, 10, 15, 30].map((sec) => (
                    <button
                      key={sec}
                      type="button"
                      onClick={() => {
                        updatePrefs({ seekStep: sec });
                        flashHud(`快进步长 ${sec}s`);
                      }}
                      className={`px-1.5 py-0.5 rounded cursor-pointer tabular-nums ${
                        seekStep === sec ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-white/10 text-white/70'
                      }`}
                    >
                      {sec}s
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>

          {/* 2. AI 章节 */}
          {chapters.length > 0 || expCap.plot_split ? (
            <div className="space-y-2 pt-3 border-t border-[var(--stroke)]">
              <div className="text-xs font-bold text-[var(--ink)] flex items-center gap-1.5">
                <Sparkles className="w-4 h-4" /> AI 剧情章节（{chapters.length} 幕）
              </div>
              <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
                {chapters.map((ch) => {
                  const isCur = activeChapter?.idx === ch.idx;
                  const chapterKey = `chapter:${ch.idx}`;
                  const chapterRangeValid =
                    typeof ch.start_ms === 'number' &&
                    typeof ch.end_ms === 'number' &&
                    Number.isInteger(ch.start_ms) &&
                    Number.isInteger(ch.end_ms) &&
                    ch.start_ms >= 0 &&
                    ch.start_ms < ch.end_ms;
                  const canSaveChapter = Boolean(
                    bookmarkEnabled &&
                    bookmarkSourceId !== null &&
                    chapterRangeValid &&
                    !bookmarkSaving &&
                    !bookmarkBusyKey,
                  );
                  const chapterDisabledHint = !bookmarkEnabled
                    ? '当前账号或隐私设置暂不支持收藏'
                    : bookmarkSourceId === null
                      ? hasSegmentedParts
                        ? '等待当前播放分段就绪后可收藏'
                        : '等待当前播放版本就绪后可收藏'
                      : !chapterRangeValid
                        ? '本章起止时间无效'
                        : `收藏本章回看区间（${formatMs(ch.start_ms)} - ${formatMs(ch.end_ms)}）`;
                  return (
                    <div
                      key={ch.idx}
                      className={[
                        'w-full rounded-xl transition-colors border flex items-center gap-1.5',
                        isCur
                          ? 'bg-[rgba(var(--accent-rgb),0.2)] border-[rgba(var(--ink-rgb),0.55)]'
                          : 'bg-white/[0.04] border-transparent hover:bg-white/[0.08]',
                      ].join(' ')}
                    >
                      <button
                        type="button"
                        onClick={() => jumpFromDrawer(ch.start_ms / 1000, ch.title || formatMs(ch.start_ms))}
                        className="min-w-0 flex-1 p-2.5 text-left cursor-pointer space-y-1 touch-manipulation"
                      >
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <span className={ch.kind === 'plot' ? 'text-[var(--ink)] font-semibold' : 'text-[var(--gold)]'}>
                            {ch.kind === 'plot' ? '剧情' : '高潮'}
                          </span>
                          <span className="text-[var(--text-dim)] tabular-nums">{formatMs(ch.start_ms)}</span>
                        </div>
                        <div className="text-xs font-medium text-white line-clamp-1">{ch.title}</div>
                      </button>
                      <button
                        type="button"
                        disabled={!canSaveChapter}
                        onClick={() => {
                          if (!chapterRangeValid) return;
                          void handleSaveBookmark('chapter', ch.start_ms, ch.end_ms, chapterKey);
                        }}
                        title={chapterDisabledHint}
                        aria-label={`收藏本章 ${ch.title}`}
                        className="mr-2 px-2 py-1.5 min-h-8 rounded-lg bg-white/10 hover:bg-white/20 border border-[var(--stroke)] text-[11px] font-medium text-white/90 inline-flex items-center gap-1 shrink-0 whitespace-nowrap cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed touch-manipulation"
                      >
                        <Bookmark className="w-3 h-3 text-[var(--ink)] shrink-0" />
                        {bookmarkBusyKey === chapterKey ? '保存中…' : '收藏本章'}
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : null}

          {/* 3. 时间点弹幕笔记（严格绑定当前片源版本；历史未分版本独立隔离展示） */}
          <div className="space-y-2 pt-3 border-t border-[var(--stroke)]">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs font-bold text-[var(--ink)] flex items-center gap-1.5">
                <MessageSquarePlus className="w-4 h-4" /> 在 {formatTime(currentTime)} 记一笔
              </div>
              {activeVersionLabel ? (
                <span
                  title={activeVersionLabel}
                  className="px-2 py-0.5 rounded-full bg-white/[0.08] border border-white/15 text-[10px] text-white/80 truncate max-w-[130px]"
                >
                  {activeVersionLabel}
                </span>
              ) : null}
            </div>
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                const cleanText = noteInput.trim();
                if (!cleanText || noteSubmitting) return;
                // Snapshot version & timestamp at submit initiation so mid-flight version switches NEVER cross-write!
                const submitVersionKey = activeVersionKey;
                const submitTime = currentTime;
                setNoteSubmitting(true);
                try {
                  await createAnnotation(metaId, submitTime, cleanText, submitVersionKey);
                  setNoteInput('');
                  pushToast(`已记录时间点笔记 (${formatTime(submitTime)})`, 'accent');
                  await Promise.all([
                    qc.invalidateQueries({ queryKey: ['annotations', metaId, submitVersionKey] }),
                    qc.invalidateQueries({ queryKey: ['annotations', metaId] }),
                    qc.invalidateQueries({ queryKey: ['mine-annotations'] }),
                  ]);
                  if (activeVersionKeyRef.current === submitVersionKey) {
                    await refetchAnns();
                  }
                } catch (err) {
                  pushToast(err instanceof Error ? err.message : '记录笔记失败', 'danger');
                } finally {
                  setNoteSubmitting(false);
                }
              }}
              className="flex gap-1.5"
            >
              <input
                value={noteInput}
                onChange={(e) => setNoteInput(e.target.value)}
                placeholder="记下当前时间点高光…"
                className="flex-1 px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-xs text-white focus:outline-none focus:border-[var(--ink)]"
              />
              <button
                type="submit"
                disabled={noteSubmitting}
                className="px-2.5 py-1.5 rounded-lg cta-gem text-xs cursor-pointer disabled:opacity-50"
              >
                {noteSubmitting ? '…' : '记录'}
              </button>
            </form>
            <div className="space-y-1">
              {annotations.map((a) => (
                <div
                  key={a.id}
                  className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.09] text-xs flex items-center justify-between gap-2"
                >
                  <button
                    type="button"
                    onClick={() => jumpFromDrawer(a.time_sec)}
                    className="min-w-0 flex-1 flex items-center gap-2 text-left cursor-pointer touch-manipulation"
                  >
                    <span className="text-[var(--gold)] tabular-nums shrink-0">{formatTime(a.time_sec)}</span>
                    <span className="text-white/90 truncate">{a.text}</span>
                  </button>
                  <button
                    type="button"
                    disabled={deletingAnnId === a.id}
                    aria-label="删除笔记"
                    title="删除这条笔记"
                    onClick={() => void handleDeleteAnnotation(a.id)}
                    className="p-1 rounded text-white/45 hover:text-[var(--danger)] hover:bg-white/10 shrink-0 cursor-pointer disabled:opacity-40 touch-manipulation"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              ))}
            </div>
            {unassignedAnnotations.length > 0 ? (
              <div className="pt-2 border-t border-white/[0.06] space-y-1.5">
                <button
                  type="button"
                  onClick={() => setUnassignedOpen((v) => !v)}
                  className="w-full flex items-center justify-between text-[11px] text-amber-200/90 hover:text-amber-200 cursor-pointer"
                >
                  <span>历史未分版本记录 ({unassignedAnnotations.length})</span>
                  <span>{unassignedOpen ? '收起' : '展开'}</span>
                </button>
                {unassignedOpen ? (
                  <div className="space-y-1">
                    {unassignedAnnotations.map((ua) => (
                      <div
                        key={ua.id}
                        className="px-2.5 py-1.5 rounded-lg bg-amber-500/[0.08] border border-amber-400/20 text-xs flex items-center justify-between gap-2"
                      >
                        <button
                          type="button"
                          onClick={() => jumpFromDrawer(ua.time_sec)}
                          className="min-w-0 flex-1 flex items-center gap-2 text-left cursor-pointer touch-manipulation"
                        >
                          <span className="text-amber-300 tabular-nums shrink-0">{formatTime(ua.time_sec)}</span>
                          <span className="text-white/85 truncate">{ua.text}</span>
                        </button>
                        <div className="flex items-center gap-1 shrink-0">
                          {activeVersionKey ? (
                            <button
                              type="button"
                              title={
                                primarySourceMeta?.isPart
                                  ? `显式归入当前正在播放的 ${primarySourceMeta.baseTitle}`
                                  : '显式归入当前正在播放的版本'
                              }
                              onClick={async () => {
                                try {
                                  await assignAnnotationVersion(metaId, ua.id, activeVersionKey);
                                  pushToast(
                                    primarySourceMeta?.isPart
                                      ? `已归入 ${primarySourceMeta.baseTitle}`
                                      : '已归入当前版本',
                                    'accent',
                                  );
                                  await Promise.all([
                                    qc.invalidateQueries({ queryKey: ['annotations', metaId] }),
                                    qc.invalidateQueries({ queryKey: ['mine-annotations'] }),
                                  ]);
                                  await refetchAnns();
                                } catch (err) {
                                  pushToast(err instanceof Error ? err.message : '归属失败', 'danger');
                                }
                              }}
                              className="px-1.5 py-0.5 rounded bg-white/10 hover:bg-white/20 text-[10px] text-amber-100 shrink-0 cursor-pointer"
                            >
                              {primarySourceMeta?.isPart ? '归入当前段' : '归入当前版'}
                            </button>
                          ) : null}
                          <button
                            type="button"
                            disabled={deletingAnnId === ua.id}
                            aria-label="删除笔记"
                            title="删除这条笔记"
                            onClick={() => void handleDeleteAnnotation(ua.id)}
                            className="p-1 rounded text-amber-200/60 hover:text-[var(--danger)] hover:bg-white/10 shrink-0 cursor-pointer disabled:opacity-40 touch-manipulation"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
          </div>
            </>
          )}
        </aside>
        </>
      ) : null}

      {clipPanelOpen ? (
        <div
          className="fixed inset-0 z-40 flex items-end justify-center p-3 bg-black/50 md:bg-transparent md:pointer-events-none md:block"
          onClick={() => setClipPanelOpen(false)}
        >
          <div
            role="dialog"
            aria-label="存片段 / 动图"
            onClick={(e) => e.stopPropagation()}
            onWheel={(e) => e.stopPropagation()}
            className={[
              'pointer-events-auto w-full max-w-[22rem] max-h-[calc(100dvh-2.5rem)] flex flex-col rounded-2xl bg-[#141219]/95 backdrop-blur-xl border border-[var(--stroke-hi)] shadow-2xl text-xs overflow-hidden',
              'md:fixed md:bottom-20 md:w-80 md:max-w-none md:max-h-[calc(100vh-6.5rem)]',
              effectiveDrawerOpen
                ? drawerTab === 'story'
                  ? 'md:right-5 lg:right-[28.25rem]'
                  : 'md:right-5 lg:right-[21.25rem]'
                : 'md:right-5',
            ].join(' ')}
          >
            <div className="shrink-0 px-3.5 py-2.5 md:px-4 md:py-3 border-b border-[var(--stroke)] flex items-center justify-between gap-2">
              <div className="font-semibold text-white flex items-center gap-1.5 min-w-0">
                <Bookmark className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                <span className="truncate">存片段 / 动图</span>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                  当前 {formatTime(currentTime)}
                </span>
                <button
                  type="button"
                  aria-label="关闭存片段与动图面板"
                  onClick={() => setClipPanelOpen(false)}
                  className="p-1 rounded-lg text-white/60 hover:text-white hover:bg-white/10 cursor-pointer touch-manipulation"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain p-3.5 md:p-4 space-y-3">
              {/* 主操作区：私人回看片段收藏 */}
              <div className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span
                    title={bookmarkVersionLabel}
                    className="px-2 py-0.5 rounded-full bg-white/[0.08] border border-white/15 text-[10px] text-white/85 truncate max-w-[11rem]"
                  >
                    {bookmarkVersionLabel}
                  </span>
                  {knownDurationSec > 0 ? (
                    <span className="text-[11px] text-[var(--text-dim)] tabular-nums shrink-0">
                      总长 {formatTime(knownDurationSec)}
                    </span>
                  ) : null}
                </div>

                <div className="p-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] space-y-2">
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="text-[var(--text-dim)]">私人回看区间</span>
                    <span className="font-semibold text-white tabular-nums">
                      {parsedClipStartSec !== null && parsedBookmarkEndSec !== null
                        ? `${formatTime(parsedClipStartSec)} — ${formatTime(parsedBookmarkEndSec)}`
                        : '待确认'}
                      {segmentSpanSec > 0 ? (
                        <span className="ml-1 text-[var(--ink)] font-normal">· {formatSpanLabel(segmentSpanSec)}</span>
                      ) : null}
                    </span>
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <label htmlFor="player-bookmark-start" className="text-[11px] text-[var(--text-dim)] shrink-0">
                      起点
                    </label>
                    <div className="flex items-center gap-2 min-w-0">
                      <input
                        id="player-bookmark-start"
                        type="text"
                        inputMode="numeric"
                        value={clipStartText}
                        onChange={(e) => {
                          const val = e.target.value;
                          setClipStartText(val);
                          const parsed = parseTimeInputToSec(val);
                          if (parsed !== null) setClipStartSec(parsed);
                        }}
                        onBlur={() => {
                          const parsed = parseTimeInputToSec(clipStartText);
                          if (parsed !== null) setClipStartText(formatTime(parsed));
                        }}
                        placeholder="00:00"
                        className="w-24 px-2 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-xs text-white tabular-nums focus:outline-none focus:border-[var(--ink)]"
                      />
                      <button
                        type="button"
                        onClick={syncClipStartToCurrent}
                        title="将当前播放秒设为起点"
                        aria-label="起点同步当前秒"
                        className="text-[11px] text-[var(--ink)] hover:underline whitespace-nowrap cursor-pointer touch-manipulation"
                      >
                        同步当前秒
                      </button>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <label htmlFor="player-bookmark-end" className="text-[11px] text-[var(--text-dim)] shrink-0">
                      终点
                    </label>
                    <div className="flex items-center gap-2 min-w-0">
                      <input
                        id="player-bookmark-end"
                        type="text"
                        inputMode="numeric"
                        value={bookmarkEndText}
                        onChange={(e) => {
                          const val = e.target.value;
                          setBookmarkEndText(val);
                          const parsed = parseTimeInputToSec(val);
                          if (parsed !== null) setBookmarkEndSec(parsed);
                        }}
                        onBlur={() => {
                          const parsed = parseTimeInputToSec(bookmarkEndText);
                          if (parsed !== null) setBookmarkEndText(formatTime(parsed));
                        }}
                        placeholder="00:15"
                        className="w-24 px-2 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-xs text-white tabular-nums focus:outline-none focus:border-[var(--ink)]"
                      />
                      <button
                        type="button"
                        onClick={syncBookmarkEndToCurrent}
                        title="将当前播放秒设为终点"
                        aria-label="终点同步当前秒"
                        className="text-[11px] text-[var(--ink)] hover:underline whitespace-nowrap cursor-pointer touch-manipulation"
                      >
                        同步当前秒
                      </button>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-1.5 pt-0.5">
                    <span className="text-[11px] text-[var(--text-dim)] shrink-0">片段时长</span>
                    <div className="flex flex-wrap items-center justify-end gap-1">
                      {[
                        { sec: 15, label: '15秒' },
                        { sec: 30, label: '30秒' },
                        { sec: 60, label: '1分' },
                        { sec: 180, label: '3分' },
                      ].map((preset) => (
                        <button
                          key={preset.sec}
                          type="button"
                          disabled={!validClipStart}
                          aria-pressed={segmentSpanSec === preset.sec}
                          onClick={() => applySegmentPresetSec(preset.sec)}
                          className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 aria-pressed:bg-[var(--ink)] aria-pressed:text-[var(--bg-root)] disabled:opacity-45 text-[11px] text-white/90 tabular-nums cursor-pointer touch-manipulation"
                        >
                          {preset.label}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                {!bookmarkEnabled ? (
                  <p className="text-[11px] text-[var(--gold)]">当前账号或隐私设置暂不可收藏回看片段</p>
                ) : bookmarkSourceId === null ? (
                  <p className="text-[11px] text-[var(--gold)]">
                    {hasSegmentedParts ? '等待当前播放分段加载就绪后可收藏' : '等待当前播放版本加载就绪后可收藏'}
                  </p>
                ) : segmentValidationError ? (
                  <p className="text-[11px] text-[var(--gold)]">{segmentValidationError}</p>
                ) : (
                  <p className="text-[11px] text-[var(--text-faint)]">
                    {bookmarkSourceMeta?.isPart
                      ? `只记下位置，回看时打开 ${bookmarkSourceMeta.baseTitle}`
                      : '只记下位置，回看时打开原版'}
                  </p>
                )}

                <button
                  type="button"
                  disabled={!canSaveSegment}
                  onClick={() => {
                    if (segmentStartMs === null || segmentEndMs === null) return;
                    void handleSaveBookmark('segment', segmentStartMs, segmentEndMs, 'segment');
                  }}
                  className="w-full min-h-9 px-3 py-2 rounded-xl cta-gem text-xs font-semibold text-white inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed touch-manipulation"
                >
                  <Bookmark className="w-3.5 h-3.5 shrink-0" />
                  {bookmarkBusyKey === 'segment' ? '保存中…' : '收藏片段'}
                </button>
              </div>

              {!useNativeMpv && primarySourceId > 0 && detail?.id === metaId &&
                canonicalKey && !detail.poster_is_custom && (detail.content_type === 'cn_selfie' || isCloudSource) &&
                (authUser?.role === 'admin' || authUser?.can_edit_meta) && !transport.isDemoMode() && (
                <FrameAsCover
                  key={JSON.stringify([copyScope, activeSourceToken])}
                  readFrame={() => {
                    const video = videoRef.current;
                    return video && isCurrentVideoEvent(video) && hasVideoDimensions(video) ? video : null;
                  }}
                  save={async (dataUrl) => {
                    const current = captureSession();
                    if (!current() || activeSourceTokenRef.current !== activeSourceToken) return;
                    await uploadCustomCover(canonicalKey, dataUrl, true);
                    if (!current()) return;
                    for (const key of ['item', 'item-v1', 'browse', 'v1-creator-detail', 'v1-creators-wall', 'home']) {
                      void qc.invalidateQueries({ queryKey: [key] });
                    }
                    pushToast('已用这一帧作封面，可在影片详情清除。', 'accent');
                  }}
                />
              )}

              {/* 次操作区：原有动图 / 动态封面 / 肖像 / 高光墙 */}
              <div className="pt-3 border-t border-[var(--stroke)] space-y-2.5">
                <div className="space-y-0.5">
                  <div className="font-semibold text-white flex items-center gap-1.5">
                    <Film className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                    <span>截取动图{validClipStart ? ` · ${formatTime(clipStartSec)} 起 ${clipDurSec} 秒` : ''}</span>
                  </div>
                  <p className="text-[11px] text-[var(--text-faint)]">
                    {validClipStart ? '动图与封面沿用上方起点，时长单独设置' : '请先在上方填入有效的起点'}
                  </p>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <span className="text-[var(--text-dim)]">动图时长</span>
                  <div className="flex items-center gap-1.5">
                    {([3, 5] as const).map((sec) => (
                      <GlassCapsule key={sec} size="sm" active={clipDurSec === sec} onClick={() => setClipDurSec(sec)}>
                        {sec} 秒
                      </GlassCapsule>
                    ))}
                  </div>
                </div>

                {Array.isArray(detail?.actor_details) && detail.actor_details.length > 1 ? (
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[var(--text-dim)] shrink-0">目标演员</span>
                    <select
                      value={clipActorId}
                      onChange={(e) => setClipActorId(Number(e.target.value) || 0)}
                      className="flex-1 min-w-0 px-2 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white text-[11px]"
                    >
                      <option value={0} className="bg-[#161215]">默认主演（自动识别）</option>
                      {detail.actor_details.map((a) => (
                        <option key={a.id} value={a.id} className="bg-[#161215]">{a.name}</option>
                      ))}
                    </select>
                  </div>
                ) : null}

                <div className="grid grid-cols-2 gap-2">
                  <GlassCapsule
                    size="sm"
                    disabled={Boolean(clipBusy) || !validClipStart}
                    onClick={async () => {
                      setClipBusy('gif');
                      try {
                        const res = await exportClipGif(metaId, {
                          start_sec: clipStartSec,
                          duration_sec: clipDurSec,
                          height: 720,
                          source_id: primarySource?.id || 0,
                        });
                        const previewUrl = transport.resolveMediaUrl(res.url);
                        const downloadUrl = transport.resolveMediaUrl(res.download_url);
                        setExportedGif({
                          url: previewUrl,
                          downloadUrl,
                          filename: res.filename,
                          sizeKb: Math.round((res.size_bytes || 0) / 1024),
                        });
                        const a = document.createElement('a');
                        a.href = downloadUrl;
                        a.download = res.filename;
                        document.body.appendChild(a);
                        a.click();
                        a.remove();
                        pushToast(`已导出 ${clipDurSec}s 高清 GIF (${Math.round((res.size_bytes || 0) / 1024)} KB)`, 'accent');
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '导出 GIF 失败', 'danger');
                      } finally {
                        setClipBusy('');
                      }
                    }}
                  >
                    <Download className="w-3.5 h-3.5 text-[var(--ink)]" />
                    {clipBusy === 'gif' ? '导出中…' : '下载 GIF'}
                  </GlassCapsule>

                  <GlassCapsule
                    size="sm"
                    disabled={Boolean(clipBusy) || !validClipStart}
                    onClick={async () => {
                      setClipBusy('cover');
                      try {
                        await applyClipAction(metaId, {
                          target: 'item_cover',
                          start_sec: clipStartSec,
                          duration_sec: clipDurSec,
                          source_id: primarySource?.id || 0,
                        });
                        pushToast('已设为本片动态封面（首页横幅与悬停预览生效）', 'accent');
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '设置动态封面失败', 'danger');
                      } finally {
                        setClipBusy('');
                      }
                    }}
                  >
                    <ImageIcon className="w-3.5 h-3.5 text-[var(--ink)]" />
                    {clipBusy === 'cover' ? '生成中…' : '本片动态封面'}
                  </GlassCapsule>

                  <GlassCapsule
                    size="sm"
                    disabled={Boolean(clipBusy) || !validClipStart}
                    onClick={async () => {
                      setClipBusy('actor');
                      try {
                        await applyClipAction(metaId, {
                          target: 'actor_portrait',
                          start_sec: clipStartSec,
                          duration_sec: Math.min(3, clipDurSec),
                          actor_id: clipActorId || undefined,
                          source_id: primarySource?.id || 0,
                        });
                        pushToast('已更新演员动态肖像', 'accent');
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '更新演员动态肖像失败', 'danger');
                      } finally {
                        setClipBusy('');
                      }
                    }}
                  >
                    <UserCheck className="w-3.5 h-3.5 text-[var(--ink)]" />
                    {clipBusy === 'actor' ? '生成中…' : '演员动态肖像'}
                  </GlassCapsule>

                  <GlassCapsule
                    size="sm"
                    disabled={Boolean(clipBusy) || !validClipStart}
                    onClick={async () => {
                      setClipBusy('highlight');
                      try {
                        await applyClipAction(metaId, {
                          target: 'highlight',
                          start_sec: clipStartSec,
                          duration_sec: Math.min(3, clipDurSec),
                          source_id: primarySource?.id || 0,
                        });
                        pushToast('已存入高光片段墙（含悬停动图）', 'accent');
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '存入高光片段墙失败', 'danger');
                      } finally {
                        setClipBusy('');
                      }
                    }}
                  >
                    <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" />
                    {clipBusy === 'highlight' ? '保存中…' : '存入高光墙'}
                  </GlassCapsule>
                </div>

                {exportedGif ? (
                  <div className="rounded-xl overflow-hidden border border-white/15 bg-black/50 space-y-1.5 p-2">
                    <img src={exportedGif.url} alt={exportedGif.filename} className="w-full rounded-lg object-cover max-h-36" />
                    <div className="flex items-center justify-between text-[11px] text-[var(--text-dim)]">
                      <span>{exportedGif.sizeKb} KB</span>
                      <a href={exportedGif.downloadUrl} download={exportedGif.filename} className="text-[var(--ink)] hover:underline">
                        重新下载
                      </a>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};
